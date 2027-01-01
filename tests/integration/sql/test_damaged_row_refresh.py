"""A row damaged outside the app affects only its own bid (owner answer 217 (b)).

Client A runs the real coordinator, worker, change reader and reconciliation on
the v1 tables; client B commits to the shared model feed. No server is used.
"""

from __future__ import annotations

import logging
import tempfile
import time
import unittest
import uuid
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import create_autospec, patch

from ost_visualizer.application.dtos.ai_changeset_write_dtos import (
    AiChangesetWritePlan,
    AiTakeoffWrite,
)
from ost_visualizer.application.dtos.collaboration_dtos import (
    ChangeOperation,
    CollaborationMutationType,
    DamagedRow,
    DatabaseChange,
    DatabaseChangeBatch,
    DatabaseChangePollResult,
    DatabaseMutationResult,
    MutationOutcomeStatus,
    PlanItemsPastePayload,
    ResourceRef,
    SynchronizationState,
)
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.active_bid_write_guard import (
    ActiveBidWriteGuard,
)
from ost_visualizer.application.services.annotation_write_service import (
    AnnotationWriteUseCases,
)
from ost_visualizer.application.services.conflict_resolution_service import (
    ConflictResolutionService,
)
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteUseCases,
)
from ost_visualizer.application.services.remote_change_reconciliation_service import (
    RemoteChangeReconciliationService,
)
from ost_visualizer.application.use_cases.project.load_bid_use_case import (
    LoadBidUseCase,
    PreparedBidLoad,
)
from ost_visualizer.domain.aggregates.ost_aggregate import OstAggregate
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.entities.file_results import BidLoadResult
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyBidInfo,
    HierarchyData,
    HierarchyFileEntry,
    HierarchyPageInfo,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.repositories.i_project_repository import IProjectRepository
from ost_visualizer.domain.services.file_manager_service import FileManager
from ost_visualizer.domain.services.project_data_service import ProjectDataService
from ost_visualizer.infrastructure.database.bid_owned_identity import (
    MalformedBidOwnedUidError,
)
from ost_visualizer.infrastructure.logging.logger_factory import LoggerFactory
from ost_visualizer.infrastructure.mdb.components.serialization import encode_position
from ost_visualizer.infrastructure.persistence.repositories import (
    file_project_repository,
    json_waiting_sql_change_journal,
)
from ost_visualizer.infrastructure.sql.remote_change_reader import (
    SqlRemoteChangeReader,
)
from ost_visualizer.presentation.services.undo_redo_service import UndoRedoService
from tests.application.services.write_permission_support import (
    _ForbiddenUseCase,
    build_project_write_service,
)
from tests.helpers.app_composition import compose_isolated_application
from tests.helpers.sql import sqlite_v1_database as v1
from tests.helpers.sql.two_session_model import TwoSessionModel, entity

_NEW_LINE = (0.0, 0.0, 10.0, 0.0)
_POSITION = encode_position(list(_NEW_LINE))
_BIDS = (8, 9)


class _Cursor(v1._Cursor):
    """The joined statements, change version and transaction verbs of a refresh."""

    def __init__(self, lease) -> None:
        super().__init__(lease.database)
        self._version = lease.version
        self._left = []

    def execute(self, sql, *params):
        if sql.startswith("SET TRANSACTION") or sql == "BEGIN TRANSACTION":
            return self
        if sql == "SELECT CHANGE_TRACKING_CURRENT_VERSION()":
            return super().execute(f"SELECT {self._version()}")
        values = list(params)
        self._left = []
        for part in sql.split("; "):
            count = part.count("?")
            self._left.append((part, values[:count]))
            del values[:count]
        self.nextset()
        return self

    def nextset(self):
        if not self._left:
            return False
        sql, params = self._left.pop(0)
        super().execute(sql, *params)
        return True


class _Lease(v1._Lease):
    def __init__(self, database, version) -> None:
        super().__init__(database)
        self.database = database
        self.version = version

    def cursor(self):
        return _Cursor(self)


