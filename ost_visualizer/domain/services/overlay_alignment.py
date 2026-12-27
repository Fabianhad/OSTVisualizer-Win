import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple

from ..entities.overlay import InitialOverlayPlacement, initial_overlay_placement
from ..entities.page import Page

_RECT_VALUE_COUNT = 4
_SIMILARITY_PAIR_COUNT = 2
_TRIANGLE_POINT_COUNT = 3
_GOLDEN_SEARCH_TOLERANCE = 1e-13


Point = tuple[float, float]
PointPair = tuple[Point, Point]
MAX_ALIGNMENT_POINTS = 3
MIN_POINT_DISTANCE_PTS = 9.0
EDGE_TOLERANCE_PTS = 0.5
MIN_TRIANGLE_SHAPE = 0.05
MIN_SCALE_CHANGE = 0.05
MAX_SCALE_CHANGE = 20.0
MAX_ASPECT_CHANGE = 2.0
_ROTATION_SEARCH_HALF_RANGE = 0.5
_ROTATION_SEARCH_STEPS = 200
_GOLDEN = (math.sqrt(5.0) - 1.0) / 2.0


class AlignmentRejection(Enum):
    NO_POINTS = "no_points"
    TOO_MANY_POINTS = "too_many_points"
    INVALID_POINT = "invalid_point"
    NO_OVERLAY = "no_overlay"
    POINT_OUTSIDE_PAGE = "point_outside_page"
    POINT_OUTSIDE_OVERLAY = "point_outside_overlay"
    POINTS_TOO_CLOSE = "points_too_close"
    POINTS_IN_A_LINE = "points_in_a_line"
    REFLECTION = "reflection"
    SCALE_OUT_OF_RANGE = "scale_out_of_range"


class OverlayAlignmentError(ValueError):
    def __init__(self, reason: AlignmentRejection) -> None:
        super().__init__(reason.value)
        self.reason = reason


class OverlayPlacement(NamedTuple):
    x: float
    y: float
    width: float
    height: float
    rotation: float

    def to_page(self, u: float, v: float) -> Point:
        cos_a = math.cos(self.rotation)
        sin_a = math.sin(self.rotation)
        local_x = u * self.width
        local_y = v * self.height
        return (
            self.x + cos_a * local_x - sin_a * local_y,
            self.y + sin_a * local_x + cos_a * local_y,
        )

    def to_overlay(self, x: float, y: float) -> Point:
        cos_a = math.cos(self.rotation)
        sin_a = math.sin(self.rotation)
        dx = x - self.x
        dy = y - self.y
        return (
            (cos_a * dx + sin_a * dy) / self.width,
            (-sin_a * dx + cos_a * dy) / self.height,
        )

    def is_usable(self) -> bool:
        return (
            all(math.isfinite(value) for value in self)
            and self.width > 0.0
            and self.height > 0.0
        )


@dataclass(frozen=True)
class AlignmentResult:
    placement: OverlayPlacement
    errors: tuple[float, ...]

    @property
    def mean_error(self) -> float:
        return sum(self.errors) / len(self.errors)

    @property
    def max_error(self) -> float:
        return max(self.errors)


@dataclass(frozen=True)
class OverlayStorage:
    rect: tuple[float, float, float, float]
    rotation: float
    resized: bool


def page_overlay_placement(page: Page) -> OverlayPlacement | None:
    if not page.overlay_image_path:
        return None
    rect_x, rect_y, rect_w, rect_h = page.overlay_frame().overlay_rect_page_points()
    try:
        rotation = float(page.overlay_rotation) + float(page.deskew_rotation_overlay)
    except (TypeError, ValueError):
        return None
    placement = OverlayPlacement(rect_x, rect_y, rect_w, rect_h, rotation)
    return placement if placement.is_usable() else None


def initial_page_overlay_placement(page: Page) -> InitialOverlayPlacement | None:
    if not page.overlay_image_path:
        return None
    try:
        return initial_overlay_placement(
            float(page.width_pts) / 72.0,
            float(page.height_pts) / 72.0,
            page.scale_factor1,
            page.scale_factor2,
        )
    except (TypeError, ValueError):
        return None


