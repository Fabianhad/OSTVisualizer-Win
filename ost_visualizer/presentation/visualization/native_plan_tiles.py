from __future__ import annotations

import logging
import math
import os
import threading
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui

from ...domain.services.plan_tile_cache import PlanTileCache
from ...domain.services.plan_tile_pyramid import (
    DEFAULT_MAX_TILES,
    TILE_TEXTURE_PX,
    PlanPlane,
    PlanTileFrame,
    PlanTileGrid,
    PlanTileKey,
    PlanTileView,
    select_plan_tiles,
    texels_per_pixel,
)
from ..texts import PLAN_TILES_LOG_TILE_FAILED
from .pdf import ost_pdf
from .pdf.renderers.page_renderer import PageRenderer
from .utils.image_effects import apply_page_image_effects

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from ...application.render_quality import PlanTextureQuality

logger = logging.getLogger(__name__)

MAX_UPLOADS_PER_FRAME = 4
MAX_QUEUED_TILES = 24
MIN_SELECTED_TILES = 4
PLAN_TILE_BIAS = 0.0
WORKER_SHUTDOWN_SECONDS = 5.0
QUARTER_TURNS = (90, 270)
TILE_GPU_BYTES = sum(
    max(1, TILE_TEXTURE_PX >> level) ** 2 * 4
    for level in range(int(math.log2(TILE_TEXTURE_PX)) + 1)
)


@dataclass(frozen=True)
class PlanTileSourceSpec:
    source_path: str
    page_index: int
    vector: bool
    unrotated_width_pts: float
    unrotated_height_pts: float
    rotation: int
    flip_x: bool
    flip_y: bool
    invert: bool
    bitonal: bool
    base_scale: float
    source_signature: object = None

    @property
    def display_size_pts(self) -> tuple[float, float]:
        if self.rotation % 360 in QUARTER_TURNS:
            return self.unrotated_height_pts, self.unrotated_width_pts
        return self.unrotated_width_pts, self.unrotated_height_pts


@dataclass(frozen=True)
class PlanTileJob:
    generation: int
    key: PlanTileKey
    frame: PlanTileFrame | None
    priority: float
    source: PlanTileSourceSpec | None = None


@dataclass(frozen=True)
class PlanTileResult:
    generation: int
    key: PlanTileKey
    pixels_rgba: bytes | None
    failed: bool


def _display_transform(spec: PlanTileSourceSpec) -> QtGui.QTransform:
    transform = QtGui.QTransform()
    transform.rotate(-int(spec.rotation or 0))
    transform.scale(-1 if spec.flip_x else 1, -1 if spec.flip_y else 1)
    return transform


