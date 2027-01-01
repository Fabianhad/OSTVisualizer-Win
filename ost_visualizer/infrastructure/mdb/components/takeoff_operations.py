import uuid
from collections.abc import Mapping
from typing import ClassVar

from ....application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ....application.dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ....domain.entities.area import is_unassigned_area_uid
from ....shared.texts import (
    TAKEOFF_OPERATIONS_LOG_ACCESS_RESOURCE_LIMIT_WHILE_DELETING_TAKEOFFS,
    TAKEOFF_OPERATIONS_LOG_ACCESS_RESOURCE_LIMIT_WHILE_SAVING_FOR,
)
from ...database.bid_owned_identity import (
    require_existing_bid_scoped_uid_matches,
    require_existing_unique_bid_owned_uid_matches,
    require_single_bid_scope_for_uids,
    require_takeoff_parent_pages,
)
from ...database.sql_text import bracketed
from ..raw_bid_integrity import BID_RELATIONSHIPS
from .bulk_write_helpers import ACCESS_BULK_CHUNK_SIZE
from .constants import (
    TAKEOFF_ANNOTATION_REFERENCE_COLUMNS,
    TAKEOFF_REFERENCE_TABLES,
    TAKEOFF_SELF_REFERENCE_COLUMNS,
)
from .identity_allocation import AccessIdentityAllocationMixin
from .serialization import encode_position

_ROWS_BY_UID_SQL = "SELECT {columns} FROM {table} WHERE {where_sql}"
_RESTORE_REFERENCE_SQL = "UPDATE [BidTakeoffs] SET {column}=? WHERE [UID]=?"
_RELINK_CLEARED_REFERENCE_SQL = (
    "UPDATE [BidTakeoffs] SET {column}=? WHERE [UID]=? AND [BidUID]=? "
    "AND {column} IS NULL"
)


