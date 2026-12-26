import math
import time
from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import islice, pairwise

from .ai_linework import SegmentGrid, is_symbol_box

_PARALLEL_EPSILON = 1e-12
_MIN_CELL_MEMBERS = 2
_CHAIN_VERTEX_DEGREE = 2
_SAME_POINT_EPSILON = 1e-9


MAX_REGION_SEGMENTS = 20000
OPENING_ANGLE_DEG = 15.0
OPENING_NECK_RATIO = 3.0
PAIR_ANGLE_BUCKET_DEG = 1.0
PAIR_CELL_MIN_PADDINGS = 8.0
PAIR_MAX_CELLS_PER_SEGMENT = 4096
DEADLINE_CHECK_EVERY = 256
Point = tuple[float, float]
Ring = tuple[Point, ...]
Box = tuple[float, float, float, float]


class RegionTooComplex(Exception):
    """Raised when a region search gets more segments than MAX_REGION_SEGMENTS."""


class RegionSearchTimeout(Exception):
    """The region search passed its deadline."""


def _region_search_ran_out_of_time() -> RegionSearchTimeout:
    return RegionSearchTimeout("The region search ran out of time")


def _more_than_line_segments_use(max_region_segments) -> RegionTooComplex:
    return RegionTooComplex(
        f"More than {max_region_segments} line segments; use a smaller bounding box.",
    )


@dataclass
class PairingWork:
    registered: int = 0
    examined: int = 0
    oversized: int = 0
    longest_walk: int = 0


