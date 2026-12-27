from typing import TYPE_CHECKING, Any

import pyodbc

from ....domain.entities.area import UNASSIGNED_AREA_UID, BidArea
from ....domain.entities.cdn_type import CdnType
from ....domain.entities.condition import Condition
from ....domain.entities.condition_folder import BidConditionFolder
from ....domain.entities.cover_sheet import CoverSheetData
from ....domain.entities.layer import (
    IMAGE_LAYER_NAME,
    BidLayer,
    BidLayers,
    Layer,
    get_layer_uid_by_name,
    is_layer_visible,
)
from ....domain.entities.page_info import BidPageInfo
from ....domain.entities.takeoff import (
    Takeoff,
    find_takeoff_parent_cycle_uids,
    find_takeoff_parent_page_mismatches,
)
from ....domain.services.uom_service import normalize_condition_uoms_for_system
from ....shared.texts import (
    BID_DATA_READER_LOG_CONDITION_FOLDERS_THAT_CONTAIN_EACH_OTHER,
    BID_DATA_READER_LOG_COULD_NOT_READ_THE_SAVED_PAGE,
    BID_DATA_READER_MESSAGE_A_TAKEOFF_AND_ITS_PARENT_MUST,
    PROJECT_DATA_SERVICE_LABEL_UNKNOWN,
)
from ...database.bid_owned_identity import (
    CyclicBidOwnedReferenceError,
    IncoherentBidOwnedScopeError,
    require_acyclic_bid_owned_parent_graph,
    require_existing_bid_owned_references,
    require_existing_unique_bid_owned_uid_matches,
    require_valid_unique_bid_owned_uids,
)
from ...database.schema_inspector_contract import IDatabaseSchemaInspector
from ...database.sql_text import bracketed
from ...errors import bidtakeoffs_uid_does_not_satisfy
from ...parsers.ost_serializer import serialize_row
from ...parsers.position_parser import extract_z_value_from_name
from ...parsers.utils.parser import decode_value, parse_float
from ..bid_settings_contract import fetch_optional_bid_settings_row
from ..schema_compatibility import column_read_errors_raised, note_unread_table
from .constants import PAGE_DELETE_CONFIRMATION_TABLES
from .hierarchy_reader import readable_rows
from .overlay_rect import (
    EMPTY_OVERLAY_RECT,
    StoredOverlayPage,
    parse_overlay_rect_storage,
)
from .serialization import decode_note_text, parse_position_storage

if TYPE_CHECKING:
    from ....application.dtos.collaboration_dtos import DamagedRow

BidConditions = dict[str, Condition]
BidTakeoffs = list[Takeoff]
BidAreas = dict[str, BidArea]
BidPages = dict[str, BidPageInfo]
BidPageAreaSelections = dict[str, str | None]
CdnTypes = dict[str, CdnType]
BidConditionFolders = dict[str, BidConditionFolder]
_FLAG_TEXTS = frozenset({"-1", "1", "true"})


_PARSE_BID_AREAS_FOR_BID_SQL = (
    "SELECT [UID], [BidUID], {parent_col}, {name_col}, {sequence_col}, "
    "{guid_col} FROM [BidAreas] WHERE [BidUID] = ? ORDER BY {order_clause}"
)
_COUNT_TABLE_SQL = "SELECT COUNT(*) FROM {table}"
_SELECT_SQL = "SELECT {select_clause} FROM {table} WHERE {key_col} = ?"
_SELECT_ALL_BY_BID_OR_PAGE_SELECT_SQL = (
    "SELECT {select_clause} FROM {table} WHERE [BidUID] = ?"
)
_SELECT_ALL_BY_BID_OR_PAGE_SELECT_2_SQL = (
    "SELECT {select_clause} FROM {table} WHERE [BidPageUID] IN (SELECT [UID] "
    "FROM [BidPages] WHERE [BidUID] = ?)"
)
_SELECT_ALL_UNFILTERED_SQL = "SELECT {select_clause} FROM {table}{order_clause}"
_PARSE_BID_LAYERS_FOR_BID_SQL = (
    "\n                SELECT [UID], [Name], {show_col}\n                FROM "
    "[BidLayers]\n                WHERE [BidUID] = ?\n                "
)
_PARSE_PAGES_WITH_DELETE_CONTENT_SQL = (
    "SELECT DISTINCT [BidPageUID] FROM {table} WHERE [BidPageUID] IS NOT NULL"
)
_PARSE_BID_LAYERS_FOR_SIDEBAR_SQL = (
    "\n                SELECT {layer_select}\n                FROM "
    "[BidLayers]\n                WHERE [BidUID] = ?{template_filter}\n        "
    "        "
)
_PARSE_DEFAULT_LAYERS_SQL = (
    "\n                SELECT {layer_select}\n                FROM "
    "[BidLayers]\n                WHERE [IsTemplate] <> 0\n                "
    "ORDER BY {order_expr}\n                "
)
_PARSE_BID_PAGES_FOR_BID_SQL = (
    "\n                SELECT {page_select}\n                FROM [BidPages]\n  "
    "              WHERE [BidUID] = ?\n                ORDER BY "
    "{order_clause}\n                "
)
_PARSE_PAGE_AREA_SELECTIONS_FOR_BID_SQL = (
    "SELECT [BidPageUID], [BidAreaUID], [BidAreaSelected] FROM "
    "[BidPageSettings] WHERE [BidAreaSelected] > 0 AND [BidPageUID] IN "
    "(SELECT [UID] FROM [BidPages] WHERE [BidUID] = ?) ORDER BY {order_by}"
)
_PARSE_BID_CONDITIONS_FOR_BID_SQL = (
    "\n                SELECT {condition_select}\n                FROM "
    "[BidConditions]\n                WHERE [BidUID] = ?\n                "
)
_PARSE_BID_CONDITION_FOLDERS_FOR_BID_SQL = (
    "SELECT [UID], [Name], {parent_uid_col} FROM [BidConditionFolders] WHERE "
    "[BidUID] = ?"
)
_PARSE_BID_TAKEOFFS_FOR_BID_SQL = (
    "SELECT {select_columns_sql} FROM [BidTakeoffs] WHERE [BidUID] = ?"
)


def _bidtakeoffs_uid_participates_in_a_parentuid(uid) -> CyclicBidOwnedReferenceError:
    return CyclicBidOwnedReferenceError(
        f"BidTakeoffs.UID={uid} participates in a ParentUID cycle."
    )


