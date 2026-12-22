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

import json
import logging
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
    SynchronizationState,
)
from ost_visualizer.application.dtos.waiting_sql_change_dtos import (
    WAITING_SQL_CHANGES_MAX_COUNT,
    WAITING_SQL_CHANGES_MAX_SECONDS,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services import waiting_sql_change_keeper
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_10_MINUTES_OLD as TOO_OLD,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_ANOTHER_USER as CHANGED,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_TAKEOFF_CHANGE as TAKEOFF_CHANGE,
)
from tests.helpers.sql.two_session_model import (
    TwoSessionModel,
    convergence_violations,
    entity,
    residue_violations,
)

_ROUNDS = 40
_SECRET_X = 4321.5
_FIRST_X = 11.5
_LATER_X = 12.5
_DROP_SECONDS = 300.0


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

    def test_a_journal_for_another_database_is_kept_aside_with_one_warning(self):
        first, _second, _third = self.takeoffs
        self.waiting((first, _FIRST_X))
        foreign = json.loads(self.journal_path().read_text(encoding="utf-8"))
        foreign["database_id"] = "another-database"
        logs = self.start_with_file(json.dumps(foreign).encode("utf-8"))
        self.assertNotIn(str(_SECRET_X), logs.output[0])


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


class WaitingChangeHuntTests(unittest.TestCase):
    def test_seeded_hunt(self):
        broken = []
        for seed in range(_HUNT_SEEDS):
            broken += waiting_change_hunt(seed)
        self.assertEqual(broken, [], "\n".join(broken[:10]))


if __name__ == "__main__":
    unittest.main()
