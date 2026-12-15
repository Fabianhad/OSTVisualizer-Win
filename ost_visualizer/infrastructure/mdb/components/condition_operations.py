import uuid
from dataclasses import asdict
from types import MappingProxyType

from ....application.dtos.create_condition_spec_dto import CreateConditionSpec
from ....application.dtos.update_condition_dto import (
    MAX_CONDITION_NUMBER,
    MIN_ACCESS_LONG,
    ConditionNumberOverflowError,
    UpdateConditionDto,
)
from ....domain.services.uom_service import normalize_uoms_for_calculations
from ....shared.texts import (
    CONDITION_OPERATIONS_MESSAGE_CANNOT_ADD_CONDITIONS,
    CONDITION_OPERATIONS_MESSAGE_CANNOT_ADD_ONE_CONDITION,
    CONDITION_OPERATIONS_MESSAGE_CANNOT_RENUMBER_THE_CONDITIONS_NO_TEMPORARY,
    CONDITION_OPERATIONS_MESSAGE_CONDITION_NUMBER_CANNOT_BE_USED_THE,
)
from ...database.bid_owned_identity import (
    require_existing_bid_scoped_uid_match,
    require_existing_bid_scoped_uid_matches,
    require_existing_unique_bid_owned_uid_matches,
    require_unique_bid_owned_uid_matches,
)
from ...database.sql_text import bracketed
from ...errors import condition_was_not_found_in_bid
from .constants import (
    TAKEOFF_ANNOTATION_REFERENCE_COLUMNS,
    TAKEOFF_SELF_REFERENCE_COLUMNS,
)
from .identity_allocation import AccessIdentityAllocationMixin
from .serialization import coerce_binary_column_value, encode_text_blob

