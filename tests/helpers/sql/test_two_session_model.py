"""The two-session model must itself be strict before seeds can be trusted."""

import threading
import time
import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
    QueuedMutationRequest,
    ResourceRef,
    SynchronizationState,
)
from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
)
from ost_visualizer.shared.texts import (
    LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR,
)
from tests.helpers.sql import two_session_model
from tests.helpers.sql.two_session_model import (
    BID,
    ModelDatabase,
    ModelRefusal,
    ModelStore,
    Turnstile,
    TwoSessionModel,
    collection,
    convergence_violations,
    entity,
    perform,
    random_sequence,
    residue_violations,
    run_sequence,
    terminal_violations,
)


def _request(*resources):
    return QueuedMutationRequest(
        database_id="model",
        operation_id=str(uuid.uuid4()),
        mutation_type=CollaborationMutationType.PROJECT_WRITE,
        owning_surface="test",
        resources=resources or (collection("takeoff"),),
        payload={"test": str(uuid.uuid4())},
    )


_LIVE_FIELDS = {
    "page": ("name",),
    "condition": ("name",),
    "cover_sheet": ("estimator",),
    "layer": ("name", "order", "show"),
    "takeoff": ("x",),
}
_SEEDED_LIVE = {
    "page": [("P0",), ("P1",)],
    "condition": [("C0",), ("C1",)],
    "cover_sheet": [("E",)],
    "layer": [("Layer A", 0, True), ("Layer B", 1, True)],
    "takeoff": [(0,), (1,), (2,)],
}
_ACTION_RESULTS = {
    "wait": {},
    "create_takeoff": {"takeoff": [(0,), (1,), (2,), (4,)]},
    "edit_takeoff": {"takeoff": [(0,), (2,), (4,)]},
    "delete_takeoffs": {"takeoff": [(0,)]},
    "rename_page": {"page": [("P1",), ("R4",)]},
    "rename_condition": {"condition": [("C1",), ("R4",)]},
    "toggle_layer": {"layer": [("Layer A", 0, False), ("Layer B", 1, True)]},
    "create_condition": {"condition": [("C0",), ("C1",), ("N4",)]},
    "delete_page": {"page": [("P1",)], "takeoff": [(1,)]},
    "delete_condition": {"condition": [("C1",)], "takeoff": [(1,)]},
    "cover_sheet": {"cover_sheet": [("E4",)]},
}


def _live_values(model):
    values = {kind: [] for kind in _LIVE_FIELDS}
    for (kind, _uid), row in model.database.snapshot().items():
        if kind in _LIVE_FIELDS:
            values[kind].append(tuple(row[field] for field in _LIVE_FIELDS[kind]))
    return {kind: sorted(rows) for kind, rows in values.items()}


class TurnstileTests(unittest.TestCase):
    def test_a_parked_waiter_runs_exactly_once_per_grant(self):
        turnstile = Turnstile()
        passes = []

        def worker():
            for _ in range(2):
                turnstile.wait(5)
                passes.append(time.monotonic())

        thread = threading.Thread(target=worker)
        thread.start()
        deadline = time.monotonic() + 2
        while not turnstile.is_parked() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertEqual(passes, [])
        turnstile.grant()
        deadline = time.monotonic() + 2
        while len(passes) < 1 and time.monotonic() < deadline:
            time.sleep(0.001)
        time.sleep(0.05)
        self.assertEqual(len(passes), 1)
        turnstile.release_all()
        thread.join(2)
        self.assertEqual(len(passes), 2)


class ModelDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.database = ModelDatabase()
        self.page = self.database.seed("page", {"name": "P"})
        self.condition = self.database.seed("condition", {"name": "C"})
        self.takeoff = self.database.seed(
            "takeoff", {"page": self.page, "condition": self.condition}
        )
        self.database.server.start("session-a")
        self.database.server.start("session-b")

    def test_an_operation_sent_again_answers_its_stored_result(self):
        request = _request()
        steps = [
            ("create", "takeoff", {"page": self.page, "condition": self.condition})
        ]
        created = self.database.commit("session-a", request, steps)
        self.assertEqual(len(created), 1)
        rows = self.database.snapshot()
        self.database.server.acquire("session-b", request.resources)
        for session in ("session-a", "expired"):
            with self.subTest(session=session):
                self.assertEqual(self.database.commit(session, request, steps), created)
        self.assertEqual(self.database.version, 1)
        self.assertEqual(self.database.snapshot(), rows)
        self.assertEqual(self.database.commit_attempts[request.operation_id], 3)
        with self.assertRaises(ModelRefusal) as refused:
            self.database.commit(
                "session-a", replace(request, payload={"test": "other"}), steps
            )
        self.assertEqual(refused.exception.status, MutationOutcomeStatus.CONFLICT)

    def test_another_sessions_lock_is_a_conflict_and_a_deleted_row_is_refused(self):
        resource = entity("takeoff", self.takeoff)
        self.database.server.acquire("session-b", (resource,))
        with self.assertRaises(ModelRefusal) as conflict:
            self.database.commit(
                "session-a",
                _request(resource),
                [("update", resource.lease_identity, {"x": 1}, None)],
            )
        self.assertEqual(conflict.exception.status, MutationOutcomeStatus.CONFLICT)
        with self.assertRaises(ModelRefusal) as refused:
            self.database.commit(
                "session-a",
                _request(),
                [("update", ("takeoff", "missing"), {"x": 1}, None)],
            )
        self.assertEqual(refused.exception.status, MutationOutcomeStatus.REJECTED)

    def test_a_page_delete_cascades_to_its_takeoffs(self):
        self.database.commit(
            "session-a",
            _request(entity("page", self.page)),
            [("delete", ("page", self.page), None)],
        )
        self.assertNotIn(("takeoff", self.takeoff), self.database.rows)
        self.assertIn(("takeoff", self.takeoff), self.database.deleted)

    def test_hydration_reads_the_rows_as_they_are_now(self):
        store = ModelStore(self.database)
        request = _request(entity("takeoff", self.takeoff))
        self.database.commit(
            "session-a",
            request,
            [("update", ("takeoff", self.takeoff), {"x": 5}, None)],
        )
        self.database.commit(
            "session-b",
            _request(entity("takeoff", self.takeoff)),
            [("delete", ("takeoff", self.takeoff), None)],
        )
        hydrated = store.hydrate_operation("model", request.operation_id)
        self.assertEqual([change.payload for change in hydrated.batch.changes], [""])
        poll = store.poll_changes("model", 0, 100, "session-a")
        self.assertEqual(
            [change.source_session_id for change in poll.remote_batch.batch.changes],
            ["session-b"],
        )
        self.assertEqual(poll.observed_batch.delivered_through_version, 2)


class TwoSessionModelTests(unittest.TestCase):
    def test_two_clients_open_with_distinct_sessions_and_converge(self):
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        a, b = model.add_client("A"), model.add_client("B")
        model.open(a)
        model.open(b)
        self.assertNotEqual(
            a.runtime().session.session_id, b.runtime().session.session_id
        )
        self.assertEqual(a.state(), SynchronizationState.HEALTHY)
        self.assertTrue(model.settle())
        self.assertEqual(a.reconciliation.local, model.database.snapshot())
        self.assertEqual(b.reconciliation.local, model.database.snapshot())

    def test_each_presentation_action_commits_its_own_write(self):
        for name, changed in _ACTION_RESULTS.items():
            with self.subTest(action=name):
                model = TwoSessionModel()
                self.addCleanup(model.close)
                model.seed_bid()
                client = model.add_client("A")
                model.open(client)
                perform(model, client, name, 4)
                self.assertTrue(model.settle())
                self.assertEqual(_live_values(model), {**_SEEDED_LIVE, **changed})

    def test_an_unknown_action_is_refused(self):
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        client = model.add_client("A")
        with self.assertRaisesRegex(AssertionError, "unknown operation teleport"):
            perform(model, client, "teleport", 0)

    def test_a_seed_always_gives_the_same_sequence(self):
        self.assertEqual(random_sequence(7), random_sequence(7))
        self.assertNotEqual(random_sequence(7), random_sequence(8))


