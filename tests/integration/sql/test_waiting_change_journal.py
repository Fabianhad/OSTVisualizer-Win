"""Changes waiting for a dropped connection survive a restart or a crash
(2026-12-21, Phase F). Before, the pending-operations journal kept no change
data, so the changes waiting behind a dropped connection were lost when the
application was killed or crashed. Now they are kept in a journal in the local
settings folder (written atomically, at most 64 changes, at most 10 minutes
old, never logged) and replayed in order once the next session of the same
database is healthy, through the normal version and lock checks: a change
whose item another user changed meanwhile is dropped alone with one status
message, a change whose transaction marker shows it already committed is not
sent again, and a corrupt journal or one for another database is kept aside
with one WARNING.
Each client is a real SqlCollaborationCoordinator over one fake database
(tests/helpers/sql/two_session_model.py) with a real JSON journal in a
temporary folder; a crash leaves the folder exactly as it was.
"""

import copy
import functools
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
import types
import unittest
import uuid
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from PySide6 import QtWidgets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    ConcurrencyToken,
    DatabaseMutationResult,
    ExpectedResourceVersion,
    MutationOutcomeStatus,
    PendingMutationState,
    SynchronizationConflict,
    SynchronizationState,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ost_visualizer.application.dtos.waiting_sql_change_dtos import (
    WAITING_SQL_CHANGES_MAX_COUNT,
    WAITING_SQL_CHANGES_MAX_SECONDS,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
)
from ost_visualizer.application.services import (
    sql_collaboration_coordinator as coordinator_module,
    waiting_sql_change_keeper,
)
from ost_visualizer.application.services.database_concurrency_token_service import (
    DatabaseConcurrencyTokenService,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.infrastructure.persistence.repositories import json_repository_base
from ost_visualizer.infrastructure.persistence.repositories.json_pending_sql_operation_repository import (
    JsonPendingSqlOperationRepository,
)
from ost_visualizer.infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)
from ost_visualizer.infrastructure.sql import writer as sql_writer
from ost_visualizer.infrastructure.sql.errors import sql_schema_mismatch
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.utils.qt_callback_bridge import QtCallbackBridge
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE as WAITING_FOR_RECONNECT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_10_MINUTES_OLD as TOO_OLD,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_ANOTHER_USER as CHANGED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_CHANGED_AGAIN as CHANGED_AGAIN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_NOT_SENT as NOT_SENT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR as NOT_READY,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_TO_THE_DATABASE_STOPPED as STOPPED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CURRENT_VERSION_OF_THIS_SQL as NOT_CONFIRMED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_HAD_TO_BE_RELOADED_BEFORE as RELOADED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_WAITING_CHANGES_ARE_ONLY_IN_MEMORY as ONLY_IN_MEMORY,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_YOUR_PERMISSION_TO_EDIT_THIS_DATABASE as PERMISSION_CHANGED,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_DELETE as DELETE,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_MOVE as MOVE,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_TAKEOFF_CHANGE as TAKEOFF_CHANGE,
    WRITER_MESSAGE_THE_TAKEOFF_RELATIONSHIP_GRAPH_CHANGED_BEFORE as ATTACHED_CHANGED,
    WRITER_MESSAGE_THIS_SQL_ITEM_CHANGED_IN_ANOTHER as CHANGED_ELSEWHERE,
)
from tests.application.services.test_project_write_service import (
    _Harness,
    build_project_write_service,
)
from tests.helpers import skips
from tests.helpers.file_in_use import SHARE_READING, OtherProgram
from tests.helpers.sql.sqlite_lock_validation import LockDatabase
from tests.helpers.sql.two_session_model import (
    BID,
    TwoSessionModel,
    collection,
    convergence_violations,
    entity,
    residue_violations,
)

_ROUNDS = 40
_SECRET_X = 4321.5
_FIRST_X = 11.5
_LATER_X = 12.5
_THIRD_X = 3.0
_DROP_SECONDS = 300.0
_STALE_SESSION_SECONDS = 50.0
_CONNECT_SECONDS = 10.0


class _RecordAll(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


class _JournalBase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.log = _RecordAll()
        root = logging.getLogger()
        root.addHandler(self.log)
        self.addCleanup(root.removeHandler, self.log)
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        self.model.seed_bid(takeoffs=3)
        self.a = self.start("A")
        self.b = self.model.add_client(
            "B", user="bob", computer="PC-2", cached_versions=True
        )
        self.model.open(self.b)
        self.takeoffs = self.model.database.live("takeoff")

    def _close(self):
        self.assertEqual(self.model.close(), [])

    def start(self, name, journal=None, operations=None):
        client = self.model.add_client(
            name,
            user="alice",
            computer="PC-1",
            cached_versions=True,
            waiting_journal=journal or JsonWaitingSqlChangeJournal(self.folder),
            operation_journal=operations,
        )
        client.notices = []
        client.events.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message="", notices=client.notices, **_payload: notices.append(
                message
            ),
        )
        self.model.open(client)
        return client

    def rounds(self, until=None, count=_ROUNDS, skip=()):
        for _ in range(count):
            self.model.round(skip=skip)
            if until is not None and until():
                return True
        return until is None

    def edit(self, client, uid, x):
        return client.submit(
            f"edit {uid}",
            (entity("takeoff", uid),),
            [("update", ("takeoff", uid), {"x": x}, None)],
            mutation_type=CollaborationMutationType.TAKEOFF_PROPERTIES,
        )

    def waiting(self, *edits):
        """A's connection drops; the edits wait for it."""
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(_DROP_SECONDS)
        self.rounds(count=3, skip=(self.b,))
        operations = [self.edit(self.a, uid, x) for uid, x in edits]
        self.rounds(count=3, skip=(self.b,))
        self.assertEqual([op.results for op in operations], [[]] * len(operations))
        return operations

    def journal(self):
        return JsonWaitingSqlChangeJournal(self.folder)

    def journaled(self, database_id=None):
        loaded = self.journal().load(database_id or self.a.database_id)
        return () if loaded is None else loaded.changes

    def journal_path(self):
        return self.journal()._path(self.a.database_id)

    def restart(self):
        self.model.crash(self.a, self.folder)
        self.a = self.start("A2")
        return self.a

    def x(self, uid):
        return self.model.database.rows[("takeoff", uid)]["x"]

    def settled(self):
        self.assertTrue(self.model.settle())
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(convergence_violations(self.model), [])
        self.assertEqual(residue_violations(self.model), [])

    def assert_no_payload_logged(self):
        logged = [record.getMessage() for record in self.log.records]
        self.assertEqual([line for line in logged if str(_SECRET_X) in line], [])


class WaitingChangesSurviveARestartTests(_JournalBase):
    def test_changes_waiting_at_a_crash_are_sent_once_after_the_restart(self):
        first, second, _third = self.takeoffs
        operations = self.waiting((first, _FIRST_X), (second, _SECRET_X))
        self.assertEqual(
            [change.operation_id for change in self.journaled()],
            [op.operation_id for op in operations],
        )
        restarted = self.restart()
        self.assertTrue(
            self.rounds(
                lambda: (self.x(first), self.x(second)) == (_FIRST_X, _SECRET_X)
            ),
            restarted.states[-6:],
        )
        self.settled()
        self.assertFalse(self.journal_path().exists())
        self.assertEqual(restarted.notices, [])
        for operation in operations:
            self.assertEqual(
                self.model.database.commit_attempts.get(operation.operation_id), 1
            )
        self.assert_no_payload_logged()

    def start_on(self, name, database_guid):
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(
                server="model-server", database="MODEL", database_guid=database_guid
            ),
            database_id="saved-connection",
            schema_version=SQL_SCHEMA_V1.version,
        )
        with patch.object(
            DatabaseDescriptor, "for_sql_server", lambda *_args, **_options: descriptor
        ):
            return self.start(name)

    def test_changes_come_back_only_for_the_database_they_were_made_in(self):
        first, _second, _third = self.takeoffs
        guids = [str(uuid.uuid4()) for _ in range(2)]
        for opened, sent in ((guids[0], True), (guids[1], False)):
            with self.subTest(sent=sent):
                self.model.crash(self.a, self.folder)
                self.a = self.start_on(f"before-{sent}", guids[0])
                (operation,) = self.waiting((first, _FIRST_X))
                self.model.crash(self.a, self.folder)
                self.a = self.start_on(f"after-{sent}", opened)
                self.rounds(count=10)
                self.settled()
                self.assertEqual(
                    self.a.replayed, [operation.operation_id] if sent else []
                )
                self.assertEqual(
                    operation.operation_id in self.model.database.markers, sent
                )
                self.assertFalse(self.journal_path().exists())
                aside = [p for p in self.folder.iterdir() if ".unreadable-" in p.name]
                self.assertEqual(len(aside), 0 if sent else 1)

    def test_two_waiting_changes_of_one_item_are_both_saved_in_order(self):
        first, _second, _third = self.takeoffs
        operations = self.waiting((first, _FIRST_X), (first, _LATER_X))
        self.model.crash(self.a, self.folder)
        self.a = self.start("A2")
        self.rounds(count=10)
        self.settled()
        waited = [operation.operation_id for operation in operations]
        self.assertEqual(self.a.replayed, waited)
        self.assertEqual(
            [self.model.database.commit_attempts.get(uid) for uid in waited], [1, 1]
        )
        self.assertTrue(set(waited) <= set(self.model.database.markers))
        self.assertEqual(self.x(first), _LATER_X)
        self.assertEqual(self.a.notices, [])

    def test_a_change_on_an_item_another_user_changed_meanwhile_is_dropped_alone(self):
        first, second, _third = self.takeoffs
        self.waiting((first, _FIRST_X), (second, _LATER_X))
        self.model.crash(self.a, self.folder)
        changed = self.edit(self.b, first, 99)
        self.rounds(lambda: bool(changed.results))
        self.assertEqual(
            changed.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        restarted = self.start("A2")
        self.a = restarted
        self.assertTrue(self.rounds(lambda: self.x(second) == _LATER_X))
        self.settled()
        self.assertEqual(self.x(first), 99)
        self.assertEqual(restarted.notices, [CHANGED.format(kinds=TAKEOFF_CHANGE)])
        self.assertFalse(self.journal_path().exists())

    def test_a_change_that_committed_before_the_crash_is_not_sent_again(self):
        first, _second, _third = self.takeoffs
        (operation,) = self.waiting((first, _FIRST_X))
        stale_journal = self.journal_path().read_bytes()
        self.a.store.go_offline(0)
        self.assertTrue(self.rounds(lambda: bool(operation.results)))
        self.assertEqual(
            operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        self.model.crash(self.a, self.folder)
        self.journal_path().write_bytes(stale_journal)
        restarted = self.start("A2")
        self.a = restarted
        self.rounds(count=10)
        self.settled()
        self.assertEqual(restarted.replayed, [])
        self.assertEqual(
            self.model.database.commit_attempts.get(operation.operation_id), 1
        )
        self.assertFalse(self.journal_path().exists())
        self.assertEqual(restarted.notices, [])

    def test_changes_older_than_ten_minutes_are_reported_and_not_sent(self):
        first, _second, _third = self.takeoffs
        before = self.x(first)
        self.waiting((first, _FIRST_X))
        self.model.crash(self.a, self.folder)
        self.model.tick(WAITING_SQL_CHANGES_MAX_SECONDS + 1)
        restarted = self.start("A2")
        self.a = restarted
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.x(first), before)
        self.assertEqual(restarted.replayed, [])
        self.assertEqual(restarted.notices, [TOO_OLD.format(kinds=TAKEOFF_CHANGE)])
        self.assertFalse(self.journal_path().exists())

    def test_the_journal_holds_at_most_the_bound_and_refuses_the_rest_aloud(self):
        uids = self.takeoffs
        total = WAITING_SQL_CHANGES_MAX_COUNT + 6
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(_DROP_SECONDS)
        self.rounds(count=3, skip=(self.b,))
        operations = [
            self.edit(self.a, uids[index % len(uids)], index) for index in range(total)
        ]
        self.rounds(count=3, skip=(self.b,))
        refused = [op for op in operations if op.results]
        journaled = {change.operation_id for change in self.journaled()}
        self.assertLessEqual(len(journaled), WAITING_SQL_CHANGES_MAX_COUNT)
        self.assertEqual(
            journaled,
            {op.operation_id for op in operations if not op.results},
            "a waiting change is neither journaled nor refused",
        )
        self.assertEqual(len(journaled) + len(refused), total)
        for operation in refused:
            self.assertEqual(
                operation.results[-1].outcome_status, MutationOutcomeStatus.REJECTED
            )
        self.a.store.go_offline(0)
        self.assertTrue(self.model.settle())

    def test_a_change_whose_reply_was_lost_before_the_crash_is_not_sent_again(self):
        first, _second, _third = self.takeoffs
        self.a.next_fault = "lost_reply"
        (operation,) = self.waiting((first, _FIRST_X))
        stale_journal = self.journal_path().read_bytes()
        self.a.store.go_offline(0)
        database = self.model.database
        self.assertTrue(
            self.rounds(
                lambda: operation.operation_id in database.markers, skip=(self.b,)
            )
        )
        self.model.crash(self.a, self.folder)
        self.journal_path().write_bytes(stale_journal)
        restarted = self.start("A2")
        self.a = restarted
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.x(first), _FIRST_X)
        self.assertEqual(restarted.replayed, [])
        self.assertEqual(database.commit_attempts.get(operation.operation_id), 1)
        self.assertEqual(restarted.notices, [])

    def crash_after_a_lost_reply(self, uid, x):
        """The change is stored, its reply is lost and the application is
        killed with the change still in the journal."""
        self.a.next_fault = "lost_reply"
        (operation,) = self.waiting((uid, x))
        journal = self.journal_path().read_bytes()
        self.a.store.go_offline(0)
        self.assertTrue(
            self.rounds(
                lambda: operation.operation_id in self.model.database.markers,
                skip=(self.b,),
            )
        )
        self.model.crash(self.a, self.folder)
        self.journal_path().write_bytes(journal)
        return operation

    def test_a_stored_change_is_not_called_lost_after_ten_minutes(self):
        first, second, _third = self.takeoffs
        for failures in (0, 2):
            with self.subTest(failures=failures):
                uid = second if failures else first
                operation = self.crash_after_a_lost_reply(uid, _FIRST_X)
                self.model.tick(WAITING_SQL_CHANGES_MAX_SECONDS + 1)
                self.a = self.model_client_that_cannot_ask(failures)
                self.rounds(count=10)
                self.settled()
                self.assertEqual(self.x(uid), _FIRST_X)
                self.assertEqual(self.a.replayed, [])
                self.assertEqual(self.a.notices, [])
                self.assertEqual(
                    self.model.database.commit_attempts.get(operation.operation_id), 1
                )
                self.assertFalse(self.journal_path().exists())

    def model_client_that_cannot_ask(self, failures):
        """Start A again; its first `failures` questions about a change fail."""
        add_client = self.model.add_client

        def add(*args, **kwargs):
            client = add_client(*args, **kwargs)
            for _failure in range(failures):
                client.store.arm(
                    "query_operation", OSError(10054, "model network drop")
                )
            return client

        self.model.add_client = add
        try:
            return self.start("A2")
        finally:
            del self.model.add_client

    def test_an_old_change_is_reported_once_when_the_answer_comes_later(self):
        first, _second, _third = self.takeoffs
        before = self.x(first)
        self.waiting((first, _FIRST_X))
        self.model.crash(self.a, self.folder)
        self.model.tick(WAITING_SQL_CHANGES_MAX_SECONDS + 1)
        self.a = self.model_client_that_cannot_ask(1_000)
        self.rounds(count=5)
        self.assertEqual(self.a.notices, [])
        self.assertEqual(len(self.journaled()), 1)
        self.a.store.faults.clear()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.x(first), before)
        self.assertEqual(self.a.replayed, [])
        self.assertEqual(self.a.notices, [TOO_OLD.format(kinds=TAKEOFF_CHANGE)])
        self.assertFalse(self.journal_path().exists())

    def test_a_check_that_fails_once_is_repeated_and_the_change_is_sent(self):
        first, second, _third = self.takeoffs
        for uid, reads in ((first, "operation"), (second, "versions")):
            with self.subTest(reads):
                (operation,) = self.waiting((uid, _FIRST_X))
                self.model.crash(self.a, self.folder)
                read = DatabaseConcurrencyTokenService.read_server_state
                failures = [OSError(10054, "model network drop")]

                def read_once_broken(service, *args, failures=failures, read=read):
                    if failures:
                        raise failures.pop()
                    return read(service, *args)

                if reads == "operation":
                    self.a = self.model_client_that_cannot_ask(1)
                    failures = self.a.store.faults["query_operation"]
                    self.rounds(count=10)
                else:
                    with patch.object(
                        DatabaseConcurrencyTokenService,
                        "read_server_state",
                        read_once_broken,
                    ):
                        self.a = self.start("A2")
                        self.rounds(count=10)
                self.assertEqual(failures, [], "the check never failed")
                self.settled()
                self.assertEqual(self.x(uid), _FIRST_X)
                self.assertEqual(self.a.replayed, [operation.operation_id])
                self.assertEqual(self.a.notices, [])
                self.assertFalse(self.journal_path().exists())

    def test_a_change_made_during_a_drop_through_the_real_bridge_returns(self):
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        first, _second, _third = self.takeoffs
        self.waiting()
        coordinator = self.a.coordinator
        dispatcher = coordinator._dispatcher
        operations = []

        def edit():
            coordinator._dispatcher = QtCallbackBridge()
            operations.append(self.edit(self.a, first, _FIRST_X))

        thread = threading.Thread(target=edit, daemon=True)
        thread.start()
        thread.join(_CONNECT_SECONDS)
        hung = thread.is_alive()
        if hung:
            coordinator._lock.release()
            thread.join(_CONNECT_SECONDS)
        coordinator._dispatcher = dispatcher
        self.assertFalse(hung, "the change made during the drop deadlocked")
        self.assertEqual(len(self.journaled()), 1)
        self.a.store.go_offline(0)
        self.settled()
        self.assertEqual(self.x(first), _FIRST_X)
        self.assertEqual(
            self.model.database.commit_attempts.get(operations[0].operation_id), 1
        )

    def test_the_journal_is_read_once_per_session_start(self):
        first, _second, _third = self.takeoffs
        self.waiting((first, _FIRST_X))
        self.model.crash(self.a, self.folder)
        loads = []

        class CountingJournal(JsonWaitingSqlChangeJournal):
            def load(self, database_id):
                loads.append(database_id)
                return super().load(database_id)

        self.a = self.start("A2", CountingJournal(self.folder))
        self.assertTrue(self.rounds(lambda: self.x(first) == _FIRST_X))
        self.rounds(count=10)
        self.settled()
        self.assertEqual(len(loads), 1)


