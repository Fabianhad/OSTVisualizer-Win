import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, ClassVar

from ...shared.texts import (
    ANNOTATION_LABEL_CALLOUTS,
    ANNOTATION_LABEL_CLOUDS,
    ANNOTATION_LABEL_HIGHLIGHTS,
    ANNOTATION_LABEL_HOTLINKS,
    ANNOTATION_LABEL_OVALS,
    ANNOTATION_LABEL_POLYGONS,
    ANNOTATION_LABEL_RECTANGLES,
    ANNOTATION_LABEL_TEXTS,
)
from ..errors import invalid_rgb_color

_TEXT_POSITION_WITH_ROTATION_LENGTH = 5
_SEGMENT_COORDINATE_COUNT = 4
_TEXT_BOX_VALUE_COUNT = 4
_POINT_COORDINATE_COUNT = 2
_MIN_BBOX_POINTS = 2
_HEX_COLOR_LENGTH = 7


ANNOTATION_TYPE_ARROW = "arrow"
ANNOTATION_TYPE_CALLOUT = "callout"
ANNOTATION_TYPE_CLOUD = "cloud"
ANNOTATION_TYPE_DIMENSION = "dimension"
ANNOTATION_TYPE_HIGHLIGHT = "highlight"
ANNOTATION_TYPE_HOTLINK = "hotlink"
ANNOTATION_TYPE_INK = "ink"
ANNOTATION_TYPE_LINE = "line"
ANNOTATION_TYPE_NAMED_VIEW = "namedview"
ANNOTATION_TYPE_OVAL = "oval"
ANNOTATION_TYPE_POLYGON = "polygon"
ANNOTATION_TYPE_RECT = "rect"
ANNOTATION_TYPE_TEXT = "text"
ANNOTATION_KIND_LABELS = MappingProxyType(
    {
        ANNOTATION_TYPE_CLOUD: ANNOTATION_LABEL_CLOUDS,
        ANNOTATION_TYPE_OVAL: ANNOTATION_LABEL_OVALS,
        ANNOTATION_TYPE_POLYGON: ANNOTATION_LABEL_POLYGONS,
        ANNOTATION_TYPE_RECT: ANNOTATION_LABEL_RECTANGLES,
        ANNOTATION_TYPE_TEXT: ANNOTATION_LABEL_TEXTS,
        ANNOTATION_TYPE_HIGHLIGHT: ANNOTATION_LABEL_HIGHLIGHTS,
        ANNOTATION_TYPE_HOTLINK: ANNOTATION_LABEL_HOTLINKS,
        ANNOTATION_TYPE_CALLOUT: ANNOTATION_LABEL_CALLOUTS,
    }
)


def annotation_rotation_index(
    annotation_type: str, position: list[float]
) -> int | None:
    if annotation_type == ANNOTATION_TYPE_INK:
        return 0 if len(position) % 2 else None
    if annotation_type == ANNOTATION_TYPE_TEXT:
        return 4 if len(position) >= _TEXT_POSITION_WITH_ROTATION_LENGTH else None
    return len(position) - 1 if len(position) % 2 else None


