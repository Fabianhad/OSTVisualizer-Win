from typing import TYPE_CHECKING

from ....application.interfaces.i_database_mutation_executor import ReplacedEntryError
from ....shared.texts import KNOWN_ENTRIES_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED
from ...parsers.utils.parser import decode_value

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from ....application.dtos.known_entry import KnownEntry

_HOLD_NAME_SQL = {
    "bid": "UPDATE [Bids] SET [JobName] = [JobName] WHERE [UID] = ?",
    "project": "UPDATE [BidProjects] SET [Name] = [Name] WHERE [UID] = ?",
}
_READ_NAME_SQL = {
    "bid": "SELECT [JobName] FROM [Bids] WHERE [UID] = ?",
    "project": "SELECT [Name] FROM [BidProjects] WHERE [UID] = ?",
}
ENTRY_TYPES = frozenset(_READ_NAME_SQL)


def stored_name(cursor, resource_type: str, uid: str) -> str | None:
    row = cursor.execute(_READ_NAME_SQL[resource_type], int(uid)).fetchone()
    return None if row is None else decode_value(row[0])


def require_known_entries(
    connection,
    entries: "Iterable[KnownEntry]",
    own_names: "Mapping[tuple[str, str], str | None]",
) -> None:
    for entry in entries:
        key = (entry.resource_type, entry.uid)
        names = {entry.name, own_names.get(key)} - {None}
        if not names:
            continue
        cursor = connection.cursor()
        cursor.execute(_HOLD_NAME_SQL[entry.resource_type], int(entry.uid))
        if stored_name(cursor, *key) not in names:
            raise ReplacedEntryError(KNOWN_ENTRIES_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED)
