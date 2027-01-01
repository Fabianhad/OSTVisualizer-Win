import logging
from collections.abc import Callable

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.dtos.collaboration_dtos import SynchronizationState
from ..texts import (
    FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE,
    MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_CANCEL,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_RELOAD,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_UNLOAD_ANYWAY,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_A_RELOAD,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_THE_CONNECTION,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED_YET,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_THE_DATABASE_WAS_NOT,
    WAITING_CHANGES_CLOSE_GUARD_LOG_THE_CONNECTION_CAME_BACK,
    WAITING_CHANGES_CLOSE_GUARD_LOG_UNLOADING_WITH_CHANGES_NOT_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BECAUSE_THE_DATABASE,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BEING_RELOADED,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_OF_NAME_ARE_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING_BECAUSE_THE_DATABASE,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING_BEING_RELOADED,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_OF_NAME_IS_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_SETTING_COULD_NOT_BE_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_SETTING_OF_NAME_COULD_NOT,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_SETTINGS_COULD_NOT_BE_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_SETTINGS_OF_NAME_COULD_NOT,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_THE_CHANGES_THAT_WERE_WAITING_COULD,
    WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
)
from ..utils.messagebox import log_user_notice
from ..utils.qt_lifecycle import delete_later_if_valid

logger = logging.getLogger(__name__)

CONNECTION_CHECK_INTERVAL_MS = 250
SHUTDOWN_SAVE_WAIT_MS = 30_000
_RECONNECTING_STATES = frozenset(
    {SynchronizationState.CONNECTING, SynchronizationState.CATCHING_UP}
)
_RELOADING_STATES = _RECONNECTING_STATES | {
    SynchronizationState.HEALTHY,
    SynchronizationState.RECONCILIATION_REQUIRED,
}


