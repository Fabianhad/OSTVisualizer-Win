import math
from dataclasses import dataclass

from ...shared.texts import (
    UOM_SERVICE_LABEL_AREA,
    UOM_SERVICE_LABEL_AREA_COUNTS,
    UOM_SERVICE_LABEL_AREA_IGNORE_BACKOUT_AREAS,
    UOM_SERVICE_LABEL_AREA_MINUS_ATTACHMENTS,
    UOM_SERVICE_LABEL_COUNT,
    UOM_SERVICE_LABEL_GRID_LENGTH_VISIBLE,
    UOM_SERVICE_LABEL_LENGTH,
    UOM_SERVICE_LABEL_PERIMETER,
    UOM_SERVICE_LABEL_PERIMETER_PLUS_ATTACHMENTS_PERIMETER,
    UOM_SERVICE_LABEL_PERIMETER_WITHOUT_BACKOUT_PERIMETERS,
    UOM_SERVICE_LABEL_SEGMENT_COUNT,
    UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDE_DUCT,
    UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES,
    UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES_TOP_AND_BOTTOM,
    UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_ENDS,
    UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_SIDES,
    UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_WIDTH_SIDES,
    UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_END,
    UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_SIDE,
    UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_WIDTH_SIDE,
    UOM_SERVICE_LABEL_SURFACE_AREA_TOP_AND_BOTTOM,
    UOM_SERVICE_LABEL_SURFACE_AREA_TOP_OR_BOTTOM,
    UOM_SERVICE_LABEL_TILE_COUNT_AVERAGE,
    UOM_SERVICE_LABEL_TILE_COUNT_VISIBLE,
    UOM_SERVICE_LABEL_TOTAL_HEIGHT,
    UOM_SERVICE_LABEL_VOLUME,
    UOM_SERVICE_LABEL_VOLUME_IGNORE_BACKOUT_VOLUME,
    UOM_SERVICE_LABEL_VOLUME_MINUS_ATTACHMENTS,
)
from ..entities.condition import Condition
from .dimension_format_service import MM_PER_INCH

CALC_SEGMENT_COUNT = 2
CALC_LINEAR_SINGLE_SIDE = 3
CALC_LINEAR_SINGLE_END = 7
CALC_LINEAR_ALL_SIDES_DUCT = 9
CALC_AREA_MINUS_ATTACHMENTS = 12
CALC_COUNT_PERIMETER = 13
CALC_PERIMETER_WITHOUT_BACKOUTS = 14
CALC_GRID_LENGTH_VISIBLE = 16
CALC_TILE_COUNT_AVERAGE = 17
CALC_TILE_COUNT_VISIBLE = 18
CALC_AREA_COUNTS = 19
CALC_VOLUME_MINUS_ATTACHMENTS = 22
CALC_PERIMETER_PLUS_ATTACHMENTS = 33
CALC_AREA_IGNORE_BACKOUTS = 34
CALC_VOLUME_IGNORE_BACKOUTS = 35
_MIN_POLYGON_VERTICES = 3
_MIN_PERIMETER_VERTICES = 2
_CURVED_POSITION_WITH_OFFSET_LENGTH = 7
_PARALLEL_SLOPE_EPSILON = 1e-10
_ARC_RADIUS_TOLERANCE = 0.1
_MIN_LINEAR_POSITION_LENGTH = 4
_CURVED_POSITION_LENGTH = 6


