"""A write refused as out of date is dropped alone and the session catches up
(2026-12-18). Before, the refusal reset the session: the writes queued behind
it were cancelled, the selection and editor locks were lost, delayed saves
were dropped and the bid reloaded. Each client is a real
SqlCollaborationCoordinator over one fake database
(tests/helpers/sql/two_session_model.py) and the stale refusal reaches the
real UIEventCoordinator handlers; no SQL Server, settings or files are used.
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
    UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED,
)
from ost_visualizer.presentation.utils import messagebox
from tests.helpers.sql.two_session_model import (
    TwoSessionModel,
    convergence_violations,
    entity,
    perform,
    random_sequence,
    residue_violations,
    terminal_violations,
)

_MODULE = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
_ROUNDS = 40
HUNT_SEEDS = 1000
BROAD_SEEDS = 300
_BROAD_LENGTH = 16
_FEED_FAULT_SHARE = 0.1
_HUNT_STEPS = 6
REMOTE_X = 50
_LONG_WAIT_SECONDS = 60.0
_STALE_ENDINGS = frozenset(
    {MutationOutcomeStatus.CONFLICT, MutationOutcomeStatus.REJECTED}
)
_PROVISIONAL_ANSWERS = frozenset(
    {
        MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
        MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
    }
)
TAKEOFF_NOTICE = UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED.format(
    item=UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF
)


class _Ui:
    """The real conflict, error and state handlers of UIEventCoordinator on
    one client, with what they reach in the window recorded."""

    def __init__(self, test, client):
        self.reloads = []
        self.cancelled_saves = []
        self.notices = []
        self.dialogs = []
        panel = StatusPanel()
        test.addCleanup(panel.deleteLater)
        panel.set_collaboration_state("healthy", "")
        for label in (panel.plan_edit_notice_label, panel.unsaved_change_label):
            label.setText = lambda text, set_text=label.setText: (
                self.notices.append(text),
                set_text(text),
            )
        self.panel = panel
        ui = UIEventCoordinator.__new__(UIEventCoordinator)
        ui._sql_collaboration = client.coordinator
        ui._status_panel = panel
        ui._icon_provider = None
        ui.main_window = None
        ui.event_bus = client.events
        ui._prepare_for_modal_mutation_error = lambda _database_id: None
        ui._deferred_persistence = SimpleNamespace(
            cancel_for_file=self.cancelled_saves.append,
            give_up_held_saves=lambda _database_id: None,
            give_up_saves=lambda _database_id: None,
            hold_file=lambda _database_id: None,
            release_file=lambda _database_id: None,
            held_count=lambda _database_id: 0,
        )

        ui.ui_state_manager = SimpleNamespace(selected_file_path=client.database_id)
        ui._plan_view_handler = None
        ui._placement = SimpleNamespace(force_exit=lambda: None)
        ui._is_cleaning_up = False
        real_reload = ui._reload_sql_database

        def reload(database_id):
            self.reloads.append(database_id)
            return real_reload(database_id)

        ui._reload_sql_database = reload
        client.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT, ui._on_synchronization_conflict
        )
        client.events.subscribe(
            AppEvents.COLLABORATION_STATE_CHANGED, ui._on_collaboration_state_changed
        )
        self.ui = ui

    def notice(self) -> str:
        label = self.panel.plan_edit_notice_label
        return "" if label.isHidden() else label.text()


class _StaleWriteBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.boxes = []
        for target, value in (
            ("SynchronizationConflictDialog", self._dialog_type()),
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
            "A", user="alice", computer="PC-1", server_versions=True
        )
        self.b = self.model.add_client("B", user="bob", computer="PC-2")
        for client in (self.a, self.b):
            self.model.open(client)
        self.model.database.stale_conflicts_for = self.a.database_id
        self.takeoffs = self.model.database.live("takeoff")
        self.conditions = self.model.database.live("condition")
        self.ui = _Ui(self, self.a)

    def _dialog_type(self):
        created = self.conflict_dialogs = []

        class Dialog:
            def __init__(dialog, _icons, message, actions, _parent):
                created.append((message, actions))

            @staticmethod
            def selected_action():
                return None

        return Dialog

    def _close(self):
        self.assertEqual(self.model.close(), [])

    def rounds(self, until=None, count=_ROUNDS, skip=()):
        for _ in range(count):
            self.model.round(skip=skip)
            if until is not None and until():
                return True
        return until is None

    def edit(self, client, uid, x, *, version="local", lease=None):
        base = client.local_version("takeoff", uid) if version == "local" else version
        return client.submit(
            f"edit {uid}",
            (entity("takeoff", uid),),
            [("update", ("takeoff", uid), {"x": x}, base)],
            mutation_type=(
                CollaborationMutationType.PLAN_GEOMETRY
                if lease is not None
                else CollaborationMutationType.TAKEOFF_PROPERTIES
            ),
            use_lease=lease,
        )

    def remote_change(self, uid, x=REMOTE_X):
        """B saves a change A has not seen yet: A does not run meanwhile."""
        operation = self.edit(self.b, uid, x)
        self.assertTrue(
            self.rounds(lambda: bool(operation.results), skip=(self.a,)),
            "B's change did not commit",
        )
        self.assertEqual(
            operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        self.assertNotEqual(self.a.local_version("takeoff", uid), None)

    def try_select(self, uid):
        """Select unless this computer's own write on it is still running."""
        row = self.model.database.rows[("takeoff", uid)]
        refusals = len(self.a.refusals)
        self.a.select(
            entity("takeoff", uid),
            (entity("condition", row["condition"]), entity("page", row["page"])),
        )
        self.rounds(
            lambda: ("takeoff", uid) in self.a.leases or len(self.a.refusals) > refusals
        )
        return ("takeoff", uid) in self.a.leases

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

    def session_id(self, client):
        return client.coordinator._runtime(client.database_id).session.session_id

    def outcome(self, operation):
        return operation.results[-1].outcome_status if operation.results else None