class ModelWriterRuleTests(unittest.TestCase):
    """The refusals the real writer makes and the model must make as well."""

    def setUp(self):
        self.database = ModelDatabase()
        self.database.seed("bid", {"name": "Bid"}, uid=str(BID))
        self.takeoff = self.database.seed("takeoff", {"x": 0}, bid=BID)
        self.database.server.start("session-a")
        self.database.server.start("session-b")

    def refused(self, request, steps, session="session-a", **options):
        with self.assertRaises(ModelRefusal) as refusal:
            self.database.commit(session, request, steps, **options)
        self.assertEqual(self.database.version, 0)
        self.assertEqual(self.database.changes, [])
        return refusal.exception

    def test_an_update_from_an_old_version_is_a_conflict(self):
        self.database.rows[("takeoff", self.takeoff)]["version"] = 3
        resource = entity("takeoff", self.takeoff)
        update = ("update", ("takeoff", self.takeoff), {"x": 1})
        refusal = self.refused(_request(resource), [(*update, 2)])
        self.assertEqual(refusal.status, MutationOutcomeStatus.CONFLICT)
        self.database.commit("session-a", _request(resource), [(*update, 3)])
        self.assertEqual(self.database.rows[("takeoff", self.takeoff)]["x"], 1)

    def test_a_bid_is_not_written_while_another_session_edits_inside_it(self):
        self.database.server.acquire("session-b", (entity("takeoff", self.takeoff),))
        request = _request(ResourceRef("bid", str(BID)))
        refusal = self.refused(request, [("delete_bid", BID)])
        self.assertEqual(refusal.status, MutationOutcomeStatus.CONFLICT)
        self.database.commit("session-b", request, [("delete_bid", BID)])
        self.assertEqual(self.database.rows, {})

    def test_only_a_write_that_removes_the_bid_looks_at_the_locks_inside_it(self):
        self.database.server.acquire("session-b", (entity("takeoff", self.takeoff),))
        self.database.commit(
            "session-a",
            _request(ResourceRef("bid", str(BID), BID)),
            [("update", ("bid", str(BID)), {"name": "Renamed"}, None)],
        )
        self.assertEqual(self.database.rows[("bid", str(BID))]["name"], "Renamed")

    def test_content_is_not_written_while_another_session_holds_the_bid(self):
        self.database.server.acquire("session-b", (ResourceRef("bid", str(BID), BID),))
        resource = entity("takeoff", self.takeoff)
        steps = [("update", resource.lease_identity, {"x": 1}, None)]
        request = _request(resource)
        refusal = self.refused(request, steps)
        self.assertEqual(refusal.status, MutationOutcomeStatus.CONFLICT)
        other = ResourceRef("takeoff", self.takeoff, BID + 1)
        self.database.commit("session-a", _request(other), steps)
        self.database.commit("session-b", request, steps)
        self.assertEqual(self.database.version, 2)

    def test_content_of_a_deleted_bid_is_refused(self):
        self.database.rows.clear()
        self.database.deleted.add(("bid", str(BID)))
        refusal = self.refused(_request(), [("create", "takeoff", {"x": 1})])
        self.assertEqual(refusal.status, MutationOutcomeStatus.CONFLICT)
        self.assertIsNotNone(refusal.conflict)

    def test_a_lock_token_must_still_belong_to_the_session(self):
        resource = entity("takeoff", self.takeoff)
        ((_resource, token),) = self.database.server.acquire("session-a", (resource,))
        steps = [("update", ("takeoff", self.takeoff), {"x": 1}, None)]
        for required in (("other",), (token, "other")):
            with self.subTest(required=required):
                refusal = self.refused(_request(resource), steps, required=required)
                self.assertEqual(refusal.status, MutationOutcomeStatus.CONFLICT)
        self.database.commit(
            "session-a", _request(resource), steps, consumed=(token,), required=(token,)
        )
        self.assertEqual(self.database.lock_rows(), {})

    def test_an_expired_session_cannot_commit(self):
        with self.assertRaises(DatabaseCatalogError) as expired:
            self.database.commit("session-c", _request(), [])
        self.assertTrue(expired.exception.session_expired)

    def test_a_create_needs_the_items_it_refers_to(self):
        fields = {"x": 1, "_requires": [("page", "missing")]}
        refusal = self.refused(_request(), [("create", "takeoff", fields)])
        self.assertEqual(refusal.status, MutationOutcomeStatus.REJECTED)


