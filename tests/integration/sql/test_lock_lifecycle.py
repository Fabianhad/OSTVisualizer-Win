"""SQL edit locks across sessions: who holds an item, for how long, and what
the other session is told (2026-12-16).
The real failures, two or three clients on the same bid:
1. User 1 selects a takeoff; user 2 can select it but not move it. After user
   1 moves it, user 2 can select and move it while user 1 still has it
   selected.
2. While user 1 has Edit Condition open, user 2 clicks Edit Condition and
   gets "A local edit already owns one of the requested resources.", and keeps
   getting it after user 1 closes the dialog.
Each client is a real SqlCollaborationCoordinator with its own session, user
and computer over one fake database (tests/helpers/sql/two_session_model.py);
no SQL Server, settings or files are involved. The assertion messages carry
the ostv.Locks rows and the local drafts at the failing step.
"""

import dataclasses
import unittest

from ost_visualizer.application.dtos.collaboration_dtos import (
    COLLABORATION_LOCK_SECONDS,
    CollaborationMutationType,
    LockHolder,
    MutationOutcomeStatus,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.shared.texts import (
    COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON,
    LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR,
)
from tests.helpers.sql.two_session_model import (
    TwoSessionModel,
    entity,
    residue_violations,
)

_ROUNDS = 40


def _drafts(client) -> list[str]:
    return sorted(
        f"{draft.owning_surface}:{','.join(r.resource_id for r in draft.affected_resources)}"
        for draft in client.drafts._drafts.values()
    )


class _LockLifecycleBase(unittest.TestCase):
    users = (("A", "alice", "PC-1"), ("B", "bob", "PC-2"))

    def setUp(self):
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        self.model.seed_bid(takeoffs=2)
        self.clients = []
        for name, user, computer in self.users:
            client = self.model.add_client(name, user=user, computer=computer)
            self.clients.append(client)
        for client in self.clients:
            self.model.open(client)
        self.takeoff = self.model.database.live("takeoff")[0]
        row = self.model.database.rows[("takeoff", self.takeoff)]
        self.resource = entity("takeoff", self.takeoff)
        self.dependencies = (
            entity("condition", row["condition"]),
            entity("page", row["page"]),
        )
        self.conditions = tuple(
            entity("condition", uid) for uid in self.model.database.live("condition")
        )

    def _close(self):
        failures = self.model.close()
        self.assertEqual(failures, [])

    def rounds(self, until=None, count=_ROUNDS):
        for _ in range(count):
            self.model.round()
            if until is not None and until():
                return True
        return until is None

    def state(self) -> str:
        """The ostv.Locks rows and each client's local drafts, for messages."""
        return f"locks={self.model.database.lock_rows()} " + " ".join(
            f"{client.name}.drafts={_drafts(client)}" for client in self.clients
        )

    def move(self, client, x):
        identity = self.resource.lease_identity
        operation = client.submit(
            "move takeoff",
            (self.resource,),
            [("update", identity, {"x": x}, None)],
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            use_lease=client.leases[identity],
        )
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        return operation.results[-1]

    def select(self, client):
        client.select(self.resource, self.dependencies)
        return self.rounds(
            lambda: self.resource.lease_identity in client.leases or client.refusals
        )


class MovedTakeoffKeepsItsLockTests(_LockLifecycleBase):
    def test_the_lock_outlives_a_move_until_the_owner_deselects(self):
        a, b = self.clients
        identity = self.resource.lease_identity
        self.select(a)
        self.assertIn(identity, a.leases, self.state())
        after_select = self.model.database.lock_rows()
        self.assertEqual(after_select[identity][0], "alice@PC-1", self.state())

        result = self.move(a, 50)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.rounds(count=3)
        after_move = self.model.database.lock_rows()
        self.assertIn(
            identity,
            after_move,
            f"the move released A's lock while A still has the takeoff selected; "
            f"after select {after_select}, {self.state()}",
        )
        self.assertEqual(after_move[identity], after_select[identity])

        self.select(b)
        self.assertNotIn(identity, b.leases, self.state())
        self.assertEqual(
            b.refusals[-1],
            COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON.format(
                owner="alice", computer="PC-1"
            ),
        )
        self.assertEqual(_drafts(b), [], "a refused select left a local draft")

        second = self.move(a, 60)
        self.assertEqual(
            second.outcome_status, MutationOutcomeStatus.COMMITTED, second.message
        )

        a.deselect(identity)
        self.rounds(lambda: identity not in self.model.database.lock_rows())
        self.assertEqual(self.model.database.lock_rows(), {})
        self.select(b)
        self.assertIn(identity, b.leases, self.state())
        b.deselect(identity)
        self.rounds(count=3)
        self.assertEqual(residue_violations(self.model), [])

    def test_a_refused_move_keeps_the_selection_lock(self):
        a, _b = self.clients
        identity = self.resource.lease_identity
        self.select(a)
        a.next_fault = "fail_after_lock"
        result = self.move(a, 70)
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )
        self.rounds(lambda: a.state().value == "healthy", count=60)
        if identity in a.leases:
            self.assertIn(identity, self.model.database.lock_rows(), self.state())