def overlay_is_at_initial_placement(page: Page) -> bool:
    initial = initial_page_overlay_placement(page)
    if initial is None or page.overlay_rect is None:
        return False
    try:
        rect = tuple(float(value) for value in page.overlay_rect)
        angles = (float(page.overlay_rotation), float(page.deskew_rotation_overlay))
    except (TypeError, ValueError):
        return False
    return (
        len(rect) == _RECT_VALUE_COUNT
        and all(
            math.isclose(value, target, rel_tol=0.0, abs_tol=1e-6)
            for value, target in zip(rect, initial.rect, strict=False)
        )
        and all(
            math.isclose(angle, target, rel_tol=0.0, abs_tol=1e-9)
            for angle, target in zip(
                angles, (initial.rotation, initial.deskew), strict=False
            )
        )
        and bool(page.overlay_resized) == initial.resized
    )


def overlay_storage_for(
    page: Page, placement: OverlayPlacement
) -> OverlayStorage | None:
    frame = page.overlay_frame()
    page_w = frame.effective_width_pts
    page_h = frame.effective_height_pts
    origin = frame.canvas_point_to_overlay_rect_units(
        placement.x, placement.y, page_w, page_h
    )
    size = frame.canvas_point_to_overlay_rect_units(
        placement.width, placement.height, page_w, page_h
    )
    if origin is None or size is None or not placement.is_usable():
        return None
    rect = (origin[0], origin[1], size[0], size[1])
    current = page.overlay_rect
    size_changed = not (
        math.isclose(rect[2], float(current[2]), rel_tol=1e-9, abs_tol=1e-9)
        and math.isclose(rect[3], float(current[3]), rel_tol=1e-9, abs_tol=1e-9)
    )
    return OverlayStorage(
        rect,
        _wrapped(placement.rotation - float(page.deskew_rotation_overlay)),
        bool(page.overlay_resized) or size_changed,
    )


def alignment_error_inches(page: Page, error_pts: float) -> float | None:
    units = page.overlay_units_per_sheet_inch
    if units is None:
        return None
    return float(error_pts) / 72.0 * units


def solve_overlay_alignment(
    current: OverlayPlacement,
    pairs: Sequence[PointPair],
    page_bounds: tuple[float, float, float, float],
) -> AlignmentResult:
    if not pairs:
        raise OverlayAlignmentError(AlignmentRejection.NO_POINTS)
    if len(pairs) > MAX_ALIGNMENT_POINTS:
        raise OverlayAlignmentError(AlignmentRejection.TOO_MANY_POINTS)
    overlay_points = [_finite_point(pair[0]) for pair in pairs]
    page_points = [_finite_point(pair[1]) for pair in pairs]
    if not current.is_usable():
        raise OverlayAlignmentError(AlignmentRejection.NO_OVERLAY)
    _require_inside_page(page_points, page_bounds)
    normalized = [current.to_overlay(*point) for point in overlay_points]
    _require_inside_overlay(normalized, current)
    _require_spread(overlay_points)
    _require_spread(page_points)
    if len(pairs) == 1:
        placement = _translate(current, overlay_points[0], page_points[0])
    elif len(pairs) == _SIMILARITY_PAIR_COUNT:
        placement = _similarity(current, overlay_points, page_points)
    else:
        if _orientation(overlay_points) * _orientation(page_points) < 0.0:
            raise OverlayAlignmentError(AlignmentRejection.REFLECTION)
        placement = _fit_scaled_rotation(normalized, page_points)
    _require_reasonable_scale(current, placement)
    errors = tuple(
        math.dist(placement.to_page(*uv), target)
        for uv, target in zip(normalized, page_points, strict=False)
    )
    return AlignmentResult(placement, errors)


