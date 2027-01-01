from collections.abc import Callable
from dataclasses import dataclass

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.dtos.name_changed_error import NameChangedError
from ...application.utils.user_text import user_error_message
from ...domain.entities.cdn_type import CdnType
from ...domain.services.file_error_reasons import user_failure_message
from ...shared.texts import (
    BULK_WRITE_HELPERS_LABEL_CONDITIONS,
    PROJECT_WRITE_SERVICE_MESSAGE_FAILED_TO_VALIDATE_CONDITION_TYPE_DELETION,
)
from ..config import (
    CDNTYPE_BUTTON_WIDTH,
    CDNTYPE_WINDOW_HEIGHT,
    CDNTYPE_WINDOW_WIDTH,
    COMPACT_SPACING,
    RELAXED_MARGINS,
    RELAXED_SPACING,
)
from ..texts import (
    CONDITION_TYPES_DIALOG_HEADER_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_LABEL_CANCEL,
    CONDITION_TYPES_DIALOG_LABEL_DELETE,
    CONDITION_TYPES_DIALOG_LABEL_FIND,
    CONDITION_TYPES_DIALOG_LABEL_NEW,
    CONDITION_TYPES_DIALOG_LABEL_OK,
    CONDITION_TYPES_DIALOG_LABEL_SELECT,
    CONDITION_TYPES_DIALOG_MESSAGE_CONDITION_TYPE_ALREADY_EXISTS,
    CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_RENAME_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
    CONDITION_TYPES_DIALOG_TITLE_DELETE_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_TITLE_DUPLICATE_CONDITION_TYPE,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
)
from ..utils.changed_name import tell_changed_name
from ..utils.condition_tree_style import apply_tree_indentation
from ..utils.dialog import save_result_succeeded
from ..utils.messagebox import confirm_multi_delete, show_warning
from ..utils.persistent_header import PersistentHeaderController
from ..utils.tree_widget import set_tree_item_row_height
from ..utils.uncertain_save import is_uncertain_save
from ..utils.windows import PersistentDialogWindowState

_DIALOG_WINDOW_STATE_KEY = "condition_types"


@dataclass(frozen=True)
class ConditionTypesDialogCallbacks:
    save_fn: Callable[[dict], dict[str, str] | None] | None = None
    save_async_fn: object = None
    blocked_delete_uids_fn: Callable[[list[str]], set[str]] | None = None
    delete_fn: Callable[[list[str]], object] | None = None
    reload_fn: Callable[[], list[CdnType]] | None = None


_NO_CALLBACKS = ConditionTypesDialogCallbacks()


