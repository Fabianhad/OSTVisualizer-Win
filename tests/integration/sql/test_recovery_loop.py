"""The SQL recovery loop that ended in "Reload required" (2026-12-17).
Two sessions on one bid. B held takeoff 989; A selected it and was refused
five times; B's update then reached A as a remote batch that A could not show
("A remote SQL catch-up change requires a controlled database reload"). After
that reload A took the lock and moved the takeoff; the move committed, its view
update failed ("A change was saved to the database but could not be shown
here", revision -), and every reload then logged "A recovered SQL operation
result was malformed" with "a reload is already pending", until no automatic
reload was left and the status bar asked for a Reload that could not work:
only a restart cleared it.
Each client is a real SqlCollaborationCoordinator with its own session, user
and computer over one fake database (tests/helpers/sql/two_session_model.py);
no SQL Server, settings or files are involved. The assertion messages carry
A's state, status, queue, pending operations, journal, the lock rows and the
session ids at the failing step.
"""

import logging
import unittest
from collections import Counter

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
    SynchronizationState,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.sql_collaboration_coordinator import (
    CONTROLLED_RECOVERY_AUTOMATIC_RETRIES,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.shared import texts as shared_texts
from tests.helpers.sql.two_session_model import (
    TwoSessionModel,
    convergence_violations,
    describe,
    entity,
    perform,
    residue_violations,
    terminal_violations,
)

COORDINATOR_LOGGER = "ost_visualizer.application.services.sql_collaboration_coordinator"
_ROUNDS = 40
_REFUSED_ATTEMPTS = 5


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


def trace(client) -> str:
    """One line per client: what the report lists for every step."""
    runtime = client.runtime()
    if runtime is None:
        return f"{client.name}: no runtime"
    session = runtime.session.session_id[:8] if runtime.session else "-"
    pending = client.pending.for_database(client.database_id)
    return (
        f"{client.name}: state={client.state().value} "
        f"status={client.states[-1] if client.states else '-'} session={session} "
        f"queued={runtime.mutation_requests.qsize()} "
        f"pending={[entry.state.value for entry in pending]} "
        f"journal={len(client.journal.records)} "
        f"recovering={len(client.coordinator._uncertain_callbacks)} "
        f"requested={runtime.recovery_requested} "
        f"retries={runtime.recovery_retry_count}"
    )


class _RecoveryLoopBase(unittest.TestCase):
    users = (("A", "alice", "PC-1"), ("B", "bob", "PC-2"))

    def setUp(self):
        self.records = _Records()
        logger = logging.getLogger(COORDINATOR_LOGGER)
        logger.addHandler(self.records)
        self.addCleanup(logger.removeHandler, self.records)
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        self.model.seed_bid(takeoffs=2)
        self.a = self.model.add_client("A", user="alice", computer="PC-1")
        self.b = self.model.add_client("B", user="bob", computer="PC-2")
        for client in (self.a, self.b):
            self.model.open(client)
        self.takeoff = self.model.database.live("takeoff")[0]
        row = self.model.database.rows[("takeoff", self.takeoff)]
        self.resource = entity("takeoff", self.takeoff)
        self.identity = self.resource.lease_identity
        self.dependencies = (
            entity("condition", row["condition"]),
            entity("page", row["page"]),
        )
        self.sessions: dict[str, list[str]] = {}

    def _close(self):
        self.assertEqual(self.model.close(), [])

    def session_id(self, client) -> str:
        runtime = client.runtime()
        return runtime.session.session_id if runtime and runtime.session else ""

    def started_sessions(self, client) -> list[str]:
        """Every session the client started on the server, oldest first."""
        database = self.model.database
        with database.guard:
            return [
                session_id
                for session_id, identity in database.identities.items()
                if identity.user == client.user
            ]

    def state(self) -> str:
        return (
            f"locks={self.model.database.lock_rows()} "
            + " | ".join(trace(client) for client in (self.a, self.b))
            + f" | warnings={self.warnings()}"
        )

    def warnings(self) -> list[str]:
        return [record.getMessage() for record in self.records.records]

    def rounds(self, until=None, count=_ROUNDS, skip=()):
        for _ in range(count):
            self.model.round(skip=skip)
            if until is not None and until():
                return True
        return until is None

    def select(self, client):
        refusals = len(client.refusals)
        client.select(self.resource, self.dependencies)
        self.rounds(
            lambda: self.identity in client.leases or len(client.refusals) > refusals
        )

    def move(self, client, x):
        return client.submit(
            "move takeoff",
            (self.resource,),
            [("update", self.identity, {"x": x}, None)],
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            use_lease=client.leases[self.identity],
        )

    def assert_settled_and_clean(self):
        self.assertTrue(self.model.settle(), self.state())
        for client in (self.a, self.b):
            client.deselect_all()
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(convergence_violations(self.model), [], self.state())
        self.assertEqual(residue_violations(self.model), [], self.state())
        for client in (self.a, self.b):
            self.assertEqual(terminal_violations(client), [], self.state())
            self.assertEqual(client.background_dialogs, [], self.state())


class RefusedSelectionDoesNotForceAReloadTests(_RecoveryLoopBase):
    """Hypothesis 1: A's selection of 989 had no lock and no edit, yet B's
    update of 989 needed a controlled reload."""

    def refuse_a_five_times(self):
        self.select(self.b)
        self.assertIn(self.identity, self.b.leases, self.state())
        for _ in range(_REFUSED_ATTEMPTS):
            self.select(self.a)
        self.assertEqual(len(self.a.refusals), _REFUSED_ATTEMPTS, self.state())
        self.assertNotIn(self.identity, self.a.leases, self.state())
        self.assertEqual(self.a.drafts._drafts, {}, self.state())

    def b_moves_and_releases(self, x):
        operation = self.move(self.b, x)
        self.rounds(lambda: bool(operation.results), skip=(self.a,))
        self.assertEqual(
            operation.results[-1].outcome_status,
            MutationOutcomeStatus.COMMITTED,
            self.state(),
        )
        self.b.deselect(self.identity)
        self.rounds(lambda: self.identity not in self.model.database.lock_rows())

    def test_a_refused_selection_takes_the_remote_update_in_place(self):
        self.refuse_a_five_times()
        self.b_moves_and_releases(77)
        self.assertTrue(self.rounds(lambda: self.model.quiet(self.a)), self.state())
        self.assertEqual(self.a.reconciliation.local[self.identity]["x"], 77)
        self.assertEqual(len(self.started_sessions(self.a)), 1, self.state())
        self.assertEqual(self.warnings(), [])

    def test_a_selection_waiting_for_its_lock_never_forces_a_reload(self):
        """The click that asks for the lock lands between A's poll of B's
        update and its projection on the UI thread: the selection has a
        draft that holds no lock and no edit."""
        self.refuse_a_five_times()
        operation = self.move(self.b, 77)
        self.rounds(lambda: bool(operation.results), skip=(self.a,))
        self.b.deselect(self.identity)
        self.rounds(
            lambda: self.identity not in self.model.database.lock_rows(),
            skip=(self.a,),
        )
        session = self.session_id(self.a)
        self.model.tick()
        self.a.step()  # A's worker polls B's update; the UI has not run it yet
        self.a.select(self.resource, self.dependencies)
        self.a.pump()  # the update projects while the lock request waits
        self.assertTrue(
            self.rounds(
                lambda: self.identity in self.a.leases and self.model.quiet(self.a)
            ),
            self.state(),
        )
        self.assertEqual(self.a.reconciliation.local[self.identity]["x"], 77)
        self.assertEqual(self.session_id(self.a), session, self.state())
        self.assertNotIn(
            SynchronizationState.RECONCILIATION_REQUIRED.value,
            [state for state, _message in self.a.states],
            self.state(),
        )
        self.assertEqual(self.a.user_dialogs, [], self.state())
        self.assertEqual(self.warnings(), [], self.state())
        self.assert_settled_and_clean()

    def test_a_selection_granted_before_the_update_arrives_takes_it_in_place(self):
        """The worker grants the lock before it polls, so the click after B's
        release gets the lock and only then sees B's move: a selection holds no
        uncommitted value, the move applies in place and the next move of the
        selection still saves."""
        self.refuse_a_five_times()
        operation = self.move(self.b, 77)
        self.rounds(lambda: bool(operation.results), skip=(self.a,))
        self.b.deselect(self.identity)
        self.rounds(
            lambda: self.identity not in self.model.database.lock_rows(),
            skip=(self.a,),
        )
        session = self.session_id(self.a)
        self.a.select(self.resource, self.dependencies)
        self.model.tick()
        self.a.step()  # lock granted, then B's move polled, in one iteration
        self.a.pump()
        self.assertTrue(
            self.rounds(
                lambda: self.identity in self.a.leases and self.model.quiet(self.a)
            ),
            self.state(),
        )
        self.assertEqual(self.a.reconciliation.local[self.identity]["x"], 77)
        self.assertEqual(self.session_id(self.a), session, self.state())
        self.assertNotIn(
            SynchronizationState.CONFLICTED.value,
            [state for state, _message in self.a.states],
            self.state(),
        )
        moved = self.move(self.a, 88)
        self.rounds(lambda: bool(moved.results))
        self.assertEqual(
            moved.results[-1].outcome_status,
            MutationOutcomeStatus.COMMITTED,
            self.state(),
        )
        self.assertEqual(self.warnings(), [], self.state())
        self.assert_settled_and_clean()

    def test_an_open_dialog_still_conflicts_with_an_earlier_update(self):
        """A dialog shows values read before the update, so the same order
        still conflicts it: only a selection takes the update in place."""
        self.refuse_a_five_times()
        operation = self.move(self.b, 77)
        self.rounds(lambda: bool(operation.results), skip=(self.a,))
        self.b.deselect(self.identity)
        self.rounds(
            lambda: self.identity not in self.model.database.lock_rows(),
            skip=(self.a,),
        )
        self.a.open_dialog("takeoff properties", (self.resource,))
        self.model.tick()
        self.a.step()
        self.a.pump()
        self.rounds(lambda: self.model.quiet(self.a))
        self.assertIn(
            SynchronizationState.CONFLICTED.value,
            [state for state, _message in self.a.states],
            self.state(),
        )


class RefusedDragLeavesNothingToReplayTests(_RecoveryLoopBase):
    """Hypothesis 2: a refused move left a queued or saved operation that a
    later session replayed. A refused write is answered at once and leaves
    nothing queued, pending or journaled, so no reload can replay it."""

    def test_refused_moves_are_answered_and_never_replayed(self):
        self.select(self.b)
        self.assertIn(self.identity, self.b.leases, self.state())
        refused = []
        for x in range(_REFUSED_ATTEMPTS):
            operation = self.a.submit(
                "drag without the lock",
                (self.resource,),
                [("update", self.identity, {"x": 900 + x}, None)],
                mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            )
            self.rounds(lambda operation=operation: bool(operation.results))
            refused.append(operation)
        for operation in refused:
            self.assertEqual(len(operation.results), 1, self.state())
            self.assertIn(
                operation.results[0].outcome_status,
                {
                    MutationOutcomeStatus.CONFLICT,
                    MutationOutcomeStatus.REJECTED,
                    MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                },
                self.state(),
            )
            self.assertNotIn(operation.operation_id, self.model.database.markers)
        self.assertEqual(self.a.pending.for_database(self.a.database_id), ())
        self.assertEqual(self.a.journal.records, {}, self.state())
        self.assertEqual(self.a.runtime().mutation_requests.qsize(), 0)
        # B saves and lets go; A reloads; nothing of A's drags comes back.
        operation = self.move(self.b, 5)
        self.rounds(lambda: bool(operation.results))
        self.b.deselect(self.identity)
        self.a.reconciliation.fail_next.append(("remote", "refuse"))
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(len(self.started_sessions(self.a)), 2, self.state())
        self.assertEqual(self.model.database.rows[self.identity]["x"], 5)
        self.assertEqual(self.a.reconciliation.local[self.identity]["x"], 5)
        for operation in refused:
            self.assertEqual(len(operation.results), 1, self.state())
            self.assertNotIn(
                operation.operation_id, self.model.database.commit_attempts
            )
        self.assert_settled_and_clean()


class CommittedMoveRecoveryTests(_RecoveryLoopBase):
    """Hypotheses 3 and 4: the committed move whose view update failed, and
    the recovered result every reload could not read."""

    def a_moves_with_a_failed_view_update(self, x, *, stored_result_fault=None):
        self.select(self.a)
        self.assertIn(self.identity, self.a.leases, self.state())
        self.a.reconciliation.fail_next.append(("local", "surface"))
        self.a.next_fault = stored_result_fault
        operation = self.move(self.a, x)
        self.sessions["move"] = [self.session_id(self.a)]
        return operation

    def test_a_committed_move_recovers_with_one_reload(self):
        operation = self.a_moves_with_a_failed_view_update(42)
        self.assertTrue(self.model.settle(), self.state())
        statuses = [result.outcome_status for result in operation.results]
        self.assertEqual(statuses[-1], MutationOutcomeStatus.COMMITTED, self.state())
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY, self.state())
        self.assertEqual(self.a.reconciliation.local[self.identity]["x"], 42)
        self.assertEqual(len(self.started_sessions(self.a)), 2, self.state())
        self.assertNotIn(
            SynchronizationState.RECONCILIATION_REQUIRED.value,
            [state for state, _message in self.a.states[-3:]],
            self.state(),
        )
        self.assert_settled_and_clean()

    def test_the_failed_view_update_is_logged_once_with_its_revision(self):
        operation = self.a_moves_with_a_failed_view_update(42)
        self.assertTrue(self.model.settle(), self.state())
        warnings = self.warnings()
        self.assertEqual(len(warnings), 1, self.state())
        revision = self.model.database.markers[operation.operation_id]["version"]
        self.assertIn("(local completion)", warnings[0])
        self.assertIn(f"revision {revision},", warnings[0])
        self.assertIn(
            f"operation {operation.operation_id} (plan_geometry)", warnings[0]
        )
        self.assertIn("an automatic reload was started", warnings[0])

    def test_the_move_commits_under_the_session_that_asked_for_it(self):
        operation = self.a_moves_with_a_failed_view_update(42)
        self.assertTrue(self.model.settle(), self.state())
        sources = {
            change.source_session_id
            for change in self.model.database.changes
            if change.transaction_id == operation.operation_id
        }
        self.assertEqual(sources, set(self.sessions["move"]), self.state())
        old_session = self.started_sessions(self.a)[0]
        server = self.model.database.server
        self.assertTrue(server.sessions[old_session]["disconnected"], self.state())
        self.assertNotIn(
            old_session,
            {lock["owner"] for lock in server.locks.values()},
            self.state(),
        )

    def test_an_unreadable_recovered_result_is_quarantined_not_retried(self):
        operation = self.a_moves_with_a_failed_view_update(
            42, stored_result_fault="malformed_result"
        )
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY, self.state())
        self.assertEqual(len(self.started_sessions(self.a)), 2, self.state())
        self.assertEqual(self.a.reconciliation.local[self.identity]["x"], 42)
        quarantined = [w for w in self.warnings() if "quarantined" in w]
        self.assertEqual(len(quarantined), 1, self.state())
        self.assertIn(operation.operation_id, quarantined[0])
        self.assertIn("plan_geometry", quarantined[0])
        self.assertNotIn("unexpected", " ".join(self.warnings()))
        self.assertFalse(
            [w for w in self.warnings() if "a reload is already pending" in w],
            self.state(),
        )
        self.assertIn(
            "A saved change could not be confirmed. The view is reloading from "
            "the database.",
            [message for _state, message in self.a.states],
            self.state(),
        )
        self.assert_settled_and_clean()


