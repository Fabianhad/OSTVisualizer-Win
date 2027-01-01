from __future__ import annotations

import contextvars
import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING, NoReturn, TypeVar

from ...application.interfaces.i_database_mutation_executor import (
    ReplacedEntryError,
    SaveNeedsReloadError,
)
from ...domain.entities.file_state import normalize_path
from ...domain.services.file_error_reasons import user_failure_message
from ...shared.texts import (
    KNOWN_ENTRIES_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED,
    UNCERTAIN_SAVE_LOG_THE_COMMIT_OF_A_CHANGE_FAILED,
    UNCERTAIN_SAVE_MESSAGE_CHECK_THE_LIST,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED_HERE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED_IN_OTHER,
    UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN,
    UNCERTAIN_SAVE_MESSAGE_THE_UNDO_HISTORY_WAS_CLEARED,
    UNCERTAIN_SAVE_MESSAGE_THE_UNDO_HISTORY_WAS_CLEARED_HERE,
    UNCERTAIN_SAVE_MESSAGE_THE_UNDO_HISTORY_WAS_CLEARED_IN_OTHER,
)
from ..errors import uncertain_save

if TYPE_CHECKING:
    from collections.abc import Callable

T = TypeVar("T")

logger = logging.getLogger(__name__)

_MESSAGE_BY_CLEARED_HISTORY = {
    (False, False): UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    (True, False): (
        UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED
    ),
    (True, True): (
        UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED_HERE
    ),
    (False, True): (
        UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED_IN_OTHER
    ),
}
_REPLACED_MESSAGE_BY_CLEARED_HISTORY = {
    cleared: text.format(message=KNOWN_ENTRIES_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED)
    for cleared, text in {
        (False, False): UNCERTAIN_SAVE_MESSAGE_CHECK_THE_LIST,
        (True, False): UNCERTAIN_SAVE_MESSAGE_THE_UNDO_HISTORY_WAS_CLEARED,
        (True, True): (UNCERTAIN_SAVE_MESSAGE_THE_UNDO_HISTORY_WAS_CLEARED_HERE),
        (False, True): (UNCERTAIN_SAVE_MESSAGE_THE_UNDO_HISTORY_WAS_CLEARED_IN_OTHER),
    }.items()
}
_READ_AGAIN_MESSAGES = frozenset(_MESSAGE_BY_CLEARED_HISTORY.values()).union(
    _REPLACED_MESSAGE_BY_CLEARED_HISTORY.values()
)
_NOT_READ_AGAIN_MESSAGES = frozenset(
    UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN.format(message=message)
    for message in _READ_AGAIN_MESSAGES
)
UNCERTAIN_SAVE_MESSAGES = _NOT_READ_AGAIN_MESSAGES | _READ_AGAIN_MESSAGES
_recovered_error: contextvars.ContextVar[SaveNeedsReloadError | None] = (
    contextvars.ContextVar("recovered_save_error", default=None)
)


@contextmanager
def recovering_from(error: SaveNeedsReloadError):
    """Let the recovery name the reason, however many callers lie between."""
    token = _recovered_error.set(error)
    try:
        yield
    finally:
        _recovered_error.reset(token)


def save_or_reload(
    save: Callable[[], T], recover: Callable[[], None], uncertain: T | None = None
) -> T | None:
    try:
        return save()
    except SaveNeedsReloadError as error:
        failure = error
    log_unfinished_save(logger, failure)
    with recovering_from(failure):
        recover()
    return uncertain


def log_unfinished_save(target: logging.Logger, error: SaveNeedsReloadError) -> None:
    if isinstance(error, ReplacedEntryError):
        target.warning("%s", error)
    else:
        target.warning(
            UNCERTAIN_SAVE_LOG_THE_COMMIT_OF_A_CHANGE_FAILED.format(error=error)
        )


def _is_replaced() -> bool:
    return isinstance(_recovered_error.get(), ReplacedEntryError)


def unfinished_save_message() -> str:
    messages = (
        _REPLACED_MESSAGE_BY_CLEARED_HISTORY
        if _is_replaced()
        else _MESSAGE_BY_CLEARED_HISTORY
    )
    return messages[False, False]


def is_uncertain_save(error: BaseException | None) -> bool:
    return str(error) in UNCERTAIN_SAVE_MESSAGES


def told_as_not_read_again(error: BaseException | None) -> bool:
    return str(error) in _NOT_READ_AGAIN_MESSAGES


def save_failure_message(error: BaseException, fallback: str) -> str:
    if is_uncertain_save(error):
        return str(error)
    return user_failure_message(error, fallback)


def raise_uncertain_save(message: str) -> NoReturn:
    raise uncertain_save(message)


def clear_history_after_uncertain_save(database_id: str, undo_service) -> str:
    messages = (
        _REPLACED_MESSAGE_BY_CLEARED_HISTORY
        if _is_replaced()
        else _MESSAGE_BY_CLEARED_HISTORY
    )
    if undo_service is None:
        return messages[False, False]
    return messages[undo_service.clear_after_uncertain_save(database_id)]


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
    message = clear_history_after_uncertain_save(database_id, undo_service)
    try:
        reloaded = (
            write_service.reload_and_notify(database_id, external_change=True)
            if _is_replaced()
            else write_service.reload_and_notify(database_id)
        )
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
    if not reloaded:
        message = UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN.format(
            message=message
        )
        if restore is not None:
            restore()
    show(message)


def _annotation_identities(data_service) -> set[tuple[str, str, str]]:
    return {
        (str(item.page_uid), str(item.annotation_type), str(item.uid))
        for item in data_service.get_all_annotations()
    }
