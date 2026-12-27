import math
import os
import threading
import unittest
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6 import QtGui
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter

from ost_visualizer.application.render_quality import (
    INTERACTIVE_PDF_RENDER_SCALE,
    RASTER_NATIVE_RENDER_SCALE,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from ost_visualizer.presentation.visualization.pdf.services import (
    composite_renderer as composite_module,
)
from ost_visualizer.presentation.visualization.pdf.services.composite_renderer import (
    CompositeRenderer,
)
from ost_visualizer.presentation.visualization.utils.image_effects import tint_image
from tests.integration.geometry.overlay_calibration_support import (
    CALIBRATED_64_RECT as _overlay_calibration_support_CALIBRATED_64_RECT,
    _page as _overlay_calibration_support__page,
)
from tests.presentation.components.plan_view.frame_cache_support import (
    FakeCompositeFramePageCache as _preferences_support_FakeCompositeFramePageCache,
    FakeDenseMarkerOverlayMovementPageCache as _preferences_support_FakeDenseMarkerOverlayMovementPageCache,
    FakeOverlayMovementPageCache as _preferences_support_FakeOverlayMovementPageCache,
    FakeShiftedSourceMarkerTifPageCache as _preferences_support_FakeShiftedSourceMarkerTifPageCache,
)
from tests.presentation.components.plan_view.visible_frame_support import (
    _first_blue_column as _preferences_support__first_blue_column,
)
from tests.presentation.dialogs.options.preference_support import (
    _app as _preferences_support__app,
)

_CANCELLED_ON_CHECK = 2
_FULL_CHANNEL = 255
_CANVAS_MARGIN = 4
_CANVAS_INNER_LIMIT = 211


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _draw_failed() -> RuntimeError:
    return RuntimeError("draw failed")


def _frame_composition_was_not_released() -> AssertionError:
    return AssertionError("Frame composition was not released")


def _composition_was_not_released() -> AssertionError:
    return AssertionError("Composition was not released")


def _image(width=20, height=20):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(255, 255, 255))
    return image


def _page(**overrides):
    values = {
        "uid": "page-1",
        "name": "Page 1",
        "image_path": "base.pdf",
        "overlay_image_path": "overlay.pdf",
        "width_pts": 100.0,
        "height_pts": 100.0,
        "scale_factor1": 0.1875,
        "scale_factor2": 12.0,
        "overlay_rect": (0.0, 0.0, 100.0 / 72.0 * 64.0, 100.0 / 72.0 * 64.0),
    }
    values.update(overrides)
    return Page(**values)


class _FramePageCache(PageCache):
    def file_signature(self, _file_path):
        return None

    def get_tinted_page(self, *_args, **_kwargs):
        return _image()

    def get_frame(self, *_args, **_kwargs):
        return _image()

    def get_page_size(self, _file_path, _page_index):
        return 100.0, 100.0


class _SignaturePageCache(_FramePageCache):
    def __init__(self):
        super().__init__()
        self.signatures = {
            "base.pdf": (1, 100),
            "overlay.pdf": (1, 200),
        }
        self.tinted_calls = 0

    def file_signature(self, file_path):
        return self.signatures.get(file_path)

    def get_tinted_page(self, *_args, **_kwargs):
        self.tinted_calls += 1
        return _image()


class _RasterOverlayPageCache(_SignaturePageCache):
    def __init__(self):
        super().__init__()
        self.signatures["overlay.tif"] = (1, 300)

    def get_page(self, *_args, **_kwargs):
        return _image(200, 200)


class _BlockingContainsDict(OrderedDict):
    def __init__(self, entered, release):
        super().__init__()
        self._entered = entered
        self._release = release

    def __contains__(self, key):
        present = super().__contains__(key)
        self._entered.set()
        self._release.wait(timeout=2.0)
        return present


class _ExplodingPainter:
    RenderHint = QPainter.RenderHint
    last_instance = None

    def __init__(self, _target):
        self.ended = False
        type(self).last_instance = self

    def setRenderHint(self, *_args):
        pass

    def save(self):
        pass

    def restore(self):
        pass

    def setTransform(self, *_args):
        pass

    def drawImage(self, *_args):
        raise _draw_failed()

    def end(self):
        self.ended = True


class CompositeRendererTests(unittest.TestCase):
    def test_matching_pdf_frames_reuse_composition_after_consumer_reopen(self):
        cache = _SignaturePageCache()
        first, second = CompositeRenderer(cache), CompositeRenderer(cache)
        args = (_page(), 1.0, 0.0, 0.0, 100.0, 100.0, 0)
        with patch.object(
            CompositeRenderer,
            "_draw_overlay_pdf_frame",
            autospec=True,
            side_effect=CompositeRenderer._draw_overlay_pdf_frame,
        ) as draw:
            image = first.render_composite_frame(*args)
            self.assertIsNotNone(image)
            self.assertEqual(second.render_composite_frame(*args), image)
            self.assertIs(CompositeRenderer(cache).render_composite_frame(*args), image)
            self.assertEqual(draw.call_count, 1)

    def test_pdf_frame_key_separates_viewport_resolution_and_composition_inputs(self):

        cache = _SignaturePageCache()
        renderer = CompositeRenderer(cache)
        page = _page()

        def render(
            page=page, scale=1.0, x=0.0, y=0.0, width=100.0, height=100.0, rotation=0
        ):
            return renderer.render_composite_frame(
                page, scale, x, y, width, height, rotation
            )

        image = render()
        self.assertIsNotNone(image)
        for arguments in (
            {"scale": 2.0},
            {"x": 10.0},
            {"y": 10.0},
            {"width": 50.0},
            {"height": 50.0},
            {"rotation": 90},
        ):
            with self.subTest(arguments=arguments):
                self.assertIsNot(render(**arguments), image)
        for changes in (
            {"overlay_rect": (10.0, 10.0, 30.0, 30.0)},
            {"overlay_rotation": 0.2},
            {"deskew_rotation_overlay": 0.2},
            {"scale_factor2": 24.0},
            {"width_pts": 200.0},
            {"height_pts": 200.0},
        ):
            with self.subTest(changes=changes):
                self.assertIsNot(render(page=replace(page, **changes)), image)
        # Reopen onto a cached current state; downstream effects do not own the base frame.
        image = render()
        self.assertIs(
            render(page=replace(page, invert=True, bitonal=True, name="Renamed")), image
        )
        cache.clear_composites()
        self.assertIsNot(render(), image)

    def test_pdf_frame_cache_rejects_obsolete_source_and_incomplete_overlay(self):
        cache = _SignaturePageCache()
        first, second = CompositeRenderer(cache), CompositeRenderer(cache)
        args = (_page(), 1.0, 0.0, 0.0, 100.0, 100.0, 0)
        entered, release = threading.Event(), threading.Event()
        results = []
        original = first._draw_overlay_pdf_frame

        def blocked(*values, **options):
            entered.set()
            if not release.wait(2):
                raise _frame_composition_was_not_released()
            return original(*values, **options)

        with patch.object(first, "_draw_overlay_pdf_frame", side_effect=blocked):
            thread = threading.Thread(
                target=lambda: results.append(first.render_composite_frame(*args))
            )
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                cache.signatures["overlay.pdf"] = (2, 200)
                accepted = second.render_composite_frame(*args)
            finally:
                release.set()
                thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [None])
        self.assertIs(second.render_composite_frame(*args), accepted)
        cache.clear_composites()
        original_get = cache.get_frame
        with patch.object(
            cache,
            "get_frame",
            side_effect=lambda path, *values, **kwargs: (
                None if path == "overlay.pdf" else original_get(path, *values, **kwargs)
            ),
        ):
            fallback = first.render_composite_frame(*args)
        self.assertIsNotNone(fallback)
        self.assertEqual(len(cache._composite_cache), 0)
        with patch.object(
            second, "_draw_overlay_pdf_frame", wraps=second._draw_overlay_pdf_frame
        ) as draw:
            recovered = second.render_composite_frame(*args)
            self.assertIsNotNone(recovered)
            self.assertEqual(draw.call_count, 1)

    def test_pdf_frame_matching_concurrent_consumers_share_work(self):
        cache = _SignaturePageCache()
        first, second = CompositeRenderer(cache), CompositeRenderer(cache)
        args = (_page(), 1.0, 0.0, 0.0, 100.0, 100.0, 0)
        entered, waiting, release = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        results = []
        original = CompositeRenderer._draw_overlay_pdf_frame
        original_wait = cache._in_flight_condition.wait

        def blocked(*values, **options):
            entered.set()
            if not release.wait(2):
                raise _frame_composition_was_not_released()
            return original(*values, **options)

        def wait(*values, **kwargs):
            waiting.set()
            return original_wait(*values, **kwargs)

        with (
            patch.object(
                CompositeRenderer,
                "_draw_overlay_pdf_frame",
                autospec=True,
                side_effect=blocked,
            ) as draw,
            patch.object(cache._in_flight_condition, "wait", side_effect=wait),
        ):
            threads = [
                threading.Thread(
                    target=lambda renderer=renderer: results.append(
                        renderer.render_composite_frame(*args)
                    )
                )
                for renderer in (first, second)
            ]
            threads[0].start()
            try:
                self.assertTrue(entered.wait(1))
                threads[1].start()
                self.assertTrue(waiting.wait(1))
            finally:
                release.set()
                for thread in threads:
                    if thread.ident is not None:
                        thread.join(2)
            self.assertEqual(draw.call_count, 1)
        self.assertEqual(len(results), 2)
        self.assertIs(results[0], results[1])

    def test_overlay_canvas_key_covers_placement_resolution_and_tint(self):

        renderer = CompositeRenderer(_SignaturePageCache())
        page = _page()
        tint = (80, 80, 255)
        image = renderer.render_overlay_only(page, 1.0, tint_rgb=tint)
        self.assertIsNotNone(image)
        for changes in (
            {"name": "Renamed"},
            {"invert": True},
            {"bitonal": True},
            {"image_path": "unrelated-original.pdf"},
        ):
            self.assertIs(
                renderer.render_overlay_only(
                    replace(page, **changes), 1.0, tint_rgb=tint
                ),
                image,
            )
        for changes in (
            {"width_pts": 200.0},
            {"height_pts": 200.0},
            {"overlay_rotation": 0.2},
            {"deskew_rotation_overlay": 0.3},
            {"overlay_rect": (1, 2, 20, 30)},
            {"scale_factor2": 24.0},
        ):
            with self.subTest(changes=changes):
                self.assertIsNot(
                    renderer.render_overlay_only(
                        replace(page, **changes), 1.0, tint_rgb=tint
                    ),
                    image,
                )
        self.assertIsNot(renderer.render_overlay_only(page, 2.0, tint_rgb=tint), image)
        self.assertIsNot(
            renderer.render_overlay_only(page, 1.0, tint_rgb=(255, 80, 80)), image
        )

    def test_overlay_canvas_pending_source_revision_cannot_repopulate_cache(self):
        cache = _SignaturePageCache()
        old, current = CompositeRenderer(cache), CompositeRenderer(cache)
        entered, release = threading.Event(), threading.Event()
        results = []
        original = old._draw_overlay_image

        def blocked(*args):
            entered.set()
            if not release.wait(2):
                raise _composition_was_not_released()
            return original(*args)

        with patch.object(old, "_draw_overlay_image", side_effect=blocked):
            thread = threading.Thread(
                target=lambda: results.append(
                    old.render_overlay_only(_page(), 1.0, tint_rgb=(80, 80, 255))
                )
            )
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                cache.signatures["overlay.pdf"] = (2, 200)
                accepted = current.render_overlay_only(
                    _page(), 1.0, tint_rgb=(80, 80, 255)
                )
            finally:
                release.set()
                thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [None])
        self.assertIs(
            current.render_overlay_only(_page(), 1.0, tint_rgb=(80, 80, 255)), accepted
        )
        self.assertEqual(len(cache._composite_cache), 1)

    def test_matching_renderers_share_one_in_flight_composition(self):
        self._assert_in_flight_composition(cancel_owner=False)

    def test_cancelled_producer_does_not_cancel_other_consumers(self):
        self._assert_in_flight_composition(cancel_owner=True)

    def test_cache_clear_does_not_cancel_a_waiting_consumer(self):
        self._assert_in_flight_composition(cancel_owner=False, clear_cache=True)

    def _assert_in_flight_composition(self, *, cancel_owner, clear_cache=False):
        cache = _SignaturePageCache()
        first, second = CompositeRenderer(cache), CompositeRenderer(cache)
        entered, release, waiting = (threading.Event() for _ in range(3))
        results = []
        cancelled = threading.Event()
        original = CompositeRenderer._composite_images
        wait = cache._in_flight_condition.wait

        def compose(*args):
            entered.set()
            if not release.wait(2):
                raise _composition_was_not_released()
            return original(*args)

        def wait_for_owner(*args, **kwargs):
            waiting.set()
            return wait(*args, **kwargs)

        with (
            patch.object(
                CompositeRenderer,
                "_composite_images",
                autospec=True,
                side_effect=compose,
            ) as calls,
            patch.object(
                cache._in_flight_condition, "wait", side_effect=wait_for_owner
            ),
        ):
            threads = [
                threading.Thread(
                    target=lambda renderer=renderer: results.append(
                        renderer.render_composite(
                            _page(),
                            None,
                            1.0,
                            0,
                            cancelled_check=(
                                cancelled.is_set if renderer is first else None
                            ),
                        )
                    )
                )
                for renderer in (first, second)
            ]
            threads[0].start()
            self.assertTrue(entered.wait(1))
            threads[1].start()
            try:
                self.assertTrue(waiting.wait(1))
                if cancel_owner:
                    cancelled.set()
                if clear_cache:
                    cache.clear_composites()
            finally:
                release.set()
                for thread in threads:
                    thread.join(2)
            self.assertEqual(calls.call_count, 2 if cancel_owner or clear_cache else 1)
        self.assertEqual(len(results), 2)
        if cancel_owner:
            self.assertEqual(sum(image is None for image in results), 1)
            self.assertEqual(len(cache._composite_cache), 1)
        else:
            self.assertIsNotNone(results[0])
            if clear_cache:
                self.assertEqual(results[0], results[1])
                self.assertEqual(len(cache._composite_cache), 1)
            else:
                self.assertIs(results[0], results[1])

    def test_old_composition_cannot_repopulate_after_clear_or_source_replacement(self):
        for transition in ("clear", "source"):
            with self.subTest(transition=transition):
                cache = _SignaturePageCache()
                old, new = CompositeRenderer(cache), CompositeRenderer(cache)
                entered, release = threading.Event(), threading.Event()
                old_results = []
                original = old._composite_images

                def blocked(*args, entered=entered, original=original, release=release):
                    entered.set()
                    if not release.wait(2):
                        raise _composition_was_not_released()
                    return original(*args)

                with patch.object(old, "_composite_images", side_effect=blocked):
                    thread = threading.Thread(
                        target=lambda *, old=old, old_results=old_results: (
                            old_results.append(
                                old.render_composite(_page(), None, 1.0, 0)
                            )
                        )
                    )
                    thread.start()
                    self.assertTrue(entered.wait(1))
                    try:
                        if transition == "clear":
                            cache.clear_composites()
                        else:
                            cache.signatures["overlay.pdf"] = (2, 200)
                        accepted = new.render_composite(_page(), None, 1.0, 0)
                    finally:
                        release.set()
                        thread.join(2)
                if transition == "source":
                    self.assertEqual(old_results, [None])
                else:
                    self.assertEqual(len(old_results), 1)
                    self.assertIsNotNone(old_results[0])
                    self.assertIsNot(old_results[0], accepted)
                self.assertIsNotNone(accepted)
                self.assertIs(new.render_composite(_page(), None, 1.0, 0), accepted)
                self.assertEqual(len(cache._composite_cache), 1)

    def test_composite_key_covers_geometry_but_not_post_composite_effects(self):

        cache = _SignaturePageCache()
        renderer = CompositeRenderer(cache)
        page = _page()
        image = renderer.render_composite(page, None, 1.0, 0)
        for changes in ({"invert": True}, {"bitonal": True}, {"name": "Renamed"}):
            self.assertIs(
                CompositeRenderer(cache).render_composite(
                    replace(page, **changes), None, 1.0, 0
                ),
                image,
            )
        for changes in (
            {"width_pts": 200.0},
            {"height_pts": 200.0},
            {"overlay_rotation": 0.25},
            {"deskew_rotation_overlay": 0.1},
            {"overlay_rect": (1.0, 1.0, 20.0, 20.0)},
            {"scale_factor2": 24.0},
            {"rotation": 90, "width_pts": 200.0},
            {"image_show_mode": 2},
        ):
            with self.subTest(changes=changes):
                self.assertIsNot(
                    CompositeRenderer(cache).render_composite(
                        replace(page, **changes), None, 1.0, 0
                    ),
                    image,
                )
        self.assertIsNot(renderer.render_composite(page, None, 2.0, 0), image)
        self.assertIsNot(renderer.render_composite(page, None, 1.0, 90), image)

    def test_shared_composites_obey_entry_and_byte_budgets(self):
        cache = _SignaturePageCache()
        renderer = CompositeRenderer(cache)
        for uid in range(15):
            self.assertIsNotNone(
                renderer.render_composite(_page(uid=str(uid)), None, 1.0, 0)
            )
        self.assertEqual(len(cache._composite_cache), 10)
        cache.clear_composites()
        with patch(
            "ost_visualizer.presentation.visualization.pdf.page_cache._COMPOSITE_CACHE_MAX_BYTES",
            1600,
        ):
            for uid in range(3):
                renderer.render_composite(_page(uid=str(uid)), None, 1.0, 0)
        self.assertEqual(len(cache._composite_cache), 1)
        cache.clear_composites()
        with patch.object(cache, "PAGE_CACHE_MAX_SINGLE_IMAGE_BYTES", 1):
            self.assertIsNotNone(renderer.render_composite(_page(), None, 1.0, 0))
        self.assertFalse(cache._composite_cache)

    def test_page_dimension_change_moves_overlay_instead_of_reusing_old_pixels(self):

        class ColoredCache(_FramePageCache):
            def get_tinted_page(self, file_path, *_args, **_kwargs):
                image = _image()
                image.fill(QColor("red" if file_path == "base.tif" else "blue"))
                return image

        cache = ColoredCache()
        page = _page(
            image_path="base.tif",
            overlay_rect=(0.0, 0.0, 50.0 / 72.0 * 64.0, 50.0 / 72.0 * 64.0),
        )
        first = CompositeRenderer(cache).render_composite(page, None, 1.0, 0)
        second = CompositeRenderer(cache).render_composite(
            replace(page, width_pts=200.0), None, 1.0, 0
        )
        self.assertEqual(first.pixelColor(7, 7), QColor("blue"))
        self.assertEqual(second.pixelColor(7, 7), QColor("red"))

    def test_raster_base_composite_keeps_native_canvas_and_pdf_overlay_baseline(self):
        class SourceAwareCache(_FramePageCache):
            def __init__(self):
                super().__init__()
                self.calls = []

            def get_tinted_page(
                self,
                file_path,
                _page_index,
                scale,
                _rotation,
                *,
                tint_rgb,
                wait_for_in_flight,
            ):
                self.calls.append((file_path, scale, tint_rgb, wait_for_in_flight))
                if file_path == "base.tif":
                    return _image(13, 11)
                return _image(200, 200)

        cache = SourceAwareCache()
        result = CompositeRenderer(cache).render_composite(
            _page(image_path="base.tif"),
            bid_ref=None,
            render_scale=RASTER_NATIVE_RENDER_SCALE,
            raster_rotation=0,
        )
        self.assertIsNotNone(result)
        self.assertEqual((result.width(), result.height()), (13, 11))
        self.assertEqual(
            [(path, scale) for path, scale, _tint, _wait in cache.calls],
            [
                ("base.tif", RASTER_NATIVE_RENDER_SCALE),
                ("overlay.pdf", INTERACTIVE_PDF_RENDER_SCALE),
            ],
        )

    def test_composite_cache_invalidates_when_a_source_file_changes(self):
        page_cache = _SignaturePageCache()
        renderer = CompositeRenderer(page_cache)
        page = _page()
        first = renderer.render_composite(page, None, 1.0, 0)
        cached = renderer.render_composite(page, None, 1.0, 0)
        self.assertIs(first, cached)
        self.assertEqual(page_cache.tinted_calls, 2)
        page_cache.signatures["overlay.pdf"] = (2, 250)
        refreshed = renderer.render_composite(page, None, 1.0, 0)
        self.assertIsNot(refreshed, cached)
        self.assertEqual(page_cache.tinted_calls, 4)

    def test_cache_clear_cannot_interleave_with_cache_hit(self):
        renderer = CompositeRenderer(_FramePageCache())
        page = _page()
        cache_key = renderer._build_cache_key(page, None, 1.0, 0)
        entered = threading.Event()
        release = threading.Event()
        cache = _BlockingContainsDict(entered, release)
        cached_image = _image()
        cache[cache_key] = cached_image
        renderer._page_cache._composite_cache = cache
        render_result = []
        render_errors = []
        clear_done = threading.Event()

        def render():
            try:
                render_result.append(renderer.render_composite(page, None, 1.0, 0))
            except Exception as exc:
                render_errors.append(exc)

        render_thread = threading.Thread(target=render)
        clear_thread = threading.Thread(
            target=lambda: (renderer.clear_cache(), clear_done.set())
        )
        render_thread.start()
        self.assertTrue(entered.wait(timeout=1.0))
        clear_thread.start()
        self.assertFalse(clear_done.wait(timeout=0.05))
        release.set()
        render_thread.join(timeout=1.0)
        clear_thread.join(timeout=1.0)
        self.assertFalse(render_thread.is_alive())
        self.assertFalse(clear_thread.is_alive())
        self.assertEqual(render_errors, [])
        self.assertEqual(render_result, [cached_image])
        self.assertTrue(clear_done.is_set())

    def test_cancellation_during_overlay_discards_partial_frame(self):
        renderer = CompositeRenderer(_FramePageCache())
        cancellation_checks = 0

        def cancelled():
            nonlocal cancellation_checks
            cancellation_checks += 1
            return cancellation_checks >= _CANCELLED_ON_CHECK

        result = renderer.render_composite_frame(
            _page(),
            scale=1.0,
            frame_x_pts=0.0,
            frame_y_pts=0.0,
            frame_w_pts=100.0,
            frame_h_pts=100.0,
            rotation=0,
            cancelled_check=cancelled,
        )
        self.assertIsNone(result)
        self.assertGreaterEqual(cancellation_checks, 3)

    def test_cancelled_cached_composite_is_not_returned(self):
        renderer = CompositeRenderer(_FramePageCache())
        page = _page()
        cache_key = renderer._build_cache_key(page, None, 1.0, 0)
        renderer._page_cache._composite_cache[cache_key] = _image()
        result = renderer.render_composite(
            page,
            bid_ref=None,
            render_scale=1.0,
            raster_rotation=0,
            cancelled_check=lambda: True,
        )
        self.assertIsNone(result)

    def test_cancellation_after_compositing_discards_and_does_not_cache_result(self):
        renderer = CompositeRenderer(_FramePageCache())
        page = _page()
        cancelled = threading.Event()
        original = renderer._composite_images

        def compose(*args):
            result = original(*args)
            cancelled.set()
            return result

        with patch.object(
            renderer, "_composite_images", side_effect=compose
        ) as composition:
            result = renderer.render_composite(
                page, None, 1.0, 0, cancelled_check=cancelled.is_set
            )
        cache_key = renderer._build_cache_key(page, None, 1.0, 0)
        self.assertIsNone(result)
        self.assertNotIn(cache_key, renderer._page_cache._composite_cache)
        self.assertEqual(composition.call_count, 1)

    def test_full_composite_ends_painter_when_drawing_fails(self):
        renderer = CompositeRenderer(_FramePageCache())
        with (
            patch(
                "ost_visualizer.presentation.visualization.pdf.services."
                "composite_renderer.QPainter",
                _ExplodingPainter,
            ),
            self.assertRaisesRegex(RuntimeError, "draw failed"),
        ):
            renderer._composite_images(_image(), _image(), _page())
        self.assertTrue(_ExplodingPainter.last_instance.ended)

    def test_overlay_only_canvas_ends_painter_when_drawing_fails(self):
        cache = _PixelCache(images={"overlay.pdf": _solid(4, 4, (255, 0, 0))})
        renderer = CompositeRenderer(cache)
        with (
            patch(
                "ost_visualizer.presentation.visualization.pdf.services."
                "composite_renderer.QPainter",
                _ExplodingPainter,
            ),
            self.assertRaisesRegex(RuntimeError, "draw failed"),
        ):
            renderer.render_overlay_only(_sheet(), 3.0)
        self.assertTrue(_ExplodingPainter.last_instance.ended)

    def test_composite_frame_ends_painter_when_drawing_fails(self):
        renderer = CompositeRenderer(_FramePageCache())
        with (
            patch(
                "ost_visualizer.presentation.visualization.pdf.services."
                "composite_renderer.QPainter",
                _ExplodingPainter,
            ),
            self.assertRaisesRegex(RuntimeError, "draw failed"),
        ):
            renderer.render_composite_frame(
                _page(),
                scale=1.0,
                frame_x_pts=0.0,
                frame_y_pts=0.0,
                frame_w_pts=100.0,
                frame_h_pts=100.0,
                rotation=0,
            )
        self.assertTrue(_ExplodingPainter.last_instance.ended)

    def test_composite_key_separates_bid_source_identity_and_base_signature(self):

        cache = _SignaturePageCache()
        # The replacement paths carry the same signatures as the originals so
        # only the path text can separate their keys, not the signature.
        cache.signatures["other-base.pdf"] = cache.signatures["base.pdf"]
        cache.signatures["other.pdf"] = cache.signatures["overlay.pdf"]
        renderer = CompositeRenderer(cache)
        page = _page()
        bid = BidRef("bid.mdb", "bid-1")
        image = renderer.render_composite(page, bid, 1.0, 0)
        self.assertIsNotNone(image)
        self.assertIs(renderer.render_composite(page, bid, 1.0, 0), image)
        for name, other_page, other_bid in (
            ("bid file", page, BidRef("other.mdb", "bid-1")),
            ("bid uid", page, BidRef("bid.mdb", "bid-2")),
            ("no bid", page, None),
            ("page uid", replace(page, uid="page-2"), bid),
            ("page index", replace(page, page_index=1), bid),
            ("base path", replace(page, image_path="other-base.pdf"), bid),
            ("overlay path", replace(page, overlay_image_path="other.pdf"), bid),
        ):
            with self.subTest(name):
                other = renderer.render_composite(other_page, other_bid, 1.0, 0)
                self.assertIsNotNone(other)
                self.assertIsNot(other, image)
        cache.signatures["overlay.pdf"] = (1, 201)
        self.assertIsNot(renderer.render_composite(page, bid, 1.0, 0), image)
        cache.signatures["overlay.pdf"] = (1, 200)
        self.assertIs(renderer.render_composite(page, bid, 1.0, 0), image)
        cache.signatures["base.pdf"] = (2, 100)
        self.assertIsNot(renderer.render_composite(page, bid, 1.0, 0), image)

    def test_every_cancellation_checkpoint_discards_the_result_uncached(self):
        def tif_page():
            return _page(overlay_image_path="overlay.tif")

        # (name, cache, render, cancellation checks, rendering work, direct):
        # direct scenarios call the source renderer that get_composite wraps,
        # so its own last checkpoint is observable without the cache's check.
        scenarios = (
            (
                "composite",
                _SignaturePageCache,
                lambda renderer, cancelled: renderer.render_composite(
                    _page(), None, 1.0, 0, cancelled_check=cancelled
                ),
                6,
                ["tinted", "tinted", "composite"],
                False,
            ),
            (
                "composite sources",
                _SignaturePageCache,
                lambda renderer, cancelled: renderer._render_composite_sources(
                    _page(), 1.0, 0, cancelled, True
                ),
                4,
                ["tinted", "tinted", "composite"],
                True,
            ),
            (
                "pdf frame",
                _SignaturePageCache,
                lambda renderer, cancelled: renderer.render_composite_frame(
                    _page(), 1.0, 0.0, 0.0, 100.0, 100.0, 0, cancelled_check=cancelled
                ),
                5,
                ["frame", "tint", "pdf overlay", "frame", "tint"],
                False,
            ),
            (
                "pdf frame sources",
                _SignaturePageCache,
                lambda renderer, cancelled: renderer._render_composite_frame_sources(
                    _page(), 1.0, 0.0, 0.0, 100.0, 100.0, 0, cancelled, True
                ),
                3,
                ["frame", "tint", "pdf overlay", "frame", "tint"],
                True,
            ),
            (
                "raster frame",
                _RasterOverlayPageCache,
                lambda renderer, cancelled: renderer.render_composite_frame(
                    tif_page(),
                    1.0,
                    0.0,
                    0.0,
                    100.0,
                    100.0,
                    0,
                    cancelled_check=cancelled,
                ),
                5,
                ["frame", "tint", "raster overlay", "page", "tint"],
                False,
            ),
            (
                "raster frame sources",
                _RasterOverlayPageCache,
                lambda renderer, cancelled: renderer._render_composite_frame_sources(
                    tif_page(), 1.0, 0.0, 0.0, 100.0, 100.0, 0, cancelled, True
                ),
                4,
                ["frame", "tint", "raster overlay", "page", "tint"],
                True,
            ),
        )
        module = (
            "ost_visualizer.presentation.visualization.pdf.services.composite_renderer"
        )
        for name, make_cache, render, minimum_checks, full_work, direct in scenarios:

            def run(fire_at, *, make_cache=make_cache, render=render):
                events = []

                class LoggingCache(make_cache):
                    def get_tinted_page(self, *args, **kwargs):
                        events.append("tinted")
                        return super().get_tinted_page(*args, **kwargs)

                    def get_frame(self, *args, **kwargs):
                        events.append("frame")
                        return super().get_frame(*args, **kwargs)

                    def get_page(self, *args, **kwargs):
                        events.append("page")
                        return super().get_page(*args, **kwargs)

                def logged(label, original):
                    def wrapper(*args, **kwargs):
                        events.append(label)
                        return original(*args, **kwargs)

                    return wrapper

                cache = LoggingCache()
                checks = [0]

                def cancelled():
                    checks[0] += 1
                    if checks[0] == fire_at:
                        events.append("CANCELLED")
                    return fire_at is not None and checks[0] >= fire_at

                with (
                    patch.object(
                        CompositeRenderer,
                        "_composite_images",
                        logged("composite", CompositeRenderer._composite_images),
                    ),
                    patch.object(
                        CompositeRenderer,
                        "_draw_overlay_pdf_frame",
                        logged(
                            "pdf overlay", CompositeRenderer._draw_overlay_pdf_frame
                        ),
                    ),
                    patch.object(
                        CompositeRenderer,
                        "_draw_overlay_raster_frame",
                        logged(
                            "raster overlay",
                            CompositeRenderer._draw_overlay_raster_frame,
                        ),
                    ),
                    patch(
                        f"{module}.tint_image",
                        logged("tint", tint_image),
                    ),
                ):
                    result = render(CompositeRenderer(cache), cancelled)
                return result, checks[0], cache, events

            result, total_checks, _cache, events = run(None)
            image = result[0] if direct else result
            self.assertIsNotNone(image, name)
            if direct:
                self.assertTrue(result[1], name)
            self.assertGreaterEqual(total_checks, minimum_checks, name)
            self.assertEqual(events, full_work, name)
            for fire_at in range(1, total_checks + 1):
                with self.subTest(scenario=name, cancelled_at_check=fire_at):
                    result, _checks, cache, events = run(fire_at)
                    if direct:
                        self.assertEqual(result, (None, False))
                    else:
                        self.assertIsNone(result)
                    self.assertEqual(len(cache._composite_cache), 0)
                    # A fired checkpoint must stop all further rendering work,
                    # not merely leave the final cache check to drop the result.
                    fired_at = events.index("CANCELLED")
                    self.assertEqual(events[fired_at + 1 :], [])
                    self.assertEqual(
                        events[:fired_at], full_work[: len(events[:fired_at])]
                    )

    def test_frame_requests_are_clipped_to_the_page_before_rendering_sources(self):
        for frame, expected in (
            ((-10.0, -10.0, 60.0, 60.0), (0.0, 0.0, 50.0, 50.0)),
            ((80.0, 80.0, 50.0, 50.0), (80.0, 80.0, 20.0, 20.0)),
        ):
            with self.subTest(frame=frame):
                cache = _preferences_support_FakeCompositeFramePageCache()
                image = CompositeRenderer(cache).render_composite_frame(
                    _page(), 2.0, *frame, 0
                )
                self.assertEqual(cache.calls[0], ("base.pdf", 0, 2.0, *expected))
                self.assertEqual(
                    (image.width(), image.height()),
                    (int(expected[2] * 2), int(expected[3] * 2)),
                )
        cache = _preferences_support_FakeCompositeFramePageCache()
        renderer = CompositeRenderer(cache)
        self.assertIsNone(
            renderer.render_composite_frame(_page(), 2.0, 200.0, 200.0, 10.0, 10.0, 0)
        )
        self.assertIsNone(
            renderer.render_composite_frame(
                _page(image_path="base.tif"), 2.0, 0.0, 0.0, 0.0, 10.0, 0
            )
        )
        self.assertEqual(cache.calls, [])

    def test_equivalent_clipped_pdf_frames_share_one_cached_composite(self):
        renderer = CompositeRenderer(_SignaturePageCache())
        page = _page()
        clipped = renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 50.0, 50.0, 0)
        self.assertIsNotNone(clipped)
        # Requests that clip to the same page rectangle must hit one cache entry.
        self.assertIs(
            renderer.render_composite_frame(page, 1.0, -10.0, -10.0, 60.0, 60.0, 0),
            clipped,
        )
        self.assertIsNot(
            renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 51.0, 50.0, 0),
            clipped,
        )
        self.assertIsNone(
            renderer.render_composite_frame(page, 1.0, 200.0, 200.0, 10.0, 10.0, 0)
        )


class CompositeRendererPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def tearDown(self):
        self.app.processEvents()

    def test_composite_base_pdf_overlay_uses_stable_overlay_scale(self):
        class FakePageCache(PageCache):
            def __init__(self):
                super().__init__()
                self.calls = []

            def file_signature(self, _file_path):
                return None

            def get_tinted_page(
                self,
                file_path,
                page_index,
                scale,
                rotation,
                tint_rgb,
                wait_for_in_flight=True,
            ):
                del wait_for_in_flight
                self.calls.append((file_path, page_index, scale, rotation, tint_rgb))
                return QtGui.QImage(300, 300, QtGui.QImage.Format.Format_ARGB32)

        page_cache = FakePageCache()
        renderer = CompositeRenderer(page_cache)
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
        )
        renderer.render_composite(
            page,
            bid_ref=None,
            render_scale=3.0,
            raster_rotation=0,
        )
        self.assertEqual(page_cache.calls[0][2], 3.0)
        self.assertEqual(
            page_cache.calls[1][2],
            INTERACTIVE_PDF_RENDER_SCALE,
        )

    def test_composite_cache_key_uses_quantized_render_scale(self):
        class FakePageCache(PageCache):
            def __init__(self):
                super().__init__()
                self.calls = []

            def file_signature(self, _file_path):
                return None

            def get_tinted_page(
                self,
                file_path,
                page_index,
                scale,
                rotation,
                tint_rgb,
                wait_for_in_flight=True,
            ):
                del wait_for_in_flight
                self.calls.append((file_path, page_index, scale, rotation, tint_rgb))
                return QtGui.QImage(20, 20, QtGui.QImage.Format.Format_ARGB32)

        page_cache = FakePageCache()
        renderer = CompositeRenderer(page_cache)
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
        )
        first = renderer.render_composite(
            page,
            bid_ref=None,
            render_scale=1.2341,
            raster_rotation=0,
        )
        second = renderer.render_composite(
            page,
            bid_ref=None,
            render_scale=1.2342,
            raster_rotation=0,
        )
        self.assertIs(first, second)
        self.assertEqual(len(page_cache.calls), 2)

    def test_composite_visible_frame_renders_base_and_overlay_frames(self):
        page_cache = _preferences_support_FakeCompositeFramePageCache()
        renderer = CompositeRenderer(page_cache)
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(0.0, 0.0, 100.0 / 72.0 * 64.0, 100.0 / 72.0 * 64.0),
        )
        image = renderer.render_composite_frame(
            page,
            scale=4.0,
            frame_x_pts=10.0,
            frame_y_pts=20.0,
            frame_w_pts=30.0,
            frame_h_pts=40.0,
            rotation=0,
        )
        self.assertIsNotNone(image)
        self.assertEqual(
            page_cache.calls[0],
            ("base.pdf", 0, 4.0, 10.0, 20.0, 30.0, 40.0),
        )
        self.assertEqual(
            page_cache.calls[1],
            ("overlay.pdf", 0, 4.0, 10.0, 20.0, 30.0, 40.0),
        )

    def test_composite_visible_frame_scales_overlay_rect_translation(self):
        renderer = CompositeRenderer(
            _preferences_support_FakeOverlayMovementPageCache()
        )
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(
                10.0 / 72.0 * 64.0,
                0.0,
                100.0 / 72.0 * 64.0,
                100.0 / 72.0 * 64.0,
            ),
            image_show_mode=2,
        )
        image = renderer.render_composite_frame(
            page,
            scale=2.0,
            frame_x_pts=0.0,
            frame_y_pts=0.0,
            frame_w_pts=100.0,
            frame_h_pts=100.0,
            rotation=0,
        )
        self.assertIsNotNone(image)
        self.assertEqual(_preferences_support__first_blue_column(image), 20)

    def test_composite_visible_frame_uses_renderer_rounded_page_origin(self):
        renderer = CompositeRenderer(
            _preferences_support_FakeOverlayMovementPageCache()
        )
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(
                20.5 / 72.0 * 64.0,
                0.0,
                100.0 / 72.0 * 64.0,
                100.0 / 72.0 * 64.0,
            ),
            image_show_mode=2,
        )
        image = renderer.render_composite_frame(
            page,
            scale=2.0,
            frame_x_pts=10.25,
            frame_y_pts=0.0,
            frame_w_pts=40.0,
            frame_h_pts=40.0,
            rotation=0,
        )
        self.assertIsNotNone(image)
        self.assertEqual(_preferences_support__first_blue_column(image), 20)

    def test_composite_visible_frame_uses_raster_overlay_frame_mapping(self):
        renderer = CompositeRenderer(
            _preferences_support_FakeOverlayMovementPageCache()
        )
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.tif",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(
                10.0 / 72.0 * 64.0,
                0.0,
                100.0 / 72.0 * 64.0,
                100.0 / 72.0 * 64.0,
            ),
            image_show_mode=2,
        )
        image = renderer.render_composite_frame(
            page,
            scale=2.0,
            frame_x_pts=0.0,
            frame_y_pts=0.0,
            frame_w_pts=100.0,
            frame_h_pts=100.0,
            rotation=0,
        )
        self.assertIsNotNone(image)
        self.assertEqual(_preferences_support__first_blue_column(image), 20)

    def test_composite_visible_frame_uses_raster_overlay_rotated_rect_mapping(self):
        renderer = CompositeRenderer(
            _preferences_support_FakeDenseMarkerOverlayMovementPageCache()
        )
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.tif",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(
                0.0,
                0.0,
                100.0 / 72.0 * 64.0,
                100.0 / 72.0 * 64.0,
            ),
            overlay_rotation=0.2,
            image_show_mode=2,
        )
        image = renderer.render_composite_frame(
            page,
            scale=2.0,
            frame_x_pts=0.0,
            frame_y_pts=0.0,
            frame_w_pts=100.0,
            frame_h_pts=100.0,
            rotation=0,
        )
        self.assertIsNotNone(image)
        self.assertEqual(_preferences_support__first_blue_column(image), 0)

    def test_composite_visible_frame_tif_overlay_uses_source_mapping_when_frame_is_shifted(
        self,
    ):
        page_cache = _preferences_support_FakeShiftedSourceMarkerTifPageCache()
        renderer = CompositeRenderer(page_cache)
        page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.tif",
            page_index=0,
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(
                10.0 / 72.0 * 64.0,
                0.0,
                100.0 / 72.0 * 64.0,
                100.0 / 72.0 * 64.0,
            ),
            image_show_mode=2,
            overlay_rotation=0.0,
        )
        first_frame = renderer.render_composite_frame(
            page,
            scale=2.0,
            frame_x_pts=20.0,
            frame_y_pts=5.0,
            frame_w_pts=80.0,
            frame_h_pts=80.0,
            rotation=0,
        )
        second_frame = renderer.render_composite_frame(
            page,
            scale=2.0,
            frame_x_pts=40.0,
            frame_y_pts=5.0,
            frame_w_pts=80.0,
            frame_h_pts=80.0,
            rotation=0,
        )
        self.assertIsNotNone(first_frame)
        self.assertIsNotNone(second_frame)
        first_col = _preferences_support__first_blue_column(first_frame)
        second_col = _preferences_support__first_blue_column(second_frame)
        self.assertIsNotNone(first_col)
        self.assertIsNotNone(second_col)
        self.assertLess(second_col, first_col)
        self.assertGreaterEqual(first_col - second_col, 35)
        self.assertLessEqual(first_col - second_col, 45)
        self.assertEqual(page_cache.page_scales, [1.0, 1.0])


