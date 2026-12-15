from collections.abc import Sequence

_FETCH_OPTIONAL_BID_SETTINGS_ROW_SQL = (
    "SELECT {selected_columns} FROM [BidSettings] WHERE [BidUID]=?"
)


class BidSettingsCardinalityError(RuntimeError):
    """Raised when a bid has more than one settings record."""


def _bidsettings_has_multiple_rows_for_bids(bid_uid) -> BidSettingsCardinalityError:
    return BidSettingsCardinalityError(
        f"BidSettings has multiple rows for Bids.UID={bid_uid}; expected at most one.",
    )


def fetch_optional_bid_settings_row(cursor, bid_uid, columns: Sequence[str]):
    selected_columns = ", ".join(f"[{column}]" for column in columns)
    cursor.execute(
        _FETCH_OPTIONAL_BID_SETTINGS_ROW_SQL.format(selected_columns=selected_columns),
        bid_uid,
    )
    row = cursor.fetchone()
    if row is not None and cursor.fetchone() is not None:
        raise _bidsettings_has_multiple_rows_for_bids(bid_uid)
    return row
