from ....application.dtos.name_changed_error import NameChangedError
from ...database.sql_text import bracketed
from ...parsers.utils.parser import decode_value

_HOLD_NAME_SQL = "UPDATE {table} SET [Name] = [Name] WHERE [UID] = ?"
_READ_NAME_SQL = "SELECT [Name] FROM {table} WHERE [UID] = ?"


def require_shown_name(
    cursor, table: str, uid: int, shown_name: str | None, new_name: str
) -> None:
    if shown_name is None:
        return
    cursor.execute(_HOLD_NAME_SQL.format(table=bracketed(table)), uid)
    cursor.execute(_READ_NAME_SQL.format(table=bracketed(table)), uid)
    row = cursor.fetchone()
    if row is None:
        return
    stored_name = decode_value(row[0])
    if stored_name not in (shown_name, new_name):
        raise NameChangedError(new_name, shown_name, stored_name)
