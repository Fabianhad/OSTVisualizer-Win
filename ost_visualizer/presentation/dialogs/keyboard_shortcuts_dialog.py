from typing import Mapping, Optional
from PySide6 import QtCore, QtGui, QtWidgets
from ..config import (
    DIALOG_BUTTON_WIDTH,
    KEYBOARD_SHORTCUTS_ACTION_SHARE,
    KEYBOARD_SHORTCUTS_WINDOW_HEIGHT,
    KEYBOARD_SHORTCUTS_WINDOW_WIDTH,
    RELAXED_MARGINS,
    RELAXED_SPACING,
)
from ..managers.shortcut_registry import (
    CATEGORY_ORDER,
    SHORTCUT_ENTRIES,
    display_keys,
)
from ..utils.condition_tree_style import (
    CONDITION_TREE_INDENTATION,
    apply_tree_indentation,
)
from ..utils.windows import remove_minimize_maximize
from ..texts import (
    KEYBOARD_SHORTCUTS_DIALOG_BUTTON_CLOSE,
    KEYBOARD_SHORTCUTS_DIALOG_HEADER_ACTION,
    KEYBOARD_SHORTCUTS_DIALOG_HEADER_CONTEXT,
    KEYBOARD_SHORTCUTS_DIALOG_HEADER_KEYS,
    KEYBOARD_SHORTCUTS_DIALOG_PLACEHOLDER_FILTER,
    KEYBOARD_SHORTCUTS_DIALOG_TITLE_KEYBOARD_SHORTCUTS,
)

_COLUMN_ACTION = 0
_COLUMN_KEYS = 1
_COLUMN_CONTEXT = 2


class KeyboardShortcutsDialog(QtWidgets.QDialog):
    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        actions: Optional[Mapping[str, QtGui.QAction]] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(KEYBOARD_SHORTCUTS_DIALOG_TITLE_KEYBOARD_SHORTCUTS)
        self.setModal(True)
        remove_minimize_maximize(self)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(*RELAXED_MARGINS)
        layout.setSpacing(RELAXED_SPACING)
        self.filter_edit = QtWidgets.QLineEdit(self)
        self.filter_edit.setPlaceholderText(
            KEYBOARD_SHORTCUTS_DIALOG_PLACEHOLDER_FILTER
        )
        self.filter_edit.setClearButtonEnabled(True)
        layout.addWidget(self.filter_edit)
        self.tree = QtWidgets.QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(
            [
                KEYBOARD_SHORTCUTS_DIALOG_HEADER_ACTION,
                KEYBOARD_SHORTCUTS_DIALOG_HEADER_KEYS,
                KEYBOARD_SHORTCUTS_DIALOG_HEADER_CONTEXT,
            ]
        )
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        layout.addWidget(self.tree, stretch=1)
        self.close_button = QtWidgets.QPushButton(
            KEYBOARD_SHORTCUTS_DIALOG_BUTTON_CLOSE, self
        )
        self.close_button.setMinimumWidth(DIALOG_BUTTON_WIDTH)
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        layout.addWidget(
            self.close_button, alignment=QtCore.Qt.AlignmentFlag.AlignRight
        )
        self._populate(actions)
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.setTabOrder(self.filter_edit, self.tree)
        self.setTabOrder(self.tree, self.close_button)
        self.filter_edit.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.resize(KEYBOARD_SHORTCUTS_WINDOW_WIDTH, KEYBOARD_SHORTCUTS_WINDOW_HEIGHT)

    def _populate(self, actions: Optional[Mapping[str, QtGui.QAction]]) -> None:
        for category in CATEGORY_ORDER:
            category_item = QtWidgets.QTreeWidgetItem(self.tree, [category])
            category_item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
            category_item.setFirstColumnSpanned(True)
            font = category_item.font(_COLUMN_ACTION)
            font.setBold(True)
            category_item.setFont(_COLUMN_ACTION, font)
            for shortcut in SHORTCUT_ENTRIES:
                if shortcut.category != category:
                    continue
                item = QtWidgets.QTreeWidgetItem(
                    category_item,
                    [
                        shortcut.action,
                        display_keys(shortcut, actions),
                        shortcut.context,
                    ],
                )
                for column in (_COLUMN_ACTION, _COLUMN_KEYS, _COLUMN_CONTEXT):
                    item.setToolTip(column, item.text(column))
        self.tree.expandAll()
        apply_tree_indentation(self.tree)
        header = self.tree.header()
        header.setStretchLastSection(True)
        self.tree.setColumnWidth(
            _COLUMN_KEYS,
            self.tree.sizeHintForColumn(_COLUMN_KEYS) + CONDITION_TREE_INDENTATION,
        )
        self.tree.setColumnWidth(
            _COLUMN_ACTION,
            min(
                self.tree.sizeHintForColumn(_COLUMN_ACTION)
                + CONDITION_TREE_INDENTATION,
                int(KEYBOARD_SHORTCUTS_WINDOW_WIDTH * KEYBOARD_SHORTCUTS_ACTION_SHARE),
            ),
        )

    def _apply_filter(self, text: str) -> None:
        needle = text.strip().casefold()
        for index in range(self.tree.topLevelItemCount()):
            category_item = self.tree.topLevelItem(index)
            category_matches = needle in category_item.text(_COLUMN_ACTION).casefold()
            visible_children = 0
            for child_index in range(category_item.childCount()):
                child = category_item.child(child_index)
                haystack = " ".join(
                    child.text(column)
                    for column in (_COLUMN_ACTION, _COLUMN_KEYS, _COLUMN_CONTEXT)
                ).casefold()
                visible = not needle or category_matches or needle in haystack
                child.setHidden(not visible)
                visible_children += visible
            category_item.setHidden(visible_children == 0)