class SameUserOnTwoComputersTests(_LockLifecycleBase):
    users = (("A", "alice", "PC-1"), ("B", "alice", "PC-2"))

    def test_the_lock_belongs_to_the_session_not_the_user(self):
        a, b = self.clients
        identity = self.resource.lease_identity
        self.select(a)
        self.select(b)
        self.assertNotIn(identity, b.leases, self.state())
        self.assertIn(identity, a.leases)
        self.assertEqual(_drafts(b), [])
        # The same Windows user is told which computer holds the item.
        self.assertEqual(
            b.refusals,
            [
                COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON.format(
                    owner="alice", computer="PC-1"
                )
            ],
        )


class ConditionDialogTests(_LockLifecycleBase):
    def test_a_selected_takeoff_does_not_block_editing_its_condition(self):
        _a, b = self.clients
        self.select(b)
        self.assertIn(self.resource.lease_identity, b.leases, self.state())
        b.open_dialog("edit-condition", self.conditions)
        self.rounds(lambda: "edit-condition" in b.dialogs or b.refusals)
        self.assertIn(
            "edit-condition",
            b.dialogs,
            f"refused with {b.refusals}; {self.state()}",
        )

    def test_the_other_user_is_told_who_edits_and_is_free_after_close(self):
        a, b = self.clients
        a.open_dialog("edit-condition", self.conditions)
        self.rounds(lambda: "edit-condition" in a.dialogs)
        self.select(b)
        self.assertIn(self.resource.lease_identity, b.leases, self.state())
        condition = self.conditions[0]
        self.rounds(
            lambda: not b.capabilities.is_editable(b.database_id, condition), count=5
        )
        self.assertFalse(
            b.capabilities.is_editable(b.database_id, condition),
            "B's Edit Condition stays enabled while A edits",
        )
        b.open_dialog("edit-condition", self.conditions)
        self.rounds(lambda: bool(b.refusals))
        self.assertEqual(
            b.refusals,
            [
                COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON.format(
                    owner="alice", computer="PC-1"
                )
            ],
            self.state(),
        )
        a.close_dialog("edit-condition")
        self.rounds(
            lambda: b.capabilities.is_editable(b.database_id, condition), count=5
        )
        self.assertTrue(b.capabilities.is_editable(b.database_id, condition))
        b.refusals.clear()
        b.open_dialog("edit-condition", self.conditions)
        self.rounds(lambda: "edit-condition" in b.dialogs or b.refusals)
        self.assertIn(
            "edit-condition",
            b.dialogs,
            f"B is still refused after A closed: {b.refusals}; {self.state()}",
        )


class StalledSessionTests(_LockLifecycleBase):
    def test_a_session_that_stops_renewing_loses_the_item_and_is_told(self):
        a, b = self.clients
        identity = self.resource.lease_identity
        lost = []
        a.events.subscribe(
            AppEvents.EDIT_LEASE_LOST, lambda loss=None, **_p: lost.append(loss)
        )
        self.select(a)
        for _ in range(int(COLLABORATION_LOCK_SECONDS) + 2):
            self.model.round(skip=(a,))
        self.select(b)
        self.assertIn(identity, b.leases, self.state())
        self.rounds(lambda: bool(lost), count=10)
        self.assertNotIn(identity, a.leases, "A still believes it holds the item")


