from collections.abc import Iterable

from PySide6 import QtWidgets

from ...domain.entities.annotation import ANNOTATION_TYPE_NAMED_VIEW
from ..texts import (
    NAMED_VIEW_VALIDATION_MESSAGE_NAMED_VIEW_NAME_CANNOT_BE_EMPTY,
    NAMED_VIEW_VALIDATION_MESSAGE_NAMED_VIEW_SHOULD_HAVE_A_UNIQUE,
    NAMED_VIEW_VALIDATION_TITLE_NAMED_VIEW,
)
from .messagebox import show_warning

NamedViewChoice = tuple[str, str, str, str]
_DUPLICATE_NAMED_VIEW_MESSAGE = (
    NAMED_VIEW_VALIDATION_MESSAGE_NAMED_VIEW_SHOULD_HAVE_A_UNIQUE
)


def normalize_named_view_name(name: str) -> str:
    return str(name or "").strip().casefold()


def named_view_name_exists(
    choices: Iterable[NamedViewChoice],
    name: str,
    exclude_uid: str | None = None,
) -> bool:
    normalized = normalize_named_view_name(name)
    if not normalized:
        return False
    exclude = str(exclude_uid) if exclude_uid else None
    for uid, _page_uid, _page_name, view_name in choices:
        if exclude is not None and str(uid) == exclude:
            continue
        if normalize_named_view_name(view_name) == normalized:
            return True
    return False


def renames_named_view_to_blank(changes: Iterable[tuple]) -> bool:
    return any(
        annotation_type == ANNOTATION_TYPE_NAMED_VIEW
        and "Text" in new_properties
        and not normalize_named_view_name(new_properties["Text"])
        for _uid, annotation_type, _old_properties, new_properties in changes
    )


def show_blank_named_view_name(parent: QtWidgets.QWidget) -> None:
    show_warning(
        parent,
        NAMED_VIEW_VALIDATION_TITLE_NAMED_VIEW,
        NAMED_VIEW_VALIDATION_MESSAGE_NAMED_VIEW_NAME_CANNOT_BE_EMPTY,
        validation=True,
    )


def show_duplicate_named_view_name(parent: QtWidgets.QWidget) -> None:
    show_warning(
        parent,
        NAMED_VIEW_VALIDATION_TITLE_NAMED_VIEW,
        _DUPLICATE_NAMED_VIEW_MESSAGE,
        validation=True,
    )
