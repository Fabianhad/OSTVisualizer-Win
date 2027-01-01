from typing import Any

import pyodbc

from ....domain.entities.annotation import BidAnnotation, int_color_to_hex
from ....domain.entities.layer import BidLayers
from ...database.bid_owned_identity import require_valid_unique_bid_owned_uids
from ...database.schema_inspector_contract import IDatabaseSchemaInspector
from ...parsers.utils.parser import decode_value
from ..mappers.annotation_mapper import MdbAnnotationLayerMapper
from ..schema_compatibility import column_read_errors_raised, note_unread_table
from .serialization import decode_annotation_text, parse_position_storage

_MIN_TEXT_POSITION_LENGTH = 4


_APPEND_NAMED_VIEW_ROWS_SQL = (
    "\n                    SELECT UID, BidPageUID, Name, {color_column}, "
    "{origin_column}, Position\n                    FROM BidNamedViews\n                    "
    "WHERE BidUID = ?\n                    "
)


def _resolve_color(raw_color: Any, default: str = "#FF0000") -> str:
    if isinstance(raw_color, int):
        return int_color_to_hex(raw_color)
    if isinstance(raw_color, str):
        return raw_color
    return default


def _page_uid(row) -> str:
    return str(row.BidPageUID) if row.BidPageUID else ""


def _stroke_width(row) -> float:
    return float(row.Width) if row.Width else 2.0


def _add_takeoff_links(row, props: dict) -> dict:
    if row.BidTakeoffFromUID is not None:
        props["BidTakeoffFromUID"] = str(row.BidTakeoffFromUID)
    if row.BidTakeoffToUID is not None:
        props["BidTakeoffToUID"] = str(row.BidTakeoffToUID)
    return props


def _text_properties(row, name_str: str) -> dict:
    return {
        "Text": name_str,
        "FontColor": row.FontColor,
        "FontName": (str(row.FontName) if row.FontName else "Arial"),
        "FontSize": (int(row.FontSize) if row.FontSize else 12),
        "FontBold": bool(row.FontBold),
        "FontItalic": bool(row.FontItalic),
        "FontUnderline": bool(row.FontUnderline),
        "TextAlign": (int(row.TextAlign) if row.TextAlign else 0),
    }


def _stroked_shape_builder(annotation_type: str, *, layered: bool):
    def build(row, layer_mapper) -> BidAnnotation | None:
        position = parse_position_storage(row.Position)
        if not position:
            return None
        if layered:
            layer_uid, visible = layer_mapper.resolve_layer(row.BidLayerUID)
        else:
            layer_uid, visible = layer_mapper.resolve_layer()
        return BidAnnotation(
            uid=str(row.UID),
            annotation_type=annotation_type,
            page_uid=_page_uid(row),
            layer_uid=layer_uid,
            position=position,
            color=_resolve_color(row.Color),
            width=_stroke_width(row),
            visible=visible,
            stored_without_layer=layered and row.BidLayerUID is None,
        )

    return build


def _linked_stroke_builder(annotation_type: str):
    def build(row, layer_mapper) -> BidAnnotation | None:
        position = parse_position_storage(row.Position)
        if not position:
            return None
        layer_uid, visible = layer_mapper.resolve_layer()
        props = _add_takeoff_links(row, {})
        return BidAnnotation(
            uid=str(row.UID),
            annotation_type=annotation_type,
            page_uid=_page_uid(row),
            layer_uid=layer_uid,
            position=position,
            color=_resolve_color(row.Color),
            width=_stroke_width(row),
            properties=props,
            visible=visible,
        )

    return build


def _build_dimension(row, layer_mapper) -> BidAnnotation | None:
    position = parse_position_storage(row.Position)
    if not position:
        return None
    layer_uid, visible = layer_mapper.resolve_layer()
    props = _add_takeoff_links(
        row,
        {
            "FontName": (str(row.FontName) if row.FontName else "Arial"),
            "FontColor": row.FontColor,
            "FontSize": (int(row.FontSize) if row.FontSize else 10),
            "FontBold": bool(row.FontBold),
            "FontItalic": bool(row.FontItalic),
            "FontUnderline": bool(row.FontUnderline),
        },
    )
    return BidAnnotation(
        uid=str(row.UID),
        annotation_type="dimension",
        page_uid=_page_uid(row),
        layer_uid=layer_uid,
        position=position,
        color=_resolve_color(row.FontColor),
        width=1.0,
        properties=props,
        visible=visible,
    )


