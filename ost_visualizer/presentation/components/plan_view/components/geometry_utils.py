import heapq
import itertools
import math
from collections.abc import Iterable
from dataclasses import dataclass

from PySide6.QtCore import QLineF, QPointF, Qt
from PySide6.QtGui import QPainterPath, QPolygonF, QTransform
from PySide6.QtWidgets import QGraphicsRectItem

from .....application.interfaces.i_linear_geometry import ILinearGeometry
from .....domain.entities.annotation import (
    BidAnnotation,
    annotation_rotation_index,
)
from .....domain.entities.condition import Condition
from ....visualization.core.geometry.takeoff_geometry import (
    compute_count_vertices,
    resolve_point_takeoff_shape,
)
from . import ost_geom_utils as _native

_POINT_COORDINATE_COUNT = 2
_MIN_POLYGON_COORDINATES = 6
_ZERO_DIRECTION_EPSILON = 1e-9
_HORIZONTAL_CURSOR_MAX_DEG = 22.5
_HORIZONTAL_CURSOR_MIN_DEG = 157.5
_FDIAG_CURSOR_MAX_DEG = 67.5
_VERTICAL_CURSOR_MAX_DEG = 112.5
_CURVED_POSITION_LENGTH = 6
_MIN_LINE_POINTS = 2
_MIN_POLYGON_POINTS = 3
_POSITION_WITH_CURVE_LENGTH = 7
_BOX_CORNERS_WITH_ROTATION_LENGTH = 9
_RING_INSIDE_OFFSET = 1e-6
_ANCHOR_SCAN_LINES = 16
_ANCHOR_DECIMALS = 6


segments_intersect = _native.segments_intersect
polygon_is_valid = _native.polygon_is_valid
polyline_self_intersects = _native.polyline_self_intersects
point_to_segment_distance = _native.point_to_segment_distance
signed_area = _native.signed_area


def _attachment_footprint_path(
    coordinate_system,
    condition: Condition,
    position: list[float],
    rotation: float,
) -> QPainterPath:
    if not condition.is_attachment or len(position) != _POINT_COORDINATE_COUNT:
        return QPainterPath()
    shape_id, width, depth = resolve_point_takeoff_shape(condition)
    vertices = compute_count_vertices(
        position[0],
        position[1],
        shape_id,
        width,
        depth,
        rotation,
    )
    flattened = [coordinate for vertex in vertices for coordinate in vertex]
    return position_polygon_path(coordinate_system, flattened)


def attachment_fits_area(
    coordinate_system,
    condition: Condition,
    position: list[float],
    rotation: float,
    parent_position: list[float],
    backout_positions: Iterable[list[float]],
) -> bool:
    footprint = _attachment_footprint_path(
        coordinate_system,
        condition,
        position,
        rotation,
    )
    parent = position_polygon_path(coordinate_system, parent_position)
    exclusions = (
        position_polygon_path(coordinate_system, backout_position)
        for backout_position in backout_positions
    )
    return path_fits_inside_excluding(footprint, parent, exclusions)


def attachment_overlaps_path(
    coordinate_system,
    condition: Condition,
    position: list[float],
    rotation: float,
    path: QPainterPath,
) -> bool:
    footprint = _attachment_footprint_path(
        coordinate_system, condition, position, rotation
    )
    return path_intersects_any(footprint, [path])


def closed_polygon_path(points: list[float]) -> QPainterPath:
    if len(points) < _MIN_POLYGON_COORDINATES or len(points) % 2:
        return QPainterPath()
    path = QPainterPath()
    path.addPolygon(
        QPolygonF(
            [
                QPointF(points[index], points[index + 1])
                for index in range(0, len(points), 2)
            ]
        )
    )
    path.closeSubpath()
    return path


def position_polygon_path(coordinate_system, position: list[float]) -> QPainterPath:
    if len(position) < _MIN_POLYGON_COORDINATES or len(position) % 2:
        return QPainterPath()
    transformed = coordinate_system.transform_vertices_to_2d(position)
    return closed_polygon_path(transformed)


def path_is_inside(candidate: QPainterPath, parent: QPainterPath) -> bool:
    return (
        not candidate.isEmpty()
        and not parent.isEmpty()
        and candidate.subtracted(parent).isEmpty()
    )