class OverlayCoordinateContractTests(unittest.TestCase):
    def test_missing_and_zero_size_rectangles_produce_no_geometry(self):
        missing = _overlay_calibration_support__page(())
        zero_width = _overlay_calibration_support__page((0.0, 0.0, 0.0, 1920.0))
        zero_height = _overlay_calibration_support__page((0.0, 0.0, 2688.0, 0.0))
        renderer = CompositeRenderer.__new__(CompositeRenderer)
        self.assertEqual(missing.overlay_rect_page_points(), (0.0, 0.0, 0.0, 0.0))
        self.assertIsNone(
            renderer._build_overlay_frame_context(
                zero_width, 100.0, 100.0, 1.0, 0.0, 0.0, 100.0, 100.0
            )
        )
        self.assertIsNone(
            renderer._build_overlay_frame_context(
                zero_height, 100.0, 100.0, 1.0, 0.0, 0.0, 100.0, 100.0
            )
        )

    def test_transform_is_forward_translate_rotate_then_scale(self):
        renderer = CompositeRenderer.__new__(CompositeRenderer)
        transform = renderer._build_transform(
            10.0,
            -5.0,
            math.pi / 2.0,
            2.0,
            3.0,
        )
        mapped_origin = transform.map(QPointF(0.0, 0.0))
        mapped_x = transform.map(QPointF(1.0, 0.0))
        mapped_y = transform.map(QPointF(0.0, 1.0))
        self.assertAlmostEqual(mapped_origin.x(), 10.0)
        self.assertAlmostEqual(mapped_origin.y(), -5.0)
        self.assertAlmostEqual(mapped_x.x(), 10.0)
        self.assertAlmostEqual(mapped_x.y(), -3.0)
        self.assertAlmostEqual(mapped_y.x(), 7.0)
        self.assertAlmostEqual(mapped_y.y(), -5.0)

    def test_rotation_and_deskew_are_combined_once(self):
        page = _overlay_calibration_support__page(
            (64.0, 32.0, 640.0, 320.0),
            overlay_rotation=math.pi / 4.0,
            deskew_rotation_overlay=math.pi / 4.0,
        )
        renderer = CompositeRenderer.__new__(CompositeRenderer)
        context = renderer._build_overlay_frame_context(
            page,
            640.0,
            320.0,
            1.0,
            0.0,
            0.0,
            3024.0,
            2160.0,
        )
        self.assertIsNotNone(context)
        mapped = context["transform"].map(QPointF(1.0, 0.0))
        origin = context["transform"].map(QPointF(0.0, 0.0))
        self.assertAlmostEqual(mapped.x(), origin.x())
        self.assertGreater(mapped.y(), origin.y())

    def test_cached_and_uncached_paths_share_one_transform_identity(self):
        renderer = CompositeRenderer(PageCache())
        page_at_64_units = _overlay_calibration_support__page(
            _overlay_calibration_support_CALIBRATED_64_RECT
        )
        page_at_96_units = _overlay_calibration_support__page(
            _overlay_calibration_support_CALIBRATED_64_RECT,
            scale_factor1=0.125,
            scale_factor2=12.0,
        )
        key = renderer._build_cache_key(page_at_64_units, None, 1.0, 0)
        self.assertEqual(
            key,
            renderer._build_cache_key(page_at_64_units, None, 1.0, 0),
        )
        self.assertNotEqual(
            key,
            renderer._build_cache_key(page_at_96_units, None, 1.0, 0),
        )


def _quadrants(width, height):
    """Top-left red, top-right green, bottom-left blue, bottom-right yellow."""
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    for x in range(width):
        for y in range(height):
            top, left = y < height // 2, x < width // 2
            colour = (
                ((255, 0, 0) if left else (0, 255, 0))
                if top
                else ((0, 0, 255) if left else (255, 255, 0))
            )
            image.setPixelColor(x, y, QColor(*colour))
    return image


def _solid(width, height, colour):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(*colour))
    return image


def _rgb(image, x, y):
    colour = image.pixelColor(x, y)
    return colour.red(), colour.green(), colour.blue()


class _PixelCache(PageCache):
    """Page cache whose sources are fixed images; every request is recorded."""

    def __init__(self, images=None, sizes=None, frames=None):
        super().__init__()
        self.images = images or {}
        self.sizes = sizes or {}
        self.frames = frames or {}
        self.calls = []

    def file_signature(self, _file_path):
        return None

    def get_page(self, path, index, scale, rotation, wait_for_in_flight=True):
        self.calls.append(("page", path, index, scale, rotation, wait_for_in_flight))
        image = self.images.get(path)
        return None if image is None else QImage(image)

    def get_tinted_page(
        self,
        path,
        index,
        scale,
        rotation,
        tint_rgb=(255, 80, 80),
        wait_for_in_flight=True,
    ):
        self.calls.append(
            (
                "tinted",
                path,
                index,
                scale,
                rotation,
                tuple(tint_rgb),
                wait_for_in_flight,
            )
        )
        image = self.images.get(path)
        return None if image is None else QImage(image)

    def get_page_size(self, path, _index):
        return self.sizes.get(path, (0.0, 0.0))

    def get_frame(
        self, path, index, scale, fx, fy, fw, fh, rotation, wait_for_in_flight=True
    ):
        self.calls.append(
            ("frame", path, index, scale, fx, fy, fw, fh, rotation, wait_for_in_flight)
        )
        image = self.frames.get(path)
        return None if image is None else QImage(image)


def _sheet(**overrides):
    """72 pt square sheet calibrated at 64 overlay units per sheet inch."""
    values = {
        "uid": "p",
        "name": "P",
        "image_path": "base.pdf",
        "overlay_image_path": "overlay.pdf",
        "width_pts": 72.0,
        "height_pts": 72.0,
        "scale_factor1": 0.1875,
        "scale_factor2": 12.0,
        "overlay_rect": (16.0, 16.0, 32.0, 16.0),
    }
    values.update(overrides)
    return Page(**values)


class CompositePixelTests(unittest.TestCase):
    """Pixels of the composited canvas and overlay-only canvas (page cache faked)."""

    def renderer(self, **kwargs):
        self.cache = _PixelCache(**kwargs)
        return CompositeRenderer(self.cache)

    def assertColours(self, image, expected):
        for (x, y), colour in expected.items():
            self.assertEqual(_rgb(image, x, y), colour, (x, y))

    def test_composite_requests_the_base_in_red_and_the_overlay_in_blue(self):
        for overlay, expected_scale in (
            ("overlay.pdf", INTERACTIVE_PDF_RENDER_SCALE),
            ("overlay.tif", RASTER_NATIVE_RENDER_SCALE),
        ):
            with self.subTest(overlay=overlay):
                renderer = self.renderer(
                    images={
                        "base.pdf": _solid(216, 216, (0, 200, 0)),
                        overlay: _quadrants(20, 10),
                    }
                )
                renderer.render_composite(
                    _sheet(overlay_image_path=overlay, page_index=3),
                    None,
                    3.0,
                    90,
                    wait_for_in_flight=False,
                )
                self.assertEqual(
                    self.cache.calls,
                    [
                        ("tinted", "base.pdf", 3, 3.0, 90, (255, 80, 80), False),
                        (
                            "tinted",
                            overlay,
                            0,
                            expected_scale,
                            90,
                            (80, 80, 255),
                            False,
                        ),
                    ],
                )

    def test_the_overlay_keeps_its_stored_size_on_a_drawing_of_another_size(self):
        for base, image_size, file_size, left, top, right, bottom in (
            ("base.pdf", (240, 270), (80.0, 90.0), 54, 54, 162, 108),
            ("base.pdf", (180, 192), (60.0, 64.0), 54, 54, 162, 108),
            ("base.tif", (144, 160), (144.0, 160.0), 36, 36, 108, 72),
            ("base.tif", (144, 160), (0.0, 0.0), 36, 40, 108, 80),
        ):
            with self.subTest(base=base, file_size=file_size):
                green, yellow = (0, 200, 0), (255, 255, 0)
                renderer = self.renderer(
                    images={
                        base: _solid(*image_size, green),
                        "overlay.pdf": _solid(20, 10, yellow),
                    },
                    sizes={base: file_size},
                )
                image = renderer.render_composite(_sheet(image_path=base), None, 3.0, 0)
                self.assertColours(
                    image,
                    {
                        (left - 2, top + 9): green,
                        (left + 1, top + 9): yellow,
                        (right - 2, top + 9): yellow,
                        (right + 1, top + 9): green,
                        (left + 9, top - 2): green,
                        (left + 9, top + 1): yellow,
                        (left + 9, bottom - 2): yellow,
                        (left + 9, bottom + 1): green,
                    },
                )

    def test_a_page_without_a_stored_size_shows_the_drawing_alone(self):
        green = (0, 200, 0)
        for width, height in ((0.0, 0.0), (0.0, 72.0), (72.0, 0.0)):
            with self.subTest(size=(width, height)):
                renderer = self.renderer(
                    images={
                        "base.pdf": _solid(216, 216, green),
                        "overlay.pdf": _solid(20, 10, (255, 255, 0)),
                    }
                )
                image = renderer.render_composite(
                    _sheet(width_pts=width, height_pts=height), None, 3.0, 0
                )
                self.assertColours(image, {(1, 1): green, (100, 80): green})

    def test_composite_draws_the_overlay_over_the_base_inside_its_rect_only(self):
        renderer = self.renderer(
            images={
                "base.pdf": _solid(216, 216, (0, 200, 0)),
                "overlay.pdf": _quadrants(20, 10),
            }
        )
        image = renderer.render_composite(_sheet(), None, 3.0, 0)
        self.assertEqual((image.width(), image.height()), (216, 216))
        self.assertColours(
            image,
            {
                (5, 5): (0, 200, 0),
                (200, 200): (0, 200, 0),
                (53, 56): (0, 200, 0),
                (163, 56): (0, 200, 0),
                (56, 109): (0, 200, 0),
                (56, 56): (255, 0, 0),
                (98, 56): (255, 0, 0),
                (118, 56): (0, 255, 0),
                (160, 56): (0, 255, 0),
                (56, 106): (0, 0, 255),
                (118, 106): (255, 255, 0),
                (56, 72): (255, 0, 0),
                (56, 90): (0, 0, 255),
            },
        )

    def test_composite_without_a_base_or_overlay_image_is_not_composed(self):
        renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
        self.assertIsNone(renderer.render_composite(_sheet(), None, 3.0, 0))
        renderer = self.renderer(images={"base.pdf": _solid(216, 216, (0, 200, 0))})
        base_only = renderer.render_composite(_sheet(), None, 3.0, 0)
        self.assertEqual(_rgb(base_only, 100, 100), (0, 200, 0))
        before = len(self.cache.calls)
        renderer.render_composite(_sheet(), None, 3.0, 0)
        # An incomplete composite (no overlay) is never cached.
        self.assertEqual(len(self.cache.calls), 2 * before)

    def test_overlay_only_canvas_is_paper_with_the_overlay_stretched_into_its_rect(
        self,
    ):
        renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
        image = renderer.render_overlay_only(_sheet(), 3.0)
        self.assertEqual((image.width(), image.height()), (216, 216))
        self.assertEqual(image.pixelColor(5, 5).alpha(), 255)
        self.assertColours(
            image,
            {
                (5, 5): (255, 255, 255),
                (53, 56): (255, 255, 255),
                (56, 109): (255, 255, 255),
                (56, 56): (255, 0, 0),
                (160, 56): (0, 255, 0),
                (56, 106): (0, 0, 255),
                (160, 106): (255, 255, 0),
                (56, 72): (255, 0, 0),
                (56, 90): (0, 0, 255),
            },
        )

    def test_overlay_only_requests_the_overlay_tinted_only_when_asked(self):
        renderer = self.renderer(images={"overlay.tif": _quadrants(20, 10)})
        renderer.render_overlay_only(_sheet(overlay_image_path="overlay.tif"), 3.0)
        renderer.render_overlay_only(
            _sheet(overlay_image_path="overlay.tif", uid="q"),
            3.0,
            tint_rgb=[80, 80, 255],
        )
        self.assertEqual(
            self.cache.calls,
            [
                ("page", "overlay.tif", 0, RASTER_NATIVE_RENDER_SCALE, 0, True),
                (
                    "tinted",
                    "overlay.tif",
                    0,
                    RASTER_NATIVE_RENDER_SCALE,
                    0,
                    (80, 80, 255),
                    True,
                ),
            ],
        )

    def test_overlay_only_canvas_size_rounds_the_scaled_page_and_never_drops_below_a_pixel(
        self,
    ):
        for width, height, scale, expected in (
            (72.4, 10.0, 3.0, (217, 30)),
            (72.6, 10.0, 3.0, (218, 30)),
            (10.0, 72.4, 3.0, (30, 217)),
            (10.0, 72.6, 3.0, (30, 218)),
            (0.1, 0.1, 1.0, (1, 1)),
            (100.0, 40.0, 2.5, (250, 100)),
        ):
            with self.subTest(width=width, height=height, scale=scale):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(4, 4)})
                image = renderer.render_overlay_only(
                    _sheet(width_pts=width, height_pts=height), scale
                )
                self.assertEqual((image.width(), image.height()), expected)

    def test_overlay_only_is_none_without_an_overlay_image(self):
        renderer = self.renderer(images={})
        self.assertIsNone(renderer.render_overlay_only(_sheet(), 3.0))

    def test_overlay_rotates_about_its_rect_origin_and_deskew_adds_to_it(self):
        base = {"overlay_rect": (40.0, 16.0, 32.0, 16.0)}
        expectations = {
            (130, 60): (255, 0, 0),
            (130, 150): (0, 255, 0),
            (90, 60): (0, 0, 255),
            (90, 150): (255, 255, 0),
            (140, 100): (255, 255, 255),
        }
        for label, rotation, deskew in (
            ("overlay rotation", math.pi / 2, 0.0),
            ("deskew", 0.0, math.pi / 2),
            ("split", math.pi / 4, math.pi / 4),
        ):
            with self.subTest(label):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
                image = renderer.render_overlay_only(
                    _sheet(
                        overlay_rotation=rotation,
                        deskew_rotation_overlay=deskew,
                        **base,
                    ),
                    3.0,
                )
                self.assertColours(image, expectations)
        renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
        image = renderer.render_overlay_only(
            _sheet(
                overlay_rect=(48.0, 32.0, 32.0, 16.0),
                overlay_rotation=math.pi / 2,
                deskew_rotation_overlay=math.pi / 2,
            ),
            3.0,
        )
        self.assertColours(image, {(160, 106): (255, 0, 0), (56, 56): (255, 255, 0)})

    def test_a_rotation_of_exactly_one_radian_is_applied(self):
        for rotation, deskew in ((1.0, 0.0), (0.0, 1.0), (0.5, 0.5)):
            with self.subTest(rotation=rotation, deskew=deskew):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
                image = renderer.render_overlay_only(
                    _sheet(overlay_rotation=rotation, deskew_rotation_overlay=deskew),
                    3.0,
                )
                self.assertEqual(_rgb(image, 57, 84), (255, 0, 0))

    def test_overlay_pixels_are_smoothly_interpolated_when_enlarged(self):
        overlay = QImage(2, 1, QImage.Format.Format_ARGB32)
        overlay.setPixelColor(0, 0, QColor(255, 0, 0))
        overlay.setPixelColor(1, 0, QColor(0, 0, 255))
        renderer = self.renderer(
            images={"overlay.pdf": overlay, "base.pdf": _solid(216, 216, (0, 200, 0))}
        )
        for image in (
            renderer.render_overlay_only(
                _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)), 3.0
            ),
            renderer.render_composite(
                _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0), uid="c"), None, 3.0, 0
            ),
        ):
            row = [_rgb(image, x, 100) for x in range(60, 160)]
            blended = [
                px
                for px in row
                if 0 < px[0] < _FULL_CHANNEL and 0 < px[2] < _FULL_CHANNEL
            ]
            self.assertGreater(len(blended), 20)

    def test_a_degenerate_rect_leaves_the_canvas_without_an_overlay(self):
        # Zero or negative sides: a mirrored overlay is not drawn either.
        for rect in (
            (0.0, 0.0, 0.0, 0.0),
            (16.0, 16.0, 0.0, 16.0),
            (16.0, 16.0, 16.0, 0.0),
            (48.0, 16.0, -32.0, 16.0),
            (16.0, 32.0, 32.0, -16.0),
        ):
            with self.subTest(rect=rect):
                renderer = self.renderer(
                    images={
                        "overlay.pdf": _quadrants(20, 10),
                        "base.pdf": _solid(216, 216, (0, 200, 0)),
                    }
                )
                image = renderer.render_overlay_only(_sheet(overlay_rect=rect), 3.0)
                white = QImage(216, 216, QImage.Format.Format_ARGB32)
                white.fill(QColor(255, 255, 255))
                self.assertEqual(image, white)
                composite = renderer.render_composite(
                    _sheet(overlay_rect=rect), None, 3.0, 0
                )
                base = QImage(216, 216, QImage.Format.Format_ARGB32)
                base.fill(QColor(0, 200, 0))
                self.assertEqual(composite, base)

    def test_drawing_an_overlay_restores_the_painter_state(self):
        renderer = CompositeRenderer(_PixelCache())
        canvas = QImage(216, 216, QImage.Format.Format_ARGB32)
        canvas.fill(QColor(255, 255, 255))
        painter = QPainter(canvas)
        try:
            renderer._draw_overlay_image(
                painter, _quadrants(20, 10), _sheet(), 216, 216
            )
            self.assertTrue(painter.transform().isIdentity())
            renderer._draw_overlay_image(painter, QImage(), _sheet(), 216, 216)
            self.assertTrue(painter.transform().isIdentity())
        finally:
            painter.end()
        self.assertEqual(_rgb(canvas, 56, 56), (255, 0, 0))
        self.assertEqual(_rgb(canvas, 5, 5), (255, 255, 255))


