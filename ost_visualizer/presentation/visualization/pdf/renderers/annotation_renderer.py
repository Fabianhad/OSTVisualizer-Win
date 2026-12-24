import math
from collections.abc import Sequence
from typing import Any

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
from .....domain.entities.hotlink import build_hotlink_from_annotation
from .....domain.services.dimension_format_service import inches_to_display

_TWO_POINT_POSITION_LENGTH = 4
_BOUNDING_BOX_POINT_COUNT = 2
_RECT_CORNER_COUNT = 4
_MIN_CLOUD_POINTS = 2
_CLOSED_POLYGON_TOLERANCE = 1e-6
_QUARTER_ARC_TOLERANCE = 1e-6
_MIN_SEGMENT_LENGTH = 1e-9
_TEXT_POSITION_WITH_ROTATION_LENGTH = 5
_QUAD_POSITION_LENGTH = 8
_POINT_COORDINATE_COUNT = 2
_MIN_POLYGON_POINTS = 3
_MIN_PERIMETER_POINTS = 2
_MAX_UPRIGHT_TEXT_ANGLE = 90.0
_HALF_TURN_DEGREES = 180.0
_FULL_TURN_DEGREES = 360.0


Point = tuple[float, float]
Segment = tuple[float, float, float, float]
CLOUD_SCALLOP_MIN_RADIUS = 15.0
CLOUD_SCALLOP_MAX_RADIUS = 50.0
CLOUD_SCALLOP_SIZE_SCALE = 0.25
HIGHLIGHT_OPACITY = 1.0
_BLUEBEAM_HIGHLIGHT_CURVE_DIVISOR = 4.2426


def highlight_position_coordinates(position: Sequence[float]) -> list[float]:
    coordinate_count = len(position) - len(position) % 2
    if coordinate_count < _TWO_POINT_POSITION_LENGTH:
        return []
    return list(position[:coordinate_count])


def _normal_from_line(p1: Point, p2: Point, length: float) -> Point:
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    line_length = math.hypot(dx, dy)
    if line_length == 0.0:
        return p1
    return (
        p1[0] + length * dy / line_length,
        p1[1] - length * dx / line_length,
    )


def _ordered_highlight_quad(points: list[Point]) -> tuple[Point, Point, Point, Point]:
    center_x = sum(point[0] for point in points) / 4.0
    center_y = sum(point[1] for point in points) / 4.0
    boundary = sorted(
        points,
        key=lambda point: math.atan2(point[1] - center_y, point[0] - center_x),
    )
    first_axis = math.hypot(
        boundary[1][0] - boundary[0][0],
        boundary[1][1] - boundary[0][1],
    ) + math.hypot(
        boundary[3][0] - boundary[2][0],
        boundary[3][1] - boundary[2][1],
    )
    second_axis = math.hypot(
        boundary[2][0] - boundary[1][0],
        boundary[2][1] - boundary[1][1],
    ) + math.hypot(
        boundary[0][0] - boundary[3][0],
        boundary[0][1] - boundary[3][1],
    )
    if first_axis >= second_axis:
        return boundary[0], boundary[1], boundary[3], boundary[2]
    return boundary[1], boundary[2], boundary[0], boundary[3]


def canonical_highlight_quads(
    points: list[Point],
) -> list[tuple[Point, Point, Point, Point]]:
    if len(points) < _BOUNDING_BOX_POINT_COUNT:
        return []
    if len(points) == _BOUNDING_BOX_POINT_COUNT:
        min_x = min(point[0] for point in points)
        max_x = max(point[0] for point in points)
        min_y = min(point[1] for point in points)
        max_y = max(point[1] for point in points)
        return [((min_x, min_y), (max_x, min_y), (min_x, max_y), (max_x, max_y))]
    if len(points) % 4 != 0:
        return []
    groups = [points[index : index + 4] for index in range(0, len(points), 4)]
    return [_ordered_highlight_quad(group) for group in groups]


