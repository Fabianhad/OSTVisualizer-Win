import datetime as dt
import decimal
from typing import Any

from ...domain.services.ost_text_values import format_ost_datetime, format_ost_decimal
from ..mdb.components.serialization import (
    ANNOTATION_TEXT_BLOB_TABLES,
    ANNOTATION_TEXT_ENCODING,
    TEXT_BLOB_ENCODING,
)

_MAX_INTEGER_FORMATTED_FLOAT = 1e15


def _format_float(value: float) -> str:
    if value == int(value) and abs(value) < _MAX_INTEGER_FORMATTED_FLOAT:
        return str(int(value))
    return f"{value:.15f}".rstrip("0").rstrip(".")


def serialize_value(
    value: Any, col_type: type | None = None, *, encoding: str = TEXT_BLOB_ENCODING
) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, dt.datetime):
        return format_ost_datetime(value)
    if isinstance(value, bytes):
        decoded = value.decode(encoding)
        return decoded.replace("\x00", "")
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return _format_float(value)
    if isinstance(value, decimal.Decimal):
        return format_ost_decimal(value)
    return str(value)


def serialize_row(
    row: Any, cursor_description: list[tuple], *, table: str = ""
) -> dict[str, str]:
    result: dict[str, str] = {}
    for i, col_info in enumerate(cursor_description):
        col_name = col_info[0]
        col_type = col_info[1]
        value = row[i]
        encoding = (
            ANNOTATION_TEXT_ENCODING
            if table in ANNOTATION_TEXT_BLOB_TABLES and col_name == "Name"
            else TEXT_BLOB_ENCODING
        )
        result[col_name] = serialize_value(value, col_type, encoding=encoding)
    return result
