import json
import logging
import os
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, create_autospec, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.ai_changeset_write_dtos import (
    AiChangesetWritePlan,
    AiTakeoffWrite,
)
from ost_visualizer.application.dtos.collaboration_dtos import (
    DatabaseMutationResult,
    EditLeaseHandle,
    EditLeaseResult,
    MutationOutcomeStatus,
    PlanItemsPastePayload,
    QueuedMutationResult,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.dtos.page_write_errors import PageScaleRangeError
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    IMutationRecorder,
)
from ost_visualizer.application.interfaces.i_mdb_writer import IMdbWriter
from ost_visualizer.application.services.active_bid_write_guard import (
    ActiveBidWriteGuard,
)
from ost_visualizer.application.services.annotation_write_service import (
    AnnotationWriteService,
    AnnotationWriteUseCases,
)
from ost_visualizer.application.services.base_write_service import (
    WriteServiceDependencies,
)
from ost_visualizer.application.services.conflict_resolution_service import (
    ConflictResolutionService,
)
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteService,
    ProjectWriteUseCases,
)
from ost_visualizer.application.services.remote_change_reconciliation_service import (
    RemoteChangeReconciliationService,
)
from ost_visualizer.application.use_cases.project.save_page_scale_use_case import (
    SavePageScaleUseCase,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.aggregates.ost_aggregate import OstAggregate
from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.services.file_manager_service import FileManager
from ost_visualizer.domain.services.project_data_service import ProjectDataService
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.mdb.components.serialization import (
    encode_position,
    parse_position_storage,
)
from ost_visualizer.infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)
from ost_visualizer.infrastructure.sql.remote_change_reader import (
    SqlRemoteChangeReader,
)
from ost_visualizer.infrastructure.sql.writer import SqlProjectWriter
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.handlers import (
    plan_view_action_handler as handler_module,
)
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from ost_visualizer.presentation.managers.ui_access_manager import UIAccessManager
from ost_visualizer.presentation.services.undo_redo_service import UndoRedoService
from ost_visualizer.presentation.texts import (
    SET_SCALE_DIALOG_MESSAGE_FAILED_TO_SAVE_PAGE_SCALE,
    SET_SCALE_DIALOG_TITLE_SAVE_FAILED,
)
from ost_visualizer.shared.texts import (
    PAGE_OPERATIONS_MESSAGE_THE_SCALE_WAS_NOT_CHANGED_BECAUSE,
)
from tests.application.services.write_permission_support import (
    build_project_write_service,
)
from tests.helpers.sql.sqlite_v1_database import V1SqliteDatabase, sql_reader_on
from tests.helpers.sql.two_session_model import BID, ModelRefusal, TwoSessionModel
from tests.integration.sql.test_network_drop import _SharedRows
from tests.integration.surfaces.test_presentation import renderers
from tests.presentation.components.plan_view.overlay_support import FakeColorService


class SetScaleRepeatedApplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.bid_ref = BidRef("test.mdb", "7")
        self.original = Page(uid="42", name="Page 42", scale_factor2=48.0)
        self.model = OstAggregate(create_autospec(FileManager, instance=True))
        self.model.current_bid_ref = self.bid_ref
        self.model.current_bid = Bid("7", "Test bid")
        self.model.set_pages({"42": self.original})
        self.data = ProjectDataService(self.model)
        self.persisted = {"42": self.original}
        self.write_calls = []
        self.reloads = []
        self.events = EventBus()
        self.service = object.__new__(ProjectWriteService)
        self.service._project_data = self.data
        self.service._bid_write_guard = create_autospec(
            ActiveBidWriteGuard, instance=True
        )
        self.service._bid_write_guard.blocks_active_locked_bid_write.return_value = (
            False
        )
        self.service.uses_sql_collaboration_mutations = Mock(return_value=False)
        self.service.logger = logging.getLogger(__name__)
        self.service._event_bus = self.events
        self.service._reload_database = self._reload
        self.service._execute_database_mutation = (
            lambda _db, _resources, operation, **_kw: DatabaseMutationResult(
                operation_id="00000000-0000-4000-8000-000000000001",
                outcome_status=MutationOutcomeStatus.COMMITTED,
                value=operation(create_autospec(IMutationRecorder, instance=True)),
            )
        )
        self.writer = create_autospec(IMdbWriter, instance=True)
        self.writer.save_page_scale.side_effect = self._write
        self.service._save_page_scale = SavePageScaleUseCase(self.writer)
        self.coordinator = object.__new__(UIEventCoordinator)
        self.coordinator.main_window = None
        self.coordinator.event_bus = self.events
        self.coordinator._icon_provider = None
        self.coordinator.project_data = self.data
        self.coordinator.ui_state_manager = SimpleNamespace(
            active_page_uid="42",
            get_selected_bid_ref=lambda: self.model.current_bid_ref,
        )
        self.coordinator.ui_access_manager = Mock(spec=UIAccessManager)
        self.coordinator.ui_access_manager.is_allowed.return_value = True
        self.coordinator.takeoff_sidebar = SimpleNamespace(
            get_page_order=lambda: list(self.persisted)
        )
        self.coordinator._deferred_persistence = Mock(spec=DeferredPersistenceManager)
        self.coordinator._deferred_persistence.flush_for_file.return_value = True
        self.coordinator._project_write_service = self.service

    def _write(self, database, page_uid, sf1, sf2):
        self.write_calls.append((database, page_uid, sf1, sf2))
        self.persisted[page_uid] = replace(
            self.persisted[page_uid], scale_factor1=sf1, scale_factor2=sf2
        )
        return True

    def _reload(self, database):
        self.assertEqual(database, self.bid_ref.file_path)
        self.model.current_bid = Bid("7", "Test bid")
        self.model.set_pages(
            {uid: replace(page) for uid, page in self.persisted.items()}
        )
        self.reloads.append(self.model.get_page("42"))
        return True

    def _open(self, interact):
        interactions = []

        def run(dialog, _events):
            interactions.append(dialog)
            dialog.show()
            try:
                interact(dialog)
            finally:
                dialog.reject()
            return dialog.result()

        # A failed save that is not expected by the test must not block the
        # run on a real modal warning; tests expecting one patch it themselves.
        with (
            patch(
                "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
            ) as unexpected_warning,
            patch(
                "ost_visualizer.presentation.coordinators.ui_event_coordinator.exec_with_ost_blocking",
                side_effect=run,
            ),
        ):
            self.coordinator.open_set_scale_dialog()
        # A permission/selection early return would skip `interact` and make
        # every assertion inside it vacuous.
        self.assertEqual(len(interactions), 1)
        unexpected_warning.assert_not_called()

    @staticmethod
    def _change(dialog, scale):
        dialog._custom_radio.setChecked(True)
        dialog._custom_factor1_edit.setText("1")
        dialog._custom_factor2_edit.setText(str(scale))

    def test_two_applies_use_same_authoritative_page_without_reload(self):
        pages_submitted = []
        save = self.coordinator._save_scale_settings

        def observe(bid_ref, page_uid, page, settings):
            pages_submitted.append(page)
            return save(bid_ref, page_uid, page, settings)

        self.coordinator._save_scale_settings = observe

        def interact(dialog):
            self._change(dialog, 96)
            dialog._on_apply()
            replacement = self.model.get_page("42")
            self.assertEqual(len(self.write_calls), 1)
            self.assertIs(replacement, self.original)
            self.assertEqual(replacement.scale_factor2, 96)
            self.assertFalse(dialog._dirty)
            self.assertTrue(dialog.isVisible())
            self.assertTrue(
                self.coordinator._page_dialog_context_is_current(
                    self.bid_ref, "42", self.original
                )
            )
            self._change(dialog, 192)
            dialog._on_apply()
            self.assertEqual(len(self.write_calls), 2)
            self.assertIs(pages_submitted[0], self.original)
            self.assertIs(pages_submitted[1], replacement)
            self.assertIs(self.model.get_page("42"), replacement)
            self.assertEqual(self.model.get_page("42").scale_factor2, 192)
            self.assertEqual(dialog._custom_factor2_edit.text(), "192")
            self.assertFalse(dialog._dirty)
            self.assertTrue(dialog.isVisible())

        with patch(
            "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
        ) as warning:
            self._open(interact)
        warning.assert_not_called()

    def test_unrelated_replacement_deletion_navigation_and_permission_loss_reject(self):
        for saved_first in (False, True):
            for change in ("replace", "delete", "page", "bid", "permission"):
                with self.subTest(change=change, saved_first=saved_first):
                    self.setUp()

                    def interact(dialog, *, change=change, saved_first=saved_first):
                        if saved_first:
                            self._change(dialog, 96)
                            dialog._on_apply()
                        saved = self.model.get_page("42")
                        if change == "replace":
                            self.model.set_pages({"42": replace(saved)})
                        elif change == "delete":
                            self.model.set_pages({})
                        elif change == "page":
                            self.coordinator.ui_state_manager.active_page_uid = "43"
                        elif change == "bid":
                            self.model.current_bid_ref = BidRef("other.mdb", "7")
                        else:
                            self.coordinator.ui_access_manager.is_allowed.return_value = False
                        self._change(dialog, 192)
                        with (
                            self.assertLogs(
                                "ost_visualizer.presentation.coordinators.ui_event_coordinator",
                                level="WARNING",
                            ) as logs,
                            patch(
                                "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
                            ),
                        ):
                            dialog._on_apply()
                        self.assertIn("context_current=False", logs.output[0])
                        expected = {
                            "replace": "page_current=False",
                            "delete": "page_present=False",
                            "page": "selection_current=False",
                            "bid": "selection_current=False",
                            "permission": "edit_allowed=False",
                        }
                        self.assertIn(expected[change], logs.output[0])
                        self.assertEqual(len(self.write_calls), int(saved_first))
                        self.assertEqual(
                            self.persisted["42"].scale_factor2,
                            96 if saved_first else 48,
                        )

                    self._open(interact)

    def test_failed_write_and_exception_keep_original_owner_for_retry(self):
        for failure in (False, RuntimeError("write failed")):
            with self.subTest(failure=type(failure).__name__):
                self.setUp()

                def interact(dialog, *, failure=failure):
                    self.writer.save_page_scale.side_effect = (
                        failure if isinstance(failure, Exception) else None
                    )
                    self.writer.save_page_scale.return_value = False
                    self._change(dialog, 96)
                    with (
                        self.assertLogs(
                            "ost_visualizer.presentation.coordinators.ui_event_coordinator",
                            level="WARNING",
                        ) as logs,
                        patch(
                            "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
                        ) as warning,
                    ):
                        dialog._on_apply()
                    self.assertIn("database=test.mdb, bid=7, page=42", logs.output[0])
                    if isinstance(failure, Exception):
                        self.assertIsNotNone(logs.records[0].exc_info)
                    else:
                        self.assertIn("context_current=True", logs.output[0])
                    warning.assert_called_once_with(
                        dialog,
                        SET_SCALE_DIALOG_TITLE_SAVE_FAILED,
                        SET_SCALE_DIALOG_MESSAGE_FAILED_TO_SAVE_PAGE_SCALE,
                    )
                    self.assertIs(self.model.get_page("42"), self.original)
                    self.assertTrue(dialog._dirty)
                    self.assertTrue(dialog._apply_btn.isEnabled())
                    self.writer.save_page_scale.side_effect = self._write
                    dialog._on_apply()
                    self._change(dialog, 192)
                    dialog._on_apply()
                    self.assertEqual(len(self.write_calls), 2)
                    self.assertEqual(self.model.get_page("42").scale_factor2, 192)

                self._open(interact)

    def test_a_scale_the_page_content_cannot_take_shows_why_and_keeps_the_page(self):
        def refuse(*_args):
            raise PageScaleRangeError(
                PAGE_OPERATIONS_MESSAGE_THE_SCALE_WAS_NOT_CHANGED_BECAUSE
            )

        def interact(dialog):
            self.writer.save_page_scale.side_effect = refuse
            self._change(dialog, 1e308)
            with patch(
                "ost_visualizer.presentation.dialogs.set_scale_dialog.show_warning"
            ) as warning:
                dialog._on_apply()
            warning.assert_called_once_with(
                dialog,
                SET_SCALE_DIALOG_TITLE_SAVE_FAILED,
                PAGE_OPERATIONS_MESSAGE_THE_SCALE_WAS_NOT_CHANGED_BECAUSE,
                validation=True,
            )
            self.assertIs(self.model.get_page("42"), self.original)
            self.assertEqual(self.original.scale_factor2, 48.0)
            self.assertTrue(dialog._dirty)
            self.assertTrue(dialog._apply_btn.isEnabled())

        self._open(interact)

    def test_scale_save_does_not_depend_on_database_reload(self):
        def failed_reload(database):
            self._reload(database)
            return False

        self.service._reload_database = failed_reload

        def interact(dialog):
            self._change(dialog, 96)
            dialog._on_apply()
            self.assertIs(self.model.get_page("42"), self.original)
            self.assertEqual(self.model.get_page("42").scale_factor2, 96)
            self.assertEqual(self.reloads, [])

        self._open(interact)

    def test_apply_all_then_single_page_save_uses_replacement(self):
        self.persisted["43"] = Page(uid="43", name="Page 43", scale_factor2=24)
        self.model.set_pages(dict(self.persisted))

        def interact(dialog):
            dialog._apply_all_check.setChecked(True)
            self._change(dialog, 96)
            dialog._on_apply()
            self.assertEqual([call[1] for call in self.write_calls], ["42", "43"])
            replacement = self.model.get_page("42")
            dialog._apply_all_check.setChecked(False)
            self._change(dialog, 192)
            dialog._on_apply()
            self.assertEqual([call[1] for call in self.write_calls], ["42", "43", "42"])
            self.assertIs(self.model.get_page("42"), replacement)
            self.assertEqual(self.model.get_page("42").scale_factor2, 192)
            self.assertEqual(self.model.get_page("43").scale_factor2, 96)

        self._open(interact)

    def test_unchanged_and_cancelled_drafts_do_not_write(self):
        def interact(dialog):
            dialog._on_apply()
            self.assertEqual(self.write_calls, [])
            self._change(dialog, 96)
            dialog._on_apply()
            dialog._on_apply()
            self.assertEqual(len(self.write_calls), 1)
            self._change(dialog, 192)
            dialog.reject()
            self.assertEqual(self.model.get_page("42").scale_factor2, 96)
            self.assertEqual(len(self.write_calls), 1)

        self._open(interact)

    def test_sql_repeated_apply_borrows_the_dialog_lease_and_ends_it_once(self):
        self.model.current_bid_ref = BidRef("sql-database-id", "7")
        self.service.uses_sql_collaboration_mutations.return_value = True
        handles = []
        queued = []
        released = []

        def grant(database_id, resources, callback, **options):
            handle = EditLeaseHandle(
                database_id,
                f"draft-{len(handles) + 1}",
                3,
                options["operation_id"],
                options["owning_surface"],
                resources,
            )
            handles.append(handle)
            callback(EditLeaseResult(True, handle=handle))

        def queue(database_id, bid_uid, kind, updates, completed, *, edit_lease_handle):
            queued.append((edit_lease_handle, updates, completed))
            return len(queued)

        self.coordinator.request_collaboration_edit = grant
        self.coordinator.end_collaboration_edit = released.append
        self.service.queue_page_settings = queue

        def complete(index):
            self.model.set_pages(
                {
                    "42": replace(
                        self.model.get_page("42"), scale_factor2=96 * (index + 1)
                    )
                }
            )
            queued[index][2](
                QueuedMutationResult(
                    database_id="sql-database-id",
                    runtime_generation=3,
                    operation_id=str(uuid.UUID(int=index + 1)),
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                )
            )

        def interact(dialog):
            self._change(dialog, 96)
            dialog._on_apply()
            self.assertIs(queued[0][0], handles[0])
            self.assertTrue(dialog._save_pending)
            complete(0)
            self.assertFalse(dialog._save_pending)
            self._change(dialog, 192)
            dialog._on_apply()
            self.assertIs(queued[1][0], handles[0])
            complete(1)
            self.assertFalse(dialog._dirty)
            self.assertTrue(dialog._ok_btn.isEnabled())

        self._open(interact)
        self.assertEqual(len(handles), 1)
        self.assertEqual(released, [handles[0]])
        self.assertEqual(self.write_calls, [])


