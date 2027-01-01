from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, NamedTuple

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Signal
from shiboken6 import isValid

from ...application.utils.quantity_display import format_quantity_with_uom
from ...shared.texts import (
    CONDITION_SUMMARY_DTOS_LABEL_UNASSIGNED,
    CONDITION_SUMMARY_SERVICE_LABEL_CONDITIONS_PROJECT,
)
from ..config import COMPACT_SPACING, NO_MARGINS
from ..managers.context_menu_manager import ContextMenuManager
from ..managers.icon_manager import IconId, IconManager
from ..managers.shortcut_manager import ShortcutManager
from ..texts import (
    CONDITIONS_SIDEBAR_HEADER_NAME,
    CONDITIONS_SIDEBAR_HEADER_NO,
    CONDITIONS_SIDEBAR_HEADER_QTY_1,
    CONDITIONS_SIDEBAR_HEADER_QTY_2,
    CONDITIONS_SIDEBAR_HEADER_QTY_3,
    CONDITIONS_SIDEBAR_LABEL_CHANGE_PROPERTIES,
    CONDITIONS_SIDEBAR_LABEL_COLLAPSE_ALL_FOLDERS,
    CONDITIONS_SIDEBAR_LABEL_COLLAPSE_ALL_TYPES,
    CONDITIONS_SIDEBAR_LABEL_CONDITION,
    CONDITIONS_SIDEBAR_LABEL_COPY,
    CONDITIONS_SIDEBAR_LABEL_CUT,
    CONDITIONS_SIDEBAR_LABEL_DELETE,
    CONDITIONS_SIDEBAR_LABEL_DUPLICATE,
    CONDITIONS_SIDEBAR_LABEL_DUPLICATE_AND_REASSIGN_TAKEOFF,
    CONDITIONS_SIDEBAR_LABEL_EXPAND_ALL_FOLDERS,
    CONDITIONS_SIDEBAR_LABEL_EXPAND_ALL_TYPES,
    CONDITIONS_SIDEBAR_LABEL_FOLDER,
    CONDITIONS_SIDEBAR_LABEL_GROUP_BY_TYPE,
    CONDITIONS_SIDEBAR_LABEL_PASTE,
    CONDITIONS_SIDEBAR_LABEL_RENAME,
    CONDITIONS_SIDEBAR_LABEL_SELECT_OBJECTS,
    CONDITIONS_SIDEBAR_MENU_NEW,
    CONDITIONS_SIDEBAR_MESSAGE_CONDITION_ALREADY_EXISTS,
    CONDITIONS_SIDEBAR_MESSAGE_FOLDER_ALREADY_EXISTS,
    CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ,
    CONDITIONS_SIDEBAR_TITLE_DUPLICATE_CONDITION,
    CONDITIONS_SIDEBAR_TITLE_DUPLICATE_FOLDER,
    CONDITIONS_SIDEBAR_TITLE_SET_LAYER,
    CONDITIONS_SIDEBAR_TITLE_SET_TYPE,
    CONDITIONS_SIDEBAR_TOOLTIP_NEW_FOLDER,
)
from ..utils.compact_context_menu import populate_compact_context_menu
from ..utils.condition_icon import make_condition_color_icon
from ..utils.condition_tree_style import (
    apply_condition_tree_style,
    set_condition_tree_item_row_height,
)
from ..utils.messagebox import show_warning
from ..utils.qt_lifecycle import exec_transient_menu
from ..utils.theme import get_app_disabled_text_color
from ..utils.typed_name import (
    NameDelegate,
    TypedText,
    open_name_editor,
    typed_text,
)
from .readable_panel import ReadablePanel

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from ...domain.entities.cdn_type import CdnType
    from ...domain.entities.condition import Condition
    from ...domain.entities.condition_folder import BidConditionFolder
    from ...domain.entities.layer import BidLayer

_ITEM_ROLE = QtCore.Qt.ItemDataRole.UserRole
_SORT_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
_TYPE_ROOT = "root"
_TYPE_FOLDER = "folder"
_TYPE_CDN_TYPE = "cdn_type"
_TYPE_CONDITION = "condition"
_COL_NO = 0
_COL_NAME = 1
_COL_QTY1 = 2
_COL_QTY2 = 3
_COL_QTY3 = 4


class _TypedName(NamedTuple):
    kind: str | None
    uid: str
    field: TypedText


class _ConditionNameDelegate(NameDelegate):
    def eventFilter(self, editor: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if (
            event.type() == QtCore.QEvent.Type.FocusOut
            and QtWidgets.QApplication.mouseButtons()
            == QtCore.Qt.MouseButton.RightButton
            and self.parent().viewport().underMouse()
        ):
            return False
        return super().eventFilter(editor, event)


class _ConditionsTree(QtWidgets.QTreeWidget):
    def __init__(self, parent_sidebar: ConditionsSidebar):
        super().__init__(parent_sidebar)
        self._sidebar = parent_sidebar
        self._drag_uid: str | None = None
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.DragDrop)

    def event(self, event: QtCore.QEvent) -> bool:
        if (
            event.type() == QtCore.QEvent.Type.ShortcutOverride
            and not ShortcutManager.should_ignore_for_text_input()
            and self._sidebar._tree_shortcut_action_key(event) is not None
        ):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        action_key = self._sidebar._tree_shortcut_action_key(event)
        if action_key == "copy":
            self._sidebar._copy_selected_conditions()
        elif action_key == "cut":
            self._sidebar._cut_selected_conditions()
        elif action_key == "paste":
            self._sidebar._paste_copied_conditions()
        elif action_key == "duplicate":
            self._sidebar._on_duplicate_clicked()
        elif action_key == "delete":
            self._sidebar._on_delete_clicked()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def closeEditor(
        self,
        editor: QtWidgets.QWidget,
        hint: QtWidgets.QAbstractItemDelegate.EndEditHint,
    ) -> None:
        if self.currentColumn() != _COL_NAME:
            hint = QtWidgets.QAbstractItemDelegate.EndEditHint.NoHint
        super().closeEditor(editor, hint)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if (
            event.button() == QtCore.Qt.MouseButton.RightButton
            and self._sidebar._name_editor() is not None
        ):
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if not self.viewport().rect().contains(event.position().toPoint()):
            self._sidebar._focus_name_editor()

    def startDrag(self, supported_actions) -> None:
        if not self._sidebar._structure_edit_allowed:
            return
        items = self.selectedItems()
        if len(items) != 1:
            return
        data = items[0].data(_COL_NO, _ITEM_ROLE)
        if not data or data[0] != _TYPE_CONDITION:
            return
        self._drag_uid = data[1]
        try:
            super().startDrag(supported_actions)
        finally:
            self.cancel_drag()

    def cancel_drag(self) -> None:
        self._drag_uid = None

    def dragEnterEvent(self, event) -> None:
        if self._drag_uid:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        target = self.itemAt(event.position().toPoint())
        if (
            self._drag_uid
            and self._sidebar._structure_edit_allowed
            and self._is_valid_drop_target(target)
        ):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        if not self._drag_uid or not self._sidebar._structure_edit_allowed:
            event.ignore()
            return
        target = self.itemAt(event.position().toPoint())
        if not self._is_valid_drop_target(target):
            event.ignore()
            return
        data = target.data(_COL_NO, _ITEM_ROLE) if target else None
        folder_uid = data[1] if (data and data[0] == _TYPE_FOLDER) else ""
        condition_uid = self._drag_uid
        event.acceptProposedAction()
        self._sidebar._on_condition_folder_move(condition_uid, folder_uid)

    def _is_valid_drop_target(self, target: QtWidgets.QTreeWidgetItem | None) -> bool:
        if target is None:
            return False
        data = target.data(_COL_NO, _ITEM_ROLE)
        return bool(data and data[0] in (_TYPE_FOLDER, _TYPE_ROOT))


class _SortableItem(QtWidgets.QTreeWidgetItem):
    def __lt__(self, other: QtWidgets.QTreeWidgetItem) -> bool:
        tw = self.treeWidget()
        col = tw.sortColumn() if tw else 0
        my_val = self.data(col, _SORT_ROLE)
        other_val = (
            other.data(col, _SORT_ROLE) if isinstance(other, _SortableItem) else None
        )
        if my_val is not None and other_val is not None:
            is_name, other_is_name = isinstance(my_val, str), isinstance(other_val, str)
            if is_name != other_is_name:
                return is_name
            if is_name:
                return my_val.lower() < other_val.lower()
            return my_val < other_val
        return self.text(col) < other.text(col)


