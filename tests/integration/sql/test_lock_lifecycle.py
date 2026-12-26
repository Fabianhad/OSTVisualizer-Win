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

import contextlib
import dataclasses
import logging
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    COLLABORATION_LOCK_SECONDS,
    CollaborationMutationType,
    LockHolder,
    MutationExecutionResult,
    MutationOutcomeStatus,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationConflictKind,
    SynchronizationState,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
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
from ost_visualizer.shared.texts import (
    COLLABORATION_STORE_MESSAGE_ANOTHER_USER_IS_SAVING_A_CHANGE,
    COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON,
    LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
    WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER,
)
from tests.helpers.sql.sqlite_v1_database import (
    V1_MODEL,
    V1SqliteDatabase,
    bid_owned_tables,
    seed_bid_tree,
    seed_global_rows,
    sql_writer_on,
)
from tests.helpers.sql.two_session_model import (
    BID,
    TwoSessionModel,
    collection,
    convergence_violations,
    entity,
    residue_violations,
    row_bid,
)

_ROUNDS = 40


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    @property
    def output(self) -> list[str]:
        return [record.getMessage() for record in self.records]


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

    def move(self, client, x, base=None):
        identity = self.resource.lease_identity
        operation = client.submit(
            "move takeoff",
            (self.resource,),
            [("update", identity, {"x": x}, base)],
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

    def test_a_move_that_fails_with_the_connection_gives_up_the_selection_lock(self):
        a, b = self.clients
        identity = self.resource.lease_identity
        self.select(a)
        losses = []
        a.events.subscribe(
            AppEvents.EDIT_LEASE_LOST, lambda loss, **_payload: losses.append(loss)
        )
        a.next_fault = "fail_after_lock"
        result = self.move(a, 70)
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        )
        self.assertTrue(self.rounds(lambda: a.state().value == "healthy", count=60))
        self.assertEqual([loss.reason for loss in losses], ["trust-lost"])
        self.assertNotIn(identity, a.leases)
        self.assertEqual(self.model.database.lock_rows(), {}, self.state())
        self.assertEqual(_drafts(a), [])
        self.select(b)
        self.assertIn(identity, b.leases, self.state())

    def test_a_refused_move_keeps_the_selection_lock(self):
        a, _b = self.clients
        identity = self.resource.lease_identity
        self.select(a)
        before = self.model.database.lock_rows()
        self.assertIn(identity, before)
        result = self.move(a, 70, base=self.model.database.version + 1)
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.rounds(count=3)
        self.assertIn(identity, a.leases, self.state())
        self.assertEqual(self.model.database.lock_rows(), before, self.state())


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

    def test_a_remote_move_of_the_selected_item_applies_in_place(self):
        """B's move commits before A's lock is granted and reaches A after the
        grant (2026-12-17; it used to conflict and reload): a selection shows no
        uncommitted value, so it keeps its lock, shows the move, and its own
        next move saves on the new version."""
        a, b = self.clients
        identity = self.resource.lease_identity
        a.select(self.resource, self.dependencies)
        self.commit(b, self.resource, ("update", identity, {"x": 9}, None), skip=(a,))
        self.assertTrue(
            self.rounds(lambda: identity in a.leases and self.model.quiet(a)),
            self.state(),
        )
        self.assertEqual(self.conflicts["A"], [], self.state())
        self.assertEqual(a.reconciliation.local[identity]["x"], 9)
        self.assertEqual(self.model.database.lock_rows()[identity][0], "alice@PC-1")
        self.assertEqual(
            self.move(a, 80).outcome_status, MutationOutcomeStatus.COMMITTED
        )

    def place(self, client, resource_type, fields):
        """A placement as production queues it: the new item's CREATE and its
        bid collection's UPDATE in one transaction."""
        kind = collection(resource_type)
        self.commit_steps(
            client,
            kind,
            [("create", resource_type, fields), ("touch", kind.lease_identity, None)],
        )

    def commit_steps(self, client, resource, steps):
        operation = client.submit(
            "remote placement",
            (resource,),
            steps,
            mutation_type=CollaborationMutationType.PLAN_ITEMS_PASTE,
        )
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        result = operation.results[-1]
        self.assertEqual(
            result.outcome_status, MutationOutcomeStatus.COMMITTED, result.message
        )

    def test_a_remote_placement_keeps_every_selection_and_its_lock(self):
        """2026-12-18: user 1 has an item selected (and locked) while user 2
        places another one in the same bid. The placement's collection UPDATE
        reached user 1 as a conflict with the selection, which opened Reload /
        Discard Draft; Reload replaced the session and every lock was lost as
        trust-lost. A placement is not a change of the selected item."""
        a, b = self.clients
        annotation = entity("annotation", self.model.database.live("annotation")[0])
        layer = entity("layer", self.model.database.live("layer")[0])
        page = self.model.database.live("page")[0]
        cases = (
            (
                "annotation selected, annotation placed",
                annotation,
                (layer,),
                "annotation",
                {"page": page, "text": "New", "_requires": [("page", page)]},
            ),
            (
                "takeoff selected, takeoff placed",
                self.resource,
                self.dependencies,
                "takeoff",
                {
                    "page": page,
                    "condition": self.dependencies[0].resource_id,
                    "x": 1,
                },
            ),
        )
        for name, selected, dependencies, placed_type, fields in cases:
            with self.subTest(name):
                self.conflicts["A"].clear()
                identity = selected.lease_identity
                a.select(selected, dependencies)
                self.rounds(lambda identity=identity: identity in a.leases)
                self.assertIn(identity, a.leases, self.state())
                self.place(b, placed_type, fields)
                self.assertTrue(self.model.settle(), self.state())
                self.assertEqual(self.conflicts["A"], [], self.state())
                self.assertIn(
                    identity, a.leases, f"A lost its selection; {self.state()}"
                )
                self.assertEqual(
                    self.model.database.lock_rows()[identity][0], "alice@PC-1"
                )
                self.assertEqual(a.state(), SynchronizationState.HEALTHY)
                a.deselect(identity)
                self.rounds(count=3)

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


