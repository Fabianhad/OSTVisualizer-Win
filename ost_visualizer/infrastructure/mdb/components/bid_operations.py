import datetime as dt
import uuid
from dataclasses import dataclass, field

import pyodbc

from ....application.dtos.left_out_notes_dto import LeftOutNotes
from ....domain.entities.takeoff import (
    find_takeoff_parent_cycle_uids,
    find_takeoff_parent_page_mismatches,
)
from ....shared.texts import (
    BID_OPERATIONS_MESSAGE_NEW_BID_CONTAINS_DUPLICATE_PAGE_FOLDER,
    BID_OPERATIONS_MESSAGE_NEW_BID_PAGE_FOLDER_REFERENCES_UNAVAILABLE,
    BID_OPERATIONS_MESSAGE_NEW_BID_PAGE_REFERENCES_UNAVAILABLE_PAGE,
    BID_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_HIERARCHY,
    BID_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_PERSISTENCE,
    BID_OWNED_IDENTITY_MESSAGE_A_TAKEOFF_AND_ITS_PARENT_MUST,
    SETTINGS_OPERATIONS_MESSAGE_EVERY_PAGE_FOLDER_NEEDS_A_NAME,
)
from ...database.bid_owned_identity import (
    DanglingBidOwnedReferenceError,
    IncoherentBidOwnedScopeError,
    require_acyclic_bid_owned_parent_graph,
    require_existing_unique_bid_owned_uid_matches,
    require_unique_bid_owned_uid_matches,
    require_valid_unique_bid_owned_uids,
)
from ...database.master_data_identity import (
    require_optional_existing_unique_master_data_uid,
)
from ...database.page_area_selection import canonicalize_page_area_settings
from ...database.settings_cardinality import (
    fetch_optional_global_settings_row,
    normalize_next_bid_number,
    persist_next_bid_number,
    require_writable_bid_number_allocator,
)
from ...database.sql_text import bracketed
from ..bid_settings_contract import fetch_optional_bid_settings_row
from ..raw_bid_integrity import (
    BID_RELATIONSHIPS,
    RawBidRelationship,
    _is_clearable_for_export,
)
from ..schema_contract import BID_SECTIONS, BID_TAIL_SECTIONS, PAGE_SECTIONS
from .constants import (
    ADDITIONAL_BID_TABLES_COPIED_BY_DUPLICATION,
    COVER_SHEET_PAGE_SELECTION_TYPE,
    DERIVED_BID_TOTAL_TABLES,
    HANDLED_SEPARATELY,
    PAGE_DELETE_CHILD_TABLES,
    PAGE_DELETE_CONFIRMATION_TABLES,
    TAKEOFF_ANNOTATION_REFERENCE_COLUMNS,
    TAKEOFF_REFERENCE_TABLES,
)
from .identity_allocation import AccessIdentityAllocationMixin
from .serialization import coerce_binary_column_value, encode_annotation_text
from .sql_helpers import placeholders

_BID_SCOPED_PRE = (
    "BidLaborActivity",
    "BidTakeoffTotals",
    "BidLaborCostCodeTotals",
    "BidTypicalGroupTotals",
    "AffectDPCTypGroupViews",
    "BidTypGroupViews",
    "Boost",
    "DPCCalcFilter",
    "BidDPCSubscribers",
    "BidNotes",
    "BidTransactionsHistory",
    "STSTransactionHistory",
    "BidConditionUser",
    "BidPlanRooms",
)
_PAGE_SCOPED = PAGE_DELETE_CHILD_TABLES
_BID_SCOPED_POST = (
    "BidHotLinks",
    "BidNamedViews",
    "BidSettings",
    "BidLaborCostCodes",
    "BidTimeCardStates",
    "BidEmployees",
    "BidConditions",
    "BidZones",
    "BidConditionFolders",
    "BidLayers",
    "BidAreas",
    "BidTypAreas",
    "BidPages",
    "BidPageFolders",
)


_DELETE_BIDS_CASCADE_CHUNK_SELECT_SQL = (
    "(SELECT UID FROM [BidPages] WHERE BidUID IN ({placeholders_sql}))"
)
_DEL_BID_SQL = "DELETE FROM {table} WHERE {bid_filter}"
_DEL_PAGE_SQL = "DELETE FROM {table} WHERE BidPageUID IN {page_subquery}"
_DEL_TAKEOFF_LINK_SQL = (
    "DELETE FROM {table} WHERE {reference_column} IN (SELECT [UID] FROM "
    "[BidTakeoffs] WHERE BidUID IN ({placeholders_sql}))"
)
_DEL_CHILD_BY_BID_PARENT_SQL = (
    "DELETE FROM {child_table} WHERE {child_fk} IN (SELECT [UID] FROM "
    "{parent_table} WHERE BidUID IN ({placeholders_sql}))"
)
_DELETE_BIDS_CASCADE_CHUNK_DELETE_SQL = (
    "DELETE FROM [BidPercents] WHERE [BidTakeoffUID] IN (SELECT [UID] FROM "
    "[BidTakeoffs] WHERE BidUID IN ({placeholders_sql}))"
)
_DELETE_BIDS_CASCADE_CHUNK_UPDATE_SQL = (
    "UPDATE [BidSettings] SET [BidPageSelectedUID]=NULL WHERE "
    "[BidPageSelectedUID] IN {page_subquery}"
)
_DELETE_BIDS_CASCADE_CHUNK_DELETE_2_SQL = (
    "DELETE FROM [ConditionSetStyles] WHERE [ConditionStyleUID] IN (SELECT "
    "[UID] FROM [BidConditions] WHERE BidUID IN ({placeholders_sql}))"
)
_DELETE_BIDS_CASCADE_CHUNK_DELETE_3_SQL = (
    "DELETE FROM [BidTakeoffs] WHERE BidUID IN ({placeholders_sql})"
)
_DELETE_BIDS_CASCADE_CHUNK_DELETE_4_SQL = (
    "DELETE FROM [Bids] WHERE UID IN ({placeholders_sql})"
)
_DUPLICATE_BID_SELECT_SQL = "SELECT {bid_cols_sql} FROM [Bids] WHERE UID = ?"
_DUPLICATE_BID_SELECT_2_SQL = "SELECT {page_cols_sql} FROM [BidPages] WHERE BidUID = ?"
_CREATE_BID_SQL = "SELECT {layer_select} FROM [BidLayers] WHERE [IsTemplate] <> 0"
_SELECT_SQL = "SELECT {cols_sql} FROM {table} WHERE {uid_col} = ?"
_DUPLICATED_CHILD_REFERENCES_SQL = (
    "SELECT [UID], {column} FROM {table} WHERE [UID] IN ({uid_sql}) AND "
    "{column} IS NOT NULL AND {column}<>0"
)
_DUPLICATED_REFERENCE_UIDS_SQL = (
    "SELECT DISTINCT {column} FROM {table} WHERE [BidUID]=? AND {column} IS "
    "NOT NULL AND {column}<>0"
)
_COPY_PAGE_TABLE_ROWS_SQL = (
    "SELECT {selected_columns} FROM {table} AS [page_child] INNER JOIN "
    "[BidPages] AS [owner_page] ON [page_child].[BidPageUID] = "
    "[owner_page].[UID] WHERE [owner_page].[BidUID] = ?"
)
_COPY_OWNED_PAGE_TABLE_ROWS_SQL = (
    f"{_COPY_PAGE_TABLE_ROWS_SQL} AND [page_child].[BidUID] = ?"
)
_COPY_AREA_COUNT_ROWS_SQL = (
    "SELECT {selected_columns} FROM {table} AS [count_row] INNER JOIN "
    "[BidAreas] AS [owner_area] ON "
    "[count_row].[BidAreaUID]=[owner_area].[UID] WHERE "
    "[owner_area].[BidUID]=?"
)
_COPY_CONDITION_SET_STYLE_ROWS_SQL = (
    "SELECT {selected_columns} FROM [ConditionSetStyles] AS [style_row] INNER "
    "JOIN [BidConditions] AS [owner_condition] ON "
    "[style_row].[ConditionStyleUID]=[owner_condition].[UID] WHERE "
    "[owner_condition].[BidUID]=?"
)
_REQUIRE_DUPLICABLE_BID_RELATIONSHIPS_SELECT_SQL = (
    "SELECT [child].[UID], [child].{child_column} FROM {child_table} AS "
    "[child] WHERE [child].[BidUID] = ? AND [child].{child_column} IS NOT "
    "NULL AND [child].{child_column} <> 0"
)
_REQUIRE_DUPLICABLE_BID_RELATIONSHIPS_SELECT_2_SQL = (
    "SELECT {parent_column} FROM {parent_table} WHERE [BidUID] = ?"
)
_REQUIRE_DUPLICABLE_BID_RELATIONSHIPS_SELECT_3_SQL = (
    "SELECT [UID], [ParentUID] FROM {table} WHERE [BidUID] = ?"
)
_ROWS_WITHOUT_A_BID_SQL = (
    "SELECT {parent_column} FROM {parent_table} WHERE [BidUID] IS NULL OR [BidUID]=0"
)
_REQUIRE_DUPLICABLE_INDIRECT_PAGE_RELATIONSHIPS_SELECT_SQL = (
    "SELECT {child_uid_sql}, [child].{child_column} FROM {child_table} AS "
    "[child] INNER JOIN [BidPages] AS [owner_page] ON "
    "[child].[BidPageUID]=[owner_page].[UID] WHERE [owner_page].[BidUID]=? "
    "AND [child].{child_column} IS NOT NULL AND [child].{child_column} <> 0"
)
_REQUIRE_DUPLICABLE_INDIRECT_PAGE_RELATIONSHIPS_SELECT_2_SQL = (
    "SELECT {parent_column} FROM {parent_table} WHERE [BidUID]=?"
)
_UPDATE_PAGE_OWNED_RELATIONSHIP_SQL = (
    "UPDATE {table} SET {set_column}=? WHERE {set_column}=? AND [BidPageUID] "
    "IN (SELECT [UID] FROM [BidPages] WHERE [BidUID]=?)"
)
_UPDATE_IF_COLUMNS_SQL = "UPDATE {table} SET {set_column}=? WHERE {where_clause}"