class PropertyEditUnderSelectionTests(_LockLifecycleBase):
    def properties(self, client, value):
        identity = self.resource.lease_identity
        operation = client.submit(
            "takeoff properties",
            (self.resource,),
            [("update", identity, {"negative": value}, None)],
            mutation_type=CollaborationMutationType.TAKEOFF_PROPERTIES,
        )
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        return operation.results[-1]

    def test_property_edits_and_their_undo_keep_the_selection_lock(self):
        a, b = self.clients
        identity = self.resource.lease_identity
        self.select(a)
        held = self.model.database.lock_rows()[identity]
        for value in (True, False, True):
            result = self.properties(a, value)
            self.assertEqual(
                result.outcome_status, MutationOutcomeStatus.COMMITTED, result.message
            )
            self.rounds(count=2)
            self.assertEqual(
                self.model.database.lock_rows().get(identity), held, self.state()
            )
            self.assertIn(identity, a.leases)
        self.select(b)
        self.assertNotIn(identity, b.leases, self.state())
        a.deselect(identity)
        self.rounds(lambda: identity not in self.model.database.lock_rows())
        self.assertEqual(self.model.database.lock_rows(), {})
        self.assertEqual(residue_violations(self.model), [])


class RemoteChangeConflictTests(_LockLifecycleBase):
    def setUp(self):
        super().setUp()
        self.conflicts = {client.name: [] for client in self.clients}
        for client in self.clients:
            client.events.subscribe(
                AppEvents.SYNCHRONIZATION_CONFLICT,
                lambda client=client, resource_type="", resource_id="", **_p: (
                    self.conflicts[client.name].append(f"{resource_type}:{resource_id}")
                ),
            )

    def commit(self, client, resource, step, *, skip=()):
        operation = client.submit(
            "remote edit",
            (resource,),
            [step],
            mutation_type=(
                CollaborationMutationType.ANNOTATION_UPDATE
                if resource.resource_type == "annotation"
                else CollaborationMutationType.PROJECT_WRITE
            ),
        )
        for _ in range(_ROUNDS):
            self.model.round(skip=skip)
            if operation.results:
                break
        self.assertTrue(operation.results, self.state())
        result = operation.results[-1]
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.COMMITTED, result.message
        )

    def test_a_remote_edit_of_the_condition_keeps_the_selection_and_its_lock(self):
        a, b = self.clients
        identity = self.resource.lease_identity
        condition = self.dependencies[0]
        self.select(a)
        self.assertIn(identity, a.leases, self.state())
        self.commit(
            b,
            condition,
            ("update", condition.lease_identity, {"name": "Renamed"}, None),
        )
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(self.conflicts["A"], [], self.state())
        self.assertIn(identity, a.leases, f"A lost its selection; {self.state()}")
        self.assertEqual(self.model.database.lock_rows()[identity][0], "alice@PC-1")
        self.assertEqual(
            a.reconciliation.local[condition.lease_identity]["name"], "Renamed"
        )
        self.assertEqual(
            self.move(a, 80).outcome_status, MutationOutcomeStatus.COMMITTED
        )

    def test_a_remote_delete_of_what_the_selection_refers_to_conflicts(self):
        a, b = self.clients
        annotation = entity("annotation", self.model.database.live("annotation")[0])
        layer = entity("layer", self.model.database.live("layer")[0])
        a.select(annotation, (layer,))
        self.rounds(lambda: annotation.lease_identity in a.leases)
        self.commit(b, layer, ("delete", layer.lease_identity, None))
        self.rounds(lambda: bool(self.conflicts["A"]))
        self.assertEqual(self.conflicts["A"], [f"layer:{layer.resource_id}"])

    def race(self, a, b, resource, step):
        self.commit(b, resource, step, skip=(a,))
        self.rounds(lambda: bool(self.conflicts["A"]))

    def test_a_remote_move_of_the_selected_item_still_conflicts(self):
        a, b = self.clients
        a.select(self.resource, self.dependencies)
        self.race(
            a,
            b,
            self.resource,
            ("update", self.resource.lease_identity, {"x": 9}, None),
        )
        self.assertEqual(self.conflicts["A"], [f"takeoff:{self.takeoff}"])

    def test_a_remote_delete_of_the_selected_item_still_conflicts(self):
        a, b = self.clients
        a.select(self.resource, self.dependencies)
        self.race(a, b, self.resource, ("delete", self.resource.lease_identity, None))
        self.assertEqual(self.conflicts["A"], [f"takeoff:{self.takeoff}"])

    def test_a_remote_change_to_what_the_open_dialog_edits_still_conflicts(self):
        a, b = self.clients
        condition = self.conditions[1]
        a.open_dialog("edit-condition", (condition,))
        self.race(
            a,
            b,
            condition,
            ("update", condition.lease_identity, {"name": "Other"}, None),
        )
        self.assertEqual(self.conflicts["A"], [f"condition:{condition.resource_id}"])