class CompositeFramePixelTests(unittest.TestCase):
    """Composite frames: what is asked of the cache and what lands where."""

    def setUp(self):
        self.tints = []
        original = composite_module.tint_image

        def recording_tint(image, red, green, blue):
            self.tints.append((red, green, blue))
            return QImage(image)

        patcher = patch.object(composite_module, "tint_image", recording_tint)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.original_tint = original

    def renderer(self, **kwargs):
        self.cache = _PixelCache(**kwargs)
        return CompositeRenderer(self.cache)

    def test_a_pdf_overlay_frame_is_requested_in_the_source_and_drawn_at_its_place(
        self,
    ):
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={
                "base.pdf": _solid(60, 60, (0, 0, 200)),
                "overlay.pdf": _solid(30, 30, (255, 255, 0)),
            },
        )
        page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        image = renderer.render_composite_frame(
            page, 2.0, 10.0, 20.0, 30.0, 30.0, 90, wait_for_in_flight=False
        )
        self.assertEqual(
            self.cache.calls,
            [
                ("frame", "base.pdf", 0, 2.0, 10.0, 20.0, 30.0, 30.0, 90, False),
                ("frame", "overlay.pdf", 0, 2.0, 10.0, 20.0, 30.0, 30.0, 90, False),
            ],
        )
        self.assertEqual(self.tints, [(255, 80, 80), (80, 80, 255)])
        self.assertEqual((image.width(), image.height()), (60, 60))
        # The 30 px overlay frame covers the top-left quarter; the base shows elsewhere.
        self.assertEqual(_rgb(image, 5, 5), (255, 255, 0))
        self.assertEqual(_rgb(image, 25, 25), (255, 255, 0))
        self.assertEqual(_rgb(image, 35, 35), (0, 0, 200))
        self.assertEqual(_rgb(image, 55, 5), (0, 0, 200))
        # A complete composite is cached: the same viewport asks nothing new.
        calls = len(self.cache.calls)
        again = renderer.render_composite_frame(
            page, 2.0, 10.0, 20.0, 30.0, 30.0, 90, wait_for_in_flight=False
        )
        self.assertEqual(len(self.cache.calls), calls)
        self.assertEqual(again, image)

    def test_a_frame_reaches_the_edge_of_a_drawing_of_another_size(self):
        for size, expected in (
            ((80.0, 90.0), (20.0, 30.0)),
            ((66.0, 64.0), (6.0, 4.0)),
        ):
            with self.subTest(size=size):
                renderer = self.renderer(
                    sizes={"base.pdf": size, "overlay.pdf": (72.0, 72.0)},
                    frames={
                        "base.pdf": _solid(20, 20, (0, 0, 200)),
                        "overlay.pdf": _solid(20, 20, (255, 255, 0)),
                    },
                )
                page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
                self.assertIsNotNone(
                    renderer.render_composite_frame(
                        page, 1.0, 60.0, 60.0, 40.0, 30.0, 0
                    )
                )
                self.assertEqual(
                    self.cache.calls[0],
                    ("frame", "base.pdf", 0, 1.0, 60.0, 60.0, *expected, 0, True),
                )

    def test_frames_are_clipped_to_the_page_before_anything_is_requested(self):
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={
                "base.pdf": _solid(80, 80, (0, 0, 200)),
                "overlay.pdf": _solid(80, 80, (255, 255, 0)),
            },
        )
        renderer.render_composite_frame(
            _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)),
            2.0,
            -10.0,
            -10.0,
            50.0,
            50.0,
            0,
        )
        self.assertEqual(
            self.cache.calls[0],
            ("frame", "base.pdf", 0, 2.0, 0.0, 0.0, 40.0, 40.0, 0, True),
        )
        self.assertEqual(
            self.cache.calls[1],
            ("frame", "overlay.pdf", 0, 2.0, 0.0, 0.0, 40.0, 40.0, 0, True),
        )

    def test_frames_outside_or_without_area_produce_nothing(self):
        for pdf_base in (True, False):
            for frame in (
                (100.0, 0.0, 10.0, 10.0),
                (0.0, 100.0, 10.0, 10.0),
                (-20.0, 0.0, 10.0, 10.0),
                (0.0, -20.0, 10.0, 10.0),
                (72.0, 0.0, 10.0, 10.0),
                (0.0, 0.0, 0.0, 10.0),
                (0.0, 0.0, 10.0, 0.0),
                (0.0, 0.0, -5.0, 10.0),
            ):
                with self.subTest(pdf_base=pdf_base, frame=frame):
                    renderer = self.renderer(
                        sizes={"overlay.pdf": (72.0, 72.0)},
                        frames={
                            "base.pdf": _solid(20, 20, (0, 0, 200)),
                            "base.tif": _solid(20, 20, (0, 0, 200)),
                            "overlay.pdf": _solid(20, 20, (255, 255, 0)),
                        },
                    )
                    page = _sheet(
                        image_path="base.pdf" if pdf_base else "base.tif",
                        overlay_rect=(0.0, 0.0, 64.0, 64.0),
                    )
                    self.assertIsNone(
                        renderer.render_composite_frame(page, 1.0, *frame, 0)
                    )
                    self.assertEqual(self.cache.calls, [])

    def test_a_missing_base_frame_gives_nothing_and_a_missing_overlay_gives_the_base_only(
        self,
    ):
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={"overlay.pdf": _solid(30, 30, (255, 255, 0))},
        )
        page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        self.assertIsNone(
            renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 30.0, 30.0, 0)
        )
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={"base.pdf": _solid(30, 30, (0, 0, 200))},
        )
        base_only = renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 30.0, 30.0, 0)
        self.assertEqual(_rgb(base_only, 15, 15), (0, 0, 200))
        before = len(self.cache.calls)
        renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 30.0, 30.0, 0)
        # The overlay-less composite is incomplete and therefore not cached.
        self.assertEqual(len(self.cache.calls), 2 * before)
        self.assertEqual(self.tints.count((80, 80, 255)), 0)

    def test_a_raster_overlay_frame_is_cropped_from_the_source_and_placed_in_its_rect(
        self,
    ):
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
        )
        image = renderer.render_composite_frame(
            _sheet(overlay_image_path="overlay.tif"), 3.0, 0.0, 0.0, 72.0, 72.0, 0
        )
        self.assertEqual(
            self.cache.calls,
            [
                ("frame", "base.pdf", 0, 3.0, 0.0, 0.0, 72.0, 72.0, 0, True),
                ("page", "overlay.tif", 0, RASTER_NATIVE_RENDER_SCALE, 0, True),
            ],
        )
        self.assertEqual(self.tints, [(255, 80, 80), (80, 80, 255)])
        expected = {
            (5, 5): (0, 200, 0),
            (56, 56): (255, 0, 0),
            (160, 56): (0, 255, 0),
            (56, 106): (0, 0, 255),
            (160, 106): (255, 255, 0),
            (53, 56): (0, 200, 0),
            (56, 109): (0, 200, 0),
        }
        for (x, y), colour in expected.items():
            self.assertEqual(_rgb(image, x, y), colour, (x, y))

    def test_a_raster_overlay_without_a_known_size_falls_back_to_the_whole_overlay(
        self,
    ):
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (0.0, 0.0)},
            frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
        )
        page = _sheet(overlay_image_path="overlay.tif")
        image = renderer.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 90)
        self.assertEqual(
            self.cache.calls[1:],
            [
                (
                    "tinted",
                    "overlay.tif",
                    0,
                    RASTER_NATIVE_RENDER_SCALE,
                    90,
                    (80, 80, 255),
                    True,
                )
            ],
        )
        for (x, y), colour in {
            (5, 5): (0, 200, 0),
            (56, 56): (255, 0, 0),
            (160, 106): (255, 255, 0),
        }.items():
            self.assertEqual(_rgb(image, x, y), colour, (x, y))
        # The fallback is not a faithful composite, so it is never cached.
        before = len(self.cache.calls)
        renderer.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 90)
        self.assertEqual(len(self.cache.calls), 2 * before)

    def test_a_fallback_without_the_overlay_image_keeps_the_base(self):
        renderer = self.renderer(
            sizes={"overlay.tif": (0.0, 0.0)},
            frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
        )
        image = renderer.render_composite_frame(
            _sheet(overlay_image_path="overlay.tif"), 3.0, 0.0, 0.0, 72.0, 72.0, 0
        )
        self.assertEqual(_rgb(image, 100, 100), (0, 200, 0))

    def test_a_shifted_frame_moves_the_fallback_overlay_by_the_frame_origin(self):
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (0.0, 0.0)},
            frames={"base.pdf": _solid(108, 108, (0, 200, 0))},
        )
        image = renderer.render_composite_frame(
            _sheet(overlay_image_path="overlay.tif"), 3.0, 18.0, 18.0, 36.0, 36.0, 0
        )
        # Frame origin (18, 18) pt is the rect's top-left: the red quadrant starts at 0.
        self.assertEqual(_rgb(image, 5, 5), (255, 0, 0))
        self.assertEqual(_rgb(image, 100, 5), (0, 255, 0))
        self.assertEqual(_rgb(image, 5, 100), (0, 200, 0))

    def test_a_frame_beyond_the_stored_size_is_drawn_and_kept_apart(self):
        renderer = self.renderer(
            sizes={"base.pdf": (90.0, 90.0), "overlay.pdf": (72.0, 72.0)},
            frames={
                "base.pdf": _solid(5, 5, (0, 0, 200)),
                "overlay.pdf": _solid(5, 5, (255, 255, 0)),
            },
        )
        page = _sheet(overlay_rect=(0.0, 0.0, 80.0, 80.0))
        for left, width in ((74.0, 5.0), (60.0, 15.0), (60.0, 25.0)):
            with self.subTest(left=left, width=width):
                self.assertIsNotNone(
                    renderer.render_composite_frame(
                        page, 1.0, left, 10.0, width, 5.0, 0
                    )
                )
        self.assertEqual(
            [call[4:8] for call in self.cache.calls if call[1] == "base.pdf"],
            [
                (74.0, 10.0, 5.0, 5.0),
                (60.0, 10.0, 15.0, 5.0),
                (60.0, 10.0, 25.0, 5.0),
            ],
        )


