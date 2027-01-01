import logging
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from enum import StrEnum
from weakref import WeakSet

from ...application.dtos.active_bid_locked_error import (
    ActiveBidLockedError,
    locked_bid_refusal_result,
)
from ...application.dtos.collaboration_dtos import (
    ChangeOperation,
    MutationOutcomeStatus,
    QueuedMutationResult,
    SynchronizationConflictKind,
)
from ...application.dtos.collaboration_resource_catalog import (
    CollaborationResourceFamily,
)
from ...application.events.app_events import AppEvents
from ...domain.entities.file_state import normalize_path
from ...domain.entities.identity_refs import BidRef
from ..texts import (
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE,
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE_BECAUSE,
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE,
    UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE_BECAUSE,
    UNDO_REDO_SERVICE_MESSAGE_THE_LOCAL_HISTORY_MUTATION_FAILED_BEFORE,
    UNDO_REDO_SERVICE_TITLE_REDO,
    UNDO_REDO_SERVICE_TITLE_UNDO,
)
from ..utils.lock_refusal import (
    is_bid_locked_refusal,
    lost_edit_message,
    publish_lost_edit,
    refused_local_save_result,
)
from ..utils.messagebox import show_error

_HISTORY_TYPE_BY_FAMILY = {
    CollaborationResourceFamily.TAKEOFFS.value: "takeoff",
    CollaborationResourceFamily.ANNOTATIONS.value: "annotation",
    CollaborationResourceFamily.PAGES.value: "page",
    CollaborationResourceFamily.CONDITIONS.value: "condition",
    CollaborationResourceFamily.LAYERS.value: "layer",
    CollaborationResourceFamily.AREAS.value: "area",
}


def remote_content_history_changes(
    families: Iterable[str], uids_by_family: dict | None
) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    resources: list[tuple[str, str]] = []
    unknown: list[str] = []
    for family in sorted(set(families)):
        kind = _HISTORY_TYPE_BY_FAMILY.get(family, family)
        uids = (uids_by_family or {}).get(family) or ()
        if uids:
            resources.extend((kind, str(uid)) for uid in uids)
        else:
            unknown.append(kind)
    return tuple(resources), tuple(unknown)


def condition_history_changes(
    condition_uids: Iterable[str], change_operations: Iterable[str]
) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]]:
    resources = tuple(("condition", str(uid)) for uid in condition_uids or () if uid)
    unknown = [] if resources else ["condition"]
    if {ChangeOperation.DELETE.value, ChangeOperation.BULK_REFRESH.value} & {
        str(op) for op in change_operations or ()
    }:
        unknown.extend(("takeoff", "annotation"))
    return resources, tuple(unknown)


class HistoryTargetUnavailableError(ValueError):
    """The page or item of a history entry no longer exists, so it cannot replay."""


class HistoryStepRefusedError(ValueError):
    """An Undo or Redo that must not run; its message tells the user why."""


class LocalChangeRefusedError(RuntimeError):
    """The database refused a local change without storing any of it."""


@dataclass(frozen=True)
class LocalHistoryAction:
    run: Callable[[], bool]
    refusal: Callable[[], QueuedMutationResult]

    def __call__(self) -> bool:
        return self.run()


class MutationHistoryState(StrEnum):
    READY = "ready"
    UNDO_PENDING = "undo_pending"
    REDO_PENDING = "redo_pending"
    UNCERTAIN = "uncertain"


@dataclass
class TakeoffHistoryTarget:
    bid_ref: BidRef
    page_uid: str
    uid: str
    available: bool = True


@dataclass
class AnnotationHistoryTarget:
    bid_ref: BidRef
    page_uid: str
    annotation_type: str
    uid: str
    available: bool = True

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.page_uid, self.annotation_type, self.uid