class ResentOperationTests(unittest.TestCase):
    def test_a_client_gets_the_stored_result(self):
        model = TwoSessionModel()
        self.addCleanup(model.close)
        model.seed_bid()
        client = model.add_client("A")
        model.open(client)
        self.assertTrue(model.settle())
        steps = [("create", "condition", {"name": "New"})]
        resources = (collection("condition"),)
        first = client.submit("create", resources, steps)
        self.assertTrue(model.settle())
        version = model.database.version
        again = client.submit(
            "create", resources, steps, operation_id=first.operation_id
        )
        self.assertTrue(model.settle())
        for operation in (first, again):
            (result,) = operation.results
            self.assertEqual(result.outcome_status, MutationOutcomeStatus.COMMITTED)
        self.assertEqual(
            again.results[0].created_resource_ids, first.results[0].created_resource_ids
        )
        self.assertEqual(model.database.version, version)
        self.assertEqual(convergence_violations(model), [])


class ModelInvariantTests(unittest.TestCase):
    """The checks the hunts rely on must report a violation that is there."""

    def setUp(self):
        self.model = TwoSessionModel()
        self.addCleanup(self.model.close)
        self.model.seed_bid()
        self.client = self.model.add_client("A")
        self.model.open(self.client)
        self.assertTrue(self.model.settle())
        self.local = self.client.reconciliation.local
        self.takeoff = ("takeoff", self.client.local_uids("takeoff")[0])

    def test_a_settled_model_has_no_violation(self):
        perform(self.model, self.client, "create_condition", 1)
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])
        self.assertEqual(residue_violations(self.model), [])
        self.assertEqual(terminal_violations(self.client), [])

    def test_each_difference_from_the_database_is_reported(self):
        row = self.local.pop(self.takeoff)
        self.assertRegex(
            "".join(convergence_violations(self.model)), r"missing \[\('takeoff'"
        )
        self.local[self.takeoff] = {**row, "x": -1}
        self.assertRegex(
            "".join(convergence_violations(self.model)), r"stale \[\('takeoff'"
        )
        self.local[self.takeoff] = row
        self.local[("page", "ghost")] = {"version": 1}
        self.assertRegex(
            "".join(convergence_violations(self.model)), r"extra \[\('page'"
        )

    def test_a_deleted_item_that_is_shown_again_is_reported(self):
        row = self.local[self.takeoff]
        self.client.submit(
            "delete",
            (entity(*self.takeoff),),
            [("delete", self.takeoff, None)],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
        )
        self.assertTrue(self.model.settle())
        self.assertEqual(convergence_violations(self.model), [])
        self.local[self.takeoff] = row
        self.assertIn("deleted items are back", convergence_violations(self.model)[-1])

    def test_everything_a_selection_leaves_behind_is_reported(self):
        self.client.select(entity(*self.takeoff))
        self.assertTrue(self.model.settle())
        self.assertIn(self.takeoff, self.client.leases)
        found = "\n".join(residue_violations(self.model))
        for text in ("locks left on the server", "runtime still owns", "drafts left"):
            with self.subTest(text=text):
                self.assertIn(text, found)
        self.client.deselect_all()
        self.assertTrue(self.model.settle())
        self.assertEqual(residue_violations(self.model), [])

    def test_unfinished_work_is_reported(self):
        operation = self.client.submit(
            "create", (collection("condition"),), [("create", "condition", {})]
        )
        found = "\n".join(residue_violations(self.model))
        self.assertIn("pending operations left", found)
        self.assertEqual(len(terminal_violations(self.client)), 1)
        self.assertTrue(self.model.settle())
        self.assertEqual(terminal_violations(self.client), [])
        operation.answer(operation.results[-1])
        self.assertIn("operation create reported", terminal_violations(self.client)[0])

    def test_leftover_recovery_records_and_repeated_writes_are_reported(self):
        self.client.journal.records["op"] = object()
        self.client.coordinator._uncertain_callbacks["op"] = object()
        self.model.database.markers["op"] = {}
        self.model.database.commit_attempts["op"] = 2
        found = "\n".join(residue_violations(self.model))
        self.client.journal.records.clear()
        self.client.coordinator._uncertain_callbacks.clear()
        for text in (
            "journal records left 1",
            "recovery callbacks left",
            "operation op reached the database 2 times",
        ):
            with self.subTest(text=text):
                self.assertIn(text, found)

    def test_a_client_that_is_behind_is_not_quiet(self):
        self.assertTrue(self.model.quiet(self.client))
        self.model.database.version += 1
        self.assertFalse(self.model.quiet(self.client))

    def test_pending_work_and_a_client_that_never_rests_are_not_settled(self):
        with patch.object(self.client.pending, "for_database", return_value=("op",)):
            self.assertFalse(self.model.quiet(self.client))
        with patch.object(self.model, "quiet", return_value=False):
            self.assertFalse(self.model.settle(rounds=2))

    def test_a_placer_lock_that_outlives_its_grace_is_reported(self):
        with patch.object(two_session_model, "_placer_locks_held", return_value=True):
            self.assertIn(
                "placer locks still held after their grace",
                residue_violations(self.model),
            )

    def test_a_write_over_an_unseen_change_of_another_user_is_reported(self):
        other = self.model.add_client("B")
        self.model.open(other)
        self.assertTrue(self.model.settle())
        steps = [("update", self.takeoff, {"x": 7}, None)]
        self.model.database.commit(
            other.runtime().session.session_id, _request(entity(*self.takeoff)), steps
        )
        self.client.submit("move", (entity(*self.takeoff),), steps, cache_checked=True)
        self.assertTrue(self.model.settle())
        self.assertEqual(
            self.model.database.overwrites, [f"move over {self.takeoff} v1"]
        )
        self.client.submit("again", (entity(*self.takeoff),), steps, cache_checked=True)
        self.assertTrue(self.model.settle())
        self.assertEqual(len(self.model.database.overwrites), 1)

    def test_only_a_refusal_without_an_own_draft_is_unjustified(self):
        resource = entity(*self.takeoff)
        message = LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR
        self.client._refused("another reason", (resource,), frozenset())
        self.client._refused(message, (resource,), frozenset({self.takeoff}))
        self.assertEqual(self.client.unjustified_refusals, [])
        self.client._refused(message, (resource,), frozenset())
        self.assertEqual(self.client.unjustified_refusals, [[self.takeoff]])

    def test_a_replayed_sequence_returns_every_kind_of_violation(self):
        checks = {
            "convergence_violations": ["differs"],
            "residue_violations": ["left"],
            "terminal_violations": ["unanswered"],
        }
        with patch.multiple(
            two_session_model,
            **{name: lambda _x, found=found: found for name, found in checks.items()},
        ):
            violations, _model = run_sequence([(0, "wait", 0, 1)])
        self.assertEqual(violations, ["differs", "left", "unanswered", "unanswered"])
        self.assertEqual(run_sequence([(0, "wait", 0, 1)])[0], [])


if __name__ == "__main__":
    unittest.main()