def _build_text(row, layer_mapper) -> BidAnnotation | None:
    position = parse_position_storage(row.Position)
    if not (position and len(position) >= _MIN_TEXT_POSITION_LENGTH):
        return None
    name_str = decode_annotation_text(row.Name)
    layer_uid, visible = layer_mapper.resolve_layer(row.BidLayerUID)
    props = _text_properties(row, name_str)
    return BidAnnotation(
        uid=str(row.UID),
        annotation_type="text",
        page_uid=_page_uid(row),
        layer_uid=layer_uid,
        position=position,
        color=_resolve_color(row.FontColor),
        width=0.0,
        properties=props,
        visible=visible,
        stored_without_layer=row.BidLayerUID is None,
    )


def _build_highlight(row, layer_mapper) -> BidAnnotation | None:
    position = parse_position_storage(row.Position)
    if not position:
        return None
    layer_uid, visible = layer_mapper.resolve_layer(row.BidLayerUID)
    return BidAnnotation(
        uid=str(row.UID),
        annotation_type="highlight",
        page_uid=_page_uid(row),
        layer_uid=layer_uid,
        position=position,
        color=_resolve_color(row.Color),
        width=0.0,
        visible=visible,
        stored_without_layer=row.BidLayerUID is None,
    )


def _build_named_view(row, layer_mapper) -> BidAnnotation | None:
    position = parse_position_storage(row.Position)
    if not position:
        return None
    layer_uid, visible = layer_mapper.resolve_layer()
    name_str = decode_value(row.Name).strip()
    return BidAnnotation(
        uid=str(row.UID),
        annotation_type="namedview",
        page_uid=_page_uid(row),
        layer_uid=layer_uid,
        position=position,
        color=_resolve_color(row.Color, "#008000"),
        width=2.0,
        properties={"Text": name_str, "Origin": row.Origin},
        visible=visible,
    )


def _build_hotlink(row, layer_mapper) -> BidAnnotation | None:
    position = parse_position_storage(row.Position)
    if not position:
        return None
    layer_uid, visible = layer_mapper.resolve_layer(row.BidLayerUID)
    return BidAnnotation(
        uid=str(row.UID),
        annotation_type="hotlink",
        page_uid=_page_uid(row),
        layer_uid=layer_uid,
        position=position,
        color=_resolve_color(row.Color),
        width=2.0,
        properties={
            "BidPageViewUID": (str(row.BidPageViewUID) if row.BidPageViewUID else None),
        },
        visible=visible,
        stored_without_layer=row.BidLayerUID is None,
    )


def _build_callout(row, layer_mapper) -> BidAnnotation | None:
    position = parse_position_storage(row.Position)
    if not position:
        return None
    name_str = decode_annotation_text(row.Name)
    layer_uid, visible = layer_mapper.resolve_layer(row.BidLayerUID)
    props = _text_properties(row, name_str)
    return BidAnnotation(
        uid=str(row.UID),
        annotation_type="callout",
        page_uid=_page_uid(row),
        layer_uid=layer_uid,
        position=position,
        color=_resolve_color(row.Color),
        width=_stroke_width(row),
        properties=props,
        visible=visible,
        stored_without_layer=row.BidLayerUID is None,
    )


def _note_unless_missing(schema: IDatabaseSchemaInspector, table: str) -> None:
    try:
        with column_read_errors_raised():
            if schema.optional_table_missing(table):
                return
    except pyodbc.Error:
        pass
    note_unread_table(table)


