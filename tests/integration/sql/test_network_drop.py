"""A dropped network connection is non-intrusive and keeps waiting changes
(2026-12-18), and closing never loses them silently (2026-12-20). Before, a
drop reset the session: every queued write was cancelled with a message box
each, delayed saves were dropped and the status bar showed only the state.
Now the writes queued behind the drop wait and are sent after the reconnect in
their original order; one whose item changed on another computer during the
drop, or whose lock is now held by someone else, is dropped alone with one
status message; nothing opens a message box.
Each client is a real SqlCollaborationCoordinator over one fake database
(tests/helpers/sql/two_session_model.py) whose token cache follows the
server's row versions like the real one; no SQL Server, settings or files.
"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import shiboken6
from PySide6 import QtCore, QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    CollaborationShutdownState,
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
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.managers.waiting_changes_close_guard import (
    WaitingChangesCloseGuard,
)
from ost_visualizer.presentation.texts import (
    MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED,
    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
    UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF as TAKEOFF_LABEL,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED_VERSION_NOT_CONFIRMED as UNCONFIRMED_NOTICE,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING,
)
from ost_visualizer.presentation.utils import messagebox
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_SENT_AS_THE_CONNECTION,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_FILE_OR_NETWORK_ERROR_STOPPED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_WERE_NOT_SAVED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_ONE_CHANGE_WAS_NOT_SAVED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
)
from tests.helpers.sql.two_session_model import (
    BID,
    TwoSessionModel,
    convergence_violations,
    entity,
)

_MODULE = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
_MAIN_WINDOW = "ost_visualizer.presentation.main_window"
_GUARD_LOGGER = "ost_visualizer.presentation.managers.waiting_changes_close_guard"
_ROUNDS = 150
HUNT_SEEDS = 2000
CLOSE_HUNT_SEEDS = 300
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

    def queue_behind_a_drop(self, *writes, seconds=_SHORT_DROP_SECONDS):
        """The first write meets the drop: the connection fails before it
        commits and stays down for `seconds`; the others wait behind it."""
        self.a.next_fault = "fail_after_lock"
        self.a.store.go_offline(seconds)
        return [self.edit(self.a, uid, x) for uid, x in writes]


class QueuedWritesSurviveADropTests(_DropBase):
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


def _not_saved(count, *kinds):
    template = (
        SQL_COLLABORATION_COORDINATOR_MESSAGE_ONE_CHANGE_WAS_NOT_SAVED
        if count == 1
        else SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_WERE_NOT_SAVED
    )
    return template.format(count=count, kinds=", ".join(kinds))


class _EventOrder:
    """Records, in order, when A's kept writes expired, when a cancellation
    reached the UI thread and when the journal was recovered (each reconnect
    recovers it)."""

    def __init__(self, test):
        self.events = []
        coordinator = test.a.coordinator
        expire = coordinator._expire_kept_writes
        recover = coordinator._recover_journaled_operations
        complete = coordinator._complete_mutation_request

        def recorded_expire(runtime):
            expired = expire(runtime)
            if expired:
                self.events.append("expired")
            return expired

        def recorded_recover(runtime):
            recover(runtime)
            self.events.append("recovered")

        def recorded_complete(payload):
            if (
                payload[1].outcome_status
                == MutationOutcomeStatus.CANCELLED_BEFORE_START
            ):
                self.events.append("delivered")
            complete(payload)

        for name, value in (
            ("_expire_kept_writes", recorded_expire),
            ("_recover_journaled_operations", recorded_recover),
            ("_complete_mutation_request", recorded_complete),
        ):
            patcher = patch.object(coordinator, name, value)
            patcher.start()
            test.addCleanup(patcher.stop)

    def since_expiry(self):
        """The events after the expiry, each kind once, in order."""
        expired = self.events.index("expired")
        return list(dict.fromkeys(self.events[expired + 1 :]))

    def recovered_before_expiry(self):
        return "recovered" in self.events[: self.events.index("expired")]


class UnsavedWritesFailTheDrainTests(_DropBase):
    """A drain reports every write that was cancelled or dropped, whatever the
    order of events (2026-12-20). Before, when KEPT_WRITES_MAX_SECONDS (600 s)
    for the writes kept behind a drop ran out in the worker turn that also
    reconnected, that turn's journal recovery finished their pending entries
    before the cancellations reached the UI thread; the cancellations then no
    longer counted and the drain reported success. Unloading and reconnecting
    a file both use the single-file drain tested here."""

    def setUp(self):
        super().setUp()
        self.order = _EventOrder(self)

    def kept_writes(self, seconds=_LEASE_OUTLASTING_SECONDS):
        lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=seconds,
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        return kept

    def file_drain(self):
        drained = []
        self.a.coordinator.drain_database_mutations_async(
            self.a.database_id,
            lambda success, message: drained.append((success, message)),
        )
        return drained

    def expire(self, until, limit=10.0):
        with patch.object(coordinator_module, "KEPT_WRITES_MAX_SECONDS", limit):
            self.assertTrue(self.rounds(until))

    def assert_reported(self, drained, kept):
        for operation in kept:
            self.assertEqual(
                self.outcome(operation), MutationOutcomeStatus.CANCELLED_BEFORE_START
            )
        [(success, message)] = drained
        self.assertFalse(success, "the drain reported success after a dropped write")
        self.assertEqual(
            message.split("; "),
            [
                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
                _not_saved(2, SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES),
            ],
        )

    def test_expiry_and_reconnect_in_the_same_turn_fail_the_file_drain(self):
        kept = self.kept_writes()
        drained = self.file_drain()
        self.rounds(count=30)
        self.assertEqual(drained, [])
        self.expire(lambda: bool(drained))
        self.assertEqual(self.order.since_expiry(), ["recovered", "delivered"])
        self.assert_reported(drained, kept)

    def test_expiry_just_before_the_reconnect_fails_the_file_drain(self):
        """The connection flaps: the poll right after the reconnect fails, and
        the next reconnect attempt finds the writes past the limit while the
        network is down again."""
        kept = self.kept_writes(seconds=8.0)
        drained = self.file_drain()
        store = self.a.store
        poll = store.poll_changes

        def dropping_poll(*args, **kwargs):
            store.poll_changes = poll
            store.go_offline(_SHORT_DROP_SECONDS)
            raise OSError(10054, "model network drop")

        store.poll_changes = dropping_poll
        self.addCleanup(lambda: setattr(store, "poll_changes", poll))
        self.expire(lambda: bool(drained), limit=0.5)
        self.assertTrue(self.healthy())
        self.assertEqual(self.order.since_expiry(), ["delivered", "recovered"])
        self.assert_reported(drained, kept)

    def test_expiry_just_after_the_reconnect_fails_the_file_drain(self):
        kept = self.kept_writes(seconds=8.0)
        drained = self.file_drain()
        self.assertTrue(self.rounds(lambda: "recovered" in self.order.events))
        self.assertEqual(drained, [])
        self.expire(lambda: bool(drained), limit=0.5)
        self.assertTrue(self.order.recovered_before_expiry())
        self.assertEqual(self.order.since_expiry(), ["delivered"])
        self.assert_reported(drained, kept)

    def test_a_drain_after_the_writes_were_dropped_still_reports_them_once(self):
        kept = self.kept_writes()
        self.rounds(count=30)
        self.expire(lambda: all(op.results for op in kept))
        self.assertEqual(self.order.since_expiry(), ["recovered", "delivered"])
        drained = self.file_drain()
        self.assert_reported(drained, kept)
        self.assertEqual(self.file_drain(), [(True, "")])

    def test_the_question_closing_itself_after_the_writes_were_dropped_reports_them(
        self,
    ):
        closing = _ClosingWindow(self, self.a)
        kept = self.kept_writes()
        closing.close()
        self.assertIsNotNone(closing.prompt())
        self.rounds(count=30)
        self.expire(lambda: not self.a.coordinator.databases_waiting_for_reconnect())
        self.assertEqual(self.order.since_expiry(), ["recovered", "delivered"])
        closing.guard.refresh()
        self.assertIsNone(closing.prompt())
        closing.run_scheduled()
        self.rounds(lambda: bool(closing.stops or closing.errors), count=40)
        self.assertEqual(len(closing.stops), 0, "closed after changes were dropped")
        self.assertEqual(closing.calls, ["hide", "abort", "show"])
        [(title, message)] = closing.errors
        self.assertEqual(title, MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE)
        self.assertIn(
            _not_saved(2, SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES),
            message.split("; "),
        )
        for operation in kept:
            self.assertEqual(
                self.outcome(operation), MutationOutcomeStatus.CANCELLED_BEFORE_START
            )
        closing.close()
        closing.run_scheduled()
        self.assertTrue(self.rounds(lambda: bool(closing.stops), count=40))
        self.assertEqual(len(closing.errors), 1)


def _final_answers(operation):
    return sum(
        result.outcome_status
        not in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }
        for result in operation.results
    )


def _rounds_with_a_short_limit(test, rng, until=None):
    """Rounds with KEPT_WRITES_MAX_SECONDS short enough that the kept writes
    may run out before, at or after the reconnect."""
    with patch.object(
        coordinator_module, "KEPT_WRITES_MAX_SECONDS", rng.uniform(0.5, 20.0)
    ):
        return test.rounds(until, count=rng.randrange(1, 8) if until is None else 150)


class _FileDrain:
    """Unloading or reconnecting the file at a random moment: a single-file
    drain that waits for the writes not answered yet."""

    def __init__(self, test, submitted):
        self.waited_for = [
            operation for operation in submitted if not operation.results
        ]
        self.results = []
        test.a.coordinator.drain_database_mutations_async(
            test.a.database_id,
            lambda success, message: self.results.append((success, message)),
        )
        test.rounds(lambda: bool(self.results))

    def broken(self, test):
        if not self.results:
            return ["a file drain never finished"]
        not_saved = [
            operation
            for operation in self.waited_for
            if test.outcome(operation) != MutationOutcomeStatus.COMMITTED
        ]
        if self.results[0][0] and not_saved:
            return [f"a file drain succeeded with {len(not_saved)} writes not saved"]
        return []


def _hunt_one(test, seed):
    """Random drops (short, longer than the lease, during a save), the limit
    for kept writes running out, edits on both computers and file drains on
    A. Returns the broken invariants."""
    rng = NonCryptographicRandom(seed)
    submitted = []
    drains = []
    for _step in range(_HUNT_STEPS):
        uid = rng.choice(test.takeoffs)
        action = rng.choice(
            (
                "drop",
                "long",
                "save",
                "unknown",
                "edit",
                "remote",
                "wait",
                "expire",
                "drain",
            )
        )
        if action == "expire":
            _rounds_with_a_short_limit(test, rng)
        elif action == "drain":
            drains.append(_FileDrain(test, submitted))
        elif action == "drop":
            test.drop()
        elif action == "long":
            test.drop(seconds=rng.uniform(5.0, _LEASE_OUTLASTING_SECONDS))
        elif action == "save":
            test.a.next_fault = "fail_after_lock"
            test.a.store.go_offline(rng.uniform(1.0, _LEASE_OUTLASTING_SECONDS))
            submitted.append(test.edit(test.a, uid, rng.randrange(1000)))
        elif action == "unknown":
            test.a.next_fault = rng.choice(("lost_reply", "lost_commit"))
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
    for drain in drains:
        broken += drain.broken(test)
    if test.boxes or test.conflict_dialogs:
        broken.append("a dialog opened")
    test.ui.panel._lock_refusal_notice_timer.timeout.emit()
    if test.ui.panel.plan_edit_notice_label.isVisible():
        broken.append("the status message stayed")
    broken.extend(convergence_violations(test.model))
    return broken


class CommitUnknownAtADropTests(_DropBase):
    """Phase D (2026-12-21): a save whose commit answer is lost with the
    connection is resolved through the operation marker after the reconnect.
    A save that committed is confirmed with no message; one that did not is
    reported once in the status bar, never in a message box. The saves queued
    behind it wait for the reconnect and are sent under the normal checks, so
    each change is applied once or reported once."""

    def unknown_behind_a_drop(self, fault, *writes, seconds=_SHORT_DROP_SECONDS):
        self.a.next_fault = fault
        self.a.store.go_offline(seconds)
        return [self.edit(self.a, uid, x) for uid, x in writes]

    def lost_notices(self):
        return self.ui.notices.count(
            UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
        )

    def finish(self, *operations):
        self.assertTrue(
            self.rounds(lambda: all(self.outcome(op) is not None for op in operations)),
            self.a.states[-6:],
        )

    def test_a_committed_save_is_confirmed_and_the_saves_behind_it_are_sent(self):
        first, second, _third = self.takeoffs
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_reply", (first, 1), (first, 5), (second, 2)
        )
        self.finish(unknown, same, other)
        for operation in (unknown, same, other):
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
            self.assertEqual(_final_answers(operation), 1)
        self.assertEqual((self.x(first), self.x(second)), (5, 2))
        self.assertEqual(self.lost_notices(), 0, self.ui.notices)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_save_that_did_not_commit_is_reported_once_and_the_rest_are_sent(self):
        first, second, _third = self.takeoffs
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_commit", (first, 1), (first, 5), (second, 2)
        )
        self.finish(unknown, same, other)
        self.assertEqual(
            self.outcome(unknown), MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )
        self.assertEqual(_final_answers(unknown), 1)
        for operation in (same, other):
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(first), self.x(second)), (5, 2))
        self.assertEqual(self.lost_notices(), 1, self.ui.notices)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_remote_change_after_an_own_unknown_commit_is_not_overwritten(self):
        first, second, _third = self.takeoffs
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_reply",
            (first, 1),
            (first, 5),
            (second, 2),
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.assertTrue(self.rounds(lambda: bool(unknown.results)))
        self.assertEqual(same.results, [], "a kept write was answered early")
        self.remote_change(first)
        self.finish(unknown, same, other)
        self.assertEqual(self.outcome(unknown), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(same), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(other), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(first), self.x(second)), (REMOTE_X, 2))
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])

    def test_an_own_save_whose_versions_cannot_be_read_reports_the_change_behind_it(
        self,
    ):
        """Gap audit (2026-12-21): when the versions our own recovered save
        wrote cannot be read back, the change waiting behind it on the same
        item is not sent; the user is told once in the status bar, with no
        dialog and without blaming another session, and the other waiting
        changes are sent."""
        first, second, _third = self.takeoffs
        self.a.store.arm("hydrate_operation", ValueError("model: unreadable history"))
        unknown, same, other = self.unknown_behind_a_drop(
            "lost_reply", (first, 1), (first, 5), (second, 2)
        )
        self.finish(unknown, same, other)
        self.assertEqual(
            [self.outcome(op) for op in (unknown, same, other)],
            [
                MutationOutcomeStatus.COMMITTED,
                MutationOutcomeStatus.CONFLICT,
                MutationOutcomeStatus.COMMITTED,
            ],
        )
        self.assertEqual((self.x(first), self.x(second)), (1, 2))
        self.assertEqual(
            self.ui.notices, [UNCONFIRMED_NOTICE.format(item=TAKEOFF_LABEL)]
        )
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def drain_on_unknown(self, fault):

        self.a.next_fault = fault
        self.a.store.go_offline(_SHORT_DROP_SECONDS)
        write = self.edit(self.a, self.takeoffs[0], 7)
        drain = _FileDrain(self, [write])
        self.finish(write)
        return write, drain

    def test_a_file_drain_reports_a_save_whose_commit_is_unknown_as_unconfirmed(
        self,
    ):
        for fault, outcome in (
            ("lost_reply", MutationOutcomeStatus.COMMITTED),
            ("lost_commit", MutationOutcomeStatus.FAILED_BEFORE_COMMIT),
        ):
            with self.subTest(fault=fault):
                if fault != "lost_reply":
                    self.doCleanups()
                    self.setUp()
                write, drain = self.drain_on_unknown(fault)
                self.assertEqual(self.outcome(write), outcome)
                self.assertEqual(
                    drain.results,
                    [
                        (
                            False,
                            SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_SENT_AS_THE_CONNECTION,
                        )
                    ],
                )
                self.assertEqual(drain.broken(self), [])

    def test_closing_during_a_drop_counts_an_unconfirmed_save_as_waiting(self):
        unknown = self.unknown_behind_a_drop(
            "lost_commit", (self.takeoffs[0], 1), seconds=_LEASE_OUTLASTING_SECONDS
        )[0]
        self.assertTrue(self.rounds(lambda: bool(unknown.results), count=5))
        self.assertIsNone(self.outcome(unknown))
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(
            drained,
            [
                (
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
                )
            ],
        )
        self.finish(unknown)
        self.assertEqual(
            self.outcome(unknown), MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )

    def test_a_save_behind_an_unknown_commit_whose_item_changed_is_dropped_alone(
        self,
    ):
        first, second, third = self.takeoffs
        unknown, changed, untouched = self.unknown_behind_a_drop(
            "lost_commit",
            (first, 1),
            (second, 2),
            (third, 3),
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.assertTrue(self.rounds(lambda: bool(unknown.results)))
        self.assertEqual(changed.results, [], "a kept write was answered early")
        self.remote_change(second)
        self.finish(unknown, changed, untouched)
        self.assertEqual(
            self.outcome(unknown), MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )

        self.assertEqual(self.outcome(changed), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(untouched), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(second), self.x(third)), (REMOTE_X, 3))
        self.assertEqual(self.model.database.overwrites, [])
        self.assertEqual(self.boxes, [])


class NetworkDropHuntTests(_DropBase):
    def test_seeded_hunt(self):
        """Each seed runs on a fresh pair of computers, so a failing seed
        reproduces on its own."""
        for seed in range(HUNT_SEEDS):
            if seed:
                self.doCleanups()
                self.setUp()
            self.assertEqual(_hunt_one(self, seed), [], f"failing seed {seed}")


class _CloseEvent:
    def __init__(self):
        self.ignored = False

    def ignore(self):
        self.ignored = True

    def accept(self):
        self.ignored = False


class _ClosingWindow:
    """MainWindow's real close path (closeEvent, the shutdown flush and drain
    and the waiting-changes question) over client A's real coordinator. The
    window, the delayed saves, the Shutdown Incomplete box and the final stop
    are recorded; the stop itself is left to the model's cleanup."""

    def __init__(self, test, client):
        self.calls = []
        self.scheduled = []
        self.errors = []
        self.stops = []
        self.held = {}
        self.cancelled = []
        coordinator = client.coordinator
        self.coordinator = coordinator
        collaboration = SimpleNamespace(
            shutdown_state=CollaborationShutdownState.RUNNING,
            drain_all_mutations_async=coordinator.drain_all_mutations_async,
            writes_waiting_for_reconnect=coordinator.writes_waiting_for_reconnect,
            databases_waiting_for_reconnect=(
                coordinator.databases_waiting_for_reconnect
            ),
            request_shutdown=self.stops.append,
        )

        def cancel_for_file(database_id):
            self.cancelled.append(database_id)
            self.held.pop(database_id, None)

        deferred = SimpleNamespace(
            begin_shutdown=lambda: None,
            prepare_shutdown=lambda: True,
            abort_shutdown=lambda: self.calls.append("abort"),
            held_count=lambda database_id: self.held.get(database_id, 0),
            cancel_for_file=cancel_for_file,
        )
        self.guard = WaitingChangesCloseGuard(collaboration, deferred)
        test.addCleanup(self._discard_guard)
        window = MainWindow.__new__(MainWindow)
        window._collaboration_shutdown_pending = False
        window._collaboration_shutdown_complete = False
        window._shutdown_deferred_callbacks = {}
        window._close_guard = self.guard
        window._deferred_persistence_manager = deferred
        window.handlers = SimpleNamespace(
            file_ops=SimpleNamespace(
                maintenance_pending=False, sql_creation_pending=False
            ),
            ui_event=SimpleNamespace(
                capture_current_page_state_for_shutdown=lambda: None
            ),
        )
        window.app_controller = SimpleNamespace(
            get_service=lambda name: (
                collaboration if name == "sql_collaboration_coordinator" else None
            )
        )
        window._detached_plan_windows = lambda: ()
        window.get_mesh_window = lambda: None
        window.hide = lambda: self.calls.append("hide")
        window.show = lambda: self.calls.append("show")
        window.close = self.close
        self.window = window
        for target, value in (
            (
                "show_error",
                lambda _parent, title, message, *_args, **_kwargs: self.errors.append(
                    (title, message)
                ),
            ),
            ("isValid", lambda *_args: True),
        ):
            patcher = patch(f"{_MAIN_WINDOW}.{target}", value)
            patcher.start()
            test.addCleanup(patcher.stop)
        timer = patch.object(
            QtCore.QTimer,
            "singleShot",
            side_effect=lambda _delay, callback: self.scheduled.append(callback),
        )
        timer.start()
        test.addCleanup(timer.stop)

    def _discard_guard(self):
        box = self.guard.prompt
        if box is not None:
            box.done(0)
            shiboken6.delete(box)
        shiboken6.delete(self.guard)

    def close(self):
        event = _CloseEvent()
        MainWindow.closeEvent(self.window, event)
        return event

    def run_scheduled(self):
        while self.scheduled:
            self.scheduled.pop(0)()

    def prompt(self):
        return self.guard.prompt

    def answer(self, label):
        box = self.guard.prompt
        [button] = [button for button in box.buttons() if button.text() == label]
        button.click()

    def asked(self, count):
        return (
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING
            if count == 1
            else WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING.format(
                count=count
            )
        )


