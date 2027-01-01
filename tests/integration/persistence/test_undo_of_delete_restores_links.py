"""The delete and the undo of plan items through the write service, in one transaction
each, on Access and shared databases."""

import json
import logging
import unittest
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.collaboration_dtos import (
    DatabaseMutationResult,
    DurableOperationResult,
    MutationOutcomeStatus,
    PlanItemsPastePayload,
)
from ost_visualizer.application.dtos.collaboration_resource_catalog import (
    annotation_resource_id,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteService,
)
from ost_visualizer.application.services.sql_collaboration_coordinator import (
    SqlCollaborationCoordinator,
)
from ost_visualizer.application.use_cases.project.delete_annotations_use_case import (
    DeleteAnnotationsUseCase,
)
from ost_visualizer.application.use_cases.project.delete_takeoffs_use_case import (
    DeleteTakeoffsUseCase,
)
from ost_visualizer.application.use_cases.project.insert_annotations_use_case import (
    InsertAnnotationsUseCase,
)
from ost_visualizer.application.use_cases.project.insert_takeoffs_use_case import (
    InsertTakeoffsUseCase,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.infrastructure.sql.writer import SqlProjectWriter
from ost_visualizer.presentation.handlers.plan_view_action_handler import (
    PlanViewActionHandler,
)
from ost_visualizer.presentation.services.annotation_write_coordinator import (
    AnnotationWriteCoordinator,
)
from tests.application.services.test_project_write_service import _CapturedQueueProvider
from tests.helpers import skips
from tests.helpers.sql.sqlite_v1_database import (
    V1SqliteDatabase,
    sql_reader_on,
    sql_writer_on,
)
from tests.integration.persistence import test_deleted_plan_items_return as rows

_TABLES = ("BidTakeoffs", "BidALines", "BidDimensions", "BidArrows", "BidPercents")
_COUNT_SQL = "SELECT COUNT(*) FROM {table}"
_GUIDS_SQL = "SELECT [GUID] FROM [BidTakeoffs] ORDER BY [UID]"
_SET_GUID_SQL = "UPDATE [BidTakeoffs] SET [GUID]=? WHERE [UID]=?"
_TEXTS_SQL = "SELECT [Name], [BidLayerUID] FROM [BidTexts] ORDER BY [UID]"
_SET_TEXT_LAYER_SQL = "UPDATE [BidTexts] SET [BidLayerUID]=? WHERE [UID]=?"
_DELETE_LAYER_SQL = "DELETE FROM [BidLayers] WHERE [UID]=?"


class _UndoOfDelete:
    def setUp(self):
        super().setUp()
        service = ProjectWriteService.__new__(ProjectWriteService)
        service.logger = logging.getLogger(__name__)
        service._bid_write_guard = Mock()
        service._bid_write_guard.blocks_active_locked_bid_write.return_value = False
        service._delete_takeoffs = DeleteTakeoffsUseCase(self.writer)
        service._insert_takeoffs = InsertTakeoffsUseCase(self.writer)
        service._delete_annotations = DeleteAnnotationsUseCase(self.writer)
        service._insert_annotations = InsertAnnotationsUseCase(self.writer)
        service._mutation_executor = SimpleNamespace(
            verify_plan_items_exist=lambda *_arguments, **_options: None
        )
        service._event_bus = Mock()
        service._stored_setting_readers = None
        service._project_data = SimpleNamespace(get_current_bid_ref=lambda: None)
        service._execute_database_mutation = self.mutate
        service._execute_edit_mutation = self.mutate
        service.uses_sql_collaboration_mutations = lambda _database: self.shared
        self.provider = _CapturedQueueProvider()
        service._sql_collaboration_provider = lambda: self.provider
        self.service = service

    def mutate(self, _database, _resources, operation, **options):
        self.required = options["guards"].required_existing
        with self.transaction():
            value = operation(Mock())
        self.stored_result = SqlProjectWriter._serialize_operation_result(value)
        return DatabaseMutationResult(
            str(uuid.uuid4()), MutationOutcomeStatus.COMMITTED, value=value
        )

    def run_service(self, name, *arguments):
        if not self.shared:
            return getattr(self.service, f"execute_{name}_local")(
                self.database,
                *arguments,
                publish_database_refreshed_after_write=False,
            )
        getattr(self.service, f"queue_{name}")(
            self.database,
            *arguments,
            Mock(),
            owning_surface="main-plan",
        )
        return self.provider.requests[-1][1]()

    def delete_items(self, takeoffs, annotations=()):
        result = self.run_service(
            "plan_items_delete",
            self.bid,
            list(takeoffs),
            [(item.uid, item.annotation_type) for item in annotations],
        )
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        return result.authoritative_result.removed_takeoff_rows

    def undo(self, removed, takeoffs, annotations=(), moved=()):
        spec = InsertTakeoffSpec(self.condition, self.page, None, list(rows._PLACE))
        return self.run_service(
            "plan_items_paste",
            PlanItemsPastePayload(
                source_bid_uid=self.bid,
                destination_bid_uid=self.bid,
                takeoff_source_uids=tuple(takeoffs),
                takeoff_specs=(spec,) * len(takeoffs),
                annotation_source_uids=tuple(
                    annotation_resource_id(item.annotation_type, item.uid)
                    for item in annotations
                ),
                annotation_specs=tuple(
                    AnnotationWriteCoordinator.annotation_specs_from_saved(
                        list(annotations)
                    )
                ),
                removed_takeoff_rows=removed,
                moved_takeoff_uids=tuple(moved),
            ),
        )

    def linked_items(self):
        for kind, _table in rows._LINKED:
            self.annotate(
                kind, BidTakeoffFromUID=self.first, BidTakeoffToUID=self.second
            )
        self.refer(self.second, "TypGroupTakeoffUID", int(self.first))
        self.refer(self.first, "TypPageTakeoffUID", int(self.third))
        self.execute(
            rows._PERCENT_SQL, 5, int(self.first), 40.0, None, int(self.page), None
        )
        return self.saved_annotations()

    def counts(self):
        return [self.execute(_COUNT_SQL.format(table=table))[0][0] for table in _TABLES]

    def restored_uid(self, result):
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        return dict(dict(result.authoritative_result.created_uid_maps)["takeoffs"])[
            self.first
        ]

    def test_a_delete_and_its_undo_bring_back_every_link_again_and_again(self):
        saved = self.linked_items()
        before = self.counts()
        for _step in range(2):
            removed = self.delete_items([self.first], saved)
            self.assertEqual(self.counts(), [2, 0, 0, 0, 0])
            self.assertIsNone(self.references(self.second)[0])
            result = self.undo(removed, [self.first], saved)
            self.first = self.restored_uid(result)
            self.assertEqual(self.counts(), before)
            self.assertEqual(self.references(self.second)[0], int(self.first))
            self.assertEqual(self.references(self.first)[1], int(self.third))
            links = (int(self.first), int(self.second))
            for _kind, table in rows._LINKED:
                stored = self.execute(rows._LINKS_SQL.format(table=f"[{table}]"))
                self.assertEqual([tuple(row) for row in stored], [links])
            ((_uid, owner, percent, *_rest),) = self.execute(rows._PERCENTS_SQL)
            self.assertEqual((owner, percent), (int(self.first), 40.0))
            saved = self.saved_annotations()

    def text(self, layer):
        uid = self.annotate("text", Text="Note")
        self.execute(_SET_TEXT_LAYER_SQL, layer, int(uid))
        return f"text/{uid}"

    def text_layers(self):
        return [row[1] for row in self.execute(_TEXTS_SQL)]

    def test_nothing_stored_changes_through_a_delete_and_its_undo(self):
        layer = self.annotation_layer()
        self.text(None)
        self.text(layer)
        for uid, guid in ((self.first, "{A}"), (self.second, None)):
            self.execute(_SET_GUID_SQL, guid, int(uid))
        data = self.reader.get_bid_data(self.database, self.bid)
        deleted = [item for item in data[1] if item.uid in (self.first, self.second)]
        self.assertEqual(len(deleted), 2)
        extras = {item.uid: {**data[9][item.uid], "GUID": "{OLD}"} for item in deleted}
        saved = self.saved_annotations()
        removed = self.delete_items([item.uid for item in deleted], saved)
        self.assertEqual(self.text_layers(), [])
        handler = PlanViewActionHandler.__new__(PlanViewActionHandler)
        handler._annotation_writes = AnnotationWriteCoordinator
        payload = handler._delete_restore_payload(
            BidRef(self.database, self.bid), deleted, saved, extras, removed
        )
        self.execute(_SET_GUID_SQL, "{C}", int(self.third))
        result = self.run_service("plan_items_paste", payload)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.text_layers(), [None, layer])
        self.assertEqual(result.authoritative_result.replaced_annotation_layers, ())
        self.assertEqual([r[0] for r in self.execute(_GUIDS_SQL)], ["{C}", "{A}", None])

    def layer(self, name="Walls"):
        return int(self.writer.insert_layer(self.database, self.bid, name, 0))

    def test_a_text_whose_layer_was_deleted_returns_on_the_annotation_layer(self):
        layer, walls = self.annotation_layer(), self.layer()
        doors = self.layer("Doors")
        lost = self.text(walls)
        self.text(layer)
        self.text(doors)
        saved = self.saved_annotations()
        removed = self.delete_items([self.first], saved)
        self.execute(_DELETE_LAYER_SQL, walls)
        result = self.undo(removed, [self.first], saved)
        self.restored_uid(result)
        self.assertEqual(self.text_layers(), [layer, layer, doors])
        self.assertEqual(
            result.authoritative_result.replaced_annotation_layers,
            ((lost, str(layer)),),
        )
        self.assertNotIn("layer", {item.resource_type for item in self.required})

    def test_a_text_whose_layer_was_deleted_has_none_without_an_annotation_layer(self):
        walls = self.layer()
        lost = self.text(walls)
        saved = self.saved_annotations()
        removed = self.delete_items([self.first], saved)
        self.execute(_DELETE_LAYER_SQL, walls)
        self.execute(_DELETE_LAYER_SQL, self.annotation_layer())
        result = self.undo(removed, [self.first], saved)
        self.restored_uid(result)
        self.assertEqual(self.text_layers(), [None])
        self.assertEqual(
            result.authoritative_result.replaced_annotation_layers, ((lost, ""),)
        )

    def test_a_layer_number_of_another_bid_is_a_missing_layer(self):
        layer = self.annotation_layer()
        other = self.writer.create_bid(self.database, None, {"job_name": "Other"})
        foreign = self.writer.insert_layer(self.database, other, "Walls", 0)
        self.text(int(foreign))
        saved = self.saved_annotations()
        result = self.undo(self.delete_items([], saved), [], saved)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.text_layers(), [layer])

    def test_a_line_shown_on_a_missing_layer_has_no_layer_to_replace(self):
        self.annotate("line")
        (line,) = self.saved_annotations()
        line.layer_uid = "990"
        result = self.undo(self.delete_items([], [line]), [], [line])
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(result.authoritative_result.replaced_annotation_layers, ())

    def test_an_item_follows_a_linked_takeoff_that_has_a_new_number(self):
        self.annotate("line", BidTakeoffFromUID=self.first)
        saved = self.saved_annotations()
        self.delete_items([], saved)
        removed = self.delete_items([self.first])
        self.place(1)
        result = self.undo(removed, [self.first])
        current = self.restored_uid(result)
        self.undo(None, [], saved, moved=((self.first, current),))
        stored = self.execute(rows._LINKS_SQL.format(table="[BidALines]"))
        self.assertEqual([tuple(row) for row in stored], [(int(current), None)])

    def test_a_takeoff_follows_a_linked_takeoff_that_has_a_new_number(self):
        self.refer(self.third, "TypGroupTakeoffUID", int(self.first))
        self.refer(self.first, "TypPageTakeoffUID", int(self.third))
        removed = self.delete_items([self.first])
        (moved,) = self.place(1)
        result = self.undo(removed, [self.first], moved=((self.third, moved),))
        new = self.restored_uid(result)
        self.assertEqual(self.references(moved)[0], int(new))
        self.assertEqual(self.references(new)[1], int(moved))

    def test_the_undo_restores_the_percent_entries_of_a_takeoff_without_links(self):
        self.execute(rows._PERCENT_SQL, 5, int(self.first), 40.0, None, None, None)
        removed = self.delete_items([self.first])
        self.assertEqual(self.execute(rows._PERCENTS_SQL), [])
        new = self.restored_uid(self.undo(removed, [self.first]))
        ((_uid, owner, percent, *_rest),) = self.execute(rows._PERCENTS_SQL)
        self.assertEqual((owner, percent), (int(new), 40.0))

    def delete_with_a_lost_labor_activity(self):
        for activity in (31, 32):
            self.execute(rows._ACTIVITY_SQL, activity, int(self.condition))
        for uid, percent, activity in ((5, 40.0, 31), (6, 60.0, 32), (7, 80.0, None)):
            self.execute(
                rows._PERCENT_SQL, uid, int(self.first), percent, activity, None, None
            )
        removed = self.delete_items([self.first])
        self.execute("DELETE FROM [BidLaborActivity] WHERE [UID]=31")
        return removed

    def test_the_undo_counts_the_percent_entry_of_a_deleted_labor_activity(self):
        removed = self.delete_with_a_lost_labor_activity()
        result = self.undo(removed, [self.first])
        new = int(self.restored_uid(result))
        self.assertEqual(result.authoritative_result.percents_left_out, 1)
        self.assertEqual(
            [tuple(row)[1:4] for row in self.execute(rows._PERCENTS_SQL)],
            [(new, 60.0, 32), (new, 80.0, None)],
        )

    def test_an_undo_that_restores_everything_counts_no_percent_entry(self):
        saved = self.linked_items()
        removed = self.delete_items([self.first], saved)
        result = self.undo(removed, [self.first], saved)
        self.assertEqual(result.authoritative_result.percents_left_out, 0)

    def test_an_undo_that_fails_at_its_last_step_leaves_nothing_behind(self):
        saved = self.linked_items()
        removed = self.delete_items([self.first], saved)
        before = self.counts()
        self.service._insert_annotations = SimpleNamespace(
            execute=lambda *_arguments, **_options: [],
            with_existing_layers=lambda _database, _bid, specs: specs,
        )
        try:
            result = self.undo(removed, [self.first], saved)
        except RuntimeError:
            result = None
        if result is not None:
            self.assertNotEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.references(self.second)[0], None)