def path_intersects_any(
    candidate: QPainterPath, exclusions: Iterable[QPainterPath]
) -> bool:
    if candidate.isEmpty():
        return False
    return any(
        not exclusion.isEmpty() and candidate.intersects(exclusion)
        for exclusion in exclusions
    )


def path_fits_inside_excluding(
    candidate: QPainterPath,
    parent: QPainterPath,
    exclusions: Iterable[QPainterPath],
) -> bool:
    return path_is_inside(candidate, parent) and not path_intersects_any(
        candidate, exclusions
    )


@dataclass
class HandleInfo:
    item: QGraphicsRectItem
    cursor: Qt.CursorShape


def resize_cursor_for_edge(dx: float, dy: float) -> Qt.CursorShape:
    if abs(dx) < _ZERO_DIRECTION_EPSILON and abs(dy) < _ZERO_DIRECTION_EPSILON:
        return Qt.CursorShape.SizeAllCursor
    perp_deg = math.degrees(math.atan2(dy, dx) + math.pi / 2) % 180
    if perp_deg < _HORIZONTAL_CURSOR_MAX_DEG or perp_deg >= _HORIZONTAL_CURSOR_MIN_DEG:
        return Qt.CursorShape.SizeHorCursor
    if perp_deg < _FDIAG_CURSOR_MAX_DEG:
        return Qt.CursorShape.SizeFDiagCursor
    if perp_deg < _VERTICAL_CURSOR_MAX_DEG:
        return Qt.CursorShape.SizeVerCursor
    return Qt.CursorShape.SizeBDiagCursor


def cursor_for_direction(dx: float, dy: float) -> Qt.CursorShape:
    if abs(dx) < _ZERO_DIRECTION_EPSILON and abs(dy) < _ZERO_DIRECTION_EPSILON:
        return Qt.CursorShape.SizeAllCursor
    deg = math.degrees(math.atan2(dy, dx)) % 180
    if deg < _HORIZONTAL_CURSOR_MAX_DEG or deg >= _HORIZONTAL_CURSOR_MIN_DEG:
        return Qt.CursorShape.SizeHorCursor
    if deg < _FDIAG_CURSOR_MAX_DEG:
        return Qt.CursorShape.SizeFDiagCursor
    if deg < _VERTICAL_CURSOR_MAX_DEG:
        return Qt.CursorShape.SizeVerCursor
    return Qt.CursorShape.SizeBDiagCursor


def polygon_centroid(pos: list, n: int) -> tuple:
    area = 0.0
    cx_sum = 0.0
    cy_sum = 0.0
    origin_x, origin_y = pos[:2]
    for i in range(n):
        j = (i + 1) % n
        x_i, y_i = pos[i * 2] - origin_x, pos[i * 2 + 1] - origin_y
        x_j, y_j = pos[j * 2] - origin_x, pos[j * 2 + 1] - origin_y
        cross = x_i * y_j - x_j * y_i
        area += cross
        cx_sum += (x_i + x_j) * cross
        cy_sum += (y_i + y_j) * cross
    area *= 0.5
    if area != 0.0:
        return origin_x + cx_sum / (6.0 * area), origin_y + cy_sum / (6.0 * area)
    return (
        sum(pos[i * 2] for i in range(n)) / n,
        sum(pos[i * 2 + 1] for i in range(n)) / n,
    )


def visible_area_anchor(path: QPainterPath) -> tuple[float, float] | None:
    rings = [
        ring for ring in path.toSubpathPolygons() if len(ring) >= _MIN_POLYGON_POINTS
    ]
    visible = _visible_area_and_centroid(rings)
    if visible is None:
        return None
    area, centroid = visible
    edges = [
        (start.x(), start.y(), end.x(), end.y())
        for ring in rings
        for start, end in _ring_edges(ring)
    ]
    perimeter = sum(math.hypot(x2 - x1, y2 - y1) for x1, y1, x2, y2 in edges)
    clearance = -1.0
    if path.contains(QPointF(*centroid)):
        clearance = _edge_clearance(centroid, edges)
        if clearance >= area / perimeter:
            return centroid
    return _widest_visible_point(edges, centroid, clearance)


