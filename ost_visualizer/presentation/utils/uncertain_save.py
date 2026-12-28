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


def is_uncertain_save(error: BaseException | None) -> bool:
    return str(error) in _UNCERTAIN_SAVE_MESSAGES


def save_failure_message(error: BaseException, fallback: str) -> str:
    if is_uncertain_save(error):
        return str(error)
    return user_failure_message(error, fallback)


def raise_uncertain_save(message: str) -> NoReturn:
    raise uncertain_save(message)


def clear_history_after_uncertain_save(
    database_id: str, *, data_service, undo_service
) -> str:
    bid_ref = data_service.get_current_bid_ref()
    if (
        bid_ref is None
        or undo_service is None
        or normalize_path(bid_ref.file_path) != normalize_path(database_id)
    ):
        return UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
    had_history = (
        undo_service.can_undo()
        or undo_service.can_redo()
        or undo_service.undo_waits_for_save()
    )
    undo_service.clear()
    return (
        UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED
        if had_history
        else UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
    )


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
    known = _annotation_identities(data_service) if shows_the_database else set()
    message = clear_history_after_uncertain_save(
        database_id, data_service=data_service, undo_service=undo_service
    )
    try:
        reloaded = write_service.reload_and_notify(database_id)
    except Exception as error:
        logger.warning(
            "A view failed after the reload of an uncertain save (%s)",
            type(error).__name__,
        )
        reloaded = True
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
