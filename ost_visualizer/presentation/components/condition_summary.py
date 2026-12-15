from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Signal

from ...application.dtos.condition_summary_dtos import (
    SUMMARY_COLUMN_AREA,
    SUMMARY_COLUMN_HEIGHT,
    SUMMARY_COLUMN_NAME,
    SUMMARY_COLUMN_NOTES,
    SUMMARY_COLUMN_NUMBER,
    SUMMARY_COLUMN_QUANTITY1,
    SUMMARY_COLUMN_QUANTITY2,
    SUMMARY_COLUMN_QUANTITY3,
    SUMMARY_COLUMN_UOM1,
    SUMMARY_COLUMN_UOM2,
    SUMMARY_COLUMN_UOM3,
    SUMMARY_NODE_CONDITION,
    SUMMARY_NODE_FOLDER,
    SUMMARY_NODE_GROUP,
    SUMMARY_NODE_MULTI_AREA_TOTAL,
    ConditionSummaryGrouping,
    ConditionSummaryNode,
)
from ...application.utils.quantity_display import format_quantity_number
from ..actions.action_ids import ACTION_COPY, ACTION_DELETE
from ..config import COMPACT_SPACING, NO_MARGINS
from ..managers.icon_manager import IconId, IconManager
from ..managers.shortcut_manager import ShortcutManager
from ..texts import (
    CONDITION_SUMMARY_ACTION_COLLAPSE_ALL,
    CONDITION_SUMMARY_ACTION_COPY,
    CONDITION_SUMMARY_ACTION_DELETE,
    CONDITION_SUMMARY_ACTION_EXPAND_ALL,
    CONDITION_SUMMARY_HEADER_AREA,
    CONDITION_SUMMARY_HEADER_HEIGHT,
    CONDITION_SUMMARY_HEADER_NAME,
    CONDITION_SUMMARY_HEADER_NO,
    CONDITION_SUMMARY_HEADER_NOTES,
    CONDITION_SUMMARY_HEADER_QUANTITY_1,
    CONDITION_SUMMARY_HEADER_QUANTITY_2,
    CONDITION_SUMMARY_HEADER_QUANTITY_3,
    CONDITION_SUMMARY_LABEL_GROUP_BY_AREA,
    CONDITION_SUMMARY_LABEL_GROUP_BY_PAGE,
    CONDITION_SUMMARY_LABEL_GROUP_BY_TYPE,
)
from ..utils.condition_icon import make_condition_color_icon
from ..utils.condition_tree_style import (
    apply_condition_tree_style,
    set_condition_tree_item_row_height,
)
from ..utils.qt_lifecycle import exec_transient_menu

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