def check_deadline(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise _region_search_ran_out_of_time()


@dataclass(frozen=True)
class RegionGap:
    p1: Point
    p2: Point
    length: float


@dataclass(frozen=True)
class PlanarRegion:
    outer: Ring
    holes: tuple[Ring, ...]
    area: float
    gaps: tuple[RegionGap, ...]


@dataclass(frozen=True)
class PlanarRegionReport:
    regions: tuple[PlanarRegion, ...]
    suppressed: tuple[Box, ...]


def ring_area(ring: Sequence[Point]) -> float:
    total = 0.0
    count = len(ring)
    for index in range(count):
        x1, y1 = ring[index]
        x2, y2 = ring[(index + 1) % count]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def point_in_ring(point: Point, ring: Sequence[Point]) -> bool:
    x, y = point
    inside = False
    count = len(ring)
    for index in range(count):
        x1, y1 = ring[index]
        x2, y2 = ring[(index + 1) % count]
        if (y1 > y) != (y2 > y):
            crossing = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if crossing > x:
                inside = not inside
    return inside


class _VertexIndex:
    def __init__(self, tolerance: float):
        self._tolerance = tolerance
        self.tolerance = tolerance
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.points: list[Point] = []

    def _cell(self, point: Point) -> tuple[int, int]:
        return (
            math.floor(point[0] / self._tolerance),
            math.floor(point[1] / self._tolerance),
        )

    def add(self, point: Point) -> int:
        cx, cy = self._cell(point)
        best = None
        best_distance = self._tolerance
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for vertex in self._cells.get((cx + dx, cy + dy), ()):
                    distance = math.dist(self.points[vertex], point)
                    if distance <= best_distance:
                        best = vertex
                        best_distance = distance
        if best is not None:
            return best
        self.points.append((float(point[0]), float(point[1])))
        vertex = len(self.points) - 1
        self._cells[(cx, cy)].append(vertex)
        return vertex

    def find(self, point: Point) -> int | None:
        cx, cy = self._cell(point)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for vertex in self._cells.get((cx + dx, cy + dy), ()):
                    if math.dist(self.points[vertex], point) <= self._tolerance:
                        return vertex
        return None


def _segment_point_parameter(a: Point, b: Point, p: Point) -> tuple[float, float]:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return 0.0, math.dist(a, p)
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq
    t = max(0.0, min(1.0, t))
    foot = (a[0] + t * dx, a[1] + t * dy)
    return t, math.dist(foot, p)


def _intersection(a: Point, b: Point, c: Point, d: Point) -> tuple[float, Point] | None:
    rx, ry = b[0] - a[0], b[1] - a[1]
    sx, sy = d[0] - c[0], d[1] - c[1]
    denominator = rx * sy - ry * sx
    if abs(denominator) < _PARALLEL_EPSILON:
        return None
    qx, qy = c[0] - a[0], c[1] - a[1]
    t = (qx * sy - qy * sx) / denominator
    u = (qx * ry - qy * rx) / denominator
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return t, (a[0] + t * rx, a[1] + t * ry)
    return None


def _pair_cell_size(segments: list[tuple[Point, Point]], padding: float) -> float:
    xs = [value for a, b in segments for value in (a[0], b[0])]
    ys = [value for a, b in segments for value in (a[1], b[1])]
    extent = max(max(xs) - min(xs), max(ys) - min(ys))
    lengths = sorted(math.dist(a, b) for a, b in segments)
    typical = lengths[len(lengths) // 2]
    return max(
        min(typical, extent / max(1.0, math.sqrt(len(segments)))),
        PAIR_CELL_MIN_PADDINGS * padding,
        1e-6,
    )


def _near_cells(a: Point, b: Point, reach: float, cell: float):
    (x1, y1), (x2, y2) = (a, b) if a[0] <= b[0] else (b, a)
    dx = x2 - x1
    dy = y2 - y1
    for column in range(
        math.floor((x1 - reach) / cell), math.floor((x2 + reach) / cell) + 1
    ):
        if dx == 0.0:
            low, high = min(y1, y2), max(y1, y2)
        else:
            left = max(x1, column * cell - reach)
            right = min(x2, (column + 1) * cell + reach)
            if left > right:
                continue
            ya = y1 + (left - x1) / dx * dy
            yb = y1 + (right - x1) / dx * dy
            low, high = min(ya, yb), max(ya, yb)
        for row in range(
            math.floor((low - reach) / cell),
            math.floor((high + reach) / cell) + 1,
        ):
            yield column, row


def _walk_estimate(a: Point, b: Point, reach: float, cell: float) -> int:
    columns = (
        math.floor((max(a[0], b[0]) + reach) / cell)
        - math.floor((min(a[0], b[0]) - reach) / cell)
        + 1
    )
    rows = (
        math.floor((max(a[1], b[1]) + reach) / cell)
        - math.floor((min(a[1], b[1]) - reach) / cell)
        + 1
    )
    return rows + 3 * columns


def _direction_bucket(a: Point, b: Point, buckets: int) -> int | None:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    if dx * dx + dy * dy == 0.0:
        return None
    step = math.pi / buckets
    angle = math.atan2(dy, dx) % math.pi
    return math.floor((angle + step / 2.0) / step) % buckets


def _line_offset(a: Point, b: Point, normal: Point, center: Point) -> float:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    t = ((center[0] - a[0]) * dx + (center[1] - a[1]) * dy) / (dx * dx + dy * dy)
    return normal[0] * (a[0] + t * dx) + normal[1] * (a[1] + t * dy)


def _add_pair(
    first: int, second: int, boxes: list[Box], found: set[tuple[int, int]]
) -> None:
    a = boxes[first]
    b = boxes[second]
    if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
        found.add((first, second) if first < second else (second, first))


def _cell_pairs(
    members: list[int],
    segments: list[tuple[Point, Point]],
    buckets: list[int | None],
    boxes: list[Box],
    center: Point,
    window: float,
    found: set[tuple[int, int]],
) -> int:
    examined = 0
    groups: dict[int | None, list[int]] = defaultdict(list)
    for member in members:
        groups[buckets[member]].append(member)
    keys = sorted(groups, key=lambda key: -1 if key is None else key)
    for position, key in enumerate(keys):
        group = groups[key]
        for other_key in keys[position + 1 :]:
            examined += len(group) * len(groups[other_key])
            for first in group:
                for second in groups[other_key]:
                    _add_pair(first, second, boxes, found)
        if key is None:
            examined += len(group) * (len(group) - 1) // 2
            for index, first in enumerate(group):
                for second in group[index + 1 :]:
                    _add_pair(first, second, boxes, found)
            continue
        angle = key * math.radians(PAIR_ANGLE_BUCKET_DEG)
        normal = (-math.sin(angle), math.cos(angle))
        ordered = sorted(
            (_line_offset(*segments[member], normal, center), member)
            for member in group
        )
        for index, (offset, first) in enumerate(ordered):
            for other_offset, second in ordered[index + 1 :]:
                if other_offset - offset > window:
                    break
                examined += 1
                _add_pair(first, second, boxes, found)
    return examined


def _candidate_pairs(
    segments: list[tuple[Point, Point]],
    padding: float,
    deadline: float | None = None,
) -> list[tuple[int, int]]:
    return _candidate_pairs_with_work(segments, padding, deadline)[0]


def _candidate_pairs_with_work(
    segments: list[tuple[Point, Point]],
    padding: float,
    deadline: float | None = None,
) -> tuple[list[tuple[int, int]], PairingWork]:
    work = PairingWork()
    if not segments:
        return [], work
    cell = _pair_cell_size(segments, padding)
    reach = padding * (1.0 + 1e-9) + 1e-9
    count = round(180.0 / PAIR_ANGLE_BUCKET_DEG)
    buckets = [_direction_bucket(a, b, count) for a, b in segments]
    boxes = [
        (
            min(a[0], b[0]) - padding,
            min(a[1], b[1]) - padding,
            max(a[0], b[0]) + padding,
            max(a[1], b[1]) + padding,
        )
        for a, b in segments
    ]
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    oversized: list[int] = []
    for position, (a, b) in enumerate(segments):
        check_deadline(deadline)
        if _walk_estimate(a, b, reach, cell) > PAIR_MAX_CELLS_PER_SEGMENT:
            oversized.append(position)
            continue
        keys = list(
            islice(_near_cells(a, b, reach, cell), PAIR_MAX_CELLS_PER_SEGMENT + 1)
        )
        if len(keys) > PAIR_MAX_CELLS_PER_SEGMENT:
            oversized.append(position)
            continue
        for key in keys:
            cells[key].append(position)
        work.registered += len(keys)
        work.longest_walk = max(work.longest_walk, len(keys))
    work.oversized = len(oversized)
    half_angle = math.radians(PAIR_ANGLE_BUCKET_DEG) / 2.0
    window = (
        reach + (2.0 * math.sqrt(2.0) * cell + 2.0 * reach) * math.sin(half_angle)
    ) * (1.0 + 1e-9) + 1e-9
    found: set[tuple[int, int]] = set()
    for visited, ((column, row), members) in enumerate(cells.items()):
        if visited % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        if len(members) < _MIN_CELL_MEMBERS:
            continue
        center = ((column + 0.5) * cell, (row + 0.5) * cell)
        work.examined += _cell_pairs(
            members, segments, buckets, boxes, center, window, found
        )
    for first in oversized:
        for second in range(len(segments)):
            if second % DEADLINE_CHECK_EVERY == 0:
                check_deadline(deadline)
            if second != first:
                _add_pair(first, second, boxes, found)
        work.examined += len(segments) - 1
    return sorted(found), work


def _split_at_near_split_points(
    segments: list[tuple[Point, Point]],
    pairs: list[tuple[int, int]],
    splits: dict[int, list[tuple[float, Point]]],
    tolerance: float,
    deadline: float | None = None,
) -> None:
    found = {owner: {point for _t, point in near} for owner, near in splits.items()}
    exact = tolerance * 1e-6
    extra: list[tuple[int, float, Point]] = []
    for visited, (first, second) in enumerate(pairs):
        if visited % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        for owner, other in ((first, second), (second, first)):
            p, q = segments[owner]
            for point in found.get(other, ()):
                t, distance = _segment_point_parameter(p, q, point)
                if exact < distance <= tolerance:
                    foot = (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))
                    extra.append((owner, t, foot))
    for owner, t, foot in extra:
        splits[owner].append((t, foot))


def _split_segments(
    segments: list[tuple[Point, Point]],
    index: _VertexIndex,
    tolerance: float,
    marked_from: int | None = None,
    deadline: float | None = None,
) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    splits: dict[int, list[tuple[float, Point]]] = defaultdict(list)
    pairs = _candidate_pairs(segments, tolerance, deadline)
    for checked, (first, second) in enumerate(pairs):
        if checked % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        a, b = segments[first]
        c, d = segments[second]
        hit = _intersection(a, b, c, d)
        if hit is not None:
            splits[first].append((hit[0], hit[1]))
            t_second, _distance = _segment_point_parameter(c, d, hit[1])
            splits[second].append((t_second, hit[1]))
        for owner, (p, q), others in (
            (first, (a, b), (c, d)),
            (second, (c, d), (a, b)),
        ):
            for endpoint in others:
                t, distance = _segment_point_parameter(p, q, endpoint)
                if distance <= tolerance:
                    foot = (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))
                    splits[owner].append((t, foot))
    _split_at_near_split_points(segments, pairs, splits, tolerance, deadline)
    added: set[Point] = set()
    for owner_splits in splits.values():
        for _t, point in owner_splits:
            if point not in added:
                added.add(point)
                index.add(point)
    edges: set[tuple[int, int]] = set()
    drawn: set[tuple[int, int]] = set()
    for position, (a, b) in enumerate(segments):
        if position % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        points = [(0.0, a), (1.0, b), *splits.get(position, [])]
        points.sort(key=lambda item: item[0])
        vertices = []
        for _t, point in points:
            vertex = index.add(point)
            if not vertices or vertices[-1] != vertex:
                vertices.append(vertex)
        for u, v in pairwise(vertices):
            if u != v:
                edge = (min(u, v), max(u, v))
                edges.add(edge)
                if marked_from is None or position < marked_from:
                    drawn.add(edge)
    return edges, edges - drawn


