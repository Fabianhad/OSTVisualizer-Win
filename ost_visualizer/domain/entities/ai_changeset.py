import itertools
import math
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace

from ...shared.texts import (
    AI_CHANGESET_LABEL_AI_SLAB,
    AI_CHANGESET_MESSAGE_A_CHANGESET_MAY_CREATE_AT_MOST,
    AI_CHANGESET_MESSAGE_A_CHANGESET_MAY_HOLD_AT_MOST_TAKEOFFS,
    AI_CHANGESET_MESSAGE_A_CHANGESET_MAY_HOLD_AT_MOST_VERTICES,
    AI_CHANGESET_MESSAGE_A_POLYGON_CANNOT_TOUCH_ITSELF,
    AI_CHANGESET_MESSAGE_A_POLYGON_MAY_HAVE_AT_MOST,
    AI_CHANGESET_MESSAGE_A_POLYGON_MUST_ENCLOSE_AN_AREA,
    AI_CHANGESET_MESSAGE_A_POLYGON_NEEDS_AT_LEAST_THREE,
    AI_CHANGESET_MESSAGE_AI_TAKEOFF_CHANGES_CANNOT_BE_APPLIED,
    AI_CHANGESET_MESSAGE_EVERY_HOLE_MUST_LIE_INSIDE_ITS,
    AI_CHANGESET_MESSAGE_EVERY_SLAB_NEEDS_A_THICKNESS_ABOVE,
    AI_CHANGESET_MESSAGE_HIGH_IMPACT_ASSUMPTIONS_MUST_BE_ACCEPTED,
    AI_CHANGESET_MESSAGE_POLYGON_COORDINATES_MUST_BE_FINITE,
    AI_CHANGESET_MESSAGE_THE_DATABASE_OF_THIS_AI_TAKEOFF,
    AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
    AI_CHANGESET_MESSAGE_THE_POLYGON_AREA_IS_TOO_LARGE,
    AI_CHANGESET_MESSAGE_THIS_CHANGESET_HAS_NO_SCALE,
    AI_CHANGESET_MESSAGE_TOP_ELEVATIONS_MUST_BE_WITHIN_IN,
)
from ..services.ai_linework import SegmentGrid
from ..services.ai_planar_regions import point_in_ring
from ..services.elevation import (
    format_structural_elevation,
    parse_elevation,
    reassemble_elevation,
)
from .database_descriptor import DatabaseBackend

_MIN_RING_COORDINATES = 6
_MIN_POLYGON_AREA = 1e-9
_SAME_POINT_IN = 1e-6


