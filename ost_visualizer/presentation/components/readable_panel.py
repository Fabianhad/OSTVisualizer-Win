from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Signal

from ..config import NO_MARGINS, NO_SPACING
from ..texts import READABLE_PANEL_MESSAGE_OPEN_IT_AGAIN


class ReadablePanel(QtWidgets.QWidget):
    read_again_requested = Signal()

    def __init__(self, parent: QtWidgets.QWidget | None, unread_message: str):
        super().__init__(parent)
        self._is_unread = False
        self._content = QtWidgets.QWidget(self)
        self._unread_notice = QtWidgets.QLabel(
            READABLE_PANEL_MESSAGE_OPEN_IT_AGAIN.format(message=unread_message), self
        )
        self._unread_notice.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._unread_notice.setWordWrap(True)
        self._unread_notice.hide()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(*NO_MARGINS)
        layout.setSpacing(NO_SPACING)
        layout.addWidget(self._content, 1)
        layout.addWidget(self._unread_notice, 1)

    @property
    def is_unread(self) -> bool:
        return self._is_unread

    def set_unread(self, unread: bool) -> None:
        self._is_unread = unread
        self._content.setVisible(not unread)
        self._unread_notice.setVisible(unread)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._is_unread and not event.spontaneous():
            self.read_again_requested.emit()
