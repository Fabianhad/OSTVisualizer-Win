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
        controller = NativePlanTileController(
            renderer, lambda: updates.append(True), QUALITY
        )
        self.addCleanup(controller.shutdown)
        original_render = PlanTileRasterizer.render

        def recording_render(rasterizer, *args):
            threads.append(threading.get_ident())
            return original_render(rasterizer, *args)

        patcher = patch.object(PlanTileRasterizer, "render", recording_render)
        patcher.start()
        self.addCleanup(patcher.stop)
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
        controller.shutdown()
        self.assertFalse(controller.worker_running)


if __name__ == "__main__":
    unittest.main()
