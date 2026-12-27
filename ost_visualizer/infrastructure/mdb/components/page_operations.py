import math
from dataclasses import replace

import pyodbc

from ....application.dtos.page_write_errors import PageScaleRangeError
from ....domain.entities.annotation import annotation_rotation_index
from ....domain.entities.area import UNASSIGNED_AREA_UID
from ....domain.entities.overlay import overlay_units_per_sheet_inch
from ....domain.entities.page import PAGE_NAME_MAX_LENGTH
from ....domain.services.page_scale_transform import (
    SCALE_EPSILON,
    rescale_position_values,
)
from ....shared.texts import (
    PAGE_OPERATIONS_LOG_SKIPPING_PAGE_SCALE_RESCALE_FOR_UID,
    PAGE_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT,
)
from ...database.annotation_storage import ANNOTATION_TYPE_BY_TABLE
from ...database.bid_owned_identity import (
    BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE,
    require_existing_bid_scoped_uid_match,
    require_single_bid_scope_for_uids,
)
from ...database.sql_text import bracketed
from ...errors import (
    overlay_placement_needs_a_positive_size,
    overlay_rotation_must_be_finite,
    page_does_not_exist,
    page_name_is_longer_than_characters,
    page_requires_finite_positive_scale_factors,
)
from ...parsers.utils.parser import decode_value
from .bid_data_reader import stored_page_areas, stored_page_settings
from .constants import PAGE_CONTENT_TABLES
from .legend_position import (
    require_storable_scaled_values,
    rescale_legend_position,
)
from .overlay_rect import (
    EMPTY_OVERLAY_RECT,
    StoredOverlayPage,
    overlay_page_sql,
    overlay_path_storage_identity,
    overlay_position_values,
    parse_overlay_rect_storage,
    replacement_overlay_storage_values,
    serialize_overlay_rect_storage,
)
from .serialization import parse_position_storage, serialize_position_for_table

_RESCALE_PAGE_POSITIONS_SELECT_SQL = (
    "SELECT UID, Position FROM {table} WHERE BidPageUID=?"
)
_READ_PAGE_SETTINGS_SQL = (
    "SELECT {columns} FROM [BidPages] WHERE [UID] IN ({placeholders})"
)
_READ_PAGE_AREAS_SQL = (
    "SELECT [BidPageUID], [BidAreaUID] FROM [BidPageSettings] WHERE "
    "[BidAreaSelected] > 0 AND [BidPageUID] IN ({placeholders}) ORDER BY {order_by}"
)
_PAGE_SETTING_COLUMNS = (
    ("Name", "NULL"),
    ("ScaleFactor1", "1"),
    ("ScaleFactor2", "1"),
    ("Rotation", "0"),
    ("FlipX", "0"),
    ("FlipY", "0"),
    ("Show", "0"),
    ("OverlayImagePath", "NULL"),
    ("OverlayRotation", "0"),
    ("OverlayRect", "NULL"),
    ("OverlayResized", "0"),
    ("DeskewRotationOverlay", "0"),
    ("Invert", "0"),
    ("Bitonal", "0"),
)
_RESCALE_PAGE_POSITIONS_UPDATE_SQL = "UPDATE {table} SET [Position]=? WHERE [UID]=?"


def _require_page_name_length(name: str) -> None:
    if len(name) > PAGE_NAME_MAX_LENGTH:
        raise page_name_is_longer_than_characters(PAGE_NAME_MAX_LENGTH)


def _require_page_row(row, page_uid) -> None:
    if row is None:
        raise page_does_not_exist(page_uid)


def _require_finite_rotations(rotation: float, deskew: float) -> None:
    if not math.isfinite(rotation) or not math.isfinite(deskew):
        raise overlay_rotation_must_be_finite()


def _require_positive_overlay_size(rect_w: float, rect_h: float) -> None:
    if rect_w <= 0.0 or rect_h <= 0.0:
        raise overlay_placement_needs_a_positive_size()


