from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui

from ..texts import (
    AREA_COMBO_LABEL_ALL_AREAS,
    AREA_COMBO_LABEL_AREAS_NOT_READ,
    AREA_COMBO_LABEL_UNASSIGNED,
)
from .tree_popup_combo import TreePopupComboBoxBase

if TYPE_CHECKING:
    from ...domain.entities.area import BidArea

_ITEM_ROLE_UID = QtCore.Qt.ItemDataRole.UserRole


class AreaComboBox(TreePopupComboBoxBase):
    area_activated = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._open_popup_on_line_edit_press()
        self._area_items: dict[str, QtGui.QStandardItem] = {}
        self._selected_uid: str = ""
        self._is_unread = False
        self._block_signals: bool = False
        self._tree.clicked.connect(self._on_tree_clicked)

    def load_areas(
        self,
        areas: list[BidArea],
        areas_with_takeoff: set[str] | None = None,
        selected_uid: str | None = None,
    ) -> None:
        self._block_signals = True
        self._is_unread = False
        self._model.clear()
        self._area_items.clear()
        takeoff_set = areas_with_takeoff or set()
        root = self._model.invisibleRootItem()
        self._add_item(root, "", AREA_COMBO_LABEL_ALL_AREAS, bold=False)
        self._add_item(root, "0", AREA_COMBO_LABEL_UNASSIGNED, bold="0" in takeoff_set)
        by_parent: dict[str, list[BidArea]] = {}
        for area in areas:
            key = area.parent_uid or ""
            by_parent.setdefault(key, []).append(area)
        for children in by_parent.values():
            children.sort(key=lambda a: a.sequence)

        def _add_children(parent_item: QtGui.QStandardItem, parent_uid: str) -> None:
            for area in by_parent.get(parent_uid, []):
                item = self._add_item(
                    parent_item, area.uid, area.name, bold=area.uid in takeoff_set
                )
                _add_children(item, area.uid)

        _add_children(root, "")
        self._block_signals = False
        target = selected_uid if selected_uid is not None else self._selected_uid
        if (target or "") not in self._area_items:
            target = ""
        self.set_current_area_uid(target or "")

    def _add_item(
        self,
        parent: QtGui.QStandardItem,
        uid: str,
        name: str,
        bold: bool,
    ) -> QtGui.QStandardItem:
        item = QtGui.QStandardItem(name)
        item.setData(uid, _ITEM_ROLE_UID)
        item.setEditable(False)
        item.setSelectable(False)
        if bold:
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        parent.appendRow(item)
        self._area_items[uid] = item
        return item

    def _on_tree_clicked(self, index: QtCore.QModelIndex) -> None:
        item = self._model.itemFromIndex(index)
        if not item:
            return
        uid = item.data(_ITEM_ROLE_UID)
        if uid is None:
            return
        self.hidePopup()
        self._select_uid(uid, emit=True)

    def _select_uid(self, uid: str, emit: bool) -> None:
        self._selected_uid = uid or ""
        self._sync_popup_current_item()
        self._update_display_text()
        if emit and not self._block_signals:
            self.area_activated.emit(self._selected_uid)

    def _sync_popup_current_item(self) -> None:
        item = self._area_items.get(self._selected_uid)
        index = item.index() if item is not None else QtCore.QModelIndex()
        selection_model = self._tree.selectionModel()
        selection_model.setCurrentIndex(
            index,
            QtCore.QItemSelectionModel.SelectionFlag.NoUpdate,
        )
        selection_model.clearSelection()

    def _update_display_text(self) -> None:
        item = self._area_items.get(self._selected_uid)
        if self._is_unread:
            self.setEditText(AREA_COMBO_LABEL_AREAS_NOT_READ)
        elif item:
            self.setEditText(item.text())
        else:
            self.setEditText("")

    def set_current_area_uid(self, uid: str | None) -> None:
        target = uid or ""
        if target not in self._area_items:
            target = ""
        self._select_uid(target, emit=False)

    def get_current_area_uid(self) -> str:
        return self._selected_uid or ""

    def update_bold_states(self, areas_with_takeoff: set[str]) -> None:
        for uid, item in self._area_items.items():
            if uid == "":
                continue
            font = item.font()
            font.setBold(uid in areas_with_takeoff)
            item.setFont(font)

    def show_unread(self) -> None:
        self.clear_areas()
        self._is_unread = True
        self._update_display_text()

    def clear_areas(self) -> None:
        self._block_signals = True
        self._is_unread = False
        self._model.clear()
        self._area_items.clear()
        self._select_uid("", emit=False)
        self._block_signals = False

    def cleanup(self) -> None:
        self._tree.clicked.disconnect(self._on_tree_clicked)
        self._model.clear()
        self._area_items = None
        self._selected_uid = ""
        self.cleanup_popup()
