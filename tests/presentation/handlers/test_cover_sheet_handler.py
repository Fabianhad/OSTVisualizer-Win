import datetime as dt
import importlib
import itertools
import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import (
    EditLeaseLoss,
)
from ost_visualizer.application.dtos.write_reload_result import WriteReloadResult
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.handlers.cover_sheet_handler import (
    CoverSheetHandler,
    CoverSheetHandlerServices,
)
from ost_visualizer.presentation.texts import (
    COVER_SHEET_HANDLER_MESSAGE_DO_YOU_WANT_TO_ADD_A,
    COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
    COVER_SHEET_HANDLER_TITLE_NEW_PROJECT,
    LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED,
)
from ost_visualizer.shared.texts import (
    COLLABORATION_DTOS_MESSAGE_THE_ACTIVE_BID_IS_LOCKED,
    FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)
from tests.helpers.raised import Raised

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets

from ost_visualizer.application.dtos.active_bid_locked_error import ActiveBidLockedError
from ost_visualizer.application.dtos.collaboration_dtos import (
    AuthoritativeMutationResult,
    ConcurrencyToken,
    EditLeaseHandle,
    EditLeaseResult,
    ExpectedResourceVersion,
    MutationOutcomeStatus,
    MutationRejectionReason,
    QueuedMutationResult,
    ResourceRef,
)
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ost_visualizer.domain.entities.cover_sheet import (
    CoverSheetFolder,
    CoverSheetPage,
    JobStatus,
)
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.dialogs.cover_sheet.context import CoverSheetContext
from ost_visualizer.presentation.dialogs.cover_sheet.dialog import (
    CoverSheetDialogSources,
)
from ost_visualizer.presentation.services.modal_edit_lease_session import (
    ModalEditLeaseSession,
)
from ost_visualizer.presentation.utils.messagebox import DB_LOCKED_HINT
from tests.helpers.uncertain_save import RecordedSaves
from tests.helpers.workspace_state import (
    make_workspace_state_model,
)
from tests.presentation.dialogs.cover_sheet.path_support import (
    _app as _path_support__app,
    _cover_sheet_data as _path_support__cover_sheet_data,
    _FakeCoverSheetDialog as _path_support__FakeCoverSheetDialog,
    _FakeIconProvider as _path_support__FakeIconProvider,
)


def _unexpected_modal_call_patch(name) -> AssertionError:
    return AssertionError(
        f"unexpected modal call {name}: patch it in the test that expects it"
    )


def _queue_is_closed() -> RuntimeError:
    return RuntimeError("queue is closed")


def _sql_cover_sheet_reads_must_use() -> AssertionError:
    return AssertionError("SQL cover-sheet reads must use hydrated state")


def _denied_lease_has_no_handle() -> AssertionError:
    return AssertionError("a denied lease has no handle to release")


class CoverSheetContentReadFailureTests(unittest.TestCase):
    @staticmethod
    def _handler(window, read_service, selected_bid_ref, *, allowed=True):
        return CoverSheetHandler(
            window=window,
            icon_provider=object(),
            services=CoverSheetHandlerServices(
                project_data_service=object(),
                project_read_service=read_service,
                project_write_service=SimpleNamespace(
                    uses_sql_collaboration_mutations=lambda _file_path: False
                ),
                infrastructure_provider=object(),
                event_bus=object(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: selected_bid_ref
                ),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: allowed),
                deferred_persistence_manager=object(),
                workspace_state_model=object(),
            ),
        )

    def test_cover_sheet_stops_when_content_verification_is_unavailable(self):
        window = object()
        read_service = SimpleNamespace(
            get_cover_sheet_data=lambda _file_path, _bid_uid: (
                _path_support__cover_sheet_data()
            ),
            get_employee_uids_in_use=lambda _file_path: set(),
            get_pages_with_takeoffs=lambda _file_path, _bid_uid: set(),
            get_pages_with_delete_content=lambda _file_path, _bid_uid: None,
        )
        handler = self._handler(window, read_service, BidRef("project.mdb", "bid-1"))
        with (
            patch(
                "ost_visualizer.presentation.handlers.cover_sheet_handler.show_error"
            ) as critical,
            patch(
                "ost_visualizer.presentation.handlers.cover_sheet_handler.CoverSheetDialog",
                side_effect=AssertionError("dialog must not open"),
            ) as dialog_class,
        ):
            handler.open_cover_sheet()
        critical.assert_called_once_with(
            window,
            "Cover Sheet",
            f"Failed to verify page contents. {DB_LOCKED_HINT}",
        )
        dialog_class.assert_not_called()

    def test_cover_sheet_stops_when_cover_sheet_data_is_unavailable(self):
        window = object()
        read_service = SimpleNamespace(
            get_cover_sheet_data=lambda _file_path, _bid_uid: None,
            get_pages_with_takeoffs=lambda *_args: self.fail(
                "page contents must not be read without cover sheet data"
            ),
            get_pages_with_delete_content=lambda *_args: self.fail(
                "page contents must not be read without cover sheet data"
            ),
        )
        handler = self._handler(window, read_service, BidRef("project.mdb", "bid-1"))
        with (
            patch(
                "ost_visualizer.presentation.handlers.cover_sheet_handler.show_error"
            ) as critical,
            patch(
                "ost_visualizer.presentation.handlers.cover_sheet_handler.CoverSheetDialog",
                side_effect=AssertionError("dialog must not open"),
            ) as dialog_class,
        ):
            handler.open_cover_sheet()
        critical.assert_called_once_with(
            window,
            "Cover Sheet",
            f"Failed to load cover sheet data. {DB_LOCKED_HINT}",
        )
        dialog_class.assert_not_called()

    def test_one_message_names_every_list_the_cover_sheet_could_not_read(self):
        pages = "The pages could not be read."
        statuses = "The job statuses could not be read."
        employees = "The employees could not be read."
        module = "ost_visualizer.presentation.handlers.cover_sheet_handler."
        for families, message in (
            ({"pages"}, pages),
            ({"job_statuses"}, statuses),
            ({"employees"}, employees),
            (
                {"employees", "pages", "job_statuses"},
                f"{pages}\n{statuses}\n{employees}",
            ),
        ):
            with self.subTest(families):
                window = object()
                data = replace(
                    _path_support__cover_sheet_data(),
                    unread_families=frozenset(families),
                )
                handler = self._handler(
                    window,
                    SimpleNamespace(get_cover_sheet_data=lambda *_ids, data=data: data),
                    BidRef("project.mdb", "bid-1"),
                )
                with (
                    patch(module + "show_error") as critical,
                    patch(module + "CoverSheetDialog") as dialog_class,
                ):
                    handler.open_cover_sheet()
                critical.assert_called_once_with(window, "Cover Sheet", message)
                dialog_class.assert_not_called()

    def test_cover_sheet_does_nothing_when_denied_or_without_selected_bid(self):
        read_service = SimpleNamespace(
            get_cover_sheet_data=lambda *_args: self.fail("must not read data")
        )
        cases = (
            ("denied", BidRef("project.mdb", "bid-1"), False),
            ("no selected bid", None, True),
        )
        for label, selected_bid_ref, allowed in cases:
            with self.subTest(label):
                handler = self._handler(
                    object(), read_service, selected_bid_ref, allowed=allowed
                )
                with (
                    patch(
                        "ost_visualizer.presentation.handlers.cover_sheet_handler"
                        ".show_error"
                    ) as critical,
                    patch(
                        "ost_visualizer.presentation.handlers.cover_sheet_handler"
                        ".CoverSheetDialog",
                        side_effect=AssertionError("dialog must not open"),
                    ),
                ):
                    handler.open_cover_sheet()
                critical.assert_not_called()


class CoverSheetHandlerCoverSheetPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def tearDown(self):
        self.app.processEvents()

    @staticmethod
    def _expected_blank_page_updates(data, *, sheet_no):
        return {
            "pages": [
                {
                    "uid": None,
                    "folder_uid": None,
                    "sheet_no": sheet_no,
                    "name": "",
                    "width": data.page_width,
                    "height": data.page_height,
                    "scale_factor1": data.scale_factor1,
                    "scale_factor2": data.scale_factor2,
                    "show_mode": 0,
                    "index": 1,
                    "multi_page_count": 0,
                    "image_path": "",
                    "overlay_path": "",
                }
            ],
        }

    def test_cover_sheet_async_save_waits_for_recovered_terminal_result(self):
        queued = {}
        completions = []
        errors = []

        class WriteService:
            @staticmethod
            def queue_cover_sheet_save(database_id, bid_uid, updates, callback):
                queued.update(
                    database_id=database_id,
                    bid_uid=bid_uid,
                    updates=updates,
                    callback=callback,
                )
                return 1

        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler.window = None
        handler._write_service = WriteService()
        handler._ui_event_coordinator = SimpleNamespace(
            present_queued_mutation_error=lambda database_id, title, result: (
                errors.append((database_id, title, result))
            )
        )
        self.assertTrue(
            handler._save_cover_sheet_async(
                BidRef("database", "7"),
                {"notes": "updated"},
                completions.append,
            )
        )
        self.assertEqual(
            (queued["database_id"], queued["bid_uid"], queued["updates"]),
            ("database", "7", {"notes": "updated"}),
        )
        for status in (
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        ):
            queued["callback"](
                QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id="00000000-0000-0000-0000-000000000001",
                    outcome_status=status,
                    commit_attempted=True,
                )
            )
        self.assertEqual(completions, [])
        self.assertEqual(errors, [])
        queued["callback"](
            QueuedMutationResult(
                database_id="database",
                runtime_generation=1,
                operation_id="00000000-0000-0000-0000-000000000001",
                outcome_status=MutationOutcomeStatus.COMMITTED,
                commit_attempted=True,
            )
        )
        self.assertEqual(completions, [True])
        self.assertEqual(errors, [])

    def test_cover_sheet_async_save_reports_each_terminal_failure_once(self):
        for status in (
            MutationOutcomeStatus.REJECTED,
            MutationOutcomeStatus.CONFLICT,
            MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
            MutationOutcomeStatus.CANCELLED_BEFORE_START,
        ):
            with self.subTest(status=status):
                queued = {}
                completions = []
                errors = []

                class WriteService:
                    @staticmethod
                    def queue_cover_sheet_save(
                        database_id, bid_uid, updates, callback, *, queued=queued
                    ):
                        queued["callback"] = callback
                        return 1

                handler = CoverSheetHandler.__new__(CoverSheetHandler)
                handler.window = None
                handler._write_service = WriteService()
                handler._ui_event_coordinator = SimpleNamespace(
                    present_queued_mutation_error=lambda database_id, title, result, *, errors=errors: (
                        errors.append((database_id, title, result.outcome_status))
                    )
                )
                self.assertTrue(
                    handler._save_cover_sheet_async(
                        BidRef("database", "7"), {}, completions.append
                    )
                )
                queued["callback"](
                    QueuedMutationResult(
                        database_id="database",
                        runtime_generation=1,
                        operation_id="00000000-0000-0000-0000-000000000001",
                        outcome_status=status,
                    )
                )
                self.assertEqual(completions, [False])
                self.assertEqual(errors, [("database", "Cover Sheet", status)])

    def test_cover_sheet_async_save_reports_queue_rejection_without_completion(self):
        completions = []

        class WriteService:
            @staticmethod
            def queue_cover_sheet_save(database_id, bid_uid, updates, callback):
                raise _queue_is_closed()

        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler.window = object()
        handler._write_service = WriteService()
        with patch(
            "ost_visualizer.presentation.handlers.cover_sheet_handler.show_error"
        ) as critical:
            started = handler._save_cover_sheet_async(
                BidRef("database", "7"), {}, completions.append
            )
        self.assertFalse(started)
        self.assertEqual(completions, [])
        critical.assert_called_once_with(
            handler.window,
            "Cover Sheet",
            SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
            Raised("RuntimeError", "queue is closed"),
        )

    def test_sql_add_blank_page_uses_hydrated_cover_sheet_without_qt_thread_read(self):
        queued = []
        data = _path_support__cover_sheet_data()

        class ProjectData:
            @staticmethod
            def is_current_bid_locked():
                return False

            @staticmethod
            def get_cover_sheet_snapshot(database_id, bid_uid):
                self.assertEqual((database_id, bid_uid), ("sql-database", "7"))
                return data

        class ReadService:
            @staticmethod
            def get_cover_sheet_data(*_args):
                raise _sql_cover_sheet_reads_must_use()

        class WriteService:
            @staticmethod
            def uses_sql_collaboration_mutations(_database_id):
                return True

            @staticmethod
            def queue_cover_sheet_save(database_id, bid_uid, updates, callback):
                queued.append((database_id, bid_uid, updates, callback))
                return 1

        handler = CoverSheetHandler(
            window=object(),
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=ProjectData(),
                project_read_service=ReadService(),
                project_write_service=WriteService(),
                infrastructure_provider=SimpleNamespace(),
                event_bus=SimpleNamespace(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef("sql-database", "7")
                ),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=SimpleNamespace(),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        with mock.patch.object(module, "confirm", return_value=True):
            self.assertTrue(handler.add_blank_page_from_takeoff_tab())
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0][:2], ("sql-database", "7"))
        self.assertEqual(
            queued[0][2],
            self._expected_blank_page_updates(data, sheet_no="00001"),
        )

    def test_mdb_add_blank_page_uses_cover_sheet_save_workflow(self):
        saved = []
        data = _path_support__cover_sheet_data()
        data.job_status_uid = ""
        data.estimator_uid = ""
        data.bid_date = ""
        data.bid_no = ""

        class ProjectData:
            @staticmethod
            def is_current_bid_locked():
                return False

        class ReadService:
            @staticmethod
            def get_cover_sheet_data(database_id, bid_uid):
                self.assertEqual((database_id, bid_uid), ("bid.mdb", "7"))
                return data

        class WriteService:
            @staticmethod
            def uses_sql_collaboration_mutations(_database_id):
                return False

            @staticmethod
            def save_cover_sheet_result(database_id, bid_uid, updates):
                saved.append((database_id, bid_uid, updates))
                return WriteReloadResult(write_success=True, reload_success=True)

        handler = CoverSheetHandler(
            window=object(),
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=ProjectData(),
                project_read_service=ReadService(),
                project_write_service=WriteService(),
                infrastructure_provider=SimpleNamespace(),
                event_bus=SimpleNamespace(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef("bid.mdb", "7")
                ),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=SimpleNamespace(
                    flush_for_file=lambda _database_id: True
                ),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        handler.set_ui_event_coordinator(RecordedSaves())
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        with mock.patch.object(module, "confirm", return_value=True):
            self.assertTrue(handler.add_blank_page_from_takeoff_tab())
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0][:2], ("bid.mdb", "7"))
        self.assertEqual(
            saved[0][2],
            self._expected_blank_page_updates(data, sheet_no="00001"),
        )

    def test_add_blank_page_numbers_after_highest_numeric_sheet_in_nested_folders(
        self,
    ):
        saved = []
        data = _path_support__cover_sheet_data()
        template = data.pages_without_folder[0]

        def page(uid, sheet_no):
            return CoverSheetPage(
                uid=uid,
                sheet_no=sheet_no,
                name=uid,
                width=template.width,
                height=template.height,
                scale_factor1=template.scale_factor1,
                scale_factor2=template.scale_factor2,
                image_path="",
                overlay_image_path="",
                index=1,
                show_mode=0,
            )

        data.pages_without_folder = [page("root", "00003"), page("note", "A-101")]
        data.folders = {
            "f1": CoverSheetFolder(
                uid="f1",
                name="Folder",
                pages=[page("in-folder", " 00011 ")],
                subfolders={
                    "f2": CoverSheetFolder(
                        uid="f2", name="Nested", pages=[page("nested", "00007")]
                    )
                },
            )
        }

        class WriteService:
            @staticmethod
            def uses_sql_collaboration_mutations(_database_id):
                return False

            @staticmethod
            def save_cover_sheet_result(database_id, bid_uid, updates):
                saved.append(updates)
                return WriteReloadResult(write_success=True, reload_success=True)

        handler = CoverSheetHandler(
            window=object(),
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=SimpleNamespace(
                    is_current_bid_locked=lambda: False
                ),
                project_read_service=SimpleNamespace(
                    get_cover_sheet_data=lambda _database_id, _bid_uid: data
                ),
                project_write_service=WriteService(),
                infrastructure_provider=SimpleNamespace(),
                event_bus=SimpleNamespace(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef("bid.mdb", "7")
                ),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=SimpleNamespace(
                    flush_for_file=lambda _database_id: True
                ),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        handler.set_ui_event_coordinator(RecordedSaves())
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        with mock.patch.object(module, "confirm", return_value=True):
            self.assertTrue(handler.add_blank_page_from_takeoff_tab())
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["pages"][0]["sheet_no"], "00012")

    def test_add_blank_page_declines_without_saving_for_locked_bid_or_unconfirmed(
        self,
    ):
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        for label, locked, confirmed, allowed in (
            ("locked bid", True, True, True),
            ("not confirmed", False, False, True),
            ("denied", False, True, False),
        ):
            with self.subTest(label):
                handler = CoverSheetHandler(
                    window=object(),
                    icon_provider=_path_support__FakeIconProvider(),
                    services=CoverSheetHandlerServices(
                        project_data_service=SimpleNamespace(
                            is_current_bid_locked=lambda locked=locked: locked
                        ),
                        project_read_service=SimpleNamespace(
                            get_cover_sheet_data=lambda *_args: self.fail("no read")
                        ),
                        project_write_service=SimpleNamespace(
                            uses_sql_collaboration_mutations=lambda _id: self.fail(
                                "no save"
                            )
                        ),
                        infrastructure_provider=SimpleNamespace(),
                        event_bus=SimpleNamespace(),
                        ui_state_manager=SimpleNamespace(
                            get_selected_bid_ref=lambda: BidRef("bid.mdb", "7")
                        ),
                        ui_access_manager=SimpleNamespace(
                            is_allowed=lambda _feature, allowed=allowed: allowed
                        ),
                        deferred_persistence_manager=SimpleNamespace(),
                        workspace_state_model=make_workspace_state_model(),
                    ),
                )
                with (
                    mock.patch.object(module, "confirm", return_value=confirmed),
                    mock.patch.object(module, "show_error") as critical,
                ):
                    self.assertIs(handler.add_blank_page_from_takeoff_tab(), False)
                critical.assert_not_called()

    def test_mdb_add_blank_page_reports_save_failure(self):
        for error in (None, RuntimeError("driver text")):
            with self.subTest(error=error):
                self._check_failed_blank_page(error)

    def _check_failed_blank_page(self, error):
        data = _path_support__cover_sheet_data()
        window = object()

        class WriteService:
            @staticmethod
            def uses_sql_collaboration_mutations(_database_id):
                return False

            @staticmethod
            def save_cover_sheet_result(database_id, bid_uid, updates):
                if error is not None:
                    raise error
                return WriteReloadResult()

        handler = CoverSheetHandler(
            window=window,
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=SimpleNamespace(
                    is_current_bid_locked=lambda: False
                ),
                project_read_service=SimpleNamespace(
                    get_cover_sheet_data=lambda _database_id, _bid_uid: data
                ),
                project_write_service=WriteService(),
                infrastructure_provider=SimpleNamespace(),
                event_bus=SimpleNamespace(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef("bid.mdb", "7")
                ),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=SimpleNamespace(
                    flush_for_file=lambda _database_id: True
                ),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        handler.set_ui_event_coordinator(RecordedSaves())
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        with (
            mock.patch.object(module, "confirm", return_value=True),
            mock.patch.object(module, "show_error") as critical,
        ):
            self.assertIs(handler.add_blank_page_from_takeoff_tab(), False)
        critical.assert_called_once_with(
            window,
            COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
            f"Failed to add page. {DB_LOCKED_HINT}",
            *([error] if error is not None else []),
        )

    def test_mdb_blank_page_stored_without_a_refresh_counts_as_added(self):
        shown = []
        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler.set_ui_event_coordinator(RecordedSaves())
        module = "ost_visualizer.presentation.handlers.cover_sheet_handler"
        with patch(
            f"{module}.show_warning", side_effect=lambda *args: shown.append(args)
        ):
            self.assertIs(
                handler._save_or_report(
                    "project.mdb",
                    lambda: WriteReloadResult(write_success=True),
                    COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
                    "Failed to add page. {db_locked_hint}",
                    "window",
                ),
                True,
            )
        self.assertEqual([args[:2] for args in shown], [("window", "Refresh Error")])

    def test_unlocked_sql_cover_sheet_invokes_async_save_instead_of_returning_it(self):
        queued = []
        callback_results = []
        nested_results = []
        requested_leases = []
        released_leases = []
        data = _path_support__cover_sheet_data()
        data.job_statuses = [SimpleNamespace(uid="status-1")]
        data.employees = [SimpleNamespace(uid="employee-1")]
        data.pay_classes = [SimpleNamespace(uid="pay-class-1")]

        class ProjectData:
            @staticmethod
            def get_cover_sheet_snapshot(_database_id, _bid_uid):
                return data

            @staticmethod
            def get_job_status_snapshot(_database_id):
                return data.job_statuses

            @staticmethod
            def get_employee_snapshot(_database_id):
                return data.employees

            @staticmethod
            def get_pay_class_snapshot(_database_id):
                return data.pay_classes

            @staticmethod
            def get_used_job_status_uids(_database_id):
                return set()

            @staticmethod
            def get_used_employee_uids(_database_id):
                return set()

            @staticmethod
            def get_bid_area_snapshot():
                return []

            @staticmethod
            def get_all_pages():
                return []

            @staticmethod
            def get_page_delete_content_snapshot(_database_id, _bid_uid):
                return set()

            @staticmethod
            def is_current_bid_locked():
                return False

            @staticmethod
            def get_assigned_area_uids_with_stored_takeoff():
                return set()

        class WriteService:
            @staticmethod
            def uses_sql_collaboration_mutations(_database_id):
                return True

            @staticmethod
            def edit_versions(_database_id, _resources):
                return ()

            @staticmethod
            def queue_cover_sheet_save(
                database_id,
                bid_uid,
                updates,
                callback,
                *,
                edit_lease_handle,
            ):
                queued.append(
                    (database_id, bid_uid, updates, callback, edit_lease_handle)
                )
                callback(
                    QueuedMutationResult(
                        database_id=database_id,
                        runtime_generation=1,
                        operation_id="49350e91-a3b8-42fa-b6f4-9a30dd997516",
                        outcome_status=MutationOutcomeStatus.COMMITTED,
                        authoritative_result=AuthoritativeMutationResult(),
                    )
                )
                return 1

            @staticmethod
            def queue_job_statuses_save(
                database_id,
                changes,
                callback,
                *,
                edit_lease_handle,
            ):
                queued.append((database_id, None, changes, callback, edit_lease_handle))
                callback(
                    QueuedMutationResult(
                        database_id=database_id,
                        runtime_generation=1,
                        operation_id="28ff5cd9-3cdb-4af0-9d6a-6ea5097ea887",
                        outcome_status=MutationOutcomeStatus.COMMITTED,
                        authoritative_result=AuthoritativeMutationResult(
                            affected_families=("job_statuses",)
                        ),
                    )
                )
                return 1

        class FakeDialog(_path_support__FakeCoverSheetDialog):
            pass

        handler = CoverSheetHandler(
            window=object(),
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=ProjectData(),
                project_read_service=SimpleNamespace(),
                project_write_service=WriteService(),
                infrastructure_provider=SimpleNamespace(
                    get_pdf_page_sizes=lambda _path: []
                ),
                event_bus=EventBus(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef("sql-database", "7")
                ),
                ui_access_manager=SimpleNamespace(
                    is_allowed=lambda _feature: True,
                    has_license=lambda: True,
                ),
                deferred_persistence_manager=SimpleNamespace(),
                workspace_state_model=make_workspace_state_model(),
            ),
        )

        class LeaseCoordinator:
            @staticmethod
            def request_collaboration_edit(
                database_id,
                resources,
                callback,
                *,
                dependency_resources=(),
                operation_id="",
                owning_surface="desktop",
            ):
                handle = EditLeaseHandle(
                    database_id=database_id,
                    draft_id=f"draft-{len(requested_leases) + 1}",
                    runtime_generation=1,
                    operation_id=operation_id,
                    owning_surface=owning_surface,
                    resources=resources,
                    dependency_resources=dependency_resources,
                )
                requested_leases.append(handle)
                callback(EditLeaseResult(True, handle=handle))

            @staticmethod
            def end_collaboration_edit(handle):
                released_leases.append(handle)

        handler.set_ui_event_coordinator(LeaseCoordinator())
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        def execute_dialog(dialog, _event_bus):
            nested_save = dialog.async_save_functions["save_job_statuses_async_fn"]
            callback_results.append(
                nested_save(
                    {
                        "new": [],
                        "updated": [],
                        "deleted_uids": ["status-1"],
                    },
                    lambda success, mapping: nested_results.append((success, mapping)),
                )
            )
            callback_results.append(
                dialog.save_async({"notes": "Updated"}, lambda _success: None)
            )
            return QtWidgets.QDialog.DialogCode.Rejected

        with (
            mock.patch.object(module, "CoverSheetDialog", FakeDialog),
            mock.patch.object(
                module, "exec_with_ost_blocking", side_effect=execute_dialog
            ),
        ):
            handler.open_cover_sheet()
        self.assertEqual(callback_results, [True, True])
        self.assertEqual(nested_results, [(True, {})])
        self.assertEqual(len(queued), 2)
        self.assertEqual(queued[1][:3], ("sql-database", "7", {"notes": "Updated"}))
        # Both saves borrow the one lease the dialog holds; closing ends it once.
        self.assertEqual(len(requested_leases), 1)
        self.assertIs(queued[0][4], requested_leases[0])
        self.assertIs(queued[1][4], requested_leases[0])
        self.assertEqual(released_leases, [requested_leases[0]])
        self.assertIn(
            "cover_sheet",
            {resource.resource_type for resource in requested_leases[0].resources},
        )
        self.assertEqual(
            queued[0][:3],
            (
                "sql-database",
                None,
                {"new": [], "updated": [], "deleted_uids": ["status-1"]},
            ),
        )
        initial_lease = requested_leases[0]
        self.assertEqual(initial_lease.database_id, "sql-database")
        self.assertEqual(initial_lease.operation_id, "CoverSheetDialog")
        self.assertEqual(
            {
                (resource.resource_type, resource.resource_id)
                for resource in initial_lease.resources
            },
            {
                ("cover_sheet", "7"),
                ("bid", "7"),
                ("job_statuses_collection", "database"),
                ("employees_collection", "database"),
                ("pay_classes_collection", "database"),
                ("areas_collection", "7"),
                *(("job_status", str(item.uid)) for item in data.job_statuses),
                *(("employee", str(item.uid)) for item in data.employees),
                *(("pay_class", str(item.uid)) for item in data.pay_classes),
            },
        )
        self.assertEqual(
            {
                (resource.resource_type, resource.resource_id)
                for resource in initial_lease.dependency_resources
            },
            {
                ("pages_collection", "7"),
                ("conditions_collection", "7"),
                ("takeoffs_collection", "7"),
                ("annotations_collection", "7"),
            },
        )
        self.assertTrue(FakeDialog.instance.deleted)

    def test_new_project_cover_sheet_lease_owns_target_and_nested_master_data(self):
        requested = []
        released = []

        class LeaseCoordinator:
            @staticmethod
            def request_collaboration_edit(
                database_id,
                resources,
                callback,
                *,
                dependency_resources=(),
                operation_id="",
                owning_surface="desktop",
            ):
                handle = EditLeaseHandle(
                    database_id=database_id,
                    draft_id="new-project-dialog",
                    runtime_generation=1,
                    operation_id=operation_id,
                    owning_surface=owning_surface,
                    resources=resources,
                    dependency_resources=dependency_resources,
                )
                requested.append(handle)
                callback(EditLeaseResult(True, handle=handle))

            @staticmethod
            def end_collaboration_edit(handle):
                released.append(handle)

        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler._ui_event_coordinator = LeaseCoordinator()
        handler._event_bus = EventBus()
        data = _path_support__cover_sheet_data()
        data.job_statuses = [SimpleNamespace(uid="status-1")]
        data.employees = [SimpleNamespace(uid="employee-1")]
        data.pay_classes = [SimpleNamespace(uid="pay-class-1")]
        session = handler.create_new_bid_lease_session(
            "sql-database", "project-1", data
        )
        session.request_initial(lambda result: self.assertTrue(result.granted))
        session.close()
        self.assertEqual(len(requested), 1)
        resource_keys = {
            (resource.resource_type, resource.resource_id)
            for resource in requested[0].resources
        }
        self.assertEqual(requested[0].database_id, "sql-database")
        self.assertEqual(requested[0].operation_id, "NewProjectCoverSheetDialog")
        self.assertEqual(
            resource_keys,
            {
                ("project_bids", "project-1"),
                ("job_statuses_collection", "database"),
                ("employees_collection", "database"),
                ("pay_classes_collection", "database"),
                ("job_status", "status-1"),
                ("employee", "employee-1"),
                ("pay_class", "pay-class-1"),
            },
        )
        self.assertEqual(
            set(requested[0].dependency_resources),
            {
                ResourceRef("default_layers_collection", "database"),
                ResourceRef("project", "project-1"),
            },
        )
        self.assertEqual(released, requested)

    def test_new_project_without_known_project_leases_orphan_bids_and_no_project_dependency(
        self,
    ):
        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler._ui_event_coordinator = SimpleNamespace()
        handler._event_bus = EventBus()
        data = _path_support__cover_sheet_data()
        requested = []
        handler._ui_event_coordinator.request_collaboration_edit = (
            lambda database_id, resources, callback, **kwargs: requested.append(
                (resources, kwargs["dependency_resources"])
            )
        )
        session = handler.create_new_bid_lease_session("sql-database", None, data)
        session.request_initial(lambda _result: None)
        session.close()
        resources, dependencies = requested[0]
        self.assertIn(ResourceRef("project_bids", "orphan"), resources)
        self.assertEqual(
            set(dependencies), {ResourceRef("default_layers_collection", "database")}
        )

    def test_new_project_lease_requires_collaboration_coordinator(self):
        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler._ui_event_coordinator = None
        handler._event_bus = EventBus()
        with self.assertRaises(RuntimeError):
            handler.create_new_bid_lease_session(
                "sql-database", "project-1", _path_support__cover_sheet_data()
            )

    def _open_mdb_cover_sheet(
        self, *, save_result, locked=False, accept=True, status_only=False
    ):
        saved = []
        status_updates = []
        locks = list(locked) if isinstance(locked, list) else [locked]
        updates = {"job_status_uid": "status-2"}
        if locked is not True and not status_only:
            updates["notes"] = "Updated"
        data = _path_support__cover_sheet_data()
        data.job_status_uid = "status-1"

        class WriteService:
            @staticmethod
            def uses_sql_collaboration_mutations(_database_id):
                return False

            @staticmethod
            def save_cover_sheet_result(database_id, bid_uid, updates):
                saved.append((database_id, bid_uid, updates))
                if isinstance(save_result, Exception):
                    raise save_result
                return save_result

            @staticmethod
            def save_bid_job_status_result(database_id, bid_uid, job_status_uid):
                status_updates.append((database_id, bid_uid, job_status_uid))
                if isinstance(save_result, Exception):
                    raise save_result
                return save_result

        class FakeDialog(_path_support__FakeCoverSheetDialog):
            @staticmethod
            def get_updates():
                return updates

        may_close = []

        def execute(dialog, _event_bus):
            if accept:
                may_close.append(dialog.save(dialog.get_updates()))

        handler = CoverSheetHandler(
            window=object(),
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=SimpleNamespace(
                    is_current_bid_locked=lambda: (
                        locks.pop(0) if len(locks) > 1 else locks[0]
                    ),
                    get_assigned_area_uids_with_stored_takeoff=set,
                    get_master_data_uids_in_use=lambda _id, _kind: set(),
                ),
                project_read_service=SimpleNamespace(
                    get_cover_sheet_data=lambda _database_id, _bid_uid: data,
                    get_pages_with_takeoffs=lambda _database_id, _bid_uid: set(),
                    get_pages_with_delete_content=lambda _database_id, _bid_uid: set(),
                ),
                project_write_service=WriteService(),
                infrastructure_provider=SimpleNamespace(
                    get_pdf_page_sizes=lambda _path: []
                ),
                event_bus=EventBus(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef("bid.mdb", "7")
                ),
                ui_access_manager=SimpleNamespace(
                    is_allowed=lambda _feature: True, has_license=lambda: True
                ),
                deferred_persistence_manager=SimpleNamespace(
                    flush_for_file=lambda _database_id: True
                ),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        handler.set_ui_event_coordinator(RecordedSaves())
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        with (
            mock.patch.object(module, "CoverSheetDialog", FakeDialog),
            mock.patch.object(module, "exec_with_ost_blocking", execute),
            mock.patch.object(module, "show_error") as critical,
            mock.patch.object(module, "show_warning") as warning,
        ):
            handler.open_cover_sheet()
        return SimpleNamespace(
            saved=saved,
            status_updates=status_updates,
            critical=critical,
            warning=warning,
            dialog=FakeDialog.instance,
            may_close=may_close,
        )

    def test_mdb_cover_sheet_saves_the_dialog_updates_before_it_closes(self):
        run = self._open_mdb_cover_sheet(
            save_result=WriteReloadResult(write_success=True, reload_success=True)
        )
        self.assertEqual(
            run.saved,
            [("bid.mdb", "7", {"job_status_uid": "status-2", "notes": "Updated"})],
        )
        self.assertEqual(run.may_close, [True])
        self.assertEqual(run.status_updates, [])
        run.critical.assert_not_called()
        run.warning.assert_not_called()
        self.assertTrue(run.dialog.deleted)

    def test_mdb_cover_sheet_rejected_saves_nothing(self):
        run = self._open_mdb_cover_sheet(
            save_result=WriteReloadResult(write_success=True, reload_success=True),
            accept=False,
        )
        self.assertEqual((run.saved, run.status_updates), ([], []))
        run.critical.assert_not_called()
        self.assertTrue(run.dialog.deleted)
        # The dialog reads the import naming option through the handler.
        self.assertEqual(run.dialog.pdf_page_naming_fn(), "extracted")

    MISSING_BID = (
        "Bids has no row for UID 7; the requested authoritative owner does not exist."
    )

    def test_mdb_cover_sheet_save_failure_is_reported_and_keeps_the_dialog(self):
        for reason, shown in (
            (None, DB_LOCKED_HINT),
            (self.MISSING_BID, self.MISSING_BID),
            ("[HY000] driver text (-1)", DB_LOCKED_HINT),
        ):
            with self.subTest(reason=reason):
                run = self._open_mdb_cover_sheet(
                    save_result=WriteReloadResult(failure_reason=reason)
                )
                self.assertEqual(len(run.saved), 1)
                self.assertEqual(run.may_close, [False])
                run.critical.assert_called_once_with(
                    run.dialog,
                    "Cover Sheet",
                    f"Failed to save cover sheet data. {shown}",
                )
                run.warning.assert_not_called()

    def test_a_raised_cover_sheet_save_error_is_reported(self):
        refusal = "Every page folder needs a name. Enter a name and save again."
        for text, message in (
            ("driver text", f"Failed to save cover sheet data. {DB_LOCKED_HINT}"),
            (refusal, refusal),
        ):
            with self.subTest(text=text):
                error = RuntimeError(text)
                run = self._open_mdb_cover_sheet(save_result=error)
                self.assertEqual(run.may_close, [False])
                run.critical.assert_called_once_with(
                    run.dialog, "Cover Sheet", message, error
                )

    def test_a_locked_job_status_failure_shows_its_cause_or_its_own_text(self):
        message = f"Failed to save job status. {DB_LOCKED_HINT}"
        denied = FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED
        for result, expected in (
            (WriteReloadResult(), message),
            (
                WriteReloadResult(failure_reason=self.MISSING_BID),
                f"Failed to save job status. {self.MISSING_BID}",
            ),
            (WriteReloadResult(failure_reason="[HY000] driver text (-1)"), message),
            (RuntimeError("driver text"), message),
            (PermissionError(13, "raw"), denied),
        ):
            with self.subTest(result=result):
                run = self._open_mdb_cover_sheet(save_result=result, locked=True)
                self.assertEqual(run.may_close, [False])
                run.warning.assert_not_called()
                run.critical.assert_called_once_with(
                    run.dialog,
                    "Cover Sheet",
                    expected,
                    *([result] if isinstance(result, Exception) else []),
                )

    def test_a_stored_save_whose_refresh_fails_says_it_was_saved_and_closes(self):
        for locked in (False, True):
            with self.subTest(locked=locked):
                run = self._open_mdb_cover_sheet(
                    save_result=WriteReloadResult(write_success=True), locked=locked
                )
                self.assertEqual(run.may_close, [True])
                run.critical.assert_not_called()
                run.warning.assert_called_once_with(
                    run.dialog,
                    "Refresh Error",
                    "The change was saved, but the project tree could not be "
                    "refreshed. Reopen the database to see the change.",
                )

    def test_a_bid_locked_while_the_access_sheet_was_open_is_told_and_not_saved(self):
        for status_only in (False, True):
            with self.subTest(status_only=status_only):
                run = self._open_mdb_cover_sheet(
                    save_result=WriteReloadResult(
                        write_success=True, reload_success=True
                    ),
                    locked=[False, True],
                    status_only=status_only,
                )
                self.assertEqual((run.saved, run.status_updates), ([], []))
                self.assertEqual(run.may_close, [False])
                run.warning.assert_called_once_with(
                    run.dialog, *_BID_LOCKED_WARNING[1:]
                )
                run.critical.assert_not_called()

    def test_mdb_locked_cover_sheet_saves_only_the_job_status(self):
        run = self._open_mdb_cover_sheet(
            save_result=WriteReloadResult(write_success=True, reload_success=True),
            locked=True,
        )
        self.assertEqual(run.saved, [])
        self.assertEqual(run.status_updates, [("bid.mdb", "7", "status-2")])
        self.assertEqual(run.may_close, [True])
        run.critical.assert_not_called()

    def test_denied_initial_sql_lease_closes_session_and_never_opens_dialog(self):
        data = _path_support__cover_sheet_data()
        requested = []

        class TrackingEventBus(EventBus):
            def __init__(self):
                super().__init__()
                self.live_subscriptions = []

            def subscribe(self, event_type, callback):
                super().subscribe(event_type, callback)
                self.live_subscriptions.append((event_type, callback))

            def unsubscribe(self, event_type, callback):
                super().unsubscribe(event_type, callback)
                self.live_subscriptions.remove((event_type, callback))

        event_bus = TrackingEventBus()

        class ProjectData:
            @staticmethod
            def get_cover_sheet_snapshot(_database_id, _bid_uid):
                return data

            @staticmethod
            def get_job_status_snapshot(_database_id):
                return []

            @staticmethod
            def get_employee_snapshot(_database_id):
                return []

            @staticmethod
            def get_pay_class_snapshot(_database_id):
                return []

            @staticmethod
            def get_used_job_status_uids(_database_id):
                return set()

            @staticmethod
            def get_bid_area_snapshot():
                return []

            @staticmethod
            def get_all_pages():
                return []

            @staticmethod
            def get_page_delete_content_snapshot(_database_id, _bid_uid):
                return set()

            @staticmethod
            def is_current_bid_locked():
                return False

            @staticmethod
            def get_assigned_area_uids_with_stored_takeoff():
                return set()

        class FakeDialog(_path_support__FakeCoverSheetDialog):
            pass

        class LeaseCoordinator:
            @staticmethod
            def request_collaboration_edit(
                database_id,
                resources,
                callback,
                *,
                dependency_resources=(),
                operation_id="",
                owning_surface="desktop",
            ):
                requested.append(database_id)
                callback(EditLeaseResult(False, "Another user is editing."))

            @staticmethod
            def end_collaboration_edit(handle):
                raise _denied_lease_has_no_handle()

        handler = CoverSheetHandler(
            window=object(),
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=ProjectData(),
                project_read_service=SimpleNamespace(),
                project_write_service=SimpleNamespace(
                    uses_sql_collaboration_mutations=lambda _database_id: True
                ),
                infrastructure_provider=SimpleNamespace(
                    get_pdf_page_sizes=lambda _path: []
                ),
                event_bus=event_bus,
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef("sql-database", "7")
                ),
                ui_access_manager=SimpleNamespace(
                    is_allowed=lambda _feature: True,
                    has_license=lambda: True,
                ),
                deferred_persistence_manager=SimpleNamespace(),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        handler.set_ui_event_coordinator(LeaseCoordinator())
        module = importlib.import_module(
            "ost_visualizer.presentation.handlers.cover_sheet_handler"
        )

        with (
            mock.patch.object(module, "CoverSheetDialog", FakeDialog),
            mock.patch.object(
                module,
                "exec_with_ost_blocking",
                side_effect=AssertionError("denied lease must not open the dialog"),
            ),
        ):
            handler.open_cover_sheet()
        self.assertEqual(requested, ["sql-database"])
        self.assertIsNone(FakeDialog.instance)
        self.assertEqual(event_bus.live_subscriptions, [])


class CoverSheetBidAreasLockedBidTests(unittest.TestCase):
    """Decisions H2 and H3: the Cover Sheet's Bid Areas save (the shared BidAreasDialog)
    treats the SQL write service's locked-active-Bid refusal as 'not started': it logs,
    says that the bid is locked (no queued-mutation error) and returns False, so the
    dialog keeps its draft and the lease session gets its handle back. Any other queue
    rejection still opens the critical dialog."""

    MODULE = "ost_visualizer.presentation.handlers.cover_sheet_handler"

    def _handler(self, error):
        saves = []

        def queue(*args, **kwargs):
            saves.append((args[:-1], sorted(kwargs)))
            raise error

        errors = []
        handler = CoverSheetHandler(
            window="window",
            icon_provider=object(),
            services=CoverSheetHandlerServices(
                project_data_service=object(),
                project_read_service=object(),
                project_write_service=SimpleNamespace(queue_bid_areas_save=queue),
                infrastructure_provider=object(),
                event_bus=object(),
                ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: None),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=object(),
                workspace_state_model=object(),
            ),
        )
        handler._present_mutation_error = lambda *args: errors.append(args)
        return handler, saves, errors

    def test_locked_bid_refusal_is_not_started_and_told(self):

        bid_ref = BidRef("sql-database", "7")
        for options in ({}, {"edit_lease_handle": object()}):
            with self.subTest(lease=bool(options)):
                handler, saves, errors = self._handler(ActiveBidLockedError())
                completed = []
                with (
                    patch(f"{self.MODULE}.show_error") as critical,
                    patch(f"{self.MODULE}.show_warning") as warning,
                    patch(f"{self.MODULE}.logger.warning") as log,
                ):
                    started = handler._save_bid_areas_async(
                        bid_ref,
                        object(),
                        lambda *args, completed=completed: completed.append(args),
                        **options,
                    )
                self.assertIs(started, False)
                self.assertEqual(len(saves), 1)
                self.assertEqual(completed, [])
                self.assertEqual(errors, [])
                critical.assert_not_called()
                warning.assert_called_once_with(
                    "window", "Bid Areas", _BID_LOCKED_WARNING[2]
                )
                self.assertEqual(log.call_count, 1)

    def test_other_queue_rejections_still_open_the_critical_dialog(self):
        handler, _saves, errors = self._handler(RuntimeError("The queue is full."))
        with patch(f"{self.MODULE}.show_error") as critical:
            started = handler._save_bid_areas_async(
                BidRef("sql-database", "7"), object(), lambda *_args, **_options: None
            )
        self.assertIs(started, False)
        critical.assert_called_once_with(
            "window",
            "Bid Areas",
            SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
            Raised("RuntimeError", "The queue is full."),
        )
        self.assertEqual(errors, [])