_LOAD_CONDITION_ROWS_SQL = (
    "SELECT {select_cols} FROM [BidConditions] WHERE [BidUID] = ? AND {where_sql}"
)
_DELETE_CONDITIONS_SELECT_SQL = (
    "SELECT [UID] FROM [BidTakeoffs] WHERE {where_sql} AND [BidUID]=?"
)
_DELETE_CONDITIONS_UPDATE_SQL = (
    "UPDATE [BidTakeoffs] SET {reference_column}=NULL WHERE [BidUID]=? AND {where_sql}"
)
_DELETE_CONDITION_CASCADE_CHUNK_SELECT_SQL = (
    "(SELECT [UID] FROM [BidTakeoffs] WHERE [BidConditionUID] IN "
    "({placeholders}) AND [BidUID] = ?)"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_SQL = (
    "DELETE FROM {child} WHERE {reference_column} IN {takeoff_subquery}"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_2_SQL = (
    "DELETE FROM [BidPercents] WHERE [BidTakeoffUID] IN {takeoff_subquery}"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_3_SQL = (
    "DELETE FROM [BidPercents] WHERE [BidLaborActivityUID] IN (SELECT [UID] "
    "FROM [BidLaborActivity] WHERE [BidConditionUID] IN ({placeholders}) AND "
    "[BidUID]=?)"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_4_SQL = (
    "DELETE FROM [AffectDPCTypGroupViews] WHERE [BidTypGroupViewUID] IN "
    "(SELECT [UID] FROM [BidTypGroupViews] WHERE [BidConditionUID] IN "
    "({placeholders}) AND [BidUID]=?)"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_5_SQL = (
    "DELETE FROM [BidTypGroupViews] WHERE [BidConditionUID] IN "
    "({placeholders}) AND [BidUID]=?"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_6_SQL = (
    "DELETE FROM {table} WHERE [BidConditionUID] IN ({placeholders}) AND [BidUID]=?"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_7_SQL = (
    "DELETE FROM [BidConditionUser] WHERE [ConditionUID] IN ({placeholders})"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_8_SQL = (
    "DELETE FROM [BidTakeoffs] WHERE [BidConditionUID] IN ({placeholders}) "
    "AND [BidUID] = ?"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_9_SQL = (
    "DELETE FROM [BidLaborActivity] WHERE [BidConditionUID] IN "
    "({placeholders}) AND [BidUID] = ?"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_10_SQL = (
    "DELETE FROM [ConditionSetStyles] WHERE [ConditionStyleUID] IN ({placeholders})"
)
_DELETE_CONDITION_CASCADE_CHUNK_DELETE_11_SQL = (
    "DELETE FROM [BidConditions] WHERE [UID] IN ({placeholders}) AND [BidUID] = ?"
)


def _require_source_condition(source_row, condition_uid, source_bid_uid) -> None:
    if source_row is None:
        raise condition_was_not_found_in_bid(condition_uid, source_bid_uid)


def _require_temporary_numbers_fit(temp_offset: int) -> None:
    if temp_offset + 1 < MIN_ACCESS_LONG:
        raise ConditionNumberOverflowError(
            CONDITION_OPERATIONS_MESSAGE_CANNOT_RENUMBER_THE_CONDITIONS_NO_TEMPORARY
        )


class ConditionOperationsMixin(AccessIdentityAllocationMixin):
    _CONDITION_CROSS_BID_CLEAR_COLUMNS = frozenset(
        {
            "BidConditionFolderUID",
            "BidLayerUID",
        }
    )

    @staticmethod
    def _new_ost_guid() -> str:
        return "{" + str(uuid.uuid4()).upper() + "}"

    def _allocate_condition_identity(self, cursor, bid_uid: str):
        return self._allocate_condition_identities(cursor, bid_uid, 1)[0]

    def _allocate_condition_identities(self, cursor, bid_uid: str, count: int):
        schema = self._schema(cursor.connection)
        self._require_write_columns(schema, "BidConditions", ("UID", "BidUID"))
        new_uids = self._next_uids_preserving_references(
            cursor, schema, "BidConditions", count
        )
        max_ref = None
        if schema.column_exists("BidConditions", "RefNo"):
            cursor.execute(
                "SELECT MAX([RefNo]) FROM [BidConditions] WHERE [BidUID] = ?",
                int(bid_uid),
            )
            max_ref = cursor.fetchone()[0]
        next_ref_no = (int(max_ref) + 1) if max_ref is not None else 1
        last_ref_no = next_ref_no + count - 1
        if last_ref_no > MAX_CONDITION_NUMBER:
            raise ConditionNumberOverflowError(
                (
                    CONDITION_OPERATIONS_MESSAGE_CANNOT_ADD_ONE_CONDITION
                    if count == 1
                    else CONDITION_OPERATIONS_MESSAGE_CANNOT_ADD_CONDITIONS
                ).format(
                    count=count,
                    last_ref_no=last_ref_no,
                    max_condition_number=MAX_CONDITION_NUMBER,
                )
            )
        return [
            (new_uid, self._new_ost_guid(), next_ref_no + index)
            for index, new_uid in enumerate(new_uids)
        ]

    def _load_condition_rows(self, cursor, schema, bid_uid: str, condition_uids):
        table_cols = sorted(schema.get_columns("BidConditions"))
        select_cols = ", ".join(f"[{column}]" for column in table_cols)
        rows_by_uid = {}
        binary_cols = set()
        normalized_uids = list(dict.fromkeys(int(uid) for uid in condition_uids))
        for uid_chunk in self._iter_access_chunks(normalized_uids):
            where_sql, where_params = self._uid_where_clause("UID", uid_chunk)
            cursor.execute(
                _LOAD_CONDITION_ROWS_SQL.format(
                    select_cols=select_cols, where_sql=where_sql
                ),
                int(bid_uid),
                *where_params,
            )
            binary_cols.update(
                description[0]
                for description in cursor.description
                if description[1] is bytearray
            )
            for row in cursor.fetchall():
                row_data = dict(zip(table_cols, row, strict=False))
                rows_by_uid[int(row_data["UID"])] = row_data
        return table_cols, binary_cols, rows_by_uid

    def duplicate_conditions(
        self, db_path: str, bid_uid: str, condition_uids: list[str]
    ) -> list[str]:
        if not condition_uids:
            return []
        new_uids: list[str] = []
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "BidConditions", ("UID", "BidUID"))
                cursor = conn.cursor()
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidConditions", condition_uids, bid_uid
                )
                cols, binary_cols, source_rows = self._load_condition_rows(
                    cursor, schema, bid_uid, condition_uids
                )
                allocated_identities = iter(
                    self._allocate_condition_identities(
                        cursor, bid_uid, len(condition_uids)
                    )
                )
                for condition_uid in condition_uids:
                    source_row = source_rows.get(int(condition_uid))
                    if source_row is None:
                        continue
                    row_data = dict(source_row)
                    new_uid, new_guid, next_ref_no = next(allocated_identities)
                    row_data["UID"] = new_uid
                    if "GUID" in row_data:
                        row_data["GUID"] = new_guid
                    if "RefNo" in row_data:
                        row_data["RefNo"] = next_ref_no
                    values = []
                    for c in cols:
                        val = row_data[c]
                        if c in binary_cols and val is not None:
                            val = coerce_binary_column_value(val)
                        values.append(val)
                    self._execute_insert_values(
                        cursor,
                        schema,
                        "BidConditions",
                        dict(zip(cols, values, strict=False)),
                        ("UID", "BidUID"),
                        "duplicate_conditions",
                    )
                    new_uids.append(str(new_uid))
        except ConditionNumberOverflowError:
            raise
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to duplicate conditions in %s", db_path)
            return []
        else:
            return new_uids

    def duplicate_conditions_to_bid(
        self,
        db_path: str,
        source_bid_uid: str,
        destination_bid_uid: str,
        condition_uids: list[str],
    ) -> dict[str, str]:
        if not condition_uids:
            return {}
        ordered_uids = list(dict.fromkeys(str(uid) for uid in condition_uids if uid))
        if not ordered_uids:
            return {}
        uid_map: dict[str, str] = {}
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "BidConditions", ("UID", "BidUID"))
                cursor = conn.cursor()
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (destination_bid_uid,)
                )
                metric = False
                if schema.column_exists("Bids", "MeasureBase"):
                    cursor.execute(
                        "SELECT [MeasureBase] FROM [Bids] WHERE [UID] = ?",
                        int(destination_bid_uid),
                    )
                    measure_base_row = cursor.fetchone()
                    metric = bool(
                        measure_base_row and int(measure_base_row[0] or 0) == 1
                    )
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidConditions", ordered_uids, source_bid_uid
                )
                cols, binary_cols, source_rows = self._load_condition_rows(
                    cursor, schema, source_bid_uid, ordered_uids
                )
                allocated_identities = iter(
                    self._allocate_condition_identities(
                        cursor, destination_bid_uid, len(ordered_uids)
                    )
                )
                for condition_uid in ordered_uids:
                    source_row = source_rows.get(int(condition_uid))
                    _require_source_condition(source_row, condition_uid, source_bid_uid)
                    row_data = dict(source_row)
                    old_uid = str(int(row_data["UID"]))
                    new_uid, new_guid, next_ref_no = next(allocated_identities)
                    row_data["UID"] = new_uid
                    row_data["BidUID"] = int(destination_bid_uid)
                    if "GUID" in row_data:
                        row_data["GUID"] = new_guid
                    if "RefNo" in row_data:
                        row_data["RefNo"] = next_ref_no
                    for col in self._CONDITION_CROSS_BID_CLEAR_COLUMNS:
                        if col in row_data:
                            row_data[col] = None
                    normalized_uoms = normalize_uoms_for_calculations(
                        tuple(
                            int(row_data.get(f"Quantity{index}") or 0)
                            for index in range(1, 4)
                        ),
                        tuple(
                            int(row_data.get(f"UOM{index}") or 0)
                            for index in range(1, 4)
                        ),
                        metric,
                    )
                    for index, uom_code in enumerate(normalized_uoms, start=1):
                        key = f"UOM{index}"
                        if key in row_data:
                            row_data[key] = uom_code
                    values = []
                    for c in cols:
                        val = row_data[c]
                        if c in binary_cols and val is not None:
                            val = coerce_binary_column_value(val)
                        values.append(val)
                    self._execute_insert_values(
                        cursor,
                        schema,
                        "BidConditions",
                        dict(zip(cols, values, strict=False)),
                        ("UID", "BidUID"),
                        "duplicate_conditions_to_bid",
                    )
                    uid_map[old_uid] = str(new_uid)
        except ConditionNumberOverflowError:
            raise
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to duplicate conditions from bid %s to bid %s in %s",
                source_bid_uid,
                destination_bid_uid,
                db_path,
            )
            return {}
        else:
            return uid_map

    def insert_condition(
        self, db_path: str, bid_uid: str, spec: CreateConditionSpec
    ) -> str | None:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                bid_uid_int = int(bid_uid)
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid_int,)
                )
                if spec.layer_uid and schema.column_exists(
                    "BidConditions", "BidLayerUID"
                ):
                    require_existing_bid_scoped_uid_match(
                        cursor, "BidLayers", spec.layer_uid, bid_uid_int
                    )
                if spec.folder_uid and schema.column_exists(
                    "BidConditions", "BidConditionFolderUID"
                ):
                    require_existing_bid_scoped_uid_match(
                        cursor,
                        "BidConditionFolders",
                        spec.folder_uid,
                        bid_uid_int,
                    )
                new_uid, new_guid, next_ref_no = self._allocate_condition_identity(
                    cursor, bid_uid
                )
                _FIXED_COLS = [
                    "UID",
                    "BidUID",
                    "GUID",
                    "RefNo",
                    "IsTemplate",
                    "Curve",
                    "SnapToGrid",
                    "ManualLength",
                    "MatAmount",
                    "LabAmount",
                    "SubAmount",
                    "FontName",
                    "FontSize",
                    "FontBold",
                    "FontItalic",
                    "ShowTakeoff",
                ]
                _RESERVED = set(_FIXED_COLS) | {"Backout"}
                values_by_col = dict(
                    zip(
                        _FIXED_COLS,
                        [
                            new_uid,
                            int(bid_uid),
                            new_guid,
                            next_ref_no,
                            0,
                            0,
                            0,
                            0,
                            0,
                            0,
                            0,
                            "Arial",
                            -16,
                            0,
                            0,
                            -1,
                        ],
                        strict=False,
                    )
                )
                values_by_col["Backout"] = -1 if spec.backout else 0
                for field_name, raw_value in asdict(spec).items():
                    col = self._FIELD_TO_COLUMN.get(field_name)
                    if col is None or col in _RESERVED:
                        continue
                    val = raw_value
                    if col == "Notes":
                        val = encode_text_blob(raw_value) if raw_value else None
                    elif col in ("CdnTypeUID", "BidLayerUID", "BidConditionFolderUID"):
                        val = int(raw_value) if raw_value else None
                    values_by_col[col] = val
                self._execute_insert_values(
                    cursor,
                    schema,
                    "BidConditions",
                    values_by_col,
                    ("UID", "BidUID", "Name", "Type"),
                    "insert_condition",
                )
                return str(new_uid)
        except ConditionNumberOverflowError:
            raise
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to insert condition in %s", db_path)
            return None

    def delete_conditions(
        self, db_path: str, bid_uid: str, condition_uids: list[str]
    ) -> bool:
        if not condition_uids:
            return True
        try:
            cond_ints = self._normalize_int_uids(condition_uids, "BidConditions")
            bid_int = int(bid_uid)
        except (TypeError, ValueError) as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Invalid uids passed to delete_conditions: bid=%s conds=%s",
                bid_uid,
                condition_uids,
            )
            return False
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "BidConditions", ("UID", "BidUID"))
                cursor = conn.cursor()
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidConditions", cond_ints, bid_int
                )
                deleted_takeoff_uids: list[int] = []
                has_scoped_takeoffs = not schema.optional_table_missing(
                    "BidTakeoffs"
                ) and all(
                    schema.column_exists("BidTakeoffs", column)
                    for column in ("UID", "BidUID", "BidConditionUID")
                )
                if has_scoped_takeoffs:
                    for cond_chunk in self._iter_access_chunks(cond_ints):
                        where_sql, where_params = self._uid_where_clause(
                            "BidConditionUID", cond_chunk
                        )
                        cursor.execute(
                            _DELETE_CONDITIONS_SELECT_SQL.format(where_sql=where_sql),
                            *where_params,
                            bid_int,
                        )
                        deleted_takeoff_uids.extend(
                            int(row[0]) for row in cursor.fetchall()
                        )
                    require_unique_bid_owned_uid_matches(
                        cursor, "BidTakeoffs", deleted_takeoff_uids
                    )
                    for reference_column in TAKEOFF_SELF_REFERENCE_COLUMNS:
                        if not schema.column_exists("BidTakeoffs", reference_column):
                            continue
                        for uid_chunk in self._iter_access_chunks(deleted_takeoff_uids):
                            where_sql, where_params = self._uid_where_clause(
                                reference_column, uid_chunk
                            )
                            cursor.execute(
                                _DELETE_CONDITIONS_UPDATE_SQL.format(
                                    reference_column=bracketed(reference_column),
                                    where_sql=where_sql,
                                ),
                                bid_int,
                                *where_params,
                            )
                for cond_chunk in self._iter_access_chunks(cond_ints):
                    self._delete_condition_cascade_chunk(
                        cursor, schema, bid_int, cond_chunk
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to delete conditions %s in %s", condition_uids, db_path
            )
            return False

    def _delete_condition_cascade_chunk(
        self,
        cursor,
        schema,
        bid_uid: int,
        condition_uids: list[int],
    ) -> None:
        placeholders = ",".join("?" * len(condition_uids))
        takeoff_subquery = _DELETE_CONDITION_CASCADE_CHUNK_SELECT_SQL.format(
            placeholders=placeholders
        )
        sub_params = (*condition_uids, bid_uid)
        for child in ("BidDimensions", "BidALines", "BidArrows"):
            if schema.optional_table_missing(child):
                continue
            for reference_column in TAKEOFF_ANNOTATION_REFERENCE_COLUMNS:
                if not schema.column_exists(child, reference_column):
                    continue
                cursor.execute(
                    _DELETE_CONDITION_CASCADE_CHUNK_DELETE_SQL.format(
                        child=bracketed(child),
                        reference_column=bracketed(reference_column),
                        takeoff_subquery=takeoff_subquery,
                    ),
                    *sub_params,
                )
        if not schema.optional_table_missing("BidPercents") and schema.column_exists(
            "BidPercents", "BidTakeoffUID"
        ):
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_2_SQL.format(
                    takeoff_subquery=takeoff_subquery
                ),
                *sub_params,
            )
        if (
            not schema.optional_table_missing("BidPercents")
            and not schema.optional_table_missing("BidLaborActivity")
            and schema.column_exists("BidPercents", "BidLaborActivityUID")
            and schema.column_exists("BidLaborActivity", "UID")
            and schema.column_exists("BidLaborActivity", "BidConditionUID")
            and schema.column_exists("BidLaborActivity", "BidUID")
        ):
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_3_SQL.format(
                    placeholders=placeholders
                ),
                *sub_params,
            )
        if (
            not schema.optional_table_missing("AffectDPCTypGroupViews")
            and not schema.optional_table_missing("BidTypGroupViews")
            and schema.column_exists("AffectDPCTypGroupViews", "BidTypGroupViewUID")
            and schema.column_exists("BidTypGroupViews", "UID")
            and schema.column_exists("BidTypGroupViews", "BidConditionUID")
            and schema.column_exists("BidTypGroupViews", "BidUID")
        ):
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_4_SQL.format(
                    placeholders=placeholders
                ),
                *sub_params,
            )
        if (
            not schema.optional_table_missing("BidTypGroupViews")
            and schema.column_exists("BidTypGroupViews", "BidConditionUID")
            and schema.column_exists("BidTypGroupViews", "BidUID")
        ):
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_5_SQL.format(
                    placeholders=placeholders
                ),
                *sub_params,
            )
        for table in ("BidTakeoffTotals", "BidTypicalGroupTotals"):
            if (
                schema.optional_table_missing(table)
                or not schema.column_exists(table, "BidConditionUID")
                or not schema.column_exists(table, "BidUID")
            ):
                continue
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_6_SQL.format(
                    table=bracketed(table), placeholders=placeholders
                ),
                *sub_params,
            )
        if not schema.optional_table_missing(
            "BidConditionUser"
        ) and schema.column_exists("BidConditionUser", "ConditionUID"):
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_7_SQL.format(
                    placeholders=placeholders
                ),
                *condition_uids,
            )
        if not schema.optional_table_missing("BidTakeoffs"):
            self._require_write_columns(
                schema, "BidTakeoffs", ("BidConditionUID", "BidUID")
            )
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_8_SQL.format(
                    placeholders=placeholders
                ),
                *condition_uids,
                bid_uid,
            )
        if not schema.optional_table_missing(
            "BidLaborActivity"
        ) and schema.column_exists("BidLaborActivity", "BidConditionUID"):
            cursor.execute(
                _DELETE_CONDITION_CASCADE_CHUNK_DELETE_9_SQL.format(
                    placeholders=placeholders
                ),
                *condition_uids,
                bid_uid,
            )
        try:
            if not schema.optional_table_missing(
                "ConditionSetStyles"
            ) and schema.column_exists("ConditionSetStyles", "ConditionStyleUID"):
                cursor.execute(
                    _DELETE_CONDITION_CASCADE_CHUNK_DELETE_10_SQL.format(
                        placeholders=placeholders
                    ),
                    *condition_uids,
                )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Failed to clear ConditionSetStyles for conditions %s: %s",
                condition_uids,
                exc,
            )
        cursor.execute(
            _DELETE_CONDITION_CASCADE_CHUNK_DELETE_11_SQL.format(
                placeholders=placeholders
            ),
            *condition_uids,
            bid_uid,
        )

    _FIELD_TO_COLUMN: dict[str, str] = MappingProxyType(
        {
            "name": "Name",
            "condition_type": "Type",
            "backout": "Backout",
            "ref_no": "RefNo",
            "cdn_type_uid": "CdnTypeUID",
            "layer_uid": "BidLayerUID",
            "height": "Height",
            "width": "Width",
            "depth": "Depth",
            "thickness": "Thickness",
            "rise": "Rise",
            "run": "Run",
            "display_size": "DisplaySize",
            "shape": "Shape",
            "pattern": "Pattern",
            "spacing": "Spacing",
            "color_fill": "ColorFill",
            "uom1": "UOM1",
            "uom2": "UOM2",
            "uom3": "UOM3",
            "calc_type1": "Quantity1",
            "calc_type2": "Quantity2",
            "calc_type3": "Quantity3",
            "notes": "Notes",
            "drop_run": "DropRun",
            "drop_value": "DropValue",
            "round_quantity": "RoundQuantity",
            "round_up": "RoundUp",
            "trim": "Trim",
            "is_curved_segment": "IsCurvedSegment",
            "grid": "Grid",
            "grid_size1": "GridSize1",
            "grid_size2": "GridSize2",
            "gap": "Gap",
            "display_dimension": "DisplayDimension",
            "display_name": "DisplayName",
            "display_grid_while_drawing": "DisplayGridWhileDrawing",
            "folder_uid": "BidConditionFolderUID",
        }
    )

    def _shift_conflicting_ref_nos_for_update(
        self,
        cursor,
        schema,
        bid_uid: int,
        condition_uid: int,
        new_ref_no: int,
    ) -> None:
        self._require_write_columns(schema, "BidConditions", ("UID", "BidUID", "RefNo"))
        cursor.execute(
            "SELECT [RefNo] FROM [BidConditions] WHERE [UID] = ? AND [BidUID] = ?",
            condition_uid,
            bid_uid,
        )
        current_row = cursor.fetchone()
        if current_row is None:
            return
        if current_row[0] is not None and int(current_row[0]) == new_ref_no:
            return
        cursor.execute(
            "SELECT [UID] FROM [BidConditions] "
            "WHERE [BidUID] = ? AND [RefNo] = ? AND [UID] <> ?",
            bid_uid,
            new_ref_no,
            condition_uid,
        )
        if cursor.fetchone() is None:
            return
        cursor.execute(
            "SELECT MAX([RefNo]) FROM [BidConditions] "
            "WHERE [BidUID] = ? AND [RefNo] >= ? AND [UID] <> ?",
            bid_uid,
            new_ref_no,
            condition_uid,
        )
        highest_row = cursor.fetchone()
        if (
            highest_row is not None
            and highest_row[0] is not None
            and int(highest_row[0]) >= MAX_CONDITION_NUMBER
        ):
            raise ConditionNumberOverflowError(
                CONDITION_OPERATIONS_MESSAGE_CONDITION_NUMBER_CANNOT_BE_USED_THE.format(
                    new_ref_no=new_ref_no, max_condition_number=MAX_CONDITION_NUMBER
                )
            )
        cursor.execute(
            "UPDATE [BidConditions] SET [RefNo] = [RefNo] + 1 "
            "WHERE [BidUID] = ? AND [RefNo] >= ? AND [UID] <> ?",
            bid_uid,
            new_ref_no,
            condition_uid,
        )

    def update_condition(
        self,
        db_path: str,
        bid_uid: str,
        condition_uid: str,
        updates: UpdateConditionDto,
    ) -> bool:
        changes = updates.get_changes()
        if not changes:
            return True
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                values_by_col = {}
                for field_name, raw_value in changes.items():
                    col_name = self._FIELD_TO_COLUMN.get(field_name)
                    if col_name is None:
                        continue
                    val = raw_value
                    if col_name == "Notes":
                        val = encode_text_blob(raw_value) if raw_value else None
                    elif col_name == "CdnTypeUID" or col_name in (
                        "BidLayerUID",
                        "BidConditionFolderUID",
                    ):
                        val = int(raw_value) if raw_value else None
                    elif col_name == "Backout":
                        val = -1 if raw_value else 0
                    values_by_col[col_name] = val
                if not values_by_col:
                    return True
                bid_uid_int = int(bid_uid)
                condition_uid_int = int(condition_uid)
                require_existing_bid_scoped_uid_match(
                    cursor, "BidConditions", condition_uid_int, bid_uid_int
                )
                layer_uid = values_by_col.get("BidLayerUID")
                if layer_uid is not None:
                    require_existing_bid_scoped_uid_match(
                        cursor, "BidLayers", layer_uid, bid_uid_int
                    )
                folder_uid = values_by_col.get("BidConditionFolderUID")
                if folder_uid is not None:
                    require_existing_bid_scoped_uid_match(
                        cursor,
                        "BidConditionFolders",
                        folder_uid,
                        bid_uid_int,
                    )
                if "RefNo" in values_by_col:
                    new_ref_no = int(values_by_col["RefNo"])
                    values_by_col["RefNo"] = new_ref_no
                    self._shift_conflicting_ref_nos_for_update(
                        cursor,
                        schema,
                        bid_uid_int,
                        condition_uid_int,
                        new_ref_no,
                    )
                self._execute_update_values(
                    cursor,
                    schema,
                    "BidConditions",
                    values_by_col,
                    ("UID", "BidUID"),
                    "[UID] = ? AND [BidUID] = ?",
                    [condition_uid_int, bid_uid_int],
                    "update_condition",
                )
                return True
        except ConditionNumberOverflowError:
            raise
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to update condition %s in %s", condition_uid, db_path
            )
            return False

    def renumber_conditions(
        self, db_path: str, bid_uid: str, ordered_condition_uids: list[str]
    ) -> bool:
        if not ordered_condition_uids:
            return True
        try:
            bid_int = int(bid_uid)
            uid_ints = [int(uid) for uid in ordered_condition_uids]
        except (TypeError, ValueError) as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Invalid uids passed to renumber_conditions: bid=%s conds=%s",
                bid_uid,
                ordered_condition_uids,
            )
            return False
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(
                    schema, "BidConditions", ("UID", "BidUID", "RefNo")
                )
                cursor = conn.cursor()
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidConditions", uid_ints, bid_int
                )
                cursor.execute(
                    "SELECT MAX([RefNo]), MIN([RefNo]) FROM [BidConditions] "
                    "WHERE [BidUID] = ?",
                    bid_int,
                )
                max_ref_no, min_ref_no = cursor.fetchone()
                count = len(uid_ints)
                temp_offset = int(max_ref_no or 0) + count + 1
                if temp_offset + count > MAX_CONDITION_NUMBER:
                    temp_offset = min(int(min_ref_no or 0), 0) - count - 1
                    _require_temporary_numbers_fit(temp_offset)
                for ref_no, condition_uid in enumerate(uid_ints, start=1):
                    cursor.execute(
                        "UPDATE [BidConditions] SET [RefNo] = ? "
                        "WHERE [UID] = ? AND [BidUID] = ?",
                        temp_offset + ref_no,
                        condition_uid,
                        bid_int,
                    )
                for ref_no, condition_uid in enumerate(uid_ints, start=1):
                    cursor.execute(
                        "UPDATE [BidConditions] SET [RefNo] = ? "
                        "WHERE [UID] = ? AND [BidUID] = ?",
                        ref_no,
                        condition_uid,
                        bid_int,
                    )
                return True
        except ConditionNumberOverflowError:
            raise
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to renumber conditions for bid %s in %s", bid_uid, db_path
            )
            return False
