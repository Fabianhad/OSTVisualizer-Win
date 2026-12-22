from ...shared.texts import (
    SETTINGS_CARDINALITY_MESSAGE_SETTINGS_HAS_MULTIPLE_ROWS_EXPECTED_AT,
    SETTINGS_CARDINALITY_MESSAGE_THIS_DATABASE_CANNOT_CREATE_BIDS_BECAUSE_NEXTBIDNO,
    SETTINGS_CARDINALITY_MESSAGE_THIS_DATABASE_CANNOT_CREATE_BIDS_BECAUSE_SETTINGS_TABLE,
)
from .schema_inspector_contract import IDatabaseSchemaInspector

_FETCH_OPTIONAL_GLOBAL_SETTINGS_ROW_SQL = "SELECT {select_clause} FROM {table_sql}"
_PERSIST_NEXT_BID_NUMBER_INSERT_SQL = "INSERT INTO {table_sql} ([NextBidNo]) VALUES (?)"
_PERSIST_NEXT_BID_NUMBER_UPDATE_SQL = "UPDATE {table_sql} SET [NextBidNo] = ?"


class GlobalSettingsCardinalityError(RuntimeError):
    """Raised when the database has more than one global Settings record."""


class BidNumberAllocationUnavailableError(RuntimeError):
    """Raised when a readable legacy database cannot allocate durable bid numbers."""


def require_writable_bid_number_allocator(
    schema: IDatabaseSchemaInspector,
) -> None:
    if schema.optional_table_missing("Settings"):
        raise BidNumberAllocationUnavailableError(
            SETTINGS_CARDINALITY_MESSAGE_THIS_DATABASE_CANNOT_CREATE_BIDS_BECAUSE_SETTINGS_TABLE
        )
    if not schema.column_exists("Settings", "NextBidNo"):
        raise BidNumberAllocationUnavailableError(
            SETTINGS_CARDINALITY_MESSAGE_THIS_DATABASE_CANNOT_CREATE_BIDS_BECAUSE_NEXTBIDNO
        )


def fetch_optional_global_settings_row(
    cursor,
    select_clause: str,
    *,
    table_sql: str = "[Settings]",
):
    cursor.execute(
        _FETCH_OPTIONAL_GLOBAL_SETTINGS_ROW_SQL.format(
            select_clause=select_clause, table_sql=table_sql
        )
    )
    row = cursor.fetchone()
    if row is not None and cursor.fetchone() is not None:
        raise GlobalSettingsCardinalityError(
            SETTINGS_CARDINALITY_MESSAGE_SETTINGS_HAS_MULTIPLE_ROWS_EXPECTED_AT
        )
    return row


def persist_next_bid_number(
    cursor,
    settings_row,
    next_bid_number: int,
    *,
    table_sql: str = "[Settings]",
) -> None:
    if settings_row is None:
        cursor.execute(
            _PERSIST_NEXT_BID_NUMBER_INSERT_SQL.format(table_sql=table_sql),
            next_bid_number,
        )
        return
    cursor.execute(
        _PERSIST_NEXT_BID_NUMBER_UPDATE_SQL.format(table_sql=table_sql),
        next_bid_number,
    )


def normalize_next_bid_number(value) -> int:
    parsed = int(value) if value not in (None, "") else 1
    return parsed if parsed != 0 else 1
