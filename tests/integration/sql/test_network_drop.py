"""A dropped network connection is non-intrusive and keeps waiting changes
(2026-12-18). Before, a drop reset the session: every queued write was
cancelled with a message box each, delayed saves were dropped and the status
bar showed only the state. Now the writes queued behind the drop wait and
are sent after the reconnect in their original order; one whose item changed
on another computer during the drop, or whose lock is now held by someone
else, is dropped alone with one status message; nothing opens a message box.
Each client is a real SqlCollaborationCoordinator over one fake database
(tests/helpers/sql/two_session_model.py) whose token cache follows the
server's row versions like the real one; no SQL Server, settings or files.
"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
    SynchronizationState,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services import (
    sql_collaboration_coordinator as coordinator_module,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.texts import (
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE,
)
from ost_visualizer.presentation.utils import messagebox
from tests.helpers.sql.two_session_model import (
    BID,
    TwoSessionModel,
    convergence_violations,
    entity,
)

_MODULE = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
_ROUNDS = 150
HUNT_SEEDS = 2000
_HUNT_STEPS = 6
REMOTE_X = 50
_LEASE_OUTLASTING_SECONDS = 60.0
_SHORT_DROP_SECONDS = 2.0


class _Ui:
    """The real error, conflict and state handlers of UIEventCoordinator on
    one client, with a status panel and the delayed saves recorded."""

    def __init__(self, test, client):
        self.notices = []
        self.held = []
        self.released = []
        self.cancelled = []
        panel = StatusPanel()
        test.addCleanup(panel.deleteLater)
        panel.set_collaboration_state("healthy", "")
        label = panel.plan_edit_notice_label
        set_text = label.setText
        label.setText = lambda text: (self.notices.append(text), set_text(text))
        self.panel = panel
        ui = UIEventCoordinator.__new__(UIEventCoordinator)
        ui._sql_collaboration = client.coordinator
        ui._status_panel = panel
        ui._icon_provider = None
        ui.main_window = None
        ui.event_bus = client.events
        ui._is_cleaning_up = False
        ui._prepare_for_modal_mutation_error = lambda _database_id: None
        ui._deferred_persistence = SimpleNamespace(
            cancel_for_file=self.cancelled.append,
            hold_file=self.held.append,
            release_file=self.released.append,
            held_count=lambda _database_id: 0,
        )
        ui.ui_state_manager = SimpleNamespace(selected_file_path=client.database_id)
        ui._plan_view_handler = None
        ui._placement = SimpleNamespace(force_exit=lambda: None)
        client.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT, ui._on_synchronization_conflict
        )
        client.events.subscribe(
            AppEvents.COLLABORATION_STATE_CHANGED, ui._on_collaboration_state_changed
        )
        self.ui = ui
        self.client = client

    def present(self, result):
        """What every SQL write callback does with a result that failed."""
        if result.outcome_status not in {
            MutationOutcomeStatus.COMMITTED,
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }:
            self.ui.present_queued_mutation_error(
                self.client.database_id, "Edit Takeoff", result
            )


class _DropBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.boxes = []
        self.conflict_dialogs = []
        created = self.conflict_dialogs

        class Dialog:
            def __init__(dialog, _icons, message, actions, _parent):
                created.append((message, actions))

            @staticmethod
            def selected_action():
                return None

        for target, value in (
            ("SynchronizationConflictDialog", Dialog),
            ("exec_with_ost_blocking", lambda *_args: None),
            ("delete_later_if_valid", lambda *_args: None),
            ("isValid", lambda *_args: True),
        ):
            patcher = patch(f"{_MODULE}.{target}", value)
            patcher.start()
            self.addCleanup(patcher.stop)
        report = patch.object(
            messagebox,
            "_report",
            side_effect=lambda *args, **_kwargs: self.boxes.append(args),
        )
        report.start()
        self.addCleanup(report.stop)
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        self.model.seed_bid(takeoffs=3)
        self.a = self.model.add_client(
            "A", user="alice", computer="PC-1", cached_versions=True
        )
        self.b = self.model.add_client(
            "B", user="bob", computer="PC-2", cached_versions=True
        )
        self.model.database.stale_conflicts_for = self.a.database_id
        for client in (self.a, self.b):
            self.model.open(client)
        self.takeoffs = self.model.database.live("takeoff")
        self.ui = _Ui(self, self.a)

    def _close(self):
        self.assertEqual(self.model.close(), [])

    def rounds(self, until=None, count=_ROUNDS, skip=()):
        for _ in range(count):
            self.model.round(skip=skip)
            if until is not None and until():
                return True
        return until is None

    def edit(self, client, uid, x, *, lease=None):
        """A write that takes its version from the cache when it runs, as the
        real write services do."""
        operation = client.submit(
            f"edit {uid}",
            (entity("takeoff", uid),),
            [("update", ("takeoff", uid), {"x": x}, None)],
            mutation_type=(
                CollaborationMutationType.PLAN_GEOMETRY
                if lease is not None
                else CollaborationMutationType.TAKEOFF_PROPERTIES
            ),
            use_lease=lease,
            cache_checked=True,
        )
        if client is self.a:
            operation.results_hook = self.ui.present
        return operation

    def remote_change(self, uid, x=REMOTE_X):
        operation = self.edit(self.b, uid, x)
        self.assertTrue(
            self.rounds(lambda: bool(operation.results), skip=(self.a,)),
            "B's change did not commit",
        )
        self.assertEqual(
            operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )

    def drop(self, seconds=_SHORT_DROP_SECONDS):
        """A's connection fails at its next poll and stays down for `seconds`
        of model time."""
        self.a.store.arm("poll_changes", OSError(10054, "model network drop"))
        self.a.store.go_offline(seconds)

    def select(self, uid):
        row = self.model.database.rows[("takeoff", uid)]
        self.a.select(
            entity("takeoff", uid),
            (entity("condition", row["condition"]), entity("page", row["page"])),
        )
        self.assertTrue(
            self.rounds(lambda: ("takeoff", uid) in self.a.leases), "no selection"
        )
        return self.a.leases[("takeoff", uid)]

    @staticmethod
    def outcome(operation):
        final = [
            result.outcome_status
            for result in operation.results
            if result.outcome_status
            not in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }
        ]
        return final[-1] if final else None

    def x(self, uid):
        return self.model.database.rows[("takeoff", uid)]["x"]

    def healthy(self):
        return self.rounds(lambda: self.a.state() == SynchronizationState.HEALTHY)


class QueuedWritesSurviveADropTests(_DropBase):
    def queue_behind_a_drop(self, *writes, seconds=_SHORT_DROP_SECONDS):
        """The first write meets the drop: the connection fails before it
        commits and stays down for `seconds`; the others wait behind it."""
        self.a.next_fault = "fail_after_lock"
        self.a.store.go_offline(seconds)
        return [self.edit(self.a, uid, x) for uid, x in writes]

    def test_a_short_drop_keeps_the_queue_and_sends_it_in_order(self):
        first, second, third = self.takeoffs
        lost, kept_1, kept_2, kept_3 = self.queue_behind_a_drop(
            (first, 1), (second, 2), (third, 3), (second, 4)
        )
        self.assertTrue(
            self.rounds(
                lambda: all(op.results for op in (lost, kept_1, kept_2, kept_3))
            ),
            self.a.states[-6:],
        )
        self.assertEqual(self.outcome(lost), MutationOutcomeStatus.FAILED_BEFORE_COMMIT)
        for operation in (kept_1, kept_2, kept_3):
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
            self.assertEqual(len(operation.results), 1)
        self.assertEqual((self.x(second), self.x(third)), (4, 3))
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertEqual(
            self.ui.notices.count(
                UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
            ),
            1,
            self.ui.notices,
        )
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_drop_longer_than_the_lease_with_a_remote_change_drops_only_it(self):
        first, second, third = self.takeoffs
        lost, changed, untouched = self.queue_behind_a_drop(
            (first, 1), (second, 2), (third, 3), seconds=_LEASE_OUTLASTING_SECONDS
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        self.assertEqual(changed.results, [], "a kept write was answered early")
        self.remote_change(second)
        self.assertTrue(
            self.rounds(lambda: bool(changed.results) and bool(untouched.results)),
            self.a.states[-6:],
        )
        self.assertEqual(self.outcome(changed), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(untouched), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.x(third), 3)
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_a_selected_item_is_written_after_the_reconnect(self):
        first, second, _third = self.takeoffs
        lease = self.select(first)
        lost = self.queue_behind_a_drop((second, 1))[0]
        moved = self.edit(self.a, first, 9, lease=lease)
        self.assertTrue(self.rounds(lambda: bool(moved.results)), self.a.states[-6:])
        self.assertTrue(lost.results)
        self.assertEqual(self.outcome(moved), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.x(first), 9)
        self.assertEqual(self.boxes, [])

    def test_a_lock_now_held_by_someone_else_drops_only_that_write(self):
        first, second, third = self.takeoffs
        lost, held, free = self.queue_behind_a_drop(
            (third, 0), (first, 1), (second, 2), seconds=_LEASE_OUTLASTING_SECONDS
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        row = self.model.database.rows[("takeoff", first)]
        self.b.select(
            entity("takeoff", first),
            (entity("condition", row["condition"]), entity("page", row["page"])),
        )
        self.assertTrue(
            self.rounds(lambda: bool(held.results) and bool(free.results)),
            self.a.states[-6:],
        )
        self.assertNotEqual(self.outcome(held), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(free), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.boxes, [])
        self.b.deselect_all()

    def test_a_change_made_during_the_drop_waits_and_is_sent_after(self):
        first, second, third = self.takeoffs
        lost = self.queue_behind_a_drop((first, 1))[0]
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        self.assertNotEqual(self.a.state(), SynchronizationState.HEALTHY)
        waiting = self.edit(self.a, second, 7)
        changed = self.edit(self.a, third, 8)
        self.rounds(count=1)
        self.assertEqual(waiting.results, [], "a change made offline was refused")
        self.remote_change(third)
        self.assertTrue(
            self.rounds(lambda: bool(waiting.results) and bool(changed.results)),
            self.a.states[-6:],
        )
        self.assertEqual(self.outcome(waiting), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(changed), MutationOutcomeStatus.CONFLICT)
        self.assertEqual((self.x(second), self.x(third)), (7, REMOTE_X))
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_a_queued_write_never_overwrites_a_change_that_arrived_after_it(self):
        _first, second, _third = self.takeoffs
        mine = self.edit(self.a, second, 5)
        self.remote_change(second)
        self.assertTrue(self.rounds(lambda: bool(mine.results)))
        self.assertEqual(self.outcome(mine), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_a_write_after_the_reconnect_never_takes_the_newest_version(self):
        """Seed 732: the reconnect forgot which bids were loaded, so the first
        write afterwards read the bid's versions from the server when it ran
        and overwrote a change this computer had not received yet."""
        _first, second, _third = self.takeoffs
        self.drop()
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )
        self.assertTrue(self.healthy())
        self.assertEqual(self.a.tokens.loaded_bid_uids(self.a.database_id), (BID,))

        mine = self.edit(self.a, second, 5)
        self.remote_change(second)
        self.assertTrue(self.rounds(lambda: bool(mine.results)))
        self.assertEqual(self.outcome(mine), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.model.database.overwrites, [])

    def test_a_change_polled_while_a_write_waits_drops_that_write(self):
        """The first write runs, the next poll brings the other computer's
        change to the item of the second write, and only then would the
        second run: with the version that change brought, it would overwrite
        a change its user never saw."""
        first, second, _third = self.takeoffs
        ahead = self.edit(self.a, first, 4)
        behind = self.edit(self.a, second, 5)
        self.remote_change(second)
        self.assertTrue(self.rounds(lambda: bool(behind.results)))
        self.assertEqual(self.outcome(ahead), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(behind), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.x(second), REMOTE_X)
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_flapping_keeps_every_write_once(self):

        first, second, third = self.takeoffs
        writes = self.queue_behind_a_drop((first, 1), (second, 2), (third, 3))
        for _flap in range(3):
            self.drop()
            self.rounds(count=3)
        self.assertTrue(self.rounds(lambda: all(op.results for op in writes)))
        self.assertTrue(self.model.settle())
        for operation in writes[1:]:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
            self.assertEqual(_final_answers(operation), 1)
        self.assertEqual(self.boxes, [])
        self.assertEqual(convergence_violations(self.model), [])

    def test_waiting_longer_than_the_bound_drops_them_with_one_message(self):
        first, second, third = self.takeoffs
        before = (self.x(second), self.x(third))
        writes = self.queue_behind_a_drop(
            (first, 1), (second, 2), (third, 3), seconds=_LEASE_OUTLASTING_SECONDS
        )
        with patch.object(coordinator_module, "KEPT_WRITES_MAX_SECONDS", 10.0):
            self.assertTrue(self.rounds(lambda: all(op.results for op in writes)))
        for operation in writes[1:]:
            self.assertEqual(
                self.outcome(operation), MutationOutcomeStatus.CANCELLED_BEFORE_START
            )
        self.assertEqual((self.x(second), self.x(third)), before)

        self.assertEqual(self.boxes, [])
        self.assertLessEqual(
            self.ui.notices.count(
                UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
            ),
            2,
            self.ui.notices,
        )


class DelayedSavesAreHeldTests(_DropBase):
    def test_a_drop_holds_the_delayed_saves_and_the_reconnect_releases_them(self):
        self.drop()
        self.assertTrue(
            self.rounds(lambda: self.a.state() != SynchronizationState.HEALTHY)
        )
        self.assertIn(self.a.database_id, self.ui.held)
        self.assertEqual(self.ui.cancelled, [])
        self.assertTrue(self.healthy())
        self.assertIn(self.a.database_id, self.ui.released)
        self.assertEqual(self.ui.cancelled, [])
        self.assertEqual(self.boxes, [])


def _final_answers(operation):
    return sum(
        result.outcome_status
        not in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }
        for result in operation.results
    )


def _hunt_one(test, seed):
    """Random drops (short, longer than the lease, during a save), edits on
    both computers and selections on A. Returns the broken invariants."""
    rng = NonCryptographicRandom(seed)
    submitted = []
    for _step in range(_HUNT_STEPS):
        uid = rng.choice(test.takeoffs)
        action = rng.choice(("drop", "long", "save", "edit", "remote", "wait"))
        if action == "drop":
            test.drop()
        elif action == "long":
            test.drop(seconds=rng.uniform(5.0, _LEASE_OUTLASTING_SECONDS))
        elif action == "save":
            test.a.next_fault = "fail_after_lock"
            test.a.store.go_offline(rng.uniform(1.0, _LEASE_OUTLASTING_SECONDS))
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action == "edit":
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action == "remote":
            remote = test.edit(test.b, uid, rng.randrange(1000, 2000))
            test.rounds(lambda op=remote: bool(op.results), skip=(test.a,))
        else:
            test.rounds(count=rng.randrange(1, 4))
    broken = []
    if not test.rounds(lambda: all(op.results for op in submitted)):
        broken.append("a write never finished")
    if not test.model.settle():
        broken.append("did not settle")
    broken += [
        f"{operation.name} answered twice"
        for operation in submitted
        if _final_answers(operation) > 1
    ]
    broken += [f"overwrote: {item}" for item in test.model.database.overwrites]
    if test.boxes or test.conflict_dialogs:
        broken.append("a dialog opened")
    test.ui.panel._lock_refusal_notice_timer.timeout.emit()
    if test.ui.panel.plan_edit_notice_label.isVisible():
        broken.append("the status message stayed")
    broken.extend(convergence_violations(test.model))
    return broken


class NetworkDropHuntTests(_DropBase):
    def test_seeded_hunt(self):
        """Each seed runs on a fresh pair of computers, so a failing seed
        reproduces on its own."""
        for seed in range(HUNT_SEEDS):
            if seed:
                self.doCleanups()
                self.setUp()
            self.assertEqual(_hunt_one(self, seed), [], f"failing seed {seed}")


if __name__ == "__main__":
    unittest.main()