def calculate_highlight_quad_path(
    quad: tuple[Point, Point, Point, Point],
) -> tuple[Point, Point, Point, Point, Point, Point, Point, Point]:
    top_left, top_right, bottom_left, bottom_right = quad
    curve_normal = (
        math.hypot(
            top_left[0] - bottom_left[0],
            top_left[1] - bottom_left[1],
        )
        / _BLUEBEAM_HIGHLIGHT_CURVE_DIVISOR
    )
    right_control_1 = _normal_from_line(
        _normal_from_line(top_right, top_left, -curve_normal),
        top_right,
        curve_normal,
    )
    right_control_2 = _normal_from_line(
        _normal_from_line(bottom_right, bottom_left, curve_normal),
        bottom_right,
        -curve_normal,
    )
    left_control_1 = _normal_from_line(
        _normal_from_line(bottom_left, bottom_right, -curve_normal),
        bottom_left,
        curve_normal,
    )
    left_control_2 = _normal_from_line(
        _normal_from_line(top_left, top_right, curve_normal),
        top_left,
        -curve_normal,
    )
    return (
        top_left,
        top_right,
        right_control_1,
        right_control_2,
        bottom_right,
        bottom_left,
        left_control_1,
        left_control_2,
    )


def create_cloud_path_points(
    points: list[Point], intensity: float = 2.0
) -> list[tuple[Point, Point, Point]]:
    if len(points) < _MIN_CLOUD_POINTS:
        return []
    pts = list(points)
    if (
        abs(pts[0][0] - pts[-1][0]) > _CLOSED_POLYGON_TOLERANCE
        or abs(pts[0][1] - pts[-1][1]) > _CLOSED_POLYGON_TOLERANCE
    ):
        pts.append(pts[0])
    pts = _ensure_clockwise(pts)
    edges = _polygon_perimeter_edges(pts)
    if not edges:
        return []
    avg_e = sum(e[2] for e in edges) / len(edges)
    cloud_radius = calculate_cloud_scallop_radius(avg_e, intensity)
    perimeter = sum(e[2] for e in edges)
    step = 3.25 * cloud_radius
    n_samples = max(6, math.ceil(perimeter / step))
    cloudy_bases = _sample_along_perimeter(pts, n_samples)
    if len(cloudy_bases) < _MIN_CLOUD_POINTS:
        return []
    centers = _compute_centers_from_samples(cloudy_bases, cloud_radius, invert=False)
    segments = []
    n = len(cloudy_bases)
    for k in range(n):
        start = cloudy_bases[k]
        end = cloudy_bases[(k + 1) % n]
        center = centers[(k + 1) % n]
        r = _length(center, start)
        a_start = math.atan2(start[1] - center[1], start[0] - center[0])
        a_end = math.atan2(end[1] - center[1], end[0] - center[0])
        while a_end < a_start:
            a_end += 2 * math.pi
        if a_end - a_start > math.pi:
            a_end -= 2 * math.pi
        bezier_segments = _arc_to_bezier(center, r, a_start, a_end)
        for cp1, cp2, pt in bezier_segments:
            segments.append((start if k == 0 else None, cp1, cp2, pt))
    return segments


def calculate_cloud_scallop_radius(avg_edge_length: float, intensity: float) -> float:
    base_radius = max(
        CLOUD_SCALLOP_MIN_RADIUS,
        min(avg_edge_length * intensity / 3, CLOUD_SCALLOP_MAX_RADIUS),
    )
    return base_radius * CLOUD_SCALLOP_SIZE_SCALE


def format_dimension_distance(distance_inches: float) -> str:
    display = inches_to_display(distance_inches, metric=False)
    if not display:
        return ""
    if "'" not in display:
        return display
    feet_part, inch_part = display.split("'", 1)
    inch_part = inch_part.strip()
    if not inch_part:
        return f"{feet_part}'"
    return f"{feet_part}' - {inch_part}"


def calculate_dimension_segments(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    tick_length: float,
) -> list[Segment]:
    length = math.hypot(x2 - x1, y2 - y1)
    if length <= _MIN_SEGMENT_LENGTH:
        return []
    nx = -(y2 - y1) / length
    ny = (x2 - x1) / length
    half_tick = tick_length / 2.0
    return [
        (x1, y1, x2, y2),
        (
            x1 - nx * half_tick,
            y1 - ny * half_tick,
            x1 + nx * half_tick,
            y1 + ny * half_tick,
        ),
        (
            x2 - nx * half_tick,
            y2 - ny * half_tick,
            x2 + nx * half_tick,
            y2 + ny * half_tick,
        ),
    ]