_PAGE, _OTHER_PAGE = "20", "21"
_CONDITION, _AREA, _LAYER = "10", "5", "40"
_TAKEOFF, _OTHER_TAKEOFF, _NOTE = "30", "31", "50"
_FULL, _HALF, _QUARTER = (1.0, 1.0), (1.0, 2.0), (1.0, 4.0)
_TAKEOFF_AT = [100.0, 100.0, 200.0, 100.0]
_NOTE_AT = [300.0, 300.0, 400.0, 350.0]
_POSITION_QUERIES = {
    "BidTakeoffs": "SELECT Position FROM BidTakeoffs WHERE UID=?",
    "BidTexts": "SELECT Position FROM BidTexts WHERE UID=?",
}
_NEWEST_QUERIES = {
    "BidTakeoffs": "SELECT MAX(UID) FROM BidTakeoffs",
    "BidTexts": "SELECT MAX(UID) FROM BidTexts",
}


class _LeasedWriter(SqlProjectWriter):
    """The real writer operations inside the one transaction of _TwoSessionRows."""

    lease = None
    rows = None

    @contextmanager
    def _connection(self, _database_id):
        if self.lease is not None:
            yield self.lease
            return
        with self.rows.lease() as lease:
            yield lease

    @contextmanager
    def transaction(self):
        with self.rows.lease() as lease:
            self.lease = lease
            try:
                yield
            finally:
                self.lease = None

    def _record_caught_mutation_error(self, _exc):
        return True

    def _run_delete_takeoffs(self, database_id, uids, _chunk_size):
        with self._connection(database_id) as connection, connection.cursor() as cursor:
            for uid in uids:
                cursor.execute("DELETE FROM BidTakeoffs WHERE UID=?", int(uid))


class _TwoSessionRows(_SharedRows):
    """Locks, versions and the change feed of the two-session model around the
    real writer operations on one shared sqlite database."""

    writer = None

    def execute(self, request, operation):
        if self.before:
            self.before.pop(0)()
        with self.database.guard:
            conflict = self._held(request) or self._changed(request)
            if conflict is not None:
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.CONFLICT,
                    conflict=conflict,
                )
            self.staged = {}
            self.recorded = {}
            try:
                with self.writer.transaction():
                    value = operation(self)
                    for key in self.recorded:
                        self.database.rows.setdefault(key, {"version": 0})
                    self._commit(request)
            except ModelRefusal as refusal:
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=refusal.status,
                    conflict=refusal.conflict,
                )
            marker = self.database.markers[request.operation_id]
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED,
                value=value,
                resulting_versions={
                    change.resource: change.resulting_version
                    for change in marker["changes"]
                    if change.resulting_version is not None
                },
                commit_attempted=True,
                consumed_lock_tokens=self._consumed(request),
            )

    def verify_plan_items_exist(self, *_args, **_options):
        return None

    def verify_takeoff_reassignment(self, *_args, **_options):
        return None


