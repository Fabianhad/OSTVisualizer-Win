import itertools
import math
import statistics
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from .ai_linework import (
    DASH_GAP_MAX_PTS,
    DASH_GAP_MIN_PTS,
    DASH_MIN_PIECES,
    DASH_NEIGHBOUR_LIMIT,
    DASH_OFFSET_TOLERANCE_PTS,
    DASH_PIECE_MAX_PTS,
    KIND_DASHED,
    KIND_SYMBOL,
    LineSegment,
    SegmentGrid,
    collinear_gap,
    point_segment_distance,
)

DASH_BRIDGE_TOLERANCE_PTS = 0.5
DASH_BRIDGE_TOLERANCE_SHARE = 0.1
DASH_BRIDGE_ANGLE_DEG = 30.0
DASH_CORNER_MAX_PTS = 2.0 * DASH_PIECE_MAX_PTS
DASH_JOIN_PTS = 0.5
_JOIN_CELL_PTS = DASH_JOIN_PTS / math.sqrt(2.0) * 0.999
_JOIN_REACH = math.ceil(DASH_JOIN_PTS / _JOIN_CELL_PTS)
RUN_CELL_PTS = 2.0
STYLE_WIDTH_DECIMALS = 2
Segment = tuple[float, float, float, float]
Point = tuple[float, float]
StyleKey = tuple[float, str, bool]


@dataclass(frozen=True)
class DashedBoundary:
    pieces: dict[int, float]
    bridges: tuple[Segment, ...]
    bridge_styles: tuple[StyleKey, ...] = ()


class DashedAnalysisTimeout(Exception):
    """The dashed outline analysis passed its deadline."""


def _dashed_outline_analysis_ran_out() -> DashedAnalysisTimeout:
    return DashedAnalysisTimeout("The dashed outline analysis ran out of time")