def _adjacency(edges: Iterable[tuple[int, int]]) -> dict[int, set[int]]:
    neighbours: dict[int, set[int]] = defaultdict(set)
    for u, v in edges:
        neighbours[u].add(v)
        neighbours[v].add(u)
    return neighbours


class _NearVertices:
    def __init__(self, points: list[Point], vertices: Iterable[int], reach: float):
        self._cell = reach * (1.0 + 1e-9) + 1e-12
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for vertex in vertices:
            self._cells[self._key(points[vertex])].append(vertex)

    def _key(self, point: Point) -> tuple[int, int]:
        return (
            math.floor(point[0] / self._cell),
            math.floor(point[1] / self._cell),
        )

    def near(self, point: Point) -> list[int]:
        cx, cy = self._key(point)
        found = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                found.extend(self._cells.get((cx + dx, cy + dy), ()))
        return found


def _close_gaps(
    edges: set[tuple[int, int]],
    index: _VertexIndex,
    gap_close: float,
    deadline: float | None = None,
) -> list[tuple[int, int]]:
    if gap_close <= 0.0:
        return []
    reach = gap_close * (1.0 + 1e-9) + 1e-9
    closures = []
    neighbours = _adjacency(edges)
    dangling = sorted(vertex for vertex, near in neighbours.items() if len(near) == 1)
    order = {vertex: position for position, vertex in enumerate(sorted(neighbours))}
    near_dangling = _NearVertices(index.points, dangling, reach)
    near_any = _NearVertices(index.points, list(neighbours), reach)
    used: set[int] = set()
    for checked, vertex in enumerate(dangling):
        if checked % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        if vertex in used:
            continue
        point = index.points[vertex]
        best = None
        best_distance = reach
        for other in sorted(near_dangling.near(point)):
            if (
                other == vertex
                or other in used
                or other in neighbours[vertex]
                or _runs_along_an_edge(index.points, neighbours, vertex, other)
                or _passes_a_neighbour(
                    index.points, neighbours, vertex, other, index.tolerance
                )
            ):
                continue
            distance = math.dist(point, index.points[other])
            if distance <= best_distance:
                best = other
                best_distance = distance
        if best is None:
            for other in sorted(near_any.near(point), key=order.__getitem__):
                if (
                    other == vertex
                    or other in neighbours[vertex]
                    or len(neighbours[other]) < _CHAIN_VERTEX_DEGREE
                    or _runs_along_an_edge(index.points, neighbours, vertex, other)
                    or _passes_a_neighbour(
                        index.points, neighbours, vertex, other, index.tolerance
                    )
                ):
                    continue
                distance = math.dist(point, index.points[other])
                if distance <= best_distance:
                    best = other
                    best_distance = distance
        if best is None:
            continue
        edge = (min(vertex, best), max(vertex, best))
        if edge in edges:
            continue
        edges.add(edge)
        neighbours[vertex].add(best)
        neighbours[best].add(vertex)
        closures.append(edge)
        used.add(vertex)
        used.add(best)
    return closures