def _finite_point(point: Sequence[float]) -> Point:
    try:
        x, y = (float(point[0]), float(point[1]))
    except (TypeError, ValueError, IndexError, OverflowError):
        raise OverlayAlignmentError(AlignmentRejection.INVALID_POINT) from None
    if not math.isfinite(x) or not math.isfinite(y):
        raise OverlayAlignmentError(AlignmentRejection.INVALID_POINT)
    return x, y


def _require_inside_page(
    points: Sequence[Point], bounds: tuple[float, float, float, float]
) -> None:
    left, top, right, bottom = bounds
    for x, y in points:
        if not (
            left - EDGE_TOLERANCE_PTS <= x <= right + EDGE_TOLERANCE_PTS
            and top - EDGE_TOLERANCE_PTS <= y <= bottom + EDGE_TOLERANCE_PTS
        ):
            raise OverlayAlignmentError(AlignmentRejection.POINT_OUTSIDE_PAGE)


def _require_inside_overlay(
    normalized: Sequence[Point], current: OverlayPlacement
) -> None:
    tolerance_u = EDGE_TOLERANCE_PTS / current.width
    tolerance_v = EDGE_TOLERANCE_PTS / current.height
    for u, v in normalized:
        if not (
            -tolerance_u <= u <= 1.0 + tolerance_u
            and -tolerance_v <= v <= 1.0 + tolerance_v
        ):
            raise OverlayAlignmentError(AlignmentRejection.POINT_OUTSIDE_OVERLAY)


def _require_spread(points: Sequence[Point]) -> None:
    for index, first in enumerate(points):
        for second in points[index + 1 :]:
            if math.dist(first, second) < MIN_POINT_DISTANCE_PTS:
                raise OverlayAlignmentError(AlignmentRejection.POINTS_TOO_CLOSE)
    if len(points) == _TRIANGLE_POINT_COUNT:
        longest = max(
            math.dist(points[0], points[1]),
            math.dist(points[1], points[2]),
            math.dist(points[0], points[2]),
        )
        if abs(_orientation(points)) / (longest * longest) < MIN_TRIANGLE_SHAPE:
            raise OverlayAlignmentError(AlignmentRejection.POINTS_IN_A_LINE)


def _orientation(points: Sequence[Point]) -> float:
    (x0, y0), (x1, y1), (x2, y2) = points
    return (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)


def _translate(
    current: OverlayPlacement, source: Point, target: Point
) -> OverlayPlacement:
    return current._replace(
        x=current.x + target[0] - source[0],
        y=current.y + target[1] - source[1],
    )


def _similarity(
    current: OverlayPlacement,
    sources: Sequence[Point],
    targets: Sequence[Point],
) -> OverlayPlacement:
    source_dx = sources[1][0] - sources[0][0]
    source_dy = sources[1][1] - sources[0][1]
    target_dx = targets[1][0] - targets[0][0]
    target_dy = targets[1][1] - targets[0][1]
    scale = math.hypot(target_dx, target_dy) / math.hypot(source_dx, source_dy)
    turn = math.atan2(target_dy, target_dx) - math.atan2(source_dy, source_dx)
    cos_t = math.cos(turn)
    sin_t = math.sin(turn)
    dx = current.x - sources[0][0]
    dy = current.y - sources[0][1]
    return OverlayPlacement(
        targets[0][0] + scale * (cos_t * dx - sin_t * dy),
        targets[0][1] + scale * (sin_t * dx + cos_t * dy),
        current.width * scale,
        current.height * scale,
        _wrapped(current.rotation + turn),
    )