MAX_CHANGESET_TAKEOFFS = 200
MAX_CHANGESET_NEW_CONDITIONS = 25
MAX_POLYGON_VERTICES = 2000
MAX_CHANGESET_VERTICES = 20000
MAX_OPEN_CHANGESETS_PER_BID = 5
CHANGESET_EXPIRY_SECONDS = 30 * 60
HIGH_IMPACT_CLOSING_SEGMENT_IN = 12.0
MAX_SLAB_THICKNESS_IN = 120.0
MAX_ABS_TOP_ELEVATION_IN = 100000.0
MAX_CONDITION_BASE_NAME_CHARS = 80
KIND_ELEMENTS = "elements"
KIND_SCALE = "scale"
CHANGESET_KINDS = (KIND_ELEMENTS, KIND_SCALE)
STATUS_PROPOSED = "proposed"
STATUS_PENDING_APPROVAL = "pending_approval"
STATUS_APPLYING = "applying"
STATUS_APPLIED = "applied"
STATUS_REJECTED = "rejected"
STATUS_DISCARDED = "discarded"
STATUS_EXPIRED = "expired"
STATUS_STALE = "stale"
STATUS_FAILED = "failed"
STATUS_UNDONE = "undone"
OPEN_STATUSES = (STATUS_PROPOSED, STATUS_PENDING_APPROVAL, STATUS_APPLYING)
ALL_CHANGESET_STATUSES = (
    STATUS_PROPOSED,
    STATUS_PENDING_APPROVAL,
    STATUS_APPLYING,
    STATUS_APPLIED,
    STATUS_REJECTED,
    STATUS_DISCARDED,
    STATUS_EXPIRED,
    STATUS_STALE,
    STATUS_FAILED,
    STATUS_UNDONE,
)
ASSUMPTION_OPEN = "open"
ASSUMPTION_ACCEPTED = "accepted"
ASSUMPTION_OVERRIDDEN = "overridden"
IMPACT_HIGH = "high"
IMPACT_NORMAL = "normal"
SUBJECT_SCALE = "scale"
SUBJECT_THICKNESS = "thickness"
SUBJECT_TOP_ELEVATION = "top_elevation"
SUBJECT_CLOSING_SEGMENT = "closing_segment"
SUBJECT_OTHER = "other"
ASSUMPTION_SUBJECTS = (
    SUBJECT_SCALE,
    SUBJECT_THICKNESS,
    SUBJECT_TOP_ELEVATION,
    SUBJECT_CLOSING_SEGMENT,
    SUBJECT_OTHER,
)
_HIGH_IMPACT_SUBJECTS = (SUBJECT_SCALE, SUBJECT_THICKNESS, SUBJECT_TOP_ELEVATION)
EXISTING_CONDITION_PREFIX = "existing:"
PAGE_DRAWING_PREFIX = "page_drawing:"
ERROR_CHANGESET_TOO_LARGE = "changeset_too_large"
ERROR_INVALID_GEOMETRY = "invalid_geometry"
ERROR_ASSUMPTION_UNRESOLVED = "assumption_unresolved"
ERROR_OUTLINE_UNCONFIRMED = "outline_unconfirmed"
ERROR_DRAWING_UNREADABLE = "drawing_unreadable"
ERROR_CONDITION_FOLDERS_UNREADABLE = "condition_folders_unreadable"
ERROR_STALE_CHANGESET = "stale_changeset"
ERROR_APPROVAL_REQUIRED = "approval_required"
ERROR_CHANGESET_NOT_FOUND = "not_found"
ERROR_INVALID_STATE = "invalid_state"
ERROR_SQL_APPLY_UNAVAILABLE = "sql_apply_unavailable"
SQL_APPLY_UNAVAILABLE_MESSAGE = (
    AI_CHANGESET_MESSAGE_AI_TAKEOFF_CHANGES_CANNOT_BE_APPLIED
)
DATABASE_UNRESOLVED_MESSAGE = AI_CHANGESET_MESSAGE_THE_DATABASE_OF_THIS_AI_TAKEOFF
_BIDI_FORMATTING = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def apply_blocked_reason(descriptor) -> str:
    if descriptor is None:
        return DATABASE_UNRESOLVED_MESSAGE
    if descriptor.backend == DatabaseBackend.SQL_SERVER:
        return SQL_APPLY_UNAVAILABLE_MESSAGE
    return ""


def apply_block_for(resolve: Callable[[str], object], database_id: str) -> str:
    try:
        descriptor = resolve(database_id)
    except Exception:
        return DATABASE_UNRESOLVED_MESSAGE
    return apply_blocked_reason(descriptor)


class ChangesetError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def assumption_impact(subject: str, closing_length_in: float | None = None) -> str:
    if subject in _HIGH_IMPACT_SUBJECTS:
        return IMPACT_HIGH
    if subject == SUBJECT_CLOSING_SEGMENT and (
        closing_length_in is None
        or not 0.0 < closing_length_in <= HIGH_IMPACT_CLOSING_SEGMENT_IN
    ):
        return IMPACT_HIGH
    return IMPACT_NORMAL