class CoverSheetSaveLockedBidTests(unittest.TestCase):
    """Decision Q2: the Cover Sheet save (the whole payload: Bid settings, pages, page
    folders, Apply to all and the deleted page uids are ONE queue_cover_sheet_save)
    treats the SQL write service's locked-active-Bid refusal as 'not started' like the
    Bid Areas save: one log line, no queued-mutation error, False, and a message when
    the sheet is open, so the dialog keeps its draft and the lease session gets its handle back. Any other queue
    rejection still opens the critical dialog."""

    MODULE = "ost_visualizer.presentation.handlers.cover_sheet_handler"
    BID_REF = BidRef("sql-database", "7")

    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def tearDown(self):
        self.app.processEvents()

    def _handler(self, error):
        saves = []

        def queue(*args, **kwargs):
            saves.append((args[:-1], sorted(kwargs)))
            raise error

        errors = []
        handler = CoverSheetHandler(
            window="window",
            icon_provider=object(),
            services=CoverSheetHandlerServices(
                project_data_service=object(),
                project_read_service=object(),
                project_write_service=SimpleNamespace(queue_cover_sheet_save=queue),
                infrastructure_provider=object(),
                event_bus=object(),
                ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: None),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=object(),
                workspace_state_model=object(),
            ),
        )
        handler._present_mutation_error = lambda *args: errors.append(args)
        return handler, saves, errors

    def test_locked_bid_refusal_is_not_started_and_told_only_by_the_sheet(self):

        updates = {"job_name": "N", "deleted_page_uids": ["20"], "pages": []}
        for options in ({}, {"edit_lease_handle": object()}):
            with self.subTest(lease=bool(options)):
                handler, saves, errors = self._handler(ActiveBidLockedError())
                completed = []
                with (
                    patch(f"{self.MODULE}.show_error") as critical,
                    patch(f"{self.MODULE}.show_warning") as warning,
                    self.assertLogs(self.MODULE, "WARNING") as logs,
                ):
                    started = handler._save_cover_sheet_async(
                        self.BID_REF,
                        updates,
                        lambda *args, completed=completed: completed.append(args),
                        **options,
                    )
                self.assertIs(started, False)
                self.assertEqual(
                    saves, [((("sql-database", "7", updates)), sorted(options))]
                )
                self.assertEqual(completed, [])
                self.assertEqual(errors, [])
                critical.assert_not_called()
                self.assertEqual(
                    [call.args for call in warning.call_args_list],
                    [("window", *_BID_LOCKED_WARNING[1:])] if options else [],
                )
                self.assertEqual(
                    logs.output,
                    [
                        f"WARNING:{self.MODULE}:Cover Sheet blocked: the active bid is locked"
                    ],
                )

    def test_other_queue_rejections_still_open_the_critical_dialog(self):
        handler, _saves, errors = self._handler(RuntimeError("The queue is full."))
        with patch(f"{self.MODULE}.show_error") as critical:
            started = handler._save_cover_sheet_async(
                self.BID_REF, {}, lambda *_args, **_options: None
            )
        self.assertIs(started, False)
        critical.assert_called_once_with(
            "window",
            "Cover Sheet",
            SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
            Raised("RuntimeError", "The queue is full."),
        )
        self.assertEqual(errors, [])

    def test_add_blank_page_refused_by_the_lock_is_told_once(self):

        data = _path_support__cover_sheet_data()
        queued = []

        def queue(database_id, bid_uid, updates, callback):
            queued.append((database_id, bid_uid, updates))
            raise ActiveBidLockedError

        handler = CoverSheetHandler(
            window="window",
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=SimpleNamespace(
                    is_current_bid_locked=lambda: False,
                    get_cover_sheet_snapshot=lambda _database_id, _bid_uid: data,
                ),
                project_read_service=SimpleNamespace(),
                project_write_service=SimpleNamespace(
                    uses_sql_collaboration_mutations=lambda _database_id: True,
                    queue_cover_sheet_save=queue,
                ),
                infrastructure_provider=SimpleNamespace(),
                event_bus=SimpleNamespace(),
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: self.BID_REF
                ),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=SimpleNamespace(),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        told = []
        handler.set_ui_event_coordinator(
            SimpleNamespace(tell_bid_locked_before_the_save=lambda: told.append(True))
        )
        with (
            patch(f"{self.MODULE}.confirm", return_value=True),
            patch(f"{self.MODULE}.show_error") as critical,
            self.assertLogs(self.MODULE, "WARNING") as logs,
        ):
            self.assertIs(handler.add_blank_page_from_takeoff_tab(), False)
        self.assertEqual(told, [True])
        self.assertEqual(len(queued), 1)
        critical.assert_not_called()
        self.assertEqual(len(logs.output), 1)

    def test_the_real_dialog_keeps_its_draft_and_lease_after_a_locked_refusal(self):
        RealCoverSheetDialog = importlib.import_module(
            "tests.presentation.dialogs.cover_sheet.path_support"
        ).CoverSheetDialog

        handle = EditLeaseHandle(
            database_id="sql-database",
            draft_id="draft",
            runtime_generation=1,
            operation_id="CoverSheetDialog",
            owning_surface="main-window-dialog",
            resources=(ResourceRef("cover_sheet", "7", 7),),
        )
        ended = []
        requested = []

        class Owner:
            @staticmethod
            def request_collaboration_edit(_db, _resources, callback, **_options):
                requested.append(callback)
                callback(EditLeaseResult(True, handle=handle))

            @staticmethod
            def end_collaboration_edit(ended_handle):
                ended.append(ended_handle)

        queued = []

        def queue(database_id, bid_uid, updates, callback, *, edit_lease_handle):
            queued.append((database_id, bid_uid, updates, edit_lease_handle))
            raise ActiveBidLockedError

        handler = CoverSheetHandler(
            window="window",
            icon_provider=object(),
            services=CoverSheetHandlerServices(
                project_data_service=object(),
                project_read_service=object(),
                project_write_service=SimpleNamespace(queue_cover_sheet_save=queue),
                infrastructure_provider=object(),
                event_bus=object(),
                ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: None),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=object(),
                workspace_state_model=object(),
            ),
        )
        errors = []
        handler._present_mutation_error = lambda *args: errors.append(args)
        session = ModalEditLeaseSession(
            Owner(),
            "sql-database",
            (ResourceRef("cover_sheet", "7", 7),),
            "CoverSheetDialog",
            event_bus=EventBus(),
        )
        session.request_initial(lambda _result: None)
        dialog = RealCoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                save_cover_sheet_async_fn=lambda updates, completed: (
                    session.submit_mutation(
                        lambda lease, done: handler._save_cover_sheet_async(
                            self.BID_REF,
                            updates,
                            lambda success: done(success, None),
                            edit_lease_handle=lease,
                        ),
                        lambda success, _value: completed(success),
                    )
                )
            ),
        )
        session.bind_dialog(dialog)
        try:
            dialog.edit_notes.setPlainText("Draft notes")
            with (
                patch(f"{self.MODULE}.show_error") as critical,
                patch(f"{self.MODULE}.show_warning") as warning,
                patch(f"{self.MODULE}.logger.warning") as log,
            ):
                dialog.accept()
            critical.assert_not_called()
            warning.assert_called_once_with("window", *_BID_LOCKED_WARNING[1:])
            self.assertEqual(log.call_count, 1)
            self.assertEqual(errors, [])
            self.assertEqual(len(queued), 1)
            self.assertIs(queued[0][3], handle)
            self.assertEqual(queued[0][2]["notes"], "Draft notes")
            # The dialog is interactive again, still open, and keeps its draft.
            self.assertFalse(dialog._operation_pending)
            self.assertFalse(dialog._save_done)
            self.assertFalse(dialog._closed)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertEqual(dialog.edit_notes.toPlainText(), "Draft notes")
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            # The lease handle was handed back to the session, not ended.
            self.assertIs(session._handle, handle)
            self.assertEqual(ended, [])
        finally:
            session.close()
            dialog.reject()
            dialog.deleteLater()
        self.assertEqual(ended, [handle])


class CoverSheetSaveUnexpectedFailureTests(unittest.TestCase):
    """An exception the handler does not treat as a queue refusal (the 2026-11-20
    'datetime is not JSON serializable' TypeError) must not escape the dialog's
    done() override: one error message, the dialog stays open with the user's
    entries, and the lease goes back to the session, which ends it on close.
    Real handler, real CoverSheetDialog and real ModalEditLeaseSession."""

    MODULE = "ost_visualizer.presentation.handlers.cover_sheet_handler"
    DIALOG_MODULE = "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
    BID_REF = BidRef("sql-database", "7")

    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def tearDown(self):
        self.app.processEvents()

    def test_failed_save_reports_once_keeps_the_draft_and_returns_the_lease(self):
        RealCoverSheetDialog = importlib.import_module(
            "tests.presentation.dialogs.cover_sheet.path_support"
        ).CoverSheetDialog

        handle = EditLeaseHandle(
            database_id="sql-database",
            draft_id="draft",
            runtime_generation=1,
            operation_id="CoverSheetDialog",
            owning_surface="main-window-dialog",
            resources=(ResourceRef("cover_sheet", "7", 7),),
        )
        ended = []
        requests = []

        class Owner:
            @staticmethod
            def request_collaboration_edit(_db, _resources, callback, **_options):
                requests.append(callback)
                callback(EditLeaseResult(True, handle=handle))

            @staticmethod
            def end_collaboration_edit(ended_handle):
                ended.append(ended_handle)

        queued = []
        failure = TypeError("Object of type datetime is not JSON serializable")

        def queue(database_id, bid_uid, updates, callback, *, edit_lease_handle):
            queued.append((database_id, bid_uid, updates, edit_lease_handle))
            raise failure

        handler = CoverSheetHandler(
            window="window",
            icon_provider=object(),
            services=CoverSheetHandlerServices(
                project_data_service=object(),
                project_read_service=object(),
                project_write_service=SimpleNamespace(queue_cover_sheet_save=queue),
                infrastructure_provider=object(),
                event_bus=object(),
                ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: None),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=object(),
                workspace_state_model=object(),
            ),
        )
        errors = []
        handler._present_mutation_error = lambda *args: errors.append(args)
        session = ModalEditLeaseSession(
            Owner(),
            "sql-database",
            (ResourceRef("cover_sheet", "7", 7),),
            "CoverSheetDialog",
            event_bus=EventBus(),
        )
        session.request_initial(lambda _result: None)
        dialog = RealCoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                save_cover_sheet_async_fn=lambda updates, completed: (
                    session.submit_mutation(
                        lambda lease, done: handler._save_cover_sheet_async(
                            self.BID_REF,
                            updates,
                            lambda success: done(success, None),
                            edit_lease_handle=lease,
                        ),
                        lambda success, _value: completed(success),
                    )
                )
            ),
        )
        session.bind_dialog(dialog)
        try:
            dialog.edit_notes.setPlainText("Draft notes")
            dialog.edit_project_name.setText("Draft name")
            with (
                patch(f"{self.MODULE}.show_error") as handler_critical,
                patch(f"{self.DIALOG_MODULE}.show_error") as dialog_critical,
                self.assertLogs(self.DIALOG_MODULE, "ERROR"),
            ):
                dialog.done(QtWidgets.QDialog.DialogCode.Accepted)
            handler_critical.assert_not_called()
            dialog_critical.assert_called_once()
            self.assertIs(dialog_critical.call_args.args[0], dialog)
            self.assertNotIn(str(failure), dialog_critical.call_args.args[2])
            self.assertEqual(errors, [])
            self.assertEqual(len(queued), 1)
            self.assertIs(queued[0][3], handle)
            self.assertFalse(dialog._operation_pending)
            self.assertFalse(dialog._closed)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertEqual(dialog.edit_notes.toPlainText(), "Draft notes")
            self.assertEqual(dialog.edit_project_name.text(), "Draft name")
            # The handle is back in the session (not ended, not re-requested).
            self.assertIs(session._handle, handle)
            self.assertEqual(len(requests), 1)
            self.assertEqual(ended, [])
        finally:
            session.close()
            dialog.reject()
            dialog.deleteLater()
        self.assertEqual(ended, [handle])


