from collections.abc import Iterable, Iterator, Sequence
from types import MappingProxyType

import pyodbc

from ....domain.entities.annotation import ANNOTATION_KIND_LABELS
from ....domain.entities.identity_refs import ItemUse
from ....shared.texts import (
    BULK_WRITE_HELPERS_LABEL_COMMENTS,
    BULK_WRITE_HELPERS_LABEL_CONDITIONS,
    BULK_WRITE_HELPERS_LABEL_TAKEOFFS,
    BULK_WRITE_HELPERS_LABEL_TAKEOFFS_WITHOUT_A_CONDITION,
    BULK_WRITE_HELPERS_LABEL_ZONES,
    BULK_WRITE_HELPERS_MESSAGE_NEW_CORRELATION_UID_MUST_BE_PRESENT,
    BULK_WRITE_HELPERS_MESSAGE_NO_VALUES_SUPPLIED_FOR_CHUNKED_UID,
)
from ...database.annotation_storage import ANNOTATION_TABLE_BY_TYPE
from ...database.bid_owned_identity import BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE
from ...database.master_data_identity import ItemInUseError
from ...database.sql_text import bracketed
from ...errors import chunk_size_must_be_positive, invalid_uid, invalid_uid_collection
from .sql_helpers import placeholders

ACCESS_BULK_CHUNK_SIZE = BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE


_EXECUTE_UID_IN_UPDATE_CHUNKS_SQL = "UPDATE {table} SET {set_clause} WHERE {where_sql}"
_EXECUTE_UID_IN_DELETE_CHUNKS_SQL = "DELETE FROM {table} WHERE {where_sql}"

_EXISTING_TAKEOFFS_SQL = (
    "SELECT [UID] FROM [BidTakeoffs] WHERE [BidUID]=? AND {where_sql}"
)
_ITEM_NAMES_SQL = "SELECT [UID], {name_columns} FROM {table} WHERE {where_sql}"
_ITEMS_IN_USE_SQL = (
    "SELECT DISTINCT [{column}], {bid_column} FROM {table} WHERE {where_sql}"
)
_TAKEOFF_HAS_CONDITION_SQL = (
    " AND EXISTS (SELECT [BidConditions].[UID] FROM [BidConditions] "
    "WHERE [BidConditions].[UID]=[BidTakeoffs].[BidConditionUID])"
)
_TAKEOFF_HAS_NO_CONDITION_SQL = _TAKEOFF_HAS_CONDITION_SQL.replace(
    "EXISTS", "NOT EXISTS"
)
USER_KINDS = MappingProxyType(
    {
        "BidConditions": BULK_WRITE_HELPERS_LABEL_CONDITIONS,
        "BidZones": BULK_WRITE_HELPERS_LABEL_ZONES,
        "BidComments": BULK_WRITE_HELPERS_LABEL_COMMENTS,
        "BidTakeoffs": BULK_WRITE_HELPERS_LABEL_TAKEOFFS,
    }
    | {
        ANNOTATION_TABLE_BY_TYPE[annotation_type]: label
        for annotation_type, label in ANNOTATION_KIND_LABELS.items()
    }
)