class StaleWriteCatchUpTests(_StaleWriteBase):
    def test_only_the_stale_write_is_dropped_and_the_rest_run(self):
        selected, stale, fresh = self.takeoffs
        lease = self.select(selected)
        self.a.open_dialog("edit condition", (entity("condition", self.conditions[1]),))
        self.assertTrue(self.rounds(lambda: "edit condition" in self.a.dialogs))
        session = self.session_id(self.a)
        self.remote_change(stale)

        first = self.edit(self.a, stale, 7)
        second = self.edit(self.a, fresh, 8)
        third = self.edit(self.a, selected, 9, version=None, lease=lease)
        self.assertTrue(
            self.rounds(lambda: all(op.results for op in (first, second, third)))
        )

        self.assertEqual(self.outcome(first), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(second), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.outcome(third), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.model.database.rows[("takeoff", stale)]["x"], REMOTE_X)
        self.assertTrue(
            self.rounds(
                lambda: self.a.reconciliation.local[("takeoff", stale)]["x"] == REMOTE_X
            ),
            "the catch-up did not bring B's change in",
        )
        self.assertIn(("takeoff", selected), self.a.leases)
        self.assertIn("edit condition", self.a.dialogs)
        self.assertEqual(self.session_id(self.a), session)
        self.assertEqual(self.ui.reloads, [])
        self.assertEqual(self.ui.cancelled_saves, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.ui.notices.count(TAKEOFF_NOTICE), 1, self.ui.notices)
        self.assertEqual(self.ui.notice(), TAKEOFF_NOTICE)
        self.ui.panel._lock_refusal_notice_timer.timeout.emit()
        self.assertEqual(self.ui.notice(), "")
        self.a.close_dialog("edit condition")
        self.a.deselect_all()
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def test_the_catch_up_happens_before_the_next_queued_write(self):
        """The second write carries no version of its own: only a catch-up that
        ran before it can show that B changed its item too."""
        stale, other, _third = self.takeoffs
        self.remote_change(stale)
        self.remote_change(other, REMOTE_X + 1)
        first = self.edit(self.a, stale, 7)
        second = self.edit(self.a, other, 8, version=None)
        self.assertTrue(self.rounds(lambda: bool(second.results)))
        self.assertEqual(self.outcome(first), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(second), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(
            self.model.database.rows[("takeoff", other)]["x"], REMOTE_X + 1
        )
        self.assertEqual(self.ui.reloads, [])
        self.assertEqual(self.ui.notices.count(TAKEOFF_NOTICE), 1, self.ui.notices)
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_write_queued_behind_on_the_same_item_never_overwrites(self):
        """The second write carries no version of its own (as a write that
        reads the cache when it runs): after the catch-up it would pass and
        overwrite B's change, so it is dropped with the stale one."""
        stale, other, _third = self.takeoffs
        self.remote_change(stale)
        first = self.edit(self.a, stale, 7)
        third = self.edit(self.a, other, 9)
        second = self.edit(self.a, stale, 8, version=None)
        self.assertTrue(
            self.rounds(lambda: all(op.results for op in (first, second, third)))
        )
        self.assertEqual(self.outcome(first), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(second), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.outcome(third), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(self.model.database.rows[("takeoff", stale)]["x"], REMOTE_X)
        self.assertEqual(self.ui.notices.count(TAKEOFF_NOTICE), 1, self.ui.notices)
        later = self.edit(self.a, stale, 10)
        self.assertTrue(self.rounds(lambda: bool(later.results)))
        self.assertEqual(self.outcome(later), MutationOutcomeStatus.COMMITTED)
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_burst_of_stale_writes_says_it_once_and_never_reloads(self):
        stale = self.takeoffs[0]
        self.remote_change(stale)
        base = self.a.local_version("takeoff", stale)
        burst = [self.edit(self.a, stale, x, version=base) for x in range(5)]
        self.assertTrue(self.rounds(lambda: all(op.results for op in burst)))
        self.assertEqual(
            [self.outcome(op) for op in burst], [MutationOutcomeStatus.CONFLICT] * 5
        )
        self.assertEqual(self.ui.reloads, [])
        self.assertEqual(self.ui.notices.count(TAKEOFF_NOTICE), 1, self.ui.notices)
        self.assertEqual(self.boxes, [])
        self.assertTrue(self.model.settle())
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY)

    def test_a_catch_up_that_cannot_finish_falls_back_to_the_reload(self):
        stale, other, _third = self.takeoffs
        self.remote_change(stale)
        full_before = self.a.reconciliation.applied.count("full")
        with patch.object(coordinator_module, "STALE_WRITE_CATCH_UP_SECONDS", 0.0):
            first = self.edit(self.a, stale, 7)
            self.assertTrue(self.rounds(lambda: bool(first.results)))
            self.assertTrue(
                self.rounds(
                    lambda: self.a.reconciliation.applied.count("full") > full_before
                ),
                self.a.states[-6:],
            )
        self.assertEqual(self.outcome(first), MutationOutcomeStatus.CONFLICT)
        self.assertTrue(self.model.settle())
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.conflict_dialogs, [])
        self.assertEqual(self.a.reconciliation.local[("takeoff", stale)]["x"], REMOTE_X)
        later = self.edit(self.a, other, 3)
        self.assertTrue(self.rounds(lambda: bool(later.results)))
        self.assertEqual(self.outcome(later), MutationOutcomeStatus.COMMITTED)

    def test_a_catch_up_in_time_needs_no_reload(self):
        stale = self.takeoffs[0]
        self.remote_change(stale)
        full_before = self.a.reconciliation.applied.count("full")
        first = self.edit(self.a, stale, 7)
        self.assertTrue(self.rounds(lambda: bool(first.results)))
        self.assertTrue(self.model.settle())
        self.assertEqual(self.a.reconciliation.applied.count("full"), full_before)

    def test_a_requested_recovery_ends_the_catch_up_wait(self):
        runtime = self.a.runtime()
        with runtime.lock:
            runtime.recovery_requested = True
        try:
            self.assertFalse(
                self.a.coordinator._feed_caught_up(runtime, _LONG_WAIT_SECONDS)
            )
        finally:
            with runtime.lock:
                runtime.recovery_requested = False

    def test_a_stale_write_is_told_beside_a_more_important_status(self):
        stale = self.takeoffs[0]
        self.remote_change(stale)
        self.ui.panel.set_collaboration_state(
            SynchronizationState.RECONCILIATION_REQUIRED.value, ""
        )
        first = self.edit(self.a, stale, 7)
        self.assertTrue(self.rounds(lambda: bool(first.results)))
        self.assertEqual(self.ui.notices.count(TAKEOFF_NOTICE), 1)
        self.assertEqual(self.ui.notice(), TAKEOFF_NOTICE)
        self.assertEqual(self.conflict_dialogs, [])


