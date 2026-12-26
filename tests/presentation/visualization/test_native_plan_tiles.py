import logging
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets

from ost_visualizer.application.render_quality import (
    MEBIBYTE,
    PlanTextureQuality,
)
from ost_visualizer.domain.services.plan_tile_pyramid import (
    TILE_PX,
    TILE_TEXTURE_PX,
    PlanPlane,
    PlanTileGrid,
    PlanTileKey,
)
from ost_visualizer.presentation.visualization.native_plan_tiles import (
    MAX_UPLOADS_PER_FRAME,
    TILE_GPU_BYTES,
    NativePlanTileController,
    PlanTileJob,
    PlanTileRasterizer,
    PlanTileResult,
    PlanTileWorker,
)
from ost_visualizer.presentation.visualization.pdf.ost_pdf import RenderCancelToken
from ost_visualizer.presentation.visualization.pdf.renderers.page_renderer import (
    PageRenderer,
)
from ost_visualizer.presentation.visualization.utils.image_effects import (
    apply_page_image_effects,
)
from tests.presentation.visualization.native_plan_tiles_support import (
    PLANE_H,
    PLANE_W,
    FakeTileRenderer,
    FakeTileWorker,
    finished,
    overhead_view,
    plane_data,
    tile_spec,
    write_test_pdf,
)

QUALITY = PlanTextureQuality(16_000_000, 256 * MEBIBYTE, 8.0)
CENTRE = (-PLANE_W / 2.0, PLANE_H / 2.0)
WAIT_SECONDS = 5.0
MAX_MEAN_TILE_DIFFERENCE = 2.0
MAX_TILE_DIFFERENCE = 48
FIRST_TILE_LEVEL = 4
TILES_LOGGER = "ost_visualizer.presentation.visualization.native_plan_tiles"


def _app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class ControllerHarness:
    def __init__(self, quality=QUALITY):
        self.renderer = FakeTileRenderer()
        self.worker = FakeTileWorker()
        self.updates = 0
        self.controller = NativePlanTileController(
            self.renderer,
            self._request_update,
            quality,
            worker_factory=lambda _deliver: self.worker,
        )

    def _request_update(self):
        self.updates += 1

    def look(self, distance, x=CENTRE[0], y=CENTRE[1]):
        self.renderer.view = overhead_view(x, y, distance)
        self.controller.prepare_frame()

    def finish_all(self, *, failed=False):
        jobs = list(self.worker.pending)
        for job in jobs:
            self.controller.tile_ready(finished(job, failed=failed))
        return jobs

    def drain(self):
        for _ in range(100):
            if not self.controller.has_pending_uploads():
                return
            self.controller.prepare_frame()