class AnnotationReaderMixin:
    @staticmethod
    def _validated_annotation_rows(cursor, table: str):
        rows = cursor.fetchall()
        require_valid_unique_bid_owned_uids((row.UID for row in rows), table)
        return rows

    def _parse_bid_annotations_for_bid(
        self,
        connection: "pyodbc.Connection",
        bid_uid: str,
        bid_layers: BidLayers,
        schema: IDatabaseSchemaInspector,
    ) -> list[BidAnnotation]:
        bid_annotations: list[BidAnnotation] = []
        layer_mapper = MdbAnnotationLayerMapper(bid_layers)
        with connection.cursor() as cursor:
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidAnnotationClouds",
                """
                    SELECT UID, BidPageUID, BidLayerUID, Color, Position, Width
                    FROM BidAnnotationClouds
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _stroked_shape_builder("cloud", layered=True),
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidAnnotationOvals",
                """
                    SELECT UID, BidPageUID, BidLayerUID, Color, Position, Width
                    FROM BidAnnotationOvals
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _stroked_shape_builder("oval", layered=True),
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidAnnotationPolygons",
                """
                    SELECT UID, BidPageUID, BidLayerUID, Color, Position, Width
                    FROM BidAnnotationPolygons
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _stroked_shape_builder("polygon", layered=True),
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidAnnotationRects",
                """
                    SELECT UID, BidPageUID, BidLayerUID, Color, Position, Width
                    FROM BidAnnotationRects
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _stroked_shape_builder("rect", layered=True),
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidAnnoInk",
                """
                    SELECT UID, BidPageUID, Color, Position, Width
                    FROM BidAnnoInk
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _stroked_shape_builder("ink", layered=False),
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidALines",
                """
                    SELECT UID, BidPageUID, BidTakeoffFromUID, BidTakeoffToUID,
                           Position, Color, Width
                    FROM BidALines
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _linked_stroke_builder("line"),
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidDimensions",
                """
                    SELECT UID, BidPageUID, BidTakeoffFromUID, BidTakeoffToUID,
                           Position, FontName, FontColor, FontSize, FontBold,
                           FontItalic, FontUnderline
                    FROM BidDimensions
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _build_dimension,
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidArrows",
                """
                    SELECT UID, BidPageUID, BidTakeoffFromUID, BidTakeoffToUID,
                           Position, Color, Width
                    FROM BidArrows
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _linked_stroke_builder("arrow"),
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidTexts",
                """
                    SELECT UID, BidPageUID, BidLayerUID, Name, FontName, FontColor,
                           FontSize, FontBold, FontItalic, FontUnderline, TextAlign,
                           Position
                    FROM BidTexts
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _build_text,
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidHighlights",
                """
                    SELECT UID, BidPageUID, BidLayerUID, Color, Position
                    FROM BidHighlights
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _build_highlight,
                layer_mapper,
                schema,
            )
            self._append_named_view_rows(
                cursor, bid_annotations, bid_uid, schema, layer_mapper
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidHotLinks",
                """
                    SELECT UID, BidPageUID, BidPageViewUID, BidLayerUID, Color, Position
                    FROM BidHotLinks
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _build_hotlink,
                layer_mapper,
                schema,
            )
            self._append_annotation_rows(
                cursor,
                bid_annotations,
                "BidCallOuts",
                """
                    SELECT UID, BidPageUID, BidLayerUID, Name, FontName, FontColor,
                           FontSize, FontBold, FontItalic, FontUnderline, TextAlign,
                           Position, Color, Width
                    FROM BidCallOuts
                    WHERE BidUID = ?
                    """,
                bid_uid,
                _build_callout,
                layer_mapper,
                schema,
            )
        return bid_annotations

    def _append_annotation_rows(
        self, cursor, annotations, table, sql, bid_uid, build, layer_mapper, schema
    ) -> None:
        try:
            cursor.execute(sql, bid_uid)
            for row in self._validated_annotation_rows(cursor, table):
                annotation = build(row, layer_mapper)
                if annotation is not None:
                    annotations.append(annotation)
        except pyodbc.Error as exc:
            if self._record_caught_read_error(exc):
                raise
            _note_unless_missing(schema, table)

    def _append_named_view_rows(
        self, cursor, annotations, bid_uid, schema, layer_mapper
    ) -> None:
        try:
            color_column = schema.optional_column("BidNamedViews", "Color", "NULL")
            origin_column = schema.optional_column("BidNamedViews", "Origin", "NULL")
            cursor.execute(
                _APPEND_NAMED_VIEW_ROWS_SQL.format(
                    color_column=color_column, origin_column=origin_column
                ),
                bid_uid,
            )
            for row in self._validated_annotation_rows(cursor, "BidNamedViews"):
                annotation = _build_named_view(row, layer_mapper)
                if annotation is not None:
                    annotations.append(annotation)
        except pyodbc.Error as exc:
            if self._record_caught_read_error(exc):
                raise
            _note_unless_missing(schema, "BidNamedViews")