class UnionLockTests(_LockLifecycleBase):
    def setUp(self):
        super().setUp()
        self.other = entity("takeoff", self.model.database.live("takeoff")[1])
        self.released = {client.name: [] for client in self.clients}
        for client in self.clients:
            release = client.store.release_lock

            def counted(database_id, session_id, token, client=client, release=release):
                self.released[client.name].append(token)
                return release(database_id, session_id, token)

            client.store.release_lock = counted

    def write(self, client, resources, value, refused=False):
        steps = [
            ("update", resource.lease_identity, {"negative": value}, None)
            for resource in resources
        ]
        if refused:
            steps.append(("update", ("takeoff", "999999"), {"negative": value}, None))
        operation = client.submit(
            "properties",
            tuple(resources),
            steps,
            mutation_type=CollaborationMutationType.TAKEOFF_PROPERTIES,
        )
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        return operation.results[-1]

    def lock(self, resource):
        return self.model.database.lock_rows().get(resource.lease_identity)

    def assert_released_once(self):
        for name, tokens in self.released.items():
            self.assertEqual(len(tokens), len(set(tokens)), f"{name}: {tokens}")

    def finish(self, a):
        a.deselect_all()
        for name in list(a.dialogs):
            a.close_dialog(name)
        self.rounds(lambda: not self.model.database.lock_rows())
        self.assertEqual(self.model.database.lock_rows(), {}, self.state())
        self.assert_released_once()
        self.assertEqual(residue_violations(self.model), [])

    def test_writes_of_none_part_or_all_of_the_selection_keep_its_lock(self):
        a, b = self.clients
        self.select(a)
        held = self.lock(self.resource)
        for label, resources in (
            ("none", (self.other,)),
            ("partial", (self.resource, self.other)),
            ("full", (self.resource,)),
        ):
            with self.subTest(overlap=label):
                result = self.write(a, resources, label != "none")
                self.assertEqual(
                    result.outcome_status,
                    MutationOutcomeStatus.COMMITTED,
                    f"{result.message}; {self.state()}",
                )
                self.rounds(count=2)
                self.assertEqual(self.lock(self.resource), held, self.state())
                self.assertIsNone(self.lock(self.other), self.state())
        self.select(b)
        self.assertNotIn(self.resource.lease_identity, b.leases, self.state())
        b.select(self.other, self.dependencies)
        self.rounds(lambda: self.other.lease_identity in b.leases or b.refusals)
        self.assertIn(self.other.lease_identity, b.leases, self.state())
        b.deselect_all()
        self.finish(a)

    def test_a_partial_write_and_its_undo_and_redo_keep_the_selection_lock(self):
        a, _b = self.clients
        self.select(a)
        held = self.lock(self.resource)
        for value in (True, False, True):
            result = self.write(a, (self.resource, self.other), value)
            self.assertEqual(
                result.outcome_status, MutationOutcomeStatus.COMMITTED, result.message
            )
            self.assertEqual(self.lock(self.resource), held, self.state())
        self.finish(a)

    def test_a_partial_write_that_fails_midway_leaks_no_lock(self):
        a, b = self.clients
        self.select(a)
        held = self.lock(self.resource)
        result = self.write(a, (self.resource, self.other), True, refused=True)
        self.assertNotEqual(
            result.outcome_status, MutationOutcomeStatus.COMMITTED, self.state()
        )
        self.assertNotEqual(
            result.message,
            LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR,
            "the write never reached the server",
        )
        self.rounds(count=2)
        self.assertEqual(self.lock(self.resource), held, self.state())
        self.assertIsNone(self.lock(self.other), self.state())
        self.assertEqual(_drafts(a), [f"main-plan:{self.takeoff}"], self.state())
        b.select(self.other, self.dependencies)
        self.rounds(lambda: self.other.lease_identity in b.leases or b.refusals)
        self.assertIn(self.other.lease_identity, b.leases, self.state())
        b.deselect_all()
        self.finish(a)

    def open_union_dialog(self, a):
        a.open_dialog("properties", (self.resource, self.other), surface="dialog")
        self.rounds(lambda: "properties" in a.dialogs or a.refusals)
        self.assertIn("properties", a.dialogs, f"{a.refusals}; {self.state()}")

    def test_a_dialog_over_part_of_the_selection_holds_the_union(self):
        a, b = self.clients
        self.select(a)
        held = self.lock(self.resource)
        self.open_union_dialog(a)
        self.assertEqual(self.lock(self.resource), held, self.state())
        self.assertIsNotNone(self.lock(self.other), self.state())
        result = self.write(a, (self.resource, self.other), True)
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.COMMITTED, result.message
        )
        a.close_dialog("properties")
        self.rounds(lambda: self.lock(self.other) is None)
        self.assertIsNone(self.lock(self.other), self.state())
        self.assertEqual(self.lock(self.resource), held, self.state())
        self.select(b)
        self.assertNotIn(self.resource.lease_identity, b.leases, self.state())
        self.finish(a)

    def test_deselecting_while_the_dialog_is_open_keeps_its_items_locked(self):
        a, _b = self.clients
        self.select(a)
        held = self.lock(self.resource)
        self.open_union_dialog(a)
        a.deselect(self.resource.lease_identity)
        self.rounds(count=3)
        self.assertEqual(self.lock(self.resource), held, self.state())
        self.assertIsNotNone(self.lock(self.other), self.state())
        a.close_dialog("properties")
        self.rounds(lambda: not self.model.database.lock_rows())
        self.finish(a)

    def test_a_cancelled_or_failing_dialog_leaks_no_lock(self):
        a, _b = self.clients
        for failing in (False, True):
            with self.subTest(failing=failing):
                self.select(a)
                held = self.lock(self.resource)
                self.open_union_dialog(a)
                if failing:
                    result = self.write(
                        a, (self.resource, self.other), True, refused=True
                    )
                    self.assertNotEqual(
                        result.outcome_status, MutationOutcomeStatus.COMMITTED
                    )
                a.close_dialog("properties")
                self.rounds(lambda: self.lock(self.other) is None)
                self.assertEqual(self.lock(self.resource), held, self.state())
                self.assertIsNone(self.lock(self.other), self.state())
                self.finish(a)


