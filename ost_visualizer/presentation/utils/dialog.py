from collections.abc import Callable
from typing import Any, TypedDict, Unpack

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ...application.dtos.write_reload_result import WriteReloadResult
from ...domain.entities.identity_refs import UsedItems
from ..config import COMPACT_SPACING, RELAXED_MARGINS, RELAXED_SPACING
from ..texts import (
    EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
    EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
    UTILS_DIALOG_BUTTON_CANCEL,
    UTILS_DIALOG_BUTTON_DELETE,
    UTILS_DIALOG_BUTTON_NEW,
    UTILS_DIALOG_BUTTON_SELECT,
    UTILS_DIALOG_LABEL_FIND,
    UTILS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_USAGE,
    UTILS_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
    UTILS_DIALOG_TITLE_DELETE_ITEM,
)
from .condition_tree_style import apply_tree_indentation
from .keyword_options import reject_unknown_options
from .messagebox import (
    confirm_multi_delete,
    confirm_save_discard_cancel,
    save_failure_message,
    show_warning,
)
from .uncertain_save import is_uncertain_save


def authoritative_save_is_current(
    previous, current, submitted, uid_map, changed_uids=()
) -> bool:
    for uid, intended in submitted.items():
        current_uid = str(uid_map.get(uid, uid))
        value = current.get(current_uid)
        if (
            uid in changed_uids
            or current_uid in changed_uids
            or value != previous.get(uid)
        ) and value != intended:
            return False
    return True


def closed_by_cancel_key(dialog: QtWidgets.QDialog, event) -> bool:
    if not event.matches(QtGui.QKeySequence.StandardKey.Cancel):
        return False
    dialog.close()
    return True


def close_without_unsaved_changes(
    dialog: QtWidgets.QDialog, ok_button: QtWidgets.QPushButton, event
) -> bool:
    event.ignore()
    reply = confirm_save_discard_cancel(
        dialog,
        EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
        EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
    )
    if reply is None or not isValid(dialog) or not dialog.isVisible():
        return False
    if reply:
        ok_button.click()
        return False
    event.accept()
    return True


class ItemRecord(TypedDict):
    uid: str
    name: str
    is_new: bool


def _is_write_reload_result(result) -> bool:
    return isinstance(result, WriteReloadResult)


def save_result_succeeded(result) -> bool:
    if _is_write_reload_result(result):
        return bool(result.write_success)
    return result is not None and result is not False


def save_result_mapping(result) -> dict[str, Any]:
    if _is_write_reload_result(result):
        return result.value if isinstance(result.value, dict) else {}
    return result if isinstance(result, dict) else {}


def save_result_refresh_failed(result) -> bool:
    return _is_write_reload_result(result) and result.refresh_failed


class BaseListDialog(QtWidgets.QDialog):
    _UID_ROLE = QtCore.Qt.ItemDataRole.UserRole

    def __init__(
        self,
        icon_provider,
        parent: QtWidgets.QWidget | None = None,
        save_fn: Callable | None = None,
        save_async_fn: Callable | None = None,
    ) -> None:
        super().__init__(parent)
        self.icon_provider = icon_provider
        self._save_fn = save_fn
        self._save_async_fn = save_async_fn
        self._operation_pending = False
        self._save_done: bool = False
        self._new_counter: int = 0

    def _setup_window(self, title: str) -> None:
        self.setWindowTitle(title)
        self.setModal(True)
        self.icon_provider.set_window_icon(self)

    def _save_pending(self) -> bool:
        return True

    def done(self, result: int) -> None:
        if self._operation_pending:
            return
        if (
            result == QtWidgets.QDialog.DialogCode.Accepted
            and self._save_pending() is False
        ):
            return
        super().done(result)

    def closeEvent(self, event) -> None:
        if self._operation_pending:
            event.ignore()
            return
        self.setFocus()
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._window_state.apply_show_state()

    def cleanup(self) -> None:
        self.icon_provider = None
        self._save_fn = None
        self._save_async_fn = None
        self._on_cleanup()

    def _on_cleanup(self) -> None:
        pass


class BasePickerDialogOptions(TypedDict, total=False):
    accept_button_text: str
    show_cancel_button: bool
    accept_requires_selection: bool
    used_uids_fn: Callable | None