def _runs_along_an_edge(
    points: list[Point], neighbours: dict[int, set[int]], first: int, second: int
) -> bool:
    for start, end in ((first, second), (second, first)):
        sx, sy = points[start]
        ex, ey = points[end][0] - sx, points[end][1] - sy
        for near in neighbours[start]:
            nx, ny = points[near][0] - sx, points[near][1] - sy
            length = math.hypot(ex, ey) * math.hypot(nx, ny)
            if abs(ex * ny - ey * nx) <= 1e-9 * length and ex * nx + ey * ny > 0.0:
                return True
    return False


def _passes_a_neighbour(
    points: list[Point],
    neighbours: dict[int, set[int]],
    first: int,
    second: int,
    tolerance: float,
) -> bool:
    for start, end in ((first, second), (second, first)):
        for near in neighbours[start]:
            if near == end:
                continue
            t, distance = _segment_point_parameter(
                points[start], points[end], points[near]
            )
            if 0.0 < t < 1.0 and distance <= tolerance:
                return True
    return False


def _prune_dangling(edges: set[tuple[int, int]]) -> None:
    neighbours = _adjacency(edges)
    queue = deque(vertex for vertex, near in neighbours.items() if len(near) == 1)
    while queue:
        vertex = queue.popleft()
        near = neighbours[vertex]
        if len(near) != 1:
            continue
        (other,) = near
        edges.discard((min(vertex, other), max(vertex, other)))
        near.clear()
        neighbours[other].discard(vertex)
        if len(neighbours[other]) == 1:
            queue.append(other)