UOM_EACH = 0
UOM_INCHES = 1
UOM_LINEAR_FEET = 2
UOM_LINEAR_YARDS = 3
UOM_SQUARE_INCHES = 4
UOM_SQUARE_FEET = 5
UOM_SQUARE_YARDS = 6
UOM_SQUARE_ROOFING = 7
UOM_CUBIC_FEET = 8
UOM_CUBIC_YARDS = 9
UOM_MM = 11
UOM_MM2 = 12
UOM_M = 13
UOM_M2 = 14
UOM_MM3 = 15
UOM_M3 = 16
CALC_TOP_BOTTOM = 5
CALC_TOP_AND_BOTTOM = 6
CALC_LINEAR_LENGTH = 1
CALC_LINEAR_BOTH_SIDES = 4
CALC_LINEAR_BOTH_ENDS = 8
CALC_AREA = 11
CALC_AREA_PERIMETER = 15
CALC_VOLUME = 20
CALC_AREA_VOLUME = 21
CALC_COUNT = 23
CALC_HEIGHT_OR_LENGTH = 24
CALC_WIDTH_SIDE = 25
CALC_BOTH_WIDTH_SIDES = 26
CALC_DEPTH_SIDE = 27
CALC_BOTH_DEPTH_SIDES = 28
CALC_ALL_SIDES = 29
CALC_ALL_SIDES_PLUS_TB = 30
UOM_LABELS = {
    UOM_EACH: "EA",
    UOM_INCHES: "IN",
    UOM_LINEAR_FEET: "LF",
    UOM_LINEAR_YARDS: "LY",
    UOM_SQUARE_INCHES: "IN²",
    UOM_SQUARE_FEET: "SF",
    UOM_SQUARE_YARDS: "SY",
    UOM_SQUARE_ROOFING: "SQ",
    UOM_CUBIC_FEET: "CF",
    UOM_CUBIC_YARDS: "CY",
    UOM_MM: "mm",
    UOM_MM2: "mm²",
    UOM_M: "m",
    UOM_M2: "m²",
    UOM_MM3: "mm³",
    UOM_M3: "m³",
}
_METRIC_UOMS = frozenset({UOM_MM, UOM_MM2, UOM_M, UOM_M2, UOM_MM3, UOM_M3})


def get_uom_label(code: int) -> str:
    return UOM_LABELS.get(code, "")


def is_metric_uom(code: int) -> bool:
    return code in _METRIC_UOMS


COUNT_QUANTITY_OPTIONS: list[tuple[int, str]] = [
    (CALC_COUNT, UOM_SERVICE_LABEL_COUNT),
    (CALC_HEIGHT_OR_LENGTH, UOM_SERVICE_LABEL_TOTAL_HEIGHT),
    (13, UOM_SERVICE_LABEL_PERIMETER),
    (CALC_TOP_BOTTOM, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_OR_BOTTOM),
    (CALC_TOP_AND_BOTTOM, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_AND_BOTTOM),
    (CALC_WIDTH_SIDE, UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_WIDTH_SIDE),
    (CALC_BOTH_WIDTH_SIDES, UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_WIDTH_SIDES),
    (CALC_ALL_SIDES, UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES),
    (CALC_ALL_SIDES_PLUS_TB, UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDES_TOP_AND_BOTTOM),
    (CALC_VOLUME, UOM_SERVICE_LABEL_VOLUME),
]
LINEAR_QUANTITY_OPTIONS: list[tuple[int, str]] = [
    (CALC_LINEAR_LENGTH, UOM_SERVICE_LABEL_LENGTH),
    (2, UOM_SERVICE_LABEL_SEGMENT_COUNT),
    (3, UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_SIDE),
    (CALC_LINEAR_BOTH_SIDES, UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_SIDES),
    (CALC_TOP_BOTTOM, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_OR_BOTTOM),
    (CALC_TOP_AND_BOTTOM, UOM_SERVICE_LABEL_SURFACE_AREA_TOP_AND_BOTTOM),
    (7, UOM_SERVICE_LABEL_SURFACE_AREA_SINGLE_END),
    (CALC_LINEAR_BOTH_ENDS, UOM_SERVICE_LABEL_SURFACE_AREA_BOTH_ENDS),
    (9, UOM_SERVICE_LABEL_SURFACE_AREA_ALL_SIDE_DUCT),
    (CALC_VOLUME, UOM_SERVICE_LABEL_VOLUME),
]
AREA_QUANTITY_OPTIONS: list[tuple[int, str]] = [
    (CALC_AREA, UOM_SERVICE_LABEL_AREA),
    (34, UOM_SERVICE_LABEL_AREA_IGNORE_BACKOUT_AREAS),
    (12, UOM_SERVICE_LABEL_AREA_MINUS_ATTACHMENTS),
    (CALC_AREA_PERIMETER, UOM_SERVICE_LABEL_PERIMETER),
    (14, UOM_SERVICE_LABEL_PERIMETER_WITHOUT_BACKOUT_PERIMETERS),
    (33, UOM_SERVICE_LABEL_PERIMETER_PLUS_ATTACHMENTS_PERIMETER),
    (16, UOM_SERVICE_LABEL_GRID_LENGTH_VISIBLE),
    (17, UOM_SERVICE_LABEL_TILE_COUNT_AVERAGE),
    (18, UOM_SERVICE_LABEL_TILE_COUNT_VISIBLE),
    (19, UOM_SERVICE_LABEL_AREA_COUNTS),
    (CALC_AREA_VOLUME, UOM_SERVICE_LABEL_VOLUME),
    (35, UOM_SERVICE_LABEL_VOLUME_IGNORE_BACKOUT_VOLUME),
    (22, UOM_SERVICE_LABEL_VOLUME_MINUS_ATTACHMENTS),
]
_COUNT_UOMS: list[tuple[int, str]] = [(UOM_EACH, "EA")]
_LENGTH_UOMS: list[tuple[int, str]] = [
    (UOM_LINEAR_FEET, "LF"),
    (UOM_LINEAR_YARDS, "LY"),
    (UOM_INCHES, "IN"),
]
_AREA_UOMS: list[tuple[int, str]] = [
    (UOM_SQUARE_FEET, "SF"),
    (UOM_SQUARE_YARDS, "SY"),
    (UOM_SQUARE_ROOFING, "SQ"),
    (UOM_SQUARE_INCHES, "IN²"),
]
_VOLUME_UOMS: list[tuple[int, str]] = [
    (UOM_CUBIC_FEET, "CF"),
    (UOM_CUBIC_YARDS, "CY"),
]
_LENGTH_UOMS_METRIC: list[tuple[int, str]] = [
    (UOM_M, "m"),
    (UOM_MM, "mm"),
]
_AREA_UOMS_METRIC: list[tuple[int, str]] = [
    (UOM_M2, "m²"),
    (UOM_MM2, "mm²"),
]
_VOLUME_UOMS_METRIC: list[tuple[int, str]] = [
    (UOM_M3, "m³"),
    (UOM_MM3, "mm³"),
]
_CALC_COUNT = {CALC_COUNT, 2, 17, 18, 19}
_CALC_LENGTH = {
    CALC_LINEAR_LENGTH,
    CALC_HEIGHT_OR_LENGTH,
    13,
    14,
    CALC_AREA_PERIMETER,
    16,
    33,
}
_CALC_AREA = {
    CALC_TOP_BOTTOM,
    CALC_TOP_AND_BOTTOM,
    CALC_WIDTH_SIDE,
    CALC_BOTH_WIDTH_SIDES,
    CALC_DEPTH_SIDE,
    CALC_BOTH_DEPTH_SIDES,
    CALC_ALL_SIDES,
    CALC_ALL_SIDES_PLUS_TB,
    3,
    CALC_LINEAR_BOTH_SIDES,
    7,
    CALC_LINEAR_BOTH_ENDS,
    9,
    CALC_AREA,
    12,
    34,
}
_CALC_VOLUME = {CALC_VOLUME, CALC_AREA_VOLUME, 22, 35}


