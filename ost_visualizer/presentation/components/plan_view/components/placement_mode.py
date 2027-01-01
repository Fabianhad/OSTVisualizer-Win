import contextlib
import itertools
import logging
import math
import os
import weakref
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property, partial
from typing import NamedTuple

from PySide6 import QtCore
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
)
from shiboken6 import isValid

from .....domain.entities.annotation import (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_INK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
    BidAnnotation,
)
from .....domain.entities.condition import Condition
from .....domain.entities.file_extensions import is_pdf_suffix
from .....domain.entities.named_view import named_view_position_from_bounds
from .....domain.entities.takeoff import Takeoff
from ....modes.cursor import CURSOR_MODE_ANNOTATION_PLACE, CURSOR_MODE_SELECT
from ....scene.plan_view_z_order import (
    ANNOTATION_BODY_Z,
    DIMENSION_LABEL_Z,
    PAPER_HIGHLIGHT_Z,
    TAKEOFF_PREVIEW_BODY_Z,
    TAKEOFF_PREVIEW_INDICATOR_Z,
    TAKEOFF_PREVIEW_OUTLINE_Z,
)
from ....utils.annotation_defaults import (
    PLACEABLE_ANNOTATION_TYPES,
    annotation_default_style,
    dimension_annotation_properties,
)
from ....utils.image_show_mode import mode_to_flags
from ....visualization.core.geometry.takeoff_geometry import (
    MINIMUM_RENDERED_LINEAR_THICKNESS,
    compute_count_vertices,
    compute_line_angle,
    compute_takeoff_footprint_vertices,
    resolve_point_takeoff_shape,
)
from ....visualization.pdf import ost_pdf
from ....visualization.pdf.pdf_visible_origin import read_visible_box_origin
from ....visualization.pdf.pdfium_lock import pdfium_lock
from ....visualization.pdf.render_priority import RenderPriority
from ....visualization.pdf.renderers.annotation_item_renderer import (
    DIMENSION_FONT_SIZE_ADJUSTMENT,
    HighlightGraphicsItem,
    build_dimension_path,
    build_highlight_path,
    create_dimension_text_item,
)
from ....visualization.pdf.renderers.annotation_renderer import (
    HIGHLIGHT_OPACITY,
    calculate_dimension_geometry,
    create_cloud_path_points,
)
from .geometry_utils import (
    attachment_fits_area,
    closed_polygon_path,
    path_intersects_any,
    path_is_inside,
    point_to_segment_distance,
    polygon_is_valid,
    polyline_self_intersects,
    position_polygon_path,
    visible_area_anchor,
)
from .graphics_items import apply_page_transform
from .handle_style import apply_takeoff_handle_style
from .snap_index import (
    ENDPOINT,
    GRID,
    INTERSECTION,
    MIDPOINT,
    NONE,
    PERPENDICULAR,
    SnapIndex,
)

_ROTATION_QUARTER_TURN = 90
_ROTATION_HALF_TURN = 180
_ROTATION_THREE_QUARTER_TURN = 270
_ZERO_ROTATION_EPSILON = 1e-12
_COINCIDENT_POINT_TOLERANCE = 1e-9
_MIN_SEGMENT_POINTS = 2
_POINT_COORDINATE_COUNT = 2
_TWO_POINT_POSITION_LENGTH = 4
_MIN_AREA_POSITION_LENGTH = 6
_MIN_POLYGON_POINTS = 3
_ANNOTATION_CLOSE_SNAP_PX = 12.0
_POLYGON_CLOSE_SNAP_PX = 12
_MIN_LINE_LENGTH = 0.001
_SNAP_INDEX_PRECISION = 1e-6
_OUTLINE_EDGE_TOLERANCE = 1e-9


def _meets_placement_minimum(length: float, minimum: float) -> bool:
    return length >= minimum or math.isclose(length, minimum)


class PlanOutline:
    def __init__(self, coordinates: list[float]) -> None:
        self._points = [
            (coordinates[i], coordinates[i + 1])
            for i in range(0, len(coordinates) - 1, 2)
        ]
        self.path = closed_polygon_path(coordinates)

    @cached_property
    def _bounds(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self._points, strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    @cached_property
    def _inner_point(self) -> tuple[float, float] | None:
        return visible_area_anchor(self.path)

    def _edges(self) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        return list(itertools.pairwise([*self._points, self._points[0]]))

    def _has_on_edge(self, x: float, y: float) -> bool:
        return any(
            point_to_segment_distance(x, y, *start, *end) <= _OUTLINE_EDGE_TOLERANCE
            for start, end in self._edges()
        )

    def _encloses(self, x: float, y: float) -> bool:
        sides_to_the_right = sum(
            x < x1 + (x2 - x1) * (y - y1) / (y2 - y1)
            for (x1, y1), (x2, y2) in self._edges()
            if (y1 > y) != (y2 > y)
        )
        return sides_to_the_right % 2 == 1

    def covers(self, x: float, y: float) -> bool:
        return self._encloses(x, y) or self._has_on_edge(x, y)

    def surrounds(self, x: float, y: float) -> bool:
        return self._encloses(x, y) and not self._has_on_edge(x, y)

    def _edge_middles_between(self, other: "PlanOutline") -> Iterator[tuple]:
        for start, end in self._edges():
            edge = (*start, *end)
            stops = {start, end}
            for corner, next_corner in other._edges():
                crossing = _segment_line_crossing(edge, (*corner, *next_corner))
                if (
                    crossing is not None
                    and point_to_segment_distance(*crossing, *edge)
                    <= _OUTLINE_EDGE_TOLERANCE
                ):
                    stops.add(crossing)
            ordered = sorted(stops, key=partial(math.dist, start))
            for (x1, y1), (x2, y2) in itertools.pairwise(ordered):
                yield (x1 + x2) / 2.0, (y1 + y2) / 2.0

    def is_inside(self, other: "PlanOutline") -> bool:
        return all(other.covers(*point) for point in self._edge_middles_between(other))

    def _bounds_share_area_with(self, other: "PlanOutline") -> bool:
        left, top, right, bottom = self._bounds
        other_left, other_top, other_right, other_bottom = other._bounds
        return (
            left < other_right
            and other_left < right
            and top < other_bottom
            and other_top < bottom
        )

    def overlaps(self, other: "PlanOutline") -> bool:
        if not self._bounds_share_area_with(other):
            return False
        if any(
            outer.surrounds(*point)
            for inner, outer in ((self, other), (other, self))
            for point in inner._edge_middles_between(outer)
        ):
            return True
        return self._inner_point is not None and other.surrounds(*self._inner_point)


class _PastedShape(NamedTuple):
    outline: PlanOutline
    is_symbol: bool

    def collides_with(self, others: "Sequence[_PastedShape]") -> bool:
        return any(
            path_intersects_any(self.outline.path, [other.outline.path])
            if self.is_symbol or other.is_symbol
            else self.outline.overlaps(other.outline)
            for other in others
        )


class _BackoutHost:
    def __init__(
        self,
        cs,
        takeoffs: dict[str, Takeoff],
        conditions: dict[str, Condition],
        uid: str,
        exclude_uid: str | None = None,
    ) -> None:
        self._cs = cs
        self._takeoffs = takeoffs
        self._conditions = conditions
        self._uid = uid
        self._exclude_uid = exclude_uid

    def refuses(self, outline: PlanOutline) -> bool:
        if self._outline is None or not outline.is_inside(self._outline):
            return True
        symbols, backouts = self._children
        return path_intersects_any(outline.path, symbols) or any(
            outline.overlaps(backout) for backout in backouts
        )

    @cached_property
    def _outline(self) -> PlanOutline | None:
        host = self._takeoffs.get(self._uid)
        return None if host is None else self._outline_at(host.position)

    @cached_property
    def _children(self) -> tuple[list[QPainterPath], list[PlanOutline]]:
        symbols, backouts = [], []
        for child in self._takeoffs.values():
            condition = self._conditions.get(child.condition_uid)
            if (
                child.parent_uid != self._uid
                or child.uid == self._exclude_uid
                or condition is None
            ):
                continue
            position = self._cs.parse_position(child.position)
            if condition.is_attachment and len(position) == _POINT_COORDINATE_COUNT:
                corners = _point_takeoff_corners(child, condition)
                symbols.append(
                    position_polygon_path(
                        self._cs, [value for corner in corners for value in corner]
                    )
                )
            elif condition.is_area and (outline := self._outline_at(child.position)):
                backouts.append(outline)
        return symbols, backouts

    def _outline_at(self, position) -> PlanOutline | None:
        values = self._cs.parse_position(position)
        if len(values) < _MIN_AREA_POSITION_LENGTH:
            return None
        return PlanOutline(self._cs.transform_vertices_to_2d(values))


def _is_same_point(first: tuple[float, float], second: tuple[float, float]) -> bool:
    return math.dist(first, second) <= _COINCIDENT_POINT_TOLERANCE


def _outline_is_blocked(points: list[tuple[float, float]]) -> bool:
    return (
        polyline_self_intersects(points)
        or _runs_straight_back(points)
        or _touches_earlier_side(points)
    )


def _touches_earlier_side(points: list[tuple[float, float]]) -> bool:
    return _ends_on_earlier_side(points) or _runs_through_earlier_corner(points)


def _ends_on_earlier_side(points: list[tuple[float, float]]) -> bool:
    return any(
        point_to_segment_distance(*points[-1], *start, *corner)
        <= _OUTLINE_EDGE_TOLERANCE
        for start, corner in itertools.pairwise(points[:-2])
    )


def _runs_through_earlier_corner(points: list[tuple[float, float]]) -> bool:
    return any(
        point_to_segment_distance(*corner, *points[-2], *points[-1])
        <= _OUTLINE_EDGE_TOLERANCE
        for corner in points[:-3]
    )


def _runs_straight_back(points: list[tuple[float, float]]) -> bool:
    if len(points) < _MIN_POLYGON_POINTS:
        return False
    start, corner, end = points[-3:]
    return not _is_same_point(corner, end) and (
        point_to_segment_distance(*end, *start, *corner) <= _OUTLINE_EDGE_TOLERANCE
        or point_to_segment_distance(*start, *corner, *end) <= _OUTLINE_EDGE_TOLERANCE
    )


def _point_takeoff_corners(
    takeoff: Takeoff, condition: Condition
) -> list[tuple[float, float]]:
    shape_id, width, depth = resolve_point_takeoff_shape(condition)
    return compute_count_vertices(
        float(takeoff.position[0]),
        float(takeoff.position[1]),
        shape_id,
        width,
        depth,
        takeoff.rotation,
    )


def _point_on_segment_line(
    segment: tuple[float, float, float, float], x: float, y: float
) -> tuple[float, float]:
    x1, y1, x2, y2 = segment
    dx, dy = x2 - x1, y2 - y1
    part = ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)
    return x1 + part * dx, y1 + part * dy