class ClosingWithWaitingChangesTests(_DropBase):
    """Closing with changes waiting for the connection (2026-12-20). Before,
    the close hid the window at once and waited, unseen, for the reconnect or
    for KEPT_WRITES_MAX_SECONDS (600 s); quitting the hidden app in that time
    lost the changes without a word, since the journal holds no payload."""

    def setUp(self):
        super().setUp()
        self.closing = _ClosingWindow(self, self.a)

    def waiting_behind_a_drop(self):
        lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.assertTrue(self.rounds(lambda: bool(lost.results)))
        return kept

    def stopped(self):
        return self.rounds(lambda: bool(self.closing.stops), count=40)

    def test_a_drain_ends_at_once_while_the_writes_wait_for_the_connection(self):
        kept = self.waiting_behind_a_drop()
        self.assertEqual(
            self.a.coordinator.databases_waiting_for_reconnect(),
            (self.a.database_id,),
        )
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 2)
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(
            drained,
            [
                (
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
                )
            ],
        )
        self.assertEqual([op.results for op in kept], [[], []])
        self.assertTrue(self.rounds(lambda: all(op.results for op in kept)))
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.a.coordinator.databases_waiting_for_reconnect(), ())
        self.assertEqual(self.a.coordinator.writes_waiting_for_reconnect(), 0)

    def test_a_file_drain_still_waits_for_the_reconnect(self):
        kept = self.waiting_behind_a_drop()
        closed = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, _message: closed.append(success)
        )
        self.assertEqual(closed, [False])
        drained = []
        self.a.coordinator.drain_database_mutations_async(
            self.a.database_id,
            lambda success, message: drained.append((success, message)),
        )
        self.rounds(count=3)
        self.assertEqual(drained, [])
        self.assertTrue(self.rounds(lambda: bool(drained)))
        self.assertEqual(drained, [(True, "")])
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)

    def test_a_drop_during_a_closing_drain_ends_it(self):
        _lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(drained, [])
        self.assertTrue(self.rounds(lambda: bool(drained), count=5))
        [(success, message)] = drained
        self.assertFalse(success)
        self.assertEqual(
            message.split("; "),
            [
                SQL_COLLABORATION_COORDINATOR_MESSAGE_A_FILE_OR_NETWORK_ERROR_STOPPED,
                _not_saved(1, SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES),
                SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
            ],
            "the write being sent is reported, the waiting ones wait",
        )
        self.assertEqual([op.results for op in kept], [[], []])

    def test_a_drop_with_no_write_in_flight_ends_the_closing_drain(self):
        """The worker loop stalls past COLLABORATION_STALE_SECONDS while two
        writes are queued and the server stays out of reach: the session ends
        with the writes kept, no reconnect follows, and the closing drain
        must hear about it without any write result."""
        first, second, _third = self.takeoffs
        queued = [self.edit(self.a, first, 5), self.edit(self.a, second, 6)]
        drained = []
        self.a.coordinator.drain_all_mutations_async(
            lambda success, message: drained.append((success, message))
        )
        self.assertEqual(drained, [])
        self.a.store.go_offline(2 * _LEASE_OUTLASTING_SECONDS)
        self.model.round(seconds=60)
        self.assertNotEqual(self.a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(
            drained,
            [
                (
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
                )
            ],
        )
        self.assertEqual([op.results for op in queued], [[], []])
        self.assertTrue(self.rounds(lambda: all(op.results for op in queued)))
        for operation in queued:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)

    def test_closing_during_a_drop_asks_once_and_wait_keeps_the_app_open(self):
        kept = self.waiting_behind_a_drop()
        self.closing.held[self.a.database_id] = 1
        event = self.closing.close()
        self.assertTrue(event.ignored)
        self.assertEqual(self.closing.calls, [], "the window was hidden")
        box = self.closing.prompt()
        self.assertIsNotNone(box, "closing did not ask")
        self.assertEqual(box.text(), self.closing.asked(3))
        self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT)
        self.assertIsNone(self.closing.prompt())
        self.assertEqual(self.closing.calls, [])
        self.assertEqual(self.closing.scheduled, [])
        self.assertEqual(self.closing.cancelled, [])
        self.assertEqual([op.results for op in kept], [[], []])

        self.assertTrue(self.rounds(lambda: all(op.results for op in kept)))
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.closing.close()
        self.assertIsNone(self.closing.prompt(), "asked again after the reconnect")
        self.assertEqual(self.closing.calls, ["hide"])
        self.closing.run_scheduled()
        self.assertTrue(self.stopped())
        self.assertEqual(self.closing.errors, [])
        self.assertEqual(self.boxes, [])

    def test_the_connection_coming_back_while_asking_closes_without_asking(self):
        kept = self.waiting_behind_a_drop()
        self.closing.close()
        self.assertIsNotNone(self.closing.prompt())
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        self.closing.guard.refresh()
        self.assertIsNone(self.closing.prompt())
        self.assertEqual(self.closing.calls, ["hide"])
        self.closing.run_scheduled()
        self.assertTrue(self.stopped())
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual((self.x(self.takeoffs[1]), self.x(self.takeoffs[2])), (2, 3))
        self.assertEqual(self.closing.errors, [])

    def test_a_new_drop_after_the_reconnect_asks_again(self):
        self.waiting_behind_a_drop()
        self.closing.close()
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        self.closing.guard.refresh()
        self.assertEqual(self.closing.calls, ["hide"])
        _lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 10) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.closing.run_scheduled()
        self.assertTrue(self.rounds(lambda: self.closing.prompt() is not None))
        self.assertEqual(self.closing.stops, [], "closed without asking")
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual([op.results for op in kept], [[], []])

    def test_an_aborted_close_anyway_does_not_skip_the_next_question(self):
        self.waiting_behind_a_drop()
        self.closing.close()
        self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        late = self.edit(self.a, self.takeoffs[0], 7)
        self.closing.run_scheduled()
        self.closing.guard._shutdown_timer.timeout.emit()
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual(self.closing.stops, [])
        self.assertTrue(self.rounds(lambda: bool(late.results)))
        self.waiting_behind_a_drop()
        self.closing.close()
        self.assertIsNotNone(self.closing.prompt(), "closed without asking")
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])

    def test_close_anyway_closes_at_once_and_logs_what_was_not_saved(self):
        kept = self.waiting_behind_a_drop()
        before = (self.x(self.takeoffs[1]), self.x(self.takeoffs[2]))
        self.closing.held[self.a.database_id] = 2
        self.closing.close()
        self.assertEqual(self.closing.prompt().text(), self.closing.asked(4))
        with self.assertLogs(_GUARD_LOGGER, "WARNING") as logged:
            self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        self.assertIn(
            WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED % 4,
            "\n".join(logged.output),
        )
        self.assertEqual(self.closing.cancelled, [self.a.database_id])
        self.assertEqual(self.closing.calls, ["hide"])
        self.closing.run_scheduled()
        self.assertEqual(len(self.closing.stops), 1, "the close waited")
        self.assertEqual(self.closing.errors, [])
        self.assertEqual([op.results for op in kept], [[], []])
        self.assertEqual((self.x(self.takeoffs[1]), self.x(self.takeoffs[2])), before)

    def test_closing_just_after_the_reconnect_waits_for_the_writes(self):
        kept = self.waiting_behind_a_drop()
        self.assertTrue(
            self.rounds(
                lambda: not self.a.coordinator.databases_waiting_for_reconnect()
            )
        )
        self.closing.close()
        self.assertIsNone(self.closing.prompt())
        self.closing.run_scheduled()
        self.assertTrue(self.closing.guard._shutdown_timer.isActive())
        self.assertTrue(self.stopped())
        self.assertFalse(self.closing.guard._shutdown_timer.isActive())
        for operation in kept:
            self.assertEqual(self.outcome(operation), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.closing.errors, [])

    def test_a_drop_during_the_closing_flush_brings_back_the_question(self):
        _lost, *kept = self.queue_behind_a_drop(
            *[(uid, index + 1) for index, uid in enumerate(self.takeoffs)],
            seconds=_LEASE_OUTLASTING_SECONDS,
        )
        self.closing.close()
        self.assertIsNone(self.closing.prompt())
        self.closing.run_scheduled()
        self.assertEqual(self.closing.stops, [])
        self.assertTrue(self.rounds(lambda: self.closing.prompt() is not None))
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual(self.closing.prompt().text(), self.closing.asked(2))
        self.assertEqual(self.closing.errors, [])
        self.assertEqual(self.closing.stops, [])
        self.assertEqual([op.results for op in kept], [[], []])

    def test_repeated_close_requests_ask_once(self):
        self.waiting_behind_a_drop()
        events = [self.closing.close() for _ in range(3)]
        self.assertTrue(all(event.ignored for event in events))
        boxes = [
            widget
            for widget in QtWidgets.QApplication.topLevelWidgets()
            if isinstance(widget, QtWidgets.QMessageBox) and widget.isVisible()
        ]
        self.assertEqual(boxes, [self.closing.prompt()])
        self.assertEqual(self.closing.calls, [])
        self.closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        self.closing.close()
        self.closing.run_scheduled()
        self.assertEqual(len(self.closing.stops), 1)
        self.assertEqual(self.closing.calls.count("hide"), 1)

    def test_the_close_never_waits_longer_than_the_bound(self):
        self.edit(self.a, self.takeoffs[0], 1)
        self.closing.close()
        self.closing.run_scheduled()
        self.assertEqual(self.closing.stops, [])
        self.closing.guard._shutdown_timer.timeout.emit()
        self.assertEqual(self.closing.calls, ["hide", "abort", "show"])
        self.assertEqual(
            self.closing.errors,
            [
                (
                    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
                    MAIN_WINDOW_MESSAGE_CHANGES_ARE_STILL_BEING_SAVED,
                )
            ],
        )
        self.assertTrue(self.rounds(count=3))
        self.assertEqual(self.closing.stops, [], "a late drain closed the app")
        self.closing.close()
        self.closing.run_scheduled()
        self.assertTrue(self.stopped())

    def test_the_bound_is_stated_in_seconds(self):
        self.assertEqual(self.closing.guard._shutdown_timer.interval(), 30_000)


