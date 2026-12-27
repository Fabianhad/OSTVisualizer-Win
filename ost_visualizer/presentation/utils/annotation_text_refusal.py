from __future__ import annotations

from typing import TYPE_CHECKING

from ...domain.services.annotation_text_storage import (
    first_unstorable_character_in_annotations,
)
from ..texts import (
    ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_ANNOTATION_TEXT_WAS_NOT_SAVED,
    ANNOTATION_TEXT_REFUSAL_TITLE_ANNOTATION_TEXT,
)
from .messagebox import show_warning

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from PySide6 import QtWidgets


def refuse_unstorable_annotation_text(
    parent: QtWidgets.QWidget, items: Iterable[tuple[str, Mapping[str, object]]]
) -> bool:
    character = first_unstorable_character_in_annotations(items)
    if character is None:
        return False
    show_warning(
        parent,
        ANNOTATION_TEXT_REFUSAL_TITLE_ANNOTATION_TEXT,
        ANNOTATION_TEXT_REFUSAL_MESSAGE_THE_ANNOTATION_TEXT_WAS_NOT_SAVED.format(
            character=character, code_point=f"U+{ord(character):04X}"
        ),
    )
    return True