class DraftConflictKeepsTheDialogTests(_StaleWriteBase):
    def test_a_draft_that_truly_conflicts_keeps_the_reload_dialog(self):
        stale = self.takeoffs[0]
        self.remote_change(stale)
        with patch.object(coordinator_module, "LEASE_CATCH_UP_SECONDS", 0.0):
            self.a.open_dialog("properties", (entity("takeoff", stale),))
            self.assertTrue(self.rounds(lambda: "properties" in self.a.dialogs))
        self.assertTrue(self.rounds(lambda: bool(self.conflict_dialogs)))
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.ui.notices.count(TAKEOFF_NOTICE), 0)

    def test_an_unrelated_open_editor_stays_open_without_a_dialog(self):
        stale = self.takeoffs[0]
        self.a.open_dialog("edit condition", (entity("condition", self.conditions[1]),))
        self.assertTrue(self.rounds(lambda: "edit condition" in self.a.dialogs))
        self.remote_change(stale)
        first = self.edit(self.a, stale, 7)
        self.assertTrue(self.rounds(lambda: bool(first.results)))
        self.rounds(count=5)
        self.assertEqual(self.conflict_dialogs, [])
        self.assertIn("edit condition", self.a.dialogs)
        self.assertEqual(self.ui.reloads, [])
        self.a.close_dialog("edit condition")