def upright_label_angle(dx: float, dy: float) -> float:
    angle = math.degrees(math.atan2(dy, dx))
    if abs(angle) > _MAX_UPRIGHT_TEXT_ANGLE:
        angle += _HALF_TURN_DEGREES
    return angle


def text_angle_on_page(
    angle: float, page_rotation: float, *, flip_x: bool, flip_y: bool
) -> float:
    if flip_x != flip_y:
        angle = -angle
    if flip_y:
        angle += _HALF_TURN_DEGREES
    return (angle - page_rotation) % _FULL_TURN_DEGREES


def calculate_dimension_geometry(
    annotation: BidAnnotation,
    position: list[float],
    transform_func,
) -> dict[str, Any] | None:
    if len(position) < _TWO_POINT_POSITION_LENGTH:
        return None
    tx_position = transform_func(position)
    if len(tx_position) < _TWO_POINT_POSITION_LENGTH:
        return None
    distance = math.hypot(position[2] - position[0], position[3] - position[1])
    return {
        "x1": tx_position[0],
        "y1": tx_position[1],
        "x2": tx_position[2],
        "y2": tx_position[3],
        "label": format_dimension_distance(distance),
        "font_name": annotation.properties.get("FontName", "Arial"),
        "font_size": annotation.properties.get("FontSize", 10),
        "font_bold": annotation.properties.get("FontBold", False),
        "font_italic": annotation.properties.get("FontItalic", False),
        "font_underline": annotation.properties.get("FontUnderline", False),
    }


def _pairs(coords) -> list[Point]:
    return [(coords[i], coords[i + 1]) for i in range(0, len(coords) - 1, 2)]


def _point_list_geometry(annotation, position, tx_position, transform_func) -> dict:
    if annotation.annotation_type == ANNOTATION_TYPE_INK:
        start = 1 if len(position) % 2 == 1 else 0
        coords = position[start:]
        tx_ink = transform_func(coords)
        points = _pairs(tx_ink)
    else:
        points = _pairs(tx_position)
    return {"points": points}


def _highlight_geometry(annotation, position, tx_position, transform_func) -> dict:
    del annotation, tx_position
    coordinates = highlight_position_coordinates(position)
    if not coordinates:
        return {}
    tx_coords = transform_func(coordinates)
    return {"highlight": {"points": _pairs(tx_coords)}}


def _oval_geometry(points: list[Point], position, has_rotation: bool) -> dict:
    if len(points) < _BOUNDING_BOX_POINT_COUNT:
        return {}
    cx = (points[0][0] + points[1][0]) / 2
    cy = (points[0][1] + points[1][1]) / 2
    stored_rad = position[-1] if has_rotation else 0.0
    cos_r, sin_r = math.cos(stored_rad), math.sin(stored_rad)
    unrot = []
    for p in points[:2]:
        dx, dy = p[0] - cx, p[1] - cy
        unrot.append((cx + dx * cos_r + dy * sin_r, cy - dx * sin_r + dy * cos_r))
    w = abs(unrot[1][0] - unrot[0][0])
    h = abs(unrot[1][1] - unrot[0][1])
    return {
        "oval": {
            "cx": cx,
            "cy": cy,
            "w": w,
            "h": h,
            "rotation_deg": math.degrees(stored_rad),
        }
    }


def _rect_geometry(points: list[Point], position, has_rotation: bool) -> dict:
    if len(points) >= _RECT_CORNER_COUNT:
        rotation_deg = math.degrees(position[-1]) if has_rotation else 0.0
        return {"shape": {"corners": points[:4], "rotation": rotation_deg}}
    if len(points) >= _BOUNDING_BOX_POINT_COUNT:
        return {
            "bounds": {
                "min_x": min(p[0] for p in points),
                "max_x": max(p[0] for p in points),
                "min_y": min(p[1] for p in points),
                "max_y": max(p[1] for p in points),
            }
        }
    return {}