class _Refresh:
    def __init__(self, journal=None) -> None:
        self.db = v1.V1SqliteDatabase()
        self.model = TwoSessionModel()
        shared = self.model.database
        for bid in _BIDS:
            self._seed(shared, bid)
        self.notices = []
        self.reader = v1.sql_reader_on(self.db)
        self.reader._inspector = SimpleNamespace(inspect_connection=lambda _lease: None)
        self.reader._validator = SimpleNamespace(
            validate=lambda _found: SimpleNamespace(is_valid=True)
        )
        self.reader._descriptor_registry = SimpleNamespace(
            resolve=lambda database_id: SimpleNamespace(
                database_id=database_id, display_name="Shared"
            )
        )
        self.connect("A", journal)
        self.b = self.model.add_client("B")

    def _seed(self, shared, bid) -> None:
        uid = bid * 10
        insert = self.db.insert
        insert("Bids", UID=bid, JobName=f"Bid {bid}")
        insert("BidLayers", UID=uid, BidUID=bid, Name="Walls", Show=1)
        insert("BidPages", UID=uid, BidUID=bid, Name=f"Sheet {uid}", Sequence=1)
        insert("BidAreas", UID=uid, BidUID=bid, Name="Area")
        insert("BidConditionFolders", UID=uid, BidUID=bid, Name="Folder")
        insert(
            "BidConditions", UID=uid, BidUID=bid, Name="Wall", Type=1, BidLayerUID=uid
        )
        insert(
            "BidTexts",
            UID=uid,
            BidUID=bid,
            BidPageUID=uid,
            Name="Note",
            Position=_POSITION,
        )
        text = str(uid)
        shared.seed("bid", {"name": "b"}, uid=str(bid), bid=bid)
        for kind in ("page", "condition", "layer", "area"):
            shared.seed(kind, {"name": kind}, uid=text, bid=bid)
        shared.seed("annotation", {"text": "n"}, uid=f"text/{text}", bid=bid)
        for index in range(2):
            insert(
                "BidTakeoffs",
                UID=uid + index,
                BidUID=bid,
                BidConditionUID=uid,
                BidPageUID=uid,
                Position=_POSITION,
            )
            shared.seed(
                "takeoff",
                {"x": 0, "page": text, "condition": text},
                uid=str(uid + index),
                bid=bid,
            )

    def connect(self, name, journal) -> None:
        a = self.a = self.model.add_client(
            name, waiting_journal=journal, cached_versions=True
        )
        a.events.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message="", **_event: self.notices.append(message),
        )
        lease = _Lease(self.db, lambda: self.model.database.version)
        remote = SqlRemoteChangeReader.__new__(SqlRemoteChangeReader)
        remote._reader = self.reader
        remote._connections = SimpleNamespace(
            connection=lambda _request, autocommit=False: nullcontext(lease)
        )
        remote._requests = SimpleNamespace(request=lambda *_a, **_k: None)
        bids = [
            HierarchyBidInfo(
                str(bid),
                f"Bid {bid}",
                pages_without_folder=[
                    HierarchyPageInfo(str(bid * 10), f"Sheet {bid * 10}")
                ],
            )
            for bid in _BIDS
        ]
        repository = create_autospec(IProjectRepository, instance=True)
        repository.register_loaded_hierarchy.side_effect = lambda file_entry, _types: (
            HierarchyData([file_entry])
        )
        manager = FileManager(repository)
        self.project = OstAggregate(manager)
        self.project.set_hierarchy(
            HierarchyData([HierarchyFileEntry(a.database_id, orphan_bids=bids)])
        )
        self.data = ProjectDataService(self.project)
        self.loader = LoadBidUseCase(
            self.project,
            self.data,
            SimpleNamespace(
                prepare_bid_load=self._load, apply_bid_load=lambda _path: None
            ),
            SimpleNamespace(load_bid=lambda *_a: None),
            SimpleNamespace(uses_sql_workspace=lambda _path: False),
        )
        real = RemoteChangeReconciliationService(
            self.data, a.events, a.tokens, a.drafts, ConflictResolutionService()
        )
        self.loader.set_damaged_row_namer(real.name_damaged_shared_rows)
        real.local = {}
        a.reconciliation = real
        a.coordinator._reconciliation = real
        a.coordinator._remote_reader = remote
        poll, hydrate = a.store.poll_changes, a.store.hydrate_operation

        def poll_changes(*args):
            polled = poll(*args)
            return DatabaseChangePollResult(
                observed_batch=polled.observed_batch,
                remote_batch=remote.hydrate_connection(
                    polled.remote_batch.batch, lease
                ),
            )

        a.store.poll_changes = poll_changes
        a.store.hydrate_operation = lambda *args: remote.hydrate_connection(
            hydrate(*args).batch, lease
        )

    def _load(self, bid, path):
        parser = file_project_repository.MdbFileParser.__new__(
            file_project_repository.MdbFileParser
        )
        parser.parser = self.reader
        return parser.load_bid_data(path, bid)

    def open(self, bid="8") -> None:
        self.model.open(self.a)
        self.model.open(self.b)
        self.open_bid(bid)
        self.rounds(4)

    def open_bid(self, bid) -> None:
        ref = BidRef(self.a.database_id, bid)
        self.loader.apply_prepared(ref, self.loader.prepare(ref))
        self.a.coordinator.update_presence(self.a.database_id, bid, None)

    def execute(self, sql) -> None:
        self.db.connection.execute(sql)
        self.db.connection.commit()

    def b_edits(self, kind, uid, sql=()) -> None:
        self.b.submit(
            "edit",
            [_resource(kind, uid)],
            [("update", (kind, uid), {"x": 1}, None)],
            data_writer=lambda: [self.execute(line) for line in sql],
        )

    def a_edits(self, uid, value) -> None:
        self.a.submit(
            "mine",
            [entity("takeoff", uid)],
            [("update", ("takeoff", uid), {"x": value}, None)],
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            cache_checked=True,
        )

    def rounds(self, count=12) -> None:
        for _round in range(count):
            self.model.round()
            time.sleep(0.002)

    def stored(self, uid):
        return self.model.database.rows[("takeoff", uid)]["x"]

    def shown_takeoffs(self) -> dict:
        return {
            t.uid: (t.page_uid, t.condition_uid, t.rotation)
            for t in self.project.bid_takeoffs
        }

    def close(self) -> None:
        self.model.close()
        self.db.close()


def _resource(kind, uid) -> ResourceRef:
    found = entity(kind, uid)
    return ResourceRef(
        found.resource_type, found.resource_id, int(uid.split("/")[-1]) // 10
    )


_BAD_TAKEOFF_SQL = (
    "INSERT INTO BidTakeoffs (UID, BidUID, BidConditionUID, BidPageUID, Position) "
    "SELECT {uid}, BidUID, BidConditionUID, BidPageUID, Position FROM BidTakeoffs "
    "WHERE UID={own}"
)


def _bad_takeoff(bid, uid=0) -> str:
    return _BAD_TAKEOFF_SQL.format(uid=uid, own=bid * 10)


