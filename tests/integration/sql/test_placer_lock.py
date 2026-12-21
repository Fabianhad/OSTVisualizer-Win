"""The placer's lock is created with the item it places (2026-12-21, Phase E).
Before, a placed item was locked only when its placer's selection asked for the
lock after the commit. In that gap another session could select the new item
first, and the placer's own selection was then refused. Now the transaction that
inserts a takeoff or an annotation (a placement, an annotation insert, a paste
or a duplicate) also inserts its placer's lock row; the placer's selection
adopts that row, and a placement nobody selects gives it up after
PLACER_LOCK_GRACE_SECONDS.
Each client is a real SqlCollaborationCoordinator with its own session over one
fake database (tests/helpers/sql/two_session_model.py), whose commit mirrors the
writer's placer-lock batch; the batch itself is evaluated in
tests/infrastructure/sql/test_writer.py (WriterPlacerLockTests). No SQL Server,
settings or files are involved.
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ost_visualizer.application.dtos.collaboration_dtos import (
    COLLABORATION_LOCK_SECONDS,
    CollaborationMutationType,
    MutationOutcomeStatus,
)
from ost_visualizer.application.services.sql_collaboration_coordinator import (
    PLACER_LOCK_GRACE_SECONDS,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.shared.texts import (
    COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON,
)
from tests.helpers.sql.two_session_model import (
    TwoSessionModel,
    collection,
    convergence_violations,
    entity,
    residue_violations,
)

_ROUNDS = 40
_HUNT_SEEDS = 120
_HUNT_STEPS = 24


class _PlacerLockBase(unittest.TestCase):
    users = (("A", "alice", "PC-1"), ("B", "bob", "PC-2"))

    def setUp(self):
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        self.model.seed_bid(takeoffs=1)
        self.clients = []
        for name, user, computer in self.users:
            self.clients.append(
                self.model.add_client(name, user=user, computer=computer)
            )
        for client in self.clients:
            self.model.open(client)
        database = self.model.database
        self.page = database.live("page")[0]
        self.condition = database.live("condition")[0]
        self.layer = database.live("layer")[0]

    def _close(self):
        self.assertEqual(self.model.close(), [])

    def rounds(self, until=None, count=_ROUNDS, skip=()):
        for _ in range(count):
            self.model.round(skip=skip)
            if until is not None and until():
                return True
        return until is None

    def state(self) -> str:
        return f"locks={self.model.database.lock_rows()}"

    def place(self, client, resource_type):
        """A placement as production queues it: the takeoff placement, or an
        annotation insert, paste or duplicate (PLAN_ITEMS_PASTE)."""
        if resource_type == "takeoff":
            fields = {
                "page": self.page,
                "condition": self.condition,
                "x": 1,
                "_requires": [("page", self.page), ("condition", self.condition)],
            }
            mutation_type = CollaborationMutationType.TAKEOFF_PLACEMENT
        else:
            fields = {
                "page": self.page,
                "text": "New",
                "_requires": [("page", self.page)],
            }
            mutation_type = CollaborationMutationType.PLAN_ITEMS_PASTE
        kind = collection(resource_type)
        operation = client.submit(
            f"place {resource_type}",
            (kind,),
            [("create", resource_type, fields), ("touch", kind.lease_identity, None)],
            mutation_type=mutation_type,
        )
        self.rounds(lambda: bool(operation.results), count=1)
        return operation

    def finish(self, operation):
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        result = operation.results[-1]
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.COMMITTED, result.message
        )
        (uid,) = result.created_resource_ids
        return uid

    def dependencies(self, resource_type):
        if resource_type == "takeoff":
            return (entity("condition", self.condition), entity("page", self.page))
        return (entity("layer", self.layer), entity("page", self.page))

    def select(self, client, resource, dependencies):
        client.select(resource, dependencies)
        self.rounds(lambda: resource.lease_identity in client.leases or client.refusals)


class PlacerHoldsTheNewItemTests(_PlacerLockBase):
    def test_another_session_cannot_take_a_new_item_before_its_placer_selects_it(self):
        a, b = self.clients
        for resource_type in ("takeoff", "annotation"):
            with self.subTest(resource_type):
                a.refusals.clear()
                b.refusals.clear()
                uid = self.finish(self.place(a, resource_type))
                resource = entity(resource_type, uid)
                identity = resource.lease_identity
                placed = self.model.database.lock_rows().get(identity)
                self.assertIsNotNone(
                    placed, f"the commit left the new item unlocked; {self.state()}"
                )
                self.assertEqual(placed[0], "alice@PC-1")

                self.select(b, resource, self.dependencies(resource_type))
                self.assertNotIn(identity, b.leases, self.state())
                self.assertEqual(
                    b.refusals,
                    [
                        COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON.format(
                            owner="alice", computer="PC-1"
                        )
                    ],
                )

                self.select(a, resource, self.dependencies(resource_type))
                self.assertIn(identity, a.leases, f"{a.refusals} {self.state()}")
                self.assertEqual(a.refusals, [])
                self.assertEqual(
                    self.model.database.lock_rows()[identity],
                    placed,
                    "the selection did not adopt the placer's lock row",
                )
                self.assertEqual(
                    {lock.lock_token for lock in a.leases[identity].locks},
                    {placed[1]},
                )

                self.rounds(count=int(PLACER_LOCK_GRACE_SECONDS) + 3)
                self.assertEqual(
                    self.model.database.lock_rows().get(identity),
                    placed,
                    "the grace released a lock the placer's selection adopted",
                )
                a.deselect(identity)
                self.rounds(
                    lambda identity=identity: (
                        identity not in self.model.database.lock_rows()
                    )
                )
                self.assertNotIn(identity, self.model.database.lock_rows())
                self.select(b, resource, self.dependencies(resource_type))
                self.assertIn(identity, b.leases, self.state())
                b.deselect(identity)
                self.rounds(count=3)
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(residue_violations(self.model), [])

    def test_a_placement_its_placer_never_selects_frees_the_item_after_the_grace(self):
        a, b = self.clients
        uid = self.finish(self.place(a, "takeoff"))
        resource = entity("takeoff", uid)
        identity = resource.lease_identity
        self.assertIn(identity, self.model.database.lock_rows())
        self.rounds(count=int(PLACER_LOCK_GRACE_SECONDS) + 3)
        self.assertLess(PLACER_LOCK_GRACE_SECONDS + 3, COLLABORATION_LOCK_SECONDS)
        self.assertNotIn(
            identity,
            self.model.database.lock_rows(),
            "the unselected placement kept its lock until the row expired",
        )
        self.select(b, resource, self.dependencies("takeoff"))
        self.assertIn(identity, b.leases, self.state())
        b.deselect(identity)
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(residue_violations(self.model), [])

    def test_an_undo_before_the_selection_deletes_the_item_and_leaves_no_lock(self):
        a, _b = self.clients
        uid = self.finish(self.place(a, "takeoff"))
        identity = ("takeoff", uid)
        operation = a.submit(
            "undo placement",
            (entity("takeoff", uid),),
            [("delete", identity, None)],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
        )
        self.rounds(lambda: bool(operation.results))
        self.assertEqual(
            operation.results[-1].outcome_status,
            MutationOutcomeStatus.COMMITTED,
            operation.results[-1].message,
        )
        self.assertEqual(self.model.database.lock_rows(), {})
        self.rounds(count=int(PLACER_LOCK_GRACE_SECONDS) + 3)
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(residue_violations(self.model), [])

    def test_a_paste_of_several_items_locks_each_until_its_placer_selects_them(self):
        a, b = self.clients
        kinds = ("takeoff", "annotation", "annotation")
        steps = [
            (
                "create",
                kind,
                {
                    "page": self.page,
                    "condition": self.condition,
                    "x": index,
                    "_requires": [("page", self.page), ("condition", self.condition)],
                }
                if kind == "takeoff"
                else {"page": self.page, "text": f"Pasted {index}"},
            )
            for index, kind in enumerate(kinds)
        ]
        steps += [
            ("touch", collection(kind).lease_identity, None)
            for kind in ("takeoff", "annotation")
        ]
        operation = a.submit(
            "paste",
            (collection("takeoff"), collection("annotation")),
            steps,
            mutation_type=CollaborationMutationType.PLAN_ITEMS_PASTE,
        )
        self.rounds(lambda: bool(operation.results))
        result = operation.results[-1]
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.COMMITTED, result.message
        )
        pasted = [
            entity(kind, uid)
            for kind, uid in zip(kinds, result.created_resource_ids, strict=True)
        ]
        rows = self.model.database.lock_rows()
        placed = {
            resource.lease_identity: rows.get(resource.lease_identity)
            for resource in pasted
        }
        self.assertEqual(
            {row[0] if row else None for row in placed.values()},
            {"alice@PC-1"},
            f"a pasted item was left unlocked; {self.state()}",
        )
        for resource in pasted:
            self.select(b, resource, self.dependencies(resource.resource_type))
            self.assertNotIn(resource.lease_identity, b.leases, self.state())
        self.assertEqual(len(b.refusals), len(pasted))
        dependencies = tuple(
            dict.fromkeys(
                dependency
                for kind in ("takeoff", "annotation")
                for dependency in self.dependencies(kind)
            )
        )
        a.select_many(pasted, dependencies)
        self.rounds(lambda: all(r.lease_identity in a.leases for r in pasted))
        self.assertEqual(a.refusals, [])
        self.assertEqual(
            {
                identity: self.model.database.lock_rows()[identity]
                for identity in placed
            },
            placed,
            "the selection did not adopt the pasted items' lock rows",
        )
        a.deselect_all()
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(self.model.database.lock_rows(), {})
        self.assertEqual(residue_violations(self.model), [])

    def test_a_placer_session_that_dies_right_after_placement_lets_its_lock_expire(
        self,
    ):
        """Nothing releases the placer's lock when its session dies; the row
        expires after COLLABORATION_LOCK_SECONDS like any lock that is no
        longer renewed, and then another session can take the item."""
        a, b = self.clients
        uid = self.finish(self.place(a, "takeoff"))
        resource = entity("takeoff", uid)
        identity = resource.lease_identity
        self.assertIn(identity, self.model.database.lock_rows())
        dependencies = self.dependencies("takeoff")
        self.rounds(count=int(COLLABORATION_LOCK_SECONDS) // 2, skip=(a,))
        b.select(resource, dependencies)
        self.rounds(lambda: bool(b.refusals) or bool(b.leases), skip=(a,))
        self.assertNotIn(identity, b.leases, "the lock ended before it expired")
        self.rounds(
            lambda: identity not in self.model.database.lock_rows(),
            count=int(COLLABORATION_LOCK_SECONDS),
            skip=(a,),
        )
        self.assertNotIn(identity, self.model.database.lock_rows(), self.state())
        b.refusals.clear()
        b.select(resource, dependencies)
        self.rounds(lambda: bool(b.refusals) or bool(b.leases), skip=(a,))
        self.assertIn(identity, b.leases, f"{b.refusals} {self.state()}")
        b.deselect(identity)
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(residue_violations(self.model), [])

    def test_a_placement_whose_reply_was_lost_is_selected_after_the_reconnect(self):
        """Accepted limit: a lost reply ends the session (Phase D), and the
        server drops every lock of an ended session, the placer's included; the
        placer's selection then takes an ordinary lock."""
        a, _b = self.clients
        a.next_fault = "lost_reply"
        operation = self.place(a, "takeoff")
        self.rounds(lambda: bool(operation.results))
        statuses = [result.outcome_status for result in operation.results]
        self.assertEqual(statuses[0], MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN)
        self.rounds(
            lambda: (
                operation.results[-1].outcome_status == MutationOutcomeStatus.COMMITTED
            )
        )
        (uid,) = operation.results[-1].created_resource_ids
        resource = entity("takeoff", uid)
        self.assertNotIn(resource.lease_identity, self.model.database.lock_rows())
        self.select(a, resource, self.dependencies("takeoff"))
        self.assertIn(resource.lease_identity, a.leases, self.state())
        a.deselect(resource.lease_identity)
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(residue_violations(self.model), [])


