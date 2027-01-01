from __future__ import annotations

import getpass
import json
import logging
import platform
import queue
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING

from ...domain.entities.database_descriptor import (
    DatabaseBackend,
    SqlServerDatabaseLocation,
)
from ...domain.services.file_error_reasons import file_error_reason
from ...shared.texts import (
    LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR,
    SQL_COLLABORATION_COORDINATOR_LABEL_ANNOTATION,
    SQL_COLLABORATION_COORDINATOR_LABEL_DELETION,
    SQL_COLLABORATION_COORDINATOR_LABEL_GEOMETRY,
    SQL_COLLABORATION_COORDINATOR_LABEL_PAGE_SETTINGS,
    SQL_COLLABORATION_COORDINATOR_LABEL_PASTE,
    SQL_COLLABORATION_COORDINATOR_LABEL_PLACEMENT,
    SQL_COLLABORATION_COORDINATOR_LABEL_PROJECT,
    SQL_COLLABORATION_COORDINATOR_LABEL_PROJECT_IMPORT,
    SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES,
    SQL_COLLABORATION_COORDINATOR_LOG_A_RELOAD_IS_ALREADY_PENDING,
    SQL_COLLABORATION_COORDINATOR_LOG_AN_AUTOMATIC_RELOAD_WAS_STARTED,
    SQL_COLLABORATION_COORDINATOR_LOG_AUTOMATIC_RELOAD_STARTS_IN,
    SQL_COLLABORATION_COORDINATOR_LOG_NO_AUTOMATIC_RELOAD_IS_LEFT,
    SQL_COLLABORATION_COORDINATOR_LOG_NO_RELOAD_WAS_STARTED,
    SQL_COLLABORATION_COORDINATOR_LOG_SQL_CHANGES_COULD_NOT_BE_SHOWN,
    SQL_COLLABORATION_COORDINATOR_LOG_SQL_COLLABORATION_WORKER_STOPPED_AFTER_AN,
    SQL_COLLABORATION_COORDINATOR_LOG_SQL_EDIT_LOCK_EVENT,
    SQL_COLLABORATION_COORDINATOR_LOG_SQL_OPERATION_WAS_QUARANTINED,
    SQL_COLLABORATION_COORDINATOR_LOG_THE_CHANGE_FEED_DID_NOT_CATCH_UP,
    SQL_COLLABORATION_COORDINATOR_LOG_THE_PENDING_SQL_OPERATIONS_FILE_WAS_KEPT_ASIDE,
    SQL_COLLABORATION_COORDINATOR_LOG_THE_VERSIONS_SAVED_BY_SQL_OPERATION,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_SENT_AS_THE_CONNECTION,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_WAS_SAVED_BUT_COULD_NOT_BE_SHOWN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_DURABLE_SQL_OPERATION_DOES_NOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_FILE_OR_NETWORK_ERROR_STOPPED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_LIFECYCLE_CRITICAL_SQL_MUTATION_DID,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_MALFORMED_SQL_RECONCILIATION_PAYLOAD_REQUIRES,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_PENDING_REMOTE_TRANSACTION_OVERLAPS_AN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_REMOTE_SQL_CATCH_UP_CHANGE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_SAVED_CHANGE_COULD_NOT_BE_CONFIRMED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_SQL_COLLABORATION_EDIT_LOCK_COULD,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_EDIT_LEASE_REQUIRES_AT_LEAST,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_10_MINUTES_OLD,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_ANOTHER_USER,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_CHANGED_AGAIN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_NOT_SENT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_WERE_NOT_SAVED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_COLLABORATION_STOPPED_BEFORE_THE_EDIT_LEASE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_COLLABORATION_STOPPED_BEFORE_THE_EDIT_QUEUED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_LATEST_CHANGES_NOT_SHOWN_RELOADING_THEM,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_NAVIGATION_REPLACED_THE_BID_WHILE_HYDRATION,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_NAVIGATION_REPLACED_THE_BID_WHILE_SNAPSHOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_ONE_CHANGE_WAS_NOT_SAVED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOAD_THE_DATABASE_TO_SHOW,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOADING_THE_LATEST_CHANGES_FROM_THE_DATABASE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SOME_PENDING_CHANGES_COULD_NOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_CLEANUP_FAILED_FOR,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_CLOSING,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_AVAILABLE_FOR,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_DATABASE_OPENING_WAS_STOPPED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_COMMITTED_BUT_PROJECTION_FAILED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_COMMITTED_BUT_RECORD_NOT_UPDATED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_COMMITTED_BUT_RESULT_NOT_LOADED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_S_COMMIT_STATUS_MUST_BE_RESOLVED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_S_COMMIT_STATUS_NOT_YET_KNOWN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CHANGES_FROM_ANOTHER_SESSION_DID_NOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_COLLABORATION_SESSION_EXPIRED_WHILE_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_TO_THE_DATABASE_STOPPED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CURRENT_VERSION_OF_THIS_SQL,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_COULD_NOT_BE_RELOADED_WITHIN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_HAD_TO_BE_RELOADED_BEFORE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_IS_BEING_CLOSED_OR,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_WAS_CLOSED_BEFORE_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_EDIT_LOCK_COULD_NOT_BE_OBTAINED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_FAILED_SQL_COLLABORATION_WORKER_COULD,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_GEOMETRY_EDIT_LEASE_EXPIRED_BEFORE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_LOCAL_EDIT_WAS_CANCELLED_BEFORE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_QUEUED_SQL_MUTATION_WAS_CANCELLED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_CHANGE_FEED_WAS_RESET,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_CHANGE_TRACKING_CHECKPOINT_IS,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_COLLABORATION_SESSION_COULD_NOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_COLLABORATION_SESSION_IS_NOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_COLLABORATION_WORKER_DID_NOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_DATABASE_COULD_NOT_BE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_COMMITTED_AFTER_ITS,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_COMMITTED_WITHOUT_AN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_FAILED_BEFORE_IT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_QUEUE_IS_FULL,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_COULD_NOT_BE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_DID_NOT_COMMIT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_JOURNAL_COULD_NOT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_JOURNAL_IS_UNAVAILABLE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_RUNTIME_CHANGED_BEFORE_THE,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_SESSION_START_RECONCILIATION_PAYLOAD,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_WAITING_CHANGES_COULD_NOT_BE_LOADED,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_WAITING_CHANGES_ARE_ONLY_IN_MEMORY,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_COMPLETE_SESSION_CLEANUP,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_PUBLISH_EDIT_LEASE_LOSS,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_REJECT_PENDING_EDITS,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_REJECT_QUEUED_MUTATIONS,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_YOUR_PERMISSION_TO_EDIT_THIS_DATABASE,
    WRITER_MESSAGE_THIS_SQL_ITEM_CHANGED_IN_ANOTHER,
)
from ..dtos.application_info import APPLICATION_VERSION
from ..dtos.collaboration_dtos import (
    APPEND_LOCK_RETRY_SECONDS,
    APPEND_LOCK_WAIT_SECONDS,
    COLLABORATION_STALE_SECONDS,
    KEPT_WRITES_MAX_SECONDS,
    LEASE_CATCH_UP_SECONDS,
    STALE_WRITE_CATCH_UP_SECONDS,
    AuthoritativeMutationResult,
    ChangeOperation,
    CollaborationMetrics,
    CollaborationMutationType,
    CollaborationPollingPolicy,
    CollaborationResourceType,
    CollaborationShutdownState,
    CollaborationStatus,
    ConcurrencyToken,
    DatabaseSession,
    DurableOperationResult,
    EditLeaseHandle,
    EditLeaseLoss,
    EditLeaseRequest,
    EditLeaseResult,
    ExpectedResourceVersion,
    MutationExecutionResult,
    MutationOutcomeStatus,
    MutationRejectionReason,
    PendingMutation,
    PendingMutationState,
    PendingSqlOperationRecord,
    PresenceMode,
    ProjectImportPayload,
    ProjectWritePayload,
    QueuedMutationRequest,
    QueuedMutationResult,
    ReconciliationFailureKind,
    ReconciliationResult,
    ResourceLock,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationConflictKind,
    SynchronizationState,
    appends_to_collection,
    lock_holder_message,
    queued_takeoff_preview_uid,
    rejection_reason_message,
)
from ..dtos.collaboration_resource_catalog import (
    parse_annotation_resource_id,
    resource_definition,
)
from ..dtos.local_draft_dtos import LocalDraft, LocalDraftState
from ..dtos.remote_projection_dtos import (
    ProjectionFailureCause,
    RemoteProjectionBarrier,
)
from ..dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ..dtos.waiting_sql_change_dtos import (
    WaitingSqlChange,
    WaitingSqlChangeReplay,
)
from ..errors import (
    sqlcollaborationcoordinator_requires_operation_journal,
    sqlcollaborationcoordinator_requires_pending_mutations,
)
from ..events.app_events import AppEvents
from ..interfaces.i_database_catalog import DatabaseCatalogError
from ..utils.non_cryptographic_random import NonCryptographicRandom
from ..utils.user_text import (
    shared_user_sentence,
    shared_user_text,
    user_error_message,
)
from .local_draft_registry import new_draft
from .synchronization_conflict_publisher import publish_synchronization_conflict
from .waiting_sql_change_keeper import waiting_change_kinds

if TYPE_CHECKING:
    from collections.abc import Callable

    from ..interfaces.i_collaboration_store import ICollaborationStore
    from ..interfaces.i_database_descriptor_registry import IDatabaseDescriptorRegistry
    from ..interfaces.i_database_session_registry import IDatabaseSessionRegistry
    from ..interfaces.i_pending_sql_operation_repository import (
        IPendingSqlOperationRepository,
    )
    from ..interfaces.i_remote_change_reader import IRemoteChangeReader
    from ..interfaces.i_thread_callback_bridge import IThreadCallbackBridge
    from .database_capability_service import DatabaseCapabilityService
    from .local_draft_registry import LocalDraftRegistry
    from .pending_mutation_registry import PendingMutationRegistry
    from .remote_change_reconciliation_service import RemoteChangeReconciliationService
    from .waiting_sql_change_keeper import WaitingSqlChangeKeeper

logger = logging.getLogger(__name__)
CONTROLLED_RECOVERY_AUTOMATIC_RETRIES = 3
_LOCAL_DETACH_REASONS = frozenset({"closed", "unchecked", "connection-removed"})
_DATABASE_DRAIN_GRACE_SECONDS = 5.0
_MAX_QUEUED_MUTATIONS = 64
_OWN_OPERATIONS_REMEMBERED = 256

_DEFAULT_POLLING_POLICY = CollaborationPollingPolicy()
_POLL_JITTER = NonCryptographicRandom()
_INTERIM_OUTCOMES = frozenset(
    {
        MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
        MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
    }
)
_UNSAVED_OUTCOMES = frozenset(
    {
        MutationOutcomeStatus.REJECTED,
        MutationOutcomeStatus.CONFLICT,
        MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
        MutationOutcomeStatus.CANCELLED_BEFORE_START,
    }
)
_MUTATION_KINDS = {
    CollaborationMutationType.TAKEOFF_PLACEMENT: (
        SQL_COLLABORATION_COORDINATOR_LABEL_PLACEMENT
    ),
    CollaborationMutationType.PLAN_ITEMS_DELETE: (
        SQL_COLLABORATION_COORDINATOR_LABEL_DELETION
    ),
    CollaborationMutationType.PLAN_GEOMETRY: (
        SQL_COLLABORATION_COORDINATOR_LABEL_GEOMETRY
    ),
    CollaborationMutationType.TAKEOFF_PROPERTIES: (
        SQL_COLLABORATION_COORDINATOR_LABEL_TAKEOFF_PROPERTIES
    ),
    CollaborationMutationType.ANNOTATION_UPDATE: (
        SQL_COLLABORATION_COORDINATOR_LABEL_ANNOTATION
    ),
    CollaborationMutationType.PLAN_ITEMS_PASTE: (
        SQL_COLLABORATION_COORDINATOR_LABEL_PASTE
    ),
    CollaborationMutationType.PAGE_SETTINGS: (
        SQL_COLLABORATION_COORDINATOR_LABEL_PAGE_SETTINGS
    ),
    CollaborationMutationType.PROJECT_WRITE: (
        SQL_COLLABORATION_COORDINATOR_LABEL_PROJECT
    ),
    CollaborationMutationType.PROJECT_IMPORT: (
        SQL_COLLABORATION_COORDINATOR_LABEL_PROJECT_IMPORT
    ),
}


def _not_saved_message(kinds: list[str]) -> str:
    template = (
        SQL_COLLABORATION_COORDINATOR_MESSAGE_ONE_CHANGE_WAS_NOT_SAVED
        if len(kinds) == 1
        else SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_WERE_NOT_SAVED
    )
    return template.format(count=len(kinds), kinds=", ".join(dict.fromkeys(kinds)))


@dataclass(frozen=True)
class _UnsavedWrite:
    message: str
    kind: str
    kept: bool


def _require_worker_stopped(thread: threading.Thread) -> None:
    if thread.is_alive():
        raise RuntimeError(
            SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_COLLABORATION_WORKER_DID_NOT
        )


class _OwnFailure(DatabaseCatalogError):
    """A failure inside the application whose text is not meant for the user."""


def _reason_behind(error: DatabaseCatalogError) -> str:
    if isinstance(error, _OwnFailure):
        return (
            SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_TO_THE_DATABASE_STOPPED
        )
    if error.read_only_required:
        return (
            SQL_COLLABORATION_COORDINATOR_MESSAGE_YOUR_PERMISSION_TO_EDIT_THIS_DATABASE
        )
    return str(error)


def _os_error_message(error: OSError) -> str:
    return (
        file_error_reason(error)
        or SQL_COLLABORATION_COORDINATOR_MESSAGE_A_FILE_OR_NETWORK_ERROR_STOPPED
    )


def _import_path_of(request: QueuedMutationRequest) -> str:
    if isinstance(request.payload, ProjectImportPayload):
        return request.payload.source_path
    return ""


def _log_failed_import(
    import_path: str, error_name: str, level: int = logging.WARNING
) -> None:
    logger.log(level, "SQL import of %s failed: %s", import_path, error_name)


def _follows(error: BaseException | None, cause: BaseException | None) -> bool:
    while error is not None:
        if error is cause:
            return True
        error = error.__context__
    return False


def _callback_of_unlisted_import(
    request: QueuedMutationRequest, callback: Callable[[QueuedMutationResult], None]
) -> Callable[[QueuedMutationResult], None]:
    import_path = _import_path_of(request)
    if not import_path:
        return callback

    def complete(result: QueuedMutationResult) -> None:
        try:
            callback(result)
        except Exception as error:
            _log_failed_import(import_path, type(error).__name__, logging.ERROR)

    return complete


def _log_change_error(
    error: BaseException,
    import_path: str,
    message: str,
    *args: object,
    level: int = logging.WARNING,
) -> None:
    if import_path:
        _log_failed_import(import_path, type(error).__name__, level)
    else:
        logger.log(level, message, *args, exc_info=error)


def _user_failure_text(error: BaseException, import_path: str = "") -> str:
    shared = shared_user_text(error)
    if shared is not None:
        return shared
    _log_change_error(
        error,
        import_path,
        "SQL collaboration replaced %s text with a user sentence: %s",
        type(error).__name__,
        error,
    )
    return user_error_message(
        error, SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE
    )


def _needs_the_person(result: QueuedMutationResult) -> bool:
    return result.sign_in_required or (
        result.conflict is not None
        and result.conflict.kind == SynchronizationConflictKind.SESSION
    )


def _lock_refusal_text(error: DatabaseCatalogError, import_path: str = "") -> str:
    if error.lock_holder is not None:
        return lock_holder_message(error.lock_holder)
    return _user_failure_text(error, import_path)


def _conflict_refusal_text(
    conflict: SynchronizationConflict, import_path: str = ""
) -> str:
    if conflict.lock_holder is not None:
        return lock_holder_message(conflict.lock_holder)
    shared = shared_user_sentence(conflict.reason)
    if shared is not None:
        return shared
    if import_path:
        _log_failed_import(import_path, conflict.kind.value)
    else:
        logger.warning(
            "SQL collaboration replaced %s conflict text with a user sentence: %s",
            conflict.kind.value,
            conflict.reason,
        )
    return SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE


_LOCK_LOG_RESOURCES = 5
_CATCH_UP_STEP_SECONDS = 0.05


def _lock_resources_text(resources) -> str:
    names = [
        f"{resource.resource_type}:{resource.resource_id}" for resource in resources
    ]
    shown = ",".join(names[:_LOCK_LOG_RESOURCES]) or "-"
    extra = len(names) - _LOCK_LOG_RESOURCES
    return f"{shown} (+{extra} more)" if extra > 0 else shown


def _lock_refusal_reason(error: BaseException) -> str:
    if isinstance(error, DatabaseCatalogError):
        if error.session_expired:
            return "session-expired"
        if error.credential_required:
            return "credentials"
        if error.read_only_required:
            return "read-only"
        if error.retryable:
            return "retryable"
        return "held-by-another-session"
    if isinstance(error, OSError):
        return "connection"
    return f"error:{type(error).__name__}"


def _cleanup_error_text(error: BaseException) -> str:
    if isinstance(error, DatabaseCatalogError):
        flags = [
            name
            for name, value in (
                ("read_only_required", error.read_only_required),
                ("retryable", error.retryable),
                ("session_expired", error.session_expired),
                ("credential_required", error.credential_required),
            )
            if value
        ]
        return f"{error} [{', '.join(flags) or 'not retryable'}]"
    return f"{type(error).__name__}: {error}"


@dataclass(frozen=True)
class _ProjectionFailure:
    source: str
    entity_types: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()
    revision: int | None = None
    error: BaseException | None = None
    operation_id: str = ""
    operation_kind: str = ""
    cause: str = ""
    import_path: str = ""

    def signature(self, reason: str) -> tuple:
        return (
            self.source,
            self.entity_types,
            self.operations,
            self.revision,
            self.operation_id,
            self.cause,
            reason,
        )

    def for_request(self, request) -> _ProjectionFailure:
        return replace(
            self,
            operation_id=request.operation_id,
            operation_kind=request.mutation_type.value,
            import_path=_import_path_of(request),
        )

    @classmethod
    def of_batch(cls, source, hydrated, error=None, cause="") -> _ProjectionFailure:
        batch = hydrated.batch
        changes = tuple(batch.changes)
        return cls(
            source=source,
            entity_types=tuple(
                sorted({change.resource.resource_type for change in changes})
            ),
            operations=tuple(sorted({change.operation.value for change in changes})),
            revision=batch.delivered_through_version,
            error=error,
            cause=cause,
        )

    @staticmethod
    def cause_of(barrier, attempt, errors=()) -> str:
        if errors:
            return ProjectionFailureCause.PROJECTION_ERROR
        if attempt is not None and not attempt.applied:
            if attempt.failure_kind == ReconciliationFailureKind.MALFORMED_PAYLOAD:
                return ProjectionFailureCause.MALFORMED_PAYLOAD
            return ProjectionFailureCause.NOT_APPLIED
        if barrier is not None and barrier.failure_cause:
            return barrier.failure_cause
        return ProjectionFailureCause.UNSPECIFIED

    @classmethod
    def of_request(cls, source, request, error=None) -> _ProjectionFailure:
        return cls(
            source=source,
            entity_types=tuple(
                sorted({resource.resource_type for resource in request.resources})
            ),
            operations=(request.mutation_type.value,),
            error=error,
            operation_id=request.operation_id,
            operation_kind=request.mutation_type.value,
        )


class _WorkerEndReason(Enum):
    SESSION_EXPIRED = "session_expired"
    CREDENTIAL_REQUIRED = "credential_required"
    READ_ONLY_REQUIRED = "read_only_required"
    NON_RETRYABLE_ERROR = "non_retryable_error"
    INTERNAL_ERROR = "internal_error"
    MARKER_LOOKUP_BLOCKED = "marker_lookup_blocked"
    TRANSIENT_OPEN_FAILURE = "transient_open_failure"


_RECOVERABLE_END_REASONS = frozenset(
    {
        _WorkerEndReason.MARKER_LOOKUP_BLOCKED,
        _WorkerEndReason.TRANSIENT_OPEN_FAILURE,
    }
)


_NO_SERVER_VERSION = ConcurrencyToken(bytes(8))


@dataclass
class _DatabaseRuntime:
    database_id: str
    generation: int
    session_generation: int = 0
    restored_session_generation: int = -1
    shown_session_generation: int = -1
    retry_initial_failure: bool = True
    initial_open_callback: Callable[[bool, str], None] | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    ready_event: threading.Event = field(default_factory=threading.Event)
    command_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    session: DatabaseSession | None = None
    acknowledged_version: int = 0
    observed_high_water_version: int = 0
    feed_epoch: str = ""
    healthy: bool = False
    established: bool = False
    edit_depth: int = 0
    owned_locks: dict[tuple[str, str], ResourceLock] = field(default_factory=dict)
    draft_ids: dict[frozenset[tuple[str, str]], str] = field(default_factory=dict)
    edit_requests: queue.Queue = field(default_factory=queue.Queue)
    release_requests: queue.Queue = field(default_factory=queue.Queue)
    mutation_requests: queue.Queue = field(
        default_factory=lambda: queue.Queue(maxsize=_MAX_QUEUED_MUTATIONS)
    )
    cancelled_mutation_ids: set[str] = field(default_factory=set)
    pending_delivery: bool = False
    recovery_requested: bool = False
    recovery_ready: bool = False
    recovery_keeps_queue: bool = False
    recovered_operation_ids: set[str] = field(default_factory=set)
    recovered_operation_results: dict[str, DurableOperationResult] = field(
        default_factory=dict
    )
    recovery_attempted: bool = False
    stale_write_catch_up: bool = False
    queued_sequence: int = 0
    stale_items: dict[tuple[str, str], int] = field(default_factory=dict)
    deleted_items: set[tuple[str, str]] = field(default_factory=set)
    unconfirmed_items: set = field(default_factory=set)
    unconfirmed_lists: dict[tuple[str, str], int] = field(default_factory=dict)
    changed_lists: dict[tuple[str, str], int] = field(default_factory=dict)
    feed_before_drop: _FeedPosition | None = None
    tokens_before_drop: dict = field(default_factory=dict)
    versions_on_screen: dict = field(default_factory=dict)
    kept_resources: set = field(default_factory=set)
    kept_bases: dict[str, dict] = field(default_factory=dict)
    recovered_items: dict = field(default_factory=dict)
    recovered_versions: dict = field(default_factory=dict)
    recovered_lists: set = field(default_factory=set)
    placer_locks: dict = field(default_factory=dict)
    waiting_replay_due: bool = True
    waiting_file_in_use: bool = False
    older_changes_first: bool = False
    overtaken_items: set[tuple[str, str]] = field(default_factory=set)
    overtaking_items: frozenset[tuple[str, str]] = frozenset()
    drop_started_at: float | None = None
    only_in_memory_told: bool = False
    kept_for_reload: bool = False
    own_operation_ids: deque = field(
        default_factory=lambda: deque(maxlen=_OWN_OPERATIONS_REMEMBERED)
    )
    recovery_retry_count: int = 0
    recovery_retry_at: float | None = None
    append_wait_deadline: float | None = None
    logged_failures: set[tuple] = field(default_factory=set)
    quarantine_notice: bool = False
    bid_uid: int | None = None
    page_uid: int | None = None
    mode: PresenceMode = PresenceMode.VIEWING
    close_reason: str = "closed"
    thread: threading.Thread | None = None
    end_reason: _WorkerEndReason | None = None
    failed_import_error: BaseException | None = None
    marker_lookup_blocked: bool = False
    poll_count: int = 0
    poll_duration_seconds: float = 0.0
    transaction_count: int = 0
    change_row_count: int = 0
    reconciliation_count: int = 0
    reconciliation_duration_seconds: float = 0.0
    retention_gap_count: int = 0
    reconnect_count: int = 0
    cleanup_errors: list[str] = field(default_factory=list)


@dataclass
class _WorkerLoopState:
    previous_loop: float
    next_heartbeat: float = 0.0
    reconnect_attempt: int = 0


@dataclass
class _MutationAttempt:
    result: QueuedMutationResult
    failure: DatabaseCatalogError | OSError | None = None
    local_hydrated: object = None
    navigation_owner: object = None
    consumed_lock_tokens: tuple[str, ...] = ()


class _OwnPublicationGuard(threading.local):
    depth = 0


