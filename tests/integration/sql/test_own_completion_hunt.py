"""The user's own plan change completing while the plan is busy (2026-12-17),
on the two-session model: each client is a real SqlCollaborationCoordinator
whose main plan is the real ViewerSyncCoordinator and projection pipeline over
a fake plan (tests/helpers/sql/model_plan_surface.py). A move completed while
the plan was in an edit; the plan refused to show it although it already did,
the coordinator logged "SQL changes could not be shown (local completion)"
and reloaded, and the reload dropped the lock of the item still selected.
"""

import logging
import unittest
from collections import Counter
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
    SynchronizationState,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.shared import texts as shared_texts
from tests.helpers.sql.model_plan_surface import (
    OTHER_PAGE,
    PLAN_PAGE,
    ModelDetachedSurface,
    ModelPlan,
    ModelPlanSurface,
)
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
_RELOAD_STARTED = shared_texts.SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOADING_THE_LATEST_CHANGES_FROM_THE_DATABASE
_ALREADY_PENDING = (
    shared_texts.SQL_COLLABORATION_COORDINATOR_LOG_A_RELOAD_IS_ALREADY_PENDING
)
_EDIT_IN_PROGRESS = "cause edit-in-progress"


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


def reloads(client) -> int:
    return sum(
        state == SynchronizationState.CONNECTING.value and message == _RELOAD_STARTED
        for state, message in client.states
    )


class _World:
    """Two clients on one bid, each with its main plan, and the log."""

    def __init__(self, *, retry_limit: int = 1000, takeoffs: int = 3) -> None:
        self.records = _Records()
        self.logger = logging.getLogger(COORDINATOR_LOGGER)
        self.logger.addHandler(self.records)
        self.model = TwoSessionModel()
        self.model.seed_bid(takeoffs)
        self.clients = (
            self.model.add_client("A", user="alice", computer="PC-1"),
            self.model.add_client("B", user="bob", computer="PC-2"),
        )
        self.surfaces = {}
        self.detached = {}
        self.lost = {client.name: [] for client in self.clients}
        for client in self.clients:
            self.surfaces[client.name] = ModelPlanSurface(
                client, retry_limit=retry_limit
            )
            self.detached[client.name] = ModelDetachedSurface(
                client, self.surfaces[client.name], retry_limit=retry_limit
            )
            client.events.subscribe(
                AppEvents.EDIT_LEASE_LOST,
                lambda loss=None, name=client.name, **_payload: self.lost[name].append(
                    loss.reason
                ),
            )
            self.model.open(client)

    def warnings(self) -> list[str]:
        return [record.getMessage() for record in self.records.records]

    def rounds(self, until=None, count=_ROUNDS) -> bool:
        for _ in range(count):
            self.model.round()
            if until is not None and until():
                return True
        return until is None

    def select(self, client, uid: str) -> bool:
        row = self.model.database.rows[("takeoff", uid)]
        client.select(
            entity("takeoff", uid),
            (entity("condition", row["condition"]), entity("page", row["page"])),
        )
        return self.rounds(lambda: ("takeoff", uid) in client.leases)

    def move(self, client, uid: str, x: int):
        identity = ("takeoff", uid)
        operation = client.submit(
            "move takeoff",
            (entity("takeoff", uid),),
            [("update", identity, {"x": x}, None)],
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            use_lease=client.leases[identity],
        )
        self.surfaces[client.name].preview(identity, {"x": x}, operation)
        return operation

    def select_annotation(self, client, uid: str) -> bool:
        """Select an annotation in the detached window."""
        row = self.model.database.rows[("annotation", uid)]
        client.select(
            entity("annotation", uid),
            (entity("page", row["page"]),),
            owning_surface="detached-plan",
        )
        return self.rounds(lambda: ("annotation", uid) in client.leases)

    def detached_move(self, client, uid: str, x: int):
        identity = ("annotation", uid)
        operation = client.submit(
            "move annotation",
            (entity("annotation", uid),),
            [("update", identity, {"x": x}, None)],
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            use_lease=client.leases[identity],
        )
        self.detached[client.name].preview(identity, {"x": x}, operation)
        return operation

    def close(self) -> list[str]:
        for surface in (*self.surfaces.values(), *self.detached.values()):
            surface.close()
        self.logger.removeHandler(self.records)
        return self.model.close()