_TYPICAL_AREA_OF_A_COUNT = RawBidRelationship(
    "BidTypAreaCounts", "BidTypAreaUID", "BidTypAreas"
)


@dataclass(frozen=True)
class _BidCopyPlan:
    excluded_uids: dict[str, set[str]] = field(default_factory=dict)
    cleared_targets: dict[str, set[str]] = field(default_factory=dict)

    def exclude(self, table: str, rows) -> None:
        uids = {str(int(row[0])) for row in rows}
        if uids:
            self.excluded_uids.setdefault(table, set()).update(uids)

    def excluded_count(self) -> int:
        return sum(map(len, self.excluded_uids.values()))

    def included(self, table: str, rows) -> list:
        excluded = self.excluded_uids.get(table)
        if not excluded:
            return list(rows)
        return [row for row in rows if str(int(row[0])) not in excluded]

    def clear_links_to(self, table: str, uids: set[str]) -> None:
        self.cleared_targets.setdefault(table, set()).update(uids)

    def notes_left_out(self) -> int:
        return sum(
            len(self.excluded_uids.get(table, ()))
            for table in PAGE_DELETE_CONFIRMATION_TABLES
        )


def _first_dangling_row(
    cursor, relationship: RawBidRelationship, missing_rows, left_out_uids=frozenset()
):
    if relationship.child_table == "BidTakeoffs" and not _is_clearable_for_export(
        relationship
    ):
        return missing_rows[0]
    cursor.execute(
        _ROWS_WITHOUT_A_BID_SQL.format(
            parent_column=bracketed(relationship.parent_column),
            parent_table=bracketed(relationship.parent_table),
        )
    )
    clearable_uids = {str(int(row[0])) for row in cursor.fetchall()} | left_out_uids
    return next(
        (row for row in missing_rows if str(int(row[1])) not in clearable_uids),
        None,
    )


def _rows_to_copy(rows, excluded_source_uids: set[str] | None) -> list:
    if not excluded_source_uids:
        return list(rows)
    return [row for row in rows if str(int(row["UID"])) not in excluded_source_uids]


def _target_uids(rows) -> set[str]:
    return {str(int(row[1])) for row in rows}


def _bidtypareacounts_uid_references_missing_bidtypareas_uid(
    missing_row, missing_row_2
) -> DanglingBidOwnedReferenceError:
    return DanglingBidOwnedReferenceError(
        "BidTypAreaCounts.UID="
        f"{missing_row}"
        " references missing BidTypAreas.UID="
        f"{missing_row_2}"
        " through BidTypAreaUID.",
    )


def _uid_references_missing_uid_through(
    child_table, missing_row, parent_table, missing_row_2, child_column
) -> DanglingBidOwnedReferenceError:
    return DanglingBidOwnedReferenceError(
        f"{child_table}"
        ".UID="
        f"{missing_row}"
        " references missing "
        f"{parent_table}"
        ".UID="
        f"{missing_row_2}"
        " through "
        f"{child_column}"
        ".",
    )


def _references_unavailable_source_bidpages_uid(
    table, old_page_uid
) -> DanglingBidOwnedReferenceError:
    return DanglingBidOwnedReferenceError(
        f"{table} references unavailable source BidPages.UID={old_page_uid}.",
    )


def _require_new_folder_names(new_folders) -> None:
    if any(not str(folder.get("name") or "").strip() for folder in new_folders):
        raise ValueError(SETTINGS_OPERATIONS_MESSAGE_EVERY_PAGE_FOLDER_NEEDS_A_NAME)


def _require_new_folder_support(schema, new_folders) -> None:
    if new_folders and schema.optional_table_missing("BidPageFolders"):
        raise RuntimeError(
            BID_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_PERSISTENCE
        )
    if (
        new_folders
        and not schema.column_exists("BidPageFolders", "ParentUID")
        and any(
            folder.get("parent_uid") not in (None, "", 0, "0") for folder in new_folders
        )
    ):
        raise RuntimeError(
            BID_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_HIERARCHY
        )


@dataclass(frozen=True)
class _NewBidDefaults:
    next_bid_no: int
    scale_style: object
    sf1: object
    sf2: object
    pw: object
    ph: object
    mb: object
    ti: object


def _resolve_new_bid_folder_uid(raw_uid, local_folder_uid_map: dict[str, int]):
    if raw_uid and str(raw_uid) in local_folder_uid_map:
        return local_folder_uid_map[str(raw_uid)]
    if raw_uid:
        try:
            return int(raw_uid)
        except (ValueError, TypeError):
            return None
    return None


def _require_duplicable_bid_source_references(cursor, schema, bid_uid, bid_data):
    for column, table in (
        ("JobStatusUID", "JobStatuses"),
        ("EstimatorUID", "Employees"),
        ("PrManagerUID", "Employees"),
        ("JobSiteManagerUID", "Employees"),
    ):
        if column in bid_data:
            require_optional_existing_unique_master_data_uid(
                cursor, table, bid_data[column]
            )
    if not schema.optional_table_missing("BidSettings"):
        schema.require_column("BidSettings", "BidUID")
        fetch_optional_bid_settings_row(cursor, bid_uid, ("BidUID",))