def stored_page_settings(row: Any, overlay_rect: tuple) -> dict[str, Any]:
    return {
        "name": decode_value(row.Name),
        "scale_factor1": parse_float(row.ScaleFactor1, 1.0),
        "scale_factor2": parse_float(row.ScaleFactor2, 1.0),
        "rotation": int(row.Rotation or 0) % 360,
        "flip_x": row.FlipX in (-1, True),
        "flip_y": row.FlipY in (-1, True),
        "overlay_image_path": decode_value(row.OverlayImagePath) or None,
        "overlay_rotation": parse_float(row.OverlayRotation, 0.0),
        "overlay_resized": _is_stored_flag_set(row.OverlayResized),
        "deskew_rotation_overlay": parse_float(row.DeskewRotationOverlay, 0.0),
        "overlay_rect": overlay_rect,
        "image_show_mode": int(row.Show) if row.Show is not None else 0,
        "invert": row.Invert in (-1, True),
        "bitonal": row.Bitonal in (-1, True),
    }


def stored_page_areas(rows: Any) -> dict[str, str]:
    selected: dict[str, str] = {}
    for row in rows:
        selected.setdefault(
            str(row.BidPageUID),
            str(row.BidAreaUID) if row.BidAreaUID is not None else "0",
        )
    return selected


def _is_stored_flag_set(value: Any) -> bool:
    if isinstance(value, (str, bytes)):
        return decode_value(value).strip().casefold() in _FLAG_TEXTS
    return value in (-1, True)


def _is_metric_bid(connection, bid_uid: str, schema: IDatabaseSchemaInspector) -> bool:
    with column_read_errors_raised():
        has_measure_base = schema.column_exists("Bids", "MeasureBase")
    if not has_measure_base:
        return False
    with connection.cursor() as cursor:
        cursor.execute("SELECT [MeasureBase] FROM [Bids] WHERE [UID] = ?", bid_uid)
        row = cursor.fetchone()
    return bool(row and int(row[0] or 0) == 1)


