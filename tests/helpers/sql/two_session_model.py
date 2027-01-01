"""Two real SQL collaboration coordinators on one shared fake database.
The same Windows user runs OST Visualizer on two machines and opens the same
bid. Each machine is a real SqlCollaborationCoordinator with its own worker
thread, UI-thread dispatcher, local draft registry and event bus. They share
one ModelDatabase: the ostv.Sessions/ostv.Locks model of _FakeSqlServerState
plus entity rows, a Change Tracking style feed (one commit version per
transaction), ChangeTransactions markers per operation ID and the
initial-reconciliation snapshot. Rows may belong to a seeded bid: the
"delete_bid" step removes a bid and its rows and records only the bid DELETE
and a projects_collection UPDATE, as production's Delete Bid does. A submit
may pass a data_writer, called after planning, so a test can run the real
SqlProjectWriter against its own database, or a writer_refusal, a result
returned instead of committing, as the writer returns its refusals. Listed
locks carry the holder's user and computer, as ostv.Sessions gives them.
The run is deterministic: every worker waits on a Turnstile instead of its
command event, so it runs exactly one loop iteration per `step()`; callbacks
run only when the test pumps a client's dispatcher; the coordinator module's
monotonic clock and the server clock are both advanced by the test. Nothing
here touches SQL Server, settings or the file system.
This is a fake of the store contract only (no T-SQL, isolation levels,
sp_getapplock waits or deadlocks). The model reconciliation projects rows into
a dict and keeps the real conflict check of LocalDraftRegistry; it is not the
production RemoteChangeReconciliationService.
"""

from __future__ import annotations

