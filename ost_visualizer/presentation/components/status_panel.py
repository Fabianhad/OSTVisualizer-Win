from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui, QtWidgets

from ..config import LOCK_REFUSAL_NOTICE_MS, NO_SPACING, STATUS_BAR_MARGINS
from ..texts import (
    STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_IS_UNCERTAIN,
    STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_WAS_NOT_SAVED,
    STATUS_PANEL_STATUS_ACTIVATED,
    STATUS_PANEL_STATUS_NOT_ACTIVATED,
    STATUS_PANEL_STATUS_SQL_BID_DAMAGED,
    STATUS_PANEL_STATUS_SQL_CHANGES_WAITING,
    STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN,
    STATUS_PANEL_STATUS_SQL_COMMITTED_SYNCING,
    STATUS_PANEL_STATUS_SQL_CONFLICT,
    STATUS_PANEL_STATUS_SQL_CONNECTED,
    STATUS_PANEL_STATUS_SQL_CONNECTING,
    STATUS_PANEL_STATUS_SQL_DISCONNECTED,
    STATUS_PANEL_STATUS_SQL_ONE_CHANGE_WAITING,
    STATUS_PANEL_STATUS_SQL_READ_ONLY,
    STATUS_PANEL_STATUS_SQL_RECOVERING,
    STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED,
    STATUS_PANEL_STATUS_SQL_SAVING,
    STATUS_PANEL_STATUS_SQL_SIGN_IN_REQUIRED,
    STATUS_PANEL_STATUS_SQL_SYNCING,
    STATUS_PANEL_STATUS_SQL_VIEWING_EDITING,
    STATUS_PANEL_STATUS_WAITING_FOR_A_SAVE_TO_FINISH,
    STATUS_PANEL_TOOLTIP_CLICK_TO_HIDE_THIS_MESSAGE,
    STATUS_PANEL_TOOLTIP_CLICK_TO_RELOAD_THE_DATABASE,
    STATUS_PANEL_TOOLTIP_USER_EDITING,
    STATUS_PANEL_TOOLTIP_USER_VIEWING,
)
from ..utils.uncertain_save import UNCERTAIN_SAVE_MESSAGES

if TYPE_CHECKING:
    from collections.abc import Callable

_LICENSE_ACTIVATED = STATUS_PANEL_STATUS_ACTIVATED
_LICENSE_NOT_ACTIVATED = STATUS_PANEL_STATUS_NOT_ACTIVATED
_COLLABORATION_STATE_LABELS = {
    "connecting": STATUS_PANEL_STATUS_SQL_CONNECTING,
    "catching_up": STATUS_PANEL_STATUS_SQL_SYNCING,
    "healthy": STATUS_PANEL_STATUS_SQL_CONNECTED,
    "disconnected": STATUS_PANEL_STATUS_SQL_DISCONNECTED,
    "credential_required": STATUS_PANEL_STATUS_SQL_SIGN_IN_REQUIRED,
    "read_only": STATUS_PANEL_STATUS_SQL_READ_ONLY,
    "conflicted": STATUS_PANEL_STATUS_SQL_CONFLICT,
    "reconciliation_required": STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED,
}
_TERMINAL_COLLABORATION_STATES = frozenset(
    {
        "credential_required",
        "disconnected",
        "read_only",
        "conflicted",
        "reconciliation_required",
    }
)
_PENDING_MUTATION_LABELS = {
    "recovering": STATUS_PANEL_STATUS_SQL_RECOVERING,
    "projecting": STATUS_PANEL_STATUS_SQL_COMMITTED_SYNCING,
    "queued": STATUS_PANEL_STATUS_SQL_SAVING,
    "executing": STATUS_PANEL_STATUS_SQL_SAVING,
}
_ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"
_PREFERRED_NOTICE_CHARACTERS = 60
_NOTICE_STRETCH = 20
_RELOAD_REQUIRED_STATE = "reconciliation_required"
_RELOADABLE_COLLABORATION_STATES = frozenset({_RELOAD_REQUIRED_STATE, "conflicted"})
_DROP_STATES = frozenset({"connecting", "disconnected"})

_NOTICE_OUTRANKING_STATUSES = frozenset(
    {
        STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN,
        STATUS_PANEL_STATUS_SQL_RECOVERING,
        *(
            _COLLABORATION_STATE_LABELS[state]
            for state in _TERMINAL_COLLABORATION_STATES - {"disconnected"}
        ),
    }
)


def unsaved_change_text(shown: list[str], message: str) -> str:
    if not shown:
        return message
    more = (
        STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_WAS_NOT_SAVED
        if UNCERTAIN_SAVE_MESSAGES.isdisjoint((*shown, message))
        else STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_IS_UNCERTAIN
    )
    return more.format(message=shown[0])


