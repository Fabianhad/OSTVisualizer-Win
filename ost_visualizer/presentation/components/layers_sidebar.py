from collections.abc import Callable
from typing import NamedTuple

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Signal

from ...domain.entities.identity_refs import UsedItems
from ...domain.entities.layer import BidLayer, is_comments_layer_name
from ..config import COMPACT_SPACING, NO_MARGINS
from ..managers.icon_manager import IconId, IconManager
from ..texts import (
    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
    LAYERS_SIDEBAR_HEADER_LAYER,
    LAYERS_SIDEBAR_HEADER_SHOW,
    LAYERS_SIDEBAR_MESSAGE_LAYER_ALREADY_EXISTS,
    LAYERS_SIDEBAR_TITLE_DELETE_LAYER,
    LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER,
)
from ..utils.condition_tree_style import apply_tree_indentation
from ..utils.messagebox import confirm_all_or_nothing_delete, show_warning
from ..utils.tree_widget import set_tree_item_row_height
from ..utils.typed_name import (
    NameDelegate,
    TypedText,
    open_name_editor,
    typed_text,
)
from .readable_panel import ReadablePanel

_SHOWN_NAME_PROPERTY = "shown_name"


class _TypedLayerName(NamedTuple):
    layer: BidLayer | None
    field: TypedText
    shown_name: str = ""


class _LayerVisibilityCheckBox(QtWidgets.QCheckBox):
    def initStyleOption(self, option: QtWidgets.QStyleOptionButton) -> None:
        super().initStyleOption(option)
        if self.style().objectName().lower() == "fusion":
            option.palette.setBrush(
                QtGui.QPalette.ColorGroup.Inactive,
                QtGui.QPalette.ColorRole.Base,
                option.palette.brush(
                    QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorRole.Base
                ),
            )