class PlainRefusalTextTests(_LockLifecycleBase):
    """A refusal shows plain wording: the holder when known, else a plain
    sentence; a raw database text is logged once and never shown."""

    LOGGER = "ost_visualizer.application.services.sql_collaboration_coordinator"
    HELD = "This item is being edited by bob on PC-2."
    PLAIN = SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE
    RAW = (
        "[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Transaction "
        "(Process ID 61) was deadlocked on lock resources (1205)"
    )

    def write(self, client, resource=None, **options):
        resource = resource or self.resource
        operation = client.submit(
            "delete",
            (resource,),
            [("delete", resource.lease_identity, None)],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
            **options,
        )
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        return operation.results[-1]

    def raw_lines(self, logs) -> list[str]:
        return [
            record.getMessage()
            for record in logs.records
            if self.RAW in record.getMessage()
            or (record.exc_info and self.RAW in str(record.exc_info[1]))
        ]

    @contextlib.contextmanager
    def captured(self):
        """Every record of the coordinator's logger, none required."""
        handler = _Records()
        log = logging.getLogger(self.LOGGER)
        level = log.level
        log.addHandler(handler)
        log.setLevel(logging.DEBUG)
        try:
            yield handler
        finally:
            log.removeHandler(handler)
            log.setLevel(level)

    def test_a_raw_select_or_write_refusal_is_plain_and_logged_once(self):
        a, _b = self.clients
        before = self.model.database.snapshot()
        for name in ("select", "write"):
            with self.subTest(name), self.assertLogs(self.LOGGER, "DEBUG") as logs:
                a.store.arm("acquire_locks", DatabaseCatalogError(self.RAW))
                if name == "select":
                    self.select(a)
                    shown, holder = a.refusals[-1], None
                else:
                    result = self.write(a)
                    self.assertEqual(
                        result.outcome_status,
                        MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                    )
                    shown, holder = result.message, result.lock_holder
                self.assertEqual(shown, self.PLAIN)
                self.assertIsNone(holder)
                self.assertEqual(len(self.raw_lines(logs)), 1, logs.output)
        self.assertEqual(self.model.database.snapshot(), before)
        self.assertEqual(self.model.database.lock_rows(), {}, self.state())

    def test_a_raw_refusal_with_a_known_holder_names_the_holder(self):
        a, _b = self.clients
        holder = LockHolder("bob", "PC-2")
        a.store.arm("acquire_locks", DatabaseCatalogError(self.RAW, lock_holder=holder))
        self.select(a)
        self.assertEqual(a.refusals[-1], self.HELD)
        a.store.arm("acquire_locks", DatabaseCatalogError(self.RAW, lock_holder=holder))
        result = self.write(a)
        self.assertEqual((result.message, result.lock_holder), (self.HELD, holder))

    def test_a_plain_refusal_is_shown_as_it_is_without_a_log(self):
        a, _b = self.clients
        plain = COLLABORATION_STORE_MESSAGE_ANOTHER_USER_IS_SAVING_A_CHANGE
        a.store.arm("acquire_locks", DatabaseCatalogError(plain))
        with self.assertNoLogs(self.LOGGER, "WARNING"):
            self.select(a)
        self.assertEqual(a.refusals[-1], plain)

    def test_a_writer_refusal_names_the_holder_and_never_shows_raw_text(self):
        a, _b = self.clients
        holder = LockHolder("bob", "PC-2")
        cases = (
            ("held", self.HELD, holder, self.HELD, 0),
            ("raw with holder", self.RAW, holder, self.HELD, 0),
            ("raw", self.RAW, None, self.PLAIN, 1),
        )
        before = self.model.database.snapshot()
        for index, (label, reason, refusal_holder, shown, logged) in enumerate(cases):
            resource = entity("takeoff", f"90{index}")
            with self.subTest(label), self.captured() as logs:
                conflict = SynchronizationConflict(
                    a.database_id,
                    resource,
                    reason,
                    kind=SynchronizationConflictKind.LEASE,
                    lock_holder=refusal_holder,
                )
                result = self.write(
                    a,
                    resource,
                    writer_refusal=MutationExecutionResult(
                        outcome_status=MutationOutcomeStatus.CONFLICT,
                        message=reason,
                        conflict=conflict,
                    ),
                )
                self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
                self.assertEqual(result.message, shown)
                self.assertEqual(result.lock_holder, refusal_holder)
                self.assertEqual(len(self.raw_lines(logs)), logged, logs.output)
            self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(self.model.database.snapshot(), before)
        self.rounds(lambda: not self.model.database.lock_rows())
        self.assertEqual(self.model.database.lock_rows(), {}, self.state())


