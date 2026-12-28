"""The delete and the undo of plan items through the write service, in one transaction
each, on Access and shared databases."""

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
from ost_visualizer.infrastructure.sql.writer import SqlProjectWriter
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

    def mutate(self, _database, _resources, operation, **_options):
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

    def test_an_undo_that_fails_at_its_last_step_leaves_nothing_behind(self):
        saved = self.linked_items()
        removed = self.delete_items([self.first], saved)
        before = self.counts()
        self.service._insert_annotations = SimpleNamespace(
            execute=lambda *_arguments, **_options: []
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

    def test_the_undo_of_a_delete_whose_save_answer_was_lost_restores_every_link(self):
        saved = self.linked_items()
        before = self.counts()
        self.delete_items([self.first], saved)
        request = self.provider.requests[-1][0]
        recovered = SqlCollaborationCoordinator._recovered_authoritative_result(
            request,
            DurableOperationResult(
                database_id=request.database_id,
                operation_id=request.operation_id,
                found=True,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                result_format_version=1,
                result_payload=self.stored_result,
            ),
        )
        self.assertIsNotNone(recovered)
        result = self.undo(recovered.removed_takeoff_rows, [self.first], saved)
        new = self.restored_uid(result)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.references(self.second)[0], int(new))
        self.assertEqual(self.references(new)[1], int(self.third))
        ((_uid, owner, percent, *_rest),) = self.execute(rows._PERCENTS_SQL)
        self.assertEqual((owner, percent), (int(new), 40.0))