def _segment_line_crossing(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> tuple[float, float] | None:
    x1, y1, x2, y2 = first
    x3, y3, x4, y4 = second
    dx, dy = x2 - x1, y2 - y1
    other_dx, other_dy = x4 - x3, y4 - y3
    denominator = dx * other_dy - dy * other_dx
    if not denominator:
        return None
    part = ((x3 - x1) * other_dy - (y3 - y1) * other_dx) / denominator
    return x1 + part * dx, y1 + part * dy


logger = logging.getLogger(__name__)
PDF_INTELLIGENCE_SOURCE_MAIN = "main"
PDF_INTELLIGENCE_SOURCE_OVERLAY = "overlay"
_RIGHT_ANGLE_ALIGNMENT_TOLERANCE = 1e-6
SNAP_MAX_PATH_ITEMS = 250000
_FORM_LEVEL_SEPARATOR = "."
_AREA_ANNOTATION_TYPES = frozenset({ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD})
_INK_ANNOTATION_TYPES = frozenset({ANNOTATION_TYPE_INK})
_POINT_ANNOTATION_TYPES = frozenset({ANNOTATION_TYPE_HOTLINK})
_DRAG_ANNOTATION_TYPES = (
    PLACEABLE_ANNOTATION_TYPES
    - _AREA_ANNOTATION_TYPES
    - _INK_ANNOTATION_TYPES
    - _POINT_ANNOTATION_TYPES
)
_REFUSED_COLOR = QColor(200, 0, 0)
_TEXT_SELECTION_OUTLINE_COLOR = QColor(128, 128, 128)


def _form_line_segments(renderer, page_index: int) -> list:
    extraction = renderer.extract_path_items(page_index, SNAP_MAX_PATH_ITEMS)
    return [
        (item.x1, item.y1, item.x2, item.y2)
        for item in extraction.items
        if not item.curve and _FORM_LEVEL_SEPARATOR in item.object_id
    ]


class PdfSnapSource(NamedTuple):
    cache_key: tuple
    layer: str
    file_path: str
    page_index: int
    fallback_width_pts: float
    fallback_height_pts: float
    overlay_rect: tuple
    overlay_rotation: float
    point_to_ost: float


def pdf_raw_point_to_page_point(
    x: float,
    y: float,
    raw_width_pts: float,
    raw_height_pts: float,
    intrinsic_rotation: int,
) -> tuple[float, float]:
    rotation = int(intrinsic_rotation or 0) % 360
    if rotation == _ROTATION_QUARTER_TURN:
        return y, x
    if rotation == _ROTATION_HALF_TURN:
        return raw_width_pts - x, y
    if rotation == _ROTATION_THREE_QUARTER_TURN:
        return raw_height_pts - y, raw_width_pts - x
    return x, raw_height_pts - y


def overlay_source_point_to_page_point(
    x: float,
    y: float,
    source_width_pts: float,
    source_height_pts: float,
    overlay_rect: tuple,
    total_rotation: float,
) -> tuple[float, float]:
    if source_width_pts <= 0.0 or source_height_pts <= 0.0:
        return x, y
    rect_x, rect_y, rect_w, rect_h = overlay_rect
    if rect_w <= 0.0 or rect_h <= 0.0:
        return x, y
    scale_x = rect_w / source_width_pts
    scale_y = rect_h / source_height_pts
    scaled_x = x * scale_x
    scaled_y = y * scale_y
    if abs(total_rotation) <= _ZERO_ROTATION_EPSILON:
        return rect_x + scaled_x, rect_y + scaled_y
    cos_a = math.cos(total_rotation)
    sin_a = math.sin(total_rotation)
    return (
        rect_x + scaled_x * cos_a - scaled_y * sin_a,
        rect_y + scaled_x * sin_a + scaled_y * cos_a,
    )


def extract_pdf_snap_segments(source: PdfSnapSource) -> list | None:
    renderer = ost_pdf.PDFRenderer()
    try:
        with pdfium_lock:
            if not renderer.open(source.file_path):
                logger.warning(
                    "Could not open PDF for snap vector extraction: %s",
                    source.file_path,
                )
                return None
            raw_segments = list(renderer.extract_path_segments(source.page_index))
            raw_segments.extend(_form_line_segments(renderer, source.page_index))
            page_info = renderer.page_info(source.page_index)
        origin_x, origin_y = read_visible_box_origin(
            source.file_path, source.page_index
        )
        overlay = source.layer == PDF_INTELLIGENCE_SOURCE_OVERLAY
        page_width_pts = 0.0
        page_height_pts = 0.0
        if page_info is not None:
            page_width_pts = float(page_info.effective_width_pts)
            page_height_pts = float(page_info.effective_height_pts)
        if not overlay:
            if page_width_pts <= 0.0:
                page_width_pts = source.fallback_width_pts
            if page_height_pts <= 0.0:
                page_height_pts = source.fallback_height_pts
        if page_width_pts <= 0.0 or page_height_pts <= 0.0:
            return []
        intrinsic_rotation = 0
        raw_width_pts = page_width_pts
        raw_height_pts = page_height_pts
        if page_info is not None:
            intrinsic_rotation = int(page_info.intrinsic_rotation or 0)
            if page_info.crop_width_pts and page_info.crop_height_pts:
                raw_width_pts = float(page_info.crop_width_pts)
                raw_height_pts = float(page_info.crop_height_pts)
            elif page_info.media_width_pts and page_info.media_height_pts:
                raw_width_pts = float(page_info.media_width_pts)
                raw_height_pts = float(page_info.media_height_pts)
        point_to_ost = source.point_to_ost
        overlay_rect = source.overlay_rect
        overlay_rotation = source.overlay_rotation
        segments = []
        for x1, y1, x2, y2 in raw_segments:
            px1, py1 = pdf_raw_point_to_page_point(
                float(x1) - origin_x,
                float(y1) - origin_y,
                raw_width_pts,
                raw_height_pts,
                intrinsic_rotation,
            )
            px2, py2 = pdf_raw_point_to_page_point(
                float(x2) - origin_x,
                float(y2) - origin_y,
                raw_width_pts,
                raw_height_pts,
                intrinsic_rotation,
            )
            if overlay:
                px1, py1 = overlay_source_point_to_page_point(
                    px1,
                    py1,
                    page_width_pts,
                    page_height_pts,
                    overlay_rect,
                    overlay_rotation,
                )
                px2, py2 = overlay_source_point_to_page_point(
                    px2,
                    py2,
                    page_width_pts,
                    page_height_pts,
                    overlay_rect,
                    overlay_rotation,
                )
            segments.append(
                (
                    px1 * point_to_ost,
                    py1 * point_to_ost,
                    px2 * point_to_ost,
                    py2 * point_to_ost,
                )
            )
    except Exception:
        logger.exception("Failed to extract PDF snap vectors")
        return None
    else:
        return segments
    finally:
        with pdfium_lock:
            renderer.close()


def build_pdf_snap_index(source: PdfSnapSource) -> tuple:
    segments = extract_pdf_snap_segments(source)
    index = SnapIndex()
    index.build(segments or [])
    return index, segments is not None


class AreaPlacementEndpoint(NamedTuple):
    final_x: float
    final_y: float
    right_angle_candidate_active: bool
    right_angle_indicator_active: bool


@dataclass(frozen=True)
class _PlacePreviewContext:
    cs: object
    condition: Condition
    qcolor: QColor
    preview_opacity: float
    pts: list
    ost_x: float
    ost_y: float
    cx: float
    cy: float
    snap_kind: object
    cursor: QtCore.QPoint
    page_transform: object


class PlacementModeMixin:
    _backout_orig_parent_item = None
    _takeoff_snap_segments: Sequence[tuple[float, float, float, float]] = ()

    def _snap_angle(
        self, origin_x: float, origin_y: float, target_x: float, target_y: float
    ) -> tuple[float, float]:
        snap_angle_deg = (
            self._mouse_pressed_snap_angle
            if QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
            else self._mouse_unpressed_snap_angle
        )
        if snap_angle_deg <= 0:
            return target_x, target_y
        dx = target_x - origin_x
        dy = target_y - origin_y
        length = math.hypot(dx, dy)
        if length < _COINCIDENT_POINT_TOLERANCE:
            return target_x, target_y
        angle = math.atan2(dy, dx)
        snap_angle_rad = math.radians(snap_angle_deg)
        snapped = round(angle / snap_angle_rad) * snap_angle_rad
        return origin_x + length * math.cos(snapped), origin_y + length * math.sin(
            snapped
        )

    def _right_angle_target_from_first_point(
        self, target_x: float, target_y: float
    ) -> tuple[float, float, bool]:
        if not self._snap_to_right_angle_enabled or not self._place_points:
            return target_x, target_y, False
        first_x, first_y = self._place_points[0]
        target_vp = self.mapFromScene(self._ost_to_scene_pos(target_x, target_y))
        beside_vp = self.mapFromScene(self._ost_to_scene_pos(first_x, target_y))
        level_vp = self.mapFromScene(self._ost_to_scene_pos(target_x, first_y))
        threshold_px = float(self._snap_to_right_angle_threshold_px)
        if threshold_px <= 0.0:
            return target_x, target_y, False
        snap_x = (
            math.hypot(beside_vp.x() - target_vp.x(), beside_vp.y() - target_vp.y())
            <= threshold_px
        )
        snap_y = (
            math.hypot(level_vp.x() - target_vp.x(), level_vp.y() - target_vp.y())
            <= threshold_px
        )
        if snap_x:
            target_x = first_x
        if snap_y:
            target_y = first_y
        return target_x, target_y, snap_x or snap_y

    def _is_right_angle_aligned_to_first_point(
        self, target_x: float, target_y: float
    ) -> bool:
        if not self._place_points:
            return False
        first_x, first_y = self._place_points[0]
        return (
            abs(target_x - first_x) <= _RIGHT_ANGLE_ALIGNMENT_TOLERANCE
            or abs(target_y - first_y) <= _RIGHT_ANGLE_ALIGNMENT_TOLERANCE
        )

    def _side_end_on_first_corner_line(
        self,
        origin: tuple[float, float],
        candidate: tuple[float, float],
        turned: tuple[float, float],
    ) -> tuple[float, float]:
        if turned == candidate:
            return turned
        first_x, first_y = self._place_points[0]
        origin_x, origin_y = origin
        dx = turned[0] - origin_x
        dy = turned[1] - origin_y
        meetings = []
        if candidate[0] == first_x and abs(dx) > _COINCIDENT_POINT_TOLERANCE:
            step = (first_x - origin_x) / dx
            if step > _COINCIDENT_POINT_TOLERANCE:
                meetings.append((first_x, origin_y + dy * step))
        if candidate[1] == first_y and abs(dy) > _COINCIDENT_POINT_TOLERANCE:
            step = (first_y - origin_y) / dy
            if step > _COINCIDENT_POINT_TOLERANCE:
                meetings.append((origin_x + dx * step, first_y))
        if not meetings:
            return turned
        nearest = min(meetings, key=lambda meeting: math.dist(meeting, candidate))
        reach = self._screen_px_to_ost_radius(self._snap_to_right_angle_threshold_px)
        if math.dist(nearest, candidate) > math.dist(turned, candidate) + reach:
            return turned
        return nearest

    def _area_final_endpoint_for_placement(
        self,
        origin_x: float,
        origin_y: float,
        target_x: float,
        target_y: float,
        snap_kind: int,
    ) -> AreaPlacementEndpoint:
        right_x, right_y, right_angle_candidate_active = (
            self._right_angle_target_from_first_point(target_x, target_y)
        )
        candidate_x, candidate_y = target_x, target_y
        if right_angle_candidate_active:
            candidate_x, candidate_y = right_x, right_y
        final_x, final_y = self._snap_angle(
            origin_x, origin_y, candidate_x, candidate_y
        )
        if right_angle_candidate_active:
            final_x, final_y = self._side_end_on_first_corner_line(
                (origin_x, origin_y), (candidate_x, candidate_y), (final_x, final_y)
            )
        right_angle_indicator_active = (
            right_angle_candidate_active
            and self._is_right_angle_aligned_to_first_point(final_x, final_y)
        )
        if not right_angle_indicator_active:
            final_x, final_y = self._snap_angle_for_placement(
                origin_x, origin_y, candidate_x, candidate_y, snap_kind
            )
        return AreaPlacementEndpoint(
            final_x=final_x,
            final_y=final_y,
            right_angle_candidate_active=right_angle_candidate_active,
            right_angle_indicator_active=right_angle_indicator_active,
        )

    def _rectangle_position_from_corners(
        self, x1: float, y1: float, x2: float, y2: float
    ) -> list[float]:
        return [x1, y1, x2, y1, x2, y2, x1, y2]

    def _points_from_position(self, position: list[float]) -> list[tuple[float, float]]:
        return [(position[i], position[i + 1]) for i in range(0, len(position) - 1, 2)]

    def _snap_angle_for_placement(
        self,
        origin_x: float,
        origin_y: float,
        target_x: float,
        target_y: float,
        snap_kind: int,
    ) -> tuple[float, float]:
        snapped_x, snapped_y = self._snap_angle(origin_x, origin_y, target_x, target_y)
        if snap_kind != GRID:
            return snapped_x, snapped_y
        return self._snap_placement_distance(
            origin_x,
            origin_y,
            snapped_x,
            snapped_y,
        )

    def _snap_placement_distance(
        self,
        origin_x: float,
        origin_y: float,
        target_x: float,
        target_y: float,
    ) -> tuple[float, float]:
        snap_increment = float(self._snap_increments or 0.0)
        if snap_increment <= 0.0:
            return target_x, target_y
        dx = target_x - origin_x
        dy = target_y - origin_y
        length = math.hypot(dx, dy)
        if length < _COINCIDENT_POINT_TOLERANCE:
            return target_x, target_y
        snapped_length = round(length / snap_increment) * snap_increment
        if snapped_length <= 0.0:
            return origin_x, origin_y
        scale = snapped_length / length
        return origin_x + dx * scale, origin_y + dy * scale

    def _invalidate_snap_index(self) -> None:
        self._takeoff_snap_index_dirty = True
        self._pdf_snap_index_dirty = True

    def _pdf_snap_available_for_current_page(self) -> bool:
        page = self._current_page
        return bool(
            page is not None
            and self._current_bid_page_uid == page.uid
            and self._load_geometry_ready
        )

    def _pdf_intelligence_source(self):
        page = self._current_page
        if not page or not page.layer_visible:
            return None
        _, show_overlay = mode_to_flags(page.image_show_mode)
        overlay_enabled = (
            show_overlay
            and bool(page.overlay_image_path)
            and is_pdf_suffix(page.overlay_image_path)
        )
        if overlay_enabled:
            return (PDF_INTELLIGENCE_SOURCE_OVERLAY, page.overlay_image_path, 0)
        if page.image_path and is_pdf_suffix(page.image_path):
            return (
                PDF_INTELLIGENCE_SOURCE_MAIN,
                page.image_path,
                int(page.page_index or 0),
            )
        return None

    def _pdf_snap_cache_key(self):
        source = self._pdf_intelligence_source()
        if source is None:
            return None
        layer, file_path, page_index = source
        try:
            image_mtime = os.path.getmtime(file_path)
        except OSError:
            image_mtime = None
        ratio = self._scene_builder.get_coordinate_system().scale_ratio
        page = self._current_page
        overlay_units = (
            page.overlay_units_per_sheet_inch
            if layer == PDF_INTELLIGENCE_SOURCE_OVERLAY
            else None
        )
        return (
            page.uid,
            layer,
            file_path,
            image_mtime,
            page_index,
            float(self._pdf_width_pts or page.width_pts or 0.0),
            float(self._pdf_height_pts or page.height_pts or 0.0),
            page.overlay_rect,
            float(page.overlay_rotation),
            float(page.deskew_rotation_overlay),
            overlay_units,
            float(ratio),
        )

    def _pdf_raw_point_to_page_point(
        self,
        x: float,
        y: float,
        raw_width_pts: float,
        raw_height_pts: float,
        intrinsic_rotation: int,
    ) -> tuple[float, float]:
        return pdf_raw_point_to_page_point(
            x, y, raw_width_pts, raw_height_pts, intrinsic_rotation
        )

    def _pdf_intelligence_point_to_page_point(
        self,
        source_layer: str,
        x: float,
        y: float,
        source_width_pts: float,
        source_height_pts: float,
    ) -> tuple[float, float]:
        if source_layer != PDF_INTELLIGENCE_SOURCE_OVERLAY:
            return x, y
        page = self._current_page
        if page is None:
            return x, y
        if source_width_pts <= 0.0 or source_height_pts <= 0.0:
            return x, y
        return overlay_source_point_to_page_point(
            x,
            y,
            source_width_pts,
            source_height_pts,
            page.overlay_frame(
                (self._pdf_width_pts, self._pdf_height_pts)
            ).overlay_rect_page_points(),
            float(page.overlay_rotation + page.deskew_rotation_overlay),
        )

    def _build_takeoff_snap_segments(self) -> list:
        segments = []

        def add_polygon_segments(points: list[tuple[float, float]]) -> None:
            if len(points) < _MIN_SEGMENT_POINTS:
                return
            for i in range(len(points)):
                x1, y1 = points[i]
                x2, y2 = points[(i + 1) % len(points)]
                if math.hypot(x2 - x1, y2 - y1) < _COINCIDENT_POINT_TOLERANCE:
                    continue
                segments.append((float(x1), float(y1), float(x2), float(y2)))

        def add_linear_border_segments(
            x1: float,
            y1: float,
            x2: float,
            y2: float,
            thickness_ost: float,
        ) -> None:
            dx = x2 - x1
            dy = y2 - y1
            length = math.hypot(dx, dy)
            if length < _COINCIDENT_POINT_TOLERANCE:
                return
            half_thickness = float(thickness_ost) / 2.0
            if half_thickness <= 0.0:
                segments.append((x1, y1, x2, y2))
                return
            nx = -dy / length
            ny = dx / length
            ox = nx * half_thickness
            oy = ny * half_thickness
            segments.append((x1 + ox, y1 + oy, x2 + ox, y2 + oy))
            segments.append((x1 - ox, y1 - oy, x2 - ox, y2 - oy))

        def add_count_border_segments(takeoff, condition) -> None:
            if len(takeoff.position) < _POINT_COORDINATE_COUNT:
                return
            add_polygon_segments(_point_takeoff_corners(takeoff, condition))

        for takeoff in self._current_takeoffs.values():
            condition = self._current_conditions.get(takeoff.condition_uid)
            if not condition or not condition.layer_visible:
                continue
            pos = takeoff.position
            if condition.condition_type == Condition.TYPE_LINEAR:
                if condition.is_curved_segment or len(pos) < _TWO_POINT_POSITION_LENGTH:
                    continue
                thickness_ost = float(condition.thickness or 1.0)
                usable_len = len(pos) - (len(pos) % 2)
                for i in range(0, usable_len - 2, 2):
                    add_linear_border_segments(
                        float(pos[i]),
                        float(pos[i + 1]),
                        float(pos[i + 2]),
                        float(pos[i + 3]),
                        thickness_ost,
                    )
            elif condition.condition_type == Condition.TYPE_AREA:
                if len(pos) < _MIN_AREA_POSITION_LENGTH:
                    continue
                usable_len = len(pos) - (len(pos) % 2)
                points = [
                    (float(pos[i]), float(pos[i + 1])) for i in range(0, usable_len, 2)
                ]
                add_polygon_segments(points)
            elif condition.condition_type in (
                Condition.TYPE_COUNT,
                Condition.TYPE_ATTACHMENT,
            ):
                add_count_border_segments(takeoff, condition)
        return segments

    def _pdf_snap_source(self) -> PdfSnapSource | None:
        cache_key = self._pdf_snap_cache_key()
        if cache_key is None:
            return None
        page = self._current_page
        layer, file_path, page_index = self._pdf_intelligence_source()
        overlay_rect = (0.0, 0.0, 0.0, 0.0)
        overlay_rotation = 0.0
        if layer == PDF_INTELLIGENCE_SOURCE_OVERLAY:
            overlay_rect = page.overlay_frame(
                (self._pdf_width_pts, self._pdf_height_pts)
            ).overlay_rect_page_points()
            overlay_rotation = float(
                page.overlay_rotation + page.deskew_rotation_overlay
            )
        ratio = self._scene_builder.get_coordinate_system().scale_ratio
        return PdfSnapSource(
            cache_key=cache_key,
            layer=layer,
            file_path=file_path,
            page_index=page_index,
            fallback_width_pts=float(self._pdf_width_pts or page.width_pts or 0.0),
            fallback_height_pts=float(self._pdf_height_pts or page.height_pts or 0.0),
            overlay_rect=overlay_rect,
            overlay_rotation=overlay_rotation,
            point_to_ost=ratio / 72.0,
        )

    def _ensure_takeoff_snap_index(self) -> SnapIndex:
        if self._takeoff_snap_index is None:
            self._takeoff_snap_index = SnapIndex()
        if self._takeoff_snap_index_dirty:
            self._takeoff_snap_segments = self._build_takeoff_snap_segments()
            self._takeoff_snap_index.build(self._takeoff_snap_segments)
            self._takeoff_snap_index_dirty = False
        return self._takeoff_snap_index

    def _ensure_pdf_snap_index(self) -> SnapIndex:
        if self._pdf_snap_index is None:
            self._pdf_snap_index = SnapIndex()
        if not (
            self._pdf_snap_index_dirty and self._pdf_snap_available_for_current_page()
        ):
            return self._pdf_snap_index
        self._pdf_snap_index_dirty = False
        source = self._pdf_snap_source()
        cache_key = None if source is None else source.cache_key
        if cache_key is not None and cache_key == self._pdf_snap_request_key:
            return self._pdf_snap_index
        self._cancel_pdf_snap_request()
        if cache_key != self._pdf_snap_index_key:
            self._pdf_snap_index = SnapIndex()
            self._pdf_snap_index_key = None
        elif cache_key is None or self._pdf_snap_index_complete:
            return self._pdf_snap_index
        if source is not None:
            self._request_pdf_snap_index(source)
        return self._pdf_snap_index

    def _request_pdf_snap_index(self, source: PdfSnapSource) -> None:
        weak_self = weakref.ref(self)
        cache_key = source.cache_key

        def on_ready(result) -> None:
            view = weak_self()
            if view is not None:
                view._on_pdf_snap_index_ready(cache_key, result)

        self._pdf_snap_request_key = cache_key
        self._pdf_snap_request_id = None
        request_id = self._rendering_service.run_job_async(
            partial(build_pdf_snap_index, source),
            on_ready,
            priority=RenderPriority.PDF_TEXT,
        )
        if self._pdf_snap_request_key == cache_key:
            self._pdf_snap_request_id = request_id

    def _on_pdf_snap_index_ready(self, cache_key, result) -> None:
        if cache_key != self._pdf_snap_request_key:
            return
        self._pdf_snap_request_key = None
        self._pdf_snap_request_id = None
        index, complete = (None, False)
        if result.success and result.image is not None:
            index, complete = result.image
        self._pdf_snap_index = index if index is not None else SnapIndex()
        self._pdf_snap_index_key = cache_key
        self._pdf_snap_index_complete = complete

    def _cancel_pdf_snap_request(self) -> None:
        request_id = self._pdf_snap_request_id
        self._pdf_snap_request_id = None
        self._pdf_snap_request_key = None
        if request_id is not None and self._rendering_service is not None:
            self._rendering_service.cancel_request(request_id)

    def _request_place_preview_repaint(self) -> None:
        viewport = self.viewport()
        if viewport is not None:
            viewport.update()

    def refresh_place_preview_after_view_change(self) -> None:
        if self._last_mouse_vp_pos is not None and self._place_preview_items:
            if self._cursor_mode == CURSOR_MODE_ANNOTATION_PLACE:
                self.update_annotation_place_preview(
                    self.mapToScene(self._last_mouse_vp_pos)
                )
            else:
                self.update_place_preview(self.mapToScene(self._last_mouse_vp_pos))
        self._request_place_preview_repaint()

    def _should_update_place_preview(self, cond_type: int) -> bool:
        if cond_type in (
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
            Condition.TYPE_ATTACHMENT,
        ):
            return True
        if cond_type == Condition.TYPE_LINEAR:
            return self._place_linear_dragging or not self._place_points
        return False

    def _screen_px_to_ost_radius(self, threshold_px: float) -> float:
        origin = self.mapToScene(QtCore.QPoint(0, 0))
        offset = self.mapToScene(QtCore.QPoint(int(threshold_px), 0))
        ost_origin = self._scene_pos_to_ost(origin)
        ost_offset = self._scene_pos_to_ost(offset)
        return math.hypot(
            ost_offset.x() - ost_origin.x(),
            ost_offset.y() - ost_origin.y(),
        )

    def _query_takeoff_snap(
        self, ost_x: float, ost_y: float, threshold_px: int
    ) -> tuple | None:
        if not self._snap_to_takeoffs_enabled or threshold_px <= 0:
            return None
        hit = self._ensure_takeoff_snap_index().query(
            float(ost_x),
            float(ost_y),
            float(self._screen_px_to_ost_radius(float(threshold_px))),
            True,
        )
        return None if hit is None else self._exact_takeoff_snap(*hit)

    def _exact_takeoff_snap(
        self, x: float, y: float, kind: int, segment_index: int
    ) -> tuple[float, float, int, int]:
        hit = (x, y, kind, segment_index)
        if segment_index >= len(self._takeoff_snap_segments):
            return hit
        segment = self._takeoff_snap_segments[segment_index]
        precision = _SNAP_INDEX_PRECISION * max(1.0, *map(abs, segment))
        x1, y1, x2, y2 = segment
        if kind == ENDPOINT:
            points = [(x1, y1), (x2, y2)]
        elif kind == MIDPOINT:
            points = [((x1 + x2) / 2.0, (y1 + y2) / 2.0)]
        elif kind == INTERSECTION:
            points = self._takeoff_segment_crossings(segment, x, y, precision)
        else:
            points = [_point_on_segment_line(segment, x, y)]
        exact = min(points, key=partial(math.dist, (x, y)), default=(x, y))
        if math.dist((x, y), exact) > precision:
            return hit
        return (*exact, kind, segment_index)

    def _takeoff_segment_crossings(
        self,
        segment: tuple[float, float, float, float],
        x: float,
        y: float,
        radius: float,
    ) -> list[tuple[float, float]]:
        crossings = (
            _segment_line_crossing(segment, self._takeoff_snap_segments[index])
            for index in self._takeoff_snap_index.candidates(x, y, radius)
        )
        return [crossing for crossing in crossings if crossing is not None]

    def _query_pdf_line_snap(
        self, ost_x: float, ost_y: float, threshold_px: int
    ) -> tuple | None:
        if (
            not self._snap_to_pdf_lines_enabled
            or threshold_px <= 0
            or not self._pdf_snap_available_for_current_page()
        ):
            return None
        return self._ensure_pdf_snap_index().query(
            float(ost_x),
            float(ost_y),
            float(self._screen_px_to_ost_radius(float(threshold_px))),
            True,
        )

    def _grid_snap_from_cursor(
        self, cursor_scene: QtCore.QPointF, cursor_ost: QtCore.QPointF
    ) -> tuple[float, float] | None:
        threshold_px = int(self._snap_to_grid_threshold_px)
        if (
            not self._snap_to_grid_enabled
            or threshold_px <= 0
            or self._snap_increments <= 0
        ):
            return None
        ost_x = self.snap_ost(cursor_ost.x())
        ost_y = self.snap_ost(cursor_ost.y())
        snapped_scene = self._ost_to_scene_pos(ost_x, ost_y)
        cursor_vp = self.mapFromScene(cursor_scene)
        snapped_vp = self.mapFromScene(snapped_scene)
        dist_px = math.hypot(
            snapped_vp.x() - cursor_vp.x(),
            snapped_vp.y() - cursor_vp.y(),
        )
        if dist_px > threshold_px:
            return None
        return ost_x, ost_y

    def _placement_snap_from_scene(self, cursor_scene: QtCore.QPointF):
        cs = self._scene_builder.get_coordinate_system()
        ost_factor = cs.scale_ratio / (72.0 * cs.view_scale)
        inv_factor = 1.0 / ost_factor
        cursor_ost = self._scene_pos_to_ost(cursor_scene)
        hit = self._query_takeoff_snap(
            float(cursor_ost.x()),
            float(cursor_ost.y()),
            int(self._snap_to_takeoffs_threshold_px),
        )
        if hit is None:
            hit = self._query_pdf_line_snap(
                float(cursor_ost.x()),
                float(cursor_ost.y()),
                int(self._snap_to_pdf_lines_threshold_px),
            )
        if hit is not None:
            ost_x, ost_y, kind, _segment_index = hit
            return (
                float(ost_x),
                float(ost_y),
                float(ost_x) * inv_factor,
                float(ost_y) * inv_factor,
                int(kind),
            )
        grid_snap = self._grid_snap_from_cursor(cursor_scene, cursor_ost)
        if grid_snap is not None:
            ost_x, ost_y = grid_snap
            return ost_x, ost_y, ost_x * inv_factor, ost_y * inv_factor, GRID
        ost_x = float(cursor_ost.x())
        ost_y = float(cursor_ost.y())
        return ost_x, ost_y, ost_x * inv_factor, ost_y * inv_factor, NONE

    def _is_line_snap(self, snap_kind: int) -> bool:
        return snap_kind in (ENDPOINT, INTERSECTION, MIDPOINT, PERPENDICULAR)

    def _add_place_handle(self, x: float, y: float, half: float = 4.0) -> None:
        marker = QGraphicsRectItem(-half, -half, half * 2, half * 2)
        background_color = self._current_handle_background_color()
        apply_takeoff_handle_style(marker, background_color)
        marker.setZValue(15)
        marker.setPos(self._pt_to_scene(x, y))
        marker.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self._scene.addItem(marker)
        self._place_preview_items.append(marker)

    def _add_snap_cursor_marker(self, x: float, y: float, snap_kind: int) -> None:
        if self._is_line_snap(snap_kind):
            self._add_place_handle(x, y)

    def _add_preview_item(self, item, page_transform=None, target_list=None) -> None:
        if page_transform is not None:
            apply_page_transform(item, page_transform)
        self._scene.addItem(item)
        (target_list if target_list is not None else self._place_preview_items).append(
            item
        )

    def _add_dashed_path_preview(
        self,
        path: QPainterPath,
        color: QColor,
        z_value: float,
        page_transform=None,
        target_list=None,
        pen_width: float = 1.0,
    ) -> None:
        dash_pen = QPen(color)
        dash_pen.setWidthF(pen_width)
        dash_pen.setStyle(Qt.PenStyle.DashLine)
        dash_pen.setCosmetic(True)
        item = QGraphicsPathItem()
        item.setPath(path)
        item.setPen(dash_pen)
        item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        item.setZValue(z_value)
        self._add_preview_item(item, page_transform, target_list)

    def clear_place_preview(self) -> None:
        if not self._place_preview_items and not self._backout_orig_parent_path:
            self._place_flashing = False
            return
        self._place_flashing = False
        if self._backout_orig_parent_path:
            parent_item = self._backout_parent_path_item()
            if (
                parent_item is not None
                and parent_item is self._backout_orig_parent_item
            ):
                parent_item.setPath(self._backout_orig_parent_path)
            self._backout_orig_parent_path = None
            self._backout_orig_parent_item = None
        for item in self._place_preview_items:
            with contextlib.suppress(TypeError, RuntimeError):
                self._scene.removeItem(item)
        self._place_preview_items.clear()

    def _enter_annotation_place_mode(self, annotation_type: str) -> bool:
        if annotation_type not in PLACEABLE_ANNOTATION_TYPES:
            return False
        self.clear_place_preview()
        if self._annotation_place_type in _AREA_ANNOTATION_TYPES:
            self._set_area_placement_in_progress(False)
        if annotation_type not in _POINT_ANNOTATION_TYPES:
            self._point_annotation_release_pending = False
        self._annotation_place_type = annotation_type
        self._annotation_place_points = []
        self._annotation_place_dragging = False
        self._annotation_area_rect_dragging = False
        return True

    def _exit_annotation_place_mode(self) -> None:
        self.clear_place_preview()
        if self._annotation_place_type in _AREA_ANNOTATION_TYPES:
            self._set_area_placement_in_progress(False)
        self._point_annotation_release_pending = False
        self._annotation_place_type = None
        self._annotation_place_points = []
        self._annotation_place_dragging = False
        self._annotation_area_rect_dragging = False

    def _drag_annotation_placement_position(
        self, cursor_scene: QtCore.QPointF
    ) -> tuple[list, int]:
        ost_x, ost_y, _cx, _cy, snap_kind = self._placement_snap_from_scene(
            cursor_scene
        )
        x1, y1 = self._annotation_place_points[0]
        if self._annotation_place_type in (
            ANNOTATION_TYPE_DIMENSION,
            ANNOTATION_TYPE_LINE,
            ANNOTATION_TYPE_ARROW,
        ):
            x2, y2 = self._snap_angle_for_placement(x1, y1, ost_x, ost_y, snap_kind)
        else:
            x2, y2 = ost_x, ost_y
        return [x1, y1, x2, y2], snap_kind

    def _text_position_from_drag_corners(self, position: list) -> list:
        x1, y1, x2, y2 = position[:4]
        return [
            (x1 + x2) / 2.0,
            (y1 + y2) / 2.0,
            abs(x2 - x1),
            abs(y2 - y1),
        ]

    def _annotation_preview_style(self) -> tuple[QColor, float]:
        color_hex, width = annotation_default_style(self._annotation_place_type)
        return QColor(color_hex), width

    def _add_linear_annotation_preview(
        self,
        annotation_type: str,
        position: list,
        color: QColor,
        width: float,
        page_transform,
    ) -> None:
        cs = self._scene_builder.get_coordinate_system()
        tx = cs.transform_vertices_to_2d(position)
        if len(tx) < _TWO_POINT_POSITION_LENGTH:
            return
        x1, y1, x2, y2 = tx[:4]
        path = QPainterPath()
        path.moveTo(x1, y1)
        path.lineTo(x2, y2)
        if annotation_type == ANNOTATION_TYPE_ARROW:
            arrow_size = max(width * 20.0, 24.0)
            angle = math.atan2(y2 - y1, x2 - x1)
            arrow_angle = math.radians(30.0)
            left_x = x2 - arrow_size * math.cos(angle - arrow_angle)
            left_y = y2 - arrow_size * math.sin(angle - arrow_angle)
            right_x = x2 - arrow_size * math.cos(angle + arrow_angle)
            right_y = y2 - arrow_size * math.sin(angle + arrow_angle)
            path.moveTo(left_x, left_y)
            path.lineTo(x2, y2)
            path.lineTo(right_x, right_y)
        self._add_annotation_path_preview(path, color, width, page_transform)

    def _add_box_annotation_preview(
        self,
        annotation_type: str,
        position: list,
        color: QColor,
        width: float,
        page_transform,
    ) -> None:
        cs = self._scene_builder.get_coordinate_system()
        tx = cs.transform_vertices_to_2d(position)
        if len(tx) < _TWO_POINT_POSITION_LENGTH:
            return
        x1, y1, x2, y2 = tx[:4]
        rect = QtCore.QRectF(
            min(x1, x2),
            min(y1, y2),
            abs(x2 - x1),
            abs(y2 - y1),
        )
        path = QPainterPath()
        if annotation_type == ANNOTATION_TYPE_OVAL:
            path.addEllipse(rect)
        else:
            path.addRect(rect)
        if annotation_type == ANNOTATION_TYPE_TEXT:
            self._add_dashed_path_preview(
                path,
                _TEXT_SELECTION_OUTLINE_COLOR,
                ANNOTATION_BODY_Z,
                page_transform,
                pen_width=2.0,
            )
            return
        if annotation_type == ANNOTATION_TYPE_NAMED_VIEW:
            self._add_annotation_path_preview(
                path,
                color,
                2.0,
                page_transform,
            )
            return
        if annotation_type == ANNOTATION_TYPE_HIGHLIGHT:
            highlight_path = build_highlight_path(
                [(rect.left(), rect.top()), (rect.right(), rect.bottom())]
            )
            item = HighlightGraphicsItem(highlight_path)
            highlight_color = QColor(color)
            highlight_color.setAlphaF(HIGHLIGHT_OPACITY)
            item.setPen(QPen(Qt.PenStyle.NoPen))
            item.setBrush(QBrush(highlight_color))
            item.setZValue(PAPER_HIGHLIGHT_Z)
            self._add_preview_item(item, page_transform)
            return
        self._add_annotation_path_preview(path, color, width, page_transform)

    def _add_area_annotation_preview(
        self,
        annotation_type: str,
        points: list[tuple[float, float]],
        color: QColor,
        width: float,
        page_transform,
    ) -> None:
        if len(points) < _MIN_SEGMENT_POINTS:
            return
        cs = self._scene_builder.get_coordinate_system()
        flat_ost = [v for point in points for v in point]
        flat_scene = cs.transform_vertices_to_2d(flat_ost)
        scene_points = [
            (flat_scene[i], flat_scene[i + 1]) for i in range(0, len(flat_scene) - 1, 2)
        ]
        if len(scene_points) < _MIN_SEGMENT_POINTS:
            return
        path = QPainterPath()
        if (
            annotation_type == ANNOTATION_TYPE_CLOUD
            and len(scene_points) >= _MIN_POLYGON_POINTS
        ):
            segments = create_cloud_path_points(scene_points)
            for idx, (_start, cp1, cp2, end) in enumerate(segments):
                if idx == 0:
                    path.moveTo(scene_points[0][0], scene_points[0][1])
                path.cubicTo(cp1[0], cp1[1], cp2[0], cp2[1], end[0], end[1])
            path.closeSubpath()
        else:
            path.moveTo(scene_points[0][0], scene_points[0][1])
            for x, y in scene_points[1:]:
                path.lineTo(x, y)
            if len(scene_points) >= _MIN_POLYGON_POINTS:
                path.closeSubpath()
        self._add_annotation_path_preview(path, color, width, page_transform)
        for hx, hy in scene_points:
            self._add_place_handle(hx, hy)

    def _add_ink_annotation_preview(
        self,
        points: list[tuple[float, float]],
        color: QColor,
        width: float,
        page_transform,
    ) -> None:
        if len(points) < _MIN_SEGMENT_POINTS:
            return
        cs = self._scene_builder.get_coordinate_system()
        flat_ost = [v for point in points for v in point]
        flat_scene = cs.transform_vertices_to_2d(flat_ost)
        if len(flat_scene) < _TWO_POINT_POSITION_LENGTH:
            return
        path = QPainterPath()
        path.moveTo(flat_scene[0], flat_scene[1])
        for i in range(2, len(flat_scene) - 1, 2):
            path.lineTo(flat_scene[i], flat_scene[i + 1])
        self._add_annotation_path_preview(path, color, width, page_transform)

    def _add_annotation_path_preview(
        self, path: QPainterPath, color: QColor, width: float, page_transform
    ) -> None:
        if path.isEmpty():
            return
        item = QGraphicsPathItem()
        item.setPath(path)
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setCosmetic(True)
        item.setPen(pen)
        item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        item.setZValue(ANNOTATION_BODY_Z)
        self._add_preview_item(item, page_transform)

    def update_annotation_place_preview(self, cursor_scene: QtCore.QPointF) -> None:
        if self._place_flashing:
            return
        self.clear_place_preview()
        if self._annotation_place_type not in PLACEABLE_ANNOTATION_TYPES:
            return
        if not self._annotation_place_points:
            _ost_x, _ost_y, cx, cy, snap_kind = self._placement_snap_from_scene(
                cursor_scene
            )
            self._add_snap_cursor_marker(cx, cy, snap_kind)
            self._request_place_preview_repaint()
            return
        page_transform = self._current_page_transform()
        annotation_type = self._annotation_place_type
        if annotation_type in _DRAG_ANNOTATION_TYPES:
            position, _snap_kind = self._drag_annotation_placement_position(
                cursor_scene
            )
            if (
                math.hypot(position[2] - position[0], position[3] - position[1])
                <= _COINCIDENT_POINT_TOLERANCE
            ):
                return
            if annotation_type == ANNOTATION_TYPE_DIMENSION:
                color_hex, width = annotation_default_style(ANNOTATION_TYPE_DIMENSION)
                annotation = BidAnnotation(
                    uid="__dimension_preview__",
                    annotation_type=ANNOTATION_TYPE_DIMENSION,
                    page_uid=self._current_bid_page_uid or "",
                    position=position,
                    color=color_hex,
                    width=width,
                    properties=dimension_annotation_properties(),
                )
                cs = self._scene_builder.get_coordinate_system()
                dimension = calculate_dimension_geometry(
                    annotation, position, cs.transform_vertices_to_2d
                )
                if not dimension:
                    return
                path = build_dimension_path(dimension, cs)
                self._add_annotation_path_preview(
                    path, QColor(annotation.color), annotation.width, page_transform
                )
                text_item = create_dimension_text_item(
                    dimension,
                    annotation.color,
                    cs,
                    DIMENSION_FONT_SIZE_ADJUSTMENT,
                )
                if text_item is not None:
                    text_item.setZValue(DIMENSION_LABEL_Z)
                    self._add_preview_item(text_item, page_transform)
            elif annotation_type in (ANNOTATION_TYPE_LINE, ANNOTATION_TYPE_ARROW):
                color, width = self._annotation_preview_style()
                self._add_linear_annotation_preview(
                    annotation_type, position, color, width, page_transform
                )
            else:
                color, width = self._annotation_preview_style()
                self._add_box_annotation_preview(
                    annotation_type, position, color, width, page_transform
                )
        elif annotation_type in _INK_ANNOTATION_TYPES:
            color, width = self._annotation_preview_style()
            self._append_ink_annotation_point(cursor_scene)
            self._add_ink_annotation_preview(
                self._annotation_place_points, color, width, page_transform
            )
        else:
            color, width = self._annotation_preview_style()
            ost_x, ost_y, _cx, _cy, snap_kind = self._placement_snap_from_scene(
                cursor_scene
            )
            if self._annotation_area_rect_dragging:
                x1, y1 = self._annotation_place_points[0]
                position = self._rectangle_position_from_corners(x1, y1, ost_x, ost_y)
                points = self._points_from_position(position)
                self._add_area_annotation_preview(
                    annotation_type, points, color, width, page_transform
                )
                self._request_place_preview_repaint()
                return
            last_x, last_y = self._annotation_place_points[-1]
            end_x, end_y = self._snap_angle_for_placement(
                last_x, last_y, ost_x, ost_y, snap_kind
            )
            points = [*self._annotation_place_points, (end_x, end_y)]
            self._add_area_annotation_preview(
                annotation_type, points, color, width, page_transform
            )
        self._request_place_preview_repaint()

    def handle_annotation_place_press(self, event) -> bool:
        if self._annotation_place_type not in PLACEABLE_ANNOTATION_TYPES:
            return False
        if self._place_flashing:
            event.accept()
            return True
        scene_pos = self.mapToScene(event.position().toPoint())
        if self._annotation_place_type in _POINT_ANNOTATION_TYPES:
            return self._press_point_annotation(event, scene_pos)
        if self._annotation_place_type in _DRAG_ANNOTATION_TYPES:
            return self._press_drag_annotation(event, scene_pos)
        if self._annotation_place_type in _INK_ANNOTATION_TYPES:
            return self._press_ink_annotation(event, scene_pos)
        return self._press_area_annotation(event, scene_pos)

    def _press_point_annotation(self, event, scene_pos) -> bool:
        ost_x, ost_y, _cx, _cy, _snap_kind = self._placement_snap_from_scene(scene_pos)
        page_uid = self._current_bid_page_uid or ""
        if not page_uid:
            return False
        self.clear_selection()
        self.clear_place_preview()
        self._point_annotation_release_pending = True
        self.hotlink_placement_requested.emit([ost_x, ost_y], page_uid)
        event.accept()
        return True

    def _press_drag_annotation(self, event, scene_pos) -> bool:
        ost_x, ost_y, _cx, _cy, _snap_kind = self._placement_snap_from_scene(scene_pos)
        self.clear_selection()
        self._annotation_place_points = [(ost_x, ost_y)]
        self._annotation_place_dragging = True
        self.update_annotation_place_preview(scene_pos)
        event.accept()
        return True

    def _press_ink_annotation(self, event, scene_pos) -> bool:
        point = self._ink_annotation_point_from_scene(scene_pos)
        self.clear_selection()
        self._annotation_place_points = [point]
        self._annotation_place_dragging = True
        self.update_annotation_place_preview(scene_pos)
        event.accept()
        return True

    def _press_area_annotation(self, event, scene_pos) -> bool:
        ost_x, ost_y, _cx, _cy, snap_kind = self._placement_snap_from_scene(scene_pos)
        if self._annotation_area_rect_dragging:
            self._annotation_area_rect_dragging = False
        if not self._annotation_place_points:
            self.clear_selection()
            self._annotation_place_points = [(ost_x, ost_y)]
            self._annotation_area_rect_dragging = True
            self.update_annotation_place_preview(scene_pos)
            event.accept()
            return True
        target = (ost_x, ost_y)
        last_x, last_y = self._annotation_place_points[-1]
        ost_x, ost_y = self._snap_angle_for_placement(
            last_x, last_y, ost_x, ost_y, snap_kind
        )
        if self._is_annotation_close_to_first(scene_pos) or self._returns_to_first(
            self._annotation_place_points, target, (ost_x, ost_y)
        ):
            if polygon_is_valid(self._annotation_place_points):
                position = [v for point in self._annotation_place_points for v in point]
                self._commit_annotation_placement(self._annotation_place_type, position)
            else:
                self.update_annotation_place_preview(scene_pos)
                self._flash_refused_annotation()
            event.accept()
            return True
        candidate = [*self._annotation_place_points, (ost_x, ost_y)]
        is_repeated = event.type() == QtCore.QEvent.Type.MouseButtonDblClick or (
            _is_same_point(self._annotation_place_points[-1], (ost_x, ost_y))
        )
        is_blocked = not is_repeated and _outline_is_blocked(candidate)
        if not is_repeated and not is_blocked:
            self._annotation_place_points.append((ost_x, ost_y))
        self.update_annotation_place_preview(scene_pos)
        if is_blocked:
            self._flash_refused_annotation()
        event.accept()
        return True

    def handle_annotation_place_release(self, event) -> bool:
        if self._point_annotation_release_pending:
            self._point_annotation_release_pending = False
            event.accept()
            return True
        if (
            self._annotation_place_type not in PLACEABLE_ANNOTATION_TYPES
            or not self._annotation_place_points
        ):
            return False
        if self._annotation_place_type in _AREA_ANNOTATION_TYPES:
            return self._release_area_annotation(event)
        if self._annotation_place_type in _INK_ANNOTATION_TYPES:
            return self._release_ink_annotation(event)
        return self._release_drag_annotation(event)

    def _release_area_annotation(self, event) -> bool:
        if self._annotation_area_rect_dragging:
            scene_pos = self.mapToScene(event.position().toPoint())
            ost_x2, ost_y2, _cx, _cy, _snap_kind = self._placement_snap_from_scene(
                scene_pos
            )
            x1, y1 = self._annotation_place_points[0]
            min_len = self._snap_increments if self._snap_increments > 0 else 1e-6
            self._annotation_area_rect_dragging = False
            if _meets_placement_minimum(
                abs(ost_x2 - x1), min_len
            ) and _meets_placement_minimum(abs(ost_y2 - y1), min_len):
                position = self._rectangle_position_from_corners(x1, y1, ost_x2, ost_y2)
                if self._commit_annotation_placement(
                    self._annotation_place_type, position
                ):
                    event.accept()
                    return True
            self.update_annotation_place_preview(scene_pos)
            self._set_area_placement_in_progress(True)
        event.accept()
        return True

    def _release_ink_annotation(self, event) -> bool:
        if not self._annotation_place_dragging:
            return False
        scene_pos = self.mapToScene(event.position().toPoint())
        self._append_ink_annotation_point(scene_pos)
        position = [v for point in self._annotation_place_points for v in point]
        if self._commit_annotation_placement(self._annotation_place_type, position):
            event.accept()
            return True
        self._annotation_place_dragging = False
        self._annotation_place_points = []
        self.clear_place_preview()
        event.accept()
        return True

    def _release_drag_annotation(self, event) -> bool:
        if not self._annotation_place_dragging:
            return False
        scene_pos = self.mapToScene(event.position().toPoint())
        position, _snap_kind = self._drag_annotation_placement_position(scene_pos)
        if self._commit_annotation_placement(self._annotation_place_type, position):
            event.accept()
            return True
        self._annotation_place_dragging = False
        self._annotation_place_points = []
        self.clear_place_preview()
        self.update_annotation_place_preview(scene_pos)
        event.accept()
        return True

    def _is_annotation_close_to_first(self, scene_pos: QtCore.QPointF) -> bool:
        if len(self._annotation_place_points) < _MIN_POLYGON_POINTS:
            return False
        first_x, first_y = self._annotation_place_points[0]
        first_scene = self._ost_to_scene_pos(first_x, first_y)
        first_vp = self.mapFromScene(first_scene)
        current_vp = self.mapFromScene(scene_pos)
        dx = current_vp.x() - first_vp.x()
        dy = current_vp.y() - first_vp.y()
        return math.hypot(dx, dy) <= _ANNOTATION_CLOSE_SNAP_PX

    def _ink_annotation_point_from_scene(
        self, scene_pos: QtCore.QPointF
    ) -> tuple[float, float]:
        point = self._scene_pos_to_ost(scene_pos)
        return float(point.x()), float(point.y())

    def _append_ink_annotation_point(self, scene_pos: QtCore.QPointF) -> None:
        point = self._ink_annotation_point_from_scene(scene_pos)
        if not self._annotation_place_points:
            self._annotation_place_points.append(point)
            return
        last_x, last_y = self._annotation_place_points[-1]
        if (
            math.hypot(point[0] - last_x, point[1] - last_y)
            > _COINCIDENT_POINT_TOLERANCE
        ):
            self._annotation_place_points.append(point)

    def _commit_annotation_placement(
        self, annotation_type: str, position: list
    ) -> bool:
        position = self._annotation_commit_position(annotation_type, position)
        if position is None:
            return False
        page_uid = self._current_bid_page_uid or ""
        if not page_uid:
            return False
        self.clear_place_preview()
        self._annotation_place_points = []
        self._annotation_place_dragging = False
        self._annotation_area_rect_dragging = False
        if annotation_type in _AREA_ANNOTATION_TYPES:
            self._set_area_placement_in_progress(False)
        if annotation_type == ANNOTATION_TYPE_TEXT:
            return bool(self.begin_text_annotation_draft(position, page_uid))
        if annotation_type == ANNOTATION_TYPE_NAMED_VIEW:
            return bool(self.begin_named_view_draft(position, page_uid))
        self.annotation_created.emit(annotation_type, position, page_uid)
        return True

    def _annotation_commit_position(
        self, annotation_type: str, position: list
    ) -> list | None:
        min_len = self._snap_increments if self._snap_increments > 0 else 1e-6
        if annotation_type in _DRAG_ANNOTATION_TYPES:
            return self._drag_annotation_commit_position(
                annotation_type, position, min_len
            )
        if annotation_type in _INK_ANNOTATION_TYPES:
            points = self._points_from_position(position)
            if len(points) < _MIN_SEGMENT_POINTS:
                return None
            distance = sum(
                math.hypot(bx - ax, by - ay)
                for (ax, ay), (bx, by) in itertools.pairwise(points)
            )
            if not _meets_placement_minimum(distance, min_len):
                return None
            return position
        if annotation_type in _AREA_ANNOTATION_TYPES:
            points = self._points_from_position(position)
            if len(points) < _MIN_POLYGON_POINTS or not polygon_is_valid(points):
                return None
            return position
        return None

    def _drag_annotation_commit_position(
        self, annotation_type: str, position: list, min_len: float
    ) -> list | None:
        distance = math.hypot(position[2] - position[0], position[3] - position[1])
        if not _meets_placement_minimum(distance, min_len):
            return None
        if annotation_type in (
            ANNOTATION_TYPE_RECT,
            ANNOTATION_TYPE_OVAL,
            ANNOTATION_TYPE_TEXT,
            ANNOTATION_TYPE_HIGHLIGHT,
            ANNOTATION_TYPE_NAMED_VIEW,
        ) and (
            not _meets_placement_minimum(abs(position[2] - position[0]), min_len)
            or not _meets_placement_minimum(abs(position[3] - position[1]), min_len)
        ):
            return None
        if annotation_type == ANNOTATION_TYPE_TEXT:
            return self._text_position_from_drag_corners(position)
        if annotation_type == ANNOTATION_TYPE_NAMED_VIEW:
            return named_view_position_from_bounds(*position[:4])
        return position

    def _flash_invalid_preview(self, condition_color: QColor) -> None:
        if self._place_flashing:
            return
        fill_item = next(
            (
                it
                for it in self._place_preview_items
                if isinstance(it, QGraphicsPathItem)
                and it.brush().style() != Qt.BrushStyle.NoBrush
            ),
            None,
        )
        if fill_item is None:
            return
        self._flash_preview_item(
            fill_item, condition_color, QPen(_REFUSED_COLOR), QBrush(_REFUSED_COLOR)
        )

    def _flash_refused_annotation(self) -> None:
        item = self._place_preview_items[0]
        self._flash_preview_item(item, _REFUSED_COLOR, item.pen(), item.brush())

    def _flash_preview_item(
        self, flashed: QGraphicsPathItem, color: QColor, pen: QPen, brush: QBrush
    ) -> None:
        self._place_flashing = True
        flashed.setPen(QPen(color))
        flashed.setBrush(QBrush(color))
        weak_self = weakref.ref(self)
        weak_item = weakref.ref(flashed)

        def _restore() -> None:
            view = weak_self()
            item = weak_item()
            if view is None or item is None or not isValid(view) or not isValid(item):
                return
            if not view._place_flashing or item not in view._place_preview_items:
                return
            item.setPen(pen)
            item.setBrush(brush)
            view._place_flashing = False

        QtCore.QTimer.singleShot(220, _restore)

    def _condition_preview_color_and_opacity(
        self, condition_uid: str
    ) -> tuple[str, float]:
        return self._color_service.as_hex_with_opacity(
            self._current_color_map[condition_uid]
        )

    def update_place_preview(self, cursor_scene: QtCore.QPointF) -> None:
        self.clear_place_preview()
        cs = self._scene_builder.get_coordinate_system()
        active_uid = self._backout_active_uid or self._place_session_uid
        condition = self._current_conditions.get(active_uid)
        if not condition:
            return
        color_hex, base_opacity = self._condition_preview_color_and_opacity(active_uid)
        ost_x, ost_y, cx, cy, snap_kind = self._placement_snap_from_scene(cursor_scene)
        context = _PlacePreviewContext(
            cs=cs,
            condition=condition,
            qcolor=QColor(color_hex),
            preview_opacity=base_opacity,
            pts=self._place_points,
            ost_x=ost_x,
            ost_y=ost_y,
            cx=cx,
            cy=cy,
            snap_kind=snap_kind,
            cursor=self.mapFromScene(cursor_scene),
            page_transform=self._current_page_transform(),
        )
        cond_type = condition.condition_type
        if cond_type == Condition.TYPE_LINEAR:
            self._update_linear_place_preview(context)
        elif cond_type == Condition.TYPE_AREA:
            self._update_area_place_preview(context)
        elif cond_type in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT):
            self._add_snap_cursor_marker(cx, cy, snap_kind)
            self._request_place_preview_repaint()

    def _update_linear_place_preview(self, context: _PlacePreviewContext) -> None:
        cs = context.cs
        condition = context.condition
        pts = context.pts
        if not (self._place_linear_dragging and pts):
            self._add_snap_cursor_marker(context.cx, context.cy, context.snap_kind)
            self._request_place_preview_repaint()
            return
        start_x, start_y = pts[0]
        end_x, end_y = self._snap_angle_for_placement(
            start_x, start_y, context.ost_x, context.ost_y, context.snap_kind
        )
        x1, y1, x2, y2 = cs.transform_vertices_to_2d([start_x, start_y, end_x, end_y])
        path = self._build_linear_path(cs, condition, x1, y1, x2, y2)
        if path.isEmpty():
            return
        item = QGraphicsPathItem()
        item.setPath(path)
        pattern_angle = compute_line_angle(x1, y1, x2, y2)
        self._apply_pattern_preview(
            item,
            path,
            condition,
            context.qcolor,
            context.preview_opacity,
            context.page_transform,
            pattern_angle,
        )
        self._add_secondary_condition_previews(
            path,
            context.page_transform,
            linear_endpoints=(x1, y1, x2, y2),
        )
        handle_pts = [(x1, y1), (x2, y2)]
        if condition.is_curved_segment:
            handle_pts.append(((x1 + x2) / 2.0, (y1 + y2) / 2.0))
        for hx, hy in handle_pts:
            self._add_place_handle(hx, hy)
        self._request_place_preview_repaint()

    def _update_area_place_preview(self, context: _PlacePreviewContext) -> None:
        if not context.pts:
            self._add_snap_cursor_marker(context.cx, context.cy, context.snap_kind)
            self._request_place_preview_repaint()
            return
        if self._place_area_rect_dragging:
            self._update_area_rect_place_preview(context)
            return
        self._update_area_polyline_place_preview(context)

    def _backout_rect_preview_corner(
        self, context: _PlacePreviewContext, x1: float, y1: float
    ) -> tuple[float, float]:
        self._backout_last_valid_ost = self._backout_rect_corner_that_fits(
            x1, y1, context.ost_x, context.ost_y
        )
        if self._backout_last_valid_ost is None:
            return context.cx, context.cy
        valid_tx = context.cs.transform_vertices_to_2d(
            list(self._backout_last_valid_ost)
        )
        return valid_tx[0], valid_tx[1]

    def _backout_rect_corner_that_fits(
        self, x1: float, y1: float, x2: float, y2: float
    ) -> tuple[float, float] | None:
        if self._backout_rect_fits(x1, y1, x2, y2):
            return x2, y2
        minimum = self._backout_rect_minimum()
        if not any(
            _meets_placement_minimum(abs(size), minimum) for size in (x2 - x1, y2 - y1)
        ):
            return None
        last_valid = self._backout_last_valid_ost
        if last_valid is not None and self._backout_rect_fits(x1, y1, *last_valid):
            return last_valid
        return None

    def _backout_rect_minimum(self) -> float:
        return self._snap_increments if self._snap_increments > 0 else 1e-6

    def _backout_rect_fits(self, x1: float, y1: float, x2: float, y2: float) -> bool:
        minimum = self._backout_rect_minimum()
        position = self._rectangle_position_from_corners(x1, y1, x2, y2)
        return (
            _meets_placement_minimum(abs(x2 - x1), minimum)
            and _meets_placement_minimum(abs(y2 - y1), minimum)
            and all(
                self.is_inside_parent(x, y)
                for x, y in self._points_from_position(position)
            )
            and not self._check_hole_overlap(position)
        )

    def _update_area_rect_place_preview(self, context: _PlacePreviewContext) -> None:
        page_transform = context.page_transform
        x1, y1 = context.pts[0]
        flat_s = context.cs.transform_vertices_to_2d([x1, y1])
        sx1, sy1 = flat_s[0], flat_s[1]
        cx, cy = context.cx, context.cy
        if self._backout_parent_uid:
            cx, cy = self._backout_rect_preview_corner(context, x1, y1)
        rect_path = QPainterPath()
        rect_path.addRect(min(sx1, cx), min(sy1, cy), abs(cx - sx1), abs(cy - sy1))
        if self._backout_parent_uid:
            self._update_parent_hole_preview(rect_path)
        else:
            item = QGraphicsPathItem()
            item.setPath(rect_path)
            self._apply_pattern_preview(
                item,
                rect_path,
                context.condition,
                context.qcolor,
                context.preview_opacity,
                page_transform,
            )
            self._add_secondary_condition_previews(rect_path, page_transform)
        self._add_dashed_path_preview(
            rect_path,
            QColor(0, 0, 0),
            TAKEOFF_PREVIEW_OUTLINE_Z,
            page_transform,
        )
        x_min, x_max = min(sx1, cx), max(sx1, cx)
        y_min, y_max = min(sy1, cy), max(sy1, cy)
        mx, my = (x_min + x_max) / 2, (y_min + y_max) / 2
        corner_pts = [
            (x_min, y_min),
            (x_max, y_min),
            (x_max, y_max),
            (x_min, y_max),
        ]
        mid_pts = [(mx, y_min), (x_max, my), (mx, y_max), (x_min, my)]
        for hx, hy in corner_pts:
            self._add_place_handle(hx, hy)
        for hx, hy in mid_pts:
            self._add_place_handle(hx, hy, 2.5)
        self._request_place_preview_repaint()

    def _update_area_polyline_place_preview(
        self, context: _PlacePreviewContext
    ) -> None:
        cs = context.cs
        pts = context.pts
        page_transform = context.page_transform
        flat_ost = [v for pt in pts for v in pt]
        flat_scene = cs.transform_vertices_to_2d(flat_ost)
        scene_pts = [
            (flat_scene[i], flat_scene[i + 1]) for i in range(0, len(flat_scene), 2)
        ]
        last_sx, last_sy = scene_pts[-1]
        last_ost_x, last_ost_y = pts[-1]
        endpoint = self._area_final_endpoint_for_placement(
            last_ost_x, last_ost_y, context.ost_x, context.ost_y, context.snap_kind
        )
        snapped_scene = cs.transform_vertices_to_2d(
            [endpoint.final_x, endpoint.final_y]
        )
        snapped_end = (snapped_scene[0], snapped_scene[1])
        polyline_pts = [*scene_pts, snapped_end]
        end = (endpoint.final_x, endpoint.final_y)
        outline = [*pts, end]
        closes = self._is_near_first_corner(
            cs, context.cursor
        ) or self._returns_to_first(pts, (context.ost_x, context.ost_y), end)
        is_invalid = (
            not polygon_is_valid(pts) if closes else _outline_is_blocked(outline)
        )
        path = QPainterPath()
        path.moveTo(scene_pts[0][0], scene_pts[0][1])
        for sx, sy in scene_pts[1:]:
            path.lineTo(sx, sy)
        path.lineTo(snapped_end[0], snapped_end[1])
        self._add_area_polyline_body_preview(context, path, is_invalid=is_invalid)
        self._add_dashed_path_preview(
            path, QColor(0, 0, 0), TAKEOFF_PREVIEW_OUTLINE_Z, page_transform
        )
        if endpoint.right_angle_indicator_active:
            indicator_pen = QPen(QColor("#1f9d45"))
            indicator_pen.setWidthF(2.0)
            indicator_pen.setCosmetic(True)
            indicator = QGraphicsLineItem(
                last_sx,
                last_sy,
                snapped_end[0],
                snapped_end[1],
            )
            indicator.setPen(indicator_pen)
            indicator.setZValue(TAKEOFF_PREVIEW_INDICATOR_Z)
            self._add_preview_item(indicator, page_transform)
        for hx, hy in scene_pts:
            self._add_place_handle(hx, hy)
        self._add_place_handle(snapped_end[0], snapped_end[1])
        for i in range(len(polyline_pts) - 1):
            ax, ay = polyline_pts[i]
            bx, by = polyline_pts[i + 1]
            mx, my = (ax + bx) / 2, (ay + by) / 2
            self._add_place_handle(mx, my, 2.5)
        self._request_place_preview_repaint()

    def _add_area_polyline_body_preview(
        self, context: _PlacePreviewContext, path: QPainterPath, *, is_invalid: bool
    ) -> None:
        page_transform = context.page_transform
        if self._backout_parent_uid and not is_invalid:
            self._update_parent_hole_preview(path)
        elif is_invalid:
            item = QGraphicsPathItem()
            item.setPath(path)
            item.setPen(QPen(_REFUSED_COLOR))
            item.setBrush(QBrush(_REFUSED_COLOR))
            item.setOpacity(context.preview_opacity)
            item.setZValue(TAKEOFF_PREVIEW_BODY_Z)
            self._add_preview_item(item, page_transform)
        else:
            item = QGraphicsPathItem()
            item.setPath(path)
            self._apply_pattern_preview(
                item,
                path,
                context.condition,
                context.qcolor,
                context.preview_opacity,
                page_transform,
            )
            if not self._backout_parent_uid:
                self._add_secondary_condition_previews(path, page_transform)

    def handle_place_press(self, event) -> None:
        if self._place_flashing:
            event.accept()
            return
        scene_pos = self.mapToScene(event.position().toPoint())
        ost_x, ost_y, _cx, _cy, snap_kind = self._placement_snap_from_scene(scene_pos)
        cs = self._scene_builder.get_coordinate_system()
        active_uid = self._backout_active_uid or self._place_session_uid
        condition = self._current_conditions.get(active_uid)
        if not condition or not condition.layer_visible:
            event.accept()
            return
        cond_type = condition.condition_type
        if cond_type == Condition.TYPE_ATTACHMENT:
            self._place_attachment_at(condition, ost_x, ost_y)
        elif cond_type == Condition.TYPE_COUNT:
            self.clear_selection()
            self._invalidate_snap_index()
            self.takeoff_created.emit(
                self._place_session_uid,
                [ost_x, ost_y],
                self._current_bid_page_uid or "",
            )
        elif cond_type == Condition.TYPE_LINEAR:
            self.clear_selection()
            self._place_points = [(ost_x, ost_y)]
            self._place_linear_dragging = True
            self.update_place_preview(scene_pos)
        elif cond_type == Condition.TYPE_AREA:
            if not self._place_points:
                self._start_area_placement(ost_x, ost_y)
            else:
                self._continue_area_placement(
                    event, scene_pos, cs, active_uid, ost_x, ost_y, snap_kind
                )
        event.accept()

    def _place_attachment_at(self, condition, ost_x: float, ost_y: float) -> None:
        parent_uid = self._find_attachment_parent_at(
            condition,
            [ost_x, ost_y],
            0.0,
        )
        if not parent_uid:
            return
        self.clear_selection()
        self._invalidate_snap_index()
        self.hole_created.emit(
            self._place_session_uid,
            [ost_x, ost_y],
            self._current_bid_page_uid or "",
            parent_uid,
        )

    def _start_area_placement(self, ost_x: float, ost_y: float) -> None:
        if self._backout_parent_uid:
            if self._point_in_sibling_hole(ost_x, ost_y):
                return
            if not self.is_inside_parent(ost_x, ost_y):
                return
        if not self._backout_parent_uid:
            self.clear_selection()
            if self._place_session_uid is None:
                return
        self._place_points = [(ost_x, ost_y)]
        self._place_area_rect_dragging = True
        self._backout_last_valid_ost = None

    def _continue_area_placement(
        self, event, scene_pos, cs, active_uid, ost_x, ost_y, snap_kind
    ) -> None:
        if self._is_near_first_corner(cs, event.position().toPoint()):
            self._close_area_placement(active_uid)
            return
        last_ox, last_oy = self._place_points[-1]
        endpoint = self._area_final_endpoint_for_placement(
            last_ox, last_oy, ost_x, ost_y, snap_kind
        )
        target = (ost_x, ost_y)
        ost_x, ost_y = endpoint.final_x, endpoint.final_y
        if self._returns_to_first(self._place_points, target, (ost_x, ost_y)):
            self._close_area_placement(active_uid)
            return
        if _is_same_point(self._place_points[-1], (ost_x, ost_y)):
            return
        candidate = [*self._place_points, (ost_x, ost_y)]
        if _outline_is_blocked(candidate):
            self._flash_refused_area(active_uid)
        elif not self._backout_parent_uid or (
            self.is_inside_parent(ost_x, ost_y)
            and not self._point_in_sibling_hole(ost_x, ost_y)
        ):
            self._place_points.append((ost_x, ost_y))
            self.update_place_preview(scene_pos)

    def _is_near_first_corner(self, cs, cursor: QtCore.QPoint) -> bool:
        if len(self._place_points) < _MIN_POLYGON_POINTS:
            return False
        first_ost_x, first_ost_y = self._place_points[0]
        factor = cs.scale_ratio / (72.0 * cs.view_scale)
        first_scene = self._pt_to_scene(first_ost_x / factor, first_ost_y / factor)
        first_vp = self.mapFromScene(first_scene)
        dist = (
            (cursor.x() - first_vp.x()) ** 2 + (cursor.y() - first_vp.y()) ** 2
        ) ** 0.5
        return dist <= _POLYGON_CLOSE_SNAP_PX

    def _returns_to_first(
        self, points: list[tuple[float, float]], *targets: tuple[float, float]
    ) -> bool:
        return len(points) >= _MIN_POLYGON_POINTS and any(
            _is_same_point(points[0], target) for target in targets
        )

    def _flash_refused_area(self, active_uid: str) -> None:
        flash_hex, _ = self._condition_preview_color_and_opacity(active_uid)
        self._flash_invalid_preview(QColor(flash_hex))

    def _close_area_placement(self, active_uid: str) -> None:
        if not polygon_is_valid(self._place_points):
            self._flash_refused_area(active_uid)
            return
        pos_flat = [v for pt in self._place_points for v in pt]
        if self._backout_parent_uid:
            if not self._check_hole_overlap(pos_flat):
                self._finish_area_placement_preview_state()
                self.hole_created.emit(
                    self._backout_active_uid,
                    pos_flat,
                    self._current_bid_page_uid or "",
                    self._backout_parent_uid,
                )
        else:
            self._finish_area_placement_preview_state()
            self.takeoff_created.emit(
                self._place_session_uid,
                pos_flat,
                self._current_bid_page_uid or "",
            )

    def handle_place_release_area(self, event) -> bool:
        condition = self._current_conditions.get(
            self._backout_active_uid or self._place_session_uid
        )
        if not (
            condition is not None
            and condition.layer_visible
            and condition.condition_type == Condition.TYPE_AREA
            and self._place_area_rect_dragging
            and self._place_points
        ):
            return False
        scene_pos = self.mapToScene(event.position().toPoint())
        ost_x2, ost_y2, _cx, _cy, _snap_kind = self._placement_snap_from_scene(
            scene_pos
        )
        x1, y1 = self._place_points[0]
        min_len = self._snap_increments if self._snap_increments > 0 else 1e-6
        self._place_area_rect_dragging = False
        if self._backout_parent_uid:
            corner = self._backout_rect_corner_that_fits(x1, y1, ost_x2, ost_y2)
            if corner is None:
                self.update_place_preview(scene_pos)
                self._backout_last_valid_ost = None
                self._set_area_placement_in_progress(True)
                event.accept()
                return True
            pos = self._rectangle_position_from_corners(x1, y1, *corner)
            self.clear_place_preview()
            self._place_points = []
            self._backout_last_valid_ost = None
            self._set_area_placement_in_progress(False)
            self._invalidate_snap_index()
            self.hole_created.emit(
                self._backout_active_uid,
                pos,
                self._current_bid_page_uid or "",
                self._backout_parent_uid,
            )
        elif _meets_placement_minimum(
            abs(ost_x2 - x1), min_len
        ) and _meets_placement_minimum(abs(ost_y2 - y1), min_len):
            pos = self._rectangle_position_from_corners(x1, y1, ost_x2, ost_y2)
            self._finish_area_placement_preview_state()
            self.takeoff_created.emit(
                self._place_session_uid,
                pos,
                self._current_bid_page_uid or "",
            )
        else:
            self.update_place_preview(scene_pos)
            self._set_area_placement_in_progress(True)
        event.accept()
        return True

    def handle_place_release_linear(self, event) -> bool:
        condition = self._current_conditions.get(self._place_session_uid)
        if not (
            condition is not None
            and condition.layer_visible
            and condition.condition_type == Condition.TYPE_LINEAR
            and self._place_linear_dragging
            and self._place_points
        ):
            return False
        scene_pos = self.mapToScene(event.position().toPoint())
        ost_x2, ost_y2, _cx, _cy, snap_kind = self._placement_snap_from_scene(scene_pos)
        x1, y1 = self._place_points[0]
        ost_x2, ost_y2 = self._snap_angle_for_placement(
            x1, y1, ost_x2, ost_y2, snap_kind
        )
        min_len = self._snap_increments if self._snap_increments > 0 else 1e-6
        dist_ost = self._linear_geom.calc_chord_length(x1, y1, ost_x2, ost_y2)
        self._place_linear_dragging = False
        self._place_points = []
        self.clear_place_preview()
        if _meets_placement_minimum(dist_ost, min_len):
            if condition.is_curved_segment:
                mx = (x1 + ost_x2) / 2.0
                my = (y1 + ost_y2) / 2.0
                self._invalidate_snap_index()
                self.takeoff_created.emit(
                    self._place_session_uid,
                    [x1, y1, ost_x2, ost_y2, mx, my],
                    self._current_bid_page_uid or "",
                )
            else:
                self._invalidate_snap_index()
                self.takeoff_created.emit(
                    self._place_session_uid,
                    [x1, y1, ost_x2, ost_y2],
                    self._current_bid_page_uid or "",
                )
        event.accept()
        return True

    def enter_place_mode(self) -> bool:
        if not self._selected_uids:
            return False
        uid = next(iter(self._selected_uids))
        takeoff = self._current_takeoffs.get(uid)
        if not takeoff:
            return False
        return self.enter_place_mode_for_condition(takeoff.condition_uid)

    def enter_place_mode_for_condition(self, condition_uid: str) -> bool:
        condition = self._current_conditions.get(condition_uid)
        if not condition:
            return False
        if not condition.layer_visible:
            return False
        if condition.condition_type not in (
            Condition.TYPE_COUNT,
            Condition.TYPE_LINEAR,
            Condition.TYPE_AREA,
            Condition.TYPE_ATTACHMENT,
        ):
            return False
        self.clear_place_preview()
        if (
            self._backout_mode_active or self._backout_parent_uid
        ) and condition_uid != self._backout_active_uid:
            self._clear_backout_state()
        self._place_session_uid = condition_uid
        self._reset_place_session_state()
        return True

    def _reset_place_session_state(self) -> None:
        self._place_points = []
        self._place_linear_dragging = False
        self._place_area_rect_dragging = False
        self._backout_last_valid_ost = None
        self._set_area_placement_in_progress(False)

    def _finish_area_placement_preview_state(self) -> None:
        self.clear_place_preview()
        self._place_points = []
        self._set_area_placement_in_progress(False)
        self._invalidate_snap_index()

    def _apply_pattern_preview(
        self,
        item: QGraphicsPathItem,
        path: QPainterPath,
        condition,
        qcolor: QColor,
        opacity: float,
        page_transform,
        pattern_angle: float | None = None,
    ) -> None:
        fill_brush = None
        pattern_items = []
        if condition.is_linear or condition.display_grid_while_drawing:
            pattern_type = condition.pattern or 1
            spacing = condition.spacing or 4.0
            fill_brush, pattern_items = self._scene_builder.build_pattern_fill(
                path,
                pattern_type,
                qcolor,
                opacity,
                spacing,
                2.0,
                pattern_angle if condition.is_linear else None,
            )
        border_pen = QPen(qcolor)
        border_pen.setWidthF(2.0)
        border_pen.setCosmetic(True)
        item.setPen(border_pen)
        if fill_brush is not None:
            item.setBrush(fill_brush)
        else:
            item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        item.setZValue(TAKEOFF_PREVIEW_BODY_Z)
        self._add_preview_item(item, page_transform)
        for pitem in pattern_items:
            pitem.setZValue(TAKEOFF_PREVIEW_BODY_Z)
            self._add_preview_item(pitem, page_transform)

    def _add_secondary_condition_previews(
        self,
        path: QPainterPath,
        page_transform,
        linear_endpoints=None,
    ) -> None:
        if not self._place_all_condition_uids:
            return
        cs = self._scene_builder.get_coordinate_system() if linear_endpoints else None
        for cond_uid in self._place_all_condition_uids:
            cond = self._current_conditions.get(cond_uid)
            if not cond:
                continue
            color_hex, opacity = self._condition_preview_color_and_opacity(cond_uid)
            qcolor = QColor(color_hex)
            if linear_endpoints and cs:
                x1, y1, x2, y2 = linear_endpoints
                cond_path = self._build_linear_path(cs, cond, x1, y1, x2, y2)
                pattern_angle = compute_line_angle(x1, y1, x2, y2)
            else:
                cond_path = path
                pattern_angle = None
            item = QGraphicsPathItem()
            item.setPath(cond_path)
            self._apply_pattern_preview(
                item,
                cond_path,
                cond,
                qcolor,
                opacity,
                page_transform,
                pattern_angle,
            )

    def _build_linear_path(self, cs, condition, x1, y1, x2, y2) -> QPainterPath:
        thickness_ost = condition.thickness or 1.0
        view_scale = cs.page_info.get("view_scale", 1.0)
        thickness_px = cs.ost_to_pdf_points(thickness_ost) * view_scale
        thickness_px = max(thickness_px, MINIMUM_RENDERED_LINEAR_THICKNESS)
        dx, dy = x2 - x1, y2 - y1
        length = math.sqrt(dx * dx + dy * dy)
        if length < _MIN_LINE_LENGTH:
            return QPainterPath()
        dx_n, dy_n = dx / length, dy / length
        px, py = -dy_n * thickness_px / 2, dx_n * thickness_px / 2
        path = QPainterPath()
        path.moveTo(x1 + px, y1 + py)
        path.lineTo(x1 - px, y1 - py)
        path.lineTo(x2 - px, y2 - py)
        path.lineTo(x2 + px, y2 + py)
        path.closeSubpath()
        return path

    def _exit_place_mode(self) -> None:
        was_active = self._place_session_uid is not None
        self.clear_place_preview()
        self._reset_place_session_state()
        self._place_all_condition_uids = []
        self._place_session_uid = None
        if was_active:
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.place_exited.emit()

    def _point_in_sibling_hole(self, ost_x: float, ost_y: float) -> bool:
        if not self._backout_parent_uid:
            return False
        cs = self._scene_builder.get_coordinate_system()
        point = cs.transform_vertices_to_2d([ost_x, ost_y])
        for sibling in self._current_takeoffs.values():
            if sibling.parent_uid != self._backout_parent_uid:
                continue
            condition = self._current_conditions.get(sibling.condition_uid)
            if condition is None or not condition.is_area:
                continue
            sib_pos = cs.parse_position(sibling.position)
            if not sib_pos or len(sib_pos) < _MIN_AREA_POSITION_LENGTH:
                continue
            sibling_outline = PlanOutline(cs.transform_vertices_to_2d(sib_pos))
            if sibling_outline.surrounds(*point):
                return True
        return False

    def _check_hole_overlap(
        self,
        pos_flat: list,
        parent_uid: str | None = None,
        exclude_uid: str | None = None,
    ) -> bool:
        parent_uid = parent_uid or self._backout_parent_uid
        if not parent_uid:
            return False
        cs = self._scene_builder.get_coordinate_system()
        host = _BackoutHost(
            cs,
            self._current_takeoffs,
            self._current_conditions,
            parent_uid,
            exclude_uid,
        )
        return host.refuses(PlanOutline(cs.transform_vertices_to_2d(pos_flat)))

    def _find_attachment_parent_at(
        self,
        condition: Condition,
        position: list[float],
        rotation: float = 0.0,
    ) -> str:
        cs = self._scene_builder.get_coordinate_system()
        for parent in self._current_takeoffs.values():
            if parent.is_hole:
                continue
            parent_condition = self._current_conditions.get(parent.condition_uid)
            if (
                parent_condition is None
                or not parent_condition.is_area
                or not parent_condition.layer_visible
            ):
                continue
            parent_position = cs.parse_position(parent.position)
            if not parent_position or len(parent_position) < _MIN_AREA_POSITION_LENGTH:
                continue
            backout_positions = (
                child.position
                for child in self._current_takeoffs.values()
                if child.parent_uid == parent.uid
                and (
                    child_condition := self._current_conditions.get(child.condition_uid)
                )
                is not None
                and child_condition.is_area
            )
            if attachment_fits_area(
                cs,
                condition,
                position,
                rotation,
                parent_position,
                backout_positions,
            ):
                return parent.uid
        return ""

    def _update_parent_hole_preview(self, hole_path: QPainterPath) -> None:
        cs = self._scene_builder.get_coordinate_system()
        parent = self._current_takeoffs.get(self._backout_parent_uid)
        if not parent:
            return
        parent_pos = cs.parse_position(parent.position)
        if not parent_pos or len(parent_pos) < _MIN_AREA_POSITION_LENGTH:
            return
        parent_tx = cs.transform_vertices_to_2d(parent_pos)
        combined = closed_polygon_path(parent_tx)
        for child in self._current_takeoffs.values():
            if child.parent_uid != self._backout_parent_uid:
                continue
            condition = self._current_conditions.get(child.condition_uid)
            if condition is None or not condition.is_area:
                continue
            child_pos = cs.parse_position(child.position)
            if not child_pos or len(child_pos) < _MIN_AREA_POSITION_LENGTH:
                continue
            child_tx = cs.transform_vertices_to_2d(child_pos)
            child_path = closed_polygon_path(child_tx)
            combined = combined.subtracted(child_path)
        combined = combined.subtracted(hole_path)
        parent_item = self._backout_parent_path_item()
        if parent_item is None:
            return
        self._backout_orig_parent_path = parent_item.path()
        self._backout_orig_parent_item = parent_item
        parent_item.setPath(combined)

    def _backout_parent_path_item(self) -> QGraphicsPathItem | None:
        return next(
            (
                item
                for item in self._uid_to_items.get(self._backout_parent_uid, [])
                if isinstance(item, QGraphicsPathItem)
            ),
            None,
        )

    def _set_area_placement_in_progress(self, in_progress: bool) -> None:
        if self._area_in_progress == in_progress:
            return
        self._area_in_progress = in_progress
        self.area_placement_in_progress.emit(in_progress)

    def _paste_backout_compute_translations(self, cursor_scene: QtCore.QPointF) -> list:
        sources = self._paste_backout_sources
        if not sources:
            return []
        gx, gy = self._paste_backout_group_centroid
        cursor_ost = self._scene_pos_to_ost(cursor_scene)
        dx = self.snap_ost(cursor_ost.x()) - gx
        dy = self.snap_ost(cursor_ost.y()) - gy
        translated: list = []
        for src in sources:
            pos = src["position"]
            n = len(pos) // 2
            new_pos = list(pos)
            for i in range(n):
                new_pos[i * 2] = pos[i * 2] + dx
                new_pos[i * 2 + 1] = pos[i * 2 + 1] + dy
            translated.append(new_pos)
        return translated

    def resolve_pasted_child_parents(self, takeoffs, positions, conditions):
        sources = [
            {
                "condition": conditions.get(t.condition_uid),
                "rotation": t.rotation,
                "curve": t.curve,
            }
            for t in takeoffs
        ]
        return self._paste_backout_validate_all(positions, sources=sources)

    def _pasted_child_polygon(self, source, position):
        condition = source.get("condition")
        if condition is None or condition.is_area:
            return position
        takeoff = Takeoff(
            uid=str(source.get("uid", "")),
            condition_uid=condition.uid,
            position=list(position),
            rotation=source.get("rotation", 0.0),
            curve=source.get("curve", -1),
        )
        vertices = compute_takeoff_footprint_vertices(
            takeoff, condition, self._linear_geom, 0.0, 0.0
        )
        return [value for point in vertices for value in point]

    def _paste_backout_validate_all(
        self, translated_list: list, *, sources=None
    ) -> tuple:
        sources = self._paste_backout_sources if sources is None else sources
        results = [("", False)] * len(translated_list)
        source_indexes = {
            source["uid"]: index
            for index, source in enumerate(sources)
            if source.get("uid")
        }
        remaining = list(range(len(translated_list)))
        ordered = []
        while remaining:
            batch = [
                index
                for index in remaining
                if index >= len(sources)
                or sources[index].get("parent_uid") not in source_indexes
                or source_indexes[sources[index]["parent_uid"]] in ordered
            ]
            if not batch:
                return results, False
            ordered.extend(batch)
            remaining = [index for index in remaining if index not in batch]
        cs = self._scene_builder.get_coordinate_system()
        pending_shapes: dict[object, list[_PastedShape]] = {}
        accepted_paths = {}
        hosts: dict[str, _BackoutHost] = {}
        for index in ordered:
            pos = translated_list[index]
            source = sources[index] if index < len(sources) else {}
            condition = source.get("condition")
            is_attachment = condition is not None and condition.is_attachment
            is_symbol = condition is not None and not condition.is_area
            parent_uid = ""
            polygon = self._pasted_child_polygon(source, pos)
            geometry_valid = len(polygon) % 2 == 0 and polygon_is_valid(
                self._points_from_position(polygon)
            )
            if geometry_valid:
                shape = _PastedShape(
                    PlanOutline(cs.transform_vertices_to_2d(polygon)), is_symbol
                )
                candidate = shape.outline.path
                internal_parent = source.get("parent_uid")
                if internal_parent in source_indexes:
                    parent_path = accepted_paths.get(internal_parent)
                    key = ("new", internal_parent)
                    if (
                        not is_attachment
                        and parent_path is not None
                        and path_is_inside(candidate, parent_path)
                        and not shape.collides_with(pending_shapes.get(key, ()))
                    ):
                        results[index] = (internal_parent, True)
                        accepted_paths[source["uid"]] = candidate
                        pending_shapes.setdefault(key, []).append(shape)
                    continue
                for parent in self._current_takeoffs.values():
                    parent_condition = self._current_conditions.get(
                        parent.condition_uid
                    )
                    if (
                        parent.is_hole
                        or parent_condition is None
                        or not parent_condition.is_area
                        or not parent_condition.layer_visible
                    ):
                        continue
                    if is_symbol:
                        holes = [
                            child.position
                            for child in self._current_takeoffs.values()
                            if child.parent_uid == parent.uid
                            and (
                                child_condition := self._current_conditions.get(
                                    child.condition_uid
                                )
                            )
                            is not None
                            and child_condition.is_area
                        ]
                        if not path_is_inside(
                            candidate, position_polygon_path(cs, parent.position)
                        ) or path_intersects_any(
                            candidate,
                            [position_polygon_path(cs, hole) for hole in holes],
                        ):
                            continue
                    else:
                        if parent.uid not in hosts:
                            hosts[parent.uid] = _BackoutHost(
                                cs,
                                self._current_takeoffs,
                                self._current_conditions,
                                parent.uid,
                            )
                        if hosts[parent.uid].refuses(shape.outline):
                            continue
                    obstacles = [
                        other
                        for other in pending_shapes.get(parent.uid, ())
                        if not (is_symbol and other.is_symbol)
                    ]
                    if shape.collides_with(obstacles):
                        continue
                    parent_uid = parent.uid
                    pending_shapes.setdefault(parent_uid, []).append(shape)
                    break
            results[index] = (parent_uid, bool(parent_uid))
            if parent_uid and source.get("uid"):
                accepted_paths[source["uid"]] = candidate
        all_valid = bool(results) and all(r[1] for r in results)
        return results, all_valid

    def clear_paste_backout_preview(self) -> None:
        for item in self._paste_backout_preview_items:
            with contextlib.suppress(TypeError, RuntimeError):
                self._scene.removeItem(item)
        self._paste_backout_preview_items.clear()

    def update_paste_backout_preview(self, cursor_scene: QtCore.QPointF) -> None:
        self.clear_paste_backout_preview()
        if not self._paste_backout_active:
            return
        translated_list = self._paste_backout_compute_translations(cursor_scene)
        if not translated_list:
            return
        results, _ = self._paste_backout_validate_all(translated_list)
        cs = self._scene_builder.get_coordinate_system()
        page_transform = self._current_page_transform()
        for source, translated, (_, is_valid) in zip(
            self._paste_backout_sources, translated_list, results, strict=False
        ):
            pos = self._pasted_child_polygon(source, translated)
            tx = cs.transform_vertices_to_2d(pos)
            if len(tx) < _TWO_POINT_POSITION_LENGTH:
                continue
            path = closed_polygon_path(tx)
            color = QColor(30, 160, 70) if is_valid else QColor(200, 0, 0)
            self._add_dashed_path_preview(
                path,
                color,
                15,
                page_transform,
                target_list=self._paste_backout_preview_items,
                pen_width=2.0,
            )

    def refresh_paste_backout_preview_after_view_change(self) -> None:
        if self._last_mouse_vp_pos is not None:
            self.update_paste_backout_preview(self.mapToScene(self._last_mouse_vp_pos))
        self._request_place_preview_repaint()

    def handle_paste_backout_press(self, event) -> bool:
        if not self._paste_backout_active:
            return False
        scene_pos = self.mapToScene(event.position().toPoint())
        translated_list = self._paste_backout_compute_translations(scene_pos)
        results, all_valid = self._paste_backout_validate_all(translated_list)
        if not all_valid:
            event.accept()
            return True
        page_uid = self._current_bid_page_uid or ""
        placements = []
        source_uids = {source["uid"] for source in self._paste_backout_sources}
        for src, pos, (parent_uid, _) in zip(
            self._paste_backout_sources, translated_list, results, strict=False
        ):
            placements.append(
                {
                    "condition_uid": src["condition_uid"],
                    "source_uid": src["uid"],
                    "parent_is_internal": src["parent_uid"] in source_uids,
                    "curve": src["curve"],
                    "position": pos,
                    "page_uid": page_uid,
                    "parent_uid": parent_uid,
                    "rotation": src["rotation"],
                    "is_negative": src["is_negative"],
                    "extras": dict(src["extras"]),
                }
            )
        source_bid_uid = self._paste_backout_source_bid_uid
        self.paste_backouts_placed.emit(placements, source_bid_uid)
        self.cancel_paste_backout()
        event.accept()
        return True