_NODE_ROLE = QtCore.Qt.ItemDataRole.UserRole
_COL_NUMBER = 0
_BASE_COLUMN_KEYS = [
    SUMMARY_COLUMN_NUMBER,
    SUMMARY_COLUMN_NAME,
    SUMMARY_COLUMN_HEIGHT,
    SUMMARY_COLUMN_AREA,
    SUMMARY_COLUMN_QUANTITY1,
    SUMMARY_COLUMN_UOM1,
    SUMMARY_COLUMN_QUANTITY2,
    SUMMARY_COLUMN_UOM2,
    SUMMARY_COLUMN_QUANTITY3,
    SUMMARY_COLUMN_UOM3,
    SUMMARY_COLUMN_NOTES,
]
_HEADER_BY_COLUMN_KEY = {
    SUMMARY_COLUMN_NUMBER: CONDITION_SUMMARY_HEADER_NO,
    SUMMARY_COLUMN_NAME: CONDITION_SUMMARY_HEADER_NAME,
    SUMMARY_COLUMN_HEIGHT: CONDITION_SUMMARY_HEADER_HEIGHT,
    SUMMARY_COLUMN_AREA: CONDITION_SUMMARY_HEADER_AREA,
    SUMMARY_COLUMN_QUANTITY1: CONDITION_SUMMARY_HEADER_QUANTITY_1,
    SUMMARY_COLUMN_UOM1: "UOM1",
    SUMMARY_COLUMN_QUANTITY2: CONDITION_SUMMARY_HEADER_QUANTITY_2,
    SUMMARY_COLUMN_UOM2: "UOM2",
    SUMMARY_COLUMN_QUANTITY3: CONDITION_SUMMARY_HEADER_QUANTITY_3,
    SUMMARY_COLUMN_UOM3: "UOM3",
    SUMMARY_COLUMN_NOTES: CONDITION_SUMMARY_HEADER_NOTES,
}
_DEFAULT_WIDTH_BY_COLUMN_KEY = {
    SUMMARY_COLUMN_NUMBER: 80,
    SUMMARY_COLUMN_NAME: 150,
    SUMMARY_COLUMN_HEIGHT: 75,
    SUMMARY_COLUMN_AREA: 145,
    SUMMARY_COLUMN_QUANTITY1: 80,
    SUMMARY_COLUMN_UOM1: 55,
    SUMMARY_COLUMN_QUANTITY2: 80,
    SUMMARY_COLUMN_UOM2: 55,
    SUMMARY_COLUMN_QUANTITY3: 80,
    SUMMARY_COLUMN_UOM3: 55,
    SUMMARY_COLUMN_NOTES: 180,
}
_RIGHT_ALIGNED_COLUMN_KEYS = {
    SUMMARY_COLUMN_HEIGHT,
    SUMMARY_COLUMN_AREA,
    SUMMARY_COLUMN_QUANTITY1,
    SUMMARY_COLUMN_UOM1,
    SUMMARY_COLUMN_QUANTITY2,
    SUMMARY_COLUMN_UOM2,
    SUMMARY_COLUMN_QUANTITY3,
    SUMMARY_COLUMN_UOM3,
}
_HEADER_ALIGNMENT = QtCore.Qt.AlignmentFlag.AlignCenter
_LEFT_CELL_ALIGNMENT = (
    QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
)
_RIGHT_CELL_ALIGNMENT = (
    QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
)