def _ring_edges(ring: QPolygonF) -> list[tuple[QPointF, QPointF]]:
    return list(itertools.pairwise([*ring, ring[0]]))


def _point_inside_ring(ring: QPolygonF, doubled_area: float) -> QPointF:
    start, end = max(_ring_edges(ring), key=lambda edge: QLineF(*edge).length())
    offset = math.copysign(_RING_INSIDE_OFFSET, doubled_area)
    return QPointF(
        (start.x() + end.x()) / 2.0 - (end.y() - start.y()) * offset,
        (start.y() + end.y()) / 2.0 + (end.x() - start.x()) * offset,
    )


def _visible_area_and_centroid(
    rings: list[QPolygonF],
) -> tuple[float, tuple[float, float]] | None:
    measured = []
    for ring in rings:
        flat = [value for point in ring for value in (point.x(), point.y())]
        measured.append((signed_area(flat), flat, ring))
    measured.sort(key=lambda entry: abs(entry[0]), reverse=True)
    total = 0.0
    moment_x = 0.0
    moment_y = 0.0
    for index, (doubled_area, flat, ring) in enumerate(measured):
        inside = _point_inside_ring(ring, doubled_area)
        depth = sum(
            larger.containsPoint(inside, Qt.FillRule.OddEvenFill)
            for *_measures, larger in measured[:index]
        )
        size = abs(doubled_area) / 2.0
        area = -size if depth % 2 else size
        center_x, center_y = polygon_centroid(flat, len(ring))
        total += area
        moment_x += (center_x - measured[0][1][0]) * area
        moment_y += (center_y - measured[0][1][1]) * area
    if total <= 0.0:
        return None
    return total, (
        measured[0][1][0] + moment_x / total,
        measured[0][1][1] + moment_y / total,
    )


def _edge_clearance(
    point: tuple[float, float], edges: list[tuple[float, float, float, float]]
) -> float:
    return min(point_to_segment_distance(*point, *edge) for edge in edges)


def _widest_visible_point(
    edges: list[tuple[float, float, float, float]],
    centroid: tuple[float, float],
    clearance: float,
) -> tuple[float, float]:
    spans = _visible_spans(edges)
    spans.extend(
        (half_width, y, x)
        for half_width, x, y in _visible_spans(
            [(y1, x1, y2, x2) for x1, y1, x2, y2 in edges]
        )
    )
    best = centroid
    best_rank = (round(clearance, _ANCHOR_DECIMALS), 0.0)
    for half_width, x, y in sorted(spans, reverse=True):
        if round(half_width, _ANCHOR_DECIMALS) < best_rank[0]:
            break
        rank = (
            round(_edge_clearance((x, y), edges), _ANCHOR_DECIMALS),
            -round(math.dist((x, y), centroid), _ANCHOR_DECIMALS),
        )
        if rank > best_rank:
            best, best_rank = (x, y), rank
    return best


def _visible_spans(
    edges: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float]]:
    levels = sorted({edge[1] for edge in edges})
    bands = heapq.nlargest(
        _ANCHOR_SCAN_LINES,
        itertools.pairwise(levels),
        key=lambda band: band[1] - band[0],
    )
    spans = []
    for low, high in bands:
        y = (low + high) / 2.0
        crossings = sorted(
            x1 + (x2 - x1) * (y - y1) / (y2 - y1)
            for x1, y1, x2, y2 in edges
            if (y1 > y) != (y2 > y)
        )
        spans.extend(
            ((right - left) / 2.0, (left + right) / 2.0, y)
            for left, right in zip(crossings[::2], crossings[1::2], strict=True)
        )
    return spans