class _TwoSessions:
    """Two real coordinators, write services, writers, change readers and
    reconciliations on one bid. The plan is a stand-in: an edit is computed from
    the positions and the scale that this session shows."""

    def __init__(self, journal_folder=None):
        self.rows = V1SqliteDatabase()
        self._seed_rows()
        self.model = TwoSessionModel()
        for kind, uid in (
            ("bid", str(BID)),
            ("page", _PAGE),
            ("page", _OTHER_PAGE),
            ("condition", _CONDITION),
            ("area", _AREA),
            ("layer", _LAYER),
            ("takeoff", _TAKEOFF),
            ("takeoff", _OTHER_TAKEOFF),
            ("annotation", f"text/{_NOTE}"),
            ("takeoffs_collection", str(BID)),
            ("annotations_collection", str(BID)),
            ("conditions_collection", str(BID)),
        ):
            self.model.database.seed(kind, {}, uid=uid)
        self.journal_folder = journal_folder
        self.a = self.client("A", journal_folder)
        self.b = self.client("B")

    def _seed_rows(self):
        insert = self.rows.insert
        insert("Bids", UID=BID, JobName="Bid")
        for uid in (_PAGE, _OTHER_PAGE):
            insert(
                "BidPages",
                UID=int(uid),
                BidUID=BID,
                Name=f"Page {uid}",
                ImagePath="drawing.pdf",
                Width=1000.0,
                Height=800.0,
                ScaleFactor1=1.0,
                ScaleFactor2=1.0,
                OverlayImagePath="overlay.pdf",
                OverlayRect="10,20,110,220",
                Show=0,
            )
        insert("BidAreas", UID=int(_AREA), BidUID=BID, Name="Area")
        insert(
            "BidLayers",
            UID=int(_LAYER),
            BidUID=BID,
            Name="Annotations",
            Show=1,
            Sequence=1,
        )
        insert(
            "BidConditions",
            UID=int(_CONDITION),
            BidUID=BID,
            Name="Condition",
            Type=0,
            BidLayerUID=int(_LAYER),
        )
        for uid, page in ((_TAKEOFF, _PAGE), (_OTHER_TAKEOFF, _OTHER_PAGE)):
            insert(
                "BidTakeoffs",
                UID=int(uid),
                BidUID=BID,
                BidConditionUID=int(_CONDITION),
                BidPageUID=int(page),
                BidAreaUID=int(_AREA),
                ParentUID=0,
                Position=encode_position(_TAKEOFF_AT),
                Curve=-1,
                Rotation=0.0,
            )
        insert(
            "BidTexts",
            UID=int(_NOTE),
            BidUID=BID,
            BidPageUID=int(_PAGE),
            BidLayerUID=int(_LAYER),
            Name=b"note",
            FontSize=12,
            Position=encode_position(_NOTE_AT).decode(),
        )

    def client(self, name, journal_folder=None):
        options = (
            {"waiting_journal": JsonWaitingSqlChangeJournal(journal_folder)}
            if journal_folder
            else {}
        )
        client = self.model.add_client(
            name, user=name, computer=f"PC-{name}", cached_versions=True, **options
        )
        client.data = ProjectDataService(
            OstAggregate(create_autospec(FileManager, instance=True))
        )
        client.bid_ref = BidRef(client.database_id, str(BID))
        client.data.model.current_bid_ref = client.bid_ref
        client.reader = object.__new__(SqlRemoteChangeReader)
        client.reader._reader = sql_reader_on(self.rows)
        self._show_everything(client)
        self._connect_writes(client)
        self._connect_projection(client)
        self.model.open(client)
        return client

    def _show_everything(self, client):
        reader = client.reader._reader
        families = {"pages", "takeoffs", "annotations", "layers"}
        with reader._connection("db") as connection:
            data = client.reader._hydrate_bid_data_for_bid(
                connection, str(BID), families, reader._schema(connection)
            )
        client.data.replace_remote_bid_families(client.bid_ref, data, families)

    def _connect_projection(self, client):
        content = RemoteChangeReconciliationService(
            client.data,
            Mock(),
            client.tokens,
            client.drafts,
            ConflictResolutionService(),
        )
        apply = client.reconciliation.apply

        def applied(hydrated, projection_barrier=None, *, local_completion=False):
            result = apply(
                hydrated, projection_barrier, local_completion=local_completion
            )
            if result.applied and hydrated.batch.changes:
                with client.reader._reader._connection("db") as connection:
                    shown = client.reader.hydrate_connection(hydrated.batch, connection)
                content.apply(shown, local_completion=local_completion)
            return result

        client.reconciliation.apply = applied

    @staticmethod
    def annotation_writes(client):
        service = client.service
        writer = service._mutation_executor.writer
        return AnnotationWriteService(
            AnnotationWriteUseCases(
                **{
                    name: SimpleNamespace(execute=getattr(writer, name))
                    for name in AnnotationWriteUseCases.__dataclass_fields__
                }
            ),
            WriteServiceDependencies(
                mutation_executor=service._mutation_executor,
                session_registry=client.sessions,
                concurrency_tokens=client.tokens,
                database_capability_service=client.capabilities,
                reload_database=lambda _path: True,
                event_bus=client.events,
                bid_write_guard=service._bid_write_guard,
                project_data_service=client.data,
            ),
            service,
        )

    def _connect_writes(self, client):
        writer = _LeasedWriter(
            DatabaseDescriptorRegistry(),
            credential_store=None,
            session_registry=DatabaseSessionRegistry(),
        )
        writer.rows = self.rows
        rows = _TwoSessionRows(client)
        rows.writer = writer
        use_cases = {
            name: SimpleNamespace(
                execute=getattr(writer, name, None),
                removed_rows=getattr(writer, "removed_takeoff_rows", None),
                restore_removed_rows=getattr(
                    writer, "restore_removed_takeoff_rows", None
                ),
            )
            for name in (
                *ProjectWriteUseCases.__dataclass_fields__,
                *AnnotationWriteUseCases.__dataclass_fields__,
            )
        }
        client.service = build_project_write_service(
            **use_cases,
            event_bus=client.events,
            bid_write_guard=ActiveBidWriteGuard(
                SimpleNamespace(
                    is_current_bid_locked=lambda: False,
                    get_current_bid_ref=lambda: client.bid_ref,
                )
            ),
            project_data_service=client.data,
            mutation_executor=rows,
            session_registry=client.sessions,
            concurrency_tokens=client.tokens,
            database_capability_service=client.capabilities,
            sql_collaboration_provider=lambda: client.coordinator,
            condition_family_reader=None,
        )
        client.service._stored_setting_readers = {"page": writer.read_page_settings}
        client.not_sent = []

        def replay(database_id, replays):
            refused = client.service.replay_waiting_changes(database_id, replays)
            client.not_sent.extend(
                item.change.mutation_type
                for item in replays
                if item.change.operation_id in refused
            )
            return refused

        client.coordinator.set_waiting_change_replayer(replay)

    def close(self):
        self.model.close()
        self.rows.close()

    def rounds(self, count=14, skip=()):
        for _ in range(count):
            self.model.round(skip=skip)

    def lose_connection(self, client, seconds):
        client.store.go_offline(seconds)
        client.store.arm("heartbeat", OSError(10054, "connection reset"))
        self.rounds(3, skip=(self.b,))

    def restart_a(self):
        self.model.crash(self.a, self.journal_folder)
        self.a = self.client("A", self.journal_folder)

    def stored(self, table, uid):
        (value,) = self.rows.connection.execute(
            _POSITION_QUERIES[table], (int(uid),)
        ).fetchone()
        return list(parse_position_storage(value))

    def stored_scale(self, page_uid=_PAGE):
        return self.rows.connection.execute(
            "SELECT ScaleFactor1, ScaleFactor2 FROM BidPages WHERE UID=?",
            (int(page_uid),),
        ).fetchone()

    def stored_overlay(self):
        (value,) = self.rows.connection.execute(
            "SELECT OverlayRect FROM BidPages WHERE UID=?", (int(_PAGE),)
        ).fetchone()
        return [float(part) for part in value.replace(";", ",").split(",")]

    def newest(self, table):
        (uid,) = self.rows.connection.execute(_NEWEST_QUERIES[table]).fetchone()
        return uid

    @staticmethod
    def shown_ratio(client, page_uid=_PAGE):
        page = client.data.get_page(page_uid)
        return page.scale_factor2 / page.scale_factor1

    def drawn(self, client, paper, page_uid=_PAGE):
        ratio = self.shown_ratio(client, page_uid)
        return [value * ratio for value in paper]

    def set_scale(self, client, scale):
        answers = []
        client.service.queue_page_settings(
            client.database_id,
            str(BID),
            "scale",
            [[_PAGE, *scale]],
            answers.append,
        )
        return answers

    def geometry(self, client, takeoffs=(), notes=(), pages=(_PAGE,)):
        answers = []
        client.service.queue_plan_geometry(
            client.database_id,
            str(BID),
            answers.append,
            takeoff_positions=[
                (uid, self.drawn(client, paper, page)) for uid, paper, page in takeoffs
            ],
            annotation_positions=[
                (uid, "text", self.drawn(client, paper)) for uid, paper in notes
            ],
            page_uids=pages,
        )
        return answers

    def move_takeoff(self, client, paper):
        return self.geometry(client, takeoffs=[(_TAKEOFF, paper, _PAGE)])

    def move_note(self, client, paper):
        return self.geometry(client, notes=[(_NOTE, paper)])

    def curve(self, client, paper):
        answers = []
        client.service.queue_plan_properties(
            client.database_id,
            str(BID),
            "takeoff_curve",
            [(_TAKEOFF, self.drawn(client, paper), 1)],
            answers.append,
            page_uids=(_PAGE,),
        )
        return answers

    def _takeoff_spec(self, client, paper):
        return InsertTakeoffSpec(
            condition_uid=_CONDITION,
            page_uid=_PAGE,
            area_uid=_AREA,
            position=self.drawn(client, paper),
        )

    def place(self, client, paper):
        answers = []
        client.service.queue_takeoff_placement(
            client.database_id,
            str(BID),
            [self._takeoff_spec(client, paper)],
            str(uuid.uuid4()),
            answers.append,
        )
        return answers

    def paste(self, client, takeoff_paper, note_paper):
        answers = []
        client.service.queue_plan_items_paste(
            client.database_id,
            PlanItemsPastePayload(
                source_bid_uid=str(BID),
                destination_bid_uid=str(BID),
                takeoff_source_uids=("source",),
                takeoff_specs=(self._takeoff_spec(client, takeoff_paper),),
                annotation_source_uids=("text/901",),
                annotation_specs=(
                    InsertAnnotationSpec(
                        page_uid=_PAGE,
                        annotation_type="text",
                        position=self.drawn(client, note_paper),
                        color="#000000",
                        width=1,
                        properties={"Name": "pasted"},
                        layer_uid=_LAYER,
                    ),
                ),
            ),
            answers.append,
        )
        return answers

    def place_overlay(self, client, paper):
        answers = []
        client.service.queue_page_settings(
            client.database_id,
            str(BID),
            "overlay_rect",
            [[_PAGE, self.drawn(client, paper)]],
            answers.append,
        )
        return answers


class _Plan:
    """The real plan view and action handler on session A. The view shows the
    project data only when the test calls show(), as after a projection."""

    def __init__(self, sessions, *, sql=True):
        self.sessions = sessions
        self.client = sessions.a
        self.sql = sql
        self.page = _PAGE
        if not sql:
            self.client.service.uses_sql_collaboration_mutations = lambda _path: False
        self.client.data.get_current_bid_file_path = lambda: self.client.database_id
        self.view = TakeoffPlanView(
            color_service=FakeColorService(), **vars(renderers())
        )
        self.view.set_selection_enabled(True)
        self.view.set_editing_enabled(True)
        self.undo = UndoRedoService(event_bus=self.client.events)
        self.undo.set_active_bid(self.client.bid_ref)
        self.handler = handler_module.PlanViewActionHandler(
            self.view,
            ui_state_manager=SimpleNamespace(
                active_page_uid=_PAGE,
                get_selected_bid_ref=lambda: self.client.bid_ref,
            ),
            project_data_svc=self.client.data,
            project_write_svc=self.client.service,
            annotation_write_svc=None,
            settings_bar=SimpleNamespace(get_current_area_uid=lambda: _AREA),
            undo_svc=self.undo,
            event_bus=self.client.events,
            deferred_persistence_manager=None,
            ui_access_manager=SimpleNamespace(
                is_allowed=lambda _feature: True,
                is_plan_interaction_active=lambda: False,
            ),
        )
        self.show()

    def close(self):
        self.view.cleanup()
        self.view.deleteLater()

    def show(self, page_uid=None):
        self.page = page_uid or self.page
        self.handler._ui_state.active_page_uid = self.page
        data = self.client.data
        self.view.load_page(
            data.get_page(self.page),
            data.get_page_takeoffs(self.page),
            data.get_bid_conditions(),
            {},
            bid_ref=self.client.bid_ref,
            annotations=data.get_page_annotations(self.page),
            page_area_selections={},
        )

    def settle(self, count=14, skip=()):
        for _ in range(count):
            self.sessions.rounds(1, skip=skip)
            self.show()

    def scale(self, scale, client=None):
        if self.sql:
            self.sessions.set_scale(client or self.client, scale)
            self.settle()
            return
        self.client.service.save_page_scale(self.client.database_id, _PAGE, *scale)
        self.show()

    def finish(self):
        if self.sql:
            self.settle()

    def drawn_scale(self):
        page = self.view._current_page
        return page.scale_factor1, page.scale_factor2

    def drawn(self, paper):
        first, second = self.drawn_scale()
        return [value * second / first for value in paper]

    def shown(self, position):
        first, second = self.drawn_scale()
        return [round(value * first / second, 6) for value in position]

    def move(self, paper):
        takeoff = self.view.get_takeoff(_TAKEOFF)
        before = list(takeoff.position)
        takeoff.position = self.drawn(paper)
        self.handler.on_positions_flushed(
            [(_TAKEOFF, before, list(takeoff.position))], []
        )

    def move_note(self, paper):
        (key,) = self.view.find_annotation_keys_by_uid_type({(_NOTE, "text")})
        note = self.view.get_annotation(key)
        before = list(note.position)
        note.position = self.drawn(paper)
        self.handler.on_positions_flushed(
            [], [(_NOTE, "text", before, list(note.position))]
        )

    def on_paper(self, table, uid=None, page_uid=_PAGE):
        first, second = self.sessions.stored_scale(page_uid)
        position = self.sessions.stored(table, uid or self.sessions.newest(table))
        return [round(value * first / second, 6) for value in position]