def get_valid_uoms_for_calc_type(
    calc_type: int, metric: bool = False
) -> list[tuple[int, str]]:
    if calc_type in _CALC_COUNT or calc_type == 0:
        return _COUNT_UOMS
    if calc_type in _CALC_LENGTH:
        return _LENGTH_UOMS_METRIC if metric else _LENGTH_UOMS
    if calc_type in _CALC_VOLUME:
        return _VOLUME_UOMS_METRIC if metric else _VOLUME_UOMS
    if calc_type in _CALC_AREA:
        return _AREA_UOMS_METRIC if metric else _AREA_UOMS
    return _LENGTH_UOMS_METRIC if metric else _LENGTH_UOMS


def get_quantity_options_for_type(
    condition_type: int,
) -> list[tuple[int, str]]:
    if condition_type == Condition.TYPE_COUNT:
        return COUNT_QUANTITY_OPTIONS
    if condition_type == Condition.TYPE_LINEAR:
        return LINEAR_QUANTITY_OPTIONS
    if condition_type == Condition.TYPE_AREA:
        return AREA_QUANTITY_OPTIONS
    return COUNT_QUANTITY_OPTIONS


_MM2_PER_SQIN = MM_PER_INCH * MM_PER_INCH
_MM3_PER_CUIN = _MM2_PER_SQIN * MM_PER_INCH
_UOM_DIVISORS = {
    UOM_EACH: 1.0,
    UOM_INCHES: 1.0,
    UOM_LINEAR_FEET: 12.0,
    UOM_LINEAR_YARDS: 36.0,
    UOM_SQUARE_INCHES: 1.0,
    UOM_SQUARE_FEET: 144.0,
    UOM_SQUARE_YARDS: 1296.0,
    UOM_SQUARE_ROOFING: 14400.0,
    UOM_CUBIC_FEET: 1728.0,
    UOM_CUBIC_YARDS: 46656.0,
    UOM_MM: 1.0 / MM_PER_INCH,
    UOM_M: 1000.0 / MM_PER_INCH,
    UOM_MM2: 1.0 / _MM2_PER_SQIN,
    UOM_M2: 1_000_000.0 / _MM2_PER_SQIN,
    UOM_MM3: 1.0 / _MM3_PER_CUIN,
    UOM_M3: 1_000_000_000.0 / _MM3_PER_CUIN,
}


