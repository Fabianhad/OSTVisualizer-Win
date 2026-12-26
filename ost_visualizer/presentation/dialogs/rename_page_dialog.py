from collections.abc import Callable
from dataclasses import dataclass

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...domain.entities.page import PAGE_NAME_MAX_LENGTH
from ..config import COMPACT_MARGINS, COMPACT_SPACING, RENAME_PAGE_WINDOW_WIDTH
from ..texts import (
    EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
    EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
    RENAME_PAGE_DIALOG_BUTTON_CANCEL,
    RENAME_PAGE_DIALOG_BUTTON_NEXT_PAGE,
    RENAME_PAGE_DIALOG_BUTTON_OK,
    RENAME_PAGE_DIALOG_BUTTON_PREVIOUS_PAGE,
    RENAME_PAGE_DIALOG_LABEL_NEW_NAME,
    RENAME_PAGE_DIALOG_LABEL_OLD_NAME,
    RENAME_PAGE_DIALOG_MESSAGE_FAILED_TO_RENAME_PAGE,
    RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_EMPTY,
    RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_LONGER_THAN,
    RENAME_PAGE_DIALOG_TITLE_RENAME_PAGE,
    RENAME_PAGE_DIALOG_TITLE_SAVE_FAILED,
    RENAME_PAGE_DIALOG_TITLE_VALIDATION_ERROR,
)
from ..utils.messagebox import confirm_save_discard_cancel, show_warning
from ..utils.windows import remove_minimize_maximize, set_fixed_width_auto_height

_NAV_BUTTON_WIDTH = 100


@dataclass(frozen=True)
class PageRenameTarget:
    uid: str
    name: str