def _split_base(width, height, hole=None):
    """Four distinct quadrants; optional fully transparent block (x0, y0, x1, y1)."""
    colours = {
        (True, True): (0, 200, 0),
        (False, True): (0, 0, 200),
        (True, False): (200, 0, 200),
        (False, False): (0, 200, 200),
    }
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    for x in range(width):
        for y in range(height):
            image.setPixelColor(
                x, y, QColor(*colours[(x < width // 2, y < height // 2)])
            )
    if hole is not None:
        x0, y0, x1, y1 = hole
        for x in range(x0, x1):
            for y in range(y0, y1):
                image.setPixelColor(x, y, QColor(0, 0, 0, 0))
    return image


class CompositeEdgeAndCachingTests(unittest.TestCase):
    def setUp(self):
        self.tints = []
        patcher = patch.object(
            composite_module,
            "tint_image",
            lambda image, r, g, b: self.tints.append((r, g, b)) or QImage(image),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def renderer(self, **kwargs):
        self.cache = _PixelCache(**kwargs)
        return CompositeRenderer(self.cache)

    def test_the_base_is_drawn_unshifted_over_a_white_paper_canvas(self):
        base = _split_base(216, 216, hole=(0, 0, 40, 40))
        renderer = self.renderer(
            images={"base.pdf": base, "overlay.pdf": _quadrants(20, 10)}
        )
        image = renderer.render_composite(_sheet(), None, 3.0, 0)
        # Exact seams of the base at x = 108 and y = 108 (outside the overlay rect).
        self.assertEqual(_rgb(image, 107, 200), (200, 0, 200))
        self.assertEqual(_rgb(image, 108, 200), (0, 200, 200))
        self.assertEqual(_rgb(image, 200, 107), (0, 0, 200))
        self.assertEqual(_rgb(image, 200, 108), (0, 200, 200))
        self.assertEqual(_rgb(image, 0, 108), (200, 0, 200))
        self.assertEqual(_rgb(image, 107, 215), (200, 0, 200))
        self.assertEqual(_rgb(image, 215, 215), (0, 200, 200))
        self.assertEqual(_rgb(image, 40, 40), (0, 200, 0))
        self.assertEqual(_rgb(image, 215, 0), (0, 0, 200))
        for point in ((0, 0), (20, 20), (39, 39), (0, 39), (39, 0)):
            colour = image.pixelColor(*point)
            self.assertEqual(
                (colour.red(), colour.green(), colour.blue(), colour.alpha()),
                (255, 255, 255, 255),
                point,
            )

    def test_frames_draw_the_base_unshifted_over_white_paper(self):
        base = _split_base(60, 60, hole=(50, 50, 60, 60))
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={"base.pdf": base, "overlay.pdf": _solid(30, 30, (255, 255, 0))},
        )
        image = renderer.render_composite_frame(
            _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)), 2.0, 10.0, 20.0, 30.0, 30.0, 0
        )
        # The overlay frame covers the top-left 30 px square exactly.
        for point in ((0, 0), (29, 29), (29, 0), (0, 29)):
            self.assertEqual(_rgb(image, *point), (255, 255, 0), point)
        for point in ((30, 30), (30, 0), (0, 30), (59, 59)):
            self.assertNotEqual(_rgb(image, *point), (255, 255, 0), point)
        self.assertEqual(_rgb(image, 29, 45), (200, 0, 200))
        self.assertEqual(_rgb(image, 30, 45), (0, 200, 200))
        self.assertEqual(_rgb(image, 45, 29), (0, 0, 200))
        self.assertEqual(_rgb(image, 45, 30), (0, 200, 200))
        self.assertEqual(_rgb(image, 49, 49), (0, 200, 200))
        for point in ((50, 50), (55, 55), (59, 59), (50, 59), (59, 50)):
            colour = image.pixelColor(*point)
            self.assertEqual(
                (colour.red(), colour.green(), colour.blue(), colour.alpha()),
                (255, 255, 255, 255),
                point,
            )
        no_overlay = self.renderer(
            frames={"base.pdf": base}, sizes={"overlay.pdf": (0.0, 0.0)}
        )
        plain = no_overlay.render_composite_frame(
            _sheet(image_path="base.pdf", overlay_image_path=""),
            2.0,
            10.0,
            20.0,
            30.0,
            30.0,
            0,
        )
        self.assertEqual(_rgb(plain, 29, 5), (0, 200, 0))
        self.assertEqual(_rgb(plain, 30, 5), (0, 0, 200))
        self.assertEqual(_rgb(plain, 5, 29), (0, 200, 0))
        self.assertEqual(_rgb(plain, 5, 30), (200, 0, 200))
        self.assertEqual(_rgb(plain, 49, 49), (0, 200, 200))
        self.assertEqual(_rgb(plain, 50, 50), (255, 255, 255))

    def test_a_frame_with_an_overlay_path_but_no_overlay_is_not_cached_as_complete(
        self,
    ):
        renderer = self.renderer(frames={"base.pdf": _solid(30, 30, (0, 0, 200))})
        page = _sheet(overlay_image_path="")
        renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 30.0, 30.0, 0)
        # Raster-or-PDF base without any overlay path: nothing to compose, so
        # the frame is incomplete and not cached.
        before = len(self.cache.calls)
        renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 30.0, 30.0, 0)
        self.assertEqual(len(self.cache.calls), 2 * before)

    def test_frames_over_a_raster_base_are_composed_directly_and_never_cached(self):
        for overlay in ("overlay.pdf", "overlay.tif"):
            with self.subTest(overlay=overlay):
                renderer = self.renderer(
                    sizes={overlay: (72.0, 72.0)},
                    images={overlay: _solid(72, 72, (255, 255, 0))},
                    frames={
                        "base.tif": _solid(30, 30, (0, 0, 200)),
                        overlay: _solid(30, 30, (255, 255, 0)),
                    },
                )
                page = _sheet(
                    image_path="base.tif",
                    overlay_image_path=overlay,
                    overlay_rect=(0.0, 0.0, 64.0, 64.0),
                )
                image = renderer.render_composite_frame(
                    page, 1.0, 0.0, 0.0, 30.0, 30.0, 0
                )
                self.assertIsNotNone(image)
                before = len(self.cache.calls)
                renderer.render_composite_frame(page, 1.0, 0.0, 0.0, 30.0, 30.0, 0)
                self.assertEqual(len(self.cache.calls), 2 * before)

    def test_overlay_only_canvases_of_nearby_scales_are_cached_separately(self):
        # Each page has one dimension that stays one pixel at both scales, so the
        # other dimension alone must tell the two canvases apart in the cache.
        for width, height, expected in (
            (10.0, 0.01, [(100, 1), (104, 1)]),
            (0.01, 10.0, [(1, 100), (1, 104)]),
        ):
            with self.subTest(width=width, height=height):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(4, 4)})
                page = _sheet(
                    width_pts=width,
                    height_pts=height,
                    overlay_rect=(0.0, 0.0, 8.0, 8.0),
                )
                sizes = []
                for scale in (10.0, 10.4):
                    image = renderer.render_overlay_only(page, scale)
                    sizes.append((image.width(), image.height()))
                self.assertEqual(sizes, expected)

    def test_frames_touching_the_page_edge_have_no_area(self):
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={
                "base.pdf": _solid(20, 20, (0, 0, 200)),
                "overlay.pdf": _solid(20, 20, (255, 255, 0)),
            },
        )
        page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        for frame in (
            (-10.0, 0.0, 10.0, 10.0),
            (0.0, -10.0, 10.0, 10.0),
            (72.0, 0.0, 10.0, 10.0),
            (0.0, 72.0, 10.0, 10.0),
        ):
            with self.subTest(frame=frame):
                self.assertIsNone(renderer.render_composite_frame(page, 1.0, *frame, 0))
        self.assertEqual(self.cache.calls, [])

    def test_overlay_frames_outside_the_overlay_rect_are_not_requested(self):
        page = _sheet(overlay_rect=(0.0, 0.0, 16.0, 16.0))
        # (frame, description): beyond the rect in x only, in y only, or in both.
        for frame in (
            (40.0, 40.0, 20.0, 20.0),
            (30.0, 5.0, 10.0, 8.0),
            (5.0, 30.0, 8.0, 10.0),
        ):
            with self.subTest(frame=frame):
                renderer = self.renderer(
                    sizes={"overlay.pdf": (72.0, 72.0)},
                    frames={
                        "base.pdf": _solid(20, 20, (0, 0, 200)),
                        "overlay.pdf": _solid(20, 20, (255, 255, 0)),
                    },
                )
                image = renderer.render_composite_frame(page, 1.0, *frame, 0)
                self.assertEqual([call[1] for call in self.cache.calls], ["base.pdf"])
                self.assertEqual(_rgb(image, 3, 3), (0, 0, 200))
                # No overlay was drawn, so the frame is incomplete and not cached.
                renderer.render_composite_frame(page, 1.0, *frame, 0)
                self.assertEqual(len(self.cache.calls), 2)

    def test_overlay_frames_scale_with_the_overlay_to_page_ratio(self):
        # A 144 pt source squeezed into the 72 pt rect: half size, so a 2x frame
        # needs the overlay rendered at 1x, over a source window of 2x the frame.
        renderer = self.renderer(
            sizes={"overlay.pdf": (144.0, 144.0)},
            frames={
                "base.pdf": _solid(60, 60, (0, 0, 200)),
                "overlay.pdf": _solid(60, 60, (255, 255, 0)),
            },
        )
        page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        renderer.render_composite_frame(page, 2.0, 10.0, 20.0, 30.0, 30.0, 0)
        self.assertEqual(
            self.cache.calls[1],
            ("frame", "overlay.pdf", 0, 1.0, 20.0, 40.0, 60.0, 60.0, 0, True),
        )

    def test_degenerate_overlay_sizes_fall_back_instead_of_dividing_by_zero(self):
        for size in ((0.0, 200.0), (200.0, 0.0), (-1.0, 200.0), (200.0, -1.0)):
            with self.subTest(size=size):
                renderer = self.renderer(
                    images={"overlay.tif": _quadrants(200, 200)},
                    sizes={"overlay.tif": size},
                    frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
                )
                image = renderer.render_composite_frame(
                    _sheet(overlay_image_path="overlay.tif"),
                    3.0,
                    0.0,
                    0.0,
                    72.0,
                    72.0,
                    0,
                )
                self.assertEqual(_rgb(image, 56, 56), (255, 0, 0))
        for rect in ((16.0, 16.0, 0.0, 16.0), (16.0, 16.0, 16.0, 0.0)):
            with self.subTest(rect=rect):
                renderer = self.renderer(
                    images={"overlay.tif": _quadrants(200, 200)},
                    sizes={"overlay.tif": (200.0, 200.0)},
                    frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
                )
                image = renderer.render_composite_frame(
                    _sheet(overlay_image_path="overlay.tif", overlay_rect=rect),
                    3.0,
                    0.0,
                    0.0,
                    72.0,
                    72.0,
                    0,
                )
                self.assertEqual(_rgb(image, 100, 100), (0, 200, 0))

    def test_a_raster_sub_frame_matches_the_same_region_of_the_full_page(self):
        def frames():
            return {"base.pdf": _solid(216, 216, (0, 200, 0))}

        full_renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames=frames(),
        )
        page = _sheet(overlay_image_path="overlay.tif")
        full = full_renderer.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 0)
        sub_renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(108, 108, (0, 200, 0))},
        )
        sub = sub_renderer.render_composite_frame(page, 3.0, 18.0, 18.0, 36.0, 36.0, 0)
        # Sub-frame origin is (54, 54) px of the full page; the seams of the
        # overlay quadrants lie at x = 108 and y = 81 there.
        for x, y in (
            (2, 2),
            (50, 2),
            (58, 2),
            (100, 2),
            (2, 24),
            (2, 30),
            (50, 40),
            (58, 40),
            (100, 50),
        ):
            self.assertEqual(_rgb(sub, x, y), _rgb(full, x + 54, y + 54), (x, y))
        self.assertEqual(_rgb(sub, 50, 20), (255, 0, 0))
        self.assertEqual(_rgb(sub, 58, 20), (0, 255, 0))
        self.assertEqual(_rgb(sub, 50, 40), (0, 0, 255))
        self.assertEqual(_rgb(sub, 58, 40), (255, 255, 0))

    def test_a_raster_overlay_frame_equals_the_overlay_only_canvas_inside_the_rect(
        self,
    ):
        overlay = _quadrants(200, 200)
        page = _sheet(overlay_image_path="overlay.tif")
        frame_renderer = self.renderer(
            images={"overlay.tif": overlay},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
        )
        frame = frame_renderer.render_composite_frame(
            page, 3.0, 0.0, 0.0, 72.0, 72.0, 0
        )
        canvas_renderer = self.renderer(images={"overlay.tif": overlay})
        canvas = canvas_renderer.render_overlay_only(page, 3.0)
        # Rect = canvas px x 54..162, y 54..108. Inside it (one pixel in from the
        # rect's own antialiased edge) the two canvases must agree pixel for pixel;
        # just outside it the frame shows the base and the canvas shows paper.
        for x in range(55, 161):
            for y in range(55, 107):
                self.assertEqual(_rgb(frame, x, y), _rgb(canvas, x, y), (x, y))
        self.assertEqual(_rgb(frame, 52, 80), (0, 200, 0))
        self.assertEqual(_rgb(canvas, 52, 80), (255, 255, 255))

    def test_a_raster_overlay_that_cannot_be_loaded_leaves_an_incomplete_frame(self):
        renderer = self.renderer(
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
        )
        page = _sheet(overlay_image_path="overlay.tif")
        image = renderer.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 0)
        self.assertEqual(_rgb(image, 100, 80), (0, 200, 0))
        before = len(self.cache.calls)
        renderer.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 0)
        self.assertEqual(len(self.cache.calls), 2 * before)

    def test_overlay_page_sizes_are_looked_up_for_page_zero(self):
        sizes = []
        for overlay in ("overlay.pdf", "overlay.tif"):
            renderer = self.renderer(
                images={overlay: _quadrants(200, 200)},
                sizes={overlay: (72.0, 72.0)},
                frames={
                    "base.pdf": _solid(60, 60, (0, 0, 200)),
                    overlay: _solid(60, 60, (255, 255, 0)),
                },
            )
            original = self.cache.get_page_size
            self.cache.get_page_size = lambda path, index, original=original: (
                sizes.append((path, index)) or original(path, index)
            )
            renderer.render_composite_frame(
                _sheet(overlay_image_path=overlay, overlay_rect=(0.0, 0.0, 64.0, 64.0)),
                1.0,
                0.0,
                0.0,
                30.0,
                30.0,
                0,
            )
        self.assertEqual(
            set(sizes), {("base.pdf", 0), ("overlay.pdf", 0), ("overlay.tif", 0)}
        )

    def test_a_rotated_overlay_has_antialiased_edges_over_the_base(self):
        renderer = self.renderer(
            images={
                "base.pdf": _solid(216, 216, (0, 200, 0)),
                "overlay.pdf": _solid(20, 20, (255, 0, 0)),
            }
        )
        image = renderer.render_composite(_sheet(overlay_rotation=0.5), None, 3.0, 0)
        blended = {
            _rgb(image, x, y)
            for x in range(216)
            for y in range(216)
            if _rgb(image, x, y) not in ((0, 200, 0), (255, 0, 0))
        }
        self.assertGreater(len(blended), 20)

    def test_a_raster_overlay_frame_crops_exactly_the_visible_source_window(self):
        recorded = []
        real_copy_region = composite_module.copy_region

        def recording_copy(image, left, top, width, height):
            recorded.append((left, top, width, height))
            return real_copy_region(image, left, top, width, height)

        # Rect = page pt x 18..54, y 18..36 over a 200 x 200 px source.
        for frame, expected in (
            ((0.0, 0.0, 72.0, 72.0), (0, 0, 200, 200)),
            ((18.0, 18.0, 36.0, 36.0), (0, 0, 200, 200)),
            ((36.0, 18.0, 18.0, 18.0), (100, 0, 100, 200)),
            ((18.0, 27.0, 36.0, 9.0), (0, 100, 200, 100)),
            ((18.0, 18.0, 36.0, 9.0), (0, 0, 200, 100)),
            ((27.0, 27.0, 9.0, 9.0), (50, 100, 50, 100)),
        ):
            with self.subTest(frame=frame):
                recorded.clear()
                renderer = self.renderer(
                    images={"overlay.tif": _quadrants(200, 200)},
                    sizes={"overlay.tif": (200.0, 200.0)},
                    frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
                )
                with patch.object(composite_module, "copy_region", recording_copy):
                    renderer.render_composite_frame(
                        _sheet(overlay_image_path="overlay.tif"), 3.0, *frame, 0
                    )
                self.assertEqual(recorded, [expected])

    def test_an_enlarged_raster_overlay_frame_is_smoothly_interpolated(self):
        overlay = QImage(2, 1, QImage.Format.Format_ARGB32)
        overlay.setPixelColor(0, 0, QColor(255, 0, 0))
        overlay.setPixelColor(1, 0, QColor(0, 0, 255))
        renderer = self.renderer(
            images={"overlay.tif": overlay},
            sizes={"overlay.tif": (2.0, 1.0)},
            frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
        )
        image = renderer.render_composite_frame(
            _sheet(
                overlay_image_path="overlay.tif", overlay_rect=(0.0, 0.0, 64.0, 64.0)
            ),
            3.0,
            0.0,
            0.0,
            72.0,
            72.0,
            0,
        )
        row = [_rgb(image, x, 100) for x in range(60, 160)]
        self.assertGreater(
            len(
                [
                    px
                    for px in row
                    if 0 < px[0] < _FULL_CHANNEL and 0 < px[2] < _FULL_CHANNEL
                ]
            ),
            20,
        )

    def test_one_pixel_wide_or_tall_overlays_are_drawn_by_the_canvas_and_the_composite(
        self,
    ):
        tall = QImage(1, 2, QImage.Format.Format_ARGB32)
        tall.setPixelColor(0, 0, QColor(255, 0, 0))
        tall.setPixelColor(0, 1, QColor(0, 0, 255))
        wide = QImage(2, 1, QImage.Format.Format_ARGB32)
        wide.setPixelColor(0, 0, QColor(255, 0, 0))
        wide.setPixelColor(1, 0, QColor(0, 0, 255))
        for label, overlay, probes in (
            ("1x2", tall, {(100, 60): (255, 0, 0), (100, 100): (0, 0, 255)}),
            ("2x1", wide, {(60, 80): (255, 0, 0), (160, 80): (0, 0, 255)}),
        ):
            with self.subTest(label):
                renderer = self.renderer(
                    images={
                        "overlay.pdf": overlay,
                        "base.pdf": _solid(216, 216, (0, 200, 0)),
                    }
                )
                canvas = renderer.render_overlay_only(_sheet(), 3.0)
                composite = renderer.render_composite(_sheet(uid="c"), None, 3.0, 0)
                for image in (canvas, composite):
                    for point, colour in probes.items():
                        self.assertEqual(_rgb(image, *point), colour, (label, point))

    def test_overlay_only_canvases_of_one_and_two_pixels_do_not_share_a_cache_entry(
        self,
    ):
        for width, height, expected in (
            (1.0, 0.01, [(1, 1), (2, 1)]),
            (0.01, 1.0, [(1, 1), (1, 2)]),
        ):
            with self.subTest(width=width, height=height):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(4, 4)})
                page = _sheet(
                    width_pts=width,
                    height_pts=height,
                    overlay_rect=(0.0, 0.0, 8.0, 8.0),
                )
                sizes = []
                for scale in (1.0, 2.0):
                    image = renderer.render_overlay_only(page, scale)
                    sizes.append((image.width(), image.height()))
                self.assertEqual(sizes, expected)

    def test_a_one_pixel_wide_visible_source_window_is_still_drawn(self):
        # Frame x 27.018..27.118 pt is source x 50.1..50.66 px of the 200 px source:
        # a single source column, in the red (upper-left) quadrant at rows 22..44.
        # The window is rounded outwards (floor left/top, ceil right/bottom), so it
        # is still cropped (not replaced by the whole-overlay fallback).
        recorded = []
        real_copy_region = composite_module.copy_region

        def recording_copy(image, left, top, width, height):
            recorded.append((left, top, width, height))
            return real_copy_region(image, left, top, width, height)

        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(1, 6, (0, 200, 0))},
        )
        with patch.object(composite_module, "copy_region", recording_copy):
            image = renderer.render_composite_frame(
                _sheet(overlay_image_path="overlay.tif"), 3.0, 27.018, 20.0, 0.1, 2.0, 0
            )
        self.assertEqual(recorded, [(50, 22, 1, 23)])
        colours = {_rgb(image, 0, y) for y in range(image.height())}
        self.assertIn((255, 0, 0), colours)
        self.assertNotIn((0, 200, 0), colours)

    def test_a_one_pixel_tall_visible_source_window_is_still_cropped(self):
        # Frame y 27.045..27.075 pt is source y 100.5..100.83 px: one source row.
        recorded = []
        real_copy_region = composite_module.copy_region

        def recording_copy(image, left, top, width, height):
            recorded.append((left, top, width, height))
            return real_copy_region(image, left, top, width, height)

        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(6, 1, (0, 200, 0))},
        )
        with patch.object(composite_module, "copy_region", recording_copy):
            image = renderer.render_composite_frame(
                _sheet(overlay_image_path="overlay.tif"),
                3.0,
                20.0,
                27.045,
                2.0,
                0.03,
                0,
            )
        self.assertEqual(recorded, [(11, 100, 12, 1)])
        self.assertEqual((image.width(), image.height()), (6, 1))

    def test_a_source_window_beyond_the_decoded_image_leaves_an_incomplete_frame(self):
        # The size lookup says 200x200 but only 100x100 pixels were decoded, so
        # the right half of the rect has no pixels to crop.
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(100, 100)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(30, 30, (0, 200, 0))},
        )
        page = _sheet(overlay_image_path="overlay.tif")
        image = renderer.render_composite_frame(page, 3.0, 40.0, 20.0, 10.0, 10.0, 0)
        self.assertEqual(_rgb(image, 15, 15), (0, 200, 0))
        before = len(self.cache.calls)
        renderer.render_composite_frame(page, 3.0, 40.0, 20.0, 10.0, 10.0, 0)
        self.assertEqual(len(self.cache.calls), 2 * before)

    def test_the_raster_crop_scales_the_source_window_by_the_native_render_scale(self):
        recorded = []
        real_copy_region = composite_module.copy_region

        def recording_copy(image, left, top, width, height):
            recorded.append((left, top, width, height))
            return real_copy_region(image, left, top, width, height)

        with patch.object(composite_module, "RASTER_NATIVE_RENDER_SCALE", 2.0):
            for frame, expected in (
                ((36.0, 18.0, 18.0, 18.0), (200, 0, 200, 400)),
                ((18.0, 27.0, 36.0, 9.0), (0, 200, 400, 200)),
                ((27.0, 27.0, 9.0, 9.0), (100, 200, 100, 200)),
            ):
                with self.subTest(frame=frame):
                    recorded.clear()
                    renderer = self.renderer(
                        images={"overlay.tif": _quadrants(400, 400)},
                        sizes={"overlay.tif": (200.0, 200.0)},
                        frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
                    )
                    with patch.object(composite_module, "copy_region", recording_copy):
                        renderer.render_composite_frame(
                            _sheet(overlay_image_path="overlay.tif"), 3.0, *frame, 0
                        )
                    self.assertEqual(recorded, [expected])
                    self.assertIn(
                        ("page", "overlay.tif", 0, 2.0, 0, True), self.cache.calls
                    )

    def test_a_non_square_frame_keeps_the_size_of_its_base_frame(self):
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(216, 108, (0, 200, 0))},
        )
        image = renderer.render_composite_frame(
            _sheet(overlay_image_path="overlay.tif"), 3.0, 0.0, 0.0, 72.0, 36.0, 0
        )
        self.assertEqual((image.width(), image.height()), (216, 108))
        self.assertEqual(_rgb(image, 5, 5), (0, 200, 0))
        self.assertEqual(_rgb(image, 56, 56), (255, 0, 0))
        self.assertEqual(_rgb(image, 160, 56), (0, 255, 0))
        self.assertEqual(_rgb(image, 205, 100), (0, 200, 0))

    def test_the_fallback_overlay_moves_by_the_frame_origin_on_each_axis(self):
        # The frame starts 9 pt right and 18 pt below the sheet origin, the overlay
        # rect at (18, 18) pt: the red quadrant starts 9 pt (27 px) from the left
        # edge of the frame and flush with its top edge.
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (0.0, 0.0)},
            frames={"base.pdf": _solid(108, 54, (0, 200, 0))},
        )
        image = renderer.render_composite_frame(
            _sheet(overlay_image_path="overlay.tif"), 3.0, 9.0, 18.0, 36.0, 18.0, 0
        )
        self.assertEqual(_rgb(image, 5, 5), (0, 200, 0))
        self.assertEqual(_rgb(image, 30, 5), (255, 0, 0))
        self.assertEqual(_rgb(image, 100, 5), (0, 255, 0))
        self.assertEqual(_rgb(image, 30, 45), (0, 0, 255))
        self.assertEqual(_rgb(image, 100, 45), (255, 255, 0))

    def test_a_non_uniformly_squeezed_overlay_is_rendered_at_its_larger_axis_scale(
        self,
    ):
        # A 200 x 100 pt source squeezed into a 72 x 72 pt rect is 0.36 wide and
        # 0.72 tall per source point: the sharper axis (0.72 * 3.0 = 2.16) decides.
        renderer = self.renderer(
            sizes={"overlay.pdf": (200.0, 100.0)},
            frames={
                "base.pdf": _solid(216, 216, (0, 200, 0)),
                "overlay.pdf": _solid(216, 216, (255, 255, 0)),
            },
        )
        renderer.render_composite_frame(
            _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)), 3.0, 0.0, 0.0, 72.0, 72.0, 0
        )
        requested = [call for call in self.cache.calls if call[1] == "overlay.pdf"]
        self.assertEqual(len(requested), 1)
        self.assertAlmostEqual(requested[0][3], 2.16, places=2)

    def test_overlay_only_cache_key_rounds_the_page_height_and_width_like_the_canvas(
        self,
    ):
        # 72.6 pt is 218 px at 3.0 but 217 px at 2.99: two different canvases.
        for width, height, expected in (
            (72.6, 10.0, [(218, 30), (217, 30)]),
            (10.0, 72.6, [(30, 218), (30, 217)]),
        ):
            with self.subTest(width=width, height=height):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(4, 4)})
                page = _sheet(
                    width_pts=width,
                    height_pts=height,
                    overlay_rect=(0.0, 0.0, 8.0, 8.0),
                )
                sizes = []
                for scale in (3.0, 2.99):
                    image = renderer.render_overlay_only(page, scale)
                    sizes.append((image.width(), image.height()))
                self.assertEqual(sizes, expected)

    def test_overlay_rects_thinner_than_a_pixel_are_still_drawn(self):
        # 0.2 units are 0.225 pt, i.e. 0.675 canvas px at 3.0: the partly covered
        # pixel must blend the overlay colour into the paper.
        for label, rect, probe in (
            ("narrow", (16.0, 16.0, 0.2, 16.0), (54, 80)),
            ("short", (16.0, 16.0, 16.0, 0.2), (80, 54)),
        ):
            with self.subTest(label):
                renderer = self.renderer(
                    images={"overlay.pdf": _solid(4, 4, (255, 0, 0))}
                )
                canvas = renderer.render_overlay_only(_sheet(overlay_rect=rect), 3.0)
                red, green, blue = _rgb(canvas, *probe)
                self.assertEqual(red, 255)
                self.assertLess(green, 255)
                self.assertLess(blue, 255)

    def test_frames_thinner_than_a_point_are_still_rendered(self):
        for frame, size in (
            ((0.0, 0.0, 0.5, 10.0), (2, 30)),
            ((0.0, 0.0, 10.0, 0.5), (30, 2)),
        ):
            with self.subTest(frame=frame):
                renderer = self.renderer(
                    sizes={"overlay.pdf": (72.0, 72.0)},
                    frames={
                        "base.pdf": _solid(*size, (0, 0, 200)),
                        "overlay.pdf": _solid(*size, (255, 255, 0)),
                    },
                )
                image = renderer.render_composite_frame(
                    _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)), 3.0, *frame, 0
                )
                self.assertEqual((image.width(), image.height()), size)
                self.assertEqual(
                    [call[1] for call in self.cache.calls], ["base.pdf", "overlay.pdf"]
                )

    def test_raster_overlays_of_one_unit_are_cropped_not_treated_as_unknown(self):
        # A source of exactly 1 x 1 and an overlay rect of well under one point are
        # valid geometry: the frame crops the source (a "page" request) instead of
        # falling back to the whole tinted overlay (a "tinted" request).
        for label, image, size, rect in (
            ("one unit source", _solid(1, 1, (255, 0, 0)), (1.0, 1.0), None),
            (
                "sub point rect",
                _solid(10, 10, (255, 0, 0)),
                (10.0, 10.0),
                (16.0, 16.0, 0.5, 0.5),
            ),
        ):
            with self.subTest(label):
                renderer = self.renderer(
                    images={"overlay.tif": image},
                    sizes={"overlay.tif": size},
                    frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
                )
                overrides = {} if rect is None else {"overlay_rect": rect}
                composite = renderer.render_composite_frame(
                    _sheet(overlay_image_path="overlay.tif", **overrides),
                    3.0,
                    0.0,
                    0.0,
                    72.0,
                    72.0,
                    0,
                )
                self.assertIsNotNone(composite)
                kinds = [call[0] for call in self.cache.calls]
                self.assertEqual(kinds, ["frame", "page"])

    def test_overlay_frames_left_of_or_above_the_overlay_rect_are_not_requested(self):
        # The overlay rect covers x 18..54 pt and y 18..36 pt of the 72 pt sheet.
        # A PDF overlay is not requested at all; a raster overlay degrades to the
        # whole tinted overlay (never to a cropped window of the source).
        for overlay, expected_requests in (
            ("overlay.pdf", ["frame"]),
            ("overlay.tif", ["frame", "tinted"]),
        ):
            for frame in ((0.0, 0.0, 10.0, 72.0), (0.0, 0.0, 72.0, 10.0)):
                with self.subTest(overlay=overlay, frame=frame):
                    renderer = self.renderer(
                        images={"overlay.tif": _quadrants(200, 200)},
                        sizes={overlay: (200.0, 200.0)},
                        frames={
                            "base.pdf": _solid(30, 30, (0, 0, 200)),
                            "overlay.pdf": _solid(30, 30, (255, 255, 0)),
                        },
                    )
                    page = _sheet(overlay_image_path=overlay)
                    image = renderer.render_composite_frame(page, 1.0, *frame, 0)
                    self.assertEqual(
                        [call[0] for call in self.cache.calls], expected_requests
                    )
                    self.assertEqual(self.cache.calls[0][1], "base.pdf")
                    self.assertEqual(_rgb(image, 3, 3), (0, 0, 200))
                    # Nothing was drawn, so the frame is incomplete and not cached.
                    renderer.render_composite_frame(page, 1.0, *frame, 0)
                    self.assertEqual(len(self.cache.calls), 2 * len(expected_requests))

    def test_the_raster_crop_rounds_scaled_window_edges_outwards(self):
        # At a native scale of 1.5 the window edges fall on half pixels: the left
        # and top edges round down, the right and bottom edges round up.
        recorded = []
        real_copy_region = composite_module.copy_region

        def recording_copy(image, left, top, width, height):
            recorded.append((left, top, width, height))
            return real_copy_region(image, left, top, width, height)

        # Source window x 51..53 px, y 23..49 px of the 200 px source (rect scale
        # 0.18 x 0.09 pt/px), i.e. x 76.5..79.5 and y 34.5..73.5 px at 1.5x.
        with patch.object(composite_module, "RASTER_NATIVE_RENDER_SCALE", 1.5):
            renderer = self.renderer(
                images={"overlay.tif": _quadrants(300, 300)},
                sizes={"overlay.tif": (200.0, 200.0)},
                frames={"base.pdf": _solid(1, 7, (0, 200, 0))},
            )
            with patch.object(composite_module, "copy_region", recording_copy):
                renderer.render_composite_frame(
                    _sheet(overlay_image_path="overlay.tif"),
                    3.0,
                    27.2,
                    20.1,
                    0.25,
                    2.3,
                    0,
                )
        self.assertEqual(recorded, [(76, 34, 4, 40)])

    def test_overlay_frame_helpers_leave_the_callers_painter_state_untouched(self):
        # Each helper draws under its own transform; the painter it was handed must
        # come back with the transform it had (the caller may keep drawing).
        page_pdf = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        page_tif = _sheet(overlay_image_path="overlay.tif")
        cases = (
            ("pdf frame", "_draw_overlay_pdf_frame", page_pdf, "overlay.pdf", True),
            (
                "raster frame",
                "_draw_overlay_raster_frame",
                page_tif,
                "overlay.tif",
                True,
            ),
        )
        for label, method, page, overlay, expected_drawn in cases:
            with self.subTest(label):
                renderer = self.renderer(
                    images={"overlay.tif": _quadrants(200, 200)},
                    sizes={overlay: (200.0, 200.0)},
                    frames={"overlay.pdf": _solid(216, 216, (255, 255, 0))},
                )
                canvas = _solid(216, 216, (0, 200, 0))
                painter = QPainter(canvas)
                marker = QtGui.QTransform()
                marker.translate(3.0, 5.0)
                painter.setTransform(marker)
                try:
                    drawn = getattr(renderer, method)(
                        painter, page, 3.0, 0.0, 0.0, 72.0, 72.0, 0
                    )
                    after = painter.transform()
                finally:
                    painter.end()
                self.assertIs(drawn, expected_drawn)
                self.assertEqual(after, marker)
                self.assertNotEqual(_rgb(canvas, 100, 100), (0, 200, 0))
        # The whole-overlay fallback (overlay size unknown) restores it too.
        renderer = self.renderer(images={"overlay.tif": _quadrants(200, 200)})
        canvas = _solid(216, 216, (0, 200, 0))
        painter = QPainter(canvas)
        marker = QtGui.QTransform()
        marker.translate(3.0, 5.0)
        painter.setTransform(marker)
        try:
            drawn = renderer._draw_overlay_raster_frame(
                painter, page_tif, 3.0, 0.0, 0.0, 72.0, 72.0, 0
            )
            after = painter.transform()
        finally:
            painter.end()
        self.assertFalse(drawn)
        self.assertEqual(after, marker)
        self.assertNotEqual(_rgb(canvas, 100, 100), (0, 200, 0))

    def test_a_source_window_that_cannot_be_copied_leaves_an_incomplete_frame(self):
        # copy_region only returns a null image when memory runs out; the frame
        # keeps the base, is flagged incomplete and is therefore not cached.
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": _solid(216, 216, (0, 200, 0))},
        )
        page = _sheet(overlay_image_path="overlay.tif")
        with patch.object(composite_module, "copy_region", lambda *_args: QImage()):
            image = renderer.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 0)
        self.assertEqual(_rgb(image, 56, 56), (0, 200, 0))
        before = len(self.cache.calls)
        with patch.object(composite_module, "copy_region", lambda *_args: QImage()):
            renderer.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 0)
        self.assertEqual(len(self.cache.calls), 2 * before)


