from typing import Dict, Iterable, Optional, Set
from PySide6 import QtCore, QtGui, QtWidgets

FOLDER_KIND = "folder"


class PageTreeExpansionMemory:
    def __init__(self) -> None:
        self._expanded: Dict[str, bool] = {}
        self._collapsed_on_path: Set[str] = set()
        self._selection_uid: Optional[str] = None

    def reset(self) -> None:
        self._expanded.clear()
        self._collapsed_on_path.clear()
        self._selection_uid = None

    def observe_selection(self, page_uid: Optional[str]) -> None:
        if page_uid != self._selection_uid:
            self._selection_uid = page_uid
            self._collapsed_on_path.clear()

    def prune(self, node_ids: Iterable[str]) -> None:
        present = set(node_ids)
        for node_id in list(self._expanded):
            if node_id not in present:
                del self._expanded[node_id]
        self._collapsed_on_path &= present

    def is_expanded(self, node_id: str, path: Set[str]) -> bool:
        if node_id in path and node_id not in self._collapsed_on_path:
            return True
        return self._expanded.get(node_id, False)

    def record(self, node_id: str, expanded: bool, path: Set[str]) -> None:
        self._expanded[node_id] = expanded
        if node_id not in path:
            return
        if expanded:
            self._collapsed_on_path.discard(node_id)
        else:
            self._collapsed_on_path.add(node_id)

    def remembered(self) -> Dict[str, bool]:
        return dict(self._expanded)


class PageTreeExpansionMixin:
    _kind_role: int
    _uid_role: int

    def _init_page_tree_expansion(self, kind_role: int, uid_role: int) -> None:
        self._kind_role = kind_role
        self._uid_role = uid_role
        self._expansion = PageTreeExpansionMemory()
        self._applying_expansion = False
        self._tree.expanded.connect(self._on_tree_node_expanded)
        self._tree.collapsed.connect(self._on_tree_node_collapsed)

    def _expansion_selected_page_uid(self) -> Optional[str]:
        raise NotImplementedError

    def reset_expansion_memory(self) -> None:
        self._expansion.reset()

    def remembered_expansion(self) -> Dict[str, bool]:
        return self._expansion.remembered()

    def _folder_items(self) -> list:
        found = []
        pending = [self._model.invisibleRootItem()]
        while pending:
            parent = pending.pop()
            for row in range(parent.rowCount()):
                child = parent.child(row)
                if child is not None and child.data(self._kind_role) == FOLDER_KIND:
                    found.append(child)
                    pending.append(child)
        return found

    def _folder_node_id(self, item: QtGui.QStandardItem) -> str:
        return str(item.data(self._uid_role))

    def _selection_path(self) -> Set[str]:
        item = self._page_items.get(self._expansion_selected_page_uid() or "")
        path = set()
        parent = item.parent() if item is not None else None
        while parent is not None:
            path.add(self._folder_node_id(parent))
            parent = parent.parent()
        return path

    def _sync_expansion_with_model(self, same_bid: bool) -> None:
        if same_bid:
            self._expansion.prune(
                self._folder_node_id(item) for item in self._folder_items()
            )
        else:
            self._expansion.reset()
        if self._popup is not None and self._popup.isVisible():
            self._apply_popup_expansion()
            self._scroll_popup_to_current_item()

    def _apply_popup_expansion(self) -> None:
        if self._tree is None:
            return
        self._expansion.observe_selection(self._expansion_selected_page_uid())
        path = self._selection_path()
        self._applying_expansion = True
        try:
            for item in self._folder_items():
                self._tree.setExpanded(
                    item.index(),
                    self._expansion.is_expanded(self._folder_node_id(item), path),
                )
        finally:
            self._applying_expansion = False

    def _scroll_popup_to_current_item(self) -> None:
        item = self._page_items.get(self._expansion_selected_page_uid() or "")
        if item is None or self._tree is None:
            return
        anchor = item
        parent = item.parent()
        while parent is not None:
            if not self._tree.isExpanded(parent.index()):
                anchor = parent
            parent = parent.parent()
        index = anchor.index()
        if not index.isValid():
            return
        self._tree.setCurrentIndex(index)
        self._tree.scrollTo(
            index,
            QtWidgets.QAbstractItemView.ScrollHint.PositionAtCenter,
        )

    def _on_tree_node_expanded(self, index: QtCore.QModelIndex) -> None:
        self._record_tree_node(index, True)

    def _on_tree_node_collapsed(self, index: QtCore.QModelIndex) -> None:
        self._record_tree_node(index, False)

    def _record_tree_node(self, index: QtCore.QModelIndex, expanded: bool) -> None:
        if self._applying_expansion or not index.isValid():
            return
        item = self._model.itemFromIndex(index)
        if item is None or item.data(self._kind_role) != FOLDER_KIND:
            return
        self._expansion.record(
            self._folder_node_id(item), expanded, self._selection_path()
        )
