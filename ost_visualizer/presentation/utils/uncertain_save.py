from __future__ import annotations

import logging
from typing import TYPE_CHECKING, NoReturn, TypeVar

from ...application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ...domain.entities.file_state import normalize_path
from ...domain.services.file_error_reasons import user_failure_message
from ...shared.texts import (
    UNCERTAIN_SAVE_LOG_THE_COMMIT_OF_A_CHANGE_FAILED,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED,
)
from ..errors import uncertain_save

if TYPE_CHECKING:
    from collections.abc import Callable

T = TypeVar("T")

logger = logging.getLogger(__name__)

_UNCERTAIN_SAVE_MESSAGES = {
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED,
}


def save_or_reload(
    save: Callable[[], T], recover: Callable[[], None], uncertain: T | None = None
) -> T | None:
    try:
        return save()
    except DatabaseCommitError as error:
        logger.warning(
            UNCERTAIN_SAVE_LOG_THE_COMMIT_OF_A_CHANGE_FAILED.format(error=error)
        )
    recover()
    return uncertain


def save_failure_message(error: BaseException, fallback: str) -> str:
    message = str(error)
    if message in _UNCERTAIN_SAVE_MESSAGES:
        return message
    return user_failure_message(error, fallback)


def raise_uncertain_save(message: str) -> NoReturn:
    raise uncertain_save(message)


def recover_uncertain_save(
    database_id: str,
    *,
    data_service,
    undo_service,
    write_service,
    show: Callable[[str], None],
    restore: Callable[[], None] | None = None,
) -> None:
    bid_ref = data_service.get_current_bid_ref()
    shows_the_database = bid_ref is not None and normalize_path(
        bid_ref.file_path
    ) == normalize_path(database_id)
    message = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
    known = set()
    if shows_the_database:
        known = _annotation_identities(data_service)
        if undo_service is not None:
            if (
                undo_service.can_undo()
                or undo_service.can_redo()
                or undo_service.undo_waits_for_save()
            ):
                message = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED
            undo_service.clear()
    reloaded = write_service.reload_and_notify(database_id)
    if (
        reloaded
        and undo_service is not None
        and known
        and bid_ref == data_service.get_current_bid_ref()
    ):
        undo_service.notify_annotation_deletion(
            bid_ref, known - _annotation_identities(data_service)
        )
    if not reloaded and restore is not None:
        restore()
    show(message)


def _annotation_identities(data_service) -> set[tuple[str, str, str]]:
    return {
        (str(item.page_uid), str(item.annotation_type), str(item.uid))
        for item in data_service.get_all_annotations()
    }