class ReloadAlwaysWorksTests(_RecoveryLoopBase):
    """Hypothesis 6: after the automatic reloads are used up, Reload leaves
    the state without a restart."""

    def test_reload_after_the_automatic_reloads_returns_to_healthy(self):
        self.select(self.a)
        operation = self.move(self.a, 42)
        self.a.reconciliation.fail_next.extend(
            [("local", "surface")] + [("full", "refuse")] * 4
        )
        self.model.settle(rounds=60)
        self.assertEqual(
            self.a.state(), SynchronizationState.RECONCILIATION_REQUIRED, self.state()
        )
        self.a.events.publish(
            AppEvents.DATABASE_REFRESHED, file_path=self.a.database_id
        )
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY, self.state())
        self.assertEqual(
            operation.results[-1].outcome_status,
            MutationOutcomeStatus.COMMITTED,
            self.state(),
        )
        self.assert_settled_and_clean()


# ------------------------------------------------- seeded interleavings -----
RECOVERY_OPERATIONS = (
    ("select", 10),
    ("deselect", 6),
    ("move_selected", 10),
    ("edit_takeoff", 4),
    ("delete_takeoffs", 2),
    ("create_takeoff", 4),
    ("catch_up_race", 8),
    ("fault_view", 6),
    ("fault_malformed_result", 5),
    ("fault_projection", 4),
    ("reload", 3),
    ("wait", 6),
)
_RECOVERY_NAMES = tuple(name for name, _weight in RECOVERY_OPERATIONS)
_RECOVERY_WEIGHTS = tuple(weight for _name, weight in RECOVERY_OPERATIONS)
_SUITE_SEEDS = range(40)
_ALREADY_PENDING = (
    shared_texts.SQL_COLLABORATION_COORDINATOR_LOG_A_RELOAD_IS_ALREADY_PENDING
)
_RELOAD_STARTED = shared_texts.SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOADING_THE_LATEST_CHANGES_FROM_THE_DATABASE
_QUARANTINED = (
    shared_texts.SQL_COLLABORATION_COORDINATOR_LOG_SQL_OPERATION_WAS_QUARANTINED.split(
        "{kind}) "
    )[1].split(":")[0]
)
_SHOWN_TEXTS = frozenset(
    value for value in vars(shared_texts).values() if isinstance(value, str)
)