def placer_lock_hunt(seed: int) -> list[str]:
    """One random interleaving of A placing, selecting, deselecting and undoing
    while B tries to select what A placed. Returns the broken rules."""
    case = _PlacerLockBase("setUp")
    case.setUp()
    try:
        problems = _PlacerHunt(case, NonCryptographicRandom(seed)).run()
    finally:
        case.doCleanups()
    return [f"seed {seed}: {problem}" for problem in problems]


class _PlacerHunt:
    ACTIONS = (
        "place",
        "a_select",
        "a_deselect",
        "b_select",
        "b_deselect",
        "undo",
        "wait",
    )

    def __init__(self, case, random) -> None:
        self.case = case
        self.random = random
        self.a, self.b = case.clients
        self.model = case.model
        self.placed = {}
        self.selected_by_a = set()
        self.problems = []
        self.step = 0

    def live(self):
        database = self.model.database
        return sorted(key for key in self.placed if key[1] in database.live(key[0]))

    def run(self) -> list[str]:
        actions = {
            "place": self.place,
            "a_select": lambda: self.select(self.a),
            "b_select": lambda: self.select(self.b),
            "a_deselect": lambda: self.deselect(self.a),
            "b_deselect": lambda: self.deselect(self.b),
            "undo": self.undo,
            "wait": self.wait,
        }
        for self.step in range(_HUNT_STEPS):
            actions[self.random.choice(self.ACTIONS)]()
            self.problems.extend(
                f"step {self.step}: A and B both hold {key}"
                for key in self.b.leases
                if key in self.a.leases
            )
        self.finish()
        return self.problems

    def place(self) -> None:
        resource_type = self.random.choice(("takeoff", "annotation"))
        operation = self.case.place(self.a, resource_type)
        self.case.rounds(lambda: bool(operation.results))
        result = operation.results[-1] if operation.results else None
        if result is not None and result.outcome_status == (
            MutationOutcomeStatus.COMMITTED
        ):
            (uid,) = result.created_resource_ids
            self.placed[(resource_type, uid)] = self.model.clock.now

    def select(self, client) -> None:
        live = self.live()
        if not live:
            return
        key = self.random.choice(live)
        if key in client.leases:
            return
        fresh = (
            key not in self.selected_by_a
            and self.model.clock.now - self.placed[key] < PLACER_LOCK_GRACE_SECONDS - 2
            and key not in self.b.leases
        )
        client.refusals.clear()
        self.case.select(client, entity(*key), self.case.dependencies(key[0]))
        if client is self.a:
            self.selected_by_a.add(key)
            if fresh and key not in self.a.leases:
                self.problems.append(
                    f"step {self.step}: A was refused its own new {key}: "
                    f"{self.a.refusals}"
                )
        elif fresh and key in self.b.leases:
            self.problems.append(
                f"step {self.step}: B took {key} before its placer selected it"
            )

    def deselect(self, client) -> None:
        if client.leases:
            client.deselect(self.random.choice(sorted(client.leases)))
            self.case.rounds(count=2)

    def undo(self) -> None:
        live = self.live()
        if not live:
            return
        key = self.random.choice(live)
        operation = self.a.submit(
            "undo placement",
            (entity(*key),),
            [("delete", key, None)],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
            use_lease=self.a.leases.get(key),
        )
        self.case.rounds(lambda: bool(operation.results))
        if key in self.a.leases:
            self.a.deselect(key)

    def wait(self) -> None:
        self.case.rounds(count=self.random.randint(1, 15))

    def finish(self) -> None:
        for client in (self.a, self.b):
            for identity in sorted(client.leases):
                client.deselect(identity)
        self.case.rounds(count=int(PLACER_LOCK_GRACE_SECONDS) + 3)
        if not self.model.settle():
            self.problems.append("the clients did not settle")
        self.problems.extend(residue_violations(self.model))
        self.problems.extend(convergence_violations(self.model))
        if self.model.database.lock_rows():
            self.problems.append(f"locks left: {self.model.database.lock_rows()}")


class PlacerLockHuntTests(unittest.TestCase):
    def test_no_interleaving_lets_another_session_take_a_new_item_first(self):
        problems = []
        for seed in range(_HUNT_SEEDS):
            problems.extend(placer_lock_hunt(seed))
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