class ConditionsSidebar(ReadablePanel):
    condition_selected = Signal(str)
    create_requested = Signal(str)
    condition_folder_move_requested = Signal(str, str)
    condition_renamed = Signal(str, str)
    duplicate_requested = Signal(list)
    paste_requested = Signal(list, object)
    delete_requested = Signal(list)
    edit_requested = Signal(list)
    create_folder_requested = Signal(str)
    folder_renamed = Signal(str, str)
    typed_name_lost = Signal()
    typed_name_dropped = Signal()
    folder_delete_requested = Signal(list)
    condition_layer_change_requested = Signal(list, str)
    condition_type_change_requested = Signal(list, str)
    group_by_type_changed = Signal(bool)

    def __init__(self, parent: QtWidgets.QWidget, uom_label_fn=None):
        super().__init__(
            parent, CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ
        )
        self._uom_label_fn = uom_label_fn or (lambda _: "")
        self._condition_items: dict[str, QtWidgets.QTreeWidgetItem] = {}
        self._conditions: dict[str, Condition] = {}
        self._block_selection_signal = False
        self._tree_revision = 0
        self._duplicate_reassign_command_factory: (
            Callable[[Condition], Callable[[], None] | None] | None
        ) = None
        self._select_objects_command_factory: (
            Callable[[Condition], Callable[[], None] | None] | None
        ) = None
        self._selected_condition_uids: list[str] = []
        self._copied_condition_uids: list[str] = []
        self._condition_clipboard_cut: bool = False
        self._condition_clipboard_revision: int = 0
        self._duplicate_allowed: bool = False
        self._copy_allowed: bool = False
        self._delete_allowed: bool = False
        self._edit_allowed: bool = False
        self._properties_allowed: bool = False
        self._condition_edit_allowed: Callable[[str], bool] | None = None
        self._read_only_properties_allowed: bool = False
        self._create_allowed: bool = False
        self._create_folder_allowed: bool = False
        self._structure_edit_allowed: bool = False
        self._folder_items: dict[str, QtWidgets.QTreeWidgetItem] = {}
        self._folders: dict[str, BidConditionFolder] = {}
        self._project_name: str = ""
        self._grayscale: bool = False
        self._group_by_type: bool = True
        self._available_layers: list[BidLayer] = []
        self._available_condition_types: list[CdnType] = []
        self._selected_folder_uids: list[str] = []
        self._pending_folder_edit_uid: str | None = None
        self._pending_condition_select_uid: str | None = None
        self._open_type_group_keys: set[tuple[tuple[str, str], ...]] = set()
        self._block_item_changed: bool = False
        self._editing_folder: tuple[QtWidgets.QTreeWidgetItem, str, str] | None = None
        self._folder_editor_connected: bool = False
        self._build_ui()
        self._connect_signals()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self._content)
        layout.setContentsMargins(*NO_MARGINS)
        layout.setSpacing(COMPACT_SPACING)
        self.tree = _ConditionsTree(self)
        self.tree.setHeaderLabels(
            [
                CONDITIONS_SIDEBAR_HEADER_NO,
                CONDITIONS_SIDEBAR_HEADER_NAME,
                CONDITIONS_SIDEBAR_HEADER_QTY_1,
                CONDITIONS_SIDEBAR_HEADER_QTY_2,
                CONDITIONS_SIDEBAR_HEADER_QTY_3,
            ]
        )
        self.tree.setColumnCount(5)
        self.tree.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.tree.header().setMinimumSectionSize(30)
        header = self.tree.header()
        header.setStretchLastSection(False)
        for col in (_COL_NO, _COL_NAME, _COL_QTY1, _COL_QTY2, _COL_QTY3):
            header.setSectionResizeMode(
                col, QtWidgets.QHeaderView.ResizeMode.Interactive
            )
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        header.resizeSection(_COL_NO, 90)
        header.resizeSection(_COL_NAME, 100)
        header.resizeSection(_COL_QTY1, 50)
        header.resizeSection(_COL_QTY2, 50)
        header.resizeSection(_COL_QTY3, 50)
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        apply_condition_tree_style(self.tree)
        self.tree.setItemDelegate(_ConditionNameDelegate(self.tree))
        self.tree.setAnimated(False)
        self.tree.setSortingEnabled(True)
        self.tree.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tree.header().setSortIndicatorShown(True)
        self.tree.sortByColumn(_COL_NO, QtCore.Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.tree, 1)
        button_bar = QtWidgets.QHBoxLayout()
        button_bar.setContentsMargins(*NO_MARGINS)
        self._new_btn = QtWidgets.QPushButton("", self)
        IconManager.apply(self._new_btn, IconId.ADD)
        self._new_btn.setEnabled(False)
        self._new_btn.clicked.connect(self._on_new_clicked)
        self._edit_btn = QtWidgets.QPushButton("", self)
        IconManager.apply(self._edit_btn, IconId.EDIT)
        self._edit_btn.setEnabled(False)
        self._edit_btn.clicked.connect(self._on_edit_clicked)
        self._delete_btn = QtWidgets.QPushButton("", self)
        IconManager.apply(self._delete_btn, IconId.DELETE)
        self._delete_btn.setEnabled(False)
        self._delete_btn.clicked.connect(self._on_delete_clicked)
        self._duplicate_btn = QtWidgets.QPushButton("", self)
        IconManager.apply(self._duplicate_btn, IconId.COPY)
        self._duplicate_btn.setEnabled(False)
        self._duplicate_btn.clicked.connect(self._on_duplicate_clicked)
        self._new_folder_btn = QtWidgets.QPushButton("", self)
        IconManager.apply(self._new_folder_btn, IconId.NEW_FOLDER)
        self._new_folder_btn.setToolTip(CONDITIONS_SIDEBAR_TOOLTIP_NEW_FOLDER)
        self._new_folder_btn.setEnabled(False)
        self._new_folder_btn.clicked.connect(self._on_new_folder_clicked)
        button_bar.addWidget(self._new_btn)
        button_bar.addWidget(self._edit_btn)
        button_bar.addWidget(self._delete_btn)
        button_bar.addWidget(self._duplicate_btn)
        button_bar.addWidget(self._new_folder_btn)
        button_bar.addStretch()
        layout.addLayout(button_bar)

    def _connect_signals(self) -> None:
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)

    @staticmethod
    def _tree_shortcut_action_key(event: QtGui.QKeyEvent) -> str | None:
        sequence = QtGui.QKeySequence(event.keyCombination())
        for action_key in ("copy", "cut", "paste", "duplicate", "delete"):
            if sequence == ShortcutManager.sequence(action_key):
                return action_key
        return None

    def _on_selection_changed(self) -> None:
        if self._block_selection_signal:
            return
        self._emit_selected_conditions()

    def _on_item_clicked(self, item: QtWidgets.QTreeWidgetItem, _column: int) -> None:
        if self._block_selection_signal:
            return
        if not item.isSelected():
            return
        data = item.data(_COL_NO, _ITEM_ROLE)
        if data and data[0] == _TYPE_CONDITION:
            self.condition_selected.emit(data[1])

    def _emit_selected_conditions(self) -> None:
        self._sync_button_states()
        active_uid = self.get_active_condition_uid()
        if active_uid:
            self.condition_selected.emit(active_uid)
        else:
            self.condition_selected.emit("")

    def _sync_button_states(self) -> None:
        items = self.tree.selectedItems()
        selected_cond_uids: list[str] = []
        selected_folder_uids: list[str] = []
        for item in items:
            data = item.data(_COL_NO, _ITEM_ROLE)
            if not data:
                continue
            if data[0] == _TYPE_CONDITION:
                selected_cond_uids.append(data[1])
            elif data[0] == _TYPE_FOLDER:
                selected_folder_uids.append(data[1])
        self._selected_condition_uids = selected_cond_uids
        self._selected_folder_uids = selected_folder_uids
        has_cond = len(selected_cond_uids) > 0
        has_folder = len(selected_folder_uids) > 0
        single_cond = len(selected_cond_uids) == 1
        can_edit_selected = single_cond and self.is_condition_placeable(
            selected_cond_uids[0]
        )
        self._duplicate_btn.setEnabled(has_cond and self._duplicate_allowed)
        self._delete_btn.setEnabled(
            (has_cond and self._delete_allowed)
            or (has_folder and self._structure_edit_allowed)
        )
        self._edit_btn.setEnabled(
            can_edit_selected and self._properties_allowed_for(selected_cond_uids[0])
        )

    def _properties_allowed_for(self, condition_uid: str) -> bool:
        if self._read_only_properties_allowed:
            return True
        check = self._condition_edit_allowed
        if check is None:
            return self._properties_allowed
        return bool(check(condition_uid))

    def get_selected_condition_uids(self) -> list[str]:
        return self._selected_condition_uids[:]

    def get_active_condition_uid(self) -> str | None:
        current = self.tree.currentItem()
        if current is not None and current.isSelected():
            data = current.data(_COL_NO, _ITEM_ROLE)
            if data and data[0] == _TYPE_CONDITION:
                return data[1]
        return (
            self._selected_condition_uids[-1] if self._selected_condition_uids else None
        )

    def collect_ordered_condition_uids(self) -> list[str]:
        ordered: list[str] = []
        for item in self._iter_child_items(self.tree.invisibleRootItem()):
            data = item.data(_COL_NO, _ITEM_ROLE)
            if data and data[0] == _TYPE_CONDITION:
                ordered.append(data[1])
        return ordered

    def _iter_child_items(
        self, parent: QtWidgets.QTreeWidgetItem
    ) -> Iterator[QtWidgets.QTreeWidgetItem]:
        for index in range(parent.childCount()):
            child = parent.child(index)
            yield child
            yield from self._iter_child_items(child)

    def get_condition_name(self, condition_uid: str) -> str:
        cond = self._conditions.get(condition_uid)
        return cond.name if cond else condition_uid

    def load_conditions(
        self,
        conditions: dict[str, Condition],
        folders: dict[str, BidConditionFolder],
        project_name: str,
        grayscale: bool = False,
    ) -> None:
        same_project = self._project_name == project_name
        self._conditions = conditions
        self._folders = folders
        self._project_name = project_name
        self._grayscale = grayscale
        self._rebuild_tree(preserve_scroll=same_project)

    def apply_layer_visibility_state(
        self,
        conditions: dict[str, Condition],
        grayscale: bool = False,
        layer_uid: str | None = None,
    ) -> None:
        self._conditions = conditions
        self._grayscale = grayscale
        layer_key = str(layer_uid) if layer_uid is not None else None
        updates_enabled = self.tree.updatesEnabled()
        item_changes_blocked = self._block_item_changed
        self.tree.setUpdatesEnabled(False)
        self._block_item_changed = True
        try:
            for condition_uid, item in self._condition_items.items():
                condition = conditions.get(condition_uid)
                if not condition:
                    continue
                if (
                    layer_key is not None
                    and str(condition.layer_uid or "") != layer_key
                ):
                    continue
                item.setIcon(
                    _COL_NO,
                    make_condition_color_icon(
                        condition.color_fill,
                        condition.pattern,
                        grayscale or not condition.layer_visible,
                    ),
                )
                self._apply_condition_item_placeable_state(
                    item, condition.layer_visible
                )
        finally:
            self.tree.setUpdatesEnabled(updates_enabled)
            self._block_item_changed = item_changes_blocked
        self._sync_button_states()

    def _name_column(self) -> int:
        return _COL_NAME if self._editing_folder is None else _COL_NO

    def _name_editor(self) -> QtWidgets.QLineEdit | None:
        return open_name_editor(self.tree, self._name_column())

    def _focus_name_editor(self) -> None:
        editor = self._name_editor()
        if editor is not None:
            editor.setFocus()

    def _typed_name(self) -> _TypedName | None:
        field = typed_text(self.tree, self._name_column())
        if field is None:
            return None
        return _TypedName(*self._item_kind_uid(self.tree.currentItem()), field)

    def _continue_typed_name(self, typed: _TypedName) -> None:
        is_folder = typed.kind == _TYPE_FOLDER
        can_continue = (
            typed.uid in self._folder_items
            if is_folder
            else self.is_condition_placeable(typed.uid)
        )
        if not can_continue:
            self._drop_typed_name(typed)
            return
        if not (self._structure_edit_allowed if is_folder else self._edit_allowed):
            if typed.field.is_new():
                self.typed_name_lost.emit()
            return
        if is_folder:
            self._open_folder_editor(typed.uid)
        else:
            self._open_name_editor(self._condition_items[typed.uid], _COL_NAME)
        typed.field.put_back(self._name_editor())

    def _drop_typed_name(self, typed: _TypedName | None) -> None:
        if typed is not None and typed.field.is_new():
            self.typed_name_dropped.emit()

    def _rebuild_tree(self, preserve_scroll: bool = True) -> None:
        typed_name = self._typed_name()
        self._tree_revision += 1
        self.tree.cancel_drag()
        self._cancel_folder_edit()
        had_tree = self.tree.topLevelItemCount() > 0
        preserve_tree_state = preserve_scroll and had_tree
        if not preserve_tree_state:
            self._open_type_group_keys = set()
        expanded_keys = self._expanded_item_keys() | self._open_type_group_keys
        scroll_value = self.tree.verticalScrollBar().value() if preserve_scroll else 0
        selected_conditions = (
            self._selected_condition_uids[:] if preserve_tree_state else []
        )
        selected_folders = self._selected_folder_uids[:] if preserve_tree_state else []
        current_key = self._item_kind_uid(self.tree.currentItem())
        sorting_enabled = self.tree.isSortingEnabled()
        updates_enabled = self.tree.updatesEnabled()
        signals_blocked = self.tree.signalsBlocked()
        item_changes_blocked = self._block_item_changed
        self.tree.setSortingEnabled(False)
        self.tree.setUpdatesEnabled(False)
        self._block_item_changed = True
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self._condition_items.clear()
            self._folder_items.clear()
            self._selected_condition_uids = []
            self._selected_folder_uids = []
            root = self._add_tree_root_item()
            conds_by_folder = self._conditions_by_folder()
            children_by_parent = self._folders_by_parent()
            self._build_folder_tree(
                root, children_by_parent, conds_by_folder, None, self._grayscale
            )
            no_folder_conds = conds_by_folder.get(None, [])
            if no_folder_conds:
                self._add_condition_group(root, no_folder_conds, self._grayscale)
        finally:
            self.tree.blockSignals(signals_blocked)
            self.tree.setSortingEnabled(sorting_enabled)
            self.tree.setUpdatesEnabled(updates_enabled)
            self._block_item_changed = item_changes_blocked
        if preserve_tree_state:
            self._restore_expanded_item_keys(expanded_keys)
        else:
            self.tree.expandAll()
        self.tree.doItemsLayout()
        self._restore_selection_after_rebuild(
            selected_conditions,
            selected_folders,
            current_key,
            scroll_value if preserve_scroll else None,
        )
        if typed_name is None:
            self._start_pending_folder_edit()
        else:
            self._pending_folder_edit_uid = None
            self._continue_typed_name(typed_name)
        self._sync_button_states()

    def _add_tree_root_item(self) -> _SortableItem:
        root = _SortableItem(
            [
                CONDITION_SUMMARY_SERVICE_LABEL_CONDITIONS_PROJECT.format(
                    project_name=self._project_name
                )
            ]
        )
        set_condition_tree_item_row_height(root, self.tree.columnCount())
        root.setData(_COL_NO, _ITEM_ROLE, (_TYPE_ROOT, ""))
        root.setFlags(
            QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
        )
        bold_font = root.font(0)
        bold_font.setBold(True)
        root.setFont(0, bold_font)
        self.tree.addTopLevelItem(root)
        root.setFirstColumnSpanned(True)
        return root

    def _conditions_by_folder(self) -> dict[str | None, list[Condition]]:
        conds_by_folder: dict[str | None, list[Condition]] = defaultdict(list)
        for cond in self._conditions.values():
            fuid = cond.folder_uid
            if fuid and fuid in self._folders:
                conds_by_folder[fuid].append(cond)
            else:
                conds_by_folder[None].append(cond)
        return conds_by_folder

    def _folders_by_parent(self) -> dict[str | None, list[BidConditionFolder]]:
        children_by_parent: dict[str | None, list[BidConditionFolder]] = defaultdict(
            list
        )
        for folder in self._folders.values():
            parent = folder.parent_uid if folder.parent_uid in self._folders else None
            children_by_parent[parent].append(folder)
        return children_by_parent

    def _restore_selection_after_rebuild(
        self,
        selected_conditions: list[str],
        selected_folders: list[str],
        current_key: tuple[str | None, str],
        scroll_value: int | None,
    ) -> None:
        pending_condition = self._pending_condition_select_uid
        self._pending_condition_select_uid = None
        if pending_condition:
            self.highlight_conditions({pending_condition})
            return
        if selected_conditions or selected_folders:
            self._restore_context_selection(
                selected_conditions, selected_folders, current_key=current_key
            )
        if scroll_value is not None:
            self.tree.verticalScrollBar().setValue(scroll_value)

    def _start_pending_folder_edit(self) -> None:
        pending = self._pending_folder_edit_uid
        self._pending_folder_edit_uid = None
        if (
            pending
            and pending in self._folder_items
            and self.tree.isVisible()
            and self.tree.isEnabled()
        ):
            self.start_folder_edit(pending)

    def _expanded_item_keys(self) -> set[tuple[tuple[str, str], ...]]:
        keys: set[tuple[tuple[str, str], ...]] = set()
        for item in self._iter_child_items(self.tree.invisibleRootItem()):
            if item.isExpanded():
                keys.add(self._item_path_key(item))
        return keys

    def _restore_expanded_item_keys(
        self, keys: set[tuple[tuple[str, str], ...]]
    ) -> None:
        for item in self._iter_child_items(self.tree.invisibleRootItem()):
            kind, _uid = self._item_kind_uid(item)
            item.setExpanded(kind == _TYPE_ROOT or self._item_path_key(item) in keys)

    def _item_path_key(
        self, item: QtWidgets.QTreeWidgetItem
    ) -> tuple[tuple[str, str], ...]:
        parts: list[tuple[str, str]] = []
        current = item
        while current is not None:
            kind, uid = self._item_kind_uid(current)
            if kind:
                parts.append((kind, uid or current.text(_COL_NO)))
            current = current.parent()
        return tuple(reversed(parts))

    def set_available_layers(self, layers: list[BidLayer]) -> None:
        self._available_layers = list(layers or [])

    def set_available_condition_types(self, condition_types: list[CdnType]) -> None:
        self._available_condition_types = sorted(
            condition_types or [], key=lambda cdn_type: cdn_type.name.lower()
        )

    def is_group_by_type_enabled(self) -> bool:
        return self._group_by_type

    def set_group_by_type(self, enabled: bool, notify: bool = True) -> None:
        enabled = bool(enabled)
        if self._group_by_type == enabled:
            return
        selected_conditions = self._selected_condition_uids[:]
        selected_folders = self._selected_folder_uids[:]
        self._group_by_type = enabled
        if not enabled:
            self._open_type_group_keys = {
                key
                for key in self._expanded_item_keys()
                if key[-1][0] == _TYPE_CDN_TYPE
            }
        if self._project_name or self._conditions or self._folders:
            self._rebuild_tree()
            if self._name_editor() is None:
                self._restore_context_selection(selected_conditions, selected_folders)
        if enabled:
            self._open_type_group_keys = set()
        if notify:
            self.group_by_type_changed.emit(enabled)

    def _restore_context_selection(
        self,
        condition_uids: list[str],
        folder_uids: list[str],
        *,
        current_key: tuple[str | None, str] | None = None,
    ) -> None:
        self._block_selection_signal = True
        try:
            self.tree.clearSelection()
            first_item = None
            for uid in folder_uids:
                item = self._folder_items.get(uid)
                if item:
                    item.setSelected(True)
                    first_item = first_item or item
            for uid in condition_uids:
                item = self._condition_items.get(uid)
                if item:
                    item.setSelected(True)
                    first_item = first_item or item
            current_item = first_item
            if current_key is not None:
                kind, uid = current_key
                current_item = None
                if kind == _TYPE_CONDITION:
                    current_item = self._condition_items.get(uid)
                elif kind == _TYPE_FOLDER:
                    current_item = self._folder_items.get(uid)
            if current_item is None or not self._item_has_collapsed_parent(
                current_item
            ):
                self.tree.setCurrentItem(
                    current_item,
                    _COL_NO,
                    QtCore.QItemSelectionModel.SelectionFlag.NoUpdate,
                )
        finally:
            self._block_selection_signal = False
        self._sync_button_states()

    def _build_folder_tree(
        self,
        parent_item: QtWidgets.QTreeWidgetItem,
        children_by_parent: dict[str | None, list[BidConditionFolder]],
        conds_by_folder: dict[str | None, list[Condition]],
        parent_uid: str | None,
        grayscale: bool,
    ) -> None:
        for folder in children_by_parent.get(parent_uid, []):
            folder_item = _SortableItem([folder.name])
            set_condition_tree_item_row_height(folder_item, self.tree.columnCount())
            folder_item.setData(_COL_NO, _ITEM_ROLE, (_TYPE_FOLDER, folder.uid))
            folder_item.setData(_COL_NO, _SORT_ROLE, folder.name)
            folder_item.setFlags(
                QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
            )
            folder_font = folder_item.font(0)
            folder_font.setBold(True)
            folder_item.setFont(0, folder_font)
            IconManager.apply_to_item(folder_item, _COL_NO, IconId.FOLDER)
            parent_item.addChild(folder_item)
            folder_item.setFirstColumnSpanned(True)
            self._folder_items[folder.uid] = folder_item
            self._build_folder_tree(
                folder_item,
                children_by_parent,
                conds_by_folder,
                folder.uid,
                grayscale,
            )
            folder_conditions = conds_by_folder.get(folder.uid, [])
            if folder_conditions:
                self._add_condition_group(folder_item, folder_conditions, grayscale)

    def _add_condition_group(
        self,
        parent_item: QtWidgets.QTreeWidgetItem,
        conditions: list[Condition],
        grayscale: bool,
    ) -> None:
        if self._group_by_type:
            self._build_cdn_type_groups(parent_item, conditions, grayscale)
            return
        for cond in conditions:
            parent_item.addChild(self._create_condition_item(cond, grayscale))

    def _build_cdn_type_groups(
        self,
        parent_item: QtWidgets.QTreeWidgetItem,
        conditions: list[Condition],
        grayscale: bool = False,
    ) -> None:
        by_cdn: dict[str | None, list[Condition]] = defaultdict(list)
        for cond in conditions:
            by_cdn[cond.cdn_type_uid].append(cond)
        cdn_name_map: dict[str | None, str] = {}
        for cdn_uid, conds in by_cdn.items():
            if cdn_uid:
                cdn_name_map[cdn_uid] = conds[0].cdn_type_name
            else:
                cdn_name_map[cdn_uid] = CONDITION_SUMMARY_DTOS_LABEL_UNASSIGNED
        sorted_keys = sorted(
            by_cdn.keys(),
            key=lambda k: cdn_name_map.get(k, "\xff"),
        )
        for cdn_uid in sorted_keys:
            group_conds = by_cdn[cdn_uid]
            group_name = cdn_name_map.get(
                cdn_uid, CONDITION_SUMMARY_DTOS_LABEL_UNASSIGNED
            )
            group_item = _SortableItem([group_name])
            set_condition_tree_item_row_height(group_item, self.tree.columnCount())
            group_item.setData(_COL_NO, _ITEM_ROLE, (_TYPE_CDN_TYPE, cdn_uid or ""))
            group_item.setData(_COL_NO, _SORT_ROLE, group_name)
            group_item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
            group_font = group_item.font(_COL_NO)
            group_font.setBold(True)
            group_item.setFont(_COL_NO, group_font)
            parent_item.addChild(group_item)
            group_item.setFirstColumnSpanned(True)
            for cond in group_conds:
                group_item.addChild(self._create_condition_item(cond, grayscale))

    def _create_condition_item(
        self, cond: Condition, grayscale: bool
    ) -> QtWidgets.QTreeWidgetItem:
        display_name = cond.name
        item = _SortableItem([str(cond.ref_no), display_name, "", "", ""])
        set_condition_tree_item_row_height(item, self.tree.columnCount())
        item.setData(_COL_NO, _ITEM_ROLE, (_TYPE_CONDITION, cond.uid))
        item.setData(_COL_NO, _SORT_ROLE, cond.ref_no)
        item.setData(_COL_NAME, _SORT_ROLE, display_name)
        item.setIcon(
            _COL_NO,
            make_condition_color_icon(
                cond.color_fill,
                cond.pattern,
                grayscale or not cond.layer_visible,
            ),
        )
        self._apply_condition_item_placeable_state(item, cond.layer_visible)
        item.setTextAlignment(_COL_NO, QtCore.Qt.AlignmentFlag.AlignRight)
        item.setTextAlignment(_COL_QTY1, QtCore.Qt.AlignmentFlag.AlignRight)
        item.setTextAlignment(_COL_QTY2, QtCore.Qt.AlignmentFlag.AlignRight)
        item.setTextAlignment(_COL_QTY3, QtCore.Qt.AlignmentFlag.AlignRight)
        self._condition_items[cond.uid] = item
        return item

    def _apply_condition_item_placeable_state(
        self, item: QtWidgets.QTreeWidgetItem, placeable: bool
    ) -> None:
        flags = (
            QtCore.Qt.ItemFlag.ItemIsEnabled
            | QtCore.Qt.ItemFlag.ItemIsSelectable
            | QtCore.Qt.ItemFlag.ItemIsDragEnabled
        )
        if placeable:
            flags |= QtCore.Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        self._apply_condition_item_text_color(item, placeable)

    def _apply_condition_item_text_color(
        self, item: QtWidgets.QTreeWidgetItem, placeable: bool
    ) -> None:
        brush = (
            QtGui.QBrush() if placeable else QtGui.QBrush(get_app_disabled_text_color())
        )
        for col in range(self.tree.columnCount()):
            item.setForeground(col, brush)

    def _refresh_condition_text_colors(self) -> None:
        item_changes_blocked = self._block_item_changed
        self._block_item_changed = True
        try:
            for uid, item in self._condition_items.items():
                condition = self._conditions.get(uid)
                if condition is not None:
                    self._apply_condition_item_text_color(item, condition.layer_visible)
        finally:
            self._block_item_changed = item_changes_blocked

    def is_condition_placeable(self, condition_uid: str) -> bool:
        condition = self._conditions.get(condition_uid)
        return bool(condition and condition.layer_visible)

    def update_quantities(
        self,
        quantities: dict[str, tuple[float, float, float]],
        partial: bool = False,
    ) -> None:
        updates_enabled = self.tree.updatesEnabled()
        item_changes_blocked = self._block_item_changed
        self.tree.setUpdatesEnabled(False)
        self._block_item_changed = True
        try:
            items_to_update = (
                (
                    (uid, self._condition_items[uid])
                    for uid in quantities
                    if uid in self._condition_items
                )
                if partial
                else self._condition_items.items()
            )
            for cond_uid, item in items_to_update:
                cond = self._conditions.get(cond_uid)
                uom_codes = (
                    cond.uom1 if cond else 0,
                    cond.uom2 if cond else 0,
                    cond.uom3 if cond else 0,
                )
                qtys = quantities.get(cond_uid, (0.0, 0.0, 0.0))
                for col, (val, uom_code) in enumerate(
                    zip(qtys, uom_codes, strict=False), start=_COL_QTY1
                ):
                    text = format_quantity_with_uom(val, uom_code, self._uom_label_fn)
                    item.setText(col, text)
                    item.setData(col, _SORT_ROLE, val)
        finally:
            self.tree.setUpdatesEnabled(updates_enabled)
            self._block_item_changed = item_changes_blocked

    def _reveal_item_if_needed(self, item: QtWidgets.QTreeWidgetItem) -> None:
        QtWidgets.QApplication.sendPostedEvents(
            self.tree, QtCore.QEvent.Type.LayoutRequest
        )
        rect = self.tree.visualItemRect(item)
        viewport_rect = self.tree.viewport().rect()
        if (
            rect.isValid()
            and rect.top() >= viewport_rect.top()
            and rect.bottom() <= viewport_rect.bottom()
        ):
            return
        if rect.isValid() and rect.top() < viewport_rect.top():
            self.tree.scrollToItem(
                item,
                QtWidgets.QAbstractItemView.ScrollHint.PositionAtTop,
            )
            return
        self.tree.scrollToItem(
            item,
            QtWidgets.QAbstractItemView.ScrollHint.PositionAtBottom,
        )

    def _expand_item_path(self, item: QtWidgets.QTreeWidgetItem) -> None:
        parents: list[QtWidgets.QTreeWidgetItem] = []
        parent = item.parent()
        while parent is not None:
            parents.append(parent)
            parent = parent.parent()
        for parent in reversed(parents):
            parent.setExpanded(True)

    def _item_has_collapsed_parent(self, item: QtWidgets.QTreeWidgetItem) -> bool:
        parent = item.parent()
        while parent is not None:
            if not parent.isExpanded():
                return True
            parent = parent.parent()
        return False

    def highlight_conditions(
        self, condition_uids: set[str], reveal: bool = True
    ) -> None:
        ordered_uids = list(condition_uids)
        if not reveal:
            active_uid = self.get_active_condition_uid()
            if active_uid in condition_uids:
                ordered_uids.remove(active_uid)
                ordered_uids.insert(0, active_uid)
        self._block_selection_signal = True
        try:
            self.tree.clearSelection()
            first = self._name_editor() is None
            for uid in ordered_uids:
                item = self._condition_items.get(uid)
                if item:
                    item.setSelected(True)
                    if first:
                        if reveal:
                            self._expand_item_path(item)
                            self.tree.doItemsLayout()
                            self.tree.setCurrentItem(item)
                            self._reveal_item_if_needed(item)
                        elif not self._item_has_collapsed_parent(item):
                            self.tree.setCurrentItem(item)
                        first = False
        finally:
            self._block_selection_signal = False
        self._sync_button_states()

    def set_create_enabled(self, enabled: bool) -> None:
        self._create_allowed = enabled
        self._new_btn.setEnabled(enabled)

    def set_create_folder_enabled(self, enabled: bool) -> None:
        self._create_folder_allowed = enabled
        self._structure_edit_allowed = enabled
        self._new_folder_btn.setEnabled(enabled)
        self._sync_button_states()

    def set_duplicate_enabled(self, enabled: bool) -> None:
        self._duplicate_allowed = enabled
        self._duplicate_btn.setEnabled(
            enabled and len(self._selected_condition_uids) > 0
        )

    def set_copy_enabled(self, enabled: bool) -> None:
        self._copy_allowed = enabled

    def set_edit_enabled(
        self,
        enabled: bool,
        read_only_enabled: bool = False,
        condition_edit_allowed: Callable[[str], bool] | None = None,
    ) -> None:
        self._edit_allowed = enabled
        self._properties_allowed = enabled or read_only_enabled
        self._read_only_properties_allowed = read_only_enabled
        self._condition_edit_allowed = condition_edit_allowed
        can_edit_selected = len(
            self._selected_condition_uids
        ) == 1 and self.is_condition_placeable(self._selected_condition_uids[0])
        self._edit_btn.setEnabled(
            can_edit_selected
            and self._properties_allowed_for(self._selected_condition_uids[0])
        )

    def _on_item_double_clicked(
        self, item: QtWidgets.QTreeWidgetItem, column: int
    ) -> None:
        kind, condition_uid = self._item_kind_uid(item)
        if kind != _TYPE_CONDITION or not self.is_condition_placeable(condition_uid):
            return
        if column == _COL_NAME:
            if not self._edit_allowed:
                return
            self.tree.editItem(item, _COL_NAME)
            return
        if self._properties_allowed_for(condition_uid):
            self.edit_requested.emit([condition_uid])

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        if self._block_item_changed or column != _COL_NAME:
            return
        data = item.data(_COL_NO, _ITEM_ROLE)
        if not data or data[0] != _TYPE_CONDITION:
            return
        condition_uid = data[1]
        condition = self._conditions[condition_uid]
        new_name = item.text(_COL_NAME).strip()
        if not self._edit_allowed or not self.is_condition_placeable(condition_uid):
            self._restore_condition_item_name(item, condition.name)
            if new_name not in ("", condition.name):
                (
                    self.typed_name_dropped
                    if self._edit_allowed
                    else self.typed_name_lost
                ).emit()
            return
        if not new_name:
            self._restore_condition_item_name(item, condition.name)
            return
        if new_name == condition.name:
            return
        self._restore_condition_item_name(item, condition.name)
        if self._condition_name_exists(new_name, condition_uid):
            show_warning(
                self,
                CONDITIONS_SIDEBAR_TITLE_DUPLICATE_CONDITION,
                CONDITIONS_SIDEBAR_MESSAGE_CONDITION_ALREADY_EXISTS.format(
                    name=new_name
                ),
                validation=True,
            )
            return
        self.condition_renamed.emit(condition_uid, new_name)

    def _on_context_menu(self, pos: QtCore.QPoint) -> None:
        self._open_context_menu(pos)
        if isValid(self):
            self._focus_name_editor()

    def _open_context_menu(self, pos: QtCore.QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self._select_context_item(item)
        menu = QtWidgets.QMenu(self)
        kind = self._item_kind_uid(item)[0]
        condition_uids = self._selected_condition_uids[:]
        is_condition_target = kind == _TYPE_CONDITION
        single_condition = len(condition_uids) == 1
        can_edit_condition = (
            is_condition_target
            and single_condition
            and self._properties_allowed_for(condition_uids[0])
            and self.is_condition_placeable(condition_uids[0])
        )
        can_modify_conditions = (
            is_condition_target and bool(condition_uids) and self._edit_allowed
        )
        can_cut_conditions = is_condition_target and self._can_cut_selected_conditions()
        can_copy_conditions = (
            is_condition_target and self._can_copy_selected_conditions()
        )
        self._add_new_submenu(menu, item)
        self._add_change_properties_action(
            menu, kind, condition_uids, can_edit_condition
        )
        menu.addSeparator()
        self._add_condition_command_actions(
            menu, item, kind, condition_uids, can_cut_conditions, can_copy_conditions
        )
        menu.addSeparator()
        if kind == _TYPE_CONDITION:
            self._add_condition_assignment_submenus(
                menu, condition_uids, can_modify_conditions
            )
        self._add_rename_action(menu, item, kind, condition_uids)
        if is_condition_target:
            condition = self._conditions[self._item_kind_uid(item)[1]]
            command = (
                self._select_objects_command_factory(condition)
                if self._select_objects_command_factory is not None
                and condition.layer_visible
                else None
            )
            self._add_context_action(
                menu,
                CONDITIONS_SIDEBAR_LABEL_SELECT_OBJECTS,
                command,
                command is not None,
            )
        menu.addSeparator()
        self._add_group_expand_actions(menu)
        exec_transient_menu(menu, self.tree.viewport().mapToGlobal(pos))

    def set_select_objects_command_factory(
        self, factory: Callable[[Condition], Callable[[], None] | None]
    ) -> None:
        self._select_objects_command_factory = factory

    def set_duplicate_reassign_command_factory(
        self, factory: Callable[[Condition], Callable[[], None] | None]
    ) -> None:
        self._duplicate_reassign_command_factory = factory

    def _select_context_item(self, item: QtWidgets.QTreeWidgetItem) -> None:
        if item.isSelected():
            return
        self.tree.clearSelection()
        if self._name_editor() is None:
            self.tree.setCurrentItem(item)
        item.setSelected(True)
        self._sync_button_states()

    def _add_new_submenu(
        self, menu: QtWidgets.QMenu, item: QtWidgets.QTreeWidgetItem
    ) -> None:
        new_menu = QtWidgets.QMenu(CONDITIONS_SIDEBAR_MENU_NEW, menu)
        menu.addMenu(new_menu)
        self._add_context_action(
            new_menu,
            CONDITIONS_SIDEBAR_LABEL_CONDITION,
            lambda: self._request_create_in_context(item, folder=False),
            self._create_allowed,
            action_key="add",
        )
        self._add_context_action(
            new_menu,
            CONDITIONS_SIDEBAR_LABEL_FOLDER,
            lambda: self._request_create_in_context(item, folder=True),
            self._create_folder_allowed,
            action_key="new_folder",
        )

    def _request_create_in_context(
        self, item: QtWidgets.QTreeWidgetItem, *, folder: bool
    ) -> None:
        if not self._is_current_tree_item(item):
            return
        allowed = self._create_folder_allowed if folder else self._create_allowed
        if not allowed:
            return
        parent_uid = self._resolve_folder_context_uid(item) or ""
        if folder:
            self.create_folder_requested.emit(parent_uid)
        else:
            self.create_requested.emit(parent_uid)

    def _add_change_properties_action(
        self,
        menu: QtWidgets.QMenu,
        kind: str | None,
        condition_uids: list[str],
        enabled: bool,
    ) -> None:
        change_action = self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_CHANGE_PROPERTIES,
            lambda: self._edit_context_conditions(condition_uids),
            enabled,
            action_key="edit",
        )
        font = change_action.font()
        font.setBold(True)
        change_action.setFont(font)

    def _add_condition_command_actions(
        self,
        menu: QtWidgets.QMenu,
        item: QtWidgets.QTreeWidgetItem,
        kind: str | None,
        condition_uids: list[str],
        can_cut_conditions: bool,
        can_copy_conditions: bool,
    ) -> None:
        is_condition_target = kind == _TYPE_CONDITION
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_DUPLICATE,
            lambda: self._duplicate_context_conditions(condition_uids),
            is_condition_target and bool(condition_uids) and self._duplicate_allowed,
            action_key="duplicate",
        )
        if is_condition_target:
            condition = self._conditions[self._item_kind_uid(item)[1]]
            command = (
                self._duplicate_reassign_command_factory(condition)
                if self._duplicate_reassign_command_factory is not None
                and self._duplicate_allowed
                else None
            )
            self._add_context_action(
                menu,
                CONDITIONS_SIDEBAR_LABEL_DUPLICATE_AND_REASSIGN_TAKEOFF,
                command,
                command is not None,
            )
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_CUT,
            lambda: self._cut_context_conditions(condition_uids),
            can_cut_conditions,
            action_key="cut",
        )
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_COPY,
            lambda: self._copy_context_conditions(condition_uids),
            can_copy_conditions,
            action_key="copy",
        )
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_PASTE,
            lambda: self._paste_copied_conditions(item),
            self._can_paste_context_target(kind, item),
            action_key="paste",
        )
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_DELETE,
            self._delete_context_target(
                kind, condition_uids, self._selected_folder_uids[:]
            ),
            self._can_delete_context_target(kind),
            action_key="delete",
        )

    def _add_condition_assignment_submenus(
        self, menu: QtWidgets.QMenu, condition_uids: list[str], enabled: bool
    ) -> None:
        self._add_layer_submenu(menu, condition_uids, enabled)
        self._add_type_submenu(menu, condition_uids, enabled)

    def _add_rename_action(
        self,
        menu: QtWidgets.QMenu,
        item: QtWidgets.QTreeWidgetItem,
        kind: str | None,
        condition_uids: list[str],
    ) -> None:
        rename_action = self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_RENAME,
            lambda: self._rename_context_target(item),
            self._can_rename_context_target(kind, condition_uids),
        )
        if kind in (_TYPE_ROOT, _TYPE_CDN_TYPE):
            rename_action.setEnabled(False)

    def _add_context_action(
        self,
        menu: QtWidgets.QMenu,
        text: str,
        callback,
        enabled: bool,
        action_key: str | None = None,
        checkable: bool = False,
        checked: bool = False,
    ) -> QtGui.QAction:
        tree_revision = self._tree_revision

        def guarded_callback() -> None:
            if isValid(self) and self._tree_revision == tree_revision and callback:
                callback()

        return ContextMenuManager.add_action(
            menu,
            ContextMenuManager.action_spec(
                None,
                text,
                callback=guarded_callback,
                enabled=enabled,
                action_key=action_key,
                checkable=checkable,
                checked=checked,
            ),
        )

    def _item_kind_uid(
        self, item: QtWidgets.QTreeWidgetItem | None
    ) -> tuple[str | None, str]:
        data = item.data(_COL_NO, _ITEM_ROLE) if item else None
        if not data:
            return None, ""
        return data[0], data[1] or ""

    def _can_delete_context_target(self, kind: str | None) -> bool:
        if kind == _TYPE_FOLDER:
            return bool(self._selected_folder_uids) and self._structure_edit_allowed
        if kind == _TYPE_CONDITION:
            return bool(self._selected_condition_uids) and self._delete_allowed
        return False

    def _delete_context_target(
        self,
        kind: str | None,
        condition_uids: list[str],
        folder_uids: list[str],
    ):
        if kind == _TYPE_FOLDER:
            return lambda: self._delete_context_folders(folder_uids)
        return lambda: self._delete_context_conditions(condition_uids)

    def _delete_context_conditions(self, condition_uids: list[str]) -> None:
        current_uids = [uid for uid in condition_uids if uid in self._conditions]
        if self._delete_allowed and current_uids:
            self.delete_requested.emit(current_uids)

    def _delete_context_folders(self, folder_uids: list[str]) -> None:
        current_uids = [uid for uid in folder_uids if uid in self._folder_items]
        if self._structure_edit_allowed and current_uids:
            self.folder_delete_requested.emit(current_uids)

    def _edit_context_conditions(self, condition_uids: list[str]) -> None:
        if (
            len(condition_uids) == 1
            and self._properties_allowed_for(condition_uids[0])
            and self.is_condition_placeable(condition_uids[0])
        ):
            self.edit_requested.emit(condition_uids[:])

    def _duplicate_context_conditions(self, condition_uids: list[str]) -> None:
        current_uids = [uid for uid in condition_uids if uid in self._conditions]
        if self._duplicate_allowed and current_uids:
            self.duplicate_requested.emit(current_uids)

    def _copy_context_conditions(self, condition_uids: list[str]) -> None:
        current_uids = [uid for uid in condition_uids if uid in self._conditions]
        if self._copy_allowed and current_uids:
            self._copied_condition_uids = current_uids
            self._condition_clipboard_cut = False
            self._condition_clipboard_revision += 1

    def _cut_context_conditions(self, condition_uids: list[str]) -> None:
        current_uids = [uid for uid in condition_uids if uid in self._conditions]
        if self._structure_edit_allowed and current_uids:
            self._copied_condition_uids = current_uids
            self._condition_clipboard_cut = True
            self._condition_clipboard_revision += 1

    def _can_rename_context_target(
        self, kind: str | None, condition_uids: list[str]
    ) -> bool:
        if kind == _TYPE_FOLDER:
            return len(self._selected_folder_uids) == 1 and self._create_folder_allowed
        if kind == _TYPE_CONDITION:
            return (
                len(condition_uids) == 1
                and self._edit_allowed
                and self.is_condition_placeable(condition_uids[0])
            )
        return False

    def _can_paste_context_target(
        self, kind: str | None, item: QtWidgets.QTreeWidgetItem | None
    ) -> bool:
        return kind in (
            _TYPE_ROOT,
            _TYPE_FOLDER,
            _TYPE_CONDITION,
            _TYPE_CDN_TYPE,
        ) and self._can_paste_to_item(item)

    def _rename_context_target(self, item: QtWidgets.QTreeWidgetItem) -> None:
        if not self._is_current_tree_item(item):
            return
        kind, uid = self._item_kind_uid(item)
        editor = self._name_editor()
        if editor is not None:
            if item is self.tree.currentItem():
                return
            delegate = self.tree.itemDelegate()
            delegate.commitData.emit(editor)
            delegate.closeEditor.emit(editor)
        if kind == _TYPE_FOLDER:
            self.start_folder_edit(uid)
        elif self._can_rename_context_target(kind, [uid]):
            self._open_name_editor(self._condition_items[uid], _COL_NAME)

    def _is_current_tree_item(self, item: QtWidgets.QTreeWidgetItem | None) -> bool:
        if item is None or not isValid(item) or item.treeWidget() is not self.tree:
            return False
        kind, uid = self._item_kind_uid(item)
        if kind == _TYPE_CONDITION:
            return self._condition_items.get(uid) is item
        if kind == _TYPE_FOLDER:
            return self._folder_items.get(uid) is item
        return kind in (_TYPE_ROOT, _TYPE_CDN_TYPE)

    def _add_layer_submenu(
        self, menu: QtWidgets.QMenu, condition_uids: list[str], enabled: bool
    ) -> None:
        checked_uid = self._single_selected_value(
            self._conditions[uid].layer_uid
            for uid in condition_uids
            if uid in self._conditions
        )
        self._add_assignment_submenu(
            menu,
            CONDITIONS_SIDEBAR_TITLE_SET_LAYER,
            condition_uids,
            self._available_layers,
            enabled,
            checked_uid,
            self._request_condition_layer_change,
        )

    def _add_type_submenu(
        self, menu: QtWidgets.QMenu, condition_uids: list[str], enabled: bool
    ) -> None:
        checked_uid = self._single_selected_value(
            self._conditions[uid].cdn_type_uid
            for uid in condition_uids
            if uid in self._conditions
        )
        self._add_assignment_submenu(
            menu,
            CONDITIONS_SIDEBAR_TITLE_SET_TYPE,
            condition_uids,
            self._available_condition_types,
            enabled,
            checked_uid,
            self._request_condition_type_change,
        )

    def _single_selected_value(self, values) -> str | None:
        selected_values = set(values)
        return next(iter(selected_values)) if len(selected_values) == 1 else None

    def _add_assignment_submenu(
        self,
        menu: QtWidgets.QMenu,
        title: str,
        condition_uids: list[str],
        items: list,
        enabled: bool,
        checked_uid: str | None,
        callback,
    ) -> None:
        submenu = QtWidgets.QMenu(title, menu)
        menu.addMenu(submenu)
        submenu.setEnabled(enabled and bool(condition_uids) and bool(items))
        tree_revision = self._tree_revision

        def request_assignment(item_uid: str) -> None:
            if self._tree_revision == tree_revision:
                callback(condition_uids, item_uid)

        def _add_assignment_action(target_menu: QtWidgets.QMenu, item) -> QtGui.QAction:
            action = self._add_context_action(
                target_menu,
                item.name,
                lambda uid=item.uid: request_assignment(uid),
                enabled,
                checkable=True,
                checked=str(item.uid) == str(checked_uid),
            )
            action.setData(item.uid)
            return action

        populate_compact_context_menu(submenu, items, _add_assignment_action)

    def _request_condition_layer_change(
        self, condition_uids: list[str], layer_uid: str
    ) -> None:
        if not condition_uids or not self._edit_allowed:
            return
        self.condition_layer_change_requested.emit(condition_uids[:], layer_uid)

    def _request_condition_type_change(
        self, condition_uids: list[str], cdn_type_uid: str
    ) -> None:
        if not condition_uids or not self._edit_allowed:
            return
        self.condition_type_change_requested.emit(condition_uids[:], cdn_type_uid)

    def _add_group_expand_actions(self, menu: QtWidgets.QMenu) -> None:
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_GROUP_BY_TYPE,
            lambda: self.set_group_by_type(not self._group_by_type),
            True,
            checkable=True,
            checked=self._group_by_type,
        )
        self._add_context_action(
            menu, CONDITIONS_SIDEBAR_LABEL_EXPAND_ALL_TYPES, self.expand_all_types, True
        )
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_COLLAPSE_ALL_TYPES,
            self.collapse_all_types,
            True,
        )
        menu.addSeparator()
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_EXPAND_ALL_FOLDERS,
            self.expand_all_folders,
            True,
        )
        self._add_context_action(
            menu,
            CONDITIONS_SIDEBAR_LABEL_COLLAPSE_ALL_FOLDERS,
            self.collapse_all_folders,
            True,
        )

    def expand_all_types(self) -> None:
        self._set_items_expanded_by_kind(_TYPE_CDN_TYPE, True)

    def collapse_all_types(self) -> None:
        self._set_items_expanded_by_kind(_TYPE_CDN_TYPE, False)

    def expand_all_folders(self) -> None:
        self._set_items_expanded_by_kind(_TYPE_FOLDER, True)

    def collapse_all_folders(self) -> None:
        self._set_items_expanded_by_kind(_TYPE_FOLDER, False)

    def _set_items_expanded_by_kind(self, kind: str, expanded: bool) -> None:
        for child in self._iter_child_items(self.tree.invisibleRootItem()):
            data = child.data(_COL_NO, _ITEM_ROLE)
            if data and data[0] == kind:
                child.setExpanded(expanded)

    def _restore_condition_item_name(
        self, item: QtWidgets.QTreeWidgetItem, name: str
    ) -> None:
        self._block_item_changed = True
        item.setText(_COL_NAME, name)
        item.setData(_COL_NAME, _SORT_ROLE, name)
        self._block_item_changed = False

    def _condition_name_exists(self, name: str, exclude_uid: str) -> bool:
        target = name.strip().lower()
        return any(
            uid != exclude_uid and cond.name.strip().lower() == target
            for uid, cond in self._conditions.items()
        )

    def set_pending_condition_selection(self, condition_uid: str) -> None:
        item = self._condition_items.get(condition_uid)
        if item is not None:
            self.highlight_conditions({condition_uid})
            return
        self._pending_condition_select_uid = condition_uid

    def set_delete_enabled(self, enabled: bool) -> None:
        self._delete_allowed = enabled
        self._delete_btn.setEnabled(
            (bool(self._selected_condition_uids) and enabled)
            or (bool(self._selected_folder_uids) and self._structure_edit_allowed)
        )

    def _on_new_clicked(self) -> None:
        if not self._create_allowed:
            return
        self.create_requested.emit(self._resolve_folder_context_uid() or "")

    def _on_new_folder_clicked(self) -> None:
        if not self._create_folder_allowed:
            return
        parent_uid = self._resolve_folder_context_uid() or ""
        self.create_folder_requested.emit(parent_uid)

    def hideEvent(self, event) -> None:
        self._pending_folder_edit_uid = None
        super().hideEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QtCore.QEvent.Type.EnabledChange and not self.isEnabled():
            self._pending_folder_edit_uid = None
        if event.type() == QtCore.QEvent.Type.PaletteChange:
            self._refresh_condition_text_colors()
        super().changeEvent(event)

    def set_pending_folder_edit(self, folder_uid: str) -> None:
        if folder_uid and folder_uid in self._folder_items:
            if self._name_editor() is None:
                self.start_folder_edit(folder_uid)
            return
        self._pending_folder_edit_uid = folder_uid

    def start_folder_edit(self, folder_uid: str) -> None:
        if not self._structure_edit_allowed:
            return
        item = self._folder_items.get(folder_uid)
        if item is None:
            return
        if self._editing_folder is not None:
            return
        self.tree.setCurrentItem(item)
        self._open_folder_editor(folder_uid)

    def _open_folder_editor(self, folder_uid: str) -> None:
        item = self._folder_items[folder_uid]
        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        self._editing_folder = (item, folder_uid, item.text(_COL_NO))
        self._connect_folder_editor_signal()
        self._open_name_editor(item, _COL_NO)

    def _open_name_editor(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        self.tree.scrollToItem(item)
        self.tree.setCurrentItem(
            item, column, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
        )
        self.tree.editItem(item, column)

    def _connect_folder_editor_signal(self) -> None:
        if self._folder_editor_connected:
            return
        delegate = self.tree.itemDelegate()
        delegate.closeEditor.connect(self._on_folder_editor_closed)
        self._folder_editor_connected = True

    def _disconnect_folder_editor_signal(self) -> None:
        if not self._folder_editor_connected:
            return
        self._folder_editor_connected = False
        delegate = self.tree.itemDelegate()
        delegate.closeEditor.disconnect(self._on_folder_editor_closed)

    def _cancel_folder_edit(self) -> None:
        if self._folder_editor_connected:
            self._disconnect_folder_editor_signal()
        self._editing_folder = None

    def _on_folder_editor_closed(self, editor=None, _hint=None) -> None:
        if self._editing_folder is None:
            return
        if editor is not None and self._name_editor() not in (None, editor):
            return
        item, folder_uid, original_name = self._editing_folder
        self._editing_folder = None
        self._disconnect_folder_editor_signal()
        item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
        new_name = item.text(_COL_NO).strip()
        if not self._structure_edit_allowed:
            item.setText(_COL_NO, original_name)
            if new_name not in ("", original_name):
                self.typed_name_lost.emit()
            return
        if not new_name:
            if original_name:
                item.setText(_COL_NO, original_name)
            return
        if new_name == original_name:
            return
        item.setText(_COL_NO, original_name)
        if self._sibling_folder_name_exists(item, new_name):
            show_warning(
                self,
                CONDITIONS_SIDEBAR_TITLE_DUPLICATE_FOLDER,
                CONDITIONS_SIDEBAR_MESSAGE_FOLDER_ALREADY_EXISTS.format(name=new_name),
                validation=True,
            )
            return
        self.folder_renamed.emit(folder_uid, new_name)

    def _sibling_folder_name_exists(
        self, item: QtWidgets.QTreeWidgetItem, new_name: str
    ) -> bool:
        parent = item.parent() or self.tree.invisibleRootItem()
        target = new_name.lower()
        for i in range(parent.childCount()):
            sibling = parent.child(i)
            if sibling is item:
                continue
            data = sibling.data(_COL_NO, _ITEM_ROLE)
            if not data or data[0] != _TYPE_FOLDER:
                continue
            if sibling.text(_COL_NO).strip().lower() == target:
                return True
        return False

    def _resolve_folder_context_uid(
        self, item: QtWidgets.QTreeWidgetItem | None = None
    ) -> str | None:
        if item is None:
            item = self.tree.currentItem()
        if item is None:
            selected = self.tree.selectedItems()
            if selected:
                item = selected[0]
        while item is not None:
            data = item.data(_COL_NO, _ITEM_ROLE)
            if data and data[0] == _TYPE_FOLDER:
                return data[1] or None
            item = item.parent()
        return None

    def _resolve_paste_target(
        self, item: QtWidgets.QTreeWidgetItem | None = None
    ) -> dict | None:
        if item is None:
            return None
        data = item.data(_COL_NO, _ITEM_ROLE)
        if not data:
            return None
        kind, uid = data[0], data[1]
        if kind == _TYPE_ROOT:
            return {
                "kind": "root",
                "folder_uid": None,
                "cdn_type_uid": None,
            }
        if kind == _TYPE_FOLDER:
            return {
                "kind": "folder",
                "folder_uid": uid or None,
                "cdn_type_uid": None,
            }
        if kind == _TYPE_CDN_TYPE:
            return {
                "kind": "cdn_type",
                "folder_uid": self._folder_uid_for_item(item),
                "cdn_type_uid": uid or None,
            }
        if kind == _TYPE_CONDITION:
            return self._resolve_condition_paste_target(item)
        return None

    def _resolve_condition_paste_target(
        self, item: QtWidgets.QTreeWidgetItem
    ) -> dict | None:
        parent = item.parent()
        if parent is None:
            return None
        parent_data = parent.data(_COL_NO, _ITEM_ROLE)
        if not parent_data:
            return None
        if parent_data[0] != _TYPE_CDN_TYPE:
            return self._resolve_paste_target(parent)
        return {
            "kind": "cdn_type",
            "folder_uid": self._folder_uid_for_item(parent),
            "cdn_type_uid": parent_data[1] or None,
        }

    def _folder_uid_for_item(
        self, item: QtWidgets.QTreeWidgetItem | None
    ) -> str | None:
        item = item.parent() if item is not None else None
        while item is not None:
            data = item.data(_COL_NO, _ITEM_ROLE)
            if data and data[0] == _TYPE_FOLDER:
                return data[1] or None
            item = item.parent()
        return None

    def _can_copy_selected_conditions(self) -> bool:
        return bool(self._selected_condition_uids) and self._copy_allowed

    def _can_cut_selected_conditions(self) -> bool:
        return bool(self._selected_condition_uids) and self._structure_edit_allowed

    def _can_paste_to_item(self, item: QtWidgets.QTreeWidgetItem | None = None) -> bool:
        can_write = (
            self._structure_edit_allowed
            if self._condition_clipboard_cut
            else self._duplicate_allowed
        )
        return (
            bool(self._current_copied_condition_uids())
            and can_write
            and self._resolve_paste_target(item) is not None
        )

    def _current_copied_condition_uids(self) -> list[str]:
        return [uid for uid in self._copied_condition_uids if uid in self._conditions]

    def _copy_selected_conditions(self) -> None:
        if self._text_editor_has_focus():
            return
        if not self._can_copy_selected_conditions():
            return
        self._copied_condition_uids = self._selected_condition_uids[:]
        self._condition_clipboard_cut = False
        self._condition_clipboard_revision += 1

    def _cut_selected_conditions(self) -> None:
        if self._text_editor_has_focus():
            return
        if not self._can_cut_selected_conditions():
            return
        self._copied_condition_uids = self._selected_condition_uids[:]
        self._condition_clipboard_cut = True
        self._condition_clipboard_revision += 1

    def _paste_copied_conditions(
        self, item: QtWidgets.QTreeWidgetItem | None = None
    ) -> None:
        if self._text_editor_has_focus():
            return
        can_write = (
            self._structure_edit_allowed
            if self._condition_clipboard_cut
            else self._duplicate_allowed
        )
        current_uids = self._current_copied_condition_uids()
        self._copied_condition_uids = current_uids
        if not current_uids or not can_write:
            if not current_uids:
                self._condition_clipboard_cut = False
            return
        if item is None:
            item = self.tree.currentItem()
        elif not self._is_current_tree_item(item):
            return
        target = self._resolve_paste_target(item)
        if target is None:
            return
        target["cut"] = self._condition_clipboard_cut
        target["clipboard_revision"] = self._condition_clipboard_revision
        self.paste_requested.emit(current_uids, target)

    def complete_cut_paste(
        self,
        moved_condition_uids: list[str],
        clipboard_revision: int,
    ) -> None:
        if (
            not self._condition_clipboard_cut
            or clipboard_revision != self._condition_clipboard_revision
        ):
            return
        moved = {str(uid) for uid in moved_condition_uids if uid}
        if not moved:
            return
        self._copied_condition_uids = [
            uid for uid in self._copied_condition_uids if uid not in moved
        ]
        self._condition_clipboard_revision += 1
        if not self._copied_condition_uids:
            self._condition_clipboard_cut = False

    def _text_editor_has_focus(self) -> bool:
        return isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit)

    def _on_edit_clicked(self) -> None:
        if (
            len(self._selected_condition_uids) == 1
            and self._properties_allowed_for(self._selected_condition_uids[0])
            and self.is_condition_placeable(self._selected_condition_uids[0])
        ):
            self.edit_requested.emit(self._selected_condition_uids[:])

    def _on_duplicate_clicked(self) -> None:
        if self._duplicate_allowed and self._selected_condition_uids:
            self.duplicate_requested.emit(self._selected_condition_uids[:])

    def _on_delete_clicked(self) -> None:
        if self._selected_folder_uids:
            self._request_folder_delete()
            return
        if self._delete_allowed and self._selected_condition_uids:
            self.delete_requested.emit(self._selected_condition_uids[:])

    def condition_selection_after_delete(self, condition_uids: list[str]) -> str | None:
        return self._delete_replacement_condition_uid(condition_uids)

    def _delete_replacement_condition_uid(
        self, condition_uids: list[str]
    ) -> str | None:
        deleting = {str(uid) for uid in condition_uids if uid}
        if not deleting:
            return None
        ordered = self.collect_ordered_condition_uids()
        delete_indexes = [index for index, uid in enumerate(ordered) if uid in deleting]
        if not delete_indexes:
            return None
        first_delete_index = delete_indexes[0]
        for index in range(first_delete_index - 1, -1, -1):
            uid = ordered[index]
            if uid not in deleting:
                return uid
        for uid in ordered[first_delete_index + 1 :]:
            if uid not in deleting:
                return uid
        return None

    def _request_folder_delete(self) -> None:
        if not self._structure_edit_allowed:
            return
        folder_uids = [
            uid for uid in self._selected_folder_uids if uid in self._folder_items
        ]
        if not folder_uids:
            return
        self.folder_delete_requested.emit(folder_uids)

    def _on_condition_folder_move(self, condition_uid: str, folder_uid: str) -> None:
        if self._structure_edit_allowed:
            self.condition_folder_move_requested.emit(condition_uid, folder_uid)

    def clear(self) -> None:
        typed_name = self._typed_name()
        self.set_unread(False)
        self._tree_revision += 1
        self.tree.cancel_drag()
        self._cancel_folder_edit()
        self._pending_folder_edit_uid = None
        self._pending_condition_select_uid = None
        self._block_item_changed = False
        self.tree.clear()
        self._condition_items.clear()
        self._folder_items.clear()
        self._conditions = {}
        self._folders = {}
        self._available_layers = []
        self._available_condition_types = []
        self._selected_condition_uids = []
        self._selected_folder_uids = []
        self._copied_condition_uids = []
        self._condition_clipboard_cut = False
        self._condition_clipboard_revision += 1
        self._create_allowed = False
        self._create_folder_allowed = False
        self._structure_edit_allowed = False
        self._duplicate_allowed = False
        self._copy_allowed = False
        self._delete_allowed = False
        self._edit_allowed = False
        self._properties_allowed = False
        self._read_only_properties_allowed = False
        self._condition_edit_allowed = None
        self._new_btn.setEnabled(False)
        self._duplicate_btn.setEnabled(False)
        self._delete_btn.setEnabled(False)
        self._edit_btn.setEnabled(False)
        self._new_folder_btn.setEnabled(False)
        self._drop_typed_name(typed_name)