def calculate_net_area_sf(
    position: list[float],
    hole_positions: list[list[float]] | None = None,
) -> float:
    area_sq_in = _calc_polygon_area_sq_inches(position)
    if hole_positions:
        for hp in hole_positions:
            area_sq_in -= _calc_polygon_area_sq_inches(hp)
    return convert_to_uom(max(0.0, area_sq_in), UOM_SQUARE_FEET)


def vertices_from_position(position: list[float]) -> list[tuple[float, float]]:
    return [(position[i], position[i + 1]) for i in range(0, len(position) - 1, 2)]


def calculate_polygon_area(vertices: list[tuple[float, float]]) -> float:
    n = len(vertices)
    if n < _MIN_POLYGON_VERTICES:
        return 0.0
    area = 0.0
    origin_x, origin_y = vertices[0]
    for i in range(n):
        j = (i + 1) % n
        area += (vertices[i][0] - origin_x) * (vertices[j][1] - origin_y) - (
            vertices[j][0] - origin_x
        ) * (vertices[i][1] - origin_y)
    return abs(area) / 2.0


_UOM_IMPERIAL_TO_METRIC = {
    UOM_INCHES: UOM_M,
    UOM_LINEAR_FEET: UOM_M,
    UOM_LINEAR_YARDS: UOM_M,
    UOM_SQUARE_INCHES: UOM_M2,
    UOM_SQUARE_FEET: UOM_M2,
    UOM_SQUARE_YARDS: UOM_M2,
    UOM_SQUARE_ROOFING: UOM_M2,
    UOM_CUBIC_FEET: UOM_M3,
    UOM_CUBIC_YARDS: UOM_M3,
}
_UOM_METRIC_TO_IMPERIAL = {
    UOM_MM: UOM_LINEAR_FEET,
    UOM_M: UOM_LINEAR_FEET,
    UOM_MM2: UOM_SQUARE_FEET,
    UOM_M2: UOM_SQUARE_FEET,
    UOM_MM3: UOM_CUBIC_FEET,
    UOM_M3: UOM_CUBIC_FEET,
}


def normalize_uom_for_system(uom_code: int, metric: bool) -> int:
    if metric:
        return _UOM_IMPERIAL_TO_METRIC.get(uom_code, uom_code)
    return _UOM_METRIC_TO_IMPERIAL.get(uom_code, uom_code)


def normalize_uoms_for_system(
    uom_codes: tuple[int, ...], metric: bool
) -> tuple[int, ...]:
    return tuple(normalize_uom_for_system(code, metric) for code in uom_codes)


def normalize_uom_for_calculation(calc_type: int, uom_code: int, metric: bool) -> int:
    normalized = normalize_uom_for_system(uom_code, metric)
    if calc_type == 0:
        return normalized
    valid_uoms = get_valid_uoms_for_calc_type(calc_type, metric)
    if any(code == normalized for code, _label in valid_uoms):
        return normalized
    return valid_uoms[0][0]


def normalize_uoms_for_calculations(
    calc_types: tuple[int, ...],
    uom_codes: tuple[int, ...],
    metric: bool,
) -> tuple[int, ...]:
    return tuple(
        normalize_uom_for_calculation(calc_type, uom_code, metric)
        for calc_type, uom_code in zip(calc_types, uom_codes, strict=False)
    )


def normalize_condition_uoms_for_system(
    condition: Condition, metric: bool
) -> Condition:
    condition.uom1, condition.uom2, condition.uom3 = normalize_uoms_for_calculations(
        (
            condition.calc_type1,
            condition.calc_type2,
            condition.calc_type3,
        ),
        (condition.uom1, condition.uom2, condition.uom3),
        metric,
    )
    return condition


def convert_to_uom(raw_value: float, uom_code: int) -> float:
    divisor = _UOM_DIVISORS.get(uom_code, 1.0)
    if divisor == 0:
        return 0.0
    return raw_value / divisor


