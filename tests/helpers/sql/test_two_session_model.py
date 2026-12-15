"""The two-session model must itself be strict before seeds can be trusted."""

import threading
import time
import unittest
import uuid

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
    QueuedMutationRequest,
    SynchronizationState,
)
from tests.helpers.sql.two_session_model import (
    ModelDatabase,
    ModelRefusal,
    ModelStore,
    Turnstile,
    TwoSessionModel,
    collection,
    entity,
    perform,
    random_sequence,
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

    def test_a_commit_is_one_version_and_an_operation_commits_once(self):
        request = _request()
        created = self.database.commit(
            "session-a",
            request,
            [("create", "takeoff", {"page": self.page, "condition": self.condition})],
        )
        self.assertEqual(len(created), 1)
        self.assertEqual(self.database.version, 1)
        with self.assertRaises(ModelRefusal) as refused:
            self.database.commit("session-a", request, [])
        self.assertEqual(refused.exception.status, MutationOutcomeStatus.REJECTED)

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


if __name__ == "__main__":
    unittest.main()
