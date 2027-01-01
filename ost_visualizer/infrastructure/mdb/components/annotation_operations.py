from collections.abc import Sequence
from dataclasses import dataclass, replace

from ....application.dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ....application.dtos.paste_ref_remap_dto import PasteRefRemap
from ....domain.entities.annotation import (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CALLOUT,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_INK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_TEXT,
)
from ....domain.entities.layer import (
    ANNOTATION_LAYER_NAME,
    BidLayer,
    merge_layers_for_bid,
    normalize_layer_name,
)
from ....domain.entities.named_view import normalize_named_view_position
from ....domain.services.annotation_text_storage import ANNOTATION_TEXT_ENCODING
from ....shared.texts import (
    ANNOTATION_OPERATIONS_MESSAGE_ANNOTATION_MUTATION_TARGETS_DO_NOT_BELONG,
    ANNOTATION_OPERATIONS_MESSAGE_NAMED_VIEW_DELETION_MUST_INCLUDE_EVERY,
)
from ...database.annotation_storage import ANNOTATION_TABLE_BY_TYPE
from ...database.bid_owned_identity import (
    IncoherentBidOwnedScopeError,
    require_existing_bid_scoped_uid_matches,
    require_existing_unique_bid_owned_uid_matches,
    require_single_bid_scope_for_uids,
)
from ...database.sql_text import bracketed
from ...errors import unsupported_annotation_type
from ...parsers.utils.parser import decode_value
from .constants import TAKEOFF_ANNOTATION_REFERENCE_COLUMNS, hex_to_color_int
from .identity_allocation import AccessIdentityAllocationMixin
from .serialization import encode_annotation_text, serialize_position_for_table

_BID_LAYERS_SQL = "SELECT [UID], [Name], {columns} FROM {table_sql} WHERE [BidUID]=?"
_SAVE_ANNOTATION_POSITIONS_SQL = "UPDATE {table} SET [Position]=? WHERE [UID]=?"
_SAVE_ANNOTATION_TEXT_PROPERTIES_UPDATE_SQL = (
    "UPDATE {table} SET [Name]=? WHERE [UID]=?"
)
_SAVE_ANNOTATION_TEXT_PROPERTIES_UPDATE_2_SQL = (
    "\n                            UPDATE {table}\n                            "
    "   SET [FontName]=?,\n                                   [FontColor]=?,\n "
    "                                  [FontSize]=?,\n                        "
    "           [FontBold]=?,\n                                   "
    "[FontItalic]=?,\n                                   [FontUnderline]=?\n   "
    "                          WHERE [UID]=?\n                            "
)
_SAVE_ANNOTATION_TEXT_PROPERTIES_UPDATE_3_SQL = (
    "\n                        UPDATE {table}\n                           SET "
    "[Name]=?,\n                               [FontName]=?,\n                 "
    "              [FontColor]=?,\n                               "
    "[FontSize]=?,\n                               [FontBold]=?,\n             "
    "                  [FontItalic]=?,\n                               "
    "[FontUnderline]=?,\n                               [TextAlign]=?\n        "
    "                 WHERE [UID]=?\n                        "
)
_SAVE_ANNOTATION_STYLES_SQL = "UPDATE {table} SET {assignments_sql} WHERE [UID]=?"
_DELETE_ANNOTATIONS_SQL = "SELECT [UID] FROM [BidHotLinks] WHERE {where_sql}"


def _require_annotation_table(table: str | None, annotation_type) -> None:
    if not table:
        raise unsupported_annotation_type(annotation_type)


def _require_dependent_hotlinks_requested(dependent_uids, requested_uids) -> None:
    if any(uid not in requested_uids for uid in dependent_uids):
        raise ValueError(
            ANNOTATION_OPERATIONS_MESSAGE_NAMED_VIEW_DELETION_MUST_INCLUDE_EVERY
        )


@dataclass(frozen=True)
class _AnnotationInsertRow:
    table: str
    annotation_type: str
    uid: int
    bid_uid: int
    page_uid: int
    layer_int: int | None
    position_val: object
    color_int: int
    width_int: int
    properties: dict