class ChangeKeptBeforeTheReplayTests(_JournalBase):
    """2026-12-24: the computer slept between the start of the session and the
    first replay. The change made in between was kept for the reconnect and
    written over the older file, so the changes from before the crash were
    lost with no message."""

    def connect_without_a_replay(self):
        self.model.crash(self.a, self.folder)
        self.a = client = self.model.add_client(
            "A2",
            user="alice",
            computer="PC-1",
            cached_versions=True,
            waiting_journal=JsonWaitingSqlChangeJournal(self.folder),
        )
        client.notices = []
        client.events.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message="", **_payload: client.notices.append(message),
        )
        self.assertTrue(
            client.coordinator.start_database(
                client.database_id, retry_initial_failure=True
            )
        )
        runtime = client.runtime()
        deadline = time.monotonic() + _CONNECT_SECONDS
        while not runtime.command_event.is_parked():
            self.assertLess(time.monotonic(), deadline)
            client.pump()
            time.sleep(0.001)
        client.pump()
        self.assertTrue(client.capabilities.is_editable(client.database_id))
        self.assertTrue(runtime.waiting_replay_due)
        client.tokens.load_bid(client.database_id, str(BID))

    def sleep_and_reconnect(self, *operations):
        self.model.tick(_STALE_SESSION_SECONDS)
        self.a.store.go_offline(_DROP_SECONDS)
        self.rounds(count=3, skip=(self.b,))
        self.assertTrue(self.a.runtime().waiting_replay_due)
        self.assertEqual(
            [change.operation_id for change in self.journaled()],
            [operation.operation_id for operation in operations],
        )
        self.a.store.go_offline(0)
        self.rounds(count=10)
        self.settled()
        self.assertFalse(self.journal_path().exists())

    def test_older_changes_are_sent_after_the_reconnect_and_each_only_once(self):
        first, second, _third = self.takeoffs
        (older,) = self.waiting((first, _FIRST_X))
        self.connect_without_a_replay()
        newer = self.edit(self.a, second, _LATER_X)
        self.sleep_and_reconnect(older, newer)
        self.assertEqual((self.x(first), self.x(second)), (_FIRST_X, _LATER_X))
        self.assertEqual(self.a.replayed, [older.operation_id])
        for operation in (older, newer):
            self.assertEqual(
                self.model.database.commit_attempts.get(operation.operation_id), 1
            )
        self.assertEqual(self.a.notices, [])

    def test_an_older_change_and_a_newer_one_of_the_same_item_are_both_saved(self):
        first, _second, _third = self.takeoffs
        (older,) = self.waiting((first, _FIRST_X))
        self.connect_without_a_replay()
        newer = self.edit(self.a, first, _LATER_X)
        self.sleep_and_reconnect(older, newer)
        self.assert_both_saved_in_order(older, newer)
        self.assertEqual(self.x(first), _LATER_X)

    def test_an_older_change_goes_out_before_a_newer_one_due_in_the_same_loop(self):
        first, _second, _third = self.takeoffs
        (older,) = self.waiting((first, _FIRST_X))
        self.connect_without_a_replay()
        newer = self.edit(self.a, first, _LATER_X)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.x(first), _LATER_X)
        self.assert_both_saved_in_order(older, newer)
        self.assertFalse(self.journal_path().exists())

    def assert_both_saved_in_order(self, older, newer):
        self.assertEqual(self.a.replayed, [older.operation_id])
        markers = self.model.database.markers
        self.assertLess(
            markers[older.operation_id]["version"],
            markers[newer.operation_id]["version"],
        )
        self.assertEqual(self.a.notices, [])

    def held_behind_a_check_that_fails(self, *names):
        """The older change cannot be checked; a newer one waits behind it."""
        first, second, _third = self.takeoffs
        (older,) = self.waiting((first, _FIRST_X))
        self.connect_without_a_replay()
        for name in names or ("query_operation",):
            for _attempt in range(10_000):
                self.a.store.arm(name, OSError(10054, "model network drop"))
        newer = self.edit(self.a, second, _LATER_X)
        self.rounds(count=10)
        return older, newer

    def test_a_newer_change_waits_until_the_older_one_can_be_checked(self):
        first, second, _third = self.takeoffs
        older, newer = self.held_behind_a_check_that_fails()
        self.assertEqual(newer.results, [])
        self.a.store.faults.clear()
        self.rounds(count=10)
        self.settled()
        self.assertEqual((self.x(first), self.x(second)), (_FIRST_X, _LATER_X))
        self.assert_both_saved_in_order(older, newer)

    def test_a_newer_change_is_sent_when_the_older_one_expires_unchecked(self):
        first, second, _third = self.takeoffs
        before = self.x(first)
        _older, newer = self.held_behind_a_check_that_fails()
        for _step in range(13):
            self.model.tick(WAITING_SQL_CHANGES_MAX_SECONDS / 12)
            self.rounds(count=2)
        self.assertEqual(
            newer.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual((self.x(first), self.x(second)), (before, _LATER_X))
        self.assertEqual(self.a.notices, [])
        self.a.store.faults.clear()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.a.notices, [TOO_OLD.format(kinds=TAKEOFF_CHANGE)])

    def test_closing_does_not_wait_for_an_older_change_that_cannot_be_checked(self):
        first, second, _third = self.takeoffs
        before = self.x(first)
        older, newer = self.held_behind_a_check_that_fails()
        drained = []
        self.a.coordinator.drain_database_mutations_async(
            self.a.database_id, lambda *result: drained.append(result)
        )
        self.rounds(count=10)
        self.assertEqual(len(drained), 1)
        self.assertEqual(
            newer.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual((self.x(first), self.x(second)), (before, _LATER_X))
        self.assertEqual(
            [change.operation_id for change in self.journaled()], [older.operation_id]
        )

    def test_a_drop_while_the_older_change_cannot_be_checked_loses_nothing(self):
        first, second, _third = self.takeoffs
        older, newer = self.held_behind_a_check_that_fails()
        self.a.store.faults.clear()
        self.sleep_and_reconnect(older, newer)
        self.assertEqual((self.x(first), self.x(second)), (_FIRST_X, _LATER_X))
        self.assert_both_saved_in_order(older, newer)

    def test_a_newer_change_is_sent_when_the_older_one_cannot_be(self):
        first, second, _third = self.takeoffs
        before = self.x(first)

        broken = Mock(side_effect=ValueError("model replayer failed"))
        for replayer in (None, broken):
            with self.subTest(replayer=replayer):
                self.waiting((first, _FIRST_X))
                self.connect_without_a_replay()
                self.a.coordinator.set_waiting_change_replayer(replayer)
                newer = self.edit(self.a, second, _LATER_X)
                if replayer is None:
                    self.rounds(count=10)
                else:
                    with self.assertRaisesRegex(ValueError, "model replayer failed"):
                        self.rounds(count=10)
                    self.rounds(count=10)
                self.assertEqual(
                    newer.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
                )
                self.assertEqual((self.x(first), self.x(second)), (before, _LATER_X))

    def test_a_change_of_another_user_in_between_refuses_both(self):
        first, _second, _third = self.takeoffs
        (older,) = self.waiting((first, _FIRST_X))
        self.connect_without_a_replay()
        newer = self.edit_seen(self.a, first, _LATER_X)
        self.model.tick(_STALE_SESSION_SECONDS)
        self.a.store.go_offline(_DROP_SECONDS)
        self.rounds(count=3, skip=(self.b,))
        self.edit(self.b, first, 99)
        self.rounds(count=3)
        self.a.store.go_offline(0)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.x(first), 99)
        self.assertEqual(self.a.replayed, [])
        self.assertEqual(self.a.notices, [CHANGED.format(kinds=TAKEOFF_CHANGE)])
        self.assertEqual(
            [result.outcome_status for result in newer.results],
            [MutationOutcomeStatus.CONFLICT],
        )
        self.assertNotIn(older.operation_id, self.model.database.markers)

    def edit_seen(self, client, uid, x):
        return client.submit(
            f"edit {uid}",
            (entity("takeoff", uid),),
            [("update", ("takeoff", uid), {"x": x}, None)],
            mutation_type=CollaborationMutationType.TAKEOFF_PROPERTIES,
            cache_checked=True,
        )

    def test_an_expired_older_change_is_reported_once_and_not_sent(self):
        first, second, _third = self.takeoffs
        before = self.x(first)
        (older,) = self.waiting((first, _FIRST_X))
        self.model.tick(WAITING_SQL_CHANGES_MAX_SECONDS + 1)
        self.connect_without_a_replay()
        newer = self.edit(self.a, second, _LATER_X)
        self.sleep_and_reconnect(older, newer)
        self.assertEqual((self.x(first), self.x(second)), (before, _LATER_X))
        self.assertEqual(self.a.replayed, [])
        self.assertEqual(self.a.notices, [TOO_OLD.format(kinds=TAKEOFF_CHANGE)])


class _Cursor:
    def __init__(self, locks):
        self.locks = locks

    def execute(self, sql, *parameters):
        self.row = self.locks.violation(sql, parameters)
        return self

    def fetchone(self):
        return self.row


def _token(version):
    return ConcurrencyToken(int(version).to_bytes(8, "big"))


class _ModelWriter:
    """Writes to the model tables behind the SQL writer's own version check."""

    def __init__(self, editor):
        self.editor = editor
        self.written = {}
        self.steps = []
        self.lost_replies = 0
        self.checked = {}

    def verify_plan_items_exist(self, *_args, **_kwargs):
        pass

    def write(self, uid, values):
        self.written.setdefault(uid, {}).update(values)

    def execute(self, request, operation):
        database = self.editor.model.database
        typed = self.editor.requests[request.operation_id]
        with database.guard:
            if request.operation_id in database.markers:
                database.commit(request.session_id, typed, ())
                payload = json.loads(database.markers[request.operation_id]["payload"])
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                    value=payload["value"],
                    commit_attempted=True,
                )
            try:
                self._validate(database, request)
            except sql_writer._OptimisticConflict as conflict:
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.CONFLICT,
                    conflict=SynchronizationConflict(
                        request.database_id, conflict.resource, str(conflict)
                    ),
                )
            self.written = {}
            self.steps = []
            try:
                value = operation(_Harness().executor.recorder)
            except sql_writer._OptimisticConflict as conflict:
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.CONFLICT,
                    conflict=SynchronizationConflict(
                        request.database_id, conflict.resource, str(conflict)
                    ),
                )
            consumed = tuple(
                token
                for token in request.required_lock_tokens
                if token not in request.retained_lock_tokens
            )
            database.commit(
                request.session_id,
                typed,
                [
                    ("update", resource.lease_identity, fields, None)
                    for resource in request.resources
                    if (fields := self.written.get(resource.resource_id))
                ]
                + self.steps
                + [
                    ("update", resource.lease_identity, {}, None)
                    for resource in request.resources
                    if resource.resource_type.endswith("_collection")
                    and resource.lease_identity in database.rows
                ],
                consumed=consumed,
                required=request.required_lock_tokens,
                stored_value=True,
            )
            versions = {
                resource: _token(database.rows[resource.lease_identity]["version"])
                for resource in request.resources
                if resource.lease_identity in database.rows
            }
        if self.lost_replies:
            self.lost_replies -= 1
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                commit_attempted=True,
            )
        return DatabaseMutationResult(
            operation_id=request.operation_id,
            outcome_status=MutationOutcomeStatus.COMMITTED,
            value=value,
            resulting_versions=versions,
            commit_attempted=True,
            consumed_lock_tokens=consumed,
        )

    @staticmethod
    def _validate(database, request):
        locks = LockDatabase()
        for session_id in database.identities:
            locks.add_session(session_id, "user")
        for lock in database.server._live_locks().values():
            resource = lock["resource"]
            locks.add_lock(
                resource.resource_type,
                resource.resource_id,
                lock["owner"],
                lock["token"],
                bid_uid=resource.bid_uid,
            )
        for (resource_type, uid), row in database.rows.items():
            locks.add_version(resource_type, uid, _token(row["version"]).value)
        locks.set_bid(BID, 1).set_status(1, 0)
        sql_writer.SqlProjectWriter._validate_mutation_locks(
            types.SimpleNamespace(request=request),
            _Cursor(locks),
            {
                *request.resources,
                *(item.resource for item in request.expected_versions),
            },
        )


class _Editor:
    """One user's real ProjectWriteService over a model client."""

    def __init__(self, model, client):
        self.model = model
        self.client = client
        self.requests = {}
        harness = _Harness()
        self.writer = _ModelWriter(self)
        page = model.database.live("page")[0]
        condition = model.database.live("condition")[0]
        harness.data.bid_ref = harness.data.loaded_ref = BidRef(
            client.database_id, str(BID)
        )
        harness.data.takeoffs = [
            Takeoff(uid=uid, page_uid=page, condition_uid=condition, position=[0.0] * 4)
            for uid in model.database.live("takeoff")
        ]
        self.service = build_project_write_service(
            **harness.constructor_arguments
            | {
                "save_takeoff_text_properties": self._use_case(
                    lambda updates: [self.writer.write(uid, v) for uid, v in updates]
                ),
                "set_takeoffs_negative": self._use_case(
                    lambda uids, value: [
                        self.writer.write(uid, {"negative": value}) for uid in uids
                    ]
                ),
                "save_takeoff_positions": self._use_case(
                    lambda positions: [
                        self.writer.write(uid, {"position": list(position)})
                        for uid, position in positions
                    ]
                ),
                "mutation_executor": self.writer,
                "session_registry": client.sessions,
                "concurrency_tokens": client.tokens,
                "database_capability_service": client.capabilities,
                "sql_collaboration_provider": lambda: self,
                "event_bus": client.events,
            }
        )
        client.coordinator.set_waiting_change_replayer(
            self.service.replay_waiting_changes
        )

    @staticmethod
    def _use_case(save):
        def execute(_database_id, *args, **_options):
            save(*args)
            return True

        return types.SimpleNamespace(execute=execute)

    def uses_sql_collaboration(self, _database_id):
        return True

    def queue_request(self, request, operation, callback, **options):
        self.requests[request.operation_id] = request
        return self.client.coordinator.queue_request(
            request, operation, callback, **options
        )

    def __getattr__(self, name):
        return getattr(self.client.coordinator, name)

    def _queue(self, queue, *args, **options):
        results = []
        before = set(self.requests)
        queue(self.client.database_id, str(BID), *args, results.append, **options)
        (operation_id,) = set(self.requests) - before
        return types.SimpleNamespace(operation_id=operation_id, results=results)

    def text(self, uid, **values):
        return self._queue(
            self.service.queue_plan_properties, "takeoff_text", [(uid, values)]
        )

    def negative(self, uid, value):
        return self._queue(
            self.service.queue_plan_properties, "takeoff_negative", [(uid, value)]
        )

    def move(self, uid, x):
        return self._queue(
            self.service.queue_plan_geometry,
            takeoff_positions=[(uid, [x, 0.0, x + 1.0, 0.0])],
        )


class _TwoEditorsBase(_JournalBase):
    def setUp(self):
        super().setUp()
        self.mine = _Editor(self.model, self.a)
        self.theirs = _Editor(self.model, self.b)

    def drop(self):
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(_DROP_SECONDS)
        self.rounds(count=3, skip=(self.b,))

    def prepare(self, editor):
        pass

    def open_again(self):
        with patch.object(
            type(self.model), "open", lambda _model, client: self.attach(client)
        ):
            self.start("A2")

    def attach(self, client):
        self.a = client
        self.mine = _Editor(self.model, client)
        self.prepare(self.mine)
        self.assertTrue(client.coordinator.start_database(client.database_id))
        self.assertTrue(
            self.rounds(lambda: client.state() == SynchronizationState.HEALTHY)
        )
        client.tokens.load_bid(client.database_id, str(BID))


class _PlacingEditorsBase(_TwoEditorsBase):
    LISTS = ("pages_collection", "takeoffs_collection", "annotations_collection")

    def setUp(self):
        super().setUp()
        for name in self.LISTS:
            self.model.database.rows[(name, str(BID))] = {"version": 0}
        self.page, self.other_page = self.model.database.live("page")
        for editor in (self.mine, self.theirs):
            self.prepare(editor)
            client = editor.client
            client.tokens.load_bid(client.database_id, str(BID))

    def prepare(self, editor):
        rows = self.model.database.rows
        client, writer = editor.client, editor.writer

        def insert(_database_id, _bid_uid, specs, **_options):
            for spec in specs:
                fields = {"page": spec.page_uid, "condition": spec.condition_uid}
                fields |= {"parent": spec.parent_uid, "x": _SECRET_X}
                writer.steps.append(("create", "takeoff", fields))
            return [f"new-{index}" for index in range(len(specs))]

        def deleter(kind):
            def delete(_database_id, uids, **_options):
                writer.steps.extend(("delete", (kind, uid), None) for uid in uids)
                return True

            return types.SimpleNamespace(
                execute=delete, removed_rows=lambda *_arguments: RemovedTakeoffRows()
            )

        data = editor.service._project_data
        editor.service._insert_takeoffs = types.SimpleNamespace(execute=insert)
        editor.service._delete_pages = deleter("page")
        editor.service._delete_takeoffs = deleter("takeoff")
        data.get_page_annotations = lambda _page_uid: []
        data.get_all_annotations = lambda: [
            types.SimpleNamespace(
                uid=uid.split("/")[1],
                annotation_type=uid.split("/")[0],
                properties={"BidTakeoffToUID": row["from"]},
            )
            for (kind, uid), row in rows.items()
            if kind == "annotation" and "from" in row
        ]
        data.get_page_takeoffs = lambda page_uid: [
            types.SimpleNamespace(uid=uid)
            for uid in client.local_uids("takeoff")
            if rows.get(("takeoff", uid), {}).get("page") == page_uid
        ]

    def place(self, editor, page_uid, parent_uid=None):
        condition = self.model.database.live("condition")[0]
        spec = InsertTakeoffSpec(
            condition, page_uid, None, [0.0, 0.0, 1.0, 0.0], parent_uid
        )
        operation = types.SimpleNamespace(operation_id=str(uuid.uuid4()), results=[])
        editor.service.queue_takeoff_placement(
            editor.client.database_id,
            str(BID),
            [spec],
            operation.operation_id,
            operation.results.append,
        )
        return operation

    def foreign_placement(self, page_uid, parent_uid=None):
        before = set(self.model.database.live("takeoff"))
        self.place(self.theirs, page_uid, parent_uid)
        for _ in range(10):
            self.model.round(skip=(self.a,))
        (uid,) = set(self.model.database.live("takeoff")) - before
        return uid

    def reconnect(self):
        self.a.store.go_offline(0)
        self.rounds(count=15)
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY)

    def takeoffs_on(self, page_uid):
        rows = self.model.database.rows
        return [
            uid
            for uid in self.model.database.live("takeoff")
            if rows[("takeoff", uid)]["page"] == page_uid
        ]


