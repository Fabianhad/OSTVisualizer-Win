import logging
from collections.abc import Callable

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ..texts import (
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_THE_CONNECTION,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_LOG_THE_CONNECTION_CAME_BACK,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
)
from ..utils.messagebox import log_user_notice
from ..utils.qt_lifecycle import delete_later_if_valid

logger = logging.getLogger(__name__)

CONNECTION_CHECK_INTERVAL_MS = 250
SHUTDOWN_SAVE_WAIT_MS = 30_000


class WaitingChangesCloseGuard(QtCore.QObject):
    def __init__(self, collaboration, deferred_persistence, parent=None) -> None:
        super().__init__(parent)
        self._collaboration = collaboration
        self._deferred_persistence = deferred_persistence
        self._box: QtWidgets.QMessageBox | None = None
        self._on_close: Callable[[bool], None] | None = None
        self._connection_timer = QtCore.QTimer(self)
        self._connection_timer.setInterval(CONNECTION_CHECK_INTERVAL_MS)
        self._connection_timer.timeout.connect(self.refresh)
        self._shutdown_timer = QtCore.QTimer(self)
        self._shutdown_timer.setSingleShot(True)
        self._shutdown_timer.setInterval(SHUTDOWN_SAVE_WAIT_MS)
        self._on_shutdown_wait_expired: Callable[[], None] | None = None
        self._shutdown_timer.timeout.connect(self._shutdown_wait_expired)

    @property
    def prompt(self) -> QtWidgets.QMessageBox | None:
        box = self._box
        return box if box is not None and isValid(box) else None

    def waiting_count(self) -> int:
        databases = self._collaboration.databases_waiting_for_reconnect()
        if not databases:
            return 0
        return self._collaboration.writes_waiting_for_reconnect() + sum(
            self._deferred_persistence.held_count(database_id)
            for database_id in databases
        )

    def ask(
        self,
        parent: QtWidgets.QWidget | None,
        count: int,
        on_close: Callable[[bool], None],
    ) -> None:
        box = self.prompt
        if box is not None:
            box.raise_()
            box.activateWindow()
            return
        message = (
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING
            if count == 1
            else WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING.format(
                count=count
            )
        )
        owner = (
            parent
            if isinstance(parent, QtWidgets.QWidget) and isValid(parent)
            else None
        )
        box = QtWidgets.QMessageBox(
            QtWidgets.QMessageBox.Icon.Warning,
            WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
            message,
            QtWidgets.QMessageBox.StandardButton.NoButton,
            owner,
        )
        wait = box.addButton(
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT,
            QtWidgets.QMessageBox.ButtonRole.RejectRole,
        )
        close = box.addButton(
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
            QtWidgets.QMessageBox.ButtonRole.DestructiveRole,
        )
        box.setDefaultButton(wait)
        box.setEscapeButton(wait)
        box.buttonClicked.connect(
            lambda button: self._answered(close_anyway=button is close)
        )
        box.finished.connect(lambda _result, shown=box: self._dismissed(shown))
        log_user_notice(
            logging.WARNING,
            WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
            message,
            logger=logger,
        )
        self._box = box
        self._on_close = on_close
        box.open()
        self._connection_timer.start()

    def refresh(self) -> None:
        if self.prompt is None:
            self._connection_timer.stop()
            return
        if not self._collaboration.databases_waiting_for_reconnect():
            logger.info(WAITING_CHANGES_CLOSE_GUARD_LOG_THE_CONNECTION_CAME_BACK)
            self._finish(close=True, discard=False)

    def discard_waiting_changes(self) -> None:
        for database_id in self._collaboration.databases_waiting_for_reconnect():
            self._deferred_persistence.cancel_for_file(database_id)

    def watch_shutdown(self, on_expired: Callable[[], None]) -> None:
        self._on_shutdown_wait_expired = on_expired
        self._shutdown_timer.start()

    def stop_watching_shutdown(self) -> None:
        self._on_shutdown_wait_expired = None
        self._shutdown_timer.stop()

    def _shutdown_wait_expired(self) -> None:
        on_expired = self._on_shutdown_wait_expired
        self._on_shutdown_wait_expired = None
        if on_expired is not None:
            on_expired()

    def _answered(self, *, close_anyway: bool) -> None:
        if self._box is None:
            return
        count = self.waiting_count()
        if close_anyway:
            logger.warning(
                WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED, count
            )
        else:
            logger.info(
                WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_THE_CONNECTION,
                count,
            )
        self._finish(close=close_anyway, discard=close_anyway)

    def _dismissed(self, box: QtWidgets.QMessageBox) -> None:
        if self._box is box:
            self._finish(close=False, discard=False)

    def _finish(self, *, close: bool, discard: bool) -> None:
        box = self._box
        on_close = self._on_close
        self._box = None
        self._on_close = None
        self._connection_timer.stop()
        if box is not None and isValid(box):
            box.done(0)
            delete_later_if_valid(box)
        if close and on_close is not None:
            on_close(discard)