@dataclass(frozen=True)
class _QueuedMutation:
    database_id: str
    runtime_generation: int
    operation_id: str
    owning_surface: str
    resources: tuple[ResourceRef, ...]
    dependency_resources: tuple[ResourceRef, ...]
    operation: Callable[[], MutationExecutionResult]
    callback: Callable[[QueuedMutationResult], None]
    typed_request: QueuedMutationRequest
    result_validator: Callable[[MutationExecutionResult], str] | None = None
    edit_lease_handle: EditLeaseHandle | None = None
    sequence: int = 0


@dataclass(frozen=True)
class _FeedPosition:
    version: int
    epoch: str
    session_id: str


_ADDING_MUTATION_TYPES = frozenset(
    {
        CollaborationMutationType.TAKEOFF_PLACEMENT,
        CollaborationMutationType.PLAN_ITEMS_PASTE,
    }
)
_ADDING_WRITE_KINDS = frozenset(
    {
        "apply_ai_changeset",
        "create_condition",
        "create_condition_folder",
        "duplicate_conditions",
        "insert_layer",
    }
)


def _is_page_delete_behind(
    lists: dict[tuple[str, str], int], request: _QueuedMutation, resource: ResourceRef
) -> bool:
    return _deletes_pages(request.typed_request) and request.sequence <= lists.get(
        resource.lease_identity, 0
    )


def _deletes_pages(request: QueuedMutationRequest) -> bool:
    payload = request.payload
    return (
        isinstance(payload, ProjectWritePayload)
        and payload.write_kind == "delete_pages"
    )


def _adds_items(request: QueuedMutationRequest) -> bool:
    payload = request.payload
    return request.mutation_type in _ADDING_MUTATION_TYPES or (
        isinstance(payload, ProjectWritePayload)
        and payload.write_kind in _ADDING_WRITE_KINDS
    )


def _linked_annotations(request: QueuedMutationRequest) -> tuple[ResourceRef, ...]:
    if request.mutation_type != CollaborationMutationType.PLAN_ITEMS_DELETE:
        return ()
    return tuple(
        resource
        for resource in request.dependency_resources
        if resource.resource_type == CollaborationResourceType.ANNOTATION.value
    )


def _checked_resources(request: QueuedMutationRequest) -> tuple[ResourceRef, ...]:
    if _deletes_pages(request):
        return request.resources + request.dependency_resources
    return request.resources + _linked_annotations(request)


def _refuses_the_own_plan_items(conflict: SynchronizationConflict) -> bool:
    return (
        conflict.resource.resource_type in _PLAN_ITEM_LISTS
        and conflict.expected is None
        and conflict.actual is None
    )


_PLAN_ITEM_LISTS = frozenset(
    {
        CollaborationResourceType.TAKEOFFS_COLLECTION.value,
        CollaborationResourceType.ANNOTATIONS_COLLECTION.value,
    }
)
_NO_RECOVERED_VALUE = object()
PLACER_LOCK_GRACE_SECONDS = 10.0

_NON_CREATING_MUTATION_TYPES = frozenset(
    {
        CollaborationMutationType.PLAN_GEOMETRY,
        CollaborationMutationType.TAKEOFF_PROPERTIES,
        CollaborationMutationType.ANNOTATION_UPDATE,
        CollaborationMutationType.PAGE_SETTINGS,
    }
)
_RECOVERED_REQUIRED_UID_MAPS = (
    ("takeoff_uids", "takeoffs"),
    ("annotation_uids", "annotations"),
    ("condition_uids", "conditions"),
)
_RECOVERED_OPTIONAL_UID_MAPS = (
    ("project_uids", "projects"),
    ("bid_uids", "bids"),
    ("page_uids", "pages"),
    ("layer_uids", "layers"),
    ("area_uids", "areas"),
)


def _recovered_payload_value(result: DurableOperationResult) -> object:
    try:
        payload = json.loads(result.result_payload)
    except (TypeError, ValueError):
        return _NO_RECOVERED_VALUE
    if (
        not isinstance(payload, dict)
        or set(payload) != {"value", "value_available"}
        or payload["value_available"] is not True
    ):
        return _NO_RECOVERED_VALUE
    return payload["value"]


def _recovered_created_identities(value: list) -> tuple[str, ...] | None:
    if any(item is None for item in value):
        return None
    created_resource_ids = tuple(str(item) for item in value)
    if any(not item for item in created_resource_ids) or len(
        set(created_resource_ids)
    ) != len(created_resource_ids):
        return None
    return created_resource_ids


def _recovered_removed_rows(value: object) -> RemovedTakeoffRows | None:
    if not isinstance(value, dict) or set(value) != {
        "percents",
        "references",
        "guids",
    }:
        return None
    try:
        return RemovedTakeoffRows.from_value(value)
    except (TypeError, ValueError):
        return None


def _recovered_annotation_layers(value: dict) -> tuple[tuple[str, str], ...] | None:
    layers = value.get("annotation_layers", {})
    if not isinstance(layers, dict) or not all(
        isinstance(layer_uid, str) for layer_uid in layers.values()
    ):
        return None
    return tuple(sorted(layers.items()))


def _recovered_uid_map(
    projection_name: str, mapping: object
) -> tuple[tuple[str, str], ...] | None:
    if not isinstance(mapping, dict):
        return None
    if any(source is None or target is None for source, target in mapping.items()):
        return None
    normalized = tuple(
        sorted((str(source), str(target)) for source, target in mapping.items())
    )
    sources = tuple(source for source, _target in normalized)
    targets = tuple(target for _source, target in normalized)
    if any(not identity for identity in (*sources, *targets)):
        return None
    if projection_name == "annotations":
        try:
            target_identities = tuple(
                (
                    parse_annotation_resource_id(source)[0],
                    target,
                )
                for source, target in normalized
            )
        except ValueError:
            return None
    else:
        target_identities = targets
    if len(set(target_identities)) != len(target_identities):
        return None
    return normalized


def _recovered_created_uid_maps(
    request: QueuedMutationRequest, value: dict
) -> tuple[tuple[str, ...], list, tuple[str, ...], tuple[str, ...]] | None:
    if not {
        "takeoff_uids",
        "annotation_uids",
        "condition_uids",
    }.issubset(value):
        return None
    created_uid_maps = []
    for result_name, projection_name in (
        *_RECOVERED_REQUIRED_UID_MAPS,
        *(item for item in _RECOVERED_OPTIONAL_UID_MAPS if item[0] in value),
    ):
        normalized = _recovered_uid_map(projection_name, value[result_name])
        if normalized is None:
            return None
        created_uid_maps.append((projection_name, normalized))
    map_values = {
        name: tuple(target for _source, target in values)
        for name, values in created_uid_maps
    }
    if request.mutation_type == CollaborationMutationType.PROJECT_IMPORT:
        created_resource_ids = tuple(
            target
            for name, targets in map_values.items()
            if name != "projects"
            for target in targets
        )
    else:
        created_resource_ids = map_values["takeoffs"] + map_values["annotations"]
    return (
        created_resource_ids,
        created_uid_maps,
        map_values["conditions"],
        map_values.get("pages", ()),
    )


@dataclass(frozen=True)
class SqlCollaborationServices:
    descriptor_registry: IDatabaseDescriptorRegistry
    store: ICollaborationStore
    remote_reader: IRemoteChangeReader
    dispatcher: IThreadCallbackBridge
    reconciliation: RemoteChangeReconciliationService
    capability_service: DatabaseCapabilityService
    session_registry: IDatabaseSessionRegistry
    concurrency_tokens: object
    local_drafts: LocalDraftRegistry


def _blocks_a_drain(
    state: PendingMutationState, *, waiting_for_reconnect: bool
) -> bool:
    return state in {
        PendingMutationState.EXECUTING,
        PendingMutationState.PROJECTING,
    } or (state == PendingMutationState.QUEUED and not waiting_for_reconnect)