class WindowAnswersLateTests(_JournalBase):
    """2026-12-26: the worker took the waiting changes as soon as the session had
    caught up, but editing opens only when the window has handled the restored
    connection. A change taken in between was cancelled and left the journal."""

    def worker_alone(self, count=6):
        for _ in range(count):
            self.model.tick()
            self.a.step()

    def restored_but_not_shown(self):
        self.a.store.go_offline(0)
        self.worker_alone()
        self.assertTrue(self.a.runtime().healthy)
        self.assertFalse(self.a.capabilities.is_editable(self.a.database_id))

    def assert_saved_once(self, *operations):
        self.assertTrue(self.rounds(lambda: all(op.results for op in operations)))
        self.settled()
        for operation in operations:
            self.assertEqual(
                [result.outcome_status for result in operation.results],
                [MutationOutcomeStatus.COMMITTED],
            )
            self.assertEqual(
                self.model.database.commit_attempts[operation.operation_id], 1
            )
        self.assertEqual(self.a.notices, [])
        self.assertEqual(self.journaled(), ())

    def test_a_waiting_change_is_saved(self):
        first, second, _third = self.takeoffs
        operations = self.waiting((first, _FIRST_X), (second, _LATER_X))
        self.restored_but_not_shown()
        self.assertEqual(
            [change.operation_id for change in self.journaled()],
            [operation.operation_id for operation in operations],
        )
        self.assert_saved_once(*operations)
        self.assertEqual((self.x(first), self.x(second)), (_FIRST_X, _LATER_X))

    def test_the_worker_goes_on_as_soon_as_the_window_has_answered(self):
        self.waiting((self.takeoffs[0], _FIRST_X))
        self.restored_but_not_shown()
        wake = self.a.runtime().command_event
        self.assertFalse(wake.is_set())
        self.a.pump()
        self.assertTrue(self.a.capabilities.is_editable(self.a.database_id))
        self.assertTrue(wake.is_set())

    def test_a_change_made_during_the_connect_that_succeeds_is_saved(self):
        first, _second, _third = self.takeoffs
        self.waiting()
        reader = self.a.coordinator._remote_reader
        connect = reader.initial_reconciliation
        made = []

        def edit_while_connecting(*args):
            hydrated = connect(*args)
            made.append(self.edit(self.a, first, _FIRST_X))
            return hydrated

        with patch.object(reader, "initial_reconciliation", edit_while_connecting):
            self.restored_but_not_shown()
        self.assertEqual(len(made), 1)
        self.assert_saved_once(*made)
        self.assertEqual(self.x(first), _FIRST_X)

    def test_a_change_made_before_the_window_has_answered_is_saved(self):
        first, second, _third = self.takeoffs
        (older,) = self.waiting((first, _FIRST_X))
        self.restored_but_not_shown()
        newer = self.edit(self.a, second, _LATER_X)
        self.worker_alone(2)
        self.assert_saved_once(older, newer)
        self.assertEqual((self.x(first), self.x(second)), (_FIRST_X, _LATER_X))

    def test_a_second_drop_before_the_answer_loses_nothing(self):
        first, _second, _third = self.takeoffs
        (change,) = self.waiting((first, _FIRST_X))
        self.restored_but_not_shown()
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(_DROP_SECONDS)
        self.worker_alone(3)
        self.assertFalse(self.a.runtime().healthy)
        self.rounds(count=3, skip=(self.b,))
        self.assertEqual(change.results, [])
        self.restored_but_not_shown()
        self.assert_saved_once(change)
        self.assertEqual(self.x(first), _FIRST_X)

    def test_a_change_is_answered_when_the_permission_ended_during_the_drop(self):
        first, _second, _third = self.takeoffs
        before = self.x(first)
        (change,) = self.waiting((first, _FIRST_X))
        self.a.store.go_offline(0)
        with patch.object(self.a.capabilities, "mark_connected", return_value=False):
            self.worker_alone()
        self.assertFalse(self.a.worker_alive())
        self.a.pump()
        self.assertEqual(self.a.state(), SynchronizationState.READ_ONLY)
        self.assertEqual(
            [result.outcome_status for result in change.results],
            [MutationOutcomeStatus.CANCELLED_BEFORE_START],
        )
        self.assertEqual(self.x(first), before)

    def test_closing_before_the_answer_says_that_the_change_still_waits(self):
        first, _second, _third = self.takeoffs
        (change,) = self.waiting((first, _FIRST_X))
        self.restored_but_not_shown()
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda *result: drained.append(result)
        )
        self.assertEqual(drained, [(False, WAITING_FOR_RECONNECT)])
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 1)
        self.assert_saved_once(change)


class CancelledForARealReasonTests(_JournalBase):
    def second_after_a_failed_record(self, state):
        first, second, _third = self.takeoffs
        save = self.a.journal.save

        def full(record):
            if record.state == state:
                raise OSError(28, "disk full")
            save(record)

        with patch.object(self.a.journal, "save", full):
            self.edit(self.a, first, _FIRST_X)
            behind = self.edit(self.a, second, _LATER_X)
            self.rounds(count=4, skip=(self.b,))
        return behind

    def assert_cancelled(self, operation, reason):
        self.assertEqual(
            [(r.outcome_status, r.message) for r in operation.results],
            [(MutationOutcomeStatus.CANCELLED_BEFORE_START, reason)],
        )

    def test_a_change_behind_a_full_disk_names_no_internal_record(self):
        for state in (PendingMutationState.EXECUTING, PendingMutationState.PROJECTING):
            with self.subTest(state=state.value):
                self.doCleanups()
                self.setUp()
                self.assert_cancelled(self.second_after_a_failed_record(state), STOPPED)

    def test_a_change_waiting_when_the_feed_cannot_be_read_names_no_internal_text(
        self,
    ):
        for error, reason in (
            (ValueError("SQL Change Tracking metadata is unavailable."), RELOADED),
            (
                sql_schema_mismatch("SQL change-feed metadata is missing."),
                PERMISSION_CHANGED,
            ),
        ):
            with self.subTest(type(error).__name__):
                self.doCleanups()
                self.setUp()
                with patch.object(
                    coordinator_module.SqlCollaborationCoordinator,
                    "_process_mutation_requests",
                    lambda *_args: None,
                ):
                    waiting = self.edit(self.a, self.takeoffs[0], _FIRST_X)
                    self.a.store.arm("poll_changes", error)
                    self.rounds(count=3, skip=(self.b,))
                self.assert_cancelled(waiting, reason)


class RefusalNotShownBeforeADropTests(_JournalBase):
    """2026-12-26: a waiting change was refused, but the connection dropped again
    before the window had shown the refusal."""

    def test_the_change_leaves_the_journal_and_is_not_sent_after_a_restart(self):
        first, _second, _third = self.takeoffs
        before = self.x(first)
        (refused,) = self.waiting((first, _FIRST_X))
        self.b.select(entity("takeoff", first))
        self.rounds(count=2, skip=(self.a,))
        self.assertTrue(self.model.database.lock_rows())
        self.a.store.go_offline(0)
        runtime = self.a.runtime()
        for _ in range(_ROUNDS):
            self.model.tick()
            for step in (self.b.pump, self.b.step, self.b.pump, self.a.step):
                step()
            if self.a.capabilities.is_editable(self.a.database_id):
                if runtime.mutation_requests.empty():
                    break
            else:
                self.a.pump()
        self.assertTrue(runtime.mutation_requests.empty())
        self.assertEqual(refused.results, [])
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(_STALE_SESSION_SECONDS)
        for _ in range(3):
            self.model.tick()
            self.a.step()
        self.assertFalse(runtime.healthy)
        self.assertEqual(refused.results, [])
        self.a.store.go_offline(0)
        with patch.object(
            self.a.store, "query_operation", wraps=self.a.store.query_operation
        ) as asked:
            self.a.step()
        asked.assert_called_once_with(self.a.database_id, refused.operation_id)
        self.rounds(count=20)
        self.assertEqual(
            [result.message for result in refused.results],
            ["This item is being edited by bob on PC-2."],
        )
        self.assertEqual(self.journaled(), ())
        self.assertEqual(self.a.journal.list_all(), ())
        self.b.deselect_all()
        self.rounds(count=3)
        self.restart()
        self.rounds(count=20)
        self.settled()
        self.assertEqual(self.x(first), before)
        self.assertEqual(self.a.replayed, [])
        self.assertEqual(self.a.notices, [])


class ReconnectEndedForGoodTests(_TwoEditorsBase):
    """2026-12-26: after a drop the reconnect ended for good, but every change
    made from then on still waited for it and was lost without a word."""

    def ended(self, failure):
        """A drop with one waiting change, then a reconnect that ends the worker."""
        first, _second, _third = self.takeoffs
        client = self.a
        self.drop()
        waited = self.mine.move(first, _FIRST_X)
        self.assertEqual(client.coordinator.writes_waiting_for_reconnect(), 1)
        client.store.go_offline(0)
        with (
            patch.object(client.capabilities, "mark_connected", return_value=False)
            if failure is None
            else patch.object(
                client.coordinator._remote_reader,
                "initial_reconciliation",
                side_effect=failure,
            )
        ):
            self.rounds(lambda: not client.worker_alive(), skip=(self.b,))
            self.rounds(count=2, skip=(self.b,))
        self.assertFalse(client.worker_alive())
        return waited

    def assert_nothing_waits(self):
        coordinator = self.a.coordinator
        self.assertEqual(coordinator.databases_waiting_for_reconnect(), ())
        self.assertEqual(coordinator.writes_waiting_for_reconnect(), 0)
        self.assertEqual(self.journaled(), ())
        self.assertEqual(self.a.journal.list_all(), ())
        self.assertEqual(self.a.pending.for_database(self.a.database_id), ())

    def test_changes_after_a_lost_permission_are_refused_at_once(self):
        self.check_an_end(
            SynchronizationState.READ_ONLY,
            None,
            "Your permission to edit this database or its structure changed.",
        )

    def test_changes_after_a_needed_sign_in_are_refused_at_once(self):
        self.check_an_end(
            SynchronizationState.CREDENTIAL_REQUIRED,
            DatabaseCatalogError("Sign in again.", credential_required=True),
            "Sign in again.",
        )

    def test_changes_after_an_expired_session_are_refused_at_once(self):
        self.check_an_end(
            SynchronizationState.DISCONNECTED,
            DatabaseCatalogError("Session expired.", session_expired=True),
            "Session expired.",
        )

    def test_changes_after_an_unexpected_error_are_refused_at_once(self):
        self.check_an_end(
            SynchronizationState.DISCONNECTED,
            RuntimeError("unexpected"),
            "The connection to the database stopped after an unexpected error.",
        )

    def check_an_end(self, state, failure, reason):
        first, second, third = self.takeoffs
        rows = self.model.database.rows
        before = copy.deepcopy([rows[("takeoff", uid)] for uid in self.takeoffs])
        waited = self.ended(failure)
        self.assertEqual(self.a.state(), state)
        self.assertEqual(
            [(r.outcome_status, r.message) for r in waited.results],
            [(MutationOutcomeStatus.CANCELLED_BEFORE_START, reason)],
        )
        self.assert_nothing_waits()
        for change in (
            self.mine.move(second, _LATER_X),
            self.mine.negative(third, True),
            self.mine.text(first, name_font_bold=True),
        ):
            self.assertEqual(
                [(r.outcome_status, r.message) for r in change.results],
                [(MutationOutcomeStatus.REJECTED, NOT_READY)],
            )
        self.assert_nothing_waits()
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda *answer: drained.append(answer)
        )
        self.assertEqual([success for success, _message in drained], [False])
        self.assertNotIn(WAITING_FOR_RECONNECT, drained[0][1])
        self.a.coordinator.drain_all_mutations_async(
            lambda *answer: drained.append(answer)
        )
        self.assertEqual(drained[1:], [(True, "")])
        self.a.events.publish(
            AppEvents.DATABASE_CAPABILITIES_CHANGED, file_path=self.a.database_id
        )
        self.assertTrue(
            self.rounds(lambda: self.a.state() == SynchronizationState.HEALTHY)
        )
        self.settled()
        self.assertEqual([rows[("takeoff", uid)] for uid in self.takeoffs], before)
        self.assertEqual((self.a.replayed, self.a.notices), ([], []))


class CancelledPlacementTests(_PlacingEditorsBase):
    """2026-12-26: a placement undone during a drop stayed in the journal, so
    after a crash the user was told that it could not be sent again."""

    def test_a_placement_cancelled_during_a_drop_is_not_mentioned_after_a_crash(self):
        uid = self.takeoffs[0]
        placed = self.takeoffs_on(self.page)
        self.drop()
        cancelled = self.place(self.mine, self.page)
        moved = self.mine.move(uid, _FIRST_X)
        self.rounds(count=3, skip=(self.b,))
        self.assertTrue(
            self.mine.service.cancel_queued_sql_mutation(
                self.a.database_id, cancelled.operation_id
            )
        )

        def drop_again(*_args):
            self.a.store.go_offline(_DROP_SECONDS)
            raise OSError(10054, "model network drop")

        self.a.store.go_offline(0)
        with patch.object(
            self.a.coordinator._remote_reader,
            "initial_reconciliation",
            Mock(side_effect=drop_again),
        ) as reconnect:
            self.rounds(count=3, skip=(self.b,))
        reconnect.assert_called_once()
        self.assertEqual(cancelled.results, [])
        self.assertEqual(
            [change.operation_id for change in self.journaled()], [moved.operation_id]
        )
        self.model.crash(self.a, self.folder)
        self.open_again()
        self.rounds(count=15)
        self.assertEqual(residue_violations(self.model), [])
        self.assertEqual(self.a.notices, [])
        self.assertEqual(self.takeoffs_on(self.page), placed)
        self.assertIn(moved.operation_id, self.model.database.markers)
        self.assertNotIn(cancelled.operation_id, self.model.database.commit_attempts)

    def undone_placement(self):
        self.drop()
        placement = self.place(self.mine, self.page)
        self.rounds(count=3, skip=(self.b,))
        self.assertTrue(
            self.mine.service.cancel_queued_sql_mutation(
                self.a.database_id, placement.operation_id
            )
        )
        return placement

    def drained(self):
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda *result: drained.append(result)
        )
        self.rounds(count=3, skip=(self.b,))
        return drained

    def test_an_undone_placement_does_not_hold_up_closing(self):
        self.undone_placement()
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 0)
        self.assertEqual(self.drained(), [(True, "")])

    def test_closing_while_connected_waits_for_the_answer_to_an_undone_placement(self):
        placement = self.place(self.mine, self.page)
        self.assertTrue(
            self.mine.service.cancel_queued_sql_mutation(
                self.a.database_id, placement.operation_id
            )
        )
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda *result: drained.append((len(placement.results), *result))
        )
        self.assertEqual(drained, [])
        self.rounds(count=2, skip=(self.b,))
        self.assertEqual(drained, [(1, True, "")])
        self.assertEqual(self.a.coordinator._withdrawn_write_ids, set())

    def test_an_undone_placement_is_not_told_when_the_connection_drops_at_once(self):
        placement = self.undone_placement()
        self.a.store.go_offline(0)
        runtime = self.a.runtime()
        for _ in range(_ROUNDS):
            self.model.tick()
            self.a.step()
            if runtime.mutation_requests.empty():
                break
            self.a.pump()
        self.assertTrue(runtime.mutation_requests.empty())
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(_DROP_SECONDS)
        for _ in range(2):
            self.model.tick()
            self.a.step()
        self.assertTrue(self.a.coordinator.databases_waiting_for_reconnect())
        self.assertEqual(placement.results, [])
        self.assertEqual(self.drained(), [(True, "")])

    def test_only_the_changes_that_are_not_undone_hold_up_closing(self):
        self.undone_placement()
        self.mine.move(self.takeoffs[0], _FIRST_X)
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 1)
        self.assertEqual(self.drained(), [(False, WAITING_FOR_RECONNECT)])

    def test_an_undone_placement_is_not_told_as_unsaved_after_the_reconnect(self):
        undone = self.undone_placement()
        self.reconnect()
        self.assertEqual(
            [result.outcome_status for result in undone.results],
            [MutationOutcomeStatus.CANCELLED_BEFORE_START],
        )
        self.assertEqual(self.drained(), [(True, "")])
        self.assertEqual(self.a.notices, [])

    def test_an_undone_placement_is_not_told_as_unsaved_after_a_long_drop(self):
        undone = self.undone_placement()
        self.model.tick(WAITING_SQL_CHANGES_MAX_SECONDS + 1)
        self.reconnect()
        self.assertEqual(len(undone.results), 1)
        self.assertEqual(self.drained(), [(True, "")])