class _RecordingPainter:
    """Painter stand-in that only logs which drawing calls it receives."""

    def __init__(self):
        self.calls = []

    def save(self):
        self.calls.append("save")

    def restore(self):
        self.calls.append("restore")

    def setTransform(self, *_args):
        self.calls.append("setTransform")

    def drawImage(self, *_args):
        self.calls.append("drawImage")


def _cancel_from(checkpoint):
    """Cancellation callback that is true from its ``checkpoint``-th call on."""
    checks = [0]

    def cancelled():
        checks[0] += 1
        return checks[0] >= checkpoint

    cancelled.checks = checks
    return cancelled


class _EditingPageCache(_PixelCache):
    """Runs ``edit`` once, when the renderer first asks for a source image."""

    def __init__(self, edit, **kwargs):
        super().__init__(**kwargs)
        self._edit = edit
        self.edited = False

    def _once(self):
        if not self.edited:
            self.edited = True
            self._edit()

    def get_page(self, *args, **kwargs):
        self._once()
        return super().get_page(*args, **kwargs)

    def get_tinted_page(self, *args, **kwargs):
        self._once()
        return super().get_tinted_page(*args, **kwargs)

    def get_frame(self, *args, **kwargs):
        self._once()
        return super().get_frame(*args, **kwargs)


