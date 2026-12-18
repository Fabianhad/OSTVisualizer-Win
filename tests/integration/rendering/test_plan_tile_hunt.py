"""Seeded hunt over the plan tile selection and cache: random camera paths, page
and quality changes, failures and late results. Every frame checks that drawn tiles
are resident (no holes), sit exactly on the pyramid grid (no seams), are ordered
coarse to fine with no tile of an older page (no stale tile over a newer one), and
that the tile memory never exceeds the budget; every run ends with no worker thread
left. A failure names its seed."""

import threading
import time
import unittest
from unittest.mock import patch

from ost_visualizer.application.render_quality import MEBIBYTE, PlanTextureQuality
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.services.plan_tile_pyramid import perspective_tile_view
from ost_visualizer.presentation.visualization import native_plan_tiles
from ost_visualizer.presentation.visualization.native_plan_tiles import (
    TILE_GPU_BYTES,
    NativePlanTileController,
    PlanTileResult,
    PlanTileWorker,
)
from tests.helpers import skips
from tests.presentation.visualization.native_plan_tiles_support import (
    PLANE_H,
    PLANE_W,
    VIEW_H,
    VIEW_W,
    FakeTileRenderer,
    FakeTileWorker,
    finished,
    plane_data,
    tile_spec,
)

SEEDS = 300
SLOW_SEEDS = 3000
THREAD_SEEDS = 40
STEPS = 8
FOV = 45.0
QUALITIES = (
    PlanTextureQuality(8_000_000, 24 * TILE_GPU_BYTES, 4.0),
    PlanTextureQuality(16_000_000, 256 * MEBIBYTE, 8.0),
    PlanTextureQuality(16_000_000, 8 * TILE_GPU_BYTES, 8.0),
)
DISTANCES = (150.0, 400.0, 1200.0, 4000.0, 9000.0)
ROTATIONS = (0, 90, 180, 270)
BASE_SCALES = (0.3, 1.0, 1.6)
PAGE_CHANGE = 0.08
QUALITY_CHANGE = 0.12
VISIBILITY_CHANGE = 0.15
HIDDEN_PAGE = 0.1
HIDE = 0.3
FAIL = 0.1
LATE = 0.2
WAIT_SECONDS = 5.0


