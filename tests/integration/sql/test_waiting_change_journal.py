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
import json
import logging
import os
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    ConcurrencyToken,
    DatabaseMutationResult,
    MutationOutcomeStatus,
    SynchronizationConflict,
    SynchronizationState,
)
from ost_visualizer.application.dtos.waiting_sql_change_dtos import (
    WAITING_SQL_CHANGES_MAX_COUNT,
    WAITING_SQL_CHANGES_MAX_SECONDS,
)
from ost_visualizer.application.events.app_events import AppEvents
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
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.infrastructure.persistence.repositories import json_repository_base
from ost_visualizer.infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)
from ost_visualizer.infrastructure.sql import writer as sql_writer
from ost_visualizer.presentation.utils.qt_callback_bridge import QtCallbackBridge
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_10_MINUTES_OLD as TOO_OLD,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_ANOTHER_USER as CHANGED,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_TAKEOFF_CHANGE as TAKEOFF_CHANGE,
)
from tests.application.services.test_project_write_service import (
    _Harness,
    build_project_write_service,
)
from tests.helpers import skips
from tests.helpers.file_in_use import OtherProgram
from tests.helpers.sql.sqlite_lock_validation import LockDatabase
from tests.helpers.sql.two_session_model import (
    BID,
    TwoSessionModel,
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

    def start(self, name, journal=None):
        client = self.model.add_client(
            name,
            user="alice",
            computer="PC-1",
            cached_versions=True,
            waiting_journal=journal or JsonWaitingSqlChangeJournal(self.folder),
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
            value = operation(_Harness().executor.recorder)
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
                ],
                consumed=consumed,
                required=request.required_lock_tokens,
                stored_value=True,
            )
            versions = {
                resource: _token(database.rows[resource.lease_identity]["version"])
                for resource in request.resources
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


class OwnEarlierSaveTests(_JournalBase):
    """2026-12-24, owner answer 58: a change made while an earlier one of the
    same person was still being saved was refused as a change of another
    session. It is sent now; a change of another user in between still
    refuses it."""

    def setUp(self):
        super().setUp()
        self.mine = _Editor(self.model, self.a)
        self.theirs = _Editor(self.model, self.b)

    def restart(self):
        self.model.crash(self.a, self.folder)
        self.open_again()

    def open_again(self):
        with patch.object(
            type(self.model), "open", lambda _model, client: self.attach(client)
        ):
            self.start("A2")

    def attach(self, client):
        self.a = client
        self.mine = _Editor(self.model, client)
        self.assertTrue(client.coordinator.start_database(client.database_id))
        self.assertTrue(
            self.rounds(lambda: client.state() == SynchronizationState.HEALTHY)
        )
        client.tokens.load_bid(client.database_id, str(BID))

    def drop(self):
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(_DROP_SECONDS)
        self.rounds(count=3, skip=(self.b,))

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
        uid = self.takeoffs[0]
        self.drop()
        self.mine.move(uid, 5.0)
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
        self.assertEqual(len(self.a.notices), 1)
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
        self.a.store.go_offline(0)
        self.assert_saved(*edits)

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
        self.assertEqual(self.a.notices, [self.NOT_LOADED])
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
            self.a.notices, [self.NOT_LOADED, CHANGED.format(kinds=TAKEOFF_CHANGE)]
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