class PlanActionsAcrossScaleChangesTests(unittest.TestCase):
    """What the plan view or its handler holds while the page scale changes is
    saved at its place on the paper."""

    AI_AREA = (10.0, 10.0, 30.0, 10.0, 30.0, 30.0)
    AI_HOLE = (12.0, 12.0, 14.0, 12.0, 14.0, 14.0)

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def _plan(self, *, sql=True):
        sessions = _TwoSessions()
        self.addCleanup(sessions.close)
        plan = _Plan(sessions, sql=sql)
        self.addCleanup(plan.close)
        plan.view.snap_to_grid = False
        plan.view.current_mouse_ost_position = lambda: tuple(plan.drawn([50.0, 40.0]))
        return plan

    def _assert_shape(self, paper, left, top, width, height):
        self.assertEqual(
            (paper[0], paper[1], paper[2] - paper[0], paper[3] - paper[1]),
            (left, top, width, height),
        )

    def test_copied_items_are_pasted_at_the_new_scale(self):
        for sql in (True, False):
            with self.subTest(sql=sql):
                plan = self._plan(sql=sql)
                (note,) = plan.view.find_annotation_keys_by_uid_type({(_NOTE, "text")})
                plan.handler.on_copy_requested([_TAKEOFF, note])
                plan.scale(_HALF)
                plan.handler.on_paste_requested()
                plan.finish()
                self._assert_shape(plan.on_paper("BidTakeoffs"), 50.0, 40.0, 100.0, 0.0)
                self.assertEqual(
                    plan.on_paper("BidTexts"), [250.0, 240.0, *_NOTE_AT[2:]]
                )

    def test_cut_items_are_pasted_at_the_new_scale(self):
        for sql in (True, False):
            with self.subTest(sql=sql):
                plan = self._plan(sql=sql)
                plan.handler.on_copy_requested([_TAKEOFF])
                plan.handler.on_elements_deleted([_TAKEOFF])
                plan.finish()
                self.assertIsNone(plan.client.data.get_takeoff(_TAKEOFF))
                plan.scale(_HALF)
                plan.handler.on_paste_requested()
                plan.finish()
                self._assert_shape(plan.on_paper("BidTakeoffs"), 50.0, 40.0, 100.0, 0.0)

    def test_a_paste_into_another_page_keeps_the_size_the_source_has_now(self):
        for sql in (True, False):
            with self.subTest(sql=sql):
                plan = self._plan(sql=sql)
                plan.handler.on_copy_requested([_TAKEOFF])
                plan.scale(_HALF)
                plan.show(_OTHER_PAGE)
                plan.handler.on_paste_requested()
                plan.finish()
                position = plan.sessions.stored(
                    "BidTakeoffs", plan.sessions.newest("BidTakeoffs")
                )
                self._assert_shape(position, 50.0, 40.0, 200.0, 0.0)

    def test_a_paste_on_a_plan_that_still_shows_the_old_scale_keeps_its_place(self):
        plan = self._plan()
        plan.handler.on_copy_requested([_TAKEOFF])
        plan.sessions.set_scale(plan.client, _HALF)
        plan.sessions.rounds()
        plan.handler.on_paste_requested()
        plan.settle()
        self._assert_shape(plan.on_paper("BidTakeoffs"), 50.0, 40.0, 100.0, 0.0)

    def test_backouts_placed_on_the_old_scale_keep_their_place(self):
        plan = self._plan()
        plan.sessions.set_scale(plan.client, _HALF)
        plan.sessions.rounds()
        plan.handler.on_paste_backouts_placed(
            [
                {
                    "condition_uid": _CONDITION,
                    "page_uid": _PAGE,
                    "position": [10.0, 20.0, 30.0, 20.0, 30.0, 40.0],
                    "parent_uid": _TAKEOFF,
                    "rotation": 0.0,
                    "is_negative": True,
                    "extras": {},
                    "source_uid": "900",
                }
            ],
            str(BID),
        )
        plan.settle()
        self.assertEqual(
            plan.on_paper("BidTakeoffs"), [10.0, 20.0, 30.0, 20.0, 30.0, 40.0]
        )

    def test_an_undone_delete_on_the_old_scale_keeps_its_place(self):
        plan = self._plan()
        plan.sessions.set_scale(plan.client, _HALF)
        plan.sessions.rounds()
        plan.handler.on_elements_deleted([_TAKEOFF])
        plan.settle()
        self.assertIsNone(plan.client.data.get_takeoff(_TAKEOFF))
        plan.undo.undo()
        plan.settle()
        self.assertEqual(plan.on_paper("BidTakeoffs"), list(_TAKEOFF_AT))

    def test_a_refused_move_shows_the_stored_place_at_the_new_scale(self):
        for name, move, read in (
            ("takeoff", _Plan.move, lambda view: view.get_takeoff(_TAKEOFF)),
            (
                "note",
                _Plan.move_note,
                lambda view: view.get_annotation(
                    *view.find_annotation_keys_by_uid_type({(_NOTE, "text")})
                ),
            ),
        ):
            for elsewhere in (False, True):
                with self.subTest(item=name, moved_elsewhere=elsewhere):
                    plan = self._plan()
                    sessions = plan.sessions
                    stored = _TAKEOFF_AT if name == "takeoff" else _NOTE_AT
                    sessions.lose_connection(sessions.a, 20)
                    move(plan, [value + 7.0 for value in stored])
                    sessions.set_scale(sessions.b, _HALF)
                    if elsewhere:
                        stored = [value + 90.0 for value in stored]
                        edit = getattr(
                            sessions,
                            "move_takeoff" if name == "takeoff" else "move_note",
                        )
                        edit(sessions.b, stored)
                    else:
                        sessions.a.service._save_takeoff_positions = SimpleNamespace(
                            execute=lambda *_args: False
                        )
                        sessions.a.service._save_annotation_positions = SimpleNamespace(
                            execute=lambda *_args: False
                        )
                    plan.settle(45)
                    self.assertEqual(sessions.stored_scale(), _HALF)
                    self.assertEqual(plan.shown(read(plan.view).position), list(stored))

    def test_a_hot_link_keeps_its_place_when_the_plan_is_redrawn_in_the_dialog(self):
        plan = self._plan()
        plan.sessions.set_scale(plan.client, _HALF)
        plan.sessions.rounds()
        sent = []
        plan.client.service.queue_plan_items_paste = (
            lambda _database_id, payload, *_args, **_options: sent.append(payload)
        )

        class RedrawingDialog(QtWidgets.QDialog):
            def __init__(self, _choices, parent=None):
                super().__init__(parent)

            def exec(self):
                plan.show()
                return QtWidgets.QDialog.DialogCode.Accepted

            def result_data(self):
                return SimpleNamespace(create_new=False, named_view_uid="77")

        with patch.object(handler_module, "SelectNamedViewDialog", RedrawingDialog):
            plan.handler.on_hotlink_placement_requested([10.0, 20.0], _PAGE)
        ((spec,),) = [payload.annotation_specs for payload in sent]
        self.assertEqual(plan.drawn_scale(), _HALF)
        self.assertEqual(spec.position[:2], [20.0, 40.0])

    def _ai_plan(self):
        return AiChangesetWritePlan(
            "AI",
            None,
            (),
            (AiTakeoffWrite(_CONDITION, _PAGE, self.AI_AREA, (self.AI_HOLE,), _AREA),),
            (_CONDITION,),
        )

    def _assert_ai_takeoffs(self, sessions):
        first, second = sessions.stored_scale()
        self.assertEqual(second / first, 2.0)
        hole = sessions.newest("BidTakeoffs")
        for uid, paper in ((hole, self.AI_HOLE), (hole - 1, self.AI_AREA)):
            self.assertEqual(
                sessions.stored("BidTakeoffs", uid), [value * 2.0 for value in paper]
            )

    def test_an_ai_takeoff_is_saved_at_the_scale_stored_then(self):
        for scaled_by in ("own", "other"):
            with self.subTest(scaled_by=scaled_by):
                sessions = self._plan().sessions
                if scaled_by == "own":
                    sessions.set_scale(sessions.a, _HALF)
                else:
                    sessions.set_scale(sessions.b, _HALF)
                    sessions.rounds(6, skip=(sessions.a,))
                self.assertEqual(sessions.shown_ratio(sessions.a), 1.0)
                answers = []
                sessions.a.service.queue_ai_changeset(
                    sessions.a.database_id, str(BID), self._ai_plan(), answers.append
                )
                sessions.rounds()
                self.assertEqual(
                    answers[-1].outcome_status, MutationOutcomeStatus.COMMITTED
                )
                self._assert_ai_takeoffs(sessions)

    def test_a_second_move_after_a_reconnect_starts_where_the_first_one_ended(self):
        for scale in (_FULL, (1.0, 0.0), (0.0, 48.0)):
            with self.subTest(scale=scale):
                plan = self._plan()
                sessions = plan.sessions
                sessions.rows.connection.execute(
                    "UPDATE BidPages SET ScaleFactor1=?, ScaleFactor2=? WHERE UID=?",
                    (*scale, int(_PAGE)),
                )
                for client in (sessions.a, sessions.b):
                    sessions._show_everything(client)
                plan.show()
                sessions.lose_connection(sessions.a, 12)
                self._nudge(plan, 10.0)
                first_objects = plan.view.get_takeoff(_TAKEOFF)
                sessions.b.service.queue_plan_geometry(
                    sessions.b.database_id,
                    str(BID),
                    lambda _result: None,
                    takeoff_positions=[(_OTHER_TAKEOFF, [1.0, 2.0, 3.0, 4.0])],
                    page_uids=(_OTHER_PAGE,),
                )
                sessions.rounds(3, skip=(sessions.a,))
                for _ in range(40):
                    sessions.rounds(1)
                    plan.show()
                    if plan.view.get_takeoff(_TAKEOFF) is not first_objects:
                        break
                self.assertTrue(plan.view._newer_local_edit_uids)
                self._nudge(plan, 5.0)
                plan.settle(30)
                self.assertEqual(
                    sessions.stored("BidTakeoffs", _TAKEOFF),
                    [value + 15.0 for value in _TAKEOFF_AT],
                )
                self.assertEqual(
                    sessions.stored("BidTexts", _NOTE),
                    [value + 15.0 for value in _NOTE_AT],
                )

    @staticmethod
    def _nudge(plan, distance):
        takeoff = plan.view.get_takeoff(_TAKEOFF)
        (key,) = plan.view.find_annotation_keys_by_uid_type({(_NOTE, "text")})
        note = plan.view.get_annotation(key)
        before = list(takeoff.position), list(note.position)
        for item in (takeoff, note):
            item.position = [value + distance for value in item.position]
        plan.handler.on_positions_flushed(
            [(_TAKEOFF, before[0], list(takeoff.position))],
            [(_NOTE, "text", before[1], list(note.position))],
        )

    def test_an_ai_takeoff_follows_a_scale_another_program_stored_in_access(self):
        sessions = self._plan(sql=False).sessions
        sessions.rows.connection.execute(
            "UPDATE BidPages SET ScaleFactor2=2 WHERE UID=?", (int(_PAGE),)
        )
        commit = sessions.a.service.execute_ai_changeset_local(
            sessions.a.database_id, str(BID), self._ai_plan()
        )
        self.assertIs(commit.committed, True)
        self._assert_ai_takeoffs(sessions)

    def test_random_plan_actions_end_where_they_were_drawn(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                self._run_random_actions(NonCryptographicRandom(seed))

    def _run_random_actions(self, chance):
        plan = self._plan()
        sessions = plan.sessions
        places = [list(_TAKEOFF_AT)]
        for _step in range(16):
            self._random_action(plan, chance, places)
            for _ in range(chance.randrange(3)):
                skipped = chance.choice(((), (sessions.a,), (sessions.b,)))
                sessions.rounds(1, skip=skipped)
                if chance.randrange(2):
                    plan.show()
        plan.settle(60)
        self.assertIn(plan.on_paper("BidTakeoffs", _TAKEOFF), places)
        for takeoff in plan.client.data.get_page_takeoffs(_PAGE):
            with self.subTest(takeoff=takeoff.uid):
                paper = plan.on_paper("BidTakeoffs", takeoff.uid)
                self._assert_shape(paper, *paper[:2], 100.0, 0.0)
                shown = plan.view.get_takeoff(takeoff.uid)
                self.assertEqual(plan.shown(shown.position), paper)

    def _random_action(self, plan, chance, places):
        sessions = plan.sessions
        action = chance.choice(
            ("move", "other", "copy", "paste", "undo", "redo", "scale", "scale", "drop")
        )
        left, top = (float(chance.randrange(1, 400)) for _ in range(2))
        paper = [left, top, left + 100.0, top]
        if action == "move":
            places.append(paper)
            plan.move(paper)
        elif action == "other":
            places.append(paper)
            sessions.move_takeoff(sessions.b, paper)
        elif action == "copy":
            plan.handler.on_copy_requested([_TAKEOFF])
        elif action == "paste":
            plan.handler.on_paste_requested()
        elif action in ("undo", "redo"):
            getattr(plan.undo, action)()
        elif action == "scale":
            sessions.set_scale(
                chance.choice((sessions.a, sessions.b)),
                chance.choice((_FULL, _HALF, _QUARTER, (0.25, 12.0))),
            )
        else:
            chance.choice((sessions.a, sessions.b)).store.go_offline(
                chance.randrange(1, 8)
            )


_SEVERAL_PAGES_SETTINGS = {
    "scale": (_HALF, "SELECT ScaleFactor1, ScaleFactor2 FROM BidPages WHERE UID=?"),
    "image_adjustments": (
        (90, True, False, True, False),
        "SELECT Rotation, FlipX, FlipY, Invert, Bitonal FROM BidPages WHERE UID=?",
    ),
}


class SeveralPagesAtOnceTests(unittest.TestCase):
    """Owner answer 68: Set Scale and Adjust Images for several pages leave out
    only the pages another user changed, and each of them is named."""

    def start(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        sessions = _TwoSessions()
        self.addCleanup(sessions.close)
        self.named = []
        sessions.a.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT,
            lambda resource_id="", **_event: self.named.append(resource_id),
        )
        return sessions

    def change(self, client, kind, values, *pages):
        answers = []
        client.service.queue_page_settings(
            client.database_id,
            str(BID),
            kind,
            [[page, *values] for page in pages],
            answers.append,
        )
        return answers

    def stored(self, sessions, kind, page):
        row = sessions.rows.connection.execute(
            _SEVERAL_PAGES_SETTINGS[kind][1], (int(page),)
        ).fetchone()
        return tuple(abs(value or 0) for value in row)

    def other_user_changes(self, sessions, kind, *pages):
        values = {"scale": _QUARTER, "image_adjustments": (180, *[False] * 4)}[kind]
        for page in pages:
            self.change(sessions.b, kind, values, page)
        sessions.rounds(6, skip=(sessions.a,))
        return values

    def test_only_the_page_another_user_changed_is_left_out_and_named(self):
        for kind, (values, _columns) in _SEVERAL_PAGES_SETTINGS.items():
            for changed, kept in ((_PAGE, _OTHER_PAGE), (_OTHER_PAGE, _PAGE)):
                with self.subTest(kind=kind, changed=changed):
                    sessions = self.start()
                    theirs = self.other_user_changes(sessions, kind, changed)
                    answers = self.change(sessions.a, kind, values, _PAGE, _OTHER_PAGE)
                    sessions.rounds()
                    self.assertEqual(
                        [item.outcome_status for item in answers],
                        [MutationOutcomeStatus.COMMITTED],
                    )
                    self.assertEqual(self.stored(sessions, kind, kept), values)
                    self.assertEqual(self.stored(sessions, kind, changed), theirs)
                    self.assertEqual(self.named, [changed])

    def test_every_page_another_user_changed_is_named(self):
        sessions = self.start()
        theirs = self.other_user_changes(sessions, "scale", _PAGE, _OTHER_PAGE)
        answers = self.change(sessions.a, "scale", _HALF, _PAGE, _OTHER_PAGE)
        sessions.rounds()
        self.assertEqual(
            [item.outcome_status for item in answers], [MutationOutcomeStatus.CONFLICT]
        )
        for page in (_PAGE, _OTHER_PAGE):
            self.assertEqual(self.stored(sessions, "scale", page), theirs)
        self.assertEqual(sorted(self.named), sorted((_PAGE, _OTHER_PAGE)))

    def test_a_page_left_out_is_named_although_the_answer_to_the_save_was_lost(self):
        sessions = self.start()
        self.other_user_changes(sessions, "scale", _OTHER_PAGE)
        rows = sessions.a.service._mutation_executor
        execute = rows.execute

        def answer_lost(request, operation):
            result = execute(request, operation)
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                rows.execute = execute
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                    commit_attempted=True,
                )
            return result

        rows.execute = answer_lost
        answers = self.change(sessions.a, "scale", _HALF, _PAGE, _OTHER_PAGE)
        sessions.rounds(40)
        self.assertEqual(
            answers[-1].outcome_status, MutationOutcomeStatus.COMMITTED, answers
        )
        self.assertEqual(self.stored(sessions, "scale", _PAGE), _HALF)
        self.assertEqual(self.named, [_OTHER_PAGE])