def _trace_cycles(
    edges: set[tuple[int, int]],
    points: list[Point],
    deadline: float | None = None,
) -> list[list[int]]:
    neighbours = _adjacency(edges)
    ordered = {
        vertex: sorted(
            near,
            key=lambda other, vertex=vertex: math.atan2(
                points[other][1] - points[vertex][1],
                points[other][0] - points[vertex][0],
            ),
        )
        for vertex, near in neighbours.items()
    }
    visited: set[tuple[int, int]] = set()
    cycles = []
    for checked, (u, v) in enumerate(sorted(edges)):
        if checked % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        for start in ((u, v), (v, u)):
            if start in visited:
                continue
            cycle = []
            half = start
            while half not in visited:
                visited.add(half)
                cycle.append(half[0])
                tail, head = half
                around = ordered[head]
                position = around.index(tail)
                half = (head, around[position - 1])
            cycles.append(cycle)
    return cycles


def _components(edges: set[tuple[int, int]]) -> dict[int, int]:
    parent: dict[int, int] = {}

    def find(vertex: int) -> int:
        parent.setdefault(vertex, vertex)
        while parent[vertex] != vertex:
            parent[vertex] = parent[parent[vertex]]
            vertex = parent[vertex]
        return vertex

    for u, v in sorted(edges):
        first, second = find(u), find(v)
        parent[max(first, second)] = min(first, second)
    return {vertex: find(vertex) for vertex in list(parent)}


def _finite_pairs(segments) -> list[tuple[Point, Point]]:
    return [
        ((float(x1), float(y1)), (float(x2), float(y2)))
        for x1, y1, x2, y2 in segments
        if all(math.isfinite(float(value)) for value in (x1, y1, x2, y2))
    ]