def recovery_sequence(seed: int, length: int = 14) -> list[tuple]:
    """A reproducible list of (client index, operation, choice, interleave)."""
    rng = NonCryptographicRandom(seed)
    return [
        (
            rng.randrange(2),
            rng.choices(_RECOVERY_NAMES, _RECOVERY_WEIGHTS)[0],
            rng.randrange(1_000_000),
            rng.randrange(4),
        )
        for _ in range(length)
    ]


def _perform_recovery_step(model, client, other, name, choice) -> None:
    takeoffs = client.local_uids("takeoff")
    if name == "catch_up_race":
        # The other session changes the takeoff, this session's worker polls
        # the change, then the click that asks for the lock lands before the
        # UI thread projects it.
        uid = takeoffs[choice % len(takeoffs)] if takeoffs else None
        if uid is None or ("takeoff", uid) in client.leases:
            return
        if ("takeoff", uid) not in other.leases:
            change = other.submit(
                "edit takeoff",
                (entity("takeoff", uid),),
                [
                    (
                        "update",
                        ("takeoff", uid),
                        {"x": choice % 89},
                        other.local_version("takeoff", uid),
                    )
                ],
                mutation_type=CollaborationMutationType.TAKEOFF_PROPERTIES,
            )
            for _ in range(_ROUNDS):
                if change.results:
                    break
                model.round(skip=(client,))
        model.tick()
        client.step()
        client.select(entity("takeoff", uid))
        client.pump()
    elif name == "fault_view":
        client.reconciliation.fail_next.append(
            (("local", "remote")[choice % 2], "surface")
        )
    elif name == "fault_malformed_result":
        client.next_fault = "malformed_result"
        client.reconciliation.fail_next.append(("local", "surface"))
    else:
        perform(model, client, name, choice)


