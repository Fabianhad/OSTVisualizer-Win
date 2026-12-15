from __future__ import annotations

from typing import TYPE_CHECKING

from ..texts import COMBO_IDENTITY_MESSAGE_MATCHES_MORE_THAN_ONE_ITEM

if TYPE_CHECKING:
    from PySide6 import QtWidgets


class AmbiguousComboIdentityError(ValueError):
    """An editable combo label matches more than one authoritative item."""


def resolve_editable_combo_uid(combo: QtWidgets.QComboBox) -> object | None:
    text = combo.currentText().strip()
    if not text:
        return None
    normalized = text.lower()
    current_index = combo.currentIndex()
    if (
        current_index >= 0
        and combo.itemText(current_index).strip().lower() == normalized
    ):
        return combo.itemData(current_index)
    matching = [
        combo.itemData(index)
        for index in range(combo.count())
        if combo.itemText(index).strip().lower() == normalized
    ]
    if len(matching) > 1:
        raise AmbiguousComboIdentityError(
            COMBO_IDENTITY_MESSAGE_MATCHES_MORE_THAN_ONE_ITEM.format(entered_name=text)
        )
    return matching[0] if matching else None