def _wrapping_tooltip(text: str) -> str:
    return (
        QtGui.Qt.convertFromPlainText(text, QtCore.Qt.WhiteSpaceMode.WhiteSpaceNormal)
        if text
        else ""
    )


class ElidedNoticeLabel(QtWidgets.QLabel):
    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        gap = self.fontMetrics().horizontalAdvance(" ")
        self.setContentsMargins(gap, 0, gap, 0)
        self.hide()

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setMaximumWidth(super().sizeHint().width())

    def sizeHint(self) -> QtCore.QSize:
        return self._no_wider_than(
            super().sizeHint(),
            self.fontMetrics().averageCharWidth() * _PREFERRED_NOTICE_CHARACTERS,
        )

    def minimumSizeHint(self) -> QtCore.QSize:
        return self._no_wider_than(
            super().minimumSizeHint(),
            self.fontMetrics().horizontalAdvance(f" {_ELLIPSIS} "),
        )

    @staticmethod
    def _no_wider_than(hint: QtCore.QSize, width: int) -> QtCore.QSize:
        return QtCore.QSize(min(hint.width(), width), hint.height())

    def paintEvent(self, _event) -> None:
        area = self.contentsRect()
        self.style().drawItemText(
            QtGui.QPainter(self),
            area,
            self.alignment(),
            self.palette(),
            self.isEnabled(),
            self.fontMetrics().elidedText(
                self.text(), QtCore.Qt.TextElideMode.ElideRight, area.width()
            ),
            self.foregroundRole(),
        )