def _fit_scaled_rotation(
    normalized: Sequence[Point], targets: Sequence[Point]
) -> OverlayPlacement:
    start = _affine_rotation(normalized, targets)
    step = 2.0 * _ROTATION_SEARCH_HALF_RANGE / _ROTATION_SEARCH_STEPS
    candidates = [
        start - _ROTATION_SEARCH_HALF_RANGE + index * step
        for index in range(_ROTATION_SEARCH_STEPS + 1)
    ]
    best = min(candidates, key=lambda angle: _fit_at(angle, normalized, targets)[0])
    low, high = best - step, best + step
    inner_low = high - _GOLDEN * (high - low)
    inner_high = low + _GOLDEN * (high - low)
    cost_low = _fit_at(inner_low, normalized, targets)[0]
    cost_high = _fit_at(inner_high, normalized, targets)[0]
    while high - low > _GOLDEN_SEARCH_TOLERANCE:
        if cost_low <= cost_high:
            high, inner_high, cost_high = inner_high, inner_low, cost_low
            inner_low = high - _GOLDEN * (high - low)
            cost_low = _fit_at(inner_low, normalized, targets)[0]
        else:
            low, inner_low, cost_low = inner_low, inner_high, cost_high
            inner_high = low + _GOLDEN * (high - low)
            cost_high = _fit_at(inner_high, normalized, targets)[0]
    angle = (low + high) / 2.0
    _, width, height, offset_x, offset_y = _fit_at(angle, normalized, targets)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    return OverlayPlacement(
        cos_a * offset_x - sin_a * offset_y,
        sin_a * offset_x + cos_a * offset_y,
        width,
        height,
        _wrapped(angle),
    )


def _affine_rotation(normalized: Sequence[Point], targets: Sequence[Point]) -> float:
    (u0, v0), (u1, v1), (u2, v2) = normalized
    (x0, y0), (x1, y1), (x2, y2) = targets
    du1, dv1, du2, dv2 = u1 - u0, v1 - v0, u2 - u0, v2 - v0
    det = du1 * dv2 - du2 * dv1
    a00 = ((x1 - x0) * dv2 - (x2 - x0) * dv1) / det
    a10 = ((y1 - y0) * dv2 - (y2 - y0) * dv1) / det
    a01 = ((x2 - x0) * du1 - (x1 - x0) * du2) / det
    a11 = ((y2 - y0) * du1 - (y1 - y0) * du2) / det
    first = math.atan2(a10, a00)
    second = math.atan2(-a01, a11)
    return math.atan2(
        math.sin(first) + math.sin(second), math.cos(first) + math.cos(second)
    )


def _fit_at(
    angle: float, normalized: Sequence[Point], targets: Sequence[Point]
) -> tuple[float, float, float, float, float]:
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    local = [(cos_a * x + sin_a * y, -sin_a * x + cos_a * y) for x, y in targets]
    width, offset_x, cost_x = _line_fit(
        [uv[0] for uv in normalized], [p[0] for p in local]
    )
    height, offset_y, cost_y = _line_fit(
        [uv[1] for uv in normalized], [p[1] for p in local]
    )
    return cost_x + cost_y, width, height, offset_x, offset_y


def _line_fit(
    inputs: Sequence[float], outputs: Sequence[float]
) -> tuple[float, float, float]:
    count = len(inputs)
    mean_in = sum(inputs) / count
    mean_out = sum(outputs) / count
    spread = sum((value - mean_in) ** 2 for value in inputs)
    slope = (
        sum(
            (a - mean_in) * (b - mean_out)
            for a, b in zip(inputs, outputs, strict=False)
        )
        / spread
    )
    offset = mean_out - slope * mean_in
    cost = sum(
        (b - offset - slope * a) ** 2 for a, b in zip(inputs, outputs, strict=False)
    )
    return slope, offset, cost


def _require_reasonable_scale(
    current: OverlayPlacement, placement: OverlayPlacement
) -> None:
    if not placement.is_usable():
        raise OverlayAlignmentError(AlignmentRejection.SCALE_OUT_OF_RANGE)
    width_change = placement.width / current.width
    height_change = placement.height / current.height
    aspect_change = width_change / height_change
    if not (
        MIN_SCALE_CHANGE <= width_change <= MAX_SCALE_CHANGE
        and MIN_SCALE_CHANGE <= height_change <= MAX_SCALE_CHANGE
        and 1.0 / MAX_ASPECT_CHANGE <= aspect_change <= MAX_ASPECT_CHANGE
    ):
        raise OverlayAlignmentError(AlignmentRejection.SCALE_OUT_OF_RANGE)


def _wrapped(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))
