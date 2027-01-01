import contextlib
import logging
import sys
import weakref
from collections.abc import Callable, Mapping, Sequence

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.utils.user_text import user_error_message
from ...domain.entities.identity_refs import UsedItems, shortened_name
from ...shared.texts import (
    MASTER_DATA_IDENTITY_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_USED_BY,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
)
from ..texts import (
    MESSAGEBOX_BUTTON_GO_BACK,
    MESSAGEBOX_BUTTON_SAVE_ANYWAY,
    MESSAGEBOX_BUTTON_YES_TO_ALL,
    MESSAGEBOX_LOG_NOT_SHOWN_THE_APPLICATION_IS_SHUTTING_DOWN,
    MESSAGEBOX_LOG_THE_EXCEPTION_TEXT_BELOW,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
    MESSAGEBOX_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_IN_USE,
    MESSAGEBOX_MESSAGE_DELETE_ITEMS,
    MESSAGEBOX_MESSAGE_DELETE_ONE_ITEM,
    MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEM,
    MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEMS,
    MESSAGEBOX_MESSAGE_DELETING_THIS_CONDITION_WILL_DELETE_ALL,
    MESSAGEBOX_MESSAGE_THE_DATABASE_MAY_BE_LOCKED_BY,
    MESSAGEBOX_MESSAGE_THE_PAGE_CONTAINS_TAKEOFF_ANNOTATION_OR,
    MESSAGEBOX_MESSAGE_WAS_NOT_FOUND_WOULD_YOU_LIKE,
    MESSAGEBOX_MESSAGE_YOU_ARE_DELETING_CONDITIONS,
    MESSAGEBOX_TITLE_DELETE,
    MESSAGEBOX_TITLE_DELETE_VERIFICATION,
    MESSAGEBOX_TITLE_NOT_FOUND,
)
from .qt_lifecycle import delete_later_if_valid

_Yes = QtWidgets.QMessageBox.StandardButton.Yes
_No = QtWidgets.QMessageBox.StandardButton.No
_Ok = QtWidgets.QMessageBox.StandardButton.Ok
DB_LOCKED_HINT = MESSAGEBOX_MESSAGE_THE_DATABASE_MAY_BE_LOCKED_BY
SAVE_ANYWAY_LABEL = MESSAGEBOX_BUTTON_SAVE_ANYWAY
GO_BACK_LABEL = MESSAGEBOX_BUTTON_GO_BACK
_LOGGER = logging.getLogger(__name__)
_LOGGER_NAMES = ("logger", "_logger", "LOGGER", "_LOGGER")
_shutdown_probes: list[weakref.WeakMethod] = []
_NOT_SHOWN_NOTE = f" {MESSAGEBOX_LOG_NOT_SHOWN_THE_APPLICATION_IS_SHUTTING_DOWN}"


def register_shutdown_probe(probe: Callable[[], bool]) -> None:
    _shutdown_probes.append(weakref.WeakMethod(probe))


def application_shutting_down() -> bool:
    with contextlib.suppress(Exception):
        if QtCore.QCoreApplication.closingDown():
            return True
    for reference in list(_shutdown_probes):
        probe = reference()
        if probe is None:
            _shutdown_probes.remove(reference)
            continue
        with contextlib.suppress(Exception):
            if probe():
                return True
    return False


def _caller_logger(logger: logging.Logger | None, depth: int) -> logging.Logger:
    if logger is not None:
        return logger
    try:
        frame = sys._getframe(depth + 1)
        for name in _LOGGER_NAMES:
            candidate = frame.f_globals.get(name)
            if isinstance(candidate, logging.Logger):
                return candidate
    except ValueError:
        pass
    return _LOGGER


def _log_shown_text(
    level: int,
    title: str,
    message: str,
    exc: BaseException | None,
    context: str | None,
    logger: logging.Logger | None,
    depth: int,
    note: str = "",
    context_only: bool = False,
) -> logging.Logger:
    target = _caller_logger(logger, depth)
    shown = message
    if exc is not None and str(exc).strip() and str(exc).strip() in message:
        shown = MESSAGEBOX_LOG_THE_EXCEPTION_TEXT_BELOW
    text = f"{title}: {shown}"
    if context_only:
        text, exc = context, None
    elif context:
        text = f"{context} [shown: {text}]"
    text += note
    exc_info = (type(exc), exc, exc.__traceback__) if exc is not None else None
    with contextlib.suppress(Exception):
        target.log(level, "%s", text, exc_info=exc_info, stacklevel=depth + 1)
    return target


def log_user_notice(
    level: int,
    title: str,
    message: str,
    exc: BaseException | None = None,
    *,
    context: str | None = None,
    logger: logging.Logger | None = None,
) -> None:
    _log_shown_text(level, title, message, exc, context, logger, 2)