class CoverSheetBidLockedRejectionTests(unittest.TestCase):
    """Decision B4 at the Cover Sheet handler: a queued Cover Sheet write (or Bid Areas
    save) that the SQL writer refused with REJECTED / bid_locked is handled like the
    queue-time refusal: one message from the open sheet and no other dialog (the
    coordinator's present_queued_mutation_error is silent for the reason, and so is the
    handler's own fallback without a coordinator),
    the save completes False, and the real dialog keeps its draft, stays open and
    interactive and the lease session holds a freshly acquired lease again. A rejection
    WITHOUT the reason keeps its critical dialog. Real handler, real
    CoverSheetDialog/BidAreasDialog, real ModalEditLeaseSession and the real
    present_queued_mutation_error; the write service and the lease owner are fakes."""

    MODULE = "ost_visualizer.presentation.handlers.cover_sheet_handler"
    COORDINATOR = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
    BID_REF = BidRef("sql-database", "7")

    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def tearDown(self):
        self.app.processEvents()

    @staticmethod
    def _result(bid_locked=True):

        return QueuedMutationResult(
            database_id="sql-database",
            runtime_generation=2,
            operation_id="00000000-0000-4000-8000-0000000000cc",
            outcome_status=MutationOutcomeStatus.REJECTED,
            message=(
                COLLABORATION_DTOS_MESSAGE_THE_ACTIVE_BID_IS_LOCKED
                if bid_locked
                else "busy"
            ),
            rejection_reason=MutationRejectionReason.BID_LOCKED if bid_locked else None,
        )

    def _handler(self, write_service, *, with_coordinator=True):

        handler = CoverSheetHandler(
            window="window",
            icon_provider=object(),
            services=CoverSheetHandlerServices(
                project_data_service=object(),
                project_read_service=object(),
                project_write_service=write_service,
                infrastructure_provider=object(),
                event_bus=object(),
                ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: None),
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                deferred_persistence_manager=object(),
                workspace_state_model=object(),
            ),
        )
        prepared, self.told = [], []
        if with_coordinator:
            presenter = UIEventCoordinator.__new__(UIEventCoordinator)
            presenter._is_cleaning_up = False
            presenter.main_window = "main-window"
            presenter._prepare_for_modal_mutation_error = prepared.append
            presenter._status_panel = SimpleNamespace(
                show_unsaved_change_notice=lambda message, **_options: self.told.append(
                    message
                )
            )
            handler.set_ui_event_coordinator(presenter)
        return handler, prepared

    def test_the_fallback_without_a_coordinator_is_silent_only_for_the_reason(self):
        handler, _prepared = self._handler(object(), with_coordinator=False)
        with patch(f"{self.MODULE}.show_error") as critical:
            handler._present_mutation_error(
                "sql-database", "Cover Sheet", self._result()
            )
        critical.assert_not_called()
        with patch(f"{self.MODULE}.show_error") as critical:
            handler._present_mutation_error(
                "sql-database", "Cover Sheet", self._result(bid_locked=False)
            )
        critical.assert_called_once_with("window", "Cover Sheet", "busy")

    def test_every_refused_save_completes_false_once_and_is_told_once(self):
        saves = {}

        def queued(name):
            def queue(*args, **kwargs):
                saves[name] = args[-1]
                return 1

            return queue

        service = SimpleNamespace(
            queue_cover_sheet_save=queued("cover"),
            queue_bid_areas_save=queued("areas"),
            queue_bid_job_status_update=queued("status"),
            queue_bid_create=queued("create"),
        )
        handler, prepared = self._handler(service)
        completed = []
        handler._save_cover_sheet_async(
            self.BID_REF, {}, lambda *args: completed.append(("cover", args))
        )
        handler._save_bid_areas_async(
            self.BID_REF, [], lambda *args: completed.append(("areas", args))
        )
        handler._save_locked_bid_status_async(
            self.BID_REF,
            "1",
            {"job_status_uid": "2"},
            lambda *args: completed.append(("status", args)),
        )
        handler.create_bid_async(
            "sql-database", "5", {}, lambda *args: completed.append(("create", args))
        )
        self.assertEqual(sorted(saves), ["areas", "cover", "create", "status"])
        with (
            patch(f"{self.MODULE}.show_error") as critical,
            patch(f"{self.MODULE}.show_warning") as warning,
            patch(f"{self.COORDINATOR}.show_error") as coordinator_critical,
            patch(f"{self.COORDINATOR}.show_warning") as coordinator_warning,
        ):
            for callback in saves.values():
                callback(self._result())
        critical.assert_not_called()
        warning.assert_called_once_with("window", "Bid Areas", _BID_LOCKED_WARNING[2])
        coordinator_critical.assert_not_called()
        coordinator_warning.assert_not_called()
        self.assertEqual(prepared, [])
        self.assertEqual(self.told, [_BID_LOCKED_WARNING[2]] * 3)
        self.assertEqual(
            sorted(completed),
            sorted(
                [
                    ("cover", (False,)),
                    ("areas", (False, None)),
                    ("status", (False,)),
                    ("create", (False,)),
                ]
            ),
        )

    def test_a_cover_sheet_rejected_for_another_reason_keeps_its_critical_dialog(self):
        saves = []
        service = SimpleNamespace(
            queue_cover_sheet_save=lambda *args, **kwargs: saves.append(args[-1]) or 1
        )
        handler, prepared = self._handler(service)
        completed = []
        handler._save_cover_sheet_async(self.BID_REF, {}, completed.append)
        with (
            patch(f"{self.COORDINATOR}.show_warning") as warning,
            patch(f"{self.COORDINATOR}.show_error") as critical,
        ):
            saves[0](self._result(bid_locked=False))
        warning.assert_called_once_with("main-window", "Cover Sheet", "busy")
        critical.assert_not_called()
        self.assertEqual(prepared, ["sql-database"])
        self.assertEqual(completed, [False])

    def test_the_real_dialog_keeps_its_draft_and_its_lease_after_a_rejection(self):
        RealCoverSheetDialog = importlib.import_module(
            "tests.presentation.dialogs.cover_sheet.path_support"
        ).CoverSheetDialog

        def lease(name):
            return EditLeaseHandle(
                database_id="sql-database",
                draft_id=name,
                runtime_generation=1,
                operation_id="CoverSheetDialog",
                owning_surface="main-window-dialog",
                resources=(ResourceRef("cover_sheet", "7", 7),),
            )

        first, second = lease("draft-1"), lease("draft-2")
        granted = [first, second]
        ended = []

        class Owner:
            @staticmethod
            def request_collaboration_edit(_db, _resources, callback, **_options):
                callback(EditLeaseResult(True, handle=granted.pop(0)))

            @staticmethod
            def end_collaboration_edit(ended_handle):
                ended.append(ended_handle)

        queued = []
        service = SimpleNamespace(
            queue_cover_sheet_save=lambda database_id, bid_uid, updates, callback, **kw: (
                queued.append((updates, callback, kw)) or 1
            )
        )
        handler, prepared = self._handler(service)
        session = ModalEditLeaseSession(
            Owner(),
            "sql-database",
            (ResourceRef("cover_sheet", "7", 7),),
            "CoverSheetDialog",
            event_bus=EventBus(),
        )
        session.request_initial(lambda _result: None)
        dialog = RealCoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                save_cover_sheet_async_fn=lambda updates, completed: (
                    session.submit_mutation(
                        lambda lease_handle, done: handler._save_cover_sheet_async(
                            self.BID_REF,
                            updates,
                            lambda success: done(success, None),
                            edit_lease_handle=lease_handle,
                        ),
                        lambda success, _value: completed(success),
                    )
                )
            ),
        )
        session.bind_dialog(dialog)
        try:
            dialog.edit_notes.setPlainText("Draft notes")
            dialog.accept()
            self.assertEqual(len(queued), 1)
            self.assertIs(queued[0][2]["edit_lease_handle"], first)
            with (
                patch(f"{self.MODULE}.show_error") as critical,
                patch(f"{self.MODULE}.show_warning") as warning,
                patch(f"{self.COORDINATOR}.show_error") as coordinator_critical,
                patch(f"{self.COORDINATOR}.show_warning") as coordinator_warning,
            ):
                queued[0][1](self._result())
                queued[0][1](self._result())
            critical.assert_not_called()
            warning.assert_called_with("window", *_BID_LOCKED_WARNING[1:])
            coordinator_critical.assert_not_called()
            coordinator_warning.assert_not_called()
            self.assertEqual((prepared, self.told), ([], []))
            # still open, interactive and holding its draft
            self.assertFalse(dialog._operation_pending)
            self.assertFalse(dialog._save_done)
            self.assertFalse(dialog._closed)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertEqual(dialog.edit_notes.toPlainText(), "Draft notes")
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            # the rejected save borrowed the lease: it is still held for the retry
            self.assertEqual(ended, [])
            self.assertIs(session._handle, first)
            self.assertEqual(granted, [second])
        finally:
            session.close()
            dialog.reject()
            dialog.deleteLater()
        self.assertEqual(ended, [first])


class _SecondPassRecordingCoverSheetDialog:
    """Records every constructor argument of the dialog the handler builds."""

    instance = None
    updates: ClassVar[dict] = {}

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.deleted = False
        self.rejected = 0
        self.lock_losses = 0
        type(self).instance = self

    def get_updates(self):
        return dict(type(self).updates)

    def reject(self):
        self.rejected += 1

    def report_edit_lock_lost(self):
        self.lock_losses += 1

    def deleteLater(self):
        self.deleted = True