def _random_steps(test, rng):
    """Random drops (short, longer than the lease, during a save), the limit
    for kept writes running out, edits on both computers and waits; returns
    A's writes."""
    submitted = []
    for _step in range(rng.randrange(1, _HUNT_STEPS)):
        uid = rng.choice(test.takeoffs)
        action = rng.choice(
            ("drop", "long", "save", "edit", "remote", "wait", "expire")
        )
        if action == "expire":
            _rounds_with_a_short_limit(test, rng)
        elif action == "drop":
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
    return submitted


class _CloseAttempts:
    """Closes A, twice per attempt, and answers each question at random:
    wait, close anyway, or the connection comes back while it is asked."""

    def __init__(self, test, rng):
        self.test = test
        self.rng = rng
        self.closing = test.closing
        self.asked = []
        self.anyway = False
        self.broken = []

    def reconnected(self):
        """The connection comes back, sometimes after the kept writes ran out
        of time (before, at or after the reconnect)."""

        def back():
            return not self.test.a.coordinator.databases_waiting_for_reconnect()

        if self.rng.choice((True, False)):
            return _rounds_with_a_short_limit(self.test, self.rng, back)
        return self.test.rounds(back)

    def answer(self):
        """Returns False when the answer keeps the app open."""
        closing = self.closing
        self.asked.append(self.test.a.coordinator.writes_waiting_for_reconnect())
        answer = self.rng.choice(("wait", "anyway", "back"))
        if answer == "wait":
            closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT)
            if closing.calls.count("hide") > closing.calls.count("show"):
                self.broken.append("waiting hid the window")
            self.reconnected()
            return False
        if answer == "anyway":
            self.anyway = True
            closing.answer(WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY)
        else:
            self.reconnected()
            closing.guard.refresh()
            if closing.prompt() is not None:
                self.broken.append("the question stayed after the reconnect")
        return True

    def attempt(self):
        """Returns True once the attempt ended (closed or broken)."""
        closing = self.closing
        closing.close()
        closing.close()
        if closing.prompt() is not None and not self.answer():
            return False
        reported = len(closing.errors)
        closing.run_scheduled()
        self.test.rounds(
            lambda: (
                bool(closing.stops)
                or closing.prompt() is not None
                or len(closing.errors) > reported
            ),
            count=40,
        )
        if closing.stops:
            return True
        if closing.prompt() is None and len(closing.errors) == reported:
            self.broken.append("the close neither finished nor asked")
            return True
        return False