def _report(
    level: int,
    show: Callable[..., object],
    parent: QtWidgets.QWidget | None,
    title: str,
    message: str,
    exc: BaseException | None,
    context: str | None,
    logger: logging.Logger | None,
    context_only: bool = False,
) -> QtWidgets.QMessageBox | None:
    shutting_down = application_shutting_down()
    if exc is not None:
        level = max(level, logging.ERROR)
    target = _log_shown_text(
        level,
        title,
        message,
        exc,
        context,
        logger,
        3,
        _NOT_SHOWN_NOTE if shutting_down else "",
        context_only,
    )
    if shutting_down:
        return None
    if parent is not None:
        try:
            if not isValid(parent):
                parent = None
        except Exception:
            parent = None
    try:
        shown = show(parent, title, message)
    except Exception:
        with contextlib.suppress(Exception):
            target.exception("Failed to show the %s dialog", title, stacklevel=3)
        return None
    return shown if isinstance(shown, QtWidgets.QMessageBox) else None


def _non_modal_warning(
    parent: QtWidgets.QWidget | None, title: str, message: str
) -> QtWidgets.QMessageBox:
    owner = parent if isinstance(parent, QtWidgets.QWidget) else None
    box = QtWidgets.QMessageBox(
        QtWidgets.QMessageBox.Icon.Warning,
        title,
        message,
        QtWidgets.QMessageBox.StandardButton.Ok,
        owner,
    )
    box.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    box.setModal(False)
    box.show()
    return box


def show_error(
    parent: QtWidgets.QWidget | None,
    title: str,
    message: str,
    exc: BaseException | None = None,
    *,
    context: str | None = None,
    logger: logging.Logger | None = None,
    context_only: bool = False,
) -> None:
    _report(
        logging.ERROR,
        QtWidgets.QMessageBox.critical,
        parent,
        title,
        message,
        exc,
        context,
        logger,
        context_only,
    )


def show_warning(
    parent: QtWidgets.QWidget | None,
    title: str,
    message: str,
    exc: BaseException | None = None,
    *,
    context: str | None = None,
    logger: logging.Logger | None = None,
    validation: bool = False,
    modal: bool = True,
    context_only: bool = False,
) -> QtWidgets.QMessageBox | None:
    return _report(
        logging.INFO if validation else logging.WARNING,
        QtWidgets.QMessageBox.warning if modal else _non_modal_warning,
        parent,
        title,
        message,
        exc,
        context,
        logger,
        context_only,
    )


def show_info(
    parent: QtWidgets.QWidget | None,
    title: str,
    message: str,
    *,
    context: str | None = None,
    logger: logging.Logger | None = None,
) -> None:
    _report(
        logging.INFO,
        QtWidgets.QMessageBox.information,
        parent,
        title,
        message,
        None,
        context,
        logger,
    )


def confirm(parent: QtWidgets.QWidget, title: str, message: str) -> bool:
    reply = QtWidgets.QMessageBox.question(parent, title, message, _Yes | _No, _No)
    return reply == _Yes


def confirm_save_with_warnings(
    parent: QtWidgets.QWidget, title: str, warnings: Sequence[str]
) -> bool:
    box = QtWidgets.QMessageBox(parent)
    box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText("\n".join(warnings))
    save_button = box.addButton(
        SAVE_ANYWAY_LABEL, QtWidgets.QMessageBox.ButtonRole.AcceptRole
    )
    back_button = box.addButton(
        GO_BACK_LABEL, QtWidgets.QMessageBox.ButtonRole.RejectRole
    )
    box.setDefaultButton(back_button)
    box.setEscapeButton(back_button)
    try:
        box.exec()
        return box.clickedButton() is save_button
    finally:
        delete_later_if_valid(box)


def confirm_delete_page_with_contents(
    parent: QtWidgets.QWidget, page_name: str
) -> bool:
    message = MESSAGEBOX_MESSAGE_THE_PAGE_CONTAINS_TAKEOFF_ANNOTATION_OR.format(
        page_name=page_name
    )
    return confirm(parent, MESSAGEBOX_TITLE_DELETE_VERIFICATION, message)


def confirm_save_discard_cancel(
    parent: QtWidgets.QWidget, title: str, message: str
) -> bool | None:
    _Cancel = QtWidgets.QMessageBox.StandardButton.Cancel
    reply = QtWidgets.QMessageBox.question(
        parent, title, message, _Yes | _No | _Cancel, _Cancel
    )
    if reply == _Yes:
        return True
    if reply == _No:
        return False
    return None


def _in_use_lines(
    items: list[tuple[str, str]],
    used_uids: set[str],
    used_by: str | Mapping[str, str],
) -> str:
    known = UsedItems.of(used_uids).users
    lines = []
    for name, uid in items:
        users = known.get(str(uid)) or (
            used_by if isinstance(used_by, str) else used_by.get(str(uid), "")
        )
        message = (
            MASTER_DATA_IDENTITY_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_USED_BY
            if users
            else MESSAGEBOX_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_IN_USE
        )
        lines.append(message.format(name=shortened_name(name), users=users))
    return "\n".join(lines)