def _stored_overlay_rect(row) -> tuple[float, float, float, float]:
    try:
        return parse_overlay_rect_storage(
            decode_value(row.OverlayRect), StoredOverlayPage.from_row(row)
        )
    except ValueError:
        return EMPTY_OVERLAY_RECT


def _require_page_settings_table(schema) -> None:
    if schema.optional_table_missing("BidPageSettings"):
        raise RuntimeError(PAGE_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT)


class PageOperationsMixin:
    _POSITION_TABLES = (*PAGE_CONTENT_TABLES, "BidTypGroupViews")

    def read_page_settings(
        self, db_path: str, page_uids: tuple[str, ...]
    ) -> dict[str, dict[str, object]]:
        settings: dict[str, dict[str, object]] = {}
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            columns = ", ".join(
                (
                    "[UID]",
                    *(
                        schema.optional_column("BidPages", name, default)
                        for name, default in _PAGE_SETTING_COLUMNS
                    ),
                )
            )
            order_by = "[BidPageUID], [BidAreaSelected] DESC"
            if schema.column_exists("BidPageSettings", "UID"):
                order_by += ", [UID] DESC"
            has_areas = not schema.optional_table_missing("BidPageSettings")
            cursor = conn.cursor()
            for start in range(0, len(page_uids), BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE):
                chunk = [
                    int(uid)
                    for uid in page_uids[
                        start : start + BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE
                    ]
                ]
                placeholders = ", ".join("?" for _uid in chunk)
                areas = {}
                if has_areas:
                    cursor.execute(
                        _READ_PAGE_AREAS_SQL.format(
                            placeholders=placeholders, order_by=order_by
                        ),
                        *chunk,
                    )
                    areas = stored_page_areas(cursor.fetchall())
                cursor.execute(
                    _READ_PAGE_SETTINGS_SQL.format(
                        columns=columns, placeholders=placeholders
                    ),
                    *chunk,
                )
                for row in cursor.fetchall():
                    uid = str(row.UID)
                    settings[uid] = {
                        **stored_page_settings(row, _stored_overlay_rect(row)),
                        "area_uid": areas.get(uid, ""),
                    }
        return settings

    def save_page_scale(
        self, db_path: str, page_uid: str, sf1: float, sf2: float
    ) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(
                    schema, "BidPages", ("UID", "ScaleFactor1", "ScaleFactor2")
                )
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
                self._rescale_page_content_for_scale_change(
                    cursor, schema, int(page_uid), sf1, sf2
                )
                cursor.execute(
                    "UPDATE [BidPages] SET [ScaleFactor1]=?, [ScaleFactor2]=? WHERE [UID]=?",
                    sf1,
                    sf2,
                    int(page_uid),
                )
                return True
        except PageScaleRangeError:
            raise
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page scale for page %s in %s", page_uid, db_path
            )
            return False

    def _rescale_page_content_for_scale_change(
        self,
        cursor: pyodbc.Cursor,
        schema,
        page_uid: int,
        sf1: float,
        sf2: float,
        *,
        rescale_overlay: bool = True,
    ) -> None:
        cursor.execute(
            "SELECT [ScaleFactor1], [ScaleFactor2] FROM [BidPages] WHERE [UID]=?",
            page_uid,
        )
        row = cursor.fetchone()
        if row is None:
            raise page_does_not_exist(page_uid)
        source_ratio = overlay_units_per_sheet_inch(row[0], row[1])
        target_ratio = overlay_units_per_sheet_inch(sf1, sf2)
        if source_ratio is None or target_ratio is None:
            raise page_requires_finite_positive_scale_factors(page_uid)
        factor = target_ratio / source_ratio
        if abs(factor - 1.0) > SCALE_EPSILON:
            if rescale_overlay:
                self._rescale_page_overlay_rect(cursor, schema, page_uid, factor)
            self._rescale_page_positions(cursor, schema, page_uid, factor)

    def _rescale_page_overlay_rect(
        self,
        cursor: pyodbc.Cursor,
        schema,
        page_uid: int,
        factor: float,
    ) -> None:
        if not schema.column_exists("BidPages", "OverlayRect"):
            return
        cursor.execute(overlay_page_sql(schema), page_uid)
        row = cursor.fetchone()
        if row is None:
            raise page_does_not_exist(page_uid)
        page = StoredOverlayPage.from_row(row)
        rect = parse_overlay_rect_storage(decode_value(row.OverlayRect), page)
        if rect[2] <= 0.0 or rect[3] <= 0.0:
            return
        scaled_rect = tuple(value * factor for value in rect)
        require_storable_scaled_values(rect, scaled_rect, exact=True)
        values = overlay_position_values(
            serialize_overlay_rect_storage(scaled_rect, page)
        )
        values = {
            column: value
            for column, value in values.items()
            if schema.column_exists("BidPages", column)
        }
        self._execute_update_values(
            cursor,
            schema,
            "BidPages",
            values,
            ("UID", "OverlayRect"),
            "[UID]=?",
            [page_uid],
            "rescale_page_overlay_rect",
        )

    def save_page_name(self, db_path: str, page_uid: str, name: str) -> bool:
        try:
            _require_page_name_length(name)
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
                return self._execute_update_values(
                    cursor,
                    schema,
                    "BidPages",
                    {"Name": name},
                    ("UID", "Name"),
                    "[UID]=?",
                    [int(page_uid)],
                    "save_page_name",
                )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page name for page %s in %s", page_uid, db_path
            )
            return False

    def _rescale_page_positions(
        self,
        cursor: pyodbc.Cursor,
        schema,
        page_uid: int,
        factor: float,
    ) -> None:
        for table in self._POSITION_TABLES:
            if schema.optional_table_missing(table):
                continue
            if not (
                schema.column_exists(table, "UID")
                and schema.column_exists(table, "BidPageUID")
                and schema.column_exists(table, "Position")
            ):
                continue
            cursor.execute(
                _RESCALE_PAGE_POSITIONS_SELECT_SQL.format(table=bracketed(table)),
                page_uid,
            )
            rows = cursor.fetchall()
            for r in rows:
                raw_position = r.Position
                if not raw_position:
                    continue
                if table == "BidLegends":
                    cursor.execute(
                        "UPDATE [BidLegends] SET [Position]=? WHERE [UID]=?",
                        rescale_legend_position(raw_position, factor),
                        int(r.UID),
                    )
                    continue
                position = parse_position_storage(raw_position)
                if not position:
                    self.logger.warning(
                        PAGE_OPERATIONS_LOG_SKIPPING_PAGE_SCALE_RESCALE_FOR_UID.format(
                            table=table, uid=r.UID
                        )
                    )
                    continue
                scaled = [
                    float(value) for value in rescale_position_values(position, factor)
                ]
                preserve_indices = frozenset()
                annotation_type = ANNOTATION_TYPE_BY_TABLE.get(table)
                if annotation_type is not None:
                    rotation_index = annotation_rotation_index(
                        annotation_type, position
                    )
                    if rotation_index is not None:
                        preserve_indices = frozenset(
                            range(rotation_index, len(position))
                            if table == "BidTexts"
                            else (rotation_index,)
                        )
                        for index in preserve_indices:
                            scaled[index] = position[index]
                require_storable_scaled_values(
                    position, scaled, exact=annotation_type is not None
                )
                cursor.execute(
                    _RESCALE_PAGE_POSITIONS_UPDATE_SQL.format(table=bracketed(table)),
                    serialize_position_for_table(
                        table, scaled, preserve_indices=preserve_indices
                    ),
                    int(r.UID),
                )

    def save_page_view_state(
        self,
        db_path: str,
        page_uid: str,
        zoom_fac: float,
        current_x: float,
        current_y: float,
    ) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                values = {
                    "ZoomFac": zoom_fac,
                    "CurrentX": current_x,
                    "CurrentY": current_y,
                }
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
                self._execute_update_values(
                    cursor,
                    schema,
                    "BidPages",
                    values,
                    ("UID",),
                    "[UID]=?",
                    [int(page_uid)],
                    "save_page_view_state",
                    allow_empty=True,
                )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page view state for page %s in %s", page_uid, db_path
            )
            return False

    def save_page_show_mode(self, db_path: str, page_uid: str, show_mode: int) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "BidPages", ("UID", "Show"))
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
                cursor.execute(
                    "UPDATE [BidPages] SET [Show]=? WHERE [UID]=?",
                    int(show_mode),
                    int(page_uid),
                )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page show mode for page %s in %s", page_uid, db_path
            )
            return False

    def save_page_overlay_image(
        self, db_path: str, page_uid: str, overlay_image_path: str
    ) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
                cursor.execute(
                    overlay_page_sql(schema, "OverlayImagePath", "ImagePath"),
                    int(page_uid),
                )
                row = cursor.fetchone()
                _require_page_row(row, page_uid)
                new_path = overlay_image_path or ""
                if overlay_path_storage_identity(
                    row.OverlayImagePath
                ) == overlay_path_storage_identity(new_path):
                    return True
                values = replacement_overlay_storage_values(
                    new_path,
                    row.Width,
                    row.Height,
                    row.ScaleFactor1,
                    row.ScaleFactor2,
                    original_image_path=row.ImagePath,
                    page=StoredOverlayPage.from_row(row),
                )
                return self._execute_update_values(
                    cursor,
                    schema,
                    "BidPages",
                    values,
                    ("UID",),
                    "[UID]=?",
                    [int(page_uid)],
                    "save_page_overlay_image",
                    allow_empty=True,
                )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page overlay image for page %s in %s",
                page_uid,
                db_path,
            )
            return False

    def save_page_overlay_rect(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
    ) -> bool:
        try:
            return self._save_overlay_values(
                db_path, page_uid, overlay_rect, {}, "save_page_overlay_rect"
            )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page overlay rect for page %s in %s",
                page_uid,
                db_path,
            )
            return False

    def save_page_overlay_placement(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
        overlay_rotation: float,
        overlay_resized: bool,
        deskew_rotation: float,
    ) -> bool:
        try:
            rotation = float(overlay_rotation)
            deskew = float(deskew_rotation)
            _require_finite_rotations(rotation, deskew)
            _, _, rect_w, rect_h = parse_overlay_rect_storage(
                serialize_overlay_rect_storage(overlay_rect)
            )
            _require_positive_overlay_size(rect_w, rect_h)
            return self._save_overlay_values(
                db_path,
                page_uid,
                overlay_rect,
                {
                    "OverlayRotation": rotation,
                    "OverlayResized": -1 if overlay_resized else 0,
                    "DeskewRotationOverlay": deskew,
                },
                "save_page_overlay_placement",
            )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page overlay placement for page %s in %s",
                page_uid,
                db_path,
            )
            return False

    def _save_overlay_values(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
        angle_values: dict[str, object],
        operation: str,
    ) -> bool:
        serialize_overlay_rect_storage(overlay_rect)
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            cursor = conn.cursor()
            require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
            cursor.execute(overlay_page_sql(schema), int(page_uid))
            row = cursor.fetchone()
            _require_page_row(row, page_uid)
            if overlay_units_per_sheet_inch(row.ScaleFactor1, row.ScaleFactor2) is None:
                raise page_requires_finite_positive_scale_factors(page_uid)
            page = StoredOverlayPage.from_row(row)
            if angle_values:
                page = replace(
                    page,
                    overlay_angle=angle_values["OverlayRotation"]
                    + angle_values["DeskewRotationOverlay"],
                )
            values = {
                **overlay_position_values(
                    serialize_overlay_rect_storage(overlay_rect, page)
                ),
                **angle_values,
            }
            return self._execute_update_values(
                cursor,
                schema,
                "BidPages",
                values,
                ("UID",),
                "[UID]=?",
                [int(page_uid)],
                operation,
            )

    def save_page_invert(self, db_path: str, page_uid: str, invert: bool) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
                return self._execute_update_values(
                    cursor,
                    schema,
                    "BidPages",
                    {"Invert": self._access_bool(invert)},
                    ("UID",),
                    "[UID]=?",
                    [int(page_uid)],
                    "save_page_invert",
                    allow_empty=True,
                )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page invert state for page %s in %s",
                page_uid,
                db_path,
            )
            return False

    def save_page_bitonal(self, db_path: str, page_uid: str, bitonal: bool) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidPages", (page_uid,))
                return self._execute_update_values(
                    cursor,
                    schema,
                    "BidPages",
                    {"Bitonal": self._access_bool(bitonal)},
                    ("UID",),
                    "[UID]=?",
                    [int(page_uid)],
                    "save_page_bitonal",
                    allow_empty=True,
                )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page bitonal state for page %s in %s",
                page_uid,
                db_path,
            )
            return False

    def save_page_image_adjustments(
        self,
        db_path: str,
        page_uids: list[str],
        rotation: int,
        flip_x: bool,
        flip_y: bool,
        invert: bool,
        bitonal: bool,
    ) -> bool:
        try:
            normalized_rotation = int(rotation or 0) % 360
            if normalized_rotation not in (0, 90, 180, 270):
                normalized_rotation = 0
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                values = {
                    "Rotation": normalized_rotation,
                    "FlipX": self._access_bool(flip_x),
                    "FlipY": self._access_bool(flip_y),
                    "Invert": self._access_bool(invert),
                    "Bitonal": self._access_bool(bitonal),
                }
                require_single_bid_scope_for_uids(cursor, "BidPages", page_uids)
                self._require_write_columns(
                    schema,
                    "BidPages",
                    ("UID", "Rotation", "FlipX", "FlipY", "Invert", "Bitonal"),
                )
                uid_ints = self._normalize_int_uids(page_uids, "BidPages")
                for uid in uid_ints:
                    self._turn_stored_overlay(
                        cursor,
                        schema,
                        uid,
                        rotation=normalized_rotation,
                        flip_x=bool(flip_x),
                        flip_y=bool(flip_y),
                    )
                self._execute_uid_in_update_chunks(
                    cursor,
                    "BidPages",
                    "UID",
                    values,
                    uid_ints,
                )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page image adjustments in %s", db_path
            )
            return False

    def _turn_stored_overlay(
        self,
        cursor,
        schema,
        page_uid: int,
        *,
        rotation: int,
        flip_x: bool,
        flip_y: bool,
    ) -> None:
        if not schema.column_exists("BidPages", "OverlayRect"):
            return
        cursor.execute(overlay_page_sql(schema), page_uid)
        row = cursor.fetchone()
        _require_page_row(row, page_uid)
        page = StoredOverlayPage.from_row(row)
        turned = replace(page, rotation=rotation, flip_x=flip_x, flip_y=flip_y)
        if turned == page:
            return
        try:
            rect = parse_overlay_rect_storage(decode_value(row.OverlayRect), page)
            if rect == EMPTY_OVERLAY_RECT:
                return
            rect_text = serialize_overlay_rect_storage(rect, turned)
        except ValueError as exc:
            self.logger.warning(
                "Leaving OverlayRect of page %s unchanged: %s", page_uid, exc
            )
            return
        self._execute_update_values(
            cursor,
            schema,
            "BidPages",
            overlay_position_values(rect_text),
            ("UID", "OverlayRect"),
            "[UID]=?",
            [page_uid],
            "turn_stored_overlay",
        )

    def _access_bool(self, value: bool) -> int:
        return -1 if value else 0

    def save_page_area(self, db_path: str, page_uid: str, area_uid: str) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                _require_page_settings_table(schema)
                self._require_write_columns(
                    schema,
                    "BidPageSettings",
                    ("BidPageUID", "BidAreaUID", "BidAreaSelected"),
                )
                cursor = conn.cursor()
                page_bid_uid = require_single_bid_scope_for_uids(
                    cursor, "BidPages", (page_uid,)
                )
                if area_uid not in (None, "", UNASSIGNED_AREA_UID):
                    require_existing_bid_scoped_uid_match(
                        cursor,
                        "BidAreas",
                        area_uid,
                        page_bid_uid,
                    )
                if area_uid == UNASSIGNED_AREA_UID:
                    self._replace_page_area_selection(
                        cursor, schema, int(page_uid), None, 1
                    )
                elif area_uid:
                    self._replace_page_area_selection(
                        cursor, schema, int(page_uid), int(area_uid), 2
                    )
                else:
                    cursor.execute(
                        "DELETE FROM [BidPageSettings] "
                        "WHERE [BidPageUID]=? AND [BidAreaSelected] > 0",
                        int(page_uid),
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save page area for page %s in %s", page_uid, db_path
            )
            return False

    def _replace_page_area_selection(
        self,
        cursor: pyodbc.Cursor,
        schema,
        page_uid: int,
        area_uid: int | None,
        selected_value: int,
    ) -> None:
        if not schema.column_exists("BidPageSettings", "UID"):
            cursor.execute(
                "DELETE FROM [BidPageSettings] "
                "WHERE [BidPageUID]=? AND [BidAreaSelected] > 0",
                page_uid,
            )
            self._insert_page_area_selection(
                cursor, schema, page_uid, area_uid, selected_value
            )
            return
        cursor.execute(
            "SELECT [UID], [BidAreaSelected] FROM [BidPageSettings] "
            "WHERE [BidPageUID]=? AND [BidAreaSelected] > 0 "
            "ORDER BY [BidAreaSelected] DESC, [UID] DESC",
            page_uid,
        )
        selected_rows = cursor.fetchall()
        selected_uids = [int(row.UID) for row in selected_rows]
        if len(selected_uids) != len(set(selected_uids)):
            cursor.execute(
                "DELETE FROM [BidPageSettings] "
                "WHERE [BidPageUID]=? AND [BidAreaSelected] > 0",
                page_uid,
            )
            self._insert_page_area_selection(
                cursor, schema, page_uid, area_uid, selected_value
            )
            return
        target_uid = None
        fallback_uid = None
        for row in selected_rows:
            row_uid = int(row.UID)
            if fallback_uid is None:
                fallback_uid = row_uid
            if (
                target_uid is None
                and row.BidAreaSelected is not None
                and int(row.BidAreaSelected) == selected_value
            ):
                target_uid = row_uid
        if target_uid is None:
            target_uid = fallback_uid
        if target_uid is None:
            self._insert_page_area_selection(
                cursor, schema, page_uid, area_uid, selected_value
            )
            return
        cursor.execute(
            "DELETE FROM [BidPageSettings] "
            "WHERE [BidPageUID]=? AND [BidAreaSelected] > 0 AND [UID]<>?",
            page_uid,
            target_uid,
        )
        cursor.execute(
            "UPDATE [BidPageSettings] "
            "SET [BidAreaUID]=?, [BidAreaSelected]=? WHERE [UID]=?",
            area_uid,
            selected_value,
            target_uid,
        )

    def _insert_page_area_selection(
        self,
        cursor: pyodbc.Cursor,
        schema,
        page_uid: int,
        area_uid: int | None,
        selected_value: int,
    ) -> None:
        if not schema.column_exists("BidPageSettings", "UID"):
            cursor.execute(
                "INSERT INTO [BidPageSettings] "
                "([BidPageUID], [BidAreaUID], [BidAreaSelected]) "
                "VALUES (?, ?, ?)",
                page_uid,
                area_uid,
                selected_value,
            )
            return
        cursor.execute(
            "INSERT INTO [BidPageSettings] "
            "([UID], [BidPageUID], [BidAreaUID], [BidAreaSelected]) "
            "VALUES (?, ?, ?, ?)",
            self._next_uid(cursor, "BidPageSettings"),
            page_uid,
            area_uid,
            selected_value,
        )