def _hunt_close(test, seed):
    """Random drops and edits, then a close at a random moment answered at
    random. The close may report a write that was not saved (one being sent
    when the connection dropped is not re-sent; one whose item changed while
    it waited is dropped) with Shutdown Incomplete, and is then asked again;
    writes that waited for the connection longer than the limit must be
    reported unless the user chose Close Anyway. Returns the broken
    invariants."""
    rng = NonCryptographicRandom(seed)
    submitted = _random_steps(test, rng)
    attempts = _CloseAttempts(test, rng)
    for _attempt in range(4):
        if attempts.attempt():
            break
    closing = test.closing
    broken = attempts.broken
    if not closing.stops:
        broken.append("the app never closed")
        return broken
    unanswered = [op for op in submitted if not op.results]
    if unanswered and not attempts.anyway:
        broken.append(f"{len(unanswered)} writes left without asking")
    if attempts.anyway and len(unanswered) > max(attempts.asked, default=0):
        broken.append("more writes were left than the question said")
    broken += [
        f"{operation.name} answered twice"
        for operation in submitted
        if _final_answers(operation) > 1
    ]
    broken += [f"overwrote: {item}" for item in test.model.database.overwrites]
    not_saved = [
        operation
        for operation in submitted
        if operation.results
        and test.outcome(operation) != MutationOutcomeStatus.COMMITTED
    ]
    if len(closing.errors) > len(not_saved) or any(
        title != MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE
        for title, _message in closing.errors
    ):
        broken.append(f"a dialog opened without an unsaved write: {closing.errors}")
    ran_out = [
        operation
        for operation in not_saved
        if operation.results[-1].message
        == SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG
    ]
    if ran_out and not attempts.anyway and not closing.errors:
        broken.append(
            f"{len(ran_out)} writes ran out of time and the close said nothing"
        )
    if test.boxes or test.conflict_dialogs:
        broken.append("a dialog opened")
    return broken


class ClosingHuntTests(_DropBase):
    def setUp(self):
        super().setUp()
        self.closing = _ClosingWindow(self, self.a)

    def test_seeded_close_hunt(self):
        for seed in range(CLOSE_HUNT_SEEDS):
            if seed:
                self.doCleanups()
                self.setUp()
            self.assertEqual(_hunt_close(self, seed), [], f"failing seed {seed}")


if __name__ == "__main__":
    unittest.main()