def _canonical_segments(
    segments: list[tuple[Point, Point]],
) -> list[tuple[Point, Point]]:
    oriented = [(a, b) if a <= b else (b, a) for a, b in segments]
    return sorted(oriented, key=lambda line: (-math.dist(*line), line))


def check_segment_count(count: int) -> None:
    if count > MAX_REGION_SEGMENTS:
        raise _more_than_line_segments_use(MAX_REGION_SEGMENTS)


def find_planar_regions(
    segments: Sequence[tuple[float, float, float, float]],
    snap_tol: float,
    gap_close: float,
    min_area: float = 1e-6,
) -> list[PlanarRegion]:
    return list(
        find_planar_regions_report(segments, snap_tol, gap_close, min_area).regions
    )


def find_planar_regions_report(
    segments: Sequence[tuple[float, float, float, float]],
    snap_tol: float,
    gap_close: float,
    min_area: float = 1e-6,
    symbol_max: float = 0.0,
    closures: Sequence[tuple[float, float, float, float]] = (),
    deadline: float | None = None,
) -> PlanarRegionReport:
    clean = _canonical_segments(_finite_pairs(segments))
    given = _canonical_segments(_finite_pairs(closures))
    check_segment_count(len(clean) + len(given))
    tolerance = max(float(snap_tol), 1e-6)
    index = _VertexIndex(tolerance)
    edges, given_edges = _split_segments(
        clean + given, index, tolerance, len(clean) if given else None, deadline
    )
    closures_found = _close_gaps(edges, index, float(gap_close), deadline)
    _prune_dangling(edges)
    points = index.points
    component_of = _components(edges)
    faces: dict[int, list[list[int]]] = defaultdict(list)
    outers: dict[int, list[int]] = {}
    for cycle in _trace_cycles(edges, points, deadline):
        ring = [points[vertex] for vertex in cycle]
        area = ring_area(ring)
        component = component_of[cycle[0]]
        if area > 0.0:
            faces[component].append(cycle)
        elif component not in outers or area < ring_area(
            [points[v] for v in outers[component]]
        ):
            outers[component] = cycle
    closure_set = set(closures_found) | given_edges
    candidates = []
    for component, component_faces in faces.items():
        candidates.extend((component, cycle) for cycle in component_faces)
        if len(component_faces) > 1 and component in outers:
            candidates.append((component, list(reversed(outers[component]))))
    outer_rings = {
        component: tuple(points[vertex] for vertex in reversed(cycle))
        for component, cycle in outers.items()
    }
    ring_keys = list(outer_rings)
    ring_boxes = [_ring_box(outer_rings[key]) for key in ring_keys]
    box_grid = SegmentGrid(ring_boxes)
    suppressed: dict[int, Box] = {}
    regions = []
    for component, cycle in candidates:
        check_deadline(deadline)
        ring = _ring_from_lowest_left(tuple(points[vertex] for vertex in cycle))
        holes = []
        inside = [
            ring_keys[position]
            for position in box_grid.query(*_ring_box(ring))
            if ring_keys[position] != component
            and _ring_inside(outer_rings[ring_keys[position]], ring)
        ]
        inside_set = set(inside)
        for other in inside:
            check_deadline(deadline)
            other_ring = outer_rings[other]
            other_box = _ring_box(other_ring)
            nested = any(
                ring_keys[position] not in (component, other)
                and ring_keys[position] in inside_set
                and _ring_inside(other_ring, outer_rings[ring_keys[position]])
                for position in box_grid.query(*other_box)
                if _box_contains(ring_boxes[position], other_box)
            )
            if nested:
                continue
            if is_symbol_box(other_box, symbol_max):
                suppressed[other] = other_box
                continue
            holes.append(other_ring)
        area = abs(ring_area(ring)) - sum(abs(ring_area(hole)) for hole in holes)
        if area <= min_area:
            continue
        ring_edges = {
            (min(u, v), max(u, v))
            for u, v in zip(cycle, cycle[1:] + cycle[:1], strict=False)
        }
        gaps = tuple(
            sorted(
                (
                    RegionGap(
                        min(points[u], points[v]),
                        max(points[u], points[v]),
                        math.dist(points[u], points[v]),
                    )
                    for u, v in closure_set & ring_edges
                ),
                key=lambda gap: (gap.p1, gap.p2),
            )
        )
        regions.append(PlanarRegion(ring, tuple(holes), area, gaps))
    regions.sort(key=lambda region: -region.area)
    return PlanarRegionReport(tuple(regions), tuple(sorted(suppressed.values())))