def convert_and_round_quantity(
    raw_value: float,
    uom_code: int,
    round_quantity: bool = False,
    round_up: float = 0.0,
) -> float:
    value = convert_to_uom(raw_value, uom_code)
    if round_quantity and round_up > 0:
        increment = convert_to_uom(round_up, uom_code)
        if increment > 0:
            value = math.ceil(value / increment) * increment
    return value


_COUNT_CALCULATIONS = {
    CALC_COUNT_PERIMETER: lambda width, height, depth: 2.0 * (width + depth),
    CALC_COUNT: lambda width, height, depth: 1.0,
    CALC_HEIGHT_OR_LENGTH: lambda width, height, depth: height,
    CALC_TOP_BOTTOM: lambda width, height, depth: width * depth,
    CALC_TOP_AND_BOTTOM: lambda width, height, depth: 2.0 * width * depth,
    CALC_VOLUME: lambda width, height, depth: width * depth * height,
    CALC_WIDTH_SIDE: lambda width, height, depth: width * height,
    CALC_BOTH_WIDTH_SIDES: lambda width, height, depth: 2.0 * width * height,
    CALC_DEPTH_SIDE: lambda width, height, depth: depth * height,
    CALC_BOTH_DEPTH_SIDES: lambda width, height, depth: 2.0 * depth * height,
    CALC_ALL_SIDES: lambda width, height, depth: (
        2.0 * (width * height + depth * height)
    ),
    CALC_ALL_SIDES_PLUS_TB: lambda width, height, depth: (
        2.0 * (width * height + depth * height + width * depth)
    ),
}


def _calc_raw_for_count(
    calc_type: int,
    width: float,
    height: float,
    depth: float,
) -> float:
    calculation = _COUNT_CALCULATIONS.get(calc_type)
    return 0.0 if calculation is None else calculation(width, height, depth)


def _perp_slope(dx: float, dy: float) -> float:
    if dy == 0.0:
        return math.inf
    if dx == 0.0:
        return 0.0
    return -dx / dy


def _quadratic_curve_points(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    cx: float,
    cy: float,
    segments: int,
) -> list[tuple[float, float]]:
    points = []
    for i in range(segments + 1):
        t = i / segments
        u = 1.0 - t
        points.append(
            (
                u * u * x1 + 2.0 * u * t * cx + t * t * x2,
                u * u * y1 + 2.0 * u * t * cy + t * t * y2,
            )
        )
    return points


def _process_curved_position(position: list[float]) -> tuple[float, ...]:
    x1, y1, x2, y2, cx, cy = position[:6]
    if len(position) >= _CURVED_POSITION_WITH_OFFSET_LENGTH:
        offset = -position[6]
        mid_x = (x1 + x2) * 0.5
        mid_y = (y1 + y2) * 0.5
        dx = x2 - x1
        dy = y2 - y1
        length = math.hypot(dx, dy)
        if length > 0.0:
            dx /= length
            dy /= length
            cx = mid_x - dy * offset
            cy = mid_y + dx * offset
    return x1, y1, x2, y2, cx, cy