def clean_condition_base_name(text: str) -> str:
    kept = []
    for character in str(text or ""):
        if character in "\t\n\r\x0b\x0c":
            kept.append(" ")
        elif (
            character not in _BIDI_FORMATTING
            and unicodedata.category(character) != "Cc"
        ):
            kept.append(character)
    cleaned = " ".join("".join(kept).split())
    cleaned = parse_elevation(cleaned).base_name.strip()
    cleaned = cleaned.replace("@", "at")
    return cleaned[:MAX_CONDITION_BASE_NAME_CHARS].strip() or AI_CHANGESET_LABEL_AI_SLAB


@dataclass(frozen=True)
class ProposedCondition:
    key: str
    base_name: str
    thickness_in: float | None
    top_elev_in: float | None


def resolved_condition_name(condition: ProposedCondition) -> str:
    base = clean_condition_base_name(condition.base_name)
    if condition.top_elev_in is None:
        return base
    return reassemble_elevation(
        base, 0, format_structural_elevation(condition.top_elev_in)
    )


@dataclass(frozen=True)
class ProposedTakeoff:
    key: str
    page_uid: str
    condition_key: str
    polygon: tuple[float, ...]
    holes: tuple[tuple[float, ...], ...] = ()
    gaps_checked: bool = True

    @property
    def vertex_count(self) -> int:
        return (len(self.polygon) + sum(len(hole) for hole in self.holes)) // 2

    @property
    def area_sf(self) -> float:
        area = abs(polygon_area(self.polygon)) - sum(
            abs(polygon_area(hole)) for hole in self.holes
        )
        return area / 144.0

    def validate(self) -> None:
        for ring in (self.polygon, *self.holes):
            _validate_ring(ring)
        for hole in self.holes:
            if not ring_within(hole, self.polygon):
                raise ChangesetError(
                    ERROR_INVALID_GEOMETRY,
                    AI_CHANGESET_MESSAGE_EVERY_HOLE_MUST_LIE_INSIDE_ITS,
                )
        if any(_overlap(*pair) for pair in itertools.combinations(self.holes, 2)):
            raise ChangesetError(
                ERROR_INVALID_GEOMETRY,
                AI_CHANGESET_MESSAGE_THE_HOLES_OF_A_SLAB_MUST_NOT,
            )
        if self.holes and _leaves_nothing(self.polygon, self.holes):
            raise ChangesetError(
                ERROR_INVALID_GEOMETRY,
                AI_CHANGESET_MESSAGE_A_POLYGON_MUST_ENCLOSE_AN_AREA,
            )


def _ring_points(ring: tuple[float, ...]) -> list[tuple[float, float]]:
    return [(ring[index], ring[index + 1]) for index in range(0, len(ring), 2)]


def _on_segment(point, start, end) -> bool:
    (px, py), (ax, ay), (bx, by) = point, start, end
    if _side_beyond_rounding(start, end, point) != 0.0:
        return False
    return (
        min(ax, bx) - 1e-9 <= px <= max(ax, bx) + 1e-9
        and min(ay, by) - 1e-9 <= py <= max(ay, by) + 1e-9
    )


