from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ...application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    MutationRejectionReason,
    ResourceRef,
    SynchronizationConflictKind,
)
from ...application.dtos.write_reload_result import WriteReloadResult
from ...application.events.app_events import AppEvents
from ...shared.texts import PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED
from ..texts import (
    LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from ...application.dtos.collaboration_dtos import (
        EditLeaseResult,
        QueuedMutationResult,
    )
    from ...application.interfaces.i_event_bus import IEventBus
    from ..managers.ui_access_manager import UIAccessManager

logger = logging.getLogger(__name__)

EDIT_LEASE_REFUSED = "edit_lease_refused"
_NOT_LOST_OUTCOMES = frozenset(
    {
        MutationOutcomeStatus.COMMITTED,
        MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
        MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
    }
)


def locked_bid_save_message() -> str:
    return LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED.format(
        reason=PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED
    )


def locked_bid_save_result(access: UIAccessManager) -> WriteReloadResult | None:
    if not access.is_bid_locked():
        return None
    return WriteReloadResult(
        user_message=PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED
    )


def lock_holder_refusal_message(result: QueuedMutationResult) -> str:
    if (
        result.lock_holder is None
        or is_bid_locked_refusal(result)
        or not result.message
    ):
        return ""
    return result.message


def is_bid_locked_refusal(result: QueuedMutationResult) -> bool:
    return result.rejection_reason == MutationRejectionReason.BID_LOCKED


def unsaved_change_message(result: QueuedMutationResult) -> str:
    if is_bid_locked_refusal(result):
        return locked_bid_save_message()
    if result.connection_lost:
        return LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE
    return LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED.format(
        reason=result.message
        or UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED
    )


def lost_edit_message(result: QueuedMutationResult) -> str:
    if is_bid_locked_refusal(result):
        return locked_bid_save_message()
    reported_elsewhere = result.outlasted_a_close or (
        result.conflict is not None
        and result.conflict.kind != SynchronizationConflictKind.LEASE
    )
    if reported_elsewhere or result.outcome_status in _NOT_LOST_OUTCOMES:
        return ""
    return lock_holder_refusal_message(result) or unsaved_change_message(result)


def report_lost_edit(
    result: QueuedMutationResult,
    resources: Iterable[object],
    show: Callable[[str], None],
) -> None:
    message = lost_edit_message(result)
    if not message:
        return
    if lock_holder_refusal_message(result):
        log_lock_refusal(message, result.outcome_status.value, resources)
    else:
        logger.info(
            "Plan edit %s was not saved (%s)",
            result.operation_id,
            result.outcome_status.value,
        )
    show(message)


def publish_lost_edit(
    event_bus: IEventBus,
    result: QueuedMutationResult,
    resources: Iterable[object],
    wording: str = "",
) -> None:
    held = bool(lock_holder_refusal_message(result))
    own_wording = held or is_bid_locked_refusal(result)
    event = AppEvents.LOCK_REFUSAL_NOTICE if held else AppEvents.STATUS_NOTICE
    report_lost_edit(
        result,
        resources,
        lambda message: event_bus.publish(
            event,
            message=message if own_wording else wording or message,
            unsaved_change=True,
        ),
    )


def log_lock_refusal(message: str, reason: str, resources: Iterable[object]) -> None:
    names = ", ".join(
        f"{resource.resource_type}:{resource.resource_id}"
        if isinstance(resource, ResourceRef)
        else "/".join(map(str, resource))
        if isinstance(resource, tuple)
        else str(resource)
        for resource in resources
    )
    logger.info("Edit lock refused (%s) for %s: %s", reason, names, message)


def notify_values_may_be_stale(
    event_bus: IEventBus | None, result: EditLeaseResult
) -> None:
    if event_bus is None or not result.granted or not result.values_may_be_stale:
        return
    event_bus.publish(
        AppEvents.STATUS_NOTICE,
        message=LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED,
    )