@dataclass
class BidAnnotation:
    LINEAR_TYPES: ClassVar[frozenset] = frozenset(
        {ANNOTATION_TYPE_LINE, ANNOTATION_TYPE_ARROW, ANNOTATION_TYPE_DIMENSION}
    )
    INTERACTIVE_TYPES: ClassVar[frozenset] = frozenset(
        {
            ANNOTATION_TYPE_LINE,
            ANNOTATION_TYPE_ARROW,
            ANNOTATION_TYPE_DIMENSION,
            ANNOTATION_TYPE_RECT,
            ANNOTATION_TYPE_OVAL,
            ANNOTATION_TYPE_HIGHLIGHT,
            ANNOTATION_TYPE_TEXT,
            ANNOTATION_TYPE_POLYGON,
            ANNOTATION_TYPE_CLOUD,
            ANNOTATION_TYPE_INK,
            ANNOTATION_TYPE_NAMED_VIEW,
            ANNOTATION_TYPE_HOTLINK,
            ANNOTATION_TYPE_CALLOUT,
        }
    )
    RESIZABLE_TYPES: ClassVar[frozenset] = frozenset(
        {
            ANNOTATION_TYPE_LINE,
            ANNOTATION_TYPE_ARROW,
            ANNOTATION_TYPE_DIMENSION,
            ANNOTATION_TYPE_RECT,
            ANNOTATION_TYPE_OVAL,
            ANNOTATION_TYPE_HIGHLIGHT,
            ANNOTATION_TYPE_TEXT,
            ANNOTATION_TYPE_POLYGON,
            ANNOTATION_TYPE_CLOUD,
            ANNOTATION_TYPE_NAMED_VIEW,
            ANNOTATION_TYPE_CALLOUT,
        }
    )
    ROTATABLE_TYPES: ClassVar[frozenset] = frozenset(
        {
            ANNOTATION_TYPE_LINE,
            ANNOTATION_TYPE_ARROW,
            ANNOTATION_TYPE_DIMENSION,
            ANNOTATION_TYPE_RECT,
            ANNOTATION_TYPE_OVAL,
            ANNOTATION_TYPE_HIGHLIGHT,
            ANNOTATION_TYPE_TEXT,
            ANNOTATION_TYPE_POLYGON,
            ANNOTATION_TYPE_CLOUD,
            ANNOTATION_TYPE_INK,
            ANNOTATION_TYPE_CALLOUT,
        }
    )
    POLYGON_CONTROL_POINT_TYPES: ClassVar[frozenset] = frozenset(
        {ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD}
    )
    uid: str
    annotation_type: str
    page_uid: str = ""
    layer_uid: str = ""
    position: list[float] = field(default_factory=list)
    color: str = "#FF0000"
    width: float = 1.0
    properties: dict[str, Any] = field(default_factory=dict)
    visible: bool = True
    stored_without_layer: bool = False

    @property
    def is_interactive(self) -> bool:
        return self.annotation_type in self.INTERACTIVE_TYPES

    @property
    def can_resize(self) -> bool:
        return self.annotation_type in self.RESIZABLE_TYPES

    @property
    def can_rotate(self) -> bool:
        return self.annotation_type in self.ROTATABLE_TYPES

    @property
    def supports_polygon_control_points(self) -> bool:
        return self.annotation_type in self.POLYGON_CONTROL_POINT_TYPES

    @property
    def is_text(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_TEXT

    @property
    def is_cloud(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_CLOUD

    @property
    def is_dimension(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_DIMENSION

    @property
    def is_namedview(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_NAMED_VIEW

    @property
    def is_hotlink(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_HOTLINK

    @property
    def is_rect(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_RECT

    @property
    def is_oval(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_OVAL

    @property
    def is_polygon(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_POLYGON

    @property
    def is_ink(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_INK

    @property
    def is_highlight(self) -> bool:
        return self.annotation_type == ANNOTATION_TYPE_HIGHLIGHT

    @property
    def hotlink_target_view_uid(self) -> str | None:
        if not self.is_hotlink:
            return None
        val = self.properties.get("BidPageViewUID")
        if val in (None, "", "0"):
            return None
        return str(val)

    @property
    def stored_rotation_rad(self) -> float:
        index = annotation_rotation_index(self.annotation_type, self.position)
        return self.position[index] if index is not None else 0.0

    @property
    def has_valid_position(self) -> bool:
        if self.annotation_type in self.LINEAR_TYPES:
            return len(self.position) >= _SEGMENT_COORDINATE_COUNT
        return len(self.position) >= _POINT_COORDINATE_COUNT

    def get_line_coords(self) -> tuple[float, float, float, float] | None:
        if len(self.position) >= _SEGMENT_COORDINATE_COUNT:
            return (
                self.position[0],
                self.position[1],
                self.position[2],
                self.position[3],
            )
        return None

    def get_bbox_ost(self) -> tuple[float, float, float, float] | None:
        pos = self.position
        if self.is_text and len(pos) >= _TEXT_BOX_VALUE_COUNT:
            cx, cy, w, h = pos[0], pos[1], pos[2], pos[3]
            return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
        if self.is_rect or self.is_oval or self.is_highlight or self.is_namedview:
            n = len(pos)
            pairs = n // 2 if n % 2 == 0 else (n - 1) // 2
            if pairs < _MIN_BBOX_POINTS:
                return None
            xs = [pos[i * 2] for i in range(pairs)]
            ys = [pos[i * 2 + 1] for i in range(pairs)]
            return min(xs), min(ys), max(xs), max(ys)
        if self.is_ink:
            start = 1 if len(pos) % 2 == 1 else 0
            coords = pos[start:]
            xs = coords[0::2]
            ys = coords[1::2]
            if len(xs) < _MIN_BBOX_POINTS:
                return None
            return min(xs), min(ys), max(xs), max(ys)
        return None

    def get_oval_geometry_ost(
        self,
    ) -> tuple[float, float, float, float, float] | None:
        if not self.is_oval or len(self.position) < _SEGMENT_COORDINATE_COUNT:
            return None
        x1, y1, x2, y2 = self.position[:4]
        rotation = self.stored_rotation_rad
        if not all(math.isfinite(value) for value in (x1, y1, x2, y2, rotation)):
            return None
        cos_r = math.cos(rotation)
        sin_r = math.sin(rotation)
        diagonal_x = x2 - x1
        diagonal_y = y2 - y1
        unrotated_width = diagonal_x * cos_r + diagonal_y * sin_r
        unrotated_height = -diagonal_x * sin_r + diagonal_y * cos_r
        radius_x = abs(unrotated_width) / 2.0
        radius_y = abs(unrotated_height) / 2.0
        if radius_x == 0.0 or radius_y == 0.0:
            return None
        return (
            (x1 + x2) / 2.0,
            (y1 + y2) / 2.0,
            radius_x,
            radius_y,
            rotation,
        )

    def get_text_content(self) -> str:
        return self.properties.get("Text", "")


def int_color_to_hex(color_fill: int) -> str:
    r = color_fill & 0xFF
    g = (color_fill >> 8) & 0xFF
    b = (color_fill >> 16) & 0xFF
    return f"#{r:02x}{g:02x}{b:02x}"


def hex_color_to_int(color: str) -> int:
    if (
        not isinstance(color, str)
        or len(color) != _HEX_COLOR_LENGTH
        or color[0] != "#"
        or any(ch not in "0123456789abcdefABCDEF" for ch in color[1:])
    ):
        raise invalid_rgb_color(color)
    text = color[1:]
    red = int(text[0:2], 16)
    green = int(text[2:4], 16)
    blue = int(text[4:6], 16)
    return red | (green << 8) | (blue << 16)