class BidLayersSidebar(ReadablePanel):
    layer_added = Signal(str, int)
    layer_deleted = Signal(str)
    layers_deleted = Signal(list)
    layer_usage_refresh_requested = Signal()
    layers_show_all = Signal(bool)
    layer_moved = Signal(str, int)
    layer_renamed = Signal(str, str, str)
    typed_name_lost = Signal()
    typed_name_dropped = Signal()

    def __init__(self, parent: QtWidgets.QWidget):
        super().__init__(parent, LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ)
        self._layers: list[BidLayer] = []
        self._checkboxes: list[QtWidgets.QCheckBox] = []
        self._on_toggle: Callable[[str, bool], None] | None = None
        self._interactive: bool = True
        self._selected_uid: str | None = None
        self._pending_select_uid: str | None = None
        self._pending_new_item: QtWidgets.QTreeWidgetItem | None = None
        self._pending_new_prev_uid: str | None = None
        self._pending_new_after_sequence: int = 0
        self._pending_new_editor_connected: bool = False
        self._block_item_changed: bool = False
        self._used_uids: set[str] | None = set()
        self._build_ui()

    def _make_icon_button(
        self, icon_id: IconId, slot: Callable
    ) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton("", self)
        IconManager.apply(btn, icon_id)
        btn.setEnabled(False)
        btn.clicked.connect(slot)
        return btn

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self._content)
        layout.setContentsMargins(*NO_MARGINS)
        layout.setSpacing(COMPACT_SPACING)
        button_bar = QtWidgets.QHBoxLayout()
        button_bar.setContentsMargins(*NO_MARGINS)
        self._add_btn = self._make_icon_button(IconId.ADD, self._on_add_clicked)
        self._delete_btn = self._make_icon_button(
            IconId.DELETE, self._on_delete_clicked
        )
        self._select_all_btn = self._make_icon_button(
            IconId.SELECT_ALL, self._on_select_all_clicked
        )
        self._unselect_all_btn = self._make_icon_button(
            IconId.UNSELECT_ALL, self._on_unselect_all_clicked
        )
        self._move_up_btn = self._make_icon_button(
            IconId.MOVE_UP, self._on_move_up_clicked
        )
        self._move_down_btn = self._make_icon_button(
            IconId.MOVE_DOWN, self._on_move_down_clicked
        )
        button_bar.addWidget(self._add_btn)
        button_bar.addWidget(self._delete_btn)
        button_bar.addWidget(self._select_all_btn)
        button_bar.addWidget(self._unselect_all_btn)
        button_bar.addStretch()
        button_bar.addWidget(self._move_up_btn)
        button_bar.addWidget(self._move_down_btn)
        self._table = QtWidgets.QTreeWidget(self)
        self._table.setItemDelegate(NameDelegate(self._table))
        self._table.setColumnCount(2)
        self._table.setHeaderLabels(
            [LAYERS_SIDEBAR_HEADER_SHOW, LAYERS_SIDEBAR_HEADER_LAYER]
        )
        self._table.setRootIsDecorated(False)
        apply_tree_indentation(self._table)
        self._table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self._table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
        )
        self._table.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        header = self._table.header()
        header.setStretchLastSection(True)
        header.resizeSection(0, 50)
        self._table.itemSelectionChanged.connect(self._on_selection_changed)
        self._table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self._table, 1)
        layout.addLayout(button_bar)

    def _connect_pending_new_editor_signal(self) -> None:
        if self._pending_new_editor_connected:
            return
        delegate = self._table.itemDelegate()
        delegate.closeEditor.connect(self._on_editor_closed)
        self._pending_new_editor_connected = True

    def _disconnect_pending_new_editor_signal(self) -> None:
        if not self._pending_new_editor_connected:
            return
        self._pending_new_editor_connected = False
        delegate = self._table.itemDelegate()
        delegate.closeEditor.disconnect(self._on_editor_closed)

    def set_toggle_callback(self, callback: Callable[[str, bool], None]) -> None:
        self._on_toggle = callback

    def get_layers(self) -> list[BidLayer]:
        return list(self._layers)

    def set_layer_visible(self, layer_uid: str, show: bool) -> None:
        for row, layer in enumerate(self._layers):
            if str(layer.uid) != str(layer_uid):
                continue
            layer.show = bool(show)
            self._set_checkbox_checked(row, show)
            return

    def set_layer_name(self, layer_uid: str, name: str) -> None:
        for layer in self._layers:
            if str(layer.uid) == str(layer_uid):
                layer.name = name

    def set_all_layers_visible(self, show: bool) -> None:
        for row, layer in enumerate(self._layers):
            layer.show = bool(show)
            self._set_checkbox_checked(row, show)

    def set_layer_visibilities(self, visibility_by_uid: dict[str, bool]) -> None:
        normalized = {
            str(layer_uid): bool(show) for layer_uid, show in visibility_by_uid.items()
        }
        for row, layer in enumerate(self._layers):
            layer_uid = str(layer.uid)
            if layer_uid not in normalized:
                continue
            layer.show = normalized[layer_uid]
            self._set_checkbox_checked(row, normalized[layer_uid])

    def get_layer_visibility(self, layer_uid: str) -> bool | None:
        normalized_uid = str(layer_uid)
        for row, layer in enumerate(self._layers):
            if str(layer.uid) == normalized_uid and row < len(self._checkboxes):
                return bool(self._checkboxes[row].isChecked())
        return None

    def _set_checkbox_checked(self, row: int, checked: bool) -> None:
        if row < 0 or row >= len(self._checkboxes):
            return
        checkbox = self._checkboxes[row]
        checkbox.blockSignals(True)
        checkbox.setChecked(bool(checked))
        checkbox.blockSignals(False)

    @property
    def table(self) -> QtWidgets.QTreeWidget:
        return self._table

    def _sync_top_buttons(self) -> None:
        has_layers = bool(self._layers)
        self._add_btn.setEnabled(self._interactive)
        self._select_all_btn.setEnabled(self._interactive and has_layers)
        self._unselect_all_btn.setEnabled(self._interactive and has_layers)

    def set_interactive(self, enabled: bool) -> None:
        self._interactive = enabled
        if not enabled and self._pending_new_item is not None:
            typed = self._typed_name()
            self._remove_pending_new_layer()
            if typed is not None and typed.field.is_new():
                self.typed_name_lost.emit()
        for checkbox in self._checkboxes:
            checkbox.setEnabled(enabled)
        self._sync_top_buttons()
        if enabled:
            self._table.setEditTriggers(
                QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked
            )
        else:
            self._table.setEditTriggers(
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
            )
        self._refresh_selection_buttons()

    def load_layers(
        self, layers: list[BidLayer], used_uids: set[str] | None = None
    ) -> None:
        typed = self._typed_name()
        previous = self._layers
        self._show_layers(layers, used_uids)
        if typed is not None:
            self._continue_typed_name(typed, previous)

    def _show_layers(self, layers: list[BidLayer], used_uids: set[str] | None) -> None:
        self.set_unread(False)
        self._used_uids = used_uids or set()
        pending_new_prev_uid = self._pending_new_prev_uid
        if self._pending_new_item is not None:
            self._clear_pending_new_layer_state(remove_item=False)
        prev_selected = (
            self._pending_select_uid or pending_new_prev_uid or self._selected_uid
        )
        reveal_selection = self._pending_select_uid in {layer.uid for layer in layers}
        self._pending_select_uid = None
        v_scroll = self._table.verticalScrollBar()
        v_pos = v_scroll.value()
        top_key = self._top_visible_layer_key()
        self._layers = layers
        self._checkboxes.clear()
        self._block_item_changed = True
        self._table.setUpdatesEnabled(False)
        self._table.blockSignals(True)
        self._table.clear()
        self._table.setHeaderLabels(
            [LAYERS_SIDEBAR_HEADER_SHOW, LAYERS_SIDEBAR_HEADER_LAYER]
        )
        restore_row = -1
        restore_top_item = None
        for row, layer in enumerate(layers):
            item = self._add_layer_row(row, layer)
            if layer.uid == prev_selected:
                restore_row = row
            if (layer.bid_uid, layer.uid) == top_key:
                restore_top_item = item
        self._table.blockSignals(False)
        self._table.setUpdatesEnabled(True)
        self._block_item_changed = False
        self._restore_loaded_layer_selection(restore_row, reveal_selection)
        self._table.doItemsLayout()
        if restore_top_item is not None and not reveal_selection:
            self._table.scrollToItem(
                restore_top_item, QtWidgets.QAbstractItemView.ScrollHint.PositionAtTop
            )
        elif not reveal_selection:
            v_scroll.setValue(v_pos)
        self._sync_top_buttons()
        self._refresh_selection_buttons()

    def _typed_name(self) -> _TypedLayerName | None:
        field = typed_text(self._table, 1)
        if field is None:
            return None
        item = self._table.currentItem()
        if item is self._pending_new_item:
            return _TypedLayerName(None, field)
        layer = self._layers[self._table.indexOfTopLevelItem(item)]
        return _TypedLayerName(layer, field, self._shown_name(layer, item))

    def _shown_name(self, layer: BidLayer, item: QtWidgets.QTreeWidgetItem) -> str:
        editor = self._table.itemWidget(item, 1)
        shown = None if editor is None else editor.property(_SHOWN_NAME_PROPERTY)
        return layer.name if shown is None else shown

    def _continue_typed_name(
        self, typed: _TypedLayerName, previous: list[BidLayer]
    ) -> None:
        row = -1
        if typed.layer is None:
            can_continue = not self._layers_of_another_bid(previous)
        else:
            row = self._editable_row(typed.layer)
            can_continue = row >= 0
        if not can_continue:
            self._tell_typed_name_dropped(typed)
            return
        if not self._interactive:
            if typed.field.is_new():
                self.typed_name_lost.emit()
            return
        if typed.layer is None:
            self._on_add_clicked()
        else:
            self._start_edit(row)
        editor = open_name_editor(self._table, 1)
        if typed.layer is not None and typed.field.text != typed.field.stored:
            editor.setProperty(_SHOWN_NAME_PROPERTY, typed.shown_name)
        typed.field.put_back(editor)

    def _layers_of_another_bid(self, previous: list[BidLayer]) -> bool:
        shown, before = (
            {layer.bid_uid for layer in layers if not layer.is_template}
            for layers in (self._layers, previous)
        )
        return bool(shown and before) and shown.isdisjoint(before)

    def _editable_row(self, typed: BidLayer) -> int:
        for row, layer in enumerate(self._layers):
            if (layer.bid_uid, layer.uid) == (typed.bid_uid, typed.uid):
                return -1 if layer.is_template or layer.is_locked else row
        return -1

    def _tell_typed_name_dropped(self, typed: _TypedLayerName | None) -> None:
        if typed is not None and typed.field.is_new():
            self.typed_name_dropped.emit()

    def _top_visible_layer_key(self) -> tuple[str, str] | None:
        top_item = self._table.itemAt(1, 1)
        top_row = self._table.indexOfTopLevelItem(top_item)
        if 0 <= top_row < len(self._layers):
            top_layer = self._layers[top_row]
            return (top_layer.bid_uid, top_layer.uid)
        return None

    def _add_layer_row(self, row: int, layer: BidLayer) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem(["", layer.name])
        flags = QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
        if not layer.is_template and not layer.is_locked:
            flags |= QtCore.Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        set_tree_item_row_height(item, self._table.columnCount())
        self._table.addTopLevelItem(item)
        checkbox = _LayerVisibilityCheckBox()
        checkbox.setChecked(layer.show)
        checkbox.setEnabled(self._interactive)
        checkbox.clicked.connect(self._make_toggle_handler(row))
        container = QtWidgets.QWidget(self._table)
        container_layout = QtWidgets.QHBoxLayout(container)
        container_layout.setContentsMargins(*NO_MARGINS)
        container_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        container_layout.addWidget(checkbox)
        self._table.setItemWidget(item, 0, container)
        self._checkboxes.append(checkbox)
        return item

    def _restore_loaded_layer_selection(
        self, restore_row: int, reveal_selection: bool
    ) -> None:
        if restore_row < 0:
            self._selected_uid = None
            return
        self._selected_uid = self._layers[restore_row].uid
        auto_scroll = self._table.hasAutoScroll()
        if not reveal_selection:
            self._table.setAutoScroll(False)
        try:
            self._restore_row_selection(restore_row)
        finally:
            self._table.setAutoScroll(auto_scroll)

    def _restore_row_selection(self, row: int) -> None:
        item = self._table.topLevelItem(row)
        self._table.setCurrentItem(item)

    def _start_edit(self, row: int) -> None:
        item = self._table.topLevelItem(row)
        self._table.setCurrentItem(item)
        self._table.editItem(item, 1)
        editor = self._table.viewport().focusWidget()
        if isinstance(editor, QtWidgets.QLineEdit):
            editor.selectAll()

    def _on_selection_changed(self) -> None:
        row = self._table.indexOfTopLevelItem(self._table.currentItem())
        if 0 <= row < len(self._layers):
            self._selected_uid = self._layers[row].uid
        else:
            self._selected_uid = None
        self._refresh_selection_buttons()

    def _is_duplicate_layer_name(self, name: str, exclude_uid: str) -> bool:
        if is_comments_layer_name(name):
            return True
        target = name.strip().lower()
        for other in self._layers:
            if other.uid == exclude_uid:
                continue
            if other.name.strip().lower() == target:
                return True
        return False

    def _make_toggle_handler(self, row: int) -> Callable[[bool], None]:
        def handler(checked: bool) -> None:
            if not self._interactive or self._on_toggle is None:
                return
            if 0 <= row < len(self._layers):
                self._on_toggle(self._layers[row].uid, checked)

        return handler

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        if self._block_item_changed or column != 1:
            return
        if item is self._pending_new_item:
            self._commit_pending_new_layer(item)
            return
        row = self._table.indexOfTopLevelItem(item)
        if row < 0 or row >= len(self._layers):
            return
        layer = self._layers[row]
        if layer.is_template or layer.is_locked:
            return
        new_name = item.text(1).strip()
        if not self._interactive:
            self._block_item_changed = True
            item.setText(1, layer.name)
            self._block_item_changed = False
            if new_name not in ("", layer.name):
                self.typed_name_lost.emit()
            return
        if not new_name:
            self._block_item_changed = True
            item.setText(1, layer.name)
            self._block_item_changed = False
            return
        if new_name == layer.name:
            return
        if self._is_duplicate_layer_name(new_name, layer.uid):
            self._block_item_changed = True
            item.setText(1, layer.name)
            self._block_item_changed = False
            show_warning(
                self,
                LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER,
                LAYERS_SIDEBAR_MESSAGE_LAYER_ALREADY_EXISTS.format(name=new_name),
                validation=True,
            )
            return
        self.layer_renamed.emit(layer.uid, new_name, self._shown_name(layer, item))

    def _commit_pending_new_layer(self, item: QtWidgets.QTreeWidgetItem) -> None:
        new_name = item.text(1).strip()
        if not new_name:
            return
        if self._is_duplicate_layer_name(new_name, ""):
            show_warning(
                self,
                LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER,
                LAYERS_SIDEBAR_MESSAGE_LAYER_ALREADY_EXISTS.format(name=new_name),
                validation=True,
            )
            return
        after_sequence = self._pending_new_after_sequence
        self._clear_pending_new_layer_state(remove_item=True)
        self.layer_added.emit(new_name, after_sequence)

    def _on_editor_closed(self, _editor=None, _hint=None) -> None:
        if self._pending_new_item is None:
            return
        self._remove_pending_new_layer()

    def drop_new_layer(self) -> None:
        if self._pending_new_item is None:
            return
        typed = self._typed_name()
        self._remove_pending_new_layer()
        self._tell_typed_name_dropped(typed)

    def _remove_pending_new_layer(self) -> None:
        _item, prev_uid = self._clear_pending_new_layer_state(remove_item=True)
        if prev_uid:
            self._selected_uid = prev_uid
            row = self._get_selected_row()
            if row >= 0:
                self._restore_row_selection(row)
        self._refresh_selection_buttons()

    def _clear_pending_new_layer_state(
        self, remove_item: bool
    ) -> tuple[QtWidgets.QTreeWidgetItem | None, str | None]:
        item = self._pending_new_item
        prev_uid = self._pending_new_prev_uid
        self._disconnect_pending_new_editor_signal()
        self._pending_new_item = None
        self._pending_new_prev_uid = None
        self._pending_new_after_sequence = 0
        if remove_item and item is not None:
            row = self._table.indexOfTopLevelItem(item)
            if row >= 0:
                self._table.takeTopLevelItem(row)
        return item, prev_uid

    def _refresh_selection_buttons(self) -> None:
        selected = self._selected_layers()
        layer = self._get_selected_layer() if len(selected) <= 1 else None
        has_sel = layer is not None
        can_modify = has_sel and self._is_deletable(layer)
        row = self._get_selected_row()
        self._delete_btn.setEnabled(
            self._interactive and any(self._is_deletable(item) for item in selected)
        )
        self._move_up_btn.setEnabled(self._interactive and can_modify and row > 0)
        self._move_down_btn.setEnabled(
            self._interactive and can_modify and row < len(self._layers) - 1
        )

    def selected_layer_uid(self) -> str | None:
        layer = self._get_selected_layer()
        return None if layer is None else layer.uid

    def _get_selected_layer(self) -> BidLayer | None:
        if not self._selected_uid:
            return None
        for layer in self._layers:
            if layer.uid == self._selected_uid:
                return layer
        return None

    def _get_selected_row(self) -> int:
        if not self._selected_uid:
            return -1
        for row, layer in enumerate(self._layers):
            if layer.uid == self._selected_uid:
                return row
        return -1

    def _on_add_clicked(self) -> None:
        if self._pending_new_item is not None:
            row = self._table.indexOfTopLevelItem(self._pending_new_item)
            if row >= 0:
                self._start_edit(row)
            return
        self._pending_new_prev_uid = self._selected_uid
        after_seq = self.get_selected_sequence()
        if after_seq is None:
            after_seq = self.get_max_sequence()
        self._pending_new_after_sequence = after_seq
        item = QtWidgets.QTreeWidgetItem(["", ""])
        item.setFlags(
            QtCore.Qt.ItemFlag.ItemIsEnabled
            | QtCore.Qt.ItemFlag.ItemIsSelectable
            | QtCore.Qt.ItemFlag.ItemIsEditable
        )
        set_tree_item_row_height(item, self._table.columnCount())
        self._pending_new_item = item
        self._table.addTopLevelItem(item)
        row = self._table.indexOfTopLevelItem(item)
        self._restore_row_selection(row)
        self._connect_pending_new_editor_signal()
        self._start_edit(row)

    def set_used_layer_uids(self, used_uids: set[str] | None) -> None:
        self._used_uids = None if used_uids is None else UsedItems.of(used_uids)

    @staticmethod
    def _is_deletable(layer: BidLayer | None) -> bool:
        return bool(layer and not layer.is_template and not layer.is_locked)

    def _selected_layers(self) -> list[BidLayer]:
        rows = sorted(
            self._table.indexOfTopLevelItem(item)
            for item in self._table.selectedItems()
        )
        return [self._layers[row] for row in rows if 0 <= row < len(self._layers)]

    def _on_delete_clicked(self) -> None:
        if not self._interactive:
            return
        layers = [
            layer for layer in self._selected_layers() if self._is_deletable(layer)
        ]
        if not layers:
            return
        self.layer_usage_refresh_requested.emit()
        if self._used_uids is None:
            return
        items = [(layer.name, layer.uid) for layer in layers]
        if not confirm_all_or_nothing_delete(
            self, LAYERS_SIDEBAR_TITLE_DELETE_LAYER, items, self._used_uids
        ):
            return
        if len(layers) == 1:
            self.layer_deleted.emit(layers[0].uid)
            return
        self.layers_deleted.emit([layer.uid for layer in layers])

    def uid_after_removal(self, layer_uids: list[str]) -> str | None:
        removed = set(layer_uids)
        rows = [row for row, layer in enumerate(self._layers) if layer.uid in removed]
        if not rows:
            return None
        last = max(rows)
        for row in (*range(last + 1, len(self._layers)), *range(last - 1, -1, -1)):
            if self._layers[row].uid not in removed:
                return self._layers[row].uid
        return None

    def _on_select_all_clicked(self) -> None:
        self.layers_show_all.emit(True)

    def _on_unselect_all_clicked(self) -> None:
        self.layers_show_all.emit(False)

    def _on_move_up_clicked(self) -> None:
        if self._selected_uid:
            self.layer_moved.emit(self._selected_uid, -1)

    def _on_move_down_clicked(self) -> None:
        if self._selected_uid:
            self.layer_moved.emit(self._selected_uid, 1)

    def set_pending_selection(self, layer_uid: str) -> None:
        for row, layer in enumerate(self._layers):
            if layer.uid == layer_uid:
                if open_name_editor(self._table, 1) is None:
                    self._restore_row_selection(row)
                    self._selected_uid = layer.uid
                return
        self._pending_select_uid = layer_uid

    def get_selected_sequence(self) -> int | None:
        layer = self._get_selected_layer()
        return layer.sequence if layer else None

    def get_neighbor_uid(self, direction: int) -> str | None:
        row = self._get_selected_row()
        target = row + direction
        if 0 <= target < len(self._layers):
            return self._layers[target].uid
        return None

    def get_max_sequence(self) -> int:
        if not self._layers:
            return 0
        return max(layer.sequence for layer in self._layers)

    def show_unread(self) -> None:
        typed = self._typed_name()
        self._show_layers([], None)
        self.set_unread(True)
        self._tell_typed_name_dropped(typed)

    def clear(self) -> None:
        typed = self._typed_name()
        self.set_unread(False)
        self._table.clear()
        self._table.setHeaderLabels(
            [LAYERS_SIDEBAR_HEADER_SHOW, LAYERS_SIDEBAR_HEADER_LAYER]
        )
        self._layers.clear()
        self._checkboxes.clear()
        self._selected_uid = None
        self._used_uids = set()
        self._disconnect_pending_new_editor_signal()
        self._pending_select_uid = None
        self._pending_new_item = None
        self._pending_new_prev_uid = None
        self._add_btn.setEnabled(False)
        self._delete_btn.setEnabled(False)
        self._select_all_btn.setEnabled(False)
        self._unselect_all_btn.setEnabled(False)
        self._move_up_btn.setEnabled(False)
        self._move_down_btn.setEnabled(False)
        self._tell_typed_name_dropped(typed)