class TakeoffOperationsMixin(AccessIdentityAllocationMixin):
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
    _TAKEOFF_BID_SCOPED_FKS = frozenset(
        {
            "BidZoneUID",
            "BidTypAreaUID",
            "TypGroupTakeoffUID",
            "TypPageTakeoffUID",
            "TypGroupUID",
            "TypGroupMarkerUID",
        }
    )
    _TAKEOFF_TEXT_PROPERTY_COLUMNS: ClassVar[dict] = {
        "dimension_font_name": "FontName",
        "dimension_font_color": "FontColor",
        "dimension_font_size": "FontSize",
        "dimension_font_bold": "FontBold",
        "dimension_font_italic": "FontItalic",
        "dimension_font_underline": "FontUnderline",
        "name_font_name": "NameFontName",
        "name_font_color": "NameFontColor",
        "name_font_size": "NameFontSize",
        "name_font_bold": "NameFontBold",
        "name_font_italic": "NameFontItalic",
        "name_font_underline": "NameFontUnderline",
    }
    _SELECTED_TAKEOFF_UPDATE_COLUMNS = frozenset(
        {
            "BidAreaUID",
            "BidConditionUID",
            "IsNegativeQuantity",
        }
    )

    def save_takeoffs_area(
        self, db_path: str, takeoff_uids: list[str], area_uid: str
    ) -> bool:
        try:
            area_val = None if is_unassigned_area_uid(area_uid) else int(area_uid)
        except (TypeError, ValueError) as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning("Invalid area uid for takeoff assignment: %s", area_uid)
            return False
        return self._update_selected_takeoffs_value(
            db_path,
            takeoff_uids,
            "BidAreaUID",
            area_val,
            "takeoffs area",
        )

    def save_takeoffs_condition(
        self, db_path: str, takeoff_uids: list[str], condition_uid: str
    ) -> bool:
        try:
            condition_val = int(condition_uid)
        except (TypeError, ValueError) as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Invalid condition uid for takeoff assignment: %s", condition_uid
            )
            return False
        return self._update_selected_takeoffs_value(
            db_path,
            takeoff_uids,
            "BidConditionUID",
            condition_val,
            "takeoffs condition",
        )

    def _update_selected_takeoffs_value(
        self,
        db_path: str,
        takeoff_uids: list[str],
        column: str,
        value,
        label: str,
    ) -> bool:
        if column not in self._SELECTED_TAKEOFF_UPDATE_COLUMNS:
            self.logger.error("Unsupported selected takeoff update column: %s", column)
            return False
        try:
            uid_ints = self._normalize_int_uids(takeoff_uids, "takeoff")
        except ValueError as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Invalid takeoff uids passed to %s: %s", label, takeoff_uids
            )
            return False
        if not uid_ints:
            return True
        try:
            self._run_selected_takeoffs_value_update(
                db_path,
                uid_ints,
                column,
                value,
                ACCESS_BULK_CHUNK_SIZE,
            )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            if self._is_access_resource_exceeded(exc):
                self.logger.warning(
                    TAKEOFF_OPERATIONS_LOG_ACCESS_RESOURCE_LIMIT_WHILE_SAVING_FOR.format(
                        label=label,
                        takeoff_count=len(uid_ints),
                        chunk_size=ACCESS_BULK_CHUNK_SIZE,
                    )
                )
                try:
                    self._run_selected_takeoffs_value_update(
                        db_path,
                        uid_ints,
                        column,
                        value,
                        1,
                    )
                except Exception as retry_exc:
                    if self._record_caught_mutation_error(retry_exc):
                        raise
                    self.logger.exception(
                        "Failed to save %s row-by-row in %s", label, db_path
                    )
                    return False
                else:
                    return True
            self.logger.exception("Failed to save %s in %s", label, db_path)
            return False
        else:
            return True

    def _run_selected_takeoffs_value_update(
        self,
        db_path: str,
        uid_ints: list[int],
        column: str,
        value,
        chunk_size: int,
    ) -> None:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(
                schema, "BidTakeoffs", ("UID", "BidUID", column)
            )
            cursor = conn.cursor()
            bid_uid = require_single_bid_scope_for_uids(cursor, "BidTakeoffs", uid_ints)
            if column == "BidConditionUID":
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidConditions", (value,), bid_uid
                )
            elif column == "BidAreaUID" and value is not None:
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidAreas", (value,), bid_uid
                )
            self._execute_uid_in_update_chunks(
                cursor,
                "BidTakeoffs",
                "UID",
                {column: value},
                uid_ints,
                chunk_size,
            )

    def set_takeoffs_negative(
        self, db_path: str, takeoff_uids: list[str], is_negative: bool
    ) -> bool:
        return self._update_selected_takeoffs_value(
            db_path,
            takeoff_uids,
            "IsNegativeQuantity",
            is_negative,
            "takeoffs negative flag",
        )

    def set_takeoff_curve(
        self,
        db_path: str,
        takeoff_uid: str,
        position: list[float],
        curve: int,
    ) -> bool:
        try:
            position_bytes = encode_position(
                position, preserve_indices=frozenset(range(len(position)))
            )
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(
                    schema, "BidTakeoffs", ("UID", "Position", "Curve")
                )
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidTakeoffs", (takeoff_uid,))
                self._execute_update_values(
                    cursor,
                    schema,
                    "BidTakeoffs",
                    {"Position": position_bytes, "Curve": curve},
                    ("Position",),
                    "[UID]=?",
                    [int(takeoff_uid)],
                    "set_takeoff_curve",
                )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to set takeoff curve in %s", db_path)
            return False

    def save_takeoff_positions(self, db_path: str, positions: list[tuple]) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "BidTakeoffs", ("UID", "Position"))
                cursor = conn.cursor()
                if positions:
                    require_single_bid_scope_for_uids(
                        cursor, "BidTakeoffs", (uid for uid, _position in positions)
                    )
                for takeoff_uid, position in positions:
                    cursor.execute(
                        "UPDATE [BidTakeoffs] SET [Position]=? WHERE [UID]=?",
                        encode_position(
                            position, preserve_indices=frozenset(range(len(position)))
                        ),
                        int(takeoff_uid),
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to bulk save takeoff positions in %s", db_path
            )
            return False

    def save_takeoff_rotations(self, db_path: str, rotations: list[tuple]) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "BidTakeoffs", ("UID", "Rotation"))
                cursor = conn.cursor()
                if rotations:
                    require_single_bid_scope_for_uids(
                        cursor, "BidTakeoffs", (uid for uid, _rotation in rotations)
                    )
                for takeoff_uid, rotation in rotations:
                    cursor.execute(
                        "UPDATE [BidTakeoffs] SET [Rotation]=? WHERE [UID]=?",
                        rotation,
                        int(takeoff_uid),
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to bulk save takeoff rotations in %s", db_path
            )
            return False

    def save_takeoff_text_properties(self, db_path: str, updates: list[tuple]) -> bool:
        if not updates:
            return True
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(
                    cursor, "BidTakeoffs", (uid for uid, _properties in updates)
                )
                for takeoff_uid, properties in updates:
                    values = {
                        self._TAKEOFF_TEXT_PROPERTY_COLUMNS[key]: value
                        for key, value in properties.items()
                        if key in self._TAKEOFF_TEXT_PROPERTY_COLUMNS
                    }
                    if not values:
                        continue
                    self._execute_update_values(
                        cursor,
                        schema,
                        "BidTakeoffs",
                        values,
                        ("UID",),
                        "[UID]=?",
                        [int(takeoff_uid)],
                        "save_takeoff_text_properties",
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to bulk save takeoff text properties in %s", db_path
            )
            return False

    def delete_takeoffs(self, db_path: str, takeoff_uids: list[str]) -> bool:
        try:
            uids = self._normalize_int_uids(takeoff_uids, "takeoff")
        except ValueError as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Invalid takeoff uids passed to delete_takeoffs: %s", takeoff_uids
            )
            return False
        if not uids:
            return True
        try:
            self._run_delete_takeoffs(db_path, uids, ACCESS_BULK_CHUNK_SIZE)
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            if self._is_access_resource_exceeded(exc):
                self.logger.warning(
                    TAKEOFF_OPERATIONS_LOG_ACCESS_RESOURCE_LIMIT_WHILE_DELETING_TAKEOFFS.format(
                        takeoff_count=len(uids), chunk_size=ACCESS_BULK_CHUNK_SIZE
                    )
                )
                try:
                    self._run_delete_takeoffs(db_path, uids, 1)
                except Exception as retry_exc:
                    if self._record_caught_mutation_error(retry_exc):
                        raise
                    self.logger.exception(
                        "Failed to delete takeoffs row-by-row in %s", db_path
                    )
                    return False
                else:
                    return True
            self.logger.exception("Failed to delete takeoffs in %s", db_path)
            return False
        else:
            return True

    def _run_delete_takeoffs(
        self, db_path: str, uids: list[int], chunk_size: int
    ) -> None:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidTakeoffs", ("UID",))
            cursor = conn.cursor()
            require_single_bid_scope_for_uids(cursor, "BidTakeoffs", uids)
            for child in TAKEOFF_REFERENCE_TABLES:
                if schema.optional_table_missing(child):
                    continue
                for reference_column in TAKEOFF_ANNOTATION_REFERENCE_COLUMNS:
                    if not schema.column_exists(child, reference_column):
                        continue
                    self._execute_uid_in_delete_chunks(
                        cursor,
                        child,
                        reference_column,
                        uids,
                        chunk_size,
                    )
            if not schema.optional_table_missing(
                "BidPercents"
            ) and schema.column_exists("BidPercents", "BidTakeoffUID"):
                self._execute_uid_in_delete_chunks(
                    cursor,
                    "BidPercents",
                    "BidTakeoffUID",
                    uids,
                    chunk_size,
                )
            for reference_column in TAKEOFF_SELF_REFERENCE_COLUMNS:
                if schema.column_exists("BidTakeoffs", reference_column):
                    self._execute_uid_in_update_chunks(
                        cursor,
                        "BidTakeoffs",
                        reference_column,
                        {reference_column: None},
                        uids,
                        chunk_size,
                    )
            self._execute_uid_in_delete_chunks(
                cursor,
                "BidTakeoffs",
                "UID",
                uids,
                chunk_size,
            )

    def _rows_by_uid(
        self, cursor, table: str, columns, uid_column: str, uids: list[int]
    ) -> list[tuple]:
        rows: list[tuple] = []
        for chunk in self._iter_access_chunks(uids):
            where_sql, where_params = self._uid_where_clause(uid_column, chunk)
            cursor.execute(
                _ROWS_BY_UID_SQL.format(
                    columns=", ".join(bracketed(column) for column in columns),
                    table=bracketed(table),
                    where_sql=where_sql,
                ),
                *where_params,
            )
            rows.extend(tuple(row) for row in cursor.fetchall())
        return rows

    def removed_takeoff_rows(
        self, db_path: str, takeoff_uids: list[str]
    ) -> RemovedTakeoffRows:
        uids = self._normalize_int_uids(takeoff_uids, "takeoff")
        deleted = set(uids)
        percents: list[dict[str, object]] = []
        references: set[tuple[int, str, int]] = set()
        guids: list[tuple[str, str | None]] = []
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            cursor = conn.cursor()
            if not schema.optional_table_missing(
                "BidPercents"
            ) and schema.column_exists("BidPercents", "BidTakeoffUID"):
                columns = sorted(schema.get_columns("BidPercents"))
                percents = [
                    dict(zip(columns, row, strict=True))
                    for row in self._rows_by_uid(
                        cursor, "BidPercents", columns, "BidTakeoffUID", uids
                    )
                ]
            if schema.column_exists("BidTakeoffs", "GUID"):
                guids = [
                    (str(uid), None if guid is None else str(guid))
                    for uid, guid in self._rows_by_uid(
                        cursor, "BidTakeoffs", ("UID", "GUID"), "UID", uids
                    )
                ]
            for column in TAKEOFF_SELF_REFERENCE_COLUMNS:
                if not schema.column_exists("BidTakeoffs", column):
                    continue
                for uid_column in ("UID", column):
                    references.update(
                        (int(owner), column, int(target))
                        for owner, target in self._rows_by_uid(
                            cursor, "BidTakeoffs", ("UID", column), uid_column, uids
                        )
                        if target and not (column == "ParentUID" and owner in deleted)
                    )
        return RemovedTakeoffRows(
            tuple(percents),
            tuple(
                (str(owner), column, str(target))
                for owner, column, target in sorted(references)
            ),
            tuple(guids),
        )

    def restore_removed_takeoff_rows(
        self,
        db_path: str,
        bid_uid: str,
        removed: RemovedTakeoffRows,
        restored_uids: Mapping[str, str],
        moved_uids: Mapping[str, str],
    ) -> int:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            cursor = conn.cursor()
            self._restore_takeoff_references(
                cursor, bid_uid, removed, restored_uids, moved_uids
            )
            return self._restore_takeoff_percents(
                cursor, schema, removed, restored_uids
            )

    def _restore_takeoff_references(
        self,
        cursor,
        bid_uid,
        removed: RemovedTakeoffRows,
        restored_uids: Mapping[str, str],
        moved_uids: Mapping[str, str],
    ) -> None:
        current = {
            uid: int(restored_uids.get(uid) or moved_uids.get(uid, uid))
            for owner, _column, target in removed.references
            for uid in (owner, target)
        }
        existing = self._existing_takeoff_uids(cursor, bid_uid, current.values())
        for owner, column, target in removed.references:
            if current[target] not in existing:
                continue
            if owner in restored_uids:
                cursor.execute(
                    _RESTORE_REFERENCE_SQL.format(column=bracketed(column)),
                    current[target],
                    current[owner],
                )
            else:
                cursor.execute(
                    _RELINK_CLEARED_REFERENCE_SQL.format(column=bracketed(column)),
                    current[target],
                    current[owner],
                    int(bid_uid),
                )

    def _restore_takeoff_percents(
        self, cursor, schema, removed: RemovedTakeoffRows, restored_uids
    ) -> int:
        rows = [
            row
            for row in removed.percents
            if str(row["BidTakeoffUID"]) in restored_uids
        ]
        wanted_count = len(rows)
        for relationship in BID_RELATIONSHIPS:
            column = relationship.child_column
            if relationship.child_table != "BidPercents" or column == "BidTakeoffUID":
                continue
            wanted = sorted({int(row[column]) for row in rows if row.get(column)})
            if not wanted:
                continue
            existing = {
                int(uid)
                for (uid,) in self._rows_by_uid(
                    cursor, relationship.parent_table, ("UID",), "UID", wanted
                )
            }
            rows = [
                row
                for row in rows
                if not row.get(column) or int(row[column]) in existing
            ]
        new_uids = self._next_uids_preserving_references(
            cursor, schema, "BidPercents", len(rows)
        )
        for row, new_uid in zip(rows, new_uids, strict=True):
            self._execute_insert_values(
                cursor,
                schema,
                "BidPercents",
                {
                    **row,
                    "UID": new_uid,
                    "BidTakeoffUID": int(restored_uids[str(row["BidTakeoffUID"])]),
                },
                ("BidTakeoffUID",),
                "restore_takeoff_percents",
            )
        return wanted_count - len(rows)

    def insert_takeoffs(
        self,
        db_path: str,
        bid_uid: str,
        takeoff_specs: list[InsertTakeoffSpec],
    ) -> list[str]:
        if not takeoff_specs:
            return []
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(
                    schema,
                    "BidTakeoffs",
                    ("UID", "BidUID", "BidConditionUID", "BidPageUID", "Position"),
                )
                cursor = conn.cursor()
                bid_uid_int = int(bid_uid)
                for spec in takeoff_specs:
                    required_state = {
                        "ParentUID": spec.parent_uid not in (None, "", 0, "0"),
                        "Rotation": spec.rotation != 0.0,
                        "Curve": spec.curve >= 0,
                        "IsNegativeQuantity": spec.is_negative,
                        "BidAreaUID": not is_unassigned_area_uid(spec.area_uid),
                    }
                    self._require_write_columns(
                        schema,
                        "BidTakeoffs",
                        tuple(
                            column
                            for column, needed in required_state.items()
                            if needed
                        ),
                    )
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid_int,)
                )
                require_existing_bid_scoped_uid_matches(
                    cursor,
                    "BidConditions",
                    (spec.condition_uid for spec in takeoff_specs),
                    bid_uid_int,
                )
                require_existing_bid_scoped_uid_matches(
                    cursor,
                    "BidPages",
                    (spec.page_uid for spec in takeoff_specs),
                    bid_uid_int,
                )
                if schema.column_exists("BidTakeoffs", "BidAreaUID"):
                    require_existing_bid_scoped_uid_matches(
                        cursor,
                        "BidAreas",
                        (
                            spec.area_uid
                            for spec in takeoff_specs
                            if not is_unassigned_area_uid(spec.area_uid)
                        ),
                        bid_uid_int,
                    )
                if schema.column_exists("BidTakeoffs", "ParentUID"):
                    require_existing_bid_scoped_uid_matches(
                        cursor,
                        "BidTakeoffs",
                        (
                            spec.parent_uid
                            for spec in takeoff_specs
                            if spec.parent_uid not in (None, "", 0, "0")
                        ),
                        bid_uid_int,
                    )
                table_cols = sorted(schema.get_columns("BidTakeoffs"))
                require_takeoff_parent_pages(
                    cursor,
                    (
                        (spec.parent_uid, spec.page_uid)
                        for spec in takeoff_specs
                        if spec.parent_uid not in (None, "", 0, "0")
                    ),
                )
                table_col_set = set(table_cols)
                new_uids = []
                allocated_uids = self._next_uids_preserving_references(
                    cursor, schema, "BidTakeoffs", len(takeoff_specs)
                )
                for spec, new_uid in zip(takeoff_specs, allocated_uids, strict=False):
                    position_bytes = encode_position(
                        spec.position,
                        preserve_indices=frozenset(range(len(spec.position))),
                    )
                    area_val = (
                        None
                        if is_unassigned_area_uid(spec.area_uid)
                        else int(spec.area_uid)
                    )
                    parent_val = (
                        int(spec.parent_uid)
                        if spec.parent_uid and spec.parent_uid not in ("0", "")
                        else 0
                    )
                    typed_values = {
                        "UID": new_uid,
                        "BidUID": int(bid_uid),
                        "BidConditionUID": int(spec.condition_uid),
                        "BidPageUID": int(spec.page_uid),
                        "BidAreaUID": area_val,
                        "Position": position_bytes,
                        "Rotation": spec.rotation,
                        "Curve": spec.curve,
                        "ParentUID": parent_val,
                        "IsNegativeQuantity": spec.is_negative,
                    }
                    if spec.raw_extras:
                        cross_bid = spec.source_bid_uid is not None and str(
                            spec.source_bid_uid
                        ) != str(bid_uid)
                        for col_name, col_val in spec.raw_extras.items():
                            if col_name in self._TAKEOFF_TYPED_COLUMNS:
                                continue
                            if col_name not in table_col_set:
                                continue
                            if cross_bid and col_name in self._TAKEOFF_BID_SCOPED_FKS:
                                typed_values[col_name] = None
                            elif col_name == "GUID" and not spec.keeps_guid:
                                typed_values[col_name] = (
                                    "{" + str(uuid.uuid4()).upper() + "}"
                                )
                            else:
                                typed_values[col_name] = col_val
                    self._execute_insert_values(
                        cursor,
                        schema,
                        "BidTakeoffs",
                        typed_values,
                        ("UID", "BidUID", "BidConditionUID", "BidPageUID", "Position"),
                        "insert_takeoffs",
                    )
                    new_uids.append(str(new_uid))
                return new_uids
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to bulk insert takeoffs in %s", db_path)
            return []
