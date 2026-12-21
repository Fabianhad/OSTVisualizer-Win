"""Two sessions write the same bid through the real ProjectWriteService and
BaseWriteService. A shared version table applies the SQL writer's rules to what
each write sends: every expected version must match, and every existence-only
dependency must still be there and not deleted. Each session keeps its own token
cache, so a session that has not caught up yet sends the versions it last saw."""

import itertools
import threading
import unittest
import uuid

from ost_visualizer.application.dtos.collaboration_dtos import (
    ChangeOperation,
    ConcurrencyToken,
    ConflictDependency,
    DatabaseMutationResult,
    MutationOutcomeStatus,
    ResourceRef,
    SynchronizationConflict,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.dtos.update_condition_dto import (
    UpdateConditionResultDto,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.infrastructure.events.event_bus import EventBus
from tests.application.services.test_project_write_service import _Harness
from tests.application.services.write_permission_support import (
    build_project_write_service,
)
from tests.helpers.sql.collaboration import _token_service

DATABASE = _Harness.DATABASE
BID = 7


def ref(resource_type: str, uid: str) -> ResourceRef:
    return ResourceRef(resource_type, uid, BID)


PAGE_20 = ref("page", "20")
PAGE_21 = ref("page", "21")
CONDITION_10 = ref("condition", "10")
CONDITION_11 = ref("condition", "11")
AREA_5 = ref("area", "5")
LAYER = ref("layer", "40")
TAKEOFF_30 = ref("takeoff", "30")
TAKEOFF_31 = ref("takeoff", "31")
TAKEOFF_32 = ref("takeoff", "32")
NOTE = ref("annotation", "text/50")
TAKEOFFS = ref("takeoffs_collection", "7")
ANNOTATIONS = ref("annotations_collection", "7")
SEEDED = (
    ref("bid", "7"),
    PAGE_20,
    PAGE_21,
    CONDITION_10,
    CONDITION_11,
    AREA_5,
    LAYER,
    TAKEOFF_30,
    TAKEOFF_31,
    TAKEOFF_32,
    NOTE,
    TAKEOFFS,
    ANNOTATIONS,
    ref("conditions_collection", "7"),
    ref("pages_collection", "7"),
    ref("layers_collection", "7"),
    ref("areas_collection", "7"),
)


class _Recorder:
    def __init__(self) -> None:
        self.changes = []

    def record(self, resource, operation, *, changed_fields=(), payload=""):
        self.changes.append((resource, operation))


class VersionTable:
    """ostv.EntityVersions shared by both sessions, with the writer's checks.
    A write to an item that was deleted is refused as the writer's own
    in-transaction item checks refuse it, even when its version still matches."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.rows: dict[ResourceRef, list] = {}
        self._tokens = itertools.count(1)
        self.commits: list[tuple] = []
        self.refusals: list[tuple] = []
        for resource in SEEDED:
            self.rows[resource] = [next(self._tokens), False]

    def token(self, resource):
        row = self.rows.get(resource)
        return None if row is None else ConcurrencyToken(row[0].to_bytes(8, "big"))

    def exists(self, resource) -> bool:
        row = self.rows.get(resource)
        return row is not None and not row[1]

    def change(self, resource, *, deleted=False) -> None:
        with self.lock:
            self.rows[resource] = [next(self._tokens), deleted]

    def read_database_versions(self, _database_id):
        return {}

    def read_bid_versions(self, _database_id, bid_uid):
        with self.lock:
            return {
                resource: self.token(resource)
                for resource in self.rows
                if resource.bid_uid == int(bid_uid)
            }

    def read_resource_versions(self, _database_id, resources):
        with self.lock:
            return {
                resource: self.token(resource)
                for resource in resources
                if resource in self.rows
            }

    def execute(self, session, request, operation):
        with self.lock:
            refusal = self._refusal(request)
            if refusal is not None:
                self.refusals.append((session, request, refusal.resource))
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.CONFLICT,
                    conflict=refusal,
                )
            recorder = _Recorder()
            value = operation(recorder)
            resulting = {}
            for resource, change in recorder.changes:
                self.rows[resource] = [
                    next(self._tokens),
                    change == ChangeOperation.DELETE,
                ]
                resulting[resource] = self.token(resource)
            self.commits.append((session, request))
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED,
                value=value,
                resulting_versions=resulting,
            )

    def _refusal(self, request):
        for expected in request.expected_versions:
            actual = self.token(expected.resource)
            if actual != expected.expected:
                return SynchronizationConflict(
                    request.database_id,
                    expected.resource,
                    "stale",
                    expected=expected.expected,
                    actual=actual,
                )
        for resource in request.required_existing:
            if not self.exists(resource):
                return SynchronizationConflict(request.database_id, resource, "deleted")
        for resource in request.resources:
            if resource in self.rows and not self.exists(resource):
                return SynchronizationConflict(
                    request.database_id, resource, "item deleted"
                )
        return None


class _SessionExecutor:
    def __init__(self, table: VersionTable, name: str) -> None:
        self.table = table
        self.name = name
        self.requests = []

    def execute(self, request, operation):
        self.requests.append(request)
        return self.table.execute(self.name, request, operation)

    def verify_plan_items_exist(self, *_args, **_kwargs):
        return None

    def verify_takeoff_reassignment(self, *_args, **_kwargs):
        return None


class Session:
    """One computer: its own token cache over the shared version table."""

    def __init__(self, table: VersionTable, name: str) -> None:
        harness = _Harness(
            results={
                "insert_takeoffs": lambda _db, _bid, specs, **_k: [
                    str(900 + index) for index, _spec in enumerate(specs)
                ],
                "update_condition": UpdateConditionResultDto(success=True),
            }
        )
        self.provider = harness.provider
        self.executor = _SessionExecutor(table, name)
        self.tokens, _drafts = _token_service(table)
        arguments = dict(harness.constructor_arguments)
        arguments["mutation_executor"] = self.executor
        arguments["concurrency_tokens"] = self.tokens
        self.conflicts = []
        self.events = EventBus()
        self.events.subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT,
            lambda **payload: self.conflicts.append(payload),
        )
        arguments["event_bus"] = self.events
        self.service = build_project_write_service(**arguments)
        self.catch_up()

    def catch_up(self) -> None:
        self.tokens.load_bid(DATABASE, str(BID))

    def run(self, queue) -> MutationOutcomeStatus:
        queue(self.service)
        _request, execute, _callback = self.provider.requests[-1]
        return execute().outcome_status

    def last_request(self):
        return self.executor.requests[-1]


def _ignore(_result) -> None:
    return None


def move_note(service):
    service.queue_plan_geometry(
        DATABASE,
        str(BID),
        _ignore,
        annotation_positions=[("50", "text", [1.0, 2.0, 3.0, 4.0])],
        page_uids=("20",),
        dependency_resources=(LAYER,),
    )


def move_takeoff(service):
    service.queue_plan_geometry(
        DATABASE,
        str(BID),
        _ignore,
        takeoff_positions=[("32", [1.0, 2.0, 3.0, 4.0])],
        page_uids=("21",),
        dependency_resources=(CONDITION_11,),
    )


def delete_takeoff(service):
    service.queue_plan_items_delete(
        DATABASE, str(BID), ["32"], [], _ignore, page_uids=("21",)
    )


def delete_note(service):
    service.queue_plan_items_delete(
        DATABASE, str(BID), [], [("50", "text")], _ignore, page_uids=("20",)
    )


def place_takeoff(service, condition_uid="10", page_uid="20"):
    service.queue_takeoff_placement(
        DATABASE,
        str(BID),
        [
            InsertTakeoffSpec(
                condition_uid=condition_uid,
                page_uid=page_uid,
                area_uid="5",
                position=[1.0, 2.0, 3.0, 4.0],
            )
        ],
        str(uuid.uuid4()),
        _ignore,
    )


def reassign_area(service):
    service.queue_plan_properties(
        DATABASE,
        str(BID),
        "takeoff_area",
        [("32", "5")],
        _ignore,
        page_uids=("21",),
        dependency_resources=(AREA_5,),
    )


def reassign_condition(service, target="10"):
    service.queue_plan_properties(
        DATABASE,
        str(BID),
        "takeoff_condition",
        [("32", target)],
        _ignore,
        page_uids=("21",),
        dependency_resources=(ref("condition", target), CONDITION_11),
    )


def change_page_scale(service):
    service.queue_page_settings(
        DATABASE, str(BID), "scale", [("20", 1.0, 2.0)], _ignore
    )


def rename_condition(service):
    service.queue_conditions_update(
        DATABASE, str(BID), ["10"], {"name": "Renamed"}, _ignore
    )


class Spec:
    """What each write really reads, written from the domain and not from the
    write service: its own items and the dependencies whose current value it
    uses are version-checked; the rest only have to exist."""

    def __init__(self, write, own=(), value=(), existing=()) -> None:
        self.write = write
        self.own = tuple(own)
        self.value = tuple(value)
        self.existing = tuple(existing)


SPECS = {
    "move note": Spec(move_note, own=(NOTE,), existing=(PAGE_20, LAYER)),
    "move takeoff": Spec(
        move_takeoff, own=(TAKEOFF_32,), existing=(PAGE_21, CONDITION_11)
    ),
    "delete note": Spec(delete_note, own=(NOTE,), existing=(PAGE_20,)),
    "delete takeoff": Spec(
        delete_takeoff,
        own=(TAKEOFF_32,),
        value=(TAKEOFFS, ANNOTATIONS),
        existing=(PAGE_21,),
    ),
    "place takeoff": Spec(
        place_takeoff, value=(CONDITION_10,), existing=(PAGE_20, AREA_5)
    ),
    "reassign area": Spec(reassign_area, own=(TAKEOFF_32,), existing=(AREA_5, PAGE_21)),
    "reassign condition": Spec(
        reassign_condition,
        own=(TAKEOFF_32,),
        value=(CONDITION_10,),
        existing=(CONDITION_11, PAGE_21),
    ),
    "change page scale": Spec(change_page_scale, own=(PAGE_20,)),
    "rename condition": Spec(rename_condition, own=(CONDITION_10,)),
}
REMOTE_CHANGES = (
    PAGE_20,
    PAGE_21,
    CONDITION_10,
    CONDITION_11,
    AREA_5,
    LAYER,
    TAKEOFFS,
    ANNOTATIONS,
    NOTE,
    TAKEOFF_32,
)


class _Bid:
    def __init__(self) -> None:
        self.table = VersionTable()
        self.a = Session(self.table, "A")
        self.b = Session(self.table, "B")


def expected_outcome(table: VersionTable, session: Session, spec: Spec):
    seen = dict(session.tokens.tokens_for_resources(DATABASE, (*spec.own, *spec.value)))
    current = all(
        table.exists(resource) and seen.get(resource) == table.token(resource)
        for resource in (*spec.own, *spec.value)
    )
    present = all(table.exists(resource) for resource in spec.existing)
    if current and present:
        return MutationOutcomeStatus.COMMITTED
    return MutationOutcomeStatus.CONFLICT


_WRITE_ROLLS = 6
_CHANGE_ROLLS = 2
_DELETE_ODDS = 6


def hunt(seed: int, steps: int = 40) -> list[str]:
    rng = NonCryptographicRandom(seed)
    bid = _Bid()
    sessions = {"A": bid.a, "B": bid.b}
    problems = []
    for step in range(steps):
        roll = rng.randrange(10)
        if roll < _WRITE_ROLLS:
            name = rng.choice(sorted(sessions))
            label = rng.choice(sorted(SPECS))
            session = sessions[name]
            spec = SPECS[label]
            expected = expected_outcome(bid.table, session, spec)
            commits = len(bid.table.commits)
            outcome = session.run(spec.write)
            if outcome != expected:
                problems.append(
                    f"step {step}: {name} {label} {outcome.value}, "
                    f"expected {expected.value}"
                )
            added = len(bid.table.commits) - commits
            if added != (1 if outcome == MutationOutcomeStatus.COMMITTED else 0):
                problems.append(f"step {step}: {name} {label} committed {added} times")
        elif roll < _WRITE_ROLLS + _CHANGE_ROLLS:
            resource = rng.choice(REMOTE_CHANGES)
            deleted = rng.randrange(_DELETE_ODDS) == 0
            if resource.resource_type.endswith("_collection"):
                deleted = False
            bid.table.change(resource, deleted=deleted)
        else:
            sessions[rng.choice(sorted(sessions))].catch_up()
    return problems


class DependencyCheckTests(unittest.TestCase):
    def test_a_move_is_saved_when_another_user_changed_the_page(self):
        bid = _Bid()
        bid.table.change(PAGE_20)
        self.assertEqual(
            bid.a.run(move_note), MutationOutcomeStatus.COMMITTED, bid.table.refusals
        )

    def test_a_takeoff_move_is_saved_when_its_condition_changed(self):
        bid = _Bid()
        bid.table.change(CONDITION_11)
        bid.table.change(PAGE_21)
        self.assertEqual(
            bid.a.run(move_takeoff),
            MutationOutcomeStatus.COMMITTED,
            bid.table.refusals,
        )

    def test_a_move_is_saved_when_its_layer_was_renamed(self):
        bid = _Bid()
        bid.table.change(LAYER)
        self.assertEqual(bid.a.run(move_note), MutationOutcomeStatus.COMMITTED)

    def test_a_move_is_refused_when_its_page_was_deleted(self):
        bid = _Bid()
        bid.table.change(PAGE_20, deleted=True)
        self.assertEqual(bid.a.run(move_note), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(bid.table.refusals[-1][2], PAGE_20)

    def test_a_move_is_refused_when_its_layer_was_deleted(self):
        bid = _Bid()
        bid.table.change(LAYER, deleted=True)
        self.assertEqual(bid.a.run(move_note), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(bid.table.refusals[-1][2], LAYER)

    def test_a_note_delete_is_saved_when_another_user_added_to_the_bid(self):
        bid = _Bid()
        self.assertEqual(bid.b.run(place_takeoff), MutationOutcomeStatus.COMMITTED)
        bid.table.change(ANNOTATIONS)
        bid.table.change(PAGE_20)
        self.assertEqual(
            bid.a.run(delete_note),
            MutationOutcomeStatus.COMMITTED,
            bid.table.refusals,
        )

    def test_a_note_delete_does_not_lock_check_the_bid_lists(self):
        bid = _Bid()
        bid.a.run(delete_note)
        self.assertEqual(bid.a.last_request().resources, (NOTE,))
        self.assertEqual(bid.a.last_request().required_existing, (PAGE_20,))

    def test_a_takeoff_delete_is_refused_when_a_takeoff_was_added(self):
        bid = _Bid()
        self.assertEqual(bid.b.run(place_takeoff), MutationOutcomeStatus.COMMITTED)
        self.assertEqual(bid.a.run(delete_takeoff), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(bid.table.refusals[-1][2], TAKEOFFS)
        bid.a.catch_up()
        self.assertEqual(bid.a.run(delete_takeoff), MutationOutcomeStatus.COMMITTED)

    def test_a_takeoff_delete_is_refused_when_a_note_was_added(self):
        bid = _Bid()
        bid.table.change(ANNOTATIONS)
        self.assertEqual(bid.a.run(delete_takeoff), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(bid.table.refusals[-1][2], ANNOTATIONS)

    def test_a_takeoff_delete_is_saved_when_its_page_changed(self):
        bid = _Bid()
        bid.table.change(PAGE_21)
        self.assertEqual(
            bid.a.run(delete_takeoff),
            MutationOutcomeStatus.COMMITTED,
            bid.table.refusals,
        )

    def test_a_move_does_not_lock_check_its_page_or_layer(self):
        bid = _Bid()
        bid.a.run(move_note)
        self.assertEqual(bid.a.last_request().resources, (NOTE,))

    def test_an_area_reassignment_is_saved_when_the_area_or_page_changed(self):
        bid = _Bid()
        bid.table.change(AREA_5)
        bid.table.change(PAGE_21)
        self.assertEqual(
            bid.a.run(reassign_area),
            MutationOutcomeStatus.COMMITTED,
            bid.table.refusals,
        )

    def test_a_placement_is_saved_when_its_page_changed(self):
        bid = _Bid()
        bid.table.change(PAGE_20)
        bid.table.change(AREA_5)
        self.assertEqual(
            bid.a.run(place_takeoff),
            MutationOutcomeStatus.COMMITTED,
            bid.table.refusals,
        )

    def test_a_placement_is_refused_when_its_condition_changed(self):
        bid = _Bid()
        bid.table.change(CONDITION_10)
        self.assertEqual(bid.a.run(place_takeoff), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(bid.table.refusals[-1][2], CONDITION_10)
        bid.a.catch_up()
        self.assertEqual(bid.a.run(place_takeoff), MutationOutcomeStatus.COMMITTED)

    def test_a_direct_placement_names_the_condition_that_changed(self):
        bid = _Bid()
        bid.table.change(CONDITION_10)
        result = bid.a.service.insert_takeoffs_result(
            DATABASE,
            str(BID),
            [InsertTakeoffSpec("10", "20", "5", [1.0, 2.0, 3.0, 4.0])],
            consistency_resources=(CONDITION_10, PAGE_20, AREA_5),
        )
        self.assertFalse(result.write_success)
        self.assertEqual(
            [
                (c["resource_type"], c["resource_id"], c["dependency"])
                for c in bid.a.conflicts
            ],
            [("condition", "10", ConflictDependency.CHANGED.value)],
        )

    def test_a_direct_placement_names_the_page_that_was_deleted(self):
        bid = _Bid()
        bid.table.change(PAGE_20, deleted=True)
        result = bid.a.service.insert_takeoffs_result(
            DATABASE,
            str(BID),
            [InsertTakeoffSpec("10", "20", "5", [1.0, 2.0, 3.0, 4.0])],
            consistency_resources=(CONDITION_10, PAGE_20, AREA_5),
        )
        self.assertFalse(result.write_success)
        self.assertEqual(
            [
                (c["resource_type"], c["resource_id"], c["dependency"])
                for c in bid.a.conflicts
            ],
            [("page", "20", ConflictDependency.DELETED.value)],
        )

    def test_a_condition_reassignment_is_refused_when_the_target_changed(self):
        bid = _Bid()
        bid.table.change(CONDITION_10)
        self.assertEqual(bid.a.run(reassign_condition), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(bid.table.refusals[-1][2], CONDITION_10)

    def test_a_dependency_the_session_never_loaded_is_not_checked(self):
        bid = _Bid()
        unknown = ref("layer", "41")

        def move_note_on_unknown_layer(service):
            service.queue_plan_geometry(
                DATABASE,
                str(BID),
                _ignore,
                annotation_positions=[("50", "text", [1.0, 2.0, 3.0, 4.0])],
                page_uids=("20",),
                dependency_resources=(unknown,),
            )

        self.assertEqual(
            bid.a.run(move_note_on_unknown_layer), MutationOutcomeStatus.COMMITTED
        )
        self.assertEqual(bid.a.last_request().required_existing, (PAGE_20,))

    def test_a_condition_reassignment_is_saved_when_the_old_condition_changed(self):
        bid = _Bid()
        bid.table.change(CONDITION_11)
        bid.table.change(PAGE_21)
        self.assertEqual(
            bid.a.run(reassign_condition),
            MutationOutcomeStatus.COMMITTED,
            bid.table.refusals,
        )

    def test_a_write_over_its_own_item_changed_elsewhere_is_still_refused(self):
        bid = _Bid()
        bid.table.change(NOTE)
        self.assertEqual(bid.a.run(move_note), MutationOutcomeStatus.CONFLICT)
        self.assertEqual(bid.table.refusals[-1][2], NOTE)


class DependencyCheckHuntTests(unittest.TestCase):
    def test_random_writes_and_dependency_changes_follow_the_spec(self):
        for seed in range(200):
            with self.subTest(seed=seed):
                self.assertEqual(hunt(seed), [])


if __name__ == "__main__":
    unittest.main()
