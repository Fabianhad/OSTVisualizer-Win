import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsRectItem,
)
from shiboken6 import delete, isValid

import tests.integration.surfaces.test_presentation as presentation_tests
from ost_visualizer.application.dtos.render_result_dto import RenderResult
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.components.plan_view.components.zoom_handler import (
    ZoomHandlerMixin,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from tests.presentation.components.plan_view.overlay_support import (
    FakeAnnotationRenderer,
    FakeColorService,
    FakeDebouncer,
    FakeLinearGeometry,
    FakeLoadCoordinator,
    FakePageItem,
    FakeRenderingService,
    FakeScene,
    FakeScrollBar,
    FakeSignal,
    FakeTakeoffRenderer,
    FakeTransform,
)
from tests.presentation.dialogs.options.preference_support import (
    _app as _preferences_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _BaseScrollView:
    def scrollContentsBy(self, dx, dy):
        self.base_scrolls.append((dx, dy))


class _ScrollHarness(ZoomHandlerMixin, _BaseScrollView):
    def __init__(self, *, dynamic_tiles=False):
        self.base_scrolls = []
        self.viewport_updates = 0
        self.crosshair_repaints = 0
        self.place_refreshes = 0
        self.paste_backout_refreshes = 0
        self.tile_scales = []
        self._dynamic_tiles = dynamic_tiles
        self._selected_uids = set()
        self._cursor_mode = "select"
        self._place_preview_items = []
        self._paste_backout_active = False
        self._zoom_debouncer = SimpleNamespace(
            handle_scale_changed=self.tile_scales.append
        )

    def viewport(self):
        return SimpleNamespace(update=self._viewport_update)

    def _viewport_update(self):
        self.viewport_updates += 1

    def transform(self):
        return SimpleNamespace(m11=lambda: 4.0)

    def _request_crosshair_repaint(self):
        self.crosshair_repaints += 1

    def _uses_dynamic_tile_coverage(self):
        return self._dynamic_tiles

    def refresh_place_preview_after_view_change(self):
        self.place_refreshes += 1

    def refresh_paste_backout_preview_after_view_change(self):
        self.paste_backout_refreshes += 1


class ZoomHandlerPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def tearDown(self):
        self.app.processEvents()

    def test_crosshair_repaints_on_vertical_and_horizontal_scroll(self):
        class FakeViewport:
            def __init__(self):
                self.updates = 0

            def update(self):
                self.updates += 1

        class BaseScrollView:
            def scrollContentsBy(self, dx, dy):
                self.base_scrolls.append((dx, dy))

        class FakeScrollView(ZoomHandlerMixin, BaseScrollView):
            def __init__(self):
                self.base_scrolls = []
                self._viewport = FakeViewport()
                self._use_full_window_crosshairs = True
                self._selected_uids = set()
                self._cursor_mode = "select"
                self._place_preview_items = []
                self._paste_backout_active = False
                self._can_zoom_rerender = False

            def viewport(self):
                return self._viewport

            def _request_crosshair_repaint(self):
                if self._use_full_window_crosshairs:
                    self._viewport.update()

            def _uses_dynamic_tile_coverage(self):
                return self._can_zoom_rerender

        view = FakeScrollView()
        view.scrollContentsBy(0, 12)
        view.scrollContentsBy(15, 0)
        self.assertEqual(view.base_scrolls, [(0, 12), (15, 0)])
        self.assertEqual(view._viewport.updates, 2)
        view.scrollContentsBy(0, 0)
        self.assertEqual(view.base_scrolls, [(0, 12), (15, 0), (0, 0)])
        self.assertEqual(view._viewport.updates, 2)
        view._use_full_window_crosshairs = False
        view.scrollContentsBy(3, 4)
        self.assertEqual(view.base_scrolls[-1], (3, 4))
        self.assertEqual(view._viewport.updates, 2)

    def test_scroll_requests_tile_coverage_refresh_when_dynamic_tiles_are_active(self):
        class BaseScrollView:
            def scrollContentsBy(self, dx, dy):
                self.base_scrolls.append((dx, dy))

        class FakeZoomDebouncer:
            def __init__(self):
                self.scales = []

            def handle_scale_changed(self, scale):
                self.scales.append(scale)

        class FakeScrollView(ZoomHandlerMixin, BaseScrollView):
            def __init__(self):
                self.base_scrolls = []
                self._use_full_window_crosshairs = False
                self._selected_uids = set()
                self._cursor_mode = "select"
                self._place_preview_items = []
                self._paste_backout_active = False
                self._zoom_debouncer = FakeZoomDebouncer()

            def viewport(self):
                return SimpleNamespace(update=lambda: None)

            def transform(self):
                return SimpleNamespace(m11=lambda: 4.0)

            def _request_crosshair_repaint(self):
                pass

            def _uses_dynamic_tile_coverage(self):
                return True

        view = FakeScrollView()
        view.scrollContentsBy(8, 0)
        self.assertEqual(view.base_scrolls, [(8, 0)])
        self.assertEqual(view._zoom_debouncer.scales, [4.0])

    def test_scroll_skips_tile_coverage_refresh_without_dynamic_tiles(self):
        view = _ScrollHarness(dynamic_tiles=False)
        view.scrollContentsBy(8, 0)
        self.assertEqual(view.base_scrolls, [(8, 0)])
        self.assertEqual(view.tile_scales, [])
        view = _ScrollHarness(dynamic_tiles=True)
        view.scrollContentsBy(8, 0)
        self.assertEqual(view.tile_scales, [4.0])

    def test_scroll_repaints_viewport_for_selection_only_when_view_moves(self):
        view = _ScrollHarness()
        view._selected_uids = {"t1"}
        view.scrollContentsBy(0, 0)
        self.assertEqual(view.viewport_updates, 0)
        view.scrollContentsBy(0, 5)
        self.assertEqual(view.viewport_updates, 1)
        self.assertEqual(view.crosshair_repaints, 1)
        view._selected_uids = set()
        view.scrollContentsBy(5, 0)
        self.assertEqual(view.viewport_updates, 1)
        self.assertEqual(view.crosshair_repaints, 2)

    def test_scroll_refreshes_placement_preview_only_for_placement_with_preview(self):
        for mode in ("place", "annotation_place"):
            with self.subTest(mode=mode):
                view = _ScrollHarness()
                view._cursor_mode = mode
                view.scrollContentsBy(3, 0)
                self.assertEqual(view.place_refreshes, 0)
                view._place_preview_items = [object()]
                view.scrollContentsBy(0, 0)
                self.assertEqual(view.place_refreshes, 0)
                view.scrollContentsBy(3, 0)
                self.assertEqual(view.place_refreshes, 1)
        view = _ScrollHarness()
        view._cursor_mode = "select"
        view._place_preview_items = [object()]
        view.scrollContentsBy(3, 0)
        self.assertEqual(view.place_refreshes, 0)

    def test_a_scroll_along_one_axis_refreshes_the_selection_and_the_preview(self):
        for dx, dy, expected in ((5, 0, 1), (0, 5, 1), (0, -5, 1), (0, 0, 0)):
            with self.subTest(dx=dx, dy=dy):
                view = _ScrollHarness()
                view._selected_uids = {"t1"}
                view._cursor_mode = "place"
                view._place_preview_items = [object()]
                view.scrollContentsBy(dx, dy)
                self.assertEqual(view.viewport_updates, expected)
                self.assertEqual(view.place_refreshes, expected)
                self.assertEqual(view.crosshair_repaints, expected)

    def test_scroll_refreshes_paste_backout_preview_while_backout_is_active(self):
        view = _ScrollHarness()
        view.scrollContentsBy(3, 0)
        self.assertEqual(view.paste_backout_refreshes, 0)
        view._paste_backout_active = True
        view.scrollContentsBy(3, 0)
        self.assertEqual(view.paste_backout_refreshes, 1)


class PlanViewInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def test_valid_page_view_state_restores_converted_scene_center(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            width_pts=612.0,
            height_pts=792.0,
            zoom_fac=1.332,
            current_x=408.0,
            current_y=528.0,
        )
        self._install_page_canvas(view, page)
        self.assertTrue(
            view.restore_view_state(page.zoom_fac, page.current_x, page.current_y)
        )
        center = view.mapToScene(view.viewport().rect().center())
        self.assertAlmostEqual(center.x(), 612.0, delta=2.0)
        self.assertAlmostEqual(center.y(), 792.0, delta=2.0)
        self.assertAlmostEqual(view.transform().m11(), 2.0, places=6)
        view.cleanup()

    def test_valid_page_view_state_round_trips_off_center_scene_point(self):
        view = self._make_plan_view()
        page = Page(uid="p1", name="P1", width_pts=612.0, height_pts=792.0)
        self._install_page_canvas(view, page)
        zoom_values = []
        view.zoom_changed.connect(zoom_values.append)
        self.assertTrue(view.restore_view_state(1.332, 204.0, 264.0))
        center = view.get_precise_viewport_scene_center()
        # 96 DPI OST page pixels scaled onto the 2x scene canvas: x1.5 each way.
        self.assertAlmostEqual(center.x(), 306.0, delta=0.5)
        self.assertAlmostEqual(center.y(), 396.0, delta=0.5)
        self.assertAlmostEqual(view.transform().m11(), 2.0, places=6)
        self.assertEqual(zoom_values, [1.332])
        zoom_fac, persisted_x, persisted_y = view.get_view_state()
        self.assertAlmostEqual(zoom_fac, 1.332, places=6)
        self.assertAlmostEqual(persisted_x, 204.0, delta=0.5)
        self.assertAlmostEqual(persisted_y, 264.0, delta=0.5)
        view.cleanup()

    def test_page_view_state_outside_page_is_rejected_and_keeps_current_view(self):
        view = self._make_plan_view()
        page = Page(uid="p1", name="P1", width_pts=612.0, height_pts=792.0)
        self._install_page_canvas(view, page)
        self.assertTrue(view.restore_view_state(1.332, 204.0, 264.0))
        original_transform = view.transform()
        original_center = view.get_precise_viewport_scene_center()
        zoom_values = []
        view.zoom_changed.connect(zoom_values.append)
        self.assertFalse(view.restore_view_state(1.332, 5000.0, 5000.0))
        # A different zoom with an off-page centre must be rolled back, not kept.
        self.assertFalse(view.restore_view_state(2.664, 5000.0, 5000.0))
        self.assertFalse(view.restore_view_state(0.0, 204.0, 264.0))
        self.assertFalse(view.restore_view_state(1.332, float("nan"), 264.0))
        self.assertEqual(view.transform(), original_transform)
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.x(), original_center.x(), delta=0.5)
        self.assertAlmostEqual(center.y(), original_center.y(), delta=0.5)
        self.assertEqual(zoom_values, [])
        view.cleanup()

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

    def _install_page_canvas(self, view, page, scene_scale=2.0):
        view._current_page = page
        view._current_bid_page_uid = page.uid
        view._scene_scale = scene_scale
        item = QGraphicsRectItem(
            0.0,
            0.0,
            page.effective_width_pts * scene_scale,
            page.effective_height_pts * scene_scale,
        )
        item.setZValue(-1.0)
        view._white_canvas_item = item
        view._scene.addItem(item)
        view._scene.setSceneRect(item.rect())
        view.resize(300, 300)
        QApplication.processEvents()
        return item

    def _view_with_shown_items(self, frame_kind):
        view = self._make_plan_view()
        page = Page(uid="p1", name="P1", width_pts=612.0, height_pts=792.0)
        canvas = self._install_page_canvas(view, page)
        items = {
            "canvas": canvas,
            "image": QGraphicsRectItem(0.0, 0.0, 1224.0, 1584.0),
            "frame": QGraphicsRectItem(100.0, 50.0, 300.0, 200.0),
            "highlight": QGraphicsRectItem(100.0, 50.0, 80.0, 12.0),
            "takeoff": QtWidgets.QGraphicsPathItem(),
            "border": QtWidgets.QGraphicsPathItem(),
            "handle": QGraphicsRectItem(-4.0, -4.0, 8.0, 8.0),
        }
        for name, item in items.items():
            if name != "canvas":
                view._scene.addItem(item)
        items["image"].setPen(QtGui.QPen(QtCore.Qt.PenStyle.NoPen))
        view._background_item = items["image"]
        view._visible_frame_item = items["frame"]
        view._visible_frame_kind = frame_kind
        view._pdf_text_highlight_items = [items["highlight"]]
        view._takeoff_items = [items["takeoff"]]
        view._selection_items = [items["handle"], items["border"]]
        return view, items

    def test_a_turned_page_turns_the_sharp_frame_and_the_text_highlight(self):
        everything = {"canvas", "image", "highlight", "takeoff", "border"}
        for frame_kind, turned in (
            ("base", everything | {"frame"}),
            ("composite", everything | {"frame"}),
            ("overlay", everything),
            (None, everything),
        ):
            view, items = self._view_with_shown_items(frame_kind)
            for rotation, flip_x, flip_y, shown in (
                (90, False, False, (-130.0, 1304.0)),
                (180, False, False, (1124.0, 1534.0)),
                (0, True, False, (1124.0, 50.0)),
                (0, False, True, (100.0, 1534.0)),
                (270, True, False, (1354.0, 1304.0)),
                (0, False, False, (100.0, 50.0)),
            ):
                view._current_rotation = rotation
                view._current_flip_x = flip_x
                view._current_flip_y = flip_y
                view._apply_page_transform_to_items()
                for name, item in items.items():
                    with self.subTest(kind=frame_kind, turn=shown, item=name):
                        corner = item.mapToScene(QtCore.QPointF(100.0, 50.0))
                        self.assertEqual(
                            (round(corner.x(), 6), round(corner.y(), 6)),
                            shown if name in turned else (100.0, 50.0),
                        )

    def test_a_page_turns_while_some_of_its_items_are_already_deleted(self):
        for gone in ("image", "frame", "highlight", "takeoff", "border", "handle"):
            with self.subTest(gone=gone):
                view, items = self._view_with_shown_items("base")
                delete(items.pop(gone))
                view._current_rotation = 180
                view._apply_page_transform_to_items()
                for name, item in items.items():
                    corner = item.mapToScene(QtCore.QPointF(100.0, 50.0))
                    self.assertEqual(
                        (round(corner.x(), 6), round(corner.y(), 6)),
                        (100.0, 50.0) if name == "handle" else (1124.0, 1534.0),
                    )
        view, items = self._view_with_shown_items("base")
        view._background_item = None
        view._white_canvas_item = None
        view._current_rotation = 180
        view._apply_page_transform_to_items()
        self.assertTrue(items["frame"].transform().isIdentity())
        view._white_canvas_item = items["canvas"]
        view._visible_frame_item = None
        view._apply_page_transform_to_items()
        self.assertFalse(items["highlight"].transform().isIdentity())

    def test_fit_to_page_uses_page_canvas_not_far_off_scene_extent(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        scene = FakeScene()
        calls = []
        view._scene = scene
        view._background_item = FakePageItem(scene)
        view._white_canvas_item = None
        view._scene_scale = 1.0
        view._zoom_debouncer = FakeDebouncer(calls)
        view.zoom_changed = FakeSignal(calls)

        def call_FakeTransform():
            return FakeTransform()

        view.transform = call_FakeTransform
        view.fitInView = lambda rect, _mode: calls.append(("fit", rect))

        def call_FakeScrollBar():
            return FakeScrollBar()

        view.horizontalScrollBar = call_FakeScrollBar

        def FakeScrollBar_2():
            return FakeScrollBar()

        view.verticalScrollBar = FakeScrollBar_2
        view.horizontalScrollBarPolicy = lambda: (
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        view.verticalScrollBarPolicy = lambda: (
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        view.setHorizontalScrollBarPolicy = lambda _policy: None
        view.setVerticalScrollBarPolicy = lambda _policy: None
        view.fit_to_page()
        self.assertEqual(
            calls,
            [
                ("fit", QtCore.QRectF(-50.0, -50.0, 200.0, 300.0)),
                ("scale", 1.0),
                ("zoom", 0.333),
            ],
        )

    def test_fit_to_page_falls_back_to_scene_rect_without_a_page_item(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        scene = FakeScene()
        calls = []
        view._scene = scene
        view._background_item = None
        view._white_canvas_item = None
        view._scene_scale = 1.0
        view._zoom_debouncer = FakeDebouncer(calls)
        view.zoom_changed = FakeSignal(calls)

        def call_FakeTransform():
            return FakeTransform()

        view.transform = call_FakeTransform
        view.fitInView = lambda rect, _mode: calls.append(("fit", rect))

        def call_FakeScrollBar():
            return FakeScrollBar()

        view.horizontalScrollBar = call_FakeScrollBar

        def FakeScrollBar_2():
            return FakeScrollBar()

        view.verticalScrollBar = FakeScrollBar_2
        view.horizontalScrollBarPolicy = lambda: (
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        view.verticalScrollBarPolicy = lambda: (
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        view.setHorizontalScrollBarPolicy = lambda _policy: None
        view.setVerticalScrollBarPolicy = lambda _policy: None
        view.fit_to_page()
        self.assertEqual(
            calls,
            [
                ("fit", QtCore.QRectF(-50.0, -50.0, 10050.0, 10050.0)),
                ("scale", 1.0),
                ("zoom", 0.333),
            ],
        )

    def test_zoom_to_rect_publishes_zoom_and_page_view_state(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            width_pts=612.0,
            height_pts=792.0,
        )
        self._install_page_canvas(view, page)
        view._load_view_applied = True
        zoom_values = []
        state_values = []
        view.zoom_changed.connect(zoom_values.append)
        view.page_view_state_changed.connect(
            lambda *values: state_values.append(values)
        )
        view.zoom_to_rect(20.0, 30.0, 120.0, 180.0)
        self.assertEqual(len(zoom_values), 1)
        self.assertEqual(len(state_values), 1)
        self.assertEqual(state_values[0][0], page.uid)
        self.assertAlmostEqual(state_values[0][1], zoom_values[0])
        self.assertAlmostEqual(page.zoom_fac, zoom_values[0])
        scale = view.transform().m11()
        self.assertAlmostEqual(zoom_values[0], scale * 2.0 * 0.333)
        # The visible area must hold the requested rectangle plus its 10% margin
        # on every side, fitted to the tighter dimension rather than left unzoomed.
        visible = view.mapToScene(view.viewport().rect()).boundingRect()
        self.assertTrue(visible.contains(QtCore.QRectF(10.0, 15.0, 120.0, 180.0)))
        self.assertLess(visible.height(), 200.0)
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.y(), 105.0, delta=2.0)
        # The persisted centre is the scene centre in 96 DPI OST page pixels (2/3).
        self.assertAlmostEqual(state_values[0][2], page.current_x)
        self.assertAlmostEqual(state_values[0][3], page.current_y)
        self.assertAlmostEqual(page.current_x, center.x() * 2.0 / 3.0, delta=0.5)
        self.assertAlmostEqual(page.current_y, center.y() * 2.0 / 3.0, delta=0.5)
        view.cleanup()

    def test_zoom_to_rect_applies_margin_on_the_binding_horizontal_axis(self):
        view = self._make_plan_view()
        page = Page(uid="p1", name="P1", width_pts=612.0, height_pts=792.0)
        self._install_page_canvas(view, page)
        view._load_view_applied = True
        view.zoom_to_rect(20.0, 30.0, 220.0, 80.0)
        visible = view.mapToScene(view.viewport().rect()).boundingRect()
        self.assertTrue(visible.contains(QtCore.QRectF(0.0, 25.0, 240.0, 60.0)))
        self.assertLess(visible.width(), 260.0)
        view.cleanup()

    def test_zoom_to_rect_rejects_invalid_bounds_without_changing_view(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            width_pts=612.0,
            height_pts=792.0,
        )
        self._install_page_canvas(view, page)
        view._load_view_applied = True
        original_transform = view.transform()
        zoom_values = []
        state_values = []
        view.zoom_changed.connect(zoom_values.append)
        view.page_view_state_changed.connect(
            lambda *values: state_values.append(values)
        )
        invalid_calls = {
            "nan": (float("nan"), 30.0, 120.0, 180.0),
            "infinite": (20.0, 30.0, float("inf"), 180.0),
            "inverted x": (120.0, 30.0, 20.0, 180.0),
            "zero height": (20.0, 30.0, 120.0, 30.0),
            "negative margin": (20.0, 30.0, 120.0, 180.0, -0.1),
            "non numeric": (20.0, "bad", 120.0, 180.0),
        }
        for label, arguments in invalid_calls.items():
            with self.subTest(label):
                view.zoom_to_rect(*arguments)
                self.assertEqual(view.transform(), original_transform)
                self.assertEqual(zoom_values, [])
                self.assertEqual(state_values, [])
        view.cleanup()


class ZoomAndViewStateTests(unittest.TestCase):
    _make_plan_view = PlanViewInteractionTests._make_plan_view
    _install_page_canvas = PlanViewInteractionTests._install_page_canvas

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _view(
        self,
        scene_scale=2.0,
        *,
        rotation=0,
        applied=True,
        size=(612.0, 792.0),
        **page_fields,
    ):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            width_pts=size[0],
            height_pts=size[1],
            rotation=rotation,
            **page_fields,
        )
        canvas = self._install_page_canvas(view, page, scene_scale)
        canvas.setRect(0.0, 0.0, size[0] * scene_scale, size[1] * scene_scale)
        canvas.setPen(QtGui.QPen(QtCore.Qt.PenStyle.NoPen))
        view._current_rotation = rotation
        view._current_flip_x = page.flip_x
        view._current_flip_y = page.flip_y
        view._apply_page_transform_to_items()
        view._scene.setSceneRect(-20000.0, -20000.0, 42000.0, 42000.0)
        view._load_view_applied = True
        view.show()
        QApplication.processEvents()
        view._load_view_applied = applied
        view._load_user_view_changed = False
        self.zooms = []
        self.states = []
        self.scales = []
        view.zoom_changed.connect(self.zooms.append)
        view.page_view_state_changed.connect(lambda *state: self.states.append(state))
        view._zoom_debouncer.handle_scale_changed = self.scales.append
        return view

    def _camera(self, view):
        center = view.get_precise_viewport_scene_center()
        return (view.transform(), round(center.x(), 6), round(center.y(), 6))

    def _assert_nothing_reported(self):
        self.assertEqual((self.zooms, self.scales, self.states), ([], [], []))

    def test_zooming_stops_exactly_at_the_smallest_and_the_largest_zoom(self):
        for start, factor, scale, zoom in (
            (0.051, 0.5, 0.05, 0.0333),
            (0.2, 0.01, 0.05, 0.0333),
            (15.9, 2.0, 16.0, 10.656),
            (4.0, 100.0, 16.0, 10.656),
            (0.5, 2.0, 1.0, 0.666),
        ):
            with self.subTest(start=start, factor=factor):
                view = self._view()
                view.setTransform(QtGui.QTransform.fromScale(start, start))
                self.scales.clear()
                view._apply_zoom(factor)
                self.assertAlmostEqual(view.transform().m11(), scale, places=9)
                self.assertAlmostEqual(view.transform().m22(), scale, places=9)
                self.assertEqual(self.scales, [view.transform().m11()])
                self.assertEqual([round(value, 9) for value in self.zooms], [zoom])

    def test_a_zoom_percent_sets_the_shown_scale_around_the_view_center(self):
        anchor = QtWidgets.QGraphicsView.ViewportAnchor.AnchorUnderMouse
        for scene_scale, percent, scale, zoom in (
            (2.0, 66.6, 1.0, 0.666),
            (2.0, 133.2, 2.0, 1.332),
            (0.5, 33.3, 2.0, 0.333),
            (2.0, 0.5, 0.05, 0.0333),
        ):
            with self.subTest(scene_scale=scene_scale, percent=percent):
                view = self._view(scene_scale)
                view.setTransform(QtGui.QTransform.fromScale(0.5, 0.5))
                view.centerOn(300.0, 200.0)
                self.scales.clear()
                view.set_zoom_percent(percent)
                self.assertAlmostEqual(view.transform().m11(), scale, places=9)
                center = view.get_precise_viewport_scene_center()
                self.assertAlmostEqual(center.x(), 300.0, delta=4.0)
                self.assertAlmostEqual(center.y(), 200.0, delta=4.0)
                self.assertEqual([round(value, 9) for value in self.zooms], [zoom])
                self.assertEqual(self.scales, [view.transform().m11()])
                ((uid, state_zoom, _x, _y),) = self.states
                self.assertEqual((uid, round(state_zoom, 9)), ("p1", zoom))
                self.assertEqual(view.transformationAnchor(), anchor)

    def test_an_unusable_zoom_percent_changes_nothing(self):
        for scene_scale, percent in (
            (2.0, 0.0),
            (2.0, -5.0),
            (2.0, float("nan")),
            (2.0, float("inf")),
            (2.0, float("-inf")),
            (0.0, 100.0),
        ):
            with self.subTest(scene_scale=scene_scale, percent=percent):
                view = self._view(applied=False)
                view._scene_scale = scene_scale
                before = self._camera(view)
                view.set_zoom_percent(percent)
                self.assertEqual(self._camera(view), before)
                self.assertFalse(view._load_user_view_changed)
                self._assert_nothing_reported()
        view = self._view()
        flat = QtGui.QTransform(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        view.setTransform(flat)
        self.scales.clear()
        view.set_zoom_percent(100.0)
        self.assertEqual(view.transform(), flat)
        self._assert_nothing_reported()

    def test_every_zoom_command_is_a_user_change_and_is_saved(self):
        for command, scale, zoom, always_saved in (
            (lambda view: view.zoom_in(), 1.15, 0.7659, False),
            (lambda view: view.zoom_out(), 0.869565, 0.57913, False),
            (lambda view: view.set_zoom_percent(133.2), 2.0, 1.332, False),
            (lambda view: view.reset_view(), 0.175772, 0.117064, True),
            (
                lambda view: view.zoom_to_rect(20.0, 30.0, 120.0, 180.0),
                1.644444,
                1.0952,
                False,
            ),
        ):
            for applied in (True, False):
                with self.subTest(scale=scale, applied=applied):
                    view = self._view()
                    off = QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                    view.setHorizontalScrollBarPolicy(off)
                    view.setVerticalScrollBarPolicy(off)
                    view._load_view_applied = applied
                    self.scales.clear()
                    command(view)
                    self.assertEqual(round(view.transform().m11(), 6), scale)
                    self.assertEqual([round(value, 6) for value in self.zooms], [zoom])
                    self.assertEqual(self.scales, [view.transform().m11()])
                    self.assertEqual(view._load_user_view_changed, not applied)
                    saved = applied or always_saved
                    self.assertEqual(
                        [(state[0], round(state[1], 6)) for state in self.states],
                        [("p1", zoom)] if saved else [],
                    )

    def test_the_center_of_a_page_is_saved_and_restored_in_page_pixels(self):
        view = self._view()
        self.assertIs(view.restore_view_state(1.332, 200.0, 400.0), True)
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.x(), 300.0, delta=0.5)
        self.assertAlmostEqual(center.y(), 600.0, delta=0.5)
        self.assertEqual(self.scales[-1], view.transform().m11())
        self.assertEqual(self.zooms, [1.332])
        zoom, x, y = view.get_view_state()
        self.assertAlmostEqual(zoom, 1.332, places=9)
        self.assertAlmostEqual(x, 200.0, delta=0.4)
        self.assertAlmostEqual(y, 400.0, delta=0.4)
        self.assertEqual(
            view._scene_center_to_persisted_coords(QtCore.QPointF(300, 600)),
            (200.0, 400.0),
        )

    def _shown_inches(self, view, point):
        page = view._page_scene_rect()
        inch = 72.0 * view._scene_scale
        return (point.x() - page.left()) / inch, (point.y() - page.top()) / inch

    def _scene_point(self, view, shown_x, shown_y):
        page = view._page_scene_rect()
        inch = 72.0 * view._scene_scale
        return QtCore.QPointF(page.left() + shown_x * inch, page.top() + shown_y * inch)

    def test_a_turned_view_stored_by_on_screen_takeoff_opens_in_the_same_place(self):
        stored = (0.972227531128379, 906.509335639207, 999.765969260185)
        for scene_scale in (1.0, 2.0, 3.0):
            with self.subTest(scene_scale=scene_scale):
                view = self._view(scene_scale, rotation=90, size=(42 * 72.0, 30 * 72.0))
                self.assertIs(view.restore_view_state(*stored), True)
                x, y = self._shown_inches(
                    view, view.get_precise_viewport_scene_center()
                )
                self.assertAlmostEqual(x / 30.0 * 100.0, 34.7, delta=0.05)
                self.assertAlmostEqual(y / 42.0 * 100.0, 77.5, delta=0.05)
                zoom, saved_x, saved_y = view.get_view_state()
                self.assertAlmostEqual(zoom, stored[0], places=9)
                self.assertAlmostEqual(saved_x, stored[1], delta=0.3)
                self.assertAlmostEqual(saved_y, stored[2], delta=0.3)

    # Only the page turned by 90 without a mirror is confirmed with On-Screen
    # Takeoff; 180, 270 and the mirrored pages follow the same rule.
    TURNED_VIEWS = (
        (0, False, False, (2.0, 3.0)),
        (0, True, False, (6.5, 3.0)),
        (0, False, True, (2.0, 8.0)),
        (0, True, True, (6.5, 8.0)),
        (90, False, False, (3.0, 6.5)),
        (90, True, False, (3.0, 2.0)),
        (90, False, True, (8.0, 6.5)),
        (90, True, True, (8.0, 2.0)),
        (180, False, False, (6.5, 8.0)),
        (180, True, False, (2.0, 8.0)),
        (180, False, True, (6.5, 3.0)),
        (180, True, True, (2.0, 3.0)),
        (270, False, False, (8.0, 2.0)),
        (270, True, False, (8.0, 6.5)),
        (270, False, True, (3.0, 2.0)),
        (270, True, True, (3.0, 6.5)),
    )

    def test_a_view_is_stored_along_the_unturned_unmirrored_page(self):
        for rotation, flip_x, flip_y, shown in self.TURNED_VIEWS:
            with self.subTest(rotation=rotation, flip_x=flip_x, flip_y=flip_y):
                view = self._view(rotation=rotation, flip_x=flip_x, flip_y=flip_y)
                saved = view._scene_center_to_persisted_coords(
                    self._scene_point(view, *shown)
                )
                self.assertAlmostEqual(saved[0], 192.0, places=6)
                self.assertAlmostEqual(saved[1], 288.0, places=6)
                self.assertIs(view.restore_view_state(1.332, 192.0, 288.0), True)
                for _ in range(3):
                    x, y = self._shown_inches(
                        view, view.get_precise_viewport_scene_center()
                    )
                    self.assertAlmostEqual(x, shown[0], delta=0.01)
                    self.assertAlmostEqual(y, shown[1], delta=0.01)
                    state = view.get_view_state()
                    self.assertAlmostEqual(state[1], 192.0, delta=0.6)
                    self.assertAlmostEqual(state[2], 288.0, delta=0.6)
                    self.assertIs(view.restore_view_state(*state), True)

    def test_a_turned_view_stays_on_a_drawing_not_as_high_as_its_page(self):
        for rotation, flip_x, flip_y, _shown in self.TURNED_VIEWS:
            with self.subTest(rotation=rotation, flip_x=flip_x, flip_y=flip_y):
                view = self._view(rotation=rotation, flip_x=flip_x, flip_y=flip_y)
                image = view._white_canvas_item
                image.setRect(0.0, 0.0, 1224.0, 1000.0)
                view._apply_page_transform_to_items()
                shown = image.mapToScene(QtCore.QPointF(300.0, 600.0))
                saved = view._scene_center_to_persisted_coords(shown)
                self.assertAlmostEqual(saved[0], 200.0, places=6)
                self.assertAlmostEqual(saved[1], 400.0, places=6)
                back = view._persisted_coords_to_scene_center(200.0, 400.0)
                self.assertAlmostEqual(back.x(), shown.x(), places=6)
                self.assertAlmostEqual(back.y(), shown.y(), places=6)

    def test_a_turned_view_is_predicted_where_it_opens(self):
        for rotation, flip_x, flip_y, shown in self.TURNED_VIEWS:
            with self.subTest(rotation=rotation, flip_x=flip_x, flip_y=flip_y):
                view = self._view(
                    rotation=rotation,
                    flip_x=flip_x,
                    flip_y=flip_y,
                    applied=False,
                    zoom_fac=1.332,
                    current_x=192.0,
                    current_y=288.0,
                )
                view._load_geometry_ready = True
                view._load_initial_view_mode = "restore"
                x, y = self._shown_inches(
                    view, view.predicted_visible_scene_rect().center()
                )
                self.assertAlmostEqual(x, shown[0], places=6)
                self.assertAlmostEqual(y, shown[1], places=6)

    def test_a_view_center_on_the_page_edge_opens_and_one_beyond_it_does_not(self):
        for rotation, flip_x, flip_y, _shown in self.TURNED_VIEWS:
            for size in ((612.0, 792.0), (611.3, 791.7)):
                view = self._view(
                    3.0, rotation=rotation, flip_x=flip_x, flip_y=flip_y, size=size
                )
                right, bottom = (value / 72.0 * 96.0 for value in size)
                for x, y, opens in (
                    (0.0, 0.0, True),
                    (right, 0.0, True),
                    (0.0, bottom, True),
                    (right, bottom, True),
                    (right / 3.0, 0.0, True),
                    (right, bottom / 3.0, True),
                    (-1.0, bottom / 2.0, False),
                    (right + 1.0, bottom / 2.0, False),
                    (right / 2.0, -1.0, False),
                    (right / 2.0, bottom + 1.0, False),
                ):
                    with self.subTest(
                        rotation=rotation, flips=(flip_x, flip_y), size=size, at=(x, y)
                    ):
                        self.assertIs(view.restore_view_state(1.332, x, y), opens)

    def test_a_zoom_percent_gives_the_pixels_per_inch_of_a_drawing(self):
        for percent, expected in ((100.0, 216.2), (97.2227531128379, 210.2)):
            for rotation in (0, 90):
                with self.subTest(percent=percent, rotation=rotation):
                    view = self._view(
                        3.0, rotation=rotation, size=(42 * 72.0, 30 * 72.0)
                    )
                    view.set_zoom_percent(percent)
                    pixels_per_inch = view.transform().m11() * view._scene_scale * 72.0
                    self.assertAlmostEqual(pixels_per_inch, expected, delta=0.05)

    def test_a_page_without_a_usable_size_keeps_scene_coordinates(self):
        point = QtCore.QPointF(300.0, 600.0)
        view = self._view()
        view._current_page = Page(uid="p1", name="P1", width_pts=0.0, height_pts=792.0)
        view._pdf_width_pts, view._pdf_height_pts = 612.0, 792.0
        self.assertEqual(view._scene_center_to_persisted_coords(point), (300.0, 600.0))
        self.assertIsNone(view._persisted_coords_to_scene_center(200.0, 400.0))
        view._current_page = None
        self.assertEqual(view._scene_center_to_persisted_coords(point), (300.0, 600.0))
        self.assertIs(view.restore_view_state(1.332, 200.0, 400.0), False)
        self._assert_nothing_reported()

    def test_the_size_of_the_drawing_file_comes_before_the_page_size(self):
        for size, point, pixels in (
            ((306.0, 396.0), (300.0, 600.0), (400.0, 800.0)),
            ((0.25, 0.25), (0.25, 0.25), (408.0, 528.0)),
        ):
            with self.subTest(size=size):
                view = self._view()
                view._pdf_width_pts, view._pdf_height_pts = size
                saved = view._scene_center_to_persisted_coords(QtCore.QPointF(*point))
                self.assertEqual(saved, pixels)
                shown = view._persisted_coords_to_scene_center(*pixels)
                self.assertEqual((shown.x(), shown.y()), point)

    def test_a_restored_view_has_its_final_size_at_once(self):
        view = self._view()
        view.resize(400, 300)
        view._scene.setSceneRect(0.0, 0.0, 1224.0, 1584.0)
        view.fit_to_page()
        QApplication.processEvents()
        self.assertEqual(view.viewport().size(), QtCore.QSize(400, 300))
        self.assertIs(view.restore_view_state(1.332, 200.0, 400.0), True)
        size = view.viewport().size()
        camera = self._camera(view)
        self.assertLess(size.width(), 400)
        self.assertLess(size.height(), 300)
        QApplication.processEvents()
        self.assertEqual(view.viewport().size(), size)
        self.assertEqual(self._camera(view), camera)

    def test_a_named_area_is_fitted_with_its_margin(self):
        for rotation, area, scale, zoom, center in (
            (0, (100, 200, 300, 250), 1.233333, 0.8214, (200, 225)),
            (90, (100, 200, 300, 250), 1.233333, 0.8214, (45, 1204)),
            (270, (100, 200, 300, 250), 1.233333, 0.8214, (1179, 380)),
            (0, (-300, -250, -100, -200), 1.233333, 0.8214, (-200, -225)),
            (0, (100, 200, 300, 250, 0), 1.48, 0.98568, (200, 225)),
            (0, (100, 200, 100.5, 300), 2.466667, 1.6428, (100.25, 250)),
            (0, (100, 200, 200, 200.5), 2.466667, 1.6428, (150, 200.25)),
        ):
            with self.subTest(rotation=rotation, area=area):
                view = self._view(rotation=rotation)
                self.scales.clear()
                view.zoom_to_rect(*area)
                self.assertEqual(round(view.transform().m11(), 6), scale)
                self.assertEqual([round(value, 6) for value in self.zooms], [zoom])
                self.assertEqual(self.scales, [view.transform().m11()])
                shown = view.get_precise_viewport_scene_center()
                self.assertAlmostEqual(shown.x(), center[0], delta=1.0)
                self.assertAlmostEqual(shown.y(), center[1], delta=1.0)

    def test_a_named_area_is_fitted_when_the_drawing_axis_points_up(self):
        view = self._view()
        coordinates = SimpleNamespace(transform_to_2d=lambda x, y: (x, 1000.0 - y))
        view._scene_builder.get_coordinate_system = lambda: coordinates
        view.zoom_to_rect(100.0, 200.0, 300.0, 250.0)
        self.assertEqual(round(view.transform().m11(), 6), 1.233333)
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.x(), 200.0, delta=1.0)
        self.assertAlmostEqual(center.y(), 775.0, delta=1.0)

    def test_a_named_area_is_fitted_without_a_page_item(self):
        view = self._view()
        view._white_canvas_item = None
        view.zoom_to_rect(100.0, 200.0, 300.0, 250.0)
        self.assertEqual(round(view.transform().m11(), 6), 1.233333)

    def test_an_area_that_cannot_be_shown_changes_nothing(self):
        good = (20.0, 30.0, 120.0, 180.0)
        for area, to_screen in (
            ((20.0, 180.0, 120.0, 30.0), None),
            ((20.0, 30.0, 20.0, 180.0), None),
            ((20.5, 30.0, 20.0, 180.0), None),
            ((20.0, 30.5, 120.0, 30.0), None),
            ((20.0, 30.0, 120.0, 180.0, float("inf")), None),
            ((20.0, 30.0, 120.0, 180.0, float("nan")), None),
            (good, lambda x, y: (x, float("inf") if y > good[1] else y)),
            (good, lambda _x, _y: None),
            (good, lambda _x, y: (float("nan"), y)),
            (good, lambda x, _y: (x, float("inf"))),
            (good, lambda x, _y: (x, 5.0)),
            (good, lambda _x, y: (5.0, y)),
            (good, lambda _x, _y: (5.0, 5.0)),
        ):
            with self.subTest(area=area, to_screen=to_screen):
                view = self._view(applied=False)
                if to_screen is not None:
                    coordinates = SimpleNamespace(transform_to_2d=to_screen)
                    view._scene_builder.get_coordinate_system = (
                        lambda coordinates=coordinates: coordinates
                    )
                before = self._camera(view)
                view.zoom_to_rect(*area)
                self.assertEqual(self._camera(view), before)
                self.assertFalse(view._load_user_view_changed)
                self._assert_nothing_reported()

    def test_a_named_area_beside_the_page_is_shown_whole(self):
        for rotation, item, area in (
            (0, (-3000, 0, 200, 1500), (-2990, 10, -2810, 1490)),
            (0, (0, -3000, 1200, 200), (10, -2990, 1190, -2810)),
            (0, (-1500, -1500, 1500, 1500), (-1490, -1490, 10, 10)),
            (0, (-1500, 0, 1500, 1500), (-1490, 10, 100, 1490)),
            (0, (0, -1500, 1200, 1500), (10, -1490, 1190, 100)),
            (90, (0, -3000, 1200, 200), (10, -2990, 1190, -2810)),
            (270, (-3000, 0, 200, 1500), (-2990, 10, -2810, 1490)),
        ):
            for size in ((600, 300), (300, 600)):
                with self.subTest(rotation=rotation, area=area, size=size):
                    view = self._view(rotation=rotation)
                    view.resize(*size)
                    drawn = QGraphicsRectItem(*item)
                    view._scene.addItem(drawn)
                    view._takeoff_items = [drawn]
                    view._apply_page_transform_to_items()
                    view._update_scene_rect()
                    QApplication.processEvents()
                    view.zoom_to_rect(*area)
                    left, top, right, bottom = area
                    corners = [
                        view.mapFromScene(drawn.mapToScene(QtCore.QPointF(x, y)))
                        for x in (left, right)
                        for y in (top, bottom)
                    ]
                    width, height = size
                    outside = [
                        corner.toTuple()
                        for corner in corners
                        if not (0 <= corner.x() <= width and 0 <= corner.y() <= height)
                    ]
                    self.assertEqual(outside, [])

    def test_a_fit_to_page_with_an_item_beside_the_page_shows_the_page(self):
        view = self._view()
        view.resize(600, 300)
        off = QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        view.setHorizontalScrollBarPolicy(off)
        view.setVerticalScrollBarPolicy(off)
        drawn = QGraphicsRectItem(-3000.0, 0.0, 200.0, 200.0)
        view._scene.addItem(drawn)
        view._takeoff_items = [drawn]
        view._update_scene_rect()
        QApplication.processEvents()
        view.fit_to_page()
        self.assertEqual(round(view.transform().m11(), 6), 0.175772)
        for scene_point, shown in (
            ((0.0, 0.0), (376, 11)),
            ((1224.0, 1584.0), (591, 289)),
        ):
            corner = view.mapFromScene(QtCore.QPointF(*scene_point))
            self.assertAlmostEqual(corner.x(), shown[0], delta=1)
            self.assertAlmostEqual(corner.y(), shown[1], delta=1)

    def test_a_fit_shows_the_page_center_and_keeps_the_scroll_bar_policies(self):
        policy = QtCore.Qt.ScrollBarPolicy
        for horizontal, vertical in (
            (policy.ScrollBarAsNeeded, policy.ScrollBarAsNeeded),
            (policy.ScrollBarAlwaysOff, policy.ScrollBarAsNeeded),
            (policy.ScrollBarAsNeeded, policy.ScrollBarAlwaysOff),
        ):
            with self.subTest(horizontal=horizontal, vertical=vertical):
                view = self._view()
                view.setHorizontalScrollBarPolicy(horizontal)
                view.setVerticalScrollBarPolicy(vertical)
                view.fit_to_page()
                self.assertEqual(view.horizontalScrollBarPolicy(), horizontal)
                self.assertEqual(view.verticalScrollBarPolicy(), vertical)
                self.assertGreater(view.horizontalScrollBar().maximum(), 0)
                center = view.get_precise_viewport_scene_center()
                self.assertAlmostEqual(center.x(), 612.0, delta=60.0)
                self.assertAlmostEqual(center.y(), 792.0, delta=60.0)
        view = self._view()
        view._scene.setSceneRect(0.0, 0.0, 1224.0, 1584.0)
        view.fit_to_page()
        self.assertEqual(
            (view.horizontalScrollBar().value(), view.verticalScrollBar().value()),
            (0, 0),
        )

    def test_a_fit_of_an_empty_scene_changes_nothing(self):
        view = self._make_plan_view()
        view._scene.clear()
        self.assertFalse(view._scene.sceneRect().isValid())
        zooms = []
        view.zoom_changed.connect(zooms.append)
        before = view.transform()
        view.fit_to_page()
        self.assertEqual((view.transform(), zooms), (before, []))

    def test_a_saved_zoom_is_accepted_up_to_the_exact_limits(self):
        for scene_scale, zoom, scale in (
            (2.0, 0.0333, 0.05),
            (2.0, 10.656, 16.0),
            (0.5, 0.333, 2.0),
        ):
            with self.subTest(scene_scale=scene_scale, zoom=zoom):
                view = self._view(scene_scale)
                self.assertIs(view.restore_view_state(zoom, 200.0, 400.0), True)
                self.assertAlmostEqual(view.transform().m11(), scale, places=9)

    def test_an_unusable_saved_view_is_refused_and_keeps_the_view(self):
        nan, inf = float("nan"), float("inf")

        def flat(view):
            view.setTransform(QtGui.QTransform(0.0, 0.0, 0.0, 0.0, 0.0, 0.0))

        def mirrored(view):
            view.setTransform(QtGui.QTransform.fromScale(-1.0, 1.0))

        cases = (
            ("zoom 0", (0.0, 200.0, 400.0), None),
            ("zoom below 0", (-1.0, 200.0, 400.0), None),
            ("zoom too small", (0.0332, 200.0, 400.0), None),
            ("zoom too large", (10.66, 200.0, 400.0), None),
            ("zoom not a number", (nan, 200.0, 400.0), None),
            ("zoom infinite", (inf, 200.0, 400.0), None),
            ("x not a number", (1.332, nan, 400.0), None),
            ("x too large", (1.332, 1.7e308, 400.0), None),
            ("y too large", (1.332, 200.0, 1.7e308), None),
            ("off the page", (1.332, 5000.0, 400.0), None),
            (
                "no scene scale",
                (1.332, 200.0, 400.0),
                lambda view: setattr(view, "_scene_scale", 0.0),
            ),
            (
                "no page item",
                (1.332, 200.0, 400.0),
                lambda view: setattr(view, "_white_canvas_item", None),
            ),
            ("flat view", (1.332, 200.0, 400.0), flat),
            ("mirrored view", (1.332, 200.0, 400.0), mirrored),
            (
                "no viewport area",
                (1.332, 200.0, 400.0),
                lambda view: view.resize(0, 0),
            ),
        )
        for label, state, prepare in cases:
            with self.subTest(label):
                view = self._view()
                view.centerOn(700.0, 500.0)
                if prepare is not None:
                    prepare(view)
                bars = (view.horizontalScrollBar(), view.verticalScrollBar())
                before = (view.transform(), *(bar.value() for bar in bars))
                self.scales.clear()
                self.assertIs(view.restore_view_state(*state), False)
                after = (view.transform(), *(bar.value() for bar in bars))
                self.assertEqual(after, before)
                self.assertEqual((self.zooms, self.states), ([], []))

    def test_a_huge_saved_center_of_a_turned_page_is_refused(self):
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                view = self._view(rotation=rotation)
                view.centerOn(700.0, 500.0)
                before = self._camera(view)
                self.assertIs(view.restore_view_state(1.332, 1.7e308, 1.7e308), False)
                self.assertEqual(self._camera(view), before)
                huge = {"current_x": 1.7e308, "current_y": 1.7e308}
                self.assertEqual(
                    self._predicted(self._predicting(rotation=rotation, **huge)),
                    self._predicted(self._predicting("fit", rotation=rotation)),
                )

    def test_a_view_without_a_usable_viewport_has_no_state(self):
        class Unsized:
            def size(self):
                return QtCore.QSize()

            def rect(self):
                return QtCore.QRect(0, 0, 100, 100)

        view = self._view()
        for viewport in (None, Unsized()):
            with (
                self.subTest(viewport=viewport),
                mock.patch.object(view, "viewport", return_value=viewport),
            ):
                self.assertIsNone(view.get_precise_viewport_scene_center())
                self.assertEqual(view.get_view_state(), (0.0, 0.0, 0.0))
                self.assertIs(view.restore_view_state(1.332, 200.0, 400.0), False)
        for width, height in ((0, 200), (200, 0), (0, 0)):
            area = SimpleNamespace(
                size=lambda width=width, height=height: QtCore.QSize(width, height),
                rect=lambda width=width, height=height: QtCore.QRect(
                    0, 0, width, height
                ),
            )
            with (
                self.subTest(width=width, height=height),
                mock.patch.object(view, "viewport", return_value=area),
            ):
                self.assertIs(view.restore_view_state(1.332, 200.0, 400.0), False)
        for x_scale, y_scale in ((float("nan"), 1.0), (1.0, float("nan"))):
            transform = QtGui.QTransform.fromScale(x_scale, y_scale)
            with (
                self.subTest(x_scale=x_scale, y_scale=y_scale),
                mock.patch.object(view, "viewportTransform", return_value=transform),
            ):
                self.assertIsNone(view.get_precise_viewport_scene_center())
                self.assertEqual(view.get_view_state(), (0.0, 0.0, 0.0))
        view.setTransform(QtGui.QTransform(0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
        self.assertIsNone(view.get_precise_viewport_scene_center())
        self.assertEqual(view.get_view_state(), (0.0, 0.0, 0.0))

    def test_the_page_size_comes_from_the_image_before_the_white_page(self):
        view = self._view()
        self.assertEqual(view._get_page_rect_dimensions(), (1224.0, 1584.0))
        image = QGraphicsRectItem(0.0, 0.0, 300.0, 200.0)
        image.setPen(QtGui.QPen(QtCore.Qt.PenStyle.NoPen))
        view._scene.addItem(image)
        view._background_item = image
        self.assertEqual(view._get_page_rect_dimensions(), (300.0, 200.0))
        delete(image)
        self.assertEqual(view._get_page_rect_dimensions(), (1224.0, 1584.0))
        for width, height, expected in (
            (0.0, 10.0, None),
            (10.0, 0.0, None),
            (0.5, 10.0, (0.5, 10.0)),
            (10.0, 0.5, (10.0, 0.5)),
            (1.0, 1.0, (1.0, 1.0)),
        ):
            view._white_canvas_item.setRect(0.0, 0.0, width, height)
            self.assertEqual(view._get_page_rect_dimensions(), expected)
        delete(view._white_canvas_item)
        self.assertIsNone(view._get_page_rect_dimensions())
        view._white_canvas_item = None

    def _predicting(self, mode="restore", size=(300, 200), scene_scale=2.0, **camera):
        view = self._view(
            scene_scale,
            applied=False,
            **{"zoom_fac": 1.332, "current_x": 408.0, "current_y": 528.0, **camera},
        )
        view._load_geometry_ready = True
        view._load_initial_view_mode = mode
        view._last_visible_viewport_size = QtCore.QSize(*size)
        return view

    def _predicted(self, view):
        rect = view.predicted_visible_scene_rect().getRect()
        return tuple(round(value, 3) for value in rect)

    def test_the_saved_view_is_predicted_up_to_the_exact_limits(self):
        for camera, expected in (
            ({}, (537.0, 742.0, 150.0, 100.0)),
            ({"scene_scale": 0.5}, (134.25, 185.5, 37.5, 25.0)),
            ({"zoom_fac": 0.0333}, (-2388.0, -1208.0, 6000.0, 4000.0)),
            ({"zoom_fac": 10.656}, (602.625, 785.75, 18.75, 12.5)),
            ({"size": (1, 200)}, (611.75, 742.0, 0.5, 100.0)),
            ({"size": (300, 1)}, (537.0, 791.75, 150.0, 0.5)),
        ):
            with self.subTest(camera=camera):
                self.assertEqual(self._predicted(self._predicting(**camera)), expected)

    def test_an_unusable_saved_view_is_predicted_as_the_fitted_page(self):
        fitted = (-676.776, -67.184, 2577.551, 1718.367)
        nan = float("nan")
        for camera in (
            {"mode": "fit"},
            {"zoom_fac": nan},
            {"zoom_fac": 0.0332},
            {"zoom_fac": 10.66},
            {"current_x": nan},
            {"current_x": 1.7e308},
            {"current_y": 1.7e308},
            {"current_y": 5000.0},
        ):
            with self.subTest(camera=camera):
                self.assertEqual(self._predicted(self._predicting(**camera)), fitted)
        for size, expected in (
            ((4, 300), (-2036.0, -197808.0, 5296.0, 397200.0)),
            ((300, 4), (-251988.0, -2576.0, 505200.0, 6736.0)),
        ):
            with self.subTest(size=size):
                view = self._predicting("fit", size)
                self.assertEqual(self._predicted(view), expected)

    def test_a_page_without_an_item_is_predicted_as_the_whole_scene(self):
        view = self._predicting(size=(304, 204))
        view._white_canvas_item = None
        view._scene.setSceneRect(0.0, 0.0, 600.0, 400.0)
        self.assertEqual(self._predicted(view), (-4.0, -4.0, 608.0, 408.0))

    def test_nothing_is_predicted_without_a_page_or_a_viewport_size(self):
        for mode in ("restore", "fit"):
            for size in ((0, 200), (300, 0), (-1, -1)):
                with self.subTest(mode=mode, size=size):
                    view = self._predicting(mode, size)
                    self.assertEqual(
                        view.predicted_visible_scene_rect(), QtCore.QRectF()
                    )
            view = self._predicting(mode)
            view._current_page = None
            self.assertEqual(view.predicted_visible_scene_rect(), QtCore.QRectF())


class ViewChangesDuringALoadTests(unittest.TestCase):
    _make_plan_view = PlanViewInteractionTests._make_plan_view

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self, uid="p1", **fields):
        return Page(
            uid=uid,
            name=uid,
            image_path=f"{uid}.pdf",
            width_pts=612.0,
            height_pts=792.0,
            **fields,
        )

    def _loading_view(self, page=None, *, shown=True, zoom_level=0, detached=False):
        view = self._make_plan_view()
        view.set_default_auto_zoom_level(zoom_level)
        if detached:
            view.set_owns_page_view_state(False)
            view.set_view_state_for_next_load((1.332, 408.0, 528.0))
        view.resize(900, 600)
        if shown:
            view.show()
            self.app.processEvents()
        self.assertTrue(view.load_page(page or self._page(), [], {}, {}))
        self.app.processEvents()
        self.assertFalse(view._load_view_applied)
        return view

    def _image_arrives(self, view):
        request_id, request = view._rendering_service.page_requests[-1]
        request["callback"](
            RenderResult(
                request_id=request_id,
                success=True,
                image=QtGui.QImage(1224, 1584, QtGui.QImage.Format.Format_ARGB32),
                error=None,
            )
        )
        self.app.processEvents()
        self.assertTrue(view._load_view_applied)

    def _zoom_in_with_the_wheel(self, view):
        position = QtCore.QPointF(view.viewport().rect().center())
        event = QtGui.QWheelEvent(
            position,
            view.viewport().mapToGlobal(position),
            QtCore.QPoint(),
            QtCore.QPoint(0, 120),
            QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.KeyboardModifier.ControlModifier,
            QtCore.Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        view.wheelEvent(event)

    def _scale(self, view):
        return round(view.transform().m11(), 4)

    def test_a_zoom_during_the_load_is_kept(self):
        for detached in (False, True):
            for label, command, scale in (
                ("button", lambda view: view.zoom_in(), None),
                ("wheel", self._zoom_in_with_the_wheel, None),
                ("percent", lambda view: view.set_zoom_percent(66.6), 1.0),
                ("small percent", lambda view: view.set_zoom_percent(26.64), 0.4),
            ):
                with self.subTest(label, detached=detached):
                    view = self._loading_view(detached=detached)
                    start = view.transform().m11()
                    command(view)
                    expected = scale or round(start * 1.15, 4)
                    self.assertEqual(self._scale(view), expected)
                    self.app.processEvents()
                    self.assertEqual(self._scale(view), expected)
                    view.resize(700, 500)
                    self.app.processEvents()
                    self.assertEqual(self._scale(view), expected)
                    self._image_arrives(view)
                    self.assertEqual(self._scale(view), expected)

    def test_every_zoom_step_during_the_load_is_kept(self):
        view = self._loading_view()
        start = view.transform().m11()
        for _ in range(4):
            view.zoom_in()
            self.app.processEvents()
        self.assertAlmostEqual(view.transform().m11(), start * 1.74900625, places=9)

    def test_a_pan_during_the_load_is_kept_when_the_view_is_resized(self):
        view = self._loading_view(
            self._page(zoom_fac=1.332, current_x=408.0, current_y=528.0)
        )
        view._panning = True
        view._last_pan_point = QtCore.QPoint(100, 100)
        self.assertTrue(view._apply_pan_update(QtCore.QPoint(0, 40)))
        panned = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(panned.x(), 662.0, delta=1.0)
        self.assertAlmostEqual(panned.y(), 822.0, delta=1.0)
        view.resize(700, 500)
        self.app.processEvents()
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.x(), 662.0, delta=1.0)
        self.assertAlmostEqual(center.y(), 822.0, delta=1.0)
        self._image_arrives(view)
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.x(), 662.0, delta=1.0)
        self.assertAlmostEqual(center.y(), 822.0, delta=1.0)

    def test_a_zoom_of_a_hidden_view_does_not_replace_its_start_view(self):
        for label, camera, zoom_level in (
            ("fitted", {}, 0),
            ("saved", {"zoom_fac": 1.332, "current_x": 408.0, "current_y": 528.0}, 0),
            ("default zoom", {}, 100),
        ):
            with self.subTest(label):
                view = self._loading_view(self._page(**camera), zoom_level=zoom_level)
                start = view.transform()
                center = view.get_precise_viewport_scene_center()
                hidden = self._loading_view(
                    self._page(**camera), shown=False, zoom_level=zoom_level
                )
                hidden.zoom_in()
                hidden.show()
                self.app.processEvents()
                self.assertEqual(hidden.transform(), start)
                shown = hidden.get_precise_viewport_scene_center()
                self.assertAlmostEqual(shown.x(), center.x(), delta=1.0)
                self.assertAlmostEqual(shown.y(), center.y(), delta=1.0)

    def test_a_zoom_while_hidden_keeps_the_saved_center_of_the_next_page(self):
        view = self._loading_view()
        self._image_arrives(view)
        view.hide()
        saved = self._page("p2", zoom_fac=1.5, current_x=300.0, current_y=300.0)
        self.assertTrue(view.load_page(saved, [], {}, {}))
        view.zoom_in()
        self.app.processEvents()
        view.show()
        self.app.processEvents()
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.x(), 450.0, delta=1.0)
        self.assertAlmostEqual(center.y(), 450.0, delta=1.0)
        self._image_arrives(view)
        center = view.get_precise_viewport_scene_center()
        self.assertAlmostEqual(center.x(), 450.0, delta=1.0)
        self.assertAlmostEqual(center.y(), 450.0, delta=1.0)

    def test_another_page_opens_at_its_own_start_view(self):
        view = self._loading_view()
        fitted = self._scale(view)
        view.zoom_in()
        self.app.processEvents()
        self.assertNotEqual(self._scale(view), fitted)
        saved = self._page("p2", zoom_fac=1.332, current_x=408.0, current_y=528.0)
        for page, scale in ((saved, 2.0), (self._page("p3"), fitted)):
            with self.subTest(page=page.uid):
                self.assertTrue(view.load_page(page, [], {}, {}))
                self.app.processEvents()
                self.assertEqual(self._scale(view), scale)
                view.resize(901, 600)
                self.app.processEvents()
                self.assertEqual(self._scale(view), scale)
                view.zoom_in()
                self.app.processEvents()
                self.assertEqual(self._scale(view), round(scale * 1.15, 4))

    def test_a_resize_during_the_load_fits_again_without_a_view_change(self):
        view = self._loading_view()
        self.assertEqual(self._scale(view), 0.3537)
        view.resize(900, 400)
        self.app.processEvents()
        self.assertEqual(self._scale(view), 0.235)
        self._image_arrives(view)
        self.assertEqual(self._scale(view), 0.2352)


class PredictedVisibleSceneRectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.view = TakeoffPlanView(
            color_service=presentation_tests.FakeColorService(),
            **vars(presentation_tests.renderers()),
        )
        self.addCleanup(lambda: delete(self.view) if isValid(self.view) else None)
        self.view.resize(400, 300)

    def pump(self):
        for _ in range(3):
            self.app.processEvents()

    def load(self, page):
        self.view.load_page(
            page=page,
            takeoffs=[],
            conditions={},
            color_map={},
            bid_ref=presentation_tests.BidRef("bid.mdb", "1"),
        )
        self.pump()

    def page(self, uid, **fields):
        return Page(uid=uid, name=uid, width_pts=612.0, height_pts=792.0, **fields)

    def shown_rect(self):
        return self.view.mapToScene(self.view.viewport().rect()).boundingRect()

    def assert_same_rect(self, predicted, actual):
        self.assertFalse(predicted.isEmpty())
        pixel = 1.0 / self.view.transform().m11()
        self.assertAlmostEqual(predicted.x(), actual.x(), delta=1.5 * pixel)
        self.assertAlmostEqual(predicted.y(), actual.y(), delta=1.5 * pixel)
        self.assertAlmostEqual(predicted.width(), actual.width(), delta=0.01 * pixel)
        self.assertAlmostEqual(predicted.height(), actual.height(), delta=0.01 * pixel)

    def test_there_is_no_prediction_without_a_page_or_once_the_view_is_stable(self):
        self.assertTrue(self.view.predicted_visible_scene_rect().isEmpty())
        self.view.show()
        self.load(self.page("a"))
        self.assertTrue(self.view.is_view_state_stable)
        self.assertTrue(self.view.predicted_visible_scene_rect().isEmpty())

    def test_a_hidden_view_predicts_the_fitted_page(self):
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        self.load(self.page("b"))
        predicted = self.view.predicted_visible_scene_rect()
        self.view.show()
        self.pump()
        self.assert_same_rect(predicted, self.shown_rect())

    def test_a_hidden_view_predicts_a_wide_page_fit_by_its_width(self):
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        self.load(Page(uid="wide", name="wide", width_pts=1200.0, height_pts=300.0))
        predicted = self.view.predicted_visible_scene_rect()
        self.view.show()
        self.pump()
        self.assert_same_rect(predicted, self.shown_rect())

    def test_a_saved_zoom_outside_the_zoom_limits_is_predicted_as_the_fitted_page(
        self,
    ):
        self.view.show()
        self.load(self.page("a"))
        for zoom in (1e-9, 1e6):
            with self.subTest(zoom_fac=zoom):
                self.view.hide()
                self.load(
                    self.page(
                        f"z{zoom}", zoom_fac=zoom, current_x=100.0, current_y=100.0
                    )
                )
                predicted = self.view.predicted_visible_scene_rect()
                self.view.show()
                self.pump()
                self.assert_same_rect(predicted, self.shown_rect())

    def test_the_load_mode_chosen_at_load_time_wins_over_a_later_camera_write(self):
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        page = self.page("b")
        self.load(page)
        page.zoom_fac, page.current_x, page.current_y = 0.5, 100.0, 100.0
        predicted = self.view.predicted_visible_scene_rect()
        self.view.show()
        self.pump()
        self.assert_same_rect(predicted, self.shown_rect())

    def test_nothing_is_predicted_before_the_load_geometry_is_ready(self):
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        self.load(self.page("b"))
        self.assertFalse(self.view.predicted_visible_scene_rect().isEmpty())
        self.view._load_geometry_ready = False
        self.assertTrue(self.view.predicted_visible_scene_rect().isEmpty())

    def test_an_invalid_scene_extent_is_not_predicted(self):
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        self.load(self.page("b"))
        with (
            mock.patch.object(
                self.view, "_page_reset_scene_rect", return_value=QtCore.QRectF()
            ),
            mock.patch.object(
                self.view._scene, "sceneRect", return_value=QtCore.QRectF()
            ),
        ):
            self.assertTrue(self.view.predicted_visible_scene_rect().isEmpty())

    def test_a_hidden_view_predicts_the_saved_camera(self):
        self.view.show()
        self.load(self.page("a"))
        for _ in range(5):
            self.view.zoom_in()
        self.pump()
        zoom, x, y = self.view.get_view_state()
        self.view.hide()
        self.load(self.page("b", zoom_fac=zoom, current_x=x, current_y=y))
        predicted = self.view.predicted_visible_scene_rect()
        self.view.show()
        self.pump()
        self.assert_same_rect(predicted, self.shown_rect())

    def test_the_prediction_uses_the_last_visible_viewport_size_not_a_hidden_resize(
        self,
    ):
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        self.view.resize(200, 100)
        QtWidgets.QApplication.sendEvent(
            self.view,
            QtGui.QResizeEvent(QtCore.QSize(200, 100), QtCore.QSize(400, 300)),
        )
        self.load(self.page("b"))
        predicted = self.view.predicted_visible_scene_rect()
        self.view.resize(400, 300)
        self.view.show()
        self.pump()
        self.assert_same_rect(predicted, self.shown_rect())

    def test_the_default_auto_zoom_is_not_predicted(self):
        self.view.set_default_auto_zoom_level(100)
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        self.load(self.page("b"))
        self.assertTrue(self.view.predicted_visible_scene_rect().isEmpty())

    def test_a_view_that_was_never_shown_is_not_predicted(self):
        self.load(self.page("a"))
        self.assertTrue(self.view.predicted_visible_scene_rect().isEmpty())

    def test_predicting_never_changes_the_view_or_the_pages_camera(self):
        self.view.show()
        self.load(self.page("a"))
        self.view.hide()
        page = self.page("b", zoom_fac=0.5, current_x=10.0, current_y=20.0)
        self.load(page)
        transform = self.view.transform()
        scrolls = (
            self.view.horizontalScrollBar().value(),
            self.view.verticalScrollBar().value(),
        )
        self.view.predicted_visible_scene_rect()
        self.assertEqual(self.view.transform(), transform)
        self.assertEqual(
            (
                self.view.horizontalScrollBar().value(),
                self.view.verticalScrollBar().value(),
            ),
            scrolls,
        )
        self.assertEqual(
            (page.zoom_fac, page.current_x, page.current_y), (0.5, 10.0, 20.0)
        )