def _calc_curve_segments(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    cx: float,
    cy: float,
) -> int:
    chord_d = math.hypot(x2 - x1, y2 - y1)
    curve_d = (math.hypot(cx - x1, cy - y1) + math.hypot(x2 - cx, y2 - cy)) * 0.8
    base = max(6, min(64, int(max(chord_d, curve_d) / 5.0)))
    if chord_d > 0.0:
        dx = x2 - x1
        dy = y2 - y1
        t = ((cx - x1) * dx + (cy - y1) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        offset = math.hypot(cx - (x1 + t * dx), cy - (y1 + t * dy))
        base += int(offset / 5.0)
    return max(6, min(64, base))


_STRAIGHT_CHORD_EPSILON = 1e-9


def _control_is_at_an_end(
    x1: float, y1: float, x2: float, y2: float, cx: float, cy: float
) -> bool:
    nearest = min(math.hypot(cx - x1, cy - y1), math.hypot(cx - x2, cy - y2))
    return nearest <= _STRAIGHT_CHORD_EPSILON * math.hypot(x2 - x1, y2 - y1)


def _straight_chord_points(
    x1: float, y1: float, x2: float, y2: float, segments: int
) -> list[tuple[float, float]]:
    points = []
    for i in range(segments + 1):
        t = i / segments
        u = 1.0 - t
        points.append((u * x1 + t * x2, u * y1 + t * y2))
    return points


def _advanced_curve_points(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    cx: float,
    cy: float,
    segments: int,
) -> list[tuple[float, float]]:
    if _control_is_at_an_end(x1, y1, x2, y2, cx, cy):
        return _straight_chord_points(x1, y1, x2, y2, segments)
    mid1_x = (x1 + cx) * 0.5
    mid1_y = (y1 + cy) * 0.5
    mid2_x = (cx + x2) * 0.5
    mid2_y = (cy + y2) * 0.5
    slope1 = _perp_slope(cx - x1, cy - y1)
    slope2 = _perp_slope(x2 - cx, y2 - cy)
    found = False
    center_x = 0.0
    center_y = 0.0
    if math.isinf(slope1):
        if not math.isinf(slope2):
            center_x = mid1_x
            center_y = mid2_y + slope2 * (mid1_x - mid2_x)
            found = True
    elif math.isinf(slope2):
        center_x = mid2_x
        center_y = mid1_y + slope1 * (mid2_x - mid1_x)
        found = True
    elif abs(slope1 - slope2) > _PARALLEL_SLOPE_EPSILON:
        center_x = (mid2_y - mid1_y + slope1 * mid1_x - slope2 * mid2_x) / (
            slope1 - slope2
        )
        center_y = mid1_y + slope1 * (center_x - mid1_x)
        found = True
    if found:
        radius1 = math.hypot(center_x - x1, center_y - y1)
        radius2 = math.hypot(center_x - x2, center_y - y2)
        radius_c = math.hypot(center_x - cx, center_y - cy)
        if (
            abs(radius1 - radius2) < _ARC_RADIUS_TOLERANCE
            and abs(radius1 - radius_c) < _ARC_RADIUS_TOLERANCE
        ):
            start_angle = math.atan2(y1 - center_y, x1 - center_x)
            end_angle = math.atan2(y2 - center_y, x2 - center_x)
            control_angle = math.atan2(cy - center_y, cx - center_x)
            ccw_to_end = (end_angle - start_angle) % (2.0 * math.pi)
            ccw_to_control = (control_angle - start_angle) % (2.0 * math.pi)
            angle_diff = (
                ccw_to_end
                if ccw_to_control <= ccw_to_end
                else ccw_to_end - 2.0 * math.pi
            )
            return [
                (
                    center_x
                    + radius1 * math.cos(start_angle + (i / segments) * angle_diff),
                    center_y
                    + radius1 * math.sin(start_angle + (i / segments) * angle_diff),
                )
                for i in range(segments + 1)
            ]
    return _quadratic_curve_points(x1, y1, x2, y2, cx, cy, segments)


def _calc_curved_linear_length(position: list[float]) -> float:
    x1, y1, x2, y2, cx, cy = _process_curved_position(position)
    points = _advanced_curve_points(
        x1,
        y1,
        x2,
        y2,
        cx,
        cy,
        _calc_curve_segments(x1, y1, x2, y2, cx, cy),
    )
    return sum(
        math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1])
        for i in range(len(points) - 1)
    )


def _calc_linear_length(position: list[float], curve: int = -1) -> float:
    if len(position) < _MIN_LINEAR_POSITION_LENGTH:
        return 0.0
    if curve >= 0 and len(position) >= _CURVED_POSITION_LENGTH:
        return _calc_curved_linear_length(position)
    total_length = 0.0
    segment_stride = 7
    i = 0
    while i + 3 < len(position):
        x1, y1 = position[i], position[i + 1]
        x2, y2 = position[i + 2], position[i + 3]
        dx = x2 - x1
        dy = y2 - y1
        total_length += math.sqrt(dx * dx + dy * dy)
        i += segment_stride
    return total_length


_LINEAR_CALCULATIONS = {
    CALC_LINEAR_LENGTH: lambda height, thickness, length_inches: length_inches,
    CALC_SEGMENT_COUNT: lambda height, thickness, length_inches: 1.0,
    CALC_LINEAR_SINGLE_SIDE: lambda height, thickness, length_inches: (
        length_inches * height
    ),
    CALC_LINEAR_BOTH_SIDES: lambda height, thickness, length_inches: (
        2.0 * length_inches * height
    ),
    CALC_TOP_BOTTOM: lambda height, thickness, length_inches: length_inches * thickness,
    CALC_TOP_AND_BOTTOM: lambda height, thickness, length_inches: (
        2.0 * length_inches * thickness
    ),
    CALC_LINEAR_SINGLE_END: lambda height, thickness, length_inches: thickness * height,
    CALC_LINEAR_BOTH_ENDS: lambda height, thickness, length_inches: (
        2.0 * thickness * height
    ),
    CALC_LINEAR_ALL_SIDES_DUCT: lambda height, thickness, length_inches: (
        2.0 * length_inches * (height + thickness)
    ),
    CALC_VOLUME: lambda height, thickness, length_inches: (
        length_inches * height * thickness
    ),
}