class ConditionTypesDialog(QtWidgets.QDialog):
    _UID_ROLE = QtCore.Qt.ItemDataRole.UserRole

    def __init__(
        self,
        icon_provider,
        workspace_state_model,
        parent: QtWidgets.QWidget | None = None,
        *,
        condition_types: list[CdnType] | None = None,
        current_name: str = "",
        current_uid: str = "",
        has_license: bool = True,
        menu_mode: bool = False,
        callbacks: ConditionTypesDialogCallbacks = _NO_CALLBACKS,
    ) -> None:
        super().__init__(parent)
        self.icon_provider = icon_provider
        self._items = list(condition_types or [])
        self._save_fn = callbacks.save_fn
        self._save_async_fn = callbacks.save_async_fn
        self._blocked_delete_uids_fn = callbacks.blocked_delete_uids_fn
        self._delete_fn = callbacks.delete_fn
        self._reload_fn = callbacks.reload_fn
        self._selected_name: str = ""
        self._selected_uid: str = ""
        self._closing_failure: Exception | None = None
        self._has_license: bool = has_license
        self._interactive_requested: bool = has_license
        self._is_interactive: bool = has_license
        self._operation_pending = False
        self._menu_mode = menu_mode
        self._building = False
        self._pending_new_item: QtWidgets.QTreeWidgetItem | None = None
        self._pending_new_prev_uid: str | None = None
        self._pending_new_editor_connected = False
        self._setup_ui()
        self._populate(
            select_uid=current_uid or None,
            select_name=current_name.strip(),
        )
        self._header_controller = PersistentHeaderController(
            self.tree,
            "condition_types",
            ("condition_type",),
            workspace_state_model,
            sorting=True,
            movable=False,
            default_sort_column="condition_type",
        )
        self._window_state = PersistentDialogWindowState(
            self,
            workspace_state_model,
            _DIALOG_WINDOW_STATE_KEY,
            QtCore.QSize(CDNTYPE_WINDOW_WIDTH, CDNTYPE_WINDOW_HEIGHT),
        )

    def _setup_ui(self) -> None:
        self.setWindowTitle(CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES)
        self.setModal(True)
        self.icon_provider.set_window_icon(self)
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(*RELAXED_MARGINS)
        main_layout.setSpacing(RELAXED_SPACING)
        find_row = QtWidgets.QHBoxLayout()
        find_row.setSpacing(COMPACT_SPACING)
        find_row.addWidget(QtWidgets.QLabel(CONDITION_TYPES_DIALOG_LABEL_FIND))
        self.edit_find = QtWidgets.QLineEdit()
        self.edit_find.textChanged.connect(self._apply_filter)
        find_row.addWidget(self.edit_find, 1)
        main_layout.addLayout(find_row)
        content_row = QtWidgets.QHBoxLayout()
        content_row.setSpacing(RELAXED_SPACING)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(1)
        self.tree.setHeaderLabels([CONDITION_TYPES_DIALOG_HEADER_CONDITION_TYPE])
        self.tree.setRootIsDecorated(False)
        apply_tree_indentation(self.tree)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tree.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
            if self._is_interactive
            else QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tree.header().setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.tree.header().setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Interactive
        )
        self.tree.itemSelectionChanged.connect(self._update_button_states)
        self.tree.itemChanged.connect(self._on_item_changed)
        content_row.addWidget(self.tree, 1)
        btn_layout = QtWidgets.QVBoxLayout()
        btn_layout.setSpacing(COMPACT_SPACING)
        self.btn_select = self._button(
            (
                CONDITION_TYPES_DIALOG_LABEL_OK
                if self._menu_mode
                else CONDITION_TYPES_DIALOG_LABEL_SELECT
            ),
            self._on_accept_clicked,
        )
        self.btn_select.setEnabled(self._menu_mode and self._is_interactive)
        btn_layout.addWidget(self.btn_select)
        self.btn_cancel = None
        if not self._menu_mode:
            self.btn_cancel = self._button(
                CONDITION_TYPES_DIALOG_LABEL_CANCEL, self.reject
            )
            btn_layout.addWidget(self.btn_cancel)
        btn_layout.addSpacing(RELAXED_SPACING)
        self.btn_new = self._button(CONDITION_TYPES_DIALOG_LABEL_NEW, self._on_new)
        btn_layout.addWidget(self.btn_new)
        self.btn_delete = self._button(
            CONDITION_TYPES_DIALOG_LABEL_DELETE, self._on_delete
        )
        self.btn_delete.setEnabled(False)
        btn_layout.addWidget(self.btn_delete)
        btn_layout.addStretch()
        content_row.addLayout(btn_layout)
        main_layout.addLayout(content_row, 1)

    def _button(self, text: str, slot) -> QtWidgets.QPushButton:
        button = QtWidgets.QPushButton(text)
        button.setFixedWidth(CDNTYPE_BUTTON_WIDTH)
        button.clicked.connect(slot)
        return button

    def _populate(self, select_uid: str | None = None, select_name: str = "") -> None:
        self._building = True
        self.tree.blockSignals(True)
        self.tree.clear()
        for item in sorted(self._items, key=lambda cdn: cdn.name.lower()):
            tree_item = QtWidgets.QTreeWidgetItem([item.name])
            set_tree_item_row_height(tree_item, self.tree.columnCount())
            tree_item.setData(0, self._UID_ROLE, item.uid)
            flags = (
                QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
            )
            if self._is_interactive:
                flags |= QtCore.Qt.ItemFlag.ItemIsEditable
            tree_item.setFlags(flags)
            self.tree.addTopLevelItem(tree_item)
        self.tree.blockSignals(False)
        self._building = False
        self._select_matching_item(select_uid, select_name)
        self._apply_filter(self.edit_find.text())
        self._update_button_states()

    def _select_matching_item(self, select_uid: str | None, select_name: str) -> None:
        wanted_name = select_name.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            uid = str(item.data(0, self._UID_ROLE))
            name = item.text(0).strip().lower()
            if (select_uid and uid == str(select_uid)) or (
                not select_uid and wanted_name and name == wanted_name
            ):
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
                return

    def _apply_filter(self, text: str) -> None:
        text_lower = text.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            item.setHidden(bool(text_lower) and text_lower not in item.text(0).lower())
        self._update_button_states()

    def _reload_items(self, select_uid: str | None = None, select_name: str = ""):
        selected_uids = {
            str(item.data(0, self._UID_ROLE)) for item in self._valid_selected_items()
        }
        current = self.tree.currentItem()
        current_uid = (
            str(current.data(0, self._UID_ROLE)) if current is not None else None
        )
        vertical = self.tree.verticalScrollBar().value()
        horizontal = self.tree.horizontalScrollBar().value()
        self._items = list(self._reload_fn())
        self._populate(select_uid, select_name)
        if select_uid is None and not select_name:
            with QtCore.QSignalBlocker(self.tree):
                for row in range(self.tree.topLevelItemCount()):
                    item = self.tree.topLevelItem(row)
                    if item.isHidden():
                        continue
                    uid = str(item.data(0, self._UID_ROLE))
                    if uid == current_uid:
                        self.tree.setCurrentItem(
                            item, 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
                        )
                    item.setSelected(uid in selected_uids)
                self.tree.verticalScrollBar().setValue(vertical)
                self.tree.horizontalScrollBar().setValue(horizontal)
            self._update_button_states()

    def _on_new(self) -> None:
        if not self._is_interactive:
            return
        if self._pending_new_item is not None:
            self._start_edit_item(self._pending_new_item)
            return
        selected = self._valid_selected_items()
        self._pending_new_prev_uid = (
            str(selected[0].data(0, self._UID_ROLE)) if len(selected) == 1 else None
        )
        self.edit_find.clear()
        item = QtWidgets.QTreeWidgetItem([""])
        set_tree_item_row_height(item, self.tree.columnCount())
        item.setFlags(
            QtCore.Qt.ItemFlag.ItemIsEnabled
            | QtCore.Qt.ItemFlag.ItemIsSelectable
            | QtCore.Qt.ItemFlag.ItemIsEditable
        )
        self._pending_new_item = item
        self.tree.addTopLevelItem(item)
        self._connect_pending_new_editor_signal()
        self._start_edit_item(item)

    def _start_edit_item(self, item: QtWidgets.QTreeWidgetItem) -> None:
        self.tree.setCurrentItem(item)
        self.tree.editItem(item, 0)
        editor = self.tree.viewport().focusWidget()
        if isinstance(editor, QtWidgets.QLineEdit):
            editor.selectAll()

    def _connect_pending_new_editor_signal(self) -> None:
        if self._pending_new_editor_connected:
            return
        delegate = self.tree.itemDelegate()
        delegate.closeEditor.connect(self._on_editor_closed)
        self._pending_new_editor_connected = True

    def _disconnect_pending_new_editor_signal(self) -> None:
        if not self._pending_new_editor_connected:
            return
        self._pending_new_editor_connected = False
        delegate = self.tree.itemDelegate()
        delegate.closeEditor.disconnect(self._on_editor_closed)

    def _on_editor_closed(self, _editor=None, _hint=None) -> None:
        if self._pending_new_item is None:
            return
        self._remove_pending_new_item()

    def _remove_pending_new_item(self) -> None:
        item = self._pending_new_item
        prev_uid = self._pending_new_prev_uid
        self._disconnect_pending_new_editor_signal()
        self._pending_new_item = None
        self._pending_new_prev_uid = None
        if item is not None:
            row = self.tree.indexOfTopLevelItem(item)
            if row >= 0:
                self.tree.takeTopLevelItem(row)
        if prev_uid:
            self._select_matching_item(prev_uid, "")
        self._update_button_states()

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        if self._building or column != 0:
            return
        if not self._is_interactive:
            self._revert_non_interactive_item_change(item)
            return
        if item is self._pending_new_item:
            self._commit_new_item(item)
            return
        self._rename_existing_item(item)

    def _revert_non_interactive_item_change(
        self, item: QtWidgets.QTreeWidgetItem
    ) -> None:
        if item is self._pending_new_item:
            self._remove_pending_new_item()
            return
        raw_uid = item.data(0, self._UID_ROLE)
        original = self._name_by_uid(str(raw_uid)) if raw_uid is not None else None
        if original is not None and item.text(0) != original:
            self._set_item_text(item, original)

    def _rename_existing_item(self, item: QtWidgets.QTreeWidgetItem) -> None:
        raw_uid = item.data(0, self._UID_ROLE)
        if raw_uid is None:
            return
        uid = str(raw_uid)
        original = self._name_by_uid(uid)
        if original is None:
            return
        new_name = item.text(0).strip()
        if not new_name:
            self._set_item_text(item, original)
            return
        if new_name == original:
            return
        existing = self._find_uid_by_name(new_name)
        if existing and existing != uid:
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_DUPLICATE_CONDITION_TYPE,
                CONDITION_TYPES_DIALOG_MESSAGE_CONDITION_TYPE_ALREADY_EXISTS.format(
                    name=new_name
                ),
                validation=True,
            )
            self._set_item_text(item, original)
            return
        self._save_renamed_item(item, uid, original, new_name)

    def _save_renamed_item(
        self,
        item: QtWidgets.QTreeWidgetItem,
        uid: str,
        original: str,
        new_name: str,
    ) -> None:
        changes = {
            "new": [],
            "updated": [{"uid": uid, "name": new_name}],
            "deleted_uids": [],
        }
        if self._save_async_fn is not None:
            self._run_async_save(
                changes,
                lambda _mapping: self._reload_items(select_uid=uid),
                lambda: self._set_item_text(item, original),
            )
            return
        try:
            result = self._save_fn(changes)
        except NameChangedError as error:
            tell_changed_name(self, CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES, error)
            self._reload_items(select_uid=uid)
            return
        except Exception as exc:
            self._set_item_text(item, original)
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                user_error_message(
                    exc, CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_RENAME_CONDITION_TYPE
                ),
                exc,
            )
            self._close_if_uncertain(exc)
            return
        if not save_result_succeeded(result):
            self._set_item_text(item, original)
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_RENAME_CONDITION_TYPE,
            )
            return
        self._reload_items(select_uid=uid)

    def _commit_new_item(self, item: QtWidgets.QTreeWidgetItem) -> None:
        name = item.text(0).strip()
        if not name:
            return
        existing = self._find_uid_by_name(name)
        if existing:
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_DUPLICATE_CONDITION_TYPE,
                CONDITION_TYPES_DIALOG_MESSAGE_CONDITION_TYPE_ALREADY_EXISTS.format(
                    name=name
                ),
                validation=True,
            )
            return
        if self._save_async_fn is not None:
            temp_uid = "new_condition_type"
            previous_uid = self._pending_new_prev_uid
            self._disconnect_pending_new_editor_signal()
            self._pending_new_item = None
            self._pending_new_prev_uid = None

            def created(mapping) -> None:
                new_uid = (mapping or {}).get(temp_uid)
                self._reload_items(select_uid=new_uid, select_name=name)

            def failed() -> None:
                row = self.tree.indexOfTopLevelItem(item)
                if row >= 0:
                    self.tree.takeTopLevelItem(row)
                if previous_uid:
                    self._select_matching_item(previous_uid, "")
                self._update_button_states()

            self._run_async_save(
                {
                    "new": [{"uid": temp_uid, "name": name}],
                    "updated": [],
                    "deleted_uids": [],
                },
                created,
                failed,
            )
            return
        if self.create_condition_type(name):
            self._disconnect_pending_new_editor_signal()
            self._pending_new_item = None
            self._pending_new_prev_uid = None

    def create_condition_type(self, name: str) -> bool:
        temp_uid = "new_condition_type"
        try:
            result = self._save_fn(
                {
                    "new": [{"uid": temp_uid, "name": name}],
                    "updated": [],
                    "deleted_uids": [],
                }
            )
        except Exception as exc:
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                user_error_message(
                    exc, CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE
                ),
                exc,
            )
            self._close_if_uncertain(exc)
            return False
        new_uid = (result or {}).get(temp_uid)
        if not new_uid:
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE,
            )
            return False
        self._reload_items(select_uid=new_uid, select_name=name)
        return True

    def _find_uid_by_name(self, name: str) -> str | None:
        target = name.strip().lower()
        return next(
            (item.uid for item in self._items if item.name.strip().lower() == target),
            None,
        )

    def _name_by_uid(self, uid: str) -> str | None:
        return next((item.name for item in self._items if item.uid == uid), None)

    def _valid_selected_items(self) -> list[QtWidgets.QTreeWidgetItem]:
        return [
            item
            for item in self.tree.selectedItems()
            if not item.isHidden()
            and item.data(0, self._UID_ROLE) is not None
            and self._name_by_uid(str(item.data(0, self._UID_ROLE))) is not None
        ]

    def _set_item_text(self, item: QtWidgets.QTreeWidgetItem, text: str) -> None:
        self._building = True
        item.setText(0, text)
        self._building = False

    def _on_delete(self) -> None:
        if not self._is_interactive:
            return
        selected = self._valid_selected_items()
        if not selected:
            return
        pairs = [(item.text(0), str(item.data(0, self._UID_ROLE))) for item in selected]
        selected_uids = [uid for _, uid in pairs]
        try:
            blocked_uids = self._blocked_delete_uids(selected_uids)
        except Exception as exc:
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                PROJECT_WRITE_SERVICE_MESSAGE_FAILED_TO_VALIDATE_CONDITION_TYPE_DELETION,
                exc,
            )
            return
        to_delete = confirm_multi_delete(
            self,
            CONDITION_TYPES_DIALOG_TITLE_DELETE_CONDITION_TYPE,
            pairs,
            blocked_uids,
            used_by=BULK_WRITE_HELPERS_LABEL_CONDITIONS,
        )
        if to_delete is None:
            return
        deleted_uids = [uid for _, uid in to_delete]
        if self._save_async_fn is not None:

            def deleted(_mapping) -> None:
                self._reload_items()

            self._run_async_save(
                {"new": [], "updated": [], "deleted_uids": deleted_uids},
                deleted,
            )
            return
        try:
            result = self._delete_condition_types(deleted_uids)
        except Exception as exc:
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                user_error_message(
                    exc, CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE
                ),
                exc,
            )
            self._close_if_uncertain(exc)
            return
        if not save_result_succeeded(result):
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE,
            )
            return
        self._reload_items()

    def _blocked_delete_uids(self, uids: list[str]) -> set[str]:
        if self._blocked_delete_uids_fn is None:
            return set()
        return {str(uid) for uid in self._blocked_delete_uids_fn(uids)}

    def _delete_condition_types(self, uids: list[str]):
        if self._delete_fn is not None:
            return self._delete_fn(uids)
        return self._save_fn({"new": [], "updated": [], "deleted_uids": uids})

    def _on_select(self) -> None:
        if not self._is_interactive:
            return
        selected = self._valid_selected_items()
        if len(selected) != 1:
            return
        item = selected[0]
        self._selected_name = item.text(0)
        self._selected_uid = str(item.data(0, self._UID_ROLE))
        self.accept()

    def _on_accept_clicked(self) -> None:
        if self._menu_mode:
            self.accept()
        else:
            self._on_select()

    def _update_button_states(self) -> None:
        if not self._is_interactive:
            self.btn_select.setEnabled(False)
            self.btn_new.setEnabled(False)
            self.btn_delete.setEnabled(False)
            return
        selected = self._valid_selected_items()
        self.btn_select.setEnabled(self._menu_mode or len(selected) == 1)
        self.btn_new.setEnabled(True)
        self.btn_delete.setEnabled(bool(selected))

    def set_interactive(self, enabled: bool) -> None:
        self._interactive_requested = bool(enabled)
        self._apply_interactivity()

    def _apply_interactivity(self) -> None:
        self._is_interactive = (
            self._interactive_requested
            and self._has_license
            and not self._operation_pending
        )
        self._set_controls_interactive(self._is_interactive)

    def _run_async_save(self, changes: dict, on_success, on_failure=None) -> None:
        if self._operation_pending:
            return
        self._operation_pending = True
        self._apply_interactivity()

        def completed(success: bool, mapping=None) -> None:
            if not isValid(self):
                return
            self._operation_pending = False
            self._apply_interactivity()
            if success:
                on_success(mapping if isinstance(mapping, dict) else {})
            elif on_failure is not None:
                on_failure()

        try:
            started = self._save_async_fn(changes, completed)
        except Exception as exc:
            self._operation_pending = False
            self._apply_interactivity()
            if on_failure is not None:
                on_failure()
            show_warning(
                self,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                user_failure_message(
                    exc, MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE
                ),
                exc,
            )
            return
        if not started:
            self._operation_pending = False
            self._apply_interactivity()
            if on_failure is not None:
                on_failure()

    def _set_controls_interactive(self, enabled: bool) -> None:
        if not enabled and self._pending_new_item is not None:
            self._remove_pending_new_item()
        self.tree.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
            if enabled
            else QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            flags = item.flags()
            if enabled:
                flags |= QtCore.Qt.ItemFlag.ItemIsEditable
            else:
                flags &= ~QtCore.Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
        self.btn_new.setEnabled(enabled)
        self._update_button_states()

    def selected_name(self) -> str:
        return self._selected_name

    def selected_uid(self) -> str:
        return self._selected_uid

    def closing_failure(self) -> Exception | None:
        return self._closing_failure

    def _close_if_uncertain(self, failure: Exception) -> None:
        if is_uncertain_save(failure):
            self._closing_failure = failure
            self.reject()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._window_state.apply_show_state()

    def closeEvent(self, event) -> None:
        if self._operation_pending:
            event.ignore()
            return
        super().closeEvent(event)

    def done(self, result: int) -> None:
        if self._operation_pending:
            return
        super().done(result)

    def cleanup(self) -> None:
        self._disconnect_pending_new_editor_signal()
        self.icon_provider = None
        self._save_fn = None
        self._save_async_fn = None
        self._blocked_delete_uids_fn = None
        self._delete_fn = None
        self._reload_fn = None
        self._items.clear()