class UnsavedChangeLabel(ElidedNoticeLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._messages: list[str] = []
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

    def add_notice(self, message: str, *, repeated: bool = False) -> None:
        if repeated and message in self._messages:
            return
        text = unsaved_change_text(self._messages, message)
        if self.text() != text:
            self.setText(text)
        if message not in self._messages:
            self._messages.append(message)
        self.setToolTip(
            _wrapping_tooltip(
                "\n".join(
                    (
                        self.text(),
                        *self._messages[1:],
                        STATUS_PANEL_TOOLTIP_CLICK_TO_HIDE_THIS_MESSAGE,
                    )
                )
            )
        )
        self.show()

    def clear_notice(self) -> None:
        self._messages.clear()
        self.clear()
        self.setToolTip("")
        self.hide()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clear_notice()
            return
        super().mouseReleaseEvent(event)


class StatusPanel(QtWidgets.QWidget):
    reload_requested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(*STATUS_BAR_MARGINS)
        layout.setSpacing(NO_SPACING)
        self.date_label = QtWidgets.QLabel()
        self.page_info_label = QtWidgets.QLabel("")
        self.page_info_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.license_label = QtWidgets.QLabel(_LICENSE_NOT_ACTIVATED)
        self.license_label.setContentsMargins(
            self.license_label.fontMetrics().horizontalAdvance(" "), 0, 0, 0
        )
        self.unsaved_change_label = UnsavedChangeLabel()
        self.plan_edit_notice_label = ElidedNoticeLabel()
        self._plan_edit_notice = ""
        self._lock_refusal_notice = ""
        self._dropped_change_notices: list[str] = []
        self._next_notice = ""
        self._waiting_notices: dict[str, list[Callable[[], bool]]] = {}
        self._shown_notice_checks: list[Callable[[], bool]] = []
        self._lock_refusal_notice_timer = QtCore.QTimer(self)
        self._lock_refusal_notice_timer.setSingleShot(True)
        self._lock_refusal_notice_timer.setInterval(LOCK_REFUSAL_NOTICE_MS)
        self._lock_refusal_notice_timer.timeout.connect(self._clear_lock_refusal_notice)
        self.slow_save_label = QtWidgets.QLabel(
            STATUS_PANEL_STATUS_WAITING_FOR_A_SAVE_TO_FINISH
        )
        self.slow_save_label.hide()
        self.collaboration_label = QtWidgets.QLabel("")
        self.collaboration_label.hide()
        self.collaboration_label.installEventFilter(self)
        self._collaboration_state = "stopped"
        self._collaboration_message = ""
        self._collaboration_users = []
        self._mutation_state = ""
        self._mutation_message = ""
        self._pending_mutation_count = 0
        self._waiting_saves = 0
        self._rendered_collaboration = ("", "", False)
        layout.addWidget(self.date_label, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        layout.addWidget(self.page_info_label, 1)
        layout.addStretch()
        layout.addWidget(self.unsaved_change_label, _NOTICE_STRETCH)
        layout.addStretch()
        layout.addWidget(self.plan_edit_notice_label, _NOTICE_STRETCH)
        layout.addStretch()
        layout.addWidget(self.slow_save_label)
        layout.addStretch()
        layout.addWidget(self.collaboration_label)
        layout.addStretch()
        layout.addWidget(
            self.license_label, alignment=QtCore.Qt.AlignmentFlag.AlignRight
        )
        self._update_date()

    def _update_date(self) -> None:
        today = datetime.now().strftime("%m/%d/%Y")
        self.date_label.setText(today)

    def set_license_active(self, active: bool) -> None:
        text = _LICENSE_ACTIVATED if active else _LICENSE_NOT_ACTIVATED
        if self.license_label.text() != text:
            self.license_label.setText(text)

    def set_page_info(self, message: str) -> None:
        if self.page_info_label.text() != message:
            self.page_info_label.setText(message)

    def set_plan_edit_notice(self, message: str) -> None:
        self._plan_edit_notice = message
        self._render_plan_edit_notice()

    def show_lock_refusal_notice(self, message: str) -> None:
        if not message or self._collaboration_outranks_notices():
            return
        if self._dropped_change_notices:
            self._next_notice = message
            return
        self._show_notice(message)

    def show_notice_when_free(
        self, message: str, still_true: Callable[[], bool]
    ) -> None:
        if message == self._lock_refusal_notice:
            self._shown_notice_checks.append(still_true)
            return
        self._waiting_notices.setdefault(message, []).append(still_true)
        self._show_waiting_notice()

    def _show_waiting_notice(self) -> None:
        while (
            self._waiting_notices
            and not self._lock_refusal_notice
            and not self._collaboration_outranks_notices()
        ):
            message = next(iter(self._waiting_notices))
            checks = self._waiting_notices.pop(message)
            if any(still_true() for still_true in checks):
                self._show_notice(message)
                self._shown_notice_checks = checks

    def show_dropped_change_notice(self, message: str) -> None:
        if message in self._dropped_change_notices:
            return
        self._dropped_change_notices.append(message)
        if len(self._dropped_change_notices) == 1:
            self._show_notice(message)

    def show_unsaved_change_notice(
        self, message: str, *, repeated: bool = False
    ) -> None:
        self.unsaved_change_label.add_notice(message, repeated=repeated)

    def _show_notice(self, message: str) -> None:
        if (
            message == self._lock_refusal_notice
            and self._lock_refusal_notice_timer.isActive()
        ):
            return
        self._lock_refusal_notice = message
        self._shown_notice_checks = []
        self._lock_refusal_notice_timer.start()
        self._render_plan_edit_notice()

    def _clear_lock_refusal_notice(self) -> None:
        self._lock_refusal_notice_timer.stop()
        if not self._lock_refusal_notice:
            return
        self._lock_refusal_notice = ""
        self._shown_notice_checks = []
        del self._dropped_change_notices[:1]
        if self._dropped_change_notices:
            self._show_notice(self._dropped_change_notices[0])
            return
        self._render_plan_edit_notice()
        following, self._next_notice = self._next_notice, ""
        self.show_lock_refusal_notice(following)
        self._show_waiting_notice()

    def _render_plan_edit_notice(self) -> None:
        message = self._lock_refusal_notice or self._plan_edit_notice
        if self.plan_edit_notice_label.text() != message:
            self.plan_edit_notice_label.setText(message)
            self.plan_edit_notice_label.setToolTip(_wrapping_tooltip(message))
        self.plan_edit_notice_label.setVisible(bool(message))

    def _collaboration_outranks_notices(self) -> bool:
        text, _tooltip, visible = self._collaboration_projection()
        return visible and text in _NOTICE_OUTRANKING_STATUSES

    def set_collaboration_state(self, state: str, message: str = "") -> None:
        self._collaboration_state = state
        self._collaboration_message = message
        self._render_collaboration_state()

    def set_collaboration_mutation_state(
        self, state: str, pending_count: int, message: str = ""
    ) -> None:
        self._mutation_state = state
        self._mutation_message = message
        self._pending_mutation_count = max(0, int(pending_count))
        self._render_collaboration_state()

    def reload_offered(self) -> bool:
        return (
            self._collaboration_state in _RELOADABLE_COLLABORATION_STATES
            or self._bid_is_damaged()
        )

    def _bid_is_damaged(self) -> bool:
        return self._collaboration_state == "healthy" and bool(
            self._collaboration_message
        )

    def eventFilter(self, watched, event):
        if (
            watched is self.collaboration_label
            and event.type() == QtCore.QEvent.Type.MouseButtonRelease
            and event.button() == QtCore.Qt.MouseButton.LeftButton
            and self.reload_offered()
        ):
            self.reload_requested.emit()
            return True
        return super().eventFilter(watched, event)

    def _render_collaboration_state(self) -> None:
        if self._collaboration_outranks_notices() and not self._dropped_change_notices:
            if self._shown_notice_checks:
                self._waiting_notices = {
                    self._lock_refusal_notice: self._shown_notice_checks,
                    **self._waiting_notices,
                }
            self._clear_lock_refusal_notice()
        self._show_waiting_notice()
        projection = self._with_waiting_changes(self._collaboration_projection())
        if projection == self._rendered_collaboration:
            return
        self._rendered_collaboration = projection
        text, tooltip, visible = projection
        self.collaboration_label.setText(text)
        self.collaboration_label.setToolTip(tooltip)
        self.collaboration_label.setVisible(visible)
        if self.reload_offered():
            self.collaboration_label.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        else:
            self.collaboration_label.unsetCursor()

    def set_waiting_saves(self, count: int) -> None:
        self._waiting_saves = max(0, int(count))
        self._render_collaboration_state()

    def set_slow_save_running(self, running: bool) -> None:
        self.slow_save_label.setVisible(running)

    def _with_waiting_changes(
        self, projection: tuple[str, str, bool]
    ) -> tuple[str, str, bool]:
        text, tooltip, visible = projection
        waiting = self._waiting_saves + (
            self._pending_mutation_count if self._mutation_state == "queued" else 0
        )

        if (
            not visible
            or not waiting
            or self._collaboration_state not in _DROP_STATES
            or text
            in {
                STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN,
                STATUS_PANEL_STATUS_SQL_RECOVERING,
            }
        ):
            return projection
        template = (
            STATUS_PANEL_STATUS_SQL_ONE_CHANGE_WAITING
            if waiting == 1
            else STATUS_PANEL_STATUS_SQL_CHANGES_WAITING
        )
        return template.format(state=text, count=waiting), tooltip, visible

    def _collaboration_projection(self) -> tuple[str, str, bool]:

        if self._collaboration_state == "stopped":
            return "", "", False
        if (
            self._pending_mutation_count
            and self._mutation_state == "uncertain"
            and self._collaboration_state != _RELOAD_REQUIRED_STATE
        ):
            return (
                STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN,
                self._mutation_message or self._collaboration_message,
                True,
            )
        if self._collaboration_state in _TERMINAL_COLLABORATION_STATES:
            return (
                _COLLABORATION_STATE_LABELS[self._collaboration_state],
                (
                    STATUS_PANEL_TOOLTIP_CLICK_TO_RELOAD_THE_DATABASE.format(
                        message=self._collaboration_message
                    ).strip()
                    if self.reload_offered()
                    else self._collaboration_message
                ),
                True,
            )
        if self._pending_mutation_count and not (
            self._mutation_state == "queued"
            and self._collaboration_state in _DROP_STATES
        ):
            return (
                _PENDING_MUTATION_LABELS[self._mutation_state],
                self._mutation_message or self._collaboration_message,
                True,
            )
        if self._collaboration_state not in {"healthy", "catching_up"}:
            return (
                _COLLABORATION_STATE_LABELS[self._collaboration_state],
                self._collaboration_message,
                True,
            )
        if self._bid_is_damaged():
            return (
                STATUS_PANEL_STATUS_SQL_BID_DAMAGED,
                STATUS_PANEL_TOOLTIP_CLICK_TO_RELOAD_THE_DATABASE.format(
                    message=self._collaboration_message
                ),
                True,
            )
        if self._collaboration_users:
            editors = sum(
                1 for user in self._collaboration_users if user.mode.value == "editing"
            )
            viewers = len(self._collaboration_users) - editors
            return (
                STATUS_PANEL_STATUS_SQL_VIEWING_EDITING.format(
                    viewer_count=viewers, editor_count=editors
                ),
                "\n".join(
                    (
                        STATUS_PANEL_TOOLTIP_USER_EDITING
                        if user.mode.value == "editing"
                        else STATUS_PANEL_TOOLTIP_USER_VIEWING
                    ).format(
                        user_name=user.display_name,
                        application_version=user.application_version,
                    )
                    for user in self._collaboration_users
                ),
                True,
            )
        return (
            _COLLABORATION_STATE_LABELS[self._collaboration_state],
            self._collaboration_message,
            True,
        )

    def set_collaboration_presence(self, users: list) -> None:
        self._collaboration_users = list(users)
        self._render_collaboration_state()