_DAMAGE = {
    "takeoff without a page": (
        ("takeoff", "80"),
        "UPDATE BidTakeoffs SET BidPageUID=NULL WHERE UID=81",
        "UPDATE BidTakeoffs SET BidPageUID=80 WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff without a page, seen by a page save": (
        ("page", "80"),
        "UPDATE BidTakeoffs SET BidPageUID=NULL WHERE UID=81",
        "UPDATE BidTakeoffs SET BidPageUID=80 WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff on a page of another bid": (
        ("takeoff", "80"),
        "UPDATE BidTakeoffs SET BidPageUID=90 WHERE UID=81",
        "UPDATE BidTakeoffs SET BidPageUID=80 WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff without a condition": (
        ("takeoff", "80"),
        "UPDATE BidTakeoffs SET BidConditionUID=NULL WHERE UID=81",
        "UPDATE BidTakeoffs SET BidConditionUID=80 WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff without a condition, seen by a page save": (
        ("page", "80"),
        "UPDATE BidTakeoffs SET BidConditionUID=NULL WHERE UID=81",
        "UPDATE BidTakeoffs SET BidConditionUID=80 WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff on a condition of another bid": (
        ("takeoff", "80"),
        "UPDATE BidTakeoffs SET BidConditionUID=90 WHERE UID=81",
        "UPDATE BidTakeoffs SET BidConditionUID=80 WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff with a missing parent": (
        ("takeoff", "80"),
        "UPDATE BidTakeoffs SET ParentUID=999 WHERE UID=81",
        "UPDATE BidTakeoffs SET ParentUID=NULL WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff that is its own parent": (
        ("takeoff", "80"),
        "UPDATE BidTakeoffs SET ParentUID=81 WHERE UID=81",
        "UPDATE BidTakeoffs SET ParentUID=NULL WHERE UID=81",
        ("BidTakeoffs", "81"),
    ),
    "takeoff number": (
        ("takeoff", "80"),
        _bad_takeoff(8),
        "DELETE FROM BidTakeoffs WHERE UID=0",
        ("BidTakeoffs", "0"),
    ),
    "annotation number": (
        ("annotation", "text/80"),
        (
            "INSERT INTO BidTexts (UID, BidUID, BidPageUID, Position) "
            "SELECT 0, 8, 80, Position FROM BidTexts WHERE UID=80"
        ),
        "DELETE FROM BidTexts WHERE UID=0",
        ("BidTexts", "0"),
    ),
    "page number": (
        ("page", "80"),
        "INSERT INTO BidPages (UID, BidUID, Name) VALUES (0, 8, 'z')",
        "DELETE FROM BidPages WHERE UID=0",
        ("BidPages", "0"),
    ),
    "condition number": (
        ("condition", "80"),
        "INSERT INTO BidConditions (UID, BidUID, Name, Type) VALUES (0, 8, 'z', 1)",
        "DELETE FROM BidConditions WHERE UID=0",
        ("BidConditions", "0"),
    ),
    "layer number": (
        ("layer", "80"),
        "INSERT INTO BidLayers (UID, BidUID, Name) VALUES (0, 8, 'z')",
        "DELETE FROM BidLayers WHERE UID=0",
        ("BidLayers", "0"),
    ),
    "area with a missing parent": (
        ("area", "80"),
        "UPDATE BidAreas SET ParentUID=999 WHERE UID=80",
        "UPDATE BidAreas SET ParentUID=NULL WHERE UID=80",
        ("BidAreas", "80"),
    ),
}
_NO_PAGE = _DAMAGE["takeoff without a page"]
_SHOWN = {"80": ("80", "80", 0.0), "81": ("80", "80", 0.0)}
_TURN_80 = "UPDATE BidTakeoffs SET Rotation=5 WHERE UID=80"
_RENAME_FOLDER = "UPDATE BidPageFolders SET Name='New' WHERE UID=85"
_NOT_SHOWN = {
    "bid 0": (
        "INSERT INTO Bids (UID, JobName) VALUES (0, 'z')",
        "DELETE FROM Bids WHERE UID=0",
        "row 0 of the table Bids",
    ),
    "bid -1": (
        "INSERT INTO Bids (UID, JobName) VALUES (-1, 'z')",
        "DELETE FROM Bids WHERE UID=-1",
        "row -1 of the table Bids",
    ),
    "project": (
        "INSERT INTO BidProjects (UID, Name) VALUES (0, 'z')",
        "DELETE FROM BidProjects WHERE UID=0",
        "row 0 of the table BidProjects",
    ),
    "default layer": (
        "INSERT INTO BidLayers (UID, IsTemplate, Name) VALUES (0, 1, 'z')",
        "DELETE FROM BidLayers WHERE UID=0",
        "row 0 of the table BidLayers",
    ),
    "locked default layer": (
        (
            "INSERT INTO BidLayers (UID, IsTemplate, IsLocked, Name) "
            "VALUES (0, 1, 1, 'z')"
        ),
        "DELETE FROM BidLayers WHERE UID=0",
        "row 0 of the table BidLayers",
    ),
}


class _StartedRefresh(unittest.TestCase):
    def start(self, journal=None, bid="8") -> _Refresh:
        refresh = _Refresh(journal)
        self.addCleanup(refresh.close)
        refresh.open(bid)
        self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
        return refresh

    def journal(self) -> json_waiting_sql_change_journal.JsonWaitingSqlChangeJournal:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return json_waiting_sql_change_journal.JsonWaitingSqlChangeJournal(
            Path(folder.name)
        )

    def assert_connected(self, refresh) -> None:
        self.assertTrue(refresh.a.worker_alive())
        self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(refresh.a.runtime().session_generation, 1)

    def reload(self, refresh) -> None:
        self.assertTrue(refresh.a.coordinator.request_reload(refresh.a.database_id))
        refresh.rounds(20)

    def message(self, refresh) -> str:
        return refresh.a.coordinator.status(refresh.a.database_id).message


class DamagedRowRefreshTests(_StartedRefresh):
    def test_a_sound_change_is_shown(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_TURN_80,))
        refresh.rounds()
        self.assertEqual(refresh.shown_takeoffs()["80"], ("80", "80", 5.0))
        self.assertEqual((refresh.notices, self.message(refresh)), ([], ""))

    def test_a_backout_is_damaged_only_when_it_lies_on_another_page(self):
        to_page_82 = "UPDATE BidTakeoffs SET BidPageUID=82 WHERE UID=81"
        for moved, notices, rotation in (((), 0, 5.0), ((to_page_82,), 1, 0.0)):
            with self.subTest(moved=moved):
                refresh = self.start()
                refresh.execute(
                    "INSERT INTO BidPages (UID, BidUID, Name) VALUES (82, 8, 'n')"
                )
                refresh.b_edits(
                    "takeoff",
                    "80",
                    (
                        "UPDATE BidTakeoffs SET ParentUID=80 WHERE UID=81",
                        *moved,
                        _TURN_80,
                    ),
                )
                refresh.rounds()
                self.assert_connected(refresh)
                self.assertEqual(refresh.shown_takeoffs()["80"][2], rotation)
                self.assertEqual(len(refresh.notices), notices)
                for notice in refresh.notices:
                    self.assertIn("row 81 of the table BidTakeoffs ", notice)

    def test_a_damaged_row_keeps_the_connection_and_the_last_good_picture(self):
        for name, (saved, damage, repair, row) in _DAMAGE.items():
            with self.subTest(damage=name):
                refresh = self.start()
                refresh.b_edits(*saved, (damage, _TURN_80))
                refresh.rounds()
                self.assert_connected(refresh)
                self.assertEqual(refresh.shown_takeoffs(), _SHOWN)
                self.assertEqual(
                    [page.name for page in refresh.data.get_all_pages()], ["Sheet 80"]
                )
                self.assertEqual(len(refresh.notices), 1)
                self.assertIn(
                    f"row {row[1]} of the table {row[0]} ", refresh.notices[0]
                )
                self.assertEqual(self.message(refresh), refresh.notices[0])
                for _save in range(3):
                    refresh.b_edits(*saved)
                    refresh.rounds(4)
                self.assertEqual(len(refresh.notices), 1)
                self.assert_connected(refresh)
                refresh.execute(repair)
                self.reload(refresh)
                self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
                self.assertEqual(refresh.shown_takeoffs()["80"], ("80", "80", 5.0))
                self.assertEqual(self.message(refresh), "")
                self.assertEqual(len(refresh.notices), 1)

    def test_a_row_without_a_number_or_with_a_repeated_one_is_named(self):
        for uid, words in (
            ("NULL", "a row without a number in the table BidTakeoffs "),
            ("80", "row 80 of the table BidTakeoffs "),
        ):
            with self.subTest(uid=uid):
                refresh = self.start()
                refresh.execute("CREATE TABLE Copy AS SELECT * FROM BidTakeoffs")
                refresh.execute("DROP TABLE BidTakeoffs")
                refresh.execute("ALTER TABLE Copy RENAME TO BidTakeoffs")
                refresh.b_edits("takeoff", "80", (_bad_takeoff(8, uid),))
                refresh.rounds()
                self.assert_connected(refresh)
                self.assertEqual(refresh.shown_takeoffs(), _SHOWN)
                self.assertEqual(len(refresh.notices), 1)
                self.assertIn(words, refresh.notices[0])

    def test_damage_in_another_bid_is_not_noticed(self):
        for name, (saved, damage, _repair, _row) in _DAMAGE.items():
            with self.subTest(damage=name):
                refresh = self.start(bid="9")
                refresh.b_edits(*saved, (damage,))
                refresh.rounds()
                refresh.b_edits(
                    "takeoff",
                    "90",
                    ("UPDATE BidTakeoffs SET Rotation=7 WHERE UID=90",),
                )
                refresh.rounds()
                self.assert_connected(refresh)
                self.assertEqual(refresh.shown_takeoffs()["90"], ("90", "90", 7.0))
                self.assertEqual((refresh.notices, self.message(refresh)), ([], ""))
                refresh.a_edits("91", 4)
                refresh.rounds()
                self.assertEqual(refresh.stored("91"), 4)
                refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
                refresh.rounds(30)
                self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
                self.assertEqual(refresh.notices, [])

    def test_a_good_change_in_the_same_batch_as_the_damage_is_shown(self):
        refresh = self.start(bid="9")
        refresh.b_edits("takeoff", "80", (_bad_takeoff(8),))
        refresh.b_edits(
            "takeoff", "90", ("UPDATE BidTakeoffs SET Rotation=7 WHERE UID=90",)
        )
        refresh.rounds()
        self.assert_connected(refresh)
        self.assertEqual(refresh.shown_takeoffs()["90"], ("90", "90", 7.0))

    def test_two_damaged_bids_each_name_their_own_row(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.b_edits("takeoff", "90", (_bad_takeoff(9),))
        refresh.rounds()
        self.assert_connected(refresh)
        self.assertEqual(len(refresh.notices), 1)
        self.assertIn("row 81 ", refresh.notices[0])
        refresh.execute("DELETE FROM BidTakeoffs WHERE UID=0")
        ref = BidRef(refresh.a.database_id, "9")
        refresh.open_bid("9")
        refresh.model.round()
        self.assertEqual(self.message(refresh), "")
        self.assertEqual(refresh.data.get_current_bid_ref(), ref)
        refresh.b_edits("takeoff", "90", (_bad_takeoff(9),))
        refresh.rounds()
        self.assert_connected(refresh)
        self.assertEqual(len(refresh.notices), 2)
        self.assertIn("row 0 ", refresh.notices[1])

    def test_a_good_change_after_the_damage_is_not_lost(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        refresh.execute(_NO_PAGE[2])
        refresh.b_edits(
            "condition",
            "80",
            ("UPDATE BidConditions SET Name='Beam' WHERE UID=80", _TURN_80),
        )
        refresh.rounds()
        self.assertEqual(refresh.shown_takeoffs(), _SHOWN)
        self.assertEqual(refresh.data.get_bid_conditions()["80"].name, "Wall")
        self.assertNotEqual(self.message(refresh), "")
        self.reload(refresh)
        self.assertEqual(refresh.shown_takeoffs()["80"], ("80", "80", 5.0))
        self.assertEqual(refresh.data.get_bid_conditions()["80"].name, "Beam")
        self.assertEqual(self.message(refresh), "")

    def test_a_reload_before_the_repair_keeps_the_picture_and_says_nothing_new(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        self.reload(refresh)
        self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(refresh.shown_takeoffs(), _SHOWN)
        self.assertEqual(len(refresh.notices), 1)
        self.assertEqual(self.message(refresh), refresh.notices[0])

    def test_a_reload_that_finds_another_damaged_row_names_it(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        refresh.execute(_NO_PAGE[2])
        refresh.execute(_bad_takeoff(8))
        self.reload(refresh)
        self.assertEqual(len(refresh.notices), 2)
        self.assertIn("row 0 ", refresh.notices[1])

    def test_a_reading_without_the_damaged_bid_does_not_call_it_repaired(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        remote = refresh.a.coordinator._remote_reader
        for bid_uid in (None, 9):
            hydrated = remote.initial_reconciliation(refresh.a.database_id, bid_uid, 0)
            self.assertTrue(refresh.a.reconciliation.apply(hydrated).applied)
            self.assertIsNotNone(
                refresh.a.reconciliation.damaged_bid(refresh.a.database_id)
            )

    def test_a_reload_is_not_started_without_a_connection(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
        refresh.a.store.go_offline(5)
        refresh.rounds(2)
        self.assertEqual(refresh.a.state(), SynchronizationState.DISCONNECTED)
        self.assertFalse(refresh.a.coordinator.request_reload(refresh.a.database_id))
        refresh.a.coordinator.update_presence(refresh.a.database_id, "8", None)
        self.assertEqual(refresh.a.state(), SynchronizationState.DISCONNECTED)
        refresh.rounds(40)
        self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)

    def test_a_healthy_bid_has_nothing_to_reload(self):
        refresh = self.start()
        self.assertFalse(refresh.a.coordinator.request_reload(refresh.a.database_id))

    def test_the_tree_keeps_the_pages_of_the_damaged_bid(self):
        for shown in ("8", "9"):
            with self.subTest(shown=shown):
                refresh = self.start(bid=shown)
                refresh.b_edits("page", "80", (_DAMAGE["page number"][1],))
                refresh.rounds()
                refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
                refresh.rounds(30)
                info = refresh.data.get_hierarchy().find_bid_info(
                    BidRef(refresh.a.database_id, "8")
                )
                self.assertEqual(
                    [page.uid for page in info.pages_without_folder], ["80"]
                )

    def tree_after(self, refresh, *changes) -> dict:
        for change in changes:
            refresh.execute(change)
        remote = refresh.a.coordinator._remote_reader
        hydrated = remote.initial_reconciliation(refresh.a.database_id, None, 0)
        self.assertTrue(refresh.a.reconciliation.apply(hydrated).applied)
        file_entry = refresh.data.get_hierarchy().loaded_files[0]
        return {
            bid.name: [page.uid for page in bid.pages_without_folder]
            for bid in file_entry.orphan_bids
        }

    def test_the_tree_goes_on_for_everything_but_the_pages_of_damaged_bids(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        tree = self.tree_after(
            refresh,
            "INSERT INTO BidPages (UID, BidUID, Name) VALUES (82, 8, 'new')",
            "INSERT INTO BidPageFolders (UID, BidUID, Name) VALUES (85, 8, 'new')",
            "UPDATE Bids SET JobName='Renamed' WHERE UID=8",
            "INSERT INTO BidPages (UID, BidUID, Name) VALUES (0, 9, 'z')",
            "INSERT INTO Bids (UID, JobName) VALUES (10, 'Bid 10')",
            "INSERT INTO BidPages (UID, BidUID, Name) VALUES (-1, 10, 'z')",
        )
        self.assertEqual(tree, {"Renamed": ["80"], "Bid 9": ["90"], "Bid 10": []})
        shown = BidRef(refresh.a.database_id, "8")
        self.assertFalse(refresh.data.get_hierarchy().find_bid_info(shown).folders)

    def test_new_pages_of_a_bid_with_a_damaged_takeoff_reach_the_tree(self):
        refresh = self.start(bid="9")
        refresh.execute(_NO_PAGE[1])
        refresh.execute("INSERT INTO BidPages (UID, BidUID, Name) VALUES (82, 8, 'n')")
        remote = refresh.a.coordinator._remote_reader
        hydrated = remote.initial_reconciliation(refresh.a.database_id, 8, 0)
        self.assertEqual(list(hydrated.damaged_rows_by_bid), [8])
        self.assertTrue(refresh.a.reconciliation.apply(hydrated).applied)
        info = refresh.data.get_hierarchy().find_bid_info(
            BidRef(refresh.a.database_id, "8")
        )
        self.assertEqual({page.uid for page in info.pages_without_folder}, {"80", "82"})

    def pages_of_bid_8(self, refresh, *changes) -> tuple:
        for change in changes:
            refresh.execute(change)
        remote = refresh.a.coordinator._remote_reader
        hydrated = remote.initial_reconciliation(refresh.a.database_id, 8, 0)
        self.assertTrue(refresh.a.reconciliation.apply(hydrated).applied)
        info = refresh.data.get_hierarchy().find_bid_info(
            BidRef(refresh.a.database_id, "8")
        )
        folders = {
            folder.name: [page.uid for page in folder.pages]
            for folder in info.folders.values()
        }
        return folders, [page.uid for page in info.pages_without_folder]

    def with_a_folder(self, bid) -> _Refresh:
        refresh = self.start(bid=bid)
        self.assertEqual(
            self.pages_of_bid_8(
                refresh,
                "INSERT INTO BidPageFolders (UID, BidUID, Name) VALUES (85, 8, 'Old')",
                "UPDATE BidPages SET BidPageFolderUID=85 WHERE UID=80",
            ),
            ({"Old": ["80"]}, []),
        )
        return refresh

    def test_the_tree_keeps_the_page_folders_of_the_damaged_bid(self):
        refresh = self.with_a_folder("8")
        self.assertEqual(
            self.pages_of_bid_8(refresh, _NO_PAGE[1], _RENAME_FOLDER),
            ({"Old": ["80"]}, []),
        )

    def test_page_folders_of_another_bid_with_a_damaged_takeoff_reach_the_tree(self):
        refresh = self.with_a_folder("9")
        self.assertEqual(
            self.pages_of_bid_8(refresh, _NO_PAGE[1], _RENAME_FOLDER),
            ({"New": ["80"]}, []),
        )
        self.assertEqual(
            self.pages_of_bid_8(
                refresh,
                "DELETE FROM BidPages WHERE UID=80",
                "DELETE FROM BidPageFolders",
            ),
            ({}, []),
        )

    def test_unread_pages_of_a_bid_stay_when_another_damaged_bid_was_deleted(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        tree = self.tree_after(
            refresh,
            "DELETE FROM Bids WHERE UID=8",
            "INSERT INTO BidPages (UID, BidUID, Name) VALUES (0, 9, 'z')",
        )
        self.assertEqual(tree, {"Bid 9": ["90"]})

    def reconnect(self, refresh) -> None:
        refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
        refresh.rounds(30)
        self.assertTrue(refresh.a.worker_alive())
        self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)

    def shown_lists(self, refresh) -> tuple:
        file_entry = refresh.data.get_hierarchy().loaded_files[0]
        layers = refresh.data.get_default_layer_snapshot(refresh.a.database_id)
        return (
            [project.name for project in file_entry.bid_projects.values()],
            [bid.uid for bid in file_entry.orphan_bids],
            [layer.name for layer in layers],
        )

    def test_a_damaged_row_of_no_bid_is_named_and_the_rest_goes_on(self):
        for name, (damage, repair, words) in _NOT_SHOWN.items():
            with self.subTest(damage=name):
                refresh = self.start(self.journal())
                refresh.execute("INSERT INTO BidProjects (UID, Name) VALUES (5, 'P')")
                refresh.execute(
                    "INSERT INTO BidLayers (UID, IsTemplate, Name) VALUES (5, 1, 'L')"
                )
                self.waiting(refresh, damage)
                refresh.execute(_TURN_80)
                refresh.rounds(40)
                self.assertTrue(refresh.a.worker_alive())
                self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
                self.assertEqual(refresh.stored("81"), 7)
                self.assertEqual(refresh.shown_takeoffs()["80"], ("80", "80", 5.0))
                self.assertEqual(self.shown_lists(refresh), (["P"], ["8", "9"], ["L"]))
                self.assertEqual(len(refresh.notices), 1)
                self.assertIn(words, refresh.notices[0])
                self.assertEqual(self.message(refresh), "")
                self.reconnect(refresh)
                self.assertEqual(len(refresh.notices), 1)
                refresh.execute(repair)
                self.reconnect(refresh)
                self.assertEqual(len(refresh.notices), 1)
                refresh.execute(damage)
                self.reconnect(refresh)
                self.assertEqual(len(refresh.notices), 2)

    def open_the_app(self, *stored) -> _Refresh:
        refresh = _Refresh()
        self.addCleanup(refresh.close)
        refresh.project.set_hierarchy(HierarchyData([]))
        for sql in stored:
            refresh.execute(sql)
        refresh.a.coordinator.start_database(refresh.a.database_id)
        refresh.rounds()
        return refresh

    def test_a_shared_database_with_a_damaged_row_opens_and_names_it(self):
        for name, (damage, _repair, words) in _NOT_SHOWN.items():
            with self.subTest(damage=name):
                refresh = self.open_the_app(
                    "INSERT INTO BidProjects (UID, Name) VALUES (5, 'P')",
                    "INSERT INTO BidLayers (UID, IsTemplate, Name) VALUES (5, 1, 'L')",
                    damage,
                )
                tables = ("Bids", "BidProjects", "BidLayers")
                stored = [refresh.db.rows(table) for table in tables]
                self.assert_connected(refresh)
                self.assertEqual(self.shown_lists(refresh), (["P"], ["8", "9"], ["L"]))
                for bid in ("8", "9"):
                    refresh.open_bid(bid)
                    refresh.rounds(4)
                    self.assert_connected(refresh)
                    self.assertEqual(
                        [layer.uid for layer in refresh.project.bid_layers],
                        [f"{bid}0"],
                    )
                    self.assertFalse(refresh.project.bid_layers_unread)
                self.assertEqual(len(refresh.notices), 1)
                self.assertIn(words, refresh.notices[0])
                self.assertEqual(self.message(refresh), "")
                self.assertEqual([refresh.db.rows(table) for table in tables], stored)

    def test_a_layer_damaged_during_the_session_is_named_once_when_bids_open(self):
        damage, repair, words = _NOT_SHOWN["locked default layer"]
        refresh = self.start()
        refresh.execute(damage)
        for bid in ("9", "8", "9"):
            refresh.open_bid(bid)
            refresh.rounds(4)
            self.assertEqual(
                [layer.uid for layer in refresh.project.bid_layers], [f"{bid}0"]
            )
            self.assertEqual(len(refresh.notices), 1)
        self.assertIn(words, refresh.notices[0])
        self.assert_connected(refresh)
        self.assertEqual(self.message(refresh), "")
        for change, notices in ((None, 1), (repair, 1), (damage, 2)):
            if change is not None:
                refresh.execute(change)
            self.reconnect(refresh)
            self.assertEqual(len(refresh.notices), notices)
        refresh.open_bid("8")
        self.assertEqual(len(refresh.notices), 2)

    def test_a_sound_locked_default_layer_stays_when_a_damaged_one_is_left_out(self):
        refresh = self.open_the_app(
            "INSERT INTO BidLayers (UID, IsTemplate, IsLocked, Name) "
            "VALUES (5, 1, 1, 'L')",
            _NOT_SHOWN["locked default layer"][0],
        )
        refresh.open_bid("8")
        self.assertEqual(
            {layer.uid for layer in refresh.project.bid_layers}, {"5", "80"}
        )

    def test_a_shared_database_whose_list_cannot_be_read_does_not_open(self):
        for table in ("Bids", "BidProjects", "BidLayers"):
            with self.subTest(table=table):
                refresh = self.open_the_app(f"DROP TABLE {table}")
                self.assertEqual(refresh.a.state(), SynchronizationState.DISCONNECTED)
                self.assertEqual(refresh.data.get_hierarchy().loaded_files, [])
                self.assertEqual(refresh.notices, [])

    def test_a_bid_with_a_damaged_layer_of_its_own_does_not_open(self):
        refresh = self.open_the_app(_DAMAGE["layer number"][1])
        self.assert_connected(refresh)
        with self.assertRaises(MalformedBidOwnedUidError):
            refresh.open_bid("8")
        refresh.open_bid("9")
        self.assertEqual([layer.uid for layer in refresh.project.bid_layers], ["90"])

    def test_damaged_rows_of_no_bid_are_named_together(self):
        refresh = self.start()
        for name in ("bid 0", "bid -1", "project", "locked default layer"):
            refresh.execute(_NOT_SHOWN[name][0])
        self.reconnect(refresh)
        self.assertEqual(
            refresh.notices,
            [
                (
                    "Damaged in the database and not shown until repaired: row 0 of "
                    "the table BidProjects, row -1 of the table Bids, row 0 of the "
                    "table Bids, row 0 of the table BidLayers. Everything else works "
                    "as before, and changes that are waiting are still saved."
                )
            ],
        )

    def test_a_damaged_row_of_no_bid_is_known_until_its_table_is_read_again(self):
        refresh = self.start()
        remote = refresh.a.coordinator._remote_reader
        sound = remote.initial_reconciliation(refresh.a.database_id, None, 0)
        rows = {
            table: DamagedRow(table, "")
            for table in ("Bids", "BidProjects", "BidLayers")
        }
        tree_only = replace(
            sound,
            batch=replace(sound.batch, changes=sound.batch.changes[:1]),
            default_layers=None,
        )
        layers_only = replace(
            sound,
            batch=replace(sound.batch, changes=sound.batch.changes[1:2]),
            hierarchy_file=None,
        )
        for table, other_reading, own_reading in (
            ("Bids", layers_only, tree_only),
            ("BidProjects", layers_only, tree_only),
            ("BidLayers", tree_only, layers_only),
        ):
            with self.subTest(table=table):
                refresh.notices.clear()
                damaged = replace(own_reading, damaged_shared_rows=(rows[table],))
                for hydrated, notices in (
                    (damaged, 1),
                    (other_reading, 1),
                    (damaged, 1),
                    (own_reading, 1),
                    (damaged, 2),
                ):
                    self.assertTrue(refresh.a.reconciliation.apply(hydrated).applied)
                    self.assertEqual(len(refresh.notices), notices)
                self.assertIn(
                    f": a row without a number in the table {table}. ",
                    refresh.notices[0],
                )

    def test_a_damaged_row_of_no_bid_is_met_by_a_change_of_another_user(self):
        for name, kind, uid in (
            ("bid 0", "bid", "9"),
            ("project", "bid", "9"),
            ("locked default layer", "layer", "80"),
        ):
            with self.subTest(damage=name):
                refresh = self.start()
                refresh.b_edits(
                    kind,
                    uid,
                    (
                        _NOT_SHOWN[name][0],
                        "UPDATE Bids SET JobName='Renamed' WHERE UID=9",
                        "UPDATE BidLayers SET Name='Renamed' WHERE UID=80",
                    ),
                )
                refresh.rounds()
                self.assert_connected(refresh)
                self.assertEqual(len(refresh.notices), 1)
                self.assertIn(_NOT_SHOWN[name][2], refresh.notices[0])
                self.assertEqual(self.message(refresh), "")
                if kind == "bid":
                    ref = BidRef(refresh.a.database_id, "9")
                    info = refresh.data.get_hierarchy().find_bid_info(ref)
                    self.assertEqual(info.name, "Renamed")
                else:
                    self.assertEqual(
                        [layer.name for layer in refresh.project.bid_layers],
                        ["Renamed"],
                    )
                refresh.b_edits(kind, uid)
                refresh.rounds()
                self.assertEqual(len(refresh.notices), 1)

    def test_condition_folders_that_contain_each_other_are_shown_at_the_top(self):
        for kind in ("condition", "takeoff"):
            with self.subTest(saved=kind):
                refresh = self.start()
                refresh.b_edits(
                    kind,
                    "80",
                    (
                        (
                            "INSERT INTO BidConditionFolders "
                            "(UID, BidUID, Name, ParentUID) VALUES (81, 8, 'O', 80)"
                        ),
                        "UPDATE BidConditionFolders SET ParentUID=81 WHERE UID=80",
                        (
                            "UPDATE BidConditions SET BidConditionFolderUID=80 "
                            "WHERE UID=80"
                        ),
                        _TURN_80,
                    ),
                )
                refresh.rounds()
                self.assert_connected(refresh)
                self.assertEqual((refresh.notices, self.message(refresh)), ([], ""))
                self.assertEqual(
                    {
                        uid: folder.parent_uid
                        for uid, folder in (
                            refresh.data.get_bid_condition_folders().items()
                        )
                    },
                    {"80": "", "81": ""},
                )
                condition = refresh.data.get_bid_conditions()["80"]
                self.assertEqual(condition.folder_uid, "80")

    def test_a_damaged_bid_that_was_deleted_leaves_the_tree(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        tree = self.tree_after(refresh, "DELETE FROM Bids WHERE UID=8")
        self.assertEqual(tree, {"Bid 9": ["90"]})

    def test_a_sound_area_waits_with_the_rest_of_the_picture(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        refresh.b_edits("area", "80", ("UPDATE BidAreas SET Name='New' WHERE UID=80",))
        refresh.rounds()
        self.assertEqual(
            [area.name for area in refresh.project.bid_areas.values()], ["Area"]
        )
        refresh.execute(_NO_PAGE[2])
        self.reload(refresh)
        self.assertEqual(
            [area.name for area in refresh.project.bid_areas.values()], ["New"]
        )

    def test_only_the_versions_of_what_is_shown_are_taken_over(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        refresh.a.tokens.apply_remote_changes = create_autospec(
            refresh.a.tokens.apply_remote_changes
        )
        resources = (
            _resource("takeoff", "80"),
            _resource("takeoff", "90"),
            ResourceRef("cover_sheet", "8", 8),
        )
        changes = tuple(
            DatabaseChange(
                sequence=9,
                commit_version=9,
                transaction_id="t",
                source_session_id=None,
                resource=resource,
                operation=ChangeOperation.UPDATE,
            )
            for resource in resources
        )
        batch = DatabaseChangeBatch(
            database_id=refresh.a.database_id,
            feed_epoch="",
            minimum_valid_version=0,
            high_water_version=9,
            delivered_through_version=9,
            changes=changes,
        )
        remote = refresh.a.coordinator._remote_reader
        hydrated = remote.hydrate_connection(
            batch, _Lease(refresh.db, lambda: refresh.model.database.version)
        )
        self.assertTrue(refresh.a.reconciliation.apply(hydrated).applied)
        taken = refresh.a.tokens.apply_remote_changes.call_args.args[1]
        self.assertEqual([change.resource for change in taken], list(resources[1:]))

    def test_a_damaged_page_folder_is_found_when_the_tree_is_read(self):
        refresh = self.start()
        refresh.execute(
            "INSERT INTO BidPageFolders (UID, BidUID, Name, ParentUID) "
            "VALUES (88, 8, 'z', 88)"
        )
        refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
        refresh.rounds(30)
        self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(len(refresh.notices), 1)
        self.assertIn("row 88 of the table BidPageFolders ", refresh.notices[0])
        refresh.execute("DELETE FROM BidPageFolders WHERE UID=88")
        self.reload(refresh)
        self.assertEqual(self.message(refresh), "")

    def test_the_own_save_of_a_damaged_bid_is_answered(self):
        refresh = self.start()
        refresh.execute(_NO_PAGE[1])
        refresh.a_edits("80", 3)
        refresh.rounds()
        self.assert_connected(refresh)
        self.assertEqual(refresh.stored("80"), 3)
        self.assertEqual(refresh.shown_takeoffs(), _SHOWN)
        self.assertEqual(len(refresh.notices), 1)
        self.assertFalse(
            refresh.a.coordinator._pending_mutations.for_database(refresh.a.database_id)
        )

    def test_the_damaged_bid_cannot_be_taken_into_editing(self):
        refresh = self.start()
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        answers = []
        for uid in ("80", "90"):
            refresh.a.coordinator.request_local_edit(
                refresh.a.database_id, (_resource("takeoff", uid),), answers.append
            )
            refresh.rounds(6)
        self.assertEqual([answer.granted for answer in answers], [False, True])
        self.assertEqual(answers[0].message, refresh.notices[0])

    def test_an_edit_on_the_old_picture_does_not_replace_an_unseen_change(self):
        for reconnect in (False, True):
            with self.subTest(reconnect=reconnect):
                refresh = self.start()
                refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
                refresh.rounds()
                if reconnect:
                    refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
                    refresh.rounds(30)
                refresh.a_edits("80", 3)
                refresh.rounds()
                self.assertEqual(refresh.stored("80"), 1)
                refresh.a_edits("81", 3)
                refresh.rounds()
                self.assertEqual(refresh.stored("81"), 3)

    def waiting(self, refresh, damage) -> None:
        refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
        refresh.a.store.go_offline(5)
        refresh.rounds(2)
        self.assertEqual(refresh.a.state(), SynchronizationState.DISCONNECTED)
        refresh.a_edits("81", 7)
        refresh.b_edits("takeoff", "80", (damage,))

    def test_a_waiting_change_is_saved_although_the_bid_is_damaged(self):
        for name in (
            "takeoff without a page",
            "takeoff without a condition",
            "takeoff number",
            "page number",
        ):
            with self.subTest(damage=name):
                refresh = self.start(self.journal())
                self.waiting(refresh, _DAMAGE[name][1])
                refresh.rounds(40)
                self.assertEqual(refresh.a.state(), SynchronizationState.HEALTHY)
                self.assertEqual(refresh.stored("81"), 7)
                self.assertEqual(len(refresh.notices), 1)
                refresh.execute(_DAMAGE[name][2])
                self.reload(refresh)
                self.assertEqual(refresh.stored("81"), 7)

    def test_a_change_queued_during_the_reload_is_saved(self):
        refresh = self.start(self.journal())
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        refresh.a_edits("81", 6)
        self.assertTrue(refresh.a.coordinator.request_reload(refresh.a.database_id))
        refresh.rounds(30)
        self.assertEqual(refresh.stored("81"), 6)

    def test_a_waiting_change_of_the_damaged_bid_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            refresh = self.start(
                json_waiting_sql_change_journal.JsonWaitingSqlChangeJournal(
                    Path(folder)
                )
            )
            self.waiting(refresh, _NO_PAGE[1])
            refresh.model.round()
            refresh.model.crash(refresh.a, Path(folder))
            refresh.connect(
                "A2",
                json_waiting_sql_change_journal.JsonWaitingSqlChangeJournal(
                    Path(folder)
                ),
            )
            refresh.model.open(refresh.a)
            refresh.open_bid("9")
            refresh.rounds(20)
            self.assertEqual(len(refresh.a.replayed), 1)
            self.assertEqual(refresh.stored("81"), 7)
            self.assertEqual(refresh.notices, [])


class NewItemsInADamagedBidTests(_StartedRefresh):
    """Owner answer 253 (a): whatever adds to the damaged bid is refused with the
    damage text, like taking its items into editing."""

    def writing(self, refresh):
        self.sent = []

        def execute(request, _operation):
            self.sent.append(request.mutation_type)
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.REJECTED,
            )

        client = refresh.a
        return build_project_write_service(
            **dict.fromkeys(
                (
                    *ProjectWriteUseCases.__dataclass_fields__,
                    *AnnotationWriteUseCases.__dataclass_fields__,
                ),
                _ForbiddenUseCase(),
            ),
            event_bus=client.events,
            bid_write_guard=ActiveBidWriteGuard(refresh.data),
            project_data_service=refresh.data,
            mutation_executor=SimpleNamespace(execute=execute),
            session_registry=client.sessions,
            concurrency_tokens=client.tokens,
            database_capability_service=client.capabilities,
            sql_collaboration_provider=lambda: client.coordinator,
            condition_family_reader=None,
        )

    def additions(self, refresh, bid) -> dict:
        service = self.writing(refresh)
        database = refresh.a.database_id
        own = str(int(bid) * 10)
        spec = InsertTakeoffSpec(own, own, None, list(_NEW_LINE))
        note = InsertAnnotationSpec(own, "text", list(_NEW_LINE), "Note", 0.0)
        condition = CreateConditionSpec(name="New")
        plan = AiChangesetWritePlan(
            "AI", None, (("new", condition),), (AiTakeoffWrite("new", own, _NEW_LINE),)
        )
        return {
            "placement": lambda answer: service.queue_takeoff_placement(
                database, bid, [spec], str(uuid.uuid4()), answer
            ),
            "paste of a takeoff": lambda answer: service.queue_plan_items_paste(
                database,
                PlanItemsPastePayload(
                    source_bid_uid=bid,
                    destination_bid_uid=bid,
                    takeoff_source_uids=(own,),
                    takeoff_specs=(spec,),
                ),
                answer,
            ),
            "paste of a note": lambda answer: service.queue_plan_items_paste(
                database,
                PlanItemsPastePayload(
                    source_bid_uid=bid,
                    destination_bid_uid=bid,
                    annotation_source_uids=(f"text/{own}",),
                    annotation_specs=(note,),
                ),
                answer,
            ),
            "condition": lambda answer: service.queue_condition_create(
                database, bid, condition, answer
            ),
            "copy of a condition": lambda answer: service.queue_conditions_duplicate(
                database, bid, [own], answer
            ),
            "condition folder": lambda answer: service.queue_condition_folder_create(
                database, bid, "New", None, answer
            ),
            "layer": lambda answer: service.queue_layer_insert(
                database, bid, "New", 1, answer
            ),
            "AI changes": lambda answer: service.queue_ai_changeset(
                database, bid, plan, answer
            ),
        }

    def answers(self, refresh, additions) -> dict:
        answers = {name: [] for name in additions}
        for name, add in additions.items():
            add(answers[name].append)
        refresh.rounds()
        return answers

    def damaged(self, refresh) -> None:
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds()
        self.assertEqual(len(refresh.notices), 1)

    def test_every_new_item_is_refused_once_with_the_damage_text(self):
        refresh = self.start()
        self.damaged(refresh)
        for name, answers in self.answers(
            refresh, self.additions(refresh, "8")
        ).items():
            with self.subTest(name):
                self.assertEqual(
                    [
                        (answer.outcome_status, answer.message, answer.bid_damaged)
                        for answer in answers
                    ],
                    [(MutationOutcomeStatus.REJECTED, refresh.notices[0], True)],
                )
        self.assertEqual(self.sent, [])
        self.assertEqual(len(refresh.notices), 1)
        self.assertFalse(
            refresh.a.coordinator._pending_mutations.for_database(refresh.a.database_id)
        )
        self.assert_connected(refresh)

    def assert_sent(self, refresh, bid) -> None:
        additions = self.additions(refresh, bid)
        for name, answers in self.answers(refresh, additions).items():
            with self.subTest(name):
                self.assertEqual([answer.bid_damaged for answer in answers], [False])
        self.assertEqual(len(self.sent), len(additions))

    def test_new_items_of_a_sound_bid_are_saved(self):
        refresh = self.start()
        self.assert_sent(refresh, "8")
        self.damaged(refresh)
        self.assert_sent(refresh, "9")

    def test_new_items_are_saved_again_after_the_repair(self):
        refresh = self.start()
        self.damaged(refresh)
        refresh.execute(_NO_PAGE[2])
        self.reload(refresh)
        self.assert_sent(refresh, "8")

    def test_changes_that_add_nothing_are_not_refused_here(self):
        refresh = self.start()
        self.damaged(refresh)
        service = self.writing(refresh)
        database = refresh.a.database_id
        answers = []
        service.queue_plan_items_delete(database, "8", ["80"], [], answers.append)
        service.queue_condition_folder_rename(
            database, "8", "80", "Other", answers.append
        )
        refresh.rounds()
        self.assertEqual([answer.bid_damaged for answer in answers], [False, False])
        self.assertEqual(len(self.sent), 2)

    def test_an_undo_that_adds_names_the_damage_and_stays_possible(self):
        refresh = self.start()
        self.damaged(refresh)
        bid_ref = BidRef(refresh.a.database_id, "8")
        history = UndoRedoService(event_bus=refresh.a.events)
        history.set_active_bid(bid_ref)
        paste = self.additions(refresh, "8")["paste of a takeoff"]
        history.push_for_bid(bid_ref, paste, paste)
        refresh.notices.clear()
        self.assertTrue(history.undo())
        refresh.rounds()
        damage = refresh.a.reconciliation.damaged_bid(refresh.a.database_id)
        self.assertEqual(
            refresh.notices, [f"Your change was not saved. {damage.message}"]
        )
        self.assertTrue(history.can_undo())
        self.assertFalse(history.can_redo())
        self.assertEqual(self.sent, [])

    def test_a_new_item_that_waits_for_the_connection_is_refused_too(self):
        refresh = self.start(self.journal())
        self.damaged(refresh)
        refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
        refresh.a.store.go_offline(5)
        refresh.rounds(2)
        self.assertEqual(refresh.a.state(), SynchronizationState.DISCONNECTED)
        answers = []
        self.additions(refresh, "8")["placement"](answers.append)
        refresh.rounds(40)
        self.assertEqual([answer.message for answer in answers], [refresh.notices[0]])
        self.assertEqual(self.sent, [])

    def test_a_new_item_queued_before_the_damage_is_noticed_is_still_saved(self):
        refresh = self.start(self.journal())
        refresh.a.store.arm("heartbeat", OSError(10054, "reset"))
        refresh.a.store.go_offline(5)
        refresh.rounds(2)
        answers = []
        self.additions(refresh, "8")["placement"](answers.append)
        refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
        refresh.rounds(40)
        self.assertEqual(len(refresh.notices), 1)
        self.assertEqual(self.sent, [CollaborationMutationType.TAKEOFF_PLACEMENT.value])


class ComposedAppTests(unittest.TestCase):
    def test_the_app_names_a_left_out_row_again_only_after_the_database_closed(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(LoggerFactory, "configure"))
        stack.enter_context(
            patch.object(
                LoggerFactory,
                "get_logger",
                return_value=logging.getLogger("test.damaged_row"),
            )
        )
        container = compose_isolated_application(stack, Path(folder.name))
        self.addCleanup(container.get("app_controller").cleanup)
        notices = []

        def note(message="", **_event):
            notices.append(message)

        container.get("event_bus").subscribe(AppEvents.STATUS_NOTICE, note)
        load_bid = container.get("load_bid_use_case")
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="Shared"),
            schema_version=1,
        )
        container.get("app_controller")._database_descriptor_registry.register(
            descriptor
        )
        database_id = descriptor.database_id
        shown = HierarchyFileEntry(
            database_id, orphan_bids=[HierarchyBidInfo("8", "Bid 8")]
        )
        load_bid.file_manager.register_loaded_hierarchy(shown, {})
        opened = PreparedBidLoad(
            BidLoadResult(damaged_shared_rows=(DamagedRow("BidLayers", "0"),)), None
        )
        coordinator = container.get("sql_collaboration_coordinator")

        def open_the_bid():
            self.assertTrue(load_bid.apply_prepared(BidRef(database_id, "8"), opened))

        for _opening in range(2):
            open_the_bid()
            self.assertEqual(len(notices), 1)
        self.assertIn("row 0 of the table BidLayers", notices[0])
        coordinator.stop_database_async(database_id, "reconfigured")
        open_the_bid()
        self.assertEqual(len(notices), 1)
        controller = container.get("app_controller")
        with patch.object(
            load_bid.file_manager.project_repository, "unload_file", return_value=False
        ):
            self.assertFalse(controller.unload_file(database_id))
        open_the_bid()
        self.assertEqual(len(notices), 1)
        self.assertTrue(controller.unload_file(database_id))
        load_bid.file_manager.register_loaded_hierarchy(shown, {})
        for _opening in range(2):
            open_the_bid()
            self.assertEqual(notices, notices[:1] * 2)


if __name__ == "__main__":
    unittest.main()