def opening_candidates(
    segments: Sequence[tuple[float, float, float, float]],
    snap_tol: float,
    min_length: float,
    max_length: float,
    ring: Sequence[Point] = (),
    deadline: float | None = None,
) -> list[tuple[float, float, float, float]]:
    clean = _canonical_segments(_finite_pairs(segments))
    tolerance = max(float(snap_tol), 1e-6)
    index = _VertexIndex(tolerance)
    edges, _given = _split_segments(clean, index, tolerance, deadline=deadline)
    points = index.points
    neighbours = _adjacency(edges)
    edge_list = sorted(edges)
    grid = SegmentGrid([points[u] + points[v] for u, v in edge_list])
    cosine = math.cos(math.radians(OPENING_ANGLE_DEG))
    found: dict[tuple[int, int], tuple[Point, Point]] = {}
    unbounded = (-math.inf, -math.inf, math.inf, math.inf)
    left, top, right, bottom = _ring_box(ring) if ring else unbounded
    chain_ends = {
        vertex: _chain_end(neighbours, vertex)
        for vertex, near in neighbours.items()
        if len(near) == 1
    }
    outward = {
        vertex: _unit(points[next(iter(neighbours[vertex]))], points[vertex])
        for vertex in chain_ends
    }
    attached = _NearVertices(
        points,
        [vertex for vertex, end in chain_ends.items() if end is None],
        max_length,
    )

    def facing(vertex: int, other: int) -> bool:
        distance = math.dist(points[vertex], points[other])
        chord = (
            points[other][0] - points[vertex][0],
            points[other][1] - points[vertex][1],
        )
        return (
            min_length < distance <= max_length
            and _dot(outward[vertex], chord) >= cosine * distance
            and -_dot(outward[other], chord) >= cosine * distance
        )

    for checked, vertex in enumerate(sorted(chain_ends)):
        if checked % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        point = points[vertex]
        if not (
            left - tolerance <= point[0] <= right + tolerance
            and top - tolerance <= point[1] <= bottom + tolerance
        ):
            continue
        end = chain_ends[vertex]
        best = min(
            (
                (math.dist(point, points[other]), points[other])
                for other in ([end] if end is not None else attached.near(point))
                if facing(vertex, other)
            ),
            default=None,
        )
        if best is None and end is None:
            best = _facing_foot(
                point, outward[vertex], grid, min_length, max_length, cosine
            )
        if best is not None:
            _keep_opening(found, point, best[1], grid, tolerance)
    jambs = [index.find(point) for point in ring]
    along = [0.0]
    for position, point in enumerate(ring):
        along.append(along[-1] + math.dist(point, ring[(position + 1) % len(ring)]))

    def jamb_pair(position: int, other_position: int) -> bool:
        vertex = jambs[position]
        other = jambs[other_position]
        distance = math.dist(points[vertex], points[other])
        path = abs(along[other_position] - along[position])
        if (
            not min_length < distance <= max_length
            or min(path, along[-1] - path) < OPENING_NECK_RATIO * distance
        ):
            return False
        chord = _unit(points[vertex], points[other])
        middle = (
            (points[vertex][0] + points[other][0]) / 2.0,
            (points[vertex][1] + points[other][1]) / 2.0,
        )
        return (
            _continues(points, neighbours, vertex, chord, cosine)
            and _continues(points, neighbours, other, (-chord[0], -chord[1]), cosine)
            and grid.distance(middle, tolerance) > tolerance
            and point_in_ring(middle, ring)
        )

    corners = [position for position, vertex in enumerate(jambs) if vertex is not None]
    near_corners = _NearVertices(list(ring), corners, max_length)
    for checked, position in enumerate(corners):
        if checked % DEADLINE_CHECK_EVERY == 0:
            check_deadline(deadline)
        start = points[jambs[position]]
        best = min(
            (
                (math.dist(start, points[jambs[other]]), points[jambs[other]])
                for other in near_corners.near(ring[position])
                if jamb_pair(position, other)
            ),
            default=None,
        )
        if best is not None:
            _keep_opening(found, start, best[1], grid, tolerance)
    return [first + second for first, second in found.values()]


