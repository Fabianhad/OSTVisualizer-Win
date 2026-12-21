"""An item deleted by the time its edit lock is granted (2026-12-21, Phase G).
Another session deletes an item; before this session's change feed brings the
delete in, its user selects the item or opens an editor on it. Before, the
grant locked the deleted item and opened the selection or the editor, and the
delete arriving next conflicted the granted lock: the session went to
CONFLICTED, offered Reload / Discard Draft and reloaded. Now the grant reads
the item's server row in the same keyed read that compares versions; an item
whose row is marked deleted keeps no lock, nothing opens, and the refusal is
one status message (SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER).
The delete then arrives as an ordinary remote change.
Each client is a real SqlCollaborationCoordinator with its own session over one
fake database (tests/helpers/sql/two_session_model.py). The presentation
surfaces (plan selection with its drags and nudges, the text toolbar, the
editors and the detached window) show any refusal the same way; their tests
send them this refusal text. No SQL Server, settings or files are involved.
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
    SynchronizationState,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER as DELETED,
)
from tests.helpers.sql.two_session_model import (
    TwoSessionModel,
    convergence_violations,
    entity,
    residue_violations,
)

_ROUNDS = 40
_HUNT_SEEDS = 120
_HUNT_STEPS = 24
_SURFACES = ("main-plan", "detached-plan")
_HELD_BY_A = "Another session is editing the item."


class _DeletedAtGrantBase(unittest.TestCase):
    users = (("A", "alice", "PC-1"), ("B", "bob", "PC-2"))

    def setUp(self):
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        self.model.seed_bid(takeoffs=3)
        self.clients = []
        for name, user, computer in self.users:
            self.clients.append(
                self.model.add_client(
                    name, user=user, computer=computer, server_versions=True
                )
            )
        for client in self.clients:
            self.model.open(client)
        database = self.model.database
        self.page = database.live("page")[0]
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
        a = self.clients[0]
        return (
            f"locks={self.model.database.lock_rows()} leases={sorted(a.leases)} "
            f"refusals={a.refusals} states={a.states[-6:]}"
        )

    def dependencies(self, resource):
        local = self.clients[0].reconciliation.local.get(resource.lease_identity, {})
        if resource.resource_type == "takeoff":
            return (
                entity("condition", local.get("condition", "")),
                entity("page", local.get("page", self.page)),
            )
        return (entity("layer", self.layer), entity("page", self.page))

    def delete_unseen_by_a(self, *resources):
        """B deletes the items and commits while A's worker does not run, so
        A's next step handles its lock request before its poll brings the
        delete in."""
        _a, b = self.clients
        operation = b.submit(
            "delete",
            tuple(resources),
            [("delete", resource.lease_identity, None) for resource in resources],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
        )
        self.rounds(lambda: bool(operation.results), count=10, skip=(self.clients[0],))
        self.assertEqual(
            [result.outcome_status for result in operation.results],
            [MutationOutcomeStatus.COMMITTED],
            self.state(),
        )

    def assert_refused_quietly(self, a, since):
        self.assertEqual(a.leases, {}, self.state())
        self.assertEqual(self.model.database.lock_rows(), {}, self.state())
        self.assertEqual(a.refusals, [DELETED], self.state())
        self.assertNotIn(
            SynchronizationState.CONFLICTED.value,
            [state for state, _message in a.states[since:]],
            self.state(),
        )
        self.assertEqual((a.user_dialogs, a.background_dialogs), ([], []))
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(convergence_violations(self.model), [])
        self.assertEqual(residue_violations(self.model), [])


class DeletedBeforeTheGrantTests(_DeletedAtGrantBase):
    def test_a_selection_keeps_no_lock_and_says_so_once(self):
        """Every plan surface (the main plan view and a detached window), for
        a takeoff and an annotation."""
        a, _b = self.clients
        database = self.model.database
        cases = [
            ("takeoff", database.live("takeoff")[0], "main-plan"),
            ("takeoff", database.live("takeoff")[1], "detached-plan"),
            ("annotation", database.live("annotation")[0], "main-plan"),
        ]
        for resource_type, uid, surface in cases:
            with self.subTest(resource_type=resource_type, surface=surface):
                a.refusals.clear()
                since = len(a.states)
                resource = entity(resource_type, uid)
                dependencies = self.dependencies(resource)
                self.delete_unseen_by_a(resource)
                a.select(resource, dependencies, owning_surface=surface)
                self.rounds(lambda: bool(a.refusals) or bool(a.leases))
                self.assert_refused_quietly(a, since)
                self.assertNotIn(resource.lease_identity, a.reconciliation.local)

    def test_an_editor_on_a_deleted_item_opens_nothing(self):
        """The refused draft is never active, even for a moment: an active
        draft could be conflicted by the delete arriving on the Qt thread."""
        a, _b = self.clients
        since = len(a.states)
        resource = entity("takeoff", self.model.database.live("takeoff")[0])
        activated = []
        activate = a.drafts.activate

        def recording_activate(draft_id, *args, **kwargs):
            activated.append(draft_id)
            return activate(draft_id, *args, **kwargs)

        a.drafts.activate = recording_activate
        self.delete_unseen_by_a(resource)
        a.open_dialog("takeoff editor", (resource,), surface="main-window-dialog")
        self.rounds(lambda: bool(a.refusals) or bool(a.dialogs))
        self.assertEqual(a.dialogs, {}, self.state())
        self.assertEqual(activated, [], self.state())
        self.assert_refused_quietly(a, since)

    def test_a_selection_with_one_deleted_item_is_refused_whole_and_the_rest_is_free(
        self,
    ):
        a, _b = self.clients
        since = len(a.states)
        gone, kept = (
            entity("takeoff", uid) for uid in self.model.database.live("takeoff")[:2]
        )
        dependencies = self.dependencies(gone) + self.dependencies(kept)
        self.delete_unseen_by_a(gone)
        a.select_many((gone, kept), dependencies)
        self.rounds(lambda: bool(a.refusals) or bool(a.leases))
        self.assert_refused_quietly(a, since)
        a.select(kept, self.dependencies(kept))
        self.rounds(lambda: kept.lease_identity in a.leases)
        self.assertIn(kept.lease_identity, a.leases, self.state())
        a.deselect_all()

    def test_an_item_that_still_exists_is_granted_as_before(self):
        a, _b = self.clients
        resource = entity("takeoff", self.model.database.live("takeoff")[0])
        a.select(resource, self.dependencies(resource))
        self.rounds(lambda: resource.lease_identity in a.leases)
        self.assertEqual(a.refusals, [])
        self.assertIn(resource.lease_identity, self.model.database.lock_rows())
        a.deselect_all()


def deleted_at_grant_hunt(seed: int) -> list[str]:
    """One random interleaving of B deleting items and A selecting what its
    own, possibly older, view still shows. Returns the broken rules."""
    case = _DeletedAtGrantBase("setUp")
    case.setUp()
    try:
        problems = _DeletedHunt(case, NonCryptographicRandom(seed)).run()
    finally:
        case.doCleanups()
    return [f"seed {seed}: {problem}" for problem in problems]


class _DeletedHunt:
    ACTIONS = ("b_delete", "a_select", "a_deselect", "a_round", "b_round", "wait")

    def __init__(self, case, random) -> None:
        self.case = case
        self.random = random
        self.a, self.b = case.clients
        self.database = case.model.database
        self.problems: list[str] = []
        self.requested: list[tuple[str, str]] = []

    def run(self) -> list[str]:
        for step in range(_HUNT_STEPS):
            action = self.random.choice(self.ACTIONS)
            getattr(self, f"_{action}")()
            self._check(step, action)
        settled = self.case.model.settle()
        self.a.deselect_all()
        if not (settled and self.case.model.settle()):
            self.problems.append("did not settle")
        self.problems += convergence_violations(self.case.model)
        self.problems += residue_violations(self.case.model)
        refused_deleted = self.a.refusals.count(DELETED)
        deleted_requests = sum(
            identity in self.database.deleted for identity in self.requested
        )
        if refused_deleted > deleted_requests:
            self.problems.append(
                f"{refused_deleted} deleted refusals for {deleted_requests} "
                "requests that named an item deleted since"
            )
        return self.problems

    def _shown(self, client, resource_type):
        return sorted(
            uid for (kind, uid) in client.reconciliation.local if kind == resource_type
        )

    def _b_delete(self):
        shown = [
            entity(kind, uid)
            for kind in ("takeoff", "annotation")
            for uid in self._shown(self.b, kind)
        ]
        if shown:
            resource = self.random.choice(shown)
            self.b.submit(
                "delete",
                (resource,),
                [("delete", resource.lease_identity, None)],
                mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
            )

    def _a_select(self):
        shown = [
            entity(kind, uid)
            for kind in ("takeoff", "annotation")
            for uid in self._shown(self.a, kind)
        ]
        if not shown:
            return
        resource = self.random.choice(shown)
        # One selection request per item at a time, as one plan view makes.
        if resource.lease_identity in self.a.leases.keys() | self.a._drafted():
            return
        self.requested.append(resource.lease_identity)
        self.a.select(
            resource,
            self.case.dependencies(resource),
            owning_surface=self.random.choice(_SURFACES),
        )

    def _a_deselect(self):
        if self.a.leases:
            self.a.deselect(self.random.choice(sorted(self.a.leases)))

    def _a_round(self):
        self.case.model.round(skip=(self.b,))

    def _b_round(self):
        self.case.model.round(skip=(self.a,))

    def _wait(self):
        self.case.model.round()

    def _check(self, step, action):
        for identity in self.a.leases:
            if identity in self.database.deleted:
                self.problems.append(
                    f"step {step} ({action}): A holds a lease on deleted {identity}"
                )
        for identity in self.database.lock_rows():
            if identity in self.database.deleted:
                self.problems.append(
                    f"step {step} ({action}): a lock row on deleted {identity}"
                )
        conflicted = [
            message
            for state, message in self.a.states
            if state == SynchronizationState.CONFLICTED.value
        ]
        if conflicted:
            self.problems.append(f"step {step} ({action}): A conflicted {conflicted}")
            self.a.states.clear()
        if self.a.user_dialogs or self.a.background_dialogs:
            self.problems.append(f"step {step} ({action}): A was shown a dialog")
        unexpected = [
            message
            for message in self.a.refusals
            if message not in {DELETED, _HELD_BY_A}
        ]
        if unexpected:
            self.problems.append(f"step {step} ({action}): refusals {unexpected}")


class DeletedAtGrantHuntTests(unittest.TestCase):
    def test_seeded_hunt(self):
        broken = []
        for seed in range(_HUNT_SEEDS):
            broken += deleted_at_grant_hunt(seed)
        self.assertEqual(broken, [], "\n".join(broken[:10]))


if __name__ == "__main__":
    unittest.main()