class PositionsAcrossScaleChangesTests(unittest.TestCase):
    """Owner decision 54 (2026-12-24): what was drawn stays at its place on the
    paper, whichever scale change is saved before it."""

    MOVED_TAKEOFF = (110.0, 100.0, 210.0, 100.0)
    MOVED_NOTE = (310.0, 300.0, 410.0, 350.0)
    PASTED_NOTE = (100.0, 100.0, 200.0, 200.0)
    OVERLAY = (15.0, 20.0, 110.0, 220.0)
    OVERLAY_CORNERS = (15.0, 20.0, 125.0, 240.0)

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def _sessions(self, journal=False):
        folder = None
        if journal:
            folder = Path(tempfile.mkdtemp(dir=self.folder))
        sessions = _TwoSessions(folder)
        self.addCleanup(sessions.close)
        return sessions

    def _edits(self):
        def takeoff(sessions):
            return sessions.stored("BidTakeoffs", _TAKEOFF)

        return {
            "move takeoff": (
                lambda s, c: s.move_takeoff(c, self.MOVED_TAKEOFF),
                ((takeoff, self.MOVED_TAKEOFF),),
            ),
            "move note": (
                lambda s, c: s.move_note(c, self.MOVED_NOTE),
                ((lambda s: s.stored("BidTexts", _NOTE), self.MOVED_NOTE),),
            ),
            "curve": (
                lambda s, c: s.curve(c, self.MOVED_TAKEOFF),
                ((takeoff, self.MOVED_TAKEOFF),),
            ),
            "place": (
                lambda s, c: s.place(c, self.MOVED_TAKEOFF),
                (
                    (
                        lambda s: s.stored("BidTakeoffs", s.newest("BidTakeoffs")),
                        self.MOVED_TAKEOFF,
                    ),
                ),
            ),
            "paste": (
                lambda s, c: s.paste(c, self.MOVED_TAKEOFF, self.PASTED_NOTE),
                (
                    (
                        lambda s: s.stored("BidTakeoffs", s.newest("BidTakeoffs")),
                        self.MOVED_TAKEOFF,
                    ),
                    (
                        lambda s: s.stored("BidTexts", s.newest("BidTexts")),
                        self.PASTED_NOTE,
                    ),
                ),
            ),
        }

    def _assert_on_paper(self, sessions, stored, paper):
        factor1, factor2 = sessions.stored_scale()
        on_paper = [value * factor1 / factor2 for value in stored]
        self.assertEqual(len(on_paper), len(paper))
        for actual, expected in zip(on_paper, paper, strict=True):
            self.assertAlmostEqual(actual, expected, places=6)

    def _assert_saved_where_drawn(self, sessions, name, answers):
        self.assertEqual(
            [item.outcome_status for item in answers][-1:],
            [MutationOutcomeStatus.COMMITTED],
        )
        for read, paper in self._edits()[name][1]:
            self._assert_on_paper(sessions, read(sessions), paper)

    def test_an_edit_keeps_its_place_whichever_session_scales_before_it_is_saved(self):
        def own_scale_waits(sessions, edit):
            sessions.set_scale(sessions.a, _HALF)
            answers = edit(sessions, sessions.a)
            sessions.rounds()
            return answers

        def edit_waits_for_own_scale(sessions, edit):
            answers = edit(sessions, sessions.a)
            sessions.set_scale(sessions.a, _HALF)
            sessions.rounds()
            return answers

        def own_scale_is_shown(sessions, edit):
            sessions.set_scale(sessions.a, _HALF)
            sessions.rounds()
            self.assertEqual(sessions.shown_ratio(sessions.a), 2.0)
            answers = edit(sessions, sessions.a)
            sessions.rounds()
            return answers

        def other_scale_is_not_seen_yet(sessions, edit):
            sessions.set_scale(sessions.b, _HALF)
            sessions.rounds(6, skip=(sessions.a,))
            self.assertEqual(sessions.shown_ratio(sessions.a), 1.0)
            answers = edit(sessions, sessions.a)
            sessions.rounds()
            return answers

        def other_scale_changed_twice(sessions, edit):
            for scale in (_HALF, _QUARTER):
                sessions.set_scale(sessions.b, scale)
                sessions.rounds(5, skip=(sessions.a,))
            answers = edit(sessions, sessions.a)
            sessions.rounds()
            return answers

        def other_scale_changed_back(sessions, edit):
            for scale in (_HALF, _FULL):
                sessions.set_scale(sessions.b, scale)
                sessions.rounds(5, skip=(sessions.a,))
            answers = edit(sessions, sessions.a)
            sessions.rounds()
            return answers

        def kept_through_a_drop(sessions, edit):
            sessions.lose_connection(sessions.a, 20)
            answers = edit(sessions, sessions.a)
            sessions.set_scale(sessions.b, _HALF)
            sessions.rounds(40)
            return answers

        for scenario in (
            own_scale_waits,
            edit_waits_for_own_scale,
            own_scale_is_shown,
            other_scale_is_not_seen_yet,
            other_scale_changed_twice,
            other_scale_changed_back,
            kept_through_a_drop,
        ):
            for name, (edit, _reads) in self._edits().items():
                with self.subTest(scenario=scenario.__name__, edit=name):
                    sessions = self._sessions()
                    answers = scenario(sessions, edit)
                    self._assert_saved_where_drawn(sessions, name, answers)

    def test_both_sessions_show_the_notes_at_the_new_scale(self):
        sessions = self._sessions()
        sessions.set_scale(sessions.a, _HALF)
        sessions.rounds()
        for client in (sessions.a, sessions.b):
            with self.subTest(client=client.name):
                (note,) = client.data.get_all_annotations()
                self.assertEqual(list(note.position), [value * 2 for value in _NOTE_AT])
                self.assertEqual(
                    list(client.data.get_takeoff(_TAKEOFF).position),
                    [value * 2 for value in _TAKEOFF_AT],
                )

    def test_only_the_items_of_the_scaled_page_are_converted(self):
        sessions = self._sessions()
        sessions.set_scale(sessions.b, _HALF)
        sessions.rounds(6, skip=(sessions.a,))
        answers = sessions.geometry(
            sessions.a,
            takeoffs=[
                (_TAKEOFF, self.MOVED_TAKEOFF, _PAGE),
                (_OTHER_TAKEOFF, self.MOVED_TAKEOFF, _OTHER_PAGE),
            ],
            notes=[(_NOTE, self.MOVED_NOTE)],
            pages=(_PAGE, _OTHER_PAGE),
        )
        sessions.rounds()
        self._assert_saved_where_drawn(sessions, "move takeoff", answers)
        self._assert_saved_where_drawn(sessions, "move note", answers)
        self.assertEqual(
            sessions.stored("BidTakeoffs", _OTHER_TAKEOFF), list(self.MOVED_TAKEOFF)
        )

    def test_an_overlay_follows_the_own_scale_and_is_refused_after_another_one(self):
        sessions = self._sessions()
        sessions.set_scale(sessions.a, _HALF)
        answers = sessions.place_overlay(sessions.a, self.OVERLAY)
        sessions.rounds()
        self.assertEqual(answers[-1].outcome_status, MutationOutcomeStatus.COMMITTED)
        self._assert_on_paper(sessions, sessions.stored_overlay(), self.OVERLAY_CORNERS)

        sessions = self._sessions()
        sessions.set_scale(sessions.b, _HALF)
        sessions.rounds(6, skip=(sessions.a,))
        answers = sessions.place_overlay(sessions.a, self.OVERLAY)
        sessions.rounds()
        self.assertEqual(answers[-1].outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(sessions.stored_overlay(), [20.0, 40.0, 220.0, 440.0])

    def test_a_note_follows_a_scale_another_program_stored_in_access(self):
        tail = [0.5, 12.0]
        for name in ("moved", "placed"):
            with self.subTest(note=name):
                sessions = self._sessions()
                client = sessions.a
                client.service.uses_sql_collaboration_mutations = lambda _path: False
                annotations = sessions.annotation_writes(client)
                client.service._save_page_scale.execute(
                    client.database_id, _PAGE, *_HALF
                )
                self.assertEqual(sessions.stored_scale(), _HALF)
                self.assertEqual(sessions.shown_ratio(client), 1.0)
                position = [*self.MOVED_NOTE, *tail]
                if name == "moved":
                    uid = _NOTE
                    self.assertTrue(
                        annotations.save_annotation_positions(
                            client.database_id, [(uid, "text", position)], False
                        )
                    )
                else:
                    (uid,) = annotations.insert_annotations(
                        client.database_id,
                        str(BID),
                        [
                            InsertAnnotationSpec(
                                page_uid=_PAGE,
                                annotation_type="text",
                                position=position,
                                color="#000000",
                                width=1,
                                properties={"Name": "placed"},
                                layer_uid=_LAYER,
                            )
                        ],
                        publish_database_refreshed_after_write=False,
                    )
                self.assertEqual(
                    sessions.stored("BidTexts", uid),
                    [*(value * 2 for value in self.MOVED_NOTE), *tail],
                )

    def test_a_kept_overlay_is_sent_after_a_restart_at_the_own_new_scale(self):
        sessions = self._sessions(journal=True)
        self._keep_and_restart(
            sessions, lambda s, c: s.place_overlay(c, self.OVERLAY), "own"
        )
        self.assertEqual(sessions.a.not_sent, [])
        self.assertEqual(sessions.stored_scale(), _HALF)
        self._assert_on_paper(sessions, sessions.stored_overlay(), self.OVERLAY_CORNERS)

    def test_a_kept_edit_is_sent_after_a_restart_at_the_scale_stored_then(self):
        for scaled_by in ("own", "other"):
            for name in ("move takeoff", "move note", "curve"):
                edit, reads = self._edits()[name]
                with self.subTest(scaled_by=scaled_by, edit=name):
                    sessions = self._sessions(journal=True)
                    self._keep_and_restart(sessions, edit, scaled_by)
                    self.assertEqual(sessions.a.not_sent, [])
                    self.assertEqual(sessions.stored_scale(), _HALF)
                    for read, paper in reads:
                        self._assert_on_paper(sessions, read(sessions), paper)

    def _keep_and_restart(self, sessions, edit, scaled_by, change_file=None):
        sessions.lose_connection(sessions.a, 60)
        if scaled_by == "own":
            sessions.set_scale(sessions.a, _HALF)
        edit(sessions, sessions.a)
        sessions.rounds(1, skip=(sessions.b,))
        if scaled_by == "other":
            sessions.set_scale(sessions.b, _HALF)
            sessions.rounds(4, skip=(sessions.a,))
        if change_file is not None:
            (path,) = sessions.journal_folder.glob("*.json")
            kept = json.loads(path.read_text(encoding="utf-8"))
            for change in kept["changes"]:
                change_file(change["payload"])
            path.write_text(json.dumps(kept), encoding="utf-8")
        sessions.restart_a()
        sessions.rounds(25)

    def test_an_old_journal_sends_only_what_carries_no_position(self):
        def forget_scale(payload):
            self.assertTrue(payload.pop("page_scales"))

        for name in ("move takeoff", "move note", "curve"):
            with self.subTest(edit=name):
                sessions = self._sessions(journal=True)
                self._keep_and_restart(
                    sessions, self._edits()[name][0], "other", forget_scale
                )
                self.assertEqual(
                    sessions.a.not_sent,
                    ["takeoff_properties" if name == "curve" else "plan_geometry"],
                )
                self._assert_on_paper(
                    sessions, sessions.stored("BidTakeoffs", _TAKEOFF), _TAKEOFF_AT
                )
                self._assert_on_paper(
                    sessions, sessions.stored("BidTexts", _NOTE), _NOTE_AT
                )

    def test_random_edits_of_two_sessions_end_where_they_were_drawn(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                self._run_random_edits(NonCryptographicRandom(seed))

    def _run_random_edits(self, chance):
        sessions = self._sessions()
        drawn = {"takeoff": [], "note": []}
        moves = {"takeoff": sessions.move_takeoff, "note": sessions.move_note}
        for _step in range(14):
            action = chance.choice(
                ("takeoff", "note", "curve", "scale", "scale", "wait", "drop")
            )
            client = chance.choice((sessions.a, sessions.b))
            left, top = (float(chance.randrange(1, 400)) for _ in range(2))
            paper = [left, top, left + 100.0, top + 50.0]
            if action in moves:
                editor = sessions.a if action == "takeoff" else sessions.b
                drawn[action].append((moves[action](editor, paper), paper))
            elif action == "curve":
                drawn["takeoff"].append((sessions.curve(sessions.a, paper), paper))
            elif action == "scale":
                sessions.set_scale(
                    client, chance.choice((_FULL, _HALF, _QUARTER, (0.25, 12.0)))
                )
            elif action == "drop":
                client.store.go_offline(chance.randrange(1, 8))
            for _ in range(chance.randrange(3)):
                skipped = chance.choice(((), (sessions.a,), (sessions.b,)))
                sessions.rounds(1, skip=skipped)
        sessions.rounds(60)
        for name, table, uid, start in (
            ("takeoff", "BidTakeoffs", _TAKEOFF, _TAKEOFF_AT),
            ("note", "BidTexts", _NOTE, _NOTE_AT),
        ):
            saved = [start]
            for answers, paper in drawn[name]:
                self.assertTrue(answers)
                if answers[-1].outcome_status == MutationOutcomeStatus.COMMITTED:
                    saved.append(paper)
            self._assert_on_paper(sessions, sessions.stored(table, uid), saved[-1])