def _calc_raw_for_linear(
    calc_type: int,
    height: float,
    thickness: float,
    length_inches: float,
) -> float:
    calculation = _LINEAR_CALCULATIONS.get(calc_type)
    return 0.0 if calculation is None else calculation(height, thickness, length_inches)


def _calc_polygon_area_sq_inches(position: list[float]) -> float:
    vertices = vertices_from_position(position)
    if len(vertices) < _MIN_POLYGON_VERTICES:
        return 0.0
    return calculate_polygon_area(vertices)


def _calc_polygon_perimeter(position: list[float]) -> float:
    vertices = vertices_from_position(position)
    n = len(vertices)
    if n < _MIN_PERIMETER_VERTICES:
        return 0.0
    perimeter = 0.0
    for i in range(n):
        j = (i + 1) % n
        dx = vertices[j][0] - vertices[i][0]
        dy = vertices[j][1] - vertices[i][1]
        perimeter += math.sqrt(dx * dx + dy * dy)
    return perimeter


def calculate_bounding_box_inches(position: list[float]) -> tuple[float, float]:
    vertices = vertices_from_position(position)
    if not vertices:
        return (0.0, 0.0)
    xs = [v[0] for v in vertices]
    ys = [v[1] for v in vertices]
    return (max(xs) - min(xs), max(ys) - min(ys))


@dataclass(frozen=True)
class _AreaMeasures:
    thickness: float
    polygon_area: float
    hole_area: float
    polygon_perimeter: float
    hole_perimeter: float
    attachment_footprint: float
    attachment_perimeter: float
    grid_size1: float = 0.0
    grid_size2: float = 0.0
    gap: float = 0.0
    bbox_w: float = 0.0
    bbox_h: float = 0.0

    @property
    def net_area(self) -> float:
        return self.polygon_area - self.hole_area


def _grid_units(m: _AreaMeasures) -> tuple[float, float] | None:
    unit1 = m.grid_size1 + m.gap
    unit2 = m.grid_size2 + m.gap
    if unit1 <= 0 or unit2 <= 0:
        return None
    return unit1, unit2


def _grid_length_visible(m: _AreaMeasures) -> float:
    units = _grid_units(m)
    if units is None:
        return 0.0
    unit1, unit2 = units
    return (
        math.ceil(m.bbox_w / unit1) * m.bbox_h + math.ceil(m.bbox_h / unit2) * m.bbox_w
    )


def _tile_count_average(m: _AreaMeasures) -> float:
    units = _grid_units(m)
    if units is None:
        return 0.0
    unit1, unit2 = units
    return m.net_area / (unit1 * unit2)


def _tile_count_visible(m: _AreaMeasures) -> float:
    units = _grid_units(m)
    if units is None:
        return 0.0
    unit1, unit2 = units
    return math.floor(m.bbox_w / unit1) * math.floor(m.bbox_h / unit2)


def _one(_m: _AreaMeasures) -> float:
    return 1.0


_AREA_CALCULATIONS = {
    CALC_AREA: lambda m: m.net_area,
    CALC_AREA_MINUS_ATTACHMENTS: lambda m: m.net_area - m.attachment_footprint,
    CALC_PERIMETER_WITHOUT_BACKOUTS: lambda m: m.polygon_perimeter,
    CALC_AREA_PERIMETER: lambda m: m.polygon_perimeter + m.hole_perimeter,
    CALC_GRID_LENGTH_VISIBLE: _grid_length_visible,
    CALC_TILE_COUNT_AVERAGE: _tile_count_average,
    CALC_TILE_COUNT_VISIBLE: _tile_count_visible,
    CALC_AREA_COUNTS: _one,
    CALC_AREA_VOLUME: lambda m: m.net_area * m.thickness,
    CALC_VOLUME_MINUS_ATTACHMENTS: lambda m: (
        (m.net_area - m.attachment_footprint) * m.thickness
    ),
    CALC_COUNT: _one,
    CALC_PERIMETER_PLUS_ATTACHMENTS: lambda m: (
        m.polygon_perimeter + m.hole_perimeter + m.attachment_perimeter
    ),
    CALC_AREA_IGNORE_BACKOUTS: lambda m: m.polygon_area,
    CALC_VOLUME_IGNORE_BACKOUTS: lambda m: m.polygon_area * m.thickness,
}


