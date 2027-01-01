import dataclasses
import gc
import itertools
import math
import os
import tempfile
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import MagicMock, patch

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainterPath,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsPathItem,
    QGraphicsTextItem,
)
from shiboken6 import delete

import tests.presentation.components.plan_view.components.test_input_handler as fixtures
from ost_visualizer.application.dtos.render_result_dto import RenderResult
from ost_visualizer.domain.entities import shape as shapes
from ost_visualizer.domain.entities.annotation import (
    BidAnnotation,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.presentation.components.plan_view.components import placement_mode
from ost_visualizer.presentation.components.plan_view.components.placement_mode import (
    PlacementModeMixin,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.scene.plan_view_z_order import (
    TAKEOFF_PREVIEW_BODY_Z,
    TAKEOFF_PREVIEW_INDICATOR_Z,
    TAKEOFF_PREVIEW_OUTLINE_Z,
)
from ost_visualizer.presentation.utils.annotation_defaults import (
    annotation_default_style,
    dimension_annotation_properties,
    get_annotation_style_for_tool,
    set_annotation_style_for_tool,
)
from ost_visualizer.presentation.visualization.core.geometry import ost_linear_geom
from tests.presentation.components.plan_view.components.interaction_support import (
    AnnotationPlacementHarness as _interaction_support_AnnotationPlacementHarness,
    AreaPlacementHarness as _interaction_support_AreaPlacementHarness,
    _app as _interaction_support__app,
    _path_has_curve as _interaction_support__path_has_curve,
    _PlacementMouseEvent as _interaction_support__PlacementMouseEvent,
    _preview_paths as _interaction_support__preview_paths,
)
from tests.presentation.components.plan_view.components.snap_support import (
    DeferredJobService as _snap_support_DeferredJobService,
    FakePDFRenderer as _snap_support_FakePDFRenderer,
    FakeSnapIndex as _snap_support_FakeSnapIndex,
    PatternPreviewSceneBuilder as _snap_support_PatternPreviewSceneBuilder,
    PlacementHarness as _snap_support_PlacementHarness,
    PreviewHarness,
    PreviewHarness as _snap_support_PreviewHarness,
    RecordingScene as _snap_support_RecordingScene,
    _area_preview_harness as _snap_support__area_preview_harness,
    _indicator_lines as _snap_support__indicator_lines,
)
from tests.presentation.components.plan_view.overlay_support import (
    FakeAnnotationRenderer,
    FakeColorService,
    FakeLinearGeometry,
    FakeLoadCoordinator,
    FakeRenderingService,
    FakeTakeoffRenderer,
)
from tests.presentation.dialogs.options.preference_support import (
    _app as _preferences_support__app,
)
from tests.presentation.services.ai_takeoff_pdf_support import (
    write_content_pdf,
    write_takeoff_pdf,
)

_PARENT_SIZE = 10


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _ClickEvent(_interaction_support__PlacementMouseEvent):
    @staticmethod
    def type():
        return QtCore.QEvent.Type.MouseButtonPress


class PreviewSurface(QtWidgets.QGraphicsView, PlacementModeMixin):
    def __init__(self):
        super().__init__()
        self._scene = QtWidgets.QGraphicsScene(self)
        self.setScene(self._scene)
        self._place_preview_items = []
        self._place_flashing = False
        self._backout_orig_parent_path = None

    def add_preview(self):
        item = QtWidgets.QGraphicsPathItem()
        path = QtGui.QPainterPath()
        path.addRect(0, 0, 10, 10)
        item.setPath(path)
        item.setBrush(QtGui.QBrush(QtGui.QColor("blue")))
        self._scene.addItem(item)
        self._place_preview_items.append(item)
        return item


class PlacementModePreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def tearDown(self):
        self.app.processEvents()

    def test_invalid_paste_backout_click_is_rejected_without_commit(self):
        class FakeEvent:
            def __init__(self):
                self.accepted = False

            def position(self):
                return QtCore.QPointF(0, 0)

            def accept(self):
                self.accepted = True

        class FakeSignal:
            def __init__(self):
                self.emitted = []

            def emit(self, placements, source_bid_uid):
                self.emitted.append((placements, source_bid_uid))

        class FakePasteBackoutView:
            def __init__(self):
                self._paste_backout_active = True
                self.paste_backouts_placed = FakeSignal()
                self.cancel_calls = 0

            def mapToScene(self, _pos):
                return QtCore.QPointF(0.0, 0.0)

            def _paste_backout_compute_translations(self, _scene_pos):
                return [[1.0, 1.0, 2.0, 1.0, 2.0, 2.0]]

            def _paste_backout_validate_all(self, _translated_list):
                return [("host", False)], False

            def cancel_paste_backout(self):
                self.cancel_calls += 1

        view = FakePasteBackoutView()
        event = FakeEvent()
        self.assertTrue(PlacementModeMixin.handle_paste_backout_press(view, event))
        self.assertTrue(event.accepted)
        self.assertEqual(view.paste_backouts_placed.emitted, [])
        self.assertEqual(view.cancel_calls, 0)

    def _paste_backout_view(self, *, valid):
        class FakeSignal:
            def __init__(self):
                self.emitted = []

            def emit(self, placements, source_bid_uid):
                self.emitted.append((placements, source_bid_uid))

        class FakePasteBackoutView:
            _paste_backout_active = True
            _current_bid_page_uid = "page-1"
            _paste_backout_source_bid_uid = "bid-9"

            def __init__(self):
                self.paste_backouts_placed = FakeSignal()
                self.cancel_calls = 0
                self._paste_backout_sources = [
                    {
                        "uid": "src-1",
                        "condition_uid": "area",
                        "parent_uid": "src-0",
                        "curve": -1,
                        "rotation": 0.5,
                        "is_negative": True,
                        "extras": {"k": "v"},
                    }
                ]

            def mapToScene(self, _pos):
                return QtCore.QPointF(0.0, 0.0)

            def _paste_backout_compute_translations(self, _scene_pos):
                return [[1.0, 1.0, 2.0, 1.0, 2.0, 2.0]]

            def _paste_backout_validate_all(self, _translated_list):
                return [("host", valid)], valid

            def cancel_paste_backout(self):
                self.cancel_calls += 1

        class FakeEvent:
            accepted = False

            def position(self):
                return QtCore.QPointF(0, 0)

            def accept(self):
                self.accepted = True

        return FakePasteBackoutView(), FakeEvent()

    def test_valid_paste_backout_click_emits_placements_and_cancels_tool(self):
        view, event = self._paste_backout_view(valid=True)
        self.assertTrue(PlacementModeMixin.handle_paste_backout_press(view, event))
        self.assertTrue(event.accepted)
        self.assertEqual(
            view.paste_backouts_placed.emitted,
            [
                (
                    [
                        {
                            "condition_uid": "area",
                            "source_uid": "src-1",
                            "parent_is_internal": False,
                            "curve": -1,
                            "position": [1.0, 1.0, 2.0, 1.0, 2.0, 2.0],
                            "page_uid": "page-1",
                            "parent_uid": "host",
                            "rotation": 0.5,
                            "is_negative": True,
                            "extras": {"k": "v"},
                        }
                    ],
                    "bid-9",
                )
            ],
        )
        self.assertEqual(view.cancel_calls, 1)

    def test_inactive_paste_backout_ignores_click(self):
        view, event = self._paste_backout_view(valid=True)
        view._paste_backout_active = False
        self.assertFalse(PlacementModeMixin.handle_paste_backout_press(view, event))
        self.assertFalse(event.accepted)
        self.assertEqual(view.paste_backouts_placed.emitted, [])
        self.assertEqual(view.cancel_calls, 0)


class PlacementPreviewContinuationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_old_preview_timer_cannot_consume_new_preview_flash(self):
        view = PreviewSurface()
        callbacks = []
        old = view.add_preview()
        try:
            with patch.object(
                QtCore.QTimer, "singleShot", lambda delay, fn: callbacks.append(fn)
            ):
                view._flash_invalid_preview(QtGui.QColor("green"))
                view.clear_place_preview()
                current = view.add_preview()
                view._flash_invalid_preview(QtGui.QColor("green"))
            callbacks[0]()
            callbacks[1]()
            self.assertEqual(current.brush().color(), QtGui.QColor(200, 0, 0))
            self.assertEqual(old.brush().color(), QtGui.QColor("green"))
            self.assertFalse(view._place_flashing)
        finally:
            delete(old)
            delete(view)

    def test_current_preview_timer_restores_color(self):
        view = PreviewSurface()
        callbacks = []
        item = view.add_preview()
        try:
            with patch.object(
                QtCore.QTimer, "singleShot", lambda delay, fn: callbacks.append(fn)
            ):
                view._flash_invalid_preview(QtGui.QColor("green"))
            self.assertEqual(item.brush().color(), QtGui.QColor("green"))
            self.assertEqual(item.pen().color(), QtGui.QColor("green"))
            self.assertTrue(view._place_flashing)
            callbacks[0]()
            self.assertEqual(item.brush().color(), QtGui.QColor(200, 0, 0))
            self.assertEqual(item.pen().color(), QtGui.QColor(200, 0, 0))
            self.assertFalse(view._place_flashing)
        finally:
            delete(view)

    def test_flash_is_ignored_while_flashing_or_without_fill_preview(self):
        view = PreviewSurface()
        callbacks = []
        try:
            with patch.object(
                QtCore.QTimer, "singleShot", lambda delay, fn: callbacks.append(fn)
            ):
                view._flash_invalid_preview(QtGui.QColor("green"))
                self.assertEqual(callbacks, [])
                self.assertFalse(view._place_flashing)
                view.add_preview()
                view._flash_invalid_preview(QtGui.QColor("green"))
                view._flash_invalid_preview(QtGui.QColor("blue"))
            self.assertEqual(len(callbacks), 1)
            self.assertTrue(view._place_flashing)
        finally:
            delete(view)

    def test_destroyed_preview_owner_ignores_queued_timer(self):
        view = PreviewSurface()
        view.add_preview()
        callbacks = []
        with patch.object(
            QtCore.QTimer, "singleShot", lambda delay, fn: callbacks.append(fn)
        ):
            view._flash_invalid_preview(QtGui.QColor("green"))
        delete(view)
        callbacks[0]()


class PlacementPreviewLifecycleTests(unittest.TestCase):
    def test_paste_backout_refresh_tolerates_missing_viewport(self):
        class View:
            _last_mouse_vp_pos = None
            _request_place_preview_repaint = (
                placement_mode.PlacementModeMixin._request_place_preview_repaint
            )

            def viewport(self):
                return None

        placement_mode.PlacementModeMixin.refresh_paste_backout_preview_after_view_change(
            View()
        )

    def test_paste_backout_refresh_redraws_at_last_mouse_position_and_repaints(self):
        class Viewport:
            updates = 0

            def update(self):
                Viewport.updates += 1

        class View:
            _last_mouse_vp_pos = QtCore.QPoint(3, 4)
            _request_place_preview_repaint = (
                placement_mode.PlacementModeMixin._request_place_preview_repaint
            )

            def __init__(self):
                self.previews = []

            def mapToScene(self, point):
                return QtCore.QPointF(point.x() * 2.0, point.y() * 2.0)

            def update_paste_backout_preview(self, scene_pos):
                self.previews.append(scene_pos)

            def viewport(self):
                return Viewport()

        view = View()
        placement_mode.PlacementModeMixin.refresh_paste_backout_preview_after_view_change(
            view
        )
        self.assertEqual(view.previews, [QtCore.QPointF(6.0, 8.0)])
        self.assertEqual(Viewport.updates, 1)


class SnapSegmentCacheTests(unittest.TestCase):
    def setUp(self):
        snap_patch = patch.object(
            placement_mode, "SnapIndex", _snap_support_FakeSnapIndex
        )
        pdf_patch = patch.object(
            placement_mode.ost_pdf, "PDFRenderer", _snap_support_FakePDFRenderer
        )
        snap_patch.start()
        self.addCleanup(snap_patch.stop)
        pdf_patch.start()
        self.addCleanup(pdf_patch.stop)
        _snap_support_FakeSnapIndex.instances.clear()
        _snap_support_FakeSnapIndex.query_result = None
        _snap_support_FakePDFRenderer.open_calls = 0
        _snap_support_FakePDFRenderer.open_paths = []
        _snap_support_FakePDFRenderer.extract_calls = 0
        _snap_support_FakePDFRenderer.page_info_calls = 0
        _snap_support_FakePDFRenderer.open_ok = True
        _snap_support_FakePDFRenderer.raw_segments = [(1.0, 2.0, 3.0, 4.0)]
        _snap_support_FakePDFRenderer.page_width = 200.0
        _snap_support_FakePDFRenderer.page_height = 100.0
        _snap_support_FakePDFRenderer.media_width = 200.0
        _snap_support_FakePDFRenderer.media_height = 100.0
        _snap_support_FakePDFRenderer.crop_width = 0.0
        _snap_support_FakePDFRenderer.crop_height = 0.0
        _snap_support_FakePDFRenderer.intrinsic_rotation = 0

    def _pdf_index_builds(self, takeoff_index=None):
        return [
            calls
            for instance in _snap_support_FakeSnapIndex.instances
            if instance is not takeoff_index
            for calls in instance.build_calls
        ]

    def test_takeoff_edits_do_not_rebuild_the_pdf_snap_index(self):
        harness = _snap_support_PlacementHarness()
        harness._ensure_pdf_snap_index()
        harness._current_takeoffs["t1"] = Takeoff(
            uid="t1",
            condition_uid="linear",
            position=[10.0, 20.0, 30.0, 40.0],
        )
        harness._invalidate_snap_index()
        harness._ensure_pdf_snap_index()
        takeoff_snap_index = harness._ensure_takeoff_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.extract_calls, 1)
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 1)
        self.assertEqual(harness._rendering_service.submitted, 1)
        self.assertIsNot(harness._pdf_snap_index, takeoff_snap_index)
        self.assertEqual(
            self._pdf_index_builds(takeoff_snap_index),
            [[(2.0, 196.0, 6.0, 192.0)]],
        )
        self.assertEqual(len(takeoff_snap_index.build_calls), 1)

    def test_unchanged_page_invalidation_reuses_the_pdf_snap_index(self):
        harness = _snap_support_PlacementHarness()
        built = harness._ensure_pdf_snap_index()
        for _round in range(3):
            harness._invalidate_snap_index()
            self.assertIs(harness._ensure_pdf_snap_index(), built)
        self.assertEqual(harness._rendering_service.submitted, 1)
        self.assertEqual(len(self._pdf_index_builds()), 1)

    def test_first_pdf_snap_query_extracts_on_a_worker_not_the_gui_thread(self):
        service = _snap_support_DeferredJobService()
        harness = _snap_support_PlacementHarness()
        harness._rendering_service = service
        _snap_support_FakeSnapIndex.query_result = (
            1.0,
            2.0,
            placement_mode.ENDPOINT,
            0,
        )
        self.assertEqual(
            harness._query_pdf_line_snap(10.0, 20.0, 8),
            (1.0, 2.0, placement_mode.ENDPOINT, 0),
        )
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 0)
        self.assertEqual(_snap_support_FakePDFRenderer.extract_calls, 0)
        self.assertEqual(self._pdf_index_builds(), [])
        self.assertEqual(len(service.pending), 1)
        self.assertEqual(service.priorities, [placement_mode.RenderPriority.PDF_TEXT])
        harness._query_pdf_line_snap(10.0, 20.0, 8)
        self.assertEqual(service.submitted, 1)
        service.finish()
        self.assertEqual(_snap_support_FakePDFRenderer.extract_calls, 1)
        self.assertEqual(self._pdf_index_builds(), [[(2.0, 196.0, 6.0, 192.0)]])
        self.assertEqual(harness._pdf_snap_index.build_calls, self._pdf_index_builds())

    def test_pdf_snap_job_uses_the_source_captured_on_the_gui_thread(self):
        service = _snap_support_DeferredJobService()
        harness = _snap_support_PlacementHarness()
        harness._rendering_service = service
        harness._ensure_pdf_snap_index()
        harness._current_page.image_path = "replaced.pdf"
        harness._pdf_height_pts = 500.0
        service.finish()
        self.assertEqual(_snap_support_FakePDFRenderer.open_paths, ["drawing.pdf"])
        self.assertEqual(self._pdf_index_builds(), [[(2.0, 196.0, 6.0, 192.0)]])

    def test_changed_source_cancels_and_ignores_the_stale_pdf_snap_job(self):
        service = _snap_support_DeferredJobService()
        harness = _snap_support_PlacementHarness()
        harness._rendering_service = service
        harness._ensure_pdf_snap_index()
        harness._current_page.image_path = "second.pdf"
        harness._invalidate_snap_index()
        placeholder = harness._ensure_pdf_snap_index()
        self.assertEqual(service.cancelled, ["job-1"])
        self.assertEqual(len(service.pending), 2)
        service.finish(0)
        self.assertIs(harness._pdf_snap_index, placeholder)
        self.assertEqual(placeholder.build_calls, [])
        service.finish(0)
        self.assertIsNot(harness._pdf_snap_index, placeholder)
        self.assertEqual(
            _snap_support_FakePDFRenderer.open_paths, ["drawing.pdf", "second.pdf"]
        )

    def test_failed_pdf_snap_job_is_retried_once_per_invalidation(self):
        service = _snap_support_DeferredJobService()
        harness = _snap_support_PlacementHarness()
        harness._rendering_service = service
        placeholder = harness._ensure_pdf_snap_index()
        request_id, _job, callback = service.pending.pop()
        callback(RenderResult(request_id, False, None, "worker failed"))
        self.assertIsNot(harness._pdf_snap_index, placeholder)
        self.assertEqual(harness._pdf_snap_index.build_calls, [])
        for _query in range(3):
            harness._query_pdf_line_snap(10.0, 20.0, 8)
        self.assertEqual(service.submitted, 1)
        harness._invalidate_snap_index()
        harness._ensure_pdf_snap_index()
        self.assertEqual(service.submitted, 2)
        service.finish()
        self.assertEqual(_snap_support_FakePDFRenderer.extract_calls, 1)
        harness._invalidate_snap_index()
        harness._ensure_pdf_snap_index()
        self.assertEqual(service.submitted, 2)

    def test_line_snap_queries_request_intersections(self):
        harness = _snap_support_PlacementHarness()
        harness._query_takeoff_snap(10.0, 20.0, 8)
        harness._query_pdf_line_snap(10.0, 20.0, 8)
        queried = [
            call
            for instance in _snap_support_FakeSnapIndex.instances
            for call in instance.query_calls
        ]
        self.assertEqual(queried, [(10.0, 20.0, 1.0, True), (10.0, 20.0, 1.0, True)])
        self.assertTrue(harness._is_line_snap(placement_mode.INTERSECTION))

    def test_linear_takeoff_snap_uses_border_segments_not_centerline(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["linear"].thickness = 2.0
        harness._current_takeoffs["t1"] = Takeoff(
            uid="t1",
            condition_uid="linear",
            position=[0.0, 0.0, 10.0, 0.0],
        )
        self.assertEqual(
            harness._build_takeoff_snap_segments(),
            [
                (0.0, 1.0, 10.0, 1.0),
                (0.0, -1.0, 10.0, -1.0),
            ],
        )

    def test_area_takeoff_snap_uses_polygon_border_segments(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["area"] = Condition(
            uid="area",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        harness._current_takeoffs["a1"] = Takeoff(
            uid="a1",
            condition_uid="area",
            position=[0.0, 0.0, 10.0, 0.0, 10.0, 5.0, 0.0, 5.0],
        )
        self.assertEqual(
            harness._build_takeoff_snap_segments(),
            [
                (0.0, 0.0, 10.0, 0.0),
                (10.0, 0.0, 10.0, 5.0),
                (10.0, 5.0, 0.0, 5.0),
                (0.0, 5.0, 0.0, 0.0),
            ],
        )

    def test_count_square_snap_uses_shape_border_segments(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["count"] = Condition(
            uid="count",
            condition_type=Condition.TYPE_COUNT,
            layer_visible=True,
            shape=shapes.SQUARE,
            width=4.0,
            depth=4.0,
            display_size=100.0,
        )
        harness._current_takeoffs["c1"] = Takeoff(
            uid="c1",
            condition_uid="count",
            position=[10.0, 20.0],
            rotation=0.0,
        )
        self.assertEqual(
            harness._build_takeoff_snap_segments(),
            [
                (8.0, 18.0, 12.0, 18.0),
                (12.0, 18.0, 12.0, 22.0),
                (12.0, 22.0, 8.0, 22.0),
                (8.0, 22.0, 8.0, 18.0),
            ],
        )

    def test_count_circle_snap_uses_approximated_border_segments(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["count"] = Condition(
            uid="count",
            condition_type=Condition.TYPE_COUNT,
            layer_visible=True,
            shape=shapes.CIRCLE,
            width=4.0,
            depth=4.0,
            display_size=100.0,
        )
        harness._current_takeoffs["c1"] = Takeoff(
            uid="c1",
            condition_uid="count",
            position=[0.0, 0.0],
            rotation=0.0,
        )
        segments = harness._build_takeoff_snap_segments()
        self.assertEqual(len(segments), 32)
        self.assertEqual(segments[0][0], 2.0)
        self.assertEqual(segments[0][1], 0.0)
        for x1, y1, x2, y2 in segments:
            self.assertAlmostEqual(math.hypot(x1, y1), 2.0)
            self.assertAlmostEqual(math.hypot(x2, y2), 2.0)

    def test_rotated_ellipse_snap_uses_rotated_physical_footprint(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["count"] = Condition(
            uid="count",
            condition_type=Condition.TYPE_COUNT,
            layer_visible=True,
            shape=shapes.ELLIPSE,
            width=20.0,
            depth=2.0,
            display_size=100.0,
        )
        harness._current_takeoffs["c1"] = Takeoff(
            uid="c1",
            condition_uid="count",
            position=[10.0, 20.0],
            rotation=math.pi / 2.0,
        )
        segments = harness._build_takeoff_snap_segments()
        points = [(segment[0], segment[1]) for segment in segments]
        self.assertEqual(len(segments), 32)
        self.assertAlmostEqual(
            max(x for x, _y in points) - min(x for x, _y in points), 2.0
        )
        self.assertAlmostEqual(
            max(y for _x, y in points) - min(y for _x, y in points), 20.0
        )

    def test_linear_takeoff_snap_skips_degenerate_segments(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["linear"].thickness = 2.0
        harness._current_takeoffs["t1"] = Takeoff(
            uid="t1",
            condition_uid="linear",
            position=[5.0, 5.0, 5.0, 5.0],
        )
        self.assertEqual(harness._build_takeoff_snap_segments(), [])

    def test_linear_takeoff_snap_ignores_trailing_unpaired_coordinate(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["linear"].thickness = 2.0
        harness._current_takeoffs["t1"] = Takeoff(
            uid="t1",
            condition_uid="linear",
            position=[0.0, 0.0, 10.0, 0.0, 99.0],
        )
        self.assertEqual(
            harness._build_takeoff_snap_segments(),
            [
                (0.0, 1.0, 10.0, 1.0),
                (0.0, -1.0, 10.0, -1.0),
            ],
        )

    def test_hidden_condition_takeoffs_do_not_contribute_snap_segments(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["linear"].layer_visible = False
        harness._current_takeoffs["t1"] = Takeoff(
            uid="t1",
            condition_uid="linear",
            position=[0.0, 0.0, 10.0, 0.0],
        )
        harness._current_takeoffs["orphan"] = Takeoff(
            uid="orphan",
            condition_uid="deleted-condition",
            position=[0.0, 0.0, 10.0, 0.0],
        )
        self.assertEqual(harness._build_takeoff_snap_segments(), [])

    def test_linear_takeoff_snap_uses_default_border_for_non_positive_thickness(
        self,
    ):
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._current_conditions["linear"].thickness = 0.0
        harness._current_takeoffs["t1"] = Takeoff(
            uid="t1",
            condition_uid="linear",
            position=[0.0, 0.0, 10.0, 0.0],
        )
        self.assertEqual(
            harness._build_takeoff_snap_segments(),
            [
                (0.0, 0.5, 10.0, 0.5),
                (0.0, -0.5, 10.0, -0.5),
            ],
        )

    def test_pdf_extraction_failure_is_not_retried_by_queries(self):
        _snap_support_FakePDFRenderer.open_ok = False
        harness = _snap_support_PlacementHarness()
        with self.assertLogs(placement_mode.logger, level="WARNING"):
            harness._ensure_pdf_snap_index()
        for _query in range(5):
            harness._query_pdf_line_snap(10.0, 20.0, 8)
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 1)
        self.assertEqual(_snap_support_FakePDFRenderer.extract_calls, 0)

    def test_failed_pdf_read_is_retried_after_the_next_invalidation(self):
        _snap_support_FakePDFRenderer.open_ok = False
        harness = _snap_support_PlacementHarness()
        with self.assertLogs(placement_mode.logger, level="WARNING"):
            harness._ensure_pdf_snap_index()
        _snap_support_FakePDFRenderer.open_ok = True
        harness._invalidate_snap_index()
        harness._ensure_pdf_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 2)
        self.assertEqual(
            harness._pdf_snap_index.build_calls, [[(2.0, 196.0, 6.0, 192.0)]]
        )
        harness._invalidate_snap_index()
        harness._ensure_pdf_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 2)

    def test_pdf_snap_waits_until_page_load_geometry_is_ready(self):
        harness = _snap_support_PlacementHarness()
        harness._load_geometry_ready = False
        self.assertIsNone(harness._query_pdf_line_snap(10.0, 20.0, 8))
        harness._ensure_pdf_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 0)
        self.assertTrue(harness._pdf_snap_index_dirty)
        harness._load_geometry_ready = True
        harness._ensure_pdf_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.extract_calls, 1)
        self.assertFalse(harness._pdf_snap_index_dirty)

    def test_pdf_snap_waits_for_current_page_uid_to_match_page(self):
        harness = _snap_support_PlacementHarness()
        harness._current_bid_page_uid = "previous-page"
        self.assertIsNone(harness._query_pdf_line_snap(10.0, 20.0, 8))
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 0)
        self.assertTrue(harness._pdf_snap_index_dirty)
        harness._current_bid_page_uid = harness._current_page.uid
        harness._ensure_pdf_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.extract_calls, 1)
        self.assertFalse(harness._pdf_snap_index_dirty)

    def test_every_pdfium_call_runs_under_the_shared_lock(self):
        lock = MagicMock()
        held = []
        lock.__enter__.side_effect = lambda: held.append(True)
        lock.__exit__.side_effect = lambda *_: held.clear()
        calls = []

        def recorded(name):
            method = getattr(_snap_support_FakePDFRenderer, name)

            def call(renderer, *args):
                calls.append((name, bool(held), *args[:1]))
                return method(renderer, *args)

            return call

        expected = [
            ("open", True, "drawing.pdf"),
            ("extract_path_segments", True, 3),
            ("extract_path_items", True, 3),
            ("page_info", True, 3),
            ("close", True),
        ]
        with (
            patch.object(placement_mode, "pdfium_lock", lock),
            patch.multiple(
                _snap_support_FakePDFRenderer,
                **{call[0]: recorded(call[0]) for call in expected},
            ),
        ):
            harness = _snap_support_PlacementHarness()
            harness._current_page.page_index = 3
            harness._ensure_pdf_snap_index()
            self.assertEqual(calls, expected)
            calls.clear()
            with (
                patch.object(
                    _snap_support_FakePDFRenderer, "page_info", side_effect=RuntimeError
                ),
                self.assertLogs(placement_mode.logger, "ERROR"),
            ):
                self.assertIsNone(
                    placement_mode.extract_pdf_snap_segments(harness._pdf_snap_source())
                )
            self.assertEqual(calls[-1], ("close", True))
        self.assertEqual(held, [])

    def _segments(self, layer="main", fallback=(200.0, 100.0), **sizes):
        source = _snap_support_PlacementHarness()._pdf_snap_source()
        source = source._replace(
            layer=layer,
            fallback_width_pts=fallback[0],
            fallback_height_pts=fallback[1],
            overlay_rect=(5.0, 7.0, 400.0, 300.0),
        )
        page = {
            "raw_segments": [(10.0, 20.0, 40.0, 5.0)],
            "media_width": 0.0,
            "media_height": 0.0,
            **sizes,
        }
        with patch.multiple(_snap_support_FakePDFRenderer, **page):
            return placement_mode.extract_pdf_snap_segments(source)

    def test_pdf_lines_are_measured_from_the_top_of_the_right_page_box(self):
        media = {"media_width": 200.0, "media_height": 80.0}
        crop = {"crop_width": 200.0, "crop_height": 60.0}
        unknown = {"page_info": lambda *_: None}
        for label, options, expected in (
            ("page", {}, (20, 160, 80, 190)),
            ("media box", media, (20, 120, 80, 150)),
            ("media width only", {"media_width": 200.0}, (20, 160, 80, 190)),
            ("media height only", {"media_height": 80.0}, (20, 160, 80, 190)),
            ("crop box", {**media, **crop}, (20, 80, 80, 110)),
            ("crop height only", {**media, "crop_height": 60.0}, (20, 120, 80, 150)),
            ("crop width only", {**media, "crop_width": 200.0}, (20, 120, 80, 150)),
            ("turned", {**media, "intrinsic_rotation": 180}, (380, 40, 320, 10)),
            ("size from the view", unknown, (20, 160, 80, 190)),
            ("no width", {"page_width": 0.0}, (20, 160, 80, 190)),
            ("no height", {"page_height": 0.0}, (20, 160, 80, 190)),
            ("small page", {"page_height": 0.5}, (20, -39, 80, -9)),
            ("overlay", {"layer": "overlay"}, (50, 494, 170, 584)),
        ):
            with self.subTest(label):
                self.assertEqual(self._segments(**options), [expected])

    def test_pdf_lines_without_a_page_size_give_no_snap_targets(self):
        unknown = {"page_info": lambda *_: None}
        for label, options in (
            ("no width", {**unknown, "fallback": (0.0, 100.0)}),
            ("no height", {**unknown, "fallback": (100.0, 0.0)}),
            ("overlay", {**unknown, "layer": "overlay"}),
            ("overlay height", {"layer": "overlay", "page_height": 0.0}),
            ("overlay width", {"layer": "overlay", "page_width": 0.0}),
        ):
            with self.subTest(label):
                self.assertEqual(self._segments(**options), [])

    def test_overlay_points_are_scaled_turned_and_moved(self):
        move = placement_mode.overlay_source_point_to_page_point
        rect = (5.0, 7.0, 200.0, 150.0)
        root = math.sqrt(3.0)
        for rotation, expected in (
            (0.0, (25.0, 67.0)),
            (math.pi / 6, (10 * root - 25.0, 17.0 + 30 * root)),
            (math.pi / 2, (-55.0, 27.0)),
        ):
            with self.subTest(rotation=rotation):
                point = move(10.0, 20.0, 100.0, 50.0, rect, rotation)
                self.assertAlmostEqual(point[0], expected[0])
                self.assertAlmostEqual(point[1], expected[1])
        self.assertEqual(
            move(10.0, 20.0, 0.5, 0.5, (5.0, 7.0, 0.5, 0.5), 0.0), (15.0, 27.0)
        )
        for width, height, box in (
            (0.0, 50.0, rect),
            (100.0, 0.0, rect),
            (-0.5, 50.0, rect),
            (100.0, -0.5, rect),
            (100.0, 50.0, (5.0, 7.0, 0.0, 150.0)),
            (100.0, 50.0, (5.0, 7.0, 200.0, 0.0)),
            (100.0, 50.0, (5.0, 7.0, -0.5, 150.0)),
            (100.0, 50.0, (5.0, 7.0, 200.0, -0.5)),
        ):
            with self.subTest(width=width, height=height, box=box):
                point = move(10.0, 20.0, width, height, box, 1.0)
                self.assertEqual(point, (10.0, 20.0))

    def test_only_points_of_the_overlay_are_moved(self):
        harness = _snap_support_PlacementHarness()
        move = harness._pdf_intelligence_point_to_page_point
        page = harness._current_page
        page.overlay_frame = lambda _size: SimpleNamespace(
            overlay_rect_page_points=lambda: (5.0, 7.0, 20.0, 30.0)
        )
        self.assertEqual(move("main", 3.0, 4.0, 10.0, 10.0), (3.0, 4.0))
        self.assertEqual(move("overlay", 3.0, 4.0, 10.0, 10.0), (11.0, 19.0))
        for width, height in ((0.0, 10.0), (10.0, 0.0)):
            self.assertEqual(move("overlay", 3.0, 4.0, width, height), (3.0, 4.0))
        harness._current_page = None
        self.assertEqual(move("overlay", 3.0, 4.0, 10.0, 10.0), (3.0, 4.0))

    def test_overlay_points_of_a_turned_page_are_found_on_the_unturned_page(self):
        harness = _snap_support_PlacementHarness()
        harness._pdf_snap_cache_key = lambda: "key"
        harness._pdf_intelligence_source = lambda: ("overlay", "overlay.pdf", 0)
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                harness._current_page = Page(
                    uid="page",
                    name="Page",
                    width_pts=3024.0,
                    height_pts=2160.0,
                    scale_factor1=0.125,
                    scale_factor2=12.0,
                    rotation=rotation,
                    overlay_rect=(100.0, 50.0, 2000.0, 1000.0),
                )
                self.assertEqual(
                    harness._pdf_intelligence_point_to_page_point(
                        "overlay", 10.0, 5.0, 100.0, 50.0
                    ),
                    (225.0, 112.5),
                )
                self.assertEqual(
                    harness._pdf_snap_source().overlay_rect,
                    (75.0, 37.5, 1500.0, 750.0),
                )

    def test_overlay_points_are_found_on_a_page_without_a_stored_size(self):
        harness = _snap_support_PlacementHarness()
        harness._pdf_snap_cache_key = lambda: "key"
        harness._pdf_intelligence_source = lambda: ("overlay", "overlay.pdf", 0)
        harness._pdf_width_pts, harness._pdf_height_pts = 3024.0, 2160.0
        harness._current_page = Page(
            uid="page",
            name="Page",
            image_path="drawing.pdf",
            scale_factor1=0.125,
            scale_factor2=12.0,
            overlay_rect=(100.0, 50.0, 2000.0, 1000.0),
        )
        point = harness._pdf_intelligence_point_to_page_point(
            "overlay", 10.0, 5.0, 100.0, 50.0
        )
        self.assertEqual(point, (225.0, 112.5))
        self.assertEqual(
            harness._pdf_snap_source().overlay_rect, (75.0, 37.5, 1500.0, 750.0)
        )

    def test_the_pdf_source_takes_its_size_from_the_shown_page_first(self):
        harness = _snap_support_PlacementHarness()
        source = harness._pdf_snap_source()
        self.assertEqual(source.overlay_rect, (0.0, 0.0, 0.0, 0.0))
        self.assertEqual(source.overlay_rotation, 0.0)
        page = harness._current_page
        keys = {source.cache_key}
        for shown, stored, expected in (
            ((300.0, 150.0), (77.0, 88.0), (300.0, 150.0)),
            ((300.0, 151.0), (77.0, 88.0), (300.0, 151.0)),
            ((0.0, 0.0), (77.0, 88.0), (77.0, 88.0)),
            ((0.0, 0.0), (77.0, 89.0), (77.0, 89.0)),
            ((0.0, 0.0), (78.0, 89.0), (78.0, 89.0)),
            ((0.0, 0.0), (0.0, 0.0), (0.0, 0.0)),
        ):
            with self.subTest(shown=shown, stored=stored):
                harness._pdf_width_pts, harness._pdf_height_pts = shown
                page.width_pts, page.height_pts = stored
                source = harness._pdf_snap_source()
                size = (source.fallback_width_pts, source.fallback_height_pts)
                self.assertEqual(size, expected)
                keys.add(source.cache_key)
        self.assertEqual(len(keys), 7)

    def test_each_file_is_read_once_until_the_page_shows_another(self):
        service = _snap_support_DeferredJobService()
        harness = _snap_support_PlacementHarness()
        harness._rendering_service = service

        def show(path):
            harness._current_page.image_path = path
            harness._invalidate_snap_index()
            return harness._ensure_pdf_snap_index()

        first = show("a.pdf")
        self.assertIs(show("a.pdf"), first)
        self.assertEqual((service.submitted, service.cancelled), (1, []))
        service.finish()
        self.assertIsNone(harness._pdf_snap_request_id)
        loaded = show("a.pdf")
        self.assertEqual(loaded.size(), 1)
        self.assertEqual((service.submitted, service.cancelled), (1, []))
        waiting = show("b.pdf")
        self.assertEqual(waiting.size(), 0)
        self.assertEqual((service.submitted, service.cancelled), (2, []))
        self.assertEqual(show("a.pdf").size(), 0)
        self.assertEqual((service.submitted, service.cancelled), (3, ["job-2"]))
        service.finish(1)
        self.assertEqual(show("a.pdf").size(), 1)
        for path in ("picture.png", ""):
            self.assertEqual(show(path).size(), 0)
        self.assertEqual((service.submitted, service.cancelled), (3, ["job-2"]))
        for path in ("c.pdf", "", "picture.png", "c.pdf"):
            show(path)
        self.assertEqual(
            (service.submitted, service.cancelled), (5, ["job-2", "job-4"])
        )

    def test_a_waiting_job_does_not_keep_a_closed_view(self):
        service = _snap_support_DeferredJobService()
        harness = _snap_support_PlacementHarness()
        harness._rendering_service = service
        harness._ensure_pdf_snap_index()
        closed = weakref.ref(harness)
        del harness
        gc.collect()
        self.assertIsNone(closed())
        service.finish()

    def test_a_job_without_a_result_leaves_an_empty_incomplete_index(self):
        index = _snap_support_FakeSnapIndex()
        index.build([(1.0, 2.0, 3.0, 4.0)])
        for success, value in ((False, (index, True)), (True, None)):
            with self.subTest(success=success):
                service = _snap_support_DeferredJobService()
                harness = _snap_support_PlacementHarness()
                harness._rendering_service = service
                harness._ensure_pdf_snap_index()
                request_id, _job, callback = service.pending.pop()
                callback(RenderResult(request_id, success, value, None))
                self.assertEqual(harness._pdf_snap_index.size(), 0)
                self.assertFalse(harness._pdf_snap_index_complete)

    def test_the_takeoff_index_is_built_once_per_change(self):
        harness = _snap_support_PlacementHarness()
        index = harness._ensure_takeoff_snap_index()
        for builds in (1, 2):
            for _ in range(2):
                self.assertIs(harness._ensure_takeoff_snap_index(), index)
                self.assertEqual(len(index.build_calls), builds)
            harness._invalidate_snap_index()

    def test_the_pdf_line_switch_wins_over_a_loaded_index(self):
        harness = _snap_support_PlacementHarness()
        _snap_support_FakeSnapIndex.query_result = hit = (1.0, 2.0, 1, 0)
        self.assertEqual(harness._query_pdf_line_snap(1.0, 2.0, 8), hit)
        for name in ("_snap_to_pdf_lines_enabled", "_load_geometry_ready"):
            with self.subTest(name):
                setattr(harness, name, False)
                self.assertIsNone(harness._query_pdf_line_snap(1.0, 2.0, 8))
                setattr(harness, name, True)

    def test_unusable_takeoffs_do_not_hide_the_borders_of_later_ones(self):
        harness = _snap_support_PlacementHarness()
        area = Condition("area", condition_type=Condition.TYPE_AREA)
        harness._current_conditions.update(
            area=area,
            hidden=dataclasses.replace(area, uid="hidden", layer_visible=False),
            curved=Condition(
                "curved", condition_type=Condition.TYPE_LINEAR, is_curved_segment=True
            ),
            count=Condition(
                "count", condition_type=Condition.TYPE_COUNT, width=2.0, depth=2.0
            ),
        )
        triangle = [0.0, 0.0, 9.0, 0.0, 9.0, 9.0]
        harness._current_takeoffs = {
            str(index): Takeoff(str(index), condition, position=position)
            for index, (condition, position) in enumerate(
                (
                    ("hidden", triangle),
                    ("curved", [0.0, 0.0, 9.0, 0.0]),
                    ("linear", [5.0, 5.0]),
                    ("area", [0.0, 0.0, 1.0, 1.0]),
                    ("count", [5.0]),
                    ("area", [*triangle, 9.0, 9.0, 7.0]),
                    ("area", triangle),
                )
            )
        }
        self.assertEqual(
            harness._build_takeoff_snap_segments(),
            [(0.0, 0.0, 9.0, 0.0), (9.0, 0.0, 9.0, 9.0), (9.0, 9.0, 0.0, 0.0)] * 2,
        )

    def test_every_part_of_a_bent_line_gives_both_borders(self):
        harness = _snap_support_PlacementHarness()
        harness._current_conditions["linear"].thickness = 10.0
        harness._current_takeoffs = {
            "1": Takeoff(
                "1",
                "linear",
                position=[0.0, 0.0, 30.0, 40.0, 30.0, 90.0, 60.0, 90.0],
            )
        }
        self.assertEqual(
            harness._build_takeoff_snap_segments(),
            [
                (-4.0, 3.0, 26.0, 43.0),
                (4.0, -3.0, 34.0, 37.0),
                (25.0, 40.0, 25.0, 90.0),
                (35.0, 40.0, 35.0, 90.0),
                (30.0, 95.0, 60.0, 95.0),
                (30.0, 85.0, 60.0, 85.0),
            ],
        )

    def test_grid_fallback_still_rounds_when_snap_index_is_empty(self):

        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        ost_x, ost_y, _cx, _cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(10.4, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (10, 21))
        self.assertEqual(snap_kind, placement_mode.GRID)

    def test_snap_priority_uses_takeoffs_before_pdf_and_grid(self):

        harness = _snap_support_PlacementHarness()
        harness._query_takeoff_snap = lambda *_args: (
            1.0,
            2.0,
            placement_mode.ENDPOINT,
            0,
        )
        harness._query_pdf_line_snap = lambda *_args: self.fail(
            "PDF snap should not run after takeoff hit"
        )
        ost_x, ost_y, cx, cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(10.4, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (1.0, 2.0))
        self.assertEqual((cx, cy), (0.5, 1.0))
        self.assertEqual(snap_kind, placement_mode.ENDPOINT)

    def test_snap_priority_uses_pdf_before_grid_when_takeoff_misses(self):

        harness = _snap_support_PlacementHarness()
        harness._query_takeoff_snap = lambda *_args: None
        harness._query_pdf_line_snap = lambda *_args: (
            3.0,
            4.0,
            placement_mode.PERPENDICULAR,
            0,
        )
        ost_x, ost_y, cx, cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(10.4, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (3.0, 4.0))
        self.assertEqual((cx, cy), (1.5, 2.0))
        self.assertEqual(snap_kind, placement_mode.PERPENDICULAR)

    def test_disabling_snap_sources_returns_unsnapped_cursor_position(self):

        harness = _snap_support_PlacementHarness()
        harness._snap_to_takeoffs_enabled = False
        harness._snap_to_pdf_lines_enabled = False
        harness._snap_to_grid_enabled = False
        ost_x, ost_y, _cx, _cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(10.4, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (10.4, 20.6))
        self.assertEqual(snap_kind, placement_mode.NONE)

    def test_zero_grid_threshold_disables_grid_snap(self):

        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._snap_to_takeoffs_enabled = False
        harness._snap_to_pdf_lines_enabled = False
        harness._snap_to_grid_threshold_px = 0
        ost_x, ost_y, _cx, _cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(10.4, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (10.4, 20.6))
        self.assertEqual(snap_kind, placement_mode.NONE)

    def test_non_positive_snap_increment_disables_grid_snap(self):

        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._snap_to_takeoffs_enabled = False
        harness._snap_to_pdf_lines_enabled = False
        harness._snap_increments = 0.0
        ost_x, ost_y, _cx, _cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(10.4, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (10.4, 20.6))
        self.assertEqual(snap_kind, placement_mode.NONE)

    def test_grid_snap_is_skipped_when_snapped_point_is_beyond_pixel_threshold(self):

        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._snap_to_takeoffs_enabled = False
        harness._snap_to_pdf_lines_enabled = False
        harness._snap_increments = 10.0
        # The nearest grid point (10, 20) is ~2.2 px away; the threshold is 1 px.
        harness._snap_to_grid_threshold_px = 1
        harness.snap_ost = lambda value: round(float(value) / 10.0) * 10.0
        ost_x, ost_y, _cx, _cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(12.0, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (12.0, 20.6))
        self.assertEqual(snap_kind, placement_mode.NONE)
        harness._snap_to_grid_threshold_px = 3
        ost_x, ost_y, _cx, _cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(12.0, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (10.0, 20.0))
        self.assertEqual(snap_kind, placement_mode.GRID)

    def test_disabled_or_zero_threshold_snap_sources_are_never_queried(self):

        harness = _snap_support_PlacementHarness()
        harness._snap_to_takeoffs_enabled = False
        harness._snap_to_pdf_lines_threshold_px = 0
        harness._placement_snap_from_scene(QtCore.QPointF(10.4, 20.6))
        self.assertEqual(_snap_support_FakeSnapIndex.instances, [])
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 0)

    def test_takeoff_snap_threshold_is_screen_pixel_based(self):

        harness = _snap_support_PlacementHarness()
        harness._snap_to_takeoffs_threshold_px = 16
        harness._placement_snap_from_scene(QtCore.QPointF(10.4, 20.6))
        takeoff_snap_index = _snap_support_FakeSnapIndex.instances[0]
        self.assertEqual(takeoff_snap_index.query_calls[-1], (10.4, 20.6, 2.0, True))

    def test_native_line_hit_returns_exact_hit_without_increment_quantizing(self):

        _snap_support_FakeSnapIndex.query_result = (
            10.4,
            20.6,
            placement_mode.PERPENDICULAR,
            0,
        )
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = None
        harness._snap_to_takeoffs_enabled = False
        ost_x, ost_y, cx, cy, snap_kind = harness._placement_snap_from_scene(
            QtCore.QPointF(10.4, 20.6)
        )
        self.assertEqual((ost_x, ost_y), (10.4, 20.6))
        self.assertEqual((cx, cy), (5.2, 10.3))
        self.assertEqual(snap_kind, placement_mode.PERPENDICULAR)

    def test_angle_snap_distance_increment_applies_only_to_grid_snap(self):
        harness = _snap_support_PlacementHarness()
        grid_x, grid_y = harness._snap_angle_for_placement(
            0.0, 0.0, 10.4, 0.0, placement_mode.GRID
        )
        line_x, line_y = harness._snap_angle_for_placement(
            0.0, 0.0, 10.4, 0.0, placement_mode.PERPENDICULAR
        )
        self.assertEqual((grid_x, grid_y), (10.0, 0.0))
        self.assertEqual((line_x, line_y), (10.4, 0.0))

    def test_grid_distance_snap_rounds_to_increment_and_collapses_short_drags(self):
        harness = _snap_support_PlacementHarness()
        harness._snap_increments = 5.0
        for target_x, expected_x in ((12.0, 10.0), (13.0, 15.0)):
            snapped = harness._snap_placement_distance(0.0, 0.0, target_x, 0.0)
            self.assertAlmostEqual(snapped[0], expected_x)
            self.assertEqual(snapped[1], 0.0)
        # Distances that round to zero collapse back onto the origin.
        self.assertEqual(
            harness._snap_placement_distance(2.0, 3.0, 4.0, 3.0), (2.0, 3.0)
        )
        # A zero-length drag and a disabled increment leave the target untouched.
        self.assertEqual(
            harness._snap_placement_distance(2.0, 3.0, 2.0, 3.0), (2.0, 3.0)
        )
        harness._snap_increments = 0.0
        self.assertEqual(
            harness._snap_placement_distance(0.0, 0.0, 12.0, 0.0), (12.0, 0.0)
        )

    def test_default_mouse_snap_angles_are_15_unpressed_and_off_when_pressed(self):

        harness = _snap_support_PlacementHarness()
        x, y = harness._snap_angle(0.0, 0.0, 10.0, 3.0)
        length = (10.0**2 + 3.0**2) ** 0.5
        self.assertAlmostEqual(x, length * 0.9659258263, places=5)
        self.assertAlmostEqual(y, length * 0.2588190451, places=5)
        original = placement_mode.QGuiApplication
        try:
            placement_mode.QGuiApplication = type(
                "FakeGuiApplication",
                (),
                {
                    "keyboardModifiers": staticmethod(
                        lambda: Qt.KeyboardModifier.ShiftModifier
                    )
                },
            )
            self.assertEqual(
                harness._snap_angle(0.0, 0.0, 10.0, 3.0),
                (10.0, 3.0),
            )
        finally:
            placement_mode.QGuiApplication = original

    def test_zero_mouse_snap_angle_disables_angle_snap(self):
        harness = _snap_support_PlacementHarness()
        harness._mouse_unpressed_snap_angle = 0
        self.assertEqual(harness._snap_angle(0.0, 0.0, 10.0, 3.0), (10.0, 3.0))

    def test_a_slanted_distance_is_rounded_in_both_directions(self):
        harness = _snap_support_PlacementHarness()
        harness._snap_increments = 10.0
        x, y = harness._snap_placement_distance(1.0, 2.0, 1.0 + 5.4, 2.0 + 7.2)
        self.assertAlmostEqual(x, 7.0)
        self.assertAlmostEqual(y, 10.0)

    def test_the_smallest_snap_angle_is_one_degree(self):
        harness = _snap_support_PlacementHarness()
        harness._mouse_unpressed_snap_angle = 1
        angle = math.radians(10.4)
        x, y = harness._snap_angle(0, 0, 100 * math.cos(angle), 100 * math.sin(angle))
        self.assertAlmostEqual(math.degrees(math.atan2(y, x)), 10.0)

    def test_configured_pressed_mouse_snap_angle_uses_shift_state(self):

        harness = _snap_support_PlacementHarness()
        harness._mouse_pressed_snap_angle = 90
        original = placement_mode.QGuiApplication
        try:
            placement_mode.QGuiApplication = type(
                "FakeGuiApplication",
                (),
                {
                    "keyboardModifiers": staticmethod(
                        lambda: Qt.KeyboardModifier.ShiftModifier
                    )
                },
            )
            x, y = harness._snap_angle(0.0, 0.0, 3.0, 10.0)
        finally:
            placement_mode.QGuiApplication = original
        self.assertAlmostEqual(x, 0.0, places=5)
        self.assertAlmostEqual(y, (3.0**2 + 10.0**2) ** 0.5, places=5)

    def test_right_angle_target_uses_first_point_axis_when_snap_enabled(self):
        harness = _snap_support_PlacementHarness()
        harness._snap_to_right_angle_enabled = True
        harness._place_points = [(10.0, 10.0)]
        x, y, active = harness._right_angle_target_from_first_point(10.5, 20.0)
        self.assertTrue(active)
        self.assertEqual((x, y), (10.0, 20.0))
        x, y, active = harness._right_angle_target_from_first_point(20.0, 9.5)
        self.assertTrue(active)
        self.assertEqual((x, y), (20.0, 10.0))
        x, y, active = harness._right_angle_target_from_first_point(30.0, 40.0)
        self.assertFalse(active)
        self.assertEqual((x, y), (30.0, 40.0))
        harness._place_points = []
        x, y, active = harness._right_angle_target_from_first_point(10.5, 20.0)
        self.assertFalse(active)
        self.assertEqual((x, y), (10.5, 20.0))

    def test_right_angle_snap_threshold_controls_target_distance(self):
        harness = _snap_support_PlacementHarness()
        harness._snap_to_right_angle_enabled = True
        harness._snap_to_right_angle_threshold_px = 0
        harness._place_points = [(10.0, 10.0)]
        x, y, active = harness._right_angle_target_from_first_point(10.5, 20.0)
        self.assertFalse(active)
        self.assertEqual((x, y), (10.5, 20.0))

    def test_a_snap_distance_of_one_pixel_snaps_and_of_zero_does_not(self):
        cursor = QtCore.QPointF(10.1, 20.1)
        for threshold in (0, 1):
            with self.subTest(threshold=threshold, target="grid"):
                harness = _snap_support_PlacementHarness()
                harness.mapFromScene = QtCore.QPointF.toPoint
                harness._snap_to_takeoffs_enabled = False
                harness._snap_to_pdf_lines_enabled = False
                harness._snap_to_grid_threshold_px = threshold
                kind = harness._placement_snap_from_scene(cursor)[-1]
                self.assertEqual(
                    kind, placement_mode.GRID if threshold else placement_mode.NONE
                )
            with self.subTest(threshold=threshold, target="lines"):
                _snap_support_FakeSnapIndex.instances.clear()
                harness = _snap_support_PlacementHarness()
                harness._snap_to_takeoffs_threshold_px = threshold
                harness._snap_to_pdf_lines_threshold_px = threshold
                harness._placement_snap_from_scene(cursor)
                self.assertEqual(
                    sum(
                        len(index.query_calls)
                        for index in _snap_support_FakeSnapIndex.instances
                    ),
                    2 * threshold,
                )
            with self.subTest(threshold=threshold, target="right angle"):
                harness = _snap_support_PlacementHarness()
                harness.mapFromScene = QtCore.QPointF.toPoint
                harness._snap_to_right_angle_enabled = True
                harness._snap_to_right_angle_threshold_px = threshold
                harness._place_points = [(10.0, 10.0)]
                self.assertEqual(
                    harness._right_angle_target_from_first_point(10.1, 20.0),
                    (10.0, 20.0, True) if threshold else (10.1, 20.0, False),
                )

    def test_right_angle_target_disabled_when_snap_is_off(self):
        harness = _snap_support_PlacementHarness()
        harness._place_points = [(10.0, 10.0)]
        x, y, active = harness._right_angle_target_from_first_point(10.5, 20.0)
        self.assertFalse(active)
        self.assertEqual((x, y), (10.5, 20.0))

    def test_right_angle_snap_disabled_uses_area_angle_snap(self):

        harness = _snap_support_PreviewHarness()
        harness._current_conditions["area"] = Condition(
            uid="area",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        harness._place_session_uid = "area"
        harness._place_points = [(10.0, 10.0), (20.0, 10.0)]
        harness._snap_to_right_angle_enabled = False
        harness.snap_result = (10.5, 20.0, 10.5, 20.0, placement_mode.NONE)
        harness.update_place_preview(QtCore.QPointF(10.5, 20.0))
        expected = harness._snap_angle(20.0, 10.0, 10.5, 20.0)
        endpoint_handle = harness.handle_points[2]
        self.assertAlmostEqual(endpoint_handle[0], expected[0], places=5)
        self.assertAlmostEqual(endpoint_handle[1], expected[1], places=5)
        self.assertNotEqual(endpoint_handle[:2], (10.0, 20.0))

    def test_snap_to_right_angle_can_snap_area_point_to_first_point_axis(self):

        harness = _snap_support_PreviewHarness()
        harness._current_conditions["area"] = Condition(
            uid="area",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        harness._place_session_uid = "area"
        harness._place_points = [(10.0, 10.0), (20.0, 10.0)]
        harness._snap_to_right_angle_enabled = True
        harness._snap_to_right_angle_threshold_px = 1
        harness.snap_result = (10.5, 20.0, 10.5, 20.0, placement_mode.NONE)
        harness.update_place_preview(QtCore.QPointF(10.5, 20.0))
        endpoint_handle = harness.handle_points[2]
        self.assertEqual(endpoint_handle[:2], (10.0, 20.0))

    def test_snap_to_right_angle_hides_indicator_when_final_endpoint_is_not_right_angle(
        self,
    ):

        harness = _snap_support__area_preview_harness(
            points=[(10.0, 10.0), (11.0, 10.0)],
            snap_result=(10.5, 20.0, 10.5, 20.0, placement_mode.NONE),
        )
        harness.update_place_preview(QtCore.QPointF(10.5, 20.0))
        endpoint_handle = harness.handle_points[2]
        self.assertAlmostEqual(endpoint_handle[0], 11.0)
        self.assertEqual(_snap_support__indicator_lines(harness), [])

    def test_snap_to_right_angle_indicator_shows_for_final_x_axis_alignment(self):

        harness = _snap_support__area_preview_harness(
            points=[(10.0, 10.0), (20.0, 10.0)],
            snap_result=(10.5, 20.0, 10.5, 20.0, placement_mode.NONE),
        )
        harness.update_place_preview(QtCore.QPointF(10.5, 20.0))
        indicator_lines = _snap_support__indicator_lines(harness)
        self.assertEqual(len(indicator_lines), 1)
        endpoint_handle = harness.handle_points[2]
        self.assertEqual(endpoint_handle[:2], (10.0, 20.0))
        indicator = indicator_lines[0].line()
        self.assertAlmostEqual(indicator.x2(), endpoint_handle[0])
        self.assertAlmostEqual(indicator.y2(), endpoint_handle[1])

    def test_snap_to_right_angle_indicator_shows_for_final_y_axis_alignment(self):

        harness = _snap_support__area_preview_harness(
            points=[(10.0, 10.0), (10.0, 20.0)],
            snap_result=(20.0, 10.5, 20.0, 10.5, placement_mode.NONE),
        )
        harness.update_place_preview(QtCore.QPointF(20.0, 10.5))
        indicator_lines = _snap_support__indicator_lines(harness)
        self.assertEqual(len(indicator_lines), 1)
        endpoint_handle = harness.handle_points[2]
        self.assertAlmostEqual(endpoint_handle[0], 20.0)
        self.assertAlmostEqual(endpoint_handle[1], 10.0)
        indicator = indicator_lines[0].line()
        self.assertAlmostEqual(indicator.x2(), endpoint_handle[0])
        self.assertAlmostEqual(indicator.y2(), endpoint_handle[1])

    def test_snap_to_right_angle_disabled_hides_indicator(self):

        harness = _snap_support__area_preview_harness(
            points=[(10.0, 10.0), (20.0, 10.0)],
            snap_result=(10.5, 20.0, 10.5, 20.0, placement_mode.NONE),
        )
        harness._snap_to_right_angle_enabled = False
        harness.update_place_preview(QtCore.QPointF(10.5, 20.0))
        self.assertEqual(_snap_support__indicator_lines(harness), [])

    def test_snap_to_right_angle_ends_the_side_at_the_mouse_angle(self):
        harness = _snap_support_PlacementHarness()
        harness._place_points = [(10.0, 10.0), (20.0, 10.0)]
        harness._snap_to_right_angle_enabled = True
        harness._snap_to_right_angle_threshold_px = 1
        endpoint = harness._area_final_endpoint_for_placement(
            20.0, 10.0, 10.5, 16.0, placement_mode.NONE
        )
        self.assertTrue(endpoint.right_angle_candidate_active)
        self.assertTrue(endpoint.right_angle_indicator_active)
        self.assertEqual(endpoint.final_x, 10.0)
        self.assertAlmostEqual(
            endpoint.final_y, 10.0 + 10.0 * math.tan(math.radians(30.0))
        )

    def test_snap_to_right_angle_respects_zero_pressed_mouse_snap_angle(self):

        harness = _snap_support_PlacementHarness()
        harness._place_points = [(10.0, 10.0), (20.0, 10.0)]
        harness._snap_to_right_angle_enabled = True
        harness._snap_to_right_angle_threshold_px = 1
        harness._mouse_pressed_snap_angle = 0
        original = placement_mode.QGuiApplication
        try:
            placement_mode.QGuiApplication = type(
                "FakeGuiApplication",
                (),
                {
                    "keyboardModifiers": staticmethod(
                        lambda: Qt.KeyboardModifier.ShiftModifier
                    )
                },
            )
            endpoint = harness._area_final_endpoint_for_placement(
                20.0, 10.0, 10.5, 16.0, placement_mode.NONE
            )
        finally:
            placement_mode.QGuiApplication = original
        self.assertTrue(endpoint.right_angle_candidate_active)
        self.assertTrue(endpoint.right_angle_indicator_active)
        self.assertEqual((endpoint.final_x, endpoint.final_y), (10.0, 16.0))

    def test_odd_length_takeoff_position_is_ignored_safely(self):
        harness = _snap_support_PlacementHarness()
        harness._current_takeoffs["t1"] = Takeoff(
            uid="t1",
            condition_uid="linear",
            position=[1.0, 2.0, 3.0],
        )
        self.assertEqual(harness._build_takeoff_snap_segments(), [])

    def test_rotated_pdf_segments_are_mapped_to_rendered_page_coordinates(self):
        _snap_support_FakePDFRenderer.raw_segments = [
            (1031.58, 1792.26, 1143.0, 1774.26)
        ]
        _snap_support_FakePDFRenderer.page_width = 2592.0
        _snap_support_FakePDFRenderer.page_height = 1728.0
        _snap_support_FakePDFRenderer.media_width = 2592.0
        _snap_support_FakePDFRenderer.media_height = 1728.0
        _snap_support_FakePDFRenderer.crop_width = 1728.0
        _snap_support_FakePDFRenderer.crop_height = 2592.0
        _snap_support_FakePDFRenderer.intrinsic_rotation = 270
        harness = _snap_support_PlacementHarness()
        harness._pdf_width_pts = 2592.0
        harness._pdf_height_pts = 1728.0
        harness._ensure_pdf_snap_index()
        snap_index = _snap_support_FakeSnapIndex.instances[-1]
        self.assertEqual(
            snap_index.build_calls[-1][0],
            (
                (2592.0 - 1792.26) * 2.0,
                (1728.0 - 1031.58) * 2.0,
                (2592.0 - 1774.26) * 2.0,
                (1728.0 - 1143.0) * 2.0,
            ),
        )

    def test_pdf_raw_point_rotation_mapping(self):
        harness = _snap_support_PlacementHarness()
        self.assertEqual(
            harness._pdf_raw_point_to_page_point(10.0, 20.0, 100.0, 200.0, 0),
            (10.0, 180.0),
        )
        self.assertEqual(
            harness._pdf_raw_point_to_page_point(10.0, 20.0, 100.0, 200.0, 90),
            (20.0, 10.0),
        )
        self.assertEqual(
            harness._pdf_raw_point_to_page_point(10.0, 20.0, 100.0, 200.0, 180),
            (90.0, 20.0),
        )
        self.assertEqual(
            harness._pdf_raw_point_to_page_point(10.0, 20.0, 100.0, 200.0, 270),
            (180.0, 90.0),
        )
        self.assertEqual(
            harness._pdf_raw_point_to_page_point(10.0, 20.0, 100.0, 200.0, -90),
            (180.0, 90.0),
        )
        self.assertEqual(
            harness._pdf_raw_point_to_page_point(10.0, 20.0, 100.0, 200.0, 450),
            (20.0, 10.0),
        )

    def test_pdf_snap_cache_key_includes_rendered_pdf_width(self):
        harness = _snap_support_PlacementHarness()
        first_key = harness._pdf_snap_cache_key()
        harness._pdf_width_pts = 300.0
        second_key = harness._pdf_snap_cache_key()
        self.assertNotEqual(first_key, second_key)

    def test_pdf_snap_cache_key_includes_overlay_coordinate_calibration(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.overlay_image_path = "overlay.pdf"
        harness._current_page.image_show_mode = 1
        first_key = harness._pdf_snap_cache_key()
        harness._current_page.scale_factor1 = 0.125
        second_key = harness._pdf_snap_cache_key()
        self.assertNotEqual(first_key, second_key)

    def test_pdf_snap_cache_key_changes_with_overlay_geometry_and_is_stable_otherwise(
        self,
    ):
        harness = _snap_support_PlacementHarness()
        harness._current_page.overlay_image_path = "overlay.pdf"
        harness._current_page.image_show_mode = 1
        baseline = harness._pdf_snap_cache_key()
        self.assertEqual(baseline, harness._pdf_snap_cache_key())
        self.assertEqual(baseline[1], "overlay")
        harness._current_page.overlay_rect = (1.0, 2.0, 3.0, 4.0)
        rect_key = harness._pdf_snap_cache_key()
        self.assertNotEqual(baseline, rect_key)
        harness._current_page.overlay_rotation = 0.25
        rotation_key = harness._pdf_snap_cache_key()
        self.assertNotEqual(rect_key, rotation_key)
        harness._current_page.deskew_rotation_overlay = 0.125
        self.assertNotEqual(rotation_key, harness._pdf_snap_cache_key())

    def test_captured_overlay_source_maps_segments_like_the_live_page(self):
        _snap_support_FakePDFRenderer.raw_segments = [
            (10.0, 20.0, 40.0, 5.0),
            (0.0, 0.0, 100.0, 50.0),
        ]
        _snap_support_FakePDFRenderer.page_width = 100.0
        _snap_support_FakePDFRenderer.page_height = 50.0
        _snap_support_FakePDFRenderer.media_width = 100.0
        _snap_support_FakePDFRenderer.media_height = 50.0
        harness = _snap_support_PlacementHarness()
        harness._current_page.overlay_image_path = "overlay.pdf"
        harness._current_page.image_show_mode = 1
        harness._current_page.width_pts = 200.0
        harness._current_page.overlay_rotation = 0.3
        harness._current_page.deskew_rotation_overlay = 0.05
        harness._current_page.overlay_rect = (64.0, 32.0, 160.0, 96.0)
        source = harness._pdf_snap_source()
        segments = placement_mode.extract_pdf_snap_segments(source)
        expected = []
        for x1, y1, x2, y2 in _snap_support_FakePDFRenderer.raw_segments:
            ax, ay = harness._pdf_intelligence_point_to_page_point(
                "overlay", x1, 50.0 - y1, 100.0, 50.0
            )
            bx, by = harness._pdf_intelligence_point_to_page_point(
                "overlay", x2, 50.0 - y2, 100.0, 50.0
            )
            expected.append((ax * 2.0, ay * 2.0, bx * 2.0, by * 2.0))
        self.assertEqual(source.layer, "overlay")
        self.assertNotEqual(source.overlay_rect, (0.0, 0.0, 0.0, 0.0))
        self.assertEqual(segments, expected)

    def test_overlay_pdf_snap_points_map_through_overlay_rect_scale_and_rotation(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.overlay_image_path = "overlay.pdf"
        harness._current_page.image_show_mode = 2
        harness._current_page.width_pts = 200.0
        harness._current_page.overlay_offset_x = 999.0
        harness._current_page.overlay_offset_y = -999.0
        harness._current_page.overlay_rotation = math.pi / 2.0
        harness._current_page.overlay_rect = (
            64.0,
            32.0,
            200.0 / 72.0 * 64.0,
            100.0 / 72.0 * 64.0,
        )
        mapped = harness._pdf_intelligence_point_to_page_point(
            "overlay",
            10.0,
            20.0,
            100.0,
            50.0,
        )
        self.assertAlmostEqual(mapped[0], 32.0)
        self.assertAlmostEqual(mapped[1], 56.0)

    def test_composite_pdf_snap_uses_overlay_source(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.overlay_image_path = "overlay.pdf"
        harness._current_page.image_show_mode = 2
        harness._ensure_pdf_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.open_paths, ["overlay.pdf"])

    def test_raster_overlay_falls_back_to_main_pdf_snap_source(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.overlay_image_path = "overlay.tif"
        harness._current_page.image_show_mode = 2
        harness._ensure_pdf_snap_index()
        self.assertEqual(_snap_support_FakePDFRenderer.open_paths, ["drawing.pdf"])

    def test_snap_source_ignores_hidden_overlay_and_hidden_page_layer(self):
        harness = _snap_support_PlacementHarness()
        harness._current_page.overlay_image_path = "overlay.pdf"
        harness._current_page.image_show_mode = 0
        self.assertEqual(harness._pdf_intelligence_source(), ("main", "drawing.pdf", 0))
        harness._current_page.image_show_mode = 1
        self.assertEqual(
            harness._pdf_intelligence_source(), ("overlay", "overlay.pdf", 0)
        )
        harness._current_page.layer_visible = False
        self.assertIsNone(harness._pdf_intelligence_source())
        self.assertIsNone(harness._pdf_snap_cache_key())
        self.assertIsNone(harness._pdf_snap_source())
        self.assertEqual(_snap_support_FakePDFRenderer.open_calls, 0)

    def test_linear_preview_adds_start_and_current_endpoint_handles(self):

        harness = _snap_support_PreviewHarness()
        harness._place_points = [(0.0, 0.0)]
        harness._place_linear_dragging = True
        harness.snap_result = (10.0, 0.0, 10.0, 0.0, placement_mode.GRID)
        harness.update_place_preview(QtCore.QPointF(10.0, 0.0))
        self.assertEqual(harness.handle_points, [(0.0, 0.0, 4.0), (10.0, 0.0, 4.0)])
        self.assertEqual(harness.pattern_angles, [0.0])

    def test_diagonal_linear_preview_passes_line_direction_to_pattern(self):

        harness = _snap_support_PreviewHarness()
        harness._place_points = [(0.0, 0.0)]
        harness._place_linear_dragging = True
        harness.snap_result = (10.0, 10.0, 10.0, 10.0, placement_mode.GRID)
        harness.update_place_preview(QtCore.QPointF(10.0, 10.0))
        self.assertAlmostEqual(harness.pattern_angles[0], math.pi / 4.0)

    def test_area_preview_adds_current_endpoint_handle(self):

        harness = _snap_support_PreviewHarness()
        harness._current_conditions["area"] = Condition(
            uid="area",
            condition_type=Condition.TYPE_AREA,
            layer_visible=True,
        )
        harness._place_session_uid = "area"
        harness._place_points = [(0.0, 0.0), (5.0, 0.0)]
        harness.snap_result = (5.0, 5.0, 5.0, 5.0, placement_mode.GRID)
        harness.update_place_preview(QtCore.QPointF(5.0, 5.0))
        self.assertEqual(
            harness.handle_points,
            [
                (0.0, 0.0, 4.0),
                (5.0, 0.0, 4.0),
                (5.0, 5.0, 4.0),
                (2.5, 0.0, 2.5),
                (5.0, 2.5, 2.5),
            ],
        )

    def test_display_pattern_while_drawing_off_uses_outline_only_preview(self):
        harness = _snap_support_PlacementHarness()
        harness._scene = _snap_support_RecordingScene()
        harness._scene_builder = _snap_support_PatternPreviewSceneBuilder()
        harness._place_preview_items = []
        path = QPainterPath()
        path.addRect(0.0, 0.0, 12.0, 12.0)
        item = QGraphicsPathItem(path)
        condition = Condition(
            uid="area",
            condition_type=Condition.TYPE_AREA,
            display_grid_while_drawing=False,
        )
        harness._apply_pattern_preview(
            item,
            path,
            condition,
            QColor("#123456"),
            0.5,
            None,
        )
        self.assertEqual(harness._scene_builder.pattern_fill_calls, 0)
        self.assertEqual(harness._place_preview_items, [item])
        self.assertEqual(item.brush().style(), Qt.BrushStyle.NoBrush)
        self.assertEqual(item.pen().color(), QColor("#123456"))
        self.assertEqual(item.pen().widthF(), 2.0)
        self.assertTrue(item.pen().isCosmetic())
        self.assertEqual(item.zValue(), TAKEOFF_PREVIEW_BODY_Z)

    def test_linear_preview_uses_pattern_even_without_display_pattern_flag(self):
        harness = _snap_support_PlacementHarness()
        harness._scene = _snap_support_RecordingScene()
        harness._scene_builder = _snap_support_PatternPreviewSceneBuilder()
        harness._place_preview_items = []
        path = QPainterPath()
        path.addRect(0.0, 0.0, 12.0, 4.0)
        item = QGraphicsPathItem(path)
        condition = Condition(
            uid="linear",
            condition_type=Condition.TYPE_LINEAR,
            display_grid_while_drawing=False,
        )
        harness._apply_pattern_preview(
            item,
            path,
            condition,
            QColor("#123456"),
            0.5,
            None,
        )
        self.assertEqual(harness._scene_builder.pattern_fill_calls, 1)
        self.assertEqual(len(harness._place_preview_items), 2)
        self.assertIs(harness._place_preview_items[0], item)
        self.assertEqual(
            [preview.zValue() for preview in harness._place_preview_items],
            [TAKEOFF_PREVIEW_BODY_Z, TAKEOFF_PREVIEW_BODY_Z],
        )

    def test_area_pattern_preview_never_receives_line_orientation(self):
        harness = _snap_support_PlacementHarness()
        harness._scene = _snap_support_RecordingScene()
        harness._scene_builder = _snap_support_PatternPreviewSceneBuilder()
        harness._place_preview_items = []
        path = QPainterPath()
        path.addRect(0.0, 0.0, 12.0, 12.0)
        item = QGraphicsPathItem(path)
        condition = Condition(
            uid="area",
            condition_type=Condition.TYPE_AREA,
            display_grid_while_drawing=True,
        )
        harness._apply_pattern_preview(
            item, path, condition, QColor("#123456"), 0.5, None, 0.5
        )
        self.assertEqual(harness._scene_builder.pattern_fill_calls, 1)
        self.assertEqual(harness._scene_builder.pattern_angles, [None])
        self.assertEqual(len(harness._place_preview_items), 2)
        linear = Condition(uid="linear", condition_type=Condition.TYPE_LINEAR)
        harness._apply_pattern_preview(
            QGraphicsPathItem(path), path, linear, QColor("#123456"), 0.5, None, 0.5
        )
        self.assertEqual(harness._scene_builder.pattern_angles, [None, 0.5])

    def test_snap_cursor_marker_remains_line_snap_only(self):
        harness = _snap_support_PreviewHarness()
        harness._add_snap_cursor_marker(1.0, 2.0, placement_mode.GRID)
        self.assertEqual(harness.handle_points, [])
        harness._add_snap_cursor_marker(1.0, 2.0, placement_mode.ENDPOINT)
        self.assertEqual(harness.handle_points, [(1.0, 2.0, 4.0)])
        harness._add_snap_cursor_marker(3.0, 4.0, placement_mode.MIDPOINT)
        self.assertEqual(
            harness.handle_points,
            [(1.0, 2.0, 4.0), (3.0, 4.0, 4.0)],
        )


class TakeoffLifecyclePlacementTests(unittest.TestCase):
    def test_legacy_parented_point_and_linear_paste_use_their_own_geometry(self):

        for family, position, curve in (
            (Condition.TYPE_COUNT, [5, 5], -1),
            (Condition.TYPE_LINEAR, [2, 2, 6, 2], -1),
            (Condition.TYPE_LINEAR, [3, 3, 7, 3, 5, 3, 1], 0),
        ):
            with self.subTest(family=family, curve=curve):
                view = self.harness(Condition.TYPE_AREA, (0, 0), (1, 1), backout=True)
                view._linear_geom = ost_linear_geom
                condition = Condition(
                    uid="legacy", condition_type=family, width=1, depth=1
                )
                view._paste_backout_sources = [
                    {
                        "uid": "source",
                        "parent_uid": "old",
                        "condition": condition,
                        "position": position,
                        "rotation": 0,
                        "curve": curve,
                    }
                ]
                self.assertEqual(
                    view._paste_backout_validate_all([position]),
                    ([("parent", True)], True),
                )
                view._paste_backout_group_centroid = (0, 0)
                view._scene_pos_to_ost = lambda point: point
                view.snap_ost = float
                translated = view._paste_backout_compute_translations(QPointF(1, 2))[0]
                self.assertEqual(len(translated), len(position))
                if len(position) % 2:
                    self.assertEqual(translated[-1], position[-1])

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def harness(self, family, start, end, *, backout=False):
        view = PreviewHarness()
        view._paste_backout_sources = []
        cs = view._scene_builder.get_coordinate_system()
        cs.parse_position = list
        view._scene_builder = SimpleNamespace(get_coordinate_system=lambda: cs)
        view._current_conditions["tool"] = Condition(uid="tool", condition_type=family)
        view._place_session_uid = "tool"
        view._current_color_map["tool"] = ("#808080", 1.0)
        view._snap_increments = 0.1
        view._place_points = [start]
        view._place_area_rect_dragging = family == Condition.TYPE_AREA
        view._place_linear_dragging = family == Condition.TYPE_LINEAR
        view._area_in_progress = False
        view.area_placement_in_progress = SimpleNamespace(emit=lambda *_: None)
        view._linear_geom = SimpleNamespace(
            calc_chord_length=lambda x1, y1, x2, y2: math.hypot(x2 - x1, y2 - y1)
        )
        view.snap_result = (*end, *end, placement_mode.GRID)

        def call_QPointF(point):
            return QPointF(point)

        view.mapToScene = call_QPointF
        view._snap_angle_for_placement = lambda _x, _y, x, y, _kind: (x, y)
        view.created = []
        view.takeoff_created = SimpleNamespace(
            emit=lambda *args: view.created.append(args)
        )
        view.hole_created = view.takeoff_created
        if backout:
            view._backout_parent_uid = "parent"
            view._backout_active_uid = "tool"
            view._current_takeoffs["parent"] = Takeoff(
                uid="parent",
                condition_uid="tool",
                page_uid=view._current_bid_page_uid,
                position=[0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
            )
            view.is_inside_parent = lambda x, y: (
                0 <= x <= _PARENT_SIZE and 0 <= y <= _PARENT_SIZE
            )
        return view

    def release(self, view, family):
        def call_position():
            return QPointF()

        event = SimpleNamespace(position=call_position, accept=lambda: None)
        if family == Condition.TYPE_AREA:
            view.handle_place_release_area(event)
        else:
            view.handle_place_release_linear(event)

    def test_a_drag_of_the_minimum_size_creates_what_the_preview_showed(self):
        for family in (Condition.TYPE_LINEAR, Condition.TYPE_AREA):
            for direction in (-1, 1):
                with self.subTest(family=family, direction=direction):
                    start = (0.3, 0.3) if direction < 0 else (0.2, 0.2)
                    end = (0.2, 0.2) if direction < 0 else (0.3, 0.3)
                    if family == Condition.TYPE_LINEAR:
                        end = (end[0], start[1])
                    view = self.harness(family, start, end)
                    view.update_place_preview(QPointF())
                    self.assertTrue(view._place_preview_items)
                    self.release(view, family)
                    expected = (
                        [*start, *end]
                        if family == Condition.TYPE_LINEAR
                        else [
                            start[0],
                            start[1],
                            end[0],
                            start[1],
                            *end,
                            start[0],
                            end[1],
                        ]
                    )
                    self.assertEqual([args[1] for args in view.created], [expected])
                    corners = set(zip(expected[::2], expected[1::2], strict=True))
                    shown = [handle[:2] for handle in view.handle_points]
                    self.assertEqual(set(shown[: len(corners)]), corners)

    def test_backout_release_without_mouse_move_accepts_minimum_fractional_size(self):
        view = self.harness(Condition.TYPE_AREA, (0.2, 0.2), (0.3, 0.3), backout=True)
        self.release(view, Condition.TYPE_AREA)
        self.assertEqual(
            view.created,
            [
                (
                    "tool",
                    [0.2, 0.2, 0.3, 0.2, 0.3, 0.3, 0.2, 0.3],
                    "page-1",
                    "parent",
                )
            ],
        )

    def test_subminimum_geometry_does_not_commit(self):
        for family in (Condition.TYPE_LINEAR, Condition.TYPE_AREA):
            with self.subTest(family=family):
                view = self.harness(family, (0.2, 0.2), (0.24, 0.24))
                self.release(view, family)
                self.assertEqual(view.created, [])

    def test_subminimum_backout_preview_cannot_be_committed_as_last_valid(self):
        view = self.harness(Condition.TYPE_AREA, (0.2, 0.2), (0.24, 0.24), backout=True)
        view.update_place_preview(QPointF())
        self.assertIsNone(view._backout_last_valid_ost)
        self.release(view, Condition.TYPE_AREA)
        self.assertEqual(view.created, [])
        self.assertIsNone(view._backout_last_valid_ost)
        self.assertEqual(view._place_points, [(0.2, 0.2)])
        self.assertFalse(view._place_area_rect_dragging)
        self.assertTrue(view._area_in_progress)

    def test_paste_backout_checks_all_overlapping_candidate_parents(self):
        view = self.harness(Condition.TYPE_AREA, (0, 0), (1, 1), backout=True)
        view._current_takeoffs["parent"].position = [4, 4, 6, 4, 6, 6, 4, 6]
        view._current_takeoffs["large"] = Takeoff(
            uid="large",
            condition_uid="tool",
            page_uid=view._current_bid_page_uid,
            position=[0, 0, 10, 0, 10, 10, 0, 10],
        )
        results, valid = view._paste_backout_validate_all([[3, 3, 7, 3, 7, 7, 3, 7]])
        self.assertTrue(valid)
        self.assertEqual(results, [("large", True)])

    def test_concave_backout_paste_does_not_require_vertex_average_inside_parent(self):
        view = self.harness(Condition.TYPE_AREA, (0, 0), (1, 1), backout=True)
        view._current_takeoffs["parent"].position = [
            0,
            0,
            10,
            0,
            10,
            2,
            2,
            2,
            2,
            10,
            0,
            10,
        ]
        candidate = [0.2, 0.2, 9.8, 0.2, 9.8, 1.8, 1.8, 1.8, 1.8, 9.8, 0.2, 9.8]
        self.assertEqual(
            view._paste_backout_validate_all([candidate]), ([("parent", True)], True)
        )

    def test_pasted_backouts_must_not_collide_with_each_other(self):
        view = self.harness(Condition.TYPE_AREA, (0, 0), (1, 1), backout=True)
        candidates = [[1, 1, 5, 1, 5, 5, 1, 5], [3, 3, 7, 3, 7, 7, 3, 7]]
        results, valid = view._paste_backout_validate_all(candidates)
        self.assertFalse(valid)
        self.assertEqual(results, [("parent", True), ("", False)])

    def test_child_only_paste_retains_nested_source_parent(self):
        view = self.harness(Condition.TYPE_AREA, (0, 0), (1, 1), backout=True)
        view._paste_backout_sources = [
            {"uid": "child", "parent_uid": "source-root"},
            {"uid": "source-root", "parent_uid": "not-copied"},
        ]
        candidates = [[2, 2, 3, 2, 3, 3, 2, 3], [1, 1, 9, 1, 9, 9, 1, 9]]
        self.assertEqual(
            view._paste_backout_validate_all(candidates),
            ([("source-root", True), ("parent", True)], True),
        )

    def test_cyclic_source_parents_are_rejected_without_assignment(self):
        view = self.harness(Condition.TYPE_AREA, (0, 0), (1, 1), backout=True)
        view._paste_backout_sources = [
            {"uid": "a", "parent_uid": "b"},
            {"uid": "b", "parent_uid": "a"},
        ]
        candidates = [[2, 2, 3, 2, 3, 3, 2, 3], [5, 5, 6, 5, 6, 6, 5, 6]]
        self.assertEqual(
            view._paste_backout_validate_all(candidates),
            ([("", False), ("", False)], False),
        )

    def test_paste_backout_rejects_geometry_outside_every_parent(self):
        view = self.harness(Condition.TYPE_AREA, (0, 0), (1, 1), backout=True)
        results, valid = view._paste_backout_validate_all(
            [[8, 8, 12, 8, 12, 12, 8, 12]]
        )
        self.assertFalse(valid)
        self.assertEqual(results, [("", False)])
        self.assertEqual(view._paste_backout_validate_all([]), ([], False))


class AnnotationPlacementTests(unittest.TestCase):
    def setUp(self):
        _interaction_support__app()

    def test_dimension_annotation_preview_uses_live_dimension_label(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("dimension"))
        view._annotation_place_points = [(0.0, 0.0)]
        view.update_annotation_place_preview(QtCore.QPointF(255.0, 0.0))
        labels = [
            item
            for item in view._place_preview_items
            if isinstance(item, QGraphicsTextItem)
        ]
        paths = _interaction_support__preview_paths(view)
        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0].path().elementCount(), 6)
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].toPlainText(), "21' - 3\"")
        view.update_annotation_place_preview(QtCore.QPointF(18.0, 0.0))
        labels = [
            item
            for item in view._place_preview_items
            if isinstance(item, QGraphicsTextItem)
        ]
        self.assertEqual(labels[0].toPlainText(), "1' - 6\"")

    def test_dimension_annotation_commit_and_cancel_clear_preview(self):
        view = _interaction_support_AnnotationPlacementHarness()
        view._enter_annotation_place_mode("dimension")
        view._annotation_place_points = [(0.0, 0.0)]
        view.update_annotation_place_preview(QtCore.QPointF(12.0, 0.0))
        self.assertTrue(view._place_preview_items)
        self.assertTrue(
            view._commit_annotation_placement("dimension", [0.0, 0.0, 12.0, 0.0])
        )
        self.assertEqual(
            view.annotation_created.emitted,
            [("dimension", [0.0, 0.0, 12.0, 0.0], "page-1")],
        )
        self.assertEqual(view._place_preview_items, [])
        view._enter_annotation_place_mode("dimension")
        view._annotation_place_points = [(0.0, 0.0)]
        view.update_annotation_place_preview(QtCore.QPointF(12.0, 0.0))
        view._exit_annotation_place_mode()
        self.assertEqual(view._annotation_place_type, None)
        self.assertEqual(view._place_preview_items, [])

    def test_annotation_commit_rejects_degenerate_geometry_and_missing_page(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertFalse(view._enter_annotation_place_mode("not-a-tool"))
        for annotation_type, position in (
            ("line", [1.0, 2.0, 1.0, 2.0]),
            ("rect", [1.0, 2.0, 13.0, 2.0]),
            ("oval", [1.0, 2.0, 1.0, 14.0]),
            ("text", [1.0, 2.0, 13.0, 2.0]),
            ("highlight", [1.0, 2.0, 1.0, 14.0]),
            ("namedview", [1.0, 2.0, 13.0, 2.0]),
            ("ink", [1.0, 2.0, 1.2, 2.0]),
            ("polygon", [0.0, 0.0, 5.0, 0.0]),
        ):
            with self.subTest(annotation_type=annotation_type):
                self.assertFalse(
                    view._commit_annotation_placement(annotation_type, position)
                )
        self.assertEqual(view.annotation_created.emitted, [])
        self.assertEqual(view.text_drafts, [])
        self.assertEqual(view.named_view_drafts, [])
        view._current_bid_page_uid = None
        self.assertFalse(
            view._commit_annotation_placement("line", [0.0, 0.0, 12.0, 0.0])
        )
        self.assertEqual(view.annotation_created.emitted, [])

    def test_polygon_and_cloud_creation_rejects_self_intersection(self):
        invalid_position = [0.0, 0.0, 12.0, 8.0, 12.0, 0.0, 0.0, 8.0]
        for annotation_type in ("polygon", "cloud"):
            with self.subTest(annotation_type=annotation_type):
                view = _interaction_support_AnnotationPlacementHarness()
                self.assertFalse(
                    view._commit_annotation_placement(
                        annotation_type, list(invalid_position)
                    )
                )
                self.assertEqual(view.annotation_created.emitted, [])

    def test_polygon_and_cloud_simple_click_starts_click_point_placement(self):
        for annotation_type in ("polygon", "cloud"):
            with self.subTest(annotation_type=annotation_type):
                view = _interaction_support_AnnotationPlacementHarness()
                self.assertTrue(view._enter_annotation_place_mode(annotation_type))
                press = _ClickEvent(1, 2)
                release = _ClickEvent(1, 2)
                self.assertTrue(view.handle_annotation_place_press(press))
                self.assertTrue(view.handle_annotation_place_release(release))
                self.assertEqual(view._annotation_place_points, [(1.0, 2.0)])
                self.assertFalse(view._annotation_area_rect_dragging)
                self.assertEqual(view.annotation_created.emitted, [])
                self.assertEqual(view.area_progress_states, [True])
                view._exit_annotation_place_mode()
                self.assertEqual(view.area_progress_states, [True, False])

    def test_polygon_and_cloud_click_drag_creates_area_like_rectangle(self):
        original_styles = {
            annotation_type: get_annotation_style_for_tool(annotation_type)
            for annotation_type in ("polygon", "cloud")
        }
        for annotation_type in ("polygon", "cloud"):
            set_annotation_style_for_tool(
                annotation_type, color="#336699", line_width=7.0
            )
        try:
            for annotation_type in ("polygon", "cloud"):
                with self.subTest(annotation_type=annotation_type):
                    view = _interaction_support_AnnotationPlacementHarness()
                    self.assertTrue(view._enter_annotation_place_mode(annotation_type))
                    press = _ClickEvent(0, 0)
                    release = _ClickEvent(10, 8)
                    self.assertTrue(view.handle_annotation_place_press(press))
                    self.assertTrue(view._annotation_area_rect_dragging)
                    view.update_annotation_place_preview(QtCore.QPointF(10.0, 8.0))
                    paths = _interaction_support__preview_paths(view)
                    self.assertTrue(paths)
                    bounds = paths[0].path().boundingRect()
                    if annotation_type == "cloud":
                        self.assertTrue(
                            bounds.contains(QtCore.QRectF(0.0, 0.0, 10.0, 8.0))
                        )
                    else:
                        self.assertEqual(bounds, QtCore.QRectF(0.0, 0.0, 10.0, 8.0))
                    self.assertEqual(paths[0].pen().color().name(), "#336699")
                    self.assertEqual(paths[0].pen().widthF(), 7.0)
                    self.assertEqual(
                        _interaction_support__path_has_curve(paths[0].path()),
                        annotation_type == "cloud",
                    )
                    self.assertTrue(view.handle_annotation_place_release(release))
                    self.assertEqual(
                        view.annotation_created.emitted,
                        [
                            (
                                annotation_type,
                                [0.0, 0.0, 10.0, 0.0, 10.0, 8.0, 0.0, 8.0],
                                "page-1",
                            )
                        ],
                    )
                    self.assertEqual(view._annotation_place_points, [])
                    self.assertFalse(view._annotation_area_rect_dragging)
                    self.assertEqual(view._annotation_place_type, annotation_type)
                    self.assertEqual(view.area_progress_states, [])
        finally:
            for annotation_type, style in original_styles.items():
                set_annotation_style_for_tool(
                    annotation_type, color=style.color, line_width=style.line_width
                )

    def test_area_takeoff_click_drag_rectangle_placement_is_unchanged(self):
        view = _interaction_support_AreaPlacementHarness()
        press = _ClickEvent(0, 0)
        release = _ClickEvent(10, 8)
        view.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(view._place_points, [(0.0, 0.0)])
        self.assertTrue(view._place_area_rect_dragging)
        self.assertEqual(view.area_progress_states, [])
        self.assertEqual(view.selection_updates, 1)
        self.assertTrue(view.handle_place_release_area(release))
        self.assertTrue(release.accepted)
        self.assertEqual(
            view.takeoff_created.emitted,
            [("area", [0.0, 0.0, 10.0, 0.0, 10.0, 8.0, 0.0, 8.0], "page-1")],
        )
        self.assertEqual(view.area_progress_states, [])
        self.assertEqual(view.snap_invalidations, 1)

    def test_area_takeoff_simple_click_starts_point_placement_lock(self):
        view = _interaction_support_AreaPlacementHarness()
        press = _ClickEvent(0, 0)
        release = _ClickEvent(0, 0)
        view.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertTrue(view._place_area_rect_dragging)
        self.assertEqual(view.area_progress_states, [])
        self.assertTrue(view.handle_place_release_area(release))
        self.assertTrue(release.accepted)
        self.assertEqual(view.takeoff_created.emitted, [])
        self.assertEqual(view._place_points, [(0.0, 0.0)])
        self.assertFalse(view._place_area_rect_dragging)
        self.assertEqual(view.area_progress_states, [True])
        view._reset_place_session_state()
        self.assertEqual(view.area_progress_states, [True, False])

    def test_backout_click_drag_rectangle_does_not_enter_placement_lock(self):
        view = _interaction_support_AreaPlacementHarness()
        view.enable_backout_placement()
        press = _ClickEvent(0, 0)
        release = _ClickEvent(10, 8)
        view.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertTrue(view._place_area_rect_dragging)
        self.assertEqual(view.area_progress_states, [])
        self.assertTrue(view.handle_place_release_area(release))
        self.assertEqual(
            view.hole_created.emitted,
            [
                (
                    "area",
                    [0.0, 0.0, 10.0, 0.0, 10.0, 8.0, 0.0, 8.0],
                    "page-1",
                    "parent",
                )
            ],
        )
        self.assertEqual(view._place_points, [])
        self.assertFalse(view._place_area_rect_dragging)
        self.assertEqual(view.area_progress_states, [])
        self.assertEqual(view.snap_invalidations, 1)

    def test_backout_simple_click_starts_point_placement_lock(self):
        view = _interaction_support_AreaPlacementHarness()
        view.enable_backout_placement()
        press = _ClickEvent(0, 0)
        release = _ClickEvent(0, 0)
        view.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertTrue(view._place_area_rect_dragging)
        self.assertEqual(view.area_progress_states, [])
        self.assertTrue(view.handle_place_release_area(release))
        self.assertEqual(view.hole_created.emitted, [])
        self.assertEqual(view._place_points, [(0.0, 0.0)])
        self.assertFalse(view._place_area_rect_dragging)
        self.assertEqual(view.area_progress_states, [True])
        view._reset_place_session_state()
        self.assertEqual(view.area_progress_states, [True, False])

    def test_linear_takeoff_click_drag_does_not_enter_area_placement_lock(self):
        view = _interaction_support_AreaPlacementHarness()
        view._place_session_uid = "linear"
        view._current_conditions = {
            "linear": Condition(
                uid="linear",
                condition_type=Condition.TYPE_LINEAR,
                layer_visible=True,
            )
        }
        press = _ClickEvent(1, 2)
        release = _ClickEvent(13, 14)
        view.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertTrue(view._place_linear_dragging)
        self.assertEqual(view.area_progress_states, [])
        self.assertTrue(view.handle_place_release_linear(release))
        self.assertEqual(
            view.takeoff_created.emitted,
            [("linear", [1.0, 2.0, 13.0, 14.0], "page-1")],
        )
        self.assertFalse(view._place_linear_dragging)
        self.assertEqual(view._place_points, [])
        self.assertEqual(view.area_progress_states, [])
        self.assertEqual(view.snap_invalidations, 1)

    def test_drag_annotation_tools_use_press_drag_release_positions(self):
        expected_positions = {
            "line": [1.0, 2.0, 13.0, 14.0],
            "arrow": [1.0, 2.0, 13.0, 14.0],
            "rect": [1.0, 2.0, 13.0, 14.0],
            "oval": [1.0, 2.0, 13.0, 14.0],
            "highlight": [1.0, 2.0, 13.0, 14.0],
            "text": [7.0, 8.0, 12.0, 12.0],
            "namedview": [13.0, 14.0, 1.0, 2.0, 13.0, 2.0, 1.0, 14.0, 0.0],
        }
        for annotation_type, expected_position in expected_positions.items():
            with self.subTest(annotation_type=annotation_type):
                view = _interaction_support_AnnotationPlacementHarness()
                self.assertTrue(view._enter_annotation_place_mode(annotation_type))
                press = _ClickEvent(1, 2)
                release = _ClickEvent(13, 14)
                self.assertTrue(view.handle_annotation_place_press(press))
                self.assertTrue(press.accepted)
                self.assertEqual(view._annotation_place_points, [(1.0, 2.0)])
                self.assertTrue(view._annotation_place_dragging)
                self.assertTrue(view.handle_annotation_place_release(release))
                self.assertTrue(release.accepted)
                if annotation_type == "text":
                    self.assertEqual(view.annotation_created.emitted, [])
                    self.assertEqual(view.text_drafts, [(expected_position, "page-1")])
                elif annotation_type == "namedview":
                    self.assertEqual(view.annotation_created.emitted, [])
                    self.assertEqual(
                        view.named_view_drafts, [(expected_position, "page-1")]
                    )
                else:
                    self.assertEqual(
                        view.annotation_created.emitted,
                        [(annotation_type, expected_position, "page-1")],
                    )
                self.assertEqual(view._annotation_place_points, [])
                self.assertFalse(view._annotation_place_dragging)
                self.assertEqual(view._annotation_place_type, annotation_type)
                self.assertEqual(view.area_progress_states, [])

    def test_named_view_single_click_does_not_create_draft(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("namedview"))
        press = _ClickEvent(1, 2)
        release = _ClickEvent(1, 2)
        self.assertTrue(view.handle_annotation_place_press(press))
        self.assertTrue(view.handle_annotation_place_release(release))
        self.assertEqual(view.named_view_drafts, [])
        self.assertEqual(view._annotation_place_points, [])
        self.assertFalse(view._annotation_place_dragging)
        self.assertEqual(view._annotation_place_type, "namedview")

    def test_hotlink_annotation_tool_requests_named_view_selection_on_press(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("hotlink"))
        press = _ClickEvent(9, 11)
        self.assertTrue(view.handle_annotation_place_press(press))
        self.assertTrue(press.accepted)
        self.assertEqual(
            view.hotlink_placement_requested.emitted,
            [([9.0, 11.0], "page-1")],
        )
        self.assertEqual(view.annotation_created.emitted, [])
        self.assertEqual(view._selected_uids, set())
        self.assertEqual(view._annotation_place_type, "hotlink")

    def test_hotlink_annotation_release_consumes_placement_gesture(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("hotlink"))
        press = _ClickEvent(9, 11)
        self.assertTrue(view.handle_annotation_place_press(press))
        release = _ClickEvent(9, 11)
        self.assertTrue(view.handle_annotation_place_release(release))
        self.assertTrue(release.accepted)
        second_release = _ClickEvent(9, 11)
        self.assertFalse(view.handle_annotation_place_release(second_release))
        self.assertFalse(second_release.accepted)

    def test_hotlink_annotation_release_survives_tool_reactivation_after_dialog(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("hotlink"))
        self.assertTrue(view.handle_annotation_place_press(_ClickEvent(9, 11)))
        self.assertTrue(view._enter_annotation_place_mode("hotlink"))
        release = _ClickEvent(9, 11)
        self.assertTrue(view.handle_annotation_place_release(release))
        self.assertTrue(release.accepted)

    def test_point_annotation_pending_release_is_cleared_when_exiting_tool(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("hotlink"))
        self.assertTrue(view.handle_annotation_place_press(_ClickEvent(9, 11)))
        view._exit_annotation_place_mode()
        release = _ClickEvent(9, 11)
        self.assertFalse(view.handle_annotation_place_release(release))
        self.assertFalse(release.accepted)

    def test_point_annotation_pending_release_is_cleared_when_switching_tool(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("hotlink"))
        self.assertTrue(view.handle_annotation_place_press(_ClickEvent(9, 11)))
        self.assertTrue(view._enter_annotation_place_mode("rect"))
        release = _ClickEvent(9, 11)
        self.assertFalse(view.handle_annotation_place_release(release))
        self.assertFalse(release.accepted)

    def test_ink_annotation_uses_freehand_drag_preview_and_commit(self):
        original_style = get_annotation_style_for_tool("ink")
        set_annotation_style_for_tool("ink", color="#224466", line_width=6.0)
        try:
            view = _interaction_support_AnnotationPlacementHarness()
            self.assertTrue(view._enter_annotation_place_mode("ink"))
            press = _ClickEvent(1, 2)
            release = _ClickEvent(9, 10)
            self.assertTrue(view.handle_annotation_place_press(press))
            self.assertTrue(view._annotation_place_dragging)
            self.assertEqual(view._annotation_place_points, [(1.0, 2.0)])
            view.update_annotation_place_preview(QtCore.QPointF(5.0, 7.0))
            paths = _interaction_support__preview_paths(view)
            self.assertEqual(len(paths), 1)
            path = paths[0].path()
            self.assertEqual(path.elementCount(), 2)
            self.assertEqual((path.elementAt(0).x, path.elementAt(0).y), (1.0, 2.0))
            self.assertEqual((path.elementAt(1).x, path.elementAt(1).y), (5.0, 7.0))
            self.assertEqual(paths[0].pen().color().name(), "#224466")
            self.assertEqual(paths[0].pen().widthF(), 6.0)
            self.assertTrue(view.handle_annotation_place_release(release))
            self.assertEqual(
                view.annotation_created.emitted,
                [("ink", [1.0, 2.0, 5.0, 7.0, 9.0, 10.0], "page-1")],
            )
            self.assertEqual(view._annotation_place_points, [])
        finally:
            set_annotation_style_for_tool(
                "ink",
                color=original_style.color,
                line_width=original_style.line_width,
            )

    def test_tiny_ink_annotation_drag_does_not_persist(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("ink"))
        self.assertTrue(view.handle_annotation_place_press(_ClickEvent(1, 2)))
        self.assertTrue(view.handle_annotation_place_release(_ClickEvent(1, 2)))
        self.assertEqual(view.annotation_created.emitted, [])
        self.assertFalse(view._annotation_place_dragging)
        self.assertEqual(view._annotation_place_points, [])

    def test_arrow_preview_preserves_start_to_head_direction(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("arrow"))
        view._annotation_place_points = [(1.0, 2.0)]
        view.update_annotation_place_preview(QtCore.QPointF(13.0, 14.0))
        paths = _interaction_support__preview_paths(view)
        self.assertEqual(len(paths), 1)
        path = paths[0].path()
        self.assertEqual(path.elementCount(), 5)
        self.assertEqual((path.elementAt(0).x, path.elementAt(0).y), (1.0, 2.0))
        self.assertEqual((path.elementAt(1).x, path.elementAt(1).y), (13.0, 14.0))
        # The head is drawn as left wing -> tip -> right wing, with both wings
        # trailing behind the tip along the shaft direction.
        _color, width = annotation_default_style("arrow")
        wing_length = max(width * 20.0, 24.0)
        tip = (13.0, 14.0)
        self.assertEqual((path.elementAt(3).x, path.elementAt(3).y), tip)
        shaft = (12.0, 12.0)
        for index in (2, 4):
            wing = (path.elementAt(index).x - tip[0], path.elementAt(index).y - tip[1])
            self.assertAlmostEqual(math.hypot(*wing), wing_length)
            self.assertLess(wing[0] * shaft[0] + wing[1] * shaft[1], 0.0)
        left = (path.elementAt(2).x, path.elementAt(2).y)
        right = (path.elementAt(4).x, path.elementAt(4).y)
        self.assertNotEqual(left, right)

    def test_box_annotation_previews_use_drag_bounds(self):
        for annotation_type in ("rect", "oval", "text", "highlight"):
            with self.subTest(annotation_type=annotation_type):
                view = _interaction_support_AnnotationPlacementHarness()
                self.assertTrue(view._enter_annotation_place_mode(annotation_type))
                view._annotation_place_points = [(1.0, 2.0)]
                view.update_annotation_place_preview(QtCore.QPointF(13.0, 14.0))
                paths = _interaction_support__preview_paths(view)
                self.assertEqual(len(paths), 1)
                drag_bounds = QtCore.QRectF(1, 2, 12, 12)
                if annotation_type == "highlight":
                    self.assertTrue(
                        paths[0].path().boundingRect().contains(drag_bounds)
                    )
                else:
                    self.assertEqual(paths[0].path().boundingRect(), drag_bounds)
                self.assertEqual(
                    _interaction_support__path_has_curve(paths[0].path()),
                    annotation_type == "oval",
                )
                if annotation_type == "text":
                    self.assertEqual(
                        paths[0].pen().style(), QtCore.Qt.PenStyle.DashLine
                    )
                elif annotation_type == "highlight":
                    self.assertEqual(paths[0].pen().style(), QtCore.Qt.PenStyle.NoPen)
                    self.assertEqual(paths[0].brush().color().alpha(), 255)
                    self.assertFalse(
                        _interaction_support__path_has_curve(paths[0].path())
                    )
                else:
                    self.assertEqual(
                        paths[0].pen().style(), QtCore.Qt.PenStyle.SolidLine
                    )

    def test_polygon_and_cloud_annotations_use_area_like_multi_point_completion(self):
        for annotation_type in ("polygon", "cloud"):
            with self.subTest(annotation_type=annotation_type):
                view = _interaction_support_AnnotationPlacementHarness()
                self.assertTrue(view._enter_annotation_place_mode(annotation_type))
                first_press = _ClickEvent(0, 0)
                first_release = _ClickEvent(0, 0)
                self.assertTrue(view.handle_annotation_place_press(first_press))
                self.assertTrue(view.handle_annotation_place_release(first_release))
                self.assertEqual(view.area_progress_states, [True])
                for point in ((12, 0), (6, 8)):
                    self.assertTrue(
                        view.handle_annotation_place_press(
                            _ClickEvent(point[0], point[1])
                        )
                    )
                self.assertEqual(
                    view._annotation_place_points,
                    [(0.0, 0.0), (12.0, 0.0), (6.0, 8.0)],
                )
                view.update_annotation_place_preview(QtCore.QPointF(1.0, 1.0))
                paths = _interaction_support__preview_paths(view)
                self.assertTrue(paths)
                if annotation_type == "cloud":
                    self.assertTrue(
                        _interaction_support__path_has_curve(paths[0].path())
                    )
                else:
                    self.assertFalse(
                        _interaction_support__path_has_curve(paths[0].path())
                    )
                self.assertTrue(view.handle_annotation_place_press(_ClickEvent(1, 1)))
                self.assertEqual(
                    view.annotation_created.emitted,
                    [
                        (
                            annotation_type,
                            [0.0, 0.0, 12.0, 0.0, 6.0, 8.0],
                            "page-1",
                        )
                    ],
                )
                self.assertEqual(view._annotation_place_points, [])
                self.assertEqual(view.area_progress_states, [True, False])

    def test_polygon_and_cloud_placement_lock_clears_when_switching_tools(self):
        for annotation_type in ("polygon", "cloud"):
            with self.subTest(annotation_type=annotation_type):
                view = _interaction_support_AnnotationPlacementHarness()
                self.assertTrue(view._enter_annotation_place_mode(annotation_type))
                self.assertTrue(view.handle_annotation_place_press(_ClickEvent(1, 2)))
                self.assertTrue(view.handle_annotation_place_release(_ClickEvent(1, 2)))
                self.assertEqual(view.area_progress_states, [True])
                self.assertTrue(view._enter_annotation_place_mode("rect"))
                self.assertEqual(view.area_progress_states, [True, False])
                self.assertEqual(view._annotation_place_type, "rect")


class AttachmentMovementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fixtures._app()

    def make_view(self):
        view = fixtures.CtrlDragTests()._make_view({"attachment"})
        view._scene_builder = fixtures.FakeSceneBuilder()
        view._scene_builder.cs = fixtures.IdentityCoordinateSystem()
        view._linear_geom = fixtures.FakeLinearGeom()
        view._rotation_before_edit = {}
        view._dirty_rotations = {}
        view._current_conditions = {
            "area": Condition(uid="area", condition_type=Condition.TYPE_AREA),
            "attachment": Condition(
                uid="attachment", condition_type=Condition.TYPE_ATTACHMENT
            ),
        }
        view._current_takeoffs = {
            "parent": Takeoff(
                uid="parent",
                condition_uid="area",
                page_uid="page",
                position=[0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
            ),
            "attachment": Takeoff(
                uid="attachment",
                condition_uid="attachment",
                page_uid="page",
                parent_uid="parent",
                position=[5.0, 5.0],
                area_uid="bid-area",
            ),
        }
        view._uid_to_items = {"attachment": [fixtures.FakeItem()]}
        view._handle_infos = [SimpleNamespace(item=fixtures.FakeItem(5.0, 5.0))]

        def call_QPointF(x, y):
            return QPointF(x, y)

        view._pt_to_scene = call_QPointF
        return view

    def add_backout(self, view, position):
        view._current_takeoffs["backout"] = Takeoff(
            uid="backout",
            condition_uid="area",
            page_uid="page",
            parent_uid="parent",
            position=list(position),
        )

    def set_attachment_dimensions(self, view, width, depth):
        condition = view._current_conditions["attachment"]
        condition.width = width
        condition.depth = depth

    def test_backout_placement_rejects_attachment_footprint(self):
        state = self.make_view()
        placement = fixtures.AnnotationPlacementHarness()
        placement._current_conditions = state._current_conditions
        placement._current_takeoffs = state._current_takeoffs
        placement._backout_parent_uid = "parent"

        def call_list(position):
            return list(position)

        placement._scene_builder._cs.parse_position = call_list
        self.set_attachment_dimensions(state, 2.0, 2.0)
        self.assertTrue(
            placement._check_hole_overlap([4.0, 4.0, 6.0, 4.0, 6.0, 6.0, 4.0, 6.0])
        )

    def test_backout_placement_accepts_hole_clear_of_attachment_footprint(self):
        state = self.make_view()
        placement = fixtures.AnnotationPlacementHarness()
        placement._current_conditions = state._current_conditions
        placement._current_takeoffs = state._current_takeoffs
        placement._backout_parent_uid = "parent"

        def call_list(position):
            return list(position)

        placement._scene_builder._cs.parse_position = call_list
        self.set_attachment_dimensions(state, 2.0, 2.0)
        self.assertFalse(
            placement._check_hole_overlap([7.0, 7.0, 9.0, 7.0, 9.0, 9.0, 7.0, 9.0])
        )
        # The hole is not wholly inside the parent.
        self.assertTrue(
            placement._check_hole_overlap([8.0, 8.0, 12.0, 8.0, 12.0, 12.0, 8.0, 12.0])
        )

    def test_backout_placement_rejects_stale_parent(self):
        state = self.make_view()
        placement = fixtures.AnnotationPlacementHarness()
        placement._current_conditions = state._current_conditions
        placement._current_takeoffs = state._current_takeoffs

        def call_list(position):
            return list(position)

        placement._scene_builder._cs.parse_position = call_list
        self.assertTrue(
            placement._check_hole_overlap(
                [4.0, 4.0, 6.0, 4.0, 6.0, 6.0, 4.0, 6.0],
                parent_uid="deleted-parent",
            )
        )

    def test_overlapping_area_parent_search_skips_area_blocked_by_backout(self):
        state = self.make_view()
        self.set_attachment_dimensions(state, 2.0, 2.0)
        self.add_backout(state, [4.0, 4.0, 6.0, 4.0, 6.0, 6.0, 4.0, 6.0])
        state._current_takeoffs["second-parent"] = Takeoff(
            uid="second-parent",
            condition_uid="area",
            page_uid="page",
            position=[0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
        )
        placement = fixtures.AnnotationPlacementHarness()

        def call_list(position):
            return list(position)

        placement._scene_builder._cs.parse_position = call_list
        placement._current_conditions = state._current_conditions
        placement._current_takeoffs = state._current_takeoffs
        self.assertEqual(
            placement._find_attachment_parent_at(
                state._current_conditions["attachment"], [5.0, 5.0]
            ),
            "second-parent",
        )


class PlanViewInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def test_starting_annotation_placement_clears_selected_text_toolbar(self):
        view = self._make_plan_view()
        self._add_text_annotation(view, text="Before")
        view._selected_uids = {"a1"}
        self.assertTrue(view._select_text_annotation_label("a1"))
        self.assertTrue(view._enter_annotation_place_mode("line"))
        event = SimpleNamespace(
            position=lambda: QtCore.QPointF(10, 12),
            accept=lambda: None,
        )
        self.assertTrue(view.handle_annotation_place_press(event))
        self.assertEqual(view.get_selected_uids(), [])
        self.assertIsNone(view._selected_text_item)
        self.assertIsNone(view._selected_text_annotation_uid)
        self.assertTrue(view._condition_text_toolbar.isHidden())
        view.cleanup()

    def _add_text_annotation(
        self,
        view,
        *,
        uid="a1",
        text="Text",
        page_uid="",
        position=None,
        font_size=12,
    ):
        if position is None:
            position = [0.0, 0.0, 80.0, 24.0]
        annotation = BidAnnotation(
            uid=uid,
            annotation_type="text",
            page_uid=page_uid,
            position=list(position),
            properties={
                "Text": text,
                "FontName": "Arial",
                "FontColor": 0,
                "FontSize": font_size,
                "FontBold": False,
                "FontItalic": False,
                "FontUnderline": False,
                "TextAlign": 0,
            },
        )
        item = QGraphicsTextItem(text)
        item.setData(0, uid)
        item.setFont(QFont("Arial", font_size))
        item.setTextWidth(position[2])
        view._scene.addItem(item)
        view._uid_to_items = {uid: [item]}
        view._current_annotations = {uid: annotation}
        view._selection_enabled = True
        return annotation, item

    def _make_plan_view(self, *, load_coordinator=None, annotation_renderer=None):
        view = TakeoffPlanView(
            color_service=FakeColorService(),
            rendering_service=FakeRenderingService(),
            load_coordinator=load_coordinator or FakeLoadCoordinator(),
            takeoff_renderer=FakeTakeoffRenderer(),
            annotation_renderer=annotation_renderer or FakeAnnotationRenderer(),
            linear_geometry=FakeLinearGeometry(),
        )
        # Release test-owned windows before another test enters a native popup
        # loop. cleanup() releases services, but does not destroy the Qt widget.
        owned = [view]

        def clear():
            return owned.clear()

        view.destroyed.connect(clear)

        def release_view():
            if owned:
                delete(owned[0])

        self.addCleanup(release_view)
        # Production window composition projects access immediately after
        # constructing the view. Tests exercising edit workflows must model
        # that contract explicitly.
        view.set_editing_enabled(True)
        return view


class PdfSnapVisibleBoxOriginTests(unittest.TestCase):
    CASES: ClassVar[dict] = {
        "crop box offset": (
            "/MediaBox [0 0 612 792] /CropBox [100 100 512 692]",
            412.0,
            592.0,
            (100.0, 392.0, 300.0, 392.0),
        ),
        "media box origin": (
            "/MediaBox [50 50 662 842]",
            612.0,
            792.0,
            (150.0, 542.0, 350.0, 542.0),
        ),
        "rotated crop box": (
            "/MediaBox [0 0 612 792] /CropBox [100 100 512 692] /Rotate 90",
            592.0,
            412.0,
            (200.0, 100.0, 200.0, 300.0),
        ),
    }

    def setUp(self):

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.write_pdf = write_takeoff_pdf
        snap_patch = patch.object(
            placement_mode, "SnapIndex", _snap_support_FakeSnapIndex
        )
        snap_patch.start()
        self.addCleanup(snap_patch.stop)
        _snap_support_FakeSnapIndex.instances.clear()

    def test_lines_inside_form_xobjects_are_snap_targets(self):

        pdf = write_content_pdf(
            self.directory / "forms.pdf",
            "1 w 200 300 m 400 300 l S 50 50 m 50 50 l S /F1 Do",
            forms=(
                (
                    "F1",
                    "1 0 0 1 0 0",
                    "100 100 m 150 100 l S 0 0 m 10 10 20 10 30 0 c S",
                ),
            ),
        )
        harness = _snap_support_PlacementHarness()
        harness._current_page.image_path = str(pdf)
        harness._current_page.height_pts = 792.0
        harness._pdf_width_pts = 612.0
        harness._pdf_height_pts = 792.0
        segments = sorted(
            tuple(round(value, 3) for value in segment)
            for segment in placement_mode.extract_pdf_snap_segments(
                harness._pdf_snap_source()
            )
        )
        self.assertEqual(
            segments,
            [
                (100.0, 1484.0, 100.0, 1484.0),
                (200.0, 1384.0, 300.0, 1384.0),
                (400.0, 984.0, 800.0, 984.0),
            ],
        )

    def test_snap_segments_start_at_the_visible_box_origin(self):
        for label, (boxes, width, height, expected_pts) in self.CASES.items():
            with self.subTest(label=label):
                pdf = self.write_pdf(
                    self.directory / f"{label}.pdf",
                    lines=[(200, 300, 400, 300)],
                    page_boxes=boxes,
                )
                harness = _snap_support_PlacementHarness()
                harness._current_page.image_path = str(pdf)
                harness._current_page.height_pts = height
                harness._pdf_width_pts = width
                harness._pdf_height_pts = height
                segments = placement_mode.extract_pdf_snap_segments(
                    harness._pdf_snap_source()
                )
                self.assertEqual(len(segments), 1)
                for actual, expected in zip(segments[0], expected_pts, strict=False):
                    self.assertAlmostEqual(actual, expected * 2.0, places=3)


class _RecordingPreviewHarness(PreviewHarness):
    def __init__(self):
        super().__init__()
        self.calls = []

    def _add_snap_cursor_marker(self, x, y, snap_kind):
        self.calls.append(("marker", x, y, snap_kind))

    def _request_place_preview_repaint(self):
        self.calls.append(("repaint",))

    def _add_place_handle(self, x, y, half=4.0):
        super()._add_place_handle(x, y, half)
        self.calls.append(("handle", x, y, half))

    def is_inside_parent(self, ost_x, ost_y):
        return ost_x <= _PARENT_SIZE and ost_y <= _PARENT_SIZE

    def _check_hole_overlap(self, _pos, parent_uid=None, exclude_uid=None):
        return False

    def _update_parent_hole_preview(self, hole_path):
        rect = hole_path.boundingRect()
        self.calls.append(
            ("hole_preview", rect.left(), rect.top(), rect.width(), rect.height())
        )

    def _add_dashed_path_preview(self, *_args, **_call_options):
        self.calls.append(("dashed",))

    def _add_secondary_condition_previews(self, *_args, **_call_options):
        self.calls.append(("secondary",))


class _RecordingAreaPressHarness(_interaction_support_AreaPlacementHarness):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.attachment_parent = None
        self.inside_parent = True
        self.in_sibling_hole = False
        self.hole_overlap = False
        self._scene_builder.get_coordinate_system().scale_ratio = 72.0
        self._scene_builder.get_coordinate_system().view_scale = 1.0

    def _pt_to_scene(self, x, y):
        return QtCore.QPointF(float(x), float(y))

    def mapFromScene(self, point):
        return QtCore.QPoint(int(point.x()), int(point.y()))

    def _area_final_endpoint_for_placement(self, _lx, _ly, ost_x, ost_y, _kind):
        return SimpleNamespace(final_x=ost_x, final_y=ost_y)

    def _condition_preview_color_and_opacity(self, condition_uid):
        return "#123456", 1.0

    def _flash_invalid_preview(self, condition_color):
        self.calls.append(("flash", condition_color.name()))

    def _find_attachment_parent_at(self, condition, position, tolerance):
        self.calls.append(("find_parent", condition.uid, position, tolerance))
        return self.attachment_parent

    def _finish_area_placement_preview_state(self):
        self.calls.append(("finish",))

    def is_inside_parent(self, _ost_x, _ost_y):
        return self.inside_parent

    def _point_in_sibling_hole(self, _ost_x, _ost_y):
        return self.in_sibling_hole

    def _check_hole_overlap(self, _pos, parent_uid=None, exclude_uid=None):
        return self.hole_overlap


def _square_area_points():
    return [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]


class PlaceBranchCharacterizationTests(unittest.TestCase):
    def setUp(self):
        _interaction_support__app()

    def test_preview_without_active_condition_draws_nothing(self):
        harness = _RecordingPreviewHarness()
        harness._place_session_uid = "missing"
        harness.update_place_preview(QtCore.QPointF(1.0, 1.0))
        self.assertEqual(harness.calls, [])

    def test_count_and_attachment_preview_draw_only_the_snap_marker(self):
        for condition_type in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT):
            with self.subTest(condition_type=condition_type):
                harness = _RecordingPreviewHarness()
                harness._current_conditions["count"] = Condition(
                    uid="count", condition_type=condition_type, layer_visible=True
                )
                harness._place_session_uid = "count"
                harness.snap_result = (3.0, 4.0, 30.0, 40.0, 7)
                harness.update_place_preview(QtCore.QPointF(3.0, 4.0))
                self.assertEqual(
                    harness.calls, [("marker", 30.0, 40.0, 7), ("repaint",)]
                )

    def test_linear_and_area_preview_before_first_point_draw_the_snap_marker(self):
        for uid in ("linear", "area"):
            with self.subTest(uid=uid):
                harness = _RecordingPreviewHarness()
                harness._current_conditions["area"] = Condition(
                    uid="area",
                    condition_type=Condition.TYPE_AREA,
                    layer_visible=True,
                )
                harness._place_session_uid = uid
                harness.snap_result = (3.0, 4.0, 30.0, 40.0, 7)
                harness.update_place_preview(QtCore.QPointF(3.0, 4.0))
                self.assertEqual(
                    harness.calls, [("marker", 30.0, 40.0, 7), ("repaint",)]
                )

    def test_linear_preview_with_empty_path_stops_without_repaint(self):
        harness = _RecordingPreviewHarness()
        harness._place_points = [(0.0, 0.0)]
        harness._place_linear_dragging = True
        harness._build_linear_path = lambda *_args: QPainterPath()
        harness.update_place_preview(QtCore.QPointF(10.0, 0.0))
        self.assertEqual(harness.calls, [])
        self.assertEqual(harness.pattern_angles, [])

    def test_curved_linear_preview_adds_midpoint_handle(self):
        harness = _RecordingPreviewHarness()
        harness._current_conditions["linear"].is_curved_segment = True
        harness._place_points = [(0.0, 0.0)]
        harness._place_linear_dragging = True
        harness.update_place_preview(QtCore.QPointF(10.0, 0.0))
        self.assertEqual(
            harness.handle_points,
            [(0.0, 0.0, 4.0), (10.0, 0.0, 4.0), (5.0, 0.0, 4.0)],
        )
        self.assertEqual(harness.calls[-1], ("repaint",))

    def _backout_rect_harness(self):
        harness = _RecordingPreviewHarness()
        harness._current_conditions["area"] = Condition(
            uid="area", condition_type=Condition.TYPE_AREA, layer_visible=True
        )
        harness._place_session_uid = "area"
        harness._backout_parent_uid = "parent"
        harness._backout_active_uid = "area"
        harness._place_points = [(0.0, 0.0)]
        harness._place_area_rect_dragging = True
        return harness

    def test_backout_rect_preview_tracks_last_valid_corner(self):
        harness = self._backout_rect_harness()
        harness.snap_result = (6.0, 4.0, 6.0, 4.0, 0)
        harness.update_place_preview(QtCore.QPointF(6.0, 4.0))
        self.assertEqual(harness._backout_last_valid_ost, (6.0, 4.0))
        self.assertEqual(
            harness.calls[:2], [("hole_preview", 0.0, 0.0, 6.0, 4.0), ("dashed",)]
        )
        self.assertEqual(
            harness.handle_points,
            [
                (0.0, 0.0, 4.0),
                (6.0, 0.0, 4.0),
                (6.0, 4.0, 4.0),
                (0.0, 4.0, 4.0),
                (3.0, 0.0, 2.5),
                (6.0, 2.0, 2.5),
                (3.0, 4.0, 2.5),
                (0.0, 2.0, 2.5),
            ],
        )
        self.assertEqual(harness.calls[-1], ("repaint",))
        harness.snap_result = (20.0, 30.0, 20.0, 30.0, 0)
        harness.update_place_preview(QtCore.QPointF(20.0, 30.0))
        self.assertEqual(harness._backout_last_valid_ost, (6.0, 4.0))
        self.assertIn(("hole_preview", 0.0, 0.0, 6.0, 4.0), harness.calls[-11:])

    def test_backout_rect_preview_without_valid_corner_uses_cursor(self):
        harness = self._backout_rect_harness()
        harness.snap_result = (20.0, 30.0, 20.0, 30.0, 0)
        harness.update_place_preview(QtCore.QPointF(20.0, 30.0))
        self.assertIsNone(harness._backout_last_valid_ost)
        self.assertEqual(harness.calls[0], ("hole_preview", 0.0, 0.0, 20.0, 30.0))

    def _area_polyline_harness(self, points, *, backout=False):
        harness = _RecordingPreviewHarness()
        harness._current_conditions["area"] = Condition(
            uid="area", condition_type=Condition.TYPE_AREA, layer_visible=True
        )
        harness._place_session_uid = "area"
        if backout:
            harness._backout_parent_uid = "parent"
            harness._backout_active_uid = "area"
        harness._place_points = points
        harness.snap_result = (5.0, 5.0, 5.0, 5.0, placement_mode.GRID)
        return harness

    def test_area_polyline_preview_body_by_validity_and_backout(self):
        harness = self._area_polyline_harness([(0.0, 0.0), (5.0, 0.0)])
        harness.update_place_preview(QtCore.QPointF(5.0, 5.0))
        self.assertEqual(harness.calls[:2], [("secondary",), ("dashed",)])
        self.assertEqual(len(harness.pattern_angles), 1)
        harness = self._area_polyline_harness([(0.0, 0.0), (5.0, 0.0)], backout=True)
        harness.update_place_preview(QtCore.QPointF(5.0, 5.0))
        self.assertEqual(harness.calls[0][0], "hole_preview")
        self.assertEqual(harness.calls[1], ("dashed",))
        self.assertEqual(harness.pattern_angles, [])
        crossing = [(0.0, 0.0), (5.0, 5.0), (5.0, 0.0), (0.0, 5.0)]
        for backout in (False, True):
            with self.subTest(backout=backout):
                harness = self._area_polyline_harness(list(crossing), backout=backout)
                harness.snap_result = (6.0, -1.0, 6.0, -1.0, placement_mode.GRID)
                harness._pt_to_scene = lambda x, y: QtCore.QPointF(x, y) * 100
                harness.mapFromScene = QtCore.QPointF.toPoint
                harness.update_place_preview(QtCore.QPointF(600.0, -100.0))
                self.assertEqual(harness.calls[0], ("dashed",))
                self.assertEqual(harness.pattern_angles, [])
                red_items = [
                    item
                    for item in harness._place_preview_items
                    if isinstance(item, QGraphicsPathItem)
                    and item.brush().color() == QColor(200, 0, 0)
                ]
                self.assertEqual(len(red_items), 1)

    def test_place_press_while_flashing_or_hidden_only_accepts(self):
        harness = _RecordingAreaPressHarness()
        harness._place_flashing = True
        press = _ClickEvent(1, 2)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness._place_points, [])
        harness._place_flashing = False
        harness._current_conditions["area"].layer_visible = False
        press = _ClickEvent(1, 2)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness._place_points, [])
        self.assertEqual(harness.selection_updates, 0)

    def test_attachment_press_requires_a_parent(self):
        harness = _RecordingAreaPressHarness()
        harness._current_conditions["area"] = Condition(
            uid="area", condition_type=Condition.TYPE_ATTACHMENT, layer_visible=True
        )
        press = _ClickEvent(3, 4)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness.calls, [("find_parent", "area", [3.0, 4.0], 0.0)])
        self.assertEqual(harness.hole_created.emitted, [])
        self.assertEqual(harness.selection_updates, 0)
        harness.attachment_parent = "parent-1"
        press = _ClickEvent(3, 4)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(
            harness.hole_created.emitted,
            [("area", [3.0, 4.0], "page-1", "parent-1")],
        )
        self.assertEqual(harness.selection_updates, 1)
        self.assertEqual(harness.snap_invalidations, 1)

    def test_count_press_emits_takeoff(self):
        harness = _RecordingAreaPressHarness()
        harness._current_conditions["area"] = Condition(
            uid="area", condition_type=Condition.TYPE_COUNT, layer_visible=True
        )
        press = _ClickEvent(3, 4)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(
            harness.takeoff_created.emitted, [("area", [3.0, 4.0], "page-1")]
        )
        self.assertEqual(harness.selection_updates, 1)
        self.assertEqual(harness.snap_invalidations, 1)

    def test_area_first_press_guards(self):
        cases = (
            ("sibling_hole", True, True, "area"),
            ("outside_parent", True, False, "area"),
            ("no_session", False, True, None),
        )
        for label, backout, inside, session in cases:
            with self.subTest(label=label):
                harness = _RecordingAreaPressHarness()
                if backout:
                    harness.enable_backout_placement()
                harness.in_sibling_hole = label == "sibling_hole"
                harness.inside_parent = inside
                harness._place_session_uid = session
                harness._backout_active_uid = "area"
                press = _ClickEvent(3, 4)
                harness.handle_place_press(press)
                self.assertTrue(press.accepted)
                self.assertEqual(harness._place_points, [])
                self.assertFalse(harness._place_area_rect_dragging)
                self.assertEqual(harness.selection_updates, 0 if backout else 1)

    def test_area_press_near_first_point_closes_valid_polygon(self):
        harness = _RecordingAreaPressHarness()
        harness._place_points = _square_area_points()
        press = _ClickEvent(2, 2)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness.calls, [("finish",)])
        self.assertEqual(
            harness.takeoff_created.emitted,
            [("area", [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0], "page-1")],
        )

    def test_backout_press_near_first_point_respects_overlap(self):
        harness = _RecordingAreaPressHarness()
        harness.enable_backout_placement()
        harness._place_points = _square_area_points()
        harness.hole_overlap = True
        harness.handle_place_press(_ClickEvent(2, 2))
        self.assertEqual(harness.calls, [])
        self.assertEqual(harness.hole_created.emitted, [])
        harness.hole_overlap = False
        press = _ClickEvent(2, 2)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness.calls, [("finish",)])
        self.assertEqual(
            harness.hole_created.emitted,
            [
                (
                    "area",
                    [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
                    "page-1",
                    "parent",
                )
            ],
        )

    def test_area_press_near_first_point_flashes_an_invalid_polygon(self):
        harness = _RecordingAreaPressHarness()
        harness._place_points = [(0.0, 0.0), (10.0, 10.0), (10.0, 0.0), (0.0, 10.0)]
        press = _ClickEvent(1, 1)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness.calls, [("flash", "#123456")])
        self.assertEqual(harness.takeoff_created.emitted, [])
        self.assertEqual(len(harness._place_points), 4)

    def test_area_press_far_from_first_point_appends_or_flashes(self):
        harness = _RecordingAreaPressHarness()
        harness._place_points = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0)]
        press = _ClickEvent(30, 50)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness._place_points[-1], (30.0, 50.0))
        self.assertEqual(harness.preview_updates, 1)
        harness._place_points = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (60.0, 40.0)]
        press = _ClickEvent(20, -20)
        harness.handle_place_press(press)
        self.assertTrue(press.accepted)
        self.assertEqual(harness.calls, [("flash", "#123456")])
        self.assertEqual(len(harness._place_points), 4)
        self.assertEqual(harness.preview_updates, 1)

    def test_backout_press_far_from_first_point_requires_inside_parent(self):
        harness = _RecordingAreaPressHarness()
        harness.enable_backout_placement()
        harness._place_points = [(0.0, 0.0), (40.0, 0.0)]
        harness.inside_parent = False
        harness.handle_place_press(_ClickEvent(40, 40))
        self.assertEqual(harness._place_points, [(0.0, 0.0), (40.0, 0.0)])
        harness.inside_parent = True
        harness.in_sibling_hole = True
        harness.handle_place_press(_ClickEvent(40, 40))
        self.assertEqual(harness._place_points, [(0.0, 0.0), (40.0, 0.0)])
        harness.in_sibling_hole = False
        harness.handle_place_press(_ClickEvent(40, 40))
        self.assertEqual(harness._place_points[-1], (40.0, 40.0))
        self.assertEqual(harness.preview_updates, 1)