class PageDeleteBehindAPlacementTests(_PlacingEditorsBase):
    """2026-12-24, owner answer 162: a page delete made behind an own placement
    whose reply was lost is refused only when the changes since the last poll
    name a takeoff another user added (b), or when they cannot be read (a). A
    page delete never takes along a takeoff another user added meanwhile."""

    def delete(self, *page_uids):
        return self.mine._queue(
            lambda database_id, bid_uid, callback: self.mine.service.queue_pages_delete(
                database_id, bid_uid, list(page_uids), callback
            )
        )

    def pages(self):
        return self.model.database.live("page")

    def assert_refused_once(self, operation, message):
        self.assertEqual(
            [
                (result.outcome_status.value, result.message)
                for result in operation.results
            ],
            [("conflict", message)],
        )
        self.assertNotIn(operation.operation_id, self.model.database.markers)
        self.assertEqual(self.pages(), [self.page, self.other_page])
        self.assert_no_payload_logged()

    def assert_deleted(self, operation, *page_uids):
        self.assertEqual(
            [result.outcome_status.value for result in operation.results],
            ["committed"],
        )
        self.assertEqual(
            self.pages(),
            [uid for uid in (self.page, self.other_page) if uid not in page_uids],
        )

    def lose_the_reply_of(self, *page_uids):
        self.drop()
        self.mine.writer.lost_replies = len(page_uids)
        return [self.place(self.mine, page_uid) for page_uid in page_uids]

    @contextmanager
    def polls(self, change):
        """Passes the answers about the changes since the drop to `change`."""
        poll = type(self.a.store).poll_changes
        settling = coordinator_module.SqlCollaborationCoordinator
        read = settling._lists_changed_since_the_drop
        reading = []

        def lists_changed(coordinator, runtime, lists):
            reading.append(lists)
            try:
                return read(coordinator, runtime, lists)
            finally:
                reading.append(None)

        def polled(store, database_id, after, limit, session_id):
            if not reading or reading[-1] is None:
                return poll(store, database_id, after, limit, session_id)
            return change(
                lambda after=after, limit=limit: poll(
                    store, database_id, after, limit, session_id
                ),
                after,
            )

        with (
            patch.object(settling, "_lists_changed_since_the_drop", lists_changed),
            patch.object(type(self.a.store), "poll_changes", polled),
        ):
            yield

    def place_behind_a_foreign_one(self, foreign_page):
        """The other user's takeoff is stored right before the own one."""
        foreign = self.foreign_placement(foreign_page)
        self.mine.writer.lost_replies = 1
        own = self.place(self.mine, self.page)
        return foreign, own

    def test_it_goes_through_when_nobody_else_added_a_takeoff(self):
        (placement,) = self.lose_the_reply_of(self.page)
        deletion = self.delete(self.page)
        self.theirs.text(self.takeoffs[1], name_font_size=20)
        for _ in range(5):
            self.model.round(skip=(self.a,))
        self.reconnect()
        self.assertIn(placement.operation_id, self.model.database.markers)
        self.assert_deleted(deletion, self.page)
        self.assertEqual(self.takeoffs_on(self.page), [])
        self.settled()

    def test_a_takeoff_of_another_user_beside_the_own_one_refuses_it(self):
        for when in ("in the drop", "before the own one", "after the own one"):
            with self.subTest(when):
                if when == "in the drop":
                    self.lose_the_reply_of(self.page)
                    deletion = self.delete(self.page)
                    foreign = self.foreign_placement(self.page)
                    self.reconnect()
                elif when == "before the own one":
                    foreign, _own = self.place_behind_a_foreign_one(self.page)
                    deletion = self.delete(self.page)
                    self.rounds(count=15)
                else:
                    self.mine.writer.lost_replies = 1
                    self.place(self.mine, self.page)
                    deletion = self.delete(self.page)
                    self.a.step()
                    foreign = self.foreign_placement(self.page)
                    self.rounds(count=15)
                self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
                self.assertIn(foreign, self.takeoffs_on(self.page))
        again = self.delete(self.page)
        self.rounds(count=10)
        self.assert_deleted(again, self.page)
        self.assertEqual(self.takeoffs_on(self.page), [])

    def paste(self, client, *lists):
        return client.submit(
            "paste",
            tuple(entity(name, str(BID)) for name in lists),
            [("update", (name, str(BID)), {}, None) for name in lists],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_PASTE,
        )

    def test_an_item_added_to_either_list_of_an_own_paste_refuses_it(self):
        lists = ("takeoffs_collection", "annotations_collection")
        for added_to in (*lists, None):
            with self.subTest(added_to):
                if added_to:
                    self.paste(self.b, added_to)
                    for _ in range(5):
                        self.model.round(skip=(self.a,))
                self.a.next_fault = "lost_reply"
                own = self.paste(self.a, *lists)
                deletion = self.delete(self.other_page)
                self.rounds(count=15)
                self.assertIn(own.operation_id, self.model.database.markers)
                if added_to:
                    self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
                else:
                    self.assert_deleted(deletion, self.other_page)

    def test_two_lost_replies_are_both_own_placements(self):
        self.mine.writer.lost_replies = 2
        self.place(self.mine, self.page)
        self.place(self.mine, self.page)
        deletion = self.delete(self.page)
        self.rounds(count=25)
        self.assert_deleted(deletion, self.page)

    def test_the_list_of_takeoffs_is_one_for_all_pages_of_the_bid(self):
        self.place_behind_a_foreign_one(self.page)
        deletion = self.delete(self.other_page)
        self.rounds(count=15)
        self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
        self.lose_the_reply_of(self.page)
        deletion = self.delete(self.other_page)
        self.reconnect()
        self.assert_deleted(deletion, self.other_page)

    @staticmethod
    def with_values(result, **values):
        """The same answer with other values in both of its batches."""
        remote = result.remote_batch
        return replace(
            result,
            observed_batch=replace(result.observed_batch, **values),
            remote_batch=replace(remote, batch=replace(remote.batch, **values)),
        )

    def test_an_item_added_to_another_bid_does_not_refuse_it(self):
        def beside_another_bid(poll, _after):
            result = poll()
            (added, *_rest) = (
                change
                for change in result.observed_batch.changes
                if change.resource.resource_type == "takeoffs_collection"
            )
            elsewhere = replace(
                added,
                resource=replace(added.resource, resource_id="9", bid_uid=BID + 1),
            )
            return self.with_values(result, changes=(elsewhere,))

        with self.polls(beside_another_bid):
            self.lose_the_reply_of(self.page)
            deletion = self.delete(self.page)
            self.reconnect()
        self.assert_deleted(deletion, self.page)

    def test_it_is_refused_when_the_changes_since_the_drop_cannot_be_read(self):
        def unreadable(_poll, _after):
            raise ValueError

        def answered(**values):
            return lambda poll, _after: self.with_values(poll(), **values)

        for name, change in (
            ("another feed", answered(feed_epoch="another feed")),
            ("older changes are gone", answered(minimum_valid_version=10_000)),
            ("a restored database", answered(high_water_version=-1)),
            (
                "no progress",
                lambda poll, after: answered(
                    delivered_through_version=after, high_water_version=after + 1
                )(poll, after),
            ),
            ("unreadable", unreadable),
        ):
            with self.subTest(name), self.polls(change):
                self.lose_the_reply_of(self.page)
                deletion = self.delete(self.page)
                self.reconnect()
                self.assert_refused_once(deletion, NOT_CONFIRMED)
        self.assertEqual(self.a.notices, [])

    def test_it_is_refused_when_the_place_in_the_changes_is_not_known(self):
        keep = coordinator_module.SqlCollaborationCoordinator._keep_queued_writes

        def forgets(name):
            def keep_queued(coordinator, runtime):
                values = {name: "" if name == "feed_epoch" else None}
                before = getattr(runtime, name)
                setattr(runtime, name, values[name])
                try:
                    keep(coordinator, runtime)
                finally:
                    setattr(runtime, name, before)

            return keep_queued

        for name in ("feed_epoch", "session"):
            with (
                self.subTest(name),
                patch.object(
                    coordinator_module.SqlCollaborationCoordinator,
                    "_keep_queued_writes",
                    forgets(name),
                ),
            ):
                self.lose_the_reply_of(self.page)
                deletion = self.delete(self.page)
                self.reconnect()
                self.assert_refused_once(deletion, NOT_CONFIRMED)

    def test_every_batch_of_the_changes_is_read(self):
        coordinator = self.a.coordinator
        coordinator._polling_policy = replace(
            coordinator._polling_policy, maximum_batch_size=1
        )
        read_after = []

        def counted(poll, after):
            read_after.append(after)
            return poll()

        for foreign in (True, False):
            read_after.clear()
            with self.subTest(foreign=foreign), self.polls(counted):
                for uid in self.takeoffs_on(self.page)[:2]:
                    self.theirs.text(uid, name_font_size=20 + foreign)
                    for _ in range(3):
                        self.model.round(skip=(self.a,))
                if foreign:
                    self.foreign_placement(self.page)
                self.mine.writer.lost_replies = 1
                self.place(self.mine, self.page)
                deletion = self.delete(self.other_page)
                self.rounds(count=20)
                self.assertGreater(len(read_after), 2)
                self.assertEqual(read_after, sorted(set(read_after)))
                if foreign:
                    self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
                else:
                    self.assert_deleted(deletion, self.other_page)

    def test_a_drop_while_the_changes_are_read_keeps_the_answer(self):
        for foreign in (True, False):
            dropped = []

            def drops_once(poll, _after, dropped=dropped):
                if not dropped:
                    dropped.append(True)
                    raise OSError(10054, "model network drop")
                return poll()

            with self.subTest(foreign=foreign), self.polls(drops_once):
                if foreign:
                    self.place_behind_a_foreign_one(self.page)
                else:
                    self.mine.writer.lost_replies = 1
                    self.place(self.mine, self.page)
                deletion = self.delete(self.page)
                self.rounds(count=25)
                self.assertEqual(dropped, [True])
                if foreign:
                    self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
                else:
                    self.assert_deleted(deletion, self.page)

    def test_only_the_page_delete_is_refused(self):
        first = self.takeoffs[0]
        self.place_behind_a_foreign_one(self.page)
        before = self.mine.move(first, 5.0)
        deletion = self.delete(self.page)
        after = self.mine.negative(first, True)
        placed = self.place(self.mine, self.page)
        listed = self.a.submit(
            "write that names the list",
            (collection("takeoff"),),
            [("update", collection("takeoff").lease_identity, {}, None)],
        )
        cover_sheet = self.mine._queue(
            lambda database_id, bid_uid, callback: (
                self.mine.service.queue_cover_sheet_save(
                    database_id, bid_uid, {"notes": "n"}, callback
                )
            )
        )
        self.rounds(count=20)
        self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
        self.assertEqual(
            [
                [result.outcome_status.value for result in operation.results]
                for operation in (before, after, placed, listed, cover_sheet)
            ],
            [["committed"]] * 5,
        )

    def test_a_placement_with_its_reply_does_not_block(self):
        for waiting in (False, True):
            page = self.other_page if waiting else self.page
            with self.subTest(waiting=waiting):
                if waiting:
                    self.drop()
                self.place(self.mine, page)
                deletion = self.delete(page)
                self.a.store.go_offline(0)
                self.rounds(count=15)
                self.assertEqual(
                    [result.outcome_status.value for result in deletion.results],
                    ["committed"],
                )
                self.assertNotIn(page, self.pages())

    def test_a_placement_that_was_not_stored_does_not_block(self):
        execute = self.mine.writer.execute

        def never_stored(request, operation):
            self.mine.writer.execute = execute
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                commit_attempted=True,
            )

        self.drop()
        self.mine.writer.execute = never_stored
        placement = self.place(self.mine, self.page)
        deletion = self.delete(self.page)
        self.reconnect()
        self.assertNotIn(placement.operation_id, self.model.database.markers)
        self.assert_deleted(deletion, self.page)

    def test_a_reply_lost_in_an_earlier_drop_does_not_block(self):
        self.lose_the_reply_of(self.page)
        self.reconnect()
        self.drop()
        deletion = self.delete(self.page)
        self.reconnect()
        self.assert_deleted(deletion, self.page)

    def test_a_reply_lost_in_an_earlier_drop_does_not_change_the_message(self):
        self.lose_the_reply_of(self.page)
        self.reconnect()
        self.drop()
        deletion = self.delete(self.page)
        self.foreign_placement(self.page)
        self.reconnect()
        self.assert_refused_once(deletion, CHANGED_ELSEWHERE)

    def test_an_edit_whose_reply_was_lost_does_not_block(self):
        uid = self.takeoffs_on(self.page)[0]
        self.drop()
        self.mine.writer.lost_replies = 1
        edit = self.mine.text(uid, name_font_size=20)
        deletion = self.delete(self.page)
        self.reconnect()
        self.assertIn(edit.operation_id, self.model.database.markers)
        self.assert_deleted(deletion, self.page)

    def test_the_refusal_names_no_deleted_item(self):
        told = []
        self.a.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT, lambda **event: told.append(event)
        )
        self.drop()
        self.delete(self.page)
        self.foreign_placement(self.page)
        self.reconnect()
        self.assertEqual(
            [(event["resource_type"], event.get("dependency")) for event in told],
            [("takeoffs_collection", None)],
        )

    def test_the_placement_can_still_be_undone(self):
        before = self.takeoffs_on(self.page)
        foreign, _own = self.place_behind_a_foreign_one(self.page)
        before.append(foreign)
        deletion = self.delete(self.page)
        self.rounds(count=15)
        self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
        (placed,) = set(self.takeoffs_on(self.page)) - set(before)
        undo = self.a.submit(
            "undo placement",
            (entity("takeoff", placed),),
            [("delete", ("takeoff", placed), None)],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
        )
        self.rounds(count=10)
        self.assertEqual(
            [result.outcome_status.value for result in undo.results], ["committed"]
        )
        self.assertEqual(self.takeoffs_on(self.page), before)
        again = self.delete(self.page)
        self.rounds(count=10)
        self.assert_deleted(again, self.page)

    def test_a_takeoff_another_user_added_during_a_drop_is_not_deleted(self):
        self.drop()
        deletion = self.delete(self.page)
        foreign = self.foreign_placement(self.page)
        self.reconnect()
        self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
        self.assertIn(foreign, self.takeoffs_on(self.page))

    def test_a_takeoff_another_user_added_before_the_next_poll_is_not_deleted(self):
        foreign = self.foreign_placement(self.page)
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            deletion = self.delete(self.page)
            self.rounds(count=3)
        self.rounds(count=10)
        self.assert_refused_once(deletion, CHANGED_ELSEWHERE)
        self.assertIn(foreign, self.takeoffs_on(self.page))


class _PlanItemsCursor:
    """Answers the SQL writer's own statement about the takeoffs to delete from
    the rows of the model."""

    def __init__(self, database):
        self.database = database

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, bid_uid, takeoffs, _annotations):
        tables = sqlite3.connect(":memory:")
        tables.execute("CREATE TABLE BidTakeoffs (UID, BidUID, ParentUID)")
        tables.execute("CREATE TABLE RequestedTakeoffs (UID)")
        tables.execute("CREATE TABLE RequestedAnnotations (UID, TableName)")
        tables.executemany(
            "INSERT INTO BidTakeoffs VALUES (?, ?, ?)",
            [
                (int(uid), BID, int(row.get("parent") or 0))
                for (kind, uid), row in self.database.rows.items()
                if kind == "takeoff"
            ],
        )
        tables.executemany(
            "INSERT INTO RequestedTakeoffs VALUES (?)",
            [(uid,) for uid in json.loads(takeoffs)],
        )
        sql = sql.replace(" WITH (UPDLOCK, HOLDLOCK)", "")
        sql = sql.replace("@ExpectedBidUID", str(bid_uid)).replace(
            "@Requested", "Requested"
        )
        checks = re.findall(r"IF (EXISTS \(SELECT.*?\)) SET @Status=(\d)", sql)
        cases = " ".join(f"WHEN {check} THEN {status}" for check, status in checks)
        self.row = tables.execute(f"SELECT CASE {cases} ELSE 0 END").fetchone()
        tables.close()

    def fetchone(self):
        return self.row


class TakeoffDeleteThroughADropTests(_PlacingEditorsBase):
    """2026-12-24, owner answer 170: a takeoff delete that waited through a
    connection drop while another user attached something to that takeoff. Not
    reproducible: the delete transaction itself refuses while a takeoff that is
    not deleted with it hangs on a deleted one, and it looks at no other
    takeoff. These tests pin that."""

    def setUp(self):
        super().setUp()
        self.parent, self.elsewhere, _third = self.takeoffs

    def prepare(self, editor):
        super().prepare(editor)
        connection = MagicMock()
        connection.cursor.return_value = _PlanItemsCursor(self.model.database)
        sql = MagicMock(spec=sql_writer.SqlProjectWriter)
        sql._connection.return_value.__enter__.return_value = connection
        editor.writer.verify_plan_items_exist = functools.partial(
            sql_writer.SqlProjectWriter.verify_plan_items_exist, sql
        )

    def delete(self, *takeoff_uids):
        return self.mine._queue(
            lambda database_id, bid_uid, callback: (
                self.mine.service.queue_plan_items_delete(
                    database_id, bid_uid, list(takeoff_uids), [], callback
                )
            )
        )

    def outcome(self, operation):
        return [
            (result.outcome_status.value, result.message)
            for result in operation.results
        ]

    def test_something_another_user_attached_meanwhile_refuses_the_delete(self):
        self.drop()
        deletion = self.delete(self.parent)
        attached = self.foreign_placement(self.page, self.parent)
        self.reconnect()
        self.assertEqual(self.outcome(deletion), [("conflict", ATTACHED_CHANGED)])
        self.assertEqual(
            self.model.database.live("takeoff"), [*self.takeoffs, attached]
        )
        self.assert_no_payload_logged()
        again = self.delete(self.parent, attached)
        self.rounds(count=10)
        self.assertEqual(self.outcome(again), [("committed", "")])

    def test_the_refusal_for_an_attached_takeoff_names_no_deleted_item(self):
        told = []
        self.a.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT, lambda **event: told.append(event)
        )
        self.drop()
        deletion = self.delete(self.parent)
        self.foreign_placement(self.page, self.parent)
        self.reconnect()
        self.assertEqual(self.outcome(deletion), [("conflict", ATTACHED_CHANGED)])
        self.assertEqual(
            [(event["resource_type"], event.get("dependency")) for event in told],
            [("takeoffs_collection", None)],
        )

    def test_the_same_holds_when_the_delete_is_sent_after_a_restart(self):
        for attached in (False, True):
            uid = self.parent if attached else self.elsewhere
            with self.subTest(attached=attached):
                self.drop()
                self.delete(uid)
                if attached:
                    self.foreign_placement(self.page, uid)
                self.model.crash(self.a, self.folder)
                self.open_again()
                self.rounds(count=10)
                self.assertEqual(uid in self.model.database.live("takeoff"), attached)
                self.assertEqual(len(self.a.notices), int(attached))

    def test_work_elsewhere_in_the_bid_does_not_refuse_it(self):
        self.drop()
        deletion = self.delete(self.parent)
        added = [
            self.foreign_placement(self.page),
            self.foreign_placement(self.other_page),
            self.foreign_placement(self.other_page, self.elsewhere),
        ]
        self.reconnect()
        self.assertEqual(self.outcome(deletion), [("committed", "")])
        self.assertEqual(
            self.model.database.live("takeoff"), [*self.takeoffs[1:], *added]
        )

    def test_an_own_addition_that_is_deleted_with_it_does_not_refuse_it(self):
        self.place(self.mine, self.page, self.parent)
        self.rounds(count=5)
        (attached,) = set(self.model.database.live("takeoff")) - set(self.takeoffs)
        self.drop()
        own = self.place(self.mine, self.other_page, self.elsewhere)
        deletion = self.delete(self.parent, attached)
        self.reconnect()
        self.assertEqual(self.outcome(deletion), [("committed", "")])
        self.assertEqual([r.outcome_status.value for r in own.results], ["committed"])

    def linked_annotation(self, takeoff_uid):
        """A dimension from that takeoff, shown to both users."""
        note = self.model.database.seed(
            "annotation", {"page": self.page, "text": "", "from": takeoff_uid}
        )
        for client in (self.a, self.b):
            client.tokens.load_bid(client.database_id, str(BID))
        return note

    def change_annotation(self, client, note, kind="update"):
        fields = {"text": "theirs"} if kind == "update" else None
        change = client.submit(
            f"{kind} {note}",
            (entity("annotation", note),),
            [(kind, ("annotation", note), fields, None)],
            mutation_type=CollaborationMutationType.ANNOTATION_UPDATE,
        )
        for _ in range(5):
            self.model.round(skip=() if client is self.a else (self.a,))
        return change

    def delete_through_a_drop(self, uid, meanwhile, restart):
        self.drop()
        deletion = self.delete(uid)
        self.rounds(count=2, skip=(self.b,))
        meanwhile()
        if restart:
            self.model.crash(self.a, self.folder)
            self.open_again()
            self.rounds(count=10)
        else:
            self.reconnect()
        return deletion

    def test_an_edit_of_a_linked_annotation_by_another_user_refuses_it(self):
        for restart, uid in enumerate((self.parent, self.elsewhere)):
            with self.subTest(restart=bool(restart)):
                note = self.linked_annotation(uid)
                deletion = self.delete_through_a_drop(
                    uid, lambda note=note: self.change_annotation(self.b, note), restart
                )
                self.assertIn(uid, self.model.database.live("takeoff"))
                self.assertNotIn(deletion.operation_id, self.model.database.markers)
                if restart:
                    self.assertEqual(self.a.notices, [CHANGED.format(kinds=DELETE)])
                else:
                    self.assertEqual(
                        self.outcome(deletion), [("conflict", CHANGED_ELSEWHERE)]
                    )
        again = self.delete(self.parent)
        self.rounds(count=10)
        self.assertEqual(self.outcome(again), [("committed", "")])

    def test_annotations_without_a_foreign_edit_do_not_refuse_it(self):
        for restart, uid in enumerate((self.parent, self.elsewhere)):
            with self.subTest(restart=bool(restart)):
                self.linked_annotation(uid)
                other = self.linked_annotation(self.takeoffs[2])
                deletion = self.delete_through_a_drop(
                    uid,
                    lambda other=other: self.change_annotation(self.b, other),
                    restart,
                )
                self.assertNotIn(uid, self.model.database.live("takeoff"))
                self.assertIn(deletion.operation_id, self.model.database.markers)
                self.assertEqual(self.a.notices, [])

    def test_a_linked_annotation_another_user_deleted_does_not_refuse_it(self):
        for restart, uid in enumerate((self.parent, self.elsewhere)):
            with self.subTest(restart=bool(restart)):
                note = self.linked_annotation(uid)
                deletion = self.delete_through_a_drop(
                    uid,
                    lambda note=note: self.change_annotation(self.b, note, "delete"),
                    restart,
                )
                self.assertNotIn(("annotation", note), self.model.database.rows)
                self.assertIn(deletion.operation_id, self.model.database.markers)
                self.assertEqual(self.a.notices, [])

    def test_an_own_edit_of_a_linked_annotation_does_not_refuse_it(self):
        note = self.linked_annotation(self.parent)
        self.drop()
        self.change_annotation(self.a, note)
        deletion = self.delete(self.parent)
        self.reconnect()
        self.assertEqual(self.outcome(deletion), [("committed", "")])

    def delete_waiting_while(self, uid, foreign_change):
        """The delete waits in the queue until the other change was polled."""
        process = coordinator_module.SqlCollaborationCoordinator
        send = process._process_mutation_requests

        def hold_back(coordinator, runtime):
            if coordinator is not self.a.coordinator:
                send(coordinator, runtime)

        with patch.object(process, "_process_mutation_requests", hold_back):
            deletion = self.delete(uid)
            foreign_change()
            self.rounds(count=3)
            self.assertEqual(deletion.results, [])
        self.rounds(count=10)
        return self.outcome(deletion)

    def test_a_foreign_edit_polled_while_the_delete_waits_refuses_it(self):
        note = self.linked_annotation(self.parent)
        self.assertEqual(
            self.delete_waiting_while(
                self.parent, lambda: self.change_annotation(self.b, note)
            ),
            [("conflict", CHANGED_ELSEWHERE)],
        )

    def test_a_foreign_deletion_polled_while_the_delete_waits_does_not_refuse_it(self):
        note = self.linked_annotation(self.parent)
        self.assertEqual(
            self.delete_waiting_while(
                self.parent, lambda: self.change_annotation(self.b, note, "delete")
            ),
            [("committed", "")],
        )

    def test_a_takeoff_whose_deletion_was_polled_is_still_refused(self):
        def delete_the_takeoff():
            self.b.submit(
                "delete",
                (entity("takeoff", self.parent),),
                [("delete", ("takeoff", self.parent), None)],
            )
            for _ in range(5):
                self.model.round(skip=(self.a,))

        self.assertEqual(
            self.delete_waiting_while(self.parent, delete_the_takeoff),
            [("conflict", CHANGED_ELSEWHERE)],
        )

    def test_the_refusal_names_the_annotation_as_changed(self):
        note = self.linked_annotation(self.parent)
        told = []
        self.a.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT, lambda **event: told.append(event)
        )
        self.delete_through_a_drop(
            self.parent, lambda: self.change_annotation(self.b, note), restart=False
        )
        self.assertEqual(
            [
                (event["resource_type"], event["resource_id"], event.get("dependency"))
                for event in told
            ],
            [("annotation", note, None)],
        )

    def test_an_own_addition_still_waiting_keeps_the_takeoff_it_hangs_on(self):
        self.drop()
        self.place(self.mine, self.page, self.parent)
        deletion = self.delete(self.parent)
        self.reconnect()
        self.assertEqual(self.outcome(deletion), [("conflict", ATTACHED_CHANGED)])
        self.assertEqual(len(self.model.database.live("takeoff")), 4)