class LockRefusalWithoutReloadTests(_LockLifecycleBase):
    """A writer's lock refusal is not stale data: the refused session keeps its
    view, its selection lock and an empty queue, and does not reload. A stale
    revision publishes its conflict for the status notice and catch-up."""

    def conflicts(self, client) -> list[dict]:
        seen: list[dict] = []

        def record(**payload):
            seen.append(payload)

        client.events.subscribe(AppEvents.SYNCHRONIZATION_CONFLICT, record)
        return seen

    def refused_move(self, client, kind, holder=None):
        identity = self.resource.lease_identity
        conflict = SynchronizationConflict(
            client.database_id,
            self.resource,
            "held",
            kind=kind,
            lock_holder=holder,
        )
        operation = client.submit(
            "move takeoff",
            (self.resource,),
            [("update", identity, {"x": 75}, None)],
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            use_lease=client.leases[identity],
            writer_refusal=MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.CONFLICT,
                message="held",
                conflict=conflict,
            ),
        )
        self.rounds(lambda: bool(operation.results))
        self.assertTrue(operation.results, self.state())
        return operation.results[-1]

    def test_a_lock_refusal_keeps_the_view_the_lock_and_the_queue(self):
        a, _b = self.clients
        identity = self.resource.lease_identity
        self.assertTrue(self.select(a), self.state())
        seen = self.conflicts(a)
        local = dict(a.reconciliation.local)
        before = self.model.database.snapshot()
        holder = LockHolder("bob", "PC-2")

        result = self.refused_move(a, SynchronizationConflictKind.LEASE, holder)
        self.rounds(count=10)

        self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(
            (result.message, result.lock_holder),
            ("This item is being edited by bob on PC-2.", holder),
        )
        self.assertEqual(seen, [], "a lock refusal publishes no reload conflict")
        status = a.capabilities.collaboration_status(a.database_id)
        self.assertNotEqual(status.state, SynchronizationState.CONFLICTED)
        self.assertNotIn(self.resource, status.conflicted_resources)
        self.assertIn(identity, a.leases, self.state())
        self.assertEqual(self.model.database.lock_rows()[identity][0], "alice@PC-1")
        self.assertEqual(a.reconciliation.local, local)
        self.assertEqual(a.pending.for_database(a.database_id), ())
        self.assertEqual(self.model.database.snapshot(), before)
        self.assertEqual(
            self.move(a, 80).outcome_status, MutationOutcomeStatus.COMMITTED
        )

    def test_a_stale_revision_publishes_its_conflict(self):
        a, _b = self.clients
        self.assertTrue(self.select(a), self.state())
        seen = self.conflicts(a)

        result = self.refused_move(
            a, SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY
        )

        self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(len(seen), 1, seen)
        self.assertFalse(seen[0]["blocks_database"])
        self.assertTrue(self.model.settle(), self.state())