class BidOperationsMixin(AccessIdentityAllocationMixin):
    @staticmethod
    def _global_settings_read_table_sql() -> str:
        return "[Settings]"

    @staticmethod
    def _global_settings_write_table_sql() -> str:
        return "[Settings]"

    def delete_bids(self, db_path: str, bid_uids: list[str]) -> bool:
        if not bid_uids:
            return True
        try:
            uids = self._normalize_int_uids(bid_uids, "Bids")
        except (TypeError, ValueError) as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning("Invalid bid uids passed to delete_bids: %s", bid_uids)
            return False
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "Bids", ("UID",))
                cursor = conn.cursor()
                require_unique_bid_owned_uid_matches(cursor, "Bids", uids)
                for uid_chunk in self._iter_access_chunks(uids):
                    self._delete_bids_cascade_chunk(cursor, schema, uid_chunk)
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to delete bids %s from %s", bid_uids, db_path)
            return False

    def _delete_bids_cascade_chunk(self, cursor, schema, uids: list[int]) -> None:
        placeholders_sql = placeholders(uids)
        page_subquery = _DELETE_BIDS_CASCADE_CHUNK_SELECT_SQL.format(
            placeholders_sql=placeholders_sql
        )
        bid_filter = f"BidUID IN ({placeholders_sql})"

        def _del_bid(table: str) -> None:
            if schema.optional_table_missing(table) or not schema.column_exists(
                table, "BidUID"
            ):
                return
            cursor.execute(
                _DEL_BID_SQL.format(table=bracketed(table), bid_filter=bid_filter),
                *uids,
            )

        def _del_page(table: str) -> None:
            if (
                schema.optional_table_missing(table)
                or schema.optional_table_missing("BidPages")
                or not schema.column_exists(table, "BidPageUID")
                or not schema.column_exists("BidPages", "UID")
                or not schema.column_exists("BidPages", "BidUID")
            ):
                return
            cursor.execute(
                _DEL_PAGE_SQL.format(
                    table=bracketed(table), page_subquery=page_subquery
                ),
                *uids,
            )

        def _del_takeoff_link(table: str) -> None:
            if (
                schema.optional_table_missing(table)
                or schema.optional_table_missing("BidTakeoffs")
                or not schema.column_exists("BidTakeoffs", "UID")
                or not schema.column_exists("BidTakeoffs", "BidUID")
            ):
                return
            for reference_column in TAKEOFF_ANNOTATION_REFERENCE_COLUMNS:
                if not schema.column_exists(table, reference_column):
                    continue
                cursor.execute(
                    _DEL_TAKEOFF_LINK_SQL.format(
                        table=bracketed(table),
                        reference_column=bracketed(reference_column),
                        placeholders_sql=placeholders_sql,
                    ),
                    *uids,
                )

        def _del_child_by_bid_parent(
            child_table: str, child_fk: str, parent_table: str
        ) -> None:
            if (
                schema.optional_table_missing(child_table)
                or schema.optional_table_missing(parent_table)
                or not schema.column_exists(child_table, child_fk)
                or not schema.column_exists(parent_table, "UID")
                or not schema.column_exists(parent_table, "BidUID")
            ):
                return
            cursor.execute(
                _DEL_CHILD_BY_BID_PARENT_SQL.format(
                    child_table=bracketed(child_table),
                    child_fk=bracketed(child_fk),
                    parent_table=bracketed(parent_table),
                    placeholders_sql=placeholders_sql,
                ),
                *uids,
            )

        if (
            not schema.optional_table_missing("BidPercents")
            and not schema.optional_table_missing("BidTakeoffs")
            and schema.column_exists("BidPercents", "BidTakeoffUID")
            and schema.column_exists("BidTakeoffs", "UID")
            and schema.column_exists("BidTakeoffs", "BidUID")
        ):
            cursor.execute(
                _DELETE_BIDS_CASCADE_CHUNK_DELETE_SQL.format(
                    placeholders_sql=placeholders_sql
                ),
                *uids,
            )
        if (
            not schema.optional_table_missing("BidSettings")
            and not schema.optional_table_missing("BidPages")
            and schema.column_exists("BidSettings", "BidPageSelectedUID")
            and schema.column_exists("BidPages", "UID")
            and schema.column_exists("BidPages", "BidUID")
        ):
            cursor.execute(
                _DELETE_BIDS_CASCADE_CHUNK_UPDATE_SQL.format(
                    page_subquery=page_subquery
                ),
                *uids,
            )
        for table in TAKEOFF_REFERENCE_TABLES:
            _del_takeoff_link(table)
        for table in _PAGE_SCOPED:
            _del_page(table)
            _del_bid(table)
        _del_child_by_bid_parent(
            "BidPercents", "BidLaborActivityUID", "BidLaborActivity"
        )
        for table in _BID_SCOPED_PRE:
            _del_bid(table)
        for parent_table, child_fk in (
            ("BidLaborCostCodes", "BidLaborCostCodeUID"),
            ("BidTimeCardStates", "BidTimeCardStateUID"),
        ):
            _del_child_by_bid_parent("BidPercents", child_fk, parent_table)
        for parent_table, child_fk in (
            ("BidEmployees", "BidEmployeeUID"),
            ("BidAreas", "BidAreaUID"),
            ("BidTypAreas", "BidTypicalAreaUID"),
            ("BidLaborCostCodes", "BidLaborCostCodeUID"),
            ("BidTimeCardStates", "BidTimeCardStateUID"),
        ):
            _del_child_by_bid_parent("BidTimeCards", child_fk, parent_table)
        for parent_table, child_fk in (
            ("BidAreas", "BidAreaUID"),
            ("BidTypAreas", "BidTypAreaUID"),
        ):
            _del_child_by_bid_parent("BidTypAreaCounts", child_fk, parent_table)
            _del_child_by_bid_parent("BidPageSettings", child_fk, parent_table)
        if (
            not schema.optional_table_missing("ConditionSetStyles")
            and not schema.optional_table_missing("BidConditions")
            and schema.column_exists("ConditionSetStyles", "ConditionStyleUID")
            and schema.column_exists("BidConditions", "UID")
            and schema.column_exists("BidConditions", "BidUID")
        ):
            cursor.execute(
                _DELETE_BIDS_CASCADE_CHUNK_DELETE_2_SQL.format(
                    placeholders_sql=placeholders_sql
                ),
                *uids,
            )
        if not schema.optional_table_missing("BidTakeoffs"):
            if schema.column_exists("BidTakeoffs", "BidUID"):
                cursor.execute(
                    _DELETE_BIDS_CASCADE_CHUNK_DELETE_3_SQL.format(
                        placeholders_sql=placeholders_sql
                    ),
                    *uids,
                )
            else:
                _del_page("BidTakeoffs")
        for table in _BID_SCOPED_POST:
            _del_bid(table)
        cursor.execute(
            _DELETE_BIDS_CASCADE_CHUNK_DELETE_4_SQL.format(
                placeholders_sql=placeholders_sql
            ),
            *uids,
        )

    def duplicate_bid(
        self, db_path: str, bid_uid: str, left_out_notes: LeftOutNotes | None = None
    ) -> str | None:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "Bids", ("UID",))
                cursor = conn.cursor()
                require_unique_bid_owned_uid_matches(cursor, "Bids", (bid_uid,))
                bid_cols = sorted(schema.get_columns("Bids"))
                cursor.execute(
                    _DUPLICATE_BID_SELECT_SQL.format(
                        bid_cols_sql=", ".join(f"[{c}]" for c in bid_cols)
                    ),
                    bid_uid,
                )
                cols = [d[0] for d in cursor.description]
                source_row = cursor.fetchone()
                if not source_row:
                    return None
                bid_data = dict(zip(cols, source_row, strict=False))
                _require_duplicable_bid_source_references(
                    cursor, schema, bid_uid, bid_data
                )
                copy_plan = self._require_duplicable_bid_relationships(
                    cursor, schema, int(bid_uid)
                )
                require_writable_bid_number_allocator(schema)
                settings_row = fetch_optional_global_settings_row(
                    cursor,
                    "[NextBidNo]",
                    table_sql=self._global_settings_read_table_sql(),
                )
                next_bid_no = normalize_next_bid_number(
                    settings_row[0] if settings_row is not None else None
                )
                now = dt.datetime.now()
                new_guid = "{" + str(uuid.uuid4()).upper() + "}"
                new_bid_uid_int = self._next_uid_preserving_references(
                    cursor, schema, "Bids"
                )
                insert_cols = list(cols)
                overrides = {
                    "UID": new_bid_uid_int,
                    "BidNo": next_bid_no,
                    "GUID": new_guid,
                    "CopyFromBidNO": bid_data.get("BidNo"),
                    "CopyTimeStamp": now,
                    "CreateDateTime": now,
                    "ModDateTime": now,
                }
                self._execute_insert_values(
                    cursor,
                    schema,
                    "Bids",
                    {c: overrides.get(c, bid_data[c]) for c in insert_cols},
                    ("UID",),
                    "duplicate_bid",
                )
                new_bid_uid = str(new_bid_uid_int)
                duplicated_uid_maps: dict[str, dict[str, str | None]] = {}
                _uid_map_tables = {
                    "BidConditions",
                    "BidConditionFolders",
                    "BidLayers",
                    "BidAreas",
                    "BidPageFolders",
                    "BidNamedViews",
                }
                bid_tables = (
                    [
                        t
                        for t in BID_SECTIONS
                        if t not in HANDLED_SEPARATELY and t != "BidTypAreaCounts"
                    ]
                    + list(HANDLED_SEPARATELY - _uid_map_tables)
                    + [t for t in BID_TAIL_SECTIONS if t not in HANDLED_SEPARATELY]
                    + list(ADDITIONAL_BID_TABLES_COPIED_BY_DUPLICATION)
                )
                for table in bid_tables:
                    duplicated_uid_maps.setdefault(table, {}).update(
                        self._copy_bid_table_rows(
                            cursor,
                            table,
                            "BidUID",
                            bid_uid,
                            new_bid_uid,
                            excluded_source_uids=copy_plan.excluded_uids.get(table),
                            schema=schema,
                        )
                        or {}
                    )
                cond_folder_uid_map = self._copy_with_uid_map(
                    cursor,
                    "BidConditionFolders",
                    "BidUID",
                    bid_uid,
                    new_bid_uid,
                    schema=schema,
                )
                duplicated_uid_maps["BidConditionFolders"] = cond_folder_uid_map
                layer_uid_map = self._copy_with_uid_map(
                    cursor,
                    "BidLayers",
                    "BidUID",
                    bid_uid,
                    new_bid_uid,
                    schema=schema,
                )
                duplicated_uid_maps["BidLayers"] = layer_uid_map
                cond_uid_map = self._copy_with_uid_map(
                    cursor,
                    "BidConditions",
                    "BidUID",
                    bid_uid,
                    new_bid_uid,
                    schema=schema,
                    relationship_uid_maps=duplicated_uid_maps,
                )
                duplicated_uid_maps["BidConditions"] = cond_uid_map
                self._copy_condition_set_style_rows(
                    cursor, schema, bid_uid, cond_uid_map
                )
                area_uid_map = self._copy_with_uid_map(
                    cursor,
                    "BidAreas",
                    "BidUID",
                    bid_uid,
                    new_bid_uid,
                    schema=schema,
                )
                duplicated_uid_maps["BidAreas"] = area_uid_map
                duplicated_uid_maps["BidTypAreaCounts"] = self._copy_area_count_rows(
                    cursor,
                    schema,
                    bid_uid,
                    area_uid_map,
                    duplicated_uid_maps.get("BidTypAreas", {}),
                    copy_plan.excluded_uids.get("BidTypAreaCounts"),
                )
                page_folder_uid_map = self._copy_with_uid_map(
                    cursor,
                    "BidPageFolders",
                    "BidUID",
                    bid_uid,
                    new_bid_uid,
                    schema=schema,
                )
                duplicated_uid_maps["BidPageFolders"] = page_folder_uid_map
                named_view_uid_map = self._copy_with_uid_map(
                    cursor,
                    "BidNamedViews",
                    "BidUID",
                    bid_uid,
                    new_bid_uid,
                    schema=schema,
                    excluded_source_uids=copy_plan.excluded_uids.get("BidNamedViews"),
                )
                duplicated_uid_maps["BidNamedViews"] = named_view_uid_map
                page_uid_map = self._copy_duplicated_bid_pages(
                    cursor, schema, bid_uid, new_bid_uid
                )
                duplicated_uid_maps["BidPages"] = page_uid_map
                for table in PAGE_SECTIONS:
                    duplicated_uid_maps.setdefault(table, {}).update(
                        self._copy_page_table_rows(
                            cursor,
                            schema,
                            table,
                            bid_uid,
                            new_bid_uid,
                            page_uid_map,
                            copy_plan.excluded_uids.get(table),
                        )
                        or {}
                    )
                for table, uids in copy_plan.cleared_targets.items():
                    duplicated_uid_maps.setdefault(table, {}).update(
                        dict.fromkeys(uids)
                    )
                self._remap_duplicated_relationships(
                    cursor, schema, duplicated_uid_maps, new_bid_uid
                )
                self._remap_duplicated_cover_sheet_selection(
                    cursor,
                    schema,
                    bid_data,
                    page_uid_map,
                    new_bid_uid,
                )
                persist_next_bid_number(
                    cursor,
                    settings_row,
                    next_bid_no + 1,
                    table_sql=self._global_settings_write_table_sql(),
                )
                if left_out_notes is not None:
                    left_out_notes.count += copy_plan.notes_left_out()
                return new_bid_uid
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to duplicate bid %s in %s", bid_uid, db_path)
            return None

    def _copy_duplicated_bid_pages(
        self, cursor, schema, bid_uid: str, new_bid_uid: str
    ) -> dict[str, str]:
        page_cols = sorted(schema.get_columns("BidPages"))
        cursor.execute(
            _DUPLICATE_BID_SELECT_2_SQL.format(
                page_cols_sql=", ".join(f"[{c}]" for c in page_cols)
            ),
            bid_uid,
        )
        page_rows = cursor.fetchall()
        require_valid_unique_bid_owned_uids(
            (page_row[page_cols.index("UID")] for page_row in page_rows),
            "BidPages",
        )
        page_uid_map = {}
        insert_page_cols = list(page_cols)
        new_page_uids = self._next_uids_preserving_references(
            cursor, schema, "BidPages", len(page_rows)
        )
        for page_row, new_page_uid_int in zip(page_rows, new_page_uids, strict=False):
            page_data = dict(zip(page_cols, page_row, strict=False))
            old_page_uid = str(int(page_data["UID"]))
            if "GUID" in page_data:
                page_data["GUID"] = "{" + str(uuid.uuid4()).upper() + "}"
            page_values = [
                (
                    new_page_uid_int
                    if c == "UID"
                    else new_bid_uid
                    if c == "BidUID"
                    else page_data[c]
                )
                for c in insert_page_cols
            ]
            self._execute_insert_values(
                cursor,
                schema,
                "BidPages",
                dict(zip(insert_page_cols, page_values, strict=False)),
                ("UID", "BidUID"),
                "duplicate_bid_page",
            )
            new_page_uid = str(new_page_uid_int)
            page_uid_map[old_page_uid] = new_page_uid
        return page_uid_map

    def create_bid(
        self, db_path: str, project_uid: str | None, updates: dict[str, object]
    ) -> str | None:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "Bids", ("UID", "JobName"))
                require_writable_bid_number_allocator(schema)
                cursor = conn.cursor()
                if project_uid:
                    require_existing_unique_bid_owned_uid_matches(
                        cursor, "BidProjects", (project_uid,)
                    )
                new_folders = self._require_valid_new_bid_folder_references(updates)
                _require_new_folder_names(new_folders)
                _require_new_folder_support(schema, new_folders)
                job_status_uid, estimator_uid = self._new_bid_master_data_uids(
                    cursor, schema, updates
                )
                settings_row, defaults = self._fetch_new_bid_defaults(cursor, schema)
                new_bid_uid = self._next_uid_preserving_references(
                    cursor, schema, "Bids"
                )
                new_guid = "{" + str(uuid.uuid4()).upper() + "}"
                now = dt.datetime.now().replace(second=0, microsecond=0)
                notes_raw = updates.get("notes", "") or ""
                notes_val = encode_annotation_text(notes_raw)
                self._execute_insert_values(
                    cursor,
                    schema,
                    "Bids",
                    {
                        "UID": new_bid_uid,
                        "BidProjectUID": int(project_uid) if project_uid else None,
                        "GUID": new_guid,
                        "BidNo": defaults.next_bid_no,
                        "JobName": updates.get("job_name", "") or "",
                        "JobStatusUID": job_status_uid,
                        "EstimatorUID": estimator_uid,
                        "Notes": notes_val,
                        "BidDate": updates.get("bid_date"),
                        "JobID": updates.get("job_id", "") or "",
                        "CreateDateTime": now,
                        "MeasureBase": updates.get("measure_base", defaults.mb),
                        "TakeoffIncrements": updates.get(
                            "takeoff_increments", defaults.ti
                        ),
                        "ScaleStyle": updates.get("scale_style", defaults.scale_style),
                        "ScaleFactor1": updates.get("scale_factor1", defaults.sf1),
                        "ScaleFactor2": updates.get("scale_factor2", defaults.sf2),
                        "PageWidth": updates.get("page_width", defaults.pw),
                        "PageHeight": updates.get("page_height", defaults.ph),
                        "HoursPerDay": 8,
                        "LegendFlags": 41,
                        "BidType": 0,
                        "PriceUsing": 0,
                        "WeekStartDay": 0,
                        "PageScale": 0.0,
                        "CoverSheetSelItemType": 1,
                    },
                    ("UID", "JobName"),
                    "create_bid",
                )
                self._insert_new_bid_template_layers(cursor, schema, new_bid_uid)
                pages = updates.get("pages", [])
                local_folder_uid_map = self._insert_new_bid_folders(
                    cursor, schema, new_bid_uid, new_folders
                )
                first_page_uid = self._insert_new_bid_pages(
                    cursor,
                    schema,
                    new_bid_uid,
                    pages,
                    local_folder_uid_map,
                    updates,
                    defaults,
                )
                self._insert_new_bid_settings_and_selection(
                    cursor, schema, new_bid_uid, first_page_uid
                )
                persist_next_bid_number(
                    cursor,
                    settings_row,
                    defaults.next_bid_no + 1,
                    table_sql=self._global_settings_write_table_sql(),
                )
                return str(new_bid_uid)
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to create bid in %s for project %s", db_path, project_uid
            )
            return None

    def _new_bid_master_data_uids(self, cursor, schema, updates: dict[str, object]):
        job_status_uid = updates.get("job_status_uid")
        if schema.column_exists("Bids", "JobStatusUID"):
            job_status_uid = require_optional_existing_unique_master_data_uid(
                cursor,
                "JobStatuses",
                job_status_uid,
                table_sql=self._held_rows_table_sql("JobStatuses"),
            )
        estimator_uid = updates.get("estimator_uid")
        if schema.column_exists("Bids", "EstimatorUID"):
            estimator_uid = require_optional_existing_unique_master_data_uid(
                cursor,
                "Employees",
                estimator_uid,
                table_sql=self._held_rows_table_sql("Employees"),
            )
        return job_status_uid, estimator_uid

    def _fetch_new_bid_defaults(self, cursor, schema):
        settings_select = ", ".join(
            [
                schema.optional_column("Settings", "NextBidNo", "1"),
                schema.optional_column("Settings", "ScaleStyle", "1"),
                schema.optional_column("Settings", "ScaleFactor1", "0.125"),
                schema.optional_column("Settings", "ScaleFactor2", "12"),
                schema.optional_column("Settings", "PageWidth", "42"),
                schema.optional_column("Settings", "PageHeight", "30"),
                schema.optional_column("Settings", "MeasureBase", "0"),
                schema.optional_column("Settings", "TakeoffIncrements", "1"),
            ]
        )
        settings_row = fetch_optional_global_settings_row(
            cursor,
            settings_select,
            table_sql=self._global_settings_read_table_sql(),
        )
        if settings_row:
            defaults = _NewBidDefaults(
                next_bid_no=normalize_next_bid_number(settings_row.NextBidNo),
                scale_style=settings_row.ScaleStyle or 1,
                sf1=settings_row.ScaleFactor1 or 0.125,
                sf2=settings_row.ScaleFactor2 or 12.0,
                pw=settings_row.PageWidth or 42.0,
                ph=settings_row.PageHeight or 30.0,
                mb=settings_row.MeasureBase or 0,
                ti=settings_row.TakeoffIncrements or 1.0,
            )
        else:
            defaults = _NewBidDefaults(
                next_bid_no=1,
                scale_style=1,
                sf1=0.125,
                sf2=12.0,
                pw=42.0,
                ph=30.0,
                mb=0,
                ti=1.0,
            )
        return settings_row, defaults

    def _insert_new_bid_template_layers(self, cursor, schema, new_bid_uid) -> None:
        template_rows = []
        if not schema.optional_table_missing("BidLayers") and schema.column_exists(
            "BidLayers", "IsTemplate"
        ):
            layer_select = ", ".join(
                [
                    schema.optional_column("BidLayers", "UID", "NULL"),
                    schema.optional_column("BidLayers", "Name", "NULL"),
                    schema.optional_column("BidLayers", "Show", "-1"),
                    schema.optional_column("BidLayers", "IsLocked", "0"),
                    schema.optional_column("BidLayers", "Sequence", "0"),
                ]
            )
            cursor.execute(_CREATE_BID_SQL.format(layer_select=layer_select))
            template_rows = cursor.fetchall()
        template_uids = iter(
            self._next_uids_preserving_references(
                cursor, schema, "BidLayers", len(template_rows)
            )
        )
        for i, (tpl, assigned_uid) in enumerate(
            zip(template_rows, template_uids, strict=False)
        ):
            show_val = -1 if tpl.Show in (True, -1, 1) else 0
            locked_val = -1 if tpl.IsLocked in (True, -1, 1) else 0
            self._execute_insert_values(
                cursor,
                schema,
                "BidLayers",
                {
                    "UID": assigned_uid,
                    "BidUID": new_bid_uid,
                    "Name": tpl.Name,
                    "Show": show_val,
                    "IsLocked": locked_val,
                    "Sequence": tpl.Sequence if tpl.Sequence is not None else i,
                    "IsTemplate": 0,
                },
                ("UID", "BidUID", "Name"),
                "create_bid_layer",
            )

    def _insert_new_bid_folders(
        self, cursor, schema, new_bid_uid, new_folders
    ) -> dict[str, int]:
        local_folder_uid_map: dict[str, int] = {}
        if not new_folders:
            return local_folder_uid_map
        folder_uids = iter(
            self._next_uids_preserving_references(
                cursor, schema, "BidPageFolders", len(new_folders)
            )
        )
        for nf, assigned_uid in zip(new_folders, folder_uids, strict=False):
            parent_val = _resolve_new_bid_folder_uid(
                nf.get("parent_uid"), local_folder_uid_map
            )
            self._execute_insert_values(
                cursor,
                schema,
                "BidPageFolders",
                {
                    "UID": assigned_uid,
                    "BidUID": new_bid_uid,
                    "Name": nf["name"],
                    "ParentUID": parent_val,
                },
                ("UID", "BidUID", "Name"),
                "create_bid_page_folder",
            )
            local_uid = nf.get("local_uid")
            if local_uid:
                local_folder_uid_map[str(local_uid)] = assigned_uid
        return local_folder_uid_map

    def _insert_new_bid_pages(
        self,
        cursor,
        schema,
        new_bid_uid,
        pages,
        local_folder_uid_map: dict[str, int],
        updates: dict[str, object],
        defaults: _NewBidDefaults,
    ):
        first_page_uid = None
        writable_pages = [page for page in pages if page.get("width") is not None]
        page_uids = iter(
            self._next_uids_preserving_references(
                cursor, schema, "BidPages", len(writable_pages)
            )
        )
        has_legends = not schema.optional_table_missing("BidLegends")
        legend_uids = iter(
            self._next_uids_preserving_references(
                cursor,
                schema,
                "BidLegends",
                len(writable_pages) if has_legends else 0,
            )
        )
        for page_counter, (page, page_uid) in enumerate(
            zip(writable_pages, page_uids, strict=False)
        ):
            if first_page_uid is None:
                first_page_uid = page_uid
            page_guid = "{" + str(uuid.uuid4()).upper() + "}"
            folder_uid_val = _resolve_new_bid_folder_uid(
                page.get("folder_uid"), local_folder_uid_map
            )
            self._execute_insert_values(
                cursor,
                schema,
                "BidPages",
                {
                    "UID": page_uid,
                    "BidUID": new_bid_uid,
                    "SheetNo": page.get("sheet_no") or "",
                    "Name": page.get("name") or "",
                    "Width": page["width"],
                    "Height": page["height"],
                    "ScaleFactor1": page.get("scale_factor1", defaults.sf1),
                    "ScaleFactor2": page.get("scale_factor2", defaults.sf2),
                    "Show": page.get("show_mode", 0),
                    "RasterDrawMethod": 1,
                    "ScaleStyle": updates.get("scale_style", defaults.scale_style),
                    "GUID": page_guid,
                    "Index1": page.get("index") or 1,
                    "Sequence": page.get("sequence") or (page_counter + 1),
                    "MultiPageCount": page.get("multi_page_count") or 0,
                    "ImagePath": page.get("image_path") or "",
                    "OverlayImagePath": page.get("overlay_path") or "",
                    "BidPageFolderUID": folder_uid_val,
                },
                ("UID", "BidUID"),
                "create_bid_page",
            )
            if has_legends:
                self._execute_insert_values(
                    cursor,
                    schema,
                    "BidLegends",
                    {
                        "UID": next(legend_uids),
                        "BidUID": new_bid_uid,
                        "BidPageUID": page_uid,
                        "FontName": "Arial",
                        "FontSize": 10,
                        "MoveToCorner": -1,
                    },
                    ("UID", "BidUID", "BidPageUID"),
                    "create_bid_legend",
                )
        return first_page_uid

    def _insert_new_bid_settings_and_selection(
        self, cursor, schema, new_bid_uid, first_page_uid
    ) -> None:
        if not schema.optional_table_missing("BidSettings"):
            self._execute_insert_values(
                cursor,
                schema,
                "BidSettings",
                {
                    "UID": new_bid_uid,
                    "BidUID": new_bid_uid,
                    "BidPageSelectedUID": first_page_uid,
                },
                ("BidUID",),
                "create_bid_settings",
            )
        if first_page_uid is not None:
            self._execute_update_values(
                cursor,
                schema,
                "Bids",
                {"CoverSheetSelItemUID": first_page_uid},
                ("UID",),
                "[UID] = ?",
                [new_bid_uid],
                "create_bid_cover_sheet_selection",
                allow_empty=True,
            )

    @staticmethod
    def _require_valid_new_bid_folder_references(
        updates: dict[str, object],
    ) -> list[dict]:
        normalized_folders: list[dict] = []
        folder_by_uid: dict[str, dict] = {}
        parent_by_uid: dict[str, str | None] = {}
        for index, source_folder in enumerate(updates.get("new_folders", [])):
            folder = dict(source_folder)
            local_uid = str(folder.get("local_uid") or f"__folder_{index}")
            if local_uid in folder_by_uid:
                raise ValueError(
                    BID_OPERATIONS_MESSAGE_NEW_BID_CONTAINS_DUPLICATE_PAGE_FOLDER.format(
                        local_uid=local_uid
                    )
                )
            folder["local_uid"] = local_uid
            normalized_folders.append(folder)
            folder_by_uid[local_uid] = folder
            parent_uid = folder.get("parent_uid")
            parent_by_uid[local_uid] = (
                None if parent_uid in (None, "", 0, "0") else str(parent_uid)
            )
        for local_uid, parent_uid in parent_by_uid.items():
            if parent_uid is not None and parent_uid not in folder_by_uid:
                raise DanglingBidOwnedReferenceError(
                    BID_OPERATIONS_MESSAGE_NEW_BID_PAGE_FOLDER_REFERENCES_UNAVAILABLE.format(
                        local_uid=local_uid, parent_uid=parent_uid
                    )
                )
        require_acyclic_bid_owned_parent_graph(parent_by_uid, "BidPageFolders")
        for page in updates.get("pages", []):
            folder_uid = page.get("folder_uid")
            if folder_uid in (None, "", 0, "0"):
                continue
            if str(folder_uid) not in folder_by_uid:
                raise DanglingBidOwnedReferenceError(
                    BID_OPERATIONS_MESSAGE_NEW_BID_PAGE_REFERENCES_UNAVAILABLE_PAGE.format(
                        folder_uid=folder_uid
                    )
                )
        ordered_folders: list[dict] = []
        appended: set[str] = set()

        def append_with_parent(local_uid: str) -> None:
            if local_uid in appended:
                return
            parent_uid = parent_by_uid[local_uid]
            if parent_uid is not None:
                append_with_parent(parent_uid)
            ordered_folders.append(folder_by_uid[local_uid])
            appended.add(local_uid)

        for folder in normalized_folders:
            append_with_parent(str(folder["local_uid"]))
        return ordered_folders

    def _copy_bid_table_rows(
        self,
        cursor: pyodbc.Cursor,
        table: str,
        uid_col: str,
        old_uid: str,
        new_uid: str,
        extra_overrides: dict | None = None,
        excluded_source_uids: set[str] | None = None,
        schema=None,
    ) -> dict[str, str]:
        uid_map: dict[str, str] = {}
        if schema is None:
            schema = self._schema(cursor.connection)
        if schema.optional_table_missing(table) or not schema.column_exists(
            table, uid_col
        ):
            return uid_map
        cols = sorted(schema.get_columns(table))
        cursor.execute(
            _SELECT_SQL.format(
                cols_sql=", ".join(f"[{c}]" for c in cols),
                table=bracketed(table),
                uid_col=bracketed(uid_col),
            ),
            old_uid,
        )
        binary_cols = {d[0] for d in cursor.description if d[1] is bytearray}
        rows = [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]
        if not rows:
            return uid_map
        rows = _rows_to_copy(rows, excluded_source_uids if "UID" in cols else None)
        if not rows:
            return uid_map
        if table == "BidPageSettings":
            rows = canonicalize_page_area_settings(rows)
        has_uid = "UID" in cols
        if has_uid:
            require_valid_unique_bid_owned_uids((row["UID"] for row in rows), table)
            new_row_uids = iter(
                self._next_uids_preserving_references(cursor, schema, table, len(rows))
            )
        insert_cols = cols
        for row_data in rows:
            row_data[uid_col] = new_uid
            if extra_overrides:
                row_data.update(extra_overrides)
            if "GUID" in row_data:
                row_data["GUID"] = "{" + str(uuid.uuid4()).upper() + "}"
            if has_uid:
                old_row_uid = str(int(row_data["UID"]))
                new_row_uid = next(new_row_uids)
                row_data["UID"] = new_row_uid
            values = []
            for c in insert_cols:
                val = row_data[c]
                if c in binary_cols and val is not None:
                    val = coerce_binary_column_value(val)
                values.append(val)
            self._execute_insert_values(
                cursor,
                schema,
                table,
                dict(zip(insert_cols, values, strict=False)),
                (uid_col,),
                f"copy_{table}",
            )
            if has_uid:
                uid_map[old_row_uid] = str(new_row_uid)
        return uid_map

    def _remap_duplicated_relationships(
        self,
        cursor,
        schema,
        duplicated_uid_maps: dict[str, dict[str, str | None]],
        new_bid_uid: str,
    ) -> None:
        for relationship in BID_RELATIONSHIPS:
            if (
                relationship.child_table in PAGE_SECTIONS
                and relationship.child_column == "BidPageUID"
            ):
                continue
            parent_uid_map = duplicated_uid_maps.get(relationship.parent_table, {})
            child_uid_map = duplicated_uid_maps.get(relationship.child_table, {})
            if not parent_uid_map:
                continue
            if not schema.column_exists(
                relationship.child_table, relationship.child_column
            ):
                continue
            if schema.column_exists(relationship.child_table, "BidUID"):
                referenced_parent_uids = self._duplicated_reference_uids(
                    cursor,
                    relationship.child_table,
                    relationship.child_column,
                    new_bid_uid,
                )
                parent_uid_map = {
                    old_uid: new_uid
                    for old_uid, new_uid in parent_uid_map.items()
                    if old_uid in referenced_parent_uids
                }
                if not parent_uid_map:
                    continue
                where_columns = ("BidUID", relationship.child_column)
                scopes = ((new_bid_uid,),)
            elif schema.column_exists(relationship.child_table, "BidPageUID"):
                for old_parent_uid, new_parent_uid in parent_uid_map.items():
                    self._update_page_owned_relationship(
                        cursor,
                        schema,
                        relationship.child_table,
                        relationship.child_column,
                        new_parent_uid,
                        old_parent_uid,
                        new_bid_uid,
                    )
                continue
            else:
                if not child_uid_map:
                    continue
                child_references = self._duplicated_child_references(
                    cursor,
                    relationship.child_table,
                    relationship.child_column,
                    child_uid_map.values(),
                )
                for new_child_uid, old_parent_uid in child_references.items():
                    new_parent_uid = parent_uid_map.get(old_parent_uid)
                    if new_parent_uid is None:
                        continue
                    self._update_if_columns(
                        cursor,
                        schema,
                        relationship.child_table,
                        relationship.child_column,
                        new_parent_uid,
                        ("UID", relationship.child_column),
                        (new_child_uid, old_parent_uid),
                    )
                continue
            for old_parent_uid, new_parent_uid in parent_uid_map.items():
                for scope in scopes:
                    self._update_if_columns(
                        cursor,
                        schema,
                        relationship.child_table,
                        relationship.child_column,
                        new_parent_uid,
                        where_columns,
                        (*scope, old_parent_uid),
                    )

    def _duplicated_child_references(
        self,
        cursor,
        table: str,
        column: str,
        child_uids,
    ) -> dict[str, str]:
        normalized_uids = list(dict.fromkeys(int(uid) for uid in child_uids))
        references: dict[str, str] = {}
        for uid_chunk in self._iter_access_chunks(normalized_uids):
            uid_sql = placeholders(uid_chunk)
            cursor.execute(
                _DUPLICATED_CHILD_REFERENCES_SQL.format(
                    column=bracketed(column), table=bracketed(table), uid_sql=uid_sql
                ),
                *uid_chunk,
            )
            for row in cursor.fetchall():
                references[str(int(row[0]))] = str(int(row[1]))
        return references

    @staticmethod
    def _duplicated_reference_uids(
        cursor, table: str, column: str, bid_uid: str
    ) -> set[str]:
        cursor.execute(
            _DUPLICATED_REFERENCE_UIDS_SQL.format(
                column=bracketed(column), table=bracketed(table)
            ),
            bid_uid,
        )
        return {str(int(row[0])) for row in cursor.fetchall()}

    def _copy_page_table_rows(
        self,
        cursor,
        schema,
        table: str,
        source_bid_uid: str,
        new_bid_uid: str,
        page_uid_map: dict[str, str],
        excluded_source_uids: set[str] | None = None,
    ) -> dict[str, str]:
        uid_map: dict[str, str] = {}
        if schema.optional_table_missing(table) or not schema.column_exists(
            table, "BidPageUID"
        ):
            return uid_map
        cols = sorted(schema.get_columns(table))
        selected_columns = ", ".join(f"[page_child].[{column}]" for column in cols)
        if "BidUID" in cols:
            query = _COPY_OWNED_PAGE_TABLE_ROWS_SQL
            owners = (source_bid_uid, source_bid_uid)
        else:
            query = _COPY_PAGE_TABLE_ROWS_SQL
            owners = (source_bid_uid,)
        cursor.execute(
            query.format(selected_columns=selected_columns, table=bracketed(table)),
            *owners,
        )
        binary_cols = {
            description[0]
            for description in cursor.description
            if description[1] is bytearray
        }
        rows = _rows_to_copy(
            (dict(zip(cols, row, strict=False)) for row in cursor.fetchall()),
            excluded_source_uids,
        )
        if table == "BidPageSettings":
            rows = canonicalize_page_area_settings(rows)
        has_uid = "UID" in cols
        if has_uid:
            require_valid_unique_bid_owned_uids((row["UID"] for row in rows), table)
            new_row_uids = iter(
                self._next_uids_preserving_references(cursor, schema, table, len(rows))
            )
        for row_data in rows:
            old_page_uid = str(int(row_data["BidPageUID"]))
            new_page_uid = page_uid_map.get(old_page_uid)
            if new_page_uid is None:
                raise _references_unavailable_source_bidpages_uid(table, old_page_uid)
            row_data["BidPageUID"] = new_page_uid
            if "BidUID" in row_data:
                row_data["BidUID"] = new_bid_uid
            if "GUID" in row_data:
                row_data["GUID"] = "{" + str(uuid.uuid4()).upper() + "}"
            if has_uid:
                old_row_uid = str(int(row_data["UID"]))
                new_row_uid = next(new_row_uids)
                row_data["UID"] = new_row_uid
            values = {}
            for column in cols:
                value = row_data[column]
                if column in binary_cols and value is not None:
                    value = coerce_binary_column_value(value)
                values[column] = value
            self._execute_insert_values(
                cursor,
                schema,
                table,
                values,
                ("BidPageUID",),
                f"copy_{table}",
            )
            if has_uid:
                uid_map[old_row_uid] = str(new_row_uid)
        return uid_map

    def _copy_area_count_rows(
        self,
        cursor,
        schema,
        source_bid_uid: str,
        area_uid_map: dict[str, str],
        typical_area_uid_map: dict[str, str],
        excluded_source_uids: set[str] | None = None,
    ) -> dict[str, str]:
        table = "BidTypAreaCounts"
        uid_map: dict[str, str] = {}
        if (
            not area_uid_map
            or schema.optional_table_missing(table)
            or schema.optional_table_missing("BidAreas")
            or not schema.column_exists(table, "BidAreaUID")
        ):
            return uid_map
        cols = sorted(schema.get_columns(table))
        selected_columns = ", ".join(f"[count_row].[{column}]" for column in cols)
        cursor.execute(
            _COPY_AREA_COUNT_ROWS_SQL.format(
                selected_columns=selected_columns, table=bracketed(table)
            ),
            source_bid_uid,
        )
        binary_cols = {
            description[0]
            for description in cursor.description
            if description[1] is bytearray
        }
        rows = _rows_to_copy(
            (dict(zip(cols, row, strict=False)) for row in cursor.fetchall()),
            excluded_source_uids,
        )
        if not rows:
            return uid_map
        has_uid = "UID" in cols
        if has_uid:
            require_valid_unique_bid_owned_uids((row["UID"] for row in rows), table)
            new_row_uids = iter(
                self._next_uids_preserving_references(cursor, schema, table, len(rows))
            )
        for row_data in rows:
            source_area_uid = str(int(row_data["BidAreaUID"]))
            row_data["BidAreaUID"] = area_uid_map[source_area_uid]
            if "BidTypAreaUID" in row_data and row_data["BidTypAreaUID"] not in (
                None,
                "",
                0,
                "0",
            ):
                source_typical_uid = str(int(row_data["BidTypAreaUID"]))
                remapped_typical_uid = typical_area_uid_map.get(source_typical_uid)
                if remapped_typical_uid is not None:
                    row_data["BidTypAreaUID"] = remapped_typical_uid
            if has_uid:
                source_row_uid = str(int(row_data["UID"]))
                new_row_uid = next(new_row_uids)
                row_data["UID"] = new_row_uid
            values = {}
            for column in cols:
                value = row_data[column]
                if column in binary_cols and value is not None:
                    value = coerce_binary_column_value(value)
                values[column] = value
            self._execute_insert_values(
                cursor,
                schema,
                table,
                values,
                ("BidAreaUID",),
                f"copy_{table}",
            )
            if has_uid:
                uid_map[source_row_uid] = str(new_row_uid)
        return uid_map

    def _copy_condition_set_style_rows(
        self,
        cursor,
        schema,
        source_bid_uid: str,
        condition_uid_map: dict[str, str],
    ) -> None:
        table = "ConditionSetStyles"
        if (
            not condition_uid_map
            or schema.optional_table_missing(table)
            or not schema.column_exists(table, "ConditionStyleUID")
        ):
            return
        cols = sorted(schema.get_columns(table))
        cursor.execute(
            _COPY_CONDITION_SET_STYLE_ROWS_SQL.format(
                selected_columns=", ".join(f"[style_row].[{column}]" for column in cols)
            ),
            source_bid_uid,
        )
        rows = [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]
        new_row_uids = self._next_uids_preserving_references(
            cursor, schema, table, len(rows) if "UID" in cols else 0
        )
        for index, row_data in enumerate(rows):
            source_condition_uid = str(int(row_data["ConditionStyleUID"]))
            row_data["ConditionStyleUID"] = condition_uid_map[source_condition_uid]
            if "UID" in cols:
                row_data["UID"] = new_row_uids[index]
            self._execute_insert_values(
                cursor,
                schema,
                table,
                row_data,
                ("ConditionStyleUID",),
                f"copy_{table}",
            )

    def _require_duplicable_bid_relationships(
        self,
        cursor,
        schema,
        bid_uid: int,
    ) -> _BidCopyPlan:
        plan = _BidCopyPlan()
        excluded_count = None
        while excluded_count != plan.excluded_count():
            excluded_count = plan.excluded_count()
            self._plan_bid_owned_links(cursor, schema, bid_uid, plan)
        plan.exclude(
            "BidTypAreaCounts",
            self._require_duplicable_indirect_area_counts(cursor, schema, bid_uid),
        )
        indirect_targets = self._require_duplicable_indirect_page_relationships(
            cursor, schema, bid_uid
        )
        for table, uids in indirect_targets.items():
            plan.clear_links_to(table, uids)
        for table in ("BidTakeoffs", "BidAreas", "BidPageFolders"):
            if schema.optional_table_missing(table):
                continue
            columns = schema.get_columns(table)
            if not {"UID", "BidUID", "ParentUID"}.issubset(columns):
                continue
            cursor.execute(
                _REQUIRE_DUPLICABLE_BID_RELATIONSHIPS_SELECT_3_SQL.format(
                    table=bracketed(table)
                ),
                bid_uid,
            )
            require_acyclic_bid_owned_parent_graph(
                {row[0]: row[1] for row in cursor.fetchall()},
                table,
            )
        self._require_duplicable_takeoff_parent_pages(cursor, schema, bid_uid)
        return plan

    @staticmethod
    def _plan_bid_owned_links(cursor, schema, bid_uid: int, plan: _BidCopyPlan) -> None:
        checked: set[tuple[str, str, str, str]] = set()
        for relationship in BID_RELATIONSHIPS:
            key = (
                relationship.child_table,
                relationship.child_column,
                relationship.parent_table,
                relationship.parent_column,
            )
            if key in checked:
                continue
            checked.add(key)
            if schema.optional_table_missing(
                relationship.child_table
            ) or schema.optional_table_missing(relationship.parent_table):
                continue
            child_columns = schema.get_columns(relationship.child_table)
            parent_columns = schema.get_columns(relationship.parent_table)
            if not {
                "UID",
                "BidUID",
                relationship.child_column,
            }.issubset(child_columns) or not {
                "BidUID",
                relationship.parent_column,
            }.issubset(parent_columns):
                continue
            cursor.execute(
                _REQUIRE_DUPLICABLE_BID_RELATIONSHIPS_SELECT_SQL.format(
                    child_column=bracketed(relationship.child_column),
                    child_table=bracketed(relationship.child_table),
                ),
                bid_uid,
            )
            child_rows = plan.included(relationship.child_table, cursor.fetchall())
            if not child_rows:
                continue
            cursor.execute(
                _REQUIRE_DUPLICABLE_BID_RELATIONSHIPS_SELECT_2_SQL.format(
                    parent_column=bracketed(relationship.parent_column),
                    parent_table=bracketed(relationship.parent_table),
                ),
                bid_uid,
            )
            parent_rows = plan.included(relationship.parent_table, cursor.fetchall())
            parent_uids = {int(row[0]) for row in parent_rows}
            missing_rows = [row for row in child_rows if int(row[1]) not in parent_uids]
            if not missing_rows:
                continue
            if relationship.child_table in DERIVED_BID_TOTAL_TABLES:
                plan.exclude(relationship.child_table, missing_rows)
                continue
            dangling_row = _first_dangling_row(
                cursor,
                relationship,
                missing_rows,
                plan.excluded_uids.get(relationship.parent_table, frozenset()),
            )
            if dangling_row is not None:
                raise _uid_references_missing_uid_through(
                    relationship.child_table,
                    int(dangling_row[0]),
                    relationship.parent_table,
                    int(dangling_row[1]),
                    relationship.child_column,
                )
            if _is_clearable_for_export(relationship):
                plan.clear_links_to(
                    relationship.parent_table, _target_uids(missing_rows)
                )
            else:
                plan.exclude(relationship.child_table, missing_rows)

    @staticmethod
    def _require_duplicable_takeoff_parent_pages(cursor, schema, bid_uid: int) -> None:
        if schema.optional_table_missing("BidTakeoffs") or not {
            "UID",
            "BidUID",
            "BidPageUID",
            "ParentUID",
        }.issubset(schema.get_columns("BidTakeoffs")):
            return
        cursor.execute(
            "SELECT [UID], [ParentUID], [BidPageUID] FROM [BidTakeoffs] WHERE [BidUID]=?",
            bid_uid,
        )
        rows = [
            tuple(str(int(value or 0)) for value in row) for row in cursor.fetchall()
        ]
        if find_takeoff_parent_page_mismatches(
            {uid: parent_uid for uid, parent_uid, _page_uid in rows},
            {uid: page_uid for uid, _parent_uid, page_uid in rows},
        ):
            raise IncoherentBidOwnedScopeError(
                BID_OWNED_IDENTITY_MESSAGE_A_TAKEOFF_AND_ITS_PARENT_MUST
            )

    @staticmethod
    def _require_duplicable_indirect_area_counts(cursor, schema, bid_uid: int) -> list:
        table = "BidTypAreaCounts"
        required_tables = (table, "BidAreas", "BidTypAreas")
        if any(schema.optional_table_missing(name) for name in required_tables):
            return []
        if not {
            "UID",
            "BidAreaUID",
            "BidTypAreaUID",
        }.issubset(schema.get_columns(table)):
            return []
        if not {"UID", "BidUID"}.issubset(schema.get_columns("BidAreas")) or not {
            "UID",
            "BidUID",
        }.issubset(schema.get_columns("BidTypAreas")):
            return []
        cursor.execute("SELECT [UID] FROM [BidAreas] WHERE [BidUID]=?", bid_uid)
        area_uids = {int(row[0]) for row in cursor.fetchall()}
        if not area_uids:
            return []
        cursor.execute("SELECT [UID] FROM [BidTypAreas] WHERE [BidUID]=?", bid_uid)
        typical_area_uids = {int(row[0]) for row in cursor.fetchall()}
        cursor.execute(
            "SELECT [UID], [BidAreaUID], [BidTypAreaUID] FROM [BidTypAreaCounts]"
        )
        rows = [
            row
            for row in cursor.fetchall()
            if row[1] not in (None, "", 0, "0") and int(row[1]) in area_uids
        ]
        require_valid_unique_bid_owned_uids((row[0] for row in rows), table)
        missing_rows = [
            (row[0], row[2])
            for row in rows
            if row[2] not in (None, "", 0, "0") and int(row[2]) not in typical_area_uids
        ]
        if not missing_rows:
            return []
        dangling_row = _first_dangling_row(
            cursor, _TYPICAL_AREA_OF_A_COUNT, missing_rows
        )
        if dangling_row is not None:
            raise _bidtypareacounts_uid_references_missing_bidtypareas_uid(
                int(dangling_row[0]), int(dangling_row[1])
            )
        return missing_rows

    @staticmethod
    def _require_duplicable_indirect_page_relationships(
        cursor,
        schema,
        bid_uid: int,
    ) -> dict[str, set[str]]:
        cleared_targets: dict[str, set[str]] = {}
        if schema.optional_table_missing("BidPages") or not {
            "UID",
            "BidUID",
        }.issubset(schema.get_columns("BidPages")):
            return cleared_targets
        cursor.execute("SELECT [UID] FROM [BidPages] WHERE [BidUID]=?", bid_uid)
        page_uids = [int(row[0]) for row in cursor.fetchall()]
        if not page_uids:
            return cleared_targets
        checked: set[tuple[str, str, str, str]] = set()
        for relationship in BID_RELATIONSHIPS:
            if relationship.child_table not in PAGE_SECTIONS:
                continue
            key = (
                relationship.child_table,
                relationship.child_column,
                relationship.parent_table,
                relationship.parent_column,
            )
            if key in checked:
                continue
            checked.add(key)
            if schema.optional_table_missing(
                relationship.child_table
            ) or schema.optional_table_missing(relationship.parent_table):
                continue
            child_columns = schema.get_columns(relationship.child_table)
            parent_columns = schema.get_columns(relationship.parent_table)
            if (
                "BidUID" in child_columns
                or not {
                    "BidPageUID",
                    relationship.child_column,
                }.issubset(child_columns)
                or not {
                    "BidUID",
                    relationship.parent_column,
                }.issubset(parent_columns)
            ):
                continue
            child_uid_sql = (
                "[child].[UID]" if "UID" in child_columns else "NULL AS [UID]"
            )
            cursor.execute(
                _REQUIRE_DUPLICABLE_INDIRECT_PAGE_RELATIONSHIPS_SELECT_SQL.format(
                    child_uid_sql=child_uid_sql,
                    child_column=bracketed(relationship.child_column),
                    child_table=bracketed(relationship.child_table),
                ),
                bid_uid,
            )
            child_rows = cursor.fetchall()
            if not child_rows:
                continue
            cursor.execute(
                _REQUIRE_DUPLICABLE_INDIRECT_PAGE_RELATIONSHIPS_SELECT_2_SQL.format(
                    parent_column=bracketed(relationship.parent_column),
                    parent_table=bracketed(relationship.parent_table),
                ),
                bid_uid,
            )
            parent_uids = {int(row[0]) for row in cursor.fetchall()}
            missing_rows = [row for row in child_rows if int(row[1]) not in parent_uids]
            if not missing_rows:
                continue
            dangling_row = (
                _first_dangling_row(cursor, relationship, missing_rows)
                if _is_clearable_for_export(relationship)
                else missing_rows[0]
            )
            if dangling_row is not None:
                child_uid = (
                    str(int(dangling_row[0]))
                    if dangling_row[0] is not None
                    else "<unidentified-row>"
                )
                raise _uid_references_missing_uid_through(
                    relationship.child_table,
                    child_uid,
                    relationship.parent_table,
                    int(dangling_row[1]),
                    relationship.child_column,
                )
            cleared_targets.setdefault(relationship.parent_table, set()).update(
                _target_uids(missing_rows)
            )
        return cleared_targets

    def _remap_duplicated_cover_sheet_selection(
        self,
        cursor,
        schema,
        source_bid: dict[str, object],
        page_uid_map: dict[str, str],
        new_bid_uid: str,
    ) -> None:
        try:
            selection_type = int(source_bid.get("CoverSheetSelItemType") or 0)
        except (TypeError, ValueError):
            return
        if selection_type != COVER_SHEET_PAGE_SELECTION_TYPE:
            return
        try:
            selected_uid = str(int(source_bid.get("CoverSheetSelItemUID") or 0))
        except (TypeError, ValueError):
            new_selected_uid = None
        else:
            new_selected_uid = page_uid_map.get(selected_uid)
        self._update_if_columns(
            cursor,
            schema,
            "Bids",
            "CoverSheetSelItemUID",
            new_selected_uid,
            ("UID",),
            (new_bid_uid,),
        )

    def _copy_with_uid_map(
        self,
        cursor: pyodbc.Cursor,
        table: str,
        uid_col: str,
        old_uid: str,
        new_uid: str,
        schema=None,
        relationship_uid_maps: dict[str, dict[str, str]] | None = None,
        excluded_source_uids: set[str] | None = None,
    ) -> dict:
        uid_map = {}
        if schema is None:
            schema = self._schema(cursor.connection)
        if schema.optional_table_missing(table) or not schema.column_exists(
            table, uid_col
        ):
            return uid_map
        cols = sorted(schema.get_columns(table))
        cursor.execute(
            _SELECT_SQL.format(
                cols_sql=", ".join(f"[{c}]" for c in cols),
                table=bracketed(table),
                uid_col=bracketed(uid_col),
            ),
            old_uid,
        )
        binary_cols = {d[0] for d in cursor.description if d[1] is bytearray}
        rows = [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]
        rows = _rows_to_copy(rows, excluded_source_uids)
        if not rows:
            return uid_map
        require_valid_unique_bid_owned_uids(
            (row["UID"] for row in rows),
            table,
        )
        new_row_uids = iter(
            self._next_uids_preserving_references(cursor, schema, table, len(rows))
        )
        ring = (
            find_takeoff_parent_cycle_uids(
                {row["UID"]: row["ParentUID"] for row in rows}
            )
            if table == "BidConditionFolders" and "ParentUID" in cols
            else set()
        )
        insert_cols = cols
        for row_data in rows:
            old_row_uid = str(int(row_data["UID"]))
            if old_row_uid in ring:
                row_data["ParentUID"] = None
            new_row_uid_int = next(new_row_uids)
            row_data["UID"] = new_row_uid_int
            row_data[uid_col] = new_uid
            if relationship_uid_maps:
                self._remap_row_relationships(table, row_data, relationship_uid_maps)
            if "GUID" in row_data:
                row_data["GUID"] = "{" + str(uuid.uuid4()).upper() + "}"
            values = []
            for c in insert_cols:
                val = row_data[c]
                if c in binary_cols and val is not None:
                    val = coerce_binary_column_value(val)
                values.append(val)
            self._execute_insert_values(
                cursor,
                schema,
                table,
                dict(zip(insert_cols, values, strict=False)),
                ("UID", uid_col),
                f"copy_with_uid_map_{table}",
            )
            uid_map[old_row_uid] = str(new_row_uid_int)
        return uid_map

    @staticmethod
    def _remap_row_relationships(
        table: str,
        row_data: dict[str, object],
        relationship_uid_maps: dict[str, dict[str, str]],
    ) -> None:
        for relationship in BID_RELATIONSHIPS:
            if relationship.child_table != table:
                continue
            parent_uid_map = relationship_uid_maps.get(relationship.parent_table, {})
            if not parent_uid_map:
                continue
            value = row_data.get(relationship.child_column)
            if value in (None, "", 0, "0"):
                continue
            try:
                source_uid = str(int(value))
            except (TypeError, ValueError):
                continue
            remapped_uid = parent_uid_map.get(source_uid)
            if remapped_uid is not None:
                row_data[relationship.child_column] = remapped_uid

    def _update_page_owned_relationship(
        self,
        cursor,
        schema,
        table: str,
        set_column: str,
        set_value,
        old_value,
        bid_uid: str,
    ) -> None:
        if schema.optional_table_missing(table):
            return
        required = (set_column, "BidPageUID")
        missing = [
            column for column in required if not schema.column_exists(table, column)
        ]
        if (
            missing
            or schema.optional_table_missing("BidPages")
            or not {
                "UID",
                "BidUID",
            }.issubset(schema.get_columns("BidPages"))
        ):
            for column in missing:
                schema.log_optional_write_skip(
                    table, column, f"update_{table}_{set_column}"
                )
            return
        cursor.execute(
            _UPDATE_PAGE_OWNED_RELATIONSHIP_SQL.format(
                table=bracketed(table), set_column=bracketed(set_column)
            ),
            set_value,
            old_value,
            bid_uid,
        )

    def _update_if_columns(
        self,
        cursor,
        schema,
        table: str,
        set_column: str,
        set_value,
        where_columns: tuple[str, ...],
        where_values: tuple,
    ) -> None:
        if schema.optional_table_missing(table):
            return
        required = (set_column, *where_columns)
        missing = [
            column for column in required if not schema.column_exists(table, column)
        ]
        if missing:
            for column in missing:
                schema.log_optional_write_skip(
                    table, column, f"update_{table}_{set_column}"
                )
            return
        where_clause = " AND ".join(f"[{column}]=?" for column in where_columns)
        cursor.execute(
            _UPDATE_IF_COLUMNS_SQL.format(
                table=bracketed(table),
                set_column=bracketed(set_column),
                where_clause=where_clause,
            ),
            set_value,
            *where_values,
        )
