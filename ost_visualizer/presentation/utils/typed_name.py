from typing import NamedTuple

from PySide6 import QtWidgets

_LOADED_PROPERTY = "name_loaded"
_ENTERED_PROPERTY = "name_entered"
_RELEASED_PROPERTY = "name_released"


class NameDelegate(QtWidgets.QStyledItemDelegate):
    _storing: QtWidgets.QWidget | None = None

    def setEditorData(self, editor, index) -> None:
        if not editor.property(_LOADED_PROPERTY):
            super().setEditorData(editor, index)
            editor.setProperty(_LOADED_PROPERTY, True)

    def setModelData(self, editor, model, index) -> None:
        editor.setProperty(_ENTERED_PROPERTY, True)
        self._storing = editor
        super().setModelData(editor, model, index)
        self._storing = None
        if editor.property(_RELEASED_PROPERTY):
            editor.deleteLater()

    def destroyEditor(self, editor, index) -> None:
        if editor is self._storing:
            editor.setProperty(_RELEASED_PROPERTY, True)
        else:
            super().destroyEditor(editor, index)


class TypedText(NamedTuple):
    stored: str
    text: str
    anchor: int
    cursor: int

    def is_new(self) -> bool:
        return self.text.strip() not in ("", self.stored.strip())

    def put_back(self, editor: QtWidgets.QLineEdit) -> None:
        if self.text != self.stored:
            editor.setText(self.text)
        if editor.text() == self.text:
            editor.setSelection(self.anchor, self.cursor - self.anchor)


def open_name_editor(
    tree: QtWidgets.QTreeWidget, column: int
) -> QtWidgets.QLineEdit | None:
    item = tree.currentItem()
    editor = tree.itemWidget(item, column) if item else None
    if editor is None or editor.property(_ENTERED_PROPERTY):
        return None
    return editor


def typed_text(tree: QtWidgets.QTreeWidget, column: int) -> TypedText | None:
    editor = open_name_editor(tree, column)
    if editor is None:
        return None
    cursor = editor.cursorPosition()
    anchor = cursor
    if editor.hasSelectedText():
        start, end = editor.selectionStart(), editor.selectionEnd()
        anchor = end if cursor == start else start
    return TypedText(tree.currentItem().text(column), editor.text(), anchor, cursor)