@dataclass
class MutationHistoryEntry:
    bid_ref: BidRef
    undo_action: Callable[[Callable[[QueuedMutationResult], None]], None]
    redo_action: Callable[[Callable[[QueuedMutationResult], None]], None]
    state: MutationHistoryState = MutationHistoryState.READY
    forward_sequence: int | None = None
    takeoff_targets: tuple[TakeoffHistoryTarget, ...] = ()
    annotation_targets: tuple[AnnotationHistoryTarget, ...] = ()
    linked_takeoffs: tuple[TakeoffHistoryTarget, ...] = ()
    label: str = ""
    dependencies: tuple[tuple[str, str], ...] = ()
    tells_refusals: bool = False
    local: bool = False

    def identities(self) -> set[tuple[str, str]]:
        return {
            *(("takeoff", str(target.uid)) for target in self.takeoff_targets),
            *(
                ("annotation", f"{target.annotation_type}/{target.uid}")
                for target in self.annotation_targets
            ),
            *self.dependencies,
        }


@dataclass(frozen=True)
class ForwardMutationToken:
    token_id: str
    bid_ref: BidRef
    history_generation: int
    sequence: int


class UndoRedoService:
    def __init__(
        self,
        max_size: int = 50,
        logger: logging.Logger | None = None,
        *,
        event_bus=None,
    ) -> None:
        self._event_bus = event_bus
        self._annotation_history_owner = str(uuid.uuid4())
        self._undo_stack: list[MutationHistoryEntry] = []
        self._redo_stack: list[MutationHistoryEntry] = []
        self._max_size = max_size
        self._active_bid_ref: BidRef | None = None
        self._is_write_allowed: Callable[[], bool] | None = None
        self._before_transition: Callable[[BidRef], bool] | None = None
        self._dialog_parent = None
        self._on_change: Callable[[], None] | None = None
        self._lost_edit_notice: Callable[..., bool] | None = None
        self._history_transition_pending = False
        self._forward_mutations: dict[str, ForwardMutationToken] = {}
        self._next_forward_sequence = 1
        self._history_generation = 0
        self._main_history: UndoRedoService | None = None
        self._window_histories: WeakSet[UndoRedoService] = WeakSet()
        self._find_bid_guid: Callable[[BidRef], str | None] | None = None
        self._active_bid_guid: str | None = None
        self.logger = logger or logging.getLogger(__name__)

    def join_main_window(
        self,
        main_history: "UndoRedoService",
        find_bid_guid: Callable[[BidRef], str | None] | None = None,
    ) -> None:
        self._main_history = main_history
        self._find_bid_guid = find_bid_guid
        main_history._window_histories.add(self)

    def set_write_guard(self, guard: Callable[[], bool]) -> None:
        self._is_write_allowed = guard

    def set_before_transition(self, settle: Callable[[BidRef], bool] | None) -> None:
        self._before_transition = settle

    def set_dialog_parent(self, parent) -> None:
        self._dialog_parent = parent

    def set_lost_edit_notice(self, notice: Callable[..., bool]) -> None:
        self._lost_edit_notice = notice

    def set_change_callback(self, callback: Callable[[], None] | None) -> None:
        self._on_change = callback

    def set_active_bid(self, bid_ref: BidRef | None) -> None:
        if bid_ref != self._active_bid_ref:
            self.clear()
            self._active_bid_ref = bid_ref
            self._active_bid_guid = None
            self._drop_steps_of_a_replaced_bid()
        self.drop_steps_of_replaced_bids()

    def drop_steps_of_replaced_bids(self) -> None:
        for history in tuple(self._window_histories):
            history._drop_steps_of_a_replaced_bid()

    def _drop_steps_of_a_replaced_bid(self) -> None:
        if self._find_bid_guid is None or self._active_bid_ref is None:
            return
        guid = self._find_bid_guid(self._active_bid_ref)
        if guid in (None, self._active_bid_guid):
            return
        if self._active_bid_guid is not None:
            self.clear()
        self._active_bid_guid = guid

    def undo_label(self) -> str:
        return self._undo_stack[-1].label if self._undo_stack else ""

    def can_undo(self) -> bool:
        return bool(
            not self._history_transition_pending
            and not self._forward_mutations
            and self._undo_stack
            and self._undo_stack[-1].bid_ref == self._active_bid_ref
            and self._undo_stack[-1].state == MutationHistoryState.READY
        )

    def can_redo(self) -> bool:
        return bool(
            not self._history_transition_pending
            and not self._forward_mutations
            and self._redo_stack
            and self._redo_stack[-1].bid_ref == self._active_bid_ref
            and self._redo_stack[-1].state == MutationHistoryState.READY
        )

    def undo_waits_for_save(self) -> bool:
        return bool(self._forward_mutations or self._history_transition_pending)

    def redo_waits_for_save(self) -> bool:
        return bool(self._redo_stack) and self.undo_waits_for_save()

    def push(
        self,
        undo_submit: Callable[[Callable[[QueuedMutationResult], None]], None],
        redo_submit: Callable[[Callable[[QueuedMutationResult], None]], None],
        *,
        takeoff_targets: tuple[TakeoffHistoryTarget, ...] = (),
        annotation_targets: tuple[AnnotationHistoryTarget, ...] = (),
        label: str = "",
        dependencies: tuple[tuple[str, str], ...] = (),
        linked_takeoffs: tuple[TakeoffHistoryTarget, ...] = (),
    ) -> None:
        bid_ref = self._active_bid_ref
        if not bid_ref:
            return
        self._push_entry(
            bid_ref,
            undo_submit,
            redo_submit,
            takeoff_targets,
            annotation_targets,
            label,
            dependencies,
            linked_takeoffs,
        )

    def push_for_bid(
        self,
        bid_ref: BidRef,
        undo_submit: Callable[[Callable[[QueuedMutationResult], None]], None],
        redo_submit: Callable[[Callable[[QueuedMutationResult], None]], None],
        *,
        takeoff_targets: tuple[TakeoffHistoryTarget, ...] = (),
        annotation_targets: tuple[AnnotationHistoryTarget, ...] = (),
        label: str = "",
        dependencies: tuple[tuple[str, str], ...] = (),
        linked_takeoffs: tuple[TakeoffHistoryTarget, ...] = (),
        tells_refusals: bool = False,
    ) -> MutationHistoryEntry | None:
        if bid_ref != self._active_bid_ref:
            return None
        entry = self._push_entry(
            bid_ref,
            undo_submit,
            redo_submit,
            takeoff_targets,
            annotation_targets,
            label,
            dependencies,
            linked_takeoffs,
        )
        entry.tells_refusals = tells_refusals
        return entry

    def discard_entry(self, entry: MutationHistoryEntry) -> bool:
        if entry.state != MutationHistoryState.READY:
            return False
        removed = False
        for stack in (self._undo_stack, self._redo_stack):
            kept = [item for item in stack if item is not entry]
            if len(kept) != len(stack):
                stack[:] = kept
                removed = True
        if removed:
            self._notify_change()
        return removed

    def invalidate_remote_changes(
        self,
        bid_ref: BidRef,
        resources: Iterable[tuple[str, str]] = (),
        unknown_types: Iterable[str] = (),
    ) -> int:
        changed = {(str(kind), str(uid)) for kind, uid in resources}
        unknown = {str(kind) for kind in unknown_types}
        if not (changed or unknown):
            return 0

        def touched(entry: MutationHistoryEntry) -> bool:
            if entry.bid_ref != bid_ref or entry.state != MutationHistoryState.READY:
                return False
            identities = entry.identities()
            return not identities or any(
                identity in changed or identity[0] in unknown for identity in identities
            )

        dropped = 0
        for stack in (self._undo_stack, self._redo_stack):
            kept = [entry for entry in stack if not touched(entry)]
            dropped += len(stack) - len(kept)
            stack[:] = kept
        if dropped:
            self._notify_change()
        return dropped

    def _push_entry(
        self,
        bid_ref: BidRef,
        undo_submit: Callable[[Callable[[QueuedMutationResult], None]], None],
        redo_submit: Callable[[Callable[[QueuedMutationResult], None]], None],
        takeoff_targets: tuple[TakeoffHistoryTarget, ...],
        annotation_targets: tuple[AnnotationHistoryTarget, ...],
        label: str = "",
        dependencies: tuple[tuple[str, str], ...] = (),
        linked_takeoffs: tuple[TakeoffHistoryTarget, ...] = (),
    ) -> MutationHistoryEntry:
        entry = MutationHistoryEntry(
            bid_ref,
            undo_submit,
            redo_submit,
            takeoff_targets=takeoff_targets,
            annotation_targets=annotation_targets,
            label=label,
            dependencies=tuple(dependencies),
            linked_takeoffs=tuple(linked_takeoffs),
        )
        self._undo_stack.append(entry)
        if len(self._undo_stack) > self._max_size:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._notify_change()
        return entry

    def push_local(
        self,
        undo_action: Callable[[], bool],
        redo_action: Callable[[], bool],
        *,
        takeoff_targets: tuple[TakeoffHistoryTarget, ...] = (),
        annotation_targets: tuple[AnnotationHistoryTarget, ...] = (),
        label: str = "",
        dependencies: tuple[tuple[str, str], ...] = (),
        linked_takeoffs: tuple[TakeoffHistoryTarget, ...] = (),
    ) -> None:
        def submit(
            action: Callable[[], bool],
            complete: Callable[[QueuedMutationResult], None],
        ) -> None:
            bid_ref = self._active_bid_ref
            database_id = bid_ref.file_path if bid_ref is not None else "local"

            def refusal() -> QueuedMutationResult:
                if isinstance(action, LocalHistoryAction):
                    return action.refusal()
                return refused_local_save_result(database_id)

            try:
                saved = action()
            except (HistoryTargetUnavailableError, HistoryStepRefusedError):
                raise
            except LocalChangeRefusedError:
                saved = False
            except Exception:
                self.logger.exception("Error during local history mutation")
                refused = refusal()
                complete(
                    refused
                    if refused.message
                    else replace(
                        refused,
                        outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                        message=UNDO_REDO_SERVICE_MESSAGE_THE_LOCAL_HISTORY_MUTATION_FAILED_BEFORE,
                    )
                )
                return
            if not saved:
                complete(refusal())
                return
            complete(
                QueuedMutationResult(
                    database_id=database_id,
                    runtime_generation=0,
                    operation_id=str(uuid.uuid4()),
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                    commit_attempted=True,
                )
            )

        bid_ref = self._active_bid_ref
        if not bid_ref:
            return
        entry = self._push_entry(
            bid_ref,
            lambda complete: submit(undo_action, complete),
            lambda complete: submit(redo_action, complete),
            takeoff_targets,
            annotation_targets,
            label,
            dependencies,
            linked_takeoffs,
        )
        entry.local = True

    def suspend_deleted_annotations(
        self, bid_ref: BidRef, deleted: tuple[AnnotationHistoryTarget, ...]
    ) -> tuple[AnnotationHistoryTarget, ...]:
        if bid_ref != self._active_bid_ref:
            self.notify_annotation_deletion(
                bid_ref, {target.identity for target in deleted}
            )
            return ()
        identities = {
            target.identity
            for target in deleted
            if target.available and target.bid_ref == bid_ref
        }
        candidates = [
            *deleted,
            *(
                target
                for entry in (*self._undo_stack, *self._redo_stack)
                if entry.bid_ref == bid_ref
                for target in entry.annotation_targets
            ),
        ]
        suspended = []
        for target in candidates:
            if (
                target.available
                and target.bid_ref == bid_ref
                and target.identity in identities
            ):
                target.available = False
                suspended.append(target)
        self.notify_annotation_deletion(
            bid_ref, {target.identity for target in deleted}
        )
        return tuple(suspended)

    def notify_annotation_deletion(self, bid_ref, identities) -> None:
        if identities and self._event_bus is not None:
            self._event_bus.publish(
                AppEvents.ANNOTATION_LIFETIMES_DELETED,
                database_id=bid_ref.file_path,
                bid_uid=bid_ref.bid_uid,
                identities=tuple(sorted(identities)),
                history_owner=self._annotation_history_owner,
            )

    def invalidate_deleted_annotation_lifetimes(
        self,
        database_id,
        bid_uid,
        identities,
        history_owner,
    ) -> None:
        if history_owner == self._annotation_history_owner:
            return
        bid_ref = BidRef(database_id, bid_uid)
        wanted = set(identities)
        for entry in (*self._undo_stack, *self._redo_stack):
            if entry.bid_ref == bid_ref:
                for target in entry.annotation_targets:
                    if target.identity in wanted:
                        target.available = False

    def rebind_restored_annotations(
        self,
        bid_ref: BidRef,
        restored: dict[tuple[str, str, str], str],
        targets: tuple[AnnotationHistoryTarget, ...],
    ) -> None:
        if bid_ref != self._active_bid_ref:
            return
        retained = {
            id(target)
            for entry in (*self._undo_stack, *self._redo_stack)
            if entry.bid_ref == bid_ref
            for target in entry.annotation_targets
        }
        replacements = [
            (target, restored[target.identity])
            for target in targets
            if id(target) in retained and target.bid_ref == bid_ref
        ]
        for target, uid in replacements:
            target.uid = uid
            target.available = True

    def suspend_deleted_takeoffs(
        self, bid_ref: BidRef, deleted: tuple[TakeoffHistoryTarget, ...]
    ) -> tuple[TakeoffHistoryTarget, ...]:
        if bid_ref != self._active_bid_ref:
            return ()
        identities = {
            (target.page_uid, target.uid)
            for target in deleted
            if target.available and target.bid_ref == bid_ref
        }
        candidates = [
            *deleted,
            *(
                target
                for entry in (*self._undo_stack, *self._redo_stack)
                if entry.bid_ref == bid_ref
                for target in (*entry.takeoff_targets, *entry.linked_takeoffs)
            ),
        ]
        suspended = []
        for target in candidates:
            if (
                target.available
                and target.bid_ref == bid_ref
                and (target.page_uid, target.uid) in identities
            ):
                target.available = False
                suspended.append(target)
        return tuple(suspended)

    def rebind_restored_takeoffs(
        self,
        bid_ref: BidRef,
        restored: dict[tuple[str, str], str],
        targets: tuple[TakeoffHistoryTarget, ...],
    ) -> None:
        if bid_ref != self._active_bid_ref:
            return
        retained = {
            id(target)
            for entry in (*self._undo_stack, *self._redo_stack)
            if entry.bid_ref == bid_ref
            for target in (*entry.takeoff_targets, *entry.linked_takeoffs)
        }
        replacements = [
            (target, restored[(target.page_uid, target.uid)])
            for target in targets
            if id(target) in retained and target.bid_ref == bid_ref
        ]
        for target, uid in replacements:
            target.uid = uid
            target.available = True

    def begin_forward_mutation(self, bid_ref: BidRef) -> ForwardMutationToken | None:
        if bid_ref != self._active_bid_ref:
            return None
        token = ForwardMutationToken(
            token_id=str(uuid.uuid4()),
            bid_ref=bid_ref,
            history_generation=self._history_generation,
            sequence=self._next_forward_sequence,
        )
        self._next_forward_sequence += 1
        self._forward_mutations[token.token_id] = token
        try:
            self._notify_change()
        except Exception:
            self._forward_mutations.pop(token.token_id, None)
            raise
        return token

    def bind_latest_history_to_forward_mutation(
        self, token: ForwardMutationToken | None
    ) -> None:
        if not self.is_forward_mutation_current(token):
            return
        if not self._undo_stack:
            return
        entry = self._undo_stack[-1]
        if entry.bid_ref != token.bid_ref or entry.forward_sequence is not None:
            return
        self._undo_stack.pop()
        entry.forward_sequence = token.sequence
        insert_at = next(
            (
                index
                for index, existing in enumerate(self._undo_stack)
                if existing.forward_sequence is not None
                and existing.forward_sequence > token.sequence
            ),
            len(self._undo_stack),
        )
        self._undo_stack.insert(insert_at, entry)

    def is_forward_mutation_current(self, token: ForwardMutationToken | None) -> bool:
        return bool(
            token is not None
            and token.history_generation == self._history_generation
            and self._forward_mutations.get(token.token_id) == token
        )

    def finish_forward_mutation(self, token: ForwardMutationToken | None) -> None:
        if token is None:
            return
        current = self._forward_mutations.get(token.token_id)
        if current != token:
            return
        self._forward_mutations.pop(token.token_id, None)
        self._notify_change()

    def _transition_may_start(self, stack: list[MutationHistoryEntry]) -> bool:
        if self._history_transition_pending or self._forward_mutations or not stack:
            return False
        if self._is_write_allowed and not self._is_write_allowed():
            return False
        if self._active_bid_ref is None or self._before_transition is None:
            return True
        return bool(
            self._before_transition(self._active_bid_ref)
            and stack
            and not self._forward_mutations
        )

    def undo(self, user_initiated: bool = True) -> bool:
        if not self._transition_may_start(self._undo_stack):
            return False
        entry = self._undo_stack[-1]
        if entry.bid_ref != self._active_bid_ref:
            self.clear()
            return False
        return self._submit_history_transition(
            entry,
            entry.undo_action,
            self._undo_stack,
            self._redo_stack,
            MutationHistoryState.UNDO_PENDING,
            user_initiated,
        )

    def redo(self, user_initiated: bool = True) -> bool:
        if not self._transition_may_start(self._redo_stack):
            return False
        entry = self._redo_stack[-1]
        if entry.bid_ref != self._active_bid_ref:
            self.clear()
            return False
        return self._submit_history_transition(
            entry,
            entry.redo_action,
            self._redo_stack,
            self._undo_stack,
            MutationHistoryState.REDO_PENDING,
            user_initiated,
        )

    def _submit_history_transition(
        self,
        entry: MutationHistoryEntry,
        operation: Callable[[Callable[[QueuedMutationResult], None]], None],
        source_stack: list[MutationHistoryEntry],
        destination_stack: list[MutationHistoryEntry],
        pending_state: MutationHistoryState,
        user_initiated: bool = True,
    ) -> bool:
        if (
            self._history_transition_pending
            or entry.state != MutationHistoryState.READY
        ):
            return False
        entry.state = pending_state
        self._history_transition_pending = True
        history_generation = self._history_generation
        terminal_delivered = False
        undoing = pending_state == MutationHistoryState.UNDO_PENDING
        self._notify_change()

        def tell_loss(outcome: QueuedMutationResult, wording: str = "") -> None:
            refused_by_the_action = (
                outcome.outcome_status == MutationOutcomeStatus.REJECTED
                and not outcome.message
                and not is_bid_locked_refusal(outcome)
                and not entry.local
            )
            if (
                not user_initiated
                or self._event_bus is None
                or refused_by_the_action
                or (entry.tells_refusals and undoing)
            ):
                return
            if entry.tells_refusals:
                self._event_bus.publish(
                    AppEvents.STATUS_NOTICE, message=outcome.message
                )
                return
            if entry.local and outcome.outcome_status == MutationOutcomeStatus.REJECTED:
                wording = ""
            resources = sorted(entry.identities())
            notice = self._lost_edit_notice
            if notice is None or not notice(outcome, resources, wording):
                publish_lost_edit(self._event_bus, outcome, resources, wording)

        def complete(outcome: QueuedMutationResult) -> None:
            nonlocal terminal_delivered
            if terminal_delivered:
                return
            if history_generation != self._history_generation:
                terminal_delivered = bool(lost_edit_message(outcome))
                tell_loss(outcome)
                return
            status = outcome.outcome_status
            if status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                entry.state = MutationHistoryState.UNCERTAIN
                self._notify_change()
                return
            terminal_delivered = True
            self._history_transition_pending = False
            held = (
                outcome.conflict is not None
                and outcome.conflict.kind == SynchronizationConflictKind.LEASE
            )
            if status == MutationOutcomeStatus.CONFLICT and not held:
                entry.state = MutationHistoryState.READY
                for stack in (source_stack, destination_stack):
                    stack[:] = [item for item in stack if item is not entry]
                tell_loss(outcome)
            elif status == MutationOutcomeStatus.COMMITTED:
                entry.state = MutationHistoryState.READY
                if source_stack and source_stack[-1] is entry:
                    source_stack.pop()
                    destination_stack.append(entry)
            else:
                entry.state = MutationHistoryState.READY
                tell_loss(outcome, self._history_failure_message(undoing))
            self._notify_change()

        try:
            operation(complete)
        except (ActiveBidLockedError, HistoryStepRefusedError) as error:
            refusal = self._refused_submission(entry.bid_ref, error)
            self._end_failed_submission(entry, error)
            tell_loss(refusal)
            return False
        except Exception as exc:
            if user_initiated:
                show_error(
                    self._dialog_parent,
                    (
                        UNDO_REDO_SERVICE_TITLE_UNDO
                        if undoing
                        else UNDO_REDO_SERVICE_TITLE_REDO
                    ),
                    self._history_failure_message(undoing, exc),
                    exc,
                    context="Error while submitting history mutation",
                    logger=self.logger,
                )
            else:
                self.logger.exception("Error while submitting history mutation")
            self._end_failed_submission(entry, exc)
            return False
        return True

    def _end_failed_submission(
        self, entry: MutationHistoryEntry, error: Exception
    ) -> None:
        self._history_transition_pending = False
        entry.state = MutationHistoryState.READY
        if isinstance(error, (HistoryTargetUnavailableError, HistoryStepRefusedError)):
            self._redo_stack[:] = [
                item for item in self._redo_stack if item is not entry
            ]
        self._notify_change()

    def _refused_submission(
        self, bid_ref: BidRef, error: ActiveBidLockedError | HistoryStepRefusedError
    ) -> QueuedMutationResult:
        if isinstance(error, HistoryStepRefusedError):
            return refused_local_save_result(bid_ref.file_path, str(error))
        self.logger.warning("History mutation blocked: the active bid is locked")
        return locked_bid_refusal_result(bid_ref.file_path)

    @staticmethod
    def _history_failure_message(undoing: bool, exc: Exception | None = None) -> str:
        if isinstance(exc, HistoryTargetUnavailableError):
            return (
                UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE_BECAUSE
                if undoing
                else UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE_BECAUSE
            )
        return (
            UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_UNDONE
            if undoing
            else UNDO_REDO_SERVICE_MESSAGE_THE_CHANGE_COULD_NOT_BE_REDONE
        )

    def clear_after_uncertain_save(self, database_id: str) -> tuple[bool, bool]:
        main = self._main_history or self
        histories = list(main._window_histories)
        shown = main._active_bid_ref
        if shown is not None and normalize_path(shown.file_path) == normalize_path(
            database_id
        ):
            histories.append(main)
        cleared = [history for history in histories if history._holds_steps()]
        for history in histories:
            history.clear()
        return self in cleared, any(history is not self for history in cleared)

    def _holds_steps(self) -> bool:
        return bool(self._undo_stack or self._redo_stack or self._forward_mutations)

    def clear(self) -> None:
        had_history = self._holds_steps()
        for entry in (*self._undo_stack, *self._redo_stack):
            for target in (
                *entry.takeoff_targets,
                *entry.annotation_targets,
                *entry.linked_takeoffs,
            ):
                target.available = False
        self._history_generation += 1
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._forward_mutations.clear()
        self._history_transition_pending = False
        if had_history:
            self._notify_change()

    def _notify_change(self) -> None:
        if self._on_change:
            self._on_change()