class RenamePageDialog(QtWidgets.QDialog):
    def __init__(
        self,
        icon_provider,
        parent: QtWidgets.QWidget | None,
        pages: list[PageRenameTarget],
        current_page_uid: str,
        save_fn: Callable[[str, str], bool],
        *,
        save_async_fn=None,
    ) -> None:
        super().__init__(parent)
        self._icon_provider = icon_provider
        self._pages = list(pages)
        self._save_fn = save_fn
        self._save_async_fn = save_async_fn
        self._save_pending = False
        self._interactive_requested = True
        self._current_index = self._resolve_current_index(current_page_uid)
        self._focus_request = None
        self._focus_timer = QtCore.QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.timeout.connect(self._restore_initial_focus)
        self._setup_ui()
        self._load_current_page()

    def _setup_ui(self) -> None:
        self.setWindowTitle(RENAME_PAGE_DIALOG_TITLE_RENAME_PAGE)
        self.setModal(True)
        remove_minimize_maximize(self)
        if self._icon_provider:
            self._icon_provider.set_window_icon(self)
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(*COMPACT_MARGINS)
        main_layout.setSpacing(COMPACT_SPACING)
        form = QtWidgets.QGridLayout()
        form.setSpacing(COMPACT_SPACING)
        form.setColumnStretch(1, 1)
        form.addWidget(
            QtWidgets.QLabel(RENAME_PAGE_DIALOG_LABEL_OLD_NAME),
            0,
            0,
            alignment=QtCore.Qt.AlignmentFlag.AlignRight
            | QtCore.Qt.AlignmentFlag.AlignVCenter,
        )
        self._old_name_edit = QtWidgets.QLineEdit()
        self._old_name_edit.setReadOnly(True)
        form.addWidget(self._old_name_edit, 0, 1)
        self._ok_btn = QtWidgets.QPushButton(RENAME_PAGE_DIALOG_BUTTON_OK)
        self._ok_btn.setDefault(True)
        self._ok_btn.clicked.connect(self._on_ok)
        form.addWidget(self._ok_btn, 0, 2)
        form.addWidget(
            QtWidgets.QLabel(RENAME_PAGE_DIALOG_LABEL_NEW_NAME),
            1,
            0,
            alignment=QtCore.Qt.AlignmentFlag.AlignRight
            | QtCore.Qt.AlignmentFlag.AlignVCenter,
        )
        self._new_name_edit = QtWidgets.QLineEdit()
        form.addWidget(self._new_name_edit, 1, 1)
        self._cancel_btn = QtWidgets.QPushButton(RENAME_PAGE_DIALOG_BUTTON_CANCEL)
        self._cancel_btn.clicked.connect(self.reject)
        form.addWidget(self._cancel_btn, 1, 2)
        main_layout.addLayout(form)
        nav_layout = QtWidgets.QHBoxLayout()
        self._previous_btn = QtWidgets.QPushButton(
            RENAME_PAGE_DIALOG_BUTTON_PREVIOUS_PAGE
        )
        self._next_btn = QtWidgets.QPushButton(RENAME_PAGE_DIALOG_BUTTON_NEXT_PAGE)
        self._previous_btn.setFixedWidth(_NAV_BUTTON_WIDTH)
        self._next_btn.setFixedWidth(_NAV_BUTTON_WIDTH)
        self._previous_btn.clicked.connect(self._go_previous)
        self._next_btn.clicked.connect(self._go_next)
        nav_layout.addWidget(self._previous_btn)
        nav_layout.addWidget(self._next_btn)
        main_layout.addLayout(nav_layout)
        set_fixed_width_auto_height(self, RENAME_PAGE_WINDOW_WIDTH)

    def _resolve_current_index(self, current_page_uid: str) -> int:
        for index, page in enumerate(self._pages):
            if page.uid == current_page_uid:
                return index
        return 0

    def _current_page(self) -> PageRenameTarget | None:
        if 0 <= self._current_index < len(self._pages):
            return self._pages[self._current_index]
        return None

    def _go_previous(self, *_args) -> None:
        self._go(-1)

    def _go_next(self, *_args) -> None:
        self._go(1)

    def _load_current_page(self) -> None:
        page = self._current_page()
        name = page.name if page else ""
        self._old_name_edit.setText(name)
        self._new_name_edit.setText(name)
        self._update_nav_buttons()
        self._select_new_name()

    def _update_nav_buttons(self) -> None:
        count = len(self._pages)
        self._previous_btn.setEnabled(
            not self._save_pending and self._current_index > 0
        )
        self._next_btn.setEnabled(
            not self._save_pending and self._current_index < count - 1
        )

    def _name_is_changed(self) -> bool:
        typed = self._new_name_edit.text()
        return (
            typed != self._old_name_edit.text()
            and typed.strip() != self._pages[self._current_index].name
        )

    def _go(self, direction: int) -> None:
        target_index = self._current_index + direction
        if self._save_pending or not 0 <= target_index < len(self._pages):
            return
        if self._name_is_changed():
            reply = confirm_save_discard_cancel(
                self,
                EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
                EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
            )
            if reply is None or not isValid(self) or not self.isVisible():
                return
            if reply:
                if self._ok_btn.isEnabled():
                    self._save_name(lambda: self._show_page(target_index))
                return
        self._show_page(target_index)

    def _show_page(self, index: int) -> None:
        self._current_index = index
        self._load_current_page()

    def _select_new_name(self) -> None:
        self._new_name_edit.selectAll()
        if self._new_name_edit.isEnabled():
            self._new_name_edit.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

    def _on_ok(self) -> None:
        if self._current_page():
            self._save_name(self.accept)
        else:
            self.reject()

    def _save_name(self, after_save: Callable[[], None]) -> None:
        page = self._current_page()
        new_name = self._new_name_edit.text().strip()
        if not new_name:
            show_warning(
                self,
                RENAME_PAGE_DIALOG_TITLE_VALIDATION_ERROR,
                RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_EMPTY,
                validation=True,
            )
            self._select_new_name()
            return
        if len(new_name) > PAGE_NAME_MAX_LENGTH:
            show_warning(
                self,
                RENAME_PAGE_DIALOG_TITLE_VALIDATION_ERROR,
                RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_LONGER_THAN.format(
                    max_length=PAGE_NAME_MAX_LENGTH
                ),
                validation=True,
            )
            self._select_new_name()
            return
        if new_name == page.name:
            after_save()
            return

        def saved() -> None:
            self._pages[self._current_index] = PageRenameTarget(page.uid, new_name)
            after_save()

        if self._save_async_fn is not None:
            self._save_pending = True
            self._apply_interactivity()

            def completed(success: bool) -> None:
                if not isValid(self):
                    return
                self._save_pending = False
                self._apply_interactivity()
                if success:
                    saved()
                else:
                    show_warning(
                        self,
                        RENAME_PAGE_DIALOG_TITLE_SAVE_FAILED,
                        RENAME_PAGE_DIALOG_MESSAGE_FAILED_TO_RENAME_PAGE,
                    )

            try:
                started = self._save_async_fn(page.uid, new_name, completed)
            except Exception:
                self._save_pending = False
                self._apply_interactivity()
                raise
            if not started:
                self._save_pending = False
                self._apply_interactivity()
            return
        if not self._save_fn(page.uid, new_name):
            show_warning(
                self,
                RENAME_PAGE_DIALOG_TITLE_SAVE_FAILED,
                RENAME_PAGE_DIALOG_MESSAGE_FAILED_TO_RENAME_PAGE,
            )
            return
        saved()

    def set_interactive(self, enabled: bool) -> None:
        self._interactive_requested = bool(enabled)
        self._apply_interactivity()

    def _apply_interactivity(self) -> None:
        interactive = self._interactive_requested and not self._save_pending
        self._new_name_edit.setEnabled(interactive)
        self._ok_btn.setEnabled(interactive)
        self._update_nav_buttons()

    def done(self, result: int) -> None:
        if self._save_pending:
            return
        super().done(result)

    def closeEvent(self, event) -> None:
        if self._save_pending:
            event.ignore()
            return
        super().closeEvent(event)

    def _focus_editor_state(self) -> tuple:
        edit = self._new_name_edit
        return (
            edit.text(),
            edit.cursorPosition(),
            edit.selectionStart(),
            edit.selectedText(),
        )

    def _restore_initial_focus(self) -> None:
        request = self._focus_request
        self._focus_request = None
        if (
            request is not None
            and self.isVisible()
            and self._new_name_edit.isEnabled()
            and self._current_page() is request[0]
            and self._focus_editor_state() == request[1]
        ):
            self._select_new_name()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._focus_request = (self._current_page(), self._focus_editor_state())
        self._focus_timer.start(0)

    def hideEvent(self, event) -> None:
        self._focus_timer.stop()
        self._focus_request = None
        super().hideEvent(event)

    def cleanup(self) -> None:
        if isValid(self):
            self._focus_timer.stop()
        self._focus_request = None