@skips.requires_access
class AccessUndoOfDeleteTests(_UndoOfDelete, rows._PlanItems, unittest.TestCase):
    shared = False
    open_backend = rows.AccessDeletedPlanItemsTests.open_backend
    execute = rows.AccessDeletedPlanItemsTests.execute

    def transaction(self):
        return self.writer._connection(self.database)


class _TransactionalDatabase(V1SqliteDatabase):
    depth = 0

    @contextmanager
    def lease(self):
        if self.depth:
            yield SimpleNamespace(
                cursor=self.outer.cursor, commit=lambda: None, rollback=lambda: None
            )
            return
        with super().lease() as self.outer:
            self.depth = 1
            try:
                yield self.outer
            finally:
                self.depth = 0


class SharedDatabaseUndoOfDeleteTests(
    _UndoOfDelete, rows._PlanItems, unittest.TestCase
):
    shared = True
    execute = rows.SharedDatabaseDeletedPlanItemsTests.execute

    def open_backend(self):
        self.database = "shared"
        self.backend = _TransactionalDatabase()
        self.addCleanup(self.backend.close)
        self.backend.insert("Settings", NextBidNo=1)
        self.writer = sql_writer_on(self.backend)
        # The T-SQL delete batch cannot run on sqlite; the shared statements can.
        self.writer._run_delete_takeoffs = lambda *arguments: (
            access.MdbWriter._run_delete_takeoffs(self.writer, *arguments)
        )
        self.reader = sql_reader_on(self.backend)

    def transaction(self):
        return self.writer._connection(self.database)

    def recovered_answer(self, stored_result):
        request = self.provider.requests[-1][0]
        return SqlCollaborationCoordinator._recovered_authoritative_result(
            request,
            DurableOperationResult(
                database_id=request.database_id,
                operation_id=request.operation_id,
                found=True,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                result_format_version=1,
                result_payload=stored_result,
            ),
        )

    def test_an_undo_whose_save_answer_was_lost_still_counts_the_left_out_entry(self):
        self.undo(self.delete_with_a_lost_labor_activity(), [self.first])
        recovered = self.recovered_answer(self.stored_result)
        self.assertEqual(recovered.percents_left_out, 1)
        damaged = json.loads(self.stored_result)
        damaged["value"]["percents_left_out"] = "one"
        self.assertIsNone(self.recovered_answer(json.dumps(damaged)))

    def test_an_undo_whose_save_answer_was_lost_still_names_the_replaced_layer(self):
        layer, walls = self.annotation_layer(), self.layer()
        lost = self.text(walls)
        saved = self.saved_annotations()
        removed = self.delete_items([self.first], saved)
        self.execute(_DELETE_LAYER_SQL, walls)
        self.undo(removed, [self.first], saved)
        recovered = self.recovered_answer(self.stored_result)
        self.assertEqual(recovered.replaced_annotation_layers, ((lost, str(layer)),))
        for layers in ([], {lost: 7}):
            damaged = json.loads(self.stored_result)
            damaged["value"]["annotation_layers"] = layers
            self.assertIsNone(self.recovered_answer(json.dumps(damaged)))

    def test_a_delete_whose_save_answer_was_lost_still_knows_the_guid(self):
        self.execute(_SET_GUID_SQL, "{A}", int(self.first))
        self.delete_items([self.first])
        recovered = self.recovered_answer(self.stored_result)
        self.assertEqual(recovered.removed_takeoff_rows.guids, ((self.first, "{A}"),))

    def test_the_undo_of_a_delete_whose_save_answer_was_lost_restores_every_link(self):
        saved = self.linked_items()
        before = self.counts()
        self.delete_items([self.first], saved)
        recovered = self.recovered_answer(self.stored_result)
        self.assertIsNotNone(recovered)
        result = self.undo(recovered.removed_takeoff_rows, [self.first], saved)
        new = self.restored_uid(result)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.references(self.second)[0], int(new))
        self.assertEqual(self.references(new)[1], int(self.third))
        ((_uid, owner, percent, *_rest),) = self.execute(rows._PERCENTS_SQL)
        self.assertEqual((owner, percent), (int(new), 40.0))