class StaleWriteIsDroppedTests(_LockLifecycleBase):
    """2026-12-18: on two real coordinators, a write refused for a stale
    revision is dropped with a short status message and no dialog, and the
    session keeps its selection, its open editor and its locks; no reload.
    tests/integration/sql/test_stale_write_catch_up.py covers the catch-up."""

    refused_move = LockRefusalWithoutReloadTests.refused_move

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        super().setUp()
        self.dialogs = []
        self.created = []
        report = patch.object(
            messagebox,
            "_report",
            side_effect=lambda *args, **_kwargs: self.dialogs.append(args),
        )
        report.start()
        self.addCleanup(report.stop)
        module = "ost_visualizer.presentation.coordinators.ui_event_coordinator"

        class Dialog:
            def __init__(dialog, _icons, message, actions, _parent):
                self.created.append((message, actions))

            @staticmethod
            def selected_action():
                return None

        for target, value in (
            ("SynchronizationConflictDialog", Dialog),
            ("exec_with_ost_blocking", lambda *_args: None),
            ("delete_later_if_valid", lambda *_args: None),
            ("isValid", lambda *_args: True),
        ):
            patcher = patch(f"{module}.{target}", value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ui(self, client):
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        panel.set_collaboration_state("healthy", "")
        ui = UIEventCoordinator.__new__(UIEventCoordinator)
        ui._sql_collaboration = client.coordinator
        ui._status_panel = panel
        ui._icon_provider = None
        ui.main_window = None
        ui.event_bus = client.events
        ui._prepare_for_modal_mutation_error = lambda _database_id: None
        ui._deferred_persistence = SimpleNamespace(
            cancel_for_file=lambda _id: None,
            give_up_held_saves=lambda _id: None,
            give_up_saves=lambda _id: None,
            hold_file=lambda _id: None,
            release_file=lambda _id: None,
            held_count=lambda _id: 0,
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
        return panel

    def test_a_stale_write_is_dropped_without_a_dialog_or_a_reload(self):
        a, _b = self.clients
        self.assertTrue(self.select(a), self.state())
        panel = self.ui(a)
        shown = []
        panel.plan_edit_notice_label.setText = shown.append
        result = self.refused_move(
            a, SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY
        )
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(self.created, [])
        self.assertEqual(self.dialogs, [])
        self.assertEqual(
            shown,
            [
                UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED.format(
                    item=UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF
                )
            ],
        )
        self.assertTrue(
            self.rounds(lambda: a.state() == SynchronizationState.HEALTHY),
            a.states[-5:],
        )
        self.assertTrue(self.model.settle(), self.state())
        self.assertEqual(convergence_violations(self.model), [])

    def test_an_open_editor_stays_open_without_a_dialog(self):
        a, _b = self.clients
        self.assertTrue(self.select(a), self.state())
        a.open_dialog("edit condition", (self.conditions[0],))
        self.rounds(lambda: "edit condition" in a.dialogs)
        self.assertIn("edit condition", a.dialogs, self.state())
        self.ui(a)
        self.refused_move(a, SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY)
        self.rounds(count=5)
        self.assertEqual(self.created, [])
        self.assertEqual(self.dialogs, [])
        self.assertIn("edit condition", a.dialogs, self.state())
        self.assertIn(self.resource.lease_identity, a.leases, self.state())
        a.close_dialog("edit condition")


class StalePollHolderTests(_LockLifecycleBase):
    def test_the_poll_tells_the_other_session_who_holds_each_lock(self):
        a, b = self.clients
        self.select(b)
        self.assertTrue(
            self.rounds(
                lambda: (
                    a.capabilities.lock_holder(a.database_id, self.resource) is not None
                )
            ),
            self.state(),
        )
        self.assertEqual(
            a.capabilities.lock_holder(a.database_id, self.resource),
            LockHolder("bob", "PC-2"),
        )
        self.assertFalse(a.capabilities.is_editable(a.database_id, self.resource))
        b.deselect_all()
        self.assertTrue(
            self.rounds(
                lambda: a.capabilities.lock_holder(a.database_id, self.resource) is None
            ),
            self.state(),
        )
        self.assertTrue(a.capabilities.is_editable(a.database_id, self.resource))


class DeleteBidAcrossSessionsTests(unittest.TestCase):
    """Delete Bid on two sessions: the real SqlProjectWriter deletes one bid's
    rows of a generated v1 database inside the model commit, the other session
    follows through the feed, and the other bid stays as it was."""

    DELETED = 7
    KEPT = 9

    def setUp(self):
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        for bid in (self.DELETED, self.KEPT):
            self.model.seed_bid(takeoffs=2, bid=bid)
        self.data = V1SqliteDatabase()
        self.addCleanup(self.data.close)
        shared = seed_global_rows(self.data)
        self.trees = {
            bid: seed_bid_tree(self.data, bid, shared)
            for bid in (self.DELETED, self.KEPT)
        }
        self.writer = sql_writer_on(self.data)
        self.a = self.model.add_client("A", user="alice", computer="PC-1")
        self.b = self.model.add_client("B", user="bob", computer="PC-2")
        for client in (self.a, self.b):
            self.model.open(client)

    def _close(self):
        self.assertEqual(self.model.close(), [])

    def takeoff_of(self, bid: int) -> ResourceRef:
        uid = next(
            key[1]
            for key in sorted(self.model.database.bid_rows(bid))
            if key[0] == "takeoff"
        )
        return ResourceRef("takeoff", uid, bid)

    def delete_bid(self):
        writes = []

        def data_writer():
            writes.append(self.data.rows("Bids"))
            if not self.writer.delete_bids("db", [str(self.DELETED)]):
                raise AssertionError(writes)

        operation = self.a.submit(
            "delete bid",
            (ResourceRef("bid", str(self.DELETED), self.DELETED),),
            [("delete_bid", self.DELETED)],
            data_writer=data_writer,
        )
        for _ in range(40):
            self.model.round()
            if operation.results:
                break
        self.assertTrue(operation.results)
        return operation.results[-1], writes

    def test_the_writer_deletes_one_bid_and_the_other_session_follows(self):
        kept_takeoff = self.takeoff_of(self.KEPT)
        self.b.select(kept_takeoff)
        for _ in range(10):
            self.model.round()
        self.assertIn(kept_takeoff.lease_identity, self.b.leases)
        kept_rows = self.model.database.bid_rows(self.KEPT)
        kept_data = {
            table: self.data.rows(table, "UID=?", self.trees[self.KEPT][table])
            for table in bid_owned_tables()
        }
        global_data = {
            table.name: self.data.rows(table.name)
            for table in V1_MODEL.tables
            if table.name not in set(bid_owned_tables())
        }
        deleted_keys = set(self.model.database.bid_rows(self.DELETED))
        self.assertIn(("bid", str(self.DELETED)), deleted_keys)
        self.assertEqual(
            set(self.b.reconciliation.local) & deleted_keys,
            deleted_keys,
            "B starts with the bid it will see deleted",
        )

        result, writes = self.delete_bid()

        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(len(writes), 1, "the writer runs once, for one bid")
        self.assertTrue(self.model.settle())
        for table in bid_owned_tables():
            with self.subTest(table=table):
                self.assertEqual(
                    self.data.count(table, "UID=?", self.trees[self.DELETED][table]),
                    0,
                )
                self.assertEqual(
                    self.data.rows(table, "UID=?", self.trees[self.KEPT][table]),
                    kept_data[table],
                )
        for table, rows in global_data.items():
            with self.subTest(global_table=table):
                self.assertEqual(self.data.rows(table), rows)
        feed = [
            (change.resource.lease_identity, change.operation.value)
            for change in self.model.database.changes
        ]
        self.assertEqual(
            feed,
            [
                (("bid", str(self.DELETED)), "delete"),
                (("projects_collection", "database"), "update"),
            ],
            "the feed carries what Delete Bid records",
        )
        self.assertEqual(self.model.database.bid_rows(self.DELETED), {})
        self.assertLessEqual(deleted_keys, self.model.database.deleted)
        self.assertEqual(set(self.b.reconciliation.local) & deleted_keys, set())
        self.assertIn("remote", self.b.reconciliation.applied)
        self.assertEqual(convergence_violations(self.model), [])
        self.assertEqual(self.model.database.bid_rows(self.KEPT), kept_rows)
        self.assertEqual(
            self.model.database.lock_rows().keys(), {kept_takeoff.lease_identity}
        )
        self.assertEqual(
            self.model.database.lock_rows()[kept_takeoff.lease_identity][0],
            "bob@PC-2",
        )
        self.assertIn(kept_takeoff.lease_identity, self.b.leases)
        self.b.deselect_all()
        self.assertTrue(self.model.settle())
        self.assertEqual(residue_violations(self.model), [])
        self.assertEqual(self.model.database.lock_rows(), {})
        self.assertNotEqual(self.DELETED, BID)

    def test_a_session_editing_the_bid_blocks_the_delete_until_it_lets_go(self):
        held = self.takeoff_of(self.DELETED)
        self.b.select(held)
        for _ in range(10):
            self.model.round()
        self.assertIn(held.lease_identity, self.b.leases)
        before_rows = self.data.rows("Bids")
        before_local = dict(self.b.reconciliation.local)
        conflicts = []
        self.b.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT,
            lambda **payload: conflicts.append(payload),
        )

        refused, writes = self.delete_bid()

        self.assertEqual(refused.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(writes, [], "nothing runs while another session edits")
        self.assertEqual(self.data.rows("Bids"), before_rows)
        self.assertEqual(self.b.reconciliation.local, before_local)
        self.assertIn(held.lease_identity, self.b.leases)
        self.assertEqual(conflicts, [])

        self.b.deselect_all()
        self.assertTrue(self.model.settle())
        result, writes = self.delete_bid()
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(len(writes), 1)
        self.assertTrue(self.model.settle())
        deleted_keys = set(before_local) & self.model.database.deleted
        self.assertIn(("bid", str(self.DELETED)), deleted_keys)
        self.assertEqual(
            {
                key
                for key, row in self.b.reconciliation.local.items()
                if row_bid(row) == self.DELETED
            },
            set(),
        )
        self.assertEqual(self.b.leases, {})
        self.assertEqual(self.model.database.lock_rows(), {})
        self.assertEqual(residue_violations(self.model), [])
        self.assertEqual(convergence_violations(self.model), [])

    def bid_keys(self, client) -> set:
        return {key for key in client.reconciliation.local if key[0] == "bid"}

    def test_the_bid_list_follows_in_every_session(self):
        for client in (self.a, self.b):
            self.assertEqual(
                self.bid_keys(client),
                {("bid", str(self.DELETED)), ("bid", str(self.KEPT))},
            )
        result, _writes = self.delete_bid()
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertTrue(self.model.settle(), self.model.database.lock_rows())
        for client in (self.a, self.b):
            with self.subTest(client.name):
                self.assertEqual(self.bid_keys(client), {("bid", str(self.KEPT))})
                self.assertEqual(
                    {
                        key
                        for key, row in client.reconciliation.local.items()
                        if row_bid(row) == self.DELETED
                    },
                    set(),
                )
        self.assertEqual(convergence_violations(self.model), [])

    def test_a_queued_edit_for_the_deleted_bid_is_refused_and_nothing_returns(self):
        takeoff = self.takeoff_of(self.DELETED)
        result, _writes = self.delete_bid()
        self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        feed = len(self.model.database.changes)
        operation = self.b.submit(
            "move takeoff",
            (takeoff,),
            [("update", takeoff.lease_identity, {"x": 5}, None)],
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
        )
        for _ in range(40):
            self.model.round()
            if operation.results:
                break
        self.assertTrue(operation.results, self.model.database.lock_rows())
        refused = operation.results[-1]

        self.assertEqual(refused.outcome_status, MutationOutcomeStatus.CONFLICT)
        self.assertEqual(
            refused.message, WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER
        )
        self.assertEqual(
            refused.conflict.kind, SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY
        )
        self.assertTrue(self.model.settle(), self.model.database.lock_rows())
        self.assertEqual(len(self.model.database.changes), feed, "nothing applied")
        self.assertEqual(self.model.database.bid_rows(self.DELETED), {})
        self.assertNotIn(takeoff.lease_identity, self.b.reconciliation.local)
        self.assertEqual(self.bid_keys(self.b), {("bid", str(self.KEPT))})
        for table in bid_owned_tables():
            with self.subTest(table=table):
                self.assertEqual(
                    self.data.count(table, "UID=?", self.trees[self.DELETED][table]),
                    0,
                )
        self.assertEqual(self.model.database.lock_rows(), {})
        self.assertEqual(_drafts(self.b), [])
        self.assertEqual(self.b.pending.for_database(self.b.database_id), ())
        self.assertNotEqual(
            self.b.capabilities.collaboration_status(self.b.database_id).state,
            SynchronizationState.CONFLICTED,
        )
        self.assertEqual(convergence_violations(self.model), [])
        self.assertEqual(residue_violations(self.model), [])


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