class SqlCollaborationCoordinator:
    def __init__(
        self,
        services: SqlCollaborationServices,
        event_bus,
        supported_schema_version: int,
        polling_policy: CollaborationPollingPolicy = _DEFAULT_POLLING_POLICY,
        *,
        pending_mutations: PendingMutationRegistry,
        operation_journal: IPendingSqlOperationRepository,
        clock: Callable[[], float] = time.monotonic,
        waiting_changes: WaitingSqlChangeKeeper | None = None,
    ) -> None:
        self._waiting_changes = waiting_changes
        self._waiting_files_told: set[str] = set()
        self._waiting_change_replayer: (
            Callable[[str, tuple[WaitingSqlChangeReplay, ...]], tuple[str, ...]] | None
        ) = None
        self._registry = services.descriptor_registry
        self._store = services.store
        self._remote_reader = services.remote_reader
        self._dispatcher = services.dispatcher
        self._reconciliation = services.reconciliation
        self._capabilities = services.capability_service
        self._sessions = services.session_registry
        self._concurrency_tokens = services.concurrency_tokens
        self._local_drafts = services.local_drafts
        if pending_mutations is None:
            raise sqlcollaborationcoordinator_requires_pending_mutations()
        if operation_journal is None:
            raise sqlcollaborationcoordinator_requires_operation_journal()
        self._pending_mutations = pending_mutations
        self._operation_journal = operation_journal
        self._event_bus = event_bus
        self._uncertain_callbacks: dict[
            str,
            tuple[
                QueuedMutationRequest,
                Callable[[QueuedMutationResult], None],
            ],
        ] = {}
        self._projection_failures: dict[str, _ProjectionFailure] = {}
        self._supported_schema_version = supported_schema_version
        self._polling_policy = polling_policy
        self._clock = clock
        self._own_publication = _OwnPublicationGuard()
        self._restart_steps: dict[str, int] = {}
        self._restart_not_before: dict[str, float] = {}
        self._client_instance_id = str(uuid.uuid4())
        self._runtimes: dict[str, _DatabaseRuntime] = {}
        self._lock = threading.Lock()
        self._next_generation = 0
        self._shutting_down = False
        self._shutdown_state = CollaborationShutdownState.RUNNING
        self._shutdown_callbacks: list[Callable[[bool, str], None]] = []
        self._database_drains: dict[
            tuple[str, int], list[Callable[[bool, str], None]]
        ] = {}
        self._local_detach_drains: set[tuple[str, int]] = set()
        self._database_cleanup_failures: dict[str, str] = {}
        self._mutation_drain_callbacks: dict[
            str, list[Callable[[bool, str], None]]
        ] = {}
        self._close_drain_callbacks: dict[str, list[Callable[[bool, str], None]]] = {}
        self._slow_saves: dict[str, frozenset[str]] = {}
        self._outlasted_a_close: set[str] = set()
        self._unsaved_lock = threading.Lock()
        self._unsaved_writes: dict[str, dict[str, _UnsavedWrite]] = {}
        self._kept_write_ids: set[str] = set()
        self._withdrawn_write_ids: set[str] = set()
        self._writes_given_up: dict[str, tuple[str, ...]] = {}
        self._shutdown_cleanup_errors: list[str] = []
        self._event_bus.subscribe(AppEvents.FILE_OPENED, self._on_file_opened)
        self._event_bus.subscribe(AppEvents.FILE_UNLOADED, self._on_file_unloaded)
        self._event_bus.subscribe(
            AppEvents.DATABASE_REFRESHED, self._on_database_refreshed
        )
        self._event_bus.subscribe(
            AppEvents.DATABASE_CAPABILITIES_CHANGED,
            self._on_database_capabilities_changed,
        )

    def set_waiting_change_replayer(
        self,
        replayer: Callable[[str, tuple[WaitingSqlChangeReplay, ...]], tuple[str, ...]],
    ) -> None:
        self._waiting_change_replayer = replayer

    def _on_file_opened(self, file_path: str, **_event_data) -> None:
        self.start_database(file_path)

    def _on_file_unloaded(self, file_path: str, **_event_data) -> None:
        descriptor = self._registry.resolve(file_path)
        database_id = descriptor.database_id if descriptor is not None else file_path
        if descriptor is not None and descriptor.backend == DatabaseBackend.SQL_SERVER:
            self._reconciliation.forget_damaged_shared_rows(database_id)
        for operation_id in self._writes_given_up.pop(database_id, ()):
            self.cancel_queued_mutation(database_id, operation_id)
        self.stop_database_async(database_id)

    def _on_database_refreshed(self, file_path: str, **_event_data) -> None:
        runtime = self._runtime(file_path)
        if runtime is None:
            return
        had_resource_conflicts = bool(
            self._capabilities.collaboration_status(file_path).conflicted_resources
        )
        self._capabilities.clear_collaboration_conflicts(file_path)
        if self._worker_has_ended(runtime):
            recoverable = runtime.end_reason in _RECOVERABLE_END_REASONS
            if had_resource_conflicts:
                if recoverable:
                    self._event_bus.publish(
                        AppEvents.DATABASE_CAPABILITIES_CHANGED,
                        file_path=file_path,
                    )
                else:
                    with self._publishing_own_event():
                        self._event_bus.publish(
                            AppEvents.DATABASE_CAPABILITIES_CHANGED,
                            file_path=file_path,
                        )
            elif recoverable:
                self._restart_ended_worker(file_path)
            return
        if self.request_reload(file_path):
            return
        if had_resource_conflicts:
            self._event_bus.publish(
                AppEvents.DATABASE_CAPABILITIES_CHANGED,
                file_path=file_path,
            )

    def request_reload(self, database_id: str) -> bool:
        runtime = self._runtime(database_id)
        if runtime is None:
            return False
        damaged = self._reconciliation.damaged_bid(database_id)
        with runtime.lock:
            if (
                damaged is not None
                and runtime.session is not None
                and not runtime.recovery_requested
            ):
                runtime.healthy = False
                runtime.pending_delivery = True
                runtime.recovery_requested = True
                runtime.recovery_ready = False
                runtime.recovery_keeps_queue = True
            if runtime.recovery_requested and not runtime.recovery_ready:
                runtime.recovery_attempted = False
                runtime.recovery_retry_count = 0
                runtime.recovery_retry_at = None
        return self.resume_controlled_recovery(database_id)

    def resume_controlled_recovery(self, database_id: str) -> bool:
        runtime = self._runtime(database_id)
        if runtime is None:
            return False
        with runtime.lock:
            if not runtime.recovery_requested or runtime.recovery_attempted:
                return False
            runtime.recovery_attempted = True
            runtime.recovery_ready = True
            runtime.command_event.set()
        self._capabilities.clear_collaboration_conflicts(database_id)
        self._set_state(
            database_id,
            SynchronizationState.CONNECTING,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOADING_THE_LATEST_CHANGES_FROM_THE_DATABASE,
        )
        return True

    def _on_database_capabilities_changed(self, file_path: str, **_event_data) -> None:
        if self._own_publication.depth:
            return
        runtime = self._runtime(file_path)
        if runtime is None or not self._worker_has_ended(runtime):
            return
        self._restart_ended_worker(file_path)

    @staticmethod
    def _worker_has_ended(runtime: _DatabaseRuntime) -> bool:
        thread = runtime.thread
        return thread is not None and thread.ident is not None and not thread.is_alive()

    def _restart_ended_worker(self, database_id: str) -> None:
        if not self._admit_reprobe_restart(database_id):
            return
        self.stop_database_async(
            database_id,
            "reconfigured",
            lambda success, _message: (
                self.start_database(database_id) if success else None
            ),
        )

    def _admit_reprobe_restart(self, database_id: str) -> bool:
        now = self._clock()
        with self._lock:
            if now < self._restart_not_before.get(database_id, 0.0):
                return False
            step = self._restart_steps.get(database_id, 0)
            self._restart_not_before[database_id] = now + self._reconnect_delay(step)
            self._restart_steps[database_id] = min(
                step + 1, len(self._polling_policy.reconnect_backoff_seconds) - 1
            )
        return True

    def _clear_restart_backoff(self, database_id: str) -> None:
        with self._lock:
            self._restart_steps.pop(database_id, None)
            self._restart_not_before.pop(database_id, None)

    @contextmanager
    def _publishing_own_event(self):
        depth = self._own_publication.depth
        self._own_publication.depth = depth + 1
        try:
            yield
        finally:
            self._own_publication.depth = depth

    def start_database(
        self,
        database_id: str,
        *,
        retry_initial_failure: bool = True,
        on_initial_open: Callable[[bool, str], None] | None = None,
    ) -> bool:
        descriptor = self._registry.resolve(database_id)
        if (
            descriptor is None
            or descriptor.backend != DatabaseBackend.SQL_SERVER
            or descriptor.schema_version != self._supported_schema_version
        ):
            return False
        with self._lock:
            database_is_draining = any(
                draining_database_id == database_id
                for draining_database_id, _generation in self._database_drains
            )
            if (
                self._shutting_down
                or database_id in self._runtimes
                or database_is_draining
                or database_id in self._database_cleanup_failures
            ):
                return False
            self._next_generation += 1
            runtime = _DatabaseRuntime(
                database_id,
                self._next_generation,
                retry_initial_failure=retry_initial_failure,
                initial_open_callback=on_initial_open,
            )
            runtime.thread = threading.Thread(
                target=self._worker,
                args=(runtime,),
                daemon=True,
                name=f"SqlCollaboration-{database_id[:8]}",
            )
            self._runtimes[database_id] = runtime
        self._set_state(database_id, SynchronizationState.CONNECTING)
        runtime.thread.start()
        return True

    def stop_database_async(
        self,
        database_id: str,
        reason: str = "closed",
        callback: Callable[[bool, str], None] | None = None,
    ) -> None:
        if reason in _LOCAL_DETACH_REASONS:
            self._clear_restart_backoff(database_id)
        runtime = self._detach_runtime(database_id, reason)
        if runtime is None:
            finalize_local_detach = False
            with self._lock:
                drain_key = next(
                    (key for key in self._database_drains if key[0] == database_id),
                    None,
                )
                if drain_key is not None:
                    if reason in _LOCAL_DETACH_REASONS:
                        self._local_detach_drains.add(drain_key)
                    if callback is not None:
                        self._database_drains[drain_key].append(callback)
                    return
                cleanup_failure = self._database_cleanup_failures.get(database_id)
                if reason in _LOCAL_DETACH_REASONS:
                    self._database_cleanup_failures.pop(database_id, None)
                    cleanup_failure = None
                    finalize_local_detach = True
            if finalize_local_detach:
                self._finalize_database_stop(database_id, -1)
            if callback is not None:
                self._invoke_completion_callback(
                    callback,
                    cleanup_failure is None,
                    cleanup_failure or "",
                )
            return
        drain_key = (runtime.database_id, runtime.generation)
        with self._lock:
            self._database_drains[drain_key] = (
                [callback] if callback is not None else []
            )
            if reason in _LOCAL_DETACH_REASONS:
                self._local_detach_drains.add(drain_key)
        thread = threading.Thread(
            target=self._drain_database,
            args=(runtime,),
            daemon=False,
            name=f"SqlCollaborationDrain-{database_id[:8]}",
        )
        thread.start()

    def _detach_runtime(self, database_id: str, reason: str) -> _DatabaseRuntime | None:
        with self._lock:
            runtime = self._runtimes.pop(database_id, None)
        if runtime is None:
            return None
        self._settle_slow_saves(database_id)
        self._complete_initial_open(
            runtime,
            False,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_DATABASE_OPENING_WAS_STOPPED,
        )
        runtime.close_reason = reason
        runtime.stop_event.set()
        runtime.ready_event.set()
        runtime.command_event.set()
        self._set_state(
            database_id,
            SynchronizationState.READ_ONLY,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_CLOSING,
        )
        return runtime

    def _drain_database(
        self,
        runtime: _DatabaseRuntime,
    ) -> None:
        try:
            if runtime.thread is not None:
                runtime.thread.join(self._database_drain_timeout(runtime.database_id))
                _require_worker_stopped(runtime.thread)
            cleanup_errors = tuple(runtime.cleanup_errors)
            payload = (
                runtime.database_id,
                runtime.generation,
                not cleanup_errors,
                "; ".join(cleanup_errors),
            )
        except RuntimeError as exc:
            payload = (
                runtime.database_id,
                runtime.generation,
                False,
                _user_failure_text(exc),
            )
        self._dispatcher.dispatch(self._complete_database_drain, payload)

    def _database_drain_timeout(self, database_id: str) -> float:
        descriptor = self._registry.resolve(database_id)
        if descriptor is None or descriptor.backend != DatabaseBackend.SQL_SERVER:
            return _DATABASE_DRAIN_GRACE_SECONDS
        location = descriptor.location
        return float(
            location.connection_timeout_seconds
            + location.command_timeout_seconds
            + _DATABASE_DRAIN_GRACE_SECONDS
        )

    def _complete_database_drain(self, payload) -> None:
        database_id, generation, success, message = payload
        with self._lock:
            drain_key = (database_id, generation)
            callbacks = tuple(self._database_drains.pop(drain_key, ()))
            local_detach = drain_key in self._local_detach_drains
            self._local_detach_drains.discard(drain_key)
            if local_detach:
                success = True
                message = ""
            elif not success and not message:
                message = SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_CLEANUP_FAILED_FOR.format(
                    database_id=database_id
                )
            if success:
                self._database_cleanup_failures.pop(database_id, None)
            else:
                self._database_cleanup_failures[database_id] = message
            if self._shutting_down and message:
                self._shutdown_cleanup_errors.append(message)
        if success:
            self._finalize_database_stop(database_id, generation)
        self._complete_shutdown_if_drained()
        for callback in callbacks:
            self._invoke_completion_callback(callback, success, message)

    def _finalize_database_stop(self, database_id: str, generation: int) -> None:
        with self._lock:
            current = self._runtimes.get(database_id)
            if current is not None and current.generation != generation:
                return
        self._concurrency_tokens.clear_database(database_id)
        self._set_state(database_id, SynchronizationState.STOPPED)

    def update_presence(
        self,
        database_id: str,
        bid_uid: str | None,
        page_uid: str | None,
        mode: PresenceMode = PresenceMode.VIEWING,
    ) -> None:
        runtime = self._runtime(database_id)
        if runtime is None:
            return
        with runtime.lock:
            runtime.bid_uid = int(bid_uid) if bid_uid else None
            runtime.page_uid = int(page_uid) if page_uid else None
            runtime.mode = mode
        self._show_bid_damage(database_id)

    def _show_bid_damage(self, database_id: str) -> None:
        shown = self._capabilities.collaboration_status(database_id)
        message = self._bid_damage_message(database_id)
        if shown.state == SynchronizationState.HEALTHY and shown.message != message:
            self._set_state(database_id, SynchronizationState.HEALTHY, message)

    def _bid_damage_message(self, database_id: str) -> str:
        damaged = self._reconciliation.damaged_bid(database_id)
        return "" if damaged is None else damaged.message

    def status(self, database_id: str) -> CollaborationStatus:
        return self._capabilities.collaboration_status(database_id)

    def metrics(self, database_id: str) -> CollaborationMetrics:
        runtime = self._runtime(database_id)
        if runtime is None:
            return CollaborationMetrics(database_id)
        with runtime.lock:
            return CollaborationMetrics(
                database_id=database_id,
                poll_count=runtime.poll_count,
                poll_duration_seconds=runtime.poll_duration_seconds,
                transaction_count=runtime.transaction_count,
                change_row_count=runtime.change_row_count,
                reconciliation_count=runtime.reconciliation_count,
                reconciliation_duration_seconds=(
                    runtime.reconciliation_duration_seconds
                ),
                retention_gap_count=runtime.retention_gap_count,
                reconnect_count=runtime.reconnect_count,
            )

    def enter_conflict(self, database_id: str, message: str) -> None:
        runtime = self._runtime(database_id)
        if runtime is None:
            return
        with runtime.lock:
            runtime.healthy = False
            runtime.pending_delivery = True
            runtime.recovery_requested = True
            runtime.recovery_ready = False
            runtime.command_event.set()
        self._set_state(
            database_id,
            SynchronizationState.CONFLICTED,
            message,
        )

    def enter_resource_conflict(
        self, database_id: str, resource: ResourceRef, message: str = ""
    ) -> None:
        if self._runtime(database_id) is None:
            return
        self._capabilities.add_collaboration_conflict(database_id, resource)
        self.enter_conflict(
            database_id,
            message
            or SQL_COLLABORATION_COORDINATOR_MESSAGE_A_PENDING_REMOTE_TRANSACTION_OVERLAPS_AN,
        )

    def uses_sql_collaboration(self, database_id: str) -> bool:
        descriptor = self._registry.resolve(database_id)
        return (
            descriptor is not None and descriptor.backend == DatabaseBackend.SQL_SERVER
        )

    def queue_request(
        self,
        request: QueuedMutationRequest,
        operation: Callable[[], MutationExecutionResult],
        callback: Callable[[QueuedMutationResult], None],
        *,
        result_validator: Callable[[MutationExecutionResult], str] | None = None,
    ) -> int:
        runtime = self._runtime(request.database_id)
        generation = runtime.generation if runtime is not None else 0
        try:
            self._pending_mutations.begin(
                request,
                runtime_generation=generation,
            )
        except ValueError as exc:
            return self._reject_mutation_submission(
                request.database_id,
                request.operation_id,
                _callback_of_unlisted_import(request, callback),
                _user_failure_text(exc, _import_path_of(request)),
                owns_pending_entry=False,
            )
        try:
            self._save_operation_record(PendingSqlOperationRecord.from_request(request))
        except (OSError, ValueError):
            return self._reject_mutation_submission(
                request.database_id,
                request.operation_id,
                _callback_of_unlisted_import(request, callback),
                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_COULD_NOT_BE,
            )
        queued = _QueuedMutation(
            database_id=request.database_id,
            runtime_generation=generation,
            operation_id=request.operation_id,
            owning_surface=request.owning_surface,
            resources=request.resources,
            dependency_resources=request.dependency_resources,
            operation=operation,
            callback=self._callback_of_import(request, callback),
            typed_request=request,
            result_validator=result_validator,
            edit_lease_handle=request.edit_lease_handle,
        )
        return self._enqueue_mutation(runtime, queued)

    def cancel_queued_mutation(self, database_id: str, operation_id: str) -> bool:
        runtime = self._runtime(database_id)
        if runtime is None:
            return False
        with runtime.lock:
            pending = self._pending_mutations.get(operation_id)
            if (
                pending is None
                or pending.runtime_generation != runtime.generation
                or pending.state != PendingMutationState.QUEUED
            ):
                return False
            runtime.cancelled_mutation_ids.add(operation_id)
            runtime.command_event.set()
        with self._unsaved_lock:
            self._withdrawn_write_ids.add(operation_id)
        self._forget_waiting_change(operation_id)
        return True

    def drain_database_mutations_async(
        self,
        database_id: str,
        callback: Callable[[bool, str], None],
        *,
        closing: bool = False,
    ) -> None:
        with self._lock:
            callbacks = self._mutation_drain_callbacks.setdefault(database_id, [])
            callbacks.append(callback)
            if closing:
                self._close_drain_callbacks.setdefault(database_id, []).append(callback)
        self._complete_mutation_drain_if_ready(database_id)

    def drain_all_mutations_async(self, callback: Callable[[bool, str], None]) -> None:
        with self._lock:
            database_ids = tuple(self._runtimes)
        if not database_ids:
            self._invoke_completion_callback(callback, True, "")
            return
        remaining = set(database_ids)
        failures: list[str] = []
        completion_lock = threading.Lock()

        def completed(database_id: str, success: bool, message: str) -> None:
            with completion_lock:
                if database_id not in remaining:
                    return
                remaining.remove(database_id)
                if not success:
                    if not message:
                        logger.warning(
                            "Mutation drain for %s failed without a message",
                            database_id,
                        )
                    failures.append(
                        message
                        or SQL_COLLABORATION_COORDINATOR_MESSAGE_SOME_PENDING_CHANGES_COULD_NOT
                    )
                finished = not remaining
            if finished:
                self._invoke_completion_callback(
                    callback,
                    not failures,
                    "; ".join(failures),
                )

        for database_id in database_ids:
            self.drain_database_mutations_async(
                database_id,
                lambda success, message, current=database_id: completed(
                    current, success, message
                ),
                closing=True,
            )

    def abandon_close_drain(self) -> None:
        with self._lock:
            abandoned = self._close_drain_callbacks
            self._close_drain_callbacks = {}
            for database_id, given_up in abandoned.items():
                remaining = [
                    callback
                    for callback in self._mutation_drain_callbacks.pop(database_id, ())
                    if callback not in given_up
                ]
                if remaining:
                    self._mutation_drain_callbacks[database_id] = remaining
        slow_saves = {
            database_id: running
            for database_id in abandoned
            if (running := self._unfinished_saves(database_id))
        }
        self._outlasted_a_close.update(*slow_saves.values())
        self._set_slow_saves(slow_saves)

    def saves_still_running(self) -> int:
        with self._lock:
            database_ids = tuple(self._runtimes)
        return sum(
            len(self._unfinished_saves(database_id)) for database_id in database_ids
        )

    def _unfinished_saves(self, database_id: str) -> frozenset[str]:
        runtime = self._runtime(database_id)
        if runtime is None:
            return frozenset()
        waiting = self._waiting_for_reconnect(runtime)
        return frozenset(
            pending.request.operation_id
            for pending in self._pending_mutations.for_database(database_id)
            if pending.request.lifecycle_critical
            and _blocks_a_drain(pending.state, waiting_for_reconnect=waiting)
        )

    def _settle_slow_saves(self, database_id: str) -> None:
        slow = self._slow_saves.get(database_id)
        if slow is None or slow & self._unfinished_saves(database_id):
            return
        self._set_slow_saves(
            {
                other: saves
                for other, saves in self._slow_saves.items()
                if other != database_id
            }
        )

    def _set_slow_saves(self, slow_saves: dict[str, frozenset[str]]) -> None:
        was_running = bool(self._slow_saves)
        self._slow_saves = slow_saves
        if bool(slow_saves) != was_running:
            self._event_bus.publish(
                AppEvents.SLOW_SAVE_STATE_CHANGED, running=bool(slow_saves)
            )

    def _complete_mutation_drain_if_ready(self, database_id: str) -> None:
        self._settle_slow_saves(database_id)
        with self._lock:
            callbacks = self._mutation_drain_callbacks.get(database_id)
            if callbacks is None:
                return
            runtime = self._runtimes.get(database_id)
            closing = database_id in self._close_drain_callbacks
        waiting = (
            closing and runtime is not None and self._waiting_for_reconnect(runtime)
        )
        withdrawn = self._withdrawn_writes() if waiting else frozenset()
        critical = [
            pending.state
            for pending in self._pending_mutations.for_database(database_id)
            if pending.request.lifecycle_critical
            and pending.request.operation_id not in withdrawn
        ]
        if any(
            _blocks_a_drain(state, waiting_for_reconnect=waiting) for state in critical
        ):
            return
        unconfirmed = PendingMutationState.UNCERTAIN in critical
        kept = waiting and (PendingMutationState.QUEUED in critical or unconfirmed)

        with self._lock:
            callbacks = tuple(self._mutation_drain_callbacks.pop(database_id, ()))
            self._close_drain_callbacks.pop(database_id, None)
        with self._unsaved_lock:
            unsaved = tuple(self._unsaved_writes.pop(database_id, {}).values())
        failures = [write.message for write in unsaved]
        if unsaved:
            failures.append(_not_saved_message([write.kind for write in unsaved]))
        if kept:
            failures.append(
                SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_ARE_WAITING_FOR_THE
            )
        elif unconfirmed:
            failures.append(
                SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_SENT_AS_THE_CONNECTION
            )
        message = "; ".join(dict.fromkeys(failures))
        for callback in callbacks:
            self._invoke_completion_callback(callback, not failures, message)

    def _callback_of_import(
        self,
        request: QueuedMutationRequest,
        callback: Callable[[QueuedMutationResult], None],
    ) -> Callable[[QueuedMutationResult], None]:
        import_path = _import_path_of(request)
        if not import_path:
            return callback

        def complete(result: QueuedMutationResult) -> None:
            try:
                callback(result)
            except Exception as error:
                if self._pending_mutations.get(result.operation_id) is not None:
                    raise
                _log_failed_import(import_path, type(error).__name__, logging.ERROR)

        return complete

    def _enqueue_mutation(
        self,
        runtime: _DatabaseRuntime | None,
        request: _QueuedMutation,
    ) -> int:
        database_id = request.database_id
        operation_id = request.operation_id
        callback = _callback_of_unlisted_import(request.typed_request, request.callback)
        if runtime is None or not (
            self._capabilities.is_editable(database_id)
            or self._waiting_for_reconnect(runtime)
        ):
            return self._refuse_unqueued_mutation(
                request.typed_request,
                callback,
                QueuedMutationResult(
                    database_id=database_id,
                    runtime_generation=(
                        runtime.generation if runtime is not None else 0
                    ),
                    operation_id=operation_id,
                    outcome_status=MutationOutcomeStatus.REJECTED,
                    message=SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR,
                ),
            )
        damaged = self._reconciliation.damaged_bid(database_id)
        if (
            damaged is not None
            and request.typed_request.bid_uid == damaged.bid_uid
            and _adds_items(request.typed_request)
        ):
            return self._refuse_unqueued_mutation(
                request.typed_request,
                callback,
                QueuedMutationResult(
                    database_id=database_id,
                    runtime_generation=runtime.generation,
                    operation_id=operation_id,
                    outcome_status=MutationOutcomeStatus.REJECTED,
                    message=damaged.message,
                    bid_damaged=True,
                ),
            )
        rejection_message = ""
        waiting_for_reconnect = kept_for_reconnect = only_in_memory = False

        with self._lock:
            current = self._runtimes.get(database_id)
            queued = (
                current is runtime
                and not self._shutting_down
                and database_id not in self._mutation_drain_callbacks
            )
            if not queued:
                rejection_message = SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_IS_BEING_CLOSED_OR
            if queued:
                with runtime.lock:
                    kept_for_reconnect = runtime.drop_started_at is not None
                    waiting_for_reconnect = (
                        kept_for_reconnect
                        or runtime.end_reason is not None
                        or (runtime.session is None and not runtime.stop_event.is_set())
                    )
                    queued = (
                        (
                            (runtime.session is not None and runtime.established)
                            or kept_for_reconnect
                        )
                        and runtime.end_reason is None
                        and not runtime.recovery_requested
                        and not runtime.stop_event.is_set()
                    )
            if queued:
                with runtime.lock:
                    runtime.queued_sequence += 1
                    runtime.own_operation_ids.append(request.operation_id)
                    request = replace(request, sequence=runtime.queued_sequence)
                if runtime.mutation_requests.full():
                    queued = False
                    rejection_message = SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_QUEUE_IS_FULL
                else:
                    if kept_for_reconnect:
                        only_in_memory = self._record_kept_writes(runtime, (request,))
                    runtime.mutation_requests.put_nowait(request)
                    if not kept_for_reconnect:
                        only_in_memory = self._record_kept_writes(runtime, (request,))
                    runtime.command_event.set()

        if queued:
            self._dispatch_pending_mutation_state(
                request.typed_request,
                PendingMutationState.QUEUED,
            )
            if only_in_memory:
                self._tell_changes_only_in_memory(runtime)
            return runtime.generation
        return self._refuse_unqueued_mutation(
            request.typed_request,
            callback,
            QueuedMutationResult(
                database_id=database_id,
                runtime_generation=runtime.generation,
                operation_id=operation_id,
                outcome_status=MutationOutcomeStatus.REJECTED,
                message=rejection_message or self._reason_not_sent(runtime),
                connection_lost=waiting_for_reconnect,
            ),
        )

    @staticmethod
    def _reason_not_sent(runtime: _DatabaseRuntime) -> str:
        with runtime.lock:
            if runtime.stop_event.is_set():
                return SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_WAS_CLOSED_BEFORE_THE
            if runtime.recovery_requested:
                return SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_HAD_TO_BE_RELOADED_BEFORE
        return SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR

    def _refuse_unqueued_mutation(
        self,
        request: QueuedMutationRequest,
        callback: Callable[[QueuedMutationResult], None],
        result: QueuedMutationResult,
    ) -> int:
        self._note_unsaved_write(result)
        self._finish_pending(result.operation_id)
        self._remove_record_of(request)
        self._dispatch_mutation_result(callback, result)
        return -1

    def _reject_mutation_submission(
        self,
        database_id: str,
        operation_id: str,
        callback: Callable[[QueuedMutationResult], None],
        message: str,
        *,
        owns_pending_entry: bool = True,
    ) -> int:
        runtime = self._runtime(database_id)
        generation = runtime.generation if runtime is not None else 0
        result = QueuedMutationResult(
            database_id=database_id,
            runtime_generation=generation,
            operation_id=operation_id,
            outcome_status=MutationOutcomeStatus.REJECTED,
            message=message,
        )
        if owns_pending_entry:
            self._note_unsaved_write(result)
            self._finish_pending(operation_id)
            self._dispatch_mutation_result(callback, result)

        else:
            self._dispatcher.dispatch(
                self._complete_unregistered_rejection, (callback, result)
            )
        return -1

    @staticmethod
    def _complete_unregistered_rejection(payload) -> None:
        callback, result = payload
        try:
            callback(result)
        except Exception:
            logger.exception("SQL rejected-submission completion callback failed")

    def _save_operation_record(self, record: PendingSqlOperationRecord) -> None:
        self._operation_journal.save(record)

    def _transition_operation_record(
        self, request: QueuedMutationRequest, state: PendingMutationState
    ) -> bool:
        try:
            self._operation_journal.save(
                PendingSqlOperationRecord.from_request(request, state)
            )
        except (OSError, ValueError) as exc:
            _log_change_error(
                exc,
                _import_path_of(request),
                "Could not persist SQL operation %s state %s",
                request.operation_id,
                state.value,
                level=logging.ERROR,
            )
            return False
        return True

    def _remove_record_of(self, request: QueuedMutationRequest) -> bool:
        return self._remove_operation_record(
            request.operation_id, request.mutation_type, _import_path_of(request)
        )

    def _remove_operation_record(
        self, operation_id: str, mutation_type: str, import_path: str = ""
    ) -> bool:
        try:
            self._operation_journal.remove(operation_id)
        except (OSError, ValueError) as exc:
            if mutation_type == CollaborationMutationType.PROJECT_IMPORT:
                logger.log(
                    logging.ERROR,
                    "Could not remove SQL operation record %s of the import of %s: %s",
                    operation_id,
                    import_path or "-",
                    type(exc).__name__,
                )
            else:
                logger.exception(
                    "Could not remove SQL operation record %s", operation_id
                )
            return False
        return True

    def request_local_edit(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        callback: Callable[[EditLeaseResult], None],
        *,
        dependency_resources: tuple[ResourceRef, ...] = (),
        operation_id: str = "",
        owning_surface: str = "desktop",
    ) -> None:
        normalized_resources = tuple(sorted(set(resources)))
        normalized_dependencies = tuple(sorted(set(dependency_resources)))
        descriptor = self._registry.resolve(database_id)
        if not normalized_resources:
            self._dispatch_lease_result(
                callback,
                EditLeaseResult(
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_EDIT_LEASE_REQUIRES_AT_LEAST,
                ),
            )
            return
        if descriptor is not None and descriptor.backend == DatabaseBackend.ACCESS:
            draft_id = str(uuid.uuid4())
            self._dispatch_lease_result(
                callback,
                EditLeaseResult(
                    True,
                    handle=EditLeaseHandle(
                        database_id=database_id,
                        draft_id=draft_id,
                        runtime_generation=0,
                        operation_id=operation_id or "access-local-edit",
                        owning_surface=owning_surface,
                        resources=normalized_resources,
                        dependency_resources=normalized_dependencies,
                    ),
                ),
            )
            return
        runtime = self._runtime(database_id)
        if runtime is None:
            self._dispatch_lease_result(
                callback,
                EditLeaseResult(
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_AVAILABLE_FOR,
                ),
            )
            return
        if not self._capabilities.is_editable(database_id):
            self._dispatch_lease_result(
                callback,
                EditLeaseResult(
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR,
                ),
            )
            return
        damaged = self._reconciliation.damaged_bid(database_id)
        if damaged is not None and any(
            resource.bid_uid == damaged.bid_uid for resource in normalized_resources
        ):
            self._dispatch_lease_result(
                callback, EditLeaseResult(False, damaged.message)
            )
            return
        first_resource = normalized_resources[0]
        try:
            draft = self._local_drafts.add(
                new_draft(
                    draft_type=(
                        resource_definition(first_resource.resource_type).family.value
                        + "_editor"
                    ),
                    database_id=database_id,
                    bid_uid=next(
                        (
                            resource.bid_uid
                            for resource in normalized_resources
                            if resource.bid_uid is not None
                        ),
                        None,
                    ),
                    page_uid=(
                        int(first_resource.resource_id)
                        if first_resource.resource_type == "page"
                        and first_resource.resource_id.isdecimal()
                        else None
                    ),
                    owning_surface=owning_surface,
                    affected_resources=normalized_resources,
                    dependency_resources=normalized_dependencies,
                    base_tokens=self._concurrency_tokens.tokens_for_resources(
                        database_id, normalized_resources
                    ),
                    operation_id=operation_id,
                    writes_dependencies=False,
                ),
                shared_identities=self._identities_held_by_leases(
                    runtime, normalized_resources, other_than_surface=owning_surface
                ),
            )
        except ValueError as exc:
            self._log_lock_event(
                "refused",
                database_id,
                normalized_resources,
                surface=owning_surface,
                reason="open-in-this-session",
            )
            self._dispatch_lease_result(
                callback,
                EditLeaseResult(
                    False,
                    _user_failure_text(exc),
                ),
            )
            return
        request = EditLeaseRequest(
            database_id=database_id,
            draft_id=draft.draft_id,
            operation_id=draft.operation_id,
            owning_surface=owning_surface,
            resources=normalized_resources,
            dependency_resources=normalized_dependencies,
        )
        with self._lock:
            current = self._runtimes.get(database_id)
            queued = current is runtime and not self._shutting_down
            if queued:
                with runtime.lock:
                    queued = (
                        runtime.session is not None
                        and not runtime.recovery_requested
                        and not runtime.stop_event.is_set()
                    )
            if queued:
                runtime.edit_requests.put((request, callback))
                runtime.command_event.set()
        if not queued:
            self._local_drafts.finish(draft.draft_id)
            self._dispatch_lease_result(
                callback,
                EditLeaseResult(
                    False,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_COLLABORATION_STOPPED_BEFORE_THE_EDIT_QUEUED,
                ),
            )

    def end_edit_lease(self, handle: EditLeaseHandle) -> None:
        runtime = self._runtime(handle.database_id, handle.runtime_generation)
        if runtime is None:
            return
        runtime.release_requests.put(handle)
        runtime.command_event.set()

    def has_unsaved_local_drafts(self, database_id: str) -> bool:
        return self._local_drafts.has_unsaved_editor_drafts(database_id)

    def discard_local_draft(self, database_id: str, draft_id: str) -> None:
        draft = self._local_drafts.get(draft_id)
        if draft is None or draft.database_id != database_id:
            return
        self.end_edit_lease(
            EditLeaseHandle(
                database_id=draft.database_id,
                draft_id=draft.draft_id,
                runtime_generation=draft.runtime_generation,
                operation_id=draft.operation_id,
                owning_surface=draft.owning_surface,
                resources=draft.affected_resources,
                dependency_resources=draft.dependency_resources,
                locks=draft.leases,
            )
        )

    @property
    def shutdown_state(self) -> CollaborationShutdownState:
        with self._lock:
            return self._shutdown_state

    def databases_waiting_for_reconnect(self) -> tuple[str, ...]:
        with self._lock:
            runtimes = tuple(self._runtimes.values())
        return tuple(
            runtime.database_id
            for runtime in runtimes
            if self._waiting_for_reconnect(runtime)
        )

    def keeps_writes_for_reconnect(self, database_id: str) -> bool:
        runtime = self._runtime(database_id)
        if runtime is None or self._worker_has_ended(runtime):
            return False
        with runtime.lock:
            started = runtime.drop_started_at
        return started is not None and not self._kept_too_long(started)

    def reloading(self, database_id: str) -> bool:
        runtime = self._runtime(database_id)
        if runtime is None:
            return False
        with runtime.lock:
            return runtime.kept_for_reload

    def _kept_too_long(self, started: float) -> bool:
        return self._clock() - started > KEPT_WRITES_MAX_SECONDS

    def writes_waiting_for_reconnect(self, database_id: str | None = None) -> int:
        withdrawn = self._withdrawn_writes()
        return sum(
            pending.state == PendingMutationState.QUEUED
            and pending.request.operation_id not in withdrawn
            for waiting_id in self.databases_waiting_for_reconnect()
            if database_id in (None, waiting_id)
            for pending in self._pending_mutations.for_database(waiting_id)
        )

    def withdraw_waiting_writes_once_unloaded(self, database_id: str) -> None:
        self._writes_given_up[database_id] = tuple(
            pending.request.operation_id
            for pending in self._pending_mutations.for_database(database_id)
        )

    def _withdrawn_writes(self) -> frozenset[str]:
        with self._unsaved_lock:
            return frozenset(self._withdrawn_write_ids)

    def request_shutdown(
        self, callback: Callable[[bool, str], None] | None = None
    ) -> None:
        terminal_result: tuple[bool, str] | None = None
        with self._lock:
            if self._shutdown_state == CollaborationShutdownState.CLOSED:
                terminal_result = (True, "")
            elif self._shutdown_state == CollaborationShutdownState.CLEANUP_FAILED:
                terminal_result = (False, "; ".join(self._shutdown_cleanup_errors))
            else:
                if callback is not None:
                    self._shutdown_callbacks.append(callback)
                if self._shutdown_state != CollaborationShutdownState.RUNNING:
                    return
                self._shutting_down = True
                self._shutdown_state = CollaborationShutdownState.STOP_REQUESTED
                self._shutdown_cleanup_errors.extend(
                    message
                    for message in self._database_cleanup_failures.values()
                    if message not in self._shutdown_cleanup_errors
                )
                database_ids = tuple(self._runtimes)
        if terminal_result is not None:
            if callback is not None:
                self._invoke_completion_callback(callback, *terminal_result)
            return
        for database_id in database_ids:
            self.stop_database_async(database_id, "shutdown")
        with self._lock:
            self._shutdown_state = CollaborationShutdownState.DRAINING
        self._complete_shutdown_if_drained()

    def _complete_shutdown_if_drained(self) -> None:
        with self._lock:
            if (
                self._shutdown_state != CollaborationShutdownState.DRAINING
                or self._runtimes
                or self._database_drains
            ):
                return
            self._shutdown_state = CollaborationShutdownState.STOP_REQUESTED
            should_unsubscribe = not self._shutdown_cleanup_errors
        unsubscribe_errors = self._unsubscribe() if should_unsubscribe else ()
        with self._lock:
            self._shutdown_cleanup_errors.extend(
                message
                for message in unsubscribe_errors
                if message not in self._shutdown_cleanup_errors
            )
            message = "; ".join(self._shutdown_cleanup_errors)
            success = not self._shutdown_cleanup_errors
            self._shutdown_state = (
                CollaborationShutdownState.CLOSED
                if success
                else CollaborationShutdownState.CLEANUP_FAILED
            )
            callbacks = tuple(self._shutdown_callbacks)
            self._shutdown_callbacks.clear()
        for callback in callbacks:
            self._invoke_completion_callback(callback, success, message)

    @staticmethod
    def _invoke_completion_callback(
        callback: Callable[[bool, str], None], success: bool, message: str
    ) -> None:
        try:
            callback(success, message)
        except Exception:
            logger.exception("SQL collaboration completion callback failed")

    def _unsubscribe(self) -> tuple[str, ...]:
        errors = []
        subscriptions = (
            (AppEvents.FILE_OPENED, self._on_file_opened),
            (AppEvents.FILE_UNLOADED, self._on_file_unloaded),
            (AppEvents.DATABASE_REFRESHED, self._on_database_refreshed),
            (
                AppEvents.DATABASE_CAPABILITIES_CHANGED,
                self._on_database_capabilities_changed,
            ),
        )
        for event_type, callback in subscriptions:
            try:
                self._event_bus.unsubscribe(event_type, callback)
            except Exception as exc:
                message = (
                    "SQL collaboration event unsubscription failed for "
                    f"{event_type}: {exc}"
                )
                logger.exception(message)
                errors.append(message)
        return tuple(errors)

    def _worker(self, runtime: _DatabaseRuntime) -> None:
        try:
            self._run_worker(runtime)
        except Exception as exc:
            logger.log(
                logging.ERROR,
                SQL_COLLABORATION_COORDINATOR_LOG_SQL_COLLABORATION_WORKER_STOPPED_AFTER_AN.format(
                    error_type=type(exc).__name__
                ),
                exc_info=None if _follows(exc, runtime.failed_import_error) else exc,
            )
            self._note_worker_end(runtime, _WorkerEndReason.INTERNAL_ERROR)
            try:
                self._handle_worker_failure(
                    runtime,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_TO_THE_DATABASE_STOPPED,
                )
            except Exception:
                runtime.cleanup_errors.append(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_FAILED_SQL_COLLABORATION_WORKER_COULD
                )
        finally:
            self._save_waiting_changes_again(runtime.database_id)
            try:
                self._reset_session(runtime, close_reason=runtime.close_reason)
            except Exception:
                runtime.cleanup_errors.append(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_COMPLETE_SESSION_CLEANUP
                )
            if runtime.end_reason is not None:
                self._dispatcher.dispatch(
                    self._publish_kept_writes_expired, runtime.database_id
                )

    def _run_worker(self, runtime: _DatabaseRuntime) -> None:
        loop = _WorkerLoopState(previous_loop=time.monotonic())
        while not runtime.stop_event.is_set():
            runtime.failed_import_error = None
            try:
                if not self._run_worker_iteration(runtime, loop):
                    break
            except DatabaseCatalogError as exc:
                if not self._recover_from_catalog_error(runtime, loop, exc):
                    break
            except OSError as exc:
                if not self._recover_from_lost_connection(runtime, loop, exc):
                    break
            except ValueError as exc:
                self._request_reconciliation_after_failure(runtime, exc)

    def _run_worker_iteration(
        self, runtime: _DatabaseRuntime, loop: _WorkerLoopState
    ) -> bool:
        loop_started = time.monotonic()
        with runtime.lock:
            session_before_gap = runtime.session
        if (
            session_before_gap is not None
            and loop_started - loop.previous_loop > COLLABORATION_STALE_SECONDS
        ):
            self._handle_worker_failure(
                runtime,
                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_COLLABORATION_SESSION_EXPIRED_WHILE_THE,
                keep_queued=True,
            )
            loop.previous_loop = loop_started
            return True
        loop.previous_loop = loop_started
        if not self._settle_recovery_request(runtime):
            return True
        if runtime.session is None:
            self._expire_kept_writes(runtime)
            if not self._open_worker_session(runtime):
                return False
            loop.next_heartbeat = time.monotonic()
            loop.reconnect_attempt = 0
        return self._serve_worker_session(runtime, loop)

    def _settle_recovery_request(self, runtime: _DatabaseRuntime) -> bool:
        with runtime.lock:
            recovery_requested = runtime.recovery_requested
            recovery_ready = runtime.recovery_ready
            keep_queued = runtime.recovery_keeps_queue
        if not recovery_requested:
            return True
        if runtime.session is not None:
            with runtime.lock:
                runtime.kept_for_reload = keep_queued
            self._reset_session(runtime, keep_queued=keep_queued)
        if not recovery_ready:
            self._expire_kept_writes(runtime)
            self._dispatch_due_recovery_retry(runtime)
            runtime.command_event.wait(0.25)
            runtime.command_event.clear()
            return False
        with runtime.lock:
            runtime.recovery_requested = False
            runtime.recovery_ready = False
            runtime.pending_delivery = False
            runtime.feed_epoch = ""
        return True

    def _open_worker_session(self, runtime: _DatabaseRuntime) -> bool:
        session = self._store.start_session(
            runtime.database_id,
            str(uuid.uuid4()),
            self._client_instance_id,
            getpass.getuser(),
            platform.node(),
            APPLICATION_VERSION,
            stop_requested=runtime.stop_event.is_set,
        )
        if session is None:
            return False
        session_generation = self._install_session(runtime, session)
        if runtime.stop_event.is_set():
            return False
        if not self._waiting_for_reconnect(runtime):
            self._concurrency_tokens.forget_own_saves(runtime.database_id)
        with runtime.lock:
            runtime.versions_on_screen = (
                self._concurrency_tokens.versions(runtime.database_id)
                | runtime.versions_on_screen
            )
        self._concurrency_tokens.load_database(
            runtime.database_id, with_loaded_bids=True
        )

        if runtime.stop_event.is_set():
            return False
        navigation_owner = self._reconciliation.capture_navigation_owner(
            runtime.database_id
        )
        hydrated = self._remote_reader.initial_reconciliation(
            runtime.database_id,
            runtime.bid_uid,
            session.last_acknowledged_version,
        )
        if runtime.stop_event.is_set():
            return False
        self._recover_journaled_operations(runtime)
        if runtime.stop_event.is_set():
            return False
        self._dispatcher.dispatch(
            self._on_session_started,
            (
                runtime.database_id,
                runtime.generation,
                session_generation,
                hydrated,
                navigation_owner,
            ),
        )
        while not runtime.stop_event.is_set():
            if runtime.ready_event.wait(timeout=0.25):
                break
        return not runtime.stop_event.is_set()

    def _serve_worker_session(
        self, runtime: _DatabaseRuntime, loop: _WorkerLoopState
    ) -> bool:
        self._process_release_requests(runtime)
        self._process_mutation_requests(runtime)
        self._catch_up_after_stale_write(runtime)
        self._process_edit_requests(runtime)
        self._release_unclaimed_placer_locks(runtime)
        if runtime.stop_event.is_set():
            return False
        now = time.monotonic()
        if now >= loop.next_heartbeat:
            self._heartbeat(runtime)
            self._save_waiting_changes_again(runtime.database_id)
            loop.next_heartbeat = now + self._polling_policy.heartbeat_seconds
        if runtime.stop_event.is_set():
            return False
        self._poll_locks(runtime)
        if runtime.stop_event.is_set():
            return False
        self._poll(runtime)
        if runtime.stop_event.is_set():
            return False
        if not self._publish_caught_up_session(runtime):
            return False
        runtime.command_event.wait(self._next_poll_interval(runtime))
        runtime.command_event.clear()
        return True

    def _publish_caught_up_session(self, runtime: _DatabaseRuntime) -> bool:
        with runtime.lock:
            caught_up = (
                not runtime.pending_delivery
                and runtime.acknowledged_version >= runtime.observed_high_water_version
            )
            needs_restored_event = (
                caught_up
                and runtime.restored_session_generation != runtime.session_generation
            )
            if needs_restored_event:
                runtime.restored_session_generation = runtime.session_generation
            runtime.healthy = caught_up
            active_session = runtime.session
            active_session_generation = runtime.session_generation
        if not needs_restored_event or active_session is None:
            return True
        if not self._capabilities.mark_connected(runtime.database_id):
            self._handle_worker_failure(
                runtime,
                SQL_COLLABORATION_COORDINATOR_MESSAGE_YOUR_PERMISSION_TO_EDIT_THIS_DATABASE,
                SynchronizationState.READ_ONLY,
            )
            self._note_worker_end(runtime, _WorkerEndReason.READ_ONLY_REQUIRED)
            return False
        with runtime.lock:
            runtime.established = True
            runtime.recovery_keeps_queue = False
            runtime.recovery_attempted = False
            runtime.recovery_retry_count = 0
            runtime.recovery_retry_at = None
            drop_started_at = runtime.drop_started_at
        if drop_started_at is not None and self._kept_too_long(drop_started_at):
            self._dispatcher.dispatch(
                self._publish_kept_writes_expired, runtime.database_id
            )
        self._clear_restart_backoff(runtime.database_id)
        self._sessions.register(runtime.database_id, active_session.session_id)
        self._dispatcher.dispatch(
            self._on_connection_restored,
            (
                runtime.database_id,
                runtime.generation,
                active_session_generation,
            ),
        )
        return True

    def _recover_from_catalog_error(
        self,
        runtime: _DatabaseRuntime,
        loop: _WorkerLoopState,
        exc: DatabaseCatalogError,
    ) -> bool:
        if runtime.stop_event.is_set():
            return False
        failed_before_establishment = not runtime.established
        failure_state = (
            SynchronizationState.CREDENTIAL_REQUIRED
            if exc.credential_required
            else (
                SynchronizationState.READ_ONLY
                if exc.read_only_required
                else SynchronizationState.DISCONNECTED
            )
        )
        self._handle_worker_failure(
            runtime,
            str(exc),
            failure_state,
            keep_queued=exc.connection_lost or exc.retryable,
            reason_not_sent=_reason_behind(exc),
        )
        if not exc.retryable or (
            failed_before_establishment and not runtime.retry_initial_failure
        ):
            self._note_worker_end(runtime, self._catalog_end_reason(runtime, exc))
            return False
        self._wait_before_reconnect(runtime, loop)
        return True

    def _recover_from_lost_connection(
        self, runtime: _DatabaseRuntime, loop: _WorkerLoopState, exc: OSError
    ) -> bool:
        if runtime.stop_event.is_set():
            return False
        failed_before_establishment = not runtime.established
        import_failed = exc is runtime.failed_import_error
        logger.warning(
            "SQL collaboration worker for %s lost its connection: %s",
            runtime.database_id,
            type(exc).__name__ if import_failed else exc,
            exc_info=None if import_failed else exc,
        )
        self._handle_worker_failure(runtime, _os_error_message(exc), keep_queued=True)
        if failed_before_establishment and not runtime.retry_initial_failure:
            self._note_worker_end(runtime, _WorkerEndReason.TRANSIENT_OPEN_FAILURE)
            return False
        self._wait_before_reconnect(runtime, loop)
        return True

    def _wait_before_reconnect(
        self, runtime: _DatabaseRuntime, loop: _WorkerLoopState
    ) -> None:
        delay = self._reconnect_delay(loop.reconnect_attempt)
        with runtime.lock:
            runtime.reconnect_count += 1
        loop.reconnect_attempt = min(
            loop.reconnect_attempt + 1,
            len(self._polling_policy.reconnect_backoff_seconds) - 1,
        )
        runtime.stop_event.wait(delay)

    def _request_reconciliation_after_failure(
        self, runtime: _DatabaseRuntime, exc: ValueError
    ) -> None:
        message = _user_failure_text(exc)
        self._handle_worker_failure(
            runtime,
            message,
            reason_not_sent=SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_HAD_TO_BE_RELOADED_BEFORE,
        )
        with runtime.lock:
            runtime.pending_delivery = True
        self._dispatcher.dispatch(
            self._on_reconciliation_required,
            (runtime.database_id, runtime.generation, message),
        )

    @staticmethod
    def _catalog_end_reason(
        runtime: _DatabaseRuntime, exc: DatabaseCatalogError
    ) -> _WorkerEndReason:
        if exc.session_expired:
            return _WorkerEndReason.SESSION_EXPIRED
        if exc.credential_required:
            return _WorkerEndReason.CREDENTIAL_REQUIRED
        if exc.read_only_required:
            return _WorkerEndReason.READ_ONLY_REQUIRED
        if exc.retryable:
            return _WorkerEndReason.TRANSIENT_OPEN_FAILURE
        if runtime.marker_lookup_blocked:
            return _WorkerEndReason.MARKER_LOOKUP_BLOCKED
        return _WorkerEndReason.NON_RETRYABLE_ERROR

    @staticmethod
    def _install_session(
        runtime: _DatabaseRuntime,
        session: DatabaseSession,
    ) -> int:
        with runtime.lock:
            runtime.session_generation += 1
            runtime.session = session
            runtime.acknowledged_version = session.last_acknowledged_version
            runtime.observed_high_water_version = session.last_acknowledged_version
            runtime.feed_epoch = ""
            runtime.pending_delivery = False
            runtime.healthy = False
            return runtime.session_generation

    def _process_mutation_requests(self, runtime: _DatabaseRuntime) -> None:
        if runtime.stop_event.is_set():
            return
        with runtime.lock:
            if (
                not runtime.healthy
                or runtime.pending_delivery
                or runtime.recovery_requested
            ):
                return
            shown = runtime.shown_session_generation == runtime.session_generation
        if not shown and not self._capabilities.is_editable(runtime.database_id):
            return
        self._settle_kept_writes(runtime)
        self._replay_waiting_changes(runtime)
        request = self._take_queued_mutation(runtime)
        if request is None:
            return
        try:
            if not self._drop_queued_behind_stale_write(runtime, request):
                self._execute_queued_mutation(runtime, request)
        finally:
            with runtime.lock:
                runtime.overtaken_items -= runtime.overtaking_items
                runtime.overtaking_items = frozenset()
            self._save_waiting_changes_again(runtime.database_id)
            if not runtime.mutation_requests.empty():
                runtime.command_event.set()
            else:
                runtime.append_wait_deadline = None
                with runtime.lock:
                    runtime.stale_items.clear()
                    runtime.deleted_items.clear()
                    runtime.unconfirmed_items.clear()
                    runtime.unconfirmed_lists.clear()
                    runtime.changed_lists.clear()

    def _take_queued_mutation(
        self, runtime: _DatabaseRuntime
    ) -> _QueuedMutation | None:
        with self._lock:
            if self._older_changes_go_first(runtime):
                return None
            try:
                request = runtime.mutation_requests.get_nowait()
            except queue.Empty:
                return None
            with runtime.lock:
                if (
                    runtime.older_changes_first or runtime.waiting_file_in_use
                ) and self._stale_item(runtime, request) is None:
                    runtime.overtaking_items = frozenset(
                        resource.lease_identity
                        for resource in request.resources
                        if resource.lease_identity not in runtime.overtaken_items
                    )
                    runtime.overtaken_items |= runtime.overtaking_items
            return request

    def _older_changes_go_first(self, runtime: _DatabaseRuntime) -> bool:
        draining = runtime.database_id in self._mutation_drain_callbacks
        with runtime.lock:
            return runtime.older_changes_first and not draining

    def _save_waiting_changes_again(self, database_id: str) -> None:
        if self._waiting_changes is not None:
            self._waiting_changes.save_again(database_id)

    def _mark_items_changed_remotely(self, runtime: _DatabaseRuntime, batch) -> None:
        with runtime.lock:
            own = set(runtime.own_operation_ids)
        changed = {
            change.resource.lease_identity: change.operation
            for change in batch.changes
            if change.transaction_id not in own
        }
        if not changed:
            return
        with runtime.mutation_requests.mutex:
            queued = tuple(runtime.mutation_requests.queue)
        waiting = changed.keys() & {
            resource.lease_identity
            for request in queued
            for resource in _checked_resources(request.typed_request)
            if not appends_to_collection(request.typed_request.mutation_type, resource)
        }
        if not waiting:
            return
        with runtime.lock:
            for identity in waiting:
                runtime.stale_items[identity] = runtime.queued_sequence
                if changed[identity] == ChangeOperation.DELETE:
                    runtime.deleted_items.add(identity)

    @staticmethod
    def _stale_resources(runtime: _DatabaseRuntime, request: _QueuedMutation):
        linked = _linked_annotations(request.typed_request)
        return (
            resource
            for resource in _checked_resources(request.typed_request)
            if (
                request.sequence <= runtime.stale_items.get(resource.lease_identity, 0)
                or _is_page_delete_behind(runtime.unconfirmed_lists, request, resource)
                or _is_page_delete_behind(runtime.changed_lists, request, resource)
            )
            and not appends_to_collection(request.typed_request.mutation_type, resource)
            and not (
                resource in linked and resource.lease_identity in runtime.deleted_items
            )
        )

    def _stale_item(
        self, runtime: _DatabaseRuntime, request: _QueuedMutation
    ) -> ResourceRef | None:
        if request.typed_request.compares_settings:
            return None
        return next(self._stale_resources(runtime, request), None)

    def _drop_queued_behind_stale_write(
        self, runtime: _DatabaseRuntime, request: _QueuedMutation
    ) -> bool:
        with runtime.lock:
            stale = self._stale_item(runtime, request)
            unconfirmed = stale is not None and (
                stale.lease_identity in runtime.unconfirmed_items
                or _is_page_delete_behind(runtime.unconfirmed_lists, request, stale)
            )

        if stale is None:
            return False
        reason = (
            SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CURRENT_VERSION_OF_THIS_SQL
            if unconfirmed
            else WRITER_MESSAGE_THIS_SQL_ITEM_CHANGED_IN_ANOTHER
        )
        logger.info(
            "SQL mutation %s was queued before a stale write of %s:%s and is "
            "dropped with it",
            request.operation_id,
            stale.resource_type,
            stale.resource_id,
        )
        self._dispatch_mutation_result(
            request.callback,
            QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.CONFLICT,
                message=reason,
                conflict=SynchronizationConflict(
                    database_id=request.database_id,
                    resource=stale,
                    reason=reason,
                ),
            ),
        )
        return True

    def _execute_queued_mutation(
        self, runtime: _DatabaseRuntime, request: _QueuedMutation
    ) -> None:
        admission = self._admit_queued_mutation(runtime, request)
        if admission is None:
            return
        session, session_generation = admission
        if not self._transition_operation_record(
            request.typed_request, PendingMutationState.EXECUTING
        ):
            self._dispatch_mutation_result(
                request.callback,
                QueuedMutationResult(
                    database_id=request.database_id,
                    runtime_generation=request.runtime_generation,
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                    message=(
                        SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_JOURNAL_COULD_NOT
                    ),
                ),
            )
            raise _OwnFailure(
                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_JOURNAL_IS_UNAVAILABLE,
                read_only_required=True,
            )
        self._dispatch_pending_mutation_state(
            request.typed_request,
            PendingMutationState.EXECUTING,
        )
        request = self._with_covering_edit_lease(runtime, request)
        prepared = self._prepare_mutation_draft(runtime, request)
        if prepared is None:
            return
        draft, acquired = prepared
        import_path = _import_path_of(request.typed_request)
        attempt = _MutationAttempt(
            result=QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.REJECTED,
            )
        )
        try:
            self._run_queued_mutation(
                runtime, request, session, draft, acquired, attempt
            )
        except (DatabaseCatalogError, OSError) as exc:
            if not self._is_plain_denial(exc):
                attempt.failure = exc
            if isinstance(exc, OSError):
                _log_change_error(
                    exc,
                    import_path,
                    "SQL mutation %s failed before commit: %s",
                    request.operation_id,
                    exc,
                )
            attempt.result = QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=(
                    _os_error_message(exc)
                    if isinstance(exc, OSError)
                    else _lock_refusal_text(exc, import_path)
                ),
                lock_holder=(
                    exc.lock_holder if isinstance(exc, DatabaseCatalogError) else None
                ),
                connection_lost=isinstance(exc, OSError),
                sign_in_required=(
                    isinstance(exc, DatabaseCatalogError) and exc.credential_required
                ),
            )
        except (RuntimeError, ValueError) as exc:
            attempt.result = QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=_user_failure_text(exc, import_path),
            )
        except Exception as exc:
            _log_change_error(
                exc,
                import_path,
                "SQL mutation %s failed before commit",
                request.operation_id,
                level=logging.ERROR,
            )
            attempt.result = QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_FAILED_BEFORE_IT
                ),
            )
        finally:
            self._finish_queued_mutation(
                runtime, request, session, session_generation, draft, acquired, attempt
            )
        if attempt.failure is not None:
            if import_path:
                runtime.failed_import_error = attempt.failure
            raise attempt.failure

    def _admit_queued_mutation(
        self, runtime: _DatabaseRuntime, request: _QueuedMutation
    ) -> tuple[DatabaseSession, int] | None:
        with runtime.lock:
            session = runtime.session
            cancelled = request.operation_id in runtime.cancelled_mutation_ids
            runtime.cancelled_mutation_ids.discard(request.operation_id)
            ready = (
                session is not None
                and request.runtime_generation == runtime.generation
                and runtime.healthy
                and not runtime.pending_delivery
                and not runtime.recovery_requested
                and not runtime.stop_event.is_set()
                and self._capabilities.is_editable(request.database_id)
            )
            session_generation = runtime.session_generation
            if ready and not cancelled:
                self._pending_mutations.transition(
                    request.operation_id,
                    PendingMutationState.EXECUTING,
                    runtime_generation=runtime.generation,
                )
        if cancelled or not ready:
            self._dispatch_mutation_result(
                request.callback,
                QueuedMutationResult(
                    database_id=request.database_id,
                    runtime_generation=request.runtime_generation,
                    operation_id=request.operation_id,
                    outcome_status=(MutationOutcomeStatus.CANCELLED_BEFORE_START),
                    message=(
                        SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_QUEUED_SQL_MUTATION_WAS_CANCELLED
                        if cancelled
                        else self._reason_not_sent(runtime)
                    ),
                ),
            )
            return None
        return session, session_generation

    def _prepare_mutation_draft(
        self, runtime: _DatabaseRuntime, request: _QueuedMutation
    ) -> tuple[LocalDraft, list] | None:
        first_resource = request.resources[0]
        lease_handle = request.edit_lease_handle
        if lease_handle is not None:
            draft = self._validated_mutation_edit_lease(
                runtime,
                request,
                lease_handle,
            )
            if draft is None:
                self._log_lock_event(
                    "refused",
                    request.database_id,
                    request.resources,
                    surface=request.owning_surface,
                    reason=f"lease-expired operation {request.operation_id}",
                )
                self._dispatch_mutation_result(
                    request.callback,
                    QueuedMutationResult(
                        database_id=request.database_id,
                        runtime_generation=request.runtime_generation,
                        operation_id=request.operation_id,
                        outcome_status=MutationOutcomeStatus.CONFLICT,
                        message=(
                            SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_GEOMETRY_EDIT_LEASE_EXPIRED_BEFORE
                        ),
                    ),
                )
                return None
            return draft, list(lease_handle.locks)
        try:
            draft = self._local_drafts.add(
                new_draft(
                    draft_type=(
                        resource_definition(first_resource.resource_type).family.value
                        + "_mutation"
                    ),
                    database_id=request.database_id,
                    bid_uid=next(
                        (
                            resource.bid_uid
                            for resource in request.resources
                            if resource.bid_uid is not None
                        ),
                        None,
                    ),
                    page_uid=None,
                    owning_surface=request.owning_surface,
                    affected_resources=request.resources,
                    dependency_resources=request.dependency_resources,
                    operation_id=request.operation_id,
                ),
                shared_identities=self._identities_held_by_leases(
                    runtime, request.resources
                ),
            )
        except ValueError as exc:
            self._dispatch_mutation_result(
                request.callback,
                QueuedMutationResult(
                    database_id=request.database_id,
                    runtime_generation=request.runtime_generation,
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.REJECTED,
                    message=_user_failure_text(
                        exc, _import_path_of(request.typed_request)
                    ),
                ),
            )
            return None
        return draft, []

    def _acquire_mutation_locks(
        self,
        runtime: _DatabaseRuntime,
        request: _QueuedMutation,
        session: DatabaseSession,
        resources: tuple[ResourceRef, ...],
    ):
        mutation_type = request.typed_request.mutation_type
        waits = any(
            appends_to_collection(mutation_type, resource) for resource in resources
        )
        started = self._clock()
        attempts = 0
        while True:
            attempts += 1
            try:
                locks = self._store.acquire_locks(
                    request.database_id,
                    session.session_id,
                    resources,
                    request.operation_id,
                )
            except DatabaseCatalogError as exc:
                if not (waits and self._is_plain_denial(exc)):
                    raise
                if runtime.append_wait_deadline is None:
                    runtime.append_wait_deadline = started + APPEND_LOCK_WAIT_SECONDS
                if self._clock() >= runtime.append_wait_deadline:
                    logger.info(
                        "SQL mutation %s stopped waiting for %s after %d attempts "
                        "in %.1f s",
                        request.operation_id,
                        ", ".join(
                            f"{resource.resource_type}/{resource.resource_id}"
                            for resource in resources
                        ),
                        attempts,
                        self._clock() - started,
                    )
                    raise
                logger.debug(
                    "SQL mutation %s waits for a held list: %s",
                    request.operation_id,
                    exc,
                )
                refusal = exc
            else:
                if waits:
                    runtime.append_wait_deadline = None
                return locks
            if runtime.stop_event.wait(APPEND_LOCK_RETRY_SECONDS):
                raise refusal

    def _run_queued_mutation(
        self,
        runtime: _DatabaseRuntime,
        request: _QueuedMutation,
        session: DatabaseSession,
        draft: LocalDraft,
        acquired: list,
        attempt: _MutationAttempt,
    ) -> None:
        all_resources = request.resources + request.dependency_resources
        self._concurrency_tokens.ensure_resources_loaded(
            request.database_id, all_resources
        )
        if request.edit_lease_handle is None:
            self._local_drafts.set_base_tokens(
                draft.draft_id,
                self._concurrency_tokens.tokens_for_resources(
                    request.database_id, all_resources
                ),
            )
            held = self._identities_held_by_leases(runtime, request.resources)
            to_acquire = tuple(
                resource
                for resource in request.resources
                if resource.lease_identity not in held
            )
            if to_acquire:
                acquired.extend(
                    self._acquire_mutation_locks(runtime, request, session, to_acquire)
                )
            self._local_drafts.activate(
                draft.draft_id,
                tuple(acquired),
                runtime_generation=runtime.generation,
            )
            for lock in acquired:
                self._sessions.register_lock(
                    request.database_id, lock.resource, lock.lock_token
                )
        work_result = request.operation()
        attempt.consumed_lock_tokens = work_result.consumed_lock_tokens
        if work_result.outcome_status == MutationOutcomeStatus.COMMITTED:
            self._hold_placer_locks(runtime, work_result.created_locks)
        validation_error = (
            request.result_validator(work_result)
            if request.result_validator is not None
            else ""
        )
        if work_result.outcome_status != MutationOutcomeStatus.COMMITTED:
            self._record_uncommitted_mutation(request, work_result, attempt)
        elif work_result.authoritative_result is None:
            attempt.result = QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                created_resource_ids=work_result.created_resource_ids,
                outcome_status=(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED),
                message=(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_COMMITTED_WITHOUT_AN
                ),
                commit_attempted=True,
            )
            attempt.failure = _OwnFailure(
                attempt.result.message,
                read_only_required=True,
            )
        elif validation_error:
            attempt.result = QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                created_resource_ids=work_result.created_resource_ids,
                authoritative_result=work_result.authoritative_result,
                outcome_status=(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED),
                message=validation_error,
                commit_attempted=True,
            )
            attempt.failure = _OwnFailure(
                validation_error,
                read_only_required=True,
            )
        else:
            self._hydrate_committed_mutation(request, work_result, attempt)

    def _record_uncommitted_mutation(
        self,
        request: _QueuedMutation,
        work_result: MutationExecutionResult,
        attempt: _MutationAttempt,
    ) -> None:
        conflict = work_result.conflict
        if work_result.rejection_reason is not None:
            message = rejection_reason_message(work_result.rejection_reason)
        elif conflict is not None:
            message = _conflict_refusal_text(
                conflict, _import_path_of(request.typed_request)
            )
        else:
            message = work_result.message
        attempt.result = QueuedMutationResult(
            database_id=request.database_id,
            runtime_generation=request.runtime_generation,
            operation_id=request.operation_id,
            created_resource_ids=work_result.created_resource_ids,
            authoritative_result=work_result.authoritative_result,
            outcome_status=work_result.outcome_status,
            message=message,
            conflict=conflict,
            commit_attempted=work_result.commit_attempted,
            rejection_reason=work_result.rejection_reason,
            lock_holder=conflict.lock_holder if conflict is not None else None,
        )
        if work_result.outcome_status == MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN:
            with self._lock:
                self._uncertain_callbacks[request.operation_id] = (
                    request.typed_request,
                    request.callback,
                )
            self._journal_unanswered_write(request.typed_request)
            attempt.failure = DatabaseCatalogError(
                SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_S_COMMIT_STATUS_MUST_BE_RESOLVED,
                retryable=True,
                connection_lost=True,
            )

    def _hydrate_committed_mutation(
        self,
        request: _QueuedMutation,
        work_result: MutationExecutionResult,
        attempt: _MutationAttempt,
    ) -> None:
        attempt.result = QueuedMutationResult(
            database_id=request.database_id,
            runtime_generation=request.runtime_generation,
            operation_id=request.operation_id,
            outcome_status=MutationOutcomeStatus.COMMITTED,
            created_resource_ids=work_result.created_resource_ids,
            authoritative_result=work_result.authoritative_result,
        )
        try:
            attempt.navigation_owner = self._reconciliation.capture_navigation_owner(
                request.database_id
            )
            attempt.local_hydrated = self._store.hydrate_operation(
                request.database_id,
                request.operation_id,
            )
        except (
            DatabaseCatalogError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            attempt.failure = (
                exc
                if isinstance(exc, (DatabaseCatalogError, OSError))
                else DatabaseCatalogError(
                    _user_failure_text(exc, _import_path_of(request.typed_request)),
                    retryable=True,
                )
            )
            attempt.result = QueuedMutationResult(
                database_id=request.database_id,
                runtime_generation=request.runtime_generation,
                operation_id=request.operation_id,
                created_resource_ids=work_result.created_resource_ids,
                authoritative_result=work_result.authoritative_result,
                outcome_status=(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED),
                message=(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_COMMITTED_BUT_RESULT_NOT_LOADED
                ),
                commit_attempted=True,
            )

    def _finish_queued_mutation(
        self,
        runtime: _DatabaseRuntime,
        request: _QueuedMutation,
        session: DatabaseSession,
        session_generation: int,
        draft: LocalDraft,
        acquired: list,
        attempt: _MutationAttempt,
    ) -> None:
        if attempt.result.outcome_status not in _UNSAVED_OUTCOMES:
            with runtime.lock:
                runtime.overtaking_items = frozenset()
        if request.edit_lease_handle is None:
            cleanup_failure = self._release_queued_mutation_resources(
                runtime,
                session,
                draft.draft_id,
                tuple(acquired),
                attempt.consumed_lock_tokens,
            )
            if cleanup_failure is not None:
                attempt.failure = cleanup_failure
        conflict = attempt.result.conflict
        if (
            conflict is not None
            and conflict.kind == SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY
        ):
            with runtime.lock:
                runtime.stale_write_catch_up = True
                for resource in request.resources:
                    runtime.stale_items[resource.lease_identity] = (
                        runtime.queued_sequence
                    )

        if attempt.result.outcome_status == MutationOutcomeStatus.COMMITTED:
            self._enter_projecting_state(request, attempt)
        if (
            attempt.local_hydrated is not None
            and attempt.result.outcome_status == MutationOutcomeStatus.COMMITTED
        ):
            self._dispatch_local_mutation_result(
                request.callback,
                attempt.result,
                attempt.local_hydrated,
                session_generation,
                attempt.navigation_owner,
            )
        else:
            self._dispatch_mutation_result(request.callback, attempt.result)

    def _enter_projecting_state(
        self, request: _QueuedMutation, attempt: _MutationAttempt
    ) -> None:
        self._pending_mutations.transition(
            request.operation_id,
            PendingMutationState.PROJECTING,
        )
        if self._transition_operation_record(
            request.typed_request, PendingMutationState.PROJECTING
        ):
            self._dispatch_pending_mutation_state(
                request.typed_request,
                PendingMutationState.PROJECTING,
            )
            return
        result = attempt.result
        attempt.result = QueuedMutationResult(
            database_id=request.database_id,
            runtime_generation=request.runtime_generation,
            operation_id=request.operation_id,
            created_resource_ids=result.created_resource_ids,
            authoritative_result=result.authoritative_result,
            outcome_status=(MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED),
            message=(
                SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_COMMITTED_BUT_RECORD_NOT_UPDATED
            ),
            commit_attempted=True,
        )
        attempt.failure = _OwnFailure(
            attempt.result.message,
            read_only_required=True,
        )

    @staticmethod
    def _is_plain_denial(error: BaseException) -> bool:
        return isinstance(error, DatabaseCatalogError) and not (
            error.retryable
            or error.session_expired
            or error.credential_required
            or error.read_only_required
        )

    def _validated_mutation_edit_lease(
        self,
        runtime: _DatabaseRuntime,
        request: _QueuedMutation,
        handle: EditLeaseHandle,
    ):
        draft = self._local_drafts.get(handle.draft_id)
        if (
            draft is None
            or draft.state != LocalDraftState.ACTIVE
            or draft.database_id != request.database_id
            or draft.runtime_generation != runtime.generation
            or draft.owning_surface != request.owning_surface
            or draft.affected_resources != handle.resources
            or draft.dependency_resources != handle.dependency_resources
            or not set(request.resources).issubset(handle.resources)
            or draft.leases != handle.locks
        ):
            return None
        resource_key = frozenset(
            resource.lease_identity for resource in handle.resources
        )
        with runtime.lock:
            if runtime.draft_ids.get(resource_key) != handle.draft_id:
                return None
            owned_tokens = {
                resource.lease_identity: runtime.owned_locks[
                    resource.lease_identity
                ].lock_token
                for resource in handle.resources
                if resource.lease_identity in runtime.owned_locks
            }
        handle_tokens = {
            lock.resource.lease_identity: lock.lock_token for lock in handle.locks
        }
        return draft if owned_tokens == handle_tokens else None

    def _identities_held_by_leases(
        self,
        runtime: _DatabaseRuntime,
        resources: tuple[ResourceRef, ...],
        *,
        other_than_surface: str | None = None,
    ) -> frozenset[tuple[str, str]]:
        with runtime.lock:
            holders = [
                (key, draft_id)
                for key, draft_id in runtime.draft_ids.items()
                if any(resource.lease_identity in key for resource in resources)
            ]
            owned = frozenset(
                resource.lease_identity
                for resource in resources
                if resource.lease_identity in runtime.owned_locks
            )
        leased: set[tuple[str, str]] = set()
        own_surface: set[tuple[str, str]] = set()
        for key, draft_id in holders:
            draft = self._local_drafts.get(draft_id)
            if draft is None:
                continue
            if other_than_surface is not None and (
                draft.owning_surface == other_than_surface
            ):
                own_surface.update(key)
            else:
                leased.update(key)
        return frozenset(owned & (leased - own_surface))

    def _with_covering_edit_lease(
        self, runtime: _DatabaseRuntime, request: _QueuedMutation
    ) -> _QueuedMutation:
        if request.edit_lease_handle is not None:
            self._log_lock_event(
                "borrowed",
                runtime.database_id,
                request.resources,
                surface=request.edit_lease_handle.owning_surface,
                reason=f"operation {request.operation_id}",
                level=logging.DEBUG,
            )
            return request
        wanted = frozenset(resource.lease_identity for resource in request.resources)
        with runtime.lock:
            candidates = [
                draft_id
                for resource_key, draft_id in runtime.draft_ids.items()
                if wanted <= resource_key
            ]
        for draft_id in candidates:
            draft = self._local_drafts.get(draft_id)
            if (
                draft is None
                or draft.state != LocalDraftState.ACTIVE
                or draft.runtime_generation != runtime.generation
            ):
                continue
            handle = EditLeaseHandle(
                database_id=draft.database_id,
                draft_id=draft.draft_id,
                runtime_generation=draft.runtime_generation,
                operation_id=draft.operation_id,
                owning_surface=draft.owning_surface,
                resources=draft.affected_resources,
                dependency_resources=draft.dependency_resources,
                locks=draft.leases,
            )
            self._log_lock_event(
                "borrowed",
                runtime.database_id,
                request.resources,
                surface=draft.owning_surface,
                reason=f"operation {request.operation_id}",
                level=logging.DEBUG,
            )
            return replace(
                request, edit_lease_handle=handle, owning_surface=draft.owning_surface
            )
        return request

    def _hold_placer_locks(self, runtime: _DatabaseRuntime, locks) -> None:
        if not locks:
            return
        deadline = self._clock() + PLACER_LOCK_GRACE_SECONDS
        with runtime.lock:
            for lock in locks:
                runtime.placer_locks[lock.resource.lease_identity] = (lock, deadline)

    def _release_unclaimed_placer_locks(self, runtime: _DatabaseRuntime) -> None:
        now = self._clock()
        with runtime.lock:
            session = runtime.session
            due = []
            for identity, (lock, deadline) in list(runtime.placer_locks.items()):
                if deadline > now:
                    continue
                del runtime.placer_locks[identity]
                due.append(lock)

        if session is None or not due:
            return
        for lock in due:
            self._store.release_lock(
                runtime.database_id, session.session_id, lock.lock_token
            )
        self._log_lock_event(
            "released",
            runtime.database_id,
            tuple(lock.resource for lock in due),
            session_id=session.session_id,
            surface="placer",
            reason="not-selected",
        )

    def _log_lock_event(
        self,
        event: str,
        database_id: str,
        resources,
        *,
        session_id: str = "",
        surface: str = "",
        reason: str = "",
        level: int = logging.INFO,
    ) -> None:
        if not logger.isEnabledFor(level):
            return
        logger.log(
            level,
            SQL_COLLABORATION_COORDINATOR_LOG_SQL_EDIT_LOCK_EVENT.format(
                event=event,
                resources=_lock_resources_text(resources),
                surface=surface or "-",
                session=session_id or "-",
                client=self._client_instance_id,
                database=database_id,
                reason=reason or "-",
            ),
        )

    def _release_queued_mutation_resources(
        self,
        runtime: _DatabaseRuntime,
        session: DatabaseSession,
        draft_id: str,
        locks: tuple[ResourceLock, ...],
        consumed_lock_tokens: tuple[str, ...] = (),
    ) -> DatabaseCatalogError | OSError | ValueError | None:
        cleanup_failure: DatabaseCatalogError | OSError | ValueError | None = None
        consumed = {token.casefold() for token in consumed_lock_tokens}
        for lock in locks:
            self._sessions.remove_lock(runtime.database_id, lock.resource)
            if lock.lock_token.casefold() in consumed:
                continue
            try:
                self._store.release_lock(
                    runtime.database_id, session.session_id, lock.lock_token
                )
            except (DatabaseCatalogError, OSError, ValueError) as exc:
                if cleanup_failure is None:
                    cleanup_failure = exc
        self._local_drafts.finish(draft_id)
        return cleanup_failure

    @staticmethod
    def _waiting_for_reconnect(runtime: _DatabaseRuntime) -> bool:
        with runtime.lock:
            return runtime.drop_started_at is not None and runtime.end_reason is None

    def _note_worker_end(
        self, runtime: _DatabaseRuntime, reason: _WorkerEndReason
    ) -> None:
        with self._lock:
            runtime.end_reason = reason

    def _keep_queued_writes(self, runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            dropped_now = runtime.drop_started_at is None
            if dropped_now:
                runtime.drop_started_at = self._clock()
                runtime.feed_before_drop = (
                    _FeedPosition(
                        runtime.acknowledged_version,
                        runtime.feed_epoch,
                        runtime.session.session_id,
                    )
                    if runtime.session is not None
                    else None
                )
        with runtime.mutation_requests.mutex:
            kept = tuple(runtime.mutation_requests.queue)
        if self._record_kept_writes(runtime, kept):
            self._tell_changes_only_in_memory(runtime)
        if dropped_now and kept:
            logger.info(
                "%d queued SQL writes for %s wait for the reconnect",
                len(kept),
                runtime.database_id,
            )
        self._dispatcher.dispatch(
            self._complete_mutation_drain_if_ready, runtime.database_id
        )

    def _journal_unanswered_write(self, request: QueuedMutationRequest) -> None:
        if self._waiting_changes is not None:
            self._waiting_changes.keep(
                self._database_guid(request.database_id),
                replace(request, payload=None),
                self._concurrency_tokens.tokens_for_resources(
                    request.database_id, request.resources
                ),
            )

    def _record_kept_writes(
        self, runtime: _DatabaseRuntime, kept: tuple[_QueuedMutation, ...]
    ) -> bool:
        resources = tuple(
            {
                resource
                for request in kept
                for resource in _checked_resources(request.typed_request)
            }
        )
        cached = dict(
            self._concurrency_tokens.tokens_for_resources(
                runtime.database_id, resources
            )
        )
        with runtime.lock:
            if runtime.drop_started_at is None:
                return False
            for resource in cached.keys() & runtime.versions_on_screen.keys():
                cached[resource] = runtime.versions_on_screen[resource]
            for resource, token in cached.items():
                runtime.tokens_before_drop.setdefault(resource, token)
            runtime.kept_resources.update(resources)
            current = runtime.tokens_before_drop | cached
            based = tuple(
                (
                    request,
                    runtime.kept_bases.setdefault(request.operation_id, current)
                    | dict.fromkeys(
                        self._stale_resources(runtime, request), _NO_SERVER_VERSION
                    ),
                )
                for request in kept
                if request.operation_id not in runtime.cancelled_mutation_ids
            )
        in_file = self._journal_waiting_changes(runtime.database_id, based)
        with self._unsaved_lock:
            self._kept_write_ids.update(request.operation_id for request in kept)
        return not in_file

    def _journal_waiting_changes(
        self,
        database_id: str,
        kept: tuple[tuple[_QueuedMutation, dict], ...],
    ) -> bool:
        keeper = self._waiting_changes
        if keeper is None or not kept:
            return True
        within_limit = keeper.keep_all(
            self._database_guid(database_id),
            tuple(
                (
                    request.typed_request,
                    tuple(
                        (resource, before[resource])
                        for resource in (
                            *request.resources,
                            *_linked_annotations(request.typed_request),
                        )
                        if resource in before
                    ),
                )
                for request, before in kept
            ),
        )
        return within_limit and keeper.all_in_file(database_id)

    def _tell_changes_only_in_memory(self, runtime: _DatabaseRuntime) -> None:
        with self._lock, runtime.lock:
            if (
                runtime.only_in_memory_told
                or runtime.drop_started_at is None
                or runtime.database_id in self._close_drain_callbacks
            ):
                return
            runtime.only_in_memory_told = True
        self._dispatcher.dispatch(
            self._publish_changes_only_in_memory, runtime.database_id
        )

    def _publish_changes_only_in_memory(self, database_id: str) -> None:
        self._event_bus.publish(
            AppEvents.STATUS_NOTICE,
            message=SQL_COLLABORATION_COORDINATOR_MESSAGE_WAITING_CHANGES_ARE_ONLY_IN_MEMORY,
            still_true=lambda: self._changes_are_only_in_memory(database_id),
        )

    def _changes_are_only_in_memory(self, database_id: str) -> bool:
        runtime = self._runtime(database_id)
        if runtime is None:
            return False
        with runtime.lock:
            kept = runtime.kept_bases.keys() - runtime.cancelled_mutation_ids
        waiting = {
            operation_id
            for operation_id in kept
            if self._pending_mutations.get(operation_id) is not None
        }
        return not self._waiting_changes.are_in_file(database_id, waiting)

    def _database_guid(self, database_id: str) -> str:
        descriptor = self._registry.resolve(database_id)
        location = descriptor.location if descriptor is not None else None
        if isinstance(location, SqlServerDatabaseLocation):
            return location.database_guid
        return ""

    def _finish_pending(self, operation_id: str) -> None:
        self._pending_mutations.finish(operation_id)
        self._forget_waiting_change(operation_id)

    def _drop_unclaimed_operation(self, operation_id: str, mutation_type: str) -> None:
        pending = self._pending_mutations.get(operation_id)
        if pending is None:
            self._remove_operation_record(operation_id, mutation_type)
        else:
            self._remove_record_of(pending.request)
            self._finish_pending(operation_id)

    def _forget_waiting_change(self, operation_id: str) -> None:
        if self._waiting_changes is not None:
            self._waiting_changes.forget(
                operation_id, self._concurrency_tokens.after_own_saves
            )

    def _replay_waiting_changes(self, runtime: _DatabaseRuntime) -> None:
        keeper = self._waiting_changes
        with runtime.lock:
            due = (
                (
                    runtime.waiting_replay_due
                    or (
                        runtime.waiting_file_in_use
                        and not runtime.mutation_requests.empty()
                    )
                )
                and runtime.established
                and runtime.healthy
                and not runtime.pending_delivery
                and runtime.drop_started_at is None
            )
        if keeper is None or not due:
            return
        database_id = runtime.database_id
        fresh, expired = keeper.restore(database_id, self._database_guid(database_id))
        file_in_use = keeper.file_in_use(database_id)
        with runtime.lock:
            runtime.waiting_file_in_use = file_in_use
            runtime.waiting_replay_due = not file_in_use
            runtime.older_changes_first = bool(fresh) and not file_in_use
            overtaken = frozenset(runtime.overtaken_items)
        if file_in_use:
            self._tell_waiting_file_in_use(database_id)
            return
        try:
            lost, stored = self._split_stored_changes(database_id, expired)
            replays, changed, changed_again = self._check_waiting_changes(
                database_id, fresh, overtaken
            )
        except (DatabaseCatalogError, OSError) as exc:
            logger.info(
                "Waiting SQL changes for %s are checked again later (%s)",
                database_id,
                type(exc).__name__,
            )
            return
        with runtime.lock:
            runtime.waiting_replay_due = False
            runtime.older_changes_first = bool(replays)
            runtime.overtaken_items.clear()
        for change in (*stored, *lost, *changed, *changed_again):
            keeper.forget(change.operation_id)
        if lost:
            self._dispatcher.dispatch(self._report_expired_waiting_changes, lost)
        if replays or changed or changed_again:
            logger.info(
                "%d waiting SQL changes for %s are sent again, %d are not",
                len(replays),
                database_id,
                len(changed) + len(changed_again),
            )
        self._dispatcher.dispatch(
            self._send_older_changes_first,
            (runtime, replays, changed, changed_again),
        )

    def _tell_waiting_file_in_use(self, database_id: str) -> None:
        with self._lock:
            if database_id in self._waiting_files_told:
                return
            self._waiting_files_told.add(database_id)
        self._dispatcher.dispatch(self._publish_waiting_file_in_use, database_id)

    def _publish_waiting_file_in_use(self, database_id: str) -> None:
        self._event_bus.publish(
            AppEvents.STATUS_NOTICE,
            message=SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_WAITING_CHANGES_COULD_NOT_BE_LOADED,
            still_true=lambda: self._waiting_file_is_in_use(database_id),
        )

    def _waiting_file_is_in_use(self, database_id: str) -> bool:
        return self._runtime(
            database_id
        ) is not None and self._waiting_changes.file_in_use(database_id)

    def _split_stored_changes(
        self, database_id: str, changes: tuple[WaitingSqlChange, ...]
    ) -> tuple[tuple[WaitingSqlChange, ...], tuple[WaitingSqlChange, ...]]:
        missing = []
        stored = []
        for change in changes:
            found = self._store.query_operation(database_id, change.operation_id).found
            (stored if found else missing).append(change)
        return tuple(missing), tuple(stored)

    def _check_waiting_changes(
        self,
        database_id: str,
        fresh: tuple[WaitingSqlChange, ...],
        overtaken: frozenset[tuple[str, str]],
    ) -> tuple[
        tuple[WaitingSqlChangeReplay, ...],
        tuple[WaitingSqlChange, ...],
        tuple[WaitingSqlChange, ...],
    ]:
        asked = tuple(
            change
            for change in fresh
            if self._pending_mutations.get(change.operation_id) is None
        )
        candidates, stored = self._split_stored_changes(database_id, asked)
        self._record_saves_of_changes(database_id, stored)
        based = tuple(
            dict.fromkeys(
                resource
                for change in candidates
                for resource, _ in change.base_versions
            )
        )
        tokens, deleted = self._concurrency_tokens.read_server_state(database_id, based)
        server = {resource: token.value.hex() for resource, token in tokens}
        checked: set[tuple[str, str]] = set()
        replays = []
        changed = []
        changed_again = []
        for change in candidates:
            touched = {resource.lease_identity for resource in change.resources}
            if touched & overtaken:
                changed_again.append(change)
                continue
            expected = tuple(
                (item.resource, item.expected.value.hex())
                for item in self._concurrency_tokens.after_own_saves(
                    database_id, change.expected_versions()
                )
                if item.resource.lease_identity not in checked
            )
            if any(
                resource in change.resources
                if resource in deleted
                else server.get(resource) != base
                for resource, base in expected
            ):
                changed.append(change)
                continue
            if change.payload is not None:
                checked |= touched
            replays.append(
                WaitingSqlChangeReplay(change=change, expected_versions=expected)
            )
        return tuple(replays), tuple(changed), tuple(changed_again)

    def _record_saves_of_changes(
        self, database_id: str, stored: tuple[WaitingSqlChange, ...]
    ) -> None:
        for change in stored:
            saved = self._own_result_versions(database_id, {change.operation_id}) or {}
            self._record_own_save(database_id, change.expected_versions(), saved)
        for change in stored:
            self._waiting_changes.forget(
                change.operation_id, self._concurrency_tokens.after_own_saves
            )

    def _record_own_save(self, database_id: str, checked: tuple, saved: dict) -> None:
        self._concurrency_tokens.record_own_save(
            database_id,
            checked,
            {
                item.resource: saved[item.resource.lease_identity]
                for item in checked
                if item.resource.lease_identity in saved
            },
        )

    def _report_expired_waiting_changes(
        self, expired: tuple[WaitingSqlChange, ...]
    ) -> None:
        self._report_waiting_changes(
            SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_10_MINUTES_OLD,
            expired,
        )

    def _send_older_changes_first(self, payload) -> None:
        runtime, replays, changed, changed_again = payload
        with runtime.lock:
            overtaken = frozenset(runtime.overtaken_items)
        passed = tuple(
            replay.change
            for replay in replays
            if any(
                resource.lease_identity in overtaken
                for resource in replay.change.resources
            )
        )
        replays = tuple(replay for replay in replays if replay.change not in passed)
        try:
            for change in passed:
                self._waiting_changes.forget(change.operation_id)
            self._send_waiting_changes(
                (runtime.database_id, replays, changed, (*changed_again, *passed))
            )
            older = {replay.change.operation_id for replay in replays}
            with runtime.mutation_requests.mutex:
                pending = runtime.mutation_requests.queue
                ordered = sorted(
                    pending, key=lambda request: request.operation_id not in older
                )
                pending.clear()
                pending.extend(ordered)
        finally:
            with runtime.lock:
                runtime.older_changes_first = False
                runtime.overtaken_items.clear()
            runtime.command_event.set()

    def _send_waiting_changes(self, payload) -> None:
        database_id, replays, changed, changed_again = payload
        replayer = self._waiting_change_replayer
        not_sent = set(
            replayer(database_id, replays)
            if replayer is not None and replays
            else (replay.change.operation_id for replay in replays)
        )
        failed = tuple(
            replay.change
            for replay in replays
            if replay.change.operation_id in not_sent
        )
        for change in failed:
            self._waiting_changes.forget(change.operation_id)
        self._report_waiting_changes(
            SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_ANOTHER_USER,
            changed,
            unsaved_change=False,
        )
        self._report_waiting_changes(
            SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_CHANGED_AGAIN,
            changed_again,
            unsaved_change=False,
        )
        self._report_waiting_changes(
            SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_NOT_SENT,
            failed,
        )

    def _report_waiting_changes(
        self,
        message: str,
        changes: tuple[WaitingSqlChange, ...],
        *,
        unsaved_change: bool = True,
    ) -> None:
        if not changes:
            return
        kinds = waiting_change_kinds(change.mutation_type for change in changes)
        self._event_bus.publish(
            AppEvents.STATUS_NOTICE,
            message=message.format(kinds=kinds),
            unsaved_change=unsaved_change,
        )

    def _expire_kept_writes(self, runtime: _DatabaseRuntime) -> bool:
        with runtime.lock:
            started = runtime.drop_started_at
            reload_failed = runtime.kept_for_reload
        if started is None or not self._kept_too_long(started):
            return False
        self._clear_kept_writes(runtime)
        self._dispatcher.dispatch(
            self._publish_kept_writes_expired, runtime.database_id
        )
        if runtime.mutation_requests.qsize():
            logger.info(
                "Queued SQL writes for %s waited longer than %.0f s and are not sent",
                runtime.database_id,
                KEPT_WRITES_MAX_SECONDS,
            )
        self._reject_pending_mutations(
            runtime,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_DATABASE_COULD_NOT_BE_RELOADED_WITHIN
            if reload_failed
            else SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CONNECTION_WAS_LOST_FOR_TOO_LONG,
            connection_lost=not reload_failed,
        )
        return True

    def _publish_kept_writes_expired(self, database_id: str) -> None:
        self._event_bus.publish(AppEvents.KEPT_WRITES_EXPIRED, database_id=database_id)

    def _settle_kept_writes(self, runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            started = runtime.drop_started_at
            resources = tuple(runtime.kept_resources)
            before = dict(runtime.tokens_before_drop)
        if started is None or self._expire_kept_writes(runtime):
            return
        server = dict(
            self._concurrency_tokens.read_server_tokens(runtime.database_id, resources)
        )
        own = self._record_recovered_saves(runtime)
        with runtime.lock:
            unconfirmed = set() if own is not None else set(runtime.recovered_items)
            lists = set(runtime.recovered_lists)
        own = own or {}
        changed = [
            resource
            for resource in resources
            if resource in before
            and server.get(resource)
            != own.get(resource.lease_identity, before[resource])
        ]
        with runtime.mutation_requests.mutex:
            queued = tuple(runtime.mutation_requests.queue)
        linked = {
            resource
            for request in queued
            for resource in _linked_annotations(request.typed_request)
        }
        _versions, deleted = self._concurrency_tokens.read_server_state(
            runtime.database_id, tuple(sorted(linked.intersection(changed)))
        )
        with runtime.lock:
            outdated = {
                resource: max(
                    (
                        request.sequence
                        for request in queued
                        if resource in _checked_resources(request.typed_request)
                        and runtime.kept_bases.get(request.operation_id, before).get(
                            resource
                        )
                        != server.get(resource)
                    ),
                    default=0,
                )
                for resource in resources
            }
        deletes_pages = any(_deletes_pages(item.typed_request) for item in queued)
        hidden = {
            resource
            for resource in resources
            if deletes_pages and outdated[resource] and resource.lease_identity in lists
        }
        changed_lists = self._lists_changed_since_the_drop(runtime, hidden)
        self._clear_kept_writes(runtime)
        with runtime.lock:
            runtime.deleted_items.update(item.lease_identity for item in deleted)
            for resource in hidden:
                if changed_lists is None:
                    behind = runtime.unconfirmed_lists
                elif resource in changed_lists:
                    behind = runtime.changed_lists
                else:
                    continue
                identity = resource.lease_identity
                behind[identity] = max(outdated[resource], behind.get(identity, 0))
            for resource in changed:
                identity = resource.lease_identity
                sequence = outdated[resource]
                runtime.stale_items[identity] = max(
                    sequence, runtime.stale_items.get(identity, 0)
                )
                if resource.lease_identity in unconfirmed:
                    runtime.unconfirmed_items.add(resource.lease_identity)
        self._renew_lost_lease_handles(runtime)

    def _lists_changed_since_the_drop(
        self, runtime: _DatabaseRuntime, lists: set[ResourceRef]
    ) -> set[ResourceRef] | None:
        with runtime.lock:
            position = runtime.feed_before_drop
        if not lists:
            return set()
        if position is None or not position.epoch:
            return None
        changed = set()
        read_through = position.version
        while True:
            try:
                polled = self._store.poll_changes(
                    runtime.database_id,
                    read_through,
                    self._polling_policy.maximum_batch_size,
                    position.session_id,
                )
            except ValueError as exc:
                logger.info(
                    "The SQL changes since the drop of %s could not be read (%s)",
                    runtime.database_id,
                    type(exc).__name__,
                )
                return None
            batch = polled.observed_batch
            if batch.feed_epoch != position.epoch or not (
                batch.minimum_valid_version <= read_through <= batch.high_water_version
            ):
                return None
            for change in polled.remote_batch.batch.changes:
                changed.update(
                    item
                    for item in lists
                    if item.resource_type == change.resource.resource_type
                    and change.resource.bid_uid in {None, item.bid_uid}
                )
            if batch.delivered_through_version >= batch.high_water_version:
                return changed
            if batch.delivered_through_version <= read_through:
                return None
            read_through = batch.delivered_through_version

    def _own_result_versions(
        self, database_id: str, operation_ids: set | frozenset
    ) -> dict | None:
        changes = []
        for operation_id in sorted(operation_ids):
            try:
                hydrated = self._store.hydrate_operation(database_id, operation_id)
            except ValueError:
                logger.warning(
                    SQL_COLLABORATION_COORDINATOR_LOG_THE_VERSIONS_SAVED_BY_SQL_OPERATION.format(
                        operation_id=operation_id
                    )
                )
                return None
            changes.extend(hydrated.batch.changes)
        return {
            change.resource.lease_identity: change.resulting_version
            for change in sorted(changes, key=lambda change: change.commit_version)
        }

    @staticmethod
    def _clear_kept_writes(runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            runtime.drop_started_at = None
            runtime.only_in_memory_told = False
            runtime.kept_for_reload = False
            runtime.tokens_before_drop.clear()
            runtime.kept_resources.clear()
            runtime.kept_bases.clear()
            runtime.recovered_items.clear()
            runtime.recovered_versions.clear()
            runtime.recovered_lists.clear()
            runtime.feed_before_drop = None

    def _renew_lost_lease_handles(self, runtime: _DatabaseRuntime) -> None:
        with runtime.mutation_requests.mutex:
            pending = runtime.mutation_requests.queue
            renewed = [
                replace(request, edit_lease_handle=None)
                if request.edit_lease_handle is not None
                and not self._lease_handle_is_live(request.edit_lease_handle)
                else request
                for request in pending
            ]
            pending.clear()
            pending.extend(renewed)

    def _lease_handle_is_live(self, handle: EditLeaseHandle) -> bool:
        draft = self._local_drafts.get(handle.draft_id)
        return draft is not None and draft.state == LocalDraftState.ACTIVE

    def _reject_pending_mutations(
        self,
        runtime: _DatabaseRuntime,
        message: str,
        *,
        connection_lost: bool = False,
    ) -> None:
        dispatch_failure: Exception | None = None
        while True:
            try:
                request = runtime.mutation_requests.get_nowait()
            except queue.Empty:
                break
            try:
                self._dispatch_mutation_result(
                    request.callback,
                    QueuedMutationResult(
                        database_id=request.database_id,
                        runtime_generation=request.runtime_generation,
                        operation_id=request.operation_id,
                        outcome_status=MutationOutcomeStatus.CANCELLED_BEFORE_START,
                        message=message,
                        connection_lost=connection_lost,
                    ),
                )
            except Exception as exc:
                if dispatch_failure is None:
                    dispatch_failure = exc
        if dispatch_failure is not None:
            raise dispatch_failure

    def _dispatch_mutation_result(
        self,
        callback: Callable[[QueuedMutationResult], None],
        result: QueuedMutationResult,
    ) -> None:
        self._note_unsaved_write(result)
        self._dispatcher.dispatch(self._complete_mutation_request, (callback, result))

    def _note_unsaved_write(self, result: QueuedMutationResult) -> None:
        if result.outcome_status == MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN:
            return
        pending = self._pending_mutations.get(result.operation_id)
        with self._unsaved_lock:
            kept = result.operation_id in self._kept_write_ids
            self._kept_write_ids.discard(result.operation_id)
            if (
                result.outcome_status in _UNSAVED_OUTCOMES
                and result.operation_id not in self._withdrawn_write_ids
                and pending is not None
                and pending.request.lifecycle_critical
            ):
                self._unsaved_writes.setdefault(result.database_id, {})[
                    result.operation_id
                ] = self._unsaved_write(result, pending, kept=kept)

    @staticmethod
    def _unsaved_write(
        result: QueuedMutationResult, pending: PendingMutation, *, kept: bool
    ) -> _UnsavedWrite:
        return _UnsavedWrite(
            result.message
            or SQL_COLLABORATION_COORDINATOR_MESSAGE_A_LIFECYCLE_CRITICAL_SQL_MUTATION_DID,
            _MUTATION_KINDS[pending.request.mutation_type],
            kept,
        )

    def _settle_unsaved_write(
        self, result: QueuedMutationResult, pending: PendingMutation | None
    ) -> None:
        with self._lock:
            draining = result.database_id in self._mutation_drain_callbacks
        unsaved = (
            result.outcome_status in _UNSAVED_OUTCOMES
            and pending is not None
            and pending.request.lifecycle_critical
        )
        with self._unsaved_lock:
            withdrawn = result.operation_id in self._withdrawn_write_ids
            self._withdrawn_write_ids.discard(result.operation_id)
            kept = result.operation_id in self._kept_write_ids
            if result.outcome_status != MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN:
                self._kept_write_ids.discard(result.operation_id)
            writes = self._unsaved_writes.setdefault(result.database_id, {})
            write = writes.get(result.operation_id)
            if write is None and unsaved and not withdrawn and (draining or kept):
                writes[result.operation_id] = self._unsaved_write(
                    result, pending, kept=kept
                )
            elif write is not None and (withdrawn or not (write.kept or draining)):
                del writes[result.operation_id]
            if not writes:
                del self._unsaved_writes[result.database_id]

    def _dispatch_pending_mutation_state(
        self,
        request: QueuedMutationRequest,
        state: PendingMutationState,
        message: str = "",
    ) -> None:
        self._dispatcher.dispatch(
            self._publish_pending_mutation_state,
            (request, state, message),
        )

    def _publish_pending_mutation_state(self, payload) -> None:
        request, state, message = payload
        pending_count = len(self._pending_mutations.for_database(request.database_id))
        self._event_bus.publish(
            AppEvents.COLLABORATION_MUTATION_STATE_CHANGED,
            database_id=request.database_id,
            operation_id=request.operation_id,
            mutation_type=request.mutation_type.value,
            state=state.value,
            message=message,
            pending_count=pending_count,
        )

    def _dispatch_local_mutation_result(
        self,
        callback: Callable[[QueuedMutationResult], None],
        result: QueuedMutationResult,
        hydrated,
        session_generation: int,
        navigation_owner,
    ) -> None:
        self._dispatcher.dispatch(
            self._apply_local_mutation_result,
            (callback, result, hydrated, session_generation, navigation_owner),
        )

    def _apply_local_mutation_result(self, payload) -> None:
        callback, result, hydrated, session_generation, navigation_owner = payload
        if not self._is_session_current(
            result.database_id,
            result.runtime_generation,
            session_generation,
        ):
            stale_result = QueuedMutationResult(
                database_id=result.database_id,
                runtime_generation=result.runtime_generation,
                operation_id=result.operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                message=SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_MUTATION_COMMITTED_AFTER_ITS,
                commit_attempted=True,
            )
            self._projection_failures[result.operation_id] = (
                _ProjectionFailure.of_batch(
                    "local completion after a new session",
                    hydrated,
                    cause=ProjectionFailureCause.SESSION_CHANGED,
                )
            )
            self._complete_mutation_request((callback, stale_result))
            return
        if not self._reconciliation.navigation_owner_is_current(
            result.database_id, navigation_owner
        ):
            self._projection_failures[result.operation_id] = (
                _ProjectionFailure.of_batch(
                    "local completion after navigation",
                    hydrated,
                    cause=ProjectionFailureCause.NAVIGATION_CHANGED,
                )
            )
            self._finish_local_mutation_result(callback, result, False)
            return
        pending = self._pending_mutations.get(result.operation_id)
        resource_uid_aliases_by_family: dict[str, tuple[str, ...]] = {}
        if (
            pending is not None
            and pending.request.mutation_type
            == CollaborationMutationType.TAKEOFF_PLACEMENT
        ):
            resource_uid_aliases_by_family["takeoffs"] = tuple(
                queued_takeoff_preview_uid(result.operation_id, index)
                for index in range(len(result.created_resource_ids))
            )
        barrier = RemoteProjectionBarrier(
            database_id=result.database_id,
            runtime_generation=result.runtime_generation,
            is_runtime_current=lambda database_id, runtime_generation: (
                self._is_session_current(
                    database_id,
                    runtime_generation,
                    session_generation,
                )
            ),
            on_complete=lambda applied: self._finish_local_mutation_result(
                callback,
                result,
                applied or not barrier.is_current(),
                _ProjectionFailure.of_batch(
                    "local completion",
                    hydrated,
                    cause=_ProjectionFailure.cause_of(barrier, None),
                ),
                request=pending.request if pending is not None else None,
            ),
            resource_uid_aliases_by_family=resource_uid_aliases_by_family,
        )
        try:
            attempt = self._reconciliation.apply(
                hydrated,
                projection_barrier=barrier,
                local_completion=True,
            )
        except Exception as exc:
            self._projection_failures[result.operation_id] = replace(
                _ProjectionFailure.of_batch(
                    "local completion",
                    hydrated,
                    exc,
                    cause=ProjectionFailureCause.PROJECTION_ERROR,
                ),
                import_path=(
                    _import_path_of(pending.request) if pending is not None else ""
                ),
            )
            attempt = ReconciliationResult(applied=False)
        if not attempt.applied:
            self._projection_failures.setdefault(
                result.operation_id,
                _ProjectionFailure.of_batch(
                    "local completion",
                    hydrated,
                    cause=_ProjectionFailure.cause_of(None, attempt),
                ),
            )
            barrier.fail()
        barrier.seal()

    def _finish_local_mutation_result(
        self,
        callback: Callable[[QueuedMutationResult], None],
        result: QueuedMutationResult,
        applied: bool,
        failure: _ProjectionFailure | None = None,
        *,
        request: QueuedMutationRequest | None = None,
    ) -> None:
        if (
            request is not None
            and self._pending_mutations.get(result.operation_id) is None
        ):
            callback = _callback_of_unlisted_import(request, callback)
        if applied:
            self._complete_mutation_request((callback, result))
            return
        if failure is not None:
            self._projection_failures.setdefault(result.operation_id, failure)
        failed_result = QueuedMutationResult(
            database_id=result.database_id,
            runtime_generation=result.runtime_generation,
            operation_id=result.operation_id,
            created_resource_ids=result.created_resource_ids,
            authoritative_result=result.authoritative_result,
            outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            message=SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_COMMITTED_BUT_PROJECTION_FAILED,
            commit_attempted=True,
        )
        self._complete_mutation_request((callback, failed_result))

    def _complete_mutation_request(self, payload) -> None:
        callback, result = payload
        runtime = self._runtime(result.database_id, result.runtime_generation)
        trusted = False
        if runtime is not None:
            with runtime.lock:
                trusted = (
                    not runtime.recovery_requested and not runtime.stop_event.is_set()
                )
        if result.outcome_status == MutationOutcomeStatus.COMMITTED and not trusted:
            result = QueuedMutationResult(
                database_id=result.database_id,
                runtime_generation=result.runtime_generation,
                operation_id=result.operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                message=SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_RUNTIME_CHANGED_BEFORE_THE,
                commit_attempted=True,
            )
        if result.operation_id in self._outlasted_a_close:
            result = replace(result, outlasted_a_close=not _needs_the_person(result))
            if result.outcome_status not in _INTERIM_OUTCOMES:
                self._outlasted_a_close.discard(result.operation_id)
        callback_failed = False
        callback_error: BaseException | None = None
        try:
            callback(result)
        except Exception as exc:
            callback_failed = True
            callback_error = exc
        pending = self._pending_mutations.get(result.operation_id)
        projection_failure = self._projection_failures.pop(result.operation_id, None)
        if callback_error is not None and not (
            pending is not None
            and result.outcome_status == MutationOutcomeStatus.COMMITTED
        ):
            _log_change_error(
                callback_error,
                _import_path_of(pending.request) if pending is not None else "",
                "SQL queued-mutation completion callback failed",
                level=logging.ERROR,
            )
        if pending is not None:
            if result.outcome_status == MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN:
                with self._lock:
                    self._uncertain_callbacks[result.operation_id] = (
                        pending.request,
                        callback,
                    )
                self._pending_mutations.transition(
                    result.operation_id,
                    PendingMutationState.UNCERTAIN,
                    message=(
                        result.message
                        or SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_S_COMMIT_STATUS_NOT_YET_KNOWN
                    ),
                )
                self._transition_operation_record(
                    pending.request,
                    PendingMutationState.UNCERTAIN,
                )
                state = PendingMutationState.UNCERTAIN
            elif (
                result.outcome_status
                == MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED
                or (
                    callback_failed
                    and result.outcome_status == MutationOutcomeStatus.COMMITTED
                )
            ):
                with self._lock:
                    self._uncertain_callbacks[result.operation_id] = (
                        pending.request,
                        callback,
                    )
                self._pending_mutations.transition(
                    result.operation_id,
                    PendingMutationState.RECOVERING,
                    message=(
                        SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_MUTATION_COMMITTED_BUT_PROJECTION_FAILED
                    ),
                )
                self._transition_operation_record(
                    pending.request,
                    PendingMutationState.RECOVERING,
                )
                state = PendingMutationState.RECOVERING
                if callback_failed and projection_failure is None:
                    projection_failure = _ProjectionFailure.of_request(
                        "completion callback", pending.request, callback_error
                    )
                self._request_committed_projection_recovery(
                    result.database_id,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_CHANGE_WAS_SAVED_BUT_COULD_NOT_BE_SHOWN,
                    (
                        projection_failure.for_request(pending.request)
                        if projection_failure is not None
                        else _ProjectionFailure.of_request(
                            "committed result", pending.request
                        )
                    ),
                )
                projection_failure = None
            else:
                self._finish_pending(result.operation_id)
                self._remove_record_of(pending.request)
                state = PendingMutationState.QUEUED
            self._publish_pending_mutation_state(
                (pending.request, state, result.message)
            )
        if projection_failure is not None:
            self._log_projection_failure(
                projection_failure,
                result.message,
                None,
                SQL_COLLABORATION_COORDINATOR_LOG_NO_RELOAD_WAS_STARTED,
            )
        if result.outlasted_a_close and pending is not None:
            self._report_failed_slow_save(result, pending.request)
        self._settle_unsaved_write(result, pending)
        self._complete_mutation_drain_if_ready(result.database_id)

        if result.rejection_reason == MutationRejectionReason.BID_LOCKED:
            self._event_bus.publish(
                AppEvents.BID_LOCKED_REJECTION,
                database_id=result.database_id,
                operation_id=result.operation_id,
            )
        if result.conflict is not None and trusted:
            own_resources = (
                _checked_resources(pending.request) if pending is not None else ()
            )
            if own_resources and (
                pending.request.compares_settings
                or _refuses_the_own_plan_items(result.conflict)
            ):
                own_resources = (*own_resources, result.conflict.resource)
            publish_synchronization_conflict(
                self._event_bus, result.conflict, own_resources
            )

    def _report_failed_slow_save(
        self, result: QueuedMutationResult, request: QueuedMutationRequest
    ) -> None:
        if result.outcome_status not in _UNSAVED_OUTCOMES:
            return
        logger.warning(
            "SQL mutation %s (%s) outlasted a close that was given up and was not "
            "saved: %s",
            result.operation_id,
            request.mutation_type.value,
            result.outcome_status.value,
        )
        self._event_bus.publish(AppEvents.SLOW_SAVE_FAILED, result=result)

    def _process_edit_requests(self, runtime: _DatabaseRuntime) -> None:
        while not runtime.stop_event.is_set():
            try:
                request, callback = runtime.edit_requests.get_nowait()
            except queue.Empty:
                return
            draft_id = request.draft_id
            shareable = self._identities_held_by_leases(
                runtime, request.resources, other_than_surface=request.owning_surface
            )
            with runtime.lock:
                session = runtime.session
                owned = {
                    resource.lease_identity
                    for resource in request.resources
                    if resource.lease_identity in runtime.owned_locks
                }
                borrowed = tuple(
                    runtime.owned_locks[identity]
                    for identity in sorted(owned & shareable)
                )
            already_owned = bool(owned - shareable)
            to_acquire = tuple(
                resource
                for resource in request.resources
                if resource.lease_identity not in owned
            )
            editable = self._capabilities.is_editable(request.database_id)
            if session is None or already_owned or not editable:
                self._log_lock_event(
                    "refused",
                    request.database_id,
                    request.resources,
                    session_id=session.session_id if session is not None else "",
                    surface=request.owning_surface,
                    reason=(
                        "open-in-this-session"
                        if already_owned
                        else ("no-session" if session is None else "not-editable")
                    ),
                )
                self._local_drafts.finish(draft_id)
                self._dispatch_lease_result(
                    callback,
                    EditLeaseResult(
                        False,
                        (
                            LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR
                            if already_owned
                            else (
                                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_COLLABORATION_SESSION_IS_NOT
                                if session is None
                                else SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR
                            )
                        ),
                    ),
                )
                continue
            acquired = []
            caught_up = True
            deleted: tuple[ResourceRef, ...] = ()
            try:
                self._concurrency_tokens.ensure_resources_loaded(
                    request.database_id,
                    request.resources + request.dependency_resources,
                )
                self._local_drafts.set_base_tokens(
                    draft_id,
                    self._concurrency_tokens.tokens_for_resources(
                        request.database_id, request.resources
                    ),
                )
                if to_acquire:
                    acquired.extend(
                        self._store.acquire_locks(
                            request.database_id,
                            session.session_id,
                            to_acquire,
                            request.operation_id,
                        )
                    )
                caught_up, deleted = self._catch_up_before_grant(runtime, request)
                if not deleted:
                    self._local_drafts.activate(
                        draft_id,
                        tuple(acquired) + borrowed,
                        runtime_generation=runtime.generation,
                    )
            except DatabaseCatalogError as exc:
                self._log_lock_event(
                    "refused",
                    request.database_id,
                    request.resources,
                    session_id=session.session_id,
                    surface=request.owning_surface,
                    reason=_lock_refusal_reason(exc),
                )
                self._deny_edit_request(
                    request,
                    draft_id,
                    callback,
                    session,
                    acquired,
                    _lock_refusal_text(exc),
                )
                if not self._is_plain_denial(exc):
                    raise
                continue
            except OSError as exc:
                self._log_lock_event(
                    "refused",
                    request.database_id,
                    request.resources,
                    session_id=session.session_id,
                    surface=request.owning_surface,
                    reason=_lock_refusal_reason(exc),
                )
                self._deny_edit_request(
                    request,
                    draft_id,
                    callback,
                    session,
                    acquired,
                    _os_error_message(exc),
                )
                raise
            except ValueError as exc:
                self._log_lock_event(
                    "refused",
                    request.database_id,
                    request.resources,
                    session_id=session.session_id,
                    surface=request.owning_surface,
                    reason=_lock_refusal_reason(exc),
                )
                self._deny_edit_request(
                    request,
                    draft_id,
                    callback,
                    session,
                    acquired,
                    _user_failure_text(exc),
                )
                continue
            if deleted:
                self._refuse_deleted_items(
                    request, callback, session, acquired, deleted
                )
                continue
            active_draft = self._local_drafts.get(draft_id)
            if active_draft is None:
                self._deny_edit_request(
                    request,
                    draft_id,
                    callback,
                    session,
                    acquired,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_LOCAL_EDIT_WAS_CANCELLED_BEFORE,
                )
                continue
            with runtime.lock:
                for lock in acquired:
                    runtime.owned_locks[lock.resource.lease_identity] = lock
                    runtime.placer_locks.pop(lock.resource.lease_identity, None)
                    self._sessions.register_lock(
                        request.database_id,
                        lock.resource,
                        lock.lock_token,
                        retained=True,
                    )
                runtime.edit_depth += 1
                runtime.mode = PresenceMode.EDITING
                runtime.draft_ids[
                    frozenset(resource.lease_identity for resource in request.resources)
                ] = draft_id
            handle = EditLeaseHandle(
                database_id=request.database_id,
                draft_id=draft_id,
                runtime_generation=runtime.generation,
                operation_id=request.operation_id,
                owning_surface=request.owning_surface,
                resources=request.resources,
                dependency_resources=request.dependency_resources,
                locks=tuple(acquired) + borrowed,
            )
            self._log_lock_event(
                "acquired",
                request.database_id,
                request.resources,
                session_id=session.session_id,
                surface=request.owning_surface,
            )
            self._dispatch_runtime_lease_result(
                runtime,
                draft_id,
                callback,
                EditLeaseResult(
                    True,
                    handle=handle,
                    values_may_be_stale=not caught_up,
                ),
            )

    def _refuse_deleted_items(
        self,
        request: EditLeaseRequest,
        callback: Callable[[EditLeaseResult], None],
        session: DatabaseSession,
        acquired: list[ResourceLock],
        deleted: tuple[ResourceRef, ...],
    ) -> None:
        self._log_lock_event(
            "refused",
            request.database_id,
            deleted,
            session_id=session.session_id,
            surface=request.owning_surface,
            reason="deleted",
        )
        self._deny_edit_request(
            request,
            request.draft_id,
            callback,
            session,
            acquired,
            SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER,
        )

    def _catch_up_before_grant(
        self, runtime: _DatabaseRuntime, request: EditLeaseRequest
    ) -> tuple[bool, tuple[ResourceRef, ...]]:
        database_id = request.database_id
        server, deleted = self._concurrency_tokens.read_server_state(
            database_id, request.resources
        )
        if deleted:
            return True, tuple(
                resource for resource in request.resources if resource in deleted
            )
        cached = dict(
            self._concurrency_tokens.tokens_for_resources(
                database_id, request.resources
            )
        )
        if all(cached.get(resource) == token for resource, token in server):
            return True, ()
        if not self._feed_caught_up(runtime, LEASE_CATCH_UP_SECONDS):
            logger.info(
                "SQL edit lock %s on %s granted with cached versions: the change "
                "feed had not caught up within %.1f s",
                request.operation_id,
                ", ".join(
                    f"{resource.resource_type}/{resource.resource_id}"
                    for resource, token in server
                    if cached.get(resource) != token
                ),
                LEASE_CATCH_UP_SECONDS,
            )
            return False, ()
        self._concurrency_tokens.adopt_server_tokens(database_id, server)

        self._local_drafts.set_base_tokens(
            request.draft_id,
            self._concurrency_tokens.tokens_for_resources(
                database_id, request.resources
            ),
        )
        return True, ()

    def _catch_up_after_stale_write(self, runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            requested = runtime.stale_write_catch_up
            runtime.stale_write_catch_up = False
            if not requested or runtime.session is None:
                return
            session_generation = runtime.session_generation
        if self._feed_caught_up(runtime, STALE_WRITE_CATCH_UP_SECONDS):
            return
        if runtime.stop_event.is_set():
            return
        logger.info(
            SQL_COLLABORATION_COORDINATOR_LOG_THE_CHANGE_FEED_DID_NOT_CATCH_UP,
            STALE_WRITE_CATCH_UP_SECONDS,
        )
        with runtime.lock:
            runtime.pending_delivery = True
        self._dispatcher.dispatch(
            self._on_session_reconciliation_required,
            (
                runtime.database_id,
                runtime.generation,
                session_generation,
                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CHANGES_FROM_ANOTHER_SESSION_DID_NOT,
            ),
        )

    def _feed_caught_up(self, runtime: _DatabaseRuntime, seconds: float) -> bool:

        deadline = self._clock() + seconds

        polled = False
        while True:
            with runtime.lock:
                pending = runtime.pending_delivery
                caught_up = (
                    runtime.acknowledged_version >= runtime.observed_high_water_version
                )
                recovering = runtime.recovery_requested
            if polled and not pending and caught_up:
                return True
            if recovering or self._clock() >= deadline:
                return False

            if pending or polled:
                if runtime.stop_event.wait(_CATCH_UP_STEP_SECONDS):
                    return False
                if pending:
                    continue
            self._poll(runtime)
            polled = True

    def _deny_edit_request(
        self,
        request: EditLeaseRequest,
        draft_id: str,
        callback: Callable[[EditLeaseResult], None],
        session: DatabaseSession,
        acquired: list[ResourceLock],
        message: str,
    ) -> None:
        cleanup_error: DatabaseCatalogError | OSError | ValueError | None = None
        for lock in acquired:
            try:
                self._store.release_lock(
                    request.database_id,
                    session.session_id,
                    lock.lock_token,
                )
            except (DatabaseCatalogError, OSError, ValueError) as exc:
                if cleanup_error is None:
                    cleanup_error = exc
                continue
        self._local_drafts.finish(draft_id)
        self._dispatch_lease_result(
            callback,
            EditLeaseResult(
                False,
                message,
            ),
        )
        if cleanup_error is not None:
            raise cleanup_error

    def _reject_pending_edits(self, runtime: _DatabaseRuntime, message: str) -> None:
        dispatch_failure: Exception | None = None
        while True:
            try:
                request, callback = runtime.edit_requests.get_nowait()
            except queue.Empty:
                break
            self._local_drafts.finish(request.draft_id)
            try:
                self._dispatch_lease_result(
                    callback,
                    EditLeaseResult(
                        False,
                        message,
                    ),
                )
            except Exception as exc:
                if dispatch_failure is None:
                    dispatch_failure = exc
        if dispatch_failure is not None:
            raise dispatch_failure

    def _process_release_requests(self, runtime: _DatabaseRuntime) -> None:
        while not runtime.stop_event.is_set():
            try:
                handle = runtime.release_requests.get_nowait()
            except queue.Empty:
                return
            draft = self._local_drafts.get(handle.draft_id)
            if (
                draft is None
                or draft.database_id != handle.database_id
                or draft.runtime_generation != handle.runtime_generation
                or draft.operation_id != handle.operation_id
                or draft.owning_surface != handle.owning_surface
                or draft.affected_resources != handle.resources
                or draft.dependency_resources != handle.dependency_resources
                or draft.leases != handle.locks
            ):
                self._log_lock_event(
                    "release-ignored",
                    handle.database_id,
                    handle.resources,
                    surface=handle.owning_surface,
                    reason="already-ended" if draft is None else "stale-handle",
                    level=logging.DEBUG,
                )
                continue
            with runtime.lock:
                if handle.runtime_generation != runtime.generation:
                    continue
                resource_key = frozenset(
                    resource.lease_identity for resource in handle.resources
                )
                active_draft_id = runtime.draft_ids.get(resource_key)
                owned_tokens = {
                    resource.lease_identity: runtime.owned_locks[
                        resource.lease_identity
                    ].lock_token
                    for resource in handle.resources
                    if resource.lease_identity in runtime.owned_locks
                }
                handle_tokens = {
                    lock.resource.lease_identity: lock.lock_token
                    for lock in handle.locks
                }
                if active_draft_id != handle.draft_id or owned_tokens != handle_tokens:
                    continue
                runtime.draft_ids.pop(resource_key)
                session = runtime.session
                still_held = frozenset().union(*runtime.draft_ids)
                released = tuple(
                    resource
                    for resource in handle.resources
                    if resource.lease_identity not in still_held
                )
                locks = tuple(
                    runtime.owned_locks.pop(resource.lease_identity)
                    for resource in released
                    if resource.lease_identity in runtime.owned_locks
                )
                for resource in released:
                    self._sessions.remove_lock(runtime.database_id, resource)
                runtime.edit_depth = max(0, runtime.edit_depth - 1)
                if runtime.edit_depth == 0:
                    runtime.mode = PresenceMode.VIEWING
            self._local_drafts.finish(handle.draft_id)
            self._log_lock_event(
                "released",
                runtime.database_id,
                handle.resources,
                session_id=session.session_id if session is not None else "",
                surface=handle.owning_surface,
            )
            if session is None:
                continue
            for lock in locks:
                self._store.release_lock(
                    runtime.database_id,
                    session.session_id,
                    lock.lock_token,
                )

    def _dispatch_lease_result(
        self,
        callback: Callable[[EditLeaseResult], None],
        result: EditLeaseResult,
    ) -> None:
        self._dispatcher.dispatch(self._complete_lease_request, (callback, result))

    def _dispatch_runtime_lease_result(
        self,
        runtime: _DatabaseRuntime,
        draft_id: str,
        callback: Callable[[EditLeaseResult], None],
        result: EditLeaseResult,
    ) -> None:
        self._dispatcher.dispatch(
            self._complete_runtime_lease_request,
            (
                runtime.database_id,
                runtime.generation,
                draft_id,
                callback,
                result,
            ),
        )

    @staticmethod
    def _complete_lease_request(payload) -> None:
        callback, result = payload
        try:
            callback(result)
        except Exception:
            logger.exception("SQL immediate edit-lease completion callback failed")

    def _complete_runtime_lease_request(self, payload) -> None:
        database_id, generation, draft_id, callback, result = payload
        runtime = self._runtime(database_id, generation)
        active = False
        if runtime is not None:
            with runtime.lock:
                active = (
                    not self._shutting_down and draft_id in runtime.draft_ids.values()
                )
        if result.granted and not active:
            result = EditLeaseResult(
                False,
                SQL_COLLABORATION_COORDINATOR_MESSAGE_COLLABORATION_STOPPED_BEFORE_THE_EDIT_LEASE,
            )
        try:
            callback(result)
        except Exception:
            logger.exception("SQL edit-lease completion callback failed")
            if result.handle is not None:
                self.end_edit_lease(result.handle)

    def _heartbeat(self, runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            session = runtime.session
            session_generation = runtime.session_generation
            acknowledged = runtime.acknowledged_version
            bid_uid = runtime.bid_uid
            page_uid = runtime.page_uid
            mode = runtime.mode
            owned_locks = tuple(runtime.owned_locks.values())
        if session is None:
            return
        updated = self._store.heartbeat(
            runtime.database_id,
            session.session_id,
            acknowledged,
            bid_uid,
            page_uid,
            mode,
        )
        with runtime.lock:
            runtime.session = updated
        renewed_locks = [
            self._store.renew_lock(
                runtime.database_id,
                updated.session_id,
                owned_lock.lock_token,
            )
            for owned_lock in owned_locks
        ]
        if renewed_locks:
            self._log_lock_event(
                "renewed",
                runtime.database_id,
                tuple(lock.resource for lock in renewed_locks),
                session_id=updated.session_id,
                level=logging.DEBUG,
            )
            with runtime.lock:
                for renewed in renewed_locks:
                    runtime.owned_locks[renewed.resource.lease_identity] = renewed
                    self._sessions.register_lock(
                        runtime.database_id,
                        renewed.resource,
                        renewed.lock_token,
                        retained=True,
                    )
        if bid_uid is not None:
            users = self._store.list_presence(
                runtime.database_id, bid_uid, updated.session_id
            )
            self._dispatcher.dispatch(
                self._publish_presence,
                (
                    runtime.database_id,
                    runtime.generation,
                    session_generation,
                    str(bid_uid),
                    users,
                ),
            )

    def _poll_locks(self, runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            session = runtime.session
            session_generation = runtime.session_generation
            bid_uid = runtime.bid_uid
        if session is None:
            return
        external_locks = self._store.list_locks(
            runtime.database_id,
            session.session_id,
            bid_uid,
        )
        self._dispatcher.dispatch(
            self._publish_capability_change,
            (
                runtime.database_id,
                runtime.generation,
                session_generation,
                frozenset(lock.resource for lock in external_locks),
                {
                    lock.resource: lock.holder
                    for lock in external_locks
                    if lock.holder is not None
                },
            ),
        )

    def _poll(self, runtime: _DatabaseRuntime) -> None:
        started = time.perf_counter()
        try:
            self._poll_once(runtime)
        finally:
            with runtime.lock:
                runtime.poll_count += 1
                runtime.poll_duration_seconds += time.perf_counter() - started

    def _poll_once(self, runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            if runtime.pending_delivery or runtime.session is None:
                return
            acknowledged = runtime.acknowledged_version
            session_id = runtime.session.session_id
            session_generation = runtime.session_generation
        navigation_owner = self._reconciliation.capture_navigation_owner(
            runtime.database_id
        )
        poll_result = self._store.poll_changes(
            runtime.database_id,
            acknowledged,
            self._polling_policy.maximum_batch_size,
            session_id,
        )
        batch = poll_result.observed_batch
        with runtime.lock:
            runtime.transaction_count += len(
                {change.transaction_id for change in batch.changes}
            )
            runtime.change_row_count += len(batch.changes)
        with runtime.lock:
            runtime.observed_high_water_version = batch.high_water_version
            previous_epoch = runtime.feed_epoch
            if not previous_epoch:
                runtime.feed_epoch = batch.feed_epoch
        if previous_epoch and previous_epoch != batch.feed_epoch:
            with runtime.lock:
                runtime.pending_delivery = True
            self._dispatcher.dispatch(
                self._on_session_reconciliation_required,
                (
                    runtime.database_id,
                    runtime.generation,
                    session_generation,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_CHANGE_FEED_WAS_RESET,
                ),
            )
            return
        if (
            acknowledged < batch.minimum_valid_version
            or acknowledged > batch.high_water_version
        ):
            with runtime.lock:
                runtime.pending_delivery = True
                runtime.retention_gap_count += 1
            self._dispatcher.dispatch(
                self._on_session_reconciliation_required,
                (
                    runtime.database_id,
                    runtime.generation,
                    session_generation,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_CHANGE_TRACKING_CHECKPOINT_IS,
                ),
            )
            return
        if not batch.changes and batch.delivered_through_version == acknowledged:
            return
        self._mark_items_changed_remotely(runtime, poll_result.remote_batch.batch)
        with runtime.lock:
            runtime.pending_delivery = True
        self._dispatcher.dispatch(
            self._on_remote_batch,
            (
                runtime.database_id,
                runtime.generation,
                session_generation,
                poll_result.remote_batch,
                navigation_owner,
            ),
        )

    def _next_poll_interval(self, runtime: _DatabaseRuntime) -> float:
        with runtime.lock:
            if runtime.edit_depth:
                base = self._polling_policy.active_edit_seconds
            elif runtime.bid_uid is not None:
                base = self._polling_policy.selected_database_seconds
            else:
                base = self._polling_policy.inactive_database_seconds
        jitter = base * self._polling_policy.jitter_ratio
        return max(0.05, base + _POLL_JITTER.uniform(-jitter, jitter))

    def _journaled_operations(self, runtime: _DatabaseRuntime) -> tuple:
        try:
            return tuple(
                record
                for record in self._operation_journal.list_all()
                if record.database_id == runtime.database_id
            )
        except ValueError as exc:
            kept_as = self._operation_journal.keep_unreadable_file_aside()
            logger.warning(
                SQL_COLLABORATION_COORDINATOR_LOG_THE_PENDING_SQL_OPERATIONS_FILE_WAS_KEPT_ASIDE.format(
                    error_type=type(exc).__name__, file_name=kept_as or "-"
                )
            )
        with self._lock:
            in_memory = tuple(
                request
                for request, _callback in self._uncertain_callbacks.values()
                if request.database_id == runtime.database_id
            )
        with runtime.lock:
            runtime.quarantine_notice = True
        return in_memory

    def _recover_journaled_operations(self, runtime: _DatabaseRuntime) -> None:
        records = self._journaled_operations(runtime)
        with runtime.mutation_requests.mutex:
            kept = {request.operation_id for request in runtime.mutation_requests.queue}
        for record in records:
            if record.operation_id in kept:
                continue
            try:
                durable = self._store.query_operation(
                    runtime.database_id,
                    record.operation_id,
                )
            except DatabaseCatalogError as exc:
                runtime.marker_lookup_blocked = not (
                    exc.retryable
                    or exc.session_expired
                    or exc.credential_required
                    or exc.read_only_required
                )
                raise
            if not durable.found:
                with self._lock:
                    callback_entry = self._uncertain_callbacks.get(record.operation_id)
                if callback_entry is None:
                    self._drop_unclaimed_operation(
                        record.operation_id, record.mutation_type
                    )
                else:
                    request, _callback = callback_entry
                    self._dispatch_recovered_mutation_result(
                        request,
                        QueuedMutationResult(
                            database_id=record.database_id,
                            runtime_generation=runtime.generation,
                            operation_id=record.operation_id,
                            outcome_status=(MutationOutcomeStatus.FAILED_BEFORE_COMMIT),
                            message=(
                                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_OPERATION_DID_NOT_COMMIT
                            ),
                            connection_lost=True,
                        ),
                        runtime.session_generation,
                    )
                continue
            if (
                durable.mutation_type != record.mutation_type.value
                or durable.request_hash != record.request_hash
            ):
                raise _OwnFailure(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_DURABLE_SQL_OPERATION_DOES_NOT,
                    read_only_required=True,
                )
            with self._lock:
                callback_entry = self._uncertain_callbacks.get(record.operation_id)
            with runtime.lock:
                runtime.recovered_operation_ids.add(record.operation_id)
                runtime.recovered_operation_results[record.operation_id] = durable
                if callback_entry is not None:
                    runtime.recovered_items.update(
                        (resource.lease_identity, record.operation_id)
                        for resource in callback_entry[0].resources
                    )
                    runtime.recovered_lists.update(
                        resource.lease_identity
                        for resource in callback_entry[0].resources
                        if appends_to_collection(
                            callback_entry[0].mutation_type, resource
                        )
                    )

            self._withdraw_unsaved_write(runtime.database_id, record.operation_id)
        self._record_saves_without_an_answer(runtime)
        with runtime.lock:
            has_recovered_items = bool(runtime.recovered_items)
        if has_recovered_items:
            self._record_recovered_saves(runtime)

    def _record_saves_without_an_answer(self, runtime: _DatabaseRuntime) -> None:
        with self._lock:
            unanswered = set(self._uncertain_callbacks)
        with runtime.lock:
            unanswered &= runtime.recovered_operation_ids
        for operation_id in unanswered:
            checked = self._concurrency_tokens.unanswered_checks(
                runtime.database_id, operation_id
            )
            saved = self._own_result_versions(runtime.database_id, {operation_id})
            self._record_own_save(runtime.database_id, checked, saved or {})

    def _record_recovered_saves(self, runtime: _DatabaseRuntime) -> dict | None:
        with runtime.lock:
            before = {
                resource: runtime.tokens_before_drop[resource]
                for resource in runtime.kept_resources
                if resource in runtime.tokens_before_drop
            }
            recovered = dict(runtime.recovered_items)
        operations = frozenset(
            recovered[resource.lease_identity]
            for resource in before
            if resource.lease_identity in recovered
        )
        if operations not in runtime.recovered_versions:
            runtime.recovered_versions[operations] = self._own_result_versions(
                runtime.database_id, operations
            )
        own = runtime.recovered_versions[operations]
        self._record_own_save(
            runtime.database_id,
            tuple(ExpectedResourceVersion(*item) for item in before.items()),
            own or {},
        )
        if self._waiting_changes is not None:
            self._waiting_changes.follow_own_saves(
                runtime.database_id, self._concurrency_tokens.after_own_saves
            )
        return own

    def _withdraw_unsaved_write(self, database_id: str, operation_id: str) -> None:
        with self._unsaved_lock:
            writes = self._unsaved_writes.get(database_id, {})
            writes.pop(operation_id, None)
            if not writes:
                self._unsaved_writes.pop(database_id, None)

    def _reconnect_delay(self, attempt: int) -> float:
        base = self._polling_policy.reconnect_backoff_seconds[attempt]
        jitter = base * self._polling_policy.jitter_ratio
        return max(0.05, base + _POLL_JITTER.uniform(-jitter, jitter))

    def _on_session_started(self, payload) -> None:
        try:
            self._project_session_start(payload)
        finally:
            self._complete_mutation_drain_if_ready(payload[0])

    def _project_session_start(self, payload) -> None:
        database_id, generation, session_generation, hydrated, navigation_owner = (
            payload
        )
        runtime = self._session_runtime(database_id, generation, session_generation)
        if runtime is None:
            return
        if not self._reconciliation.navigation_owner_is_current(
            database_id, navigation_owner
        ):
            self._on_session_reconciliation_required(
                (
                    database_id,
                    generation,
                    session_generation,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_NAVIGATION_REPLACED_THE_BID_WHILE_HYDRATION,
                ),
                navigation_replaced=True,
            )
            runtime.ready_event.set()
            return
        errors: list = []
        attempt = self._apply_reconciliation(hydrated, errors=errors)
        if not attempt.applied:
            self._on_reconciliation_required(
                (
                    database_id,
                    generation,
                    (
                        SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_SESSION_START_RECONCILIATION_PAYLOAD
                        if attempt.failure_kind
                        == ReconciliationFailureKind.MALFORMED_PAYLOAD
                        else SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_DATABASE_COULD_NOT_BE
                    ),
                ),
                failure=_ProjectionFailure.of_batch(
                    "session start",
                    hydrated,
                    errors[0] if errors else None,
                    cause=_ProjectionFailure.cause_of(None, attempt, errors),
                ),
            )
            runtime.ready_event.set()
            return
        self._keep_versions_of_the_damaged_bid(runtime)
        with runtime.lock:
            runtime.versions_on_screen = {}
            recovered_operation_ids = tuple(runtime.recovered_operation_ids)
            recovered_results = dict(runtime.recovered_operation_results)
            runtime.recovered_operation_ids.clear()
            runtime.recovered_operation_results.clear()
        for operation_id in recovered_operation_ids:
            with self._lock:
                callback_entry = self._uncertain_callbacks.get(operation_id)
            if callback_entry is None:
                self._drop_unclaimed_operation(
                    operation_id, recovered_results[operation_id].mutation_type
                )
                continue
            request, _callback = callback_entry
            recovered_result = self._recovered_authoritative_result(
                request,
                recovered_results[operation_id],
            )
            if recovered_result is None:
                self._quarantine_recovered_operation(
                    runtime, request, session_generation
                )
                continue
            self._pending_mutations.transition(
                operation_id,
                PendingMutationState.PROJECTING,
            )
            self._transition_operation_record(
                request,
                PendingMutationState.PROJECTING,
            )
            self._dispatch_pending_mutation_state(
                request,
                PendingMutationState.PROJECTING,
            )
            self._dispatch_recovered_mutation_result(
                request,
                QueuedMutationResult(
                    database_id=database_id,
                    runtime_generation=generation,
                    operation_id=operation_id,
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                    created_resource_ids=recovered_result.created_resource_ids,
                    authoritative_result=recovered_result,
                    commit_attempted=True,
                ),
                session_generation,
            )
        with runtime.lock:
            runtime.healthy = False
            recovery_requested = runtime.recovery_requested
            quarantine_notice = runtime.quarantine_notice
            runtime.quarantine_notice = False
        if not recovery_requested:
            self._set_state(
                database_id,
                SynchronizationState.CATCHING_UP,
                (
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_SAVED_CHANGE_COULD_NOT_BE_CONFIRMED
                    if quarantine_notice
                    else ""
                ),
            )
        runtime.ready_event.set()

    def _quarantine_recovered_operation(
        self,
        runtime: _DatabaseRuntime,
        request: QueuedMutationRequest,
        session_generation: int,
    ) -> None:
        operation_id = request.operation_id
        logger.warning(
            SQL_COLLABORATION_COORDINATOR_LOG_SQL_OPERATION_WAS_QUARANTINED.format(
                operation_id=operation_id,
                kind=request.mutation_type.value,
            )
        )
        self._finish_pending(operation_id)
        self._remove_record_of(request)
        with runtime.lock:
            runtime.quarantine_notice = True
        self._dispatch_recovered_mutation_result(
            request,
            QueuedMutationResult(
                database_id=runtime.database_id,
                runtime_generation=runtime.generation,
                operation_id=operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED,
                authoritative_result=AuthoritativeMutationResult(),
                message=(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_A_SAVED_CHANGE_COULD_NOT_BE_CONFIRMED
                ),
                commit_attempted=True,
            ),
            session_generation,
        )

    def _dispatch_recovered_mutation_result(
        self,
        request: QueuedMutationRequest,
        result: QueuedMutationResult,
        session_generation: int,
    ) -> None:
        self._dispatcher.dispatch(
            self._complete_recovered_mutation_request,
            (request, result, session_generation),
        )

    def _complete_recovered_mutation_request(self, payload) -> None:
        request, result, session_generation = payload
        if not self._is_session_current(
            result.database_id,
            result.runtime_generation,
            session_generation,
        ):
            return
        with self._lock:
            callback_entry = self._uncertain_callbacks.get(result.operation_id)
            if callback_entry is None or callback_entry[0] != request:
                return
            _stored_request, callback = self._uncertain_callbacks.pop(
                result.operation_id
            )
        self._concurrency_tokens.forget_unanswered_checks(
            result.database_id, result.operation_id
        )
        if self._pending_mutations.get(result.operation_id) is None:
            callback = _callback_of_unlisted_import(request, callback)
        self._complete_mutation_request((callback, result))

    @staticmethod
    def _recovered_authoritative_result(
        request: QueuedMutationRequest,
        result: DurableOperationResult,
    ) -> AuthoritativeMutationResult | None:
        value = _recovered_payload_value(result)
        if value is _NO_RECOVERED_VALUE:
            return None
        created_uid_maps: list = []
        affected_condition_uids = ()
        affected_page_uids = ()
        percents_left_out = 0
        notes_left_out = 0
        annotation_layers = ()
        if isinstance(value, dict) and "copied_bid_uids" in value:
            notes_left_out = value.get("notes_left_out")
            value = value["copied_bid_uids"]
            if not isinstance(notes_left_out, int):
                return None
        deletes = request.mutation_type == CollaborationMutationType.PLAN_ITEMS_DELETE
        removed_rows = _recovered_removed_rows(value) if deletes else None
        if deletes:
            if removed_rows is None:
                return None
            created_resource_ids = ()
        elif isinstance(value, list):
            created_resource_ids = _recovered_created_identities(value)
            if created_resource_ids is None:
                return None
        elif isinstance(value, dict):
            recovered_maps = _recovered_created_uid_maps(request, value)
            percents_left_out = value.get("percents_left_out", 0)
            annotation_layers = _recovered_annotation_layers(value)
            if (
                recovered_maps is None
                or annotation_layers is None
                or not isinstance(percents_left_out, int)
            ):
                return None
            (
                created_resource_ids,
                created_uid_maps,
                affected_condition_uids,
                affected_page_uids,
            ) = recovered_maps
        elif value is True and request.mutation_type in _NON_CREATING_MUTATION_TYPES:
            created_resource_ids = ()
        else:
            return None
        affected_families = tuple(
            dict.fromkeys(
                resource_definition(resource.resource_type).family.value
                for resource in request.resources
            )
        )
        if request.mutation_type == CollaborationMutationType.PROJECT_IMPORT:
            affected_families = (
                "hierarchy",
                "conditions",
                "areas",
                "pages",
                "layers",
                "takeoffs",
                "annotations",
                "cover_sheet",
                "master_data",
            )
        return AuthoritativeMutationResult(
            created_resource_ids=created_resource_ids,
            created_uid_maps=tuple(created_uid_maps),
            updated_resources=request.resources if value is True else (),
            deleted_resources=request.resources if deletes else (),
            removed_takeoff_rows=removed_rows,
            percents_left_out=percents_left_out,
            replaced_annotation_layers=annotation_layers,
            notes_left_out=notes_left_out,
            affected_page_uids=(
                affected_page_uids or ((request.page_uid,) if request.page_uid else ())
            ),
            affected_condition_uids=affected_condition_uids,
            affected_families=affected_families,
        )

    def _keep_versions_of_the_damaged_bid(self, runtime: _DatabaseRuntime) -> None:
        damaged = self._reconciliation.damaged_bid(runtime.database_id)
        if damaged is None:
            return
        with runtime.lock:
            on_screen = tuple(
                ExpectedResourceVersion(resource, version)
                for resource, version in runtime.versions_on_screen.items()
                if resource.bid_uid == damaged.bid_uid
            )
        self._concurrency_tokens.adopt_server_tokens(
            runtime.database_id,
            tuple(
                (item.resource, item.expected)
                for item in self._concurrency_tokens.after_own_saves(
                    runtime.database_id, on_screen
                )
            ),
        )

    def _on_connection_restored(self, payload) -> None:
        database_id, generation, session_generation = payload
        runtime = self._session_runtime(database_id, generation, session_generation)
        if runtime is None:
            return
        self._set_state(
            database_id,
            SynchronizationState.HEALTHY,
            self._bid_damage_message(database_id),
        )
        with runtime.lock:
            runtime.shown_session_generation = session_generation
        runtime.command_event.set()

    def _on_remote_batch(self, payload) -> None:
        database_id, generation, session_generation, hydrated, navigation_owner = (
            payload
        )
        runtime = self._session_runtime(database_id, generation, session_generation)
        if runtime is None:
            return
        if not self._reconciliation.navigation_owner_is_current(
            database_id, navigation_owner
        ):
            self._on_session_reconciliation_required(
                (
                    database_id,
                    generation,
                    session_generation,
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_NAVIGATION_REPLACED_THE_BID_WHILE_SNAPSHOT,
                ),
                navigation_replaced=True,
            )
            return
        started = time.perf_counter()
        self._mark_items_changed_remotely(runtime, hydrated.batch)
        barrier = RemoteProjectionBarrier(
            database_id=database_id,
            runtime_generation=generation,
            is_runtime_current=lambda current_database_id, runtime_generation: (
                self._is_session_current(
                    current_database_id,
                    runtime_generation,
                    session_generation,
                )
            ),
            on_complete=lambda projection_success: self._finish_remote_batch(
                database_id,
                generation,
                session_generation,
                hydrated.batch.delivered_through_version,
                started,
                attempt.failure_kind,
                projection_success,
                _ProjectionFailure.of_batch(
                    "remote batch",
                    hydrated,
                    errors[0] if errors else None,
                    cause=_ProjectionFailure.cause_of(barrier, attempt, errors),
                ),
            ),
        )
        errors: list = []
        attempt = self._apply_reconciliation(
            hydrated, projection_barrier=barrier, errors=errors
        )
        if not attempt.applied:
            barrier.fail()
        barrier.seal()

    def is_runtime_current(self, database_id: str, generation: int) -> bool:
        return self._runtime(database_id, generation) is not None

    def _finish_remote_batch(
        self,
        database_id: str,
        generation: int,
        session_generation: int,
        delivered_through_version: int,
        started: float,
        failure_kind: ReconciliationFailureKind | None,
        applied: bool,
        failure: _ProjectionFailure | None = None,
    ) -> None:
        runtime = self._session_runtime(database_id, generation, session_generation)
        if runtime is None:
            return
        elapsed = time.perf_counter() - started
        with runtime.lock:
            runtime.reconciliation_count += 1
            runtime.reconciliation_duration_seconds += elapsed
            conflicted = (
                self._capabilities.collaboration_status(database_id).state
                == SynchronizationState.CONFLICTED
            )
            trusted = applied and not conflicted and not runtime.recovery_requested
            if trusted:
                runtime.acknowledged_version = delivered_through_version
            runtime.pending_delivery = not trusted
            runtime.healthy = (
                trusted
                and runtime.acknowledged_version >= runtime.observed_high_water_version
            )
            resume_worker = trusted and (
                not runtime.healthy
                or not runtime.mutation_requests.empty()
                or runtime.restored_session_generation != runtime.session_generation
            )
        if resume_worker:
            runtime.command_event.set()
        if trusted:
            self._show_bid_damage(database_id)
        if conflicted:
            return
        if not applied:
            self._on_reconciliation_required(
                (
                    database_id,
                    generation,
                    (
                        SQL_COLLABORATION_COORDINATOR_MESSAGE_A_MALFORMED_SQL_RECONCILIATION_PAYLOAD_REQUIRES
                        if failure_kind == ReconciliationFailureKind.MALFORMED_PAYLOAD
                        else SQL_COLLABORATION_COORDINATOR_MESSAGE_A_REMOTE_SQL_CATCH_UP_CHANGE
                    ),
                ),
                failure=failure,
            )

    def _apply_reconciliation(
        self,
        hydrated,
        projection_barrier: RemoteProjectionBarrier | None = None,
        errors: list | None = None,
    ) -> ReconciliationResult:
        try:
            return self._reconciliation.apply(hydrated, projection_barrier)
        except Exception as exc:
            if errors is None:
                logger.exception("SQL main-thread reconciliation failed")
            else:
                errors.append(exc)
            return ReconciliationResult(applied=False)

    def _request_committed_projection_recovery(
        self,
        database_id: str,
        reason: str,
        failure: _ProjectionFailure | None = None,
    ) -> None:
        runtime = self._runtime(database_id)
        if runtime is None:
            self._log_projection_failure(
                failure,
                reason,
                None,
                SQL_COLLABORATION_COORDINATOR_LOG_A_RELOAD_IS_ALREADY_PENDING,
            )
            self._event_bus.publish(
                AppEvents.FULL_RECONCILIATION_REQUIRED,
                database_id=database_id,
                reason=reason,
            )
            return
        with runtime.lock:
            runtime.recovery_keeps_queue = True
        self._on_reconciliation_required(
            (database_id, runtime.generation, reason), failure=failure
        )

    def _on_reconciliation_required(
        self, payload, failure: _ProjectionFailure | None = None
    ) -> None:
        database_id, generation, reason = payload
        runtime = self._runtime(database_id, generation)
        if runtime is None:
            return
        retry_delay: float | None = None
        signature = (
            failure or _ProjectionFailure(source="recovery request")
        ).signature(reason)
        with runtime.lock:
            already_requested = runtime.recovery_requested
            local_revision = runtime.acknowledged_version
            automatic = not already_requested and not runtime.recovery_attempted
            duplicate = already_requested and signature in runtime.logged_failures
            if not already_requested:
                runtime.logged_failures.clear()
            runtime.logged_failures.add(signature)
            if not already_requested:
                runtime.healthy = False
                runtime.pending_delivery = True
                runtime.recovery_requested = True
                runtime.recovery_ready = False
                if (
                    not automatic
                    and runtime.recovery_retry_count
                    < CONTROLLED_RECOVERY_AUTOMATIC_RETRIES
                ):
                    retry_delay = self._reconnect_delay(
                        min(
                            runtime.recovery_retry_count,
                            len(self._polling_policy.reconnect_backoff_seconds) - 1,
                        )
                    )
                    runtime.recovery_retry_count += 1
                    runtime.recovery_retry_at = self._clock() + retry_delay
                retry_number = runtime.recovery_retry_count
                runtime.command_event.set()
        if already_requested:
            recovery = SQL_COLLABORATION_COORDINATOR_LOG_A_RELOAD_IS_ALREADY_PENDING
        elif automatic:
            recovery = SQL_COLLABORATION_COORDINATOR_LOG_AN_AUTOMATIC_RELOAD_WAS_STARTED
        elif retry_delay is not None:
            recovery = (
                SQL_COLLABORATION_COORDINATOR_LOG_AUTOMATIC_RELOAD_STARTS_IN.format(
                    attempt=retry_number,
                    attempts=CONTROLLED_RECOVERY_AUTOMATIC_RETRIES,
                    delay=retry_delay,
                )
            )
        else:
            recovery = SQL_COLLABORATION_COORDINATOR_LOG_NO_AUTOMATIC_RELOAD_IS_LEFT
        if not duplicate:
            self._log_projection_failure(failure, reason, local_revision, recovery)
        if already_requested:
            return
        if automatic:
            self._set_state(
                database_id,
                SynchronizationState.RECONCILIATION_REQUIRED,
                reason,
            )
        elif retry_delay is not None:
            self._set_state(
                database_id,
                SynchronizationState.CONNECTING,
                SQL_COLLABORATION_COORDINATOR_MESSAGE_LATEST_CHANGES_NOT_SHOWN_RELOADING_THEM,
            )
        else:
            self._set_state(
                database_id,
                SynchronizationState.RECONCILIATION_REQUIRED,
                SQL_COLLABORATION_COORDINATOR_MESSAGE_RELOAD_THE_DATABASE_TO_SHOW,
            )
        self._event_bus.publish(
            AppEvents.FULL_RECONCILIATION_REQUIRED,
            database_id=database_id,
            reason=reason,
        )

    @staticmethod
    def _log_projection_failure(
        failure: _ProjectionFailure | None,
        reason: str,
        local_revision: int | None,
        recovery: str,
    ) -> None:
        failure = failure or _ProjectionFailure(source="recovery request")
        if failure.import_path and failure.error is not None:
            _log_failed_import(failure.import_path, type(failure.error).__name__)
        logger.warning(
            SQL_COLLABORATION_COORDINATOR_LOG_SQL_CHANGES_COULD_NOT_BE_SHOWN.format(
                source=failure.source,
                entity_types=", ".join(failure.entity_types) or "-",
                operations=", ".join(failure.operations) or "-",
                revision="-" if failure.revision is None else failure.revision,
                local_revision="-" if local_revision is None else local_revision,
                operation=(
                    f"{failure.operation_id} ({failure.operation_kind})"
                    if failure.operation_id
                    else "-"
                ),
                cause=failure.cause or "-",
                recovery=recovery,
                reason=reason,
            ),
            exc_info=None if failure.import_path else failure.error,
        )

    def _dispatch_due_recovery_retry(self, runtime: _DatabaseRuntime) -> None:
        with runtime.lock:
            due = (
                runtime.recovery_retry_at is not None
                and self._clock() >= runtime.recovery_retry_at
            )
            if due:
                runtime.recovery_retry_at = None
        if due:
            self._dispatcher.dispatch(
                self._retry_controlled_recovery,
                (runtime.database_id, runtime.generation),
            )

    def _retry_controlled_recovery(self, payload) -> None:
        database_id, generation = payload
        runtime = self._runtime(database_id, generation)
        if runtime is None:
            return
        with runtime.lock:
            if not runtime.recovery_requested or runtime.recovery_ready:
                return
            runtime.recovery_attempted = False
        self._event_bus.publish(
            AppEvents.FULL_RECONCILIATION_REQUIRED,
            database_id=database_id,
            reason=SQL_COLLABORATION_COORDINATOR_MESSAGE_LATEST_CHANGES_NOT_SHOWN_RELOADING_THEM,
        )
        self.resume_controlled_recovery(database_id)

    def _on_session_reconciliation_required(
        self, payload, *, navigation_replaced: bool = False
    ) -> None:
        database_id, generation, session_generation, reason = payload
        runtime = self._session_runtime(database_id, generation, session_generation)
        if runtime is None:
            return
        if navigation_replaced:
            with runtime.lock:
                if not runtime.recovery_requested:
                    runtime.recovery_attempted = False
        self._on_reconciliation_required((database_id, generation, reason))

    def _handle_worker_failure(
        self,
        runtime: _DatabaseRuntime,
        message: str,
        state: SynchronizationState = SynchronizationState.DISCONNECTED,
        *,
        keep_queued: bool = False,
        reason_not_sent: str = "",
    ) -> None:
        with runtime.lock:
            runtime.kept_for_reload = False
        self._reset_session(
            runtime,
            keep_queued=keep_queued,
            reason_not_sent=reason_not_sent or message,
        )
        with runtime.lock:
            session_generation = runtime.session_generation
        runtime.ready_event.clear()
        self._dispatcher.dispatch(
            self._on_disconnected,
            (
                runtime.database_id,
                runtime.generation,
                session_generation,
                state,
                message,
            ),
        )

    def _reset_session(
        self,
        runtime: _DatabaseRuntime,
        *,
        close_reason: str = "trust-lost",
        keep_queued: bool = False,
        reason_not_sent: str = "",
    ) -> None:
        with runtime.lock:
            if runtime.session is not None:
                runtime.session_generation += 1
        try:
            if keep_queued:
                self._keep_queued_writes(runtime)
            else:
                self._reject_pending_mutations(
                    runtime, reason_not_sent or self._reason_not_sent(runtime)
                )

        except Exception:
            runtime.cleanup_errors.append(
                SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_REJECT_QUEUED_MUTATIONS
            )
        try:
            self._reject_pending_edits(
                runtime,
                SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_EDIT_LOCK_COULD_NOT_BE_OBTAINED,
            )
        except Exception:
            runtime.cleanup_errors.append(
                SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_REJECT_PENDING_EDITS
            )
        session, locks = self._clear_runtime_edits(runtime, close_reason)
        if session is not None:
            lock_release_failed = False
            for lock in locks:
                try:
                    self._store.release_lock(
                        runtime.database_id,
                        session.session_id,
                        lock.lock_token,
                    )
                except (DatabaseCatalogError, OSError, ValueError) as exc:
                    logger.warning(
                        "SQL edit lock %s of session %s could not be released: %s",
                        lock.lock_token,
                        session.session_id,
                        _cleanup_error_text(exc),
                    )
                    lock_release_failed = True
                    continue
            self._sessions.remove(runtime.database_id, session.session_id)
            try:
                self._store.close_session(
                    runtime.database_id,
                    session.session_id,
                    close_reason,
                )
            except (DatabaseCatalogError, OSError, ValueError) as exc:
                logger.warning(
                    "SQL collaboration session %s could not be closed (%s): %s",
                    session.session_id,
                    close_reason,
                    _cleanup_error_text(exc),
                )
                if lock_release_failed:
                    runtime.cleanup_errors.append(
                        SQL_COLLABORATION_COORDINATOR_MESSAGE_A_SQL_COLLABORATION_EDIT_LOCK_COULD
                    )
                runtime.cleanup_errors.append(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_SQL_COLLABORATION_SESSION_COULD_NOT
                )
        runtime.ready_event.clear()

    def _clear_runtime_edits(
        self, runtime: _DatabaseRuntime, reason: str
    ) -> tuple[DatabaseSession | None, tuple[ResourceLock, ...]]:
        with runtime.lock:
            session = runtime.session
            locks = tuple(runtime.owned_locks.values())
            resources = tuple(lock.resource for lock in locks)
            draft_ids = tuple(runtime.draft_ids.values())
            losses = tuple(
                EditLeaseLoss(
                    database_id=runtime.database_id,
                    draft_id=draft.draft_id,
                    runtime_generation=runtime.generation,
                    operation_id=draft.operation_id,
                    owning_surface=draft.owning_surface,
                    resources=draft.affected_resources,
                    reason=reason,
                )
                for draft_id in draft_ids
                if (draft := self._local_drafts.get(draft_id)) is not None
            )
            runtime.session = None
            runtime.owned_locks.clear()
            runtime.placer_locks.clear()
            runtime.draft_ids.clear()
            runtime.edit_depth = 0
            runtime.mode = PresenceMode.VIEWING
            runtime.healthy = False
        for draft_id in draft_ids:
            self._local_drafts.finish(draft_id)
        for loss in losses:
            self._log_lock_event(
                "lost",
                runtime.database_id,
                loss.resources,
                session_id=session.session_id if session is not None else "",
                surface=loss.owning_surface,
                reason=reason,
            )
        if losses:
            try:
                self._dispatcher.dispatch(
                    self._publish_lease_loss,
                    losses,
                )
            except Exception:
                runtime.cleanup_errors.append(
                    SQL_COLLABORATION_COORDINATOR_MESSAGE_WORKER_COULD_NOT_PUBLISH_EDIT_LEASE_LOSS
                )
        for resource in resources:
            self._sessions.remove_lock(runtime.database_id, resource)
        return session, locks

    def _publish_lease_loss(self, losses: tuple[EditLeaseLoss, ...]) -> None:
        for loss in losses:
            self._event_bus.publish(
                AppEvents.EDIT_LEASE_LOST,
                loss=loss,
            )

    def _on_disconnected(self, payload) -> None:
        database_id, generation, session_generation, state, message = payload
        if not self._is_session_current(
            database_id,
            generation,
            session_generation,
        ):
            return
        self._set_state(database_id, state, message)

    def _publish_presence(self, payload) -> None:
        database_id, generation, session_generation, bid_uid, users = payload
        if not self._is_session_current(
            database_id,
            generation,
            session_generation,
        ):
            return
        self._event_bus.publish(
            AppEvents.PRESENCE_CHANGED,
            database_id=database_id,
            bid_uid=bid_uid,
            users=list(users),
        )

    def _publish_capability_change(self, payload) -> None:
        database_id, generation, session_generation, locked_resources, holders = payload
        if not self._is_session_current(
            database_id,
            generation,
            session_generation,
        ):
            return
        current_status = self._capabilities.collaboration_status(database_id)
        if (
            current_status.locked_resources == locked_resources
            and current_status.lock_holders == holders
        ):
            return
        self._capabilities.update_collaboration_resources(
            database_id,
            locked_resources,
            current_status.conflicted_resources,
            lock_holders=holders,
        )
        with self._publishing_own_event():
            self._event_bus.publish(
                AppEvents.DATABASE_CAPABILITIES_CHANGED,
                file_path=database_id,
            )

    def _set_state(
        self, database_id: str, state: SynchronizationState, message: str = ""
    ) -> None:
        runtime = self._runtime(database_id)
        self._capabilities.set_collaboration_state(database_id, state, message)
        self._publish_state(database_id, state, message)
        if (
            runtime is not None
            and self._runtime(database_id) is runtime
            and state
            not in {
                SynchronizationState.CONNECTING,
                SynchronizationState.CATCHING_UP,
            }
        ):
            ready = (
                state == SynchronizationState.HEALTHY
                and self._capabilities.is_editable(database_id)
            )
            self._complete_initial_open(runtime, ready, message)

    def _complete_initial_open(self, runtime, ready: bool, message: str) -> None:
        callback, runtime.initial_open_callback = runtime.initial_open_callback, None
        if callback is not None:
            self._invoke_completion_callback(callback, ready, message)

    def _publish_state(
        self, database_id: str, state: SynchronizationState, message: str = ""
    ) -> None:
        with self._publishing_own_event():
            self._event_bus.publish(
                AppEvents.COLLABORATION_STATE_CHANGED,
                database_id=database_id,
                state=state.value,
                message=message,
            )
            self._event_bus.publish(
                AppEvents.DATABASE_CAPABILITIES_CHANGED,
                file_path=database_id,
            )

    def _runtime(
        self, database_id: str, generation: int | None = None
    ) -> _DatabaseRuntime | None:
        with self._lock:
            runtime = self._runtimes.get(database_id)
        if runtime is None or (
            generation is not None and runtime.generation != generation
        ):
            return None
        return runtime

    def _session_runtime(
        self,
        database_id: str,
        runtime_generation: int,
        session_generation: int,
    ) -> _DatabaseRuntime | None:
        runtime = self._runtime(database_id, runtime_generation)
        if runtime is None:
            return None
        with runtime.lock:
            if runtime.session_generation != session_generation:
                return None
        return runtime

    def _is_session_current(
        self,
        database_id: str,
        runtime_generation: int,
        session_generation: int,
    ) -> bool:
        return (
            self._session_runtime(
                database_id,
                runtime_generation,
                session_generation,
            )
            is not None
        )
