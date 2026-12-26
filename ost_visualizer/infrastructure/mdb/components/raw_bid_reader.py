from __future__ import annotations

from typing import TYPE_CHECKING

from ....application.dtos.unread_tables import UnreadTableError
from ....domain.dtos.raw_bid_data_dto import RawBidData
from ...parsers.ost_serializer import serialize_row
from ..schema_compatibility import read_errors_raised
from ..schema_contract import PAGE_SECTIONS, RAW_BID_TABLES, RAW_GLOBAL_TABLES

if TYPE_CHECKING:
    import pyodbc

_TYPICAL_AREA_COUNTS = "BidTypAreaCounts"
_SELECT_TYPICAL_AREA_COUNTS_SQL = (
    "SELECT {select_clause} FROM [BidTypAreaCounts] WHERE [BidAreaUID] IN "
    "(SELECT [UID] FROM [BidAreas] WHERE [BidUID] = ?)"
)


class RawBidReaderMixin:
    def get_raw_bid_data(self, file_path: str, bid_uid: str) -> RawBidData:
        table = None
        try:
            with self._connection(file_path) as connection, read_errors_raised():
                result = RawBidData()
                table = "Bids"
                result.bid_row = self._select_all_single(
                    connection, table, "UID", bid_uid
                )
                for table in RAW_BID_TABLES:
                    result.bid_tables[table] = (
                        self._select_typical_area_counts(connection, bid_uid)
                        if table == _TYPICAL_AREA_COUNTS
                        else self._select_all_filtered(
                            connection, table, "BidUID", bid_uid
                        )
                    )
                page_uids = [row["UID"] for row in result.bid_tables["BidPages"]]
                for table in PAGE_SECTIONS:
                    result.page_tables[table] = self._select_all_by_bid_or_page(
                        connection, table, bid_uid, page_uids
                    )
                for table in RAW_GLOBAL_TABLES:
                    result.global_tables[table] = self._select_all_unfiltered(
                        connection, table
                    )
                table = None
                return result
        except Exception as exc:
            if table is None:
                raise
            raise UnreadTableError(table) from exc

    def _select_typical_area_counts(
        self, connection: pyodbc.Connection, bid_uid: str
    ) -> list[dict[str, str]]:
        schema = self._schema(connection)
        if not schema.column_exists(
            _TYPICAL_AREA_COUNTS, "BidAreaUID"
        ) or not schema.column_exists("BidAreas", "BidUID"):
            return []
        with connection.cursor() as cursor:
            cursor.execute(
                _SELECT_TYPICAL_AREA_COUNTS_SQL.format(
                    select_clause=self._select_all_columns(schema, _TYPICAL_AREA_COUNTS)
                ),
                bid_uid,
            )
            return [serialize_row(row, cursor.description) for row in cursor.fetchall()]