class PlanTileRasterizer:
    def __init__(self):
        self._pdf = PageRenderer()
        self._raster_path = ""
        self._raster: QtGui.QImage | None = None

    def render(
        self, spec: PlanTileSourceSpec, frame: PlanTileFrame, cancel_token
    ) -> bytes | None:
        if cancel_token.is_cancelled():
            return None
        if not os.path.isfile(spec.source_path):
            raise FileNotFoundError(spec.source_path)
        transform = _display_transform(spec)
        scale = frame.scale
        page = QtCore.QRectF(
            0.0,
            0.0,
            spec.unrotated_width_pts * scale,
            spec.unrotated_height_pts * scale,
        )
        origin = transform.mapRect(page).topLeft()
        display = QtCore.QRectF(frame.x_px, frame.y_px, frame.size_px, frame.size_px)
        source = transform.inverted()[0].mapRect(display.translated(origin))
        canvas = QtGui.QImage(
            frame.size_px,
            frame.size_px,
            QtGui.QImage.Format.Format_ARGB32_Premultiplied,
        )
        canvas.fill(QtGui.QColor(255, 255, 255))
        visible = source.intersected(page)
        if not visible.isEmpty():
            drawn = self._draw_source(
                spec, scale, source, visible, canvas, cancel_token
            )
            if not drawn:
                return None
        tile = canvas.transformed(transform)
        tile = apply_page_image_effects(tile, invert=spec.invert, bitonal=spec.bitonal)
        tile = tile.convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
        return bytes(tile.constBits())[: frame.size_px * frame.size_px * 4]

    def _draw_source(self, spec, scale, source, visible, canvas, cancel_token) -> bool:
        target = visible.translated(-source.topLeft())
        if spec.vector:
            image = self._pdf.render_frame(
                spec.source_path,
                spec.page_index,
                scale,
                visible.x() / scale,
                visible.y() / scale,
                visible.width() / scale,
                visible.height() / scale,
                0,
                native_cancel_token=cancel_token,
            )
            if image is None or image.isNull():
                if cancel_token.is_cancelled():
                    return False
                raise OSError(spec.source_path)
            painter = QtGui.QPainter(canvas)
            painter.drawImage(
                QtCore.QPointF(round(target.x()), round(target.y())), image
            )
            painter.end()
            return not cancel_token.is_cancelled()
        raster = self._raster_image(spec.source_path)
        pixels_per_point = raster.width() / spec.unrotated_width_pts
        cut = QtCore.QRectF(
            visible.x() / scale * pixels_per_point,
            visible.y() / scale * pixels_per_point,
            visible.width() / scale * pixels_per_point,
            visible.height() / scale * pixels_per_point,
        )
        painter = QtGui.QPainter(canvas)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(target, raster, cut)
        painter.end()
        return not cancel_token.is_cancelled()

    def _raster_image(self, path: str) -> QtGui.QImage:
        if self._raster is None or self._raster_path != path:
            reader = QtGui.QImageReader(path)
            image = reader.read()
            if image.isNull():
                raise OSError(path)
            self._raster = image
            self._raster_path = path
        return self._raster

    def close(self) -> None:
        self._pdf.close()
        self._raster = None
        self._raster_path = ""


class PlanTileWorker:
    def __init__(
        self,
        render: Callable[[PlanTileJob, object], PlanTileResult],
        deliver: Callable[[PlanTileResult], None],
        *,
        on_exit: Callable[[], None] | None = None,
    ):
        self._render = render
        self._deliver = deliver
        self._on_exit = on_exit
        self._condition = threading.Condition()
        self._pending: list[PlanTileJob] = []
        self._current: tuple[PlanTileJob, object] | None = None
        self._stopped = False
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def submit(self, jobs: Sequence[PlanTileJob]) -> None:
        with self._condition:
            if self._stopped:
                return
            wanted = {(job.generation, job.key) for job in jobs}
            current = self._current
            if current is not None:
                job, token = current
                if (job.generation, job.key) not in wanted:
                    token.cancel()
                wanted.discard((job.generation, job.key))
            self._pending = [job for job in jobs if (job.generation, job.key) in wanted]
            if self._pending and self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="plan-tile-worker", daemon=True
                )
                self._thread.start()
            self._condition.notify_all()

    def cancel_all(self) -> None:
        with self._condition:
            self._pending = []
            if self._current is not None:
                self._current[1].cancel()

    def shutdown(self, timeout: float | None = WORKER_SHUTDOWN_SECONDS) -> bool:
        with self._condition:
            self._stopped = True
            self._pending = []
            if self._current is not None:
                self._current[1].cancel()
            self._condition.notify_all()
            thread = self._thread
        if thread is None:
            return True
        if thread is not threading.current_thread():
            thread.join(timeout)
        return not thread.is_alive()

    def _next_job(self) -> PlanTileJob | None:
        with self._condition:
            while not self._pending and not self._stopped:
                self._condition.wait()
            if self._stopped:
                return None
            job = self._pending.pop(0)
            self._current = (job, ost_pdf.RenderCancelToken())
            return job

    def _run(self) -> None:
        try:
            while (job := self._next_job()) is not None:
                token = self._current[1]
                try:
                    result = self._render(job, token)
                except Exception as exc:
                    logger.debug("Plan tile job failed", exc_info=exc)
                    result = PlanTileResult(job.generation, job.key, None, True)
                with self._condition:
                    self._current = None
                    deliver = not self._stopped and not token.is_cancelled()
                if deliver and (result.failed or result.pixels_rgba is not None):
                    self._deliver(result)
        finally:
            if self._on_exit is not None:
                self._on_exit()


