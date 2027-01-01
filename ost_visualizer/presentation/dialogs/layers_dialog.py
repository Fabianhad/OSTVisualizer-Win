from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.dtos.name_changed_error import NameChangedError
from ...application.dtos.write_reload_result import WriteReloadResult
from ...application.utils.user_text import user_error_message
from ...domain.entities.identity_refs import UsedItems
from ...domain.entities.layer import (
    BidLayer,
    is_comments_layer_name,
    is_locked_built_in_default_layer,
    is_shared_template_layer,
)
from ...domain.services.file_error_reasons import user_failure_message
from ..config import (
    COMPACT_SPACING,
    LAYERS_BUTTON_WIDTH,
    LAYERS_WINDOW_HEIGHT,
    LAYERS_WINDOW_WIDTH,
    NO_MARGINS,
    RELAXED_MARGINS,
    RELAXED_SPACING,
)
from ..texts import (
    LAYERS_DIALOG_HEADER_LAYER,
    LAYERS_DIALOG_HEADER_SHOW,
    LAYERS_DIALOG_LABEL_CANCEL,
    LAYERS_DIALOG_LABEL_CHECK_ALL,
    LAYERS_DIALOG_LABEL_DELETE,
    LAYERS_DIALOG_LABEL_MOVE_DOWN,
    LAYERS_DIALOG_LABEL_MOVE_UP,
    LAYERS_DIALOG_LABEL_NEW,
    LAYERS_DIALOG_LABEL_OK,
    LAYERS_DIALOG_LABEL_SELECT,
    LAYERS_DIALOG_LABEL_UNCHECK_ALL,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_CREATE_LAYER,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_DELETE_LAYER,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_RENAME_LAYER,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_UPDATE_LAYER_VISIBILITY,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_LAYER_USAGE,
    LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS,
    LAYERS_DIALOG_MESSAGE_LAYER_IS_NO_LONGER_AVAILABLE,
    LAYERS_DIALOG_MESSAGE_LAYERS_WERE_DELETED_BUT_THE_REFRESH,
    LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE,
    LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE,
    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
    LAYERS_DIALOG_TITLE_DELETE_LAYER,
    LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
    LAYERS_DIALOG_TITLE_LAYER_UPDATE,
    LAYERS_DIALOG_TITLE_LAYER_VISIBILITY,
    LAYERS_DIALOG_TITLE_LAYERS,
    LAYERS_DIALOG_TITLE_MOVE_LAYER,
    LAYERS_DIALOG_TITLE_NEW_LAYER,
    LAYERS_DIALOG_TITLE_RENAME_LAYER,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
)
from ..utils.changed_name import tell_changed_name
from ..utils.condition_tree_style import apply_tree_indentation
from ..utils.messagebox import confirm_all_or_nothing_delete, show_warning
from ..utils.persistent_header import PersistentHeaderController
from ..utils.tree_widget import set_tree_item_row_height
from ..utils.uncertain_save import (
    is_uncertain_save,
    save_failure_message,
    told_as_not_read_again,
)
from ..utils.windows import PersistentDialogWindowState

_LAYER_NAME_COLUMN = 2


_DIALOG_WINDOW_STATE_KEY = "layers"


class LayersDialogMode(Enum):
    SELECT = "select"
    DEFAULT_LAYERS = "default_layers"


@dataclass(frozen=True)
class LayersDialogCallbacks:
    reload_fn: Callable[[], list[BidLayer]] | None = None
    insert_fn: Callable[[str, int], str | None] | None = None
    delete_many_fn: Callable[[list[str]], object] | None = None
    update_show_fn: Callable[[str, bool], bool] | None = None
    update_all_show_fn: Callable[[bool], bool] | None = None
    update_name_fn: Callable[[str, str], bool] | None = None
    move_fn: Callable[[str, str], bool] | None = None
    insert_async_fn: object = None
    delete_many_async_fn: object = None
    update_name_async_fn: object = None
    move_async_fn: object = None
    update_show_async_fn: object = None
    update_all_show_async_fn: object = None


