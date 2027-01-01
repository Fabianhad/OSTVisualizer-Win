from __future__ import annotations

from typing import TYPE_CHECKING

from ...domain.services.annotation_text_storage import (
    first_unstorable_annotation_character,
    first_unstorable_character_in_annotations,
)
from ..texts import (
    ANNOTATION_TEXT_REFUSAL_MESSAGE_ANNOTATION_TEXT_CANNOT_BE_EMPTY,
    ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_ANNOTATION_TEXT_WAS_NOT_SAVED,
    ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_NOTES_WERE_NOT_SAVED,
    ANNOTATION_TEXT_REFUSAL_TITLE_ANNOTATION_TEXT,
    ANNOTATION_TEXT_REFUSAL_TITLE_NOTES,
)
from .messagebox import show_warning

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from PySide6 import QtWidgets


def refuse_unstorable_annotation_text(
    parent: QtWidgets.QWidget, items: Iterable[tuple[str, Mapping[str, object]]]
) -> bool:
    return _refuse_character(
        parent,
        first_unstorable_character_in_annotations(items),
        ANNOTATION_TEXT_REFUSAL_TITLE_ANNOTATION_TEXT,
        ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_ANNOTATION_TEXT_WAS_NOT_SAVED,
    )


def refuse_unstorable_notes(parent: QtWidgets.QWidget, notes: str) -> bool:
    return _refuse_character(
        parent,
        first_unstorable_annotation_character(notes),
        ANNOTATION_TEXT_REFUSAL_TITLE_NOTES,
        ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_NOTES_WERE_NOT_SAVED,
    )


def show_blank_annotation_text(parent: QtWidgets.QWidget) -> None:
    show_warning(
        parent,
        ANNOTATION_TEXT_REFUSAL_TITLE_ANNOTATION_TEXT,
        ANNOTATION_TEXT_REFUSAL_MESSAGE_ANNOTATION_TEXT_CANNOT_BE_EMPTY,
        validation=True,
    )


def _refuse_character(
    parent: QtWidgets.QWidget, character: str | None, title: str, message: str
) -> bool:
    if character is None:
        return False
    show_warning(
        parent,
        title,
        message.format(character=character, code_point=f"U+{ord(character):04X}"),
    )
    return True