import functools
import importlib
import itertools
import json
import platform
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import (
    PLACER_LOCKED_RESOURCE_TYPES,
    AuthoritativeMutationResult,
    ChangeOperation,
    CollaborationMutationType,
    CollaborationPollingPolicy,
    ConcurrencyToken,
    DatabaseChange,
    DatabaseChangeBatch,
    DatabaseChangePollResult,
    DatabaseSession,
    DurableOperationResult,
    HydratedDatabaseChangeBatch,
    LockHolder,
    MutationExecutionResult,
    MutationOutcomeStatus,
    QueuedMutationRequest,
    ReconciliationResult,
    ResourceLock,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationState,
    requests_placer_locks,
)
from ost_visualizer.application.dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
)
from ost_visualizer.application.services import (
    sql_collaboration_coordinator as coordinator_module,
)
from ost_visualizer.application.services.database_capability_service import (
    DatabaseCapabilityService,
)
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.application.services.pending_mutation_registry import (
    PendingMutationRegistry,
)
from ost_visualizer.application.services.waiting_sql_change_keeper import (
    WaitingSqlChangeKeeper,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.sql.errors import (
    SqlErrorCode,
    SqlErrorDetails,
    SqlInfrastructureError,
)
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from ost_visualizer.shared.texts import (
    COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON,
    LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR,
    REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION,
    WRITER_MESSAGE_A_COMMITTED_SQL_OPERATION_ID_WAS,
    WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER,
)
from tests.helpers.sql.collaboration import (
    _DeniedPermissionProbe,
    _EventBus,
    _FakeSqlServerState,
    _PendingOperationJournal,
    _PermissionProbe,
    _ServerBackedStore,
    _token_service,
    _UiThreadDispatcher,
)

_MIN_LAYERS_TO_REORDER = 2


BID = 8
TERMINAL_STATUSES = frozenset(
    {
        MutationOutcomeStatus.COMMITTED,
        MutationOutcomeStatus.REJECTED,
        MutationOutcomeStatus.CONFLICT,
        MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
        MutationOutcomeStatus.CANCELLED_BEFORE_START,
    }
)
STEPPED_POLICY = CollaborationPollingPolicy(
    selected_database_seconds=0.05,
    active_edit_seconds=0.05,
    inactive_database_seconds=0.05,
    heartbeat_seconds=0.5,
    jitter_ratio=0.0,
    reconnect_backoff_seconds=(0.01,),
)
_COLLECTION_OF = {
    "takeoff": "takeoffs_collection",
    "condition": "conditions_collection",
    "page": "pages_collection",
    "layer": "layers_collection",
    "area": "areas_collection",
    "annotation": "annotations_collection",
}


_PUMP_LIMIT = 500  # runaway guard, as in pump_idle
_CREATED_IDS = object()

# What the real writer stores as the durable result of each queued type whose
# save creates nothing: its save returns True (ProjectWriteService), so the
# marker holds {"value": true}; the creating types store their new UIDs.
WRITER_TRUE_RESULT_TYPES = frozenset(
    {
        CollaborationMutationType.PLAN_GEOMETRY,
        CollaborationMutationType.TAKEOFF_PROPERTIES,
        CollaborationMutationType.ANNOTATION_UPDATE,
        CollaborationMutationType.PAGE_SETTINGS,
    }
)
# A durable result no parser accepts: the poison operation of 2026-12-17.
MALFORMED_STORED_VALUE = {"unexpected": True}


def _worker_did_not_finish_its_step(name) -> AssertionError:
    return AssertionError(f"{name}: the worker did not finish its step")


def _never_became_healthy_states(client_name, describe, states) -> AssertionError:
    return AssertionError(
        f"{client_name}: never became healthy: {describe} states {states}"
    )


def _start_database_refused(client_name) -> AssertionError:
    return AssertionError(f"{client_name}: start_database refused")


def _sql_collaboration_session_expired() -> DatabaseCatalogError:
    return DatabaseCatalogError(
        "The SQL collaboration session expired.", session_expired=True
    )


def _model_projection_failed(kind) -> RuntimeError:
    return RuntimeError(f"model {kind} projection failed")


def _unknown_model_step(step) -> AssertionError:
    return AssertionError(f"unknown model step {step!r}")


def _closing_the_bid_did_not_finish(client_name) -> AssertionError:
    return AssertionError(f"{client_name}: closing the bid did not finish")


def _unknown_operation(name) -> AssertionError:
    return AssertionError(f"unknown operation {name}")


class ModelRefusal(Exception):
    def __init__(
        self,
        status: MutationOutcomeStatus,
        message: str,
        conflict: SynchronizationConflict | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.conflict = conflict


class ManualClock:
    """The coordinator module's monotonic clock; only the test advances it."""

    def __init__(self) -> None:
        self.now = 10_000.0

    def monotonic(self) -> float:
        return self.now


class Turnstile(threading.Event):
    """A worker's command event: wait() parks the worker until the test grants
    exactly one more loop iteration (or frees the turnstile for shutdown)."""

    def __init__(self) -> None:
        super().__init__()
        self._gate = threading.Condition()
        self._grants = 0
        self.parked = False
        self.free = False

    def wait(self, timeout=None):
        with self._gate:
            self.parked = True
            self._gate.notify_all()
            while not self.free and self._grants == 0:
                self._gate.wait(0.05)
            if self._grants:
                self._grants -= 1
            self.parked = False
            self._gate.notify_all()
        return self.is_set()

    def grant(self) -> None:
        with self._gate:
            self._grants += 1
            self._gate.notify_all()

    def release_all(self) -> None:
        with self._gate:
            self.free = True
            self._gate.notify_all()

    def is_parked(self) -> bool:
        with self._gate:
            return self.parked and self._grants == 0


class WatchedEvent(threading.Event):
    """The ready event: records whether the worker is waiting on it."""

    def __init__(self) -> None:
        super().__init__()
        self.waiting = False

    def wait(self, timeout=None):
        self.waiting = True
        try:
            return super().wait(timeout)
        finally:
            self.waiting = False


@dataclass
class _SteppedRuntime(coordinator_module._DatabaseRuntime):
    ready_event: threading.Event = field(default_factory=WatchedEvent)
    command_event: threading.Event = field(default_factory=Turnstile)


@dataclass(frozen=True)
class ModelHydrated(HydratedDatabaseChangeBatch):
    """A hydrated batch that carries the model rows of a snapshot."""

    rows: tuple = ()
    full: bool = False


@dataclass(frozen=True)
class SessionIdentity:
    user: str
    computer: str
    client_instance_id: str


class ModelDatabase:
    def __init__(self, server: _FakeSqlServerState | None = None) -> None:
        self.server = server or _FakeSqlServerState()
        self.guard = self.server.guard
        self.identities: dict[str, SessionIdentity] = {}
        self.rows: dict[tuple[str, str], dict] = {}
        self.deleted: set[tuple[str, str]] = set()
        self.deleted_versions: dict[tuple[str, str], int] = {}
        self.changes: list[DatabaseChange] = []
        self.version = 0
        self.markers: dict[str, dict] = {}
        self.commit_attempts: dict[str, int] = {}
        self.epoch = "model-epoch"
        self.stale_conflicts_for = ""
        self.overwrites: list[str] = []
        self.minimum_valid_version = 0
        self.created_locks: dict[str, tuple] = {}
        self._uids = itertools.count(1000)

    def seed(
        self, resource_type: str, fields: dict, uid: str = "", bid: int | None = None
    ) -> str:
        uid = uid or str(next(self._uids))
        if resource_type == "annotation" and "/" not in uid:
            uid = f"text/{uid}"
        if bid is not None:
            fields = dict(fields, _bid=bid)
        self.rows[(resource_type, uid)] = dict(fields, version=0)
        return uid

    def bid_rows(self, bid: int) -> dict:
        """Rows of one bid seeded with an explicit bid, and the bid row itself."""
        with self.guard:
            return {
                key: dict(row)
                for key, row in self.rows.items()
                if row_bid(row) == bid or key == ("bid", str(bid))
            }

    def owner_text(self, session_id: str) -> str:
        """The real store's refusal: the owner's DisplayName and MachineName."""
        identity = self.identities.get(session_id)
        return COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON.format(
            owner=identity.user if identity is not None else session_id,
            computer=identity.computer if identity is not None else "?",
        )

    def lock_rows(self) -> dict[tuple[str, str], tuple[str, str]]:
        """Live ostv.Locks rows: resource -> (owner user@computer, token)."""
        with self.guard:
            rows = {}
            for key, lock in self.server._live_locks().items():
                identity = self.identities.get(lock["owner"])
                owner = (
                    f"{identity.user}@{identity.computer}"
                    if identity is not None
                    else lock["owner"]
                )
                rows[key] = (owner, lock["token"])
            return rows

    def live(self, resource_type: str) -> list[str]:
        with self.guard:
            return sorted(uid for (kind, uid) in self.rows if kind == resource_type)

    def snapshot(self) -> dict:
        with self.guard:
            return {key: dict(row) for key, row in self.rows.items()}

    def commit(
        self,
        session_id: str,
        request: QueuedMutationRequest,
        steps,
        consumed=(),
        required=(),
        data_writer=None,
        stored_value=_CREATED_IDS,
        lock_created=False,
    ):
        with self.guard:
            self.commit_attempts[request.operation_id] = (
                self.commit_attempts.get(request.operation_id, 0) + 1
            )
            if request.operation_id in self.markers:
                return self._stored_result(request)
            self._check_commit_allowed(session_id, request, steps)
            self._check_required_tokens(session_id, required)
            planned, created = self._plan_steps(steps)
            self._plan_owner_cascade(planned)
            if data_writer is not None:
                data_writer()
            self.version += 1
            version = self.version
            changes = self._apply_planned(session_id, request, planned, version)
            for key, lock in list(self.server.locks.items()):
                if lock["token"] in consumed and lock["owner"] == session_id:
                    del self.server.locks[key]
            if lock_created:
                # What the writer's placer-lock batch does in the same transaction.
                self.created_locks[request.operation_id] = self.server.place(
                    session_id,
                    tuple(
                        change.resource
                        for change in changes
                        if change.operation == ChangeOperation.CREATE
                        and change.resource.resource_type
                        in PLACER_LOCKED_RESOURCE_TYPES
                    ),
                )
            self.changes.extend(changes)
            self.markers[request.operation_id] = {
                "mutation_type": request.mutation_type.value,
                "request_hash": request.request_hash,
                "payload": json.dumps(
                    {
                        "value": (
                            created if stored_value is _CREATED_IDS else stored_value
                        ),
                        "value_available": True,
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                "changes": tuple(changes),
                "version": version,
            }
            return tuple(created)

    def _stored_result(self, request: QueuedMutationRequest) -> tuple:
        """The writer answers an operation it already stored from its marker,
        before it looks at the session or any lock."""
        marker = self.markers[request.operation_id]
        if (marker["mutation_type"], marker["request_hash"]) != (
            request.mutation_type.value,
            request.request_hash,
        ):
            raise ModelRefusal(
                MutationOutcomeStatus.CONFLICT,
                WRITER_MESSAGE_A_COMMITTED_SQL_OPERATION_ID_WAS,
            )
        value = json.loads(marker["payload"])["value"]
        return tuple(value) if isinstance(value, list) else ()

    def _check_commit_allowed(
        self, session_id: str, request: QueuedMutationRequest, steps
    ) -> None:
        if not self.server._session_is_active(session_id):
            raise _sql_collaboration_session_expired()
        self._check_bids_exist(request)
        live = self.server._live_locks()
        for resource in request.resources:
            for held in (
                live.get(resource.lease_identity),
                live.get(("bid", str(resource.bid_uid))),
            ):
                if held is not None and held["owner"] != session_id:
                    raise ModelRefusal(
                        MutationOutcomeStatus.CONFLICT,
                        "Another session is editing the item.",
                    )
        if any(step[0] == "delete_bid" for step in steps):
            self._check_bid_children_free(session_id, request, live)

    @staticmethod
    def _check_bid_children_free(
        session_id: str, request: QueuedMutationRequest, live: dict
    ) -> None:
        """The writer's child_owner rule: a bid is not deleted while another
        session holds a lock on anything inside it."""
        bids = {
            int(resource.resource_id)
            for resource in request.resources
            if resource.resource_type == "bid"
        }
        for lock in live.values():
            if lock["owner"] != session_id and lock["resource"].bid_uid in bids:
                raise ModelRefusal(
                    MutationOutcomeStatus.CONFLICT,
                    "Another session is editing the item.",
                )

    def _check_bids_exist(self, request: QueuedMutationRequest) -> None:
        """The writer's bid_missing rule: content of a deleted bid is refused
        as stale, before anything runs."""
        for resource in request.resources:
            if (
                resource.bid_uid is not None
                and resource.resource_type != "bid"
                and ("bid", str(resource.bid_uid)) in self.deleted
            ):
                raise ModelRefusal(
                    MutationOutcomeStatus.CONFLICT,
                    WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER,
                    SynchronizationConflict(
                        request.database_id,
                        resource,
                        WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER,
                    ),
                )

    def _check_required_tokens(self, session_id: str, required) -> None:
        """The writer's edit-lock validation: every token the request names
        must still be a live lock of this session."""
        owned = {
            lock["token"]
            for lock in self.server._live_locks().values()
            if lock["owner"] == session_id
        }
        if not set(required) <= owned:
            raise ModelRefusal(
                MutationOutcomeStatus.CONFLICT,
                "A validated SQL edit lock could not be consumed.",
            )

    def _plan_steps(self, steps) -> tuple[list, list]:
        planned = []
        created = []
        for step in steps:
            kind = step[0]
            if kind == "create":
                planned.append(self._plan_create(step))
                created.append(planned[-1][1][1])
            elif kind in {"update", "delete"}:
                planned.append(self._plan_existing(kind, step))
            elif kind == "delete_bid":
                planned.extend(self._plan_bid_delete(step[1]))
            elif kind == "touch":
                planned.append(("touch", tuple(step[1]), None))
            else:
                raise _unknown_model_step(step)
        return planned, created

    def _plan_create(self, step) -> tuple:
        _kind, resource_type, fields = step
        for dependency in fields.get("_requires", ()):
            if tuple(dependency) not in self.rows:
                raise ModelRefusal(
                    MutationOutcomeStatus.REJECTED,
                    "A required item was deleted.",
                )
        uid = str(next(self._uids))
        if resource_type == "annotation":
            uid = f"text/{uid}"
        row = {k: v for k, v in fields.items() if k != "_requires"}
        return ("create", (resource_type, uid), row)

    def _plan_existing(self, kind: str, step) -> tuple:
        key = tuple(step[1])
        if key not in self.rows:
            raise ModelRefusal(
                MutationOutcomeStatus.REJECTED,
                "The item was deleted by another session.",
            )
        base = step[3] if kind == "update" else step[2]
        if base is not None and self.rows[key]["version"] != base:
            message = "The item changed in another session."
            raise ModelRefusal(
                MutationOutcomeStatus.CONFLICT,
                message,
                (
                    SynchronizationConflict(
                        self.stale_conflicts_for, entity(*key), message
                    )
                    if self.stale_conflicts_for
                    else None
                ),
            )

        return (kind, key, step[2] if kind == "update" else None)

    def _plan_bid_delete(self, bid: int) -> list:
        """Delete Bid as SqlProjectWriter.delete_bids and the queued write record
        it: every row of the bid goes, but the feed carries only the bid's DELETE
        and the projects collection's UPDATE."""
        key = ("bid", str(bid))
        if key not in self.rows:
            raise ModelRefusal(
                MutationOutcomeStatus.REJECTED,
                "The item was deleted by another session.",
            )
        children = [
            ("silent_delete", row_key, None)
            for row_key, row in sorted(self.rows.items())
            if row_key != key and row_bid(row) == bid
        ]
        return [
            *children,
            ("delete", key, None),
            ("touch", ("projects_collection", "database"), None),
        ]

    def _plan_owner_cascade(self, planned: list) -> None:
        for kind, key, _fields in list(planned):
            if kind != "delete" or key[0] not in {"page", "condition"}:
                continue
            owner_field = key[0]
            for row_key, row in self.rows.items():
                if (
                    row_key[0] == "takeoff"
                    and row.get(owner_field) == key[1]
                    and all(item[1] != row_key for item in planned)
                ):
                    planned.append(("delete", row_key, None))

    def _apply_planned(
        self,
        session_id: str,
        request: QueuedMutationRequest,
        planned: list,
        version: int,
    ) -> list:
        changes = []
        for kind, key, fields in planned:
            bid = row_bid(self.rows.get(key, fields or {}))
            if kind == "create":
                self.rows[key] = dict(fields, version=version)
                operation = ChangeOperation.CREATE
            elif kind == "update":
                self.rows[key] = dict(self.rows[key], **fields, version=version)
                operation = ChangeOperation.UPDATE
            elif kind == "touch":
                bid = int(key[1]) if str(key[1]).isdecimal() else None
                operation = ChangeOperation.UPDATE
            else:
                del self.rows[key]
                self.deleted.add(key)
                self.deleted_versions[key] = version
                operation = ChangeOperation.DELETE
                if kind == "silent_delete":
                    continue
            row = self.rows.get(key)
            changes.append(
                DatabaseChange(
                    sequence=len(self.changes) + len(changes) + 1,
                    commit_version=version,
                    transaction_id=request.operation_id,
                    source_session_id=session_id,
                    resource=ResourceRef(key[0], key[1], bid),
                    operation=operation,
                    resulting_version=(
                        ConcurrencyToken(int(version).to_bytes(8, "big"))
                        if kind in {"create", "update"}
                        else None
                    ),
                    changed_fields=tuple(sorted(fields or ())),
                    payload=json.dumps(row, sort_keys=True) if row else "",
                )
            )
        return changes

    def hydrate(self, changes) -> tuple:
        """Like the real hydration (one SNAPSHOT transaction), a change carries
        the row as it is now, not as it was at its commit."""
        with self.guard:
            hydrated = []
            for change in changes:
                row = self.rows.get(change.resource.lease_identity)
                hydrated.append(
                    replace(
                        change,
                        payload=json.dumps(row, sort_keys=True) if row else "",
                    )
                )
            return tuple(hydrated)

    def batch(self, after: int, limit: int, excluding):
        with self.guard:
            observed = []
            for change in self.changes:
                if change.commit_version <= after:
                    continue
                if len(observed) >= limit and change.commit_version != (
                    observed[-1].commit_version
                ):
                    break
                observed.append(change)
            high_water = self.version
            truncated = bool(observed) and observed[-1].commit_version < high_water
            truncated = truncated and len(observed) >= limit
            delivered = observed[-1].commit_version if truncated else high_water
            remote = tuple(
                change for change in observed if change.source_session_id != excluding
            )
            return observed, remote, high_water, max(delivered, after)


class ModelStore(_ServerBackedStore):
    """One machine's SqlCollaborationStore over the shared ModelDatabase.
    It replaces the Windows user and computer name the coordinator reads
    (getpass.getuser and platform.node) with this client's own, the way the
    real ostv.Sessions row records DisplayName and MachineName, and refuses a
    lock held by another session with the real store's sentence naming the
    owner."""

    def __init__(
        self, database: ModelDatabase, user: str = "model", computer: str = "PC-model"
    ) -> None:
        super().__init__(database.server)
        self.database = database
        self.user = user
        self.computer = computer
        self.faults: dict[str, list] = {}
        self.offline_until = 0.0
        self.clock = None
        self.offline_gate = None

    def go_offline(self, seconds: float) -> None:
        """The network stays down for `seconds` of model time: a reconnect
        attempt waits, parked between rounds, until it is back."""
        self.offline_until = self.clock.monotonic() + seconds

    def _wait_while_offline(self) -> None:
        while self.clock is not None and self.clock.monotonic() < self.offline_until:
            gate = self.offline_gate()
            if gate is None:
                return
            gate.wait()

    def arm(self, name: str, error) -> None:
        self.faults.setdefault(name, []).append(error)

    def _fault(self, name: str) -> None:
        pending = self.faults.get(name)
        if pending:
            raise pending.pop(0)

    def start_session(self, database_id, session_id, *args, **kwargs):
        self._fault("start_session")
        self._wait_while_offline()
        client_instance_id, _user, _computer, *rest = args
        super().start_session(
            database_id,
            session_id,
            client_instance_id,
            self.user,
            self.computer,
            *rest,
            **kwargs,
        )
        with self.database.guard:
            version = self.database.version
            self.database.identities[session_id] = SessionIdentity(
                self.user, self.computer, client_instance_id
            )
        return DatabaseSession(
            database_id=database_id,
            session_id=session_id,
            last_acknowledged_version=version,
        )

    def heartbeat(self, *args):
        self._fault("heartbeat")
        return super().heartbeat(*args)

    def list_locks(self, database_id, excluding_session_id, bid_uid=None):
        """The real listing joins ostv.Sessions: each lock names its holder."""
        with self.database.guard:
            identities = self.database.identities
            return tuple(
                ResourceLock(
                    database_id,
                    lock["resource"],
                    "foreign-token",
                    _holder(identities.get(lock["owner"])),
                )
                for _key, lock in sorted(self.database.server._live_locks().items())
                if lock["owner"] != excluding_session_id
                and (bid_uid is None or lock["resource"].bid_uid == bid_uid)
            )

    def acquire_locks(self, database_id, session_id, resources, operation_description):
        self._fault("acquire_locks")
        with self.database.guard:
            live = self.database.server._live_locks()
            for resource in sorted(set(resources)):
                held = live.get(resource.lease_identity)
                if held is not None and held["owner"] != session_id:
                    identity = self.database.identities.get(held["owner"])
                    raise SqlInfrastructureError(
                        SqlErrorDetails(
                            SqlErrorCode.LOCKED,
                            self.database.owner_text(held["owner"]),
                            lock_holder=LockHolder(
                                identity.user if identity else held["owner"],
                                identity.computer if identity else "?",
                            ),
                        )
                    )
            return super().acquire_locks(
                database_id, session_id, resources, operation_description
            )

    def poll_changes(self, database_id, after_version, limit, excluding_session_id):
        self._fault("poll_changes")
        self.polled.set()
        observed, remote, high_water, delivered = self.database.batch(
            after_version, limit, excluding_session_id
        )

        def make(changes):
            return DatabaseChangeBatch(
                database_id=database_id,
                feed_epoch=self.database.epoch,
                minimum_valid_version=self.database.minimum_valid_version,
                high_water_version=high_water,
                delivered_through_version=delivered,
                changes=tuple(changes),
            )

        return DatabaseChangePollResult(
            observed_batch=make(observed),
            remote_batch=ModelHydrated(make(self.database.hydrate(remote))),
        )

    def hydrate_operation(self, database_id, operation_id):
        self._fault("hydrate_operation")
        with self.database.guard:
            marker = self.database.markers[operation_id]
        version = marker["version"]
        return ModelHydrated(
            DatabaseChangeBatch(
                database_id=database_id,
                feed_epoch=self.database.epoch,
                minimum_valid_version=0,
                high_water_version=version,
                delivered_through_version=version,
                changes=self.database.hydrate(marker["changes"]),
            )
        )

    def query_operation(self, database_id, operation_id):
        self._fault("query_operation")
        with self.database.guard:
            marker = self.database.markers.get(operation_id)
        if marker is None:
            return DurableOperationResult(
                database_id=database_id, operation_id=operation_id, found=False
            )
        return DurableOperationResult(
            database_id=database_id,
            operation_id=operation_id,
            found=True,
            mutation_type=marker["mutation_type"],
            request_hash=marker["request_hash"],
            result_format_version=1,
            result_payload=marker["payload"],
        )


class ModelRemoteReader:
    def __init__(self, database: ModelDatabase) -> None:
        self.database = database

    def initial_reconciliation(self, database_id, bid_uid, checkpoint):
        with self.database.guard:
            high_water = self.database.version
            rows = tuple(sorted(self.database.snapshot().items()))
        return ModelHydrated(
            DatabaseChangeBatch(
                database_id=database_id,
                feed_epoch="",
                minimum_valid_version=checkpoint,
                high_water_version=high_water,
                delivered_through_version=checkpoint,
                changes=tuple(
                    DatabaseChange(
                        sequence=high_water,
                        commit_version=high_water,
                        transaction_id="initial-reconciliation",
                        source_session_id=None,
                        resource=ResourceRef(name, str(BID), BID),
                        operation=ChangeOperation.BULK_REFRESH,
                    )
                    for name in sorted(set(_COLLECTION_OF.values()))
                ),
            ),
            rows=rows,
            full=True,
        )


class ModelVersionReader:
    """The server's row versions, as the entity version reader returns them:
    only keyed reads; the bulk reads stay empty as with the plain token
    reader, so only a lock grant compares cached and server versions."""

    def __init__(self, database: ModelDatabase, *, bulk: bool = False) -> None:
        self.database = database
        self.bulk = bulk

    def _all_versions(self):
        if not self.bulk:
            return {}
        with self.database.guard:
            return {
                entity(*key): ConcurrencyToken(int(row["version"]).to_bytes(8, "big"))
                for key, row in self.database.rows.items()
            }

    def _versions_of(self, bid_uid):
        return {
            resource: token
            for resource, token in self._all_versions().items()
            if resource.bid_uid == bid_uid
        }

    def read_database_versions(self, _database_id):
        """Only the rows without a bid; a bid's rows come with the bid."""
        return self._versions_of(None)

    def read_bid_versions(self, _database_id, bid_uid):
        return self._versions_of(int(bid_uid))

    def read_resource_versions(self, _database_id, resources):
        with self.database.guard:
            rows = {key: row["version"] for key, row in self.database.rows.items()}
        return {
            resource: ConcurrencyToken(int(rows[key]).to_bytes(8, "big"))
            for resource in resources
            if (key := resource.lease_identity) in rows
        }

    def read_resource_states(self, database_id, resources):
        """The versions and the rows marked deleted, as one keyed read: a
        deleted item keeps its version row, with a new version."""
        with self.database.guard:
            deleted = frozenset(
                resource
                for resource in resources
                if resource.lease_identity in self.database.deleted
            )
            versions = {
                resource: ConcurrencyToken(
                    int(self.database.deleted_versions[key]).to_bytes(8, "big")
                )
                for resource in deleted
                if (key := resource.lease_identity) in self.database.deleted_versions
            }
        return {
            **self.read_resource_versions(database_id, resources),
            **versions,
        }, deleted


class ModelReconciliation:
    """Projects model rows into `local`; keeps the real draft-conflict refusal.
    `fail_next` holds (kind, how) pairs: kind is "local", "remote", "full" or
    "any"; how is "raise" (apply raises), "refuse" (applied=False) or
    "surface" (the rows are applied, then a view registered on the projection
    barrier reports that it could not show them, as the plan view does when
    its update is no longer current).
    """

    def __init__(self, drafts, event_bus) -> None:
        self.drafts = drafts
        self.event_bus = event_bus
        self.local: dict[tuple[str, str], dict] = {}
        self.fail_next: list[tuple[str, str]] = []
        self.applied: list[str] = []
        self.surface = None
        self.after_apply = None

    def capture_navigation_owner(self, _database_id):
        return None

    def navigation_owner_is_current(self, _database_id, owner):
        return owner is None

    def damaged_bid(self, _database_id):
        return None

    def forget_damaged_shared_rows(self, _database_id):
        return None

    def apply(self, hydrated, projection_barrier=None, *, local_completion=False):
        full = getattr(hydrated, "full", False)
        kind = "full" if full else ("local" if local_completion else "remote")
        surface_fails = False
        for index, (wanted, how) in enumerate(self.fail_next):
            if wanted in {kind, "any"}:
                del self.fail_next[index]
                if how == "raise":
                    raise _model_projection_failed(kind)
                if how == "surface" and projection_barrier is not None:
                    surface_fails = True
                    break
                return ReconciliationResult(applied=False)
        result = self._apply_rows(hydrated, local_completion=local_completion)
        if surface_fails and result.applied:
            projection_barrier.register("model-plan").complete(False)
        if self.surface is not None and result.applied:
            self.surface.project(hydrated, projection_barrier, kind)
        return result

    def _apply_rows(self, hydrated, *, local_completion):
        full = getattr(hydrated, "full", False)
        kind = "full" if full else ("local" if local_completion else "remote")
        batch = hydrated.batch
        conflicts = (
            ()
            if local_completion
            else self.drafts.conflicts_for_changes(batch.database_id, batch.changes)
        )
        if conflicts:
            for conflict in conflicts:
                resource = conflict.changed_resource
                self.event_bus.publish(
                    AppEvents.SYNCHRONIZATION_CONFLICT,
                    database_id=batch.database_id,
                    resource_type=resource.resource_type,
                    resource_id=resource.resource_id,
                    bid_uid=str(resource.bid_uid or ""),
                    message=(
                        REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION
                    ),
                    blocks_database=False,
                    draft_id=conflict.draft_id,
                    allowed_actions=["reload", "discard_draft"],
                )
            return ReconciliationResult(applied=False)
        if full:
            self.local = {tuple(key): dict(row) for key, row in hydrated.rows}
        else:
            for change in batch.changes:
                key = change.resource.lease_identity
                if change.payload:
                    self.local[key] = json.loads(change.payload)
                else:
                    self.local.pop(key, None)
                if (
                    change.operation == ChangeOperation.DELETE
                    and change.resource.resource_type == "bid"
                ):
                    # Stand-in for the real reconciliation closing a deleted bid.
                    bid = int(change.resource.resource_id)
                    for local_key, row in list(self.local.items()):
                        if row_bid(row) == bid:
                            del self.local[local_key]
        if self.after_apply is not None:
            self.after_apply(hydrated, full)
        self.applied.append(kind)
        return ReconciliationResult(applied=True)


@dataclass
class Operation:
    name: str
    operation_id: str
    results: list = field(default_factory=list)
    results_hook: object = None
    views: dict = field(default_factory=dict)

    def answer(self, result) -> None:
        self.results.append(result)
        if self.results_hook is not None:
            self.results_hook(result)


class Client:
    """One machine: a real coordinator plus the presentation stand-ins."""

    def __init__(
        self,
        name,
        database,
        clock,
        ui_handlers,
        *,
        user="",
        computer="",
        read_only=False,
        server_versions=False,
        cached_versions=False,
        waiting_journal=None,
    ) -> None:
        self.name = name
        self.waiting_journal = waiting_journal
        self.server_versions = server_versions or cached_versions
        self.cached_versions = cached_versions
        self.user = user or name
        self.computer = computer or f"PC-{name}"
        self.read_only = read_only
        # A read-only account opens the bid read-only and stays there.
        self.settled_state = (
            SynchronizationState.READ_ONLY
            if read_only
            else SynchronizationState.HEALTHY
        )
        self.database = database
        self.dispatcher = _UiThreadDispatcher()
        self.events = _EventBus()
        descriptors = DatabaseDescriptorRegistry()
        self.descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="model-server", database="MODEL"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(self.descriptor)
        self.database_id = self.descriptor.database_id
        self.capabilities = DatabaseCapabilityService(
            descriptors, _DeniedPermissionProbe() if read_only else _PermissionProbe()
        )
        self.capabilities.mark_connected(self.database_id)
        tokens, self.drafts = _token_service(
            ModelVersionReader(database, bulk=cached_versions)
            if server_versions or cached_versions
            else None
        )
        self.tokens = tokens
        self.store = ModelStore(database, self.user, self.computer)
        self.sessions = DatabaseSessionRegistry()
        self.reconciliation = ModelReconciliation(self.drafts, self.events)
        if cached_versions:
            self.reconciliation.after_apply = self._follow_versions
        self.store.clock = clock
        self.store.offline_gate = self._offline_gate
        self.pending = PendingMutationRegistry()
        self.journal = _PendingOperationJournal()
        self.coordinator = coordinator_module.SqlCollaborationCoordinator(
            coordinator_module.SqlCollaborationServices(
                descriptors,
                self.store,
                ModelRemoteReader(database),
                self.dispatcher,
                self.reconciliation,
                self.capabilities,
                self.sessions,
                tokens,
                self.drafts,
            ),
            self.events,
            SQL_SCHEMA_V1.version,
            STEPPED_POLICY,
            pending_mutations=self.pending,
            operation_journal=self.journal,
            clock=clock.monotonic,
            waiting_changes=(
                WaitingSqlChangeKeeper(waiting_journal, clock=clock.monotonic)
                if waiting_journal is not None
                else None
            ),
        )
        self.coordinator.set_waiting_change_replayer(self.replay_waiting)
        self.operations: dict[str, Operation] = {}
        self.replayed: list[str] = []
        self.leases: dict[tuple[str, str], object] = {}
        self.dialogs: dict[str, object] = {}
        self.refusals: list[str] = []
        self.unjustified_refusals: list[list] = []
        self.states: list[tuple[str, str]] = []
        self.background_dialogs: list[str] = []
        self.user_dialogs: list[str] = []
        self.next_fault: str | None = None
        self.round_hooks: list = []
        self.events.subscribe(
            AppEvents.COLLABORATION_STATE_CHANGED,
            lambda database_id="", state="", message="", **_p: self.states.append(
                (state, message)
            ),
        )
        self.events.subscribe(AppEvents.EDIT_LEASE_LOST, self._on_lease_lost)
        ui_handlers(self)

    def _offline_gate(self):
        runtime = self.runtime()
        return None if runtime is None else runtime.command_event

    def _follow_versions(self, hydrated, full) -> None:
        """The token cache follows each applied change, as the real
        reconciliation's apply_remote_changes does."""
        if full:
            rows = list(self.reconciliation.local.items())
        else:
            rows = [
                (change.resource.lease_identity, json.loads(change.payload))
                for change in hydrated.batch.changes
                if change.payload
            ]
        tokens = self.tokens
        with tokens._lock:
            for key, row in rows:
                tokens._tokens[(self.database_id, entity(*key))] = ConcurrencyToken(
                    int(row["version"]).to_bytes(8, "big")
                )

    def runtime(self):
        return self.coordinator._runtime(self.database_id)

    def worker_alive(self) -> bool:
        runtime = self.runtime()
        return bool(
            runtime is not None
            and runtime.thread is not None
            and runtime.thread.is_alive()
        )

    def pump(self) -> int:
        """Run the callbacks already queued for the UI thread. step() returns
        only after the worker's loop has dispatched, so nothing is in flight
        and an empty queue needs no wait."""
        dispatcher = self.dispatcher
        executed = 0
        while executed < _PUMP_LIMIT:
            try:
                callback, payload = dispatcher._queue.get_nowait()
            except queue.Empty:
                break
            dispatcher.executed_on.append((callback.__name__, threading.get_ident()))
            callback(payload)
            executed += 1
        return executed

    def step(self, timeout: float = 5.0) -> None:
        """Let the worker run exactly one loop iteration (pumping the UI while
        it waits for the session-start projection)."""
        runtime = self.runtime()
        if runtime is None or not self.worker_alive():
            return
        turnstile = runtime.command_event
        turnstile.grant()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.worker_alive():
                return
            if (runtime.ready_event.waiting and not runtime.ready_event.is_set()) or (
                self.server_versions and runtime.pending_delivery
            ):
                self.pump()
            if turnstile.is_parked():
                return
            time.sleep(0.0005)
        raise _worker_did_not_finish_its_step(self.name)

    def free(self) -> None:
        runtime = self.runtime()
        if runtime is not None:
            runtime.command_event.release_all()

    def state(self) -> SynchronizationState:
        return self.coordinator.status(self.database_id).state

    def local_uids(self, resource_type: str) -> list[str]:
        return sorted(
            uid for (kind, uid) in self.reconciliation.local if kind == resource_type
        )

    def local_version(self, resource_type: str, uid: str):
        row = self.reconciliation.local.get((resource_type, uid))
        return None if row is None else row.get("version")

    def select(
        self, resource: ResourceRef, dependencies=(), *, owning_surface="main-plan"
    ) -> None:
        """Select one plan item: the plan's geometry lease, with the page,
        Condition or layer it depends on."""

        drafted = self._drafted()

        def granted(result):
            if result.granted:
                self.leases[resource.lease_identity] = result.handle
            else:
                self._refused(result.message, (resource,), drafted)

        self.coordinator.request_local_edit(
            self.database_id,
            (resource,),
            granted,
            dependency_resources=tuple(dependencies),
            owning_surface=owning_surface,
        )

    def select_many(self, resources, dependencies=()) -> None:
        """Select several plan items: one lease, as the plan view requests."""
        resources = tuple(resources)
        drafted = self._drafted()

        def granted(result):
            if result.granted:
                for resource in resources:
                    self.leases[resource.lease_identity] = result.handle
            else:
                self._refused(result.message, resources, drafted)

        self.coordinator.request_local_edit(
            self.database_id,
            resources,
            granted,
            dependency_resources=tuple(dependencies),
            owning_surface="main-plan",
        )

    def open_dialog(self, name: str, resources, surface="condition-sidebar") -> None:
        """Open a modal editor that leases `resources` until it closes."""

        drafted = self._drafted()

        def granted(result):
            if result.granted:
                self.dialogs[name] = result.handle
            else:
                self._refused(result.message, resources, drafted)

        resources = tuple(resources)
        self.coordinator.request_local_edit(
            self.database_id, resources, granted, owning_surface=surface
        )

    def _drafted(self) -> frozenset:
        """What this client's own drafts change right now."""
        return frozenset(
            resource.lease_identity
            for draft in self.drafts._drafts.values()
            if draft.database_id == self.database_id
            for resource in draft.affected_resources
        )

    def _refused(self, message: str, requested, drafted: frozenset) -> None:
        """Record a refusal; a refusal for a local edit is justified only if
        one of this client's own drafts changed a requested resource when the
        request was made or when it was refused."""
        self.refusals.append(message)
        if message != LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR:
            return
        wanted = {resource.lease_identity for resource in requested}
        if not wanted & (drafted | self._drafted()):
            self.unjustified_refusals.append(sorted(wanted))

    def close_dialog(self, name: str) -> None:
        handle = self.dialogs.pop(name, None)
        if handle is not None:
            self.coordinator.end_edit_lease(handle)

    def deselect(self, identity) -> None:
        handle = self.leases.pop(identity, None)
        if handle is not None:
            for other, held in list(self.leases.items()):
                if held is handle:
                    del self.leases[other]
            self.coordinator.end_edit_lease(handle)

    def deselect_all(self) -> None:
        for identity in list(self.leases):
            self.deselect(identity)

    def _on_lease_lost(self, loss=None, **_payload) -> None:
        for resource in loss.resources:
            handle = self.leases.get(resource.lease_identity)
            if handle is not None and handle.draft_id == loss.draft_id:
                del self.leases[resource.lease_identity]
        for name, handle in list(self.dialogs.items()):
            if handle.draft_id == loss.draft_id:
                del self.dialogs[name]

    def submit(
        self,
        name,
        resources,
        steps,
        *,
        mutation_type=CollaborationMutationType.PROJECT_WRITE,
        use_lease=None,
        data_writer=None,
        writer_refusal=None,
        cache_checked=False,
        operation_id=None,
    ) -> Operation:
        fault, self.next_fault = self.next_fault, None
        if fault == "malformed_result":
            stored_value = MALFORMED_STORED_VALUE
        elif mutation_type in WRITER_TRUE_RESULT_TYPES:
            stored_value = True
        elif mutation_type == CollaborationMutationType.PLAN_ITEMS_DELETE:
            stored_value = RemovedTakeoffRows().as_value()
        else:
            stored_value = _CREATED_IDS
        operation_id = operation_id or str(uuid.uuid4())
        record = Operation(name, operation_id)
        record.views = {
            tuple(step[1]): self.local_version(*step[1])
            for step in steps
            if step[0] == "update"
        }
        self.operations[operation_id] = record
        tokens = self.tokens
        user = self.user
        request = QueuedMutationRequest(
            database_id=self.database_id,
            operation_id=operation_id,
            mutation_type=mutation_type,
            owning_surface=use_lease.owning_surface if use_lease else "main-plan",
            resources=tuple(resources),
            payload={"model": name, "id": operation_id, "steps": steps},
            edit_lease_handle=use_lease,
        )
        database = self.database
        coordinator = self.coordinator
        sessions = self.sessions
        database_id = self.database_id
        # The selection stays after the write, as in the real plan view: the
        # client keeps the handle until it deselects.

        def operation():
            session_id = coordinator._runtime(database_id).session.session_id
            # What BaseWriteService puts in DatabaseMutationRequest and the
            # writer deletes in the commit transaction.
            required = sessions.lock_tokens(database_id, request.resources)
            retained = set(
                sessions.retained_lock_tokens(database_id, request.resources)
            )
            consumed_tokens = tuple(
                token for token in required if token not in retained
            )
            if fault == "fail_after_lock":
                raise OSError(10054, "model connection reset before commit")
            if fault == "lost_commit":
                return MutationExecutionResult(
                    outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                    message="The connection was lost before the commit finished.",
                    commit_attempted=True,
                )

            if writer_refusal is not None:
                return writer_refusal
            checked_steps = (
                _cache_checked_steps(tokens, database_id, steps)
                if cache_checked
                else steps
            )
            stored_before = operation_id in database.markers
            try:
                created = database.commit(
                    session_id,
                    request,
                    checked_steps,
                    consumed=consumed_tokens,
                    required=required,
                    data_writer=data_writer,
                    stored_value=stored_value,
                    # BaseWriteService asks the writer for its placer's locks.
                    lock_created=requests_placer_locks(mutation_type.value),
                )
            except ModelRefusal as refusal:
                return MutationExecutionResult(
                    outcome_status=refusal.status,
                    message=str(refusal),
                    conflict=refusal.conflict,
                )
            if cache_checked and not stored_before:
                _record_overwrites(database, user, record)
            if fault == "lost_reply":
                return MutationExecutionResult(
                    outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                    message="The connection was lost while committing.",
                    commit_attempted=True,
                )
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.COMMITTED,
                created_resource_ids=created,
                authoritative_result=AuthoritativeMutationResult(
                    created_resource_ids=created
                ),
                consumed_lock_tokens=() if stored_before else consumed_tokens,
                created_locks=tuple(
                    ResourceLock(database_id, resource, token)
                    for resource, token in (
                        ()
                        if stored_before
                        else database.created_locks.get(operation_id, ())
                    )
                ),
            )

        coordinator.queue_request(request, operation, record.answer)
        return record

    def replay_waiting(self, _database_id, replays) -> tuple[str, ...]:
        """The write service's replayer for model writes: the steps come back
        from the journaled payload and are sent again under their own
        operation id."""
        not_sent = []
        for replay in replays:
            change = replay.change
            payload = change.payload
            if not isinstance(payload, dict) or "steps" not in payload:
                not_sent.append(change.operation_id)
                continue
            expected = {
                resource.lease_identity: int(base, 16)
                for resource, base in replay.expected_versions
            }
            steps = [
                (step[0], tuple(step[1]), *step[2:])
                if step[0] in {"update", "delete", "touch"}
                else tuple(step)
                for step in payload["steps"]
            ]
            steps = [
                (step[0], step[1], step[2], expected.get(step[1]))
                if step[0] == "update" and step[3] is None
                else step
                for step in steps
            ]
            self.replayed.append(change.operation_id)
            self.submit(
                payload["model"],
                change.resources,
                steps,
                mutation_type=CollaborationMutationType(change.mutation_type),
                operation_id=change.operation_id,
            )
        return tuple(not_sent)


def model_ui_handlers(ui_event_type):
    """Presentation stand-ins: the real UIEventCoordinator handlers for the
    background recovery event and the conflict dialog's Reload answer, with a
    fake `self`; show_warning is recorded as a background or user dialog."""

    def install(client: Client) -> None:
        ui_module = importlib.import_module(
            "ost_visualizer.presentation.coordinators.ui_event_coordinator"
        )

        ui = SimpleNamespace(
            _deferred_persistence=SimpleNamespace(
                cancel_for_file=lambda _id: None, hold_file=lambda _id: None
            ),
            _sql_collaboration=client.coordinator,
            project_data=SimpleNamespace(
                get_current_file_path=lambda: client.database_id
            ),
            _prepare_for_modal_mutation_error=lambda _id: None,
            main_window=None,
            _status_panel=None,
        )

        def recorder(target):
            return lambda _window, _title, text, *args, **kwargs: target.append(text)

        def on_required(database_id="", reason="", **_payload):
            with patch.object(
                ui_module, "show_warning", recorder(client.background_dialogs)
            ):
                ui_event_type._on_full_reconciliation_required(
                    ui, database_id=database_id, reason=reason
                )

        def conflict_reload(database_id, message):
            reload = getattr(ui_event_type, "_reload_sql_database", None)
            if reload is not None:
                reload(ui, database_id)
            else:  # the handler before the 2026-12-01 recovery fix
                ui_event_type._on_full_reconciliation_required(ui, database_id, message)

        def on_conflict(
            database_id="",
            resource_type="",
            resource_id="",
            bid_uid="",
            message="",
            blocks_database=True,
            draft_id="",
            **_payload,
        ):
            if not (blocks_database or draft_id):
                return
            if blocks_database:
                client.coordinator.enter_conflict(database_id, message)
            else:
                client.coordinator.enter_resource_conflict(
                    database_id,
                    ResourceRef(
                        resource_type, resource_id, int(bid_uid) if bid_uid else None
                    ),
                    message,
                )
            # The person answers the conflict dialog with Reload.
            if draft_id:
                client.coordinator.discard_local_draft(database_id, draft_id)
            with patch.object(ui_module, "show_warning", recorder(client.user_dialogs)):
                conflict_reload(database_id, message)

        client.events.subscribe(AppEvents.FULL_RECONCILIATION_REQUIRED, on_required)
        client.events.subscribe(AppEvents.SYNCHRONIZATION_CONFLICT, on_conflict)

    return install


class TwoSessionModel:
    """Owns the patches, the shared database and both clients."""

    def __init__(self, ui_handlers=None) -> None:
        # The first call starts a process and is cached; made here, it does not
        # count against the time a worker has for its first step.
        platform.node()
        self.clock = ManualClock()
        self.database = ModelDatabase()
        self._patches = [
            patch.object(coordinator_module, "_DatabaseRuntime", _SteppedRuntime),
            patch.object(
                coordinator_module,
                "time",
                SimpleNamespace(
                    monotonic=self.clock.monotonic,
                    perf_counter=time.perf_counter,
                    time=time.time,
                    sleep=time.sleep,
                ),
            ),
        ]
        for active in self._patches:
            active.start()
        if ui_handlers is None:
            UIEventCoordinator = importlib.import_module(
                "ost_visualizer.presentation.coordinators.ui_event_coordinator"
            ).UIEventCoordinator

            ui_handlers = model_ui_handlers(UIEventCoordinator)
        self.ui_handlers = ui_handlers
        self.clients: list[Client] = []
        self.closed = False

    def seed_bid(self, takeoffs: int = 3, bid: int | None = None) -> None:
        """Seed one bid; with `bid`, its rows carry that bid and a bid row."""
        database = self.database
        seed = functools.partial(database.seed, bid=bid)
        if bid is not None:
            seed("bid", {"name": f"Bid {bid}"}, uid=str(bid))
        pages = [seed("page", {"name": f"P{i}"}) for i in range(2)]
        conditions = [seed("condition", {"name": f"C{i}"}) for i in range(2)]
        for index, name in enumerate(("Layer A", "Layer B")):
            seed("layer", {"name": name, "order": index, "show": True})
        seed("area", {"name": "Area 1"})
        seed("annotation", {"page": pages[0], "text": "Note"})
        seed("cover_sheet", {"estimator": "E"}, uid=str(bid or BID))
        for index in range(takeoffs):
            seed(
                "takeoff",
                {
                    "page": pages[index % 2],
                    "condition": conditions[index % 2],
                    "x": index,
                },
            )

    def add_client(
        self,
        name: str,
        *,
        user: str = "",
        computer: str = "",
        read_only=False,
        server_versions=False,
        cached_versions=False,
        waiting_journal=None,
        operation_journal=None,
    ) -> Client:
        client = Client(
            name,
            self.database,
            self.clock,
            self.ui_handlers,
            user=user,
            computer=computer,
            read_only=read_only,
            server_versions=server_versions,
            cached_versions=cached_versions,
            waiting_journal=waiting_journal,
        )
        if operation_journal is not None:
            client.journal = operation_journal
            client.coordinator._operation_journal = operation_journal

        self.clients.append(client)
        return client

    def open(self, client: Client, *, rounds: int = 30) -> None:
        if not client.coordinator.start_database(client.database_id):
            raise _start_database_refused(client.name)
        for _ in range(rounds):
            # Time passes for everyone while the bid opens: the other client
            # keeps its heartbeat and a scheduled recovery retry can come due.
            self.round()
            if client.state() == client.settled_state:
                if client.cached_versions:
                    # The bid's versions load when it opens, as
                    # LoadBidUseCase does; later writes use this cache.
                    client.tokens.load_bid(client.database_id, str(BID))
                return
        raise _never_became_healthy_states(
            client.name, describe(client), client.states[-6:]
        )

    def crash(self, client: Client, folder) -> None:
        """The application is killed: the files in `folder` stay exactly as
        they were at that moment. The client is then shut down only to free
        its threads, and its files are put back."""
        snapshot = {
            path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()
        }
        client.free()
        done = threading.Event()
        client.coordinator.request_shutdown(lambda *_result: done.set())
        client.dispatcher.pump_until(done.is_set, 10)
        for path in folder.iterdir():
            if path.is_file():
                path.unlink()
        for name, data in snapshot.items():
            (folder / name).write_bytes(data)
        self.clients.remove(client)

    def tick(self, seconds: float = 1.0) -> None:
        self.clock.now += seconds
        self.database.server.advance(seconds)

    def round(self, seconds: float = 1.0, skip=()) -> None:
        self.tick(seconds)
        for client in self.clients:
            if client in skip:
                continue
            client.pump()
            client.step()
            client.pump()
            if client.round_hooks:
                for hook in client.round_hooks:
                    hook()
                client.pump()

    def quiet(self, client: Client) -> bool:
        runtime = client.runtime()
        if runtime is None:
            return True
        if client.read_only:
            # A read-only account's worker ends at open (edit permission is
            # refused), so it never catches up; it only has to stay put.
            return client.state() == client.settled_state and not (
                client.pending.for_database(client.database_id)
            )
        with self.database.guard:
            version = self.database.version
        return (
            client.state() == client.settled_state
            and not client.pending.for_database(client.database_id)
            and runtime.acknowledged_version >= version
            and not runtime.pending_delivery
            and client.dispatcher._queue.empty()
        )

    def settle(self, *, rounds: int = 120) -> bool:
        for _ in range(rounds):
            self.round()
            if all(self.quiet(client) for client in self.clients):
                return True
        return False

    def close(self) -> list[str]:
        """Shut both coordinators down; return the shutdown failures."""
        if self.closed:
            return []
        self.closed = True
        failures = []
        try:
            for client in self.clients:
                client.free()
                done = threading.Event()
                results = []
                client.coordinator.request_shutdown(
                    lambda success, message, results=results, done=done: (
                        results.append((success, message)),
                        done.set(),
                    )
                )
                if not client.dispatcher.pump_until(done.is_set, 10):
                    failures.append(f"{client.name}: shutdown did not complete")
                elif results and not results[0][0]:
                    failures.append(f"{client.name}: shutdown failed: {results[0][1]}")
        finally:
            for active in reversed(self._patches):
                active.stop()
        return failures


def row_bid(row: dict) -> int:
    return int(row.get("_bid", BID))


def _holder(identity: SessionIdentity | None) -> LockHolder | None:
    return None if identity is None else LockHolder(identity.user, identity.computer)


def collection(resource_type: str) -> ResourceRef:
    return ResourceRef(_COLLECTION_OF[resource_type], str(BID), BID)


def entity(resource_type: str, uid: str) -> ResourceRef:
    return ResourceRef(resource_type, uid, BID)


# ------------------------------------------------------- invariants ---------
def terminal_violations(client: Client) -> list[str]:
    """Each operation reports exactly one terminal status, last."""
    found = []
    for record in client.operations.values():
        statuses = [result.outcome_status for result in record.results]
        terminals = [status for status in statuses if status in TERMINAL_STATUSES]
        if len(terminals) != 1 or statuses[-1] not in TERMINAL_STATUSES:
            found.append(
                f"{client.name}: operation {record.name} reported "
                f"{[status.value for status in statuses]}"
            )
    return found


def convergence_violations(model: TwoSessionModel) -> list[str]:
    found = []
    expected = model.database.snapshot()
    for client in model.clients:
        if client.read_only:
            continue
        local = client.reconciliation.local
        if local != expected:
            missing = sorted(set(expected) - set(local))
            extra = sorted(set(local) - set(expected))
            stale = sorted(
                key for key in set(expected) & set(local) if expected[key] != local[key]
            )
            found.append(
                f"{client.name}: local state differs from the database "
                f"(missing {missing[:3]}, extra {extra[:3]}, stale {stale[:3]})"
            )
        resurrected = sorted(set(local) & model.database.deleted - set(expected))
        if resurrected:
            found.append(f"{client.name}: deleted items are back {resurrected[:3]}")
    return found


def _placer_locks_held(model: TwoSessionModel) -> bool:
    return any(
        (runtime := client.runtime()) is not None and runtime.placer_locks
        for client in model.clients
    )


def let_placer_grace_end(model: TwoSessionModel) -> None:
    """A placement keeps its placer's lock until the placer selects the new
    item or PLACER_LOCK_GRACE_SECONDS pass; let that grace end."""
    if not model.closed and _placer_locks_held(model):
        for _ in range(int(coordinator_module.PLACER_LOCK_GRACE_SECONDS) + 2):
            model.round()


def residue_violations(model: TwoSessionModel) -> list[str]:
    found = []
    let_placer_grace_end(model)
    if _placer_locks_held(model):
        found.append("placer locks still held after their grace")
    live = model.database.server.live_lock_tokens()
    if live:
        found.append(f"locks left on the server: {sorted(live)[:3]}")
    for client in model.clients:
        runtime = client.runtime()
        if runtime is not None and runtime.owned_locks:
            found.append(
                f"{client.name}: runtime still owns {sorted(runtime.owned_locks)[:3]}"
            )
        drafts = list(client.drafts._drafts.values())
        if drafts:
            found.append(
                f"{client.name}: drafts left {[draft.draft_type for draft in drafts][:3]}"
            )
        pending = client.pending.for_database(client.database_id)
        if pending:
            found.append(
                f"{client.name}: pending operations left "
                f"{[entry.state.value for entry in pending]}"
            )
        records = client.journal.list_all()
        if records:
            found.append(f"{client.name}: journal records left {len(records)}")
        if client.coordinator._uncertain_callbacks:
            found.append(f"{client.name}: recovery callbacks left")
    for operation_id, attempts in model.database.commit_attempts.items():
        if operation_id in model.database.markers and attempts > 1:
            found.append(
                f"operation {operation_id} reached the database {attempts} times"
            )
    return found


def describe(client: Client) -> str:
    runtime = client.runtime()
    if runtime is None:
        return f"{client.name}: no runtime"
    pending = client.pending.for_database(client.database_id)
    return (
        f"{client.name}: state={client.state().value} "
        f"session={runtime.session is not None} "
        f"requested={runtime.recovery_requested} ready={runtime.recovery_ready} "
        f"attempted={runtime.recovery_attempted} healthy={runtime.healthy} "
        f"pending_delivery={runtime.pending_delivery} "
        f"ack={runtime.acknowledged_version} alive={client.worker_alive()} "
        f"pending={[entry.state.value for entry in pending]} "
        f"dialogs={client.background_dialogs + client.user_dialogs}"
    )


# ------------------------------------------------- seeded interleavings -----
OPERATIONS = (
    ("create_takeoff", 10),
    ("select", 10),
    ("deselect", 8),
    ("move_selected", 8),
    ("edit_takeoff", 6),
    ("delete_takeoffs", 6),
    ("create_condition", 3),
    ("rename_condition", 3),
    ("delete_condition", 2),
    ("create_page", 2),
    ("rename_page", 2),
    ("delete_page", 2),
    ("reorder_layers", 2),
    ("toggle_layer", 2),
    ("create_annotation", 2),
    ("edit_annotation", 2),
    ("delete_annotation", 2),
    ("cover_sheet", 2),
    ("reload", 2),
    ("fault_lost_reply", 2),
    ("fault_fail_after_lock", 2),
    ("fault_projection", 3),
    ("fault_poll", 1),
    ("sleep", 1),
    ("close_reopen", 1),
    ("wait", 4),
)
_OPERATION_NAMES = tuple(name for name, _weight in OPERATIONS)
_OPERATION_WEIGHTS = tuple(weight for _name, weight in OPERATIONS)


def random_sequence(seed: int, length: int = 30) -> list[tuple]:
    """A reproducible list of (client index, operation, choice, interleave)."""
    rng = NonCryptographicRandom(seed)
    return [
        (
            rng.randrange(2),
            rng.choices(_OPERATION_NAMES, _OPERATION_WEIGHTS)[0],
            rng.randrange(1_000_000),
            rng.randrange(4),
        )
        for _ in range(length)
    ]


def _cache_checked_steps(tokens, database_id, steps) -> list:
    """An update without its own base takes the cached version when it runs,
    as BaseWriteService does with expected_versions."""
    checked = []
    for step in steps:
        if step[0] == "update" and step[3] is None:
            resource = entity(*step[1])
            token = dict(tokens.tokens_for_resources(database_id, (resource,))).get(
                resource
            )
            base = int.from_bytes(token.value, "big") if token is not None else None
            checked.append((step[0], step[1], step[2], base))
        else:
            checked.append(step)
    return checked


def _record_overwrites(database, user, record) -> None:
    """A committed write overwrote a newer change from another computer that
    its user had not seen when the write was made."""
    with database.guard:
        for key, view in record.views.items():
            if view is None:
                continue
            for change in database.changes:
                identity = database.identities.get(change.source_session_id)
                if (
                    change.resource.lease_identity == tuple(key)
                    and change.commit_version > view
                    and change.transaction_id != record.operation_id
                    and identity is not None
                    and identity.user != user
                ):
                    database.overwrites.append(
                        f"{record.name} over {key} v{change.commit_version}"
                    )


def _pick(items, choice):
    return items[choice % len(items)] if items else None


def _write_type(resource_type: str) -> CollaborationMutationType:
    if resource_type == "annotation":
        return CollaborationMutationType.ANNOTATION_UPDATE
    return CollaborationMutationType.PROJECT_WRITE


def _perform_create_takeoff(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    page = _pick(client.local_uids("page"), choice)
    condition = _pick(client.local_uids("condition"), choice // 7)
    if page is None or condition is None:
        return
    client.submit(
        "create takeoff",
        (collection("takeoff"),),
        [
            (
                "create",
                "takeoff",
                {
                    "page": page,
                    "condition": condition,
                    "x": choice % 100,
                    "_requires": [("page", page), ("condition", condition)],
                },
            )
        ],
        mutation_type=CollaborationMutationType.TAKEOFF_PLACEMENT,
    )


def _perform_select(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    uid = _pick(takeoffs, choice)
    if uid is not None and ("takeoff", uid) not in client.leases:
        client.select(entity("takeoff", uid))


def _perform_deselect(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    identity = _pick(sorted(client.leases), choice)
    if identity is not None:
        client.deselect(identity)


def _perform_move_selected(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    identity = _pick(sorted(client.leases), choice)
    if identity is None:
        return
    client.submit(
        "move takeoff",
        (entity(*identity),),
        [("update", identity, {"x": choice % 100}, None)],
        mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
        use_lease=client.leases[identity],
    )


def _perform_edit_takeoff(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    uid = _pick(takeoffs, choice)
    if uid is None or ("takeoff", uid) in client.leases:
        return
    client.submit(
        "edit takeoff",
        (entity("takeoff", uid),),
        [
            (
                "update",
                ("takeoff", uid),
                {"x": choice % 97},
                client.local_version("takeoff", uid),
            )
        ],
        mutation_type=CollaborationMutationType.TAKEOFF_PROPERTIES,
    )


def _perform_delete_takeoffs(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    chosen = sorted(
        {
            uid
            for offset in range(1 + choice % 3)
            for uid in [_pick(takeoffs, choice + offset)]
            if uid is not None and ("takeoff", uid) not in client.leases
        }
    )
    if chosen:
        client.submit(
            "delete takeoffs",
            tuple(entity("takeoff", uid) for uid in chosen),
            [("delete", ("takeoff", uid), None) for uid in chosen],
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
        )


def _perform_create_resource(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    resource_type = name.split("_", 1)[1]
    fields = {"name": f"N{choice % 50}"}
    if resource_type == "annotation":
        page = _pick(client.local_uids("page"), choice)
        if page is None:
            return
        fields = {
            "page": page,
            "text": f"T{choice % 50}",
            "_requires": [("page", page)],
        }
    client.submit(
        name.replace("_", " "),
        (collection(resource_type),),
        [("create", resource_type, fields)],
        mutation_type=_write_type(resource_type),
    )


def _perform_update_resource(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    resource_type = {
        "rename_condition": "condition",
        "rename_page": "page",
        "edit_annotation": "annotation",
        "toggle_layer": "layer",
    }[name]
    uid = _pick(client.local_uids(resource_type), choice)
    if uid is None:
        return
    fields = (
        {"show": bool(choice % 2)}
        if resource_type == "layer"
        else {"name": f"R{choice % 50}"}
    )
    client.submit(
        name.replace("_", " "),
        (entity(resource_type, uid),),
        [
            (
                "update",
                (resource_type, uid),
                fields,
                client.local_version(resource_type, uid),
            )
        ],
        mutation_type=_write_type(resource_type),
    )


def _perform_delete_resource(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    resource_type = name.split("_", 1)[1]
    uid = _pick(client.local_uids(resource_type), choice)
    if uid is None:
        return
    cascade = ()
    if resource_type in {"page", "condition"}:
        cascade = tuple(
            entity("takeoff", takeoff)
            for takeoff in takeoffs
            if client.reconciliation.local[("takeoff", takeoff)].get(resource_type)
            == uid
        )
    client.submit(
        name.replace("_", " "),
        (entity(resource_type, uid), *cascade),
        [("delete", (resource_type, uid), None)],
        mutation_type=_write_type(resource_type),
    )


def _perform_reorder_layers(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    layers = client.local_uids("layer")
    if len(layers) < _MIN_LAYERS_TO_REORDER:
        return
    client.submit(
        "reorder layers",
        (collection("layer"),),
        [
            (
                "update",
                ("layer", uid),
                {"order": (index + choice) % len(layers)},
                None,
            )
            for index, uid in enumerate(layers)
        ],
    )


def _perform_cover_sheet(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    client.submit(
        "save cover sheet",
        (entity("cover_sheet", str(BID)),),
        [
            (
                "update",
                ("cover_sheet", str(BID)),
                {"estimator": f"E{choice % 9}"},
                client.local_version("cover_sheet", str(BID)),
            )
        ],
    )


def _perform_reload(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    client.events.publish(AppEvents.DATABASE_REFRESHED, file_path=client.database_id)


def _perform_fault_lost_reply(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    client.next_fault = "lost_reply"


def _perform_fault_fail_after_lock(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    client.next_fault = "fail_after_lock"


def _perform_fault_projection(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    client.reconciliation.fail_next.append(
        (
            ("local", "remote", "full")[choice % 3],
            ("refuse", "raise")[(choice // 3) % 2],
        )
    )


def _perform_fault_poll(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    client.store.arm("poll_changes", OSError(10054, "model poll connection reset"))


def _perform_sleep(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    # The machine sleeps past the 45 s session lease while the other one
    # keeps working; on resume its worker sees the gap.
    for _ in range(12):
        model.round(5.0, skip=(client,))


def _perform_close_reopen(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    client.deselect_all()
    client.free()
    done = threading.Event()
    client.coordinator.stop_database_async(
        client.database_id, callback=lambda *_result: done.set()
    )
    if not client.dispatcher.pump_until(done.is_set, 10):
        raise _closing_the_bid_did_not_finish(client.name)
    client.reconciliation.local = {}
    model.open(client)


def _perform_wait(
    model: TwoSessionModel, client: Client, name: str, choice: int, takeoffs
) -> None:
    model.round()


_PERFORMERS = {
    "create_takeoff": _perform_create_takeoff,
    "select": _perform_select,
    "deselect": _perform_deselect,
    "move_selected": _perform_move_selected,
    "edit_takeoff": _perform_edit_takeoff,
    "delete_takeoffs": _perform_delete_takeoffs,
    "create_condition": _perform_create_resource,
    "create_page": _perform_create_resource,
    "create_annotation": _perform_create_resource,
    "rename_condition": _perform_update_resource,
    "rename_page": _perform_update_resource,
    "edit_annotation": _perform_update_resource,
    "toggle_layer": _perform_update_resource,
    "delete_condition": _perform_delete_resource,
    "delete_page": _perform_delete_resource,
    "delete_annotation": _perform_delete_resource,
    "reorder_layers": _perform_reorder_layers,
    "cover_sheet": _perform_cover_sheet,
    "reload": _perform_reload,
    "fault_lost_reply": _perform_fault_lost_reply,
    "fault_fail_after_lock": _perform_fault_fail_after_lock,
    "fault_projection": _perform_fault_projection,
    "fault_poll": _perform_fault_poll,
    "sleep": _perform_sleep,
    "close_reopen": _perform_close_reopen,
    "wait": _perform_wait,
}


def perform(model: TwoSessionModel, client: Client, name: str, choice: int) -> None:
    """Run one presentation-level action on `client`, choosing targets from
    what that client currently shows (which may be stale)."""
    takeoffs = client.local_uids("takeoff")
    performer = _PERFORMERS.get(name)
    if performer is None:
        raise _unknown_operation(name)
    performer(model, client, name, choice, takeoffs)


def run_sequence(sequence, *, takeoffs: int = 3) -> tuple[list[str], TwoSessionModel]:
    """Replay a sequence on a fresh model; return the violations found."""
    model = TwoSessionModel()
    violations: list[str] = []
    try:
        model.seed_bid(takeoffs)
        clients = (model.add_client("A"), model.add_client("B"))
        for client in clients:
            model.open(client)
        for client_index, name, choice, interleave in sequence:
            client = clients[client_index]
            perform(model, client, name, choice)
            for offset in range(interleave):
                target = clients[(choice + offset) % 2]
                target.step()
                if (choice >> offset) & 1:
                    target.pump()
        if not model.settle():
            violations.extend(
                f"STUCK before Reload: {describe(client)}"
                for client in clients
                if not model.quiet(client)
            )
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
        for client in clients:
            violations += terminal_violations(client)
            if client.background_dialogs:
                violations.append(
                    f"{client.name}: background dialogs {client.background_dialogs}"
                )
    finally:
        violations += model.close()
    return violations, model