def _hunt_one(test, seed):
    """Random placements, edits, deletes, selections and stale refusals on A
    while B changes the same takeoffs. Returns the broken invariants."""
    submitted, selected = _hunt_actions(test, NonCryptographicRandom(seed))
    return _hunt_checks(test, submitted, selected)


def _hunt_actions(test, rng):
    submitted = []
    selected = None
    for _step in range(_HUNT_STEPS):
        uid = rng.choice(test.takeoffs)
        action = rng.choice(("remote", "stale", "edit", "select", "deselect"))
        if action in {"remote", "stale", "edit"} and uid == selected:
            continue
        if action == "remote":
            remote = test.edit(test.b, uid, rng.randrange(100, 200))
            test.rounds(lambda op=remote: bool(op.results), skip=(test.a,))
        elif action == "stale":
            submitted.append(
                ("stale", test.edit(test.a, uid, rng.randrange(1000), version=-1))
            )
        elif action == "edit":
            submitted.append(("edit", test.edit(test.a, uid, rng.randrange(1000))))
        elif action == "select" and selected is None:
            selected = uid if test.try_select(uid) else None
        elif action == "deselect" and selected is not None:
            test.a.deselect(("takeoff", selected))
            selected = None
    return submitted, selected


def _hunt_checks(test, submitted, selected):
    broken = []
    if not test.rounds(lambda: all(op.results for _kind, op in submitted)):
        broken.append("a write never finished")
    for kind, op in submitted:
        status = test.outcome(op)
        if len(op.results) != 1:
            broken.append(f"{kind} answered {len(op.results)} times")
        if kind == "stale" and status not in _STALE_ENDINGS:
            broken.append(f"stale write ended {status}")
        if status == MutationOutcomeStatus.CANCELLED_BEFORE_START:
            broken.append(f"{kind} write was cancelled")
    if selected is not None and ("takeoff", selected) not in test.a.leases:
        broken.append("the selection lock was lost")
    if test.ui.reloads:
        broken.append("a stale write reloaded")
    if test.boxes or test.conflict_dialogs:
        broken.append("a dialog opened")
    if any(
        test.outcome(op) == MutationOutcomeStatus.CONFLICT for _kind, op in submitted
    ) and (test.ui.notices.count(TAKEOFF_NOTICE) < 1):
        broken.append("no status message")
    test.a.deselect_all()
    if not test.model.settle():
        broken.append("did not settle")
    test.ui.panel._lock_refusal_notice_timer.timeout.emit()
    if test.ui.notice():
        broken.append("the status message stayed")
    broken.extend(convergence_violations(test.model))
    return broken