def _inside_or_on(point, points) -> bool:
    inside = False
    px, py = point
    for index, start in enumerate(points):
        end = points[(index + 1) % len(points)]
        if _on_segment(point, start, end):
            return True
        (ax, ay), (bx, by) = start, end
        if (ay > py) != (by > py) and px < (bx - ax) * (py - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def _side(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _side_beyond_rounding(start, end, point) -> float:
    side = _side(start, end, point)
    scale = max(1.0, math.dist(start, end))
    return side if abs(side) > 1e-9 * scale * scale else 0.0


def _properly_cross(first_start, first_end, second_start, second_end) -> bool:
    d1 = _side_beyond_rounding(second_start, second_end, first_start)
    d2 = _side_beyond_rounding(second_start, second_end, first_end)
    d3 = _side_beyond_rounding(first_start, first_end, second_start)
    d4 = _side_beyond_rounding(first_start, first_end, second_end)
    return d1 * d2 < 0.0 and d3 * d4 < 0.0


def _area_from(ring: tuple[float, ...], origin: tuple[float, ...]) -> float:
    moved = tuple(value - origin[index % 2] for index, value in enumerate(ring))
    return abs(polygon_area(moved))


def _leaves_nothing(
    outline: tuple[float, ...], holes: tuple[tuple[float, ...], ...]
) -> bool:
    origin = outline[:2]
    left = _area_from(outline, origin) - sum(_area_from(hole, origin) for hole in holes)
    length = sum(math.dist(*edge) for edge in _edges(_ring_points(outline)))
    return left <= _SAME_POINT_IN * length


def ring_within(inner: tuple[float, ...], outer: tuple[float, ...]) -> bool:
    inner_points = _ring_points(inner)
    outer_points = _ring_points(outer)
    if _leaves_nothing(outer, (inner,)):
        return False
    if not all(_inside_or_on(point, outer_points) for point in inner_points):
        return False
    edges_near = _edge_finder(outer_points)
    for start, end in _edges(inner_points):
        near = edges_near(start, end)
        if any(_properly_cross(start, end, *edge) for edge in near):
            return False
        if not all(
            _inside_or_on(middle, outer_points)
            for middle in _middles_between_cuts(start, end, near)
        ):
            return False
    return True


def _distance_to_edge(point, start, end) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = dx * dx + dy * dy
    if length == 0.0:
        return math.dist(point, start)
    along = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length
    along = min(1.0, max(0.0, along))
    return math.dist(point, (start[0] + along * dx, start[1] + along * dy))


def _edges(points) -> list[tuple]:
    return list(zip(points, points[1:] + points[:1], strict=True))


def _edge_finder(points) -> Callable[[tuple, tuple], list[tuple]]:
    edges = _edges(points)
    grid = SegmentGrid([(*start, *end) for start, end in edges])

    def edges_near(start, end) -> list[tuple]:
        margin = _SAME_POINT_IN + 1e-9 * math.dist(start, end)
        return [
            edges[index]
            for index in grid.query(
                min(start[0], end[0]) - margin,
                min(start[1], end[1]) - margin,
                max(start[0], end[0]) + margin,
                max(start[1], end[1]) + margin,
            )
        ]

    return edges_near


def _cuts_on_edge(start, end, others) -> list[float]:
    cuts = {0.0, 1.0}
    length = math.dist(start, end)
    for other in others:
        if _properly_cross(start, end, *other):
            before, after = _side(*other, start), _side(*other, end)
            cuts.add(before / (before - after))
        cuts.update(
            math.dist(start, point) / length
            for point in other
            if length and _on_segment(point, start, end)
        )
    return sorted(cuts)


def _middles_between_cuts(start, end, others) -> Iterator[tuple[float, float]]:
    length = math.dist(start, end)
    for before, after in itertools.pairwise(_cuts_on_edge(start, end, others)):
        if (after - before) * length > _SAME_POINT_IN:
            middle = (before + after) / 2.0
            yield (
                start[0] + middle * (end[0] - start[0]),
                start[1] + middle * (end[1] - start[1]),
            )


def _enters_or_covers(points, other_points) -> bool:
    outside = False
    edges_near = _edge_finder(other_points)
    for start, end in _edges(points):
        near = edges_near(start, end)
        if outside and not near:
            continue
        for point in _middles_between_cuts(start, end, near):
            if any(_distance_to_edge(point, *edge) <= _SAME_POINT_IN for edge in near):
                continue
            if point_in_ring(point, other_points):
                return True
            outside = True
    return not outside


def _overlap(first: tuple[float, ...], second: tuple[float, ...]) -> bool:
    if any(
        max(first[axis::2]) <= min(second[axis::2])
        or max(second[axis::2]) <= min(first[axis::2])
        for axis in (0, 1)
    ):
        return False
    first_points, second_points = _ring_points(first), _ring_points(second)
    return _enters_or_covers(first_points, second_points) or _enters_or_covers(
        second_points, first_points
    )


def _distinct_points(ring: tuple[float, ...]) -> list[tuple[float, float]]:
    points = []
    for point in _ring_points(ring):
        if not points or math.dist(points[-1], point) > _SAME_POINT_IN:
            points.append(point)
    while math.dist(points[0], points[-1]) <= _SAME_POINT_IN:
        points.pop()
    return points


def _edges_touch(first, second) -> bool:
    return (
        _properly_cross(*first, *second)
        or any(_on_segment(point, *second) for point in first)
        or any(_on_segment(point, *first) for point in second)
    )


def _touches_itself(ring: tuple[float, ...]) -> bool:
    points = _distinct_points(ring)
    count = len(points)
    edges = list(zip(points, points[1:] + points[:1], strict=True))
    grid = SegmentGrid([(*start, *end) for start, end in edges])
    for index, (start, end) in enumerate(edges):
        for other in grid.query(
            min(start[0], end[0]) - _SAME_POINT_IN,
            min(start[1], end[1]) - _SAME_POINT_IN,
            max(start[0], end[0]) + _SAME_POINT_IN,
            max(start[1], end[1]) + _SAME_POINT_IN,
        ):
            if 1 < other - index < count - (index == 0) and _edges_touch(
                (start, end), edges[other]
            ):
                return True
    return False


def _validate_ring(ring: tuple[float, ...]) -> None:
    if len(ring) % 2 or len(ring) < _MIN_RING_COORDINATES:
        raise ChangesetError(
            ERROR_INVALID_GEOMETRY, AI_CHANGESET_MESSAGE_A_POLYGON_NEEDS_AT_LEAST_THREE
        )
    if not all(
        isinstance(value, (int, float)) and math.isfinite(value) for value in ring
    ):
        raise ChangesetError(
            ERROR_INVALID_GEOMETRY,
            AI_CHANGESET_MESSAGE_POLYGON_COORDINATES_MUST_BE_FINITE,
        )
    area = abs(polygon_area(ring))
    if not math.isfinite(area):
        raise ChangesetError(
            ERROR_INVALID_GEOMETRY, AI_CHANGESET_MESSAGE_THE_POLYGON_AREA_IS_TOO_LARGE
        )
    if area <= _MIN_POLYGON_AREA:
        raise ChangesetError(
            ERROR_INVALID_GEOMETRY, AI_CHANGESET_MESSAGE_A_POLYGON_MUST_ENCLOSE_AN_AREA
        )
    if len(ring) // 2 > MAX_POLYGON_VERTICES:
        raise ChangesetError(
            ERROR_CHANGESET_TOO_LARGE,
            AI_CHANGESET_MESSAGE_A_POLYGON_MAY_HAVE_AT_MOST.format(
                max_polygon_vertices=MAX_POLYGON_VERTICES
            ),
        )
    if _touches_itself(ring):
        raise ChangesetError(
            ERROR_INVALID_GEOMETRY, AI_CHANGESET_MESSAGE_A_POLYGON_CANNOT_TOUCH_ITSELF
        )


def polygon_area(ring: tuple[float, ...]) -> float:
    points = list(zip(ring[0::2], ring[1::2], strict=False))
    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1], strict=False):
        total += x1 * y2 - x2 * y1
    return total / 2.0


