from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ...application.dtos.collaboration_dtos import MutationRejectionReason
from ..texts import UI_EVENT_COORDINATOR_TITLE_EDITING_UNAVAILABLE
from .messagebox import show_warning

if TYPE_CHECKING:
    from PySide6 import QtWidgets

    from ...application.dtos.collaboration_dtos import QueuedMutationResult

logger = logging.getLogger(__name__)


def show_lock_holder_refusal(
    parent: QtWidgets.QWidget | None, result: QueuedMutationResult
) -> bool:
    if (
        result.lock_holder is None
        or result.rejection_reason == MutationRejectionReason.BID_LOCKED
        or not result.message
    ):
        return False
    show_lock_refusal(parent, result.message)
    return True


def show_lock_refusal(parent: QtWidgets.QWidget | None, message: str) -> None:
    show_warning(parent, UI_EVENT_COORDINATOR_TITLE_EDITING_UNAVAILABLE, message)