class OwnEarlierSaveTests(_TwoEditorsBase):
    """2026-12-24, owner answer 58: a change made while an earlier one of the
    same person was still being saved was refused as a change of another
    session. It is sent now; a change of another user in between still
    refuses it."""

    def restart(self):
        self.model.crash(self.a, self.folder)
        self.open_again()

    def row(self, uid, *names):
        row = self.model.database.rows[("takeoff", uid)]
        return tuple(row.get(name) for name in names)

    def outcomes(self, *operations):
        return [
            [result.outcome_status.value for result in operation.results]
            for operation in operations
        ]

    def assert_saved(self, *operations):
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.outcomes(*operations), [["committed"]] * len(operations))
        self.assertEqual(self.a.notices, [])

    def test_quick_edits_of_one_takeoff_are_all_saved(self):
        first, second, third = self.takeoffs
        self.assert_saved(
            self.mine.text(first, name_font_bold=True),
            self.mine.text(first, name_font_bold=True, name_font_italic=True),
            self.mine.negative(first, True),
            self.mine.move(second, 5.0),
            self.mine.negative(second, True),
            self.mine.negative(third, True),
            self.mine.move(third, 7.0),
            self.mine.text(third, name_font_bold=True),
        )
        self.assertEqual(
            self.row(first, "name_font_bold", "name_font_italic", "negative"),
            (True, True, True),
        )
        self.assertEqual(
            self.row(second, "position", "negative"), ([5.0, 0.0, 6.0, 0.0], True)
        )
        self.assertEqual(
            self.row(third, "position", "negative", "name_font_bold"),
            ([7.0, 0.0, 8.0, 0.0], True, True),
        )

    def test_a_change_of_another_user_between_two_edits_refuses_the_second(self):
        first, _second, _third = self.takeoffs
        for before_the_first in (False, True):
            with self.subTest(before_the_first=before_the_first):
                size = 20 + before_the_first
                if before_the_first:
                    other = self.theirs.text(first, dimension_font_size=size)
                    self.rounds(lambda other=other: bool(other.results), skip=(self.a,))
                    mine = [self.mine.text(first, name_font_size=size)]
                else:
                    mine = [self.mine.text(first, name_font_size=size)]
                    commits = self.model.database.version
                    second = self.mine.negative(first, True)
                    self.a.step()
                    self.assertEqual(self.model.database.version, commits + 1)
                    self.foreign_commit(first, dimension_font_size=size)
                    mine.append(second)
                self.rounds(count=10)
                self.settled()
                expected = (
                    [["conflict"]]
                    if before_the_first
                    else [
                        ["committed"],
                        ["conflict"],
                    ]
                )
                self.assertEqual(self.outcomes(*mine), expected)
                self.assertEqual(self.row(first, "dimension_font_size"), (size,))
                self.assertEqual(self.row(first, "negative"), (None,))

    def foreign_commit(self, uid, **values):
        """B sees A's saves and saves over them while A's worker rests."""
        self.rounds(count=2, skip=(self.a,))
        other = self.theirs.text(uid, **values)
        self.rounds(lambda: bool(other.results), skip=(self.a,))
        self.assertEqual(self.outcomes(other), [["committed"]])

    def test_a_newer_edit_saved_by_a_cancelled_close_outlasts_an_older_one(self):
        uid, second, _third = self.takeoffs
        self.drop()
        self.mine.move(uid, 5.0)
        self.mine.move(second, 3.0)
        self.rounds(count=3, skip=(self.b,))
        self.model.crash(self.a, self.folder)
        query = type(self.a.store).query_operation
        failures = iter(range(4))

        def fail_at_first(store, *args):
            if next(failures, None) is not None:
                raise OSError(10054, "model network drop")
            return query(store, *args)

        with patch.object(type(self.a.store), "query_operation", fail_at_first):
            self.open_again()
            newer = self.mine.move(uid, 7.0)
            self.a.coordinator.drain_all_mutations_async(lambda *_result: None)
            self.rounds(lambda: bool(newer.results))
            self.a.coordinator.abandon_close_drain()
            self.rounds(count=20)
        self.assertEqual(self.outcomes(newer), [["committed"]])
        self.assertEqual(self.row(uid, "position"), ([7.0, 0.0, 8.0, 0.0],))
        self.assertEqual(self.row(second, "position"), ([3.0, 0.0, 4.0, 0.0],))
        self.assertEqual(self.a.notices, [CHANGED_AGAIN.format(kinds=MOVE)])
        self.assertEqual(self.journaled(), ())
        self.settled()

    def test_an_edit_made_while_a_reconnect_loads_never_hides_a_foreign_change(self):
        for moved in (False, True):
            with self.subTest(moved=moved):
                self.edit_during_the_load(self.takeoffs[moved], False, moved)

    def test_an_edit_during_the_load_after_an_earlier_one_hides_no_foreign_change(
        self,
    ):
        for moved in (False, True):
            with self.subTest(moved=moved):
                self.edit_during_the_load(self.takeoffs[moved], True, moved)

    def edit_during_the_load(self, uid, earlier, moved):
        self.drop()
        mine = [self.mine.negative(uid, True)] if earlier else []
        theirs = {"position": [9.0, 9, 9, 9]} if moved else {"name_font_size": 30}
        self.foreign_commit(uid, **theirs)
        reader = self.a.coordinator._remote_reader
        load = reader.initial_reconciliation

        def edit_then_load(*args):
            reader.initial_reconciliation = load
            mine.append(
                self.mine.move(uid, 5.0)
                if moved
                else self.mine.text(uid, name_font_size=12)
            )
            return load(*args)

        reader.initial_reconciliation = edit_then_load
        self.a.store.go_offline(0)
        self.rounds(count=20)
        self.assertEqual(self.outcomes(*mine), [["conflict"]] * len(mine))
        self.assertEqual(self.row(uid, *theirs), tuple(theirs.values()))

    def test_an_edit_between_the_two_version_reads_never_hides_a_foreign_change(self):
        for moved in (False, True):
            with self.subTest(moved=moved):
                self.edit_between_the_version_reads(self.takeoffs[moved], moved, 0)

    def test_an_edit_after_loads_that_failed_halfway_never_hides_a_foreign_change(
        self,
    ):
        for index, (moved, failures) in enumerate(((False, 1), (True, 1), (True, 2))):
            with self.subTest(moved=moved, failures=failures):
                self.edit_between_the_version_reads(
                    self.takeoffs[index], moved, failures
                )

    def test_an_edit_after_a_load_that_was_not_shown_never_hides_a_foreign_change(
        self,
    ):
        first, _second, _third = self.takeoffs
        self.drop()
        self.foreign_commit(first, name_font_size=30)
        reader = self.a.coordinator._remote_reader
        load = reader.initial_reconciliation
        failed = []
        mine = []

        def fail_then_edit(*args):
            if not failed:
                failed.append(args)
                raise OSError(10054, "model network drop")
            if not mine:
                mine.append(self.mine.text(first, name_font_size=12))
            return load(*args)

        with patch.object(reader, "initial_reconciliation", fail_then_edit):
            self.a.store.go_offline(0)
            self.rounds(count=20)
        self.settled()
        self.assertEqual(self.outcomes(*mine), [["conflict"]])
        self.assertEqual(self.row(first, "name_font_size"), (30,))

    def edit_between_the_version_reads(self, uid, moved, failures):
        """The versions of the database are read, those of the bid are not
        yet: the edit is made then, or after that load failed."""
        self.drop()
        theirs = {"position": [9.0, 9, 9, 9]} if moved else {"name_font_size": 30}
        self.foreign_commit(uid, **theirs)
        reader = self.a.tokens._reader
        read = reader.read_bid_versions
        mine = []
        failed = []

        def edit():
            mine.append(
                self.mine.move(uid, 5.0)
                if moved
                else self.mine.text(uid, name_font_size=12)
            )

        def read_bid_versions(*args):
            if len(failed) < failures:
                failed.append(args)
                self.a.store.go_offline(_DROP_SECONDS)
                raise OSError(10054, "model network drop")
            if not mine:
                edit()
            return read(*args)

        with patch.object(reader, "read_bid_versions", read_bid_versions):
            for attempt in range(1, failures + 1):
                self.a.store.go_offline(0)
                self.assertTrue(
                    self.rounds(lambda attempt=attempt: len(failed) == attempt)
                )
            if failures:
                self.rounds(count=3, skip=(self.b,))
                edit()
                self.rounds(count=2, skip=(self.b,))
            self.a.store.go_offline(0)
            self.rounds(count=20)
        self.settled()
        self.assertEqual(self.outcomes(*mine), [["conflict"]])
        self.assertEqual(self.row(uid, *theirs), tuple(theirs.values()))

    def test_an_older_change_never_goes_over_one_saved_while_it_was_being_sent(self):
        uid = self.takeoffs[0]
        self.drop()
        older = self.mine.move(uid, 5.0)
        self.rounds(count=3, skip=(self.b,))
        self.model.crash(self.a, self.folder)
        query = type(self.a.store).query_operation
        fails = [True]

        def fail_at_first(store, *args):
            if fails:
                raise OSError(10054, "model network drop")
            return query(store, *args)

        with patch.object(type(self.a.store), "query_operation", fail_at_first):
            self.open_again()
            newer = self.mine.move(uid, 7.0)
            self.a.coordinator.drain_all_mutations_async(lambda *_result: None)
            fails.clear()
            self.a.step()
            self.a.coordinator.abandon_close_drain()
            self.rounds(count=20)
        self.settled()
        self.assertEqual(self.outcomes(newer), [["committed"]])
        self.assertEqual(self.row(uid, "position"), ([7.0, 0.0, 8.0, 0.0],))
        self.assertNotIn(older.operation_id, self.model.database.markers)
        self.assertEqual(self.a.notices, [CHANGED_AGAIN.format(kinds=MOVE)])
        self.assertEqual(self.journaled(), ())

    def test_own_saves_around_a_foreign_one_do_not_hide_it(self):
        first, _second, _third = self.takeoffs
        original = self.mine.negative(first, True)
        request = self.a.runtime().mutation_requests.get_nowait()
        self.foreign_commit(first, dimension_font_size=21)
        self.rounds(count=3)
        moved = self.mine.move(first, 5.0)
        self.rounds(count=3)
        self.assertEqual(self.outcomes(moved), [["committed"]])
        self.a.runtime().mutation_requests.put_nowait(request)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.outcomes(original), [["conflict"]])
        self.assertEqual(self.row(first, "negative"), (None,))

    def test_changes_kept_over_a_restart_are_all_saved(self):
        first, _second, _third = self.takeoffs
        self.drop()
        self.mine.text(first, name_font_size=20)
        self.mine.negative(first, True)
        self.mine.text(first, name_font_size=22)
        self.rounds(count=2, skip=(self.b,))
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.row(first, "name_font_size", "negative"), (22, True))
        self.assertEqual(self.a.notices, [])

    def test_a_blocked_journal_delays_a_dropped_group_only_once(self):
        first, second, third = self.takeoffs
        edits = [
            self.mine.move(uid, float(x))
            for uid, x in ((first, 1), (second, 2), (third, 3), (first, 4))
        ]
        waits = []
        clock = types.SimpleNamespace(sleep=waits.append, monotonic=time.monotonic)
        with (
            patch.object(Path, "replace", side_effect=PermissionError(13, "in use")),
            patch.object(json_repository_base, "time", clock),
            patch.object(
                json_repository_base,
                "_SQL_JOURNAL_WAITS",
                json_repository_base._SharedWaits(),
            ),
            patch.object(
                coordinator_module.SqlCollaborationCoordinator,
                "_process_mutation_requests",
                lambda *_args: None,
            ),
            self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs,
        ):
            self.drop()
            self.assertAlmostEqual(sum(waits), 0.24)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self.outcomes(*edits), [[]] * 4)
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])
        self.a.notices.clear()
        self.a.store.go_offline(0)
        self.assert_saved(*edits)

    def older_change_behind_a_held_file(self, uid):
        """A move waits in a file that another program holds after a restart."""
        waits = patch.object(
            json_repository_base,
            "_SQL_JOURNAL_WAITS",
            json_repository_base._SharedWaits(),
        )
        waits.start()
        self.addCleanup(waits.stop)
        self.drop()
        older = self.mine.move(uid, 5.0)
        self.rounds(count=3, skip=(self.b,))
        self.model.crash(self.a, self.folder)
        program = OtherProgram(self.journal_path())
        self.addCleanup(program.let_go)
        self.open_again()
        self.rounds(count=3)
        self.assertEqual(self.a.notices, [JournalInUseTests.NOT_LOADED])
        return older, program

    def test_a_refused_newer_edit_is_not_named_as_the_reason(self):
        """2026-12-25, owner answer 182: another user changed the item, the
        newer edit is refused for it, and the older one was dropped "because
        you changed the same items again later"."""
        uid, other, _third = self.takeoffs
        _older, program = self.older_change_behind_a_held_file(uid)
        self.foreign_commit(uid, name_font_size=30)
        newer = self.mine.move(uid, 9.0)
        self.rounds(count=5)
        self.assertEqual(self.outcomes(newer), [["conflict"]])
        program.let_go()
        self.mine.move(other, 1.0)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.row(uid, "position", "name_font_size"), (None, 30))
        self.assertEqual(self.a.notices[1:], [CHANGED.format(kinds=MOVE)])

    def test_a_cancelled_newer_edit_does_not_drop_the_older_one(self):
        uid, other, _third = self.takeoffs
        older, program = self.older_change_behind_a_held_file(uid)
        newer = self.mine.move(uid, 9.0)
        self.assertTrue(
            self.a.coordinator.cancel_queued_mutation(
                self.a.database_id, newer.operation_id
            )
        )
        self.rounds(count=5)
        self.assertEqual(self.outcomes(newer), [["cancelled_before_start"]])
        program.let_go()
        self.mine.move(other, 1.0)
        self.rounds(count=10)
        self.settled()
        self.assertIn(older.operation_id, self.model.database.markers)
        self.assertEqual(self.row(uid, "position"), ([5.0, 0.0, 6.0, 0.0],))
        self.assertEqual(self.a.notices[1:], [])

    def test_a_newer_edit_that_was_saved_stays_the_reason(self):
        uid, other, _third = self.takeoffs
        for lost_replies in (0, 1):
            with self.subTest(lost_replies=lost_replies):
                _older, program = self.older_change_behind_a_held_file(uid)
                self.mine.writer.lost_replies = lost_replies
                self.mine.move(uid, 9.0)
                self.rounds(count=10)
                self.foreign_commit(uid, name_font_size=30)
                refused = self.mine.move(uid, 10.0)
                self.rounds(count=5)
                self.assertEqual(self.outcomes(refused), [["conflict"]])
                program.let_go()
                self.mine.move(other, 1.0)
                self.rounds(count=10)
                self.settled()
                self.assertEqual(self.row(uid, "position"), ([9.0, 0.0, 10.0, 0.0],))
                self.assertEqual(self.a.notices[1:], [CHANGED_AGAIN.format(kinds=MOVE)])

    def test_an_unrelated_edit_does_not_refuse_one_made_on_the_newer_version(self):
        """An earlier drop left the item marked as changed elsewhere; an edit
        made on the newer version is not older than that change."""
        changed, unrelated, _third = self.takeoffs
        self.drop()
        outdated = self.mine.move(changed, 3.0)
        self.foreign_commit(changed, name_font_size=30)
        self.a.tokens.load_bid(self.a.database_id, str(BID))
        newer = self.mine.move(changed, 9.0)
        later = self.mine.move(unrelated, 4.0)
        self.a.store.go_offline(0)
        self.rounds(count=12)
        self.assertEqual(
            self.outcomes(outdated, newer, later),
            [["conflict"], ["committed"], ["committed"]],
        )
        self.assertEqual(self.row(changed, "position"), ([9.0, 0.0, 10.0, 0.0],))

    def test_a_second_crash_does_not_turn_an_own_save_into_a_foreign_one(self):
        first, _second, _third = self.takeoffs
        self.drop()
        kept = [
            self.mine.text(first, name_font_size=20),
            self.mine.negative(first, True),
            self.mine.move(first, 5.0),
        ]
        self.rounds(count=2, skip=(self.b,))
        self.restart()
        markers = self.model.database.markers
        self.assertTrue(self.rounds(lambda: kept[0].operation_id in markers))
        self.a.step()
        self.assertNotIn(kept[2].operation_id, markers)
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.a.notices, [])
        self.assertEqual(
            self.row(first, "name_font_size", "negative", "position"),
            (20, True, [5.0, 0.0, 6.0, 0.0]),
        )

    def test_a_crash_after_a_recovered_save_keeps_it_an_own_save(self):
        first, _second, _third = self.takeoffs
        markers = self.model.database.markers
        self.drop()
        self.mine.writer.lost_replies = 1
        saved = self.mine.text(first, name_font_size=20)
        waiting = self.mine.negative(first, True)
        self.rounds(count=2, skip=(self.b,))
        self.a.store.go_offline(0)
        self.assertTrue(
            self.rounds(lambda: saved.operation_id in markers, skip=(self.b,))
        )
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_older_changes_go_first",
            lambda *_args: True,
        ):
            self.rounds(count=10)
        self.assertEqual(self.outcomes(waiting), [[]])
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.a.notices, [])
        self.assertEqual(self.row(first, "name_font_size", "negative"), (20, True))

    def test_own_saves_found_after_a_restart_do_not_hide_a_foreign_one(self):
        first, _second, _third = self.takeoffs
        markers = self.model.database.markers
        self.drop()
        before = self.mine.text(first, name_font_size=20)
        waiting = self.mine.negative(first, True)
        self.rounds(count=2, skip=(self.b,))
        journal = json.loads(self.journal_path().read_text(encoding="utf-8"))
        self.a.store.go_offline(0)
        self.assertTrue(
            self.rounds(lambda: before.operation_id in markers, skip=(self.b,))
        )
        self.foreign_commit(first, dimension_font_size=21)
        self.rounds(count=10)
        seen = self.a.tokens.tokens_for_resources(
            self.a.database_id, (entity("takeoff", first),)
        )
        after = self.mine.move(first, 5.0)
        self.rounds(count=10)
        self.assertEqual(
            self.outcomes(before, waiting, after),
            [["committed"], ["conflict"], ["committed"]],
        )
        self.model.crash(self.a, self.folder)
        last = copy.deepcopy(journal["changes"][0])
        last["operation_id"] = after.operation_id
        for base in last["base_versions"]:
            base[-1] = seen[0][1].value.hex()
        journal["changes"].append(last)
        self.journal_path().write_text(json.dumps(journal), encoding="utf-8")
        self.open_again()
        self.rounds(count=10)
        self.settled()
        self.assertNotIn(waiting.operation_id, markers)
        self.assertEqual(self.row(first, "negative"), (None,))
        self.assertEqual(len(self.a.notices), 1)

    def test_only_an_edit_older_than_the_reload_is_refused_for_a_change_it_showed(
        self,
    ):
        first, _second, _third = self.takeoffs
        self.drop()
        older = self.mine.negative(first, True)
        self.foreign_commit(first, name_font_size=30)
        self.a.store.go_offline(0)
        with (
            patch.object(
                coordinator_module.SqlCollaborationCoordinator,
                "_settle_kept_writes",
                lambda *_args: None,
            ),
            patch.object(
                coordinator_module.SqlCollaborationCoordinator,
                "_older_changes_go_first",
                lambda *_args: True,
            ),
        ):
            self.rounds(count=6)
            newer = self.mine.move(first, 5.0)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.outcomes(older, newer), [["conflict"], ["committed"]])
        self.assertEqual(
            self.row(first, "name_font_size", "negative", "position"),
            (30, None, [5.0, 0.0, 6.0, 0.0]),
        )

    def test_only_an_edit_older_than_a_shown_change_is_refused_for_it(self):
        first, second, _third = self.takeoffs
        self.foreign_commit(first, name_font_size=30)
        self.poll_without_showing()
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            older = self.mine.negative(first, True)
            self.a.pump()
            newer = self.mine.move(first, 5.0)
            other = self.mine.move(second, 7.0)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(
            self.outcomes(older, newer, other),
            [["conflict"], ["committed"], ["committed"]],
        )
        self.assertEqual(
            self.row(first, "name_font_size", "negative", "position"),
            (30, None, [5.0, 0.0, 6.0, 0.0]),
        )
        self.assertEqual(self.row(second, "position"), ([7.0, 0.0, 8.0, 0.0],))

    def test_quick_edits_are_saved_when_the_connection_drops_after_the_first(self):
        first, _second, _third = self.takeoffs
        edits = [
            self.mine.text(first, name_font_size=20),
            self.mine.negative(first, True),
            self.mine.move(first, 5.0),
        ]
        commits = self.model.database.version
        self.a.step()
        self.assertEqual(self.model.database.version, commits + 1)
        self.a.pump()
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            self.drop()
        self.assertEqual(self.outcomes(*edits), [["committed"], [], []])
        self.a.store.go_offline(0)
        self.assert_saved(*edits)
        self.assertEqual(
            self.row(first, "name_font_size", "negative", "position"),
            (20, True, [5.0, 0.0, 6.0, 0.0]),
        )

    def test_a_reload_forgets_the_own_saves_of_its_database_alone(self):
        first, _second, _third = self.takeoffs
        item = entity("takeoff", first)
        steps = [ConcurrencyToken(bytes(7) + bytes([value])) for value in (91, 92)]
        base = ExpectedResourceVersion(item, steps[0])
        ids = (self.a.database_id, "another-database")
        tokens = self.a.tokens

        def followed():
            return [
                tokens.after_own_saves(database_id, (base,))[0].expected
                for database_id in ids
            ]

        for database_id in ids:
            tokens.record_own_save(database_id, (base,), {item: steps[1]})
        self.assertEqual(followed(), [steps[1], steps[1]])
        self.a.coordinator.enter_conflict(self.a.database_id, "reload")
        self.a.coordinator.request_reload(self.a.database_id)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(followed(), steps)

    def test_a_save_that_cannot_be_read_back_does_not_hold_up_the_others(self):
        first, second, _third = self.takeoffs
        markers = self.model.database.markers
        self.drop()
        saved = self.mine.text(first, name_font_size=20)
        waiting = self.mine.move(second, 5.0)
        self.rounds(count=2, skip=(self.b,))
        journal = self.journal_path().read_bytes()
        self.a.store.go_offline(0)
        self.assertTrue(
            self.rounds(lambda: saved.operation_id in markers, skip=(self.b,))
        )
        self.assertNotIn(waiting.operation_id, markers)
        self.model.crash(self.a, self.folder)
        self.journal_path().write_bytes(journal)
        hydrate = type(self.a.store).hydrate_operation

        def unreadable(store, database_id, operation_id):
            if operation_id == saved.operation_id:
                return json.loads("unreadable result")
            return hydrate(store, database_id, operation_id)

        with patch.object(type(self.a.store), "hydrate_operation", unreadable):
            self.open_again()
            self.rounds(count=10)
            self.settled()
        self.assertIn(waiting.operation_id, markers)
        self.assertEqual(self.row(second, "position"), ([5.0, 0.0, 6.0, 0.0],))
        self.assertEqual(self.a.notices, [])
        self.assertEqual(self.journaled(), ())

    def test_an_edit_made_before_a_polled_change_is_shown_is_not_saved_after_a_crash(
        self,
    ):
        first, _second, _third = self.takeoffs
        self.foreign_commit(first, name_font_size=30)
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            self.poll_without_showing()
            stale = self.mine.move(first, 5.0)
            self.a.pump()
            self.assertEqual(self.a.local_version("takeoff", first), 1)
            self.drop()
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertNotIn(stale.operation_id, self.model.database.markers)
        self.assertEqual(self.row(first, "position", "name_font_size"), (None, 30))
        self.assertEqual(self.a.notices, [CHANGED.format(kinds=MOVE)])

    def test_an_annotation_edit_never_hides_a_polled_change_that_is_not_shown_yet(
        self,
    ):
        (note,) = self.model.database.live("annotation")
        shown_later = self.annotation_edit(self.b, note, "theirs")
        self.rounds(lambda: bool(shown_later.results), skip=(self.a,))
        self.poll_without_showing()
        mine = self.annotation_edit(self.a, note, "mine")
        self.a.pump()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.outcomes(mine), [["conflict"]])
        self.assertEqual(
            self.model.database.rows[("annotation", note)]["text"], "theirs"
        )
        later = self.annotation_edit(self.a, note, "mine later")
        self.rounds(count=10)
        self.assertEqual(self.outcomes(later), [["committed"]])

    def poll_without_showing(self):
        with patch.object(self.a, "pump", return_value=0):
            self.a.step()
        self.assertTrue(self.a.runtime().pending_delivery)

    @staticmethod
    def annotation_edit(client, uid, text):
        return client.submit(
            f"note {uid}",
            (entity("annotation", uid),),
            [("update", ("annotation", uid), {"text": text}, None)],
            mutation_type=CollaborationMutationType.ANNOTATION_UPDATE,
            cache_checked=True,
        )

    def test_a_change_refused_in_memory_is_not_saved_after_a_crash(self):
        first, second, _third = self.takeoffs
        stale = self.mine.move(first, 5.0)
        self.foreign_commit(first, name_font_size=30)
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            self.rounds(count=2)
            self.drop()
        fresh = self.mine.move(second, 7.0)
        self.rounds(count=2, skip=(self.b,))
        self.restart()
        self.rounds(count=10)
        self.settled()
        markers = self.model.database.markers
        self.assertNotIn(stale.operation_id, markers)
        self.assertIn(fresh.operation_id, markers)
        self.assertEqual(self.row(first, "position", "name_font_size"), (None, 30))
        self.assertEqual(len(self.a.notices), 1)

    def test_a_change_made_behind_kept_ones_is_saved_after_them(self):
        first, _second, _third = self.takeoffs
        self.drop()
        self.mine.text(first, name_font_size=20)
        self.rounds(count=2, skip=(self.b,))
        self.model.crash(self.a, self.folder)
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_replay_waiting_changes",
            lambda *_args: None,
        ):
            self.open_again()
        newer = self.mine.text(first, name_font_size=22)
        self.assert_saved(newer)
        self.assertEqual(self.row(first, "name_font_size"), (22,))

    def test_a_save_whose_reply_was_lost_is_still_an_own_save(self):
        first, second, _third = self.takeoffs
        markers = self.model.database.markers
        for uid, crash in ((first, False), (second, True)):
            with self.subTest(crash=crash):
                self.drop()
                self.mine.writer.lost_replies = 1
                kept = [
                    self.mine.text(uid, name_font_size=20),
                    self.mine.negative(uid, True),
                ]
                self.rounds(count=2, skip=(self.b,))
                journal = self.journal_path().read_bytes()
                self.a.store.go_offline(0)
                self.assertTrue(
                    self.rounds(
                        lambda kept=kept: kept[0].operation_id in markers,
                        skip=(self.b,),
                    )
                )
                self.assertNotIn(kept[1].operation_id, markers)
                if crash:
                    self.model.crash(self.a, self.folder)
                    self.journal_path().write_bytes(journal)
                    self.open_again()
                self.rounds(count=10)
                self.settled()
                self.assertIn(kept[1].operation_id, markers)
                self.assertEqual(
                    self.row(uid, "name_font_size", "negative"), (20, True)
                )
                self.assertEqual(self.a.notices, [])

    def test_a_refusal_says_whether_another_user_really_changed_the_item(self):
        first, second, _third = self.takeoffs
        markers = self.model.database.markers
        self.drop()
        self.mine.writer.lost_replies = 1
        lost = self.mine.text(first, name_font_size=20)
        behind = self.mine.negative(first, True)
        waiting = self.mine.move(second, 5.0)
        self.rounds(count=2, skip=(self.b,))
        self.foreign_commit(second, name_font_size=30)
        hydrate = type(self.a.store).hydrate_operation

        def unreadable(store, database_id, operation_id):
            if operation_id == lost.operation_id:
                return json.loads("unreadable result")
            return hydrate(store, database_id, operation_id)

        with patch.object(type(self.a.store), "hydrate_operation", unreadable):
            self.a.store.go_offline(0)
            self.rounds(count=10)
        self.settled()
        self.assertIn(lost.operation_id, markers)
        self.assertEqual(
            [
                (result.outcome_status.value, result.message)
                for operation in (behind, waiting)
                for result in operation.results
            ],
            [("conflict", NOT_CONFIRMED), ("conflict", CHANGED_ELSEWHERE)],
        )
        self.drop()
        later = self.mine.move(first, 5.0)
        self.rounds(count=2, skip=(self.b,))
        self.foreign_commit(first, name_font_size=31)
        self.a.store.go_offline(0)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(
            [result.message for result in later.results], [CHANGED_ELSEWHERE]
        )

    def test_a_change_of_another_user_after_a_lost_reply_is_named_as_such(self):
        uid = self.takeoffs[0]
        self.drop()
        self.mine.writer.lost_replies = 1
        lost = self.mine.text(uid, name_font_size=20)
        behind = self.mine.negative(uid, True)
        self.a.store.go_offline(0)
        self.assertTrue(
            self.rounds(
                lambda: lost.operation_id in self.model.database.markers,
                skip=(self.b,),
            )
        )
        with patch.object(self.a.coordinator, "_process_mutation_requests"):
            self.foreign_commit(uid, name_font_size=30)
        self.rounds(count=10)
        self.settled()
        self.assertEqual(
            [(r.outcome_status.value, r.message) for r in behind.results],
            [("conflict", CHANGED_ELSEWHERE)],
        )

    def test_a_save_found_after_one_drop_says_nothing_about_the_next_drop(self):
        first, _second, _third = self.takeoffs
        self.drop()
        self.mine.writer.lost_replies = 1
        found = self.mine.text(first, name_font_size=20)
        self.a.store.go_offline(0)
        self.rounds(count=10)
        self.assertEqual(self.outcomes(found)[0][-1:], ["committed"])
        self.assert_saved(self.mine.negative(first, True))
        self.drop()
        waiting = self.mine.move(first, 5.0)
        self.rounds(count=2, skip=(self.b,))
        self.a.store.go_offline(0)
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            self.rounds(count=6)
            self.assertEqual(self.a.state(), SynchronizationState.HEALTHY)
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.a.notices, [])
        self.assertIn(waiting.operation_id, self.model.database.markers)
        self.assertEqual(
            self.row(first, "name_font_size", "negative", "position"),
            (20, True, [5.0, 0.0, 6.0, 0.0]),
        )

    def crash_while_a_reply_is_missing(self, *, stored):
        """A change was being sent when the connection dropped and another one
        waits behind it; the application is killed before the reconnect."""
        first, _second, _third = self.takeoffs
        sent = self.mine.text(first, name_font_size=20)
        waiting = self.mine.negative(first, True)
        execute = self.mine.writer.execute

        def lose_the_connection(request, operation):
            if stored:
                execute(request, operation)
            self.a.store.go_offline(_DROP_SECONDS)
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                commit_attempted=True,
            )

        with patch.object(self.mine.writer, "execute", lose_the_connection):
            self.rounds(count=3, skip=(self.b,))
        self.assertEqual(self.outcomes(waiting), [[]])
        self.assertEqual(sent.operation_id in self.model.database.markers, stored)
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertIn(waiting.operation_id, self.model.database.markers)
        self.assertEqual(self.journaled(), ())
        return self.row(first, "name_font_size", "negative")

    def test_a_crash_right_after_a_recovered_save_blames_nobody_for_it(self):
        first, _second, _third = self.takeoffs
        self.drop()
        self.mine.writer.lost_replies = 1
        saved = self.mine.text(first, name_font_size=20)
        waiting = self.mine.negative(first, True)
        self.rounds(count=2, skip=(self.b,))
        self.a.store.go_offline(0)
        markers = self.model.database.markers
        with (
            patch.object(
                coordinator_module.SqlCollaborationCoordinator,
                "_settle_kept_writes",
                lambda *_args: None,
            ),
            patch.object(
                coordinator_module.SqlCollaborationCoordinator,
                "_older_changes_go_first",
                lambda *_args: saved.operation_id in markers,
            ),
        ):
            self.assertTrue(
                self.rounds(
                    lambda: self.outcomes(saved)[0][-1:] == ["committed"],
                    skip=(self.b,),
                )
            )
        self.assertEqual(self.outcomes(waiting), [[]])
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.a.notices, [])
        self.assertEqual(self.row(first, "name_font_size", "negative"), (20, True))

    def test_a_reply_lost_before_a_crash_blames_nobody_for_the_own_save(self):
        self.assertEqual(self.crash_while_a_reply_is_missing(stored=True), (20, True))
        self.assertEqual(self.a.notices, [])

    def test_a_change_that_was_being_sent_at_a_crash_is_told_and_not_sent_again(self):
        self.assertEqual(
            self.crash_while_a_reply_is_missing(stored=False), (None, True)
        )
        self.assertEqual(self.a.notices, [NOT_SENT.format(kinds=TAKEOFF_CHANGE)])