class BidDataReaderMixin:
    def get_condition_family(
        self, file_path: str, bid_uid: str
    ) -> tuple[BidConditions, BidConditionFolders]:
        with self._connection(file_path) as connection:
            schema = self._schema(connection)
            with connection.cursor() as cursor:
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid,)
                )
            conditions = self._parse_bid_conditions_for_bid(
                connection,
                bid_uid,
                self._parse_bid_layers_for_bid(connection, bid_uid),
                self._parse_cdn_types(connection),
                schema,
            )
            folders = self._parse_bid_condition_folders_for_bid(
                connection, bid_uid, schema, require_complete=True
            )
            return conditions, folders

    def get_area_family(self, file_path: str, bid_uid: str) -> list[BidArea]:
        with self._connection(file_path) as connection, column_read_errors_raised():
            schema = self._schema(connection)
            with connection.cursor() as cursor:
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid,)
                )
            return list(
                self._parse_bid_areas_for_bid(
                    connection, bid_uid, schema, require_complete=True
                ).values()
            )

    @staticmethod
    def _normalize_display_size(value: Any) -> float:
        if value is None:
            return 100.0
        display_size = float(value)
        if display_size <= 0:
            return 100.0
        return display_size

    def get_bid_data(
        self, file_path: str, bid_uid: str
    ) -> tuple[
        BidConditions,
        BidTakeoffs,
        BidAreas,
        BidPages,
        BidPageAreaSelections,
        CdnTypes,
        list,
        BidConditionFolders,
        str | None,
        dict[str, dict[str, Any]],
        CoverSheetData | None,
        frozenset[str] | None,
    ]:
        with self._connection(file_path) as connection:
            schema = self._schema(connection)
            schema.require_column("BidPages", "UID")
            schema.require_column("BidPages", "BidUID")
            schema.require_column("BidTakeoffs", "UID")
            schema.require_column("BidTakeoffs", "BidUID")
            schema.require_column("BidTakeoffs", "BidConditionUID")
            schema.require_column("BidTakeoffs", "BidPageUID")
            schema.require_column("BidTakeoffs", "Position")
            schema.require_column("BidConditions", "UID")
            schema.require_column("BidConditions", "BidUID")
            schema.require_column("BidConditions", "Name")
            schema.require_column("BidConditions", "Type")
            cdn_types = self._parse_cdn_types(connection)
            bid_layers = self._parse_bid_layers_for_bid(connection, bid_uid)
            bid_pages = self._parse_bid_pages_for_bid(
                connection, bid_uid, bid_layers, schema
            )
            bid_areas = self._parse_bid_areas_for_bid(connection, bid_uid, schema)
            page_area_selections = self._parse_page_area_selections_for_bid(
                connection, bid_uid, bid_pages, schema
            )
            bid_conditions = self._parse_bid_conditions_for_bid(
                connection, bid_uid, bid_layers, cdn_types, schema
            )
            bid_takeoffs, takeoff_extras = self._parse_bid_takeoffs_for_bid(
                connection, bid_uid, schema
            )
            require_valid_unique_bid_owned_uids(
                {takeoff.page_uid for takeoff in bid_takeoffs},
                "BidTakeoffs.BidPageUID",
            )
            require_existing_bid_owned_references(
                ((takeoff.uid, takeoff.condition_uid) for takeoff in bid_takeoffs),
                bid_conditions,
                child_table="BidTakeoffs",
                child_column="BidConditionUID",
                parent_table="BidConditions",
            )
            require_existing_bid_owned_references(
                ((takeoff.uid, takeoff.page_uid) for takeoff in bid_takeoffs),
                bid_pages,
                child_table="BidTakeoffs",
                child_column="BidPageUID",
                parent_table="BidPages",
            )
            require_existing_bid_owned_references(
                (
                    (takeoff.uid, takeoff.parent_uid)
                    for takeoff in bid_takeoffs
                    if takeoff.is_hole
                ),
                (takeoff.uid for takeoff in bid_takeoffs),
                child_table="BidTakeoffs",
                child_column="ParentUID",
                parent_table="BidTakeoffs",
            )
            page_mismatches = find_takeoff_parent_page_mismatches(
                {t.uid: t.parent_uid for t in bid_takeoffs},
                {t.uid: t.page_uid for t in bid_takeoffs},
            )
            if page_mismatches:
                raise IncoherentBidOwnedScopeError(
                    BID_DATA_READER_MESSAGE_A_TAKEOFF_AND_ITS_PARENT_MUST
                )
            parent_cycles = find_takeoff_parent_cycle_uids(
                {
                    takeoff.uid: takeoff.parent_uid
                    for takeoff in bid_takeoffs
                    if takeoff.is_hole
                }
            )
            if parent_cycles:
                uid = min(parent_cycles, key=int)
                raise _bidtakeoffs_uid_participates_in_a_parentuid(uid)
            bid_annotations = self._parse_bid_annotations_for_bid(
                connection, bid_uid, bid_layers, schema
            )
            bid_condition_folders = self._parse_bid_condition_folders_for_bid(
                connection, bid_uid, schema
            )
            selected_page_uid = self._parse_bid_selected_page(connection, bid_uid)
            cover_sheet_data = None
            page_delete_content_uids = None
            if self._hydrates_bid_navigation_snapshots():
                cover_sheet_data = self._parse_cover_sheet_data(connection, bid_uid)
                page_delete_content_uids = frozenset(
                    self._parse_pages_with_delete_content(connection, bid_uid)
                )
            return (
                bid_conditions,
                bid_takeoffs,
                bid_areas,
                bid_pages,
                page_area_selections,
                cdn_types,
                bid_annotations,
                bid_condition_folders,
                selected_page_uid,
                takeoff_extras,
                cover_sheet_data,
                page_delete_content_uids,
            )

    def _parse_bid_selected_page(self, connection, bid_uid: str) -> str | None:
        schema = self._schema(connection)
        if schema.optional_table_missing("BidSettings"):
            return None
        try:
            schema.require_column("BidSettings", "BidUID")
            if not schema.column_exists("BidSettings", "BidPageSelectedUID"):
                schema.optional_column("BidSettings", "BidPageSelectedUID", "NULL")
                return None
            with connection.cursor() as cursor:
                row = fetch_optional_bid_settings_row(
                    cursor,
                    bid_uid,
                    ("BidPageSelectedUID",),
                )
                if row and row[0]:
                    return str(row[0])
        except pyodbc.Error as exc:
            if self._record_caught_read_error(exc):
                raise
            self.logger.warning(
                BID_DATA_READER_LOG_COULD_NOT_READ_THE_SAVED_PAGE.format(
                    bid_uid=bid_uid, exc=exc
                ),
                exc_info=True,
            )
        return None

    def _parse_bid_areas_for_bid(
        self,
        connection: "pyodbc.Connection",
        bid_uid: str,
        schema: IDatabaseSchemaInspector,
        *,
        require_complete: bool = False,
    ) -> BidAreas:
        areas: BidAreas = {}
        if schema.optional_table_missing("BidAreas"):
            return areas
        try:
            schema.require_column("BidAreas", "UID")
            schema.require_column("BidAreas", "BidUID")
            parent_col = schema.optional_column("BidAreas", "ParentUID", "NULL")
            name_col = schema.optional_column("BidAreas", "Name", "NULL")
            sequence_col = schema.optional_column("BidAreas", "Sequence", "0")
            guid_col = schema.optional_column("BidAreas", "GUID", "NULL")
            order_clause = schema.order_by_existing("BidAreas", ("Sequence",), "[UID]")
            with connection.cursor() as cursor:
                cursor.execute(
                    _PARSE_BID_AREAS_FOR_BID_SQL.format(
                        parent_col=parent_col,
                        name_col=name_col,
                        sequence_col=sequence_col,
                        guid_col=guid_col,
                        order_clause=order_clause,
                    ),
                    bid_uid,
                )
                rows = cursor.fetchall()
                require_valid_unique_bid_owned_uids(
                    (row[0] for row in rows), "BidAreas"
                )
                for row in rows:
                    uid = str(row[0])
                    areas[uid] = BidArea(
                        uid=uid,
                        bid_uid=str(row[1]),
                        parent_uid=(
                            "" if row[2] in (None, "", 0, "0") else str(row[2])
                        ),
                        name=decode_value(row[3]) if row[3] else "",
                        sequence=int(row[4]) if row[4] is not None else 0,
                        guid=str(row[5]) if row[5] else "",
                    )
                require_existing_bid_owned_references(
                    (
                        (area.uid, area.parent_uid)
                        for area in areas.values()
                        if area.parent_uid not in ("", "0", "None")
                    ),
                    areas,
                    child_table="BidAreas",
                    child_column="ParentUID",
                    parent_table="BidAreas",
                )
                require_acyclic_bid_owned_parent_graph(
                    {area.uid: area.parent_uid for area in areas.values()},
                    "BidAreas",
                )
        except pyodbc.Error as exc:
            if require_complete or self._record_caught_read_error(exc):
                raise
            note_unread_table("BidAreas")
        return areas

    def get_database_statistics(self, file_path: str) -> dict[str, int]:
        with self._connection(file_path) as connection:
            schema = self._schema(connection)
            with connection.cursor() as cursor:
                project_count = self._count_table(cursor, schema, "BidProjects")
                bid_count = self._count_table(cursor, schema, "Bids")
                takeoff_count = self._count_table(cursor, schema, "BidTakeoffs")
                condition_count = self._count_table(cursor, schema, "BidConditions")
                page_count = self._count_table(cursor, schema, "BidPages")
                return {
                    "projects": project_count,
                    "bids": bid_count,
                    "takeoffs": takeoff_count,
                    "conditions": condition_count,
                    "pages": page_count,
                }

    def _count_table(
        self, cursor: "pyodbc.Cursor", schema: IDatabaseSchemaInspector, table: str
    ) -> int:
        if schema.optional_table_missing(table):
            return 0
        cursor.execute(_COUNT_TABLE_SQL.format(table=bracketed(table)))
        return int(cursor.fetchone()[0])

    def _select_all_single(
        self,
        connection: "pyodbc.Connection",
        table: str,
        key_col: str,
        key_val: str,
    ) -> dict[str, str]:
        schema = self._schema(connection)
        if schema.optional_table_missing(table) or not schema.column_exists(
            table, key_col
        ):
            return {}
        select_clause = self._select_all_columns(schema, table)
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    _SELECT_SQL.format(
                        select_clause=select_clause,
                        table=bracketed(table),
                        key_col=bracketed(key_col),
                    ),
                    key_val,
                )
                row = cursor.fetchone()
                if row:
                    return serialize_row(row, cursor.description, table=table)
        except pyodbc.Error as exc:
            if self._record_caught_read_error(exc):
                raise
        return {}

    def _select_all_filtered(
        self,
        connection: "pyodbc.Connection",
        table: str,
        key_col: str,
        key_val: str,
    ) -> list[dict[str, str]]:
        rows_out: list[dict[str, str]] = []
        schema = self._schema(connection)
        if schema.optional_table_missing(table) or not schema.column_exists(
            table, key_col
        ):
            return rows_out
        select_clause = self._select_all_columns(schema, table)
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    _SELECT_SQL.format(
                        select_clause=select_clause,
                        table=bracketed(table),
                        key_col=bracketed(key_col),
                    ),
                    key_val,
                )
                desc = cursor.description
                rows_out.extend(
                    serialize_row(row, desc, table=table) for row in cursor.fetchall()
                )
        except pyodbc.Error as exc:
            if self._record_caught_read_error(exc):
                raise
        return rows_out

    def _select_all_by_bid_or_page(
        self,
        connection: "pyodbc.Connection",
        table: str,
        bid_uid: str,
        page_uids: list[str],
    ) -> list[dict[str, str]]:
        schema = self._schema(connection)
        if schema.optional_table_missing(table):
            return []
        select_clause = self._select_all_columns(schema, table)
        has_bid_uid = schema.column_exists(table, "BidUID")
        if not has_bid_uid and (
            not page_uids or not schema.column_exists(table, "BidPageUID")
        ):
            return []
        try:
            with connection.cursor() as cursor:
                if has_bid_uid:
                    cursor.execute(
                        _SELECT_ALL_BY_BID_OR_PAGE_SELECT_SQL.format(
                            select_clause=select_clause, table=bracketed(table)
                        ),
                        bid_uid,
                    )
                else:
                    cursor.execute(
                        _SELECT_ALL_BY_BID_OR_PAGE_SELECT_2_SQL.format(
                            select_clause=select_clause, table=bracketed(table)
                        ),
                        bid_uid,
                    )
                desc = cursor.description
                return [
                    serialize_row(row, desc, table=table) for row in cursor.fetchall()
                ]
        except pyodbc.Error as exc:
            if self._record_caught_read_error(exc):
                raise
        return []

    def _select_all_unfiltered(
        self,
        connection: "pyodbc.Connection",
        table: str,
        *,
        require_complete: bool = False,
    ) -> list[dict[str, str]]:
        rows_out: list[dict[str, str]] = []
        schema = self._schema(connection)
        if schema.optional_table_missing(table):
            return rows_out
        select_clause = self._select_all_columns(schema, table)
        order_by = schema.order_by_existing(table, ("UID",), "")
        order_clause = f" ORDER BY {order_by}" if order_by else ""
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    _SELECT_ALL_UNFILTERED_SQL.format(
                        select_clause=select_clause,
                        table=bracketed(table),
                        order_clause=order_clause,
                    )
                )
                desc = cursor.description
                rows_out.extend(
                    serialize_row(row, desc, table=table) for row in cursor.fetchall()
                )
        except pyodbc.Error as exc:
            if require_complete or self._record_caught_read_error(exc):
                raise
        return rows_out

    def _select_all_columns(self, schema: IDatabaseSchemaInspector, table: str) -> str:
        columns = sorted(schema.get_columns(table))
        return ", ".join(f"[{column}]" for column in columns)

    def _parse_bid_layers_for_bid(
        self, connection: "pyodbc.Connection", bid_uid: str
    ) -> BidLayers:
        bid_layers: BidLayers = {}
        schema = self._schema(connection)
        if schema.optional_table_missing("BidLayers"):
            return bid_layers
        schema.require_column("BidLayers", "UID")
        schema.require_column("BidLayers", "BidUID")
        schema.require_column("BidLayers", "Name")
        show_col = schema.optional_column("BidLayers", "Show", "-1")
        with connection.cursor() as cursor:
            cursor.execute(
                _PARSE_BID_LAYERS_FOR_BID_SQL.format(show_col=show_col),
                bid_uid,
            )
            rows = cursor.fetchall()
            require_valid_unique_bid_owned_uids((row.UID for row in rows), "BidLayers")
            for row in rows:
                uid = str(row.UID)
                name = decode_value(row.Name) or ""
                bid_layers[uid] = Layer(
                    uid=uid,
                    name=name,
                    visible=row.Show in (1, -1),
                )
            return bid_layers

    def get_pages_with_takeoffs(self, file_path: str, bid_uid: str) -> set:
        result = set()
        try:
            with self._connection(file_path) as connection:
                schema = self._schema(connection)
                if schema.optional_table_missing("BidTakeoffs"):
                    return result
                schema.require_column("BidTakeoffs", "BidUID")
                schema.require_column("BidTakeoffs", "BidPageUID")
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT DISTINCT [BidPageUID] FROM [BidTakeoffs] "
                        "WHERE [BidUID] = ?",
                        bid_uid,
                    )
                    for row in cursor.fetchall():
                        if row[0] is not None:
                            result.add(str(row[0]))
        except pyodbc.Error as exc:
            if self._record_caught_read_error(exc, file_path):
                raise
        return result

    def get_pages_with_delete_content(self, file_path: str, bid_uid: str) -> set | None:
        try:
            with self._connection(file_path) as connection:
                return self._parse_pages_with_delete_content(connection, bid_uid)
        except Exception as exc:
            if self._record_caught_read_error(exc, file_path):
                raise
            self.logger.warning(
                "Failed to load pages with delete-sensitive content for bid %s",
                bid_uid,
                exc_info=True,
            )
            return None

    def _parse_pages_with_delete_content(self, connection, bid_uid: str) -> set:
        result = set()
        schema = self._schema(connection)
        if schema.optional_table_missing("BidPages"):
            return result
        schema.require_column("BidPages", "UID")
        schema.require_column("BidPages", "BidUID")
        with connection.cursor() as cursor:
            cursor.execute("SELECT [UID] FROM [BidPages] WHERE [BidUID] = ?", bid_uid)
            page_rows = cursor.fetchall()
            require_valid_unique_bid_owned_uids(
                (row[0] for row in page_rows), "BidPages"
            )
            bid_page_uids = {str(row[0]) for row in page_rows if row[0] is not None}
            if not bid_page_uids:
                return result
            for table in PAGE_DELETE_CONFIRMATION_TABLES:
                if schema.optional_table_missing(table) or not schema.column_exists(
                    table, "BidPageUID"
                ):
                    continue
                cursor.execute(
                    _PARSE_PAGES_WITH_DELETE_CONTENT_SQL.format(table=bracketed(table))
                )
                for row in cursor.fetchall():
                    page_uid = str(row[0])
                    if page_uid in bid_page_uids:
                        result.add(page_uid)
        return result

    def get_bid_layers_for_sidebar(
        self,
        file_path: str,
        bid_uid: str,
        damaged_default_layers: "list[DamagedRow] | None" = None,
    ) -> list[BidLayer]:
        left_out = [] if damaged_default_layers is None else damaged_default_layers
        with self._connection(file_path) as connection:
            shared_database = self._hydrates_bid_navigation_snapshots()
            return self._parse_bid_layers_for_sidebar(
                connection, bid_uid, left_out if shared_database else None
            )

    def get_bid_layers_to_edit(self, file_path: str, bid_uid: str) -> list[BidLayer]:
        with self._connection(file_path) as connection, column_read_errors_raised():
            return self._parse_bid_layers_for_sidebar(connection, bid_uid)

    def _parse_bid_layers_for_sidebar(
        self,
        connection,
        bid_uid: str,
        damaged_default_layers: "list[DamagedRow] | None" = None,
    ) -> list[BidLayer]:
        schema = self._schema(connection)
        if schema.optional_table_missing("BidLayers"):
            return []
        schema.require_column("BidLayers", "UID")
        schema.require_column("BidLayers", "BidUID")
        schema.require_column("BidLayers", "Name")
        layer_select = ", ".join(
            [
                "[UID]",
                "[BidUID]",
                schema.optional_column("BidLayers", "IsTemplate", "0"),
                "[Name]",
                schema.optional_column("BidLayers", "Show", "-1"),
                schema.optional_column("BidLayers", "IsLocked", "0"),
                schema.optional_column("BidLayers", "Sequence", "0"),
            ]
        )
        template_filter = ""
        if schema.column_exists("BidLayers", "IsTemplate") and schema.column_exists(
            "BidLayers", "IsLocked"
        ):
            template_filter = " OR ([IsTemplate] <> 0 AND [IsLocked] <> 0)"
        with connection.cursor() as cursor:
            cursor.execute(
                _PARSE_BID_LAYERS_FOR_SIDEBAR_SQL.format(
                    layer_select=layer_select, template_filter=template_filter
                ),
                bid_uid,
            )
            rows = [
                row
                for row in cursor.fetchall()
                if str(row.BidUID) == bid_uid
                or readable_rows([row], "BidLayers", damaged_default_layers)
            ]
            require_valid_unique_bid_owned_uids((row.UID for row in rows), "BidLayers")
            return [self._bid_layer_from_row(row) for row in rows]

    def get_default_layers(self, file_path: str) -> list[BidLayer]:
        with self._connection(file_path) as connection, column_read_errors_raised():
            return self._parse_default_layers(connection)

    def _parse_default_layers(
        self, connection, damaged_rows: "list[DamagedRow] | None" = None
    ) -> list[BidLayer]:
        schema = self._schema(connection)
        if schema.optional_table_missing("BidLayers"):
            return []
        schema.require_column("BidLayers", "UID")
        schema.require_column("BidLayers", "Name")
        if not schema.column_exists("BidLayers", "IsTemplate"):
            return []
        layer_select = ", ".join(
            [
                "[UID]",
                schema.optional_column("BidLayers", "BidUID", "NULL"),
                "[IsTemplate]",
                "[Name]",
                schema.optional_column("BidLayers", "Show", "-1"),
                schema.optional_column("BidLayers", "IsLocked", "0"),
                schema.optional_column("BidLayers", "Sequence", "0"),
            ]
        )
        order_expr = (
            "[Sequence]" if schema.column_exists("BidLayers", "Sequence") else "[UID]"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                _PARSE_DEFAULT_LAYERS_SQL.format(
                    layer_select=layer_select, order_expr=order_expr
                )
            )
            rows = readable_rows(cursor.fetchall(), "BidLayers", damaged_rows)
            return [self._bid_layer_from_row(row) for row in rows]

    @staticmethod
    def _bid_layer_from_row(row) -> BidLayer:
        raw_bid_uid = row.BidUID
        layer_bid_uid = str(raw_bid_uid) if raw_bid_uid else ""
        return BidLayer(
            uid=str(row.UID),
            bid_uid=layer_bid_uid,
            name=decode_value(row.Name) or "",
            show=row.Show in (1, -1),
            sequence=int(row.Sequence) if row.Sequence is not None else 0,
            is_template=row.IsTemplate not in (0, None),
            is_locked=row.IsLocked not in (0, None),
        )

    def _parse_bid_pages_for_bid(
        self,
        connection: "pyodbc.Connection",
        bid_uid: str,
        bid_layers: BidLayers,
        schema: IDatabaseSchemaInspector,
    ) -> BidPages:
        bid_pages: BidPages = {}
        image_layer_uid = get_layer_uid_by_name(bid_layers, IMAGE_LAYER_NAME)
        image_layer_visible = is_layer_visible(bid_layers, image_layer_uid)
        page_select = ", ".join(
            [
                "[UID]",
                schema.optional_column("BidPages", "Name", "NULL"),
                schema.optional_column("BidPages", "BidPageFolderUID", "NULL"),
                schema.optional_column("BidPages", "SheetNo", "NULL"),
                schema.optional_column("BidPages", "Sequence", "0"),
                schema.optional_column("BidPages", "ImagePath", "NULL"),
                schema.optional_column("BidPages", "Width", "0"),
                schema.optional_column("BidPages", "Height", "0"),
                schema.optional_column("BidPages", "ScaleFactor1", "1"),
                schema.optional_column("BidPages", "ScaleFactor2", "1"),
                schema.optional_column("BidPages", "Rotation", "0"),
                schema.optional_column("BidPages", "FlipX", "0"),
                schema.optional_column("BidPages", "FlipY", "0"),
                schema.optional_column("BidPages", "Index1", "1"),
                schema.optional_column("BidPages", "Show", "0"),
                schema.optional_column("BidPages", "OverlayImagePath", "NULL"),
                schema.optional_column("BidPages", "OverlayOffsetX", "0"),
                schema.optional_column("BidPages", "OverlayOffsetY", "0"),
                schema.optional_column("BidPages", "OverlayRotation", "0"),
                schema.optional_column("BidPages", "OverlayRect", "NULL"),
                schema.optional_column("BidPages", "OverlayResized", "0"),
                schema.optional_column("BidPages", "DeskewRotationOverlay", "0"),
                schema.optional_column("BidPages", "ZoomFac", "0"),
                schema.optional_column("BidPages", "CurrentX", "0"),
                schema.optional_column("BidPages", "CurrentY", "0"),
                schema.optional_column("BidPages", "Invert", "0"),
                schema.optional_column("BidPages", "Bitonal", "0"),
            ]
        )
        order_clause = schema.order_by_existing(
            "BidPages", ("Sequence", "Name", "UID"), "[UID]"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                _PARSE_BID_PAGES_FOR_BID_SQL.format(
                    page_select=page_select, order_clause=order_clause
                ),
                bid_uid,
            )
            rows = cursor.fetchall()
            require_valid_unique_bid_owned_uids((row.UID for row in rows), "BidPages")
            for row in rows:
                uid = str(row.UID)
                overlay_rect_str = decode_value(row.OverlayRect)
                try:
                    overlay_rect = parse_overlay_rect_storage(
                        overlay_rect_str, StoredOverlayPage.from_row(row)
                    )
                except ValueError as exc:
                    self.logger.warning(
                        "Ignoring invalid OverlayRect for page %s: %s",
                        uid,
                        exc,
                    )
                    overlay_rect = EMPTY_OVERLAY_RECT
                bid_pages[uid] = BidPageInfo(
                    **stored_page_settings(row, overlay_rect),
                    folder_uid=(
                        str(row.BidPageFolderUID) if row.BidPageFolderUID else None
                    ),
                    sheet_no=decode_value(row.SheetNo),
                    sequence=int(row.Sequence or 0),
                    image_path=decode_value(row.ImagePath) or None,
                    width_pts=parse_float(row.Width) * 72.0,
                    height_pts=parse_float(row.Height) * 72.0,
                    page_index=max(0, int(row.Index1 or 1) - 1),
                    layer_visible=image_layer_visible,
                    overlay_offset_x=parse_float(row.OverlayOffsetX, 0.0),
                    overlay_offset_y=parse_float(row.OverlayOffsetY, 0.0),
                    zoom_fac=parse_float(row.ZoomFac, 0.0),
                    current_x=parse_float(row.CurrentX, 0.0),
                    current_y=parse_float(row.CurrentY, 0.0),
                )
            return bid_pages

    def _parse_page_area_selections_for_bid(
        self,
        connection: "pyodbc.Connection",
        bid_uid: str,
        bid_pages: BidPages,
        schema: IDatabaseSchemaInspector,
    ) -> BidPageAreaSelections:
        page_area_selections: BidPageAreaSelections = dict.fromkeys(bid_pages)
        if not bid_pages or schema.optional_table_missing("BidPageSettings"):
            return page_area_selections
        schema.require_column("BidPageSettings", "BidPageUID")
        schema.require_column("BidPageSettings", "BidAreaUID")
        schema.require_column("BidPageSettings", "BidAreaSelected")
        order_by = "[BidPageUID], [BidAreaSelected] DESC"
        if schema.column_exists("BidPageSettings", "UID"):
            order_by += ", [UID] DESC"
        with connection.cursor() as cursor:
            cursor.execute(
                _PARSE_PAGE_AREA_SELECTIONS_FOR_BID_SQL.format(order_by=order_by),
                bid_uid,
            )
            for page_uid, area_uid in stored_page_areas(cursor.fetchall()).items():
                if page_uid in page_area_selections:
                    page_area_selections[page_uid] = area_uid
        return page_area_selections

    def _parse_bid_conditions_for_bid(
        self,
        connection: "pyodbc.Connection",
        bid_uid: str,
        bid_layers: BidLayers,
        cdn_types: CdnTypes,
        schema: IDatabaseSchemaInspector,
    ) -> BidConditions:
        bid_conditions: BidConditions = {}
        metric = _is_metric_bid(connection, bid_uid, schema)
        condition_select = ", ".join(
            [
                "[UID]",
                "[Name]",
                "[Type]",
                schema.optional_column("BidConditions", "Thickness", "0"),
                schema.optional_column("BidConditions", "Height", "0"),
                schema.optional_column("BidConditions", "Width", "0"),
                schema.optional_column("BidConditions", "Depth", "0"),
                schema.optional_column("BidConditions", "Rise", "0"),
                schema.optional_column("BidConditions", "Run", "0"),
                schema.optional_column("BidConditions", "Shape", "0"),
                schema.optional_column("BidConditions", "ColorFill", "0"),
                schema.optional_column("BidConditions", "CdnTypeUID", "NULL"),
                schema.optional_column("BidConditions", "Pattern", "0"),
                schema.optional_column("BidConditions", "Spacing", "0"),
                schema.optional_column("BidConditions", "BidLayerUID", "NULL"),
                schema.optional_column("BidConditions", "UOM1", "0"),
                schema.optional_column("BidConditions", "UOM2", "0"),
                schema.optional_column("BidConditions", "UOM3", "0"),
                schema.optional_column("BidConditions", "Quantity1", "0"),
                schema.optional_column("BidConditions", "Quantity2", "0"),
                schema.optional_column("BidConditions", "Quantity3", "0"),
                schema.optional_column("BidConditions", "RefNo", "0"),
                schema.optional_column("BidConditions", "DisplaySize", "100"),
                schema.optional_column("BidConditions", "DropRun", "0"),
                schema.optional_column("BidConditions", "DropValue", "0"),
                schema.optional_column(
                    "BidConditions", "BidConditionFolderUID", "NULL"
                ),
                schema.optional_column("BidConditions", "Notes", "NULL"),
                schema.optional_column("BidConditions", "RoundQuantity", "0"),
                schema.optional_column("BidConditions", "RoundUp", "0"),
                schema.optional_column("BidConditions", "Trim", "0"),
                schema.optional_column("BidConditions", "IsCurvedSegment", "0"),
                schema.optional_column("BidConditions", "Grid", "0"),
                schema.optional_column("BidConditions", "GridSize1", "0"),
                schema.optional_column("BidConditions", "GridSize2", "0"),
                schema.optional_column("BidConditions", "Gap", "0"),
                schema.optional_column("BidConditions", "DisplayDimension", "0"),
                schema.optional_column("BidConditions", "DisplayName", "0"),
                schema.optional_column("BidConditions", "DisplayGridWhileDrawing", "0"),
            ]
        )
        with connection.cursor() as cursor:
            cursor.execute(
                _PARSE_BID_CONDITIONS_FOR_BID_SQL.format(
                    condition_select=condition_select
                ),
                bid_uid,
            )
            rows = cursor.fetchall()
            require_valid_unique_bid_owned_uids(
                (row.UID for row in rows), "BidConditions"
            )
            for row in rows:
                uid = str(row.UID)
                name = decode_value(row.Name)
                condition_type = int(row.Type) if row.Type is not None else 0
                thickness = float(row.Thickness) if row.Thickness is not None else 0.0
                height = float(row.Height) if row.Height is not None else 0.0
                width = float(row.Width) if row.Width is not None else 0.0
                depth = float(row.Depth) if row.Depth is not None else 0.0
                rise = float(row.Rise) if row.Rise is not None else 0.0
                run = float(row.Run) if row.Run is not None else 0.0
                shape = int(row.Shape) if row.Shape is not None else 0
                color_fill = int(row.ColorFill) if row.ColorFill is not None else 0
                try:
                    z_value, is_top = extract_z_value_from_name(name)
                except ValueError as exc:
                    self.logger.warning(
                        "Ignoring unreadable elevation in condition %s (%r) of bid %s: %s",
                        uid,
                        name,
                        bid_uid,
                        exc,
                    )
                    z_value, is_top = 0.0, False
                pattern = int(row.Pattern) if row.Pattern is not None else 0
                spacing = float(row.Spacing) if row.Spacing is not None else 0.0
                cdn_type_uid = (
                    str(row.CdnTypeUID) if row.CdnTypeUID is not None else None
                )
                cdn_type_obj = cdn_types.get(cdn_type_uid) if cdn_type_uid else None
                cdn_type_name = (
                    cdn_type_obj.name
                    if cdn_type_obj
                    else PROJECT_DATA_SERVICE_LABEL_UNKNOWN
                )
                uom1 = int(row.UOM1) if row.UOM1 is not None else 0
                uom2 = int(row.UOM2) if row.UOM2 is not None else 0
                uom3 = int(row.UOM3) if row.UOM3 is not None else 0
                qty1 = int(row.Quantity1) if row.Quantity1 is not None else 0
                qty2 = int(row.Quantity2) if row.Quantity2 is not None else 0
                qty3 = int(row.Quantity3) if row.Quantity3 is not None else 0
                ref_no = int(row.RefNo) if row.RefNo is not None else 0
                display_size = self._normalize_display_size(row.DisplaySize)
                drop_run = int(row.DropRun) if row.DropRun is not None else 0
                drop_value = float(row.DropValue) if row.DropValue is not None else 0.0
                bid_layer_uid = (
                    str(row.BidLayerUID) if row.BidLayerUID is not None else None
                )
                layer_visible = is_layer_visible(bid_layers, bid_layer_uid)
                folder_uid = (
                    str(row.BidConditionFolderUID)
                    if row.BidConditionFolderUID is not None
                    else None
                )
                notes = decode_note_text(row.Notes)
                round_quantity = (
                    bool(row.RoundQuantity) if row.RoundQuantity is not None else False
                )
                round_up = float(row.RoundUp) if row.RoundUp is not None else 0.0
                trim = bool(row.Trim) if row.Trim is not None else False
                is_curved_segment = (
                    bool(row.IsCurvedSegment)
                    if row.IsCurvedSegment is not None
                    else False
                )
                grid_flag = bool(row.Grid) if row.Grid is not None else False
                grid_size1 = float(row.GridSize1) if row.GridSize1 is not None else 0.0
                grid_size2 = float(row.GridSize2) if row.GridSize2 is not None else 0.0
                gap_val = float(row.Gap) if row.Gap is not None else 0.0
                display_dimension = (
                    bool(row.DisplayDimension)
                    if row.DisplayDimension is not None
                    else False
                )
                display_name_flag = (
                    bool(row.DisplayName) if row.DisplayName is not None else False
                )
                display_grid_while_drawing = (
                    bool(row.DisplayGridWhileDrawing)
                    if row.DisplayGridWhileDrawing is not None
                    else False
                )
                condition = Condition(
                    uid=uid,
                    name=name,
                    condition_type=condition_type,
                    thickness=thickness,
                    height=height,
                    width=width,
                    depth=depth,
                    rise=rise,
                    run=run,
                    shape=shape,
                    color_fill=color_fill,
                    z_value=z_value,
                    is_top=is_top,
                    cdn_type_uid=cdn_type_uid,
                    cdn_type_name=cdn_type_name,
                    folder_uid=folder_uid,
                    pattern=pattern,
                    spacing=spacing,
                    layer_visible=layer_visible,
                    uom1=uom1,
                    uom2=uom2,
                    uom3=uom3,
                    calc_type1=qty1,
                    calc_type2=qty2,
                    calc_type3=qty3,
                    ref_no=ref_no,
                    display_size=display_size,
                    drop_run=bool(drop_run),
                    drop_value=drop_value,
                    notes=notes,
                    layer_uid=bid_layer_uid,
                    round_quantity=round_quantity,
                    round_up=round_up,
                    trim=trim,
                    is_curved_segment=is_curved_segment,
                    grid=grid_flag,
                    grid_size1=grid_size1,
                    grid_size2=grid_size2,
                    gap=gap_val,
                    display_dimension=display_dimension,
                    display_name=display_name_flag,
                    display_grid_while_drawing=display_grid_while_drawing,
                )
                bid_conditions[uid] = normalize_condition_uoms_for_system(
                    condition, metric
                )
            return bid_conditions

    def _parse_bid_condition_folders_for_bid(
        self,
        connection: "pyodbc.Connection",
        bid_uid: str,
        schema: IDatabaseSchemaInspector,
        *,
        require_complete: bool = False,
    ) -> BidConditionFolders | None:
        folders: BidConditionFolders = {}
        if schema.optional_table_missing("BidConditionFolders"):
            return folders
        schema.require_column("BidConditionFolders", "UID")
        schema.require_column("BidConditionFolders", "BidUID")
        schema.require_column("BidConditionFolders", "Name")
        parent_uid_col = schema.optional_column(
            "BidConditionFolders", "ParentUID", "NULL"
        )
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    _PARSE_BID_CONDITION_FOLDERS_FOR_BID_SQL.format(
                        parent_uid_col=parent_uid_col
                    ),
                    bid_uid,
                )
                rows = cursor.fetchall()
                require_valid_unique_bid_owned_uids(
                    (row.UID for row in rows), "BidConditionFolders"
                )
                for row in rows:
                    uid = str(row.UID)
                    name = decode_value(row.Name)
                    parent_uid = (
                        ""
                        if row.ParentUID in (None, "", 0, "0")
                        else str(row.ParentUID)
                    )
                    folders[uid] = BidConditionFolder(
                        uid=uid,
                        name=name,
                        bid_uid=bid_uid,
                        parent_uid=parent_uid,
                    )
                ring = find_takeoff_parent_cycle_uids(
                    {uid: folder.parent_uid for uid, folder in folders.items()}
                )
                for uid in ring:
                    folders[uid].parent_uid = ""
                if ring:
                    self.logger.warning(
                        BID_DATA_READER_LOG_CONDITION_FOLDERS_THAT_CONTAIN_EACH_OTHER.format(
                            count=len(ring)
                        )
                    )
        except pyodbc.Error as exc:
            if require_complete or self._record_caught_read_error(exc):
                raise
            self.logger.warning("Failed to read condition folders", exc_info=True)
            return None
        return folders

    _TAKEOFF_TYPED_COLUMNS = frozenset(
        {
            "UID",
            "BidUID",
            "BidConditionUID",
            "BidPageUID",
            "BidAreaUID",
            "Position",
            "Rotation",
            "Curve",
            "ParentUID",
            "IsNegativeQuantity",
        }
    )

    def _parse_bid_takeoffs_for_bid(
        self,
        connection: "pyodbc.Connection",
        bid_uid: str,
        schema: IDatabaseSchemaInspector,
    ) -> tuple[BidTakeoffs, dict[str, dict[str, Any]]]:
        bid_takeoffs: BidTakeoffs = []
        takeoff_extras: dict[str, dict[str, Any]] = {}
        try:
            with connection.cursor() as cursor:
                takeoff_columns = schema.get_columns("BidTakeoffs")
                for optional_column, default_sql in (
                    ("BidAreaUID", "0"),
                    ("Rotation", "0"),
                    ("Curve", "-1"),
                    ("ParentUID", "0"),
                    ("IsNegativeQuantity", "0"),
                ):
                    if optional_column not in takeoff_columns:
                        schema.optional_column(
                            "BidTakeoffs", optional_column, default_sql
                        )
                select_columns = [f"[{column}]" for column in sorted(takeoff_columns)]
                cursor.execute(
                    _PARSE_BID_TAKEOFFS_FOR_BID_SQL.format(
                        select_columns_sql=", ".join(select_columns)
                    ),
                    bid_uid,
                )
                col_names = [d[0] for d in cursor.description]
                extra_cols = [
                    c for c in col_names if c not in self._TAKEOFF_TYPED_COLUMNS
                ]
                rows = cursor.fetchall()
                require_valid_unique_bid_owned_uids(
                    (row[col_names.index("UID")] for row in rows),
                    "BidTakeoffs",
                )
                for row in rows:
                    row_data = dict(zip(col_names, row, strict=False))
                    uid = str(row_data["UID"])
                    condition_uid = str(row_data["BidConditionUID"])
                    bid_page_uid = str(row_data["BidPageUID"])
                    bid_area_uid = str(
                        row_data.get("BidAreaUID") or UNASSIGNED_AREA_UID
                    )
                    position_raw = row_data["Position"]
                    parent_uid = str(row_data.get("ParentUID") or "0")
                    rotation = (
                        float(row_data.get("Rotation"))
                        if row_data.get("Rotation") is not None
                        else 0.0
                    )
                    curve = (
                        int(row_data.get("Curve"))
                        if row_data.get("Curve") is not None
                        else -1
                    )
                    is_negative_quantity = bool(row_data.get("IsNegativeQuantity", 0))
                    dimension_font_name = (
                        str(row_data.get("FontName"))
                        if row_data.get("FontName")
                        else None
                    )
                    dimension_font_color = (
                        int(row_data["FontColor"])
                        if row_data.get("FontColor") is not None
                        else None
                    )
                    dimension_font_size = (
                        abs(int(row_data["FontSize"]))
                        if row_data.get("FontSize") not in (None, 0)
                        else None
                    )
                    name_font_name = (
                        str(row_data.get("NameFontName"))
                        if row_data.get("NameFontName")
                        else None
                    )
                    name_font_color = (
                        int(row_data["NameFontColor"])
                        if row_data.get("NameFontColor") is not None
                        else None
                    )
                    name_font_size = (
                        abs(int(row_data["NameFontSize"]))
                        if row_data.get("NameFontSize") not in (None, 0)
                        else None
                    )
                    position = parse_position_storage(position_raw)
                    takeoff = Takeoff(
                        uid=uid,
                        condition_uid=condition_uid,
                        page_uid=bid_page_uid,
                        area_uid=bid_area_uid,
                        position=position,
                        rotation=rotation,
                        curve=curve,
                        parent_uid=parent_uid,
                        is_negative=is_negative_quantity,
                        dimension_font_name=dimension_font_name,
                        dimension_font_color=dimension_font_color,
                        dimension_font_size=dimension_font_size,
                        dimension_font_bold=bool(row_data.get("FontBold", False)),
                        dimension_font_italic=bool(row_data.get("FontItalic", False)),
                        dimension_font_underline=bool(
                            row_data.get("FontUnderline", False)
                        ),
                        name_font_name=name_font_name,
                        name_font_color=name_font_color,
                        name_font_size=name_font_size,
                        name_font_bold=bool(row_data.get("NameFontBold", False)),
                        name_font_italic=bool(row_data.get("NameFontItalic", False)),
                        name_font_underline=bool(
                            row_data.get("NameFontUnderline", False)
                        ),
                    )
                    if not takeoff.has_valid_contract():
                        raise bidtakeoffs_uid_does_not_satisfy(uid or "<missing>")
                    bid_takeoffs.append(takeoff)
                    takeoff_extras[uid] = {c: row_data[c] for c in extra_cols}
        except pyodbc.Error as exc:
            self._record_caught_read_error(exc)
            raise
        return bid_takeoffs, takeoff_extras