class HolderInRefusalTests(_LockLifecycleBase):
    HELD = "This item is being edited by bob on PC-2."

    def refused_write(self, client, name, resources, steps, mutation_type):
        operation = client.submit(
            name, tuple(resources), steps, mutation_type=mutation_type
        )
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        return operation.results[-1]

    def test_writes_refused_by_the_other_sessions_lock_name_the_holder(self):
        a, b = self.clients
        self.select(b)
        self.assertIn(self.resource.lease_identity, b.leases, self.state())
        other = entity("takeoff", self.model.database.live("takeoff")[1])
        identity = self.resource.lease_identity
        cases = (
            (
                "delete",
                (self.resource,),
                [("delete", identity, None)],
                CollaborationMutationType.PLAN_ITEMS_DELETE,
            ),
            (
                "bulk delete",
                (other, self.resource),
                [("delete", other.lease_identity, None), ("delete", identity, None)],
                CollaborationMutationType.PLAN_ITEMS_DELETE,
            ),
            (
                "properties",
                (self.resource,),
                [("update", identity, {"negative": True}, None)],
                CollaborationMutationType.TAKEOFF_PROPERTIES,
            ),
        )
        before = self.model.database.snapshot()
        for name, resources, steps, mutation_type in cases:
            with self.subTest(name):
                result = self.refused_write(a, name, resources, steps, mutation_type)
                self.assertEqual(
                    result.outcome_status, MutationOutcomeStatus.FAILED_BEFORE_COMMIT
                )
                self.assertEqual(result.lock_holder, LockHolder("bob", "PC-2"))
                self.assertEqual(result.message, self.HELD)
        self.assertEqual(self.model.database.snapshot(), before)
        self.assertEqual(
            {
                key: owner
                for key, (owner, _token) in self.model.database.lock_rows().items()
            },
            {identity: "bob@PC-2"},
        )
        self.finish_both()

    def test_a_refusal_exposes_only_the_holders_user_and_computer(self):
        a, b = self.clients
        self.select(b)
        identity = self.resource.lease_identity
        result = self.refused_write(
            a,
            "delete",
            (self.resource,),
            [("delete", identity, None)],
            CollaborationMutationType.PLAN_ITEMS_DELETE,
        )
        secrets = {
            b.coordinator._runtime(b.database_id).session.session_id,
            a.coordinator._runtime(a.database_id).session.session_id,
            self.model.database.lock_rows()[identity][1],
        }
        shown = f"{result.message} {result.lock_holder!r}"
        for secret in secrets:
            self.assertNotIn(secret, shown)
        self.assertEqual(
            dataclasses.asdict(result.lock_holder),
            {"user": "bob", "computer": "PC-2", "item_count": 1},
        )
        self.finish_both()

    def finish_both(self):
        for client in self.clients:
            client.deselect_all()
        self.rounds(lambda: not self.model.database.lock_rows())
        self.assertEqual(self.model.database.lock_rows(), {}, self.state())