def _calc_raw_for_area(calc_type: int, measures: _AreaMeasures) -> float:
    if calc_type == 0:
        return 0.0
    calculation = _AREA_CALCULATIONS.get(calc_type)
    return 0.0 if calculation is None else calculation(measures)


def _calc_slope_factor(rise: float, run: float, use_absolute: bool = False) -> float:
    if use_absolute:
        rise = abs(rise)
        run = abs(run)
    if run > 0.0 and rise > 0.0:
        return math.sqrt(rise * rise + run * run) / run
    return 1.0


SUPPORTED_CONDITION_TYPES = (
    Condition.TYPE_LINEAR,
    Condition.TYPE_AREA,
    Condition.TYPE_COUNT,
    Condition.TYPE_ATTACHMENT,
)


class UnsupportedConditionTypeError(ValueError):
    """The condition type is not one of the supported takeoff condition types."""


def _unsupported_condition_type(condition_type) -> UnsupportedConditionTypeError:
    return UnsupportedConditionTypeError(f"Unsupported condition type {condition_type}")


def is_supported_condition_type(condition_type: int) -> bool:
    return condition_type in SUPPORTED_CONDITION_TYPES


@dataclass(frozen=True)
class ConditionQuantityRequest:
    condition_type: int
    calc_type1: int
    calc_type2: int
    calc_type3: int
    uom1: int
    uom2: int
    uom3: int
    width: float
    height: float
    depth: float
    thickness: float
    position: list[float] | None = None
    hole_positions: list[list[float]] | None = None
    attachment_footprint: float = 0.0
    attachment_perimeter: float = 0.0
    rise: float = 0.0
    run: float = 0.0
    grid_size1: float = 0.0
    grid_size2: float = 0.0
    gap: float = 0.0
    curve: int = -1
    round_quantity: bool = False
    round_up: float = 0.0


def calculate_condition_quantities(
    request: ConditionQuantityRequest,
) -> tuple[float, float, float]:
    if not is_supported_condition_type(request.condition_type):
        raise _unsupported_condition_type(request.condition_type)
    pos = request.position or []
    slope = _calc_slope_factor(
        request.rise,
        request.run,
        use_absolute=request.condition_type == Condition.TYPE_AREA,
    )
    if request.condition_type == Condition.TYPE_LINEAR:
        length_inches = _calc_linear_length(pos, request.curve) * slope
    elif request.condition_type == Condition.TYPE_AREA:
        polygon_area = _calc_polygon_area_sq_inches(pos) * slope
        polygon_perimeter = _calc_polygon_perimeter(pos) * slope
        bbox_w, bbox_h = calculate_bounding_box_inches(pos)
        hole_area = 0.0
        hole_perim = 0.0
        if request.hole_positions:
            for hp in request.hole_positions:
                hole_area += _calc_polygon_area_sq_inches(hp) * slope
                hole_perim += _calc_polygon_perimeter(hp) * slope
    results = []
    for calc_type, uom in (
        (request.calc_type1, request.uom1),
        (request.calc_type2, request.uom2),
        (request.calc_type3, request.uom3),
    ):
        if request.condition_type in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT):
            raw = _calc_raw_for_count(
                calc_type, request.width, request.height, request.depth
            )
        elif request.condition_type == Condition.TYPE_LINEAR:
            raw = _calc_raw_for_linear(
                calc_type, request.height, request.thickness, length_inches
            )
        else:
            raw = _calc_raw_for_area(
                calc_type,
                _AreaMeasures(
                    thickness=request.thickness,
                    polygon_area=polygon_area,
                    hole_area=hole_area,
                    polygon_perimeter=polygon_perimeter,
                    hole_perimeter=hole_perim,
                    attachment_footprint=request.attachment_footprint,
                    attachment_perimeter=request.attachment_perimeter,
                    grid_size1=request.grid_size1,
                    grid_size2=request.grid_size2,
                    gap=request.gap,
                    bbox_w=bbox_w,
                    bbox_h=bbox_h,
                ),
            )
        results.append(
            convert_and_round_quantity(
                raw,
                uom,
                round_quantity=request.round_quantity,
                round_up=request.round_up,
            )
        )
    return (results[0], results[1], results[2])