class BasePickerDialog(BaseListDialog):
    _window_title: str = ""
    _button_width: int = 90
    _uid_col: int = 0
    _name_col: int = 0
    _edit_col: int = 0
    _delete_confirm_title: str = UTILS_DIALOG_TITLE_DELETE_ITEM
    _used_by: str = ""

    def __init__(
        self,
        icon_provider,
        parent: QtWidgets.QWidget | None = None,
        items: list[ItemRecord] | None = None,
        selected_uid: str = "",
        used_uids: set[str] | None = None,
        initial_name: str | None = None,
        save_fn: Callable | None = None,
        save_async_fn: Callable | None = None,
        **options: Unpack[BasePickerDialogOptions],
    ) -> None:
        reject_unknown_options(
            "BasePickerDialog.__init__", options, BasePickerDialogOptions
        )
        super().__init__(icon_provider, parent, save_fn, save_async_fn)
        self._items: list[ItemRecord] = list(items or [])
        self._selected_uid: str | None = selected_uid or None
        self._interactive_requested: bool = True
        self._interactive: bool = True
        self._used_uids: set[str] = UsedItems.of(used_uids or ())
        self._used_uids_fn = options.get("used_uids_fn")
        self._persisted_deleted_uids: set[str] = set()
        self._accept_button_text = options.get(
            "accept_button_text", UTILS_DIALOG_BUTTON_SELECT
        )
        self._show_cancel_button = options.get("show_cancel_button", True)
        self._accept_requires_selection = options.get("accept_requires_selection", True)
        self._setup_ui()
        self._populate()
        if initial_name:
            self._on_new_with_name(initial_name)

    def cleanup(self) -> None:
        self._used_uids_fn = None
        super().cleanup()

    def _setup_ui(self) -> None:
        self._setup_window(self._window_title)
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(*RELAXED_MARGINS)
        main_layout.setSpacing(RELAXED_SPACING)
        find_row = QtWidgets.QHBoxLayout()
        find_row.setSpacing(COMPACT_SPACING)
        find_row.addWidget(QtWidgets.QLabel(UTILS_DIALOG_LABEL_FIND))
        self.edit_find = QtWidgets.QLineEdit()
        self.edit_find.textChanged.connect(self._on_find_changed)
        find_row.addWidget(self.edit_find, 1)
        main_layout.addLayout(find_row)
        content_row = QtWidgets.QHBoxLayout()
        content_row.setSpacing(RELAXED_SPACING)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setRootIsDecorated(False)
        apply_tree_indentation(self.tree)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tree.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tree.itemSelectionChanged.connect(self._update_button_states)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.tree.itemChanged.connect(self._on_tree_item_changed)
        self._configure_tree()
        content_row.addWidget(self.tree, 1)
        btn_layout = QtWidgets.QVBoxLayout()
        btn_layout.setSpacing(COMPACT_SPACING)
        self.btn_select = QtWidgets.QPushButton(self._accept_button_text)
        self.btn_select.setFixedWidth(self._button_width)
        self.btn_select.setDefault(True)
        self.btn_select.setEnabled(False)
        self.btn_select.clicked.connect(self._on_accept_clicked)
        btn_layout.addWidget(self.btn_select)
        self.btn_cancel = None
        if self._show_cancel_button:
            self.btn_cancel = QtWidgets.QPushButton(UTILS_DIALOG_BUTTON_CANCEL)
            self.btn_cancel.setFixedWidth(self._button_width)
            self.btn_cancel.clicked.connect(self.reject)
            btn_layout.addWidget(self.btn_cancel)
        btn_layout.addSpacing(RELAXED_SPACING)
        self.btn_new = QtWidgets.QPushButton(UTILS_DIALOG_BUTTON_NEW)
        self.btn_new.setFixedWidth(self._button_width)
        self.btn_new.clicked.connect(self._on_new)
        btn_layout.addWidget(self.btn_new)
        self.btn_delete = QtWidgets.QPushButton(UTILS_DIALOG_BUTTON_DELETE)
        self.btn_delete.setFixedWidth(self._button_width)
        self.btn_delete.setEnabled(False)
        self.btn_delete.clicked.connect(self._on_delete)
        btn_layout.addWidget(self.btn_delete)
        self._build_extra_buttons(btn_layout)
        btn_layout.addStretch()
        content_row.addLayout(btn_layout)
        main_layout.addLayout(content_row, 1)

    def _configure_tree(self) -> None:
        pass

    def _build_extra_buttons(self, layout: QtWidgets.QVBoxLayout) -> None:
        pass

    def _populate(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        for record in self._items:
            self._add_tree_item(record)
        self.tree.blockSignals(False)
        if self._selected_uid:
            for i in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(i)
                if item.data(self._uid_col, self._UID_ROLE) == self._selected_uid:
                    self.tree.setCurrentItem(item)
                    break
        self._update_button_states()

    def _add_tree_item(self, record: ItemRecord) -> QtWidgets.QTreeWidgetItem:
        raise NotImplementedError

    def _make_new_record(self, uid: str, name: str) -> ItemRecord:
        raise NotImplementedError

    def _on_find_changed(self, text: str) -> None:
        text_lower = text.lower()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            item.setHidden(
                bool(text_lower) and text_lower not in item.text(self._name_col).lower()
            )
        self._update_button_states()

    def _on_select(self) -> None:
        visible_selected = [
            item for item in self.tree.selectedItems() if not item.isHidden()
        ]
        if len(visible_selected) == 1:
            self._selected_uid = visible_selected[0].data(self._uid_col, self._UID_ROLE)
        self.accept()

    def _on_accept_clicked(self) -> None:
        if self._accept_requires_selection:
            self._on_select()
        else:
            self.accept()

    def _on_new(self) -> None:
        item = self._on_new_with_name("")
        if item:
            self.tree.editItem(item, self._edit_col)

    def _on_new_with_name(self, name: str) -> QtWidgets.QTreeWidgetItem | None:
        uid = f"new_{self._new_counter}"
        self._new_counter += 1
        record = self._make_new_record(uid, name)
        self._items.append(record)
        self.tree.blockSignals(True)
        item = self._add_tree_item(record)
        self.tree.blockSignals(False)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        self._update_button_states()
        return item

    def _on_delete(self) -> None:
        selected = [i for i in self.tree.selectedItems() if not i.isHidden()]
        if not selected:
            return
        pairs = [
            (item.text(self._name_col), item.data(self._uid_col, self._UID_ROLE))
            for item in selected
        ]
        if self._used_uids_fn is not None:
            try:
                self._used_uids = UsedItems.of(self._used_uids_fn())
            except Exception as exc:
                show_warning(
                    self,
                    self._delete_confirm_title,
                    UTILS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_USAGE,
                    exc,
                )
                return
        to_delete = confirm_multi_delete(
            self,
            self._delete_confirm_title,
            pairs,
            self._used_uids,
            used_by=self._used_by,
        )
        if to_delete is None:
            return
        to_delete_uids = {uid for _, uid in to_delete}
        real_deleted = [
            uid
            for item in selected
            if (uid := item.data(self._uid_col, self._UID_ROLE)) in to_delete_uids
            and not str(uid).startswith("new_")
        ]

        def deleted(_mapping=None) -> None:
            self._persisted_deleted_uids.update(str(uid) for uid in real_deleted)
            self._remove_selected_items(selected, to_delete_uids)

        if real_deleted and self._save_async_fn:
            self._run_async_save(
                {"new": [], "updated": [], "deleted_uids": real_deleted},
                deleted,
            )
            return
        if real_deleted and self._save_fn:
            result = self._save_now(
                {"new": [], "updated": [], "deleted_uids": real_deleted}
            )
            if not save_result_succeeded(result):
                return
            deleted()
            return
        self._remove_selected_items(selected, to_delete_uids)

    @property
    def persisted_deleted_uids(self) -> frozenset[str]:
        return frozenset(self._persisted_deleted_uids)

    def _remove_selected_items(self, selected, to_delete_uids) -> None:
        for item in selected:
            uid = item.data(self._uid_col, self._UID_ROLE)
            if uid not in to_delete_uids:
                continue
            self._items = [r for r in self._items if r["uid"] != uid]
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
        self._update_button_states()

    def _on_item_double_clicked(
        self, item: QtWidgets.QTreeWidgetItem, column: int
    ) -> None:
        if self._interactive and column == self._edit_col:
            self.tree.editItem(item, self._edit_col)

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        pass

    def _on_tree_item_changed(
        self, item: QtWidgets.QTreeWidgetItem, column: int
    ) -> None:
        self._on_item_changed(item, column)
        if column == self._name_col:
            self._on_find_changed(self.edit_find.text())

    def _update_button_states(self) -> None:
        if not self._interactive:
            return
        visible_selected = [i for i in self.tree.selectedItems() if not i.isHidden()]
        single = len(visible_selected) == 1
        has_any = len(visible_selected) > 0
        self.btn_select.setEnabled(single or not self._accept_requires_selection)
        self.btn_delete.setEnabled(has_any)
        self._update_extra_button_states(visible_selected)

    def _update_extra_button_states(
        self, visible_selected: list[QtWidgets.QTreeWidgetItem]
    ) -> None:
        pass

    def set_interactive(self, enabled: bool) -> None:
        self._interactive_requested = enabled
        self._apply_interactivity()

    def _apply_interactivity(self) -> None:
        enabled = self._interactive_requested and not self._operation_pending
        self._interactive = enabled
        self.btn_new.setEnabled(enabled)
        if enabled:
            self._update_button_states()
        else:
            self.btn_select.setEnabled(False)
            self.btn_delete.setEnabled(False)
        self._set_extra_interactive(enabled)

    def _set_extra_interactive(self, enabled: bool) -> None:
        pass

    def _save_pending(self) -> bool:
        if self._save_async_fn:
            return True
        if not self._save_fn or self._save_done:
            return True
        self._pre_save()
        save_items = [r for r in self._items if not r["is_new"] or r["name"].strip()]
        new_items = [r for r in save_items if r["is_new"]]
        updated = [r for r in save_items if not r["is_new"]]
        if new_items or updated:
            result = self._save_now(
                {"new": new_items, "updated": updated, "deleted_uids": []}
            )
            if not save_result_succeeded(result):
                return False
            self._items = save_items
            self._post_save(save_result_mapping(result))
        else:
            self._items = save_items
        self._save_done = True
        return True

    def _save_now(self, changes: dict):
        try:
            return self._save_fn(changes)
        except Exception as exc:
            show_warning(self, self._window_title, save_failure_message(exc), exc)
            if is_uncertain_save(exc):
                self.reject()
            return None

    def _pre_save(self) -> None:
        pass

    def _post_save(self, result: dict[str, Any]) -> None:
        for record in self._items:
            old_uid = str(record["uid"])
            if old_uid in result:
                record["uid"] = str(result[old_uid])
                record["is_new"] = False
        selected_uid = str(self._selected_uid or "")
        if selected_uid in result:
            self._selected_uid = str(result[selected_uid])

    def _capture_async_save_state(self, changes):
        return None

    def _async_save_state_is_current(self, state, mapping) -> bool:
        return True

    def _run_async_save(self, changes: dict, on_success) -> None:
        if self._operation_pending or self._save_async_fn is None:
            return
        save_state = self._capture_async_save_state(changes)
        self._operation_pending = True
        self._apply_interactivity()

        def completed(success: bool, mapping=None) -> None:
            if not isValid(self) or self._save_async_fn is None:
                return
            self._operation_pending = False
            self._apply_interactivity()
            if success:
                uid_map = mapping if isinstance(mapping, dict) else {}
                if not self._async_save_state_is_current(save_state, uid_map):
                    show_warning(
                        self,
                        self._window_title,
                        UTILS_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
                    )
                    return
                on_success(uid_map)

        try:
            started = self._save_async_fn(changes, completed)
        except Exception:
            self._operation_pending = False
            self._apply_interactivity()
            raise
        if not started:
            self._operation_pending = False
            self._apply_interactivity()

    def done(self, result: int) -> None:
        if self._operation_pending:
            return
        if (
            result == QtWidgets.QDialog.DialogCode.Accepted
            and self._save_async_fn is not None
            and not self._save_done
        ):
            self._pre_save()
            save_items = [
                record
                for record in self._items
                if not record["is_new"] or record["name"].strip()
            ]
            new_items = [record for record in save_items if record["is_new"]]
            updated = [record for record in save_items if not record["is_new"]]
            if new_items or updated:
                self._run_async_save(
                    {"new": new_items, "updated": updated, "deleted_uids": []},
                    lambda mapping: self._complete_async_accept(result, mapping),
                )
                return
            self._items = save_items
            self._save_done = True
        super().done(result)

    def _complete_async_accept(self, result: int, mapping: dict[str, Any]) -> None:
        self._items = [r for r in self._items if not r["is_new"] or r["name"].strip()]
        self._post_save(mapping)
        self._save_done = True
        super().done(result)

    def get_result(self) -> dict[str, Any]:
        return {"selected_uid": self._selected_uid}

    def _on_cleanup(self) -> None:
        self._items.clear()
        self._persisted_deleted_uids.clear()

    def closeEvent(self, event) -> None:
        self.setFocus()
        super().closeEvent(event)
