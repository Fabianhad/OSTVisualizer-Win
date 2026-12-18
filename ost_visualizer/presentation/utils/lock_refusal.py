from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ...application.dtos.collaboration_dtos import (
    MutationRejectionReason,
    ResourceRef,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ...application.dtos.collaboration_dtos import QueuedMutationResult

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