class LockLoggingTests(_LockLifecycleBase):
    LOGGER = "ost_visualizer.application.services.sql_collaboration_coordinator"

    def test_each_lock_event_is_one_bounded_line_without_names_or_payloads(self):
        a, b = self.clients
        identity = self.resource.lease_identity
        with self.assertLogs(self.LOGGER, level="DEBUG") as logs:
            self.select(a)
            self.move(a, 50)
            self.select(b)
            a.deselect(identity)
            self.rounds(lambda: identity not in self.model.database.lock_rows())
            many = tuple(entity("condition", str(uid)) for uid in range(9000, 9007))
            b.open_dialog("many", many)
            self.rounds(lambda: "many" in b.dialogs or len(b.refusals) > 1)
        lines = [
            record.getMessage()
            for record in logs.records
            if record.getMessage().startswith("SQL edit lock ")
        ]
        events = [
            line.split(":", 1)[0].removeprefix("SQL edit lock ") for line in lines
        ]
        for event in ("acquired", "borrowed", "refused", "released"):
            self.assertIn(event, events, lines)
        refused = next(
            line for line in lines if line.startswith("SQL edit lock refused")
        )
        self.assertIn(f"takeoff:{self.takeoff}", refused)
        self.assertIn("reason held-by-another-session", refused)
        for line in lines:
            self.assertNotIn("\n", line)
            for field in (
                "; surface ",
                "; session ",
                "; client ",
                "; database ",
                "; reason ",
            ):
                self.assertIn(field, line)
            # user and computer names live in the Sessions row, not the log
            for name in ("alice", "bob", "PC-1", "PC-2"):
                self.assertNotIn(name, line)
            self.assertNotIn("'x'", line)
        bounded = [line for line in lines if "condition:9000" in line]
        self.assertTrue(bounded, lines)
        self.assertTrue(all("(+2 more)" in line for line in bounded), bounded)
        self.assertTrue(all("condition:9005" not in line for line in bounded), bounded)


if __name__ == "__main__":
    unittest.main()