class UnusableJournalTests(_JournalBase):
    def start_with_file(self, data: bytes):
        self.model.crash(self.a, self.folder)
        path = self.journal_path()
        path.write_bytes(data)
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            restarted = self.start("A2")
            self.a = restarted
            self.rounds(count=10)
        self.assertEqual(len(logs.records), 1, logs.output)
        self.assertFalse(path.exists())
        aside = [p for p in self.folder.iterdir() if ".unreadable-" in p.name]
        self.assertEqual(len(aside), 1)
        self.assertEqual(aside[0].read_bytes(), data)
        self.settled()
        self.assertEqual(restarted.replayed, [])
        return logs

    def test_a_corrupt_journal_is_kept_aside_with_one_warning(self):
        self.start_with_file(b'{"version": 1, "changes": [')

    def test_a_journal_nested_too_deeply_is_kept_aside(self):
        self.start_with_file(b"[" * 100_000)

    def test_a_journal_with_a_payload_nested_too_deeply_is_kept_aside(self):
        first, _second, _third = self.takeoffs
        self.waiting((first, _FIRST_X))
        edited = json.loads(self.journal_path().read_text(encoding="utf-8"))
        edited["changes"][0]["payload"] = "@"
        whole = json.dumps(edited).encode("utf-8")
        self.start_with_file(whole.replace(b'"@"', b"[" * 500 + b"]" * 500))

    def test_a_journal_with_an_invalid_operation_id_is_kept_aside(self):
        first, _second, _third = self.takeoffs
        self.waiting((first, _FIRST_X))
        edited = json.loads(self.journal_path().read_text(encoding="utf-8"))
        edited["changes"][0]["operation_id"] = "not-an-operation"
        self.start_with_file(json.dumps(edited).encode("utf-8"))

    def test_a_journal_for_another_database_is_kept_aside_with_one_warning(self):
        first, _second, _third = self.takeoffs
        self.waiting((first, _FIRST_X))
        foreign = json.loads(self.journal_path().read_text(encoding="utf-8"))
        foreign["database_id"] = "another-database"
        logs = self.start_with_file(json.dumps(foreign).encode("utf-8"))
        self.assertNotIn(str(_SECRET_X), logs.output[0])