class CompositeRendererSecondPassTests(unittest.TestCase):
    """Second-pass audit (A2g): gaps found by the mutation sweep of the module."""

    def setUp(self):
        self.tints = []

        def recording_tint(image, red, green, blue):
            self.tints.append((red, green, blue))
            return QImage(image)

        tint_patcher = patch.object(composite_module, "tint_image", recording_tint)
        tint_patcher.start()
        self.addCleanup(tint_patcher.stop)
        self.copies = []
        original_copy = composite_module.copy_region

        def recording_copy(image, left, top, width, height):
            self.copies.append((left, top, width, height))
            return original_copy(image, left, top, width, height)

        copy_patcher = patch.object(composite_module, "copy_region", recording_copy)
        copy_patcher.start()
        self.addCleanup(copy_patcher.stop)
        # Painters (and the canvases under them) outlive a failing assertion, and
        # every painter ends before its canvas can be released.
        self._painted = []
        self.addCleanup(self._release_painters)

    def _release_painters(self):
        for painter, _canvas in reversed(self._painted):
            if painter.isActive():
                painter.end()
        self._painted.clear()

    def renderer(self, **kwargs):
        self.cache = _PixelCache(**kwargs)
        return CompositeRenderer(self.cache)

    @staticmethod
    def canvas(colour=(0, 200, 0)):
        return _solid(216, 216, colour)

    # -- a render request works on the page as it was when it was asked ------
    def _render_while_the_page_is_edited(self, render):
        """Edit the caller's page (and its rect list) after the request was made."""
        rect = [16.0, 16.0, 32.0, 16.0]
        page = _sheet(overlay_rect=rect)

        def edit():
            rect[:] = [100.0, 100.0, 10.0, 10.0]
            page.overlay_rotation = 1.0

        cache = _EditingPageCache(
            edit,
            images={"base.pdf": self.canvas(), "overlay.pdf": _quadrants(20, 10)},
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={
                "base.pdf": self.canvas(),
                "overlay.pdf": self.canvas((255, 255, 0)),
            },
        )
        image = render(CompositeRenderer(cache), page)
        self.assertTrue(cache.edited)
        self.assertEqual(rect, [100.0, 100.0, 10.0, 10.0])
        self.assertIsNotNone(image)
        self.assertEqual(len(cache._composite_cache), 1)
        return image, cache

    def test_composite_renders_the_page_as_it_was_when_requested(self):
        image, cache = self._render_while_the_page_is_edited(
            lambda renderer, page: renderer.render_composite(page, None, 3.0, 0)
        )
        self.assertEqual(_rgb(image, 56, 56), (255, 0, 0))
        self.assertEqual(_rgb(image, 160, 106), (255, 255, 0))
        self.assertEqual(_rgb(image, 5, 5), (0, 200, 0))
        unedited = _sheet(overlay_rect=(16.0, 16.0, 32.0, 16.0))
        self.assertIs(
            CompositeRenderer(cache).render_composite(unedited, None, 3.0, 0), image
        )

    def test_overlay_only_renders_the_page_as_it_was_when_requested(self):
        image, cache = self._render_while_the_page_is_edited(
            lambda renderer, page: renderer.render_overlay_only(page, 3.0)
        )
        self.assertEqual(_rgb(image, 56, 56), (255, 0, 0))
        self.assertEqual(_rgb(image, 160, 106), (255, 255, 0))
        self.assertEqual(_rgb(image, 5, 5), (255, 255, 255))
        unedited = _sheet(overlay_rect=(16.0, 16.0, 32.0, 16.0))
        self.assertIs(
            CompositeRenderer(cache).render_overlay_only(unedited, 3.0), image
        )

    def test_composite_frame_renders_the_page_as_it_was_when_requested(self):
        frame = (3.0, 0.0, 0.0, 72.0, 72.0, 0)
        image, cache = self._render_while_the_page_is_edited(
            lambda renderer, page: renderer.render_composite_frame(page, *frame)
        )
        self.assertEqual(_rgb(image, 100, 80), (255, 255, 0))
        self.assertEqual(_rgb(image, 5, 5), (0, 200, 0))
        unedited = _sheet(overlay_rect=(16.0, 16.0, 32.0, 16.0))
        self.assertIs(
            CompositeRenderer(cache).render_composite_frame(unedited, *frame), image
        )

    # -- the in-flight wait is on unless a caller opts out ----------------------
    def test_requests_wait_for_in_flight_work_by_default(self):
        renderer = self.renderer(
            images={
                "base.pdf": self.canvas(),
                "overlay.pdf": _quadrants(20, 10),
                "overlay.tif": _quadrants(200, 200),
            },
            sizes={"overlay.pdf": (72.0, 72.0), "overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": self.canvas(), "overlay.pdf": self.canvas()},
        )
        pdf_page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        tif_page = _sheet(overlay_image_path="overlay.tif")
        frame = (3.0, 0.0, 0.0, 72.0, 72.0, 0)
        canvas = self.canvas()
        painter = QPainter(canvas)
        self._painted.append((painter, canvas))
        actions = {
            "composite": lambda: renderer.render_composite(pdf_page, None, 3.0, 0),
            "pdf frame": lambda: renderer.render_composite_frame(pdf_page, *frame),
            "raster frame": lambda: renderer.render_composite_frame(tif_page, *frame),
            "frame sources": lambda: renderer._render_composite_frame_sources(
                pdf_page, *frame
            ),
            "pdf overlay frame": lambda: renderer._draw_overlay_pdf_frame(
                painter, pdf_page, *frame
            ),
            "raster overlay frame": lambda: renderer._draw_overlay_raster_frame(
                painter, tif_page, *frame
            ),
            "raster fallback": lambda: renderer._draw_overlay_raster_fallback(
                painter, tif_page, 3.0, 0.0, 0.0, 0
            ),
        }
        waits = {}
        try:
            for label, action in actions.items():
                self.cache.calls.clear()
                action()
                waits[label] = [call[-1] for call in self.cache.calls]
        finally:
            painter.end()
        self.assertEqual(
            waits,
            {
                "composite": [True, True],
                "pdf frame": [True, True],
                "raster frame": [True, True],
                "frame sources": [True, True],
                "pdf overlay frame": [True],
                "raster overlay frame": [True],
                "raster fallback": [True],
            },
        )

    # -- internal results: the image and the "complete" flag --------------------
    def test_composite_sources_without_a_base_are_neither_an_image_nor_complete(self):
        renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
        self.assertEqual(
            renderer._render_composite_sources(_sheet(), 3.0, 0, None, True),
            (None, False),
        )
        self.assertEqual([call[0] for call in self.cache.calls], ["tinted"])

    def test_overlay_canvas_without_a_usable_overlay_is_not_an_image(self):
        for label, images in (("missing", {}), ("null", {"overlay.pdf": QImage()})):
            with self.subTest(label):
                renderer = self.renderer(images=images)
                self.assertEqual(
                    renderer._render_overlay_canvas(_sheet(), 3.0, None), (None, False)
                )
                self.assertEqual(
                    renderer._render_overlay_canvas(_sheet(), 3.0, (80, 80, 255)),
                    (None, False),
                )
                self.assertIsNone(renderer.render_overlay_only(_sheet(), 3.0))
                self.assertEqual(len(self.cache._composite_cache), 0)

    def test_composite_frame_sources_report_why_nothing_complete_was_drawn(self):
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={"base.pdf": _solid(30, 30, (0, 0, 200))},
        )
        page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        for frame in (
            (0.0, 0.0, 0.0, 30.0),
            (0.0, 0.0, 30.0, 0.0),
            (0.0, 0.0, -5.0, 30.0),
            (0.0, 0.0, 30.0, -5.0),
            (100.0, 0.0, 30.0, 30.0),
            (0.0, 100.0, 30.0, 30.0),
        ):
            with self.subTest(frame=frame):
                result = renderer._render_composite_frame_sources(page, 1.0, *frame, 0)
                self.assertEqual(result, (None, False))
                self.assertIs(result[1], False)
        self.assertEqual(self.cache.calls, [])
        # A missing base frame is "nothing", and the overlay is never requested.
        gone = self.renderer(sizes={"overlay.pdf": (72.0, 72.0)})
        result = gone._render_composite_frame_sources(
            page, 1.0, 0.0, 0.0, 30.0, 30.0, 0
        )
        self.assertEqual(result, (None, False))
        self.assertIs(result[1], False)
        self.assertEqual([call[0] for call in self.cache.calls], ["frame"])

    def test_a_frame_without_an_overlay_path_is_the_incomplete_base_and_asks_nothing_more(
        self,
    ):
        for overlay in ("", None):
            with self.subTest(overlay=overlay):
                self.tints.clear()
                renderer = self.renderer(
                    frames={"base.pdf": _solid(30, 30, (0, 0, 200))}
                )
                image, complete = renderer._render_composite_frame_sources(
                    _sheet(overlay_image_path=overlay), 1.0, 0.0, 0.0, 30.0, 30.0, 0
                )
                self.assertIs(complete, False)
                self.assertEqual(_rgb(image, 15, 15), (0, 0, 200))
                self.assertEqual(
                    self.cache.calls,
                    [("frame", "base.pdf", 0, 1.0, 0.0, 0.0, 30.0, 30.0, 0, True)],
                )
                self.assertEqual(self.tints, [(255, 80, 80)])

    def test_a_frame_with_a_drawn_overlay_is_flagged_complete(self):
        renderer = self.renderer(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.pdf": (72.0, 72.0), "overlay.tif": (200.0, 200.0)},
            frames={"base.pdf": self.canvas(), "overlay.pdf": self.canvas()},
        )
        for overlay in ("overlay.pdf", "overlay.tif"):
            with self.subTest(overlay=overlay):
                _image_out, complete = renderer._render_composite_frame_sources(
                    _sheet(overlay_image_path=overlay, overlay_rect=(0, 0, 64, 64)),
                    3.0,
                    0.0,
                    0.0,
                    72.0,
                    72.0,
                    0,
                )
                self.assertIs(complete, True)

    # -- which frames take the shared cache ----------------------------------
    def test_only_pdf_bases_with_pdf_or_tiff_overlays_use_the_shared_frame_cache(self):
        for overlay, cached in (
            ("overlay.pdf", True),
            ("overlay.tif", True),
            ("overlay.TIFF", True),
            ("overlay.png", False),
            ("overlay.jpg", False),
        ):
            with self.subTest(overlay=overlay):
                renderer = self.renderer(
                    images={overlay: _quadrants(200, 200)},
                    sizes={overlay: (200.0, 200.0)},
                    frames={
                        "base.pdf": _solid(30, 30, (0, 0, 200)),
                        overlay: self.canvas(),
                    },
                )
                page = _sheet(overlay_image_path=overlay)
                with patch.object(
                    self.cache, "get_composite", wraps=self.cache.get_composite
                ) as get_composite:
                    first = renderer.render_composite_frame(
                        page, 1.0, 0.0, 0.0, 30.0, 30.0, 0
                    )
                    again = renderer.render_composite_frame(
                        page, 1.0, 0.0, 0.0, 30.0, 30.0, 0
                    )
                self.assertIsNotNone(first)
                self.assertEqual(get_composite.call_count, 2 if cached else 0)
                self.assertEqual(len(self.cache._composite_cache), 1 if cached else 0)
                if cached:
                    self.assertIs(again, first)
                else:
                    self.assertIsNot(again, first)

    def test_a_frame_off_the_page_never_reaches_the_shared_cache(self):
        renderer = self.renderer(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={"base.pdf": self.canvas(), "overlay.pdf": self.canvas()},
        )
        with patch.object(
            self.cache, "get_composite", wraps=self.cache.get_composite
        ) as get_composite:
            for frame in ((200.0, 0.0, 10.0, 10.0), (0.0, 0.0, 0.0, 10.0)):
                self.assertIsNone(
                    renderer.render_composite_frame(_sheet(), 1.0, *frame, 0)
                )
        get_composite.assert_not_called()

    # -- overlay drawing guards -----------------------------------------------
    def test_an_overlay_with_a_zero_side_is_not_drawn_instead_of_dividing_by_it(self):
        renderer = CompositeRenderer(_PixelCache())
        for size in ((0, 5), (5, 0), (0, 0)):
            with self.subTest(size=size):
                painter = _RecordingPainter()
                renderer._draw_overlay_image(
                    painter,
                    QImage(*size, QImage.Format.Format_ARGB32),
                    _sheet(),
                    216,
                    216,
                )
                self.assertEqual(painter.calls, [])

    def test_a_rect_without_area_is_not_drawn_at_all(self):
        renderer = CompositeRenderer(_PixelCache())
        for rect in (
            (16.0, 16.0, 0.0, 16.0),
            (16.0, 16.0, 16.0, 0.0),
            (16.0, 16.0, -0.2, 16.0),
            (16.0, 16.0, 16.0, -0.2),
            (16.0, 16.0, -32.0, 16.0),
        ):
            with self.subTest(rect=rect):
                painter = _RecordingPainter()
                renderer._draw_overlay_image(
                    painter, _quadrants(20, 10), _sheet(overlay_rect=rect), 216, 216
                )
                self.assertEqual(painter.calls, [])
        painter = _RecordingPainter()
        renderer._draw_overlay_image(painter, _quadrants(20, 10), _sheet(), 216, 216)
        self.assertEqual(
            painter.calls, ["save", "setTransform", "drawImage", "restore"]
        )

    def test_a_barely_mirrored_rect_leaves_the_paper_and_the_base_untouched(self):
        for rect in ((16.0, 16.0, -0.2, 16.0), (16.0, 16.0, 16.0, -0.2)):
            with self.subTest(rect=rect):
                renderer = self.renderer(
                    images={
                        "overlay.pdf": _solid(20, 10, (255, 0, 0)),
                        "base.pdf": self.canvas(),
                    }
                )
                canvas = renderer.render_overlay_only(_sheet(overlay_rect=rect), 3.0)
                self.assertEqual(canvas, self.canvas((255, 255, 255)))
                composite = renderer.render_composite(
                    _sheet(overlay_rect=rect), None, 3.0, 0
                )
                self.assertEqual(composite, self.canvas())

    def test_overlay_only_canvases_with_the_same_pixel_size_share_one_entry(self):
        # The canvas size is the cache's only record of the scale, so scales that
        # round to the same canvas (even a sub-half-pixel one that is raised to
        # one pixel) must hit the same entry, one dimension at a time.
        for width, height in ((0.49, 10.0), (10.0, 0.49)):
            with self.subTest(width=width, height=height):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(4, 4)})
                page = _sheet(
                    width_pts=width, height_pts=height, overlay_rect=(0, 0, 8, 8)
                )
                first = renderer.render_overlay_only(page, 1.0)
                second = renderer.render_overlay_only(page, 1.04)
                self.assertEqual(
                    (first.width(), first.height()),
                    (second.width(), second.height()),
                )
                self.assertIs(first, second)

    # -- the overlay frame helpers, one outcome at a time -----------------------
    def _drawing(self, **kwargs):
        """Renderer, a painter over a green 216 px canvas and that canvas."""
        renderer = self.renderer(**kwargs)
        canvas = self.canvas()
        painter = QPainter(canvas)
        self._painted.append((painter, canvas))
        marker = QtGui.QTransform()
        marker.translate(3.0, 5.0)
        painter.setTransform(marker)
        return renderer, painter, canvas, marker

    def _assert_nothing_was_drawn(self, painter, canvas, marker):
        self.assertEqual(painter.transform(), marker)
        painter.end()
        self.assertEqual(canvas, self.canvas())

    def test_a_pdf_overlay_frame_of_unknown_size_is_not_drawn(self):
        renderer, painter, canvas, marker = self._drawing(
            frames={"overlay.pdf": self.canvas((255, 255, 0))}
        )
        drawn = renderer._draw_overlay_pdf_frame(
            painter, _sheet(overlay_rect=(0, 0, 64, 64)), 3.0, 0.0, 0.0, 72.0, 72.0, 0
        )
        self.assertIs(drawn, False)
        self._assert_nothing_was_drawn(painter, canvas, marker)
        self.assertEqual(self.cache.calls, [])

    def test_a_pdf_overlay_frame_that_cannot_be_rendered_is_not_drawn(self):
        renderer, painter, canvas, marker = self._drawing(
            sizes={"overlay.pdf": (72.0, 72.0)}
        )
        drawn = renderer._draw_overlay_pdf_frame(
            painter, _sheet(overlay_rect=(0, 0, 64, 64)), 3.0, 0.0, 0.0, 72.0, 72.0, 0
        )
        self.assertIs(drawn, False)
        self._assert_nothing_was_drawn(painter, canvas, marker)
        self.assertEqual(
            self.cache.calls,
            [("frame", "overlay.pdf", 0, 3.0, 0.0, 0.0, 72.0, 72.0, 0, True)],
        )
        self.assertEqual(self.tints, [])

    def test_a_pdf_overlay_frame_is_dropped_when_cancelled_after_it_was_rendered(self):
        renderer, painter, canvas, marker = self._drawing(
            sizes={"overlay.pdf": (72.0, 72.0)},
            frames={"overlay.pdf": self.canvas((255, 255, 0))},
        )
        cancelled = _cancel_from(1)
        drawn = renderer._draw_overlay_pdf_frame(
            painter,
            _sheet(overlay_rect=(0, 0, 64, 64)),
            3.0,
            0.0,
            0.0,
            72.0,
            72.0,
            0,
            cancelled,
        )
        self.assertIs(drawn, False)
        self.assertEqual(cancelled.checks, [1])
        self.assertEqual(self.tints, [])
        self._assert_nothing_was_drawn(painter, canvas, marker)

    def test_a_raster_overlay_frame_checks_for_cancellation_before_and_after_the_crop(
        self,
    ):
        images = {"overlay.tif": _quadrants(200, 200)}
        sizes = {"overlay.tif": (200.0, 200.0)}
        page = _sheet(overlay_image_path="overlay.tif")
        for checkpoint, expected_calls, expected_crops in (
            (1, [], 0),
            (2, [("page", "overlay.tif", 0, 1.0, 0, True)], 1),
        ):
            with self.subTest(checkpoint=checkpoint):
                self.tints.clear()
                self.copies.clear()
                renderer, painter, canvas, marker = self._drawing(
                    images=images, sizes=sizes
                )
                cancelled = _cancel_from(checkpoint)
                drawn = renderer._draw_overlay_raster_frame(
                    painter, page, 3.0, 0.0, 0.0, 72.0, 72.0, 0, cancelled
                )
                self.assertIs(drawn, False)
                self.assertEqual(cancelled.checks, [checkpoint])
                self.assertEqual(self.cache.calls, expected_calls)
                self.assertEqual(len(self.copies), expected_crops)
                self.assertEqual(self.tints, [])
                self._assert_nothing_was_drawn(painter, canvas, marker)

    def test_a_raster_overlay_frame_without_its_source_image_is_not_drawn(self):
        renderer, painter, canvas, marker = self._drawing(
            sizes={"overlay.tif": (200.0, 200.0)}
        )
        drawn = renderer._draw_overlay_raster_frame(
            painter,
            _sheet(overlay_image_path="overlay.tif"),
            3.0,
            0.0,
            0.0,
            72.0,
            72.0,
            0,
        )
        self.assertIs(drawn, False)
        self.assertEqual(self.cache.calls, [("page", "overlay.tif", 0, 1.0, 0, True)])
        self.assertEqual(self.copies, [])
        self._assert_nothing_was_drawn(painter, canvas, marker)

    def test_a_source_window_outside_the_decoded_image_is_not_even_cropped(self):
        # The size lookup says 200 x 200 but only 100 x 100 pixels were decoded
        # (rect x 18..54 pt, y 18..36 pt): the window is empty in x, in y or both.
        for label, frame in (
            ("x", (40.0, 20.0, 10.0, 10.0)),
            ("y", (20.0, 34.0, 10.0, 2.0)),
            ("both", (40.0, 34.0, 10.0, 2.0)),
        ):
            with self.subTest(label):
                self.copies.clear()
                renderer, painter, canvas, marker = self._drawing(
                    images={"overlay.tif": _quadrants(100, 100)},
                    sizes={"overlay.tif": (200.0, 200.0)},
                )
                drawn = renderer._draw_overlay_raster_frame(
                    painter,
                    _sheet(overlay_image_path="overlay.tif"),
                    3.0,
                    *frame,
                    0,
                )
                self.assertIs(drawn, False)
                self.assertEqual(self.copies, [])
                self._assert_nothing_was_drawn(painter, canvas, marker)

    def test_a_window_one_pixel_inside_the_decoded_image_is_still_cropped(self):
        # Frame x 36..36.18 pt is source x 100..101 px of a 101 px wide image.
        renderer, painter, _canvas, _marker = self._drawing(
            images={"overlay.tif": _quadrants(101, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
        )
        drawn = renderer._draw_overlay_raster_frame(
            painter,
            _sheet(overlay_image_path="overlay.tif"),
            3.0,
            36.0,
            20.0,
            0.18,
            10.0,
            0,
        )
        painter.end()
        self.assertIs(drawn, True)
        self.assertEqual(len(self.copies), 1)
        self.assertEqual(self.copies[0][0], 100)
        self.assertEqual(self.copies[0][2], 1)

    # -- the frame context ------------------------------------------------------
    def test_an_unusable_source_size_or_a_mirrored_rect_has_no_frame_context(self):
        renderer = CompositeRenderer(_PixelCache())
        page = _sheet()
        for source in ((float("inf"), 72.0), (72.0, float("inf"))):
            with self.subTest(source=source):
                self.assertIsNone(
                    renderer._build_overlay_frame_context(
                        page, *source, 3.0, 0.0, 0.0, 72.0, 72.0
                    )
                )
        for rect in ((16.0, 16.0, -0.2, 16.0), (16.0, 16.0, 16.0, -0.2)):
            with self.subTest(rect=rect):
                self.assertIsNone(
                    renderer._build_overlay_frame_context(
                        _sheet(overlay_rect=rect), 72.0, 72.0, 3.0, 0.0, 0.0, 72.0, 72.0
                    )
                )
        self.assertIsNotNone(
            renderer._build_overlay_frame_context(
                page, 72.0, 72.0, 3.0, 0.0, 0.0, 72.0, 72.0
            )
        )

    def test_a_pdf_overlay_of_infinite_size_leaves_the_base_frame_alone(self):
        renderer = self.renderer(
            sizes={"overlay.pdf": (float("inf"), 72.0)},
            frames={
                "base.pdf": self.canvas(),
                "overlay.pdf": self.canvas((255, 255, 0)),
            },
        )
        image, complete = renderer._render_composite_frame_sources(
            _sheet(), 3.0, 0.0, 0.0, 72.0, 72.0, 0
        )
        self.assertIs(complete, False)
        self.assertEqual(image, self.canvas())
        self.assertEqual([call[1] for call in self.cache.calls], ["base.pdf"])

    def test_overlay_frame_scale_follows_the_larger_magnitude_of_either_axis(self):
        # Characterisation of the private helper: the frame context rejects mirrored
        # rects first, so real calls only pass positive axis ratios, but a negative
        # ratio still counts by its magnitude.
        renderer = CompositeRenderer(_PixelCache())
        self.assertEqual(renderer._overlay_frame_scale(2.0, 3.0, 1.0), 6.0)
        self.assertEqual(renderer._overlay_frame_scale(2.0, -3.0, 1.0), 6.0)
        self.assertEqual(renderer._overlay_frame_scale(2.0, 1.0, -3.0), 6.0)
        self.assertEqual(renderer._overlay_frame_scale(2.0, -1.5, -0.5), 3.0)

    def test_a_raster_overlay_frame_of_unknown_size_reports_the_fallback_as_incomplete(
        self,
    ):
        # Without a usable overlay size the whole tinted overlay is drawn (when it
        # exists) as a stand-in: the helper must still report "not complete".
        for label, images, drawn_pixel in (
            ("overlay present", {"overlay.tif": _quadrants(200, 200)}, (255, 0, 0)),
            ("overlay missing", {}, (0, 200, 0)),
        ):
            with self.subTest(label):
                renderer, painter, canvas, _marker = self._drawing(
                    images=images, sizes={"overlay.tif": (0.0, 0.0)}
                )
                painter.resetTransform()
                drawn = renderer._draw_overlay_raster_frame(
                    painter,
                    _sheet(overlay_image_path="overlay.tif"),
                    3.0,
                    0.0,
                    0.0,
                    72.0,
                    72.0,
                    0,
                )
                painter.end()
                self.assertIs(drawn, False)
                self.assertEqual(
                    self.cache.calls,
                    [
                        (
                            "tinted",
                            "overlay.tif",
                            0,
                            RASTER_NATIVE_RENDER_SCALE,
                            0,
                            (80, 80, 255),
                            True,
                        )
                    ],
                )
                self.assertEqual(_rgb(canvas, 56, 56), drawn_pixel)
                self.assertEqual(self.copies, [])

    def test_a_raster_overlay_crop_that_comes_back_null_is_not_drawn(self):
        renderer, painter, canvas, marker = self._drawing(
            images={"overlay.tif": _quadrants(200, 200)},
            sizes={"overlay.tif": (200.0, 200.0)},
        )
        with patch.object(composite_module, "copy_region", lambda *_args: QImage()):
            drawn = renderer._draw_overlay_raster_frame(
                painter,
                _sheet(overlay_image_path="overlay.tif"),
                3.0,
                0.0,
                0.0,
                72.0,
                72.0,
                0,
            )
        self.assertIs(drawn, False)
        self.assertEqual(self.tints, [])
        self._assert_nothing_was_drawn(painter, canvas, marker)

    # -- non-square sources, canvases and pages ----------------------------------
    def test_a_non_square_pdf_overlay_is_windowed_on_each_of_its_own_axes(self):
        # The overlay rect covers the whole 72 pt sheet. A 200 x 100 pt source is
        # 0.36 pt per source point across and 0.72 down (so 0.72 * scale sets the
        # render scale); a 100 x 200 pt source is the other way round. The frame
        # asks for the far end of the long axis, beyond the length of the short one.
        for source, frame, window in (
            ((200.0, 100.0), (54.0, 36.0, 18.0, 36.0), (150.0, 50.0, 50.0, 50.0)),
            ((100.0, 200.0), (36.0, 54.0, 36.0, 18.0), (50.0, 150.0, 50.0, 50.0)),
        ):
            with self.subTest(source=source):
                renderer = self.renderer(
                    sizes={"overlay.pdf": source},
                    frames={
                        "base.pdf": _solid(36, 36, (0, 200, 0)),
                        "overlay.pdf": _solid(36, 36, (255, 255, 0)),
                    },
                )
                renderer.render_composite_frame(
                    _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)), 1.0, *frame, 0
                )
                requested = [
                    call for call in self.cache.calls if call[1] == "overlay.pdf"
                ]
                self.assertEqual(len(requested), 1)
                self.assertEqual(requested[0][3], 0.72)
                self.assertEqual(requested[0][4:8], window)

    def test_a_non_square_raster_overlay_is_cropped_on_each_of_its_own_axes(self):
        # Rect x 18..54 pt, y 18..36 pt. A 200 x 100 px source is 0.18 pt per pixel
        # in both directions; a 100 x 200 px source 0.36 across and 0.09 down.
        for size, frame, crop in (
            ((200, 100), (45.1, 27.1, 8.9, 8.9), (150, 50, 50, 50)),
            ((100, 200), (36.1, 31.55, 17.9, 4.45), (50, 150, 50, 50)),
        ):
            with self.subTest(size=size):
                self.copies.clear()
                renderer = self.renderer(
                    images={"overlay.tif": _quadrants(*size)},
                    sizes={"overlay.tif": tuple(float(side) for side in size)},
                    frames={"base.pdf": self.canvas()},
                )
                renderer.render_composite_frame(
                    _sheet(overlay_image_path="overlay.tif"), 3.0, *frame, 0
                )
                self.assertEqual(self.copies, [crop])

    def test_overlay_frame_transform_places_the_source_on_the_frames_pixel_grid(self):
        renderer = CompositeRenderer(_PixelCache())
        page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        # PDF source of 200 x 100 pt on the 72 pt sheet at 3 px per pt: the overlay
        # renders at 2.16 px per source point, the window starts at source point
        # (7, 6), which the native renderer lands on pixel 15 / 13 of its grid:
        # 15 / 2.16 = 6.944 source points, i.e. exactly 2.5 pt across and 4.333 pt
        # down. The frame itself starts on pixel 8 / 15 of the 3 px per pt grid.
        context = renderer._build_overlay_frame_context(
            page, 200.0, 100.0, 3.0, 2.7, 5.0, 10.0, 10.0
        )
        self.assertEqual(context["overlay_scale"], 2.16)
        self.assertEqual((context["source_x"], context["source_y"]), (7.0, 6.0))
        self.assertEqual(
            (context["source_frame_w"], context["source_frame_h"]), (29.0, 15.0)
        )
        transform = context["transform"]
        origin = transform.map(QPointF(0.0, 0.0))
        self.assertAlmostEqual(origin.x(), -0.5)
        self.assertAlmostEqual(origin.y(), -2.0)
        one_source_point = transform.map(QPointF(2.16, 2.16))
        self.assertAlmostEqual(one_source_point.x(), 0.58)
        self.assertAlmostEqual(one_source_point.y(), 0.16)
        # A raster source at the native scale of 1 px per pt: the frame origin
        # 10.25 pt lands on the half pixel 21 / 2 of the 2 px per pt grid.
        context = renderer._build_overlay_frame_context(
            _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)),
            72.0,
            72.0,
            2.0,
            10.25,
            3.1,
            10.0,
            10.0,
            image_scale=1.0,
        )
        origin = context["transform"].map(QPointF(0.0, 0.0))
        self.assertAlmostEqual(origin.x(), -1.0)
        self.assertAlmostEqual(origin.y(), 0.0)

    def test_an_explicit_image_scale_is_quantized_like_every_render_scale(self):
        renderer = CompositeRenderer(_PixelCache())
        for image_scale, expected in ((1.23456, 1.235), (0.01, 0.1), (1.0, 1.0)):
            with self.subTest(image_scale=image_scale):
                context = renderer._build_overlay_frame_context(
                    _sheet(), 72.0, 72.0, 3.0, 0.0, 0.0, 72.0, 72.0, image_scale
                )
                self.assertEqual(context["overlay_scale"], expected)

    def test_render_scales_are_quantized_before_any_frame_is_requested(self):
        # 1.23456 rounds to 1.235; a 97 pt source on the 72 pt sheet is 0.742268
        # per point, so its render scale is 1.235 * 0.742268 = 0.917 once rounded.
        renderer = self.renderer(
            sizes={"overlay.pdf": (97.0, 97.0)},
            frames={"base.pdf": self.canvas(), "overlay.pdf": self.canvas()},
        )
        renderer.render_composite_frame(
            _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0)),
            1.23456,
            0.0,
            0.0,
            72.0,
            72.0,
            0,
        )
        self.assertEqual(
            [(call[1], call[3]) for call in self.cache.calls],
            [("base.pdf", 1.235), ("overlay.pdf", 0.917)],
        )
        self.assertEqual(
            CompositeRenderer(self.cache)._overlay_frame_scale(3.0, 72.0 / 97.0, 0.1),
            2.227,
        )

    def test_a_non_square_sheet_places_the_overlay_on_each_axis_by_its_own_size(self):
        # A 72 x 36 pt sheet: the rect covers x 18..54 pt and y 18..36 pt, i.e.
        # canvas pixels x 54..162 and y 54..108 of a 216 x 108 canvas at 3 px per pt.
        expected = {
            (5, 5): None,
            (56, 56): (255, 0, 0),
            (160, 56): (0, 255, 0),
            (56, 106): (0, 0, 255),
            (160, 106): (255, 255, 0),
            (53, 80): None,
            (80, 53): None,
        }
        sheet = {"width_pts": 72.0, "height_pts": 36.0}
        base = _solid(216, 108, (0, 200, 0))
        renderer = self.renderer(
            images={"overlay.pdf": _quadrants(20, 10), "base.pdf": base},
            sizes={"overlay.tif": (0.0, 0.0)},
            frames={"base.pdf": base},
        )
        outputs = {
            "overlay only": (
                renderer.render_overlay_only(_sheet(**sheet), 3.0),
                (255, 255, 255),
            ),
            "composite": (
                renderer.render_composite(_sheet(**sheet), None, 3.0, 0),
                (0, 200, 0),
            ),
        }
        self.cache.images["overlay.tif"] = _quadrants(20, 10)
        outputs["fallback"] = (
            renderer.render_composite_frame(
                _sheet(overlay_image_path="overlay.tif", **sheet),
                3.0,
                0.0,
                0.0,
                72.0,
                36.0,
                0,
            ),
            (0, 200, 0),
        )
        for label, (image, paper) in outputs.items():
            with self.subTest(label):
                self.assertEqual((image.width(), image.height()), (216, 108))
                for point, colour in expected.items():
                    self.assertEqual(_rgb(image, *point), colour or paper, point)

    def test_frames_are_clipped_to_each_side_of_a_non_square_or_rotated_page(self):
        # A 100 x 50 pt sheet, composed unturned and unmirrored.
        for rotation, mirrored, frame, clipped in (
            (0, False, (80.0, 10.0, 50.0, 50.0), (80.0, 10.0, 20.0, 40.0)),
            (90, False, (80.0, 10.0, 50.0, 50.0), (80.0, 10.0, 20.0, 40.0)),
            (90, False, (10.0, 60.0, 20.0, 20.0), None),
            (0, False, (60.0, 10.0, 20.0, 20.0), (60.0, 10.0, 20.0, 20.0)),
            (0, False, (10.0, 60.0, 20.0, 20.0), None),
            (90, True, (80.0, 10.0, 50.0, 50.0), (80.0, 10.0, 20.0, 40.0)),
            (90, True, (10.0, 60.0, 20.0, 20.0), None),
        ):
            for image_path in ("base.pdf", "base.tif"):
                with self.subTest(
                    rotation=rotation, mirrored=mirrored, frame=frame, base=image_path
                ):
                    renderer = self.renderer(
                        sizes={"overlay.pdf": (72.0, 72.0)},
                        frames={
                            image_path: self.canvas(),
                            "overlay.pdf": self.canvas(),
                        },
                    )
                    image = renderer.render_composite_frame(
                        _sheet(
                            image_path=image_path,
                            width_pts=100.0,
                            height_pts=50.0,
                            rotation=rotation,
                            flip_x=mirrored,
                        ),
                        1.0,
                        *frame,
                        0,
                    )
                    if clipped is None:
                        self.assertIsNone(image)
                        self.assertEqual(self.cache.calls, [])
                    else:
                        self.assertIsNotNone(image)
                        self.assertEqual(
                            self.cache.calls[0],
                            ("frame", image_path, 0, 1.0, *clipped, 0, True),
                        )

    # -- the overlay is always its own single page --------------------------------
    def test_overlay_requests_use_page_zero_whatever_page_of_the_base_is_shown(self):
        sizes = []
        for overlay in ("overlay.pdf", "overlay.tif"):
            for known_size in (True, False):
                with self.subTest(overlay=overlay, known_size=known_size):
                    del sizes[:]
                    renderer = self.renderer(
                        images={overlay: _quadrants(200, 200)},
                        sizes={overlay: (200.0, 200.0) if known_size else (0.0, 0.0)},
                        frames={"base.pdf": self.canvas(), overlay: self.canvas()},
                    )
                    original = self.cache.get_page_size
                    self.cache.get_page_size = lambda path, index, original=original: (
                        sizes.append((path, index)) or original(path, index)
                    )
                    renderer.render_composite_frame(
                        _sheet(overlay_image_path=overlay, page_index=3),
                        3.0,
                        0.0,
                        0.0,
                        72.0,
                        72.0,
                        90,
                    )
                    self.assertEqual(set(sizes), {("base.pdf", 3), (overlay, 0)})
                    # A PDF overlay of unknown size is never requested at all.
                    asked = {"base.pdf": (3, 90)}
                    if known_size or overlay == "overlay.tif":
                        asked[overlay] = (0, 90)
                    requests = {
                        call[1]: (call[2], call[4 if call[0] != "frame" else 8])
                        for call in self.cache.calls
                    }
                    self.assertEqual(requests, asked)

    # -- what the cache keys do and do not tell apart -------------------------------
    def test_overlay_only_entries_are_per_page_path_and_page_size(self):

        cache = _SignaturePageCache()
        cache.signatures["other.pdf"] = cache.signatures["overlay.pdf"]
        renderer = CompositeRenderer(cache)
        page = _page(width_pts=100.0, height_pts=50.0)
        tint = (80, 80, 255)
        image = renderer.render_overlay_only(page, 1.0, tint_rgb=tint)
        self.assertIsNotNone(image)
        self.assertIs(renderer.render_overlay_only(page, 1.0, tint_rgb=tint), image)
        # Same canvas pixels, same overlay signature, same placement inputs: only
        # the page, the overlay path or a sub-pixel page size can tell them apart.
        for label, other in (
            ("page uid", replace(page, uid="page-2")),
            ("overlay path", replace(page, overlay_image_path="other.pdf")),
            ("sub-pixel width", replace(page, width_pts=100.4)),
            ("sub-pixel height", replace(page, height_pts=50.4)),
        ):
            with self.subTest(label):
                self.assertIsNot(
                    renderer.render_overlay_only(other, 1.0, tint_rgb=tint), image
                )

    def test_composite_entries_are_per_layer_visibility_characterisation(self):
        # Characterisation: the renderer itself never reads layer visibility, but
        # the shared composite key has always carried it, so a visibility toggle
        # gets its own entry instead of reusing the other state's image.

        renderer = CompositeRenderer(_SignaturePageCache())
        page = _page()
        image = renderer.render_composite(page, None, 1.0, 0)
        self.assertIs(renderer.render_composite(page, None, 1.0, 0), image)
        self.assertIsNot(
            renderer.render_composite(replace(page, layer_visible=False), None, 1.0, 0),
            image,
        )

    # -- round 2: gaps found by the verifier's hand mutants --------------------------
    @staticmethod
    def _rotated_point(angle, x, y, origin=(54.0, 54.0)):
        """Where the local point (x, y) lands once rotated clockwise (y down) about origin."""
        return (
            origin[0] + x * math.cos(angle) - y * math.sin(angle),
            origin[1] + x * math.sin(angle) + y * math.cos(angle),
        )

    def test_the_overlay_rotation_sign_and_size_are_honoured_for_every_angle(self):
        # Rect (16, 16, 32, 16) units is x 54..162, y 54..108 canvas px at 3 px per
        # pt, so a 20 x 10 source pixel is 5.4 canvas px. The centre of each source
        # quadrant is rotated about the rect origin (54, 54); only the quadrants
        # whose centre stays inside the 216 px canvas are probed.
        centres = {
            (255, 0, 0): (5.0, 2.5),
            (0, 255, 0): (15.0, 2.5),
            (0, 0, 255): (5.0, 7.5),
            (255, 255, 0): (15.0, 7.5),
        }
        for rotation, deskew in (
            (-1.0, 0.0),
            (0.0, -1.0),
            (-0.7, 0.4),
            (0.0, -0.3),
            (2.0, 0.0),
            (0.0, 2.0),
            (2.5, -0.5),
        ):
            with self.subTest(rotation=rotation, deskew=deskew):
                angle = rotation + deskew
                renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
                canvas = renderer.render_overlay_only(
                    _sheet(overlay_rotation=rotation, deskew_rotation_overlay=deskew),
                    3.0,
                )
                probed = 0
                for colour, (u, v) in centres.items():
                    x, y = self._rotated_point(angle, u * 5.4, v * 5.4)
                    if (
                        _CANVAS_MARGIN <= x <= _CANVAS_INNER_LIMIT
                        and _CANVAS_MARGIN <= y <= _CANVAS_INNER_LIMIT
                    ):
                        probed += 1
                        self.assertEqual(
                            _rgb(canvas, int(x), int(y)), colour, (colour, x, y)
                        )
                self.assertGreaterEqual(probed, 2)

    def test_the_frame_transform_and_the_canvas_agree_on_where_a_rotated_overlay_lands(
        self,
    ):
        # A PDF overlay frame renders the source at 3 * 1.8 / ... = 5.4 px per source
        # point, which is exactly the canvas scale, so an image pixel (u, v) of the
        # window lands at the rect origin (54, 54) plus (u, v) rotated by the angle.
        page_size = 72.0
        for rotation, deskew in ((0.5, -0.2), (-1.0, 0.0), (0.0, -0.3), (0.4, 0.6)):
            with self.subTest(rotation=rotation, deskew=deskew):
                angle = rotation + deskew
                page = _sheet(overlay_rotation=rotation, deskew_rotation_overlay=deskew)
                renderer = CompositeRenderer(_PixelCache())
                context = renderer._build_overlay_frame_context(
                    page, 20.0, 10.0, 3.0, 0.0, 0.0, page_size, page_size
                )
                self.assertEqual(context["overlay_scale"], 5.4)
                self.assertEqual((context["source_x"], context["source_y"]), (0.0, 0.0))
                for u, v in ((0.0, 0.0), (27.0, 13.5), (81.0, 40.5), (10.0, 0.0)):
                    expected = self._rotated_point(angle, u, v)
                    mapped = context["transform"].map(QPointF(u, v))
                    self.assertAlmostEqual(mapped.x(), expected[0], places=6)
                    self.assertAlmostEqual(mapped.y(), expected[1], places=6)

    def test_build_transform_rotates_clockwise_by_the_signed_angle(self):
        renderer = CompositeRenderer.__new__(CompositeRenderer)
        for angle in (-math.pi / 2, math.pi / 2, -1.0, 2.0):
            with self.subTest(angle=angle):
                transform = renderer._build_transform(10.0, -5.0, angle, 2.0, 3.0)
                for x, y in ((1.0, 0.0), (0.0, 1.0), (4.0, 7.0)):
                    expected = self._rotated_point(
                        angle, 2.0 * x, 3.0 * y, (10.0, -5.0)
                    )
                    mapped = transform.map(QPointF(x, y))
                    self.assertAlmostEqual(mapped.x(), expected[0], places=9)
                    self.assertAlmostEqual(mapped.y(), expected[1], places=9)

    def test_the_overlay_frame_scale_uses_each_rect_side_with_its_own_source_side(self):
        renderer = CompositeRenderer(_PixelCache())
        # (rect units, source size, expected render scale at 3 px per pt): the rect
        # sides are 72 x 36 pt, 72 x 36 pt and 36 x 72 pt; the larger ratio wins.
        for rect, source, expected in (
            ((0.0, 0.0, 64.0, 32.0), (200.0, 100.0), 1.08),
            ((0.0, 0.0, 64.0, 32.0), (100.0, 100.0), 2.16),
            ((0.0, 0.0, 32.0, 64.0), (100.0, 100.0), 2.16),
            ((0.0, 0.0, 32.0, 64.0), (100.0, 200.0), 1.08),
        ):
            with self.subTest(rect=rect, source=source):
                page = _sheet(overlay_rect=rect)
                context = renderer._build_overlay_frame_context(
                    page, *source, 3.0, 0.0, 0.0, 72.0, 72.0
                )
                self.assertEqual(context["overlay_scale"], expected)
                pdf = self.renderer(
                    sizes={"overlay.pdf": source},
                    frames={"base.pdf": self.canvas(), "overlay.pdf": self.canvas()},
                )
                pdf.render_composite_frame(page, 3.0, 0.0, 0.0, 72.0, 72.0, 0)
                requested = [c for c in self.cache.calls if c[1] == "overlay.pdf"]
                self.assertEqual([c[3] for c in requested], [expected])

    def test_the_frame_origin_is_aligned_to_the_render_scale_on_each_axis(self):
        renderer = CompositeRenderer(_PixelCache())
        page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        # Raster source of 72 x 72 at the native scale of 1 on a 2 px per pt frame.
        # The frame origin (3.6, 3.6) pt lands on pixel 7 of the 2 px grid = 3.5 pt
        # (not on the whole pt 4 that a scale of 1 would give), and the window starts
        # at source point 3: (3 - 3.5) * 2 = -1 px on both axes.
        context = renderer._build_overlay_frame_context(
            page, 72.0, 72.0, 2.0, 3.6, 3.6, 10.0, 10.0, image_scale=1.0
        )
        origin = context["transform"].map(QPointF(0.0, 0.0))
        self.assertAlmostEqual(origin.x(), -1.0)
        self.assertAlmostEqual(origin.y(), -1.0)
        context = renderer._build_overlay_frame_context(
            page, 72.0, 72.0, 2.0, 0.0, 3.6, 10.0, 10.0, image_scale=1.0
        )
        origin = context["transform"].map(QPointF(0.0, 0.0))
        self.assertAlmostEqual(origin.x(), 0.0)
        self.assertAlmostEqual(origin.y(), -1.0)

    def test_the_raster_overlay_frame_is_drawn_at_the_quantized_render_scale(self):
        for overlay in ("overlay.tif", "overlay.pdf"):
            with self.subTest(overlay=overlay):
                renderer = self.renderer(
                    images={overlay: _quadrants(200, 200)},
                    sizes={overlay: (200.0, 200.0)},
                    frames={"base.pdf": self.canvas(), overlay: self.canvas()},
                )
                method = (
                    "_draw_overlay_pdf_frame"
                    if overlay.endswith(".pdf")
                    else "_draw_overlay_raster_frame"
                )
                with patch.object(
                    CompositeRenderer,
                    method,
                    autospec=True,
                    side_effect=getattr(CompositeRenderer, method),
                ) as draw:
                    renderer.render_composite_frame(
                        _sheet(overlay_image_path=overlay),
                        1.23456,
                        0.0,
                        0.0,
                        72.0,
                        72.0,
                        0,
                    )
                self.assertEqual(draw.call_count, 1)
                self.assertEqual(draw.call_args.args[3], 1.235)

    def test_wait_for_in_flight_false_reaches_every_cache_request(self):
        pdf_page = _sheet(overlay_rect=(0.0, 0.0, 64.0, 64.0))
        tif_page = _sheet(overlay_image_path="overlay.tif")
        frame = (3.0, 0.0, 0.0, 72.0, 72.0, 0)
        images = {
            "base.pdf": self.canvas(),
            "overlay.pdf": _quadrants(20, 10),
            "overlay.tif": _quadrants(200, 200),
        }
        sizes = {"overlay.pdf": (72.0, 72.0), "overlay.tif": (200.0, 200.0)}
        frames = {"base.pdf": self.canvas(), "overlay.pdf": self.canvas()}
        tif_base = {"base.tif": self.canvas(), "overlay.pdf": self.canvas()}
        cached_labels = ("composite", "pdf frame", "raster overlay frame")
        for label, run, expected_kinds in (
            (
                "composite",
                lambda r: r.render_composite(
                    pdf_page, None, 3.0, 0, wait_for_in_flight=False
                ),
                ["tinted", "tinted"],
            ),
            (
                "pdf frame",
                lambda r: r.render_composite_frame(
                    pdf_page, *frame, wait_for_in_flight=False
                ),
                ["frame", "frame"],
            ),
            (
                "raster overlay frame",
                lambda r: r.render_composite_frame(
                    tif_page, *frame, wait_for_in_flight=False
                ),
                ["frame", "page"],
            ),
            (
                "raster base frame",
                lambda r: r.render_composite_frame(
                    _sheet(image_path="base.tif", overlay_rect=(0, 0, 64, 64)),
                    *frame,
                    wait_for_in_flight=False,
                ),
                ["frame", "frame"],
            ),
            (
                "raster fallback",
                lambda r: r.render_composite_frame(
                    _sheet(overlay_image_path="overlay.fallback"),
                    *frame,
                    wait_for_in_flight=False,
                ),
                ["frame", "tinted"],
            ),
        ):
            with self.subTest(label):
                renderer = self.renderer(
                    images={**images, "overlay.fallback": _quadrants(20, 10)},
                    sizes=sizes,
                    frames={**frames, **tif_base},
                )
                with patch.object(
                    self.cache, "get_composite", wraps=self.cache.get_composite
                ) as get_composite:
                    self.assertIsNotNone(run(renderer))
                self.assertEqual([c[0] for c in self.cache.calls], expected_kinds)
                self.assertEqual([c[-1] for c in self.cache.calls], [False, False])
                for call in get_composite.call_args_list:
                    self.assertIs(call.kwargs["wait_for_in_flight"], False)
                self.assertEqual(
                    get_composite.call_count, 1 if label in cached_labels else 0
                )

    def test_overlay_only_asks_for_page_zero_of_an_untinted_overlay(self):
        for tint_rgb in (None, (80, 80, 255)):
            with self.subTest(tint_rgb=tint_rgb):
                renderer = self.renderer(images={"overlay.pdf": _quadrants(20, 10)})
                renderer.render_overlay_only(
                    _sheet(page_index=3), 3.0, tint_rgb=tint_rgb
                )
                self.assertEqual(len(self.cache.calls), 1)
                call = self.cache.calls[0]
                self.assertEqual(
                    call[:4],
                    (
                        "page" if tint_rgb is None else "tinted",
                        "overlay.pdf",
                        0,
                        INTERACTIVE_PDF_RENDER_SCALE,
                    ),
                )

    def test_a_rotated_composite_is_cached_under_its_raster_rotation(self):
        cache = _SignaturePageCache()
        renderer = CompositeRenderer(cache)
        page = _page()
        image = renderer.render_composite(page, None, 3.0, 90)
        self.assertIsNotNone(image)
        self.assertEqual(len(cache._composite_cache), 1)
        self.assertIs(renderer.render_composite(page, None, 3.0, 90), image)
        self.assertEqual(cache.tinted_calls, 2)
        other = renderer.render_composite(page, None, 3.0, 0)
        self.assertIsNotNone(other)
        self.assertIsNot(other, image)
        self.assertEqual(len(cache._composite_cache), 2)

    def test_overlay_frame_helpers_draw_in_absolute_frame_coordinates(self):
        # The frame transform already maps the overlay onto the frame pixels, so a
        # transform the painter happens to carry must not shift it a second time.
        for overlay, method in (
            ("overlay.pdf", "_draw_overlay_pdf_frame"),
            ("overlay.tif", "_draw_overlay_raster_frame"),
        ):
            with self.subTest(overlay=overlay):
                canvases = []
                for shifted in (False, True):
                    renderer = self.renderer(
                        images={overlay: _quadrants(200, 200)},
                        sizes={overlay: (200.0, 200.0)},
                        frames={overlay: self.canvas((255, 255, 0))},
                    )
                    canvas = self.canvas()
                    painter = QPainter(canvas)
                    self._painted.append((painter, canvas))
                    if shifted:
                        marker = QtGui.QTransform()
                        marker.translate(30.0, 50.0)
                        painter.setTransform(marker)
                    drawn = getattr(renderer, method)(
                        painter,
                        _sheet(overlay_image_path=overlay, overlay_rect=(0, 0, 64, 64)),
                        3.0,
                        0.0,
                        0.0,
                        72.0,
                        72.0,
                        0,
                    )
                    painter.end()
                    self.assertIs(drawn, True)
                    canvases.append(canvas)
                self.assertEqual(canvases[0], canvases[1])

    def test_get_page_forwards_the_requested_page_index_and_flags(self):
        renderer = self.renderer(images={"overlay.tif": _quadrants(20, 10)})
        renderer._get_page("overlay.tif", 5, 2.0, 90, False)
        self.assertEqual(self.cache.calls, [("page", "overlay.tif", 5, 2.0, 90, False)])
