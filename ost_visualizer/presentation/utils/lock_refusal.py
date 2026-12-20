from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ...application.dtos.collaboration_dtos import (
    MutationRejectionReason,
    ResourceRef,
)
from ...application.events.app_events import AppEvents
from ..texts import LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ...application.dtos.collaboration_dtos import (
        EditLeaseResult,
        QueuedMutationResult,
    )
    from ...application.interfaces.i_event_bus import IEventBus

logger = logging.getLogger(__name__)

EDIT_LEASE_REFUSED = "edit_lease_refused"


def lock_holder_refusal_message(result: QueuedMutationResult) -> str:
    if (
        result.lock_holder is None
        or result.rejection_reason == MutationRejectionReason.BID_LOCKED
        or not result.message
    ):
        return ""
    return result.message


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
