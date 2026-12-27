import importlib
import os
import tempfile
import threading
import unittest
from collections import OrderedDict
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QImage

from ost_visualizer.application.render_quality import (
    CONSTRAINED_RENDER_SCALE_FLOOR,
    INTERACTIVE_PDF_RENDER_SCALE,
)
from ost_visualizer.presentation.visualization.pdf import (
    page_cache as page_cache_module,
)
from ost_visualizer.presentation.visualization.pdf.page_cache import (
    PageCache,
    scoped_pdf_render_cancellation_token,
)
from ost_visualizer.presentation.visualization.pdf.renderers.page_renderer import (
    PageRenderer,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import functools

from PySide6 import QtGui

from ost_visualizer.application.services.page_load_strategy_service import (
    PageLoadStrategyService,
)
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.visualization.utils.source_signature import (
    invalidate_source_files,
)
from tests.presentation.components.plan_view.visible_frame_support import (
    _write_colored_corner_pdf,
)

_SMALL_IMAGE_WIDTH = 16


def _scope_failure() -> RuntimeError:
    return RuntimeError("scope failure")


def _native_render_failed() -> RuntimeError:
    return RuntimeError("native render failed")


def _fail_instead_of_hanging(seconds=20.0):
    """Class decorator: run each test body in a daemon thread with a deadline.
    A regression that turns an eviction or wait loop into an endless loop then
    fails the test instead of hanging the whole suite.
    """

    def decorate_class(cls):
        for name in [n for n in vars(cls) if n.startswith("test")]:
            original = vars(cls)[name]

            @functools.wraps(original)
            def guarded(self, *args, _original=original, **kwargs):
                outcome = {}

                def run():
                    try:
                        _original(self, *args, **kwargs)
                    except BaseException as error:  # re-raised on the test thread
                        outcome["error"] = error

                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                worker.join(seconds)
                if worker.is_alive():
                    self.fail(
                        f"{_original.__name__} did not finish within {seconds} s "
                        "(non-terminating loop?)"
                    )
                if "error" in outcome:
                    raise outcome["error"]

            setattr(cls, name, guarded)
        return cls

    return decorate_class


class _FakeRenderer:
    def __init__(self):
        self.page_info_calls = []
        self.page_count_calls = []
        self.page_size_calls = []
        self.text_run_calls = []
        self.frame_calls = []

    def get_page_info(self, file_path, page_index):
        self.page_info_calls.append((file_path, page_index))
        return {"file_path": file_path, "page_index": page_index}

    def get_page_count(self, file_path):
        self.page_count_calls.append(file_path)
        return len(self.page_count_calls) + 1

    def get_page_size(self, file_path, page_index):
        self.page_size_calls.append((file_path, page_index))
        return (page_index, page_index + 1)

    def extract_text_runs(self, file_path, page_index):
        self.text_run_calls.append((file_path, page_index))
        return [{"file_path": file_path, "page_index": page_index}]

    def render_frame(
        self,
        file_path,
        page_index,
        scale,
        frame_x_pts,
        frame_y_pts,
        frame_w_pts,
        frame_h_pts,
        rotation,
        native_cancel_token=None,
    ):
        self.frame_calls.append(
            (
                file_path,
                page_index,
                scale,
                frame_x_pts,
                frame_y_pts,
                frame_w_pts,
                frame_h_pts,
                rotation,
                native_cancel_token,
            )
        )
        return QImage(16, 16, QImage.Format.Format_ARGB32)


class _UnsteadyRenderer:
    def __init__(self, opens, width, count):
        self._opens = list(opens)
        self._width = width
        self._count = count
        self.count_calls = 0

    def _open(self):
        return self._opens.pop(0) if len(self._opens) > 1 else self._opens[0]

    def get_page_count(self, _file_path):
        self.count_calls += 1
        return self._count if self._open() else None

    def get_page_info(self, _file_path, page_index):
        readable = self._open() and page_index == 0
        return {"pdf_width": self._width if readable else 0.0}

    def get_page_size(self, _file_path, page_index):
        return (page_index, page_index + 1)


class _BlockingPageRenderer:
    def __init__(self):
        self.calls = []
        self.first_render_started = threading.Event()
        self.release_first_render = threading.Event()

    def render(self, file_path, page_index, scale, rotation, native_cancel_token=None):
        self.calls.append((file_path, page_index, scale, rotation, native_cancel_token))
        if len(self.calls) == 1:
            self.first_render_started.set()
            self.release_first_render.wait(timeout=2.0)
        return QImage(16, 16, QImage.Format.Format_ARGB32)


class _RecordingPageRenderer:
    def __init__(self, page_count=3):
        self.page_count = page_count
        self.render_calls = []
        self.page_count_calls = []

    def get_page_count(self, file_path):
        self.page_count_calls.append(file_path)
        return self.page_count

    def render(self, file_path, page_index, scale, rotation, native_cancel_token=None):
        self.render_calls.append((file_path, page_index, scale, rotation))
        return QImage(16, 16, QImage.Format.Format_ARGB32)


class _RecordingCancelToken:
    def __init__(self, cancelled=False):
        self._cancelled = cancelled

    def is_cancelled(self):
        return self._cancelled


class _TokenAwareRenderer:
    def __init__(self):
        self.page_tokens = []
        self.frame_tokens = []

    def render(self, file_path, page_index, scale, rotation, native_cancel_token=None):
        self.page_tokens.append(native_cancel_token)
        if native_cancel_token and native_cancel_token.is_cancelled():
            return None
        return QImage(16, 16, QImage.Format.Format_ARGB32)

    def render_frame(
        self,
        file_path,
        page_index,
        scale,
        frame_x_pts,
        frame_y_pts,
        frame_w_pts,
        frame_h_pts,
        rotation,
        native_cancel_token=None,
    ):
        self.frame_tokens.append(native_cancel_token)
        if native_cancel_token and native_cancel_token.is_cancelled():
            return None
        return QImage(16, 16, QImage.Format.Format_ARGB32)


class _ClosableRenderer:
    def __init__(self, error=None):
        self.error = error
        self.closed = False

    def close(self):
        self.closed = True
        if self.error is not None:
            raise self.error


@_fail_instead_of_hanging()
class PageCacheLifecycleTests(unittest.TestCase):
    def test_cacheable_base_scale_keeps_heavy_pdf_under_cache_budget(self):
        scale = PageCache.cacheable_base_render_scale(
            3024.0,
            2160.0,
            INTERACTIVE_PDF_RENDER_SCALE,
        )
        self.assertLess(scale, INTERACTIVE_PDF_RENDER_SCALE)
        self.assertLessEqual(
            PageCache.estimated_render_bytes(3024.0, 2160.0, scale),
            PageCache.PAGE_CACHE_MAX_SINGLE_IMAGE_BYTES,
        )
        self.assertLessEqual(
            int(3024.0 * scale + 0.999999) * int(2160.0 * scale + 0.999999),
            PageCache.BASE_RASTER_MAX_PIXELS,
        )
        # The 20M-pixel base raster cap binds before the byte cap: the scale is the
        # square root of 20,000,000 / (3024 * 2160), floored to three decimals.
        self.assertEqual(scale, 1.749)

    def test_cacheable_render_scale_without_pixel_cap_is_limited_by_image_bytes(self):
        # sqrt(96 MiB * 0.95 / (3024 * 2160 * 4)) floored to 3 decimals.
        self.assertEqual(
            PageCache.cacheable_render_scale(3024.0, 2160.0, 3.0),
            1.913,
        )
        self.assertEqual(
            PageCache.cacheable_render_scale(3024.0, 2160.0, 3.0, tinted=True),
            1.913,
        )
        self.assertEqual(
            PageCache.cacheable_render_scale(3024.0, 2160.0, 1.5),
            1.5,
        )

    def test_cacheable_render_scale_passes_through_degenerate_inputs(self):
        for width, height, scale in (
            (0.0, 792.0, 3.0),
            (612.0, 0.0, 3.0),
            (-612.0, 792.0, 3.0),
            (612.0, 792.0, 0.0),
            (612.0, 792.0, -1.0),
        ):
            with self.subTest(width=width, height=height, scale=scale):
                self.assertEqual(
                    PageCache.cacheable_render_scale(width, height, scale),
                    scale,
                )

    def test_estimated_render_bytes_rounds_pixel_extent_up(self):
        self.assertEqual(
            PageCache.estimated_render_bytes(612.0, 792.0, 2.0),
            1224 * 1584 * 4,
        )
        self.assertEqual(PageCache.estimated_render_bytes(10.2, 10.0, 1.0), 11 * 10 * 4)
        self.assertEqual(PageCache.estimated_render_bytes(0.0, 792.0, 2.0), 0)
        self.assertEqual(PageCache.estimated_render_bytes(612.0, 792.0, 0.0), 0)

    def test_cacheable_base_scale_preserves_small_pdf_scale(self):
        self.assertEqual(
            PageCache.cacheable_base_render_scale(
                612.0,
                792.0,
                INTERACTIVE_PDF_RENDER_SCALE,
            ),
            INTERACTIVE_PDF_RENDER_SCALE,
        )

    def test_a_picture_at_its_native_scale_is_limited_only_by_the_cache(self):
        for size, native, enlarged in (
            ((4800.0, 4800.0), 1.0, 0.931),
            ((7200.0, 7200.0), 0.679, 0.621),
        ):
            with self.subTest(size=size):
                self.assertEqual(
                    PageCache.cacheable_base_render_scale(*size, 1.0), native
                )
                self.assertLessEqual(
                    PageCache.estimated_render_bytes(*size, native),
                    PageCache.PAGE_CACHE_MAX_SINGLE_IMAGE_BYTES,
                )
                self.assertEqual(
                    PageCache.cacheable_base_render_scale(*size, 3.0), enlarged
                )

    def test_cache_constraints_can_reach_floor_without_changing_baseline(self):
        scale = PageCache.cacheable_base_render_scale(
            1_000_000.0,
            1_000_000.0,
            INTERACTIVE_PDF_RENDER_SCALE,
        )
        self.assertEqual(scale, 0.1)
        self.assertEqual(scale, CONSTRAINED_RENDER_SCALE_FLOOR)
        self.assertEqual(INTERACTIVE_PDF_RENDER_SCALE, 3.0)

    def test_pdf_metadata_caches_are_bounded_lru(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache.MAX_METADATA_ENTRIES = 2
        cache._get_renderer = lambda: renderer
        cache.get_page_info("a.pdf", 0)
        cache.get_page_info("b.pdf", 0)
        cache.get_page_info("a.pdf", 0)
        cache.get_page_info("c.pdf", 0)
        self.assertEqual(
            list(cache._page_info_cache.keys()),
            [("a.pdf", None, 0), ("c.pdf", None, 0)],
        )
        cache.get_page_info("b.pdf", 0)
        self.assertEqual(
            renderer.page_info_calls,
            [("a.pdf", 0), ("b.pdf", 0), ("c.pdf", 0), ("b.pdf", 0)],
        )
        cache.get_text_runs("a.pdf", 0)
        cache.get_text_runs("b.pdf", 0)
        cache.get_text_runs("a.pdf", 0)
        cache.get_text_runs("c.pdf", 0)
        self.assertEqual(
            list(cache._text_runs_cache.keys()),
            [("a.pdf", None, 0), ("c.pdf", None, 0)],
        )
        cache.get_text_runs("b.pdf", 0)
        self.assertEqual(
            renderer.text_run_calls,
            [("a.pdf", 0), ("b.pdf", 0), ("c.pdf", 0), ("b.pdf", 0)],
        )
        cache.get_page_size("a.pdf", 0)
        cache.get_page_size("b.pdf", 0)
        cache.get_page_size("a.pdf", 0)
        cache.get_page_size("c.pdf", 0)
        self.assertEqual(
            list(cache._page_size_cache.keys()),
            [("a.pdf", None, 0), ("c.pdf", None, 0)],
        )
        cache.get_page_size("b.pdf", 0)
        self.assertEqual(
            renderer.page_size_calls,
            [("a.pdf", 0), ("b.pdf", 0), ("c.pdf", 0), ("b.pdf", 0)],
        )

    def test_metadata_lookups_return_cached_values_and_isolate_text_runs(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        self.assertEqual(
            cache.get_page_info("a.pdf", 0), {"file_path": "a.pdf", "page_index": 0}
        )
        expected_info = {"file_path": "a.pdf", "page_index": 0}
        self.assertEqual(cache.get_page_info("a.pdf", 0), expected_info)
        self.assertEqual(cache.get_page_info("a.pdf"), expected_info)
        self.assertEqual(cache.get_page_size("a.pdf", 0), (0, 1))
        self.assertEqual(cache.get_page_size("a.pdf", 0), (0, 1))
        first_runs = cache.get_text_runs("a.pdf", 0)
        self.assertEqual(first_runs, [{"file_path": "a.pdf", "page_index": 0}])
        first_runs.append("mutation of the miss result")
        cached_runs = cache.get_text_runs("a.pdf", 0)
        self.assertEqual(cached_runs, [{"file_path": "a.pdf", "page_index": 0}])
        cached_runs.append("mutation of the hit result")
        self.assertEqual(
            cache.get_text_runs("a.pdf", 0),
            [{"file_path": "a.pdf", "page_index": 0}],
        )
        self.assertEqual(renderer.page_info_calls, [("a.pdf", 0)])
        self.assertEqual(renderer.page_size_calls, [("a.pdf", 0)])
        self.assertEqual(renderer.text_run_calls, [("a.pdf", 0)])

    def test_metadata_cache_keys_include_source_signature_and_clear_drops_them(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        signatures = [(1, 10, 1)]
        cache._get_renderer = lambda: renderer
        cache._file_signature = lambda _path: signatures[0]
        cache.get_page_info("a.pdf", 0)
        cache.get_page_size("a.pdf", 0)
        cache.get_text_runs("a.pdf", 0)
        signatures[0] = (1, 10, 2)
        cache.get_page_info("a.pdf", 0)
        cache.get_page_size("a.pdf", 0)
        cache.get_text_runs("a.pdf", 0)
        self.assertEqual(len(renderer.page_info_calls), 2)
        self.assertEqual(len(renderer.page_size_calls), 2)
        self.assertEqual(len(renderer.text_run_calls), 2)
        cache.clear()
        self.assertEqual(
            (
                len(cache._page_info_cache),
                len(cache._page_size_cache),
                len(cache._text_runs_cache),
            ),
            (0, 0, 0),
        )

    def test_large_plan_sheet_cache_retains_target_entry_count(self):
        renderer = _RecordingPageRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        cache._image_size_bytes = lambda _image: (
            PageCache.REPRESENTATIVE_PLAN_SHEET_BYTES
        )
        for index in range(PageCache.MAX_ENTRIES):
            cache.get_page(f"page-{index}.pdf", 0, 2.0, 0)
        self.assertEqual(len(cache._cache), PageCache.MAX_ENTRIES)
        self.assertEqual(
            cache._cache_size_bytes(cache._cache),
            PageCache.MAX_ENTRIES * PageCache.REPRESENTATIVE_PLAN_SHEET_BYTES,
        )
        cache.get_page("page-overflow.pdf", 0, 2.0, 0)
        self.assertEqual(len(cache._cache), PageCache.MAX_ENTRIES)
        retained = {key.file_path for key in cache._cache}
        self.assertNotIn("page-0.pdf", retained)
        self.assertIn("page-1.pdf", retained)
        self.assertIn("page-overflow.pdf", retained)

    def test_prefetch_pressure_accounts_for_every_shared_image_cache(self):
        shared_budget = 1600 * 1024 * 1024
        estimate = PageCache.estimated_render_bytes(612.0, 792.0, 1.0)
        self.assertEqual(estimate, 612 * 792 * 4)
        cache = PageCache()

        def call_int(value):
            return int(value)

        cache._image_size_bytes = call_int
        self.assertTrue(cache.can_accept_prefetch_render(612.0, 792.0, 1.0))
        for attribute in (
            "_cache",
            "_frame_cache",
            "_tinted_cache",
            "_composite_cache",
        ):
            with self.subTest(cache=attribute):
                cache = PageCache()

                def int_3(value):
                    return int(value)

                cache._image_size_bytes = int_3
                target = getattr(cache, attribute)
                target["held"] = shared_budget - estimate
                self.assertTrue(cache.can_accept_prefetch_render(612.0, 792.0, 1.0))
                target["held"] = shared_budget - estimate + 1
                self.assertFalse(cache.can_accept_prefetch_render(612.0, 792.0, 1.0))
        cache = PageCache()

        def int_2(value):
            return int(value)

        cache._image_size_bytes = int_2
        cache._frame_cache["frame"] = 10**12
        cache._tinted_cache["tinted"] = 10**12
        self.assertFalse(cache.can_accept_prefetch_render(612.0, 792.0, 1.0))

    def test_prefetch_admission_rejects_oversized_image_and_full_entry_table(self):
        cache = PageCache()

        def call_int(value):
            return int(value)

        cache._image_size_bytes = call_int
        self.assertFalse(cache.can_accept_prefetch_render(10000.0, 10000.0, 1.0))
        self.assertFalse(
            cache.can_accept_prefetch_render(10000.0, 10000.0, 1.0, tinted=True)
        )
        self.assertTrue(cache.can_accept_prefetch_render(5000.0, 5000.0, 1.0))
        for index in range(PageCache.MAX_ENTRIES - 1):
            cache._cache[f"entry-{index}"] = 0
        self.assertTrue(cache.can_accept_prefetch_render(612.0, 792.0, 1.0))
        cache._cache["last-entry"] = 0
        self.assertFalse(cache.can_accept_prefetch_render(612.0, 792.0, 1.0))

    def test_invalid_pdf_page_index_is_normalized_before_cache_key(self):
        renderer = _RecordingPageRenderer(page_count=3)
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        with tempfile.NamedTemporaryFile(suffix=".pdf") as pdf_file:
            first = cache.get_page(pdf_file.name, 99, 1.0, 0)
            second = cache.get_page(pdf_file.name, 2, 1.0, 0)
            third = cache.get_page(pdf_file.name, -5, 1.0, 0)
            fourth = cache.get_page(pdf_file.name, 0, 1.0, 0)
        self.assertIs(first, second)
        self.assertIs(third, fourth)
        self.assertEqual(
            renderer.render_calls,
            [
                (pdf_file.name, 2, 1.0, 0),
                (pdf_file.name, 0, 1.0, 0),
            ],
        )
        self.assertEqual({key.page_index for key in cache._cache}, {0, 2})
        self.assertEqual(renderer.page_count_calls, [pdf_file.name])

    def test_page_index_normalization_handles_non_pdf_empty_and_unreadable_sources(
        self,
    ):
        renderer = _RecordingPageRenderer(page_count=3)
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        with tempfile.TemporaryDirectory() as temp_dir:
            tif_path = Path(temp_dir) / "scan.tif"
            tif_path.write_bytes(b"tif")
            pdf_path = Path(temp_dir) / "plan.pdf"
            pdf_path.write_bytes(b"pdf")
            cache.get_page(str(tif_path), 7, 1.0, 0)
            self.assertEqual(renderer.render_calls[-1][1], 0)
            self.assertEqual(renderer.page_count_calls, [])
            renderer.page_count = 0
            cache.get_page(str(pdf_path), 5, 1.0, 0)
            self.assertEqual(renderer.render_calls[-1][1], 0)
        # A missing source has no signature, so the requested index is kept
        # instead of asking the native layer for a page count.
        renderer.page_count_calls.clear()
        cache.get_page(str(Path(temp_dir) / "missing.pdf"), 5, 1.0, 0)
        self.assertEqual(renderer.render_calls[-1][1], 5)
        self.assertEqual(renderer.page_count_calls, [])

    def test_visible_frame_render_is_cached_by_frame_key(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        first = cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 0)
        second = cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 0)
        self.assertIs(first, second)
        self.assertEqual(len(renderer.frame_calls), 1)

    def test_visible_frame_cache_separates_scale_rotation_rect_and_signature(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        signatures = [None]
        cache._get_renderer = lambda: renderer
        cache._file_signature = lambda _path: signatures[0]
        cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 0)
        cache.get_frame("page.pdf", 0, 3.0, 10.0, 20.0, 30.0, 40.0, 0)
        cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 90)
        cache.get_frame("page.pdf", 0, 2.0, 11.0, 20.0, 30.0, 40.0, 0)
        signatures[0] = (123, 456)
        cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 0)
        self.assertEqual(len(renderer.frame_calls), 5)

    def test_visible_frame_cache_rejects_images_over_single_image_budget(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        cache._image_size_bytes = lambda _image: 10**12
        cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 0)
        cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 0)
        self.assertEqual(len(renderer.frame_calls), 2)
        self.assertEqual(len(cache._frame_cache), 0)

    def test_oversized_image_is_rejected_without_evicting_cached_pages(self):
        class SizedRenderer:
            def render(
                self, file_path, page_index, scale, rotation, native_cancel_token=None
            ):
                side = 64 if "huge" in file_path else 16
                return QImage(side, side, QImage.Format.Format_ARGB32)

        cache = PageCache()
        cache._get_renderer = SizedRenderer
        cache._image_size_bytes = lambda image: (
            10**12
            if image.width() > _SMALL_IMAGE_WIDTH
            else image.width() * image.height() * 4
        )
        small = cache.get_page("small.pdf", 0, 1.0, 0)
        huge = cache.get_page("huge.pdf", 0, 1.0, 0)
        self.assertFalse(huge.isNull())
        self.assertEqual({key.file_path for key in cache._cache}, {"small.pdf"})
        self.assertIs(cache.get_page("small.pdf", 0, 1.0, 0), small)

    def test_visible_frame_coordinates_are_quantized_before_render_and_keying(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        first = cache.get_frame("page.pdf", 0, 2.0, 10.0004, 20.0, 30.0, 40.0, 0)
        second = cache.get_frame("page.pdf", 0, 2.0, 10.0, 20.0004, 30.0004, 40.0, 0)
        third = cache.get_frame("page.pdf", 0, 2.0, 10.002, 20.0, 30.0, 40.0, 0)
        self.assertIs(first, second)
        self.assertIsNot(first, third)
        self.assertEqual(
            [call[:8] for call in renderer.frame_calls],
            [
                ("page.pdf", 0, 2.0, 10.0, 20.0, 30.0, 40.0, 0),
                ("page.pdf", 0, 2.0, 10.002, 20.0, 30.0, 40.0, 0),
            ],
        )

    def test_frame_lookup_rejects_empty_path_and_non_positive_frame_size(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        self.assertIsNone(cache.get_frame("", 0, 2.0, 0.0, 0.0, 30.0, 40.0, 0))
        self.assertIsNone(cache.get_frame("page.pdf", 0, 2.0, 0.0, 0.0, 0.0, 40.0, 0))
        self.assertIsNone(cache.get_frame("page.pdf", 0, 2.0, 0.0, 0.0, 30.0, -1.0, 0))
        self.assertEqual(renderer.frame_calls, [])
        self.assertIsNotNone(
            cache.get_frame("page.pdf", 0, 2.0, 0.0, 0.0, 30.0, 40.0, 0)
        )
        self.assertEqual(len(renderer.frame_calls), 1)

    def test_required_page_render_can_bypass_in_flight_prefetch_key(self):
        renderer = _BlockingPageRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        results = []
        prefetch_thread = threading.Thread(
            target=lambda: results.append(cache.get_page("page.pdf", 0, 1.75, 0)),
            daemon=True,
        )
        prefetch_thread.start()
        self.assertTrue(renderer.first_render_started.wait(timeout=1.0))
        current_image = cache.get_page(
            "page.pdf",
            0,
            1.75,
            0,
            wait_for_in_flight=False,
        )
        self.assertIsNotNone(current_image)
        self.assertEqual(
            renderer.calls,
            [
                ("page.pdf", 0, 1.75, 0, None),
                ("page.pdf", 0, 1.75, 0, None),
            ],
        )
        # The bypassing request must not release the prefetch's in-flight claim.
        self.assertEqual(len(cache._in_flight), 1)
        renderer.release_first_render.set()
        prefetch_thread.join(timeout=1.0)
        self.assertEqual(len(results), 1)

    def test_prefetch_cache_lookup_waits_for_same_in_flight_key(self):
        renderer = _BlockingPageRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        first_results = []
        second_results = []
        first_thread = threading.Thread(
            target=lambda: first_results.append(cache.get_page("page.pdf", 0, 1.75, 0)),
            daemon=True,
        )
        second_thread = threading.Thread(
            target=lambda: second_results.append(
                cache.get_page("page.pdf", 0, 1.75, 0)
            ),
            daemon=True,
        )
        first_thread.start()
        self.assertTrue(renderer.first_render_started.wait(timeout=1.0))
        second_thread.start()
        second_thread.join(timeout=0.05)
        self.assertEqual(len(second_results), 0)
        self.assertEqual(renderer.calls, [("page.pdf", 0, 1.75, 0, None)])
        renderer.release_first_render.set()
        first_thread.join(timeout=1.0)
        second_thread.join(timeout=1.0)
        self.assertEqual(len(first_results), 1)
        self.assertEqual(len(second_results), 1)
        # The waiting lookup shares the first render instead of repeating it.
        self.assertEqual(len(renderer.calls), 1)
        self.assertIs(first_results[0], second_results[0])

    def test_failed_render_releases_waiters_and_is_not_cached(self):
        class FailingThenSucceedingRenderer:
            def __init__(self):
                self.calls = 0

            def render(
                self, file_path, page_index, scale, rotation, native_cancel_token=None
            ):
                self.calls += 1
                if self.calls == 1:
                    raise _native_render_failed()
                return QImage(16, 16, QImage.Format.Format_ARGB32)

        renderer = FailingThenSucceedingRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        with self.assertRaisesRegex(RuntimeError, "native render failed"):
            cache.get_page("page.pdf", 0, 1.0, 0)
        self.assertEqual(cache._in_flight, set())
        self.assertEqual(len(cache._cache), 0)
        retried = cache.get_page("page.pdf", 0, 1.0, 0)
        self.assertFalse(retried.isNull())
        self.assertEqual(renderer.calls, 2)
        self.assertEqual(len(cache._cache), 1)

    def test_scoped_cancellation_token_restores_previous_scope(self):
        renderer = _TokenAwareRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        outer = _RecordingCancelToken()
        inner = _RecordingCancelToken()
        other_thread_tokens = []

        def render_on_other_thread():
            other_renderer = _TokenAwareRenderer()
            other_cache = PageCache()
            other_cache._get_renderer = lambda: other_renderer
            other_cache.get_page("other.pdf", 0, 1.0, 0)
            other_thread_tokens.extend(other_renderer.page_tokens)

        with scoped_pdf_render_cancellation_token(outer):
            with scoped_pdf_render_cancellation_token(inner):
                cache.get_page("inner.pdf", 0, 1.0, 0)
                worker = threading.Thread(target=render_on_other_thread)
                worker.start()
                worker.join(timeout=2.0)
            cache.get_page("outer.pdf", 0, 1.0, 0)
            with (
                self.assertRaisesRegex(RuntimeError, "scope failure"),
                scoped_pdf_render_cancellation_token(inner),
            ):
                raise _scope_failure()
            cache.get_page("after-error.pdf", 0, 1.0, 0)
        cache.get_page("unscoped.pdf", 0, 1.0, 0)
        self.assertEqual(
            renderer.page_tokens,
            [inner, outer, outer, None],
        )
        self.assertEqual(other_thread_tokens, [None])

    def test_render_cancellation_token_reaches_page_and_frame_renderer(self):
        renderer = _TokenAwareRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        token = _RecordingCancelToken()
        with scoped_pdf_render_cancellation_token(token):
            cache.get_page("page.pdf", 0, 1.0, 0)
            cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
        self.assertEqual(renderer.page_tokens, [token])
        self.assertEqual(renderer.frame_tokens, [token])

    def test_cancelled_page_and_frame_renders_are_not_cached(self):
        renderer = _TokenAwareRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        token = _RecordingCancelToken(cancelled=True)
        with scoped_pdf_render_cancellation_token(token):
            page = cache.get_page("page.pdf", 0, 1.0, 0)
            frame = cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
        self.assertIsNone(page)
        self.assertIsNone(frame)
        self.assertEqual(cache._cache, {})
        self.assertEqual(cache._frame_cache, {})
        self.assertEqual(cache._in_flight, set())
        self.assertEqual(cache._frame_in_flight, set())
        self.assertEqual(renderer.page_tokens, [token])
        self.assertEqual(renderer.frame_tokens, [token])
        # Positive control: the same keys render and cache once the scope ends.
        live_page = cache.get_page("page.pdf", 0, 1.0, 0)
        live_frame = cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
        self.assertFalse(live_page.isNull())
        self.assertFalse(live_frame.isNull())
        self.assertIs(cache.get_page("page.pdf", 0, 1.0, 0), live_page)
        self.assertIs(
            cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0), live_frame
        )
        self.assertEqual(renderer.page_tokens, [token, None])
        self.assertEqual(renderer.frame_tokens, [token, None])

    def test_clear_releases_every_renderer_when_one_close_fails(self):
        expected_error = RuntimeError("native close failed")
        failing_renderer = _ClosableRenderer(expected_error)
        remaining_renderer = _ClosableRenderer()
        cache = PageCache()
        original_local = cache._local
        cache._renderers.extend((failing_renderer, remaining_renderer))
        with self.assertRaisesRegex(RuntimeError, "native close failed") as raised:
            cache.clear()
        self.assertIs(raised.exception, expected_error)
        self.assertTrue(failing_renderer.closed)
        self.assertTrue(remaining_renderer.closed)
        self.assertEqual(cache._renderers, [])
        self.assertIsNot(cache._local, original_local)

    def test_clear_drops_every_cached_image_and_forces_a_new_render(self):
        renderer = _TokenAwareRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        page = cache.get_page("page.pdf", 0, 1.0, 0)
        tinted = cache.get_tinted_page("page.pdf", 0, 1.0, 0, (10, 20, 30))
        frame = cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
        composite_image = QImage(4, 4, QImage.Format.Format_ARGB32)
        composite = cache.get_composite(
            ("composite", 1),
            lambda: (composite_image, True),
            is_current=lambda: True,
        )
        self.assertIs(composite, composite_image)
        self.assertEqual(
            (
                len(cache._cache),
                len(cache._tinted_cache),
                len(cache._frame_cache),
                len(cache._composite_cache),
            ),
            (1, 1, 1, 1),
        )
        cache.clear()
        self.assertEqual(
            (
                len(cache._cache),
                len(cache._tinted_cache),
                len(cache._frame_cache),
                len(cache._composite_cache),
            ),
            (0, 0, 0, 0),
        )
        self.assertIsNot(cache.get_page("page.pdf", 0, 1.0, 0), page)
        self.assertIsNot(
            cache.get_tinted_page("page.pdf", 0, 1.0, 0, (10, 20, 30)), tinted
        )
        self.assertIsNot(
            cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0), frame
        )
        self.assertEqual(len(renderer.page_tokens), 2)
        self.assertEqual(len(renderer.frame_tokens), 2)

    def test_tinted_page_is_cached_per_tint_and_reuses_one_base_render(self):
        renderer = _RecordingPageRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        first = cache.get_tinted_page("page.pdf", 0, 1.0, 0, (10, 20, 30))
        again = cache.get_tinted_page("page.pdf", 0, 1.0, 0, (10, 20, 30))
        self.assertIs(first, again)
        self.assertEqual((first.width(), first.height()), (16, 16))
        # Each colour channel is part of the key on its own.
        variants = [
            cache.get_tinted_page("page.pdf", 0, 1.0, 0, tint)
            for tint in ((11, 20, 30), (10, 21, 30), (10, 20, 31))
        ]
        for variant in variants:
            self.assertIsNot(variant, first)
        self.assertEqual(len({id(image) for image in variants}), 3)
        self.assertEqual(len(renderer.render_calls), 1)
        self.assertEqual(len(cache._tinted_cache), 4)
        self.assertIsNone(cache.get_tinted_page("", 0, 1.0, 0))

    def test_tinted_page_is_not_cached_when_base_render_fails(self):
        class NullRenderer:
            def __init__(self):
                self.calls = 0

            def render(
                self, file_path, page_index, scale, rotation, native_cancel_token=None
            ):
                self.calls += 1

        renderer = NullRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        self.assertIsNone(cache.get_tinted_page("page.pdf", 0, 1.0, 0))
        self.assertIsNone(cache.get_tinted_page("page.pdf", 0, 1.0, 0))
        self.assertEqual(renderer.calls, 2)
        self.assertEqual(len(cache._tinted_cache), 0)
        self.assertEqual(len(cache._cache), 0)