def rotate_position_coords(
    pos: list,
    deg: float,
    is_area: bool = False,
    is_curved: bool = False,
    is_linear: bool = False,
    linear_geom: ILinearGeometry = None,
) -> list:
    n = len(pos) // 2
    if n < 1:
        return list(pos)
    if is_curved and len(pos) >= _CURVED_POSITION_LENGTH and linear_geom is not None:
        rx = list(pos[:6])
        rx[0], rx[1], rx[2], rx[3], rx[4], rx[5] = linear_geom.proc_curved_pos(
            pos, rx[0], rx[1], rx[2], rx[3], rx[4], rx[5]
        )
        cx, cy = rx[4], rx[5]
        rad = math.radians(deg)
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        result = list(pos)
        for i in range(2):
            dx, dy = pos[i * 2] - cx, pos[i * 2 + 1] - cy
            result[i * 2] = cx + dx * cos_r - dy * sin_r
            result[i * 2 + 1] = cy + dx * sin_r + dy * cos_r
        return result
    if is_linear and n >= _MIN_LINE_POINTS:
        rotate_n = 2
        cx = (pos[0] + pos[2]) / 2
        cy = (pos[1] + pos[3]) / 2
    elif is_area and n >= _MIN_POLYGON_POINTS:
        rotate_n = n
        cx, cy = polygon_centroid(pos, n)
    else:
        rotate_n = n
        xs = [pos[i * 2] for i in range(n)]
        ys = [pos[i * 2 + 1] for i in range(n)]
        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
    rad = math.radians(deg)
    cos_r, sin_r = math.cos(rad), math.sin(rad)
    result = list(pos)
    for i in range(rotate_n):
        dx, dy = pos[i * 2] - cx, pos[i * 2 + 1] - cy
        result[i * 2] = cx + dx * cos_r - dy * sin_r
        result[i * 2 + 1] = cy + dx * sin_r + dy * cos_r
    return result


def rotate_points_around(
    pos: list, deg: float, center_x: float, center_y: float
) -> list:
    n = len(pos) // 2
    if n < 1:
        return list(pos)
    rad = math.radians(deg)
    cos_r, sin_r = math.cos(rad), math.sin(rad)
    result = list(pos)
    for i in range(n):
        dx = pos[i * 2] - center_x
        dy = pos[i * 2 + 1] - center_y
        result[i * 2] = center_x + dx * cos_r - dy * sin_r
        result[i * 2 + 1] = center_y + dx * sin_r + dy * cos_r
    return result


@dataclass(frozen=True)
class BoxTurn:
    degrees: float = 0.0
    center_x: float = 0.0
    center_y: float = 0.0

    def transform(self) -> QTransform:
        return (
            QTransform()
            .translate(self.center_x, self.center_y)
            .rotate(self.degrees)
            .translate(-self.center_x, -self.center_y)
        )


def annotation_box_turn(annotation: BidAnnotation, position: list[float]) -> BoxTurn:
    if annotation.is_namedview or (
        (annotation.is_rect or annotation.is_highlight)
        and len(position) < _BOX_CORNERS_WITH_ROTATION_LENGTH
    ):
        return BoxTurn()
    index = annotation_rotation_index(annotation.annotation_type, position)
    if index is None or not position[index]:
        return BoxTurn()
    radians = position[index]
    if annotation.is_text:
        return BoxTurn(math.degrees(radians), position[0], position[1])
    return BoxTurn(
        math.degrees(radians),
        (position[0] + position[2]) / 2.0,
        (position[1] + position[3]) / 2.0,
    )


def turn_annotation_box(
    annotation: BidAnnotation, position: list[float], turn: BoxTurn, degrees: float
) -> list[float]:
    point_values = _POINT_COORDINATE_COUNT if annotation.is_text else len(position)
    return [
        *rotate_points_around(
            position[:point_values], degrees, turn.center_x, turn.center_y
        ),
        *position[point_values:],
    ]


def mirror_points_around(
    pos: list, center_x: float, center_y: float, horizontal: bool
) -> list:
    n = len(pos) // 2
    if n < 1:
        return list(pos)
    result = list(pos)
    for i in range(n):
        if horizontal:
            result[i * 2] = (2.0 * center_x) - pos[i * 2]
        else:
            result[i * 2 + 1] = (2.0 * center_y) - pos[i * 2 + 1]
    return result


def mirror_position_coords(
    pos: list,
    center_x: float,
    center_y: float,
    horizontal: bool,
    *,
    is_curved: bool = False,
) -> list:
    result = mirror_points_around(pos, center_x, center_y, horizontal)
    if is_curved and len(result) >= _POSITION_WITH_CURVE_LENGTH:
        result[6] = -pos[6]
    return result