def confirm_multi_delete(
    parent: QtWidgets.QWidget,
    title: str,
    items: list[tuple[str, str]],
    used_uids: set[str],
    *,
    used_by: str | Mapping[str, str] = "",
) -> list[tuple[str, str]] | None:
    in_use = [(name, uid) for name, uid in items if str(uid) in used_uids]
    deletable = [(name, uid) for name, uid in items if str(uid) not in used_uids]
    if in_use and deletable:
        in_use_lines = _in_use_lines(in_use, used_uids, used_by)
        n = len(deletable)
        reply = QtWidgets.QMessageBox.question(
            parent,
            title,
            (
                MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEM
                if n == 1
                else MESSAGEBOX_MESSAGE_DELETE_THE_OTHER_ITEMS
            ).format(in_use_lines=in_use_lines, item_count=n),
            QtWidgets.QMessageBox.StandardButton.Yes
            | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if reply != QtWidgets.QMessageBox.StandardButton.Yes:
            return None
    elif in_use:
        in_use_lines = _in_use_lines(in_use, used_uids, used_by)
        show_warning(parent, title, in_use_lines)
        return None
    else:
        msg = (
            MESSAGEBOX_MESSAGE_DELETE_ONE_ITEM
            if len(deletable) == 1
            else MESSAGEBOX_MESSAGE_DELETE_ITEMS
        ).format(item_count=len(deletable))
        reply = QtWidgets.QMessageBox.question(
            parent,
            title,
            msg,
            QtWidgets.QMessageBox.StandardButton.Yes
            | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if reply != QtWidgets.QMessageBox.StandardButton.Yes:
            return None
    return deletable


def queued_change_failure_message(error: BaseException) -> str:
    return user_error_message(
        error, SQL_COLLABORATION_COORDINATOR_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE
    )


def save_failure_message(error: BaseException) -> str:
    return user_error_message(
        error, MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE
    )


def confirm_all_or_nothing_delete(
    parent: QtWidgets.QWidget,
    title: str,
    items: list[tuple[str, str]],
    blocked_uids: set[str],
    *,
    used_by: str | Mapping[str, str] = "",
) -> bool:
    if not items:
        return False
    blocked = [(name, uid) for name, uid in items if str(uid) in blocked_uids]
    if blocked:
        show_warning(parent, title, _in_use_lines(blocked, blocked_uids, used_by))
        return False
    message = (
        MESSAGEBOX_MESSAGE_DELETE_ONE_ITEM
        if len(items) == 1
        else MESSAGEBOX_MESSAGE_DELETE_ITEMS
    ).format(item_count=len(items))
    reply = QtWidgets.QMessageBox.question(
        parent,
        title,
        message,
        QtWidgets.QMessageBox.StandardButton.Yes
        | QtWidgets.QMessageBox.StandardButton.No,
        QtWidgets.QMessageBox.StandardButton.No,
    )
    return reply == QtWidgets.QMessageBox.StandardButton.Yes


def confirm_delete_conditions(
    parent: QtWidgets.QWidget,
    names: list[tuple[str, str]],
) -> list[str]:
    confirmed: list[str] = []
    for i, (uid, name) in enumerate(names):
        remaining = len(names) - i
        box = QtWidgets.QMessageBox(parent)
        box.setWindowTitle(MESSAGEBOX_TITLE_DELETE.format(name=name))
        box.setText(
            MESSAGEBOX_MESSAGE_DELETING_THIS_CONDITION_WILL_DELETE_ALL
            if len(names) == 1
            else MESSAGEBOX_MESSAGE_YOU_ARE_DELETING_CONDITIONS.format(
                condition_count=len(names)
            )
        )
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        yes_btn = box.addButton(_Yes)
        no_btn = box.addButton(_No)
        box.setDefaultButton(no_btn)
        yes_all_btn = None
        if remaining > 1:
            yes_all_btn = box.addButton(
                MESSAGEBOX_BUTTON_YES_TO_ALL, QtWidgets.QMessageBox.ButtonRole.YesRole
            )
        try:
            box.exec()
            clicked = box.clickedButton()
        finally:
            delete_later_if_valid(box)
        if clicked == yes_btn:
            confirmed.append(uid)
        elif yes_all_btn and clicked == yes_all_btn:
            confirmed.append(uid)
            confirmed.extend(u for u, _ in names[i + 1 :])
            break
    return confirmed


def confirm_not_found(parent: QtWidgets.QWidget, name: str) -> bool:
    reply = QtWidgets.QMessageBox.question(
        parent,
        MESSAGEBOX_TITLE_NOT_FOUND,
        MESSAGEBOX_MESSAGE_WAS_NOT_FOUND_WOULD_YOU_LIKE.format(name=name),
        QtWidgets.QMessageBox.StandardButton.Yes
        | QtWidgets.QMessageBox.StandardButton.No,
        QtWidgets.QMessageBox.StandardButton.No,
    )
    return reply == QtWidgets.QMessageBox.StandardButton.Yes