class AnnotationPlaceBranchCharacterizationTests(unittest.TestCase):
    def setUp(self):
        _interaction_support__app()

    def test_press_and_release_ignore_non_placeable_tool(self):
        view = _interaction_support_AnnotationPlacementHarness()
        press = _ClickEvent(1, 2)
        self.assertFalse(view.handle_annotation_place_press(press))
        self.assertFalse(press.accepted)
        view._annotation_place_points = [(1.0, 2.0)]
        release = _ClickEvent(1, 2)
        self.assertFalse(view.handle_annotation_place_release(release))
        self.assertFalse(release.accepted)

    def test_point_annotation_press_without_page_is_ignored(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("hotlink"))
        view._current_bid_page_uid = None
        press = _ClickEvent(9, 11)
        self.assertFalse(view.handle_annotation_place_press(press))
        self.assertFalse(press.accepted)
        self.assertEqual(view.hotlink_placement_requested.emitted, [])
        self.assertEqual(view._selected_uids, {"old"})
        self.assertFalse(view._point_annotation_release_pending)

    def test_area_annotation_press_clears_stale_rect_drag_flag(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertTrue(view._enter_annotation_place_mode("polygon"))
        view._annotation_place_points = [(0.0, 0.0)]
        view._annotation_area_rect_dragging = True
        press = _ClickEvent(10, 0)
        self.assertTrue(view.handle_annotation_place_press(press))
        self.assertTrue(press.accepted)
        self.assertFalse(view._annotation_area_rect_dragging)
        self.assertEqual(view._annotation_place_points, [(0.0, 0.0), (10.0, 0.0)])

    def test_ink_and_drag_release_without_drag_are_ignored(self):
        for annotation_type in ("ink", "line"):
            with self.subTest(annotation_type=annotation_type):
                view = _interaction_support_AnnotationPlacementHarness()
                self.assertTrue(view._enter_annotation_place_mode(annotation_type))
                view._annotation_place_points = [(1.0, 2.0)]
                view._annotation_place_dragging = False
                release = _ClickEvent(5, 6)
                self.assertFalse(view.handle_annotation_place_release(release))
                self.assertFalse(release.accepted)
                self.assertEqual(view._annotation_place_points, [(1.0, 2.0)])

    def test_commit_rejects_unknown_annotation_type(self):
        view = _interaction_support_AnnotationPlacementHarness()
        self.assertFalse(
            view._commit_annotation_placement("bogus", [0.0, 0.0, 12.0, 0.0])
        )
        self.assertEqual(view.annotation_created.emitted, [])


class DrawnDimensionOnTurnedPagesTests(fixtures._LoadedPlanViewFixture):
    """The label of a dimension being drawn is where the placed one shows it."""

    ORIENTATIONS = tuple(
        {"rotation": rotation, "flip_x": flip_x, "flip_y": flip_y}
        for flip_y in (False, True)
        for flip_x in (False, True)
        for rotation in (0, 90, 180, 270)
    )
    page_options: ClassVar[dict] = {}

    def _page(self, uid="p1"):
        return dataclasses.replace(super()._page(uid), **self.page_options)

    @staticmethod
    def _place(item):
        placed = item.sceneTransform()
        center = placed.map(item.boundingRect().center())
        return (
            center,
            placed.map(QPointF(1.0, 0.0)) - placed.map(QPointF()),
            placed.determinant(),
        )

    def _shown(self, items):
        items = list(items)
        label = next(item for item in items if isinstance(item, QGraphicsTextItem))
        line = next(item for item in items if isinstance(item, QGraphicsPathItem))
        self.assertTrue(label.isVisible())
        return self._place(label), line.mapToScene(line.path().boundingRect())

    def test_the_label_and_line_of_a_drawn_dimension_match_the_placed_dimension(self):
        for options in self.ORIENTATIONS:
            for start, end in (
                ((400.0, 400.0), (600.0, 400.0)),
                ((600.0, 400.0), (400.0, 400.0)),
                ((500.0, 400.0), (500.0, 560.0)),
                ((500.0, 560.0), (500.0, 400.0)),
                ((420.0, 420.0), (580.0, 540.0)),
            ):
                with self.subTest(page=options, start=start, end=end):
                    self.page_options = options
                    view = self._loaded_view(scale=0.5)
                    created = []
                    view.annotation_created.connect(
                        lambda _kind, position, _page_uid, created=created: (
                            created.append(position)
                        )
                    )
                    self.assertTrue(view.activate_annotation_placement("dimension"))
                    self._press(view, self._viewport_pos(view, start))
                    self._move(view, self._viewport_pos(view, end))
                    drawn, drawn_line = self._shown(view._place_preview_items)
                    self._release(view, self._viewport_pos(view, end))
                    self.assertEqual(len(created), 1)
                    loaded = self._loaded_view(
                        annotations=[
                            BidAnnotation(
                                "5",
                                "dimension",
                                "p1",
                                position=created[0],
                                properties=dimension_annotation_properties(),
                            )
                        ],
                        scale=0.5,
                    )
                    (items,) = loaded._uid_to_items.values()
                    placed, placed_line = self._shown(items)
                    self.assertEqual(drawn_line, placed_line)
                    self.assertAlmostEqual(drawn[2], 1.0, places=9)
                    self.assertAlmostEqual(placed[2], 1.0, places=9)
                    for part in (0, 1):
                        for axis in ("x", "y"):
                            self.assertAlmostEqual(
                                getattr(drawn[part], axis)(),
                                getattr(placed[part], axis)(),
                                places=6,
                            )


def _box(left, top, right, bottom):
    corners = (left, top, right, top, right, bottom, left, bottom)
    return [float(value) for value in corners]


def _shown_paths(view):
    return [
        item
        for item in view._place_preview_items
        if isinstance(item, QGraphicsPathItem)
    ]


def _handles(view):
    return [
        (round(item.pos().x()), round(item.pos().y()), item.rect().width())
        for item in view._place_preview_items
        if isinstance(item, QtWidgets.QGraphicsRectItem)
    ]


def _path_points(path):
    elements = [path.elementAt(index) for index in range(path.elementCount())]
    return [(round(element.x, 3), round(element.y, 3)) for element in elements]


def _bounds(path):
    return [round(value, 3) for value in path.boundingRect().getCoords()]


class _DrawingFixture(fixtures._LoadedPlanViewFixture):
    """A shown page where one unit is two scene units and mouse events are real."""

    SQUARE: ClassVar[list[float]] = _box(200, 200, 400, 400)
    CREATED = ("takeoff_created", "hole_created", "annotation_created")
    TAKEOFF_TOOLS = ("area", "labelled", "line", "named_line", "count", "attachment")

    page_options: ClassVar[dict] = {}

    def _page(self, uid="p1"):
        return dataclasses.replace(
            super()._page(uid),
            width_pts=612.0,
            height_pts=792.0,
            scale_factor1=1.0,
            scale_factor2=72.0,
            **self.page_options,
        )

    @staticmethod
    def _takeoff(uid, position, *, condition="area", parent=""):
        return Takeoff(
            uid,
            condition,
            "p1",
            position=[float(value) for value in position],
            parent_uid=parent,
        )

    def _drawing_view(self, takeoffs=(), *, increment=1.0, scale=1):
        view = self._loaded_view(takeoffs, center=(300.0, 300.0), scale=scale)
        view._snap_increments = increment
        view._snap_to_takeoffs_enabled = False
        view._snap_to_pdf_lines_enabled = False
        view.set_mouse_snap_angles(0, 0)
        self.created = []
        for name in self.CREATED:
            getattr(view, name).connect(
                lambda *args, name=name: self.created.append((name, *args))
            )
        return view

    def _tool_view(self, tool, *children, **options):
        parent = self._takeoff("7", self.SQUARE)
        view = self._drawing_view([parent, *children], **options)
        self._start_tool(view, tool)
        return view

    def _backout_view(self, *children, **options):
        return self._tool_view("backout", *children, **options)

    def _start_tool(self, view, tool):
        if tool == "backout":
            self.assertTrue(view.enter_backout_mode("7"))
            tool = "area"
        if tool in self.TAKEOFF_TOOLS:
            self.assertTrue(view.activate_place_for_condition(tool))
        else:
            tool = "line" if tool == "line_note" else tool
            self.assertTrue(view.activate_annotation_placement(tool))

    def _press_at(self, view, x, y):
        self._press(view, self._viewport_pos(view, (x, y)))

    def _move_to(self, view, x, y):
        self._move(view, self._viewport_pos(view, (x, y)))

    def _release_at(self, view, x, y):
        self._release(view, self._viewport_pos(view, (x, y)))

    def _drag_between(self, view, start, end):
        self._press_at(view, *start)
        self._move_to(view, *end)
        self._release_at(view, *end)

    def _click(self, view, *points):
        for point in points:
            self._press_at(view, *point)
            self._release_at(view, *point)

    def _reload(self, view, takeoffs):
        view._refresh_overlays(
            self._page(),
            takeoffs,
            view._current_conditions,
            view._current_color_map,
            [],
            None,
            None,
        )

    @staticmethod
    def _draft(view):
        return view._place_points or view._annotation_place_points


class BackoutDraftTests(_DrawingFixture):
    """A cancelled or outdated backout draft leaves nothing behind."""

    def test_a_cancelled_drag_leaves_no_corner_for_the_next_click(self):
        for label, press, release in (
            ("click", (350, 350), (350, 350)),
            ("drag that ends outside", (350, 350), (420, 420)),
        ):
            with self.subTest(label):
                view = self._backout_view()
                self._press_at(view, 220, 220)
                self._move_to(view, 260, 260)
                self._key(view, Qt.Key.Key_Escape)
                self._release_at(view, 260, 260)
                self._press_at(view, *press)
                self._release_at(view, *release)
                self.assertEqual(self.created, [])
                self.assertEqual(view._place_points, [(350.0, 350.0)])

    def test_a_parent_changed_during_the_preview_keeps_its_new_outline(self):
        wide = _box(200, 200, 500, 400)

        def refresh_all(view):
            self._reload(view, [self._takeoff("7", wide)])

        def refresh_one(view):
            self.assertTrue(
                view.refresh_current_page_overlays(
                    self._page(),
                    [self._takeoff("7", wide)],
                    view._current_conditions,
                    view._current_color_map,
                    annotations=[],
                    changed_takeoff_uids=["7"],
                )
            )

        for refresh in (refresh_all, refresh_one):
            for finish in ("cancel", "move and cancel", "close"):
                with self.subTest(refresh=refresh.__name__, finish=finish):
                    view = self._backout_view()
                    self._click(view, (220, 220), (260, 220))
                    self._move_to(view, 260, 260)
                    refresh(view)
                    if finish == "close":
                        self._click(view, (260, 260), (220, 220))
                        self.assertEqual(len(self.created), 1)
                    if finish == "move and cancel":
                        self._move_to(view, 250, 260)
                    view.cancel_place_mode()
                    self.assertEqual(
                        _bounds(view._uid_to_items["7"][0].path()),
                        [400.0, 400.0, 1000.0, 800.0],
                    )

    def test_a_restored_parent_is_not_restored_again_after_a_change(self):
        view = self._backout_view()
        self._press_at(view, 220, 220)
        self._move_to(view, 260, 260)
        self._key(view, Qt.Key.Key_Escape)
        changed = QPainterPath()
        changed.addRect(0.0, 0.0, 9.0, 9.0)
        parent = view._uid_to_items["7"][0]
        parent.setPath(changed)
        self._move_to(view, 300, 300)
        view.clear_place_preview()
        self.assertEqual(parent.path(), changed)

    def test_a_cancelled_preview_restores_the_unchanged_parent(self):
        view = self._backout_view()
        item = view._uid_to_items["7"][0]
        before = QPainterPath(item.path())
        inside_hole = QPointF(500.0, 450.0)
        self._click(view, (220, 220), (270, 220))
        self._move_to(view, 270, 270)
        self._move_to(view, 270, 280)
        self.assertFalse(item.path().contains(inside_hole))
        view.cancel_place_mode()
        self.assertEqual(item.path(), before)
        self.assertTrue(item.path().contains(inside_hole))


class RepeatedPointTests(_DrawingFixture):
    """A click that adds no new corner must not make the outline unclosable."""

    TOOLS = ("area", "backout", "polygon", "cloud")
    CORNERS = ((220, 220), (260, 220), (260, 260), (220, 260))
    OUTLINE: ClassVar[list[float]] = _box(220, 220, 260, 260)

    def _assert_closes(self, view):
        self.assertTrue(view._area_in_progress)
        self._click(view, self.CORNERS[0])
        self.assertEqual([entry[2] for entry in self.created], [self.OUTLINE])
        self.assertEqual(self._draft(view), [])
        self.assertFalse(view._area_in_progress)

    def test_every_corner_clicked_twice_still_closes(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._tool_view(tool)
                for corner in self.CORNERS:
                    self._click(view, corner, corner)
                self._assert_closes(view)

    def test_a_second_click_snapped_to_the_same_grid_point_is_ignored(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._tool_view(tool, increment=10.0)
                self._click(view, *self.CORNERS[:2], (262, 221), *self.CORNERS[2:])
                self._assert_closes(view)

    def _snap_onto_the_first_point(self, tool, corners):
        view = self._tool_view(tool, increment=10.0)
        view._snap_to_grid_threshold_px = 20
        self._click(view, *corners, (224, 225))
        return view

    def test_a_click_snapped_onto_the_first_point_closes_the_outline(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._snap_onto_the_first_point(tool, self.CORNERS)
                self.assertEqual([entry[2] for entry in self.created], [self.OUTLINE])
                self.assertEqual(self._draft(view), [])
                self.assertFalse(view._area_in_progress)
                self._snap_onto_the_first_point(tool, self.CORNERS[:3])
                self.assertEqual(
                    [entry[2] for entry in self.created], [self.OUTLINE[:6]]
                )

    def test_a_side_turned_onto_the_first_point_closes_the_outline(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._tool_view(tool, increment=10.0)
                view._snap_to_grid_threshold_px = 20
                view.set_mouse_snap_angles(90, 0)
                self._click(view, *self.CORNERS)
                self.assertEqual(self.created, [])
                self._click(view, (227, 220))
                self.assertEqual([entry[2] for entry in self.created], [self.OUTLINE])

    def test_two_corners_are_not_closed_by_a_click_on_the_first_one(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._snap_onto_the_first_point(tool, self.CORNERS[:2])
                self.assertEqual(self.created, [])
                self.assertEqual(self._draft(view), list(self.CORNERS[:2]))
                self.assertTrue(view._area_in_progress)

    def _click_back(self, view, *points):
        self._click(view, *points[:-1])
        before = list(self._draft(view))
        self._move_to(view, *points[-1])
        restore = []
        with patch.object(
            QtCore.QTimer, "singleShot", lambda _delay, call: restore.append(call)
        ):
            self._click(view, points[-1])
        self.assertEqual(self._draft(view), before)
        return restore

    def test_a_side_straight_back_over_the_last_one_is_refused(self):
        turn = (260, 260)
        for tool in self.TOOLS:
            for back in ((240, 220), (221, 220), (210, 220), (220, 220)):
                with self.subTest(tool=tool, back=back):
                    view = self._tool_view(tool)
                    restore = self._click_back(view, (220, 220), (260, 220), back)
                    self.assertTrue(view._place_flashing)
                    restore[0]()
                    self._click(view, turn, (220, 220))
                    self.assertEqual(
                        [entry[2] for entry in self.created],
                        [[220.0, 220.0, 260.0, 220.0, 260.0, 260.0]],
                    )

    def test_a_slanted_side_straight_back_is_refused_despite_rounding(self):
        for tool in self.TOOLS:
            for angle, back in ((15, (240, 226)), (30, (240, 231)), (30, (210, 214))):
                with self.subTest(tool=tool, angle=angle, back=back):
                    view = self._tool_view(tool, increment=0.0)
                    view.set_mouse_snap_angles(angle, 0)
                    corner = (290, 220 + round(70 * math.tan(math.radians(angle))))
                    restore = self._click_back(view, (220, 220), corner, back)
                    self.assertEqual(len(restore), 1)

    def test_a_corner_on_an_earlier_side_is_refused(self):
        start = ((220, 220), (300, 220), (300, 300), (240, 300))
        for tool in self.TOOLS:
            for corner in ((260, 220), (300, 220), (300, 260)):
                for page in ({}, {"rotation": 90}, {"flip_x": True}):
                    with self.subTest(tool=tool, corner=corner, page=page):
                        self.page_options = page
                        view = self._tool_view(tool, increment=0.0)
                        restore = self._click_back(view, *start, corner)
                        self.assertEqual(len(restore), 1)
                        for call in restore:
                            self.assertTrue(view._place_flashing)
                            call()
                        self._click(view, (240, 260), start[0])
                        self.assertEqual(
                            [entry[2] for entry in self.created],
                            [
                                [
                                    float(value)
                                    for point in (*start, (240, 260))
                                    for value in point
                                ]
                            ],
                        )

    def test_a_corner_on_a_sloped_side_is_refused_despite_rounding(self):
        first, second = (220.3, 220.7), (307.9, 251.3)
        for tool in ("area", "backout"):
            for part in (0.31, 0.5, 0.77):
                on_side = tuple(
                    a + (b - a) * part for a, b in zip(first, second, strict=True)
                )
                for offset, refused in ((0.0, True), (1e-11, True), (0.01, False)):
                    with self.subTest(tool=tool, part=part, offset=offset):
                        view = self._tool_view(tool)
                        view._place_points = [first, second, (300.0, 330.0)]
                        point = (on_side[0], on_side[1] + offset)
                        with patch.object(
                            view,
                            "_placement_snap_from_scene",
                            lambda scene, point=point: (
                                *point,
                                scene.x(),
                                scene.y(),
                                placement_mode.ENDPOINT,
                            ),
                        ):
                            self._press_at(view, *map(round, on_side))
                        self.assertEqual(len(view._place_points), 3 + (not refused))

    THROUGH_A_CORNER = (
        ("middle", ((230, 280), (260, 240), (290, 280), (340, 280), (340, 240))),
        ("first", ((260, 240), (290, 280), (340, 280), (340, 240))),
    )

    def test_a_side_through_an_earlier_corner_is_refused(self):
        for tool in self.TOOLS:
            for label, corners in self.THROUGH_A_CORNER:
                for page in ({}, {"rotation": 90}, {"flip_x": True}):
                    with self.subTest(tool=tool, corner=label, page=page):
                        self.page_options = page
                        view = self._tool_view(tool, increment=0.0)
                        restore = self._click_back(view, *corners, (210, 240))
                        self.assertEqual(len(restore), 1)
                        for call in restore:
                            self.assertTrue(view._place_flashing)
                            call()
                        rest = ((340, 220), (220, 220)) if label == "middle" else ()
                        self._click(view, *rest, corners[0])
                        self.assertEqual(
                            [entry[2] for entry in self.created],
                            [
                                [
                                    float(value)
                                    for point in (*corners, *rest)
                                    for value in point
                                ]
                            ],
                        )

    def test_a_closing_side_through_an_earlier_corner_flashes(self):
        corners = ((340, 240), (340, 300), (230, 280), (260, 240), (210, 220))
        corners = (*corners, (205, 240))
        rest = ((205, 210), (340, 210))
        for tool in self.TOOLS:
            for page in ({}, {"rotation": 90}, {"flip_x": True}):
                for click in ((340, 240), (343, 240)):
                    with self.subTest(tool=tool, page=page, click=click):
                        self.page_options = page
                        view = self._tool_view(tool, increment=0.0)
                        restore = self._click_back(view, *corners, click)
                        self.assertEqual(self.created, [])
                        self.assertTrue(view._place_flashing)
                        self.assertEqual(len(restore), 1)
                        restore[0]()
                        self._click(view, *rest, corners[0])
                        self.assertEqual(
                            [entry[2] for entry in self.created],
                            [
                                [
                                    float(value)
                                    for point in (*corners, *rest)
                                    for value in point
                                ]
                            ],
                        )

    def test_a_closing_side_that_crosses_the_outline_flashes(self):
        corners = ((220, 220), (300, 220), (300, 300), (240, 300), (240, 240))
        corners = (*corners, (280, 240), (280, 270))
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._tool_view(tool, increment=0.0)
                restore = self._click_back(view, *corners, corners[0])
                self.assertEqual(self.created, [])
                self.assertEqual(len(restore), 1)

    def test_the_preview_is_red_where_the_closing_side_is_refused(self):
        corners = ((340, 240), (340, 300), (230, 280), (260, 240), (210, 220))
        for tool in ("area", "backout"):
            for last, is_red in (((205, 240), True), ((205, 210), False)):
                for point in ((340, 240), (343, 240)):
                    with self.subTest(tool=tool, last=last, point=point):
                        view = self._tool_view(tool, increment=0.0)
                        self._click(view, *corners, last)
                        self._move_to(view, *point)
                        self.assertEqual(
                            any(
                                item.brush().color() == QColor(200, 0, 0)
                                for item in _shown_paths(view)
                            ),
                            is_red,
                        )

    def test_a_refused_closing_side_is_shown_where_it_was_clicked(self):
        corners = ((220, 220), (300, 220), (300, 300), (240, 300), (240, 240))
        corners = (*corners, (280, 240), (280, 270))
        for tool in ("polygon", "cloud"):
            with self.subTest(tool):
                view = self._tool_view(tool, increment=0.0)
                self._click(view, *corners)
                self._move_to(view, *corners[0])
                closing = _shown_paths(view)[0].path()
                self._move_to(view, 350, 350)
                self.assertNotEqual(_shown_paths(view)[0].path(), closing)
                self._click(view, corners[0])
                self.assertTrue(view._place_flashing)
                self.assertEqual(_shown_paths(view)[0].path(), closing)

    def test_a_refused_annotation_corner_is_filled_red_until_the_flash_ends(self):
        for tool in ("polygon", "cloud"):
            for refused in ((240, 200), (260, 220)):
                with self.subTest(tool=tool, refused=refused):
                    view = self._tool_view(tool, increment=0.0)
                    corners = ((220, 220), (260, 220), (260, 260))
                    restore = self._click_back(view, *corners, refused)
                    (item,) = _shown_paths(view)
                    red = QColor(200, 0, 0)
                    self.assertEqual(item.brush().color(), red)
                    self.assertEqual(item.pen().color(), red)
                    press = _ClickEvent(1, 2)
                    self.assertIs(view.handle_annotation_place_press(press), True)
                    self.assertTrue(press.accepted)
                    self._click(view, (220, 260))
                    self._move_to(view, 230, 250)
                    self.assertEqual(self._draft(view), list(corners))
                    self.assertEqual(_shown_paths(view), [item])
                    restore[0]()
                    self.assertFalse(view._place_flashing)
                    self.assertEqual(item.brush().style(), Qt.BrushStyle.NoBrush)
                    self.assertEqual(item.pen().color(), QColor("#ff0000"))
                    self.assertEqual(item.pen().widthF(), 4.0)
                    self._click(view, (220, 260), corners[0])
                    self.assertEqual(
                        [entry[2] for entry in self.created], [self.OUTLINE]
                    )

    def test_a_side_snapped_through_an_earlier_corner_is_refused(self):
        for tool in self.TOOLS:
            for label, corners in self.THROUGH_A_CORNER:
                for threshold, refused in ((8, True), (7, False)):
                    with self.subTest(tool=tool, corner=label, threshold=threshold):
                        view = self._tool_view(tool, increment=10.0)
                        self._click(view, *corners)
                        before = list(self._draft(view))
                        view._snap_to_grid_threshold_px = threshold
                        self._click(view, (210, 236))
                        added = [] if refused else [(210.0, 236.0)]
                        self.assertEqual(self._draft(view), before + added)

    def test_a_sloped_side_through_a_corner_is_refused_despite_rounding(self):
        start, end = (347.9, 231.3), (210.3, 250.7)
        for tool in ("area", "backout"):
            for part in (0.31, 0.5, 0.77):
                on_side = tuple(
                    a + (b - a) * part for a, b in zip(start, end, strict=True)
                )
                for offset, refused in ((0.0, True), (1e-11, True), (0.01, False)):
                    with self.subTest(tool=tool, part=part, offset=offset):
                        view = self._tool_view(tool)
                        view._place_points = [
                            (220.0, 330.0),
                            (on_side[0], on_side[1] + offset),
                            (345.0, 330.0),
                            start,
                        ]
                        with patch.object(
                            view,
                            "_placement_snap_from_scene",
                            lambda scene: (
                                *end,
                                scene.x(),
                                scene.y(),
                                placement_mode.ENDPOINT,
                            ),
                        ):
                            self._press_at(view, *map(round, end))
                        self.assertEqual(len(view._place_points), 4 + (not refused))

    def test_the_preview_is_red_through_an_earlier_corner_unless_it_closes(self):
        red = QColor(200, 0, 0)
        for tool in ("area", "backout"):
            for label, corners in self.THROUGH_A_CORNER:
                for point, is_red in (
                    ((210, 240), True),
                    ((210, 236), False),
                    ((256, 240), label == "middle"),
                ):
                    with self.subTest(tool=tool, corner=label, point=point):
                        view = self._tool_view(tool, increment=0.0)
                        self._click(view, *corners)
                        self._move_to(view, *point)
                        self.assertEqual(
                            any(
                                item.brush().color() == red
                                for item in _shown_paths(view)
                            ),
                            is_red,
                        )

    def test_the_preview_is_red_on_an_earlier_side_but_not_where_it_closes(self):
        red = QColor(200, 0, 0)
        for tool in ("area", "backout"):
            view = self._tool_view(tool, increment=0.0)
            self._click(view, (220, 220), (300, 220), (300, 300))
            for point, is_red in (
                ((260, 220), True),
                ((300, 220), True),
                ((260, 221), False),
                ((300, 300), False),
                ((220, 220), False),
                ((224, 220), False),
                ((228, 220), True),
            ):
                with self.subTest(tool=tool, point=point):
                    self._move_to(view, *point)
                    self.assertEqual(
                        any(
                            item.brush().color() == red
                            for item in view._place_preview_items
                            if isinstance(item, QGraphicsPathItem)
                        ),
                        is_red,
                    )

    def test_a_click_near_the_first_corner_on_its_side_closes_the_outline(self):
        for tool in self.TOOLS:
            for corner in ((224, 220), (220, 220)):
                with self.subTest(tool=tool, corner=corner):
                    view = self._tool_view(tool)
                    self._click(view, *self.CORNERS, corner)
                    self.assertEqual(
                        [entry[2] for entry in self.created], [self.OUTLINE]
                    )

    def test_a_side_turned_onto_the_first_point_is_not_red(self):
        view = self._tool_view("area", increment=10.0)
        view._snap_to_grid_threshold_px = 20
        view.set_mouse_snap_angles(90, 0)
        self._click(view, *self.CORNERS)
        self._move_to(view, 227, 220)
        self.assertFalse(
            any(
                item.brush().color() == QColor(200, 0, 0)
                for item in view._place_preview_items
                if isinstance(item, QGraphicsPathItem)
            )
        )

    def test_a_side_straight_on_is_added(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._tool_view(tool)
                points = [(220.0, 220.0), (260.0, 220.0), (300.0, 220.0)]
                self._click(view, *points)
                self.assertEqual(self._draft(view), points)

    def test_a_double_click_with_a_moved_pointer_adds_one_corner(self):
        for tool in self.TOOLS:
            for dx, dy in ((1, 0), (0, 2), (-1, 1), (-2, -1)):
                with self.subTest(tool=tool, dx=dx, dy=dy):
                    view = self._tool_view(tool, increment=0.0)
                    self._click(view, *self.CORNERS)
                    last = self._viewport_pos(view, self.CORNERS[-1])
                    self._double_click(view, last + QtCore.QPoint(dx, dy))
                    self.assertEqual(self._draft(view), list(self.CORNERS))
                    self._assert_closes(view)

    def test_the_second_half_of_a_double_click_can_close_an_annotation(self):
        for tool in ("polygon", "cloud"):
            with self.subTest(tool):
                view = self._tool_view(tool)
                self._click(view, *self.CORNERS)
                self._double_click(view, self._viewport_pos(view, self.CORNERS[0]))
                self.assertEqual([entry[2] for entry in self.created], [self.OUTLINE])

    def _double_click(self, view, position):
        self._send(
            view,
            QtCore.QEvent.Type.MouseButtonDblClick,
            position,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self._release(view, position)

    def test_a_close_but_different_point_is_kept(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                view = self._tool_view(tool)
                self._click(view, (220, 220), (221, 220))
                self.assertEqual(self._draft(view), [(220.0, 220.0), (221.0, 220.0)])


class BackoutParentRemovedTests(_DrawingFixture):
    """A backout draft whose parent disappears never becomes a positive area."""

    def test_finishing_after_the_parent_is_gone_creates_nothing(self):
        def lose_by_reload(view):
            self._reload(view, [])

        def lose_by_change(view):
            self.assertTrue(
                view.refresh_current_page_overlays(
                    self._page(),
                    [],
                    view._current_conditions,
                    view._current_color_map,
                    annotations=[],
                    changed_takeoff_uids=["7"],
                )
            )

        def leave_from_the_toolbar(view):
            view.cancel_backout_mode()

        for lose in (lose_by_reload, lose_by_change, leave_from_the_toolbar):
            for draft in ("outline", "rectangle"):
                with self.subTest(lose=lose.__name__, draft=draft):
                    view = self._backout_view()
                    if draft == "outline":
                        self._click(view, (220, 220), (260, 220))
                        self._move_to(view, 260, 260)
                    else:
                        self._press_at(view, 220, 220)
                        self._move_to(view, 260, 260)
                    lose(view)
                    self.assertFalse(view.backout_mode_active)
                    self.assertEqual(view._place_points, [])
                    self.assertEqual(view._place_preview_items, [])
                    self.assertFalse(view._area_in_progress)
                    if draft == "outline":
                        self._click(view, (260, 260))
                    self._release_at(view, 260, 260)
                    self.assertEqual(self.created, [])

    def test_a_refresh_that_keeps_the_parent_keeps_the_draft(self):
        view = self._backout_view()
        self._click(view, (220, 220), (260, 220))
        self._reload(view, [self._takeoff("7", self.SQUARE)])
        self._click(view, (260, 260), (220, 220))
        self.assertEqual(
            self.created,
            [
                (
                    "hole_created",
                    "area",
                    [220.0, 220.0, 260.0, 220.0, 260.0, 260.0],
                    "p1",
                    "7",
                )
            ],
        )

    def test_a_lost_parent_does_not_touch_a_plain_area_draft(self):
        view = self._drawing_view([self._takeoff("7", self.SQUARE)])
        self._start_tool(view, "area")
        self._click(view, (220, 220), (260, 220))
        self._reload(view, [])
        self.assertEqual(view._place_points, [(220.0, 220.0), (260.0, 220.0)])


class BackoutParentChangedTests(_DrawingFixture):
    """What is stored fits the parent as it is then, not as it was in the preview."""

    MOVED = _box(200, 200, 300, 300)
    REFRESHES = ("everything", "changed items")

    def _change(self, view, refresh, *takeoffs):
        if refresh == "everything":
            self._reload(view, takeoffs)
            return
        self.assertTrue(
            view.refresh_current_page_overlays(
                self._page(),
                list(takeoffs),
                view._current_conditions,
                view._current_color_map,
                annotations=[],
                changed_takeoff_uids=[takeoff.uid for takeoff in takeoffs],
            )
        )

    def _changes(self):
        parent = self._takeoff("7", self.SQUARE)
        hole = self._takeoff("8", _box(365, 365, 375, 375), parent="7")
        symbol = self._takeoff("9", (370, 370), condition="attachment", parent="7")
        turned = self._takeoff("7", (300, 220, 380, 300, 300, 380, 220, 300))
        return {
            "moved": (self._takeoff("7", self.MOVED),),
            "turned": (turned,),
            "new hole": (parent, hole),
            "new attachment": (parent, symbol),
        }

    def test_a_held_rectangle_that_no_longer_fits_is_refused(self):
        for refresh in self.REFRESHES:
            for name, takeoffs in self._changes().items():
                for end in ((390, 390), (450, 450)):
                    with self.subTest(refresh=refresh, change=name, end=end):
                        view = self._backout_view()
                        self._press_at(view, 350, 350)
                        self._move_to(view, 390, 390)
                        self._change(view, refresh, *takeoffs)
                        self._release_at(view, *end)
                        self.assertEqual(self.created, [])
                        self.assertEqual(view._place_points, [(350.0, 350.0)])
                        self.assertIsNone(view._backout_last_valid_ost)
                        self.assertTrue(view._area_in_progress)

    def test_the_preview_drops_a_rectangle_that_no_longer_fits(self):
        for name, takeoffs in self._changes().items():
            with self.subTest(name):
                view = self._backout_view()
                self._press_at(view, 350, 350)
                self._move_to(view, 390, 390)
                self._change(view, "everything", *takeoffs)
                self._move_to(view, 450, 450)
                self.assertIsNone(view._backout_last_valid_ost)

    def test_a_held_rectangle_that_still_fits_is_stored(self):
        view = self._backout_view()
        self._press_at(view, 350, 350)
        self._move_to(view, 390, 390)
        self._reload(view, [self._takeoff("7", _box(340, 340, 395, 395))])
        self._move_to(view, 450, 450)
        self._release_at(view, 450, 450)
        self.assertEqual(
            self.created,
            [("hole_created", "area", _box(350, 350, 390, 390), "p1", "7")],
        )

    def test_an_outline_that_no_longer_fits_is_not_closed(self):
        corners = ((350, 350), (390, 350), (390, 390))
        for refresh in self.REFRESHES:
            for name, takeoffs in self._changes().items():
                with self.subTest(refresh=refresh, change=name):
                    view = self._backout_view()
                    self._click(view, *corners)
                    self._change(view, refresh, *takeoffs)
                    self._click(view, corners[0])
                    self.assertEqual(self.created, [])
                    self.assertEqual(view._place_points, list(corners))

    def test_an_attachment_looks_for_its_parent_at_the_click(self):
        view = self._tool_view("attachment")
        self._move_to(view, 370, 370)
        self._reload(view, [self._takeoff("7", self.MOVED)])
        self._click(view, (370, 370))
        self.assertEqual(self.created, [])


class BackoutAtParentEdgeTests(_DrawingFixture):
    """A backout reaches every edge and corner of its parent, never beyond."""

    ORIENTATIONS = (
        {},
        {"rotation": 90},
        {"rotation": 180},
        {"rotation": 270},
        {"flip_x": True},
        {"flip_y": True, "rotation": 90},
    )
    L_SHAPE = (200, 200, 400, 200, 400, 300, 300, 300, 300, 400, 200, 400)
    UNEVEN_PARENTS: ClassVar[dict] = {
        "sloped": (200, 200, 410, 230, 380, 410, 215, 390),
        "sloped decimals": (203.7, 204.2, 402.1, 213.3, 381.9, 403.8, 207.4, 391.6),
        "straight decimals": (200.1, 200.3, 400.7, 200.3, 400.7, 400.9, 200.1, 400.9),
    }

    def _view_of(self, parent, *children):
        view = self._drawing_view([self._takeoff("7", parent), *children])
        self._start_tool(view, "backout")
        return view

    def _drag_backout(self, view, start, end):
        self.created.clear()
        self._press_at(view, *start)
        self._move_to(view, (start[0] + end[0]) // 2 + 1, (start[1] + end[1]) // 2 + 1)
        self._move_to(view, *end)
        self._release_at(view, *end)
        return [entry[2] for entry in self.created]

    def test_drags_reach_and_start_on_every_corner(self):
        for page in self.ORIENTATIONS:
            self.page_options = page
            view = self._view_of(self.SQUARE)
            for corner in ((200, 200), (400, 200), (400, 400), (200, 400)):
                for start, end in (((300, 300), corner), (corner, (300, 300))):
                    with self.subTest(page=page, start=start, end=end):
                        self.assertEqual(
                            self._drag_backout(view, start, end),
                            [_box(*start, *end)],
                        )

    def test_an_outline_can_follow_the_right_and_bottom_edges(self):
        for page in self.ORIENTATIONS:
            with self.subTest(page=page):
                self.page_options = page
                view = self._view_of(self.SQUARE)
                self._click(view, (400, 250), (400, 400), (250, 400), (400, 250))
                self.assertEqual(
                    [entry[2] for entry in self.created],
                    [[400.0, 250.0, 400.0, 400.0, 250.0, 400.0]],
                )

    def _snapping_view_of(self, parent):
        view = self._drawing_view([self._takeoff("7", parent)], increment=0.0)
        view._snap_to_grid_enabled = False
        view._snap_to_takeoffs_enabled = True
        self._start_tool(view, "backout")
        return view

    def test_backouts_may_touch_but_not_overlap(self):
        for page in self.ORIENTATIONS:
            self.page_options = page
            hole = self._takeoff("8", _box(280, 280, 320, 320), parent="7")
            view = self._view_of(self.SQUARE, hole)
            for start, end, fits in (
                ((240, 280), (280, 320), True),
                ((320, 290), (360, 310), True),
                ((360, 310), (320, 290), True),
                ((290, 280), (310, 240), True),
                ((290, 320), (340, 360), True),
                ((320, 320), (360, 360), True),
                ((280, 280), (240, 240), True),
                ((240, 280), (281, 320), False),
                ((280, 280), (320, 320), False),
                ((270, 270), (330, 330), False),
                ((319, 290), (360, 310), False),
            ):
                with self.subTest(page=page, start=start, end=end):
                    self.created.clear()
                    self._press_at(view, *start)
                    self._release_at(view, *end)
                    self.assertEqual(
                        [entry[2] for entry in self.created],
                        [_box(*start, *end)] if fits else [],
                    )
                    view._reset_place_session_state()

    def test_an_outline_may_follow_a_sloped_side_of_another_backout(self):
        first, second = (270.3, 262.7), (331.9, 347.1)
        slope = [
            tuple(a + (b - a) * part for a, b in zip(first, second, strict=True))
            for part in (0.31, 0.77)
        ]
        hole = self._takeoff("8", (*first, *second, 262.0, 351.3), parent="7")
        for page in self.ORIENTATIONS:
            self.page_options = page
            view = self._snapping_view_of(self.SQUARE)
            self._reload(view, [*view._current_takeoffs.values(), hole])
            for corners, fits in (
                ((*slope, (360, 270)), True),
                ((first, second, (360, 270)), True),
                ((*slope, (265, 340)), False),
            ):
                with self.subTest(page=page, corners=corners):
                    position = [value for corner in corners for value in corner]
                    self.assertIs(view._check_hole_overlap(position), not fits)

    def test_a_backout_on_the_same_place_as_another_one_is_refused(self):
        square = _box(280, 280, 320, 320)
        hole = self._takeoff("8", square, parent="7")
        view = self._view_of(self.SQUARE, hole)
        backwards = [
            value for index in (6, 4, 2, 0) for value in square[index : index + 2]
        ]
        for name, position in (
            ("same", square),
            ("other start", [*square[2:], *square[:2]]),
            ("backwards", backwards),
            ("extra corner", [*square[:2], 300.0, 280.0, *square[2:]]),
            ("rounded", [value + 1e-11 for value in square]),
            ("barely moved", [value + 1e-9 for value in square]),
        ):
            with self.subTest(name):
                self.assertTrue(view._check_hole_overlap(position))
                one = placement_mode.PlanOutline(position)
                other = placement_mode.PlanOutline(square)
                self.assertTrue(one.overlaps(other))
                self.assertTrue(other.overlaps(one))

    def test_a_side_that_is_level_except_for_rounding_hides_no_area(self):
        rounded = 300.00000000000006
        for low, high in ((300.0, rounded), (rounded, 300.0)):
            parent = (200, 200, 400, 200, 400, 400, 300, 400, 300, low, 200, high)
            for start, end in (((325, 300), (375, 350)), ((325, 250), (375, 300))):
                with self.subTest(low=low, start=start):
                    self.assertEqual(
                        self._drag_backout(self._view_of(parent), start, end),
                        [_box(*start, *end)],
                    )

    def test_every_point_of_a_parent_edge_can_be_used_in_an_outline(self):
        inner = (300, 295)
        for page in self.ORIENTATIONS:
            self.page_options = page
            for name, parent in self.UNEVEN_PARENTS.items():
                view = self._snapping_view_of(parent)
                corners = list(zip(parent[::2], parent[1::2], strict=True))
                for start, end in itertools.pairwise([*corners, corners[0]]):
                    for part in (0.13, 0.27, 0.36, 0.61, 0.74, 0.88):
                        with self.subTest(
                            page=page, parent=name, start=start, part=part
                        ):
                            point = [
                                a + (b - a) * part
                                for a, b in zip(start, end, strict=True)
                            ]
                            self.created.clear()
                            self._click(view, start, point, inner)
                            self.assertEqual(len(view._place_points), 3)
                            self.assertEqual(view._place_points[0], start)
                            self._click(view, start)
                            self.assertEqual(len(self.created), 1)
                            view._reset_place_session_state()

    def test_a_rectangle_ends_exactly_on_an_uneven_corner(self):
        left, top, right, bottom = 200.1, 200.3, 400.7, 400.9
        for page in self.ORIENTATIONS:
            self.page_options = page
            view = self._snapping_view_of(_box(left, top, right, bottom))
            for x, y in ((left, top), (right, top), (right, bottom), (left, bottom)):
                with self.subTest(page=page, x=x, y=y):
                    [outwards] = self._drag_backout(view, (300, 300), (x, y))
                    self.assertEqual(outwards[4:6], [x, y])
                    [inwards] = self._drag_backout(view, (x, y), (300, 300))
                    self.assertEqual(inwards[:2], [x, y])

    def test_the_closing_edge_of_a_parent_counts_as_edge(self):
        for parent, point in (
            ((400, 400, 200, 400, 200, 200, 400, 200), (400, 300)),
            ((200, 400, 200, 200, 400, 200, 400, 400), (300, 400)),
            (
                (400, 400, 200, 400, 200, 200, 300, 200, 300, 300, 400, 300),
                (400, 350),
            ),
        ):
            with self.subTest(point):
                view = self._view_of(parent)
                self._press_at(view, *point)
                self.assertEqual(view._place_points, [point])

    def test_an_outline_across_an_uneven_notch_is_not_closed(self):
        notched = (200, 200, 401, 202, 400, 301, 301, 302, 300, 400, 207, 400)
        for page in self.ORIENTATIONS:
            with self.subTest(page=page):
                self.page_options = page
                view = self._snapping_view_of(notched)
                self._click(view, (207, 400), (200, 200), (400, 301), (207, 400))
                self.assertEqual(len(view._place_points), 3)
                self.assertEqual(self.created, [])

    def test_a_hole_outside_that_only_touches_edges_is_refused(self):
        parent = (200.1, 200.3, 400.7, 202.1, 400.2, 300.6, 300.9, 296.3)
        parent = (*parent, 300.4, 400.1, 205.0, 400.1)
        view = self._snapping_view_of(parent)
        hole = [300.9, 296.3, 378.33890923577326, 378.70261160375776]
        hole += [350.54999999999995, 298.45000000000005]
        self.assertTrue(view._check_hole_overlap(hole))

    def test_a_hole_over_another_one_is_refused_when_corners_touch(self):
        other = (194.0, 223.111, 424.139, 194.6, 421.719, 419.9, 226.965, 384.3)
        view = self._view_of(
            _box(100, 100, 500, 500), self._takeoff("8", other, parent="7")
        )
        hole = [422.929, 307.25, 354.3784983270568, 332.032456192817]
        hole += [404.64252100905026, 291.61999216363625]
        self.assertTrue(view._check_hole_overlap(hole))

    def test_a_snap_point_is_the_stored_one(self):
        first = (203.7, 204.2, 402.1, 213.3, 381.9, 403.8, 207.4, 391.6)
        second = _box(350.3, 250.9, 450.1, 350.7)
        view = self._drawing_view(
            [self._takeoff("7", first), self._takeoff("8", second)], increment=0.0
        )
        view._snap_to_takeoffs_enabled = True

        def snapped(x, y):
            position = self._viewport_pos(view, (x, y))
            hit = view._placement_snap_from_scene(view.mapToScene(position))
            return hit[:2], hit[4]

        self.assertEqual(snapped(204, 204), ((203.7, 204.2), placement_mode.ENDPOINT))
        self.assertEqual(
            snapped(450, 300),
            ((450.1, (250.9 + 350.7) / 2), placement_mode.MIDPOINT),
        )
        self.assertEqual(
            snapped(450, 270)[0][0],
            450.1,
        )
        crossing_x = 402.1 - 20.2 * (250.9 - 213.3) / 190.5
        (x, y), kind = snapped(398, 251)
        self.assertEqual(kind, placement_mode.INTERSECTION)
        self.assertAlmostEqual(x, crossing_x, delta=1e-10)
        self.assertAlmostEqual(y, 250.9, delta=1e-10)

    def test_a_snap_point_without_its_stored_line_is_used_as_found(self):
        view = self._snapping_view_of(_box(200.1, 200.3, 400.7, 400.9))
        index = view._ensure_takeoff_snap_index()
        corner = index.query(200.0, 200.0, 10.0, True)
        crossing = (corner[0], corner[1], placement_mode.INTERSECTION, corner[3])
        for name, lines in (
            ("none", []),
            ("another line", [(200.1, 200.8, 400.7, 200.8)] * 4),
        ):
            for found in (corner, crossing):
                with self.subTest(name, kind=found[2]):
                    view._takeoff_snap_segments = lines
                    self.assertEqual(view._exact_takeoff_snap(*found), found)

    def test_two_lines_cross_where_both_run(self):
        cross = placement_mode._segment_line_crossing
        self.assertEqual(cross((0, 0, 10, 5), (2, 7, 6, -3)), (4.0, 2.0))
        self.assertIsNone(cross((0, 0, 10, 5), (0, 1, 10, 6)))

    def test_an_edge_over_a_narrow_notch_is_outside(self):
        slit = (200, 200, 400, 200, 400, 400, 360, 400, 362, 240, 356, 400, 200, 400)
        slit = placement_mode.PlanOutline([float(value) for value in slit])
        for hole, inside in (
            ((210, 300, 390, 310, 300, 390), False),
            ((210, 400, 390, 400, 300, 230), False),
            ((210, 210, 390, 210, 390, 235, 210, 235), True),
            ((210, 300, 350, 310, 300, 390), True),
        ):
            with self.subTest(hole):
                self.assertIs(placement_mode.PlanOutline(hole).is_inside(slit), inside)

    def test_neighbours_share_an_edge_without_overlapping(self):
        left = placement_mode.PlanOutline(_box(0, 0, 10, 10))
        repeated = placement_mode.PlanOutline([0, 0, 0, 0, 10, 0, 10, 10, 0, 10])
        for neighbour, overlaps in (
            (_box(10, 0, 20, 10), False),
            (_box(-10, 0, 0, 10), False),
            (_box(8, 4, 20, 6), True),
            (_box(-5, 4, 2, 6), True),
        ):
            other = placement_mode.PlanOutline(neighbour)
            for outline in (left, repeated):
                with self.subTest(other=neighbour, corners=len(outline._points)):
                    self.assertIs(outline.overlaps(other), overlaps)
                    self.assertIs(other.overlaps(outline), overlaps)
            self.assertFalse(repeated.is_inside(other))
            flat = placement_mode.PlanOutline([30, 0, 50, 0, 40, 0])
            self.assertFalse(flat.overlaps(other))

    def test_an_outline_without_area_overlaps_nothing(self):
        crossed = placement_mode.PlanOutline([210, 210, 250, 250, 250, 210, 210, 250])
        other = placement_mode.PlanOutline([227, 205, 233, 205, 233, 212, 227, 212])
        self.assertIs(crossed.overlaps(other), False)

    def test_an_outline_beyond_a_sloped_edge_is_not_closed(self):
        for name, parent in self.UNEVEN_PARENTS.items():
            corners = list(zip(parent[::2], parent[1::2], strict=True))
            for shift in (1e-3, 1e-6):
                with self.subTest(parent=name, shift=shift):
                    view = self._snapping_view_of(parent)
                    outline = [*corners[0], corners[1][0], corners[1][1] - shift]
                    self.assertTrue(view._check_hole_overlap([*outline, 300, 295]))

    def test_l_shaped_parents_accept_their_inner_edges_only(self):
        for page in self.ORIENTATIONS:
            self.page_options = page
            view = self._view_of(self.L_SHAPE)
            for start, end in (
                ((250, 250), (300, 300)),
                ((250, 250), (400, 300)),
                ((250, 250), (300, 400)),
                ((350, 300), (320, 250)),
                ((300, 350), (250, 320)),
            ):
                with self.subTest(page=page, start=start, end=end):
                    self.assertEqual(
                        self._drag_backout(view, start, end),
                        [_box(*start, *end)],
                    )
            with self.subTest(page=page, case="across the notch"):
                view._snap_increments = 0.0
                self._click(view, (250, 390), (300, 390), (390, 300), (390, 250))
                self.assertEqual(len(view._place_points), 4)
                self.created.clear()
                self._click(view, (250, 390))
                self.assertEqual(self.created, [])

    def test_points_outside_are_still_refused(self):
        for page in self.ORIENTATIONS:
            self.page_options = page
            view = self._view_of(self.SQUARE)
            for point in (
                *((401, 300), (300, 401), (199, 300), (300, 199)),
                *((401, 401), (199, 199), (401, 200), (420, 400)),
            ):
                with self.subTest(page=page, point=point):
                    self._press_at(view, *point)
                    self.assertEqual(view._place_points, [])
                    self._release_at(view, *point)
            self.assertEqual(self.created, [])
            self.assertEqual(
                self._drag_backout(view, (350, 350), (420, 420)),
                [_box(350, 350, 386, 386)],
            )

    def test_the_edge_tolerance_covers_rounding_only(self):
        view = self._view_of(self.SQUARE)
        for x, y, inside in (
            (400.0, 300.0, True),
            (400.0 + 1e-12, 300.0, True),
            (400.0 + 1e-6, 300.0, False),
            (300.0, 400.0 + 1e-6, False),
            (400.0, 400.0 + 1e-6, False),
        ):
            with self.subTest(x=x, y=y):
                self.assertIs(view.is_inside_parent(x, y), inside)

    def test_an_existing_hole_still_blocks_a_backout_at_the_edge(self):
        hole = self._takeoff("8", _box(340, 340, 380, 380), parent="7")
        view = self._view_of(self.SQUARE, hole)
        self.assertEqual(
            self._drag_backout(view, (390, 300), (400, 400)),
            [_box(390, 300, 400, 400)],
        )
        self.assertEqual(
            self._drag_backout(view, (320, 320), (400, 400)),
            [],
        )


class _DraftFixture(_DrawingFixture):
    """Gestures of every tool and a check for what a draft leaves behind."""

    EMPTY_DRAFT: ClassVar[dict] = {
        "_place_points": [],
        "_annotation_place_points": [],
        "_place_preview_items": [],
        "_place_area_rect_dragging": False,
        "_place_linear_dragging": False,
        "_annotation_place_dragging": False,
        "_annotation_area_rect_dragging": False,
        "_area_in_progress": False,
        "_backout_last_valid_ost": None,
    }
    START = (220, 220)
    END = (250, 260)
    TRIANGLE = ((220, 220), (260, 220), (260, 240))

    def _left_over(self, view):
        state = {name: getattr(view, name) for name in self.EMPTY_DRAFT}
        return {k: v for k, v in state.items() if v != self.EMPTY_DRAFT[k]}

    def _assert_clean(self, view):
        self.assertEqual(self._left_over(view), {})

    def _watch_reports(self, view):
        reports = []
        for name in self.CREATED:
            getattr(view, name).connect(
                lambda *_args: reports.append(
                    (self._left_over(view), view._takeoff_snap_index_dirty)
                )
            )
        return reports

    def _draw(self, view, gesture):
        if gesture == "click":
            self._click(view, self.START)
        elif gesture == "outline":
            for point in self.TRIANGLE:
                self._click(view, point)
                self.assertTrue(view._area_in_progress)
                self._move_to(view, 240, 250)
                self.assertTrue(view._place_preview_items)
            self._click(view, self.START)
        else:
            self._press_at(view, *self.START)
            self._move_to(view, *self.END)
            self.assertTrue(view._place_preview_items)
            self._release_at(view, *self.END)


class PlacedItemReportTests(_DraftFixture):
    """What each drawing tool reports, when, and what it refuses."""

    def test_a_backout_keeps_its_parent_selected(self):
        view = self._drawing_view([self._takeoff("7", self.SQUARE)])
        view.set_selected_uids({"7"})
        self._start_tool(view, "backout")
        self._press_at(view, *self.START)
        self.assertEqual(view._selected_uids, {"7"})
        self._move_to(view, *self.END)
        self._release_at(view, *self.END)
        self.assertEqual(len(self.created), 1)
        self.assertEqual(view._selected_uids, {"7"})

    def test_a_curved_line_on_an_area_is_no_hole(self):
        line = self._takeoff(
            "8", (300, 300, 380, 300, 340, 260), condition="line", parent="7"
        )
        view = self._backout_view(line)
        self._press_at(view, 340, 290)
        self.assertEqual(view._place_points, [(340.0, 290.0)])
        self._move_to(view, 345, 295)
        shown = view._uid_to_items["7"][0].path()
        self.assertTrue(shown.contains(QPointF(2 * 340, 2 * 270)))
        self.assertFalse(shown.contains(QPointF(2 * 342, 2 * 292)))
        self._release_at(view, 345, 295)
        self.assertEqual(
            [entry[2] for entry in self.created], [_box(340, 290, 345, 295)]
        )

    def test_every_tool_reports_one_item_and_is_already_clean(self):
        box = _box(220, 220, 250, 260)
        line = [220.0, 220.0, 250.0, 260.0]
        outline = [220.0, 220.0, 260.0, 220.0, 260.0, 240.0]
        point = [220.0, 220.0]
        for tool, gesture, expected in (
            ("area", "drag", ("takeoff_created", "area", box, "p1")),
            ("area", "outline", ("takeoff_created", "area", outline, "p1")),
            ("line", "drag", ("takeoff_created", "line", line, "p1")),
            ("count", "click", ("takeoff_created", "count", point, "p1")),
            ("attachment", "click", ("hole_created", "attachment", point, "p1", "7")),
            ("backout", "drag", ("hole_created", "area", box, "p1", "7")),
            ("backout", "outline", ("hole_created", "area", outline, "p1", "7")),
            ("rect", "drag", ("annotation_created", "rect", line, "p1")),
            ("line_note", "drag", ("annotation_created", "line", line, "p1")),
            ("ink", "drag", ("annotation_created", "ink", line, "p1")),
            ("polygon", "drag", ("annotation_created", "polygon", box, "p1")),
            ("cloud", "outline", ("annotation_created", "cloud", outline, "p1")),
        ):
            with self.subTest(tool=tool, gesture=gesture):
                view = self._tool_view(tool)
                reports = self._watch_reports(view)
                view._ensure_takeoff_snap_index()
                items = set(view._scene.items())
                self._draw(view, gesture)
                self.assertEqual(set(view._scene.items()), items)
                self.assertEqual(self.created, [expected])
                self.assertEqual(reports, [({}, expected[0] != "annotation_created")])
                self._assert_clean(view)

    def test_a_curved_line_gets_its_midpoint(self):
        view = self._drawing_view()
        view._current_conditions["line"].is_curved_segment = True
        self._start_tool(view, "line")
        reports = self._watch_reports(view)
        view._ensure_takeoff_snap_index()
        self._draw(view, "drag")
        position = [220.0, 220.0, 250.0, 260.0, 235.0, 240.0]
        self.assertEqual(self.created, [("takeoff_created", "line", position, "p1")])
        self.assertEqual(reports, [({}, True)])

    def test_without_a_page_takeoffs_report_no_page_and_annotations_are_dropped(self):
        for tool, gesture, curved in (
            ("area", "drag", False),
            ("area", "outline", False),
            ("line", "drag", False),
            ("line", "drag", True),
            ("count", "click", False),
            ("attachment", "click", False),
            ("backout", "drag", False),
            ("backout", "outline", False),
        ):
            with self.subTest(tool=tool, gesture=gesture, curved=curved):
                view = self._tool_view(tool)
                view._current_conditions["line"].is_curved_segment = curved
                view._current_bid_page_uid = None
                self._draw(view, gesture)
                self.assertEqual([entry[3] for entry in self.created], [""])
        view = self._tool_view("line_note")
        self._press_at(view, *self.START)
        view._current_bid_page_uid = None
        self._release_at(view, *self.END)
        self.assertEqual(self.created, [])
        self._assert_clean(view)

    SIZED_TOOLS = ("area", "backout", "line", "rect", "line_note", "ink", "polygon")
    BOX_TOOLS = ("area", "backout", "rect", "polygon")

    def _drag_pixels(self, tool, increment, dx, dy):
        view = self._tool_view(tool, increment=increment)
        view._snap_to_grid_enabled = False
        start = self._viewport_pos(view, (300, 300))
        end = start + QtCore.QPoint(dx, dy)
        self._press(view, start)
        self._move(view, end)
        if tool == "backout":
            view.update_place_preview(view.mapToScene(end))
        previewed = view._backout_last_valid_ost is not None
        self._release(view, end)
        self.assertEqual(previewed, tool == "backout" and bool(self.created))
        return len(self.created)

    def test_a_drag_below_the_increment_creates_nothing(self):
        for tool in self.SIZED_TOOLS:
            for increment, pixels, created in (
                (0.0, 0, 0),
                (0.0, 1, 1),
                (1.0, 1, 0),
                (1.0, 2, 1),
                (20.0, 28, 0),
                (20.0, 40, 1),
            ):
                with self.subTest(tool=tool, increment=increment, pixels=pixels):
                    self.assertEqual(
                        self._drag_pixels(tool, increment, pixels, pixels), created
                    )

    def test_a_flat_drag_creates_no_shape(self):
        for tool in self.BOX_TOOLS:
            for dx, dy in ((60, 1), (1, 60), (-60, 1), (1, -60)):
                with self.subTest(tool=tool, dx=dx, dy=dy):
                    self.assertEqual(self._drag_pixels(tool, 1.0, dx, dy), 0)

    def test_a_backout_is_created_at_the_release_point(self):
        view = self._backout_view()
        self._press_at(view, 220, 220)
        self._move_to(view, 240, 240)
        self._release_at(view, 260, 250)
        self.assertEqual(self.created[0][2], _box(220, 220, 260, 250))

    def test_an_outline_closes_within_twelve_pixels_of_its_first_point(self):
        for tool in ("area", "polygon"):
            for dx, dy, created in (
                (12, 0, 1),
                (0, 12, 1),
                (0, 0, 1),
                (13, 0, 0),
                (0, 13, 0),
                (-13, 0, 0),
                (0, -13, 0),
                (30, -30, 0),
            ):
                with self.subTest(tool=tool, dx=dx, dy=dy):
                    view = self._drawing_view()
                    view._snap_to_grid_enabled = False
                    self._start_tool(view, tool)
                    self._click(view, (350, 340), (280, 340), (280, 250))
                    first = self._viewport_pos(view, (350, 340))
                    self._press(view, first + QtCore.QPoint(dx, dy))
                    self.assertEqual(len(self.created), created)

    def test_two_points_never_close_an_outline(self):
        for tool in ("area", "polygon"):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                self._click(view, (220, 220), (223, 220))
                self.assertEqual(self._draft(view), [(220.0, 220.0), (223.0, 220.0)])
                self.assertEqual(self.created, [])

    def test_a_corner_that_crosses_the_outline_is_not_added(self):
        corners = [(220.0, 220.0), (260.0, 220.0), (260.0, 260.0)]
        for tool in ("area", "polygon", "cloud"):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                with patch.object(QtCore.QTimer, "singleShot") as timer:
                    self._click(view, *corners, (240, 200))
                self.assertEqual(self._draft(view), corners)
                for call in timer.call_args_list:
                    call.args[1]()
                self._click(view, (220, 260))
                self.assertEqual(self._draft(view), [*corners, (220.0, 260.0)])

    def test_the_first_press_clears_the_selection(self):
        for tool in (
            *("area", "line", "count", "attachment"),
            *("rect", "ink", "polygon", "hotlink"),
        ):
            with self.subTest(tool):
                view = self._tool_view(tool)
                view.set_selected_uids({"7"})
                self._press_at(view, *self.START)
                self.assertEqual(view.get_selected_uids(), [])

    def test_a_condition_lost_while_drawing_creates_nothing(self):
        def remove(view, uid):
            view._current_conditions = {
                key: condition
                for key, condition in view._current_conditions.items()
                if key != uid
            }

        def hide(view, uid):
            view._current_conditions[uid].layer_visible = False

        for lose in (remove, hide):
            for tool in ("area", "line", "count"):
                with self.subTest(lose=lose.__name__, tool=tool):
                    view = self._drawing_view()
                    self._start_tool(view, tool)
                    if tool != "count":
                        self._press_at(view, *self.START)
                    lose(view, tool)
                    if tool == "count":
                        self._press_at(view, *self.START)
                    self._release_at(view, *self.END)
                    self.assertEqual(self.created, [])

    def test_a_release_belongs_only_to_the_tool_that_is_dragging(self):
        event = _ClickEvent(300, 300)
        for tool, area, line in (
            ("count", False, False),
            ("area", True, False),
            ("line", False, True),
        ):
            for pressed in (False, True):
                with self.subTest(tool=tool, pressed=pressed):
                    view = self._drawing_view()
                    self._start_tool(view, tool)
                    if pressed:
                        self._press_at(view, *self.START)
                    self.assertIs(
                        view.handle_place_release_area(event), area and pressed
                    )
                    self.assertIs(
                        view.handle_place_release_linear(event), line and pressed
                    )

    def test_a_release_without_a_first_point_is_left_to_others(self):
        for tool in ("rect", "ink", "polygon", "cloud"):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                event = _ClickEvent(300, 300)
                self.assertFalse(view.handle_annotation_place_release(event))
                self.assertFalse(event.accepted)

    def test_an_outline_is_announced_once_at_its_start_and_end(self):
        for tool in ("area", "backout", "polygon"):
            with self.subTest(tool):
                view = self._tool_view(tool)
                states = []
                view.area_placement_in_progress.connect(
                    lambda running, view=view, states=states: states.append(
                        (running, view._area_in_progress)
                    )
                )
                self._draw(view, "outline")
                self.assertEqual(states, [(True, True), (False, False)])

    def test_a_click_shows_the_outline_without_a_mouse_move(self):
        for tool in ("area", "polygon"):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                shown = []
                for point in ((220, 220), (260, 220)):
                    self._click(view, point)
                    shown.append([point[:2] for point in _handles(view)])
                self.assertEqual(shown[0], [(440, 440)] * (3 if tool == "area" else 2))
                self.assertIn((520, 440), shown[1])


class PlaceSessionTests(_DraftFixture):
    """Entering, changing and leaving a drawing tool."""

    def test_leaving_the_tool_resets_it_and_reports_once(self):
        view = self._drawing_view()
        view.activate_place_for_condition("area", ["area", "labelled"])
        self.assertEqual(view._place_all_condition_uids, ["labelled"])
        self._click(view, self.START)
        self._move_to(view, *self.END)
        reports = []
        view.place_exited.connect(
            lambda: reports.append((view.cursor_mode, self._left_over(view)))
        )
        for _ in range(2):
            view.cancel_place_mode()
            self.assertEqual(reports, [("select", {})])
        self._assert_clean(view)
        self.assertIsNone(view.place_condition_uid)
        self.assertEqual(view._place_all_condition_uids, [])

    def test_only_visible_drawable_conditions_can_be_placed(self):
        view = self._drawing_view()
        view._current_conditions["labelled"].layer_visible = False
        view._current_conditions["other"] = Condition("other", condition_type=99)
        for uid in ("labelled", "other", "missing"):
            with self.subTest(uid):
                self.assertFalse(view.enter_place_mode_for_condition(uid))
                self.assertIsNone(view.place_condition_uid)
        for uid in ("area", "line", "count", "attachment"):
            with self.subTest(uid):
                self.assertTrue(view.enter_place_mode_for_condition(uid))
                self.assertEqual(view.place_condition_uid, uid)

    def test_the_tool_takes_the_condition_of_the_selected_takeoff(self):
        view = self._drawing_view([self._takeoff("7", self.SQUARE)])
        for selected, entered in ((set(), False), ({"gone"}, False), ({"7"}, True)):
            with self.subTest(selected=selected):
                view._selected_uids = selected
                self.assertIs(view.enter_place_mode(), entered)
                self.assertEqual(view.place_condition_uid, "area" if entered else None)

    def test_changing_the_condition_ends_the_backout_and_its_draft(self):
        view = self._backout_view()
        self._press_at(view, *self.START)
        self._move_to(view, *self.END)
        self.assertEqual(view._backout_last_valid_ost, (250.0, 260.0))
        self._start_tool(view, "labelled")
        self._assert_clean(view)
        self.assertFalse(view.backout_mode_active)

    def test_a_refused_condition_keeps_the_running_outline(self):
        view = self._drawing_view()
        self._start_tool(view, "area")
        self._click(view, self.START)
        self.assertFalse(view.activate_place_for_condition("missing"))
        self.assertTrue(view._area_in_progress)
        self.assertEqual(view._place_points, [(220.0, 220.0)])

    def test_starting_the_same_tool_again_drops_the_draft_only(self):
        for tool in ("backout", "line"):
            with self.subTest(tool):
                view = self._tool_view(tool)
                self._press_at(view, *self.START)
                self._move_to(view, *self.END)
                self.assertNotEqual(self._left_over(view), {})
                condition = "area" if tool == "backout" else tool
                self.assertTrue(view.enter_place_mode_for_condition(condition))
                self._assert_clean(view)
                self.assertIs(view.backout_mode_active, tool == "backout")
                self._release_at(view, *self.END)
                self.assertEqual(self.created, [])

    def test_another_annotation_tool_or_escape_ends_the_draft(self):
        for tool in ("rect", "ink", "polygon"):
            for leave in ("other tool", "escape"):
                with self.subTest(tool=tool, leave=leave):
                    view = self._drawing_view()
                    self._start_tool(view, tool)
                    self._press_at(view, *self.START)
                    self._move_to(view, *self.END)
                    self.assertNotEqual(self._left_over(view), {})
                    if leave == "escape":
                        self._key(view, Qt.Key.Key_Escape)
                    else:
                        self._start_tool(view, "oval")
                    self._assert_clean(view)
                    self._release_at(view, *self.END)
                    self.assertEqual(self.created, [])

    def test_leaving_an_annotation_outline_unlocks_the_window(self):
        for leave in ("other tool", "escape"):
            with self.subTest(leave):
                view = self._drawing_view()
                self._start_tool(view, "polygon")
                self._click(view, self.START)
                states = []
                view.area_placement_in_progress.connect(states.append)
                if leave == "escape":
                    self._key(view, Qt.Key.Key_Escape)
                else:
                    self._start_tool(view, "rect")
                self.assertEqual(states, [False])

    def test_a_refused_corner_flashes_and_ignores_clicks_until_it_ends(self):
        view = self._drawing_view()
        self._start_tool(view, "area")
        corners = [(220.0, 220.0), (260.0, 220.0), (260.0, 260.0)]
        self._click(view, *corners)
        self._move_to(view, 240, 200)
        restore = []
        with patch.object(
            QtCore.QTimer, "singleShot", lambda _delay, call: restore.append(call)
        ):
            self._click(view, (240, 200))
        self.assertTrue(view._place_flashing)
        self._click(view, (220, 260))
        self.assertEqual(view._place_points, corners)
        restore[0]()
        self._click(view, (220, 260))
        self.assertEqual(view._place_points, [*corners, (220.0, 260.0)])


class BackoutHostTests(_DrawingFixture):
    """Where a backout or an attachment may lie."""

    HOLE: ClassVar[list[float]] = _box(300, 220, 340, 260)
    TRIANGLE = (300, 320, 380, 320, 300, 380)

    def _sized_attachment(self, view):
        condition = view._current_conditions["attachment"]
        condition.width = condition.depth = 4.0

    def _crowded_view(self):
        view = self._backout_view(
            self._takeoff("1", (220, 380), condition="attachment", parent="7"),
            self._takeoff("2", _box(210, 300, 230, 320), condition="gone", parent="7"),
            self._takeoff("8", self.HOLE, parent="7"),
            self._takeoff("9", self.TRIANGLE, parent="7"),
            self._takeoff("10", _box(240, 220, 260, 240), parent="other"),
        )
        self._sized_attachment(view)
        return view

    def test_a_backout_starts_only_in_free_parent_area(self):
        for point, started in (
            ((320, 240), False),
            ((240, 320), True),
            ((310, 330), False),
            ((370, 370), True),
            ((250, 230), True),
            ((190, 240), False),
            ((240, 190), False),
            ((410, 240), False),
        ):
            with self.subTest(point):
                view = self._crowded_view()
                self._press_at(view, *point)
                self.assertEqual(self._draft(view), [point] if started else [])
                self._release_at(view, *point)
                self.assertEqual(self.created, [])

    def test_a_backout_may_not_cover_its_siblings_or_leave_the_parent(self):
        view = self._crowded_view()
        for box, options, overlaps in (
            ((240, 220, 260, 240), {}, False),
            ((310, 230, 320, 240), {}, True),
            ((280, 200, 310, 230), {}, True),
            ((310, 330, 320, 340), {}, True),
            ((370, 370, 390, 390), {}, False),
            ((210, 370, 230, 390), {}, True),
            ((230, 370, 250, 390), {}, False),
            ((380, 220, 420, 240), {}, True),
            ((310, 230, 320, 240), {"exclude_uid": "8"}, False),
            ((310, 330, 320, 340), {"exclude_uid": "8"}, True),
            ((310, 230, 320, 240), {"parent_uid": "8"}, False),
            ((240, 220, 260, 240), {"parent_uid": "8"}, True),
            ((240, 220, 260, 240), {"parent_uid": "missing"}, True),
        ):
            with self.subTest(box=box, **options):
                self.assertIs(view._check_hole_overlap(_box(*box), **options), overlaps)

    def test_a_line_inside_the_parent_is_not_a_hole(self):
        view = self._backout_view(
            self._takeoff(
                "8", (300, 220, 340, 220, 320, 260), condition="line", parent="7"
            )
        )
        self.assertIs(view._check_hole_overlap(_box(315, 225, 325, 235)), False)

    def test_no_backout_means_no_hole_rules(self):
        view = self._drawing_view([self._takeoff("7", self.SQUARE)])
        self.assertIs(view._check_hole_overlap(_box(0, 0, 9, 9)), False)
        self.assertIs(view._point_in_sibling_hole(300, 300), False)

    def test_a_triangular_parent_holds_a_backout(self):
        view = self._drawing_view([self._takeoff("7", (200, 200, 400, 200, 200, 400))])
        self._start_tool(view, "backout")
        self.assertIs(view._check_hole_overlap(_box(220, 220, 260, 260)), False)
        self.assertIs(view._check_hole_overlap(_box(320, 320, 360, 360)), True)
        self._press_at(view, 220, 220)
        self._move_to(view, 260, 260)
        path = view._uid_to_items["7"][0].path()
        self.assertTrue(path.contains(QPointF(420, 420)))
        self.assertFalse(path.contains(QPointF(480, 480)))
        self.assertFalse(path.contains(QPointF(700, 700)))

    def test_a_drag_over_a_sibling_keeps_the_last_valid_rectangle(self):
        view = self._crowded_view()
        self._press_at(view, 270, 230)
        self._move_to(view, 290, 250)
        self._move_to(view, 330, 250)
        self.assertEqual(view._backout_last_valid_ost, (290.0, 250.0))
        self.assertEqual(
            [_bounds(item.path()) for item in _shown_paths(view)],
            [[540.0, 460.0, 580.0, 500.0]],
        )
        self._release_at(view, 330, 250)
        self.assertEqual(
            self.created,
            [("hole_created", "area", _box(270, 230, 290, 250), "p1", "7")],
        )

    def test_a_drag_back_to_its_start_creates_nothing(self):
        for increment, end in (
            (1.0, (220, 220)),
            (10.0, (224, 224)),
            (0.0, (220, 220)),
        ):
            with self.subTest(increment=increment):
                view = self._backout_view(increment=increment)
                view._snap_to_grid_enabled = end == (220, 220)
                self._press_at(view, 220, 220)
                self._move_to(view, 260, 260)
                self._move_to(view, *end)
                self.assertIsNone(view._backout_last_valid_ost)
                self._release_at(view, *end)
                self.assertEqual(self.created, [])
                self.assertEqual(view._place_points, [(220.0, 220.0)])
                self.assertTrue(view._area_in_progress)

    def test_a_release_at_the_start_creates_nothing_without_a_last_move(self):
        view = self._backout_view()
        self._press_at(view, 220, 220)
        self._move_to(view, 260, 260)
        self._release_at(view, 220, 220)
        self.assertEqual(self.created, [])

    def test_a_drag_back_in_one_direction_keeps_the_last_rectangle(self):
        for end in ((220, 250), (250, 220)):
            with self.subTest(end):
                view = self._backout_view()
                self._press_at(view, 220, 220)
                self._move_to(view, 260, 260)
                self._release_at(view, *end)
                self.assertEqual(self.created[0][2], _box(220, 220, 260, 260))

    def test_a_misplaced_attachment_blocks_only_backouts_over_it(self):
        hole = self._takeoff("8", _box(300, 220, 340, 260), parent="7")
        for name, place, free, taken in (
            ("in a hole", (300, 240), (240, 220, 260, 240), (285, 230, 299, 250)),
            ("over the edge", (201, 300), (240, 220, 260, 240), (202, 290, 220, 310)),
            ("damaged", (), (240, 220, 260, 240), None),
        ):
            stamp = self._takeoff("9", place, condition="attachment", parent="7")
            view = self._backout_view(hole, stamp)
            self._sized_attachment(view)
            with self.subTest(name):
                self.assertFalse(view._check_hole_overlap(_box(*free)))
                self._drag_between(view, free[:2], free[2:])
                self.assertEqual(len(self.created), 1)
                if taken:
                    self.assertTrue(view._check_hole_overlap(_box(*taken)))

    def test_damaged_children_do_not_hide_the_backouts_after_them(self):
        view = self._backout_view(
            self._takeoff("1", (), parent="7"),
            self._takeoff("2", (300, 220, 340, 260), parent="7"),
            self._takeoff("3", (250, 230), condition="count", parent="7"),
            self._takeoff("8", self.HOLE, parent="7"),
        )
        self.assertFalse(view._check_hole_overlap(_box(240, 220, 260, 240)))
        self.assertTrue(view._check_hole_overlap(_box(310, 230, 320, 240)))
        self.assertFalse(view._point_in_sibling_hole(250, 230))
        self.assertTrue(view._point_in_sibling_hole(320, 240))
        inside_hole = QPointF(640.0, 480.0)
        self._press_at(view, 220, 280)
        self._move_to(view, 240, 300)
        area = view._uid_to_items["7"][0].path()
        self.assertTrue(area.contains(QPointF(700.0, 700.0)))
        self.assertFalse(area.contains(inside_hole))

    def test_an_area_without_an_outline_takes_no_children(self):
        for damaged in ((), (200, 200, 400, 400)):
            view = self._drawing_view(
                [
                    self._takeoff("5", damaged),
                    self._takeoff("7", self.SQUARE),
                    self._takeoff(
                        "8",
                        (240, 210, 280, 210, 260, 250),
                        condition="line",
                        parent="7",
                    ),
                ]
            )
            self._sized_attachment(view)
            box = _box(300, 300, 320, 320)
            with self.subTest(damaged=damaged):
                self.assertTrue(view._check_hole_overlap(box, parent_uid="5"))
                self._start_tool(view, "attachment")
                self._click(view, (260, 220))
                self.assertEqual([entry[4] for entry in self.created], ["7"])
                stamp = self._takeoff("20", (260, 220), condition="attachment")
                hole = self._takeoff("21", box)
                self.assertEqual(
                    view.resolve_pasted_child_parents(
                        [stamp, hole],
                        [stamp.position, hole.position],
                        view._current_conditions,
                    ),
                    ([("7", True), ("7", True)], True),
                )

    def test_a_turned_attachment_blocks_the_place_it_covers(self):
        stamp = self._takeoff("9", (300, 300), condition="attachment", parent="7")
        beside, below = _box(304, 299, 310, 301), _box(299, 304, 301, 310)
        for rotation, blocked, free in (
            (0.0, beside, below),
            (math.pi / 2.0, below, beside),
        ):
            with self.subTest(rotation):
                stamp.rotation = rotation
                view = self._backout_view(stamp)
                condition = view._current_conditions["attachment"]
                condition.shape = shapes.RECTANGLE
                condition.width, condition.depth = 12.0, 2.0
                self.assertTrue(view._check_hole_overlap(blocked))
                self.assertFalse(view._check_hole_overlap(free))

    def test_an_area_on_a_hidden_layer_takes_no_attachment(self):
        shown = self._takeoff("6", _box(200, 200, 300, 400), condition="labelled")
        view = self._drawing_view([self._takeoff("7", self.SQUARE), shown])
        self._sized_attachment(view)
        view._current_conditions["area"].layer_visible = False
        self._start_tool(view, "attachment")
        self._click(view, (350, 300))
        self.assertEqual(self.created, [])
        self._click(view, (250, 300))
        self.assertEqual([entry[4] for entry in self.created], ["6"])

    def test_an_outline_around_a_sibling_is_refused(self):
        view = self._crowded_view()
        corners = [(280, 210), (380, 210), (380, 280), (280, 280)]
        self._click(view, *corners, corners[0])
        self.assertEqual(self.created, [])
        self.assertEqual(view._place_points, corners)

    def test_the_preview_cuts_the_new_and_existing_holes_from_the_parent(self):
        for outline in (False, True):
            with self.subTest(outline=outline):
                view = self._crowded_view()
                before = _path_points(view._uid_to_items["7"][0].path())
                if outline:
                    self._click(view, (220, 240), (260, 240))
                else:
                    self._press_at(view, 220, 240)
                self._move_to(view, 260, 280)
                path = view._uid_to_items["7"][0].path()
                for point, filled in (
                    ((250, 250), False),
                    ((250, 230), True),
                    ((320, 240), False),
                    ((310, 330), False),
                    ((370, 370), True),
                ):
                    self.assertIs(path.contains(QPointF(*point) * 2), filled, point)
                view.cancel_place_mode()
                after = _path_points(view._uid_to_items["7"][0].path())
                self.assertEqual(after, before)

    def test_an_attachment_needs_free_room_in_a_visible_area(self):
        parent = self._takeoff("7", self.SQUARE)
        view = self._drawing_view(
            [
                self._takeoff("1", (420, 200, 520, 200, 420, 400), condition="line"),
                self._takeoff("2", self.SQUARE, condition="gone"),
                self._takeoff("8", self.HOLE, parent="7"),
                self._takeoff("3", (210, 210), condition="attachment", parent="7"),
                self._takeoff("4", _box(230, 230, 250, 250), condition="x", parent="7"),
                parent,
                self._takeoff("9", (420, 200, 520, 200, 420, 400)),
            ]
        )
        self._sized_attachment(view)
        self._start_tool(view, "attachment")
        for point, host in (
            ((240, 320), "7"),
            ((210, 210), "7"),
            ((240, 240), "7"),
            ((320, 240), None),
            ((299, 240), None),
            ((201, 240), None),
            ((430, 220), "9"),
            ((510, 380), None),
        ):
            with self.subTest(point):
                self.created.clear()
                self._click(view, point)
                expected = [("hole_created", "attachment", [*point], "p1", host)]
                self.assertEqual(self.created, expected if host else [])


class PastedBackoutTests(_DrawingFixture):
    """The children of a pasted area find their new parent."""

    def setUp(self):
        self.placed = []

    def _square(self, uid, x, y, size=20.0, *, parent="old", **options):
        box = _box(x, y, x + size, y + size)
        return self._child(uid, box, parent=parent, **options)

    def _child(self, uid, position, *, condition="area", parent="old", **options):
        child = self._takeoff(uid, position, condition=condition, parent=parent)
        return dataclasses.replace(child, **options)

    def _host_view(self, *others):
        view = self._drawing_view([*others, self._takeoff("7", self.SQUARE)])
        condition = view._current_conditions["attachment"]
        condition.width = condition.depth = 4.0
        view.paste_backouts_placed.connect(lambda *args: self.placed.append(args))
        return view

    def _paste(self, view, *children, extras=None):
        self.assertTrue(
            view.begin_paste_backout(
                list(children), extras or {}, "b9", conditions=view._current_conditions
            )
        )

    def _parents(self, view, *children):
        view._paste_backout_sources = []
        self._paste(view, *children)
        found, valid = view._paste_backout_validate_all(
            [list(child.position) for child in children]
        )
        self.assertIs(valid, all(accepted for _, accepted in found))
        self.assertEqual([bool(uid) for uid, _ in found], [ok for _, ok in found])
        return [uid for uid, _ in found]

    def _lines(self, view):
        return [
            (
                _bounds(item.path()),
                item.pen().color().name(),
                item.pen().style(),
                item.pen().widthF(),
                item.zValue(),
            )
            for item in view._paste_backout_preview_items
        ]

    def test_a_mouse_move_builds_every_outline_once(self):
        siblings = [
            self._takeoff(str(100 + index), _box(x, 210, x + 5, 215), parent="7")
            for index, x in enumerate(range(210, 390, 10))
        ]
        view = self._host_view(*siblings)
        children = [
            self._square(str(20 + index), index * 10, 0, size=5.0)
            for index in range(12)
        ]
        self._paste(view, *children)
        built = []

        class CountedOutline(placement_mode.PlanOutline):
            def __init__(self, coordinates):
                built.append(tuple(coordinates))
                super().__init__(coordinates)

        with patch.object(placement_mode, "PlanOutline", CountedOutline):
            self._move_to(view, 300, 300)
        self.assertEqual(len(built), len(set(built)))
        self.assertEqual(len(built), 1 + len(siblings) + len(children))
        self.assertEqual({line[1] for line in self._lines(view)}, {"#1ea046"})

    def test_a_changed_host_counts_from_the_next_mouse_move(self):
        view = self._host_view()
        self._paste(view, self._square("20", 0, 0))
        colors = []
        for blocked in (False, True, False):
            view._current_takeoffs.pop("8", None)
            if blocked:
                view._current_takeoffs["8"] = self._takeoff(
                    "8", _box(290, 290, 310, 310), parent="7"
                )
            self._move_to(view, 300, 300)
            colors.append(self._lines(view)[0][1])
        self.assertEqual(colors, ["#1ea046", "#c80000", "#1ea046"])

    def test_the_preview_shows_which_children_fit_and_the_click_places_them(self):
        view = self._host_view()
        count = len(view._scene.items())
        left = self._square("20", 0, 0)
        right = self._square("21", 40, 0, is_negative=True, rotation=0.25, curve=2)
        self._paste(view, left, right, extras={"20": {"k": [1]}})
        style = (Qt.PenStyle.DashLine, 2.0, 15.0)
        self._move_to(view, 300, 300)
        self.assertEqual(
            self._lines(view),
            [
                ([540.0, 580.0, 580.0, 620.0], "#1ea046", *style),
                ([620.0, 580.0, 660.0, 620.0], "#1ea046", *style),
            ],
        )
        self.assertEqual(len(view._scene.items()), count + 2)
        self._move_to(view, 390, 300)
        colors = [line[1] for line in self._lines(view)]
        self.assertEqual(colors, ["#1ea046", "#c80000"])
        self._press_at(view, 390, 300)
        self.assertEqual(self.placed, [])
        self.assertEqual(len(self._lines(view)), 2)
        self._press_at(view, 300, 300)
        placed = {
            "condition_uid": "area",
            "parent_is_internal": False,
            "page_uid": "p1",
            "parent_uid": "7",
        }
        self.assertEqual(
            self.placed,
            [
                (
                    [
                        {
                            **placed,
                            "source_uid": "20",
                            "curve": left.curve,
                            "position": _box(270, 290, 290, 310),
                            "rotation": 0.0,
                            "is_negative": False,
                            "extras": {"k": [1]},
                        },
                        {
                            **placed,
                            "source_uid": "21",
                            "curve": 2,
                            "position": _box(310, 290, 330, 310),
                            "rotation": 0.25,
                            "is_negative": True,
                            "extras": {},
                        },
                    ],
                    "b9",
                )
            ],
        )
        self.assertEqual(len(view._scene.items()), count)
        self.assertFalse(view._paste_backout_active)

    def test_a_damaged_outline_finds_no_parent(self):
        view = self._host_view()
        outline = [220.0, 220.0, 240.0, 220.0, 240.0, 240.0, 9.0]
        self._paste(view, self._child("20", outline))
        self.assertEqual(
            view._paste_backout_validate_all([outline]), ([("", False)], False)
        )

    def test_many_backouts_compare_only_the_edges_of_those_that_can_meet(self):
        separate = [
            self._square(
                str(100 + index), 205 + index % 10 * 19, 205 + index // 10 * 19, 8
            )
            for index in range(100)
        ]
        touching = self._square("300", 213, 205, 5)
        overlapping = self._square("301", 212, 224, 5)
        compared = []
        middles = placement_mode.PlanOutline._edge_middles_between

        def bounds(outline):
            rect = outline.path.boundingRect()
            return rect.left(), rect.top(), rect.right(), rect.bottom()

        def record(outline, other):
            compared.append((bounds(outline), bounds(other)))
            return middles(outline, other)

        view = self._host_view()
        with patch.object(placement_mode.PlanOutline, "_edge_middles_between", record):
            found = self._parents(view, *separate, touching, overlapping)
        self.assertEqual(found, ["7"] * 101 + [""])
        self.assertTrue(compared)
        for first, second in compared:
            self.assertLess(max(first[0], second[0]), min(first[2], second[2]))
            self.assertLess(max(first[1], second[1]), min(first[3], second[3]))

    def test_without_a_page_the_children_report_no_page(self):
        view = self._host_view()
        self._paste(
            view, self._square("20", 0, 0), self._square("21", 2, 2, 4, parent="20")
        )
        view._current_bid_page_uid = None
        self._press_at(view, 300, 300)
        self.assertEqual(
            [
                (child["page_uid"], child["parent_uid"], child["parent_is_internal"])
                for child in self.placed[0][0]
            ],
            [("", "7", False), ("", "20", True)],
        )

    def test_each_child_finds_the_area_that_can_hold_it(self):
        hole = self._takeoff("8", _box(300, 220, 340, 260), parent="7")
        view = self._host_view(
            self._takeoff("1", (200, 200, 400, 200, 400, 400), condition="line"),
            self._takeoff("2", self.SQUARE, condition="gone"),
            hole,
            self._takeoff("3", (220, 380), condition="attachment", parent="7"),
            self._takeoff("4", _box(210, 300, 230, 320), condition="gone", parent="7"),
        )
        nested = {"parent": "a"}
        stamp = {"condition": "attachment"}
        for label, children, parents in (
            ("inside", [self._square("a", 240, 220)], ["7"]),
            ("in a hole", [self._square("a", 310, 230)], [""]),
            ("over the edge", [self._square("a", 390, 220)], [""]),
            ("over an attachment", [self._square("a", 210, 370)], [""]),
            ("stamp", [self._child("a", (240, 220), **stamp)], ["7"]),
            ("stamp in a hole", [self._child("a", (320, 240), **stamp)], [""]),
            ("stamp over the edge", [self._child("a", (201, 240), **stamp)], [""]),
            ("stamp by a stamp", [self._child("a", (221, 380), **stamp)], ["7"]),
            ("stamp by a lost child", [self._child("a", (220, 310), **stamp)], ["7"]),
            (
                "holes apart",
                [self._square("a", 240, 220), self._square("b", 270, 220)],
                ["7", "7"],
            ),
            (
                "holes overlap",
                [self._square("a", 240, 220), self._square("b", 250, 230)],
                ["7", ""],
            ),
            (
                "holes side by side",
                [self._square("a", 240, 220), self._square("b", 260, 220)],
                ["7", "7"],
            ),
            (
                "holes on one place",
                [self._square("a", 240, 220), self._square("b", 240, 220)],
                ["7", ""],
            ),
            ("beside a hole", [self._square("a", 280, 230)], ["7"]),
            ("on a hole", [self._square("a", 300, 220, 40)], [""]),
            (
                "stamp beside a new hole",
                [self._square("a", 240, 220), self._child("b", (262, 230), **stamp)],
                ["7", ""],
            ),
            (
                "new hole beside a stamp",
                [self._child("b", (262, 230), **stamp), self._square("a", 240, 220)],
                ["7", ""],
            ),
            (
                "stamp in a new hole",
                [self._square("a", 240, 220), self._child("b", (250, 230), **stamp)],
                ["7", ""],
            ),
            (
                "new hole over a stamp",
                [self._child("a", (250, 230), **stamp), self._square("b", 240, 220)],
                ["7", ""],
            ),
            (
                "stamps overlap",
                [
                    self._child("a", (250, 230), **stamp),
                    self._child("b", (251, 230), **stamp),
                ],
                ["7", "7"],
            ),
            (
                "nested",
                [
                    self._square("a", 220, 280, 60),
                    self._square("b", 230, 290, 10, **nested),
                    self._square("c", 250, 290, 10, **nested),
                ],
                ["7", "a", "a"],
            ),
            (
                "nested side by side",
                [
                    self._square("a", 220, 280, 60),
                    self._square("b", 230, 290, 10, **nested),
                    self._square("c", 240, 290, 10, **nested),
                ],
                ["7", "a", "a"],
            ),
            (
                "nested on one place",
                [
                    self._square("a", 220, 280, 60),
                    self._square("b", 230, 290, 10, **nested),
                    self._square("c", 230, 290, 10, **nested),
                ],
                ["7", "a", ""],
            ),
            (
                "nested outside",
                [
                    self._square("a", 220, 280, 40),
                    self._square("b", 250, 310, **nested),
                ],
                ["7", ""],
            ),
            (
                "nested overlap",
                [
                    self._square("a", 220, 280, 60),
                    self._square("b", 230, 290, **nested),
                    self._square("c", 240, 300, **nested),
                ],
                ["7", "a", ""],
            ),
            (
                "nested stamp",
                [
                    self._square("a", 220, 280, 60),
                    self._child("b", (250, 310), **stamp, **nested),
                ],
                ["7", ""],
            ),
            (
                "parent refused",
                [self._square("a", 310, 230), self._square("b", 312, 232, 4, **nested)],
                ["", ""],
            ),
            (
                "crossing itself",
                [self._child("a", (240, 220, 260, 240, 260, 220, 240, 240))],
                [""],
            ),
        ):
            with self.subTest(label):
                self.assertEqual(self._parents(view, *children), parents)

    def test_an_area_on_a_hidden_layer_takes_no_pasted_children(self):
        shown = self._takeoff("6", _box(200, 200, 300, 400), condition="labelled")
        view = self._host_view(shown)
        view._current_conditions["area"].layer_visible = False
        for condition, inside, elsewhere in (
            ("area", _box(210, 210, 220, 220), _box(350, 210, 360, 220)),
            ("attachment", (250, 300), (350, 300)),
        ):
            for place, parent in ((inside, "6"), (elsewhere, "")):
                with self.subTest(condition=condition, parent=parent):
                    child = self._child("a", place, condition=condition)
                    self.assertEqual(self._parents(view, child), [parent])

    def test_chains_are_followed_in_any_order_and_circles_refused(self):
        view = self._host_view()
        chain = [
            self._square("a", 220, 220, 100),
            self._square("b", 230, 230, 50, parent="a"),
            self._square("c", 240, 240, 10, parent="b"),
            self._square("d", 290, 290, 10, parent="a"),
        ]
        self.assertEqual(self._parents(view, *chain), ["7", "a", "b", "a"])
        self.assertEqual(self._parents(view, *reversed(chain)), ["a", "b", "a", "7"])
        circle = [
            self._square("a", 220, 220, parent="b"),
            self._square("b", 260, 260, parent="a"),
            self._square("c", 300, 300),
        ]
        self.assertEqual(self._parents(view, *circle), ["", "", ""])

    def test_overlapping_areas_are_tried_in_turn(self):
        view = self._host_view(
            self._takeoff("5", _box(420, 200, 500, 400)),
            self._takeoff("6", self.SQUARE),
        )
        for condition in ("area", "attachment"):
            with self.subTest(condition):
                children = [
                    self._square("a", 240, 220),
                    self._square("b", 245, 225),
                    self._square("c", 250, 230),
                ]
                if condition == "attachment":
                    children[1:] = [
                        self._child(uid, (250, 230), condition=condition)
                        for uid in ("b", "c")
                    ]
                    self.assertEqual(self._parents(view, *children), ["6", "7", "7"])
                else:
                    self.assertEqual(self._parents(view, *children), ["6", "7", ""])

    def test_a_line_or_nothing_at_all_never_holds_children(self):
        view = self._host_view()
        line = self._takeoff("1", (200, 200, 400, 200, 200, 400), condition="line")
        for takeoffs in ([line], []):
            with self.subTest(len(takeoffs)):
                view._current_takeoffs = {item.uid: item for item in takeoffs}
                child = self._square("a", 220, 220)
                conditions = view._current_conditions
                self.assertEqual(
                    view.resolve_pasted_child_parents(
                        [child], [child.position], conditions
                    ),
                    ([("", False)], False),
                )
        self.assertEqual(view.resolve_pasted_child_parents([], [], {}), ([], False))

    def test_symbols_and_lines_use_their_drawn_shape(self):
        view = self._host_view()
        conditions = view._current_conditions
        conditions["count"].shape = shapes.RECTANGLE
        for condition, size, position, rotation, refused_at in (
            ("line", 10.0, (220, 206, 260, 206), 0.0, (220, 204, 260, 204)),
            ("line", 0.5, (220, 200.3, 260, 200.3), 0.0, (220, 200.2, 260, 200.2)),
            ("count", 60.0, (231, 210), 0.0, (229, 210)),
            ("count", 60.0, (210, 231), math.pi / 2, (210, 229)),
            ("count", 0.5, (200.3, 210), 0.0, (200.2, 210)),
        ):
            for place, parent in ((position, "7"), (refused_at, "")):
                with self.subTest(condition=condition, size=size, place=place):
                    conditions["line"].thickness = size
                    conditions["count"].width = max(size, 1.0)
                    conditions["count"].depth = 1.0
                    conditions["count"].display_size = 100.0 if size > 1 else 50.0
                    child = self._child(
                        "a", place, condition=condition, rotation=rotation
                    )
                    expected = ([(parent, bool(parent))], bool(parent))
                    self.assertEqual(
                        view.resolve_pasted_child_parents(
                            [child], [child.position], conditions
                        ),
                        expected,
                    )
                    self.assertEqual(self._parents(view, child), [parent])

    def test_a_curved_line_bulges_over_the_edge(self):
        view = self._host_view()
        conditions = view._current_conditions
        conditions["line"].is_curved_segment = True
        position = (240, 205, 320, 205, 280, 185)
        for curve, parent in ((-1, "7"), (1, "")):
            with self.subTest(curve=curve):
                child = self._child("a", position, condition="line", curve=curve)
                self.assertEqual(
                    view.resolve_pasted_child_parents(
                        [child], [child.position], conditions
                    )[0],
                    [(parent, bool(parent))],
                )
                self.assertEqual(self._parents(view, child), [parent])

    def test_moving_and_leaving_the_paste_leaves_no_items(self):
        view = self._host_view()
        count = len(view._scene.items())
        self._paste(view, self._square("20", 0, 0))
        for x in (240, 300, 360):
            self._move_to(view, x, 300)
            self.assertEqual(len(view._scene.items()), count + 1)
        view.cancel_paste_backout()
        self.assertEqual(len(view._scene.items()), count)
        view.update_paste_backout_preview(QPointF(600, 600))
        self.assertEqual(len(view._scene.items()), count)


class SnapOnShownPageTests(_DrawingFixture):
    """Snapping measured on a shown page."""

    def _snap_view(self, takeoffs, **options):
        view = self._drawing_view(takeoffs, **options)
        view._snap_to_takeoffs_enabled = True
        view._snap_to_grid_enabled = False
        self._start_tool(view, "count")
        return view

    def _placed_near(self, view, x, y):
        self.created.clear()
        self._click(view, (x, y))
        return self.created[0][2]

    def test_a_click_takes_the_corner_of_a_shown_takeoff(self):
        area = self._takeoff("7", self.SQUARE)
        view = self._snap_view([area])
        self.assertEqual(self._placed_near(view, 202, 202), [200.0, 200.0])
        self._reload(view, [])
        self._start_tool(view, "count")
        self.assertEqual(self._placed_near(view, 202, 202), [202.0, 202.0])

    def test_the_reach_is_measured_on_the_screen(self):
        for scale, reach in ((1, 5.0), (2, 2.5)):
            with self.subTest(scale=scale):
                view = self._drawing_view(scale=scale)
                self.assertAlmostEqual(view._screen_px_to_ost_radius(10.0), reach)

    def test_a_turned_view_keeps_the_reach(self):
        for angle in (90, 180, 45):
            with self.subTest(angle=angle):
                view = self._drawing_view()
                view.rotate(angle)
                self.assertAlmostEqual(view._screen_px_to_ost_radius(100.0), 50.0, 0)

    def test_scene_values_follow_the_view_scale(self):
        view = self._snap_view([self._takeoff("7", self.SQUARE)])
        for grid in (True, False):
            with self.subTest(grid=grid):
                view._snap_to_grid_enabled = grid
                x, y, scene_x, scene_y, _ = view._placement_snap_from_scene(
                    QPointF(520.0, 640.0)
                )
                self.assertEqual((x, y), (260.0, 320.0))
                self.assertEqual((scene_x, scene_y), (520.0, 640.0))


class RightAngleOnTurnedPagesTests(_DrawingFixture):
    """The first corner's page x and page y are found however the page is shown."""

    PAGES = tuple(
        {"rotation": rotation, "flip_x": flip_x, "flip_y": flip_y}
        for rotation in (0, 90, 180, 270)
        for flip_x in (False, True)
        for flip_y in (False, True)
    )

    def _corners(self, tool, page, increment, clicks, *, angle=0, scale=1):
        self.page_options = page
        view = self._drawing_view(
            [self._takeoff("7", _box(50, 50, 550, 550))],
            increment=increment,
            scale=scale,
        )
        self._start_tool(view, tool)
        view._snap_to_right_angle_enabled = True
        view.set_mouse_snap_angles(angle, 0)
        for click in clicks:
            self._move_to(view, *click)
            shown = _handles(view)
            before = len(view._place_points)
            self._click(view, click)
            self.assertEqual(len(view._place_points), before + 1)
            if before:
                corner = view._ost_to_scene_pos(*view._place_points[-1])
                self.assertIn((round(corner.x()), round(corner.y()), 8.0), shown)
        return view._place_points

    @staticmethod
    def _marks(view):
        return sum(
            isinstance(item, QtWidgets.QGraphicsLineItem)
            for item in view._place_preview_items
        )

    def _assert_corners(self, increment, clicks, corners, **options):
        for tool in ("area", "backout"):
            for page in self.PAGES:
                with self.subTest(tool=tool, increment=increment, **page, **options):
                    drawn = self._corners(tool, page, increment, clicks, **options)
                    for corner, expected in zip(drawn, corners, strict=True):
                        self.assertAlmostEqual(corner[0], expected[0], places=6)
                        self.assertAlmostEqual(corner[1], expected[1], places=6)

    def test_a_corner_beside_the_first_one_takes_only_its_x(self):
        start = ((300, 300), (360, 300), (360, 340))
        for increment in (0.0, 1.0, 10.0):
            self._assert_corners(increment, (*start, (304, 340)), (*start, (300, 340)))

    def test_a_corner_level_with_the_first_one_takes_only_its_y(self):
        start = ((300, 300), (300, 340), (360, 340))
        for increment in (0.0, 1.0, 10.0):
            self._assert_corners(increment, (*start, (360, 304)), (*start, (360, 300)))

    def test_a_slanted_side_ends_on_the_same_corner_on_every_page(self):
        start = ((300, 300), (360, 300), (360, 340))
        clicks = (*start, (304, 380))
        for increment in (0.0, 1.0, 10.0):
            self._assert_corners(increment, clicks, (*start, (300, 380)))

    def test_the_side_at_the_mouse_angle_ends_on_the_first_corners_line(self):
        beside = ((300, 300), (360, 300), (360, 340))
        level = ((300, 300), (300, 360), (340, 360))
        for increment in (0.0, 1.0, 10.0):
            self._assert_corners(
                increment, (*beside, (304, 339)), (*beside, (300, 340)), angle=15
            )
            self._assert_corners(
                increment, (*level, (339, 304)), (*level, (340, 300)), angle=15
            )

    def test_a_slanted_side_at_the_mouse_angle_ends_on_the_first_corners_line(self):
        start = ((300, 300), (360, 300), (360, 340))
        corner = (300, 340 + 60 * math.tan(math.radians(30)))
        for increment in (0.0, 1.0, 10.0):
            self._assert_corners(
                increment, (*start, (304, 380)), (*start, corner), angle=15
            )

    def test_both_angles_hold_at_low_zoom(self):
        start = ((100, 100), (500, 100), (500, 400))
        for increment in (0.0, 1.0, 10.0):
            self._assert_corners(
                increment,
                (*start, (112, 390)),
                (*start, (100, 400)),
                angle=15,
                scale=0.25,
            )

    def _view_before(self, *clicks, angle):
        view = self._drawing_view(increment=0.0)
        self._start_tool(view, "area")
        self._click(view, *clicks)
        view._snap_to_right_angle_enabled = True
        view.set_mouse_snap_angles(angle, 0)
        return view

    def test_the_corner_where_both_angles_hold_is_marked(self):
        view = self._view_before((303, 300), (360, 300), (360, 342), angle=15)
        self._move_to(view, 304, 341)
        self.assertEqual(self._marks(view), 1)
        self._move_to(view, 320, 341)
        self.assertEqual(self._marks(view), 0)
        self._click(view, (304, 341))
        x, y = view._place_points[-1]
        self.assertAlmostEqual(x, 303.0, places=9)
        self.assertAlmostEqual(y, 342.0, places=9)

    def _next_corners(self, start, click, *, angle, increment=0.0):
        """The mark count and the corner, also for the drawing mirrored in x = y."""
        results = []
        for order in (slice(None), slice(None, None, -1)):
            view = self._view_before(*(point[order] for point in start), angle=angle)
            view._snap_increments = increment
            self._move_to(view, *click[order])
            marks = self._marks(view)
            self._click(view, click[order])
            self.assertEqual(len(view._place_points), len(start) + 1)
            results.append((marks, view._place_points[-1][order]))
        return results

    def test_a_side_that_never_meets_the_first_corners_line_keeps_its_length_step(self):
        start = ((300, 300), (360, 300), (303, 340))
        for marks, corner in self._next_corners(
            start, (301, 383), angle=15, increment=10.0
        ):
            self.assertEqual(marks, 0)
            self.assertAlmostEqual(corner[0], 303.0)
            self.assertAlmostEqual(corner[1], 380.0)

    def test_a_side_that_starts_on_the_first_corners_line_keeps_its_length(self):
        for length in (3, 100):
            with self.subTest(length=length):
                view = self._view_before((300, 300), (360, 300), (300, 340), angle=4)
                self._move_to(view, 300, 340 + length)
                self.assertEqual(self._marks(view), 0)
                self._click(view, (300, 340 + length))
                self.assertEqual(len(view._place_points), 4)
                self.assertAlmostEqual(math.dist(*view._place_points[-2:]), length)

    def test_a_first_corners_line_away_from_the_pointer_is_not_met(self):
        start = ((300, 300), (400, 300), (400, 360))
        for marks, corner in self._next_corners(start, (310, 300), angle=15):
            self.assertEqual(marks, 0)
            self.assertAlmostEqual(
                math.dist(corner, start[-1]), math.dist((310, 300), start[-1])
            )

    def test_a_meeting_point_far_from_the_pointer_is_not_taken(self):
        view = self._view_before((100, 500), (500, 500), (103, 100), angle=1)
        self._move_to(view, 100, 400)
        self.assertEqual(self._marks(view), 0)
        self._click(view, (100, 400))
        self.assertLess(math.dist(view._place_points[-1], (100, 400)), 3.0)

    def test_the_reach_on_the_screen_limits_how_far_the_corner_moves(self):
        for scale, marks in ((0.25, 1), (0.5, 0)):
            with self.subTest(scale=scale):
                view = self._drawing_view(increment=0.0, scale=scale)
                self._start_tool(view, "area")
                self._click(view, (300, 300), (400, 300), (400, 330))
                view._snap_to_right_angle_enabled = True
                view.set_mouse_snap_angles(45, 0)
                self._move_to(view, 300, 380)
                self.assertEqual(self._marks(view), marks)

    def test_the_nearer_of_the_first_corners_two_lines_is_met(self):
        offset = 90.0 / math.tan(math.radians(60))
        for side in (-1, 1):
            with self.subTest(side=side):
                view = self._view_before(
                    (300, 300),
                    (300 + side * 100, 300),
                    (300 + side * 40, 390),
                    angle=30,
                )
                view._snap_to_right_angle_threshold_px = 60
                click = (300 + side * 10, 310)
                self._move_to(view, *click)
                self._click(view, click)
                x, y = view._place_points[-1]
                self.assertAlmostEqual(x, 300.0 + side * (40.0 - offset))
                self.assertAlmostEqual(y, 300.0)

    def test_without_snap_to_right_angle_only_the_mouse_angle_holds(self):
        view = self._view_before((303, 300), (360, 300), (360, 342), angle=15)
        view._snap_to_right_angle_enabled = False
        self._move_to(view, 303, 341)
        self.assertEqual(self._marks(view), 0)
        self._click(view, (303, 341))
        x, y = view._place_points[-1]
        self.assertAlmostEqual(x, 360.0 - math.hypot(57.0, 1.0))
        self.assertAlmostEqual(y, 342.0)

    def test_a_side_level_with_the_first_corner_closes_the_outline_there(self):
        start = ((300, 300), (300, 340), (380, 340), (380, 300))
        view = self._view_before(*start, angle=15)
        self._click(view, (302, 309))
        [(_name, _uid, position, _page)] = self.created
        self.assertEqual(position, [float(value) for point in start for value in point])


class TakeoffPreviewTests(_DraftFixture):
    """What the takeoff tools show while the pointer moves."""

    BLACK_DASHES = ("#000000", 1.0, Qt.PenStyle.DashLine, TAKEOFF_PREVIEW_OUTLINE_Z)
    HANDLES: ClassVar[list[tuple]] = [
        *((440, 440, 8.0), (500, 440, 8.0), (500, 520, 8.0), (440, 520, 8.0)),
        *((470, 440, 5.0), (500, 480, 5.0), (470, 520, 5.0), (440, 480, 5.0)),
    ]

    def _lines(self, view):
        lines = []
        for item in _shown_paths(view):
            pen = item.pen()
            self.assertTrue(pen.isCosmetic())
            self.assertIs(item.scene(), view._scene)
            style = (pen.color().name(), pen.widthF(), pen.style(), item.zValue())
            lines.append((_path_points(item.path()), style))
        return lines

    @staticmethod
    def _body(color="#ff0000"):
        return (color, 2.0, Qt.PenStyle.SolidLine, TAKEOFF_PREVIEW_BODY_Z)

    def _group_view(self, first, second):
        view = self._drawing_view()
        view._current_color_map[second] = "#00ff00"
        view.activate_place_for_condition(first, [first, second])
        view._place_all_condition_uids.insert(0, "gone")
        view._current_color_map["gone"] = "#0000ff"
        return view

    def test_a_line_shows_the_width_of_every_condition(self):
        view = self._group_view("line", "named_line")
        view._current_conditions["line"].thickness = 10.0
        view._current_conditions["named_line"].thickness = 20.0
        self._press_at(view, *self.START)
        self._move_to(view, *self.END)
        bodies = [line for line in self._lines(view) if line[1] != self.BLACK_DASHES]
        self.assertEqual(
            bodies,
            [
                (
                    [(432, 446), (448, 434), (508, 514), (492, 526), (432, 446)],
                    self._body(),
                ),
                (
                    [(424, 452), (456, 428), (516, 508), (484, 532), (424, 452)],
                    self._body("#00ff00"),
                ),
            ],
        )
        self.assertEqual(_handles(view), [(440, 440, 8.0), (500, 520, 8.0)])
        view._current_conditions["line"].is_curved_segment = True
        self._move_to(view, *self.END)
        self.assertEqual(_handles(view)[2:], [(470, 480, 8.0)])
        self._move_to(view, *self.START)
        self.assertEqual(view._place_preview_items, [])

    def test_a_line_width_follows_the_page_scale(self):
        view = self._drawing_view()
        scale = SimpleNamespace(
            page_info={"view_scale": 3.0}, ost_to_pdf_points=lambda value: value * 2.0
        )
        for thickness, x, y in ((10.0, 24.0, 18.0), (0.0, 2.4, 1.8), (0.1, 0.8, 0.6)):
            with self.subTest(thickness=thickness):
                condition = SimpleNamespace(thickness=thickness)
                path = view._build_linear_path(scale, condition, 0, 0, 30, 40)
                corners = [(-x, y), (x, -y), (30 + x, 40 - y), (30 - x, 40 + y)]
                self.assertEqual(_path_points(path), [*corners, corners[0]])

    def test_a_rectangle_shows_every_condition_an_outline_and_its_handles(self):
        for start, end in ((self.START, self.END), (self.END, self.START)):
            with self.subTest(start=start):
                view = self._group_view("area", "labelled")
                self._press_at(view, *start)
                self._move_to(view, *end)
                corners = [(440, 440), (500, 440), (500, 520), (440, 520), (440, 440)]
                self.assertEqual(
                    self._lines(view),
                    [
                        (corners, self._body()),
                        (corners, self._body("#00ff00")),
                        (corners, self.BLACK_DASHES),
                    ],
                )
                self.assertEqual(_handles(view), self.HANDLES)

    def test_a_backout_shows_the_outline_and_handles_only(self):
        view = self._backout_view()
        self._press_at(view, *self.START)
        self._move_to(view, *self.END)
        self.assertEqual([style for _, style in self._lines(view)], [self.BLACK_DASHES])
        self.assertEqual(_handles(view), self.HANDLES)

    def test_an_outline_shows_its_corners_and_turns_red_when_it_crosses(self):
        view = self._drawing_view()
        view._current_color_map["area"] = {"color": "#ff0000", "opacity": 0.25}
        self._start_tool(view, "area")
        self._click(view, (220, 216), (260, 216))
        self._move_to(view, 260, 260)
        corners = [(440, 432), (520, 432), (520, 520)]
        self.assertEqual(
            self._lines(view),
            [(corners, self._body()), (corners, self.BLACK_DASHES)],
        )
        self.assertEqual(
            _handles(view),
            [
                *((440, 432, 8.0), (520, 432, 8.0), (520, 520, 8.0)),
                *((480, 432, 5.0), (520, 476, 5.0)),
            ],
        )
        self._click(view, (260, 260))
        self._move_to(view, 224, 212)
        self.assertEqual(_shown_paths(view)[0].pen().color().name(), "#ff0000")
        self._move_to(view, 240, 212)
        crossing = [*corners, (480, 424)]
        body, outline = _shown_paths(view)
        for item in (body, outline):
            self.assertEqual(_path_points(item.path()), crossing)
        self.assertEqual(body.pen().color().name(), "#c80000")
        self.assertEqual(body.brush(), QtGui.QBrush(QtGui.QColor(200, 0, 0)))
        self.assertEqual(body.opacity(), 0.25)
        self.assertEqual(body.zValue(), TAKEOFF_PREVIEW_BODY_Z)

    def _right_angle_view(self):
        view = self._drawing_view()
        view._snap_to_grid_enabled = False
        view._snap_to_right_angle_enabled = True
        view._snap_to_right_angle_threshold_px = 8
        self._start_tool(view, "area")
        self._click(view, (220, 220), (260, 220), (260, 260))
        return view

    @staticmethod
    def _guides(view):
        return [
            item
            for item in view._place_preview_items
            if isinstance(item, QtWidgets.QGraphicsLineItem)
        ]

    def test_a_right_angle_to_the_first_corner_is_marked_and_taken(self):
        view = self._right_angle_view()
        self._move_to(view, 222, 260)
        [guide] = self._guides(view)
        self.assertEqual(
            (guide.line(), guide.pen().color().name(), guide.pen().widthF()),
            (QtCore.QLineF(520, 520, 440, 520), "#1f9d45", 2.0),
        )
        self.assertTrue(guide.pen().isCosmetic())
        self.assertEqual(guide.zValue(), TAKEOFF_PREVIEW_INDICATOR_Z)
        self._click(view, (222, 260))
        self.assertEqual(view._place_points[-1], (220.0, 260.0))

    def test_no_right_angle_mark_without_a_near_first_corner(self):
        view = self._right_angle_view()
        self._move_to(view, 240, 250)
        self.assertEqual(self._guides(view), [])
        view._snap_to_right_angle_enabled = False
        self._move_to(view, 220, 260)
        self.assertEqual(self._guides(view), [])

    def test_the_snap_target_is_marked_before_the_first_point(self):
        for tool in ("area", "line", "count", "attachment", "rect", "ink"):
            with self.subTest(tool):
                view = self._tool_view(tool)
                view._snap_to_takeoffs_enabled = True
                self._move_to(view, 202, 202)
                [marker] = view._place_preview_items
                self.assertEqual(_handles(view), [(400, 400, 8.0)])
                self.assertEqual(marker.rect(), QtCore.QRectF(-4, -4, 8, 8))
                self.assertEqual(marker.zValue(), 15.0)
                self.assertNotEqual(marker.brush().style(), Qt.BrushStyle.NoBrush)
                self.assertIs(marker.scene(), view._scene)
                self.assertTrue(
                    marker.flags() & marker.GraphicsItemFlag.ItemIgnoresTransformations
                )
                self._move_to(view, 300, 300)
                self.assertEqual(view._place_preview_items, [])

    def test_a_hotlink_click_removes_the_mark_before_it_asks_for_a_view(self):
        view = self._tool_view("hotlink")
        view._snap_to_takeoffs_enabled = True
        self._move_to(view, 202, 202)
        self.assertEqual(len(view._place_preview_items), 1)
        asked = []
        view.hotlink_placement_requested.connect(
            lambda *args: asked.append(
                (
                    *args,
                    list(view._place_preview_items),
                    view._point_annotation_release_pending,
                )
            )
        )
        self._press_at(view, 202, 202)
        self.assertEqual(asked, [([200.0, 200.0], "p1", [], True)])

    def test_small_handles_are_centred_on_the_middle_of_a_side(self):
        view = self._drawing_view()
        self._start_tool(view, "area")
        self._press_at(view, *self.START)
        self._move_to(view, *self.END)
        small = view._place_preview_items[-1]
        self.assertEqual(small.rect(), QtCore.QRectF(-2.5, -2.5, 5.0, 5.0))

    def test_a_running_preview_follows_the_pointer_when_the_view_changes(self):
        for tool in ("area", "line", "rect"):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                self._press_at(view, *self.START)
                self._move_to(view, *self.END)
                pointer = view._last_mouse_vp_pos
                view.scale(2, 2)
                view.refresh_place_preview_after_view_change()
                corner = view._scene_pos_to_ost(view.mapToScene(pointer))
                shown = _shown_paths(view)[0].path()
                near = QtCore.QRectF(corner * 2 - QPointF(4, 4), QtCore.QSizeF(8, 8))
                self.assertTrue(shown.intersects(near))
                self.assertFalse(shown.contains(QPointF(499, 519)) and tool == "line")

    def test_the_preview_lies_under_the_pointer_on_a_turned_page(self):
        for options in (
            {"rotation": 90},
            {"rotation": 180},
            {"rotation": 270},
            {"flip_x": True},
        ):
            for tool in ("area", "line", "rect"):
                with self.subTest(tool=tool, **options):
                    self.page_options = options
                    view = self._drawing_view()
                    self._start_tool(view, tool)
                    self._press_at(view, *self.START)
                    self._move_to(view, *self.END)
                    item = _shown_paths(view)[0]
                    shown = item.mapToScene(item.path()).boundingRect().center()
                    ends = [
                        view._ost_to_scene_pos(*point)
                        for point in (self.START, self.END)
                    ]
                    self.assertAlmostEqual(shown.x(), (ends[0].x() + ends[1].x()) / 2)
                    self.assertAlmostEqual(shown.y(), (ends[0].y() + ends[1].y()) / 2)

    def test_a_view_change_starts_no_preview(self):
        view = self._tool_view("count")
        view._snap_to_takeoffs_enabled = True
        view._last_mouse_vp_pos = self._viewport_pos(view, (202, 202))
        view.refresh_place_preview_after_view_change()
        self.assertEqual(view._place_preview_items, [])
        self._move_to(view, 202, 202)
        view._last_mouse_vp_pos = None
        view.refresh_place_preview_after_view_change()
        self.assertEqual(len(view._place_preview_items), 1)

    def test_only_a_line_waits_for_its_drag(self):
        view = self._drawing_view()
        unknown = 99
        for kind in (
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
            Condition.TYPE_ATTACHMENT,
            Condition.TYPE_LINEAR,
            unknown,
        ):
            for dragging, points in ((False, []), (True, [(1, 1)]), (False, [(1, 1)])):
                with self.subTest(kind=kind, dragging=dragging, points=points):
                    view._place_linear_dragging = dragging
                    view._place_points = points
                    waits = kind == Condition.TYPE_LINEAR and points and not dragging
                    self.assertIs(
                        view._should_update_place_preview(kind),
                        kind != unknown and not waits,
                    )

    def test_the_pattern_is_drawn_with_the_values_of_the_condition(self):
        view = self._drawing_view()
        condition = view._current_conditions["area"]
        condition.display_grid_while_drawing = True
        asked = []
        fill = QtGui.QBrush(QtGui.QColor("#00ff00"))

        def build(_path, pattern, _color, _opacity, spacing, width, angle):
            asked.append((pattern, spacing, width, angle))
            return fill, []

        self._start_tool(view, "area")
        with patch.object(view._scene_builder, "build_pattern_fill", build):
            for pattern, spacing, expected in (
                (None, None, (1, 4.0, 2.0, None)),
                (3, 7.0, (3, 7.0, 2.0, None)),
            ):
                with self.subTest(pattern=pattern):
                    condition.pattern, condition.spacing = pattern, spacing
                    self._press_at(view, *self.START)
                    self._move_to(view, *self.END)
                    self.assertEqual(asked[-1], expected)
                    self.assertEqual(_shown_paths(view)[0].brush(), fill)
                    self._start_tool(view, "area")


class AnnotationPreviewTests(_DraftFixture):
    """The preview of an annotation is the drawing that is placed."""

    @staticmethod
    def _fill(item):
        brush = item.brush()
        if brush.style() == Qt.BrushStyle.NoBrush or not brush.color().alpha():
            return None
        return brush.color().getRgb()

    def _drawings(self, items):
        return [
            (
                _path_points(item.path()),
                item.pen().color().name(),
                item.pen().widthF(),
                item.pen().style(),
                self._fill(item),
                item.zValue(),
            )
            for item in items
            if isinstance(item, QGraphicsPathItem)
        ]

    def test_the_dimension_preview_has_the_chosen_colour(self):
        old, _width = annotation_default_style("dimension")
        self.addCleanup(set_annotation_style_for_tool, "dimension", color=old)
        set_annotation_style_for_tool("dimension", color="#0000FF")
        view = self._drawing_view()
        self._start_tool(view, "dimension")
        self._press_at(view, 220, 220)
        self._move_to(view, 300, 220)
        colours = [
            item.defaultTextColor()
            if isinstance(item, QGraphicsTextItem)
            else item.pen().color()
            for item in view._place_preview_items
            if isinstance(item, (QGraphicsTextItem, QGraphicsPathItem))
        ]
        self.assertEqual([colour.name() for colour in colours], ["#0000ff"] * 2)

    def test_every_annotation_is_placed_as_it_was_shown(self):
        corners = ((220, 210), (260, 240), (230, 240))
        for tool in ("line_note", "arrow", "rect", "oval", "highlight", "ink"):
            for start, end in ((self.START, self.END), (self.END, self.START)):
                with self.subTest(tool=tool, start=start):
                    view = self._drawing_view()
                    self._start_tool(view, tool)
                    self._press_at(view, *start)
                    if tool == "ink":
                        self._move_to(view, 300, 230)
                    self._move_to(view, *end)
                    shown = self._drawings(view._place_preview_items)
                    self._release_at(view, *end)
                    self._assert_placed_as(shown)
        for tool in ("polygon", "cloud"):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                self._click(view, corners[0])
                self._move_to(view, *corners[1])
                [draft] = _shown_paths(view)
                self.assertEqual(_path_points(draft.path()), [(440, 420), (520, 480)])
                self._click(view, corners[1])
                self._move_to(view, *corners[2])
                shown = self._drawings(view._place_preview_items)
                self.assertEqual(
                    _handles(view), [(440, 420, 8.0), (520, 480, 8.0), (460, 480, 8.0)]
                )
                self._click(view, corners[2], corners[0])
                self._assert_placed_as(shown)

    def _assert_placed_as(self, shown):
        [(_, kind, position, _page)] = self.created
        color, width = annotation_default_style(kind)
        view = self._loaded_view(
            annotations=[
                BidAnnotation(
                    "5", kind, "p1", position=position, color=color, width=width
                )
            ],
            center=(300.0, 300.0),
        )
        self.assertEqual(shown, self._drawings(view._uid_to_items["5"]))

    def test_a_text_box_and_a_named_view_show_their_frame(self):
        frame = [(440, 440), (500, 440), (500, 520), (440, 520), (440, 440)]
        for tool, color, style in (
            ("text", "#808080", Qt.PenStyle.DashLine),
            ("namedview", "#008000", Qt.PenStyle.SolidLine),
        ):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                self._press_at(view, *self.START)
                self._move_to(view, *self.END)
                self.assertEqual(
                    self._drawings(view._place_preview_items),
                    [(frame, color, 2.0, style, None, 2.0)],
                )
                pen = _shown_paths(view)[0].pen()
                self.assertTrue(pen.isCosmetic())

    def test_going_back_to_the_start_shows_nothing(self):
        for tool in ("line_note", "rect", "dimension", "highlight"):
            with self.subTest(tool):
                view = self._drawing_view()
                self._start_tool(view, tool)
                self._press_at(view, 220, 230)
                for end in ((260, 230), (220, 270), (230, 220)):
                    self._move_to(view, *end)
                    self.assertTrue(view._place_preview_items)
                self._move_to(view, 220, 230)
                self.assertEqual(view._place_preview_items, [])

    def test_the_line_of_an_annotation_keeps_its_width_when_zoomed(self):
        view = self._drawing_view()
        self._start_tool(view, "rect")
        self._press_at(view, *self.START)
        self._move_to(view, *self.END)
        self.assertTrue(_shown_paths(view)[0].pen().isCosmetic())

    def test_only_lines_follow_the_snap_angle(self):
        for tool, end in (
            ("line_note", (260.0, 220.0)),
            ("arrow", (260.0, 220.0)),
            ("dimension", (260.0, 220.0)),
            ("rect", (260.0, 224.0)),
        ):
            with self.subTest(tool):
                view = self._drawing_view()
                view.set_mouse_snap_angles(45, 45)
                self._start_tool(view, tool)
                self._drag_between(view, self.START, (260, 224))
                position = self.created[0][2]
                self.assertAlmostEqual(position[2], end[0], 0)
                self.assertAlmostEqual(position[3], end[1])

    def test_a_closed_freehand_line_keeps_its_last_point(self):
        view = self._drawing_view()
        self._start_tool(view, "ink")
        self._press_at(view, *self.START)
        for point in ((260, 230), (250, 270), self.START):
            self._move_to(view, *point)
        self._release_at(view, *self.START)
        self.assertEqual(
            self.created[0][2],
            [220.0, 220.0, 260.0, 230.0, 250.0, 270.0, 220.0, 220.0],
        )