class _Hunt:
    def __init__(self, seed, *, threaded=False):
        self.seed = seed
        self.rng = NonCryptographicRandom(seed)
        self.renderer = FakeTileRenderer()
        self.quality = self.rng.choice(QUALITIES)
        self.threaded = threaded
        self.worker = None
        self.delivered = []
        self.controller = NativePlanTileController(
            self.renderer,
            lambda: None,
            self.quality,
            worker_factory=self._worker,
        )
        self.held = []
        self.page = 0
        self.problems = []

    def _worker(self, deliver):
        if self.threaded:

            def render(job, _token):
                return finished(job)

            self.worker = PlanTileWorker(render, self.delivered.append)
        else:
            self.worker = FakeTileWorker()
        return self.worker

    def _set_page(self):
        self.page += 1
        spec = tile_spec(
            page_index=self.page,
            rotation=self.rng.choice(ROTATIONS),
            base_scale=self.rng.choice(BASE_SCALES),
        )
        visible = self.rng.random() > HIDDEN_PAGE
        self.controller.set_plane(plane_data(spec, visible=visible))

    def _move_camera(self):
        x = self.rng.uniform(-PLANE_W * 1.2, PLANE_W * 0.2)
        y = self.rng.uniform(-PLANE_H * 0.2, PLANE_H * 1.2)
        distance = self.rng.choice(DISTANCES)
        eye = (
            x + self.rng.uniform(-1.0, 1.0) * distance,
            y + self.rng.uniform(-1.0, 1.0) * distance,
            distance,
        )
        self.renderer.view = perspective_tile_view(
            eye, (x, y, 0.0), FOV, VIEW_W, VIEW_H
        )

    def _deliver_some(self):
        if self.threaded:
            results, self.delivered[:] = list(self.delivered), []
            for result in results:
                self.controller.tile_ready(result)
            return
        jobs = list(self.worker.pending)
        self.rng.shuffle(jobs)
        for job in jobs:
            if self.rng.random() < LATE:
                self.held.append(job)
                continue
            self.controller.tile_ready(finished(job, failed=self.rng.random() < FAIL))
        if self.held and self.rng.random() < LATE:
            job = self.held.pop(0)
            self.controller.tile_ready(finished(job))

    def step(self):
        roll = self.rng.random()
        if roll < PAGE_CHANGE:
            self._set_page()
        elif roll < QUALITY_CHANGE:
            self.quality = self.rng.choice(QUALITIES)
            self.controller.configure(self.quality)
        elif roll < VISIBILITY_CHANGE:
            self.controller.set_visible(self.rng.random() > HIDE)
        self._move_camera()
        self.controller.prepare_frame()
        self._check()
        self._deliver_some()
        self.controller.prepare_frame()
        self._check()

    def _check(self):
        renderer = self.renderer
        drawn = renderer.draw_list
        if not set(drawn) <= set(renderer.tiles):
            self.problems.append("a drawn tile is not resident")
        keys = [self.controller.tile_key(tile_id) for tile_id in drawn]
        if None in keys:
            self.problems.append("a drawn tile has no key")
            return
        levels = [key.level for key in keys]
        if levels != sorted(levels):
            self.problems.append("drawn tiles are not coarse to fine")
        grid = self.controller._grid
        for tile_id, key in zip(drawn, keys, strict=True):
            expected = tuple(
                value for corner in grid.tile_world_corners(key) for value in corner
            )
            if renderer.tiles[tile_id][3] != expected:
                self.problems.append("a drawn tile is off the pyramid grid")
        resident = len(renderer.tiles) * TILE_GPU_BYTES
        if resident > self.quality.tile_memory_budget_bytes:
            self.problems.append("the tile memory exceeds the budget")

    def run(self):
        self._set_page()
        for _ in range(STEPS):
            self.step()
        self.controller.shutdown()
        if renderer_tiles := self.renderer.tiles:
            self.problems.append(f"{len(renderer_tiles)} tiles left after shutdown")
        return self.problems


def _hunt(test, seeds, *, threaded=False):
    failures = {}
    with patch.object(native_plan_tiles.logger, "warning"):
        for seed in range(seeds):
            problems = _Hunt(seed, threaded=threaded).run()
            if problems:
                failures[seed] = sorted(set(problems))

    test.assertEqual(failures, {}, f"failing seeds: {sorted(failures)[:10]}")


class PlanTileHuntTests(unittest.TestCase):
    def test_random_camera_paths_keep_every_invariant(self):
        _hunt(self, SEEDS)

    @skips.requires_slow_tests
    def test_random_camera_paths_keep_every_invariant_over_thousands_of_seeds(self):
        _hunt(self, SLOW_SEEDS)

    def test_threaded_runs_leave_no_worker_thread(self):
        before = threading.active_count()
        _hunt(self, THREAD_SEEDS, threaded=True)
        deadline = time.monotonic() + WAIT_SECONDS
        while threading.active_count() > before and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(threading.active_count(), before)

    def test_a_late_result_of_an_old_page_is_never_drawn(self):
        hunt = _Hunt(7)
        hunt._set_page()
        hunt._move_camera()
        hunt.controller.prepare_frame()
        old_jobs = list(hunt.worker.pending)
        hunt._set_page()
        for job in old_jobs:
            hunt.controller.tile_ready(
                PlanTileResult(job.generation, job.key, b"x", False)
            )
        hunt.controller.prepare_frame()
        self.assertEqual(hunt.renderer.uploads, [])


if __name__ == "__main__":
    unittest.main()