def _check(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise _dashed_outline_analysis_ran_out()


def dash_pattern_gap(dash: Sequence[float]) -> float:
    values = [float(value) for value in dash]
    if len(values) % 2:
        values = values * 2
    return min(max(values[1::2], default=0.0), DASH_GAP_MAX_PTS)


def bridge_limit(gap: float) -> float:
    return gap + max(DASH_BRIDGE_TOLERANCE_PTS, DASH_BRIDGE_TOLERANCE_SHARE * gap)


def style_key(line: LineSegment) -> StyleKey:
    return (
        round(float(line.width or 0.0), STYLE_WIDTH_DECIMALS),
        line.color,
        line.stroked,
    )


def dashed_boundary(
    lines: Sequence[LineSegment],
    kinds: Sequence[str],
    deadline: float | None = None,
) -> DashedBoundary:
    pieces = dashed_pieces(lines, kinds, deadline)
    bridges = dash_bridges(lines, pieces, deadline)
    return DashedBoundary(
        pieces,
        tuple(bridge for bridge, _style in bridges),
        tuple(style for _bridge, style in bridges),
    )


def dashed_pieces(
    lines: Sequence[LineSegment],
    kinds: Sequence[str],
    deadline: float | None = None,
) -> dict[int, float]:
    pieces: dict[int, float] = {}
    for index, line in enumerate(lines):
        if line.has_dash and kinds[index] != KIND_SYMBOL:
            pieces[index] = dash_pattern_gap(line.dash)
    groups: dict[StyleKey, list[int]] = defaultdict(list)
    for index, line in enumerate(lines):
        if (
            index not in pieces
            and line.stroked
            and not line.closed
            and kinds[index] != KIND_SYMBOL
            and line.length > 0.0
        ):
            groups[style_key(line)].append(index)
    for members in groups.values():
        pieces.update(_exploded_runs(lines, members, deadline))
    pieces.update(_classified_gaps(lines, kinds, pieces, deadline))
    for members in groups.values():
        pieces.update(_corner_chains(lines, members, pieces, deadline))
    return pieces


class _BoxHash:
    def __init__(self, boxes: list[tuple[float, float, float, float]], cell: float):
        self._cell = cell
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for position, box in enumerate(boxes):
            for key in self._keys(box):
                self._cells[key].append(position)

    def _keys(self, box: tuple[float, float, float, float]):
        left, top, right, bottom = (math.floor(value / self._cell) for value in box)
        return (
            (column, row)
            for column in range(left, right + 1)
            for row in range(top, bottom + 1)
        )

    def query(self, box: tuple[float, float, float, float]) -> set[int]:
        return {
            position for key in self._keys(box) for position in self._cells.get(key, ())
        }


class _EndHash:
    def __init__(self, lines: list[LineSegment]):
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for position, line in enumerate(lines):
            for point in set(_ends(line)):
                self._cells[self._key(point)].append(position)

    @staticmethod
    def _key(point: Point) -> tuple[int, int]:
        return (
            math.floor(point[0] / DASH_JOIN_PTS),
            math.floor(point[1] / DASH_JOIN_PTS),
        )

    def near(self, line: LineSegment) -> set[int]:
        found: set[int] = set()
        for point in _ends(line):
            column, row = self._key(point)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    found.update(self._cells.get((column + dx, row + dy), ()))
        return found


def _meets(segment: Segment, box: tuple[float, float, float, float]) -> bool:
    x1, y1, x2, y2 = segment
    return (
        min(x1, x2) <= box[2]
        and max(x1, x2) >= box[0]
        and min(y1, y2) <= box[3]
        and max(y1, y2) >= box[1]
    )


def _box(segment: Segment, padding: float) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = segment
    return (
        min(x1, x2) - padding,
        min(y1, y2) - padding,
        max(x1, x2) + padding,
        max(y1, y2) + padding,
    )


class _Union:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def join(self, first: int, second: int) -> None:
        self.parent[self.find(second)] = self.find(first)

    def groups(self) -> list[list[int]]:
        found: dict[int, list[int]] = defaultdict(list)
        for item in range(len(self.parent)):
            found[self.find(item)].append(item)
        return list(found.values())


def _axis(segment: LineSegment) -> tuple[float, float, float, float]:
    length = segment.length
    return (
        segment.x1,
        segment.y1,
        (segment.x2 - segment.x1) / length,
        (segment.y2 - segment.y1) / length,
    )


def _extent(segment: LineSegment, axis) -> tuple[float, float]:
    ox, oy, ux, uy = axis
    start = (segment.x1 - ox) * ux + (segment.y1 - oy) * uy
    end = (segment.x2 - ox) * ux + (segment.y2 - oy) * uy
    return min(start, end), max(start, end)


def _run(lines: Sequence[LineSegment], members: list[int]) -> LineSegment:
    axis = _axis(lines[members[0]])
    spans = [_extent(lines[index], axis) for index in members]
    low = min(span[0] for span in spans)
    high = max(span[1] for span in spans)
    ox, oy, ux, uy = axis
    return LineSegment(ox + ux * low, oy + uy * low, ox + ux * high, oy + uy * high)


def _exploded_runs(
    lines: Sequence[LineSegment],
    members: list[int],
    deadline: float | None = None,
) -> dict[int, float]:
    short = [index for index in members if lines[index].length <= DASH_PIECE_MAX_PTS]
    joined = _Union(len(short))
    reach = DASH_GAP_MIN_PTS + DASH_OFFSET_TOLERANCE_PTS
    grid = _BoxHash([_box(lines[index].points, 0.0) for index in short], RUN_CELL_PTS)
    for position, index in enumerate(short):
        _check(deadline)
        area = _box(lines[index].points, reach)
        for other in grid.query(area):
            if other > position and _meets(lines[short[other]].points, area):
                gap = collinear_gap(lines[index], lines[short[other]])
                if gap is not None and gap < DASH_GAP_MIN_PTS:
                    joined.join(position, other)
    runs = []
    for group in joined.groups():
        indices = [short[position] for position in group]
        run = _run(lines, indices)
        if run.length <= DASH_PIECE_MAX_PTS:
            runs.append((run, indices))
    if len(runs) < DASH_MIN_PIECES:
        return {}
    size = DASH_GAP_MAX_PTS + DASH_OFFSET_TOLERANCE_PTS
    cells = [_cell(run, size) for run, _indices in runs]
    counts: dict[tuple[int, int], int] = defaultdict(int)
    for cell in cells:
        counts[cell] += 1
    crowded = {
        position
        for position, (column, row) in enumerate(cells)
        if sum(
            counts.get((column + dx, row + dy), 0)
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
        )
        > DASH_NEIGHBOUR_LIMIT
    }
    clusters = _Union(len(runs))
    run_grid = SegmentGrid([run.points for run, _indices in runs])
    for position, (run, _indices) in enumerate(runs):
        _check(deadline)
        if position in crowded:
            continue
        area = _box(run.points, size)
        for other in run_grid.query(*area):
            if (
                other <= position
                or other in crowded
                or not _meets(runs[other][0].points, area)
            ):
                continue
            gap = collinear_gap(run, runs[other][0])
            if gap is not None and DASH_GAP_MIN_PTS <= gap <= DASH_GAP_MAX_PTS + 1e-9:
                clusters.join(position, other)
    found: dict[int, float] = {}
    for group in clusters.groups():
        if len(group) < DASH_MIN_PIECES:
            continue
        gap = _pattern_gap([runs[position][0] for position in group])
        for position in group:
            for index in runs[position][1]:
                found[index] = gap
    return found


def _cell(run: LineSegment, size: float) -> tuple[int, int]:
    return (
        math.floor((run.x1 + run.x2) / 2.0 / size),
        math.floor((run.y1 + run.y2) / 2.0 / size),
    )


def _pattern_gap(runs: list[LineSegment]) -> float:
    axis = _axis(runs[0])
    spans = sorted(_extent(run, axis) for run in runs)
    gaps = [
        following[0] - current[1]
        for current, following in itertools.pairwise(spans)
        if DASH_GAP_MIN_PTS <= following[0] - current[1] <= DASH_GAP_MAX_PTS + 1e-9
    ]
    return statistics.median(gaps) if gaps else 0.0


def _classified_gaps(
    lines: Sequence[LineSegment],
    kinds: Sequence[str],
    pieces: dict[int, float],
    deadline: float | None = None,
) -> dict[int, float]:
    classified = [
        index
        for index, kind in enumerate(kinds)
        if kind == KIND_DASHED and lines[index].length > 0.0
    ]
    grid = SegmentGrid([lines[index].points for index in classified])
    found: dict[int, float] = {}
    for index in classified:
        _check(deadline)
        if index in pieces:
            continue
        best = math.inf
        area = _box(lines[index].points, DASH_GAP_MAX_PTS + DASH_OFFSET_TOLERANCE_PTS)
        for other in grid.query(*area):
            if not _meets(lines[classified[other]].points, area):
                continue
            gap = collinear_gap(lines[index], lines[classified[other]])
            if gap is not None and DASH_GAP_MIN_PTS <= gap < best:
                best = gap
        found[index] = best if best <= DASH_GAP_MAX_PTS else 0.0
    return found


def _ends(line: LineSegment) -> tuple[Point, Point]:
    return (line.x1, line.y1), (line.x2, line.y2)


def _touches(first: LineSegment, second: LineSegment) -> bool:
    return any(
        math.dist(a, b) <= DASH_JOIN_PTS for a in _ends(first) for b in _ends(second)
    )


def _touching_chains(
    segments: Sequence[LineSegment], deadline: float | None = None
) -> _Union:
    chains = _Union(len(segments))
    cells: dict[tuple[int, int], list[tuple[Point, int]]] = defaultdict(list)
    for position, segment in enumerate(segments):
        for point in _ends(segment):
            key = (
                math.floor(point[0] / _JOIN_CELL_PTS),
                math.floor(point[1] / _JOIN_CELL_PTS),
            )
            cells[key].append((point, position))
    for members in cells.values():
        for _point, position in members[1:]:
            chains.join(members[0][1], position)
    offsets = [
        (dx, dy)
        for dx in range(-_JOIN_REACH, _JOIN_REACH + 1)
        for dy in range(-_JOIN_REACH, _JOIN_REACH + 1)
        if (dx, dy) > (0, 0)
    ]
    for (column, row), members in cells.items():
        _check(deadline)
        for dx, dy in offsets:
            other = cells.get((column + dx, row + dy))
            if other is None or chains.find(members[0][1]) == chains.find(other[0][1]):
                continue
            if _cells_touch(members, other, deadline):
                chains.join(members[0][1], other[0][1])
    return chains


def _cells_touch(
    members: list[tuple[Point, int]],
    other: list[tuple[Point, int]],
    deadline: float | None,
) -> bool:
    for point, _position in members:
        _check(deadline)
        for near, _other in other:
            if math.dist(point, near) <= DASH_JOIN_PTS:
                return True
    return False


def _corner_chains(
    lines: Sequence[LineSegment],
    members: list[int],
    pieces: dict[int, float],
    deadline: float | None = None,
) -> dict[int, float]:
    dashed = [index for index in members if index in pieces]
    loose = [
        index
        for index in members
        if index not in pieces and lines[index].length <= DASH_PIECE_MAX_PTS
    ]
    if not dashed or not loose:
        return {}
    chains = _touching_chains([lines[index] for index in loose], deadline)
    dashed_ends = _EndHash([lines[index] for index in dashed])
    found: dict[int, float] = {}
    for group in chains.groups():
        _check(deadline)
        indices = [loose[position] for position in group]
        if sum(lines[index].length for index in indices) > DASH_CORNER_MAX_PTS:
            continue
        touched = {
            dashed[other]
            for index in indices
            for other in dashed_ends.near(lines[index])
            if _touches(lines[index], lines[dashed[other]])
        }
        if touched:
            gap = max(pieces[index] for index in touched)
            for index in indices:
                found[index] = gap
    return found


@dataclass(frozen=True)
class _End:
    point: Point
    outward: Point
    limit: float
    style: StyleKey


def dash_bridges(
    lines: Sequence[LineSegment],
    pieces: dict[int, float],
    deadline: float | None = None,
) -> list[tuple[Segment, StyleKey]]:
    indices = sorted(index for index in pieces if lines[index].length > 0.0)
    grid = SegmentGrid([lines[index].points for index in indices])
    ends: list[_End] = []
    cosine = math.cos(math.radians(DASH_BRIDGE_ANGLE_DEG))
    for index in indices:
        _check(deadline)
        line = lines[index]
        start, end = _ends(line)
        for point, other in ((start, end), (end, start)):
            outward = (
                (point[0] - other[0]) / line.length,
                (point[1] - other[1]) / line.length,
            )
            if _continued(point, outward, indices, lines, grid, cosine):
                continue
            ends.append(
                _End(
                    point,
                    outward,
                    bridge_limit(pieces[index]),
                    style_key(line),
                )
            )
    if not ends:
        return []
    reach = max(end.limit for end in ends)
    end_grid = SegmentGrid([end.point + end.point for end in ends])
    pairs = []
    for position, end in enumerate(ends):
        _check(deadline)
        x, y = end.point
        for other in end_grid.query(x - reach, y - reach, x + reach, y + reach):
            partner = ends[other]
            if other <= position or partner.style != end.style:
                continue
            distance = math.dist(end.point, partner.point)
            if not 0.0 < distance <= max(end.limit, partner.limit):
                continue
            dx = (partner.point[0] - x) / distance
            dy = (partner.point[1] - y) / distance
            if (
                end.outward[0] * dx + end.outward[1] * dy >= cosine
                and partner.outward[0] * dx + partner.outward[1] * dy <= -cosine
            ):
                pairs.append((distance, position, other))
    pairs.sort()
    used: set[int] = set()
    bridges = []
    for _distance, first, second in pairs:
        if first in used or second in used:
            continue
        used.update((first, second))
        bridges.append((ends[first].point + ends[second].point, ends[first].style))
    return bridges


def dashed_components(
    lines: Sequence[LineSegment],
    boundary: DashedBoundary,
    deadline: float | None = None,
) -> list[list[Segment]]:
    indices = sorted(index for index in boundary.pieces if lines[index].length > 0.0)
    grid = SegmentGrid([lines[index].points for index in indices])
    joined = _Union(len(indices))
    owners: dict[Point, dict[StyleKey, int]] = defaultdict(dict)
    for position, index in enumerate(indices):
        _check(deadline)
        for point in _ends(lines[index]):
            owners[point][style_key(lines[index])] = position
            x, y = point
            for other in grid.query(
                x - DASH_JOIN_PTS,
                y - DASH_JOIN_PTS,
                x + DASH_JOIN_PTS,
                y + DASH_JOIN_PTS,
            ):
                if joined.find(position) == joined.find(other):
                    continue
                line = lines[indices[other]]
                if (
                    style_key(line) == style_key(lines[index])
                    and point_segment_distance(x, y, *line.points) <= DASH_JOIN_PTS
                ):
                    joined.join(position, other)
    placed: list[tuple[int, Segment]] = []
    for bridge, style in zip(boundary.bridges, boundary.bridge_styles, strict=True):
        first, second = owners[bridge[:2]], owners[bridge[2:]]
        if style in first and style in second:
            joined.join(first[style], second[style])
            placed.append((first[style], bridge))
    members: dict[int, list[Segment]] = defaultdict(list)
    for position, index in enumerate(indices):
        members[joined.find(position)].append(lines[index].points)
    for position, bridge in placed:
        members[joined.find(position)].append(bridge)
    return list(members.values())


def _continued(
    point: Point,
    outward: Point,
    indices: list[int],
    lines: Sequence[LineSegment],
    grid: SegmentGrid,
    cosine: float,
) -> bool:
    x, y = point
    for other in grid.query(
        x - DASH_JOIN_PTS, y - DASH_JOIN_PTS, x + DASH_JOIN_PTS, y + DASH_JOIN_PTS
    ):
        line = lines[indices[other]]
        if point_segment_distance(x, y, *line.points) > DASH_JOIN_PTS:
            continue
        for end in _ends(line):
            away = math.dist(point, end)
            if away > DASH_JOIN_PTS and (
                (end[0] - x) * outward[0] + (end[1] - y) * outward[1] >= cosine * away
            ):
                return True
    return False