def _box_geometry(annotation, position, tx_position, transform_func) -> dict:
    del tx_position
    if len(position) < _TWO_POINT_POSITION_LENGTH:
        return {}
    has_rotation = len(position) % 2 == 1
    n_coords = len(position) - 1 if has_rotation else len(position)
    tx_coords = transform_func(position[:n_coords])
    points = _pairs(tx_coords)
    if annotation.annotation_type == ANNOTATION_TYPE_OVAL:
        return _oval_geometry(points, position, has_rotation)
    return _rect_geometry(points, position, has_rotation)


def _line_geometry(annotation, position, tx_position, transform_func) -> dict:
    del annotation, position, transform_func
    if len(tx_position) < _TWO_POINT_POSITION_LENGTH:
        return {}
    return {
        "line": {
            "x1": tx_position[0],
            "y1": tx_position[1],
            "x2": tx_position[2],
            "y2": tx_position[3],
        }
    }


def _dimension_entry(annotation, position, tx_position, transform_func) -> dict:
    del tx_position
    dimension = calculate_dimension_geometry(annotation, position, transform_func)
    return {"dimension": dimension} if dimension else {}


def _text_geometry(annotation, position, tx_position, transform_func) -> dict:
    del tx_position, transform_func
    if len(position) < _TWO_POINT_POSITION_LENGTH:
        return {}
    return {
        "text": {
            "content": annotation.properties.get("Text", ""),
            "center_x": position[0],
            "center_y": position[1],
            "box_width": position[2],
            "box_height": position[3],
            "rotation": math.degrees(position[4])
            if len(position) >= _TEXT_POSITION_WITH_ROTATION_LENGTH
            else 0,
            "font_name": annotation.properties.get("FontName", "Arial"),
            "font_size": annotation.properties.get("FontSize", 12),
            "font_bold": annotation.properties.get("FontBold", False),
            "font_italic": annotation.properties.get("FontItalic", False),
            "font_underline": annotation.properties.get("FontUnderline", False),
            "text_align": annotation.properties.get("TextAlign", 0),
        }
    }


def _named_view_geometry(annotation, position, tx_position, transform_func) -> dict:
    del position, transform_func
    if len(tx_position) < _QUAD_POSITION_LENGTH:
        return {}
    points = [(tx_position[i], tx_position[i + 1]) for i in range(0, 8, 2)]
    min_x = min(p[0] for p in points)
    max_x = max(p[0] for p in points)
    min_y = min(p[1] for p in points)
    max_y = max(p[1] for p in points)
    return {
        "namedview": {
            "content": annotation.properties.get("Text", ""),
            "min_x": min_x,
            "min_y": min_y,
            "max_x": max_x,
            "max_y": max_y,
            "width": max_x - min_x,
            "height": max_y - min_y,
        }
    }


def _hotlink_geometry(annotation, position, tx_position, transform_func) -> dict:
    del position, transform_func
    if len(tx_position) < _POINT_COORDINATE_COUNT:
        return {}
    hotlink = build_hotlink_from_annotation(annotation)
    if not hotlink:
        return {}
    return {
        "hotlink": {
            "uid": hotlink.uid,
            "bid_page_uid": hotlink.bid_page_uid,
            "center_x": tx_position[0],
            "center_y": tx_position[1],
            "target_view_uid": hotlink.target_view_uid,
            "color": hotlink.color,
            "width": hotlink.width,
        }
    }


_GEOMETRY_BUILDERS = {
    ANNOTATION_TYPE_CLOUD: _point_list_geometry,
    ANNOTATION_TYPE_POLYGON: _point_list_geometry,
    ANNOTATION_TYPE_INK: _point_list_geometry,
    ANNOTATION_TYPE_HIGHLIGHT: _highlight_geometry,
    ANNOTATION_TYPE_OVAL: _box_geometry,
    ANNOTATION_TYPE_RECT: _box_geometry,
    ANNOTATION_TYPE_LINE: _line_geometry,
    ANNOTATION_TYPE_ARROW: _line_geometry,
    ANNOTATION_TYPE_DIMENSION: _dimension_entry,
    ANNOTATION_TYPE_TEXT: _text_geometry,
    ANNOTATION_TYPE_NAMED_VIEW: _named_view_geometry,
    ANNOTATION_TYPE_HOTLINK: _hotlink_geometry,
}