@dataclass(frozen=True)
class ProposedScale:
    page_uid: str
    sf1: float
    sf2: float
    previous_sf1: float
    previous_sf2: float
    error_pct: float | None = None


@dataclass(frozen=True)
class ChangesetAssumption:
    uid: str
    subject: str
    target_key: str
    value: str
    reason: str
    sheet_ref: str
    impact: str
    status: str = ASSUMPTION_OPEN
    override_value: str | None = None

    @property
    def is_blocking(self) -> bool:
        return self.impact == IMPACT_HIGH and self.status == ASSUMPTION_OPEN

    @property
    def effective_value(self) -> str | None:
        if self.status == ASSUMPTION_OVERRIDDEN:
            return self.override_value
        if self.status == ASSUMPTION_ACCEPTED:
            return self.value
        return None


@dataclass(frozen=True)
class AiChangeset:
    uid: str
    database_id: str
    bid_uid: str
    bid_key: str
    kind: str
    created_at: float
    status: str = STATUS_PROPOSED
    conditions: tuple[ProposedCondition, ...] = ()
    takeoffs: tuple[ProposedTakeoff, ...] = ()
    scale: ProposedScale | None = None
    assumptions: tuple[ChangesetAssumption, ...] = ()
    base_tokens: tuple[tuple[str, str], ...] = ()
    summary: str = ""
    revision: int = 0
    drawing_replaced: bool = False
    failure_code: str = ""

    @property
    def expires_at(self) -> float:
        return float(self.created_at) + CHANGESET_EXPIRY_SECONDS

    @property
    def vertex_count(self) -> int:
        return sum(takeoff.vertex_count for takeoff in self.takeoffs)

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    def is_expired(self, now: float) -> bool:
        return now >= self.expires_at

    @property
    def touched_resources(self) -> tuple[str, ...]:
        resources = set()
        for takeoff in self.takeoffs:
            resources.add(f"page:{takeoff.page_uid}")
            resources.add(f"{PAGE_DRAWING_PREFIX}{takeoff.page_uid}")
            if takeoff.condition_key.startswith(EXISTING_CONDITION_PREFIX):
                uid = takeoff.condition_key[len(EXISTING_CONDITION_PREFIX) :]
                resources.add(f"condition:{uid}")
        if self.scale is not None:
            resources.add(f"page:{self.scale.page_uid}")
            resources.add(f"page_takeoffs:{self.scale.page_uid}")
        return tuple(sorted(resources))

    @property
    def blocking_assumptions(self) -> tuple[ChangesetAssumption, ...]:
        return tuple(item for item in self.assumptions if item.is_blocking)

    @property
    def unchecked_outlines(self) -> tuple[ProposedTakeoff, ...]:
        return tuple(item for item in self.takeoffs if not item.gaps_checked)

    def validate_caps(self) -> None:
        if len(self.takeoffs) > MAX_CHANGESET_TAKEOFFS:
            raise ChangesetError(
                ERROR_CHANGESET_TOO_LARGE,
                AI_CHANGESET_MESSAGE_A_CHANGESET_MAY_HOLD_AT_MOST_TAKEOFFS.format(
                    max_changeset_takeoffs=MAX_CHANGESET_TAKEOFFS
                ),
            )
        if len(self.conditions) > MAX_CHANGESET_NEW_CONDITIONS:
            raise ChangesetError(
                ERROR_CHANGESET_TOO_LARGE,
                AI_CHANGESET_MESSAGE_A_CHANGESET_MAY_CREATE_AT_MOST.format(
                    max_changeset_new_conditions=MAX_CHANGESET_NEW_CONDITIONS
                ),
            )
        for takeoff in self.takeoffs:
            for ring in (takeoff.polygon, *takeoff.holes):
                if len(ring) // 2 > MAX_POLYGON_VERTICES:
                    raise ChangesetError(
                        ERROR_CHANGESET_TOO_LARGE,
                        AI_CHANGESET_MESSAGE_A_POLYGON_MAY_HAVE_AT_MOST.format(
                            max_polygon_vertices=MAX_POLYGON_VERTICES
                        ),
                    )
        if self.vertex_count > MAX_CHANGESET_VERTICES:
            raise ChangesetError(
                ERROR_CHANGESET_TOO_LARGE,
                AI_CHANGESET_MESSAGE_A_CHANGESET_MAY_HOLD_AT_MOST_VERTICES.format(
                    max_changeset_vertices=MAX_CHANGESET_VERTICES
                ),
            )

    def resolved_conditions(self) -> tuple[ProposedCondition, ...]:
        if self.blocking_assumptions:
            raise ChangesetError(
                ERROR_ASSUMPTION_UNRESOLVED,
                AI_CHANGESET_MESSAGE_HIGH_IMPACT_ASSUMPTIONS_MUST_BE_ACCEPTED,
            )
        resolved = []
        for condition in self.conditions:
            thickness = _resolved_number(
                condition.thickness_in,
                self.assumption_value(condition.key, SUBJECT_THICKNESS),
            )
            top = _resolved_number(
                condition.top_elev_in,
                self.assumption_value(condition.key, SUBJECT_TOP_ELEVATION),
            )
            if thickness is None or not 0.0 < thickness <= MAX_SLAB_THICKNESS_IN:
                raise ChangesetError(
                    ERROR_ASSUMPTION_UNRESOLVED,
                    AI_CHANGESET_MESSAGE_EVERY_SLAB_NEEDS_A_THICKNESS_ABOVE.format(
                        max_slab_thickness_in=MAX_SLAB_THICKNESS_IN
                    ),
                )
            if top is not None and abs(top) > MAX_ABS_TOP_ELEVATION_IN:
                raise ChangesetError(
                    ERROR_ASSUMPTION_UNRESOLVED,
                    AI_CHANGESET_MESSAGE_TOP_ELEVATIONS_MUST_BE_WITHIN_IN.format(
                        max_abs_top_elevation_in=MAX_ABS_TOP_ELEVATION_IN
                    ),
                )
            resolved.append(replace(condition, thickness_in=thickness, top_elev_in=top))
        return tuple(resolved)

    def resolved_scale(self) -> ProposedScale:
        if self.scale is None:
            raise ChangesetError(
                ERROR_INVALID_STATE, AI_CHANGESET_MESSAGE_THIS_CHANGESET_HAS_NO_SCALE
            )
        if self.blocking_assumptions:
            raise ChangesetError(
                ERROR_ASSUMPTION_UNRESOLVED,
                AI_CHANGESET_MESSAGE_HIGH_IMPACT_ASSUMPTIONS_MUST_BE_ACCEPTED,
            )
        return self.scale

    def assumption_value(self, target_key: str, subject: str) -> str | None:
        for item in self.assumptions:
            if item.target_key == target_key and item.subject == subject:
                value = item.effective_value
                if value is not None:
                    return value
        return None