@skips.requires_windows
class JournalInUseTests(_JournalBase):
    """Owner answer 151 of 2026-12-24: a good file that another program holds
    at the start was treated as damaged, so its changes were never sent. It is
    left untouched, told once and read again with the next change."""

    NOT_LOADED = (
        "The waiting changes could not be loaded because another program is using "
        "their file."
    )

    def setUp(self):
        super().setUp()
        waits = patch.object(
            json_repository_base,
            "_SQL_JOURNAL_WAITS",
            json_repository_base._SharedWaits(),
        )
        waits.start()
        self.addCleanup(waits.stop)

    def crashed_with_waiting(self, *edits):
        operations = self.waiting(*edits)
        self.model.crash(self.a, self.folder)
        self.path = self.journal_path()
        self.original = self.path.read_bytes()
        self.program = OtherProgram(self.path)
        self.addCleanup(self.program.let_go)
        return operations

    def start_while_held(self):
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.a = self.start("A2")
            self.rounds(count=10)
        self.assertEqual(len(logs.records), 1, logs.output)
        self.assertNotIn(self.path.name, logs.output[0])
        self.assertEqual(self.a.notices, [self.NOT_LOADED])

    def assert_untouched(self):
        self.program.let_go()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(
            [path.name for path in self.folder.iterdir()], [self.path.name]
        )

    def assert_sent_once(self, *operations):
        for operation in operations:
            self.assertEqual(
                self.model.database.commit_attempts.get(operation.operation_id), 1
            )

    def test_a_file_released_later_is_loaded_and_sent_with_the_next_change(self):
        first, second, third = self.takeoffs
        older = self.crashed_with_waiting((first, _FIRST_X), (second, _SECRET_X))
        before = (self.x(first), self.x(second))
        self.start_while_held()
        self.assertEqual((self.x(first), self.x(second)), before)
        self.program.let_go()
        self.rounds(count=5)
        self.assertEqual((self.x(first), self.x(second)), before)
        newer = self.edit(self.a, third, _LATER_X)
        self.assertTrue(self.rounds(lambda: self.x(third) == _LATER_X))
        self.settled()
        self.assertEqual((self.x(first), self.x(second)), (_FIRST_X, _SECRET_X))
        self.assert_sent_once(*older, newer)
        self.assertEqual(self.a.notices, [self.NOT_LOADED])
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assert_no_payload_logged()

    def test_a_file_in_use_for_a_moment_is_loaded_at_the_start(self):
        first, _second, _third = self.takeoffs
        older = self.crashed_with_waiting((first, _FIRST_X))
        real_sleep = time.sleep

        def sleep(seconds):
            self.program.let_go()
            real_sleep(seconds)

        clock = types.SimpleNamespace(sleep=sleep, monotonic=time.monotonic)
        with (
            patch.object(json_repository_base, "time", clock),
            self.assertNoLogs(waiting_sql_change_keeper.logger, "WARNING"),
        ):
            self.a = self.start("A2")
            self.assertTrue(self.rounds(lambda: self.x(first) == _FIRST_X))
        self.settled()
        self.assert_sent_once(*older)
        self.assertEqual(self.a.notices, [])

    def test_a_file_in_use_for_the_whole_session_is_untouched_and_told_once(self):
        first, second, third = self.takeoffs
        older = self.crashed_with_waiting((first, _FIRST_X))
        self.start_while_held()
        saved = []
        for x in (1.0, 2.0, 3.0):
            saved.append(self.edit(self.a, third, x))
            self.rounds(count=3)
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            kept = self.waiting((second, _SECRET_X))
            self.a.store.go_offline(0)
            self.assertTrue(self.rounds(lambda: self.x(second) == _SECRET_X))
        self.assertNotIn(str(_SECRET_X), "".join(logs.output))
        self.settled()
        self.assertEqual(self.x(third), 3.0)
        self.assert_sent_once(*saved, *kept)
        self.assertEqual(self.a.notices, [self.NOT_LOADED, ONLY_IN_MEMORY])
        self.assert_untouched()
        self.model.crash(self.a, self.folder)
        self.a = self.start("A3")
        self.assertTrue(self.rounds(lambda: self.x(first) == _FIRST_X))
        self.settled()
        self.assert_sent_once(*older)

    def test_a_change_kept_during_a_drop_joins_the_older_ones_once_released(self):
        first, second, _third = self.takeoffs
        older = self.crashed_with_waiting((first, _FIRST_X))
        self.start_while_held()
        self.program.let_go()
        newer = self.waiting((second, _LATER_X))
        self.assertEqual(
            [change.operation_id for change in self.journaled()],
            [operation.operation_id for operation in (*older, *newer)],
        )
        self.a.store.go_offline(0)
        self.assertTrue(
            self.rounds(lambda: (self.x(first), self.x(second)) == (_FIRST_X, _LATER_X))
        )
        self.settled()
        self.assert_sent_once(*older, *newer)

    def start_with_operations(self, name):
        self.a = self.start(
            name, operations=JsonPendingSqlOperationRepository(self.operations_path)
        )

    def test_an_older_change_survives_a_start_with_both_files_held(self):
        first, second, _third = self.takeoffs
        self.operations_path = self.folder / "pending_sql_operations.json"
        self.model.crash(self.a, self.folder)
        self.start_with_operations("A1")
        older = self.crashed_with_waiting((first, _FIRST_X))
        reader = OtherProgram(self.operations_path, SHARE_READING)
        self.addCleanup(reader.let_go)
        self.start_with_operations("A2")
        self.rounds(count=3)
        self.assertEqual(
            [record.operation_id for record in self.a.journal.list_all()],
            [older[0].operation_id],
        )
        self.program.let_go()
        reader.let_go()
        newer = self.waiting((second, _LATER_X))
        self.a.store.go_offline(0)
        self.assertTrue(self.rounds(lambda: self.x(second) == _LATER_X))
        self.settled()
        self.assertEqual(self.x(first), _FIRST_X)
        self.assert_sent_once(*older, *newer)
        self.assertEqual(self.a.notices, [self.NOT_LOADED])

    def test_an_own_save_without_its_reply_does_not_refuse_the_next_one(self):
        first, second, _third = self.takeoffs
        self.operations_path = self.folder / "pending_sql_operations.json"
        self.model.crash(self.a, self.folder)
        self.start_with_operations("A1")
        self.a.next_fault = "lost_reply"
        stored = self.edit(self.a, first, _FIRST_X)
        self.a.store.go_offline(_DROP_SECONDS)
        self.rounds(count=3, skip=(self.b,))
        self.assertEqual(self.x(first), _FIRST_X)
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 0)
        later = self.edit(self.a, first, _THIRD_X)
        self.rounds(count=2, skip=(self.b,))
        self.model.crash(self.a, self.folder)
        reader = OtherProgram(self.operations_path, SHARE_READING)
        self.addCleanup(reader.let_go)
        self.program = OtherProgram(self.journal_path())
        self.addCleanup(self.program.let_go)
        self.start_with_operations("A2")
        self.rounds(count=3)
        self.assertIn(
            stored.operation_id,
            [record.operation_id for record in self.a.journal.list_all()],
        )
        self.program.let_go()
        reader.let_go()
        newer = self.waiting((second, _LATER_X))
        self.a.store.go_offline(0)
        self.assertTrue(self.rounds(lambda: self.x(second) == _LATER_X))
        self.settled()
        self.assertEqual(self.x(first), _THIRD_X)
        self.assert_sent_once(stored, later, *newer)
        self.assertEqual(self.a.notices, [self.NOT_LOADED])

    @contextmanager
    def ui_busy_until_the_records_are_checked(self):
        checked = []
        pump = self.a.pump
        query = self.a.store.query_operation

        def query_operation(database_id, operation_id):
            checked.append(operation_id)
            return query(database_id, operation_id)

        with (
            patch.object(self.a, "pump", lambda: pump() if checked else 0),
            patch.object(self.a.store, "query_operation", query_operation),
        ):
            yield checked

    def test_a_cancelled_change_is_not_sent_when_the_connection_drops_at_once(self):
        first, second, _third = self.takeoffs
        before = self.x(first)
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            (cancelled,) = self.waiting((first, _FIRST_X))
            self.a.store.go_offline(0)
            self.assertTrue(
                self.rounds(lambda: self.a.state() == SynchronizationState.HEALTHY)
            )
        self.assertTrue(
            self.a.coordinator.cancel_queued_mutation(
                self.a.database_id, cancelled.operation_id
            )
        )
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        with self.ui_busy_until_the_records_are_checked() as checked:
            self.rounds(count=5)
        self.assertEqual(checked, [cancelled.operation_id])
        self.settled()
        self.assertEqual(
            [result.outcome_status for result in cancelled.results],
            [MutationOutcomeStatus.CANCELLED_BEFORE_START],
        )
        later = self.waiting((second, _LATER_X))
        self.a.store.go_offline(0)
        self.assertTrue(self.rounds(lambda: self.x(second) == _LATER_X))
        self.settled()
        self.assertEqual(self.x(first), before)
        self.assert_sent_once(*later)
        self.assertNotIn(cancelled.operation_id, self.model.database.commit_attempts)
        self.restart()
        self.rounds(count=10)
        self.settled()
        self.assertEqual(self.x(first), before)

    def test_an_older_change_never_goes_over_one_saved_while_the_file_was_held(self):
        first, _second, third = self.takeoffs
        older = self.crashed_with_waiting((first, _FIRST_X))
        self.start_while_held()
        newer = self.edit(self.a, first, _LATER_X)
        self.assertTrue(self.rounds(lambda: self.x(first) == _LATER_X))
        self.rounds(count=3)
        self.program.let_go()
        self.edit(self.a, third, _THIRD_X)
        self.assertTrue(self.rounds(lambda: self.x(third) == _THIRD_X))
        self.settled()
        self.assertEqual(self.x(first), _LATER_X)
        self.assert_sent_once(newer)
        self.assertEqual(
            self.model.database.commit_attempts.get(older[0].operation_id), None
        )
        self.assertEqual(
            self.a.notices,
            [self.NOT_LOADED, CHANGED_AGAIN.format(kinds=TAKEOFF_CHANGE)],
        )

    def test_an_older_change_goes_before_a_newer_one_of_the_same_item(self):
        first, _second, _third = self.takeoffs
        older = self.crashed_with_waiting((first, _FIRST_X))
        self.start_while_held()
        self.program.let_go()
        newer = self.edit(self.a, first, _LATER_X)
        self.assertTrue(self.rounds(lambda: self.x(first) == _LATER_X))
        self.settled()
        self.assert_sent_once(*older, newer)
        self.assertEqual(self.a.notices, [self.NOT_LOADED])

    def test_a_cancelled_change_never_comes_back_when_the_file_is_held_to_the_end(self):
        """2026-12-25, owner answer 182: another program lets the file go only
        after the app has closed. A change that still waits comes back."""
        for uid, closes in zip(self.takeoffs[:2], (True, False), strict=True):
            with self.subTest(closes=closes):
                before = self.x(uid)
                cancelled = self.cancel_while_held(uid, lets_go=False)
                self.rounds(count=3)
                if closes:
                    self.a.free()
                    stopped = threading.Event()
                    self.a.coordinator.stop_database_async(
                        self.a.database_id,
                        callback=lambda *_result, stopped=stopped: stopped.set(),
                    )
                    self.assertTrue(self.a.dispatcher.pump_until(stopped.is_set, 10))
                beside = {
                    path: path.read_bytes()
                    for path in self.folder.iterdir()
                    if path != self.path
                }
                with tempfile.TemporaryDirectory() as elsewhere:
                    self.model.crash(self.a, Path(elsewhere))
                for path in self.folder.iterdir():
                    if path != self.path:
                        path.unlink()
                for path, content in beside.items():
                    path.write_bytes(content)
                self.program.let_go()
                self.assertEqual(
                    [change.operation_id for change in self.journaled()], []
                )
                self.a = self.start("A2")
                self.rounds(count=10)
                self.settled()
                self.assertEqual(self.x(uid), before)
                self.assertNotIn(
                    cancelled.operation_id, self.model.database.commit_attempts
                )
                self.assertEqual(self.a.notices, [])
                self.assertEqual(list(self.folder.iterdir()), [])

    def cancel_while_held(self, uid, *, lets_go=True):
        (cancelled,) = self.waiting((uid, _FIRST_X))
        self.path = self.journal_path()
        self.program = OtherProgram(self.path)
        self.addCleanup(self.program.let_go)
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING"):
            self.assertTrue(
                self.a.coordinator.cancel_queued_mutation(
                    self.a.database_id, cancelled.operation_id
                )
            )
            self.a.store.go_offline(0)
            self.assertTrue(self.rounds(lambda: bool(cancelled.results)))
        self.assertTrue(self.path.exists())
        if lets_go:
            self.program.let_go()
        return cancelled

    def test_a_change_cancelled_while_the_file_was_held_never_comes_back(self):
        first, second, third = self.takeoffs
        for uid, saves_another in ((first, False), (second, True)):
            with self.subTest(saves_another=saves_another):
                before = self.x(uid)
                cancelled = self.cancel_while_held(uid)
                if saves_another:
                    self.a.runtime()
                    with patch.object(
                        coordinator_module.SqlCollaborationCoordinator,
                        "_heartbeat",
                        lambda *_args: None,
                    ):
                        self.edit(self.a, third, _THIRD_X)
                        self.assertTrue(self.rounds(lambda: self.x(third) == _THIRD_X))
                else:
                    self.rounds(count=3)
                self.assertFalse(self.path.exists())
                self.restart()
                self.rounds(count=10)
                self.settled()
                self.assertEqual(self.x(uid), before)
                self.assertNotIn(
                    cancelled.operation_id, self.model.database.commit_attempts
                )

    def test_without_a_heartbeat_the_next_change_or_the_end_clears_the_file(self):
        first, second, third = self.takeoffs
        coordinator = self.a.coordinator
        coordinator._polling_policy = replace(
            coordinator._polling_policy, heartbeat_seconds=3600.0
        )
        for uid, closes in ((first, False), (second, True)):
            with self.subTest(closes=closes):
                self.cancel_while_held(uid)
                self.rounds(count=3)
                self.assertTrue(self.path.exists())
                if closes:
                    self.a.free()
                    stopped = threading.Event()
                    coordinator.stop_database_async(
                        self.a.database_id,
                        callback=lambda *_result, stopped=stopped: stopped.set(),
                    )
                    self.assertTrue(self.a.dispatcher.pump_until(stopped.is_set, 10))
                else:
                    self.edit(self.a, third, _THIRD_X)
                    self.assertTrue(self.rounds(lambda: self.x(third) == _THIRD_X))
                self.assertFalse(self.path.exists())

    def test_new_changes_are_saved_when_the_file_is_held_after_a_failed_check(self):
        first, _second, third = self.takeoffs
        older = self.waiting((first, _FIRST_X))
        self.model.crash(self.a, self.folder)
        self.path = self.journal_path()
        query = type(self.a.store).query_operation
        held = []

        def fail_once(store, *args):
            if not held:
                held.append(OtherProgram(self.path))
                self.addCleanup(held[0].let_go)
                raise OSError(10054, "model network drop")
            return query(store, *args)

        with patch.object(type(self.a.store), "query_operation", fail_once):
            self.a = self.start("A2")
            self.rounds(count=10)
            newer = self.edit(self.a, third, _LATER_X)
            self.assertTrue(self.rounds(lambda: self.x(third) == _LATER_X))
            held[0].let_go()
            last = self.edit(self.a, third, _THIRD_X)
            self.assertTrue(self.rounds(lambda: self.x(third) == _THIRD_X))
        self.settled()
        self.assertEqual(self.x(first), _FIRST_X)
        self.assert_sent_once(*older, newer, last)
        self.assertFalse(self.path.exists())

    def test_a_held_file_that_turns_out_damaged_is_kept_aside(self):
        first, _second, third = self.takeoffs
        self.crashed_with_waiting((first, _FIRST_X))
        self.program.let_go()
        self.original = self.original[:-9]
        self.path.write_bytes(self.original)
        self.program = OtherProgram(self.path)
        self.addCleanup(self.program.let_go)
        self.start_while_held()
        self.program.let_go()
        with self.assertLogs(waiting_sql_change_keeper.logger, "WARNING") as logs:
            self.edit(self.a, third, _THIRD_X)
            self.assertTrue(self.rounds(lambda: self.x(third) == _THIRD_X))
        self.settled()
        self.assertEqual(len(logs.records), 1)
        (aside,) = self.folder.iterdir()
        self.assertIn(".unreadable-", aside.name)
        self.assertEqual(aside.read_bytes(), self.original)


class _FullDiskJournal(JsonWaitingSqlChangeJournal):
    full = True

    def save(self, journal):
        if self.full:
            raise OSError(28, "disk full")
        super().save(journal)


class ChangesOnlyInMemoryTests(_JournalBase):
    """Owner answer 108 of 2026-12-24: a waiting change that is not in the file
    of waiting changes was only logged. The person is warned once per drop."""

    def setUp(self):
        super().setUp()
        self.model.crash(self.a, self.folder)
        self.disk = _FullDiskJournal(self.folder)
        self.a = self.start("A1", journal=self.disk)

    def reconnect(self):
        self.a.store.go_offline(0)
        self.assertTrue(self.model.settle())

    def test_a_drop_whose_changes_cannot_be_written_warns_once(self):
        first, second, third = self.takeoffs
        self.waiting((first, _FIRST_X), (second, _LATER_X))
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])
        self.edit(self.a, third, _THIRD_X)
        self.rounds(count=3, skip=(self.b,))
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])
        self.reconnect()
        self.assertEqual(
            [self.x(uid) for uid in self.takeoffs], [_FIRST_X, _LATER_X, _THIRD_X]
        )
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])

    def test_the_next_drop_warns_again(self):
        first, second, _third = self.takeoffs
        self.waiting((first, _FIRST_X))
        self.reconnect()
        self.waiting((second, _LATER_X))
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY] * 2)

    def test_a_change_queued_before_the_drop_warns_as_well(self):
        first, _second, _third = self.takeoffs
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            self.edit(self.a, first, _FIRST_X)
            self.assertEqual(self.a.notices, [])
            self.waiting()
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])

    def test_a_drop_without_changes_or_with_changes_in_the_file_says_nothing(self):
        first, _second, _third = self.takeoffs
        self.waiting()
        self.assertEqual(self.a.notices, [])
        self.reconnect()
        self.disk.full = False
        self.waiting((first, _FIRST_X))
        self.assertEqual(self.a.notices, [])

    def test_changes_written_with_a_later_one_are_not_warned_about_again(self):
        first, second, _third = self.takeoffs
        self.waiting((first, _FIRST_X))
        self.disk.full = False
        self.edit(self.a, second, _LATER_X)
        self.assertEqual(len(self.journaled()), 2)
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])

    def test_a_change_past_the_limit_warns(self):
        first, second, third = self.takeoffs
        self.disk.full = False
        with patch.object(
            waiting_sql_change_keeper, "WAITING_SQL_CHANGES_MAX_COUNT", 2
        ):
            self.waiting((first, _FIRST_X), (second, _LATER_X))
            self.assertEqual(self.a.notices, [])
            self.edit(self.a, third, _THIRD_X)
            self.edit(self.a, third, _SECRET_X)
        self.assertEqual(len(self.journaled()), 2)
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])
        self.assert_no_payload_logged()

    def test_a_change_too_large_for_the_file_warns(self):
        first, second, _third = self.takeoffs
        self.disk.full = False
        with patch.object(
            waiting_sql_change_keeper, "WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES", 50
        ):
            self.waiting((first, _FIRST_X))
        [change] = self.journaled()
        self.assertIsNone(change.payload)
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])
        self.edit(self.a, second, _LATER_X)
        self.reconnect()
        self.assertEqual((self.x(first), self.x(second)), (_FIRST_X, _LATER_X))
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])

    def test_the_question_while_closing_is_not_doubled(self):
        first, second, _third = self.takeoffs
        drained = []
        with patch.object(
            coordinator_module.SqlCollaborationCoordinator,
            "_process_mutation_requests",
            lambda *_args: None,
        ):
            self.edit(self.a, first, _FIRST_X)
            self.a.coordinator.drain_all_mutations_async(
                lambda *result: drained.append(result)
            )
            self.waiting()
        self.assertEqual(drained, [(False, WAITING_FOR_RECONNECT)])
        self.assertEqual(self.a.notices, [])
        self.a.coordinator.abandon_close_drain()
        self.edit(self.a, second, _LATER_X)
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])

    def test_the_warning_comes_after_the_locks_are_free(self):
        first, _second, _third = self.takeoffs
        coordinator = self.a.coordinator
        free = []
        self.waiting()
        self.a.events.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda **_payload: free.append(
                not coordinator._lock.locked() and not self.a.runtime().lock.locked()
            ),
        )
        with patch.object(
            coordinator._dispatcher,
            "dispatch",
            lambda callback, payload: callback(payload),
        ):
            self.edit(self.a, first, _FIRST_X)
        self.assertEqual(free, [True])

    def test_a_connection_that_returns_during_the_write_needs_no_warning(self):
        first, _second, _third = self.takeoffs
        self.waiting()
        runtime = self.a.runtime()

        def returns_meanwhile(_journal):
            self.a.coordinator._clear_kept_writes(runtime)
            raise OSError(28, "disk full")

        with patch.object(self.disk, "save", returns_meanwhile):
            self.edit(self.a, first, _FIRST_X)
        self.a.pump()
        self.assertEqual(self.a.notices, [])
        self.assertFalse(runtime.only_in_memory_told)

    def test_each_database_has_its_own_warning(self):
        first, second, _third = self.takeoffs
        coordinator = self.a.coordinator
        other = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="model-server", database="SECOND"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        coordinator._registry.register(other)
        runtime = coordinator_module._DatabaseRuntime(
            other.database_id, 99, drop_started_at=self.model.clock.monotonic()
        )
        coordinator._runtimes[other.database_id] = runtime
        self.addCleanup(coordinator._runtimes.pop, other.database_id, None)
        self.waiting((first, _FIRST_X))
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])
        with patch.object(self.a, "database_id", other.database_id):
            for x in (_LATER_X, _THIRD_X):
                self.edit(self.a, second, x)
        self.a.pump()
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY] * 2)