@_fail_instead_of_hanging()
class PageCacheEvictionTests(unittest.TestCase):
    def new_cache(self, renderer, entries):
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        cache.MAX_ENTRIES = entries
        return cache

    def test_page_cache_hits_protect_an_entry_from_eviction(self):
        renderer = _RecordingPageRenderer(page_count=5)
        cache = self.new_cache(renderer, 2)
        first = cache.get_page("page.pdf", 0, 1.0, 0)
        second = cache.get_page("page.pdf", 1, 1.0, 0)
        self.assertIs(cache.get_page("page.pdf", 0, 1.0, 0), first)
        cache.get_page("page.pdf", 2, 1.0, 0)
        self.assertEqual(len(renderer.render_calls), 3)
        self.assertIs(cache.get_page("page.pdf", 0, 1.0, 0), first)
        self.assertEqual(len(renderer.render_calls), 3)
        self.assertIsNot(cache.get_page("page.pdf", 1, 1.0, 0), second)
        self.assertEqual(len(renderer.render_calls), 4)

    def test_frame_cache_hits_protect_an_entry_from_eviction(self):
        renderer = _FakeRenderer()
        cache = self.new_cache(renderer, 2)

        def frame(x):
            return cache.get_frame("page.pdf", 0, 1.0, x, 0.0, 30.0, 40.0, 0)

        first = frame(0.0)
        second = frame(100.0)
        self.assertIs(frame(0.0), first)
        frame(200.0)
        self.assertEqual(len(renderer.frame_calls), 3)
        self.assertIs(frame(0.0), first)
        self.assertIsNot(frame(100.0), second)
        self.assertEqual(len(renderer.frame_calls), 4)

    def test_tinted_cache_hits_protect_an_entry_from_eviction(self):
        renderer = _RecordingPageRenderer()
        cache = self.new_cache(renderer, 2)

        def tinted(color):
            return cache.get_tinted_page("page.pdf", 0, 1.0, 0, color)

        first = tinted((1, 2, 3))
        second = tinted((4, 5, 6))
        self.assertIs(tinted((1, 2, 3)), first)
        tinted((7, 8, 9))
        self.assertIs(tinted((1, 2, 3)), first)
        self.assertIsNot(tinted((4, 5, 6)), second)
        self.assertEqual(len(renderer.render_calls), 1)

    def test_composite_cache_evicts_the_least_recently_used_entry(self):
        cache = PageCache()
        renders = []

        def composite(name):
            def render():
                renders.append(name)
                return QImage(8, 8, QImage.Format.Format_ARGB32), True

            return cache.get_composite((name,), render, is_current=lambda: True)

        with patch.object(page_cache_module, "_COMPOSITE_CACHE_MAX_ENTRIES", 2):
            first = composite("a")
            second = composite("b")
            self.assertIs(composite("a"), first)
            composite("c")
            self.assertIs(composite("a"), first)
            self.assertIsNot(composite("b"), second)
        self.assertEqual(renders, ["a", "b", "c", "b"])

    def test_composites_that_are_not_cacheable_or_empty_are_never_stored(self):
        cache = PageCache()
        for label, result in {
            "not cacheable": (QImage(8, 8, QImage.Format.Format_ARGB32), False),
            "no image": (None, True),
            "null image": (QImage(), True),
        }.items():
            with self.subTest(label=label):
                calls = []

                def render(result=result, calls=calls):
                    calls.append(1)
                    return result

                for _attempt in range(2):
                    cache.get_composite((label,), render, is_current=lambda: True)
                self.assertEqual(len(calls), 2)
                self.assertEqual(len(cache._composite_cache), 0)

    def test_a_composite_cleared_while_rendering_is_returned_but_not_cached(self):
        cache = PageCache()
        image = QImage(8, 8, QImage.Format.Format_ARGB32)

        def render():
            cache.clear_composites()
            return image, True

        self.assertIs(
            cache.get_composite(("c",), render, is_current=lambda: True), image
        )
        self.assertEqual(len(cache._composite_cache), 0)
        self.assertEqual(cache._composite_in_flight, set())

    def start_composite_owner(self, cache):
        started = threading.Event()
        release = threading.Event()
        owned = QImage(8, 8, QImage.Format.Format_ARGB32)

        def slow():
            started.set()
            release.wait(timeout=5.0)
            return owned, True

        owner = threading.Thread(
            target=lambda: cache.get_composite(("c",), slow, is_current=lambda: True),
            daemon=True,
        )
        owner.start()
        self.assertTrue(started.wait(2.0))
        self.addCleanup(release.set)
        self.addCleanup(owner.join, 5.0)
        return owner, release, owned

    def test_identical_composite_requests_share_one_render(self):
        cache = PageCache()
        owner, release, owned = self.start_composite_owner(cache)
        results, renders = [], []
        waiter = threading.Thread(
            target=lambda: results.append(
                cache.get_composite(
                    ("c",),
                    lambda: (
                        renders.append(1)
                        or (QImage(4, 4, QImage.Format.Format_ARGB32), True)
                    ),
                    is_current=lambda: True,
                )
            ),
            daemon=True,
        )
        waiter.start()
        waiter.join(0.3)
        self.assertTrue(waiter.is_alive())
        release.set()
        waiter.join(5.0)
        owner.join(5.0)
        self.assertEqual(results, [owned])
        self.assertEqual(renders, [])
        self.assertEqual(cache._composite_in_flight, set())

    def test_a_composite_request_that_may_not_wait_renders_for_itself(self):
        cache = PageCache()
        owner, release, _owned = self.start_composite_owner(cache)
        own = QImage(4, 4, QImage.Format.Format_ARGB32)
        result = cache.get_composite(
            ("c",),
            lambda: (own, False),
            is_current=lambda: True,
            wait_for_in_flight=False,
        )
        self.assertIs(result, own)
        self.assertEqual(len(cache._composite_in_flight), 1)
        release.set()
        owner.join(5.0)
        self.assertEqual(cache._composite_in_flight, set())

    def test_a_waiting_composite_request_gives_up_when_cancelled_or_stale(self):
        for reason in ("cancelled", "stale"):
            with self.subTest(reason=reason):
                cache = PageCache()
                owner, release, _owned = self.start_composite_owner(cache)
                state = {"cancelled": False, "current": True}
                polled = threading.Event()
                results = []

                def is_current(*, polled=polled, state=state):
                    polled.set()
                    return state["current"]

                waiter = threading.Thread(
                    target=lambda *, cache=cache, results=results, state=state: (
                        results.append(
                            cache.get_composite(
                                ("c",),
                                lambda: (None, False),
                                cancelled_check=lambda *, state=state: state[
                                    "cancelled"
                                ],
                                is_current=is_current,
                            )
                        )
                    ),
                    daemon=True,
                )
                waiter.start()
                self.assertTrue(polled.wait(2.0))
                state["cancelled" if reason == "cancelled" else "current"] = (
                    reason == "cancelled"
                )
                waiter.join(2.0)
                self.assertFalse(waiter.is_alive())
                self.assertEqual(results, [None])
                release.set()
                owner.join(5.0)

    def test_stored_images_respect_the_single_image_and_total_byte_budgets(self):
        image = QImage(16, 16, QImage.Format.Format_ARGB32)
        size = image.sizeInBytes()
        cache = self.new_cache(None, 10)
        stored = OrderedDict()
        cache._store_cache_image(stored, "exact", image, 10 * size, size)
        self.assertEqual(list(stored), ["exact"])
        rejected = OrderedDict()
        cache._store_cache_image(rejected, "big", image, 10 * size, size - 1)
        self.assertEqual(len(rejected), 0)
        budget = OrderedDict()
        for key in ("a", "b", "c"):
            cache._store_cache_image(budget, key, image, int(size * 2.5), size)
        self.assertEqual(list(budget), ["b", "c"])
        cache.MAX_ENTRIES = 2
        entries = OrderedDict()
        for key in ("a", "b", "c"):
            cache._store_cache_image(entries, key, image, 100 * size, size)
        self.assertEqual(list(entries), ["b", "c"])
        self.assertEqual(PageCache._image_size_bytes(QImage()), 0)
        self.assertEqual(PageCache._image_size_bytes(image), size)

    def test_prefetch_admission_uses_the_matching_single_image_limit(self):
        with (
            patch.object(page_cache_module, "_PAGE_CACHE_MAX_SINGLE_IMAGE_BYTES", 400),
            patch.object(
                page_cache_module, "_TINTED_CACHE_MAX_SINGLE_IMAGE_BYTES", 399
            ),
        ):
            cache = PageCache()
            self.assertTrue(cache.can_accept_prefetch_render(10.0, 10.0, 1.0))
            self.assertFalse(
                cache.can_accept_prefetch_render(10.0, 10.0, 1.0, tinted=True)
            )
        with patch.object(page_cache_module, "_PAGE_CACHE_MAX_SINGLE_IMAGE_BYTES", 399):
            self.assertFalse(PageCache().can_accept_prefetch_render(10.0, 10.0, 1.0))

    def test_prefetch_admission_counts_the_bytes_already_cached(self):
        cached = QImage(16, 16, QImage.Format.Format_ARGB32)
        size = cached.sizeInBytes()
        cache = PageCache()
        cache._cache["held"] = cached
        for budget, expected in ((2 * size - 1, False), (2 * size, True)):
            with (
                self.subTest(budget=budget),
                patch.object(page_cache_module, "_PAGE_CACHE_MAX_BYTES", budget),
            ):
                self.assertEqual(
                    cache.can_accept_prefetch_render(16.0, 16.0, 1.0), expected
                )

    def test_a_page_count_is_kept_only_when_the_document_was_read(self):
        for opens, width, count, expected, asked in (
            ((True,), 100.0, 3, [3, 3], 1),
            ((True,), 100.0, 0, [0, 0], 1),
            ((True,), 100.0, 1, [1, 1], 1),
            ((True,), 0.0, 1, [1, 1], 1),
            ((False,), 100.0, 3, [None, None], 2),
            ((False, True), 100.0, 3, [None, 3], 2),
        ):
            with self.subTest(opens=opens, width=width, count=count):
                renderer = _UnsteadyRenderer(opens, width, count)
                cache = PageCache()
                cache._get_renderer = lambda renderer=renderer: renderer
                self.assertEqual(
                    [cache.get_page_count("page.pdf") for _ in expected], expected
                )
                self.assertEqual(renderer.count_calls, asked)

    def test_an_unknown_page_count_keeps_the_requested_page(self):
        renderer = _UnsteadyRenderer((False, True), 100.0, 3)
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        cache._file_signature = lambda _path: (1, 2)
        self.assertEqual(cache.get_page_size("page.pdf", 2), (2, 3))
        self.assertEqual(cache.get_page_info("page.pdf", 5), {"pdf_width": 0.0})
        self.assertEqual(renderer.count_calls, 1)
        self.assertEqual(cache.get_page_count("page.pdf"), 3)
        self.assertEqual(cache.get_page_size("page.pdf", 9), (2, 3))
        self.assertEqual(renderer.count_calls, 2)

    def test_a_damaged_pdf_past_page_one_is_opened_once_per_image_request(self):
        opens = []

        class DamagedRenderer:
            def open(self, path):
                opens.append(path)
                return False

            def close(self):
                pass

            def get_last_error(self):
                return "damaged"

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "damaged.pdf")
            Path(path).write_bytes(b"not a pdf")
            for page_index in (0, 3):
                renderer = PageRenderer()
                renderer._pdf_renderer = DamagedRenderer()
                cache = PageCache()
                cache._get_renderer = lambda renderer=renderer: renderer
                reads = {
                    "image": lambda cache=cache, page_index=page_index: cache.get_page(
                        path, page_index, 1.0, 0
                    ),
                    "frame": lambda cache=cache, page_index=page_index: cache.get_frame(
                        path, page_index, 1.0, 0.0, 0.0, 10.0, 10.0, 0
                    ),
                    "info": lambda cache=cache, page_index=page_index: (
                        cache.get_page_info(path, page_index)
                    ),
                    "size": lambda cache=cache, page_index=page_index: (
                        cache.get_page_size(path, page_index)
                    ),
                    "text": lambda cache=cache, page_index=page_index: (
                        cache.get_text_runs(path, page_index)
                    ),
                }
                with self.assertLogs(level="ERROR"):
                    for read in reads.values():
                        read()
                    for name, expected in (
                        ("image", 1),
                        ("frame", 1),
                        ("info", 0),
                        ("size", 0),
                        ("text", 0),
                    ):
                        with self.subTest(name, page_index=page_index):
                            opens.clear()
                            reads[name]()
                            self.assertEqual(len(opens), expected)

    def test_clear_also_drops_the_cached_page_counts(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        self.assertEqual(cache._get_page_count("page.pdf", None), 2)
        self.assertEqual(cache._get_page_count("page.pdf", None), 2)
        cache.clear()
        self.assertEqual(cache._get_page_count("page.pdf", None), 3)

    def test_empty_frames_and_pages_are_not_rendered_or_estimated(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        for width, height in ((0.0, 40.0), (30.0, 0.0), (-1.0, 40.0), (30.0, -1.0)):
            with self.subTest(width=width, height=height):
                self.assertIsNone(
                    cache.get_frame("page.pdf", 0, 2.0, 0.0, 0.0, width, height, 0)
                )
        self.assertEqual(renderer.frame_calls, [])
        self.assertEqual(PageCache.estimated_render_bytes(612.0, 0.0, 2.0), 0)
        self.assertEqual(PageCache.estimated_render_bytes(1e-7, 1e-7, 1.0), 4)

    def test_a_non_positive_pixel_cap_means_no_pixel_cap(self):
        for max_pixels in (None, 0, -5):
            with self.subTest(max_pixels=max_pixels):
                self.assertEqual(
                    PageCache.cacheable_render_scale(
                        3024.0, 2160.0, 3.0, max_pixels=max_pixels
                    ),
                    1.913,
                )


@_fail_instead_of_hanging()
class PageCacheShippedBudgetTests(unittest.TestCase):
    """The shipped cache limits, driven through the public lookups.
    Image sizes are faked (images stay 2x2) so no real 80 MiB buffers exist.
    """

    SHEET = 80 * 1024 * 1024
    SINGLE_LIMIT = 96 * 1024 * 1024

    def sized_cache(self, size):
        cache = PageCache()
        renderer = _FakeRenderer()
        renderer.render = lambda *_args, **_kwargs: QImage(
            2, 2, QImage.Format.Format_ARGB32
        )
        cache._get_renderer = lambda: renderer
        cache._image_size_bytes = lambda _image: size
        return cache, renderer

    def test_frame_cache_keeps_eight_plan_sheets(self):
        cache, _renderer = self.sized_cache(self.SHEET)
        for index in range(9):
            cache.get_frame(f"f{index}.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
        self.assertEqual(
            [key.file_path for key in cache._frame_cache],
            [f"f{index}.pdf" for index in range(1, 9)],
        )

    def test_tinted_cache_keeps_eight_plan_sheets(self):
        cache, _renderer = self.sized_cache(self.SHEET)
        for index in range(9):
            cache.get_tinted_page(f"t{index}.pdf", 0, 1.0, 0, (1, 2, 3))
        self.assertEqual(
            [key.file_path for key in cache._tinted_cache],
            [f"t{index}.pdf" for index in range(1, 9)],
        )

    def test_composite_cache_keeps_eight_plan_sheets_or_ten_small_ones(self):
        for size, expected in ((self.SHEET, 8), (1024 * 1024, 10)):
            with self.subTest(size=size):
                cache, _renderer = self.sized_cache(size)
                for index in range(11):
                    cache.get_composite(
                        (index,),
                        lambda: (QImage(2, 2, QImage.Format.Format_ARGB32), True),
                        is_current=lambda: True,
                    )
                self.assertEqual(
                    list(cache._composite_cache),
                    [(index,) for index in range(11 - expected, 11)],
                )

    def test_every_image_cache_accepts_up_to_ninety_six_mebibytes_per_image(self):
        for extra, expected in ((0, 1), (1, 0)):
            with self.subTest(extra=extra):
                cache, _renderer = self.sized_cache(self.SINGLE_LIMIT + extra)
                cache.get_page("p.pdf", 0, 1.0, 0)
                cache.get_frame("p.pdf", 0, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
                cache.get_tinted_page("p.pdf", 0, 1.0, 0, (1, 2, 3))
                cache.get_composite(
                    ("c",),
                    lambda: (QImage(2, 2, QImage.Format.Format_ARGB32), True),
                    is_current=lambda: True,
                )
                self.assertEqual(
                    [
                        len(cache._cache),
                        len(cache._frame_cache),
                        len(cache._tinted_cache),
                        len(cache._composite_cache),
                    ],
                    [expected] * 4,
                )

    def test_documented_limits_are_exposed_unchanged(self):
        self.assertEqual(PageCache.MAX_ENTRIES, 20)
        self.assertEqual(PageCache.MAX_METADATA_ENTRIES, 512)
        self.assertEqual(PageCache.BASE_RASTER_MAX_PIXELS, 20_000_000)
        self.assertEqual(PageCache.REPRESENTATIVE_PLAN_SHEET_BYTES, 80 * 1024 * 1024)
        self.assertEqual(PageCache.PAGE_CACHE_MAX_SINGLE_IMAGE_BYTES, 96 * 1024 * 1024)

    def test_metadata_caches_hold_exactly_the_documented_entries(self):
        cache, _renderer = self.sized_cache(1)
        renderer = _FakeRenderer()
        cache._get_renderer = lambda: renderer
        for index in range(513):
            cache.get_page_size(f"s{index}.pdf", 0)
        paths = [key[0] for key in cache._page_size_cache]
        self.assertEqual((len(paths), paths[0]), (512, "s1.pdf"))

    def test_storing_an_existing_key_again_makes_it_the_most_recent(self):
        cache, _renderer = self.sized_cache(1)
        image = QImage(2, 2, QImage.Format.Format_ARGB32)
        images = OrderedDict()
        cache._store_cache_image(images, "a", image, 100, 100)
        cache._store_cache_image(images, "b", image, 100, 100)
        cache._store_cache_image(images, "a", image, 100, 100)
        self.assertEqual(list(images), ["b", "a"])
        metadata = OrderedDict()
        cache._store_lru(metadata, "a", 1)
        cache._store_lru(metadata, "b", 2)
        cache._store_lru(metadata, "a", 3)
        self.assertEqual(list(metadata.items()), [("b", 2), ("a", 3)])

    def test_a_pixel_cap_of_one_pixel_forces_the_scale_floor(self):
        self.assertEqual(
            PageCache.cacheable_render_scale(612.0, 792.0, 3.0, max_pixels=1),
            CONSTRAINED_RENDER_SCALE_FLOOR,
        )

    def test_base_scale_uses_the_tinted_limit_only_when_asked_to(self):
        with patch.object(
            page_cache_module, "_TINTED_CACHE_MAX_SINGLE_IMAGE_BYTES", 1024 * 1024
        ):
            plain = PageCache.cacheable_base_render_scale(612.0, 792.0, 1.5)
            default_scale = PageCache.cacheable_base_render_scale(612.0, 792.0, 1.5)
            tinted = PageCache.cacheable_base_render_scale(
                612.0, 792.0, 1.5, tinted=True
            )
        self.assertEqual(plain, 1.5)
        self.assertEqual(default_scale, 1.5)
        self.assertLess(tinted, 1.0)

    def test_metadata_lookups_default_to_the_first_page(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        cache.get_page_size("doc.pdf")
        cache.get_text_runs("doc.pdf")
        cache.get_page_info("doc.pdf")
        self.assertEqual(renderer.page_size_calls, [("doc.pdf", 0)])
        self.assertEqual(renderer.text_run_calls, [("doc.pdf", 0)])
        self.assertEqual(renderer.page_info_calls, [("doc.pdf", 0)])

    def test_tinted_lookups_default_to_the_red_tint_and_to_waiting(self):
        renderer = _BlockingPageRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        results = []
        first = threading.Thread(
            target=lambda: results.append(cache.get_page("p.pdf", 0, 1.0, 0))
        )
        first.start()
        self.assertTrue(renderer.first_render_started.wait(timeout=2.0))
        second = threading.Thread(
            target=lambda: results.append(cache.get_tinted_page("p.pdf", 0, 1.0, 0))
        )
        second.start()
        # The tinted lookup waits for the base render already in flight.
        second.join(timeout=0.3)
        self.assertTrue(second.is_alive())
        renderer.release_first_render.set()
        first.join(timeout=2.0)
        second.join(timeout=2.0)
        self.assertEqual(len(renderer.calls), 1)
        self.assertEqual(len(results), 2)
        (tinted_key,) = list(cache._tinted_cache)
        self.assertEqual(
            (tinted_key.tint_r, tinted_key.tint_g, tinted_key.tint_b), (255, 80, 80)
        )

    def test_each_thread_gets_its_own_registered_native_renderer(self):
        created = []

        class FakePageRenderer:
            def __init__(self):
                created.append(self)

            def close(self):
                pass

        cache = PageCache()
        with patch.object(page_cache_module, "PageRenderer", FakePageRenderer):
            first = cache._get_renderer()
            self.assertIs(cache._get_renderer(), first)
            other = []
            thread = threading.Thread(
                target=lambda: other.append(cache._get_renderer())
            )
            thread.start()
            thread.join(timeout=2.0)
        self.assertIsNot(other[0], first)
        self.assertEqual(created, [first, other[0]])
        self.assertEqual(cache._renderers, [first, other[0]])


@_fail_instead_of_hanging()
class PageCacheLimitTests(unittest.TestCase):
    def test_a_document_without_pages_is_rendered_at_page_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "empty.pdf")
            Path(path).write_bytes(b"%PDF-1.4")
            renderer = _RecordingPageRenderer(page_count=0)
            cache = PageCache()
            cache._get_renderer = lambda: renderer
            cache.get_page(path, 5, 1.0, 0)
            self.assertEqual(renderer.render_calls[0][1], 0)
            invalidate_source_files([path])

    def test_tinted_renders_are_scaled_to_the_tinted_single_image_limit(self):
        with patch.object(
            page_cache_module, "_TINTED_CACHE_MAX_SINGLE_IMAGE_BYTES", 24 * 1024 * 1024
        ):
            tinted = PageCache.cacheable_render_scale(3024.0, 2160.0, 3.0, tinted=True)
            plain = PageCache.cacheable_render_scale(3024.0, 2160.0, 3.0)
        self.assertEqual(plain, 1.913)
        self.assertLess(tinted, plain)
        self.assertEqual(tinted, 0.956)

    def test_a_frame_smaller_than_a_point_is_still_rendered(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        self.assertIsNotNone(cache.get_frame("page.pdf", 0, 4.0, 0.0, 0.0, 0.5, 0.5, 0))
        self.assertEqual(len(renderer.frame_calls), 1)


class _BlockingFrameRenderer:
    def __init__(self):
        self.calls = []
        self.started = threading.Event()
        self.release = threading.Event()

    def get_page_count(self, file_path):
        return 1

    def render_frame(self, *arguments, native_cancel_token=None):
        self.calls.append(arguments)
        if len(self.calls) == 1:
            self.started.set()
            self.release.wait(timeout=5.0)
        return QImage(16, 16, QImage.Format.Format_ARGB32)


@_fail_instead_of_hanging()
class PageCacheConcurrencyTests(unittest.TestCase):
    def start_frame_owner(self):
        renderer = _BlockingFrameRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        results = []
        owner = threading.Thread(
            target=lambda: results.append(
                cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 30.0, 40.0, 0)
            ),
            daemon=True,
        )
        owner.start()
        self.assertTrue(renderer.started.wait(2.0))
        self.addCleanup(renderer.release.set)
        self.addCleanup(owner.join, 5.0)
        return cache, renderer, owner, results

    def test_identical_frame_requests_share_one_render(self):
        cache, renderer, owner, owner_results = self.start_frame_owner()
        waiter_results = []
        waiter = threading.Thread(
            target=lambda: waiter_results.append(
                cache.get_frame("page.pdf", 0, 1.0, 0.0, 0.0, 30.0, 40.0, 0)
            ),
            daemon=True,
        )
        waiter.start()
        waiter.join(0.3)
        self.assertTrue(waiter.is_alive())
        renderer.release.set()
        waiter.join(5.0)
        owner.join(5.0)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(renderer.calls), 1)
        self.assertIs(waiter_results[0], owner_results[0])
        self.assertEqual(cache._frame_in_flight, set())

    def test_a_frame_request_that_may_not_wait_renders_without_taking_the_claim(self):
        cache, renderer, owner, owner_results = self.start_frame_owner()
        own = cache.get_frame(
            "page.pdf", 0, 1.0, 0.0, 0.0, 30.0, 40.0, 0, wait_for_in_flight=False
        )
        self.assertEqual(len(renderer.calls), 2)
        self.assertEqual(len(cache._frame_in_flight), 1)
        renderer.release.set()
        owner.join(5.0)
        self.assertEqual(cache._frame_in_flight, set())
        self.assertIsNot(own, owner_results[0])

    def test_a_composite_nobody_wants_any_more_is_neither_returned_nor_cached(self):
        for reason in ("cancelled", "stale"):
            with self.subTest(reason=reason):
                cache = PageCache()
                state = {"cancelled": False, "current": True}

                def render(*, reason=reason, state=state):
                    if reason == "cancelled":
                        state["cancelled"] = True
                    else:
                        state["current"] = False
                    return QImage(8, 8, QImage.Format.Format_ARGB32), True

                result = cache.get_composite(
                    ("c",),
                    render,
                    cancelled_check=lambda *, state=state: state["cancelled"],
                    is_current=lambda *, state=state: state["current"],
                )
                self.assertIsNone(result)
                self.assertEqual(len(cache._composite_cache), 0)
                self.assertEqual(cache._composite_in_flight, set())

    def test_a_composite_waiter_does_not_wait_for_a_cleared_generation(self):
        cache = PageCache()
        started = threading.Event()
        release = threading.Event()

        def slow():
            started.set()
            release.wait(timeout=5.0)
            return QImage(8, 8, QImage.Format.Format_ARGB32), True

        owner = threading.Thread(
            target=lambda: cache.get_composite(("c",), slow, is_current=lambda: True),
            daemon=True,
        )
        owner.start()
        self.assertTrue(started.wait(2.0))
        self.addCleanup(release.set)
        self.addCleanup(owner.join, 5.0)
        own = QImage(4, 4, QImage.Format.Format_ARGB32)
        polled = threading.Event()
        results = []

        def is_current():
            polled.set()
            return True

        waiter = threading.Thread(
            target=lambda: results.append(
                cache.get_composite(("c",), lambda: (own, True), is_current=is_current)
            ),
            daemon=True,
        )
        waiter.start()
        self.assertTrue(polled.wait(2.0))
        cache.clear_composites()
        waiter.join(2.0)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(results, [own])

    def test_page_count_cache_is_a_bounded_lru_that_refreshes_on_hits(self):
        renderer = _FakeRenderer()
        cache = PageCache()
        cache.MAX_METADATA_ENTRIES = 2
        cache._get_renderer = lambda: renderer

        def count(name):
            return cache._get_page_count(name, None)

        self.assertEqual([count(name) for name in ("a", "b", "a", "c")], [2, 3, 2, 4])
        self.assertEqual(count("a"), 2)
        self.assertEqual(count("b"), 5)
        self.assertEqual(renderer.page_count_calls, ["a", "b", "c", "b"])


@_fail_instead_of_hanging()
class PageCacheInterleavedStoreTests(unittest.TestCase):
    """A waiter that wakes after another entry was stored keeps its key most recent."""

    @staticmethod
    def interleave_after_store(cache, table_name):
        real_store = cache._store_cache_image

        def store_then_interleave(table, key, image, *arguments):
            real_store(table, key, image, *arguments)
            if table is getattr(cache, table_name) and "interleaved" not in table:
                table["interleaved"] = QImage(2, 2, QImage.Format.Format_ARGB32)

        cache._store_cache_image = store_then_interleave

    def test_a_page_waiter_moves_the_key_it_waited_for_to_the_most_recent_position(
        self,
    ):
        renderer = _BlockingPageRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        self.interleave_after_store(cache, "_cache")
        owner = threading.Thread(
            target=lambda: cache.get_page("p.pdf", 0, 1.0, 0), daemon=True
        )
        owner.start()
        self.assertTrue(renderer.first_render_started.wait(timeout=2.0))
        results = []
        waiter = threading.Thread(
            target=lambda: results.append(cache.get_page("p.pdf", 0, 1.0, 0)),
            daemon=True,
        )
        waiter.start()
        waiter.join(0.3)
        self.assertTrue(waiter.is_alive())
        renderer.release_first_render.set()
        owner.join(5.0)
        waiter.join(5.0)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(renderer.calls), 1)
        keys = list(cache._cache)
        self.assertEqual(keys[-1].file_path, "p.pdf")
        self.assertEqual(keys[0], "interleaved")

    def test_a_frame_waiter_moves_the_key_it_waited_for_to_the_most_recent_position(
        self,
    ):
        renderer = _BlockingFrameRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        self.interleave_after_store(cache, "_frame_cache")
        owner = threading.Thread(
            target=lambda: cache.get_frame("p.pdf", 0, 1.0, 0.0, 0.0, 30.0, 40.0, 0),
            daemon=True,
        )
        owner.start()
        self.assertTrue(renderer.started.wait(timeout=2.0))
        results = []
        waiter = threading.Thread(
            target=lambda: results.append(
                cache.get_frame("p.pdf", 0, 1.0, 0.0, 0.0, 30.0, 40.0, 0)
            ),
            daemon=True,
        )
        waiter.start()
        waiter.join(0.3)
        self.assertTrue(waiter.is_alive())
        renderer.release.set()
        owner.join(5.0)
        waiter.join(5.0)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(len(renderer.calls), 1)
        keys = list(cache._frame_cache)
        self.assertEqual(keys[-1].file_path, "p.pdf")
        self.assertEqual(keys[0], "interleaved")


@_fail_instead_of_hanging()
class PageCachePreferenceTests(unittest.TestCase):
    def test_page_cache_keeps_low_and_high_resolution_scales_separate(self):
        class FakeRenderer:
            def __init__(self):
                self.calls = []

            def render(
                self, file_path, page_index, scale, rotation, native_cancel_token=None
            ):
                self.calls.append((file_path, page_index, scale, rotation))
                return QtGui.QImage(
                    int(scale * 10),
                    int(scale * 10),
                    QtGui.QImage.Format.Format_ARGB32,
                )

        renderer = FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        low = cache.get_page("page.pdf", 0, 1.0, 0)
        high = cache.get_page("page.pdf", 0, 2.0, 0)
        low_again = cache.get_page("page.pdf", 0, 1.0, 0)
        self.assertIs(low, low_again)
        self.assertIsNot(low, high)
        self.assertEqual(
            renderer.calls,
            [
                ("page.pdf", 0, 1.0, 0),
                ("page.pdf", 0, 2.0, 0),
            ],
        )

    def test_page_cache_key_changes_when_same_path_file_content_changes(self):
        class FakeRenderer:
            def __init__(self):
                self.calls = []

            def render(
                self, file_path, page_index, scale, rotation, native_cancel_token=None
            ):
                self.calls.append((file_path, page_index, scale, rotation))
                return QtGui.QImage(
                    len(self.calls),
                    1,
                    QtGui.QImage.Format.Format_ARGB32,
                )

        renderer = FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "signature.pdf"
            path.write_bytes(b"first")
            first = cache.get_page(str(path), 0, 1.0, 0)
            first_again = cache.get_page(str(path), 0, 1.0, 0)
            path.write_bytes(b"second-version")
            second = cache.get_page(str(path), 0, 1.0, 0)
        self.assertIs(first, first_again)
        self.assertIsNot(first, second)
        self.assertEqual(len(renderer.calls), 2)

    def test_explicit_source_revision_invalidates_cache_for_unchanged_file_stat(self):
        class FakeRenderer:
            def __init__(self):
                self.calls = 0

            def render(
                self, file_path, page_index, scale, rotation, native_cancel_token=None
            ):
                self.calls += 1
                return QtGui.QImage(2, 2, QtGui.QImage.Format.Format_ARGB32)

        renderer = FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "revision.pdf"
            path.write_bytes(b"same-size-bytes")
            stat_before = path.stat()
            signature_before = cache.file_signature(str(path))
            first = cache.get_page(str(path), 0, 1.0, 0)
            self.assertIs(cache.get_page(str(path), 0, 1.0, 0), first)
            invalidate_source_files([str(path)])
            stat_after = path.stat()
            signature_after = cache.file_signature(str(path))
            second = cache.get_page(str(path), 0, 1.0, 0)
            # Same mtime and size: only the explicit revision differs.
            self.assertEqual(
                (stat_before.st_mtime_ns, stat_before.st_size),
                (stat_after.st_mtime_ns, stat_after.st_size),
            )
            self.assertEqual(signature_before[:2], signature_after[:2])
            self.assertNotEqual(signature_before[2], signature_after[2])
            self.assertIsNot(first, second)
            self.assertIs(cache.get_page(str(path), 0, 1.0, 0), second)
        self.assertEqual(renderer.calls, 2)

    def test_page_cache_quantizes_scale_before_full_and_frame_renders(self):
        class FakeRenderer:
            def __init__(self):
                self.calls = []

            def render(
                self, file_path, page_index, scale, rotation, native_cancel_token=None
            ):
                self.calls.append(("page", scale))
                return QtGui.QImage(10, 10, QtGui.QImage.Format.Format_ARGB32)

            def render_frame(
                self,
                file_path,
                page_index,
                scale,
                frame_x_pts,
                frame_y_pts,
                frame_w_pts,
                frame_h_pts,
                rotation,
                native_cancel_token=None,
            ):
                self.calls.append(
                    (
                        "frame",
                        scale,
                        frame_x_pts,
                        frame_y_pts,
                        frame_w_pts,
                        frame_h_pts,
                    )
                )
                return QtGui.QImage(3, 4, QtGui.QImage.Format.Format_ARGB32)

        renderer = FakeRenderer()
        cache = PageCache()
        cache._get_renderer = lambda: renderer
        cache.get_page("page.pdf", 0, 1.23456, 0)
        cache.get_frame("page.pdf", 0, 1.23456, 1.0, 2.0, 3.0, 4.0, 0)
        self.assertEqual(
            renderer.calls,
            [
                ("page", 1.235),
                ("frame", 1.235, 1.0, 2.0, 3.0, 4.0),
            ],
        )


class PageCacheInaccessibleSourceTests(unittest.TestCase):
    """Plan page loading asks PageLoadStrategyService for the PDF size through
    PageCache (2026-11-20: WinError 1326 escaped page_renderer.get_page_size).
    During an outage the stored page size is used, the probe warns once, and the
    real size is read again once the share answers."""

    PROBE_LOGGER = "ost_visualizer.domain.utils.path_probe"

    def test_plan_page_size_falls_back_during_an_outage_and_recovers(self):
        path_probe = importlib.import_module("ost_visualizer.domain.utils.path_probe")

        path_probe._inaccessible_reasons.clear()
        self.addCleanup(path_probe._inaccessible_reasons.clear)
        with tempfile.TemporaryDirectory() as folder:
            pdf = str(Path(folder) / "S-100.pdf")
            _write_colored_corner_pdf(Path(pdf))
            page = Page(
                uid="p1",
                name="S-100",
                image_path=pdf,
                width_pts=3024.0,
                height_pts=2160.0,
            )
            for winerror in (1326, 53, 5):
                with self.subTest(winerror=winerror):
                    path_probe._inaccessible_reasons.clear()
                    cache = PageCache()
                    service = PageLoadStrategyService(cache)
                    with (
                        patch.object(
                            path_probe,
                            "_stat_file",
                            side_effect=OSError(None, "Windows error", pdf, winerror),
                        ),
                        patch.object(
                            page_cache_module,
                            "source_file_signature",
                            return_value=None,
                        ),
                        self.assertLogs(self.PROBE_LOGGER, "WARNING") as logs,
                    ):
                        strategy = service.determine_load_strategy(page)
                        repeated = service.determine_load_strategy(page)
                    self.assertEqual(len(logs.records), 1)
                    for result in (strategy, repeated):
                        self.assertEqual(
                            (result.pdf_width_pts, result.pdf_height_pts),
                            (3024.0, 2160.0),
                        )
                        self.assertTrue(result.load_main)
                        self.assertTrue(result.needs_async_loading)
                    try:
                        recovered = service.determine_load_strategy(page)
                    finally:
                        cache.clear()
                    self.assertEqual(
                        (recovered.pdf_width_pts, recovered.pdf_height_pts),
                        (200.0, 100.0),
                    )