class ConditionSummaryTab(QtWidgets.QWidget):
    delete_requested = Signal(list)
    summary_ui_state_changed = Signal()
    summary_action_state_changed = Signal()
    columns_about_to_change = Signal(object)
    columns_changed = Signal()

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        uom_label_fn=None,
        copy_allowed_fn=None,
        delete_allowed_fn=None,
    ):
        super().__init__(parent)
        self._uom_label_fn = uom_label_fn or (lambda _: "")
        self._copy_allowed_fn = copy_allowed_fn
        self._delete_allowed_fn = delete_allowed_fn
        self._root_node: ConditionSummaryNode | None = None
        self._condition_items: dict[str, list[QtWidgets.QTreeWidgetItem]] = {}
        self._grouping = ConditionSummaryGrouping(by_type=True, by_area=True)
        self._grouping_rebuild_callback: (
            Callable[[ConditionSummaryGrouping], None] | None
        ) = None
        self._grayscale = False
        self._column_keys = list(_BASE_COLUMN_KEYS)
        self._build_ui()

    @property
    def grouping(self) -> ConditionSummaryGrouping:
        return self._grouping

    @property
    def column_keys(self) -> tuple[str, ...]:
        return tuple(self._column_keys)

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(*NO_MARGINS)
        layout.setSpacing(COMPACT_SPACING)
        self.tree = QtWidgets.QTreeWidget(self)
        self.tree.setColumnCount(len(self._column_keys))
        self.tree.setHeaderLabels(
            [_HEADER_BY_COLUMN_KEY[key] for key in self._column_keys]
        )
        self._apply_header_alignment()
        self.tree.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        apply_condition_tree_style(self.tree)
        self.tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.currentItemChanged.connect(
            lambda _current, _previous: self.summary_action_state_changed.emit()
        )
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(30)
        self._configure_header_sections()
        for col in range(self.tree.columnCount()):
            header.resizeSection(
                col, _DEFAULT_WIDTH_BY_COLUMN_KEY[self._column_keys[col]]
            )
        layout.addWidget(self.tree)

    def _configure_header_sections(self) -> None:
        header = self.tree.header()
        for col in range(self.tree.columnCount()):
            header.setSectionResizeMode(
                col, QtWidgets.QHeaderView.ResizeMode.Interactive
            )

    def clear(self) -> None:
        self._root_node = None
        self._condition_items.clear()
        self.tree.clear()
        self.summary_action_state_changed.emit()

    def refresh_view(self) -> None:
        self.tree.viewport().update()

    def load_summary(
        self,
        root_node: ConditionSummaryNode,
        grouping: ConditionSummaryGrouping,
        grayscale: bool = False,
    ) -> None:
        self._root_node = root_node
        self._grouping = grouping
        self._grayscale = bool(grayscale)
        self._rebuild_tree()

    def apply_layer_visibility_state(
        self,
        conditions: dict,
        grayscale: bool = False,
        layer_uid: str | None = None,
    ) -> None:
        self._grayscale = bool(grayscale)
        if not self._condition_items:
            return
        layer_key = str(layer_uid) if layer_uid is not None else None
        self.tree.setUpdatesEnabled(False)
        try:
            for condition_uid, items in self._condition_items.items():
                condition = conditions.get(condition_uid)
                if condition is None:
                    continue
                if (
                    layer_key is not None
                    and str(condition.layer_uid or "") != layer_key
                ):
                    continue
                for item in items:
                    node = self._node_for_item(item)
                    if node is None:
                        continue
                    node.layer_visible = condition.layer_visible
                    node.color_fill = condition.color_fill
                    node.pattern = condition.pattern
                    if node.kind in (
                        SUMMARY_NODE_CONDITION,
                        SUMMARY_NODE_MULTI_AREA_TOTAL,
                    ):
                        self._apply_condition_icon(item, node)
        finally:
            self.tree.setUpdatesEnabled(True)
        self.tree.viewport().update()
        self.summary_action_state_changed.emit()

    def set_grouping_rebuild_callback(
        self, callback: Callable[[ConditionSummaryGrouping], None] | None
    ) -> None:
        self._grouping_rebuild_callback = callback

    def set_grouping(
        self, grouping: ConditionSummaryGrouping, notify: bool = False
    ) -> None:
        changed = grouping != self._grouping
        self._grouping = grouping
        if self._root_node is not None:
            self._rebuild_tree()
        if notify and changed:
            self.summary_ui_state_changed.emit()

    def _request_grouping(self, grouping: ConditionSummaryGrouping) -> None:
        changed = grouping != self._grouping
        self._grouping = grouping
        if changed:
            self.summary_ui_state_changed.emit()
        if self._grouping_rebuild_callback:
            self._grouping_rebuild_callback(grouping)
        elif self._root_node is not None:
            self._rebuild_tree()

    def _visible_column_keys(self) -> list[str]:
        keys = list(_BASE_COLUMN_KEYS)
        if self._grouping.by_area:
            keys.remove(SUMMARY_COLUMN_AREA)
        return keys

    def _rebuild_tree(self) -> None:
        if self._root_node is None:
            self.clear()
            return
        had_items = self.tree.topLevelItemCount() > 0
        current_item = self.tree.currentItem()
        current_key = self._item_path_key(current_item) if current_item else None
        expanded_keys = {
            self._item_path_key(item)
            for item in self._iter_items(self.tree.invisibleRootItem())
            if item.isExpanded()
        }
        scroll_value = self.tree.verticalScrollBar().value()
        column_keys = self._visible_column_keys()
        self.columns_about_to_change.emit(tuple(column_keys))
        self._column_keys = column_keys
        self.tree.setColumnCount(len(self._column_keys))
        self.tree.setHeaderLabels(
            [_HEADER_BY_COLUMN_KEY[key] for key in self._column_keys]
        )
        self._apply_header_alignment()
        self._configure_header_sections()
        self.tree.setUpdatesEnabled(False)
        signals_blocked = self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self._condition_items.clear()
            for node in self._root_node.children:
                item = self._create_item(node)
                self.tree.addTopLevelItem(item)
                if node.children:
                    self._append_children(item, node.children)
                    item.setExpanded(True)
            if had_items:
                rebuilt_current = None
                for item in self._iter_items(self.tree.invisibleRootItem()):
                    item_key = self._item_path_key(item)
                    item.setExpanded(item_key in expanded_keys)
                    if item_key == current_key:
                        rebuilt_current = item
                if rebuilt_current is not None:
                    self.tree.setCurrentItem(rebuilt_current)
                self.tree.verticalScrollBar().setValue(scroll_value)
            else:
                self.tree.expandAll()
        finally:
            self.tree.blockSignals(signals_blocked)
            self.tree.setUpdatesEnabled(True)
        self.columns_changed.emit()
        self.tree.viewport().update()
        self.summary_action_state_changed.emit()

    def _item_path_key(
        self, item: QtWidgets.QTreeWidgetItem
    ) -> tuple[tuple[str, str, str, str, str, str], ...]:
        path = []
        current = item
        while current is not None:
            node = self._node_for_item(current)
            if node is not None:
                path.append(
                    (
                        node.kind,
                        node.condition_uid,
                        node.folder_uid,
                        node.group_level,
                        "" if node.folder_uid else node.label,
                        node.values.area,
                    )
                )
            current = current.parent()
        return tuple(reversed(path))

    @classmethod
    def _iter_items(
        cls, parent: QtWidgets.QTreeWidgetItem
    ) -> Iterable[QtWidgets.QTreeWidgetItem]:
        for index in range(parent.childCount()):
            item = parent.child(index)
            yield item
            yield from cls._iter_items(item)

    def _apply_header_alignment(self) -> None:
        self.tree.header().setDefaultAlignment(_HEADER_ALIGNMENT)
        header_item = self.tree.headerItem()
        for col in range(self.tree.columnCount()):
            header_item.setTextAlignment(col, _HEADER_ALIGNMENT)

    def _append_children(
        self,
        parent_item: QtWidgets.QTreeWidgetItem,
        nodes: Iterable[ConditionSummaryNode],
    ) -> None:
        for node in nodes:
            item = self._create_item(node)
            parent_item.addChild(item)
            if node.children:
                self._append_children(item, node.children)
                item.setExpanded(True)

    def _create_item(self, node: ConditionSummaryNode) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([""] * len(self._column_keys))
        set_condition_tree_item_row_height(item, len(self._column_keys))
        item.setData(_COL_NUMBER, _NODE_ROLE, node)
        if node.condition_uid:
            self._condition_items.setdefault(node.condition_uid, []).append(item)
        flags = QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
        item.setFlags(flags)
        if node.kind in (SUMMARY_NODE_FOLDER, SUMMARY_NODE_GROUP):
            item.setText(_COL_NUMBER, node.label)
            item.setFirstColumnSpanned(True)
            self._set_row_bold(item)
            if node.kind == SUMMARY_NODE_FOLDER:
                IconManager.apply_to_item(item, _COL_NUMBER, IconId.FOLDER)
            return item
        self._populate_value_columns(item, node)
        if node.kind in (SUMMARY_NODE_CONDITION, SUMMARY_NODE_MULTI_AREA_TOTAL):
            self._apply_condition_icon(item, node)
        if node.bold_columns:
            self._set_bold_columns(item, node.bold_columns)
        return item

    def _apply_condition_icon(
        self, item: QtWidgets.QTreeWidgetItem, node: ConditionSummaryNode
    ) -> None:
        item.setIcon(
            _COL_NUMBER,
            make_condition_color_icon(
                node.color_fill,
                node.pattern,
                self._grayscale or not node.layer_visible,
            ),
        )

    def _populate_value_columns(
        self, item: QtWidgets.QTreeWidgetItem, node: ConditionSummaryNode
    ) -> None:
        values = node.values
        text_by_key = {
            SUMMARY_COLUMN_NUMBER: values.number,
            SUMMARY_COLUMN_NAME: values.name,
            SUMMARY_COLUMN_HEIGHT: values.height,
            SUMMARY_COLUMN_AREA: values.area,
            SUMMARY_COLUMN_QUANTITY1: format_quantity_number(
                values.quantity1, values.uom1
            ),
            SUMMARY_COLUMN_UOM1: self._uom_text(values.quantity1, values.uom1),
            SUMMARY_COLUMN_QUANTITY2: format_quantity_number(
                values.quantity2, values.uom2
            ),
            SUMMARY_COLUMN_UOM2: self._uom_text(values.quantity2, values.uom2),
            SUMMARY_COLUMN_QUANTITY3: format_quantity_number(
                values.quantity3, values.uom3
            ),
            SUMMARY_COLUMN_UOM3: self._uom_text(values.quantity3, values.uom3),
            SUMMARY_COLUMN_NOTES: values.notes,
        }
        for col, key in enumerate(self._column_keys):
            item.setText(col, text_by_key[key])
            item.setTextAlignment(col, self._alignment_for_column(key))

    def _alignment_for_column(self, column_key: str) -> QtCore.Qt.Alignment:
        if column_key in _RIGHT_ALIGNED_COLUMN_KEYS:
            return _RIGHT_CELL_ALIGNMENT
        return _LEFT_CELL_ALIGNMENT

    def _uom_text(self, quantity: float, uom_code: int) -> str:
        if quantity == 0.0:
            return ""
        return self._uom_label_fn(uom_code)

    def _set_row_bold(self, item: QtWidgets.QTreeWidgetItem) -> None:
        for col in range(len(self._column_keys)):
            font = item.font(col)
            font.setBold(True)
            item.setFont(col, font)

    def _set_bold_columns(
        self, item: QtWidgets.QTreeWidgetItem, column_keys: tuple[str, ...]
    ) -> None:
        for col, key in enumerate(self._column_keys):
            if key in column_keys:
                font = item.font(col)
                font.setBold(True)
                item.setFont(col, font)

    def _show_context_menu(self, pos: QtCore.QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item:
            self.tree.setCurrentItem(item)
        menu = self.build_context_menu(item)
        exec_transient_menu(menu, self.tree.viewport().mapToGlobal(pos))

    def build_context_menu(
        self, item: QtWidgets.QTreeWidgetItem | None
    ) -> QtWidgets.QMenu:
        node = self._node_for_item(item)
        summary_owner = self._root_node
        copy_text = self._copyable_text(item)
        menu = QtWidgets.QMenu(self)
        copy_action = menu.addAction(CONDITION_SUMMARY_ACTION_COPY)
        ShortcutManager.apply_to_action(copy_action, ACTION_COPY)
        IconManager.apply_to_action(copy_action, ACTION_COPY)
        copy_action.setEnabled(self._copy_allowed() and self._can_copy_item(item))
        copy_action.triggered.connect(
            lambda _checked=False, text=copy_text: self._copy_context_text(text)
        )
        delete_action = menu.addAction(CONDITION_SUMMARY_ACTION_DELETE)
        ShortcutManager.apply_to_action(delete_action, ACTION_DELETE)
        IconManager.apply_to_action(delete_action, ACTION_DELETE)
        delete_action.setEnabled(self._can_delete_node(node) and self._delete_allowed())
        delete_action.triggered.connect(
            lambda _checked=False, owner=summary_owner: self._delete_context_node(
                node, owner
            )
        )
        menu.addSeparator()
        self._add_group_action(
            menu,
            CONDITION_SUMMARY_LABEL_GROUP_BY_AREA,
            self._grouping.by_area,
            lambda checked: self._request_grouping(
                ConditionSummaryGrouping(
                    by_page=self._grouping.by_page,
                    by_type=self._grouping.by_type,
                    by_area=checked,
                )
            ),
        )
        self._add_group_action(
            menu,
            CONDITION_SUMMARY_LABEL_GROUP_BY_TYPE,
            self._grouping.by_type,
            lambda checked: self._request_grouping(
                ConditionSummaryGrouping(
                    by_page=self._grouping.by_page,
                    by_type=checked,
                    by_area=self._grouping.by_area,
                )
            ),
        )
        self._add_group_action(
            menu,
            CONDITION_SUMMARY_LABEL_GROUP_BY_PAGE,
            self._grouping.by_page,
            lambda checked: self._request_grouping(
                ConditionSummaryGrouping(
                    by_page=checked,
                    by_type=self._grouping.by_type,
                    by_area=self._grouping.by_area,
                )
            ),
        )
        expand_action = menu.addAction(CONDITION_SUMMARY_ACTION_EXPAND_ALL)
        expand_action.triggered.connect(self.tree.expandAll)
        collapse_action = menu.addAction(CONDITION_SUMMARY_ACTION_COLLAPSE_ALL)
        collapse_action.triggered.connect(self.tree.collapseAll)
        return menu

    def _add_group_action(self, menu, text: str, checked: bool, callback) -> None:
        action = menu.addAction(text)
        action.setCheckable(True)
        action.setChecked(checked)
        action.toggled.connect(callback)

    def can_copy_current_row(self) -> bool:
        return self._copy_allowed() and self._can_copy_item(self.tree.currentItem())

    def can_delete_current_row(self) -> bool:
        return self._delete_allowed() and self._can_delete_node(
            self._node_for_item(self.tree.currentItem())
        )

    def copy_current_row(self) -> None:
        item = self.tree.currentItem()
        if not self._copy_allowed() or not self._can_copy_item(item):
            return
        text = self._copyable_text(item)
        QtWidgets.QApplication.clipboard().setText(text)

    def _copy_context_text(self, text: str) -> None:
        if self._copy_allowed() and text:
            QtWidgets.QApplication.clipboard().setText(text)

    def delete_current_row(self) -> None:
        self._delete_node(self._node_for_item(self.tree.currentItem()))

    def _can_copy_item(self, item: QtWidgets.QTreeWidgetItem | None) -> bool:
        node = self._node_for_item(item)
        return bool(node and node.copyable and self._copyable_text(item))

    def _copy_allowed(self) -> bool:
        return bool(self._copy_allowed_fn and self._copy_allowed_fn())

    def _copyable_text(self, item: QtWidgets.QTreeWidgetItem | None) -> str:
        if item is None:
            return ""
        values = [
            item.text(col).strip()
            for col in range(self.tree.columnCount())
            if item.text(col).strip()
        ]
        return "\t".join(values)

    @staticmethod
    def _can_delete_node(node: ConditionSummaryNode | None) -> bool:
        return bool(node and node.deletable and node.condition_uid)

    def _delete_node(self, node: ConditionSummaryNode | None) -> None:
        if self._delete_allowed() and self._can_delete_node(node):
            self.delete_requested.emit([node.condition_uid])

    def _delete_context_node(
        self,
        node: ConditionSummaryNode | None,
        summary_owner: ConditionSummaryNode | None,
    ) -> None:
        if self._root_node is summary_owner:
            self._delete_node(node)

    def _delete_allowed(self) -> bool:
        return bool(self._delete_allowed_fn and self._delete_allowed_fn())

    def _node_for_item(
        self, item: QtWidgets.QTreeWidgetItem | None
    ) -> ConditionSummaryNode | None:
        if item is None:
            return None
        node = item.data(_COL_NUMBER, _NODE_ROLE)
        return node if isinstance(node, ConditionSummaryNode) else None