class AnnotationOperationsMixin(AccessIdentityAllocationMixin):
    _TEXT_PROPERTY_COLUMNS = (
        "UID",
        "Name",
        "FontName",
        "FontColor",
        "FontSize",
        "FontBold",
        "FontItalic",
        "FontUnderline",
        "TextAlign",
    )
    _DIMENSION_TEXT_PROPERTY_COLUMNS = (
        "UID",
        "FontName",
        "FontColor",
        "FontSize",
        "FontBold",
        "FontItalic",
        "FontUnderline",
    )
    _ANNOTATION_TABLE = ANNOTATION_TABLE_BY_TYPE

    def _require_unique_annotation_targets(self, cursor, schema, annotations) -> None:
        uids_by_table: dict[str, list[int]] = {}
        for uid, annotation_type, *_rest in annotations:
            table = self._ANNOTATION_TABLE.get(annotation_type)
            if not table or schema.optional_table_missing(table):
                continue
            uids_by_table.setdefault(table, []).append(int(uid))
        bid_uids: set[int] = set()
        for table, uids in uids_by_table.items():
            self._require_write_columns(schema, table, ("UID", "BidUID"))
            bid_uids.add(require_single_bid_scope_for_uids(cursor, table, uids))
        if len(bid_uids) > 1:
            raise IncoherentBidOwnedScopeError(
                ANNOTATION_OPERATIONS_MESSAGE_ANNOTATION_MUTATION_TARGETS_DO_NOT_BELONG
            )

    def save_annotation_positions(
        self, db_path: str, positions: list[tuple[str, str, list[float]]]
    ) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                self._require_unique_annotation_targets(cursor, schema, positions)
                for uid, annotation_type, position in positions:
                    table = self._ANNOTATION_TABLE.get(annotation_type)
                    if not table:
                        continue
                    if schema.optional_table_missing(table):
                        continue
                    self._require_write_columns(schema, table, ("UID", "Position"))
                    position_to_save = (
                        normalize_named_view_position(position)
                        if annotation_type == ANNOTATION_TYPE_NAMED_VIEW
                        else position
                    )
                    cursor.execute(
                        _SAVE_ANNOTATION_POSITIONS_SQL.format(table=bracketed(table)),
                        serialize_position_for_table(table, position_to_save),
                        int(uid),
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to bulk save annotation positions in %s", db_path
            )
            return False

    def save_annotation_text_properties(
        self, db_path: str, updates: list[tuple[str, str, dict[str, object]]]
    ) -> bool:
        if not updates:
            return True
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                self._require_unique_annotation_targets(cursor, schema, updates)
                for uid, annotation_type, properties in updates:
                    if annotation_type == ANNOTATION_TYPE_NAMED_VIEW:
                        table = self._ANNOTATION_TABLE[annotation_type]
                        if schema.optional_table_missing(table):
                            continue
                        self._require_write_columns(schema, table, ("UID", "Name"))
                        cursor.execute(
                            _SAVE_ANNOTATION_TEXT_PROPERTIES_UPDATE_SQL.format(
                                table=bracketed(table)
                            ),
                            self._named_view_name_value(properties),
                            int(uid),
                        )
                        continue
                    if annotation_type == ANNOTATION_TYPE_DIMENSION:
                        table = self._ANNOTATION_TABLE[annotation_type]
                        if schema.optional_table_missing(table):
                            continue
                        self._require_write_columns(
                            schema, table, self._DIMENSION_TEXT_PROPERTY_COLUMNS
                        )
                        values = self._dimension_text_property_update_values(
                            uid, properties
                        )
                        cursor.execute(
                            _SAVE_ANNOTATION_TEXT_PROPERTIES_UPDATE_2_SQL.format(
                                table=bracketed(table)
                            ),
                            *values,
                        )
                        continue
                    if annotation_type not in (
                        ANNOTATION_TYPE_TEXT,
                        ANNOTATION_TYPE_CALLOUT,
                    ):
                        continue
                    table = self._ANNOTATION_TABLE[annotation_type]
                    if schema.optional_table_missing(table):
                        continue
                    self._require_write_columns(
                        schema, table, self._TEXT_PROPERTY_COLUMNS
                    )
                    values = self._text_property_update_values(uid, properties)
                    cursor.execute(
                        _SAVE_ANNOTATION_TEXT_PROPERTIES_UPDATE_3_SQL.format(
                            table=bracketed(table)
                        ),
                        *values,
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            if isinstance(exc, UnicodeEncodeError):
                self.logger.warning(
                    "Annotation text in %s was not saved: the database stores "
                    "annotation text as %s, which cannot hold %r",
                    db_path,
                    ANNOTATION_TEXT_ENCODING,
                    exc.object[exc.start : exc.end],
                )
                return False
            self.logger.exception(
                "Failed to bulk save annotation text properties in %s", db_path
            )
            return False

    def save_annotation_styles(
        self, db_path: str, updates: list[tuple[str, str, dict[str, object]]]
    ) -> bool:
        if not updates:
            return True
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                self._require_unique_annotation_targets(cursor, schema, updates)
                for uid, annotation_type, properties in updates:
                    table = self._ANNOTATION_TABLE.get(annotation_type)
                    if not table or schema.optional_table_missing(table):
                        continue
                    assignments, values = self._style_update_assignments(
                        schema,
                        table,
                        annotation_type,
                        properties,
                    )
                    if not assignments:
                        continue
                    values.append(int(uid))
                    cursor.execute(
                        _SAVE_ANNOTATION_STYLES_SQL.format(
                            table=bracketed(table),
                            assignments_sql=", ".join(assignments),
                        ),
                        *values,
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to bulk save annotation styles in %s", db_path
            )
            return False

    def _style_update_assignments(
        self,
        schema,
        table: str,
        annotation_type: str,
        properties: dict[str, object],
    ) -> tuple[list[str], list[object]]:
        assignments: list[str] = []
        values: list[object] = []
        if "Color" in properties:
            color_int = self._style_color_int(properties["Color"])
            if annotation_type in (ANNOTATION_TYPE_DIMENSION, ANNOTATION_TYPE_TEXT):
                self._require_write_columns(schema, table, ("UID", "FontColor"))
                assignments.append("[FontColor]=?")
            else:
                self._require_write_columns(schema, table, ("UID", "Color"))
                assignments.append("[Color]=?")
            values.append(color_int)
        if "Width" in properties and annotation_type not in (
            ANNOTATION_TYPE_DIMENSION,
            ANNOTATION_TYPE_TEXT,
            ANNOTATION_TYPE_HIGHLIGHT,
            ANNOTATION_TYPE_HOTLINK,
            ANNOTATION_TYPE_NAMED_VIEW,
        ):
            self._require_write_columns(schema, table, ("UID", "Width"))
            assignments.append("[Width]=?")
            values.append(int(float(properties["Width"] or 0)))
        return assignments, values

    def _style_color_int(self, color: object) -> int:
        if isinstance(color, str):
            return hex_to_color_int(color)
        return int(color or 0)

    @staticmethod
    def _text_annotation_name_value(properties: dict[str, object]):
        text_content = properties.get("Text", "")
        return encode_annotation_text(text_content)

    @staticmethod
    def _named_view_name_value(properties: dict[str, object]) -> str:
        return str(properties.get("Text", "") or "")

    def _text_property_update_values(
        self, uid: str, properties: dict[str, object]
    ) -> tuple[object, str, int, int, bool, bool, bool, int, int]:
        font_values = self._font_property_update_values(properties, 12)
        return (
            self._text_annotation_name_value(properties),
            *font_values,
            int(properties.get("TextAlign", 0) or 0),
            int(uid),
        )

    def _dimension_text_property_update_values(
        self, uid: str, properties: dict[str, object]
    ) -> tuple[str, int, int, bool, bool, bool, int]:
        font_values = self._font_property_update_values(properties, 10)
        return (*font_values, int(uid))

    def _font_property_update_values(
        self, properties: dict[str, object], default_size: int
    ) -> tuple[str, int, int, bool, bool, bool]:
        return (
            str(properties.get("FontName", "Arial") or "Arial"),
            self._text_property_color_int(properties),
            int(properties.get("FontSize", default_size) or default_size),
            bool(properties.get("FontBold", False)),
            bool(properties.get("FontItalic", False)),
            bool(properties.get("FontUnderline", False)),
        )

    def _text_property_color_int(self, properties: dict[str, object]) -> int:
        color = properties.get("FontColor", 0)
        if isinstance(color, str):
            return hex_to_color_int(color)
        return int(color or 0)

    def with_existing_layers(
        self, db_path: str, bid_uid: str, specs: Sequence[InsertAnnotationSpec]
    ) -> list[InsertAnnotationSpec]:
        if not any(spec.is_restored and spec.layer_uid for spec in specs):
            return list(specs)
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            layers = self._layers_of_bid(conn.cursor(), schema, bid_uid)
            existing = {layer.uid for layer in layers}
            annotation_layer_uid = next(
                (
                    layer.uid
                    for layer in merge_layers_for_bid(layers)
                    if normalize_layer_name(layer.name) == ANNOTATION_LAYER_NAME
                ),
                "",
            )
            return [
                replace(spec, layer_uid=annotation_layer_uid)
                if spec.is_restored
                and spec.layer_uid
                and str(spec.layer_uid) not in existing
                and schema.column_exists(
                    self._ANNOTATION_TABLE[spec.annotation_type], "BidLayerUID"
                )
                else spec
                for spec in specs
            ]

    def _layers_of_bid(self, cursor, schema, bid_uid: str) -> list[BidLayer]:
        if schema.optional_table_missing("BidLayers"):
            return []
        cursor.execute(
            _BID_LAYERS_SQL.format(
                columns=", ".join(
                    schema.optional_column("BidLayers", column, "0")
                    for column in ("Sequence", "IsTemplate")
                ),
                table_sql=self._held_rows_table_sql("BidLayers"),
            ),
            int(bid_uid),
        )
        return [
            BidLayer(
                uid=str(uid),
                bid_uid=str(bid_uid),
                name=decode_value(name),
                show=True,
                sequence=int(sequence or 0),
                is_template=bool(is_template),
            )
            for uid, name, sequence, is_template in cursor.fetchall()
        ]

    def insert_annotations(
        self,
        db_path: str,
        bid_uid: str,
        specs: list[InsertAnnotationSpec],
        ref_remap: PasteRefRemap | None = None,
    ) -> list[str]:
        if not specs:
            return []
        new_uids = []
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid,)
                )
                annotation_tables: list[str] = []
                page_uids: list[object] = []
                layer_uids: list[object] = []
                hotlink_target_uids: list[object] = []
                kept_link_uids: list[object] = []
                namedview_remap = ref_remap.namedview_uids if ref_remap else {}
                for spec in specs:
                    table = self._ANNOTATION_TABLE.get(spec.annotation_type)
                    _require_annotation_table(table, spec.annotation_type)
                    annotation_tables.append(table)
                    page_uids.append(spec.page_uid)
                    if spec.layer_uid and schema.column_exists(table, "BidLayerUID"):
                        layer_uids.append(spec.layer_uid)
                    if spec.is_restored:
                        kept_link_uids.extend(
                            spec.properties.get(column)
                            for column in TAKEOFF_ANNOTATION_REFERENCE_COLUMNS
                        )
                    if spec.annotation_type == ANNOTATION_TYPE_HOTLINK:
                        target_uid = spec.properties.get("BidPageViewUID")
                        if target_uid not in (None, "", "0", 0):
                            hotlink_target_uids.append(
                                namedview_remap.get(str(target_uid), target_uid)
                            )
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidPages", page_uids, bid_uid
                )
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidLayers", layer_uids, bid_uid
                )
                require_existing_bid_scoped_uid_matches(
                    cursor, "BidNamedViews", hotlink_target_uids, bid_uid
                )
                kept_remap = self._remap_of_kept_links(
                    cursor, bid_uid, kept_link_uids, ref_remap
                )
                allocation_counts: dict[str, int] = {}
                for table in annotation_tables:
                    allocation_counts[table] = allocation_counts.get(table, 0) + 1
                allocated_uids = {
                    table: iter(
                        self._next_uids_preserving_references(
                            cursor, schema, table, count
                        )
                    )
                    for table, count in allocation_counts.items()
                }
                for spec, table in zip(specs, annotation_tables, strict=False):
                    page_uid = spec.page_uid
                    annotation_type = spec.annotation_type
                    position = (
                        normalize_named_view_position(spec.position)
                        if annotation_type == ANNOTATION_TYPE_NAMED_VIEW
                        else spec.position
                    )
                    color = spec.color
                    width = spec.width
                    properties = dict(spec.properties)
                    if not spec.is_restored:
                        properties.pop("Origin", None)
                    layer_uid = spec.layer_uid
                    position_val = serialize_position_for_table(table, position)
                    color_int = hex_to_color_int(color)
                    width_int = int(width) if width else 0
                    layer_int = int(layer_uid) if layer_uid else None
                    new_uid = next(allocated_uids[table])
                    self._execute_annotation_insert(
                        cursor,
                        schema,
                        _AnnotationInsertRow(
                            table,
                            annotation_type,
                            new_uid,
                            int(bid_uid),
                            int(page_uid),
                            layer_int,
                            position_val,
                            color_int,
                            width_int,
                            properties,
                        ),
                        ref_remap=kept_remap if spec.is_restored else ref_remap,
                    )
                    new_uids.append(str(new_uid))
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to bulk insert annotations in %s", db_path)
            return []
        return new_uids

    def _remap_of_kept_links(
        self,
        cursor,
        bid_uid: str,
        link_uids: list[object],
        ref_remap: PasteRefRemap | None,
    ) -> PasteRefRemap:
        remap = ref_remap or PasteRefRemap()
        linked = {
            str(uid): str(remap.takeoff_uids.get(str(uid), uid))
            for uid in link_uids
            if uid not in (None, "", "0", 0)
        }
        existing = self._existing_takeoff_uids(cursor, bid_uid, linked.values())
        return PasteRefRemap(
            takeoff_uids={
                uid: target for uid, target in linked.items() if int(target) in existing
            },
            namedview_uids=remap.namedview_uids,
        )

    def _execute_annotation_insert(
        self,
        cursor,
        schema,
        row: _AnnotationInsertRow,
        ref_remap: PasteRefRemap | None = None,
    ):
        takeoff_remap = ref_remap.takeoff_uids if ref_remap else {}
        namedview_remap = ref_remap.namedview_uids if ref_remap else {}
        if row.annotation_type in (ANNOTATION_TYPE_LINE, ANNOTATION_TYPE_ARROW):
            from_uid_raw = row.properties.get("BidTakeoffFromUID")
            to_uid_raw = row.properties.get("BidTakeoffToUID")
            from_val = self._resolve_takeoff_fk(from_uid_raw, takeoff_remap)
            to_val = self._resolve_takeoff_fk(to_uid_raw, takeoff_remap)
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "BidTakeoffFromUID": from_val,
                    "BidTakeoffToUID": to_val,
                    "Position": row.position_val,
                    "Color": row.color_int,
                    "Width": row.width_int,
                },
                ("UID", "BidUID", "BidPageUID", "Position"),
                f"insert_{row.annotation_type}_annotation",
            )
        elif row.annotation_type == ANNOTATION_TYPE_DIMENSION:
            from_uid_raw = row.properties.get("BidTakeoffFromUID")
            to_uid_raw = row.properties.get("BidTakeoffToUID")
            from_val = self._resolve_takeoff_fk(from_uid_raw, takeoff_remap)
            to_val = self._resolve_takeoff_fk(to_uid_raw, takeoff_remap)
            font_color = row.properties.get("FontColor", row.color_int)
            if isinstance(font_color, str):
                font_color = hex_to_color_int(font_color)
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "BidTakeoffFromUID": from_val,
                    "BidTakeoffToUID": to_val,
                    "Position": row.position_val,
                    "FontName": row.properties.get("FontName", "Arial"),
                    "FontColor": int(font_color or 0),
                    "FontSize": row.properties.get("FontSize", 10),
                    "FontBold": row.properties.get("FontBold", False),
                    "FontItalic": row.properties.get("FontItalic", False),
                    "FontUnderline": row.properties.get("FontUnderline", False),
                },
                ("UID", "BidUID", "BidPageUID", "Position"),
                "insert_dimension_annotation",
            )
        elif row.annotation_type == ANNOTATION_TYPE_TEXT:
            text_content = row.properties.get("Text", "")
            text_content = encode_annotation_text(text_content)
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "BidLayerUID": row.layer_int,
                    "Name": text_content,
                    "FontName": row.properties.get("FontName", "Arial"),
                    "FontColor": row.properties.get("FontColor", 0),
                    "FontSize": row.properties.get("FontSize", 12),
                    "FontBold": row.properties.get("FontBold", False),
                    "FontItalic": row.properties.get("FontItalic", False),
                    "FontUnderline": row.properties.get("FontUnderline", False),
                    "TextAlign": row.properties.get("TextAlign", 0),
                    "Position": row.position_val,
                },
                ("UID", "BidUID", "BidPageUID", "Position"),
                "insert_text_annotation",
            )
        elif row.annotation_type == ANNOTATION_TYPE_CALLOUT:
            text_content = row.properties.get("Text", "")
            text_content = encode_annotation_text(text_content)
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "BidLayerUID": row.layer_int,
                    "Name": text_content,
                    "FontName": row.properties.get("FontName", "Arial"),
                    "FontColor": row.properties.get("FontColor", 0),
                    "FontSize": row.properties.get("FontSize", 12),
                    "FontBold": row.properties.get("FontBold", False),
                    "FontItalic": row.properties.get("FontItalic", False),
                    "FontUnderline": row.properties.get("FontUnderline", False),
                    "TextAlign": row.properties.get("TextAlign", 0),
                    "Position": row.position_val,
                    "Color": row.color_int,
                    "Width": row.width_int,
                },
                ("UID", "BidUID", "BidPageUID", "Position"),
                "insert_callout_annotation",
            )
        elif row.annotation_type == ANNOTATION_TYPE_HIGHLIGHT:
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "BidLayerUID": row.layer_int,
                    "Position": row.position_val,
                    "Color": row.color_int,
                },
                ("UID", "BidUID", "BidPageUID", "Position"),
                "insert_highlight_annotation",
            )
        elif row.annotation_type == ANNOTATION_TYPE_HOTLINK:
            page_view_uid = row.properties.get("BidPageViewUID")
            if page_view_uid not in (None, "", "0", 0):
                remapped = namedview_remap.get(str(page_view_uid))
                page_view_val = int(remapped if remapped is not None else page_view_uid)
            else:
                page_view_val = None
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "BidPageViewUID": page_view_val,
                    "BidLayerUID": row.layer_int,
                    "Position": row.position_val,
                    "Color": row.color_int,
                },
                ("UID", "BidUID", "BidPageUID", "BidPageViewUID", "Position"),
                "insert_hotlink_annotation",
            )
        elif row.annotation_type == ANNOTATION_TYPE_NAMED_VIEW:
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "Name": self._named_view_name_value(row.properties),
                    "Position": row.position_val,
                    "Color": row.color_int,
                    "Origin": row.properties.get("Origin", 0),
                },
                ("UID", "BidUID", "BidPageUID", "Name", "Position"),
                "insert_namedview_annotation",
            )
        elif row.annotation_type == ANNOTATION_TYPE_INK:
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "Position": row.position_val,
                    "Color": row.color_int,
                    "Width": row.width_int,
                },
                ("UID", "BidUID", "BidPageUID", "Position"),
                "insert_ink_annotation",
            )
        else:
            self._execute_insert_values(
                cursor,
                schema,
                row.table,
                {
                    "UID": row.uid,
                    "BidUID": row.bid_uid,
                    "BidPageUID": row.page_uid,
                    "BidLayerUID": row.layer_int,
                    "Position": row.position_val,
                    "Color": row.color_int,
                    "Width": row.width_int,
                },
                ("UID", "BidUID", "BidPageUID", "Position"),
                f"insert_{row.annotation_type}_annotation",
            )

    @staticmethod
    def _resolve_takeoff_fk(raw_uid, takeoff_remap: dict[str, str]):
        if raw_uid in (None, "", "0", 0):
            return None
        remapped = takeoff_remap.get(str(raw_uid))
        if remapped is not None:
            return int(remapped)
        return None

    def delete_annotations(
        self, db_path: str, annotations: list[tuple[str, str]]
    ) -> bool:
        if not annotations:
            return True
        try:
            by_table: dict = {}
            for uid, annotation_type in annotations:
                table = self._ANNOTATION_TABLE.get(annotation_type)
                _require_annotation_table(table, annotation_type)
                by_table.setdefault(table, []).append(int(uid))
            for table, uids in tuple(by_table.items()):
                by_table[table] = self._normalize_int_uids(uids, table)
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                self._require_unique_annotation_targets(cursor, schema, annotations)
                named_view_uids = by_table.get("BidNamedViews", ())
                if named_view_uids and not schema.optional_table_missing("BidHotLinks"):
                    self._require_write_columns(
                        schema, "BidHotLinks", ("UID", "BidPageViewUID")
                    )
                    dependent_uids = []
                    for uid_chunk in self._iter_access_chunks(named_view_uids):
                        where_sql, where_params = self._uid_where_clause(
                            "BidPageViewUID", uid_chunk
                        )
                        cursor.execute(
                            _DELETE_ANNOTATIONS_SQL.format(where_sql=where_sql),
                            *where_params,
                        )
                        dependent_uids.extend(int(row[0]) for row in cursor.fetchall())
                    requested_hotlink_uids = set(by_table.get("BidHotLinks", ()))
                    _require_dependent_hotlinks_requested(
                        dependent_uids, requested_hotlink_uids
                    )
                for table in sorted(
                    by_table,
                    key=lambda value: 1 if value == "BidNamedViews" else 0,
                ):
                    uids = by_table[table]
                    if schema.optional_table_missing(table):
                        continue
                    self._require_write_columns(schema, table, ("UID",))
                    self._execute_uid_in_delete_chunks(cursor, table, "UID", uids)
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to bulk delete annotations in %s", db_path)
            return False