class _SecondPassCoverSheetHarness:
    """A real CoverSheetHandler over strict recording fakes. Every read records its
    arguments and returns a value no other call returns, so a swapped argument, a
    wrong backend or a dropped assignment is visible. Fakes (no live SQL Server,
    no real queue): project data, read service, write service, lease owner."""

    def __init__(self, test, *, sql, locked=False):
        self.test = test
        self.sql = sql
        self.locked = locked
        self.file_path = "sql-database" if sql else "bid.mdb"
        self.window = object()
        self.calls = []
        self.queued = []
        self.requested = []
        self.ended = []
        self.presented = []
        self.critical = []
        self.event_bus = EventBus()
        self.data = _path_support__cover_sheet_data()
        self.data.job_status_uid = "status-1"
        self.snapshot_statuses = [SimpleNamespace(uid="s1")]
        self.snapshot_employees = [SimpleNamespace(uid="e1")]
        self.snapshot_pay_classes = [SimpleNamespace(uid="pc1")]
        self.used_statuses = {"s1"}
        self.areas = [SimpleNamespace(uid="a1")]
        self.pages = [
            SimpleNamespace(uid="p1"),
            SimpleNamespace(uid="p2"),
            SimpleNamespace(uid="p3"),
            SimpleNamespace(uid="p4"),
        ]
        self.takeoffs = {"p1": [object()]}
        self.annotations = {"p2": [object()]}
        self.delete_content = {"p3"}
        self.areas_in_use = {"area-in-use"}
        self.values_may_be_stale = False
        self.exec_result = QtWidgets.QDialog.DialogCode.Rejected
        self.on_exec = lambda dialog: None
        harness = self

        class ProjectData:
            def get_cover_sheet_snapshot(self, file_path, bid_uid):
                harness.calls.append(("snapshot", (file_path, bid_uid)))
                return harness.data

            def get_job_status_snapshot(self, file_path):
                harness.calls.append(("job_statuses", (file_path,)))
                return harness.snapshot_statuses

            def get_employee_snapshot(self, file_path):
                harness.calls.append(("employees", (file_path,)))
                return harness.snapshot_employees

            def get_pay_class_snapshot(self, file_path):
                harness.calls.append(("pay_classes", (file_path,)))
                return harness.snapshot_pay_classes

            def get_used_job_status_uids(self, file_path):
                harness.calls.append(("used_statuses", (file_path,)))
                return harness.used_statuses

            def get_bid_area_snapshot(self):
                return harness.areas

            def get_all_pages(self):
                return harness.pages

            def get_page_takeoffs(self, page_uid):
                return harness.takeoffs.get(page_uid, [])

            def get_page_annotations(self, page_uid):
                return harness.annotations.get(page_uid, [])

            def get_page_delete_content_snapshot(self, file_path, bid_uid):
                harness.calls.append(("delete_content", (file_path, bid_uid)))
                return set(harness.delete_content)

            def is_current_bid_locked(self):
                return harness.locked

            def get_assigned_area_uids_with_stored_takeoff(self):
                return harness.areas_in_use

            def get_master_data_uids_in_use(self, file_path, kind):
                harness.calls.append(("project_data_in_use", (file_path, kind)))
                return {"project-data-" + kind}

        class ReadService:
            def get_cover_sheet_data(self, file_path, bid_uid):
                harness.calls.append(("read_cover_sheet", (file_path, bid_uid)))
                return harness.data

            def get_pages_with_takeoffs(self, file_path, bid_uid):
                harness.calls.append(("read_takeoffs", (file_path, bid_uid)))
                return {"read-takeoff-page"}

            def get_pages_with_delete_content(self, file_path, bid_uid):
                harness.calls.append(("read_delete_content", (file_path, bid_uid)))
                return {"read-delete-page"}

            def get_master_data_uids_in_use(self, file_path, kind):
                harness.calls.append(("read_in_use", (file_path, kind)))
                return {"read-" + kind}

        class WriteService:
            def uses_sql_collaboration_mutations(self, _file_path):
                return harness.sql

            def edit_versions(self, _file_path, _resources):
                return ()

            def _queue(self, name, args, callback, kwargs):
                harness.queued.append((name, args, callback, kwargs))
                return len(harness.queued)

            def queue_job_statuses_save(self, file_path, changes, callback, **kw):
                return self._queue("job_statuses", (file_path, changes), callback, kw)

            def queue_employees_save(self, file_path, changes, callback, **kw):
                return self._queue("employees", (file_path, changes), callback, kw)

            def queue_pay_classes_save(self, file_path, changes, callback, **kw):
                return self._queue("pay_classes", (file_path, changes), callback, kw)

            def queue_bid_areas_save(self, file_path, bid_uid, changes, callback, **kw):
                return self._queue(
                    "bid_areas", (file_path, bid_uid, changes), callback, kw
                )

            def queue_cover_sheet_save(
                self, file_path, bid_uid, updates, callback, **kw
            ):
                return self._queue(
                    "cover_sheet", (file_path, bid_uid, updates), callback, kw
                )

            def queue_bid_job_status_update(
                self, file_path, bid_uid, status_uid, callback, **kw
            ):
                return self._queue(
                    "job_status", (file_path, bid_uid, status_uid), callback, kw
                )

            def queue_bid_create(self, file_path, project_uid, updates, callback, **kw):
                return self._queue(
                    "bid_create", (file_path, project_uid, updates), callback, kw
                )

            def save_cover_sheet_result(self, file_path, bid_uid, updates, **options):
                harness.calls.append(
                    ("sync_save", (file_path, bid_uid, updates, *options.items()))
                )
                return WriteReloadResult(write_success=True, reload_success=True)

            def save_bid_job_status_result(self, file_path, bid_uid, status_uid):
                harness.calls.append(("sync_status", (file_path, bid_uid, status_uid)))
                return WriteReloadResult(write_success=True, reload_success=True)

        class Coordinator(RecordedSaves):
            def request_collaboration_edit(
                self,
                database_id,
                resources,
                callback,
                *,
                dependency_resources=(),
                operation_id="",
                owning_surface="desktop",
            ):
                handle = EditLeaseHandle(
                    database_id=database_id,
                    draft_id=f"draft-{len(harness.requested) + 1}",
                    runtime_generation=1,
                    operation_id=operation_id,
                    owning_surface=owning_surface,
                    resources=tuple(resources),
                    dependency_resources=tuple(dependency_resources),
                )
                harness.requested.append(handle)
                callback(
                    EditLeaseResult(
                        True,
                        handle=handle,
                        values_may_be_stale=harness.values_may_be_stale,
                    )
                )

            def end_collaboration_edit(self, handle):
                harness.ended.append(handle)

            def present_queued_mutation_error(self, file_path, title, result):
                harness.presented.append((file_path, title, result))

        self.coordinator = Coordinator()
        self.read = ReadService()
        self.project_data = ProjectData()
        self.write = WriteService()
        self.handler = CoverSheetHandler(
            window=self.window,
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=self.project_data,
                project_read_service=self.read,
                project_write_service=self.write,
                infrastructure_provider=SimpleNamespace(
                    get_pdf_page_sizes=lambda path: [(1.0, 2.0, "sizes of " + path)]
                ),
                event_bus=self.event_bus,
                ui_state_manager=SimpleNamespace(
                    get_selected_bid_ref=lambda: BidRef(self.file_path, "7")
                ),
                ui_access_manager=SimpleNamespace(
                    is_allowed=lambda _feature: True, has_license=lambda: True
                ),
                deferred_persistence_manager=SimpleNamespace(
                    flush_for_file=lambda _database_id: True
                ),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        self.handler.set_ui_event_coordinator(self.coordinator)

    def open(self):
        module = mock.patch.multiple(
            "ost_visualizer.presentation.handlers.cover_sheet_handler",
            CoverSheetDialog=_SecondPassRecordingCoverSheetDialog,
            exec_with_ost_blocking=self._exec,
            show_error=lambda *args, **_options: self.critical.append(args),
        )
        with module:
            self.handler.open_cover_sheet()
        return _SecondPassRecordingCoverSheetDialog.instance

    def _exec(self, dialog, _event_bus):
        self.dialog = dialog
        self.on_exec(dialog)
        return self.exec_result

    def calls_named(self, *names):
        return [call for call in self.calls if call[0] in names]

    def callback(self, status=MutationOutcomeStatus.COMMITTED, **fields):
        return QueuedMutationResult(
            database_id=self.file_path,
            runtime_generation=1,
            operation_id="00000000-0000-4000-8000-00000000009a",
            outcome_status=status,
            **fields,
        )


class CoverSheetHandlerSecondPassTests(unittest.TestCase):
    """Second-pass coverage of CoverSheetHandler: the SQL and Access open paths side by
    side (which service answers which read, with which arguments), the nested master
    data and Bid Areas saves through the dialog's lease session, the Cover Sheet save
    on a Bid that was locked when the dialog opened (job status only), and the
    queue-result handlers. Fakes are strict recording classes; the lease owner is a
    fake that always grants, so no SQL Server semantics are claimed."""

    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def tearDown(self):
        self.app.processEvents()

    def test_sql_open_reads_the_hydrated_state_of_the_selected_bid_only(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        dialog = harness.open()
        self.assertEqual(
            harness.calls_named(
                "snapshot",
                "job_statuses",
                "employees",
                "pay_classes",
                "used_statuses",
                "delete_content",
            ),
            [
                ("snapshot", ("sql-database", "7")),
                ("job_statuses", ("sql-database",)),
                ("employees", ("sql-database",)),
                ("pay_classes", ("sql-database",)),
                ("used_statuses", ("sql-database",)),
                ("delete_content", ("sql-database", "7")),
            ]
            * 2,
        )

        self.assertEqual(
            harness.calls_named(
                "read_cover_sheet", "read_takeoffs", "read_delete_content"
            ),
            [],
        )
        data = dialog.args[2]
        self.assertIs(data, harness.data)
        self.assertIs(data.job_statuses, harness.snapshot_statuses)
        self.assertIs(data.employees, harness.snapshot_employees)
        self.assertIs(data.pay_classes, harness.snapshot_pay_classes)
        self.assertIs(data.used_job_status_uids, harness.used_statuses)
        self.assertIs(dialog.args[1], harness.window)
        self.assertEqual(dialog.kwargs["sources"].database_id, "sql-database")
        self.assertEqual(dialog.kwargs["sources"].pages_with_takeoffs, {"p1"})
        self.assertEqual(
            dialog.kwargs["sources"].pages_requiring_delete_confirmation,
            {"p1", "p2", "p3"},
        )
        self.assertTrue(dialog.kwargs["has_license"])
        self.assertIs(dialog.kwargs["sources"].event_bus, harness.event_bus)

    def test_access_open_reads_through_the_read_service_without_sql_wiring(self):
        harness = _SecondPassCoverSheetHarness(self, sql=False)
        dialog = harness.open()
        self.assertEqual(
            harness.calls,
            [
                ("read_cover_sheet", ("bid.mdb", "7")),
                ("read_takeoffs", ("bid.mdb", "7")),
                ("read_delete_content", ("bid.mdb", "7")),
            ],
        )
        self.assertEqual(
            dialog.kwargs["sources"].pages_with_takeoffs, {"read-takeoff-page"}
        )
        self.assertEqual(
            dialog.kwargs["sources"].pages_requiring_delete_confirmation,
            {"read-delete-page"},
        )
        self.assertEqual(dialog.kwargs["sources"].database_id, "bid.mdb")
        for name in (
            "save_job_statuses_async_fn",
            "reload_job_statuses_fn",
            "save_employees_async_fn",
            "save_pay_classes_async_fn",
            "reload_employees_fn",
            "save_bid_areas_async_fn",
            "reload_bid_areas_fn",
            "save_cover_sheet_async_fn",
        ):
            self.assertIsNone(getattr(dialog.kwargs["sources"], name), name)
        self.assertEqual(harness.requested, [])
        self.assertTrue(dialog.deleted)
        harness.calls.clear()
        self.assertEqual(
            dialog.kwargs["sources"].employee_usage_fn(), {"read-employees"}
        )
        self.assertEqual(
            dialog.kwargs["sources"].pay_class_usage_fn(), {"read-pay_classes"}
        )
        self.assertEqual(
            dialog.kwargs["sources"].job_status_usage_fn(), {"read-job_statuses"}
        )
        self.assertEqual(
            harness.calls,
            [
                ("read_in_use", ("bid.mdb", "employees")),
                ("read_in_use", ("bid.mdb", "pay_classes")),
                ("read_in_use", ("bid.mdb", "job_statuses")),
            ],
        )

    def test_sql_dialog_usage_and_reload_callbacks_answer_from_hydrated_state(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        dialog = harness.open()
        harness.calls.clear()
        self.assertEqual(
            dialog.kwargs["sources"].employee_usage_fn(), {"project-data-employees"}
        )
        self.assertEqual(
            dialog.kwargs["sources"].pay_class_usage_fn(), {"project-data-pay_classes"}
        )
        self.assertEqual(
            dialog.kwargs["sources"].job_status_usage_fn(),
            {"project-data-job_statuses"},
        )
        self.assertEqual(
            harness.calls,
            [
                ("project_data_in_use", ("sql-database", "employees")),
                ("project_data_in_use", ("sql-database", "pay_classes")),
                ("project_data_in_use", ("sql-database", "job_statuses")),
            ],
        )
        harness.calls.clear()
        self.assertIs(
            dialog.kwargs["sources"].reload_job_statuses_fn(), harness.snapshot_statuses
        )
        employees, pay_classes = dialog.kwargs["sources"].reload_employees_fn()
        self.assertIs(employees, harness.snapshot_employees)
        self.assertIs(pay_classes, harness.snapshot_pay_classes)
        self.assertIs(dialog.kwargs["sources"].reload_bid_areas_fn(), harness.areas)
        self.assertEqual(
            harness.calls,
            [
                ("job_statuses", ("sql-database",)),
                ("employees", ("sql-database",)),
                ("pay_classes", ("sql-database",)),
            ],
        )

    def test_the_dialog_gets_its_context_the_areas_in_use_and_the_pdf_sizes(self):
        for sql in (True, False):
            with self.subTest(sql=sql):
                harness = _SecondPassCoverSheetHarness(self, sql=sql)
                dialog = harness.open()
                context = dialog.kwargs["context"]
                self.assertIsInstance(context, CoverSheetContext)
                self.assertEqual(context.bid_ref, BidRef(harness.file_path, "7"))
                self.assertTrue(context.save_cover_sheet({"job_name": "Saved"}))
                self.assertEqual(
                    harness.calls[-1],
                    ("sync_save", (harness.file_path, "7", {"job_name": "Saved"})),
                )
                sources = dialog.kwargs["sources"]
                self.assertEqual(sources.get_used_area_uids_fn(), {"area-in-use"})
                self.assertEqual(
                    sources.pdf_page_sizes_fn("a.pdf"),
                    [(1.0, 2.0, "sizes of a.pdf")],
                )

    def test_a_grant_before_the_newest_changes_arrived_says_so(self):
        for stale in (True, False):
            with self.subTest(stale=stale):
                harness = _SecondPassCoverSheetHarness(self, sql=True)
                harness.values_may_be_stale = stale
                notices = []
                harness.event_bus.subscribe(
                    AppEvents.STATUS_NOTICE,
                    lambda message, notices=notices, **_options: notices.append(
                        message
                    ),
                )
                self.assertIsNotNone(harness.open())
                self.assertEqual(
                    notices,
                    [LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED] * stale,
                )

    def test_sql_open_leases_the_cover_sheet_master_data_and_every_bid_area(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        harness.open()
        self.assertEqual(len(harness.requested), 1)
        lease = harness.requested[0]
        self.assertEqual(lease.operation_id, "CoverSheetDialog")
        self.assertEqual(
            {
                (ref.resource_type, ref.resource_id, ref.bid_uid)
                for ref in lease.resources
            },
            {
                ("cover_sheet", "7", 7),
                ("bid", "7", 7),
                ("job_statuses_collection", "database", None),
                ("employees_collection", "database", None),
                ("pay_classes_collection", "database", None),
                ("areas_collection", "7", 7),
                ("area", "a1", 7),
                ("job_status", "s1", None),
                ("employee", "e1", None),
                ("pay_class", "pc1", None),
            },
        )
        self.assertEqual(harness.ended, [lease])

    def test_sql_accepted_dialog_saves_nothing_synchronously(self):
        for locked in (False, True):
            with self.subTest(locked=locked):
                harness = _SecondPassCoverSheetHarness(self, sql=True, locked=locked)
                harness.exec_result = QtWidgets.QDialog.DialogCode.Accepted
                _SecondPassRecordingCoverSheetDialog.updates = {
                    "job_status_uid": "status-2",
                    "notes": "Updated",
                }
                dialog = harness.open()
                self.assertIsNone(dialog.kwargs["sources"].save_cover_sheet_fn)
                self.assertEqual(harness.calls_named("sync_save", "sync_status"), [])
                self.assertEqual(harness.queued, [])
                self.assertEqual(harness.critical, [])
                self.assertTrue(dialog.deleted)

    def test_a_lost_lease_is_told_to_the_open_dialog_and_the_session_still_closes(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)

        def lose(dialog):
            lease = harness.requested[0]
            harness.event_bus.publish(
                AppEvents.EDIT_LEASE_LOST,
                loss=EditLeaseLoss(
                    database_id=lease.database_id,
                    draft_id=lease.draft_id,
                    runtime_generation=lease.runtime_generation,
                    operation_id=lease.operation_id,
                    owning_surface=lease.owning_surface,
                    resources=lease.resources,
                    reason="expired",
                ),
            )

        harness.on_exec = lose
        dialog = harness.open()
        self.assertEqual((dialog.rejected, dialog.lock_losses), (0, 1))
        self.assertEqual(harness.ended, [])
        self.assertTrue(dialog.deleted)

    def test_sql_open_without_a_coordinator_is_refused_before_a_lease(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        harness.handler.set_ui_event_coordinator(None)
        _SecondPassRecordingCoverSheetDialog.instance = None
        with self.assertRaises(RuntimeError):
            harness.open()
        self.assertEqual(harness.requested, [])
        self.assertIsNone(_SecondPassRecordingCoverSheetDialog.instance)

    def test_values_unreadable_after_the_grant_release_the_lease(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        reads = [harness.data, None]
        harness.project_data.get_cover_sheet_snapshot = lambda *_args: reads.pop(0)
        _SecondPassRecordingCoverSheetDialog.instance = None
        self.assertIsNone(harness.open())
        self.assertEqual(reads, [])
        self.assertEqual(len(harness.critical), 1)
        self.assertEqual(harness.ended, harness.requested)
        self.assertEqual(len(harness.requested), 1)

    def test_sql_nested_master_data_saves_use_their_queue_title_family_and_lease(self):
        cases = (
            ("save_job_statuses_async_fn", "job_statuses", "Job Statuses"),
            ("save_employees_async_fn", "employees", "Employees"),
            ("save_pay_classes_async_fn", "pay_classes", "Payroll Classes"),
        )
        for key, family, title in cases:
            with self.subTest(family=family):
                harness = _SecondPassCoverSheetHarness(self, sql=True)
                harness.on_exec = (
                    lambda dialog, key=key, family=family, title=title, harness=harness: (
                        self._drive_master_save(harness, dialog, key, family, title)
                    )
                )
                harness.open()
                self.assertEqual(len(harness.requested), 1)
                self.assertEqual(harness.ended, harness.requested)

    def _drive_master_save(self, harness, dialog, key, family, title):
        save = getattr(dialog.kwargs["sources"], key)
        results = []
        changes = {"new": [], "updated": [], "deleted_uids": ["x"]}
        initial = harness.requested[0]
        self.assertTrue(save(changes, lambda *args: results.append(args)))
        (name, args, callback, kwargs) = harness.queued[-1]
        self.assertEqual((name, args), (family, ("sql-database", changes)))
        self.assertIs(kwargs["edit_lease_handle"], initial)
        self.assertEqual(results, [])
        callback(harness.callback(MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN))
        callback(harness.callback(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED))
        self.assertEqual(results, [])
        callback(
            harness.callback(
                authoritative_result=AuthoritativeMutationResult(
                    created_uid_maps=(
                        (family, (("new-1", "7"),)),
                        ("other_family", (("x", "y"),)),
                    )
                )
            )
        )
        self.assertEqual(results, [(True, {"new-1": "7"})])
        self.assertEqual(harness.presented, [])
        self.assertEqual(harness.requested, [initial])
        self.assertEqual(harness.ended, [])
        # A rejected save reports through the coordinator with this save's title.
        results.clear()
        self.assertTrue(save(changes, lambda *args: results.append(args)))
        self.assertIs(harness.queued[-1][3]["edit_lease_handle"], initial)
        rejected = harness.callback(MutationOutcomeStatus.REJECTED, message="refused")
        harness.queued[-1][2](rejected)
        self.assertEqual(harness.presented, [("sql-database", title, rejected)])
        self.assertEqual(results, [(False, None)])

    def test_committed_master_data_save_without_authoritative_result_maps_nothing(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        results = []
        queue = harness.write.queue_employees_save
        self.assertTrue(
            harness.handler.save_master_data_async(
                "sql-database",
                "Employees",
                queue,
                {"new": []},
                lambda *args: results.append(args),
                "employees",
            )
        )
        name, args, callback, kwargs = harness.queued[-1]
        self.assertEqual(
            (name, args, kwargs), ("employees", ("sql-database", {"new": []}), {})
        )
        callback(harness.callback())
        self.assertEqual(results, [(True, {})])

    def test_a_master_data_save_carries_the_lock_of_its_opener(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        harness.open()
        lock = harness.requested[0]
        self.assertTrue(
            harness.handler.save_master_data_async(
                "sql-database",
                "Employees",
                harness.write.queue_employees_save,
                {"new": []},
                lambda *_args: None,
                "employees",
                edit_lease_handle=lock,
            )
        )
        self.assertEqual(harness.queued[-1][3], {"edit_lease_handle": lock})

    def test_master_data_queue_refusals_open_one_critical_dialog_and_return_false(self):
        for error in (RuntimeError("queue is closed"), ValueError("bad payload")):
            with self.subTest(error=type(error).__name__):
                harness = _SecondPassCoverSheetHarness(self, sql=True)
                results = []

                def refuse(*_args, _error=error, **_kwargs):
                    raise _error

                with mock.patch(
                    "ost_visualizer.presentation.handlers.cover_sheet_handler"
                    ".show_error"
                ) as critical:
                    started = harness.handler._save_master_data_async(
                        "sql-database",
                        "Employees",
                        refuse,
                        {},
                        lambda *args, results=results: results.append(args),
                        "employees",
                        edit_lease_handle=object(),
                    )
                self.assertIs(started, False)
                self.assertEqual(results, [])
                critical.assert_called_once_with(
                    harness.window,
                    "Employees",
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
                    error,
                )

    def test_create_bid_async_queues_with_the_lease_and_reports_each_outcome(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        results = []
        lease = object()
        started = harness.handler.create_bid_async(
            "sql-database",
            "project-1",
            {"job_name": "N"},
            lambda *args: results.append(args),
            edit_lease_handle=lease,
        )
        self.assertIs(started, True)
        name, args, callback, kwargs = harness.queued[-1]
        self.assertEqual(
            (name, args),
            ("bid_create", ("sql-database", "project-1", {"job_name": "N"})),
        )
        self.assertIs(kwargs["edit_lease_handle"], lease)
        callback(harness.callback(MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN))
        callback(harness.callback(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED))
        self.assertEqual((results, harness.presented), ([], []))
        callback(harness.callback())
        self.assertEqual(results, [(True,)])
        rejected = harness.callback(MutationOutcomeStatus.REJECTED, message="no")
        results.clear()
        harness.handler.create_bid_async(
            "sql-database", None, {}, lambda *args: results.append(args)
        )
        self.assertIsNone(harness.queued[-1][3]["edit_lease_handle"])
        harness.queued[-1][2](rejected)
        self.assertEqual(results, [(False,)])
        self.assertEqual(
            harness.presented,
            [("sql-database", COVER_SHEET_HANDLER_TITLE_NEW_PROJECT, rejected)],
        )

    def test_create_bid_async_queue_refusal_opens_the_new_project_dialog_once(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        harness.write.queue_bid_create = lambda *_a, **_k: (_ for _ in ()).throw(
            ValueError("project is gone")
        )
        results = []
        with mock.patch(
            "ost_visualizer.presentation.handlers.cover_sheet_handler.show_error"
        ) as critical:
            started = harness.handler.create_bid_async(
                "sql-database", "p", {}, lambda *args, **_options: results.append(args)
            )
        self.assertIs(started, False)
        self.assertEqual(results, [])
        critical.assert_called_once_with(
            harness.window,
            COVER_SHEET_HANDLER_TITLE_NEW_PROJECT,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
            Raised("ValueError", "project is gone"),
        )

    def test_bid_areas_save_maps_created_areas_and_titles_its_failures(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        bid_ref = BidRef("sql-database", "7")
        results = []
        self.assertTrue(
            harness.handler._save_bid_areas_async(
                bid_ref, ["change"], lambda *args: results.append(args)
            )
        )
        name, args, callback, kwargs = harness.queued[-1]
        self.assertEqual(
            (name, args, kwargs), ("bid_areas", ("sql-database", "7", ["change"]), {})
        )
        callback(harness.callback(MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN))
        callback(harness.callback(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED))
        self.assertEqual(results, [])
        callback(
            harness.callback(
                authoritative_result=AuthoritativeMutationResult(
                    created_uid_maps=(("areas", (("new", "9"),)), ("x", (("y", "z"),)))
                )
            )
        )
        self.assertEqual(results, [(True, {"new": "9"})])
        results.clear()
        self.assertTrue(
            harness.handler._save_bid_areas_async(
                bid_ref, [], lambda *args: results.append(args), edit_lease_handle=None
            )
        )
        harness.queued[-1][2](harness.callback())
        self.assertEqual(results, [(True, {})])
        rejected = harness.callback(MutationOutcomeStatus.CONFLICT, message="stale")
        results.clear()
        harness.handler._save_bid_areas_async(
            bid_ref, [], lambda *args: results.append(args)
        )
        harness.queued[-1][2](rejected)
        self.assertEqual(results, [(False, None)])
        self.assertEqual(harness.presented, [("sql-database", "Bid Areas", rejected)])

    def test_a_refusal_for_another_reason_does_not_say_that_the_bid_is_locked(self):
        for name in ("_save_bid_areas_async", "_save_cover_sheet_async"):
            for status, reason, told in (
                (MutationOutcomeStatus.CONFLICT, None, 0),
                (MutationOutcomeStatus.REJECTED, None, 0),
                (
                    MutationOutcomeStatus.REJECTED,
                    MutationRejectionReason.BID_LOCKED,
                    1,
                ),
            ):
                with self.subTest(name=name, status=status, reason=reason):
                    harness = _SecondPassCoverSheetHarness(self, sql=True)
                    results = []
                    refused = replace(
                        harness.callback(status, message="stale"),
                        rejection_reason=reason,
                    )
                    with mock.patch(
                        "ost_visualizer.presentation.handlers.cover_sheet_handler"
                        ".show_warning"
                    ) as warning:
                        getattr(harness.handler, name)(
                            BidRef("sql-database", "7"),
                            {},
                            lambda *args, _results=results: _results.append(args[0]),
                            edit_lease_handle=object(),
                        )
                        harness.queued[-1][2](refused)
                    self.assertEqual(warning.call_count, told)
                    self.assertEqual(results, [False])
                    self.assertEqual(len(harness.presented), 1 - told)

    def test_bid_areas_queue_refusal_with_a_lease_opens_the_critical_dialog(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        lease = object()
        harness.write.queue_bid_areas_save = lambda *_a, **kw: (_ for _ in ()).throw(
            ValueError("area " + str(kw["edit_lease_handle"] is lease))
        )
        with mock.patch(
            "ost_visualizer.presentation.handlers.cover_sheet_handler.show_error"
        ) as critical:
            started = harness.handler._save_bid_areas_async(
                BidRef("sql-database", "7"),
                [],
                lambda *_a: None,
                edit_lease_handle=lease,
            )
        self.assertIs(started, False)
        critical.assert_called_once_with(
            harness.window,
            "Bid Areas",
            SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
            Raised("ValueError", "area True"),
        )

    def test_cover_sheet_failure_without_a_coordinator_shows_the_message_or_a_default(
        self,
    ):
        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler.window = "window"
        handler._ui_event_coordinator = None
        cases = (
            ("stale data", MutationOutcomeStatus.CONFLICT, "stale data"),
            ("", MutationOutcomeStatus.CONFLICT, "The update failed."),
        )
        for message, status, shown in cases:
            with self.subTest(message=message):
                result = QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id="00000000-0000-4000-8000-00000000009b",
                    outcome_status=status,
                    message=message,
                )
                with mock.patch(
                    "ost_visualizer.presentation.handlers.cover_sheet_handler"
                    ".show_error"
                ) as critical:
                    handler._present_mutation_error("database", "Cover Sheet", result)
                critical.assert_called_once_with("window", "Cover Sheet", shown)

    def test_locked_bid_job_status_save_queues_only_a_changed_status(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        bid_ref = BidRef("sql-database", "7")
        results = []

        def save(current, updates, **options):
            return harness.handler._save_locked_bid_status_async(
                bid_ref, current, updates, lambda *args: results.append(args), **options
            )

        for current, updates in (
            ("status-1", {"job_status_uid": "status-1", "notes": "n"}),
            (None, {"job_status_uid": None}),
            (None, {"job_status_uid": ""}),
        ):
            with self.subTest(current=current, updates=updates):
                results.clear()
                self.assertIs(save(current, updates), True)
                self.assertEqual(results, [(True,)])
                self.assertEqual(harness.queued, [])
        results.clear()
        self.assertIs(save("status-1", {"job_status_uid": "status-2"}), True)
        self.assertIs(save(None, {"job_status_uid": 5}, edit_lease_handle=None), True)
        lease = object()
        self.assertIs(
            save("status-1", {"job_status_uid": ""}, edit_lease_handle=lease), True
        )
        self.assertEqual(
            [(name, args) for name, args, _cb, _kw in harness.queued],
            [
                ("job_status", ("sql-database", "7", "status-2")),
                ("job_status", ("sql-database", "7", "5")),
                ("job_status", ("sql-database", "7", "")),
            ],
        )
        self.assertEqual(
            [kw for *_rest, kw in harness.queued],
            [{}, {}, {"edit_lease_handle": lease}],
        )
        self.assertEqual(results, [])
        callbacks = [item[2] for item in harness.queued]
        callbacks[0](harness.callback(MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN))
        callbacks[0](
            harness.callback(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED)
        )
        self.assertEqual((results, harness.presented), ([], []))
        callbacks[0](harness.callback())
        self.assertEqual(results, [(True,)])
        rejected = harness.callback(MutationOutcomeStatus.REJECTED, message="no")
        callbacks[1](rejected)
        self.assertEqual(results, [(True,), (False,)])
        self.assertEqual(harness.presented, [("sql-database", "Cover Sheet", rejected)])

    def test_locked_bid_job_status_queue_refusal_opens_the_critical_dialog(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        harness.write.queue_bid_job_status_update = lambda *_a, **_k: (
            _ for _ in ()
        ).throw(RuntimeError("queue closed"))
        results = []
        with mock.patch(
            "ost_visualizer.presentation.handlers.cover_sheet_handler.show_error"
        ) as critical:
            started = harness.handler._save_locked_bid_status_async(
                BidRef("sql-database", "7"),
                "a",
                {"job_status_uid": "b"},
                lambda *args: results.append(args),
            )
        self.assertIs(started, False)
        self.assertEqual(results, [])
        critical.assert_called_once_with(
            harness.window,
            "Cover Sheet",
            SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
            Raised("RuntimeError", "queue closed"),
        )

    def test_sql_cover_sheet_dialog_save_follows_the_lock_state_at_open(self):
        for locked in (False, True):
            with self.subTest(locked=locked):
                harness = _SecondPassCoverSheetHarness(self, sql=True, locked=locked)
                outcomes = []
                dialog_updates = {"job_status_uid": "status-2"}
                if not locked:
                    dialog_updates["notes"] = "Updated"

                def drive(
                    dialog,
                    *,
                    dialog_updates=dialog_updates,
                    harness=harness,
                    outcomes=outcomes,
                ):
                    save = dialog.kwargs["sources"].save_cover_sheet_async_fn
                    outcomes.append(
                        save(
                            dialog_updates,
                            lambda success, *, outcomes=outcomes: outcomes.append(
                                success
                            ),
                        )
                    )
                    name, args, callback, kwargs = harness.queued[-1]
                    outcomes.append((name, args))
                    self.assertIs(kwargs["edit_lease_handle"], harness.requested[0])
                    callback(harness.callback())
                    outcomes.append(len(harness.requested))
                    outcomes.append(len(harness.ended))

                harness.on_exec = drive
                harness.open()
                expected = (
                    ("job_status", ("sql-database", "7", "status-2"))
                    if locked
                    else ("cover_sheet", ("sql-database", "7", dialog_updates))
                )
                self.assertEqual(outcomes, [True, expected, True, 1, 0])
                self.assertEqual(len(harness.queued), 1)

    def test_locked_bid_dialog_without_a_status_change_completes_without_queueing(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True, locked=True)
        outcomes = []

        def drive(dialog):
            save = dialog.kwargs["sources"].save_cover_sheet_async_fn

            def append(success):
                return outcomes.append(success)

            outcomes.append(save({"job_status_uid": "status-1"}, append))

        harness.on_exec = drive
        harness.open()
        self.assertEqual(outcomes, [True, True])
        self.assertEqual(harness.queued, [])
        self.assertEqual(len(harness.requested), 1)
        self.assertEqual(harness.presented, [])

    def test_nested_bid_areas_save_goes_through_the_lease_session(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        results = []

        def drive(dialog):
            save = dialog.kwargs["sources"].save_bid_areas_async_fn
            self.assertTrue(save(["area-change"], lambda *args: results.append(args)))
            name, args, callback, kwargs = harness.queued[-1]
            self.assertEqual(
                (name, args), ("bid_areas", ("sql-database", "7", ["area-change"]))
            )
            self.assertIs(kwargs["edit_lease_handle"], harness.requested[0])
            callback(
                harness.callback(
                    authoritative_result=AuthoritativeMutationResult(
                        created_uid_maps=(("areas", (("tmp", "11"),)),)
                    )
                )
            )

        harness.on_exec = drive
        harness.open()
        self.assertEqual(results, [(True, {"tmp": "11"})])
        self.assertEqual(len(harness.requested), 1)

    def test_a_failed_commit_of_the_cover_sheet_is_told_and_closes(self):
        module = "ost_visualizer.presentation.handlers.cover_sheet_handler"
        for locked, write in (
            (False, "save_cover_sheet_result"),
            (True, "save_bid_job_status_result"),
        ):
            harness = _SecondPassCoverSheetHarness(self, sql=False, locked=locked)
            failed = mock.Mock(side_effect=DatabaseCommitError("HY000"))
            setattr(harness.write, write, failed)
            closes = []
            harness.on_exec = lambda dialog, closes=closes: closes.append(
                dialog.kwargs["sources"].save_cover_sheet_fn(
                    {"job_status_uid": "status-2"}
                )
            )
            with (
                self.subTest(write),
                mock.patch(f"{module}.show_warning") as warning,
                self.assertLogs("ost_visualizer", "WARNING"),
            ):
                dialog = harness.open()
            failed.assert_called_once()
            self.assertEqual(closes, [True])
            self.assertEqual(harness.critical, [])
            self.assertEqual(harness.coordinator.reloads, [harness.file_path])
            warning.assert_called_once_with(
                dialog,
                "Cover Sheet",
                UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
            )

    def test_the_lists_of_the_cover_sheet_say_that_a_failed_commit_is_uncertain(self):
        harness = _SecondPassCoverSheetHarness(self, sql=False)
        context = harness.open().kwargs["context"]
        for save, write in (
            (context.save_job_statuses, "save_job_statuses"),
            (context.save_employees, "save_employees_result"),
            (context.save_pay_classes, "save_pay_classes"),
            (context.save_bid_areas, "save_bid_areas_result"),
        ):
            stored = mock.Mock(return_value="stored")
            setattr(harness.write, write, stored)
            self.assertEqual(save("changes"), "stored")
            self.assertIn("changes", stored.call_args.args)
            stored.side_effect = DatabaseCommitError("HY000")
            harness.coordinator.reloads.clear()
            with (
                self.subTest(write),
                self.assertLogs("ost_visualizer", "WARNING"),
                self.assertRaises(RuntimeError) as uncertain,
            ):
                save("changes")
            self.assertEqual(
                str(uncertain.exception),
                UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
            )
            self.assertEqual(harness.coordinator.reloads, [harness.file_path])

    def test_access_locked_cover_sheet_saves_only_a_changed_job_status(self):
        for status, expect_update, expect_critical in (
            ("status-1", [], 0),
            ("status-2", [("bid.mdb", "7", "status-2")], 0),
        ):
            with self.subTest(status=status):
                harness = _SecondPassCoverSheetHarness(self, sql=False, locked=True)
                closes = []
                harness.on_exec = lambda dialog, closes=closes: closes.append(
                    dialog.kwargs["sources"].save_cover_sheet_fn(dialog.get_updates())
                )
                _SecondPassRecordingCoverSheetDialog.updates = {
                    "job_status_uid": status
                }
                harness.open()
                self.assertEqual(closes, [True])
                self.assertEqual(
                    [args for _n, args in harness.calls_named("sync_status")],
                    expect_update,
                )
                self.assertEqual(harness.calls_named("sync_save"), [])
                self.assertEqual(len(harness.critical), expect_critical)

    def test_locked_status_change_reports_failure_and_treats_none_like_empty(self):
        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler.set_ui_event_coordinator(RecordedSaves())
        updated = []

        class Context:
            file_path = "bid.mdb"
            result = WriteReloadResult(write_success=True, reload_success=True)

            def update_bid_job_status(self, status_uid):
                updated.append(status_uid)
                return self.result

        context = Context()
        module = "ost_visualizer.presentation.handlers.cover_sheet_handler"
        for current, new, result, saved, expected in (
            ("", None, True, [], True),
            (None, "", True, [], True),
            ("s", "s", True, [], True),
            (None, "t", True, ["t"], True),
            ("a", "b", False, ["b"], False),
        ):
            with (
                self.subTest(current=current, new=new),
                mock.patch(f"{module}.show_error") as critical,
            ):
                updated.clear()
                if not result:
                    context.result = WriteReloadResult()
                self.assertIs(
                    handler._save_locked_bid_status_change(
                        context, current, {"job_status_uid": new}, "dialog"
                    ),
                    expected,
                )
                self.assertEqual(updated, saved)
                self.assertEqual(critical.call_count, 0 if expected else 1)
        critical.assert_called_once_with(
            "dialog", "Cover Sheet", f"Failed to save job status. {DB_LOCKED_HINT}"
        )

    def test_add_blank_page_reads_the_selected_bid_and_reports_missing_data(self):
        for sql in (True, False):
            with self.subTest(sql=sql):
                harness = _SecondPassCoverSheetHarness(self, sql=sql)
                harness.data = None
                with (
                    mock.patch(
                        "ost_visualizer.presentation.handlers.cover_sheet_handler.confirm",
                        return_value=True,
                    ) as confirm,
                    mock.patch(
                        "ost_visualizer.presentation.handlers.cover_sheet_handler"
                        ".show_error"
                    ) as critical,
                ):
                    self.assertIs(
                        harness.handler.add_blank_page_from_takeoff_tab(), False
                    )
                confirm.assert_called_once_with(
                    harness.window,
                    COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
                    COVER_SHEET_HANDLER_MESSAGE_DO_YOU_WANT_TO_ADD_A,
                )
                critical.assert_called_once_with(
                    harness.window,
                    COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
                    f"Failed to load cover sheet data. {DB_LOCKED_HINT}",
                )
                self.assertEqual(
                    harness.calls,
                    (
                        [("snapshot", ("sql-database", "7"))]
                        if sql
                        else [("read_cover_sheet", ("bid.mdb", "7"))]
                    ),
                )
                self.assertEqual(harness.queued, [])

    def test_add_blank_page_ignores_pages_without_a_sheet_number(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        template = harness.data.pages_without_folder[0]
        template.sheet_no = None
        with mock.patch(
            "ost_visualizer.presentation.handlers.cover_sheet_handler.confirm",
            return_value=True,
        ):
            self.assertIs(harness.handler.add_blank_page_from_takeoff_tab(), True)
        updates = harness.queued[-1][1][2]
        self.assertEqual(updates["pages"][0]["sheet_no"], "00001")

    def test_add_blank_page_returns_false_without_a_selected_bid(self):
        harness = _SecondPassCoverSheetHarness(self, sql=True)
        harness.handler.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: None
        )
        with mock.patch(
            "ost_visualizer.presentation.handlers.cover_sheet_handler.confirm"
        ) as confirm:
            self.assertIs(harness.handler.add_blank_page_from_takeoff_tab(), False)
        confirm.assert_not_called()


_BID_LOCKED_WARNING = (
    None,
    "Cover Sheet",
    "Your change was not saved. The bid is locked.",
)
_LOCKED_BY_STATUS_MESSAGE = (
    "The bid is locked by its job status. These changes were not saved: {fields}. "
    "To save them, choose a job status that does not lock the bid."
)
_LOCK_LOST_MESSAGE = (
    "The edit lock was lost, so the cover sheet cannot be saved right now. "
    "Your changes are still in the cover sheet. Click OK there to try again."
)


class _LockLossHarness(_SecondPassCoverSheetHarness):
    """The real dialog, handler and lease session over a fake SQL queue. The fake
    queue keeps one version for each stored item and stores a save only when the
    versions sent with it still match. No SQL Server is used."""

    def __init__(self, test, *, locked=False, sql=True):
        super().__init__(test, sql=sql, locked=locked)
        self.window = None
        self.handler.window = None
        self.snapshot_statuses = [
            JobStatus(uid="5", name="Open"),
            JobStatus(uid="6", name="Closed", locked=True),
        ]
        self.data.job_statuses = list(self.snapshot_statuses)
        self.data.job_status_uid = "6" if locked else "5"
        self.snapshot_employees = []
        self.snapshot_pay_classes = []
        self.areas = []
        self.replies = []
        self.waiting = []
        self.notices = []
        self.warnings = []
        self.versions = {}
        self.cached = {}
        self.stored = []
        self.steps_ran = False
        harness = self

        def request_collaboration_edit(
            database_id,
            resources,
            callback,
            *,
            dependency_resources=(),
            operation_id="",
            owning_surface="desktop",
        ):
            handle = EditLeaseHandle(
                database_id=database_id,
                draft_id=f"draft-{len(harness.requested) + 1}",
                runtime_generation=len(harness.requested) + 1,
                operation_id=operation_id,
                owning_surface=owning_surface,
                resources=tuple(resources),
                dependency_resources=tuple(dependency_resources),
            )
            harness.requested.append(handle)
            reply = harness.replies.pop(0) if harness.replies else "grant"
            if reply == "grant":
                harness.cached = dict(harness.versions)
                callback(EditLeaseResult(True, handle=handle))
            elif reply == "wait":
                harness.waiting.append((handle, callback))
            else:
                callback(EditLeaseResult(False, reply))

        def edit_versions(_database_id, resources):
            return tuple(
                ExpectedResourceVersion(resource, harness._version(resource))
                for resource in resources
            )

        self.coordinator.request_collaboration_edit = request_collaboration_edit
        self.write.edit_versions = edit_versions

    def _version(self, resource):
        number = self.cached.get(resource.resource_type, 1)
        return ConcurrencyToken(bytes([number]) * 8)

    def changed_by_someone_else(self, resource_type):
        self.versions[resource_type] = self.versions.get(resource_type, 1) + 1

    def lose(self, handle=None):
        lease = handle or self.requested[-1]
        self.event_bus.publish(
            AppEvents.EDIT_LEASE_LOST,
            loss=EditLeaseLoss(
                database_id=lease.database_id,
                draft_id=lease.draft_id,
                runtime_generation=lease.runtime_generation,
                operation_id=lease.operation_id,
                owning_surface=lease.owning_surface,
                resources=lease.resources,
                reason="trust-lost",
            ),
        )
        self.settle()

    def settle(self):
        for _ in range(3):
            QtWidgets.QApplication.processEvents()

    def run_queued_save(self):
        _name, args, callback, kwargs = self.queued[-1]
        self.cached = dict(self.versions)
        for item in kwargs.get("opened_versions", ()):
            number = self.versions.get(item.resource.resource_type, 1)
            if item.expected.value != bytes([number]) * 8:
                callback(self.callback(MutationOutcomeStatus.CONFLICT))
                self.settle()
                return
        self.stored.append(args[-1])
        callback(self.callback())
        self.settle()

    def open(self):
        module = "ost_visualizer.presentation.handlers.cover_sheet_handler."
        dialog_module = "ost_visualizer.presentation.dialogs.cover_sheet.dialog."
        with (
            patch(module + "CoverSheetDialog", _RealCoverSheetDialog),
            patch(module + "exec_with_ost_blocking", self._show_and_drive),
            patch(module + "show_error", self._record_error),
            patch(module + "show_warning", self._record_warning),
            patch(dialog_module + "show_warning", self._record_notice),
            patch(dialog_module + "show_error", self._record_error),
        ):
            self.handler.open_cover_sheet()
        self.test.assertTrue(self.steps_ran)
        return self.dialog

    def open_new_bid(self, project_uid):
        menu = importlib.import_module(
            "ost_visualizer.presentation.controllers.menu_controller"
        )
        controller = menu.MenuController.__new__(menu.MenuController)
        controller.window = None
        controller.icon_provider = _path_support__FakeIconProvider()
        controller._event_bus = self.event_bus
        controller._workspace_state_model = make_workspace_state_model()
        controller._infrastructure_provider = SimpleNamespace(
            get_pdf_page_sizes=lambda _path: []
        )
        controller.ui_access_manager = SimpleNamespace(
            can_create_bid=lambda _file_path, _project_uid: True,
            has_license=lambda: True,
        )
        controller._project_write_service = self.write
        controller._project_read_service = self.read
        controller.project_data = self.project_data
        controller.handlers = SimpleNamespace(cover_sheet=self.handler)
        self.loaded_projects = {project_uid: object()}
        self.project_data.get_settings_defaults_snapshot = lambda _file_path: {}
        self.project_data.get_hierarchy = lambda: SimpleNamespace(
            loaded_files=[
                SimpleNamespace(
                    file_path=self.file_path, bid_projects=self.loaded_projects
                )
            ]
        )
        with (
            patch.object(menu, "CoverSheetDialog", _RealCoverSheetDialog),
            patch.object(menu, "exec_with_ost_blocking", self._show_and_drive),
            patch(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog.show_warning",
                self._record_notice,
            ),
            patch(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog.show_error",
                self._record_error,
            ),
        ):
            controller.new_project_at(self.file_path, project_uid)
        self.test.assertTrue(self.steps_ran)

    def _record_error(self, *args, **_options):
        self.critical.append(args)

    def _record_warning(self, *args, **_options):
        self.warnings.append(args)

    def _record_notice(self, parent, title, message, *_args, **_options):
        self.notices.append((parent, title, message))

    def _show_and_drive(self, dialog, _event_bus):
        self.dialog = dialog
        dialog.show()
        self.settle()
        self.steps_ran = True
        try:
            self.on_exec(dialog)
        finally:
            self.open_at_end = dialog.isVisible()
            self.end_result = dialog.result()
            dialog._operation_pending = False
            dialog.reject()
        return self.end_result


def _RealCoverSheetDialog(*args, **kwargs):
    support = importlib.import_module(
        "tests.presentation.dialogs.cover_sheet.path_support"
    )
    return support.CoverSheetDialog(*args, **kwargs)


class CoverSheetLockLossTests(unittest.TestCase):
    """Owner rule: on SQL the Cover Sheet stays open when its edit lock is lost."""

    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def tearDown(self):
        self.app.processEvents()

    def _open(
        self,
        steps,
        *,
        stored_status=None,
        extra_locked=False,
        extra_open=False,
        **options,
    ):
        harness = _LockLossHarness(self, **options)
        if stored_status is not None:
            harness.data.job_status_uid = stored_status
        if extra_locked or extra_open:
            extra = JobStatus(uid="7", name="Third", locked=extra_locked)
            harness.snapshot_statuses.append(extra)
            harness.data.job_statuses.append(extra)
        harness.on_exec = lambda dialog: steps(harness, dialog)
        harness.open()
        return harness

    def _assert_open_with_notices(self, harness, dialog, count):
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog._closed)
        self.assertTrue(dialog.ok_button.isEnabled())
        self.assertEqual(
            harness.notices, [(dialog, "Cover Sheet", _LOCK_LOST_MESSAGE)] * count
        )

    def _type(self, dialog):
        dialog.edit_notes.setPlainText("Typed notes")
        dialog._tab_widget.setCurrentIndex(1)
        item = dialog.plan_tree.topLevelItem(0)
        dialog.plan_tree.setCurrentItem(item)
        return dialog.get_updates()

    def test_a_lost_lock_keeps_the_sheet_and_everything_typed(self):
        def steps(harness, dialog):
            typed = self._type(dialog)
            current = dialog.plan_tree.currentItem()
            harness.lose()
            harness.lose(harness.requested[0])
            self._assert_open_with_notices(harness, dialog, 1)
            self.assertEqual(dialog.get_updates(), typed)
            self.assertEqual(dialog.edit_notes.toPlainText(), "Typed notes")
            self.assertEqual(dialog._tab_widget.currentIndex(), 1)
            self.assertIs(dialog.plan_tree.currentItem(), current)

        harness = self._open(steps)
        self.assertEqual(harness.queued, [])
        self.assertEqual(harness.stored, [])
        self.assertEqual(harness.ended, [])

    def test_ok_after_the_lock_is_regained_saves_and_closes(self):
        def steps(harness, dialog):
            self._type(dialog)
            harness.lose()
            dialog.accept()
            self.assertEqual(len(harness.requested), 2)
            self.assertIs(
                harness.queued[-1][3]["edit_lease_handle"], harness.requested[1]
            )
            harness.run_queued_save()
            self.assertFalse(dialog.isVisible())
            self.assertEqual(len(harness.notices), 1)

        harness = self._open(steps)
        self.assertEqual([row["notes"] for row in harness.stored], ["Typed notes"])
        self.assertEqual(harness.end_result, QtWidgets.QDialog.DialogCode.Accepted)
        self.assertEqual(harness.ended, [harness.requested[1]])

    def test_ok_while_the_lock_is_still_lost_shows_the_same_message(self):
        def steps(harness, dialog):
            typed = self._type(dialog)
            harness.lose()
            harness.replies = ["held by someone else", "no connection"]
            for count in (2, 3):
                dialog.accept()
                harness.settle()
                self._assert_open_with_notices(harness, dialog, count)
            self.assertEqual(dialog.get_updates(), typed)

        harness = self._open(steps)
        self.assertEqual(harness.queued, [])
        self.assertEqual(harness.critical, [])
        self.assertEqual(harness.ended, [])

    def test_the_sheet_waits_without_closing_while_the_lock_is_requested(self):
        def steps(harness, dialog):
            self._type(dialog)
            harness.lose()
            harness.replies = ["wait"]
            dialog.accept()
            for close in (dialog.accept, dialog.reject, dialog.close):
                close()
            self.assertTrue(dialog.isVisible())
            self.assertFalse(dialog.ok_button.isEnabled())
            self.assertEqual(len(harness.requested), 2)
            handle, answer = harness.waiting.pop()
            answer(EditLeaseResult(True, handle=handle))
            harness.run_queued_save()
            self.assertFalse(dialog.isVisible())

        harness = self._open(steps)
        self.assertEqual(len(harness.stored), 1)

    def test_cancel_close_and_escape_after_a_loss_store_nothing(self):
        def escape(dialog):
            QtWidgets.QApplication.sendEvent(
                dialog,
                QtGui.QKeyEvent(
                    QtCore.QEvent.Type.KeyPress,
                    QtCore.Qt.Key.Key_Escape,
                    QtCore.Qt.KeyboardModifier.NoModifier,
                ),
            )

        for name, leave in (
            ("cancel", lambda dialog: dialog.reject()),
            ("x", lambda dialog: dialog.close()),
            ("escape", escape),
        ):
            with self.subTest(name):

                def steps(harness, dialog, leave=leave):
                    self._type(dialog)
                    harness.lose()
                    self._assert_open_with_notices(harness, dialog, 1)
                    leave(dialog)
                    self.assertFalse(dialog.isVisible())

                harness = self._open(steps)
                self.assertEqual(harness.end_result, 0)
                self.assertEqual((harness.queued, harness.ended), ([], []))
                self.assertEqual(len(harness.requested), 1)

    def test_a_lock_granted_after_the_sheet_is_gone_is_released(self):
        def steps(harness, dialog):
            self._type(dialog)
            harness.lose()
            harness.replies = ["wait"]
            dialog.accept()
            self.assertEqual(len(harness.waiting), 1)

        harness = self._open(steps)
        handle, answer = harness.waiting.pop()
        answer(EditLeaseResult(True, handle=handle))
        self.assertEqual(harness.ended, [handle])
        self.assertEqual(harness.queued, [])

    def test_a_bid_changed_while_the_lock_was_gone_is_not_overwritten(self):
        for resource_type, deletes in (
            ("cover_sheet", False),
            ("bid", False),
            ("pages_collection", False),
            ("conditions_collection", True),
            ("takeoffs_collection", True),
            ("annotations_collection", True),
        ):
            with self.subTest(resource_type):

                def steps(
                    harness, dialog, resource_type=resource_type, deletes=deletes
                ):
                    self._type(dialog)
                    if deletes:
                        dialog._deleted_page_uids.append("p1")
                    harness.lose()
                    harness.changed_by_someone_else(resource_type)
                    for _ in range(2):
                        dialog.accept()
                        harness.run_queued_save()
                        self._assert_open_with_notices(harness, dialog, 1)
                    self.assertEqual(len(harness.presented), 2)
                    self.assertEqual(dialog.edit_notes.toPlainText(), "Typed notes")

                harness = self._open(steps)
                self.assertEqual(harness.stored, [])
                self.assertEqual(len(harness.requested), 2)
                self.assertEqual(harness.ended, [harness.requested[1]])

    def test_changed_page_contents_do_not_stop_a_save_that_deletes_no_page(self):
        for locked in (False, True):
            for resource_type in (
                "conditions_collection",
                "takeoffs_collection",
                "annotations_collection",
            ):
                with self.subTest(resource_type, locked=locked):

                    def steps(
                        harness, dialog, resource_type=resource_type, locked=locked
                    ):
                        if locked:
                            dialog.combo_job_status.setCurrentIndex(0)
                        else:
                            self._type(dialog)
                        harness.lose()
                        harness.changed_by_someone_else(resource_type)
                        dialog.accept()
                        self.assertEqual(
                            [
                                version.resource.resource_type
                                for version in harness.queued[-1][3]["opened_versions"]
                            ],
                            ["cover_sheet", "bid", "pages_collection"],
                        )
                        harness.run_queued_save()
                        self.assertFalse(dialog.isVisible())

                    harness = self._open(steps, locked=locked)
                    self.assertEqual(
                        harness.stored, ["5" if locked else {"notes": "Typed notes"}]
                    )
                    self.assertEqual(harness.presented, [])

    def test_ok_without_a_change_closes_and_asks_for_no_lock(self):
        for lost in (False, True):
            with self.subTest(lost=lost):

                def steps(harness, dialog, lost=lost):
                    if lost:
                        harness.lose()
                    dialog.accept()
                    self.assertFalse(dialog.isVisible())

                harness = self._open(steps)
                self.assertEqual(
                    harness.end_result, QtWidgets.QDialog.DialogCode.Accepted
                )
                self.assertEqual((harness.queued, harness.stored), ([], []))
                self.assertEqual(len(harness.requested), 1)

    def test_each_edited_field_alone_is_queued_for_the_server(self):
        edits = (
            (lambda sheet: sheet.edit_project_name.setText("N"), {"job_name": "N"}),
            (lambda sheet: sheet.edit_notes.setPlainText("T"), {"notes": "T"}),
            (lambda sheet: sheet.edit_job_id.setText("J"), {"job_id": "J"}),
            (lambda sheet: sheet.edit_bid_no.setText("41"), {"bid_no": 41}),
            (
                lambda sheet: sheet.edit_takeoff_increments.setText("3.5"),
                {"takeoff_increments": 3.5},
            ),
            (
                lambda sheet: sheet.combo_job_status.setCurrentIndex(1),
                {"job_status_uid": 6},
            ),
            (
                lambda sheet: sheet.date_edit.setDate(QtCore.QDate(2027, 4, 16)),
                {"bid_date": dt.datetime(2027, 4, 16, 8, 0)},
            ),
        )
        for edit, changes in edits:
            with self.subTest(changes):

                def steps(harness, dialog, edit=edit):
                    edit(dialog)
                    dialog.accept()
                    harness.run_queued_save()
                    self.assertFalse(dialog.isVisible())

                self.assertEqual(self._open(steps).stored, [changes])

    def test_a_bid_locked_meanwhile_is_told_once_and_keeps_the_sheet(self):
        def raises(*_args, **_options):
            raise ActiveBidLockedError

        def steps(harness, dialog):
            typed = self._type(dialog)
            queue = harness.write.queue_cover_sheet_save
            harness.write.queue_cover_sheet_save = raises
            with self.assertLogs(
                "ost_visualizer.presentation.handlers.cover_sheet_handler", "WARNING"
            ):
                dialog.accept()
            harness.write.queue_cover_sheet_save = queue
            self.assertEqual(harness.warnings, [_BID_LOCKED_WARNING])
            self._assert_open_with_notices(harness, dialog, 0)
            dialog.accept()
            harness.queued[-1][2](
                harness.callback(
                    MutationOutcomeStatus.REJECTED,
                    rejection_reason=MutationRejectionReason.BID_LOCKED,
                )
            )
            self.assertEqual(harness.warnings, [_BID_LOCKED_WARNING] * 2)
            self._assert_open_with_notices(harness, dialog, 0)
            self.assertEqual(dialog.get_updates(), typed)
            dialog.accept()
            harness.run_queued_save()
            self.assertFalse(dialog.isVisible())

        harness = self._open(steps)
        self.assertEqual(harness.stored, [{"notes": "Typed notes"}])
        self.assertEqual(harness.critical, [])

    def test_a_locked_bid_whose_lock_was_lost_shows_only_the_lost_message(self):
        def steps(harness, dialog):
            self._type(dialog)
            dialog.accept()
            harness.lose()
            harness.queued[-1][2](
                harness.callback(
                    MutationOutcomeStatus.REJECTED,
                    rejection_reason=MutationRejectionReason.BID_LOCKED,
                )
            )
            harness.settle()
            self._assert_open_with_notices(harness, dialog, 1)

        self.assertEqual(self._open(steps).warnings, [])

    def _saved(self, harness):
        if harness.sql:
            return [(args[2], options) for _name, args, _cb, options in harness.queued]
        return [
            (changes, dict(options))
            for _name, (_file, _bid, changes, *options) in harness.calls_named(
                "sync_save", "sync_status"
            )
        ]

    def _ok(self, harness, dialog):
        dialog.accept()
        if harness.sql and harness.queued:
            harness.run_queued_save()

    def test_unlocking_a_bid_saves_everything_typed_in_one_save(self):
        def typed_after(dialog):
            dialog.combo_job_status.setCurrentIndex(0)
            self._type(dialog)
            dialog.edit_project_name.setText("New name")

        def chosen_again(dialog):
            typed_after(dialog)
            dialog.combo_job_status.setCurrentIndex(1)
            dialog.combo_job_status.setCurrentIndex(0)

        def cleared(dialog):
            typed_after(dialog)
            dialog.combo_job_status.setCurrentIndex(-1)

        for sql in (True, False):
            for stored in ("6", "99"):
                for edit, status in (
                    (typed_after, 5),
                    (chosen_again, 5),
                    (cleared, None),
                ):
                    with self.subTest(edit.__name__, sql=sql, stored=stored):

                        def steps(harness, dialog, edit=edit):
                            edit(dialog)
                            self._ok(harness, dialog)
                            self.assertFalse(dialog.isVisible())

                        harness = self._open(
                            steps, locked=True, sql=sql, stored_status=stored
                        )
                        ((changes, options),) = self._saved(harness)
                        self.assertEqual(
                            changes,
                            {
                                "job_status_uid": status,
                                "job_name": "New name",
                                "notes": "Typed notes",
                            },
                        )
                        self.assertIs(options["opens_locked_bid"], True)
                        self.assertEqual((harness.warnings, harness.critical), ([], []))

    def test_changes_that_a_locked_bid_cannot_take_are_named_and_kept(self):
        for sql in (True, False):
            for index, fields in (
                (1, "Notes"),
                (2, "Job status, Notes"),
            ):
                with self.subTest(sql=sql, fields=fields):

                    def steps(harness, dialog, index=index, fields=fields):
                        dialog.combo_job_status.setCurrentIndex(0)
                        self._type(dialog)
                        dialog.combo_job_status.setCurrentIndex(index)
                        typed = dialog.get_updates()
                        for count in (1, 2):
                            dialog.accept()
                            self.assertTrue(dialog.isVisible())
                            self.assertEqual(
                                harness.warnings,
                                [
                                    (
                                        dialog,
                                        "Cover Sheet",
                                        _LOCKED_BY_STATUS_MESSAGE.format(fields=fields),
                                    )
                                ]
                                * count,
                            )
                        self.assertEqual(self._saved(harness), [])
                        self.assertEqual(dialog.get_updates(), typed)
                        dialog.combo_job_status.setCurrentIndex(0)
                        self._ok(harness, dialog)
                        self.assertFalse(dialog.isVisible())

                    harness = self._open(steps, locked=True, sql=sql, extra_locked=True)
                    self.assertEqual(
                        [changes for changes, _options in self._saved(harness)],
                        [{"job_status_uid": 5, "notes": "Typed notes"}],
                    )

    def test_the_message_names_each_changed_field_once(self):
        names = (
            ("job_status_uid", "Job status"),
            ("job_name", "Project name"),
            ("estimator_uid", "Estimator"),
            ("bid_date", "Bid date"),
            ("bid_no", "No."),
            ("job_id", "Job No."),
            ("notes", "Notes"),
            ("measure_base", "Base measurement"),
            ("takeoff_increments", "Takeoff in increments of"),
            ("page_width", "Page size"),
            ("scale_style", "Scale style"),
            ("scale_factor1", "Scale"),
            ("pages", "Plan Organizer"),
        )
        handler = self._open(lambda *_args: None, locked=True).handler
        data = SimpleNamespace(job_statuses=[])
        module = "ost_visualizer.presentation.handlers.cover_sheet_handler.show_warning"

        def told(updates):
            with patch(module) as warning:
                self.assertTrue(
                    handler._refuses_locked_bid_changes(data, updates, None)
                )
            message = warning.call_args.args[2]
            return message.split("not saved: ")[1].split(". To save")[0]

        for key, name in names[1:]:
            self.assertEqual(told({key: 1}), name)
        for keys, name in (
            (("page_width", "page_height"), "Page size"),
            (("scale_factor1", "scale_factor2"), "Scale"),
        ):
            self.assertEqual(told(dict.fromkeys(keys, 1)), name)
        for key in ("new_folders", "folders", "deleted_page_uids"):
            self.assertEqual(told({key: [1]}), "Plan Organizer")
        self.assertEqual(
            told(
                {
                    **{key: 1 for key, _name in names},
                    "page_height": 1,
                    "scale_factor2": 1,
                    "folders": [1],
                }
            ),
            ", ".join(name for _key, name in names),
        )

    def test_a_refused_unlocking_save_is_told_and_can_be_repeated(self):
        for sql in (True, False):
            with self.subTest(sql=sql):

                def steps(harness, dialog, sql=sql):
                    dialog.combo_job_status.setCurrentIndex(0)
                    typed = self._type(dialog)
                    if sql:
                        dialog.accept()
                        harness.queued[-1][2](
                            harness.callback(
                                MutationOutcomeStatus.REJECTED,
                                rejection_reason=MutationRejectionReason.BID_LOCKED,
                            )
                        )
                        self.assertEqual(harness.warnings, [_BID_LOCKED_WARNING])
                    else:
                        save = harness.write.save_cover_sheet_result
                        harness.write.save_cover_sheet_result = (
                            lambda *_args, **_options: WriteReloadResult()
                        )
                        dialog.accept()
                        harness.write.save_cover_sheet_result = save
                        self.assertEqual(
                            harness.critical,
                            [
                                (
                                    dialog,
                                    "Cover Sheet",
                                    f"Failed to save cover sheet data. {DB_LOCKED_HINT}",
                                )
                            ],
                        )
                    self.assertTrue(dialog.isVisible())
                    self.assertEqual(dialog.get_updates(), typed)
                    self._ok(harness, dialog)
                    self.assertFalse(dialog.isVisible())

                harness = self._open(steps, locked=True, sql=sql)
                self.assertEqual(
                    self._saved(harness)[-1][0],
                    {"job_status_uid": 5, "notes": "Typed notes"},
                )

    def test_a_lost_lock_is_taken_again_before_the_bid_is_unlocked(self):
        def steps(harness, dialog):
            dialog.combo_job_status.setCurrentIndex(0)
            self._type(dialog)
            harness.lose()
            harness.changed_by_someone_else("bid")
            dialog.accept()
            self.assertEqual(len(harness.requested), 2)
            self.assertIs(harness.queued[-1][3]["opens_locked_bid"], True)
            harness.run_queued_save()
            self.assertTrue(dialog.isVisible())

        self.assertEqual(self._open(steps, locked=True).stored, [])

    def test_a_bid_that_was_unlocked_meanwhile_is_saved_like_any_other(self):
        for sql, chosen in itertools.product((True, False), (0, 1)):
            with self.subTest(sql=sql, chosen=chosen):

                def steps(harness, dialog, chosen=chosen):
                    dialog.combo_job_status.setCurrentIndex(0)
                    self._type(dialog)
                    dialog.combo_job_status.setCurrentIndex(chosen)
                    harness.locked = False
                    self._ok(harness, dialog)
                    self.assertFalse(dialog.isVisible())

                harness = self._open(steps, locked=True, sql=sql)
                ((changes, options),) = self._saved(harness)
                self.assertEqual(changes["notes"], "Typed notes")
                self.assertEqual("job_status_uid" in changes, chosen == 0)
                self.assertNotIn("opens_locked_bid", options)

    def test_a_bid_locked_meanwhile_is_not_opened_by_another_status(self):
        for sql in (True, False):
            with self.subTest(sql=sql):

                def steps(harness, dialog):
                    self._type(dialog)
                    dialog.combo_job_status.setCurrentIndex(2)
                    harness.locked = True
                    dialog.accept()
                    self.assertNotIn(
                        "opens_locked_bid",
                        harness.queued[-1][3] if harness.sql else {},
                    )
                    if harness.sql:
                        dialog._operation_pending = False

                harness = self._open(steps, sql=sql, extra_open=True)
                if not sql:
                    self.assertEqual(self._saved(harness), [])
                    self.assertEqual(
                        harness.warnings, [(harness.dialog, *_BID_LOCKED_WARNING[1:])]
                    )

    def test_a_locked_bid_changed_meanwhile_keeps_its_stored_job_status(self):
        def steps(harness, dialog):
            dialog.combo_job_status.setCurrentIndex(0)
            harness.lose()
            harness.changed_by_someone_else("bid")
            dialog.accept()
            self.assertEqual(harness.queued[-1][0], "job_status")
            harness.run_queued_save()
            self.assertTrue(dialog.isVisible())

        harness = self._open(steps, locked=True)
        self.assertEqual(harness.stored, [])

    def test_a_save_without_a_loss_sends_no_opening_versions(self):
        def steps(harness, dialog):
            self._type(dialog)
            dialog.accept()
            self.assertNotIn("opened_versions", harness.queued[-1][3])
            harness.run_queued_save()

        self.assertEqual(len(self._open(steps).stored), 1)

    def test_another_selected_bid_is_never_saved_over(self):
        def steps(harness, dialog):
            self._type(dialog)
            harness.lose()
            harness.handler.ui_state_manager = SimpleNamespace(
                get_selected_bid_ref=lambda: BidRef(harness.file_path, "8")
            )
            dialog.accept()
            harness.settle()
            self._assert_open_with_notices(harness, dialog, 2)

        harness = self._open(steps)
        self.assertEqual(harness.queued, [])
        self.assertEqual(harness.ended, [harness.requested[1]])

    def test_a_committed_save_closes_as_saved_although_the_lock_was_lost(self):
        def steps(harness, dialog):
            self._type(dialog)
            dialog.accept()
            harness.lose()
            self.assertTrue(dialog.isVisible())
            harness.run_queued_save()
            self.assertFalse(dialog.isVisible())

        harness = self._open(steps)
        self.assertEqual(harness.end_result, QtWidgets.QDialog.DialogCode.Accepted)
        self.assertEqual(len(harness.stored), 1)
        self.assertEqual(harness.notices, [])

    def test_a_failed_save_whose_lock_was_lost_shows_only_the_lost_message(self):
        def steps(harness, dialog):
            self._type(dialog)
            dialog.accept()
            harness.lose()
            self.assertEqual(harness.notices, [])
            harness.queued[-1][2](harness.callback(MutationOutcomeStatus.CONFLICT))
            harness.settle()
            self._assert_open_with_notices(harness, dialog, 1)
            self.assertEqual(harness.presented, [])
            dialog.accept()
            harness.run_queued_save()
            self.assertFalse(dialog.isVisible())

        harness = self._open(steps)
        self.assertEqual(len(harness.requested), 2)
        self.assertEqual(len(harness.stored), 1)

    def test_an_unknown_outcome_keeps_waiting_after_a_loss(self):
        def steps(harness, dialog):
            self._type(dialog)
            dialog.accept()
            harness.lose()
            finish = harness.queued[-1][2]
            finish(harness.callback(MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN))
            harness.settle()
            dialog.reject()
            self.assertTrue(dialog.isVisible())
            self.assertFalse(dialog.ok_button.isEnabled())
            self.assertEqual(harness.notices, [])
            finish(harness.callback())
            self.assertFalse(dialog.isVisible())

        harness = self._open(steps)
        self.assertEqual(len(harness.queued), 1)

    def test_a_nested_save_without_the_lock_is_refused(self):
        def steps(harness, dialog):
            harness.lose()
            answers = []
            for save in (
                dialog._save_job_statuses_async_fn,
                dialog._save_employees_async_fn,
                dialog._save_pay_classes_async_fn,
                dialog._save_bid_areas_async_fn,
            ):
                started = save({}, lambda *result: answers.append(result))
                self.assertFalse(started)
            harness.settle()
            self.assertEqual(answers, [(False, None)] * 4)
            self._assert_open_with_notices(harness, dialog, 5)

        harness = self._open(steps)
        self.assertEqual(harness.queued, [])
        self.assertEqual(len(harness.requested), 1)

    def test_a_nested_save_that_was_stored_is_reported_as_stored(self):
        def steps(harness, dialog):
            answers = []
            dialog._save_job_statuses_async_fn(
                {"new": []}, lambda *result: answers.append(result)
            )
            harness.lose()
            harness.queued[-1][2](harness.callback())
            harness.settle()
            self.assertEqual(answers, [(True, {})])
            self._assert_open_with_notices(harness, dialog, 1)

        self._open(steps)

    def test_the_lock_is_asked_for_the_rows_that_exist_now(self):
        def steps(harness, dialog):
            self._type(dialog)
            harness.lose()
            harness.snapshot_statuses.append(JobStatus(uid="7", name="New"))
            harness.areas = [SimpleNamespace(uid="a2")]
            dialog.accept()
            self.assertEqual(len(harness.requested), 2)
            second = harness.requested[1].resources
            self.assertIn(ResourceRef("job_status", "7"), second)
            self.assertIn(ResourceRef("area", "a2", 7), second)
            self.assertEqual(
                set(second)
                - {ResourceRef("job_status", "7"), ResourceRef("area", "a2", 7)},
                set(harness.requested[0].resources),
            )
            self.assertEqual(
                harness.requested[1].dependency_resources,
                harness.requested[0].dependency_resources,
            )

        self._open(steps)

    def test_the_message_belongs_to_the_nested_dialog_that_is_open(self):
        def steps(harness, dialog):
            seen = []

            def lose_inside():
                nested = dialog._active_sub_dialog
                harness.lose()
                seen.append((nested, nested.isVisible(), list(harness.notices)))
                nested.reject()

            QtCore.QTimer.singleShot(0, lose_inside)
            dialog._open_job_statuses_dialog()
            ((nested, visible, notices),) = seen
            self.assertTrue(visible)
            self.assertEqual(notices, [(nested, "Cover Sheet", _LOCK_LOST_MESSAGE)])
            self.assertTrue(dialog.isVisible())

        self._open(steps)

    def test_the_message_waits_for_the_file_picker(self):
        def steps(harness, dialog):
            shown_inside = []

            def pick(*_args, **_options):
                harness.lose()
                shown_inside.extend(harness.notices)
                return [], ""

            with patch.object(QtWidgets.QFileDialog, "getOpenFileNames", pick):
                dialog._import_image_pages()
            harness.settle()
            self.assertEqual(shown_inside, [])
            self._assert_open_with_notices(harness, dialog, 1)

        self._open(steps)

    def test_the_new_bid_window_follows_the_same_rule(self):
        def steps(harness, dialog):
            dialog.edit_project_name.setText("Typed name")
            harness.lose()
            self.assertTrue(dialog.isVisible())
            harness.snapshot_statuses.append(JobStatus(uid="7", name="New"))
            harness.replies = ["held by someone else"]
            dialog.accept()
            harness.settle()
            self.assertTrue(dialog.isVisible())
            self.assertEqual(
                harness.notices, [(dialog, "New Project", _LOCK_LOST_MESSAGE)] * 2
            )
            self.assertEqual(harness.queued, [])
            dialog.accept()
            self.assertIn(
                ResourceRef("job_status", "7"), harness.requested[-1].resources
            )
            self.assertIn(
                ResourceRef("project_bids", "project-1"),
                harness.requested[-1].resources,
            )
            harness.run_queued_save()
            self.assertFalse(dialog.isVisible())

        harness = _LockLossHarness(self)
        harness.on_exec = lambda dialog: steps(harness, dialog)
        harness.open_new_bid("project-1")
        self.assertEqual([row["job_name"] for row in harness.stored], ["Typed name"])
        self.assertEqual(harness.ended, [harness.requested[-1]])

    def test_the_new_bid_window_creates_nothing_in_a_project_that_is_gone(self):
        def steps(harness, dialog):
            harness.lose()
            harness.loaded_projects.clear()
            dialog.accept()
            harness.settle()
            self.assertTrue(dialog.isVisible())
            self.assertEqual(len(harness.notices), 2)
            dialog.reject()

        harness = _LockLossHarness(self)
        harness.on_exec = lambda dialog: steps(harness, dialog)
        harness.open_new_bid("project-1")
        self.assertEqual((harness.queued, harness.stored), ([], []))
        self.assertEqual(harness.ended, [harness.requested[1]])

    def test_the_new_bid_window_needs_its_own_database_loaded(self):
        def steps(harness, dialog):
            harness.lose()
            harness.project_data.get_hierarchy = lambda: SimpleNamespace(
                loaded_files=[
                    SimpleNamespace(
                        file_path="another-database", bid_projects={"project-1": 1}
                    )
                ]
            )
            dialog.accept()
            harness.settle()
            self.assertTrue(dialog.isVisible())

        harness = _LockLossHarness(self)
        harness.on_exec = lambda dialog: steps(harness, dialog)
        harness.open_new_bid("project-1")
        self.assertEqual(harness.queued, [])

    def test_a_new_bid_without_a_project_can_be_saved_after_a_loss(self):
        def steps(harness, dialog):
            dialog.edit_project_name.setText("Without a project")
            harness.lose()
            harness.loaded_projects.clear()
            self.assertEqual(
                harness.notices, [(dialog, "New Project", _LOCK_LOST_MESSAGE)]
            )
            dialog.accept()
            self.assertEqual(len(harness.notices), 1)
            self.assertEqual(len(harness.requested), 2)
            self.assertIn(
                ResourceRef("project_bids", "orphan"), harness.requested[-1].resources
            )
            self.assertEqual(
                [(name, args[:2]) for name, args, *_rest in harness.queued],
                [("bid_create", ("sql-database", None))],
            )
            self.assertTrue(dialog.isVisible())
            harness.run_queued_save()
            self.assertFalse(dialog.isVisible())

        harness = _LockLossHarness(self)
        harness.on_exec = lambda dialog: steps(harness, dialog)
        harness.open_new_bid(None)
        self.assertEqual(
            [row["job_name"] for row in harness.stored], ["Without a project"]
        )
        self.assertEqual(harness.ended, [harness.requested[-1]])


def _second_pass_unexpected_modal(name):
    def refuse(*_args, **_kwargs):
        raise _unexpected_modal_call_patch(name)

    return refuse


_second_pass_modal_guards = []


def setUpModule():
    """A regression that reaches a real modal dialog fails fast instead of hanging the
    whole run (a stuck QMessageBox freezes the test process); tests that expect a
    dialog patch it themselves, which takes precedence over this module default."""
    for name in (
        "show_error",
        "confirm",
        "exec_with_ost_blocking",
        "CoverSheetDialog",
    ):
        guard = patch(
            "ost_visualizer.presentation.handlers.cover_sheet_handler." + name,
            side_effect=_second_pass_unexpected_modal(name),
        )
        guard.start()
        _second_pass_modal_guards.append(guard)


def tearDownModule():
    while _second_pass_modal_guards:
        _second_pass_modal_guards.pop().stop()


class CoverSheetHandlerPdfPageNamingTests(unittest.TestCase):
    """The Cover Sheet reads Options > Name imported PDF pages on each import."""

    def handler(self, config_service):
        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler._config_service = config_service
        return handler

    def test_the_current_option_is_read_on_every_call(self):
        snapshot = SimpleNamespace(pdf_page_naming="file_name")
        handler = self.handler(SimpleNamespace(get_config_snapshot=lambda: snapshot))
        self.assertEqual(handler._pdf_page_naming(), "file_name")
        snapshot.pdf_page_naming = "extracted"
        self.assertEqual(handler._pdf_page_naming(), "extracted")

    def test_without_a_config_service_the_extracted_name_is_used(self):
        self.assertEqual(self.handler(None)._pdf_page_naming(), "extracted")