class HiddenWaitingNoticeTests(_JournalBase):
    """Owner answer 308 of 2026-12-28: a more important status hid the notices
    about waiting changes for good. Each is shown once when that status is
    gone, if it is still true."""

    NOT_LOADED = JournalInUseTests.NOT_LOADED

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        super().setUp()
        waits = patch.object(
            json_repository_base,
            "_SQL_JOURNAL_WAITS",
            json_repository_base._SharedWaits(),
        )
        waits.start()
        self.addCleanup(waits.stop)
        self.panel = StatusPanel()
        self.addCleanup(self.panel.deleteLater)
        self.shown = []
        label = self.panel.plan_edit_notice_label
        set_text = label.setText
        label.setText = lambda text: (text and self.shown.append(text), set_text(text))
        self.panel.set_collaboration_state("reconciliation_required", "Reload.")

    def start_with_panel(self, name, journal=None):
        ui = UIEventCoordinator.__new__(UIEventCoordinator)
        ui._status_panel = self.panel
        client = self.start(name, journal=journal)
        client.events.subscribe(AppEvents.STATUS_NOTICE, ui._on_status_notice)
        return client

    def hide_the_file_notice(self):
        self.waiting((self.takeoffs[0], _FIRST_X))
        self.model.crash(self.a, self.folder)
        self.program = OtherProgram(self.journal_path())
        self.addCleanup(self.program.let_go)
        self.a = self.start_with_panel("A2")
        self.rounds(count=10)
        self.assertEqual(self.a.notices, [self.NOT_LOADED])
        self.assertEqual(self.shown, [])

    def hide_the_memory_notice(self):
        self.model.crash(self.a, self.folder)
        self.disk = _FullDiskJournal(self.folder)
        self.a = self.start_with_panel("A2", journal=self.disk)
        [self.operation] = self.waiting((self.takeoffs[0], _FIRST_X))
        self.assertEqual(self.a.notices, [ONLY_IN_MEMORY])
        self.assertEqual(self.shown, [])

    def turns(self, count=3):
        for _turn in range(count):
            self.panel._lock_refusal_notice_timer.timeout.emit()

    def status_gone(self):
        self.panel.set_collaboration_state("healthy")
        self.turns()
        self.panel.set_collaboration_state("reconciliation_required", "Reload.")
        self.panel.set_collaboration_state("healthy")
        self.turns()

    def cancel_the_change(self):
        [pending] = self.a.coordinator._pending_mutations.for_database(
            self.a.database_id
        )
        self.a.coordinator.cancel_queued_mutation(
            self.a.database_id, pending.request.operation_id
        )

    def close_the_database(self):
        stopped = threading.Event()
        self.a.free()
        self.a.coordinator.stop_database_async(
            self.a.database_id, callback=lambda *_result: stopped.set()
        )
        self.assertTrue(self.a.dispatcher.pump_until(stopped.is_set, 10))

    def test_the_notice_of_a_held_file_is_shown_once_when_the_status_is_gone(self):
        self.hide_the_file_notice()
        self.status_gone()
        self.assertEqual(self.shown, [self.NOT_LOADED])

    def test_the_notice_of_changes_only_in_memory_is_shown_once_as_well(self):
        self.hide_the_memory_notice()
        self.status_gone()
        self.assertEqual(self.shown, [ONLY_IN_MEMORY])

    def test_a_notice_cut_off_by_a_needed_reload_is_shown_after_it(self):
        for state in ("reconciliation_required", "uncertain"):
            for still_waiting in (True, False):
                with self.subTest(state, still_waiting=still_waiting):
                    self.doCleanups()
                    self.setUp()
                    self.panel.set_collaboration_state("connecting", "Connecting.")
                    self.model.crash(self.a, self.folder)
                    self.a = self.start_with_panel(
                        "A2", journal=_FullDiskJournal(self.folder)
                    )
                    self.waiting((self.takeoffs[0], _FIRST_X))
                    self.assertEqual(self.shown, [ONLY_IN_MEMORY])
                    self.shown.clear()
                    if state == "uncertain":
                        self.panel.set_collaboration_mutation_state(state, 1, "Unknown")
                    else:
                        self.panel.set_collaboration_state(state, "Reload.")
                    self.assertTrue(self.panel.plan_edit_notice_label.isHidden())
                    if not still_waiting:
                        self.cancel_the_change()
                    self.panel.set_collaboration_mutation_state("", 0)
                    self.status_gone()
                    self.assertEqual(
                        self.shown, [ONLY_IN_MEMORY] if still_waiting else []
                    )

    def test_a_change_past_a_limit_is_still_only_in_memory(self):
        for limit, size in (
            ("WAITING_SQL_CHANGES_MAX_COUNT", 1),
            ("WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES", 1),
        ):
            with self.subTest(limit):
                self.doCleanups()
                self.setUp()
                first, second, _third = self.takeoffs
                self.model.crash(self.a, self.folder)
                self.a = self.start_with_panel("A2")
                with patch.object(waiting_sql_change_keeper, limit, size):
                    self.waiting((first, _FIRST_X), (second, _LATER_X))
                self.status_gone()
                self.assertEqual(self.shown, [ONLY_IN_MEMORY])

    def test_two_hidden_notices_are_both_shown(self):
        self.hide_the_file_notice()
        self.waiting((self.takeoffs[1], _LATER_X))
        self.assertEqual(self.a.notices, [self.NOT_LOADED, ONLY_IN_MEMORY])
        self.status_gone()
        self.assertEqual(self.shown, [self.NOT_LOADED, ONLY_IN_MEMORY])

    def test_a_notice_that_is_no_longer_true_is_not_shown(self):
        first, second, third = self.takeoffs

        def load_the_file():
            self.program.let_go()
            self.edit(self.a, third, _THIRD_X)
            self.assertTrue(self.rounds(lambda: self.x(first) == _FIRST_X))

        def reconnect():
            self.a.store.go_offline(0)
            self.assertTrue(self.model.settle())

        def save_to_the_file():
            self.disk.full = False
            self.edit(self.a, second, _LATER_X)

        def settle_before_the_drop_is_over():
            self.a.coordinator._finish_pending(self.operation.operation_id)

        for hide, end in (
            (self.hide_the_file_notice, load_the_file),
            (self.hide_the_file_notice, self.close_the_database),
            (self.hide_the_memory_notice, reconnect),
            (self.hide_the_memory_notice, save_to_the_file),
            (self.hide_the_memory_notice, self.cancel_the_change),
            (self.hide_the_memory_notice, settle_before_the_drop_is_over),
            (self.hide_the_memory_notice, self.close_the_database),
        ):
            with self.subTest(hide.__name__, end=end.__name__):
                self.doCleanups()
                self.setUp()
                first, second, third = self.takeoffs
                hide()
                end()
                self.status_gone()
                self.assertEqual(self.shown, [])


_HUNT_SEEDS = 120
_HUNT_STEPS = 18


def waiting_change_hunt(seed: int) -> list[str]:
    """One random run of A editing through network drops, B editing the same
    items, time passing and A being killed and started again. Returns the
    broken rules."""
    case = _JournalBase("setUp")
    case.setUp()
    try:
        problems = _WaitingHunt(case, NonCryptographicRandom(seed)).run()
    finally:
        case.doCleanups()
    return [f"seed {seed}: {problem}" for problem in problems]


class _WaitingHunt:
    ACTIONS = (
        "a_edit",
        "a_edit",
        "a_edit",
        "b_edit",
        "drop",
        "online",
        "crash",
        "wait",
        "round",
    )

    def __init__(self, case, random) -> None:
        self.case = case
        self.random = random
        self.database = case.model.database
        self.edits: list[tuple[object, str, object, int]] = []
        self.restarts = 0
        self.lost_in_crash: set[str] = set()
        self.notices_after_crash = 0
        self.values = iter(range(1, 10_000))

    def run(self) -> list[str]:
        for _step in range(_HUNT_STEPS):
            getattr(self, f"_{self.random.choice(self.ACTIONS)}")()
        self.case.a.store.go_offline(0)
        if not self.case.model.settle():
            return ["the model did not settle"]
        self.notices_after_crash += len(self.case.a.notices) if self.restarts else 0
        return self._problems()

    def _a_edit(self):
        uid = self.random.choice(self.case.takeoffs)
        a = self.case.a
        view = self.database.rows[("takeoff", uid)]["version"]
        operation = a.submit(
            f"a {uid}",
            (entity("takeoff", uid),),
            [("update", ("takeoff", uid), {"x": next(self.values) + 0.5}, None)],
            mutation_type=CollaborationMutationType.TAKEOFF_PROPERTIES,
            cache_checked=True,
        )
        self.edits.append(
            (operation, uid, a, min(view, a.local_version("takeoff", uid) or view))
        )
        self.case.rounds(count=1)

    def _b_edit(self):
        uid = self.random.choice(self.case.takeoffs)
        self.case.edit(self.case.b, uid, next(self.values))
        self.case.rounds(count=2)

    def _drop(self):
        a = self.case.a
        a.store.arm("poll_changes", OSError(10054, "model network drop"))
        a.store.go_offline(self.random.choice((30.0, 120.0, 300.0, 900.0)))
        self.case.rounds(count=3, skip=(self.case.b,))

    def _online(self):
        self.case.a.store.go_offline(0)
        self.case.rounds(count=3)

    def _wait(self):
        self.case.model.tick(self.random.choice((5.0, 60.0, 400.0)))
        self.case.rounds(count=2)

    def _round(self):
        self.case.rounds(count=self.random.randint(1, 4))

    def _crash(self):
        old = self.case.a
        if self.restarts:
            self.notices_after_crash += len(old.notices)
        self.lost_in_crash |= {
            operation.operation_id
            for operation, _uid, client, _view in self.edits
            if client is old and not operation.results
        }
        offline_for = max(0.0, old.store.offline_until - self.case.model.clock.now)
        self.restarts += 1
        self.case.model.crash(old, self.case.folder)
        self.case.a = self.case.start(f"A{self.restarts + 1}")
        if offline_for:
            self.case.a.store.go_offline(offline_for)
        self.case.rounds(count=3)

    def _problems(self) -> list[str]:
        problems = []
        committed: dict[str, list] = {}
        for change in self.database.changes:
            committed.setdefault(change.transaction_id, []).append(change)
        b_changes = [
            change
            for change in self.database.changes
            if self.database.identities.get(change.source_session_id) is not None
            and self.database.identities[change.source_session_id].user == "bob"
        ]
        silent = []
        for operation, uid, _client, view in self.edits:
            mine = committed.get(operation.operation_id, [])
            if len(mine) > 1:
                problems.append(f"{operation.name} was applied {len(mine)} times")
            if mine:
                version = mine[0].commit_version
                newer = [
                    change.commit_version
                    for change in b_changes
                    if change.resource.lease_identity == ("takeoff", uid)
                    and view < change.commit_version < version
                ]
                if newer:
                    problems.append(
                        f"{operation.name} v{version} was applied over B's v{newer}"
                    )
            elif not operation.results and operation.operation_id in self.lost_in_crash:
                silent.append(operation.name)
            elif not operation.results:
                problems.append(f"{operation.name} has no outcome")
        if silent and not self.notices_after_crash:
            problems.append(f"lost in a crash with no message: {silent}")
        problems += convergence_violations(self.case.model)
        problems += residue_violations(self.case.model)
        return problems


_OWN_SAVE_HUNT_SEEDS = 80
_OWN_SAVE_HUNT_STEPS = 16


def own_save_hunt(seed: int) -> list[str]:
    """One random run of two real write services editing the same takeoffs:
    quick edits, drops, lost replies, restarts and the other user at any
    point. Every stored value is compared with the edits themselves."""
    case = OwnEarlierSaveTests("setUp")
    case.setUp()
    try:
        problems = _OwnSaveHunt(case, NonCryptographicRandom(seed)).run()
    finally:
        case.doCleanups()
    return [f"seed {seed}: {problem}" for problem in problems]


class _OwnSaveHunt:
    ACTIONS = (
        "mine",
        "mine",
        "mine",
        "theirs",
        "theirs",
        "step",
        "drop",
        "online",
        "lose_reply",
        "crash",
        "wait",
        "round",
    )

    def __init__(self, case, random) -> None:
        self.case = case
        self.random = random
        self.database = case.model.database
        self.edits: list[types.SimpleNamespace] = []
        self.values = iter(range(1, 100_000))
        self.notices: list[str] = []
        self.crashed = False

    def run(self) -> list[str]:
        for _step in range(_OWN_SAVE_HUNT_STEPS):
            getattr(self, f"_{self.random.choice(self.ACTIONS)}")()
        self.case.a.store.go_offline(0)
        self.case.a.store.faults.clear()
        if not self.case.model.settle():
            return ["the model did not settle"]
        self.notices += self.case.a.notices
        return self._problems()

    def _edit(self, editor, user):
        uid = self.random.choice(self.case.takeoffs[:2])
        value = next(self.values)
        kind = self.random.choice(("name", "dimension", "position", "negative"))
        seen = editor.client.local_version("takeoff", uid) or 0
        if kind == "position":
            operation = editor.move(uid, float(value))
            value = [float(value), 0.0, value + 1.0, 0.0]
        elif kind == "negative":
            value = bool(value % 2)
            operation = editor.negative(uid, value)
        else:
            kind = f"{kind}_font_size"
            operation = editor.text(uid, **{kind: value})
        self.edits.append(
            types.SimpleNamespace(
                user=user,
                uid=uid,
                field=kind,
                value=value,
                seen=seen,
                operation=operation,
                made_at=self.case.model.clock.now,
            )
        )

    def _mine(self):
        for _edit in range(self.random.randint(1, 3)):
            self._edit(self.case.mine, "alice")

    def _theirs(self):
        for _edit in range(self.random.randint(1, 2)):
            self._edit(self.case.theirs, "bob")
        self.case.rounds(count=self.random.randint(0, 2), skip=(self.case.a,))

    def _step(self):
        self.case.a.step()

    def _drop(self):
        a = self.case.a
        a.store.arm("poll_changes", OSError(10054, "model network drop"))
        a.store.go_offline(self.random.choice((30.0, 120.0, 900.0)))
        self.case.rounds(count=self.random.randint(1, 3), skip=(self.case.b,))

    def _online(self):
        self.case.a.store.go_offline(0)
        self.case.rounds(count=self.random.randint(1, 3))

    def _lose_reply(self):
        self.case.mine.writer.lost_replies = 1

    def _wait(self):
        self.case.model.tick(self.random.choice((5.0, 60.0, 400.0)))
        self.case.rounds(count=2)

    def _round(self):
        self.case.rounds(count=self.random.randint(1, 4))

    def _crash(self):
        self.crashed = True
        self.notices += self.case.a.notices
        self.case.model.crash(self.case.a, self.case.folder)
        self.case.open_again()

    def _problems(self) -> list[str]:
        problems = []
        stored: dict[tuple[str, str], object] = {}
        commits = sorted(
            (
                (marker["version"], edit)
                for edit in self.edits
                if (marker := self.database.markers.get(edit.operation.operation_id))
            ),
            key=lambda commit: commit[0],
        )
        last_made: dict[tuple[str, str], int] = {}
        for version, edit in commits:
            name = f"{edit.user} {edit.field}={edit.value} on {edit.uid} v{version}"
            hidden = [
                other_version
                for other_version, other in commits
                if other.user != edit.user
                and other.uid == edit.uid
                and edit.seen < other_version < version
            ]
            if hidden:
                problems.append(f"{name} saw v{edit.seen}, went over v{hidden}")
            made = self.edits.index(edit)
            if made < last_made.get((edit.user, edit.uid), -1):
                problems.append(f"{name} was saved after a newer one")
            last_made[edit.user, edit.uid] = made
            stored[edit.uid, edit.field] = edit.value
        for (uid, field), value in stored.items():
            actual = self.database.rows[("takeoff", uid)].get(field)
            if actual != value:
                problems.append(f"{uid} {field} is {actual}, expected {value}")
        problems += self._unjustified(commits)
        problems += convergence_violations(self.case.model)
        problems += residue_violations(self.case.model)
        return problems

    def _unjustified(self, commits) -> list[str]:
        found = []
        for edit in self.edits:
            if edit.operation.operation_id in self.database.markers:
                continue
            others = any(
                other.user != edit.user
                and other.uid == edit.uid
                and version > edit.seen
                for version, other in commits
            )
            statuses = [result.outcome_status for result in edit.operation.results]
            name = f"{edit.user} {edit.field}={edit.value} on {edit.uid}"
            if not statuses and not self.crashed:
                found.append(f"{name} has no outcome")
            if MutationOutcomeStatus.CONFLICT in statuses and not others:
                found.append(f"{name} was refused without a change of another user")
        blamed = CHANGED.format(kinds="").split(":")[0]
        if any(blamed in notice for notice in self.notices) and not any(
            other.user == "bob" for _version, other in commits
        ):
            found.append(f"another user was blamed for nothing: {self.notices}")
        return found


class OwnEarlierSaveHuntTests(unittest.TestCase):
    def test_seeded_hunt(self):
        broken = []
        for seed in range(_OWN_SAVE_HUNT_SEEDS):
            broken += own_save_hunt(seed)
        self.assertEqual(broken, [], "\n".join(broken[:10]))


class WaitingChangeHuntTests(unittest.TestCase):
    def test_seeded_hunt(self):
        broken = []
        for seed in range(_HUNT_SEEDS):
            broken += waiting_change_hunt(seed)
        self.assertEqual(broken, [], "\n".join(broken[:10]))


if __name__ == "__main__":
    unittest.main()