class NativePlanTileControllerTests(unittest.TestCase):
    def test_no_source_draws_and_requests_nothing(self):
        harness = ControllerHarness()
        harness.controller.set_plane(None)
        harness.look(400.0)
        self.assertEqual(harness.renderer.draw_list, [])
        self.assertEqual(harness.worker.pending, [])

    def test_close_view_requests_fine_tiles_and_draws_them_when_ready(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        jobs = harness.worker.pending
        self.assertTrue(jobs)
        self.assertTrue(all(job.key.level >= FIRST_TILE_LEVEL for job in jobs))
        self.assertEqual(harness.renderer.draw_list, [])
        harness.finish_all()
        harness.drain()
        self.assertEqual(len(harness.renderer.draw_list), len(jobs))
        for size, width, height, corners in harness.renderer.tiles.values():
            self.assertEqual((width, height), (TILE_TEXTURE_PX, TILE_TEXTURE_PX))
            self.assertEqual(size, TILE_TEXTURE_PX * TILE_TEXTURE_PX * 4)
            self.assertEqual(len(corners), 12)

    def test_tiles_the_base_already_covers_are_never_requested(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data(tile_spec(base_scale=1.6)))
        harness.look(6000.0)
        self.assertEqual(harness.worker.pending, [])
        harness.look(400.0)
        self.assertTrue(harness.worker.pending)
        base_level_scale = min(job.frame.scale for job in harness.worker.pending)
        self.assertGreater(base_level_scale, 1.6)

    def test_a_missing_tile_draws_its_nearest_loaded_ancestor(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(1600.0)
        coarse = harness.finish_all()
        harness.drain()
        coarse_ids = list(harness.renderer.draw_list)
        harness.look(400.0)
        fine_jobs = harness.worker.pending
        self.assertTrue(fine_jobs)
        self.assertTrue(set(harness.renderer.draw_list) <= set(coarse_ids))
        self.assertTrue(harness.renderer.draw_list)
        ancestors = {job.key for job in coarse}
        for job in fine_jobs:
            key = job.key
            while key.level > 0 and key not in ancestors:
                key = PlanTileKey(key.level - 1, key.col // 2, key.row // 2)
            self.assertIn(key, ancestors)

    def test_draw_list_is_coarse_to_fine(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(1600.0)
        harness.finish_all()
        harness.drain()
        harness.look(400.0)
        harness.finish_all()
        harness.drain()
        harness.look(700.0)
        levels = [
            harness.controller.tile_key(tile_id).level
            for tile_id in harness.renderer.draw_list
        ]
        self.assertEqual(levels, sorted(levels))

    def test_moving_away_replaces_the_requests_with_the_new_view(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        first = {job.key for job in harness.worker.pending}
        harness.look(400.0, x=CENTRE[0] + 3000.0, y=CENTRE[1] + 2000.0)
        second = {job.key for job in harness.worker.pending}
        self.assertTrue(second)
        self.assertFalse(first & second)

    def test_results_for_an_old_page_are_dropped(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        old_jobs = list(harness.worker.pending)
        harness.controller.set_plane(plane_data(tile_spec(page_index=1)))
        self.assertEqual(harness.renderer.clears, 1)
        for job in old_jobs:
            harness.controller.tile_ready(finished(job))
        harness.drain()
        self.assertEqual(harness.renderer.uploads, [])
        self.assertGreater(old_jobs[0].generation, 0)

    def test_an_old_page_failure_neither_blocks_nor_logs_for_the_new_page(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        old_jobs = list(harness.worker.pending)
        harness.controller.set_plane(plane_data(tile_spec(page_index=1)))
        with self.assertNoLogs(TILES_LOGGER, level=logging.WARNING):
            for job in old_jobs:
                harness.controller.tile_ready(finished(job, failed=True))
        harness.look(400.0)
        self.assertEqual(
            {job.key for job in harness.worker.pending},
            {job.key for job in old_jobs},
        )

    def test_a_late_tile_never_evicts_a_tile_being_drawn(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0, x=CENTRE[0] + 2000.0)
        late = harness.worker.pending[0]
        harness.look(400.0)
        harness.finish_all()
        harness.drain()
        drawn = set(harness.renderer.draw_list)
        self.assertEqual(set(harness.renderer.tiles), drawn)
        harness.controller.configure(
            replace(QUALITY, tile_memory_budget_bytes=len(drawn) * TILE_GPU_BYTES)
        )
        harness.controller.tile_ready(finished(late))
        harness.controller.prepare_frame()
        self.assertLessEqual(drawn, set(harness.renderer.tiles))

    def test_the_same_page_again_keeps_its_tiles(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        harness.finish_all()
        harness.drain()
        harness.controller.set_plane(plane_data())
        self.assertEqual(harness.renderer.clears, 0)
        harness.look(400.0)
        self.assertEqual(harness.worker.pending, [])

    def test_a_changed_source_file_invalidates_the_pyramid(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.controller.set_plane(
            plane_data(tile_spec(source_signature=("sheet", 2)))
        )
        self.assertEqual(harness.renderer.clears, 1)

    def test_uploads_per_frame_are_capped(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        jobs = harness.finish_all()
        self.assertGreater(len(jobs), MAX_UPLOADS_PER_FRAME)
        harness.controller.prepare_frame()
        self.assertEqual(len(harness.renderer.uploads), MAX_UPLOADS_PER_FRAME)
        self.assertGreater(harness.updates, 0)

    def test_failed_tile_logs_once_keeps_the_parent_and_is_not_retried(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.native_plan_tiles",
            level=logging.WARNING,
        ) as logs:
            failed = harness.finish_all(failed=True)
        self.assertEqual(len(logs.records), 1)
        harness.look(400.0)
        self.assertFalse(
            {job.key for job in failed} & {job.key for job in harness.worker.pending}
        )
        self.assertEqual(harness.renderer.uploads, [])

    def test_the_gpu_budget_is_never_exceeded(self):
        small = replace(QUALITY, tile_memory_budget_bytes=12 * TILE_GPU_BYTES)
        harness = ControllerHarness(small)
        harness.controller.set_plane(plane_data())
        for step in range(30):
            harness.look(400.0 + 40.0 * step, x=CENTRE[0] + 90.0 * step)
            harness.finish_all()
            harness.drain()
            self.assertLessEqual(
                len(harness.renderer.tiles) * TILE_GPU_BYTES,
                small.tile_memory_budget_bytes,
            )
            self.assertTrue(
                set(harness.renderer.draw_list) <= set(harness.renderer.tiles)
            )

    def test_a_lower_quality_evicts_down_to_its_budget(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        harness.finish_all()
        harness.drain()
        loaded = len(harness.renderer.tiles)
        self.assertGreater(loaded, 4)
        harness.controller.configure(
            replace(QUALITY, tile_memory_budget_bytes=4 * TILE_GPU_BYTES)
        )
        self.assertLessEqual(len(harness.renderer.tiles), 4)

    def test_a_different_finest_scale_rebuilds_the_pyramid(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.controller.configure(replace(QUALITY, max_tile_render_scale=4.0))
        self.assertEqual(harness.renderer.clears, 1)

    def test_a_new_finest_scale_and_a_smaller_budget_apply_together(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        smaller = replace(
            QUALITY,
            tile_memory_budget_bytes=4 * TILE_GPU_BYTES,
            max_tile_render_scale=4.0,
        )
        harness.controller.configure(smaller)
        for step in range(10):
            harness.look(400.0 + 60.0 * step, x=CENTRE[0] + 120.0 * step)
            harness.finish_all()
            harness.drain()
            self.assertLessEqual(
                len(harness.renderer.tiles) * TILE_GPU_BYTES,
                smaller.tile_memory_budget_bytes,
            )

    def test_the_finest_tiles_follow_the_quality_and_a_raster_keeps_its_own_size(self):
        # 512 px over 3024 pt is a scale of 0.169 at level 0 and doubles per level:
        # level 6 is the first to reach 8, level 5 to reach 4 and level 3 to reach 1.
        for name, spec, max_scale, finest in (
            ("vector", tile_spec(), 8.0, 6),
            ("vector, lower quality", tile_spec(), 4.0, 5),
            ("raster", tile_spec(vector=False), 8.0, 3),
        ):
            with self.subTest(page=name):
                harness = ControllerHarness()
                harness.controller.set_plane(plane_data(spec))
                harness.controller.configure(
                    replace(QUALITY, max_tile_render_scale=max_scale)
                )
                harness.look(40.0)
                self.assertEqual(
                    max(job.key.level for job in harness.worker.pending), finest
                )

    def test_each_tile_shows_its_own_part_of_the_page_unmirrored(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        with patch.object(
            harness.renderer,
            "upload_plan_tile",
            wraps=harness.renderer.upload_plan_tile,
        ) as upload:
            harness.finish_all()
            harness.drain()
        self.assertTrue(upload.call_args_list)
        for call in upload.call_args_list:
            tile_id, _pixels, _width, _height, corners, texcoords = call.args
            key = harness.controller.tile_key(tile_id)
            page_px = TILE_PX * 2**key.level
            for index in range(4):
                x, y, _z = corners[index * 3 : index * 3 + 3]
                # The page starts at x = 0 and runs along -x and +y.
                column = -x / PLANE_W * page_px
                row = y / PLANE_W * page_px
                self.assertAlmostEqual(
                    texcoords[index * 2] * TILE_TEXTURE_PX,
                    column - key.col * TILE_PX + 2,
                    places=3,
                )
                self.assertAlmostEqual(
                    texcoords[index * 2 + 1] * TILE_TEXTURE_PX,
                    row - key.row * TILE_PX + 2,
                    places=3,
                )

    def test_every_change_of_the_picture_asks_for_a_new_frame(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        jobs = harness.worker.pending
        self.assertGreater(len(jobs), MAX_UPLOADS_PER_FRAME)
        for name, action in (
            ("shown", lambda: harness.controller.set_visible(True)),
            ("new quality", lambda: harness.controller.configure(QUALITY)),
            ("tile ready", lambda: harness.controller.tile_ready(finished(jobs[0]))),
        ):
            with self.subTest(change=name):
                before = harness.updates
                action()
                self.assertEqual(harness.updates, before + 1)
        harness.look(400.0)
        harness.finish_all()
        before = harness.updates
        harness.controller.prepare_frame()
        self.assertTrue(harness.controller.has_pending_uploads())
        self.assertEqual(harness.updates, before + 1)

    def test_a_new_page_cancels_the_old_jobs_and_retries_failed_tiles(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        with self.assertLogs(TILES_LOGGER, level=logging.WARNING):
            failed = {job.key for job in harness.finish_all(failed=True)}
        before = harness.worker.cancel_all_calls
        harness.controller.set_plane(plane_data(tile_spec(page_index=1)))
        self.assertEqual(harness.worker.cancel_all_calls, before + 1)
        harness.look(400.0)
        self.assertEqual({job.key for job in harness.worker.pending}, failed)
        with self.assertLogs(TILES_LOGGER, level=logging.WARNING) as logs:
            harness.finish_all(failed=True)
        self.assertEqual(len(logs.records), 1)

    def test_hiding_the_plan_drops_the_waiting_requests(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        self.assertTrue(harness.worker.pending)
        harness.controller.set_visible(False)
        harness.controller.prepare_frame()
        self.assertEqual(harness.worker.pending, [])

    def test_a_hidden_plan_requests_nothing(self):

        harness = ControllerHarness()
        harness.controller.set_plane(plane_data(visible=False))
        harness.look(400.0)
        self.assertEqual(harness.worker.pending, [])
        harness.controller.set_visible(True)
        harness.look(400.0)
        self.assertTrue(harness.worker.pending)

    def test_shutdown_stops_the_worker_and_releases_the_tiles(self):
        harness = ControllerHarness()
        harness.controller.set_plane(plane_data())
        harness.look(400.0)
        harness.finish_all()
        harness.drain()
        harness.controller.shutdown()
        self.assertEqual(harness.worker.shutdown_calls, 1)
        self.assertEqual(harness.renderer.tiles, {})
        harness.controller.prepare_frame()
        harness.controller.tile_ready(
            PlanTileResult(1, PlanTileKey(4, 0, 0), b"", False)
        )
        self.assertEqual(harness.renderer.tiles, {})


def _job(generation, level, col=0, row=0):
    key = PlanTileKey(level, col, row)
    return PlanTileJob(generation, key, None, float(level))


class PlanTileWorkerTests(unittest.TestCase):
    def setUp(self):
        self.delivered = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.closed = threading.Event()

    def _render(self, job, token):
        self.started.set()
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.release.is_set() and time.monotonic() < deadline:
            if token.is_cancelled():
                return PlanTileResult(job.generation, job.key, None, False)
            time.sleep(0.005)
        return PlanTileResult(job.generation, job.key, b"x", False)

    def _worker(self, render=None):
        worker = PlanTileWorker(
            render or self._render, self.delivered.append, on_exit=self.closed.set
        )
        self.addCleanup(worker.shutdown)
        return worker

    def _wait(self, condition):
        deadline = time.monotonic() + WAIT_SECONDS
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(condition())

    def test_jobs_run_in_order_and_deliver_results(self):
        self.release.set()
        worker = self._worker()
        levels = [2, 3, 4]
        worker.submit([_job(1, level) for level in levels])
        self._wait(lambda: len(self.delivered) == len(levels))
        self.assertEqual([result.key.level for result in self.delivered], levels)

    def test_a_stale_running_job_is_cancelled_and_not_delivered(self):
        worker = self._worker()
        worker.submit([_job(1, 5)])
        self.assertTrue(self.started.wait(WAIT_SECONDS))
        worker.submit([_job(1, 6)])
        self.release.set()
        self._wait(lambda: len(self.delivered) == 1)
        self.assertEqual(self.delivered[0].key.level, 6)

    def test_a_running_job_that_is_still_wanted_is_kept(self):
        worker = self._worker()
        worker.submit([_job(1, 5)])
        self.assertTrue(self.started.wait(WAIT_SECONDS))
        levels = [5, 6]
        worker.submit([_job(1, level) for level in levels])
        self.release.set()
        self._wait(lambda: len(self.delivered) == len(levels))
        self.assertEqual([result.key.level for result in self.delivered], levels)

    def test_cancel_all_drops_the_running_and_the_waiting_jobs(self):
        worker = self._worker()
        worker.submit([_job(1, 5), _job(1, 6)])
        self.assertTrue(self.started.wait(WAIT_SECONDS))
        worker.cancel_all()
        self.release.set()
        self._wait(lambda: worker._current is None)
        worker.submit([_job(1, 7)])
        self._wait(lambda: self.delivered)
        self.assertEqual([result.key.level for result in self.delivered], [7])

    def test_shutdown_tells_the_running_job_to_stop(self):
        tokens = []

        def render(job, token):
            tokens.append(token)
            return self._render(job, token)

        worker = self._worker(render)
        worker.submit([_job(1, 5)])
        self.assertTrue(self.started.wait(WAIT_SECONDS))
        worker.shutdown(0.0)
        self.assertTrue(tokens[0].is_cancelled())

    def test_shutdown_cancels_joins_and_closes_the_renderer(self):
        worker = self._worker()
        worker.submit([_job(1, 5)])
        self.assertTrue(self.started.wait(WAIT_SECONDS))
        self.assertTrue(worker.shutdown(WAIT_SECONDS))
        self.assertFalse(worker.running)
        self.assertTrue(self.closed.is_set())
        self.assertEqual(self.delivered, [])
        worker.submit([_job(1, 6)])
        self.assertFalse(worker.running)

    def test_a_render_exception_is_delivered_as_a_failure(self):
        def explode(_job, _token):
            raise RuntimeError

        worker = self._worker(explode)
        worker.submit([_job(1, 5)])
        self._wait(lambda: len(self.delivered) == 1)
        self.assertTrue(self.delivered[0].failed)

    def test_no_thread_is_left_running(self):
        before = threading.active_count()
        self.release.set()
        worker = self._worker()
        worker.submit([_job(1, 2)])
        self._wait(lambda: len(self.delivered) == 1)
        worker.shutdown(WAIT_SECONDS)
        self.assertEqual(threading.active_count(), before)


class PlanTileSourceSizeTests(unittest.TestCase):
    def test_a_quarter_turn_swaps_the_sides_of_the_page(self):
        for rotation, size in (
            (0, (400.0, 300.0)),
            (90, (300.0, 400.0)),
            (180, (400.0, 300.0)),
            (270, (300.0, 400.0)),
            (450, (300.0, 400.0)),
        ):
            with self.subTest(rotation=rotation):
                spec = tile_spec(
                    unrotated_width_pts=400.0,
                    unrotated_height_pts=300.0,
                    rotation=rotation,
                )
                self.assertEqual(spec.display_size_pts, size)


class PlanTileRasterizerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.pdf = write_test_pdf(self.folder / "sheet.pdf")
        self.rasterizer = PlanTileRasterizer()
        self.addCleanup(self.rasterizer.close)

    def _reference(self, spec, scale):
        renderer = PageRenderer()
        self.addCleanup(renderer.close)
        image = renderer.render(str(self.pdf), 0, scale, 0)
        image = apply_page_image_effects(
            image, invert=spec.invert, bitonal=spec.bitonal
        )
        transform = QtGui.QTransform()
        transform.rotate(-spec.rotation)
        transform.scale(-1 if spec.flip_x else 1, -1 if spec.flip_y else 1)
        return image.transformed(transform).convertToFormat(
            QtGui.QImage.Format.Format_RGBA8888
        )

    def _spec(self, **changes):
        return tile_spec(
            self.pdf,
            unrotated_width_pts=400.0,
            unrotated_height_pts=300.0,
            **changes,
        )

    def _difference(self, spec, level=1):
        width, height = spec.display_size_pts
        grid = PlanTileGrid(width, height, PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0), 2.56)
        scale = grid.level_scale(level)
        reference = self._reference(spec, scale)
        worst = 0
        total = 0
        count = 0
        for key in grid.level_tiles(level):
            frame = grid.tile_render_frame(key)
            pixels = self.rasterizer.render(spec, frame, RenderCancelToken())
            self.assertEqual(len(pixels), TILE_TEXTURE_PX * TILE_TEXTURE_PX * 4)
            tile = QtGui.QImage(
                pixels,
                TILE_TEXTURE_PX,
                TILE_TEXTURE_PX,
                QtGui.QImage.Format.Format_RGBA8888,
            )
            for y in range(0, TILE_PX, 7):
                for x in range(0, TILE_PX, 7):
                    rx = key.col * TILE_PX + x
                    ry = key.row * TILE_PX + y
                    if rx >= reference.width() or ry >= reference.height():
                        continue
                    a = tile.pixelColor(x + 2, y + 2)
                    b = reference.pixelColor(rx, ry)
                    value = max(
                        abs(a.red() - b.red()),
                        abs(a.green() - b.green()),
                        abs(a.blue() - b.blue()),
                    )
                    worst = max(worst, value)
                    total += value
                    count += 1
        return worst, total / count

    def test_tiles_match_the_whole_page_for_every_rotation_and_flip(self):
        for rotation in (0, 90, 180, 270):
            for flip_x, flip_y in ((False, False), (True, False), (False, True)):
                spec = self._spec(rotation=rotation, flip_x=flip_x, flip_y=flip_y)
                with self.subTest(rotation=rotation, flip_x=flip_x, flip_y=flip_y):
                    worst, mean = self._difference(spec)
                    self.assertLess(mean, MAX_MEAN_TILE_DIFFERENCE)
                    self.assertLess(worst, MAX_TILE_DIFFERENCE)

    def test_tiles_apply_the_page_effects(self):
        worst, mean = self._difference(self._spec(invert=True, bitonal=True))
        self.assertLess(mean, MAX_MEAN_TILE_DIFFERENCE)
        self.assertLess(worst, MAX_TILE_DIFFERENCE)

    def test_a_page_drawn_smaller_than_its_size_is_complete(self):
        write_test_pdf(
            self.pdf,
            width=1000,
            height=600,
            content=b"1 0 0 rg 900 500 90 90 re f 0 0 1 rg 10 10 90 90 re f",
        )
        spec = tile_spec(
            self.pdf, unrotated_width_pts=1000.0, unrotated_height_pts=600.0
        )
        worst, mean = self._difference(spec, level=0)
        self.assertLess(mean, MAX_MEAN_TILE_DIFFERENCE)
        self.assertLess(worst, MAX_TILE_DIFFERENCE)

    def _first_tile(self, spec, token=None):
        grid = PlanTileGrid(400.0, 300.0, PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0), 2.56)
        frame = grid.tile_render_frame(PlanTileKey(0, 0, 0))
        return self.rasterizer.render(spec, frame, token or RenderCancelToken())

    def test_a_page_that_gives_no_picture_is_a_failure_unless_it_was_cancelled(self):
        for name, picture in (("none", None), ("empty", QtGui.QImage())):
            for cancelled in (False, True):
                token = RenderCancelToken()

                def render_frame(
                    *_args,
                    _token=token,
                    _picture=picture,
                    _cancelled=cancelled,
                    **_options,
                ):
                    if _cancelled:
                        _token.cancel()
                    return _picture

                with (
                    self.subTest(picture=name, cancelled=cancelled),
                    patch.object(
                        self.rasterizer._pdf, "render_frame", side_effect=render_frame
                    ),
                ):
                    if cancelled:
                        self.assertIsNone(self._first_tile(self._spec(), token))
                    else:
                        with self.assertRaises(OSError):
                            self._first_tile(self._spec(), token)

    def _picture(self, name, color):
        image = QtGui.QImage(400, 300, QtGui.QImage.Format.Format_RGB32)
        image.fill(color)
        path = self.folder / name
        self.assertTrue(image.save(str(path)))
        return tile_spec(
            path, vector=False, unrotated_width_pts=400.0, unrotated_height_pts=300.0
        )

    @staticmethod
    def _pixel(pixels, x, y):
        start = (y * TILE_TEXTURE_PX + x) * 4
        return tuple(pixels[start : start + 3])

    def test_the_area_outside_the_page_is_white(self):
        pixels = self._first_tile(self._picture("a.png", QtGui.QColor(10, 200, 30)))
        # 300 pt at a scale of 1.28 end at 384 px, plus 2 px of overlap.
        self.assertEqual(self._pixel(pixels, 250, 380), (10, 200, 30))
        for y in (392, 450, 515):
            self.assertEqual(self._pixel(pixels, 250, y), (255, 255, 255))

    def test_each_picture_is_read_once_and_a_broken_one_is_a_failure(self):
        red = self._picture("a.png", QtGui.QColor(200, 0, 0))
        blue = self._picture("b.png", QtGui.QColor(0, 0, 200))
        broken = self.folder / "broken.png"
        broken.write_bytes(b"not a picture")
        with patch.object(
            QtGui, "QImageReader", side_effect=QtGui.QImageReader
        ) as reader:
            for spec, color in (
                (red, (200, 0, 0)),
                (red, (200, 0, 0)),
                (blue, (0, 0, 200)),
            ):
                self.assertEqual(self._pixel(self._first_tile(spec), 100, 100), color)
        self.assertEqual(
            [call.args for call in reader.call_args_list],
            [(red.source_path,), (blue.source_path,)],
        )
        with self.assertRaises(OSError):
            self._first_tile(replace(blue, source_path=str(broken)))

    def test_a_raster_tile_shows_its_own_part_of_the_picture(self):
        # 800 x 600 pt at 2 px per pt, in 100 pt blocks of one colour each.
        image = QtGui.QImage(1600, 1200, QtGui.QImage.Format.Format_RGB32)
        painter = QtGui.QPainter(image)
        for row in range(6):
            for column in range(8):
                painter.fillRect(
                    column * 200,
                    row * 200,
                    200,
                    200,
                    QtGui.QColor(column * 30, row * 40, 100),
                )
        painter.end()
        path = self.folder / "blocks.png"
        self.assertTrue(image.save(str(path)))
        spec = tile_spec(
            path, vector=False, unrotated_width_pts=800.0, unrotated_height_pts=600.0
        )
        grid = PlanTileGrid(800.0, 600.0, PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0), 1.0)
        scale = 1.28
        seen = 0
        for key in grid.level_tiles(1):
            pixels = self.rasterizer.render(
                spec, grid.tile_render_frame(key), RenderCancelToken()
            )
            for row in range(6):
                for column in range(8):
                    x = round((column * 100 + 50) * scale) - key.col * TILE_PX
                    y = round((row * 100 + 50) * scale) - key.row * TILE_PX
                    if 0 <= x < TILE_PX and 0 <= y < TILE_PX:
                        seen += 1
                        self.assertEqual(
                            self._pixel(pixels, x + 2, y + 2),
                            (column * 30, row * 40, 100),
                        )
        self.assertEqual(seen, 48)

    def test_a_cancelled_render_returns_nothing(self):
        token = RenderCancelToken()
        token.cancel()
        grid = PlanTileGrid(400.0, 300.0, PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0), 2.56)
        frame = grid.tile_render_frame(PlanTileKey(1, 0, 0))
        self.assertIsNone(self.rasterizer.render(self._spec(), frame, token))

    def test_a_missing_file_raises_for_the_failure_path(self):
        grid = PlanTileGrid(400.0, 300.0, PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0), 2.56)
        frame = grid.tile_render_frame(PlanTileKey(1, 0, 0))
        spec = tile_spec(self.folder / "missing.pdf")
        with self.assertRaises(OSError):
            self.rasterizer.render(spec, frame, RenderCancelToken())

    def test_raster_pages_are_cut_from_the_image(self):
        image = QtGui.QImage(800, 600, QtGui.QImage.Format.Format_RGB32)
        image.fill(QtGui.QColor(10, 200, 30))
        path = self.folder / "sheet.png"
        self.assertTrue(image.save(str(path)))
        spec = tile_spec(
            path,
            vector=False,
            unrotated_width_pts=800.0,
            unrotated_height_pts=600.0,
        )
        grid = PlanTileGrid(800.0, 600.0, PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0), 1.0)
        frame = grid.tile_render_frame(PlanTileKey(grid.max_level, 0, 0))
        pixels = self.rasterizer.render(spec, frame, RenderCancelToken())
        centre = (TILE_TEXTURE_PX * (TILE_TEXTURE_PX // 2) + TILE_TEXTURE_PX // 2) * 4
        self.assertEqual(tuple(pixels[centre : centre + 3]), (10, 200, 30))


class NativePlanTilePipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_real_tiles_are_rendered_off_the_gui_thread_and_uploaded(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        pdf = write_test_pdf(Path(folder.name) / "sheet.pdf")
        renderer = FakeTileRenderer()
        threads = []
        updates = []
        close = self.enterContext(
            patch.object(
                PlanTileRasterizer,
                "close",
                autospec=True,
                side_effect=PlanTileRasterizer.close,
            )
        )
        controller = NativePlanTileController(
            renderer, lambda: updates.append(True), QUALITY
        )
        self.addCleanup(controller.shutdown)
        original_render = PlanTileRasterizer.render

        def recording_render(rasterizer, *args):
            threads.append(threading.get_ident())
            return original_render(rasterizer, *args)

        self.enterContext(patch.object(PlanTileRasterizer, "render", recording_render))
        spec = tile_spec(
            pdf, unrotated_width_pts=400.0, unrotated_height_pts=300.0, base_scale=0.5
        )
        data = replace(plane_data(spec), page_width=4000.0, page_height=3000.0)
        controller.set_plane(data)
        renderer.view = overhead_view(-2000.0, 1500.0, 900.0)
        controller.prepare_frame()
        deadline = time.monotonic() + WAIT_SECONDS
        while not renderer.uploads and time.monotonic() < deadline:
            QtCore.QCoreApplication.processEvents()
            controller.prepare_frame()
            time.sleep(0.01)
        self.assertTrue(renderer.uploads)
        self.assertTrue(threads)
        self.assertNotIn(threading.get_ident(), threads)
        close.assert_not_called()
        controller.shutdown()
        self.assertFalse(controller.worker_running)
        close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