class WaitingChangesCloseGuard(QtCore.QObject):
    def __init__(self, collaboration, deferred_persistence, parent=None) -> None:
        super().__init__(parent)
        self._collaboration = collaboration
        self._deferred_persistence = deferred_persistence
        self._box: QtWidgets.QMessageBox | None = None
        self._count = 0
        self._reloading = False
        self._writes = 0
        self._ended_waits: dict[str, int] = {}
        self._lost_settings = 0
        self._changes_lost = False
        self._saved = False
        self._stay_button: QtWidgets.QPushButton | None = None
        self._reload_button: QtWidgets.QPushButton | None = None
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

    def _waiting_databases(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                (
                    *self._collaboration.databases_waiting_for_reconnect(),
                    *self._deferred_persistence.databases_with_held_settings(),
                )
            )
        )

    def waiting_count(self) -> int:
        databases = self._waiting_databases()
        if not databases:
            return 0
        return self._collaboration.writes_waiting_for_reconnect() + sum(
            self._deferred_persistence.held_count(database_id)
            for database_id in databases
        )

    def _count_still_to_be_saved(self, count: int) -> int:
        dropped = self._collaboration.databases_waiting_for_reconnect()
        return (
            count
            if any(
                self._collaboration.keeps_writes_for_reconnect(database_id)
                if database_id in dropped
                else self._collaboration.status(database_id).state in _RELOADING_STATES
                for database_id in self._waiting_databases()
            )
            else 0
        )

    def _waits_only_for_a_reload(self, count: int) -> bool:
        return bool(count) and not any(
            self._collaboration.keeps_writes_for_reconnect(database_id)
            and not self._collaboration.reloading(database_id)
            for database_id in self._collaboration.databases_waiting_for_reconnect()
        )

    def _databases_to_reload(self) -> tuple[str, ...]:
        return tuple(
            database_id
            for database_id in self._waiting_databases()
            if self._collaboration.status(database_id).state
            == SynchronizationState.RECONCILIATION_REQUIRED
        )

    def _note_waiting_databases(self) -> None:
        for database_id in self._waiting_databases():
            self._ended_waits.setdefault(
                database_id, self._deferred_persistence.ended_waits(database_id)
            )

    @staticmethod
    def _question(count: int, reload_needed: bool, reloading: bool) -> str:
        if not count:
            return (
                WAITING_CHANGES_CLOSE_GUARD_MESSAGE_THE_CHANGES_THAT_WERE_WAITING_COULD
            )
        if reload_needed:
            one = WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING_BECAUSE_THE_DATABASE
            several = WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BECAUSE_THE_DATABASE
        elif reloading:
            one = (
                WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING_BEING_RELOADED
            )
            several = (
                WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BEING_RELOADED
            )
        else:
            one = WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING
            several = WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING
        return one if count == 1 else several.format(count=count)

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
        owner = (
            parent
            if isinstance(parent, QtWidgets.QWidget) and isValid(parent)
            else None
        )
        box = QtWidgets.QMessageBox(
            QtWidgets.QMessageBox.Icon.Warning,
            WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
            "",
            QtWidgets.QMessageBox.StandardButton.NoButton,
            owner,
        )
        self._stay_button = box.addButton(
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT,
            QtWidgets.QMessageBox.ButtonRole.RejectRole,
        )
        close = box.addButton(
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
            QtWidgets.QMessageBox.ButtonRole.DestructiveRole,
        )
        box.setEscapeButton(self._stay_button)
        box.buttonClicked.connect(
            lambda button: self._answered(
                close_anyway=button is close, reload=button is self._reload_button
            )
        )
        box.finished.connect(lambda _result, shown=box: self._dismissed(shown))
        self._box = box
        self._on_close = on_close
        self._lost_settings = self._deferred_persistence.lost_settings()
        self._changes_lost = False
        self._saved = False
        self._ended_waits.clear()
        self._note_waiting_databases()
        self._writes = self._collaboration.writes_waiting_for_reconnect()
        shown = self._count_still_to_be_saved(count)
        self._word_question(box, shown, reload_needed=self._reload_needed(shown))
        box.open()
        self._connection_timer.start()

    def _reload_needed(self, count: int) -> bool:
        return bool(count and self._databases_to_reload())

    def _word_question(
        self, box: QtWidgets.QMessageBox, count: int, *, reload_needed: bool
    ) -> None:
        self._count = count
        self._reloading = self._waits_only_for_a_reload(count)
        message = self._question(count, reload_needed, self._reloading)
        box.setText(message)
        self._stay_button.setText(
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_CANCEL
            if reload_needed or not count
            else WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT
        )
        if reload_needed and self._reload_button is None:
            self._reload_button = box.addButton(
                WAITING_CHANGES_CLOSE_GUARD_BUTTON_RELOAD,
                QtWidgets.QMessageBox.ButtonRole.AcceptRole,
            )
        elif not reload_needed and self._reload_button is not None:
            box.removeButton(self._reload_button)
            delete_later_if_valid(self._reload_button)
            self._reload_button = None
        box.setDefaultButton(self._reload_button or self._stay_button)
        log_user_notice(
            logging.WARNING,
            WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
            message,
            logger=logger,
        )

    def _wait_ended(self, database_id: str) -> bool:
        return (
            self._deferred_persistence.ended_waits(database_id)
            != self._ended_waits[database_id]
        )

    def _still_reconnecting(self, left: set[str]) -> bool:
        return any(
            self._collaboration.status(database_id).state in _RECONNECTING_STATES
            and not self._wait_ended(database_id)
            for database_id in left
        ) or any(
            self._collaboration.status(database_id).state
            == SynchronizationState.HEALTHY
            for database_id in self._deferred_persistence.databases_with_held_settings()
        )

    def _came_back(self, left: set[str]) -> bool:
        return any(
            self._collaboration.status(database_id).state
            == SynchronizationState.HEALTHY
            and not self._wait_ended(database_id)
            for database_id in left
        )

    def refresh(self) -> None:
        box = self.prompt
        if box is None:
            self._connection_timer.stop()
            return
        waiting = self._waiting_databases()
        left = self._ended_waits.keys() - set(waiting)
        if self._still_reconnecting(left):
            return
        came_back = self._came_back(left)
        for database_id in left:
            del self._ended_waits[database_id]
        self._note_waiting_databases()
        settling = any(
            self._collaboration.status(database_id).state
            in {SynchronizationState.HEALTHY, *_RECONNECTING_STATES}
            for database_id in waiting
        )
        writes = self._collaboration.writes_waiting_for_reconnect()
        count = self.waiting_count()
        self._saved = not count and (came_back or self._saved)
        if (
            self._deferred_persistence.lost_settings() != self._lost_settings
            or (writes < self._writes and not came_back and not settling)
            or (waiting and not count and not self._saved and not settling)
        ):
            self._changes_lost = True
        if came_back or not settling:
            self._writes = writes
        if not count and not self._changes_lost:
            if settling:
                return
            if self._saved:
                logger.info(WAITING_CHANGES_CLOSE_GUARD_LOG_THE_CONNECTION_CAME_BACK)
            self._finish(close=True, discard=False)
            return
        shown = self._count_still_to_be_saved(count)
        reload_needed = self._reload_needed(shown)
        if (shown, reload_needed, self._waits_only_for_a_reload(shown)) != (
            self._count,
            self._reload_button is not None,
            self._reloading,
        ):
            self._word_question(box, shown, reload_needed=reload_needed)

    def confirm_close_without_settings(
        self, parent: QtWidgets.QWidget | None, count: int
    ) -> bool:
        return self._confirm_without_settings(
            parent,
            MAIN_WINDOW_TITLE_SHUTDOWN_INCOMPLETE,
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_SETTING_COULD_NOT_BE_SAVED
            if count == 1
            else WAITING_CHANGES_CLOSE_GUARD_MESSAGE_SETTINGS_COULD_NOT_BE_SAVED.format(
                count=count
            ),
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
        )

    def confirm_unload_without_settings(
        self, parent: QtWidgets.QWidget | None, name: str, count: int
    ) -> bool:
        message = (
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_SETTING_OF_NAME_COULD_NOT
            if count == 1
            else WAITING_CHANGES_CLOSE_GUARD_MESSAGE_SETTINGS_OF_NAME_COULD_NOT
        )
        return self._confirm_without_settings(
            parent,
            FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE,
            message.format(name=name, count=count),
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_UNLOAD_ANYWAY,
        )

    def changes_waiting_for_a_reload(self, database_id: str) -> int:
        if database_id not in self._databases_to_reload():
            return 0
        return self._collaboration.writes_waiting_for_reconnect(
            database_id
        ) + self._deferred_persistence.held_count(database_id)

    def confirm_unload_without_reload(
        self, parent: QtWidgets.QWidget | None, name: str, database_id: str
    ) -> bool:
        while count := self.changes_waiting_for_a_reload(database_id):
            message = (
                WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_OF_NAME_IS_WAITING
                if count == 1
                else WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_OF_NAME_ARE_WAITING
            )
            answer = self._ask_anyway(
                parent,
                FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE,
                message.format(name=name, count=count),
                WAITING_CHANGES_CLOSE_GUARD_BUTTON_UNLOAD_ANYWAY,
                offer_reload=True,
            )
            if answer == WAITING_CHANGES_CLOSE_GUARD_BUTTON_UNLOAD_ANYWAY:
                logger.warning(
                    WAITING_CHANGES_CLOSE_GUARD_LOG_UNLOADING_WITH_CHANGES_NOT_SAVED,
                    count,
                )
                return True
            if (
                answer != WAITING_CHANGES_CLOSE_GUARD_BUTTON_RELOAD
                or self._reload_database(database_id)
            ):
                return False
        return False

    def _confirm_without_settings(
        self,
        parent: QtWidgets.QWidget | None,
        title: str,
        message: str,
        anyway_label: str,
    ) -> bool:
        return self._ask_anyway(parent, title, message, anyway_label) == anyway_label

    @staticmethod
    def _ask_anyway(
        parent: QtWidgets.QWidget | None,
        title: str,
        message: str,
        anyway_label: str,
        *,
        offer_reload: bool = False,
    ) -> str:
        log_user_notice(logging.WARNING, title, message, logger=logger)
        box = QtWidgets.QMessageBox(
            QtWidgets.QMessageBox.Icon.Warning,
            title,
            message,
            QtWidgets.QMessageBox.StandardButton.NoButton,
            parent,
        )
        cancel = box.addButton(
            WAITING_CHANGES_CLOSE_GUARD_BUTTON_CANCEL,
            QtWidgets.QMessageBox.ButtonRole.RejectRole,
        )
        box.addButton(anyway_label, QtWidgets.QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(
            box.addButton(
                WAITING_CHANGES_CLOSE_GUARD_BUTTON_RELOAD,
                QtWidgets.QMessageBox.ButtonRole.AcceptRole,
            )
            if offer_reload
            else cancel
        )
        box.setEscapeButton(cancel)
        try:
            box.exec()
            clicked = box.clickedButton()
            return clicked.text() if clicked is not None else ""
        finally:
            delete_later_if_valid(box)

    def discard_waiting_changes(self) -> None:
        for database_id in self._waiting_databases():
            self._deferred_persistence.cancel_for_file(database_id)

    def report_saves_left_running(self) -> None:
        count = self._collaboration.saves_still_running()
        if count:
            logger.warning(
                WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED_YET,
                count,
            )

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

    def _reload(self) -> bool:
        started = False
        for database_id in self._databases_to_reload():
            started = self._reload_database(database_id) or started
        return started

    def _reload_database(self, database_id: str) -> bool:
        self._deferred_persistence.hold_file(database_id)
        return self._collaboration.request_reload(database_id)

    def _answered(self, *, close_anyway: bool, reload: bool) -> None:
        box = self._box
        if box is None:
            return
        reload_needed = self._reload_button is not None or self._reloading
        owner = box.parentWidget()
        on_close = self._on_close
        count = self.waiting_count()
        if close_anyway:
            if count:
                logger.warning(
                    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_THE_DATABASE_WAS_NOT
                    if reload_needed
                    else WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED,
                    count,
                )
        else:
            logger.info(
                WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_A_RELOAD
                if reload_needed
                else WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_THE_CONNECTION,
                count,
            )
        self._finish(close=close_anyway, discard=close_anyway)
        if reload and not self._reload() and self._waiting_databases():
            self.ask(owner, self.waiting_count(), on_close)

    def _dismissed(self, box: QtWidgets.QMessageBox) -> None:
        if self._box is box:
            self._finish(close=False, discard=False)

    def _finish(self, *, close: bool, discard: bool) -> None:
        box = self._box
        on_close = self._on_close
        self._box = None
        self._on_close = None
        self._stay_button = None
        self._reload_button = None
        self._connection_timer.stop()
        if box is not None and isValid(box):
            box.done(0)
            delete_later_if_valid(box)
        if close and on_close is not None:
            on_close(discard)