class AccessBulkWriteMixin:
    @staticmethod
    def _held_rows_table_sql(table: str) -> str:
        return bracketed(table)

    def _names_by_uid(
        self, cursor, schema, table: str, table_sql: str, uids, name_columns
    ) -> dict[int, str]:
        names: dict[int, str] = {}
        for chunk in self._iter_access_chunks(uids):
            where_sql, where_params = self._uid_where_clause("UID", chunk)
            cursor.execute(
                _ITEM_NAMES_SQL.format(
                    name_columns=", ".join(
                        schema.optional_column(table, column, "NULL")
                        for column in name_columns
                    ),
                    table=table_sql,
                    where_sql=where_sql,
                ),
                *where_params,
            )
            for uid, *parts in cursor.fetchall():
                name = " ".join(str(part) for part in parts if part).strip()
                names[int(uid)] = name or str(uid)
        return names

    @staticmethod
    def _user_kinds(schema, reference_table: str) -> tuple[tuple[str, str], ...]:
        if (
            reference_table == "BidTakeoffs"
            and schema.column_exists("BidTakeoffs", "BidConditionUID")
            and not schema.optional_table_missing("BidConditions")
        ):
            return (
                (BULK_WRITE_HELPERS_LABEL_TAKEOFFS, _TAKEOFF_HAS_CONDITION_SQL),
                (
                    BULK_WRITE_HELPERS_LABEL_TAKEOFFS_WITHOUT_A_CONDITION,
                    _TAKEOFF_HAS_NO_CONDITION_SQL,
                ),
            )
        return ((USER_KINDS.get(reference_table, ""), ""),)

    def _require_items_not_in_use(
        self,
        cursor,
        schema,
        table: str,
        uid_ints: Sequence[int],
        reference_tables: Iterable[str],
        *reference_columns: str,
        name_columns: tuple[str, ...] = ("Name",),
    ) -> None:
        if not uid_ints:
            return
        names = self._names_by_uid(
            cursor,
            schema,
            table,
            self._held_rows_table_sql(table),
            uid_ints,
            name_columns,
        )
        uses: dict[int, set[tuple[str, int | None]]] = {}
        references = [
            (reference_table, column, *kind)
            for reference_table in reference_tables
            if not schema.optional_table_missing(reference_table)
            for column in reference_columns
            if schema.column_exists(reference_table, column)
            for kind in self._user_kinds(schema, reference_table)
        ]
        for reference_table, column, kind, filter_sql in references:
            for chunk in self._iter_access_chunks(uid_ints):
                where_sql, where_params = self._uid_where_clause(column, chunk)
                cursor.execute(
                    _ITEMS_IN_USE_SQL.format(
                        column=column,
                        bid_column="[UID]"
                        if reference_table == "Bids"
                        else schema.optional_column(reference_table, "BidUID", "NULL"),
                        table=bracketed(reference_table),
                        where_sql=where_sql + filter_sql,
                    ),
                    *where_params,
                )
                for uid, bid_uid in cursor.fetchall():
                    uses.setdefault(int(uid), set()).add((kind, bid_uid))
        if not uses:
            return
        bid_uids = sorted(
            {int(bid) for users in uses.values() for _kind, bid in users if bid}
        )
        bid_names = (
            {}
            if schema.optional_table_missing("Bids")
            else self._names_by_uid(
                cursor, schema, "Bids", bracketed("Bids"), bid_uids, ("JobName",)
            )
        )
        kinds = tuple(dict.fromkeys(kind for _t, _c, kind, _f in references if kind))
        raise ItemInUseError.for_uses(
            ItemUse(
                names.get(uid) or str(uid),
                tuple(kind for kind in kinds if any(kind == k for k, _b in users)),
                tuple(
                    name
                    for bid, name in bid_names.items()
                    if any(bid == b for _k, b in users)
                ),
            )
            for uid, users in sorted(uses.items())
        )

    @staticmethod
    def _require_unique_correlation_uids(uid_values: Iterable, label: str) -> None:
        seen: set[str] = set()
        for raw_uid in uid_values:
            uid = "" if raw_uid is None else str(raw_uid)
            if not uid or uid in seen:
                raise ValueError(
                    BULK_WRITE_HELPERS_MESSAGE_NEW_CORRELATION_UID_MUST_BE_PRESENT.format(
                        label=label, correlation_uid=uid or "<missing>"
                    )
                )
            seen.add(uid)

    def _normalize_int_uids(self, uids: Iterable, label: str) -> list[int]:
        if uids is None or isinstance(uids, (str, bytes)):
            raise invalid_uid_collection(label, uids)
        normalized: list[int] = []
        seen: set[int] = set()
        for uid in uids:
            try:
                uid_int = int(uid)
            except (TypeError, ValueError) as exc:
                raise invalid_uid(label, uid) from exc
            if uid_int in seen:
                continue
            seen.add(uid_int)
            normalized.append(uid_int)
        return normalized

    def _iter_access_chunks(
        self,
        values: Sequence[int],
        chunk_size: int = ACCESS_BULK_CHUNK_SIZE,
    ) -> Iterator[list[int]]:
        if chunk_size <= 0:
            raise chunk_size_must_be_positive()
        for start in range(0, len(values), chunk_size):
            yield list(values[start : start + chunk_size])

    def _execute_uid_in_update_chunks(
        self,
        cursor,
        table: str,
        uid_column: str,
        set_values: dict,
        uid_ints: Sequence[int],
        chunk_size: int = ACCESS_BULK_CHUNK_SIZE,
    ) -> None:
        if not uid_ints:
            return
        if not set_values:
            raise ValueError(
                BULK_WRITE_HELPERS_MESSAGE_NO_VALUES_SUPPLIED_FOR_CHUNKED_UID
            )
        set_clause = ", ".join(f"[{column}]=?" for column in set_values)
        set_params = list(set_values.values())
        for chunk in self._iter_access_chunks(uid_ints, chunk_size):
            where_sql, where_params = self._uid_where_clause(uid_column, chunk)
            cursor.execute(
                _EXECUTE_UID_IN_UPDATE_CHUNKS_SQL.format(
                    table=bracketed(table), set_clause=set_clause, where_sql=where_sql
                ),
                *(set_params + where_params),
            )

    def _execute_uid_in_delete_chunks(
        self,
        cursor,
        table: str,
        uid_column: str,
        uid_ints: Sequence[int],
        chunk_size: int = ACCESS_BULK_CHUNK_SIZE,
    ) -> None:
        if not uid_ints:
            return
        for chunk in self._iter_access_chunks(uid_ints, chunk_size):
            where_sql, where_params = self._uid_where_clause(uid_column, chunk)
            cursor.execute(
                _EXECUTE_UID_IN_DELETE_CHUNKS_SQL.format(
                    table=bracketed(table), where_sql=where_sql
                ),
                *where_params,
            )

    def _existing_takeoff_uids(self, cursor, bid_uid, uids: Iterable) -> set[int]:
        existing: set[int] = set()
        for chunk in self._iter_access_chunks(sorted({int(uid) for uid in uids})):
            where_sql, where_params = self._uid_where_clause("UID", chunk)
            cursor.execute(
                _EXISTING_TAKEOFFS_SQL.format(where_sql=where_sql),
                int(bid_uid),
                *where_params,
            )
            existing.update(int(row[0]) for row in cursor.fetchall())
        return existing

    def _is_access_resource_exceeded(self, exc: BaseException) -> bool:
        if not isinstance(exc, pyodbc.Error):
            return False
        messages = [str(arg) for arg in exc.args]
        messages.append(str(exc))
        return any(
            "HY001" in message or "System resource exceeded" in message
            for message in messages
        )

    @staticmethod
    def _uid_where_clause(uid_column: str, uid_ints: Sequence[int]) -> tuple[str, list]:
        if len(uid_ints) == 1:
            return f"[{uid_column}]=?", [uid_ints[0]]
        return f"[{uid_column}] IN ({placeholders(uid_ints)})", list(uid_ints)