def _reconnects(client) -> int:
    """How many reloads the client started, automatic or asked for: each start
    shows this status once (a scheduled retry first shows another one)."""
    return sum(
        state == SynchronizationState.CONNECTING.value and message == _RELOAD_STARTED
        for state, message in client.states
    )


def _dead_session_locks(model) -> list[str]:
    server = model.database.server
    with server.guard:
        return [
            f"lock {key} held by a closed session"
            for key, lock in server._live_locks().items()
            if server.sessions.get(lock["owner"], {}).get("disconnected", True)
        ]


def _accounting_violations(sequence, clients, warnings, allowed_reloads) -> list[str]:
    """Reloads, quarantines and WARNINGs counted against what the sequence
    injected or asked for."""
    violations: list[str] = []
    # The same failure arriving again while its reload is pending logs
    # once; separate incidents may log the same words.
    violations.extend(
        f"WARNING logged {count} times: {text}"
        for text, count in Counter(warnings).items()
        if count > 1 and _ALREADY_PENDING in text
    )
    # Every reload the app starts by itself answers one injected failure:
    # a catch-up race, a refusal or a recovered result never adds one, and
    # a failure never comes back after its reload.
    faults = sum(name.startswith("fault_") for _c, name, _x, _i in sequence)
    asked = sum(name == "reload" for _c, name, _x, _i in sequence)
    reloads = sum(_reconnects(client) for client in clients)
    asked += allowed_reloads
    if reloads > faults + asked:
        violations.append(
            f"{reloads} reloads for {faults} injected failures and {asked} asked for"
        )
    unreadable = sum(name == "fault_malformed_result" for _c, name, _x, _i in sequence)
    quarantined = [text for text in warnings if _QUARANTINED in text]
    if len(quarantined) > unreadable:
        violations.append(
            f"{len(quarantined)} quarantined for {unreadable} unreadable results"
        )
    for client in clients:
        for operation_id in client.operations:
            named = sum(operation_id in text for text in warnings)
            if named > 1 + CONTROLLED_RECOVERY_AUTOMATIC_RETRIES:
                violations.append(f"operation {operation_id} failed {named} times")
    return violations


