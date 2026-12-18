import heapq
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

TILE_PX = 512
TILE_OVERLAP_PX = 2
TILE_TEXTURE_PX = TILE_PX + 2 * TILE_OVERLAP_PX
LEVEL_HALF_STEP = 0.5
MIN_TILE_DISTANCE = 1e-6
LEVEL_COUNT_EPSILON = 1e-9
DEFAULT_MAX_TILES = 160
DEFAULT_NEAR = 1.0
DEFAULT_FAR = 1.0e7
MATRIX_SIZE = 16
PARALLEL_UP_LIMIT = 0.999


class PlanTileKey(NamedTuple):
    level: int
    col: int
    row: int


@dataclass(frozen=True)
class PlanPlane:
    min_x: float
    min_y: float
    width: float
    height: float
    z: float
    flip_u: bool = False
    flip_v: bool = False


@dataclass(frozen=True)
class PlanTileFrame:
    scale: float
    x_px: int
    y_px: int
    size_px: int


@dataclass(frozen=True)
class PlanTileView:
    view_projection: tuple[float, ...]
    eye: tuple[float, float, float]
    focal_px: float
    bias: float = 0.0
    max_tiles: int = DEFAULT_MAX_TILES


class PlanTileGrid:
    def __init__(
        self,
        page_width_pts: float,
        page_height_pts: float,
        plane: PlanPlane,
        max_render_scale: float,
    ):
        self.page_width_pts = float(page_width_pts)
        self.page_height_pts = float(page_height_pts)
        self.plane = plane
        self._longest_pts = max(self.page_width_pts, self.page_height_pts)
        self.base_scale = TILE_PX / self._longest_pts
        ratio = max(1.0, float(max_render_scale) / self.base_scale)
        self.max_level = max(0, math.ceil(math.log2(ratio) - LEVEL_COUNT_EPSILON))
        self.points_per_unit = max(
            self.page_width_pts / plane.width, self.page_height_pts / plane.height
        )

    def level_scale(self, level: int) -> float:
        return self.base_scale * (2.0**level)

    def level_size_px(self, level: int) -> tuple[float, float]:
        scale = self.level_scale(level)
        return self.page_width_pts * scale, self.page_height_pts * scale

    def columns(self, level: int) -> int:
        return _tile_count(self.page_width_pts / self._longest_pts, level)

    def rows(self, level: int) -> int:
        return _tile_count(self.page_height_pts / self._longest_pts, level)

    def level_tiles(self, level: int) -> list[PlanTileKey]:
        return [
            PlanTileKey(level, col, row)
            for row in range(self.rows(level))
            for col in range(self.columns(level))
        ]

    def children(self, key: PlanTileKey) -> list[PlanTileKey]:
        if key.level >= self.max_level:
            return []
        level = key.level + 1
        columns = self.columns(level)
        rows = self.rows(level)
        return [
            PlanTileKey(level, col, row)
            for row in (2 * key.row, 2 * key.row + 1)
            for col in (2 * key.col, 2 * key.col + 1)
            if col < columns and row < rows
        ]

    def parent(self, key: PlanTileKey) -> PlanTileKey | None:
        if key.level <= 0:
            return None
        return PlanTileKey(key.level - 1, key.col // 2, key.row // 2)

    def tile_page_rect(self, key: PlanTileKey) -> tuple[float, float, float, float]:
        width_px, height_px = self.level_size_px(key.level)
        s0 = key.col * TILE_PX / width_px
        t0 = key.row * TILE_PX / height_px
        s1 = min(1.0, (key.col + 1) * TILE_PX / width_px)
        t1 = min(1.0, (key.row + 1) * TILE_PX / height_px)
        return s0, t0, s1, t1

    def tile_render_frame(self, key: PlanTileKey) -> PlanTileFrame:
        return PlanTileFrame(
            self.level_scale(key.level),
            key.col * TILE_PX - TILE_OVERLAP_PX,
            key.row * TILE_PX - TILE_OVERLAP_PX,
            TILE_TEXTURE_PX,
        )

    def tile_texture_rect(self, key: PlanTileKey) -> tuple[float, float, float, float]:
        width_px, height_px = self.level_size_px(key.level)
        left = key.col * TILE_PX
        top = key.row * TILE_PX
        right = min(float(left + TILE_PX), width_px)
        bottom = min(float(top + TILE_PX), height_px)
        return (
            TILE_OVERLAP_PX / TILE_TEXTURE_PX,
            TILE_OVERLAP_PX / TILE_TEXTURE_PX,
            (right - left + TILE_OVERLAP_PX) / TILE_TEXTURE_PX,
            (bottom - top + TILE_OVERLAP_PX) / TILE_TEXTURE_PX,
        )

    def page_point_world(self, s: float, t: float) -> tuple[float, float, float]:
        plane = self.plane
        u = 1.0 - s if plane.flip_u else s
        v = 1.0 - t if plane.flip_v else t
        return plane.min_x + u * plane.width, plane.min_y + v * plane.height, plane.z

    def tile_world_corners(self, key: PlanTileKey) -> tuple[tuple[float, ...], ...]:
        s0, t0, s1, t1 = self.tile_page_rect(key)
        return (
            self.page_point_world(s0, t0),
            self.page_point_world(s1, t0),
            self.page_point_world(s1, t1),
            self.page_point_world(s0, t1),
        )

    def tile_world_rect(self, key: PlanTileKey) -> tuple[float, float, float, float]:
        corners = self.tile_world_corners(key)
        xs = [corner[0] for corner in corners]
        ys = [corner[1] for corner in corners]
        return min(xs), min(ys), max(xs), max(ys)

    def tile_distance(self, key: PlanTileKey, eye: Sequence[float]) -> float:
        x0, y0, x1, y1 = self.tile_world_rect(key)
        dx = max(x0 - eye[0], 0.0, eye[0] - x1)
        dy = max(y0 - eye[1], 0.0, eye[1] - y1)
        dz = eye[2] - self.plane.z
        return max(MIN_TILE_DISTANCE, math.sqrt(dx * dx + dy * dy + dz * dz))

    def tile_contains_page_point(
        self, key: PlanTileKey, point: tuple[float, float]
    ) -> bool:
        s0, t0, s1, t1 = self.tile_page_rect(key)
        s, t = point
        return s0 <= s <= s1 and t0 <= t <= t1

    def page_point_visible(
        self, point: tuple[float, float], view: PlanTileView
    ) -> bool:
        x, y, w = _clip_xyw(view.view_projection, self.page_point_world(*point))
        return w > 0.0 and -w <= x <= w and -w <= y <= w


def _tile_count(fraction: float, level: int) -> int:
    return max(1, math.ceil((2.0**level) * fraction - LEVEL_COUNT_EPSILON))


def _clip(matrix: Sequence[float], point: Sequence[float]) -> tuple[float, ...]:
    x, y, z = point
    return tuple(
        matrix[row] * x + matrix[4 + row] * y + matrix[8 + row] * z + matrix[12 + row]
        for row in range(4)
    )


def _clip_xyw(matrix: Sequence[float], point: Sequence[float]) -> tuple[float, ...]:
    x, y, _z, w = _clip(matrix, point)
    return x, y, w


def tile_visible(grid: PlanTileGrid, key: PlanTileKey, view: PlanTileView) -> bool:
    clips = [
        _clip(view.view_projection, corner) for corner in grid.tile_world_corners(key)
    ]
    for axis in range(3):
        if all(clip[axis] < -clip[3] for clip in clips):
            return False
        if all(clip[axis] > clip[3] for clip in clips):
            return False
    return True


def texels_per_pixel(grid: PlanTileGrid, key: PlanTileKey, view: PlanTileView) -> float:
    texels_per_unit = grid.level_scale(key.level) * grid.points_per_unit
    return texels_per_unit * grid.tile_distance(key, view.eye) / view.focal_px


def select_plan_tiles(
    grid: PlanTileGrid, view: PlanTileView
) -> tuple[PlanTileKey, ...]:
    root = PlanTileKey(0, 0, 0)
    if view.max_tiles < 1 or not tile_visible(grid, root, view):
        return ()
    target = 2.0 ** (view.bias - LEVEL_HALF_STEP)
    selected = {root}
    frontier: list[tuple[float, int, int, int]] = []

    def consider(key: PlanTileKey) -> None:
        ratio = texels_per_pixel(grid, key, view)
        if key.level < grid.max_level and ratio < target:
            heapq.heappush(frontier, (ratio, key.level, key.row, key.col))

    consider(root)
    while frontier:
        _ratio, level, row, col = heapq.heappop(frontier)
        key = PlanTileKey(level, col, row)
        children = [
            child for child in grid.children(key) if tile_visible(grid, child, view)
        ]
        if len(selected) - 1 + len(children) > view.max_tiles:
            break
        selected.discard(key)
        for child in children:
            selected.add(child)
            consider(child)
    return tuple(sorted(selected))


def perspective_tile_view(
    eye: Sequence[float],
    target: Sequence[float],
    fov_degrees: float,
    viewport_width: int,
    viewport_height: int,
    *,
    bias: float = 0.0,
    max_tiles: int = DEFAULT_MAX_TILES,
) -> PlanTileView:
    forward = _normalized([target[i] - eye[i] for i in range(3)])
    up = (0.0, 1.0, 0.0) if abs(forward[2]) > PARALLEL_UP_LIMIT else (0.0, 0.0, 1.0)
    side = _normalized(_cross(forward, up))
    true_up = _cross(side, forward)
    view = [
        side[0],
        true_up[0],
        -forward[0],
        0.0,
        side[1],
        true_up[1],
        -forward[1],
        0.0,
        side[2],
        true_up[2],
        -forward[2],
        0.0,
        -_dot(side, eye),
        -_dot(true_up, eye),
        _dot(forward, eye),
        1.0,
    ]
    half = math.tan(math.radians(fov_degrees) / 2.0)
    aspect = viewport_width / viewport_height
    near, far = DEFAULT_NEAR, DEFAULT_FAR
    projection = [0.0] * MATRIX_SIZE
    projection[0] = 1.0 / (aspect * half)
    projection[5] = 1.0 / half
    projection[10] = -(far + near) / (far - near)
    projection[11] = -1.0
    projection[14] = -(2.0 * far * near) / (far - near)
    return PlanTileView(
        tuple(_multiply(projection, view)),
        (float(eye[0]), float(eye[1]), float(eye[2])),
        viewport_height / (2.0 * half),
        bias,
        max_tiles,
    )


def _multiply(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [
        sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
        for col in range(4)
        for row in range(4)
    ]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _normalized(vector: Sequence[float]) -> tuple[float, float, float]:
    length = math.sqrt(_dot(vector, vector)) or 1.0
    return vector[0] / length, vector[1] / length, vector[2] / length