class StaleWriteHuntTests(_StaleWriteBase):
    def test_seeded_hunt(self):
        for seed in range(HUNT_SEEDS):
            for records in (
                self.ui.notices,
                self.ui.reloads,
                self.boxes,
                self.conflict_dialogs,
            ):
                records.clear()
            self.ui.panel._lock_refusal_notice_timer.timeout.emit()
            broken = _hunt_one(self, seed)
            self.assertEqual(broken, [], f"failing seed {seed}")


def _inject_feed_fault(model, rng):
    """A change-history reset or gap: the next poll asks for a full reload."""
    if rng.random() < _FEED_FAULT_SHARE / 2:
        model.database.epoch = f"model-epoch-{rng.randrange(1_000_000)}"
    elif rng.random() < _FEED_FAULT_SHARE:
        with model.database.guard:
            model.database.minimum_valid_version = model.database.version


def _final_answers(record):
    """A lost reply or a failed local projection answers first, then the
    recovery answers with the final result."""
    return sum(
        result.outcome_status not in _PROVISIONAL_ANSWERS for result in record.results
    )


def run_broad_sequence(seed):
    """The model's random placements, edits, deletes, reorders, selections and
    faults on two clients, every version refusal a stale write that publishes
    its conflict, plus injected feed resets and gaps."""
    rng = NonCryptographicRandom(seed)
    model = TwoSessionModel()
    violations = []
    try:
        model.seed_bid(3)
        clients = tuple(
            model.add_client(name, server_versions=True) for name in ("A", "B")
        )
        model.database.stale_conflicts_for = clients[0].database_id
        for client in clients:
            model.open(client)
        for index, name, choice, interleave in random_sequence(seed, _BROAD_LENGTH):
            perform(model, clients[index], name, choice)
            _inject_feed_fault(model, rng)
            for offset in range(interleave):
                clients[(choice + offset) % 2].step()
                clients[(choice + offset) % 2].pump()
        if not model.settle():
            violations.append("did not settle")
        for client in clients:
            client.deselect_all()
        model.settle()
        violations += convergence_violations(model)
        violations += residue_violations(model)
        for client in clients:
            violations += terminal_violations(client)
            violations += [
                f"{client.name}: {record.name} answered {len(record.results)} times"
                for record in client.operations.values()
                if not record.results or _final_answers(record) > 1
            ]
            if client.background_dialogs or client.user_dialogs:
                violations.append(f"{client.name}: a dialog opened")
    finally:
        violations += model.close()
    return violations


class BroadStaleWriteHuntTests(unittest.TestCase):
    def test_seeded_broad_hunt(self):
        for seed in range(BROAD_SEEDS):
            self.assertEqual(run_broad_sequence(seed), [], f"failing seed {seed}")


if __name__ == "__main__":
    unittest.main()