class OwnCompletionOnTheModelTests(unittest.TestCase):
    def world(self, **options) -> _World:
        world = _World(**options)
        self.addCleanup(lambda: self.assertEqual(world.close(), []))
        return world

    def describe(self, world) -> str:
        return " | ".join(describe(client) for client in world.clients) + (
            f" | warnings={world.warnings()}"
        )

    def test_own_move_completing_during_an_edit_needs_no_reload(self):
        # Failed first: one "local completion" WARNING, a reload, and the
        # lock of the still-selected takeoff lost with "trust-lost".
        world = self.world()
        a = world.clients[0]
        uid = world.model.database.live("takeoff")[0]
        self.assertTrue(world.select(a, uid))
        operation = world.move(a, uid, 41)
        world.surfaces["A"].plan.editing = True
        self.assertTrue(
            world.rounds(lambda: bool(operation.results)), self.describe(world)
        )
        self.assertEqual(
            [result.outcome_status for result in operation.results],
            [MutationOutcomeStatus.COMMITTED],
        )
        self.assertEqual(world.warnings(), [])
        self.assertEqual((reloads(a), world.lost["A"]), (0, []))
        self.assertIn(("takeoff", uid), a.leases)
        world.surfaces["A"].plan.editing = False
        self.assertTrue(world.model.settle(), self.describe(world))
        surface = world.surfaces["A"]
        self.assertEqual(surface.plan.shown, surface.expected())
        self.assertFalse(surface.held())

    def test_two_quick_moves_complete_without_a_reload(self):
        # Failed first: the first move's projection was superseded by the
        # second one's and reported that it could not be shown.
        world = self.world()
        a = world.clients[0]
        uid = world.model.database.live("takeoff")[0]
        self.assertTrue(world.select(a, uid))
        first = world.move(a, uid, 11)
        second = world.move(a, uid, 12)
        self.assertTrue(world.model.settle(), self.describe(world))
        for operation in (first, second):
            self.assertEqual(
                operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
            )
        self.assertEqual((world.warnings(), reloads(a)), ([], 0))
        surface = world.surfaces["A"]
        self.assertEqual(surface.plan.shown, surface.expected())

    def test_two_quick_moves_never_show_the_older_save(self):
        # 2026-12-17: the first save's projection showed its geometry over the
        # second move's preview until the second save returned.
        for keep in (True, False):
            with self.subTest(rule=keep):
                world = self.world()
                a = world.clients[0]
                surface = world.surfaces["A"]
                surface.plan.keep_newer_local_edits = keep
                uid = world.model.database.live("takeoff")[0]
                self.assertTrue(world.select(a, uid))
                first = world.move(a, uid, 11)
                second = world.move(a, uid, 12)
                shown = []
                while not second.results:
                    world.rounds(count=1)
                    shown.append(dict(surface.plan.shown[("takeoff", uid)].fields)["x"])
                self.assertTrue(world.model.settle(), self.describe(world))
                self.assertEqual(
                    [op.results[-1].outcome_status for op in (first, second)],
                    [MutationOutcomeStatus.COMMITTED] * 2,
                )
                self.assertEqual((world.warnings(), reloads(a)), ([], 0))
                self.assertEqual(surface.plan.shown, surface.expected())
                if keep:
                    self.assertEqual(set(shown), {12})
                    self.assertEqual(surface.plan.regressions, [])
                else:
                    # Without the rule the model sees the flicker the app had.
                    self.assertIn(11, shown)
                    self.assertNotEqual(surface.plan.regressions, [])

    def test_a_drag_held_across_the_first_save_ends_on_the_newest_move(self):
        world = self.world()
        a = world.clients[0]
        surface = world.surfaces["A"]
        uid = world.model.database.live("takeoff")[1]
        self.assertTrue(world.select(a, uid))
        first = world.move(a, uid, 21)
        surface.plan.editing = True
        world.rounds(lambda: bool(first.results))
        surface.plan.editing = False
        world.move(a, uid, 22)
        self.assertTrue(world.model.settle(), self.describe(world))
        _drain_retries(world)
        self.assertEqual(dict(surface.plan.shown[("takeoff", uid)].fields)["x"], 22)
        self.assertEqual(surface.plan.shown, surface.expected())
        self.assertEqual(surface.plan.regressions, [])
        self.assertEqual((world.warnings(), reloads(a)), ([], 0))

    def test_a_remote_change_during_an_edit_is_shown_when_the_edit_ends(self):
        world = self.world()
        a, b = world.clients
        uid = world.model.database.live("takeoff")[2]
        world.surfaces["A"].plan.editing = True
        perform(world.model, b, "edit_takeoff", 50)
        world.rounds(count=10)
        surface = world.surfaces["A"]
        self.assertTrue(surface.held(), self.describe(world))
        self.assertNotEqual(surface.plan.shown, surface.expected())
        surface.plan.editing = False
        self.assertTrue(world.model.settle(), self.describe(world))
        self.assertEqual(surface.plan.shown, surface.expected())
        self.assertEqual((world.warnings(), reloads(a)), ([], 0))
        self.assertIn(("takeoff", uid), a.reconciliation.local)

    def test_an_edit_that_never_ends_reloads_once_and_names_the_edit(self):
        world = self.world(retry_limit=5)
        a, b = world.clients
        world.surfaces["A"].plan.editing = True
        perform(world.model, b, "edit_takeoff", 50)
        world.rounds(count=20)
        warnings = world.warnings()
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn(_EDIT_IN_PROGRESS, warnings[0])
        self.assertIn("(remote batch)", warnings[0])
        self.assertEqual(reloads(a), 1)
        world.surfaces["A"].plan.editing = False
        self.assertTrue(world.model.settle(), self.describe(world))
        self.assertEqual(a.state(), SynchronizationState.HEALTHY)

    def test_two_quick_detached_moves_never_show_the_older_save(self):
        # 2026-12-17: the detached window kept a plain pending set; the first
        # save's projection showed its geometry over the second move.
        for keep in (True, False):
            with self.subTest(rule=keep):
                world = self.world()
                a = world.clients[0]
                detached = world.detached["A"]
                detached.plan.keep_newer_local_edits = keep
                uid = world.model.database.live("annotation")[0]
                key = ("annotation", uid)
                self.assertTrue(world.select_annotation(a, uid))
                first = world.detached_move(a, uid, 11)
                second = world.detached_move(a, uid, 12)
                shown, main_shown = [], []
                while not second.results:
                    world.rounds(count=1)
                    shown.append(dict(detached.plan.shown[key].fields).get("x"))
                    main_shown.append(
                        dict(world.surfaces["A"].plan.shown[key].fields).get("x")
                    )
                self.assertTrue(world.model.settle(), self.describe(world))
                self.assertEqual(
                    [op.results[-1].outcome_status for op in (first, second)],
                    [MutationOutcomeStatus.COMMITTED] * 2,
                )
                self.assertEqual((world.warnings(), reloads(a)), ([], 0))
                self.assertEqual(detached.plan.shown, detached.expected())
                self.assertEqual(detached.plan.pending, set())
                self.assertEqual(dict(detached.plan.shown[key].fields)["x"], 12)
                main = [x for x in main_shown if x is not None]
                self.assertEqual(main, sorted(main))
                if keep:
                    self.assertEqual(set(shown), {12})
                    self.assertEqual(detached.plan.regressions, [])
                else:
                    self.assertIn(11, shown)
                    self.assertNotEqual(detached.plan.regressions, [])

    def test_a_detached_edit_held_across_the_first_save_ends_on_the_newest(self):
        world = self.world()
        a = world.clients[0]
        detached = world.detached["A"]
        uid = world.model.database.live("annotation")[0]
        self.assertTrue(world.select_annotation(a, uid))
        first = world.detached_move(a, uid, 21)
        detached.plan.editing = True
        world.rounds(lambda: bool(first.results))
        detached.plan.editing = False
        world.detached_move(a, uid, 22)
        self.assertTrue(world.model.settle(), self.describe(world))
        _drain_retries(world)
        self.assertEqual(dict(detached.plan.shown[("annotation", uid)].fields)["x"], 22)
        self.assertEqual(detached.plan.shown, detached.expected())
        self.assertEqual(detached.plan.regressions, [])
        self.assertEqual((world.warnings(), reloads(a)), ([], 0))

    def test_closing_the_detached_window_mid_save_finishes_quietly(self):
        world = self.world()
        a = world.clients[0]
        uid = world.model.database.live("annotation")[0]
        self.assertTrue(world.select_annotation(a, uid))
        first = world.detached_move(a, uid, 31)
        second = world.detached_move(a, uid, 32)
        world.detached["A"].close_window()
        self.assertTrue(world.model.settle(), self.describe(world))
        self.assertEqual(
            [op.results[-1].outcome_status for op in (first, second)],
            [MutationOutcomeStatus.COMMITTED] * 2,
        )
        self.assertEqual((world.warnings(), reloads(a)), ([], 0))
        surface = world.surfaces["A"]
        self.assertEqual(surface.plan.shown, surface.expected())

    def test_a_page_switch_while_the_move_completes(self):
        world = self.world()
        a = world.clients[0]
        uid = world.model.database.live("takeoff")[0]
        self.assertTrue(world.select(a, uid))
        operation = world.move(a, uid, 23)
        world.surfaces["A"].switch_page(OTHER_PAGE)
        self.assertTrue(world.model.settle(), self.describe(world))
        self.assertEqual(
            operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual((world.warnings(), reloads(a)), ([], 0))
        world.surfaces["A"].switch_page(PLAN_PAGE)
        surface = world.surfaces["A"]
        self.assertEqual(surface.plan.shown, surface.expected())


# ------------------------------------------------- seeded interleavings -----
HUNT_OPERATIONS = (
    ("select", 8),
    ("deselect", 3),
    ("move", 12),
    ("quick_moves", 6),
    ("detached_select", 4),
    ("detached_quick_moves", 6),
    ("detached_edit", 3),
    ("detached_close", 1),
    ("undo", 4),
    ("begin_edit", 6),
    ("end_edit", 5),
    ("page_switch", 3),
    ("local_refresh", 3),
    ("remote_edit", 6),
    ("fault_view", 2),
    ("fault_apply", 2),
    ("reload", 1),
    ("wait", 5),
)
_HUNT_NAMES = tuple(name for name, _weight in HUNT_OPERATIONS)
_HUNT_WEIGHTS = tuple(weight for _name, weight in HUNT_OPERATIONS)
_SUITE_SEEDS = range(30)
_FAULTS = frozenset({"fault_view", "fault_apply"})


def hunt_sequence(seed: int, length: int = 14) -> list[tuple]:
    """A reproducible list of (client index, operation, choice, interleave)."""
    rng = NonCryptographicRandom(seed)
    return [
        (
            rng.randrange(2),
            rng.choices(_HUNT_NAMES, _HUNT_WEIGHTS)[0],
            rng.randrange(1_000_000),
            rng.randrange(4),
        )
        for _ in range(length)
    ]


def _perform_hunt_step(world, client, other, name, choice) -> None:
    surface = world.surfaces[client.name]
    leased = sorted(uid for kind, uid in client.leases if kind == "takeoff")
    if name in {"move", "undo"}:
        if not leased:
            return
        uid = leased[choice % len(leased)]
        shown = surface.plan.shown.get(("takeoff", uid))
        x = choice % 100
        if name == "undo" and shown is not None:
            x = dict(shown.fields).get("x", x)
        world.move(client, uid, x)
    elif name == "quick_moves":
        if not leased:
            return
        uid = leased[choice % len(leased)]
        world.move(client, uid, choice % 100)
        if choice & 1:
            client.step()
            client.pump()
        if ("takeoff", uid) in client.leases:
            world.move(client, uid, (choice + 1) % 100)
    elif name.startswith("detached_"):
        _perform_detached_step(world, client, name, choice)
    elif name == "begin_edit":
        surface.plan.editing = True
    elif name == "end_edit":
        surface.plan.editing = False
    elif name == "page_switch":
        current = surface.state.active_page_uid
        surface.switch_page(OTHER_PAGE if current == PLAN_PAGE else PLAN_PAGE)
    elif name == "local_refresh":
        surface.viewer.update_plan_view(surface.state.active_page_uid)
    elif name == "remote_edit":
        perform(world.model, other, "edit_takeoff", choice)
    elif name == "fault_view":
        client.reconciliation.fail_next.append(
            (("local", "remote")[choice % 2], "surface")
        )
    elif name == "fault_apply":
        surface.fail_next_projection = True
    elif name == "wait":
        world.rounds(count=1 + choice % 3)
    else:
        perform(world.model, client, name, choice)


def _perform_detached_step(world, client, name, choice) -> None:
    detached = world.detached[client.name]
    annotations = world.model.database.live("annotation")
    uid = annotations[choice % len(annotations)]
    if name == "detached_select":
        row = world.model.database.rows.get(("annotation", uid))
        if row is not None:
            client.select(
                entity("annotation", uid),
                (entity("page", row["page"]),),
                owning_surface="detached-plan",
            )
    elif name == "detached_quick_moves":
        if ("annotation", uid) not in client.leases:
            return
        world.detached_move(client, uid, choice % 100)
        if choice & 1:
            client.step()
            client.pump()
        if ("annotation", uid) in client.leases:
            world.detached_move(client, uid, (choice + 1) % 100)
    elif name == "detached_edit":
        detached.plan.editing = bool(choice & 2)
    elif name == "detached_close":
        detached.close_window()


def _plan_violations(world) -> list[str]:
    found = []
    surfaces = [
        *world.surfaces.items(),
        *(
            (f"{name} detached", surface)
            for name, surface in world.detached.items()
            if not surface.closed
        ),
    ]
    for name, surface in surfaces:
        if surface.held():
            found.append(f"{name}: a projection is still held")
        if surface.retries:
            found.append(f"{name}: retries left {len(surface.retries)}")
        if surface.plan.shown != surface.expected():
            found.append(f"{name}: the plan does not show the local rows")
        if surface.plan.pending:
            found.append(f"{name}: still pending {sorted(surface.plan.pending)}")
        found.extend(f"{name}: {text}" for text in surface.plan.regressions)
    return found


def _accounting_violations(world, sequence) -> list[str]:
    warnings = world.warnings()
    found = [
        f"WARNING logged {count} times: {text}"
        for text, count in Counter(warnings).items()
        if count > 1 and _ALREADY_PENDING in text
    ]
    faults = sum(name in _FAULTS for _c, name, _x, _i in sequence)
    asked = sum(name == "reload" for _c, name, _x, _i in sequence)
    timeouts = sum(_EDIT_IN_PROGRESS in text for text in warnings)
    started = sum(reloads(client) for client in world.clients)
    if started > faults + asked + timeouts:
        found.append(
            f"{started} reloads for {faults} injected failures, {asked} asked for "
            f"and {timeouts} edits that did not end"
        )
    if timeouts:
        found.append(f"{timeouts} edits outlasted the retries")
    lost = {name: reasons for name, reasons in world.lost.items() if reasons}
    if lost and not started:
        found.append(f"locks lost without a reload: {lost}")
    unexplained = [
        text
        for text in warnings
        if "cause unspecified" in text and "fault_view" not in str(sequence)
    ]
    found.extend(f"WARNING without a cause: {text}" for text in unexplained)
    return found


def _drain_retries(world: _World) -> None:
    """Fire the retries a timer would still fire once the model is quiet."""
    surfaces = (*world.surfaces.values(), *world.detached.values())
    for _round in range(50):
        if not any(surface.retries for surface in surfaces):
            return
        for surface in surfaces:
            surface.tick()
        world.model.settle()


def run_hunt_sequence(sequence) -> list[str]:
    """Replay a sequence on a fresh model; return the violations found."""
    world = _World()
    violations: list[str] = []
    try:
        clients = world.clients
        for client_index, name, choice, interleave in sequence:
            client, other = clients[client_index], clients[1 - client_index]
            _perform_hunt_step(world, client, other, name, choice)
            for offset in range(interleave):
                target = clients[(choice + offset) % 2]
                target.step()
                if (choice >> offset) & 1:
                    target.pump()
                    for hook in target.round_hooks:
                        hook()
        for surface in (*world.surfaces.values(), *world.detached.values()):
            surface.plan.editing = False
        if not world.model.settle():
            violations.extend(
                f"STUCK: {describe(client)}"
                for client in clients
                if not world.model.quiet(client)
            )
            for client in clients:
                client.events.publish(
                    AppEvents.DATABASE_REFRESHED, file_path=client.database_id
                )
            world.model.settle()
        for surface in (*world.surfaces.values(), *world.detached.values()):
            surface.tick()
        world.model.settle()
        _drain_retries(world)
        for surface in world.surfaces.values():
            surface.switch_page(PLAN_PAGE)
        violations += _plan_violations(world)
        for client in clients:
            client.deselect_all()
        world.model.settle()
        violations += convergence_violations(world.model)
        violations += residue_violations(world.model)
        for client in clients:
            violations += terminal_violations(client)
        violations += _accounting_violations(world, sequence)
    finally:
        violations += world.close()
    return violations


class OwnCompletionHuntTests(unittest.TestCase):
    """Seeded interleavings of moves, undo, edits on the plan, page switches,
    local refreshes, selections and refused locks, remote updates, injected
    plan refusals and projection errors. The suite runs the first seeds; a
    wider hunt calls run_hunt_sequence directly. A failing seed is printed
    with its sequence and minimized into a regression test."""

    def test_every_seed_shows_each_completion_once_without_a_needless_reload(self):
        for seed in _SUITE_SEEDS:
            sequence = hunt_sequence(seed)
            with self.subTest(seed=seed):
                self.assertEqual(
                    run_hunt_sequence(sequence), [], f"seed {seed}: {sequence}"
                )


class OwnCompletionHuntRegressionTests(unittest.TestCase):
    """Minimal sequences the hunt found, kept as regressions (2026-12-17)."""

    def test_own_completion_after_a_reload_of_its_session_is_not_left_recovering(self):
        # Hunt seed 24: B saves its own takeoff edit, a remote projection on B
        # fails and reloads B; the own completion then lands on the old
        # session's barrier and stayed "recovering" with nothing to finish it.
        sequence = [
            (0, "remote_edit", 297136, 0),
            (1, "fault_view", 279353, 0),
            (1, "begin_edit", 533557, 1),
        ]
        self.assertEqual(run_hunt_sequence(sequence), [])

    def test_two_quick_moves_after_a_selection_never_flick_back(self):
        # Hunt seed 10 with the newer-local-edit rule turned off in the model
        # plan (2026-12-17): the first save showed x 26 over the preview x 27.
        sequence = [
            (0, "select", 513891, 2),
            (0, "quick_moves", 145426, 0),
        ]
        self.assertEqual(run_hunt_sequence(sequence), [])
        original = ModelPlan.__init__

        def without_the_rule(plan):
            original(plan)
            plan.keep_newer_local_edits = False

        with patch.object(ModelPlan, "__init__", without_the_rule):
            found = run_hunt_sequence(sequence)
        self.assertTrue(any("over the newer local move" in text for text in found))

    def test_two_quick_detached_moves_never_flick_back(self):
        # Hunt seed 20 with the newer-local-edit rule turned off in the
        # detached model plan (2026-12-17): the first save showed x 74 over
        # the preview x 75.
        sequence = [
            (1, "detached_select", 78651, 0),
            (1, "move", 332297, 2),
            (1, "detached_quick_moves", 658174, 3),
        ]
        self.assertEqual(run_hunt_sequence(sequence), [])
        original = ModelDetachedSurface.__init__

        def without_the_rule(surface, *args, **kwargs):
            original(surface, *args, **kwargs)
            surface.plan.keep_newer_local_edits = False

        with patch.object(ModelDetachedSurface, "__init__", without_the_rule):
            found = run_hunt_sequence(sequence)
        self.assertTrue(any("over the newer local move" in text for text in found))

    def test_two_rejected_detached_moves_end_on_the_saved_position(self):
        # Hunt seed 880 (2026-12-17): both quick moves were refused and the
        # plan ended on the first refused move.
        sequence = [
            (0, "detached_select", 131059, 3),
            (0, "detached_quick_moves", 93932, 0),
            (0, "deselect", 244502, 3),
        ]
        self.assertEqual(run_hunt_sequence(sequence), [])

    def test_a_detached_move_from_a_reloaded_position_keeps_the_saved_move(self):
        # Hunt seed 722 (2026-12-17): a reload showed the saved state during
        # the first save, the reload cancelled the second, and the plan went
        # back to the position before the first move.
        sequence = [
            (0, "fault_view", 175778, 2),
            (0, "detached_select", 420527, 3),
            (1, "select", 423284, 2),
            (0, "begin_edit", 366781, 2),
            (1, "move", 127677, 3),
            (0, "detached_quick_moves", 54431, 2),
        ]
        self.assertEqual(run_hunt_sequence(sequence), [])


if __name__ == "__main__":
    unittest.main()