def calculate_annotation_geometry(
    annotation: BidAnnotation,
    transform_func,
) -> dict[str, Any] | None:
    position = annotation.position
    if not position:
        return None
    anno_type = annotation.annotation_type
    tx_position = transform_func(position)
    result = {
        "type": anno_type,
        "color": annotation.color,
        "width": annotation.width,
        "transformed_position": tx_position,
    }
    builder = _GEOMETRY_BUILDERS.get(anno_type)
    if builder is not None:
        result.update(builder(annotation, position, tx_position, transform_func))
    return result


def _length(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _midpoint(a: Point, b: Point) -> Point:
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)


def _normalize(vx: float, vy: float) -> Point:
    L = math.hypot(vx, vy)
    if L == 0:
        return (0.0, 0.0)
    return (vx / L, vy / L)


def _ensure_clockwise(pts: list[Point]) -> list[Point]:
    if len(pts) < _MIN_POLYGON_POINTS:
        return pts
    area = sum(
        pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
        for i in range(len(pts))
    )
    return pts[::-1] if area < 0 else pts


def _polygon_perimeter_edges(pts: list[Point]) -> list[tuple[Point, Point, float]]:
    if len(pts) < _MIN_PERIMETER_POINTS:
        return []
    edges = []
    n = len(pts)
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        L = _length(a, b)
        if L > _MIN_SEGMENT_LENGTH:
            edges.append((a, b, L))
    return edges


def _sample_along_perimeter(pts: list[Point], n_samples: int) -> list[Point]:
    edges = _polygon_perimeter_edges(pts)
    if not edges:
        return []
    perimeter = sum(e[2] for e in edges)
    samples = []
    for k in range(n_samples):
        t = (k * perimeter) / n_samples
        acc = 0.0
        for a, b, L in edges:
            if acc + L >= t:
                local = (t - acc) / L
                x = a[0] + (b[0] - a[0]) * local
                y = a[1] + (b[1] - a[1]) * local
                samples.append((x, y))
                break
            acc += L
    return samples


def _compute_centers_from_samples(
    samples: list[Point], radius: float, invert: bool
) -> list[Point]:
    n = len(samples)
    arr: list[Point] = [(0.0, 0.0)] * n
    for i in range(n):
        A = samples[i]
        B = samples[(i + 1) % n]
        mid = _midpoint(A, B)
        half_chord = _length(A, B) * 0.5
        inside = max(0.0, radius * radius - half_chord * half_chord)
        offset = math.sqrt(inside)
        dx = B[0] - A[0]
        dy = B[1] - A[1]
        tx, ty = _normalize(dx, dy)
        nx, ny = -ty, tx
        if invert:
            nx, ny = -nx, -ny
        cx = mid[0] + nx * offset
        cy = mid[1] + ny * offset
        arr[(i + 1) % n] = (cx, cy)
    return arr


def _arc_to_bezier(
    center: Point, radius: float, start_angle: float, end_angle: float
) -> list[tuple[Point, Point, Point]]:
    kappa = 0.5522847498
    while end_angle < start_angle:
        end_angle += 2 * math.pi
    angle_span = end_angle - start_angle
    num_segments = max(1, math.ceil(abs(angle_span) / (math.pi / 2)))
    segment_angle = angle_span / num_segments
    segments = []
    cx, cy = center
    for i in range(num_segments):
        a1 = start_angle + i * segment_angle
        a2 = a1 + segment_angle
        cos_a1 = math.cos(a1)
        sin_a1 = math.sin(a1)
        cos_a2 = math.cos(a2)
        sin_a2 = math.sin(a2)
        x1 = cx + radius * cos_a1
        y1 = cy + radius * sin_a1
        x2 = cx + radius * cos_a2
        y2 = cy + radius * sin_a2
        if abs(segment_angle - math.pi / 2) > _QUARTER_ARC_TOLERANCE:
            d = radius * kappa * math.tan(segment_angle / 4) / math.tan(math.pi / 8)
        else:
            d = radius * kappa
        cp1_x = x1 - d * sin_a1
        cp1_y = y1 + d * cos_a1
        cp2_x = x2 + d * sin_a2
        cp2_y = y2 - d * cos_a2
        segments.append(((cp1_x, cp1_y), (cp2_x, cp2_y), (x2, y2)))
    return segments