_NO_CALLBACKS = LayersDialogCallbacks()


class LayersDialog(QtWidgets.QDialog):
    _UID_ROLE = QtCore.Qt.ItemDataRole.UserRole

    def __init__(
        self,
        icon_provider,
        workspace_state_model,
        parent: QtWidgets.QWidget | None = None,
        *,
        layers: list[BidLayer] | None = None,
        current_name: str = "",
        used_uids: set[str] | None = None,
        has_license: bool = True,
        mode: LayersDialogMode = LayersDialogMode.SELECT,
        used_uids_fn: Callable[[], set[str]] | None = None,
        callbacks: LayersDialogCallbacks = _NO_CALLBACKS,
    ) -> None:
        super().__init__(parent)
        self.icon_provider = icon_provider
        self._mode = mode
        self._layers = self._filter_layers_for_mode(list(layers or []))
        self._used_uids = UsedItems.of(used_uids or ())
        self._used_uids_fn = used_uids_fn
        self._reload_fn = callbacks.reload_fn
        self._insert_fn = callbacks.insert_fn
        self._delete_many_fn = callbacks.delete_many_fn
        self._update_show_fn = callbacks.update_show_fn
        self._update_all_show_fn = callbacks.update_all_show_fn
        self._update_name_fn = callbacks.update_name_fn
        self._move_fn = callbacks.move_fn
        self._insert_async_fn = callbacks.insert_async_fn
        self._delete_many_async_fn = callbacks.delete_many_async_fn
        self._update_name_async_fn = callbacks.update_name_async_fn
        self._move_async_fn = callbacks.move_async_fn
        self._update_show_async_fn = callbacks.update_show_async_fn
        self._update_all_show_async_fn = callbacks.update_all_show_async_fn
        self._selected_name: str = ""
        self._selected_uid: str = ""
        self._has_license = has_license
        self._interactive_requested = has_license
        self._is_interactive = has_license
        self._operation_pending = False
        self._checkboxes: list[QtWidgets.QCheckBox] = []
        self._building = False
        self._pending_new_item: QtWidgets.QTreeWidgetItem | None = None
        self._pending_new_prev_uid: str | None = None
        self._pending_new_after_sequence: int = 0
        self._pending_new_editor_connected = False
        self._setup_ui()
        self._populate(select_name=current_name.strip())
        self._header_controller = PersistentHeaderController(
            self.tree,
            "layers_dialog",
            ("sequence", "visible", "layer"),
            workspace_state_model,
            sorting=False,
            movable=True,
            persisted_width_keys=("layer",),
        )
        self._window_state = PersistentDialogWindowState(
            self,
            workspace_state_model,
            _DIALOG_WINDOW_STATE_KEY,
            QtCore.QSize(LAYERS_WINDOW_WIDTH, LAYERS_WINDOW_HEIGHT),
        )

    def _filter_layers_for_mode(self, layers: list[BidLayer]) -> list[BidLayer]:
        if self._mode == LayersDialogMode.DEFAULT_LAYERS:
            return [layer for layer in layers if layer.is_template]
        return layers

    def _setup_ui(self) -> None:
        self.setWindowTitle(LAYERS_DIALOG_TITLE_LAYERS)
        self.setModal(True)
        self.icon_provider.set_window_icon(self)
        main_layout = QtWidgets.QHBoxLayout(self)
        main_layout.setContentsMargins(*RELAXED_MARGINS)
        main_layout.setSpacing(RELAXED_SPACING)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(
            ["", LAYERS_DIALOG_HEADER_SHOW, LAYERS_DIALOG_HEADER_LAYER]
        )
        self.tree.setRootIsDecorated(False)
        apply_tree_indentation(self.tree)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tree.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.tree.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
            if self._is_interactive
            else QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        header = self.tree.header()
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.resizeSection(2, 260)
        header.resizeSection(0, 36)
        header.resizeSection(1, 58)
        self.tree.itemSelectionChanged.connect(self._update_button_states)
        self.tree.itemChanged.connect(self._on_item_changed)
        main_layout.addWidget(self.tree, 1)
        btn_layout = QtWidgets.QVBoxLayout()
        btn_layout.setSpacing(COMPACT_SPACING)
        if self._mode == LayersDialogMode.DEFAULT_LAYERS:
            self.btn_select = self._button(LAYERS_DIALOG_LABEL_OK, self.accept)
            self.btn_cancel = None
            self.btn_select.setEnabled(True)
            btn_layout.addWidget(self.btn_select)
        else:
            self.btn_select = self._button(LAYERS_DIALOG_LABEL_SELECT, self._on_select)
            self.btn_select.setEnabled(False)
            self.btn_cancel = self._button(LAYERS_DIALOG_LABEL_CANCEL, self.reject)
            btn_layout.addWidget(self.btn_select)
            btn_layout.addWidget(self.btn_cancel)
        btn_layout.addSpacing(RELAXED_SPACING)
        self.btn_check_all = self._button(
            LAYERS_DIALOG_LABEL_CHECK_ALL, self._check_all
        )
        btn_layout.addWidget(self.btn_check_all)
        self.btn_uncheck_all = self._button(
            LAYERS_DIALOG_LABEL_UNCHECK_ALL, self._uncheck_all
        )
        btn_layout.addWidget(self.btn_uncheck_all)
        btn_layout.addSpacing(RELAXED_SPACING)
        self.btn_new = self._button(LAYERS_DIALOG_LABEL_NEW, self._on_new)
        btn_layout.addWidget(self.btn_new)
        self.btn_delete = self._button(LAYERS_DIALOG_LABEL_DELETE, self._on_delete)
        self.btn_delete.setEnabled(False)
        btn_layout.addWidget(self.btn_delete)
        btn_layout.addSpacing(RELAXED_SPACING)
        self.btn_move_up = self._button(
            LAYERS_DIALOG_LABEL_MOVE_UP, self._move_selected_up
        )
        self.btn_move_up.setEnabled(False)
        btn_layout.addWidget(self.btn_move_up)
        self.btn_move_down = self._button(
            LAYERS_DIALOG_LABEL_MOVE_DOWN, self._move_selected_down
        )
        self.btn_move_down.setEnabled(False)
        btn_layout.addWidget(self.btn_move_down)
        btn_layout.addStretch()
        main_layout.addLayout(btn_layout)

    def _check_all(self, *_args) -> None:
        self._set_all_show(True)

    def _uncheck_all(self, *_args) -> None:
        self._set_all_show(False)

    def _move_selected_up(self, *_args) -> None:
        self._move_selected(-1)

    def _move_selected_down(self, *_args) -> None:
        self._move_selected(1)

    def _button(self, text: str, slot) -> QtWidgets.QPushButton:
        button = QtWidgets.QPushButton(text)
        button.setFixedWidth(LAYERS_BUTTON_WIDTH)
        button.clicked.connect(slot)
        return button

    def _populate(self, select_uid: str | None = None, select_name: str = "") -> None:
        self._building = True
        self.tree.clear()
        self._checkboxes.clear()
        wanted_name = select_name.strip().lower()
        restore_item = None
        for row, layer in enumerate(self._layers):
            item = QtWidgets.QTreeWidgetItem([str(row + 1), "", layer.name])
            set_tree_item_row_height(item, self.tree.columnCount())
            item.setData(0, self._UID_ROLE, layer.uid)
            item.setTextAlignment(0, QtCore.Qt.AlignmentFlag.AlignCenter)
            flags = (
                QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
            )
            if self._is_interactive and self._can_modify(layer):
                flags |= QtCore.Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
            self.tree.addTopLevelItem(item)
            checkbox = QtWidgets.QCheckBox()
            checkbox.setChecked(layer.show)
            checkbox.setEnabled(self._is_interactive)
            checkbox.clicked.connect(
                lambda checked, uid=layer.uid: self._on_show_changed(uid, checked)
            )
            container = QtWidgets.QWidget(self.tree)
            container_layout = QtWidgets.QHBoxLayout(container)
            container_layout.setContentsMargins(*NO_MARGINS)
            container_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            container_layout.addWidget(checkbox)
            self.tree.setItemWidget(item, 1, container)
            self._checkboxes.append(checkbox)
            if (select_uid and layer.uid == str(select_uid)) or (
                wanted_name and layer.name.strip().lower() == wanted_name
            ):
                restore_item = item
        if restore_item is not None:
            self.tree.setCurrentItem(restore_item)
            self.tree.scrollToItem(restore_item)
        self._building = False
        self._update_button_states()

    def _reload_items(
        self,
        select_uid: str | None = None,
        select_name: str = "",
        *,
        failure: BaseException | None = None,
    ) -> None:
        selected_uids = {
            item.data(0, self._UID_ROLE) for item in self.tree.selectedItems()
        }
        current = self.tree.currentItem()
        current_uid = current.data(0, self._UID_ROLE) if current is not None else None
        vertical = self.tree.verticalScrollBar().value()
        horizontal = self.tree.horizontalScrollBar().value()
        layers = self._reload_fn()
        if layers is None:
            if not told_as_not_read_again(failure):
                show_warning(
                    self,
                    LAYERS_DIALOG_TITLE_LAYERS,
                    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
                )
        else:
            self._layers = self._filter_layers_for_mode(list(layers))
        with QtCore.QSignalBlocker(self.tree):
            self._populate(select_uid, select_name)
            if select_uid is None and not select_name:
                for row in range(self.tree.topLevelItemCount()):
                    item = self.tree.topLevelItem(row)
                    uid = item.data(0, self._UID_ROLE)
                    if uid == current_uid:
                        self.tree.setCurrentItem(
                            item, 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
                        )
                    item.setSelected(uid in selected_uids)
                self.tree.verticalScrollBar().setValue(vertical)
                self.tree.horizontalScrollBar().setValue(horizontal)
        self._update_button_states()

    def _selected_items(self) -> list[QtWidgets.QTreeWidgetItem]:
        return self.tree.selectedItems()

    def _selected_layer(self) -> BidLayer | None:
        selected = self._selected_items()
        if len(selected) != 1:
            return None
        raw_uid = selected[0].data(0, self._UID_ROLE)
        if raw_uid is None:
            return None
        uid = str(raw_uid)
        return self._find_layer_by_uid(uid)

    def _selected_row(self) -> int:
        selected = self._selected_items()
        if len(selected) != 1:
            return -1
        return self.tree.indexOfTopLevelItem(selected[0])

    def _can_modify(self, layer: BidLayer | None) -> bool:
        if self._mode == LayersDialogMode.DEFAULT_LAYERS:
            return bool(layer and layer.is_template)
        return bool(layer and not layer.is_template and not layer.is_locked)

    def _can_delete(self, layer: BidLayer | None) -> bool:
        return self._can_modify(layer) and not is_locked_built_in_default_layer(layer)

    def _find_layer_by_name(self, name: str) -> BidLayer | None:
        target = name.strip().lower()
        return next(
            (layer for layer in self._layers if layer.name.strip().lower() == target),
            None,
        )

    def _find_layer_by_uid(self, uid: str) -> BidLayer | None:
        return next((layer for layer in self._layers if layer.uid == uid), None)

    def _max_sequence(self) -> int:
        if not self._layers:
            return 0
        return max(layer.sequence for layer in self._layers)

    def _on_select(self) -> None:
        selected = self._selected_layer()
        if not selected:
            return
        self._selected_name = selected.name
        self._selected_uid = selected.uid
        self.accept()

    def _on_new(self) -> None:
        if not self._is_interactive:
            return
        selected = self._selected_layer()
        if self._pending_new_item is not None:
            self._start_edit_item(self._pending_new_item)
            return
        self._pending_new_prev_uid = selected.uid if selected else None
        self._pending_new_after_sequence = (
            selected.sequence if selected else self._max_sequence()
        )
        item = QtWidgets.QTreeWidgetItem(["", "", ""])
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
        self.tree.editItem(item, 2)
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
        self._pending_new_after_sequence = 0
        if item is not None:
            row = self.tree.indexOfTopLevelItem(item)
            if row >= 0:
                self.tree.takeTopLevelItem(row)
        if prev_uid:
            self._populate(select_uid=prev_uid)
        else:
            self._update_button_states()

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        if self._building or column != _LAYER_NAME_COLUMN:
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
        layer = self._layer_for_item(item)
        if layer is not None and item.text(2) != layer.name:
            self._set_item_text(item, layer.name)

    def _rename_existing_item(self, item: QtWidgets.QTreeWidgetItem) -> None:
        layer = self._layer_for_item(item)
        if not self._can_modify(layer):
            return
        new_name = item.text(2).strip()
        if not new_name:
            self._set_item_text(item, layer.name)
            return
        if new_name == layer.name:
            return
        existing = self._find_layer_by_name(new_name)
        if is_comments_layer_name(new_name) or (existing and existing.uid != layer.uid):
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
                LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS.format(name=new_name),
                validation=True,
            )
            self._set_item_text(item, layer.name)
            return
        if self._update_name_async_fn is not None:
            self._run_async_operation(
                lambda completed: self._update_name_async_fn(
                    layer.uid, new_name, completed
                ),
                lambda _value=None: self._reload_items(select_uid=layer.uid),
                lambda: self._set_item_text(item, layer.name),
            )
            return
        failure_message = LAYERS_DIALOG_MESSAGE_FAILED_TO_RENAME_LAYER
        failure = None
        result = None
        try:
            result = self._update_name_fn(layer.uid, new_name)
            success = bool(result)
        except NameChangedError as error:
            tell_changed_name(self, LAYERS_DIALOG_TITLE_RENAME_LAYER, error)
            self._reload_items(select_uid=layer.uid)
            return
        except Exception as exc:
            failure = exc
            failure_message = save_failure_message(exc, failure_message)
            success = False
        if success:
            self._reload_items(select_uid=layer.uid)
        elif isinstance(result, WriteReloadResult) and result.refresh_failed:
            self._reload_items(select_uid=layer.uid)
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_RENAME_LAYER,
                LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE,
            )
        else:
            self._set_item_text(item, layer.name)
            self._show_write_failure(
                LAYERS_DIALOG_TITLE_RENAME_LAYER, failure_message, failure
            )
            self._reload_if_uncertain(failure, layer.uid)

    def _commit_new_item(self, item: QtWidgets.QTreeWidgetItem) -> None:
        name = item.text(2).strip()
        if not name:
            return
        existing = self._find_layer_by_name(name)
        if existing or is_comments_layer_name(name):
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
                LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS.format(name=name),
                validation=True,
            )
            return
        after_sequence = self._pending_new_after_sequence
        if self._insert_async_fn is not None:
            previous_uid = self._pending_new_prev_uid
            self._disconnect_pending_new_editor_signal()
            self._pending_new_item = None
            self._pending_new_prev_uid = None
            self._pending_new_after_sequence = 0

            def inserted(value) -> None:
                new_uid = str(value or "")
                self._reload_items(select_uid=new_uid, select_name=name)

            def failed() -> None:
                row = self.tree.indexOfTopLevelItem(item)
                if row >= 0:
                    self.tree.takeTopLevelItem(row)
                if previous_uid:
                    self._populate(select_uid=previous_uid)
                else:
                    self._update_button_states()

            self._run_async_operation(
                lambda completed: self._insert_async_fn(
                    name, after_sequence, completed
                ),
                inserted,
                failed,
            )
            return
        try:
            new_uid = self._insert_fn(name, after_sequence)
        except Exception as exc:
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_NEW_LAYER,
                save_failure_message(exc, LAYERS_DIALOG_MESSAGE_FAILED_TO_CREATE_LAYER),
                exc,
            )
            self._remove_pending_new_item()
            self._reload_if_uncertain(exc)
            return
        if not new_uid:
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_NEW_LAYER,
                LAYERS_DIALOG_MESSAGE_FAILED_TO_CREATE_LAYER,
            )
            self._remove_pending_new_item()
            return
        self._disconnect_pending_new_editor_signal()
        self._pending_new_item = None
        self._pending_new_prev_uid = None
        self._pending_new_after_sequence = 0
        self._reload_items(select_uid=new_uid, select_name=name)

    def _set_item_text(self, item: QtWidgets.QTreeWidgetItem, text: str) -> None:
        self._building = True
        item.setText(2, text)
        self._building = False

    def _on_delete(self) -> None:
        if not self._is_interactive:
            return
        selected = [
            item
            for item in self._selected_items()
            if self._can_delete(self._layer_for_item(item))
        ]
        if not selected:
            return
        next_row = min(
            self.tree.indexOfTopLevelItem(selected[-1]),
            max(0, self.tree.topLevelItemCount() - len(selected) - 1),
        )
        pairs = [(item.text(2), str(item.data(0, self._UID_ROLE))) for item in selected]
        if self._used_uids_fn is not None:
            try:
                self._used_uids = UsedItems.of(self._used_uids_fn())
            except Exception as error:
                show_warning(
                    self,
                    LAYERS_DIALOG_TITLE_DELETE_LAYER,
                    LAYERS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_LAYER_USAGE,
                    error,
                )
                return
        if not confirm_all_or_nothing_delete(
            self, LAYERS_DIALOG_TITLE_DELETE_LAYER, pairs, self._used_uids
        ):
            return
        uids = [uid for _, uid in pairs]
        if self._delete_many_async_fn is not None:

            def deleted(_value=None) -> None:
                self._reload_items()
                if self.tree.topLevelItemCount():
                    self.tree.setCurrentItem(self.tree.topLevelItem(next_row))

            self._run_async_operation(
                lambda completed: self._delete_many_async_fn(uids, completed),
                deleted,
            )
            return
        try:
            result = self._delete_many_fn(uids)
            success = bool(result)
            any_success = bool(result.any_success)
        except Exception as exc:
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_DELETE_LAYER,
                user_error_message(exc, LAYERS_DIALOG_MESSAGE_FAILED_TO_DELETE_LAYER),
                exc,
            )
            self._reload_if_uncertain(exc)
            return
        if not success:
            if any_success:
                self._reload_items()
                if self.tree.topLevelItemCount():
                    self.tree.setCurrentItem(self.tree.topLevelItem(next_row))
                show_warning(
                    self,
                    LAYERS_DIALOG_TITLE_DELETE_LAYER,
                    LAYERS_DIALOG_MESSAGE_LAYERS_WERE_DELETED_BUT_THE_REFRESH,
                )
                return
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_DELETE_LAYER,
                LAYERS_DIALOG_MESSAGE_FAILED_TO_DELETE_LAYER,
            )
            return
        self._reload_items()
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(next_row))

    def _layer_for_item(self, item: QtWidgets.QTreeWidgetItem) -> BidLayer | None:
        raw_uid = item.data(0, self._UID_ROLE)
        if raw_uid is None:
            return None
        uid = str(raw_uid)
        return self._find_layer_by_uid(uid)

    def _on_show_changed(self, layer_uid: str, checked: bool) -> None:
        if self._building or not self._is_interactive:
            return
        layer = self._find_layer_by_uid(layer_uid)
        if layer is None:
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_LAYER_VISIBILITY,
                LAYERS_DIALOG_MESSAGE_LAYER_IS_NO_LONGER_AVAILABLE,
            )
            return
        previous = bool(layer.show)
        if self._update_show_async_fn is not None:
            self._run_async_operation(
                lambda completed: self._update_show_async_fn(
                    layer_uid, checked, completed
                ),
                lambda _value=None: self._reload_items(),
                lambda: self._set_layer_show_locally(layer_uid, previous),
            )
            return
        failure_message = LAYERS_DIALOG_MESSAGE_FAILED_TO_UPDATE_LAYER_VISIBILITY
        failure = None
        try:
            result = self._update_show_fn(layer_uid, checked)
            success = bool(result)
            if isinstance(result, WriteReloadResult) and result.user_message:
                failure_message = result.user_message
        except Exception as exc:
            failure = exc
            failure_message = save_failure_message(exc, failure_message)
            success = False
        if success:
            self._set_layer_show_locally(layer_uid, checked)
        else:
            self._set_layer_show_locally(layer_uid, previous)
            self._show_write_failure(
                LAYERS_DIALOG_TITLE_LAYER_VISIBILITY, failure_message, failure
            )
            self._close_default_layers_if_uncertain(failure)

    def _set_all_show(self, show: bool) -> None:
        if not self._is_interactive:
            return
        if self._update_all_show_async_fn is not None:

            def reload_items():
                return self._reload_items()

            self._run_async_operation(
                lambda completed: self._update_all_show_async_fn(show, completed),
                lambda _value=None: self._reload_items(),
                reload_items,
            )
            return
        failure_message = LAYERS_DIALOG_MESSAGE_FAILED_TO_UPDATE_LAYER_VISIBILITY
        failure = None
        try:
            result = self._update_all_show_fn(show)
            success = bool(result)
            if isinstance(result, WriteReloadResult) and result.user_message:
                failure_message = result.user_message
        except Exception as exc:
            failure = exc
            failure_message = save_failure_message(exc, failure_message)
            success = False
        if success:
            self._set_all_show_locally(show)
        else:
            self._show_write_failure(
                LAYERS_DIALOG_TITLE_LAYER_VISIBILITY, failure_message, failure
            )
            self._close_default_layers_if_uncertain(failure)

    def _set_layer_show_locally(self, layer_uid: str, show: bool) -> None:
        for row, layer in enumerate(self._layers):
            if str(layer.uid) != str(layer_uid):
                continue
            layer.show = bool(show)
            self._set_checkbox_checked(row, show)
            return

    def _set_all_show_locally(self, show: bool) -> None:
        own_bid_uids = {
            str(layer.bid_uid or "") for layer in self._layers if not layer.is_template
        }
        for row, layer in enumerate(self._layers):
            if self._mode != LayersDialogMode.DEFAULT_LAYERS and not any(
                not is_shared_template_layer(layer, bid_uid) for bid_uid in own_bid_uids
            ):
                continue
            layer.show = bool(show)
            self._set_checkbox_checked(row, show)

    def _set_checkbox_checked(self, row: int, checked: bool) -> None:
        if row < 0 or row >= len(self._checkboxes):
            return
        checkbox = self._checkboxes[row]
        checkbox.blockSignals(True)
        checkbox.setChecked(bool(checked))
        checkbox.blockSignals(False)

    def _move_selected(self, direction: int) -> None:
        if not self._is_interactive:
            return
        row = self._selected_row()
        layer = self._selected_layer()
        target = row + direction
        if not self._can_modify(layer) or target < 0 or target >= len(self._layers):
            return
        neighbor_uid = self._layers[target].uid
        if self._move_async_fn is not None:
            self._run_async_operation(
                lambda completed: self._move_async_fn(
                    layer.uid, neighbor_uid, completed
                ),
                lambda _value=None: self._reload_items(select_uid=layer.uid),
                lambda: self._reload_items(select_uid=layer.uid),
            )
            return
        result = None
        failure = None
        try:
            result = self._move_fn(layer.uid, neighbor_uid)
            success = bool(result)
        except Exception as exc:
            failure = exc
            success = False
        if not self._closes_after(failure):
            self._reload_items(select_uid=layer.uid, failure=failure)
        if success:
            return
        if isinstance(result, WriteReloadResult) and result.refresh_failed:
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_MOVE_LAYER,
                LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE,
            )
            return
        if failure is None:
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_MOVE_LAYER,
                LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER,
            )
            return
        show_warning(
            self,
            LAYERS_DIALOG_TITLE_MOVE_LAYER,
            save_failure_message(failure, LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER),
            failure,
        )
        self._close_default_layers_if_uncertain(failure)

    def _closes_after(self, failure: BaseException | None) -> bool:
        return self._mode == LayersDialogMode.DEFAULT_LAYERS and is_uncertain_save(
            failure
        )

    def _close_default_layers_if_uncertain(self, failure: BaseException | None) -> None:
        if self._closes_after(failure):
            self.reject()

    def _reload_if_uncertain(
        self, failure: BaseException | None, select_uid: str | None = None
    ) -> None:
        if self._closes_after(failure):
            self.reject()
        elif is_uncertain_save(failure):
            self._reload_items(select_uid=select_uid, failure=failure)

    def _show_write_failure(
        self, title: str, message: str, failure: BaseException | None
    ) -> None:
        if failure is None:
            show_warning(self, title, message)
        else:
            show_warning(self, title, message, failure)

    def _update_button_states(self) -> None:
        if not self._is_interactive:
            self.btn_select.setEnabled(False)
            self.btn_check_all.setEnabled(False)
            self.btn_uncheck_all.setEnabled(False)
            self.btn_new.setEnabled(False)
            self.btn_delete.setEnabled(False)
            self.btn_move_up.setEnabled(False)
            self.btn_move_down.setEnabled(False)
            return
        selected = self._selected_items()
        selected_layer = self._selected_layer()
        selected_row = self._selected_row()
        can_modify_selected = self._can_modify(selected_layer)
        if self._mode == LayersDialogMode.DEFAULT_LAYERS:
            self.btn_select.setEnabled(True)
        else:
            self.btn_select.setEnabled(selected_layer is not None)
        self.btn_check_all.setEnabled(bool(self._layers))
        self.btn_uncheck_all.setEnabled(bool(self._layers))
        self.btn_new.setEnabled(True)
        self.btn_delete.setEnabled(
            bool(selected)
            and any(self._can_delete(self._layer_for_item(i)) for i in selected)
        )
        self.btn_move_up.setEnabled(can_modify_selected and selected_row > 0)
        self.btn_move_down.setEnabled(
            can_modify_selected and selected_row < len(self._layers) - 1
        )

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

    def _run_async_operation(
        self,
        submit,
        on_success,
        on_failure=None,
    ) -> None:
        if self._operation_pending:
            return
        self._operation_pending = True
        self._apply_interactivity()

        def completed(success: bool, value=None) -> None:
            if not isValid(self):
                return
            self._operation_pending = False
            self._apply_interactivity()
            if success:
                on_success(value)
            elif on_failure is not None:
                on_failure()

        try:
            started = submit(completed)
        except Exception as exc:
            self._operation_pending = False
            self._apply_interactivity()
            if on_failure is not None:
                on_failure()
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_LAYER_UPDATE,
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
            layer = self._layer_for_item(item)
            flags = item.flags()
            if enabled and self._can_modify(layer):
                flags |= QtCore.Qt.ItemFlag.ItemIsEditable
            else:
                flags &= ~QtCore.Qt.ItemFlag.ItemIsEditable
            item.setFlags(flags)
        for checkbox in self._checkboxes:
            checkbox.setEnabled(enabled)
        self._update_button_states()

    def selected_name(self) -> str:
        return self._selected_name

    def selected_uid(self) -> str:
        return self._selected_uid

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
        self._reload_fn = None
        self._used_uids_fn = None
        self._insert_fn = None
        self._delete_many_fn = None
        self._update_show_fn = None
        self._update_all_show_fn = None
        self._update_name_fn = None
        self._move_fn = None
        self._insert_async_fn = None
        self._delete_many_async_fn = None
        self._update_name_async_fn = None
        self._move_async_fn = None
        self._update_show_async_fn = None
        self._update_all_show_async_fn = None
        self._layers.clear()
        self._used_uids = UsedItems()
        self._checkboxes.clear()
