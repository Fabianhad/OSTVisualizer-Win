from __future__ import annotations

from typing import TYPE_CHECKING

from ...domain.entities.identity_refs import shortened_name
from ..texts import CHANGED_NAME_MESSAGE_WAS_NOT_SAVED_BECAUSE_IS_NOW_NAMED
from .messagebox import show_warning

if TYPE_CHECKING:
    from PySide6 import QtWidgets

    from ...application.dtos.name_changed_error import NameChangedError


def tell_changed_name(
    parent: QtWidgets.QWidget, title: str, error: NameChangedError
) -> None:
    show_warning(
        parent,
        title,
        CHANGED_NAME_MESSAGE_WAS_NOT_SAVED_BECAUSE_IS_NOW_NAMED.format(
            new=shortened_name(error.new_name),
            shown=shortened_name(error.shown_name),
            stored=shortened_name(error.stored_name),
        ),
        context="A name was not saved because somebody else changed it first",
        context_only=True,
    )


def shown_name(entries, uid: str) -> str | None:
    return next((entry.name for entry in entries if str(entry.uid) == str(uid)), None)


def with_shown_names(changes: dict, entries) -> dict:
    if not changes.get("updated"):
        return changes
    return {
        **changes,
        "updated": [
            {**item, "shown_name": shown_name(entries, item["uid"])}
            for item in changes["updated"]
        ],
    }
