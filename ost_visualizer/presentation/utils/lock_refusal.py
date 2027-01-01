from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Protocol

from ...application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    MutationRejectionReason,
    QueuedMutationResult,
    ResourceRef,
    SynchronizationConflictKind,
)
from ...application.dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ...application.dtos.write_reload_result import WriteReloadResult
from ...application.events.app_events import AppEvents
from ...domain.entities.annotation import ANNOTATION_TYPE_RECT
from ...domain.entities.overlay import overlay_units_per_sheet_inch
from ...shared.texts import (
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_QUEUED_SQL_MUTATION_WAS_CANCELLED,
)
from ..texts import (
    LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED,
    LOCK_REFUSAL_MESSAGE_THE_PAGE_SCALE_CANNOT_BE_USED,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from ...application.dtos.collaboration_dtos import EditLeaseResult
    from ...application.interfaces.i_event_bus import IEventBus
    from ...domain.entities.identity_refs import BidRef
    from ...domain.entities.page import Page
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


class IRefusalReasonSource(Protocol):
    def locked_bid_refusal(
        self, db_path: str, bid_uid: str | None = None
    ) -> QueuedMutationResult | None: ...

    def annotation_specs_at_stored_scale(
        self,
        database_id: str,
        bid_uid: str | int | None,
        specs: list[InsertAnnotationSpec],
    ) -> Callable[[], list[InsertAnnotationSpec]]: ...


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


def refused_local_save_result(
    database_id: str, message: str = ""
) -> QueuedMutationResult:
    return QueuedMutationResult(
        database_id=database_id,
        runtime_generation=0,
        operation_id=str(uuid.uuid4()),
        outcome_status=MutationOutcomeStatus.REJECTED,
        message=message,
    )


def local_refusal_result(
    write_service: IRefusalReasonSource | None,
    bid_ref: BidRef,
    pages: Iterable[Page | None] = (),
) -> QueuedMutationResult:
    if write_service is None:
        return refused_local_save_result(bid_ref.file_path)
    locked = write_service.locked_bid_refusal(bid_ref.file_path, bid_ref.bid_uid)
    if locked is not None:
        return locked
    scale_refused = any(
        _scale_refuses_positions(write_service, bid_ref, page)
        for page in pages
        if page is not None
    )
    return refused_local_save_result(
        bid_ref.file_path,
        LOCK_REFUSAL_MESSAGE_THE_PAGE_SCALE_CANNOT_BE_USED if scale_refused else "",
    )


def _scale_refuses_positions(
    write_service: IRefusalReasonSource, bid_ref: BidRef, page: Page
) -> bool:
    if overlay_units_per_sheet_inch(page.scale_factor1, page.scale_factor2) is not None:
        return False
    probe = InsertAnnotationSpec(str(page.uid), ANNOTATION_TYPE_RECT, [], "", 0.0)
    convert = write_service.annotation_specs_at_stored_scale(
        bid_ref.file_path, bid_ref.bid_uid, [probe]
    )
    try:
        convert()
    except Exception as error:
        return (
            str(error)
            == PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT
        )
    return False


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


def cancellation_reason(result: QueuedMutationResult) -> str:
    if (
        result.outcome_status != MutationOutcomeStatus.CANCELLED_BEFORE_START
        or result.message
        == SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_QUEUED_SQL_MUTATION_WAS_CANCELLED
    ):
        return ""
    return result.message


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
    wording: str = "",
) -> None:
    message = lost_edit_message(result)
    if not message:
        return
    held = bool(lock_holder_refusal_message(result))
    own_wording = held or is_bid_locked_refusal(result) or result.bid_damaged
    if held:
        log_lock_refusal(message, result.outcome_status.value, resources)
    else:
        logger.info(
            "Plan edit %s was not saved (%s)",
            result.operation_id,
            result.outcome_status.value,
        )
    if own_wording or not wording:
        show(message)
        return
    show(f"{wording} {cancellation_reason(result)}".rstrip())


def publish_lost_edit(
    event_bus: IEventBus,
    result: QueuedMutationResult,
    resources: Iterable[object],
    wording: str = "",
) -> None:
    held = bool(lock_holder_refusal_message(result))
    event = AppEvents.LOCK_REFUSAL_NOTICE if held else AppEvents.STATUS_NOTICE
    report_lost_edit(
        result,
        resources,
        lambda message: event_bus.publish(
            event,
            message=message,
            unsaved_change=True,
        ),
        wording,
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