def _ring_from_lowest_left(ring: Ring) -> Ring:
    start = min(
        range(len(ring)), key=lambda position: (ring[position][1], ring[position])
    )
    return ring[start:] + ring[:start]


def _unit(start: Point, end: Point) -> Point:
    length = math.dist(start, end)
    return ((end[0] - start[0]) / length, (end[1] - start[1]) / length)


def _dot(first: Point, second: Point) -> float:
    return first[0] * second[0] + first[1] * second[1]


def _chain_end(neighbours: dict[int, set[int]], vertex: int) -> int | None:
    previous, current = vertex, next(iter(neighbours[vertex]))
    while len(neighbours[current]) == _CHAIN_VERTEX_DEGREE:
        previous, current = (
            current,
            next(other for other in neighbours[current] if other != previous),
        )
    return current if len(neighbours[current]) == 1 else None


def _continues(
    points: list[Point],
    neighbours: dict[int, set[int]],
    vertex: int,
    chord: Point,
    cosine: float,
) -> bool:
    return any(
        _dot(_unit(points[near], points[vertex]), chord) >= cosine
        for near in neighbours[vertex]
    )


def _facing_foot(
    point: Point,
    outward: Point,
    grid: SegmentGrid,
    min_length: float,
    max_length: float,
    cosine: float,
) -> tuple[float, Point] | None:
    x, y = point
    feet = []
    for position in grid.query(
        x - max_length, y - max_length, x + max_length, y + max_length
    ):
        x1, y1, x2, y2 = grid.segment(position)
        t, distance = _segment_point_parameter((x1, y1), (x2, y2), point)
        foot = (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
        if (
            min_length < distance <= max_length
            and _dot(outward, (foot[0] - x, foot[1] - y)) >= cosine * distance
        ):
            feet.append((distance, foot))
    return min(feet, default=None)


def _keep_opening(
    found: dict[tuple[int, int], tuple[Point, Point]],
    first: Point,
    second: Point,
    grid: SegmentGrid,
    tolerance: float,
) -> None:
    length = math.dist(first, second)
    margin = tolerance / length
    for position in grid.query(
        min(first[0], second[0]),
        min(first[1], second[1]),
        max(first[0], second[0]),
        max(first[1], second[1]),
    ):
        x1, y1, x2, y2 = grid.segment(position)
        hit = _intersection(first, second, (x1, y1), (x2, y2))
        if hit is not None and margin < hit[0] < 1.0 - margin:
            return
    key = tuple(sorted((_grid_key(first, tolerance), _grid_key(second, tolerance))))
    found.setdefault(key, (first, second))


def _grid_key(point: Point, tolerance: float) -> tuple[int, int]:
    return (round(point[0] / tolerance), round(point[1] / tolerance))


def _ring_box(ring: Sequence[Point]) -> Box:
    xs = [point[0] for point in ring]
    ys = [point[1] for point in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def _box_contains(outer: Box, inner: Box) -> bool:
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and outer[2] >= inner[2]
        and outer[3] >= inner[3]
    )


def _ring_inside(inner: Ring, outer: Ring) -> bool:
    if not inner:
        return False
    probe = inner[0]
    if any(math.dist(probe, vertex) < _SAME_POINT_EPSILON for vertex in outer):
        return False
    return point_in_ring(probe, outer) and abs(ring_area(inner)) < abs(ring_area(outer))