def _resolved_number(proposed: float | None, assumed: str | None) -> float | None:
    if assumed is not None:
        try:
            value = float(assumed)
        except ValueError:
            return None
        return value if math.isfinite(value) else None
    return proposed


@dataclass(frozen=True)
class ConditionQuantityDelta:
    key: str
    name: str
    takeoff_count: int
    area_sf: float
    volume_cy: float | None


def quantity_delta(changeset: AiChangeset) -> tuple[ConditionQuantityDelta, ...]:
    conditions = {condition.key: condition for condition in changeset.conditions}
    order = []
    totals = {}
    for takeoff in changeset.takeoffs:
        if takeoff.condition_key not in totals:
            order.append(takeoff.condition_key)
            totals[takeoff.condition_key] = [0, 0.0]
        totals[takeoff.condition_key][0] += 1
        totals[takeoff.condition_key][1] += takeoff.area_sf
    deltas = []
    for key in order:
        count, area_sf = totals[key]
        condition = conditions.get(key)
        if condition is None:
            deltas.append(ConditionQuantityDelta(key, key, count, area_sf, None))
            continue
        thickness = _resolved_number(
            condition.thickness_in, changeset.assumption_value(key, SUBJECT_THICKNESS)
        )
        top = _resolved_number(
            condition.top_elev_in,
            changeset.assumption_value(key, SUBJECT_TOP_ELEVATION),
        )
        name = resolved_condition_name(replace(condition, top_elev_in=top))
        volume = None if thickness is None else area_sf * thickness / 12.0 / 27.0
        deltas.append(ConditionQuantityDelta(key, name, count, area_sf, volume))
    return tuple(deltas)
