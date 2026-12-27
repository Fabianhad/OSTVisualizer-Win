import datetime as dt
import decimal
from collections.abc import Callable
from typing import Any

from ...domain.services.annotation_text_storage import annotation_text_from_bytes
from ...domain.services.ost_text_values import format_ost_datetime, format_ost_decimal
from ..mdb.components.serialization import (
    ANNOTATION_TEXT_BLOB_TABLES,
    TEXT_BLOB_ENCODING,
)

_MAX_INTEGER_FORMATTED_FLOAT = 1e15


def _format_float(value: float) -> str:
    if value == int(value) and abs(value) < _MAX_INTEGER_FORMATTED_FLOAT:
        return str(int(value))
    return f"{value:.15f}".rstrip("0").rstrip(".")


def _decode_text_blob(value: bytes) -> str:
    return value.decode(TEXT_BLOB_ENCODING)


def serialize_value(
    value: Any,
    col_type: type | None = None,
    *,
    decode: Callable[[bytes], str] = _decode_text_blob,
) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, dt.datetime):
        return format_ost_datetime(value)
    if isinstance(value, bytes):
        return decode(value).replace("\x00", "")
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
        decode = (
            annotation_text_from_bytes
            if table in ANNOTATION_TEXT_BLOB_TABLES and col_name == "Name"
            else _decode_text_blob
        )
        result[col_name] = serialize_value(value, col_type, decode=decode)
    return result