class _PlanTileBridge(QtCore.QObject):
    ready = QtCore.Signal(object)


class NativePlanTileController:
    def __init__(
        self,
        renderer,
        request_update: Callable[[], None],
        quality: PlanTextureQuality,
        *,
        worker_factory: Callable[[Callable[[PlanTileResult], None]], object]
        | None = None,
    ):
        self._renderer = renderer
        self._request_update = request_update
        self._quality = quality
        self._bridge = _PlanTileBridge()
        self._bridge.ready.connect(
            self.tile_ready, QtCore.Qt.ConnectionType.QueuedConnection
        )
        factory = worker_factory or self._create_worker
        self._worker = factory(self._bridge.ready.emit)
        self._cache = PlanTileCache(quality.tile_memory_budget_bytes)
        self._generation = 0
        self._spec: PlanTileSourceSpec | None = None
        self._plane: PlanPlane | None = None
        self._grid: PlanTileGrid | None = None
        self._min_level = 0
        self._visible = False
        self._ids: dict[PlanTileKey, int] = {}
        self._keys: dict[int, PlanTileKey] = {}
        self._next_id = 1
        self._failed: set[PlanTileKey] = set()
        self._failure_logged = False
        self._ready: deque[PlanTileResult] = deque()
        self._drawn: set[PlanTileKey] = set()
        self._closed = False

    @staticmethod
    def _create_worker(deliver: Callable[[PlanTileResult], None]) -> PlanTileWorker:
        rasterizer = PlanTileRasterizer()

        def render(job: PlanTileJob, token) -> PlanTileResult:
            pixels = rasterizer.render(job.source, job.frame, token)
            return PlanTileResult(job.generation, job.key, pixels, False)

        return PlanTileWorker(render, deliver, on_exit=rasterizer.close)

    @property
    def worker_running(self) -> bool:
        return bool(self._worker.running)

    @property
    def generation(self) -> int:
        return self._generation

    def tile_key(self, tile_id: int) -> PlanTileKey | None:
        return self._keys.get(tile_id)

    def has_pending_uploads(self) -> bool:
        return bool(self._ready)

    def configure(self, quality: PlanTextureQuality) -> None:
        if self._closed:
            return
        previous = self._quality
        self._quality = quality
        for key in self._cache.set_budget(quality.tile_memory_budget_bytes):
            self._release(key)
        if quality.max_tile_render_scale != previous.max_tile_render_scale:
            self._rebuild()
            return
        self._request_update()

    def set_visible(self, visible: bool) -> None:
        self._visible = bool(visible)
        self._request_update()

    def set_plane(self, data) -> None:
        if self._closed:
            return
        spec = data.tile_source if data is not None else None
        plane = None
        if spec is not None:
            plane = PlanPlane(
                data.plane_x - data.page_width / 2.0,
                data.plane_y - data.page_height / 2.0,
                data.page_width,
                data.page_height,
                data.plane_z,
                bool(data.flip_u),
                bool(data.flip_v),
            )
        self._visible = bool(data is not None and data.visible)
        if spec == self._spec and plane == self._plane:
            return
        self._spec = spec
        self._plane = plane
        self._rebuild()

    def _rebuild(self) -> None:
        self._generation += 1
        self._worker.cancel_all()
        had_pyramid = bool(self._ids) or self._grid is not None
        self._cache.clear()
        self._ids.clear()
        self._keys.clear()
        self._failed.clear()
        self._failure_logged = False
        self._ready.clear()
        self._drawn = set()
        self._grid = None
        if had_pyramid:
            self._renderer.clear_plan_tiles()

        spec = self._spec
        if spec is None or self._plane is None:
            return
        width, height = spec.display_size_pts
        if width <= 0.0 or height <= 0.0:
            return
        max_scale = self._quality.max_tile_render_scale
        if not spec.vector:
            max_scale = min(max_scale, 1.0)
        grid = PlanTileGrid(width, height, self._plane, max_scale)
        min_level = 0
        while (
            min_level <= grid.max_level
            and grid.level_scale(min_level) <= spec.base_scale
        ):
            min_level += 1
        self._grid = grid
        self._min_level = min_level

    def _max_selected_tiles(self) -> int:
        resident = self._quality.tile_memory_budget_bytes // TILE_GPU_BYTES
        return max(MIN_SELECTED_TILES, min(DEFAULT_MAX_TILES, resident // 2))

    def prepare_frame(self) -> None:
        if self._closed:
            return
        self._upload_ready()
        grid = self._grid
        if grid is None or not self._visible or self._min_level > grid.max_level:
            self._set_draw_list([])
            self._worker.submit([])
            return
        state = self._renderer.plan_view_state()
        view = PlanTileView(
            tuple(state["view_projection"]),
            tuple(state["eye"]),
            float(state["focal_px"]),
            PLAN_TILE_BIAS,
            self._max_selected_tiles(),
        )
        draw: set[PlanTileKey] = set()
        wanted: list[tuple[float, PlanTileKey]] = []
        for key in select_plan_tiles(grid, view):
            if key.level < self._min_level:
                continue
            if key in self._cache:
                draw.add(key)
                continue
            if key not in self._failed:
                wanted.append((texels_per_pixel(grid, key, view), key))
            ancestor = self._loaded_ancestor(grid, key)
            if ancestor is not None:
                draw.add(ancestor)
        self._set_draw_list(sorted(draw))
        wanted.sort()
        jobs = [
            PlanTileJob(
                self._generation, key, grid.tile_render_frame(key), ratio, self._spec
            )
            for ratio, key in wanted[:MAX_QUEUED_TILES]
        ]
        self._worker.submit(jobs)
        if self._ready:
            self._request_update()

    def _loaded_ancestor(self, grid: PlanTileGrid, key: PlanTileKey):
        parent = grid.parent(key)
        while parent is not None and parent.level >= self._min_level:
            if parent in self._cache:
                return parent
            parent = grid.parent(parent)
        return None

    def _set_draw_list(self, keys: list[PlanTileKey]) -> None:
        self._drawn = set(keys)
        self._cache.touch(keys)
        self._renderer.set_plan_tile_draw_list([self._ids[key] for key in keys])

    def tile_ready(self, result: PlanTileResult) -> None:
        if self._closed or result.generation != self._generation:
            return
        if result.failed or result.pixels_rgba is None:
            self._failed.add(result.key)
            if not self._failure_logged and self._spec is not None:
                self._failure_logged = True
                logger.warning(
                    PLAN_TILES_LOG_TILE_FAILED.format(
                        file_name=os.path.basename(self._spec.source_path)
                    )
                )
            return
        self._ready.append(result)
        self._request_update()

    def _upload_ready(self) -> None:
        grid = self._grid
        uploads = 0
        while self._ready and uploads < MAX_UPLOADS_PER_FRAME:
            result = self._ready.popleft()
            if grid is None or result.generation != self._generation:
                continue
            if result.key in self._cache:
                continue
            tile_id = self._next_id
            self._next_id += 1
            u0, v0, u1, v1 = grid.tile_texture_rect(result.key)
            self._renderer.upload_plan_tile(
                tile_id,
                result.pixels_rgba,
                TILE_TEXTURE_PX,
                TILE_TEXTURE_PX,
                [
                    value
                    for corner in grid.tile_world_corners(result.key)
                    for value in corner
                ],
                [u0, v0, u1, v0, u1, v1, u0, v1],
            )
            self._ids[result.key] = tile_id
            self._keys[tile_id] = result.key
            uploads += 1
            for key in self._cache.put(result.key, TILE_GPU_BYTES, self._drawn):
                self._release(key)

    def _release(self, key: PlanTileKey) -> None:
        tile_id = self._ids.pop(key, None)
        if tile_id is None:
            return
        self._keys.pop(tile_id, None)
        self._renderer.remove_plan_tile(tile_id)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._worker.shutdown(WORKER_SHUTDOWN_SECONDS)
        if self._ids:
            self._renderer.clear_plan_tiles()
        self._cache.clear()
        self._ids.clear()
        self._keys.clear()
        self._ready.clear()
        self._drawn = set()
        self._grid = None