def run_recovery_sequence(sequence) -> list[str]:
    """Replay a sequence on a fresh model; return the violations found."""
    records = _Records()
    logger = logging.getLogger(COORDINATOR_LOGGER)
    logger.addHandler(records)
    model = TwoSessionModel()
    violations: list[str] = []
    try:
        model.seed_bid(3)
        clients = (
            model.add_client("A", user="alice", computer="PC-1"),
            model.add_client("B", user="bob", computer="PC-2"),
        )
        deleted_conflicts: list[str] = []

        def on_conflict(*, resource_type, resource_id, **_details):
            # A selection whose item another session deleted conflicts, and
            # the person answers the dialog with Reload.
            if resource_id not in model.database.live(resource_type):
                deleted_conflicts.append(f"{resource_type}:{resource_id}")

        for client in clients:
            model.open(client)
            client.events.subscribe(AppEvents.SYNCHRONIZATION_CONFLICT, on_conflict)
        for client_index, name, choice, interleave in sequence:
            _perform_recovery_step(
                model, clients[client_index], clients[1 - client_index], name, choice
            )
            for offset in range(interleave):
                target = clients[(choice + offset) % 2]
                target.step()
                if (choice >> offset) & 1:
                    target.pump()
        final_reloads = 0
        if not model.settle():
            final_reloads = len(clients)
            for client in clients:
                if model.quiet(client):
                    continue
                if client.state() != SynchronizationState.RECONCILIATION_REQUIRED:
                    violations.append(f"no Reload offered: {describe(client)}")
            for client in clients:
                client.events.publish(
                    AppEvents.DATABASE_REFRESHED, file_path=client.database_id
                )
            if not model.settle():
                violations.extend(
                    f"STUCK after Reload: {describe(client)}"
                    for client in clients
                    if not model.quiet(client)
                )
        for client in clients:
            client.deselect_all()
        model.settle()
        violations += convergence_violations(model)
        violations += residue_violations(model)
        violations += _dead_session_locks(model)
        for client in clients:
            violations += terminal_violations(client)
            if client.background_dialogs:
                violations.append(
                    f"{client.name}: background dialogs {client.background_dialogs}"
                )
            runtime = client.runtime()
            if runtime.recovery_retry_count > CONTROLLED_RECOVERY_AUTOMATIC_RETRIES:
                violations.append(
                    f"{client.name}: {runtime.recovery_retry_count} retries"
                )
            violations.extend(
                f"{client.name}: status shows text that is not a user text: {message!r}"
                for _state, message in client.states
                if message and message not in _SHOWN_TEXTS
            )
        violations += _accounting_violations(
            sequence,
            clients,
            [record.getMessage() for record in records.records],
            final_reloads + len(deleted_conflicts),
        )
    finally:
        logger.removeHandler(records)
        violations += model.close()
    return violations


class RecoveryHuntTests(unittest.TestCase):
    """Seeded interleavings of refusals, catch-up changes, reloads, committed
    results and recovered operations with injected view failures and
    unreadable saved results. The suite runs the first seeds; a wider hunt
    calls run_recovery_sequence directly. A failing seed is printed with its
    sequence, which is then minimized into a regression test."""

    def test_every_seed_ends_healthy_or_offers_a_reload_that_works(self):
        for seed in _SUITE_SEEDS:
            sequence = recovery_sequence(seed)
            with self.subTest(seed=seed):
                violations = run_recovery_sequence(sequence)
                self.assertEqual(violations, [], f"seed {seed}: {sequence}")


if __name__ == "__main__":
    unittest.main()
