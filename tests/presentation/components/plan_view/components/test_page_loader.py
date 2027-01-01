import itertools
import math
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtGui import (
    QColor,
    QImage,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
)
from shiboken6 import delete

from ost_visualizer.application.dtos.render_result_dto import RenderResult
from ost_visualizer.application.interfaces.i_page_rendering_service import (
    IPageRenderingService,
)
from ost_visualizer.application.render_quality import (
    INTERACTIVE_PDF_RENDER_SCALE,
    baseline_render_scale,
)
from ost_visualizer.application.services.page_load_strategy_service import (
    PageLoadStrategyService,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.components.plan_view.components.graphics_items import (
    ImageBackgroundItem,
    TileGraphicsItem,
)
from ost_visualizer.presentation.components.plan_view.components.page_loader import (
    VISUAL_KIND_COMPOSITE,
    VISUAL_KIND_OVERLAY,
    VISUAL_KIND_PAGE,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.scene.plan_view_z_order import (
    FOREGROUND_OVERLAY_Z,
    PAGE_IMAGE_Z,
    PAGE_VISIBLE_FRAME_Z,
    PAPER_HIGHLIGHT_Z,
    TAKEOFF_BODY_Z,
)
from ost_visualizer.presentation.utils.image_show_mode import (
    SHOW_BOTH,
    SHOW_ORIGINAL,
    SHOW_OVERLAY,
)
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from ost_visualizer.presentation.visualization.pdf.render_priority import (
    RenderPriority,
)
from tests.helpers.call_recorder import bound_call_options
from tests.presentation.components.plan_view.overlay_support import (
    FakeAnnotationRenderer,
    FakeColorService,
    FakeLinearGeometry,
    FakeLoadCoordinator,
    FakeRenderingService,
    FakeTakeoffRenderer,
)
from tests.presentation.components.plan_view.visible_frame_support import (
    _visible_frame_context as _preferences_support__visible_frame_context,
    _visible_frame_lifecycle_view as _preferences_support__visible_frame_lifecycle_view,
    _visible_frame_result_image as _preferences_support__visible_frame_result_image,
)
from tests.presentation.dialogs.options.preference_support import (
    _app as _preferences_support__app,
)

_FIXTURE_CREDENTIAL = "token"
_FIXTURE_LOAD_1 = "load-1"
_FIXTURE_LOAD_2 = "load-2"
_FIXTURE_LOAD_CREDENTIAL = "load-token"
_FIXTURE_NEW_CREDENTIAL = "new-token"

_VISIBLE_FRAME_MIN_SCALE = 0.54

_BID = BidRef("a.mdb", "1")
_DRAWING_TINT = (255, 80, 80)
_PAGE_SCENE_RECT = QtCore.QRectF(0.0, 0.0, 1224.0, 1584.0)
_TURNED_PAGE_SCENE_RECT = QtCore.QRectF(-180.0, 180.0, 1584.0, 1224.0)
_OVERLAY = {
    "overlay_image_path": "overlay.pdf",
    "overlay_rect": (48.0, 24.0, 384.0, 480.0),
}
_OVERLAY_ONLY = {**_OVERLAY, "image_path": "", "image_show_mode": SHOW_OVERLAY}
_BOTH = {**_OVERLAY, "image_show_mode": SHOW_BOTH}


def _white_image(width, height):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0xFFFFFFFF)
    return image


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class PageLoaderPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def tearDown(self):
        self.app.processEvents()

    def _visible_frame_lifecycle_view(self, *args, **options):
        view = _preferences_support__visible_frame_lifecycle_view(*args, **options)
        self.addCleanup(delete, view._scene)
        return view

    def test_high_resolution_preference_uses_pdf_baseline(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._can_zoom_rerender = True
        view._disable_high_resolution_images = True
        view._current_page = None
        view._loaded_visual_kind = None
        view._pdf_width_pts = 0.0
        view._pdf_height_pts = 0.0
        self.assertEqual(
            view._target_base_raster_scale(1.0, view_m11=4.0),
            INTERACTIVE_PDF_RENDER_SCALE,
        )
        view._disable_high_resolution_images = False
        view._scene_scale = INTERACTIVE_PDF_RENDER_SCALE
        view._pdf_width_pts = 100.0
        view._pdf_height_pts = 100.0
        view._device_pixel_ratio = lambda: 1.0
        self.assertEqual(
            view._target_base_raster_scale(
                INTERACTIVE_PDF_RENDER_SCALE,
                view_m11=4.0,
            ),
            INTERACTIVE_PDF_RENDER_SCALE,
        )
        # A low zoom that would otherwise target the zoom floor (1.0) must
        # still resolve to the baseline only while the preference is on.
        view._scene_scale = 1.0
        self.assertEqual(view._target_base_raster_scale(1.0, view_m11=0.5), 1.0)
        view._disable_high_resolution_images = True
        self.assertEqual(
            view._target_base_raster_scale(1.0, view_m11=0.5),
            INTERACTIVE_PDF_RENDER_SCALE,
        )
        # Without zoom re-rendering the caller's default scale is used.
        view._disable_high_resolution_images = False
        view._can_zoom_rerender = False
        self.assertEqual(view._target_base_raster_scale(1.5, view_m11=4.0), 1.5)

    def test_high_resolution_frame_scale_includes_view_scale_and_device_pixel_ratio(
        self,
    ):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._scene_scale = INTERACTIVE_PDF_RENDER_SCALE
        view.MAX_ZOOM = 8.0
        view._device_pixel_ratio = lambda: 1.5
        self.assertEqual(view._compute_frame_scale(0.5), 2.25)
        self.assertEqual(view._compute_frame_scale(10.0), 36.0)
        self.assertEqual(view._compute_frame_scale(0.001), 0.1)

    def test_frame_scale_quantization_uses_stable_log_steps(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        self.assertEqual(view._quantize_frame_scale(0.75), 1.0)
        self.assertEqual(view._quantize_frame_scale(1.0), 1.0)
        self.assertEqual(view._quantize_frame_scale(2.0), 2.0)
        self.assertAlmostEqual(
            view._quantize_frame_scale(2.01),
            2.181,
            places=3,
        )

    def test_high_resolution_preference_disables_tiles(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        calls = []
        view._can_zoom_rerender = True
        view._disable_high_resolution_images = True
        view._current_page = object()
        view._loaded_visual_kind = None
        view._background_item = None
        view._overlay_move_original_rect = None
        view._clear_tiles = lambda: calls.append("clear")
        view._cancel_optional_base_correction = lambda: calls.append("cancel")
        view._update_tile_coverage(4.0)
        self.assertEqual(calls, ["clear", "cancel"])

    def test_overlay_pdf_item_keeps_scene_size_when_rendered_above_view_scale(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._current_rotation = 0
        view._current_flip_x = False
        view._current_flip_y = False
        view._background_item = view._white_canvas_item = None
        view._pdf_width_pts = 100.0
        view._pdf_height_pts = 100.0
        page = Page(
            uid="page-1",
            name="Page 1",
            overlay_image_path="overlay.pdf",
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(0.0, 0.0, 100.0 / 72.0 * 64.0, 100.0 / 72.0 * 64.0),
            image_show_mode=1,
        )
        pixmap = QtGui.QPixmap(400, 200)
        item = view._create_overlay_graphics_item(
            pixmap,
            page,
            view_scale=2.0,
            show_mode=1,
        )
        self.assertEqual(item.transform().m11(), 0.5)
        self.assertEqual(item.transform().m22(), 1.0)
        self.assertEqual(
            item.transformationMode(),
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )

    def test_the_overlay_turns_about_the_drawing_not_its_stored_size(self):
        for canvas, corner in (
            (None, (240.0, 280.0)),
            (QtWidgets.QGraphicsRectItem(0.0, 0.0, 240.0, 300.0), (240.0, 300.0)),
        ):
            with self.subTest(corner=corner):
                view = TakeoffPlanView.__new__(TakeoffPlanView)
                view._current_rotation = 180
                view._current_flip_x = view._current_flip_y = False
                view._background_item = None
                view._white_canvas_item = canvas
                view._pdf_width_pts = 120.0
                view._pdf_height_pts = 140.0
                page = Page(
                    uid="page-1",
                    name="Page 1",
                    overlay_image_path="overlay.pdf",
                    width_pts=100.0,
                    height_pts=100.0,
                    scale_factor1=0.1875,
                    scale_factor2=12.0,
                    overlay_rect=(0.0, 0.0, 100.0 / 72.0 * 64.0, 100.0 / 72.0 * 64.0),
                )
                transform = view._overlay_graphics_transform(page, 200, 200, 2.0)
                first = transform.map(QtCore.QPointF(0.0, 0.0))
                last = transform.map(QtCore.QPointF(200.0, 200.0))
                self.assertAlmostEqual(first.x(), corner[0])
                self.assertAlmostEqual(first.y(), corner[1])
                self.assertAlmostEqual(last.x(), corner[0] - 200.0)
                self.assertAlmostEqual(last.y(), corner[1] - 200.0)

    def test_overlay_item_uses_page_calibrated_coordinates(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._current_rotation = 0
        view._current_flip_x = False
        view._current_flip_y = False
        view._background_item = view._white_canvas_item = None
        view._pdf_width_pts = 42.0 * 72.0
        view._pdf_height_pts = 30.0 * 72.0
        page = Page(
            uid="6420",
            name="S3.0.pdf",
            overlay_image_path="overlay.pdf",
            width_pts=42.0 * 72.0,
            height_pts=30.0 * 72.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(-1.103146, 0.0, 2686.161423, 1919.474692),
            image_show_mode=1,
        )
        pixmap = QtGui.QPixmap(6048, 4320)
        item = view._create_overlay_graphics_item(
            pixmap,
            page,
            view_scale=3.0,
            show_mode=1,
        )
        transform = item.transform()
        self.assertAlmostEqual(transform.m31(), -3.72311775, places=5)
        self.assertAlmostEqual(transform.m32(), 0.0, places=5)
        self.assertAlmostEqual(transform.m11(), 1.498974, places=5)
        self.assertAlmostEqual(transform.m22(), 1.499590, places=5)

    def test_overlay_pdf_tiles_use_page_calibrated_coordinates(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._current_rotation = 0
        view._current_flip_x = False
        view._current_flip_y = False
        view._background_item = view._white_canvas_item = None
        view._pdf_width_pts = 42.0 * 72.0
        view._pdf_height_pts = 30.0 * 72.0
        view._scene_scale = 3.0
        view._overlay_pdf_width_pts = 42.0 * 72.0
        view._overlay_pdf_height_pts = 30.0 * 72.0
        view._current_page = Page(
            uid="6420",
            name="S3.0.pdf",
            overlay_image_path="overlay.pdf",
            width_pts=42.0 * 72.0,
            height_pts=30.0 * 72.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(-1.103146, 0.0, 2686.161423, 1919.474692),
            image_show_mode=2,
        )
        transform = view._overlay_pdf_tile_transform()
        self.assertAlmostEqual(transform.m31(), -3.72311775, places=5)
        self.assertAlmostEqual(transform.m32(), 0.0, places=5)
        self.assertAlmostEqual(transform.m11(), 0.999316, places=5)
        self.assertAlmostEqual(transform.m22(), 0.999726, places=5)

    def test_overlay_raster_item_keeps_default_transformation_mode(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._current_rotation = 0
        view._current_flip_x = False
        view._current_flip_y = False
        view._background_item = view._white_canvas_item = None
        view._pdf_width_pts = 100.0
        view._pdf_height_pts = 100.0
        page = Page(
            uid="page-1",
            name="Page 1",
            overlay_image_path="overlay.png",
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(0.0, 0.0, 100.0 / 72.0 * 64.0, 100.0 / 72.0 * 64.0),
            image_show_mode=1,
        )
        pixmap = QtGui.QPixmap(200, 200)
        item = view._create_overlay_graphics_item(
            pixmap,
            page,
            view_scale=2.0,
            show_mode=1,
        )
        self.assertEqual(
            item.transformationMode(),
            QtCore.Qt.TransformationMode.FastTransformation,
        )

    def test_visible_frame_placement_uses_returned_bitmap_size_without_stretch(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._scene = QtWidgets.QGraphicsScene()
        self.addCleanup(delete, view._scene)
        view._scene_scale = INTERACTIVE_PDF_RENDER_SCALE
        view._visible_frame_request_id = "frame-1"
        view._visible_frame_item = None
        view._background_item = None
        view._overlay_items = []
        view._white_canvas_item = None
        view._visible_frame_key = ("base",)
        view._visible_frame_kind = "base"
        view._visible_frame_scale = 0.0
        view._current_page = SimpleNamespace(layer_visible=True)
        view._current_load_token = _FIXTURE_LOAD_1
        view._current_render_identity = {"page": "page-1"}
        view._page_render_generation_id = 7
        view._overlay_move_normal_visuals_hidden = False
        view._overlay_move_suppresses_normal_tiles = lambda: False
        view._remove_tile_item = lambda _item: None
        view._get_page_transform = lambda _w, _h: QtGui.QTransform()
        image = QtGui.QImage(101, 83, QtGui.QImage.Format.Format_ARGB32)
        image.fill(0xFFFFFFFF)
        context = _preferences_support__visible_frame_context("base")
        view._on_visible_frame_loaded(
            RenderResult("frame-1", True, image, None),
            context,
            "load-1",
            {"page": "page-1"},
            7,
        )
        self.assertIsNotNone(view._visible_frame_item)
        rect = view._visible_frame_item.boundingRect()
        self.assertAlmostEqual(
            rect.x(),
            math.floor(10.4 * 3.25 + 0.5) / 3.25 * view._scene_scale,
        )
        self.assertAlmostEqual(
            rect.y(),
            math.floor(20.6 * 3.25 + 0.5) / 3.25 * view._scene_scale,
        )
        self.assertAlmostEqual(rect.width(), 101 * view._scene_scale / 3.25)
        self.assertAlmostEqual(rect.height(), 83 * view._scene_scale / 3.25)
        self.assertIsNone(view._visible_frame_request_id)
        self.assertEqual(view._visible_frame_item.zValue(), PAGE_VISIBLE_FRAME_Z)
        self.assertIs(view._visible_frame_item.scene(), view._scene)

    def test_visible_frame_quality_threshold_keeps_canonical_page_geometry(self):
        view = self._visible_frame_lifecycle_view()
        view._base_raster_scale = 1.0
        view._update_optional_base_coverage = lambda _view_m11, _generation_id: None
        view._scene.setSceneRect(QtCore.QRectF(0.0, 0.0, 200.0, 200.0))
        page_rect = QtCore.QRectF(view._background_item.sceneBoundingRect())
        page_pos = QtCore.QPointF(view._background_item.scenePos())
        scene_rect = QtCore.QRectF(view._scene.sceneRect())
        view_transform = QtGui.QTransform(view.transform())
        scroll_values = {"horizontal": 417, "vertical": 263}
        view.horizontalScrollBar = lambda: SimpleNamespace(
            value=lambda: scroll_values["horizontal"],
            setValue=lambda value: scroll_values.__setitem__("horizontal", value),
        )
        view.verticalScrollBar = lambda: SimpleNamespace(
            value=lambda: scroll_values["vertical"],
            setValue=lambda value: scroll_values.__setitem__("vertical", value),
        )
        initial_scroll_values = (
            view.horizontalScrollBar().value(),
            view.verticalScrollBar().value(),
        )
        for view_m11 in (0.50, 0.54, 0.56, 1.0, 2.0, 0.54) * 3:
            view._update_tile_coverage(view_m11)
            if view._visible_frame_request_id is not None:
                request_id, frame_options = view._rendering_service.frame_calls[-1]
                frame_options["callback"](
                    RenderResult(
                        request_id,
                        True,
                        _preferences_support__visible_frame_result_image(frame_options),
                        None,
                    )
                )
            self.assertEqual(view._background_item.scenePos(), page_pos)
            self.assertEqual(view._background_item.sceneBoundingRect(), page_rect)
            self.assertEqual(view._scene.sceneRect(), scene_rect)
            self.assertEqual(view.transform(), view_transform)
            self.assertEqual(
                (
                    view.horizontalScrollBar().value(),
                    view.verticalScrollBar().value(),
                ),
                initial_scroll_values,
            )
            self.assertEqual(
                view._visible_frame_item is not None,
                view_m11 > _VISIBLE_FRAME_MIN_SCALE,
            )
            if view._visible_frame_item is not None:
                self.assertEqual(view._visible_frame_item.scenePos(), page_pos)
                self.assertTrue(
                    page_rect.contains(view._visible_frame_item.sceneBoundingRect())
                )

    def test_mismatched_import_metadata_uses_native_geometry_across_zoom_cycles(self):
        view = self._visible_frame_lifecycle_view(
            source_size=(240.0, 160.0),
            stored_size=(280.0, 200.0),
        )
        view._base_raster_scale = 1.0
        view._update_optional_base_coverage = lambda _view_m11, _generation_id: None
        page_rect = QtCore.QRectF(view._background_item.sceneBoundingRect())
        self.assertEqual(page_rect, QtCore.QRectF(0.0, 0.0, 480.0, 320.0))
        self.assertNotEqual(page_rect.size(), QtCore.QSizeF(560.0, 400.0))
        _, context_width, context_height = view._current_page_scene_context()
        self.assertEqual((context_width, context_height), (480.0, 320.0))
        marker = view._scene.addRect(QtCore.QRectF(96.0, 64.0, 24.0, 16.0))
        marker_rect = QtCore.QRectF(marker.sceneBoundingRect())
        scroll_values = {"horizontal": 193, "vertical": 127}
        view.horizontalScrollBar = lambda: SimpleNamespace(
            value=lambda: scroll_values["horizontal"]
        )
        view.verticalScrollBar = lambda: SimpleNamespace(
            value=lambda: scroll_values["vertical"]
        )
        initial_scroll_values = (
            view.horizontalScrollBar().value(),
            view.verticalScrollBar().value(),
        )
        for view_m11 in (0.50, 0.54, 0.56, 1.0, 2.0, 0.54) * 3:
            view._update_tile_coverage(view_m11)
            if view._visible_frame_request_id is not None:
                request_id, frame_options = view._rendering_service.frame_calls[-1]
                self.assertLessEqual(
                    frame_options["frame"].x_pts + frame_options["frame"].w_pts,
                    240.0,
                )
                self.assertLessEqual(
                    frame_options["frame"].y_pts + frame_options["frame"].h_pts,
                    160.0,
                )
                frame_options["callback"](
                    RenderResult(
                        request_id,
                        True,
                        _preferences_support__visible_frame_result_image(frame_options),
                        None,
                    )
                )
            self.assertEqual(view._background_item.sceneBoundingRect(), page_rect)
            self.assertEqual(marker.sceneBoundingRect(), marker_rect)
            self.assertEqual(
                (
                    view.horizontalScrollBar().value(),
                    view.verticalScrollBar().value(),
                ),
                initial_scroll_values,
            )
            self.assertEqual(
                view._visible_frame_item is not None,
                view_m11 > _VISIBLE_FRAME_MIN_SCALE,
            )
            if view._visible_frame_item is not None:
                self.assertTrue(
                    page_rect.contains(view._visible_frame_item.sceneBoundingRect())
                )
        # The geometry guards above only run when frames were really requested.
        self.assertGreaterEqual(len(view._rendering_service.frame_calls), 3)

    def test_high_dpi_visible_frame_changes_sampling_not_logical_geometry(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._scene_scale = 2.0
        standard_context = _preferences_support__visible_frame_context("base")
        high_dpi_context = dict(standard_context)
        high_dpi_context["scale"] = standard_context["scale"] * 2.0
        standard = QtGui.QImage(101, 83, QtGui.QImage.Format.Format_ARGB32)
        high_dpi = QtGui.QImage(202, 166, QtGui.QImage.Format.Format_ARGB32)
        high_dpi.setDevicePixelRatio(2.0)
        standard_rect = view._visible_frame_local_rect(standard_context, standard)
        high_dpi_rect = view._visible_frame_local_rect(high_dpi_context, high_dpi)
        standard_item = TileGraphicsItem(
            standard,
            standard_rect,
            QtCore.QRectF(0.0, 0.0, 101.0, 83.0),
        )
        high_dpi_item = TileGraphicsItem(
            high_dpi,
            high_dpi_rect,
            QtCore.QRectF(0.0, 0.0, 202.0, 166.0),
        )
        self.assertEqual(high_dpi.devicePixelRatio(), 2.0)
        self.assertAlmostEqual(standard_rect.width(), 101 * 2.0 / 3.25)
        self.assertAlmostEqual(standard_rect.height(), 83 * 2.0 / 3.25)
        self.assertEqual(high_dpi_rect, standard_rect)
        self.assertEqual(high_dpi_item.boundingRect(), standard_item.boundingRect())

    def test_stale_visible_frame_cannot_replace_current_geometry(self):
        view = self._visible_frame_lifecycle_view()
        view._base_raster_scale = 1.0
        view._update_tile_coverage(0.56)
        stale_request_id, stale_options = view._rendering_service.frame_calls[-1]
        view._viewport_scene_rect = QtCore.QRectF(50.0, 50.0, 50.0, 50.0)
        view._update_tile_coverage(2.0)
        current_request_id, current_options = view._rendering_service.frame_calls[-1]
        stale_options["callback"](
            RenderResult(
                stale_request_id,
                True,
                _preferences_support__visible_frame_result_image(stale_options),
                None,
            )
        )
        self.assertIsNone(view._visible_frame_item)
        current_image = _preferences_support__visible_frame_result_image(
            current_options
        )
        current_options["callback"](
            RenderResult(
                current_request_id,
                True,
                current_image,
                None,
            )
        )
        self.assertEqual(
            view._visible_frame_item.sceneBoundingRect(),
            view._visible_frame_local_rect(
                {
                    "scale": current_options["scale"],
                    "frame_x_pts": current_options["frame"].x_pts,
                    "frame_y_pts": current_options["frame"].y_pts,
                },
                current_image,
            ),
        )
        self.assertTrue(
            view._background_item.sceneBoundingRect().contains(
                view._visible_frame_item.sceneBoundingRect()
            )
        )

    def test_visible_frame_placement_uses_renderer_half_pixel_origin(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._scene_scale = 2.0
        context = _preferences_support__visible_frame_context("base")
        context["scale"] = 2.0
        context["frame_x_pts"] = 10.25
        context["frame_y_pts"] = 20.25
        image = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        rect = view._visible_frame_local_rect(context, image)
        self.assertEqual(rect.x(), 21.0)
        self.assertEqual(rect.y(), 41.0)
        # Origins below the half-pixel boundary round down to the pixel grid.
        context["frame_x_pts"] = 10.2
        context["frame_y_pts"] = 20.2
        rect = view._visible_frame_local_rect(context, image)
        self.assertEqual(rect.x(), 20.0)
        self.assertEqual(rect.y(), 40.0)

    def test_visible_frame_keeps_low_res_background_visible_after_install(self):
        view = self._visible_frame_lifecycle_view()
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        self.assertIsNotNone(view._visible_frame_item)
        self.assertTrue(view._background_item.isVisible())
        self.assertLess(
            view._background_item.zValue(), view._visible_frame_item.zValue()
        )
        self.assertEqual(view._visible_frame_item.zValue(), PAGE_VISIBLE_FRAME_Z)
        self.assertTrue(view._visible_frame_item.isVisible())

    def test_both_mode_visible_frame_keeps_low_res_composite_background_visible(self):
        view = self._visible_frame_lifecycle_view(kind="composite")
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.composite_frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        self.assertIsNotNone(view._visible_frame_item)
        self.assertTrue(view._background_item.isVisible())
        self.assertLess(
            view._background_item.zValue(), view._visible_frame_item.zValue()
        )
        self.assertEqual(view._visible_frame_item.zValue(), PAGE_VISIBLE_FRAME_Z)
        self.assertTrue(view._visible_frame_item.isVisible())

    def test_overlay_only_visible_frame_stays_below_paper_highlight_band(self):
        view = self._visible_frame_lifecycle_view(kind="overlay")
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        self.assertIsNotNone(view._visible_frame_item)
        self.assertLess(view._visible_frame_item.zValue(), PAPER_HIGHLIGHT_Z)
        self.assertEqual(view._visible_frame_item.zValue(), PAGE_VISIBLE_FRAME_Z)
        self.assertIsNone(frame_options["tint_rgb"])

    def test_both_mode_overlay_visible_frame_uses_foreground_z_and_blue_tint(self):
        view = self._visible_frame_lifecycle_view(kind="overlay")
        view._current_page.image_show_mode = SHOW_BOTH
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        self.assertEqual(frame_options["file_path"], "overlay.pdf")
        self.assertEqual(frame_options["tint_rgb"], (80, 80, 255))
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        self.assertIsNotNone(view._visible_frame_item)
        self.assertEqual(view._visible_frame_item.zValue(), FOREGROUND_OVERLAY_Z)
        self.assertLess(view._visible_frame_item.zValue(), PAPER_HIGHLIGHT_Z)

    def test_both_mode_base_visible_frame_is_red_tinted_only_with_overlay(self):
        view = self._visible_frame_lifecycle_view()
        view._current_page.image_show_mode = SHOW_BOTH
        view._update_tile_coverage(4.0)
        _, frame_options = view._rendering_service.frame_calls[-1]
        self.assertEqual(frame_options["file_path"], "base.pdf")
        self.assertEqual(frame_options["tint_rgb"], (255, 80, 80))
        plain_view = self._visible_frame_lifecycle_view()
        plain_view._update_tile_coverage(4.0)
        _, plain_options = plain_view._rendering_service.frame_calls[-1]
        self.assertIsNone(plain_options["tint_rgb"])

    def test_visible_frame_reuses_current_buffered_coverage_on_small_scroll(self):
        view = self._visible_frame_lifecycle_view()
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        initial_item = view._visible_frame_item
        initial_key = view._visible_frame_key
        view._viewport_scene_rect = QtCore.QRectF(10.0, 0.0, 50.0, 50.0)
        view._update_tile_coverage(4.0)
        self.assertEqual(len(view._rendering_service.frame_calls), 1)
        self.assertIs(view._visible_frame_item, initial_item)
        self.assertEqual(view._visible_frame_key, initial_key)
        self.assertIsNone(view._visible_frame_request_id)
        self.assertEqual(view._rendering_service.cancelled_requests, [])

    def test_visible_frame_scroll_outside_coverage_replaces_only_after_success(self):
        view = self._visible_frame_lifecycle_view()
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        old_item = view._visible_frame_item
        view._viewport_scene_rect = QtCore.QRectF(80.0, 0.0, 50.0, 50.0)
        view._update_tile_coverage(4.0)
        self.assertEqual(len(view._rendering_service.frame_calls), 2)
        self.assertIs(view._visible_frame_item, old_item)
        self.assertIs(old_item.scene(), view._scene)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        self.assertIsNot(view._visible_frame_item, old_item)
        self.assertIsNone(old_item.scene())
        self.assertTrue(view._background_item.isVisible())

    def test_visible_frame_result_is_dropped_unless_pending_request_is_still_current(
        self,
    ):
        def invalidate_load_token(view):
            view._current_load_token = _FIXTURE_LOAD_2

        def advance_generation(view):
            view._page_render_generation_id += 1

        def replace_key(view):
            view._visible_frame_key = ("other",)

        def start_overlay_move(view):
            view._overlay_move_suppresses_normal_tiles = lambda: True

        for name, invalidate, request_cleared in (
            ("load token", invalidate_load_token, False),
            ("generation", advance_generation, True),
            ("key", replace_key, True),
            ("overlay move", start_overlay_move, True),
        ):
            with self.subTest(name):
                view = self._visible_frame_lifecycle_view()
                view._update_tile_coverage(4.0)
                request_id, frame_options = view._rendering_service.frame_calls[-1]
                self.assertIsNotNone(view._visible_frame_loading_token)
                invalidate(view)
                frame_options["callback"](
                    RenderResult(
                        request_id,
                        True,
                        _preferences_support__visible_frame_result_image(frame_options),
                        None,
                    )
                )
                self.assertIsNone(view._visible_frame_item)
                self.assertEqual(len(view._scene.items()), 1)
                self.assertIsNone(view._visible_frame_loading_token)
                self.assertEqual(
                    view._visible_frame_request_id is None, request_cleared
                )
                if request_cleared:
                    self.assertIsNone(view._pending_visible_frame_metadata)
                    self.assertIsNone(view._visible_frame_key)

    def test_visible_frame_pending_coverage_suppresses_duplicate_request(self):
        view = self._visible_frame_lifecycle_view()
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        view._viewport_scene_rect = QtCore.QRectF(80.0, 0.0, 50.0, 50.0)
        view._update_tile_coverage(4.0)
        self.assertEqual(len(view._rendering_service.frame_calls), 2)
        view._viewport_scene_rect = QtCore.QRectF(82.0, 0.0, 50.0, 50.0)
        view._update_tile_coverage(4.0)
        self.assertEqual(len(view._rendering_service.frame_calls), 2)
        self.assertEqual(
            view._visible_frame_request_id,
            view._rendering_service.frame_calls[-1][0],
        )
        self.assertEqual(view._rendering_service.cancelled_requests, [])

    def test_visible_frame_render_failure_keeps_old_frame_and_low_res_visible(self):
        view = self._visible_frame_lifecycle_view()
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(
                request_id,
                True,
                _preferences_support__visible_frame_result_image(frame_options),
                None,
            )
        )
        old_item = view._visible_frame_item
        old_key = view._visible_frame_key
        view._viewport_scene_rect = QtCore.QRectF(80.0, 0.0, 50.0, 50.0)
        view._update_tile_coverage(4.0)
        request_id, frame_options = view._rendering_service.frame_calls[-1]
        frame_options["callback"](
            RenderResult(request_id, False, None, "render failed")
        )
        self.assertIs(view._visible_frame_item, old_item)
        self.assertEqual(view._visible_frame_key, old_key)
        self.assertIsNone(view._visible_frame_request_id)
        self.assertIsNone(view._pending_visible_frame_metadata)
        self.assertTrue(view._background_item.isVisible())

    def test_overlay_only_pdf_zoom_requests_visible_overlay_frame(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        calls = []

        class FakeRenderingService:
            def __init__(self):
                self.frame_calls = []

            def render_frame_async(self, *args, **call_options):
                render_options = bound_call_options(
                    IPageRenderingService.render_frame_async, *args, **call_options
                )
                self.frame_calls.append(render_options)
                return "frame-request"

            def cancel_request(self, request_id):
                calls.append(("cancel", request_id))

        rendering_service = FakeRenderingService()
        view._current_page = Page(
            uid="page-1",
            name="Page 1",
            overlay_image_path="overlay.pdf",
            image_show_mode=1,
            width_pts=100.0,
            height_pts=100.0,
        )
        view._loaded_visual_kind = VISUAL_KIND_OVERLAY
        view._can_zoom_rerender = False
        view._disable_high_resolution_images = False
        view._pending_page_data = None
        view._base_raster_scale = 2.0
        view._base_raster_request_scale = 0.0
        view._base_correction_request_generation_id = 0
        view._page_render_generation_id = 0
        view._scene_scale = 2.0
        view._pdf_width_pts = 100.0
        view._pdf_height_pts = 100.0
        view._overlay_pdf_width_pts = 100.0
        view._overlay_pdf_height_pts = 100.0
        view._overlay_items = []
        view._white_canvas_item = None
        view._visible_frame_item = None
        view._visible_frame_request_id = None
        view._visible_frame_key = None
        view._visible_frame_metadata = None
        view._pending_visible_frame_metadata = None
        view._visible_frame_kind = None
        view._visible_frame_scale = 0.0
        view._background_item = None
        view._is_composite_mode = False
        view._current_rotation = 0
        view._current_flip_x = False
        view._current_flip_y = False
        view._current_load_token = _FIXTURE_LOAD_1
        view._current_render_identity = {"page": "page-1"}
        view._current_bid_ref = None
        view._overlay_move_normal_visuals_hidden = False
        view._rendering_service = rendering_service
        view._device_pixel_ratio = lambda: 1.0
        view._overlay_move_suppresses_normal_tiles = lambda: False
        view._cancel_optional_base_correction = lambda: calls.append("cancel_base")

        def QTransform():
            return QtGui.QTransform()

        view._overlay_pdf_tile_transform = QTransform
        view.mapToScene = lambda _rect: QtGui.QPolygonF(QtCore.QRectF(0, 0, 50, 50))
        view.viewport = lambda: SimpleNamespace(rect=lambda: QtCore.QRect(0, 0, 50, 50))
        view._update_tile_coverage(4.0)
        self.assertEqual(calls, ["cancel_base"])
        self.assertEqual(len(rendering_service.frame_calls), 1)
        call = rendering_service.frame_calls[0]
        self.assertEqual(call["file_path"], "overlay.pdf")
        self.assertEqual(call["page_index"], 0)
        self.assertEqual(call["scale"], 8.0)
        self.assertEqual(call["frame"].x_pts, 0.0)
        self.assertEqual(call["frame"].y_pts, 0.0)
        self.assertEqual(call["frame"].w_pts, 31.25)
        self.assertEqual(call["frame"].h_pts, 31.25)
        self.assertEqual(call["priority"], RenderPriority.VISIBLE_FRAME)
        self.assertIsNone(call["tint_rgb"])
        self.assertEqual(view._visible_frame_request_id, "frame-request")

    def test_both_mode_zoom_requests_composite_visible_frame(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        calls = []

        class FakeRenderingService:
            def __init__(self):
                self.composite_frame_calls = []

            def render_composite_frame_async(self, *args, **call_options):
                render_options = bound_call_options(
                    IPageRenderingService.render_composite_frame_async,
                    *args,
                    **call_options,
                )
                self.composite_frame_calls.append(render_options)
                return "composite-frame-request"

            def cancel_request(self, request_id):
                calls.append(("cancel", request_id))

        rendering_service = FakeRenderingService()
        view._current_page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=2,
            width_pts=100.0,
            height_pts=100.0,
        )
        view._loaded_visual_kind = VISUAL_KIND_COMPOSITE
        view._can_zoom_rerender = True
        view._disable_high_resolution_images = False
        view._base_raster_scale = 2.0
        view._base_raster_request_scale = 0.0
        view._base_correction_request_generation_id = 0
        view._page_render_generation_id = 0
        view._scene_scale = 2.0
        view._pdf_width_pts = 100.0
        view._pdf_height_pts = 100.0
        view._overlay_items = []
        view._white_canvas_item = None
        view._visible_frame_item = None
        view._visible_frame_request_id = None
        view._visible_frame_key = None
        view._visible_frame_metadata = None
        view._pending_visible_frame_metadata = None
        view._visible_frame_kind = None
        view._visible_frame_scale = 0.0
        view._background_item = None
        view._is_composite_mode = True
        view._current_rotation = 0
        view._current_flip_x = False
        view._current_flip_y = False
        view._current_load_token = _FIXTURE_LOAD_1
        view._current_render_identity = {"page": "page-1"}
        view._current_bid_ref = None
        view._overlay_move_normal_visuals_hidden = False
        view._rendering_service = rendering_service
        view._device_pixel_ratio = lambda: 1.0
        view._overlay_move_suppresses_normal_tiles = lambda: False
        view._cancel_optional_base_correction = lambda: calls.append("cancel_base")
        view.mapToScene = lambda _rect: QtGui.QPolygonF(QtCore.QRectF(0, 0, 50, 50))
        view.viewport = lambda: SimpleNamespace(rect=lambda: QtCore.QRect(0, 0, 50, 50))
        view._update_tile_coverage(4.0)
        self.assertEqual(calls, ["cancel_base"])
        self.assertEqual(len(rendering_service.composite_frame_calls), 1)
        call = rendering_service.composite_frame_calls[0]
        self.assertIs(call["page"], view._current_page)
        self.assertEqual(call["scale"], 8.0)
        self.assertEqual(call["rotation"], 0)
        self.assertEqual(call["frame"].x_pts, 0.0)
        self.assertEqual(call["frame"].y_pts, 0.0)
        self.assertEqual(call["frame"].w_pts, 31.25)
        self.assertEqual(call["frame"].h_pts, 31.25)
        self.assertEqual(call["priority"], RenderPriority.VISIBLE_FRAME)
        self.assertEqual(view._visible_frame_request_id, "composite-frame-request")

    def test_composite_visible_frame_key_changes_with_overlay_rect(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._current_page = Page(
            uid="page-1",
            name="Page 1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=2,
            width_pts=100.0,
            height_pts=100.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(0.0, 0.0, 88.888889, 88.888889),
        )
        view._loaded_visual_kind = VISUAL_KIND_COMPOSITE
        view._can_zoom_rerender = True
        view._scene_scale = 2.0
        view._pdf_width_pts = 100.0
        view._pdf_height_pts = 100.0
        view._is_composite_mode = True
        view._current_rotation = 0
        view._current_flip_x = False
        view._current_flip_y = False
        view._current_render_identity = {"page": "page-1"}
        view._overlay_rect_tuple = TakeoffPlanView._overlay_rect_tuple.__get__(
            view,
            TakeoffPlanView,
        )
        view._device_pixel_ratio = lambda: 1.0
        view.mapToScene = lambda _rect: QtGui.QPolygonF(QtCore.QRectF(0, 0, 50, 50))
        view.viewport = lambda: SimpleNamespace(rect=lambda: QtCore.QRect(0, 0, 50, 50))
        first_context = view._build_visible_frame_context(8.0)
        repeat_context = view._build_visible_frame_context(8.0)
        view._current_page.overlay_rect = (64.0, 32.0, 88.888889, 88.888889)
        second_context = view._build_visible_frame_context(8.0)
        view._current_page.overlay_rect = (0.0, 0.0, 88.888889, 88.888889)
        view._current_page.scale_factor1 = 0.125
        calibrated_context = view._build_visible_frame_context(8.0)
        self.assertIsNotNone(first_context)
        self.assertIsNotNone(second_context)
        self.assertIsNotNone(calibrated_context)
        self.assertEqual(first_context["key"], repeat_context["key"])
        self.assertEqual(first_context["identity"], repeat_context["identity"])
        self.assertNotEqual(first_context["key"], second_context["key"])
        self.assertNotEqual(first_context["key"], calibrated_context["key"])
        # Coverage reuse compares identity, so overlay edits must change it too.
        self.assertNotEqual(first_context["identity"], second_context["identity"])
        self.assertNotEqual(first_context["identity"], calibrated_context["identity"])
        self.assertIn((64.0, 32.0, 88.888889, 88.888889), second_context["key"][-1])

    def test_overlay_only_pdf_high_resolution_disabled_requests_low_scale_base(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        calls = []
        view._current_page = Page(
            uid="page-1",
            name="Page 1",
            overlay_image_path="overlay.pdf",
            image_show_mode=1,
            width_pts=100.0,
            height_pts=100.0,
        )
        view._loaded_visual_kind = VISUAL_KIND_OVERLAY
        view._can_zoom_rerender = False
        view._disable_high_resolution_images = True
        view._base_raster_scale = INTERACTIVE_PDF_RENDER_SCALE - 1.0
        view._scene_scale = 2.0
        view._overlay_move_original_rect = None
        view._clear_tiles = lambda: calls.append("clear")
        view._cancel_optional_base_correction = lambda: calls.append("cancel")
        view._advance_render_generation = lambda: 5
        view._request_optional_overlay_base_correction = lambda scale, generation: (
            calls.append(("overlay_base", scale, generation))
        )
        view._update_tile_coverage(4.0)
        self.assertEqual(
            calls,
            [
                "clear",
                "cancel",
                ("overlay_base", INTERACTIVE_PDF_RENDER_SCALE, 5),
            ],
        )

    def test_overlay_only_pdf_high_resolution_disabled_keeps_base_already_at_baseline(
        self,
    ):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        calls = []
        view._current_page = Page(
            uid="page-1",
            name="Page 1",
            overlay_image_path="overlay.pdf",
            image_show_mode=1,
            width_pts=100.0,
            height_pts=100.0,
        )
        view._loaded_visual_kind = VISUAL_KIND_OVERLAY
        view._can_zoom_rerender = False
        view._disable_high_resolution_images = True
        view._base_raster_scale = INTERACTIVE_PDF_RENDER_SCALE
        view._scene_scale = 2.0
        view._overlay_move_original_rect = None
        view._clear_tiles = lambda: calls.append("clear")
        view._cancel_optional_base_correction = lambda: calls.append("cancel")
        view._advance_render_generation = lambda: 5
        view._request_optional_overlay_base_correction = lambda scale, generation: (
            calls.append(("overlay_base", scale, generation))
        )
        view._update_tile_coverage(4.0)
        self.assertEqual(calls, ["clear", "cancel"])

    def test_failed_page_render_releases_pending_request_id(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        view._current_render_requests = ["req-1"]
        view._current_load_token = _FIXTURE_CREDENTIAL
        view._current_render_identity = {}
        view._pending_page_data = {
            "load_token": "token",
            "render_identity": {},
            "page": Page(uid="p1", name="P1", image_path="C:/plans/a.pdf"),
        }
        geometry_ready = []
        statuses = []
        view._mark_load_geometry_ready = lambda: geometry_ready.append(True)
        view._show_missing_page_file_status = lambda message, tooltip: statuses.append(
            (message, tooltip)
        )
        with self.assertLogs(
            "ost_visualizer.presentation.components.plan_view.components.page_loader",
            level="WARNING",
        ) as logs:
            data = view._resolve_pending_render(
                RenderResult(
                    request_id="req-1",
                    success=False,
                    image=None,
                    error="render failed",
                ),
                VISUAL_KIND_PAGE,
            )
        self.assertIsNone(data)
        self.assertEqual(view._current_render_requests, [])
        self.assertIsNone(view._pending_page_data)
        self.assertEqual(geometry_ready, [True])
        self.assertEqual(len(logs.records), 1)
        self.assertIn("render failed", logs.output[0])
        self.assertEqual(
            statuses,
            [
                (
                    "Page image/PDF was not found or could not be loaded: a.pdf.",
                    (
                        "Page image/PDF was not found or could not be loaded: a.pdf."
                        "\nC:/plans/a.pdf"
                    ),
                )
            ],
        )

    def test_failed_render_of_unknown_request_leaves_pending_load_untouched(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        pending = {"load_token": "token", "render_identity": {}}
        view._current_render_requests = ["req-1"]
        view._current_load_token = _FIXTURE_CREDENTIAL
        view._current_render_identity = {}
        view._pending_page_data = pending
        view._mark_load_geometry_ready = lambda: self.fail("geometry marked ready")
        view._show_missing_page_file_status = lambda *_args: self.fail("status shown")
        data = view._resolve_pending_render(
            RenderResult(
                request_id="old-req",
                success=False,
                image=None,
                error="render failed",
            ),
            VISUAL_KIND_PAGE,
        )
        self.assertIsNone(data)
        self.assertEqual(view._current_render_requests, ["req-1"])
        self.assertIs(view._pending_page_data, pending)

    def test_failed_render_from_superseded_load_does_not_report_missing_file(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        pending = {"load_token": "old-token", "render_identity": {}}
        view._current_render_requests = ["req-1"]
        view._current_load_token = _FIXTURE_NEW_CREDENTIAL
        view._current_render_identity = {}
        view._pending_page_data = pending
        view._mark_load_geometry_ready = lambda: self.fail("geometry marked ready")
        view._show_missing_page_file_status = lambda *_args: self.fail("status shown")
        with self.assertLogs(
            "ost_visualizer.presentation.components.plan_view.components.page_loader",
            level="WARNING",
        ):
            data = view._resolve_pending_render(
                RenderResult("req-1", False, None, "render failed"),
                VISUAL_KIND_PAGE,
            )
        self.assertIsNone(data)
        self.assertEqual(view._current_render_requests, [])
        self.assertIs(view._pending_page_data, pending)

    def test_failed_render_without_pending_load_does_not_report_missing_file(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_requests = ["req-1"]
        view._pending_page_data = None
        view._mark_load_geometry_ready = lambda: self.fail("geometry marked ready")
        view._show_missing_page_file_status = lambda *_args: self.fail("status shown")
        with self.assertLogs(
            "ost_visualizer.presentation.components.plan_view.components.page_loader",
            level="WARNING",
        ):
            data = view._resolve_pending_render(
                RenderResult("req-1", False, None, "render failed"),
                VISUAL_KIND_PAGE,
            )
        self.assertIsNone(data)
        self.assertEqual(view._current_render_requests, [])

    def test_successful_render_of_current_load_returns_pending_data(self):
        view = TakeoffPlanView.__new__(TakeoffPlanView)
        view._current_render_identity = None
        pending = {"load_token": "token", "render_identity": {"page": "p1"}}
        view._current_render_requests = ["req-1"]
        view._current_load_token = _FIXTURE_CREDENTIAL
        view._current_render_identity = {"page": "p1"}
        view._pending_page_data = pending
        image = QtGui.QImage(4, 4, QtGui.QImage.Format.Format_ARGB32)
        self.assertIs(
            view._resolve_pending_render(
                RenderResult("req-1", True, image, None), VISUAL_KIND_PAGE
            ),
            pending,
        )
        self.assertEqual(view._current_render_requests, [])
        view._current_render_requests = ["req-2"]
        view._current_render_identity = {"page": "p2"}
        self.assertIsNone(
            view._resolve_pending_render(
                RenderResult("req-2", True, image, None), VISUAL_KIND_PAGE
            )
        )
        self.assertEqual(view._current_render_requests, [])


class PlanViewInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def _visible_frame_context(self):
        return {
            "kind": "base",
            "page_uid": "p1",
            "file_path": "page.pdf",
            "page_index": 0,
            "scale": 4.0,
            "rotation": 0,
            "render_identity": {},
            "frame_x_pts": 0.0,
            "frame_y_pts": 0.0,
            "frame_w_pts": 100.0,
            "frame_h_pts": 100.0,
            "visible_x_pts": 0.0,
            "visible_y_pts": 0.0,
            "visible_w_pts": 100.0,
            "visible_h_pts": 100.0,
            "source_w_pts": 612.0,
            "source_h_pts": 792.0,
            "overlay_state_key": None,
            "identity": ("base", "p1"),
            "key": ("base", "page.pdf", 0, 4.0),
        }

    def _make_loading_bar_view(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="page.pdf",
            width_pts=612.0,
            height_pts=792.0,
        )
        self._install_page_canvas(view, page)
        view._current_load_token = _FIXTURE_LOAD_CREDENTIAL
        view._current_render_identity = {}
        return view

    def test_zoom_visible_frame_render_starts_and_completes_loading_bar(self):
        view = self._make_loading_bar_view()
        view._request_visible_frame(self._visible_frame_context())
        self.assertTrue(view._render_loading_bar.is_loading)
        request_id, request = view._rendering_service.frame_requests[-1]
        request["callback"](
            RenderResult(
                request_id,
                True,
                QImage(400, 400, QImage.Format.Format_ARGB32),
                None,
            )
        )
        QApplication.processEvents()
        self.assertFalse(view._render_loading_bar.is_loading)
        self.assertIsNotNone(view._visible_frame_item)
        view.cleanup()

    def test_failed_zoom_visible_frame_render_completes_loading_bar(self):
        view = self._make_loading_bar_view()
        view._request_visible_frame(self._visible_frame_context())
        self.assertTrue(view._render_loading_bar.is_loading)
        request_id, request = view._rendering_service.frame_requests[-1]
        request["callback"](RenderResult(request_id, False, None, "render failed"))
        QApplication.processEvents()
        self.assertFalse(view._render_loading_bar.is_loading)
        self.assertIsNone(view._visible_frame_item)
        self.assertIsNone(view._visible_frame_request_id)
        view.cleanup()

    def test_show_both_overlay_item_stays_between_base_tiles_and_highlights(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            width_pts=612.0,
            height_pts=792.0,
            overlay_image_path="overlay.pdf",
            overlay_rect=(0.0, 0.0, 544.0, 704.0),
            image_show_mode=SHOW_BOTH,
        )
        pixmap = QPixmap(100, 100)
        item = view._create_overlay_graphics_item(
            pixmap,
            page,
            view_scale=2.0,
            show_mode=SHOW_BOTH,
        )
        self.assertEqual(item.zValue(), FOREGROUND_OVERLAY_Z)
        self.assertGreater(item.zValue(), PAGE_VISIBLE_FRAME_Z)
        self.assertLess(item.zValue(), PAPER_HIGHLIGHT_Z)
        self.assertLess(item.zValue(), TAKEOFF_BODY_Z)
        view.cleanup()

    def test_overlay_only_item_stays_below_paper_highlight_band(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            width_pts=612.0,
            height_pts=792.0,
            overlay_image_path="overlay.pdf",
            overlay_rect=(0.0, 0.0, 544.0, 704.0),
            image_show_mode=SHOW_OVERLAY,
        )
        pixmap = QPixmap(100, 100)
        item = view._create_overlay_graphics_item(
            pixmap,
            page,
            view_scale=2.0,
            show_mode=SHOW_OVERLAY,
        )
        self.assertEqual(item.zValue(), PAGE_IMAGE_Z)
        self.assertLess(item.zValue(), PAPER_HIGHLIGHT_Z)
        view.cleanup()

    def test_show_both_optional_overlay_base_correction_is_rendered_unturned(self):
        view = self._make_plan_view()
        rendering_service = FakeRenderingService()
        view._rendering_service = rendering_service
        page = Page(
            uid="p1",
            name="P1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=2,
            width_pts=612.0,
            height_pts=792.0,
            rotation=90,
        )
        view._current_page = page
        view._current_bid_page_uid = "p1"
        view._current_rotation = page.rotation
        view._current_bid_ref = None
        view._current_load_token = _FIXTURE_LOAD_1
        view._current_render_identity = view._build_render_identity(page, None)
        view._scene_scale = 2.0
        view._base_raster_request_id = None
        view._base_raster_request_scale = 0.0
        view._base_correction_request_generation_id = 0
        view._request_optional_overlay_base_correction(
            base_raster_scale=3.0,
            generation_id=7,
        )
        self.assertEqual(len(rendering_service.overlay_requests), 1)
        call = rendering_service.overlay_requests[0][1]
        self.assertIs(call["page"], page)
        self.assertEqual(call["show_mode"], 2)
        self.assertEqual(call["rotation"], 0)
        self.assertEqual(call["render_scale"], 3.0)
        self.assertEqual(call["priority"], RenderPriority.OPTIONAL_BASE)
        self.assertEqual(
            view._base_raster_request_id, rendering_service.overlay_requests[0][0]
        )
        self.assertEqual(view._base_raster_request_scale, 3.0)
        self.assertEqual(view._base_correction_request_generation_id, 7)
        view.cleanup()

    def test_show_both_overlay_visible_frame_transform_matches_low_res_overlay_item(
        self,
    ):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=2,
            width_pts=612.0,
            height_pts=792.0,
            overlay_rect=(64.0, 32.0, 544.0, 704.0),
            overlay_rotation=0.1,
        )
        view._current_page = page
        view._current_bid_page_uid = "p1"
        view._scene_scale = 2.0
        view._loaded_visual_kind = VISUAL_KIND_OVERLAY
        view._overlay_pdf_width_pts = 612.0
        view._overlay_pdf_height_pts = 792.0
        low_res = view._create_overlay_graphics_item(
            QPixmap(1224, 1584),
            page,
            view_scale=2.0,
            show_mode=2,
        )
        tile = TileGraphicsItem(
            QImage(16, 16, QImage.Format.Format_ARGB32),
            QtCore.QRectF(0.0, 0.0, 1224.0, 1584.0),
            QtCore.QRectF(0.0, 0.0, 16.0, 16.0),
        )
        tile.setTransform(view._overlay_pdf_tile_transform())
        view._scene.addItem(low_res)
        view._scene.addItem(tile)
        low_rect = low_res.sceneBoundingRect()
        tile_rect = tile.sceneBoundingRect()
        self.assertAlmostEqual(tile_rect.x(), low_rect.x(), places=5)
        self.assertAlmostEqual(tile_rect.y(), low_rect.y(), places=5)
        self.assertAlmostEqual(tile_rect.width(), low_rect.width(), places=5)
        self.assertAlmostEqual(tile_rect.height(), low_rect.height(), places=5)
        view.cleanup()

    def test_show_both_cropped_overlay_visible_frame_maps_to_overlay_rect_subregion(
        self,
    ):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=2,
            width_pts=612.0,
            height_pts=792.0,
            scale_factor1=0.1875,
            scale_factor2=12.0,
            overlay_rect=(64.0, 32.0, 272.0, 352.0),
        )
        view._current_page = page
        view._current_bid_page_uid = "p1"
        view._scene_scale = 2.0
        view._loaded_visual_kind = VISUAL_KIND_OVERLAY
        view._overlay_pdf_width_pts = 612.0
        view._overlay_pdf_height_pts = 792.0
        local_rect = QtCore.QRectF(128.0, 128.0, 128.0, 128.0)
        source_rect = QtCore.QRectF(0.0, 0.0, 256.0, 256.0)
        tile = TileGraphicsItem(
            QImage(256, 256, QImage.Format.Format_ARGB32),
            local_rect,
            source_rect,
        )
        tile.setTransform(view._overlay_pdf_tile_transform())
        view._scene.addItem(tile)
        scene_rect = tile.sceneBoundingRect()
        self.assertAlmostEqual(scene_rect.x(), 208.0, places=5)
        self.assertAlmostEqual(scene_rect.y(), 136.0, places=5)
        self.assertAlmostEqual(scene_rect.width(), 64.0, places=5)
        self.assertAlmostEqual(scene_rect.height(), 64.0, places=5)
        self.assertEqual(source_rect, QtCore.QRectF(0.0, 0.0, 256.0, 256.0))
        view.cleanup()

    def test_page_result_keeps_white_canvas_behind_transparent_raster(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="page.pdf",
            width_pts=612.0,
            height_pts=792.0,
        )
        self._install_page_canvas(view, page)
        canvas = view._white_canvas_item
        image = QImage(20, 20, QImage.Format.Format_ARGB32)
        image.fill(0x00000000)
        view._apply_page_result(
            {
                "page": page,
                "show_mode": 0,
                "show_overlay": False,
                "rotation": 0,
                "view_scale": 2.0,
                "base_raster_scale": 2.0,
                "pdf_width_pts": 612.0,
                "pdf_height_pts": 792.0,
            },
            RenderResult("r1", True, image, None),
        )
        self.assertIs(view._white_canvas_item, canvas)
        self.assertIs(canvas.scene(), view._scene)
        self.assertLess(canvas.zValue(), view._background_item.zValue())
        self.assertEqual(canvas.rect(), QtCore.QRectF(0.0, 0.0, 1224.0, 1584.0))
        self.assertTrue(canvas.isVisible())
        self.assertEqual(view._loaded_visual_kind, VISUAL_KIND_PAGE)
        view.cleanup()

    def _page_result_case(self, rotation=0):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="page.pdf",
            width_pts=612.0,
            height_pts=792.0,
            rotation=rotation,
        )
        self._install_page_canvas(view, page)
        view._current_rotation = rotation
        image = QImage(20, 20, QImage.Format.Format_ARGB32)
        image.fill(0)
        data = {
            "page": page,
            "show_mode": 0,
            "show_overlay": False,
            "rotation": rotation,
            "view_scale": 2.0,
            "base_raster_scale": 2.0,
            "pdf_width_pts": 612.0,
            "pdf_height_pts": 792.0,
        }
        return view, data, image

    def test_page_results_turn_with_the_page_and_replace_the_previous_image(self):
        view, data, image = self._page_result_case(rotation=90)
        view._apply_page_result(data, RenderResult("r1", True, image, None))
        first = view._background_item
        self.assertEqual(
            first.mapToScene(QtCore.QPointF(0.0, 0.0)), QtCore.QPointF(-180.0, 1404.0)
        )
        self.assertEqual(
            first.sceneBoundingRect(), QtCore.QRectF(-180.0, 180.0, 1584.0, 1224.0)
        )
        view._apply_page_result(data, RenderResult("r2", True, image, None))
        self.assertIsNot(view._background_item, first)
        self.assertEqual(
            [
                item
                for item in view._scene.items()
                if isinstance(item, ImageBackgroundItem)
            ],
            [view._background_item],
        )
        view.cleanup()

    def test_deferred_composite_result_is_shown_only_on_reveal(self):
        view, data, image = self._page_result_case()
        data.update(load_token=_FIXTURE_LOAD_1, render_identity={})
        view._current_load_token = _FIXTURE_LOAD_1
        view._current_render_identity = {}
        view._pending_page_data = data
        view._current_render_requests.append("r1")
        view._load_geometry_ready = False
        view.set_page_visual_reveal_deferred(True)
        view._on_composite_loaded(RenderResult("r1", True, image, None))
        self.assertIsNone(view._background_item)
        self.assertTrue(view._load_geometry_ready)
        view.reveal_deferred_page_visual()
        self.assertIsNotNone(view._background_item)
        self.assertEqual(view._loaded_visual_kind, VISUAL_KIND_COMPOSITE)
        view.cleanup()

    def test_move_overlay_hides_late_normal_overlay_result_during_preview(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=2,
            width_pts=612.0,
            height_pts=792.0,
            overlay_rect=(0.0, 0.0, 544.0, 704.0),
        )
        self._install_page_canvas(view, page)
        preview_base = ImageBackgroundItem(
            QImage(20, 20, QImage.Format.Format_ARGB32),
            1224.0,
            1584.0,
        )
        preview_overlay = QGraphicsPixmapItem(QPixmap(20, 20))
        view._scene.addItem(preview_base)
        view._scene.addItem(preview_overlay)
        view._overlay_move_preview_base_item = preview_base
        view._overlay_move_preview_overlay_item = preview_overlay
        view._overlay_move_original_rect = page.overlay_rect
        view._overlay_move_preview_rect = page.overlay_rect
        view._hide_overlay_move_normal_visuals()
        view._set_overlay_move_preview_items_visible(True)
        late_overlay = QImage(20, 20, QImage.Format.Format_ARGB32)
        late_overlay.fill(QColor(80, 80, 255).rgba())
        view._apply_overlay_result(
            {
                "page": page,
                "view_scale": 2.0,
                "show_mode": 2,
                "overlay_render_scale": 2.0,
            },
            RenderResult("late-overlay", True, late_overlay, None),
        )
        self.assertEqual(len(view._overlay_items), 1)
        self.assertFalse(view._overlay_items[0].isVisible())
        self.assertTrue(preview_base.isVisible())
        self.assertTrue(preview_overlay.isVisible())
        view.cleanup()

    def test_an_overlay_render_keeps_the_exact_overlay_page_size(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=1,
            width_pts=612.0,
            height_pts=792.0,
            overlay_rect=(0.0, 0.0, 816.0, 1056.0),
        )
        self._install_page_canvas(view, page)
        view._overlay_pdf_width_pts = 1728.37
        view._overlay_pdf_height_pts = 1296.61
        for scale in (1.0, 1.37, 7.31):
            with self.subTest(scale=scale):
                rounded = QImage(
                    round(1728.37 * scale),
                    round(1296.61 * scale),
                    QImage.Format.Format_ARGB32,
                )
                view._apply_overlay_result(
                    {
                        "page": page,
                        "view_scale": 2.0,
                        "show_mode": 1,
                        "overlay_render_scale": scale,
                    },
                    RenderResult("overlay", True, rounded, None),
                )
                self.assertEqual(
                    view._overlay_tile_raster_dimensions(), (1728.37, 1296.61)
                )
        view.cleanup()

    def test_the_overlay_is_rendered_as_drawn_however_the_page_is_shown(self):
        view = self._make_plan_view()
        for rotation, flip_x, flip_y in itertools.product(
            (0, 90, 180, 270), (False, True), (False, True)
        ):
            with self.subTest(rotation=rotation, flip_x=flip_x, flip_y=flip_y):
                page = Page(
                    uid="p1",
                    name="P1",
                    overlay_image_path="overlay.pdf",
                    rotation=rotation,
                    flip_x=flip_x,
                    flip_y=flip_y,
                )
                view._current_page = page
                view._current_rotation = rotation
                view.load_overlay_async(page, 1, 1.0)
                _request, options = view._rendering_service.overlay_requests[-1]
                self.assertEqual(options["rotation"], 0)
                view._overlay_pdf_width_pts = 1728.37
                view._overlay_pdf_height_pts = 1296.61
                self.assertEqual(
                    view._overlay_tile_raster_dimensions(), (1728.37, 1296.61)
                )
        view.cleanup()

    def test_move_overlay_hides_late_composite_result_during_preview(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            image_path="base.pdf",
            overlay_image_path="overlay.pdf",
            image_show_mode=2,
            width_pts=612.0,
            height_pts=792.0,
            overlay_rect=(0.0, 0.0, 544.0, 704.0),
        )
        self._install_page_canvas(view, page)
        preview_base = ImageBackgroundItem(
            QImage(20, 20, QImage.Format.Format_ARGB32),
            1224.0,
            1584.0,
        )
        preview_overlay = QGraphicsPixmapItem(QPixmap(20, 20))
        view._scene.addItem(preview_base)
        view._scene.addItem(preview_overlay)
        view._overlay_move_preview_base_item = preview_base
        view._overlay_move_preview_overlay_item = preview_overlay
        view._overlay_move_original_rect = page.overlay_rect
        view._overlay_move_preview_rect = page.overlay_rect
        view._hide_overlay_move_normal_visuals()
        view._set_overlay_move_preview_items_visible(True)
        late_composite = QImage(20, 20, QImage.Format.Format_ARGB32)
        late_composite.fill(QColor(80, 80, 255).rgba())
        view._apply_composite_result(
            {
                "page": page,
                "pdf_width_pts": 612.0,
                "pdf_height_pts": 792.0,
                "base_raster_scale": 2.0,
                "rotation": 0,
            },
            RenderResult("late-composite", True, late_composite, None),
        )
        self.assertIsNotNone(view._background_item)
        self.assertFalse(view._background_item.isVisible())
        self.assertTrue(preview_base.isVisible())
        self.assertTrue(preview_overlay.isVisible())
        view.cleanup()

    def test_current_x_current_y_do_not_affect_overlay_placement(self):
        view = self._make_plan_view()
        page = Page(
            uid="p1",
            name="P1",
            width_pts=612.0,
            height_pts=792.0,
            overlay_image_path="overlay.png",
            overlay_rect=(0.0, 0.0, 544.0, 704.0),
            current_x=99999.0,
            current_y=99999.0,
        )
        view._scene_scale = 2.0
        pixmap = QPixmap(100, 100)
        item = view._create_overlay_graphics_item(
            pixmap,
            page,
            view_scale=2.0,
            show_mode=1,
        )
        self.assertAlmostEqual(item.transform().m31(), 0.0)
        self.assertAlmostEqual(item.transform().m32(), 0.0)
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


class _SeparateLoadCoordinator(FakeLoadCoordinator):
    def determine_load_strategy(self, page):
        strategy = super().determine_load_strategy(page)
        strategy.load_composite = False
        strategy.load_main = True
        return strategy


class _PageLoadFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    _make_plan_view = PlanViewInteractionTests._make_plan_view

    def _load(self, *, load_coordinator=None, **changes):
        values = {
            "uid": "p1",
            "name": "P1",
            "image_path": "base.pdf",
            "page_index": 3,
            "width_pts": 612.0,
            "height_pts": 792.0,
            "scale_factor1": 0.125,
            "scale_factor2": 12.0,
        }
        values.update(changes)
        page = Page(**values)
        view = self._make_plan_view(load_coordinator=load_coordinator)
        self.addCleanup(view.cleanup)
        view.resize(400, 300)
        view.show()
        QApplication.processEvents()
        self.service = view._rendering_service
        view.load_page(page, [], {}, {}, _BID)
        return view, page

    def _load_apart(self, **changes):
        return self._load(
            load_coordinator=_SeparateLoadCoordinator(), **{**_BOTH, **changes}
        )

    def _answer(self, call, image=None, *, success=True):
        request_id, options = call
        if image is None and success:
            image = _white_image(122, 158)
        options["callback"](
            RenderResult(request_id, success, image, None if success else "bad")
        )

    def _first_request(self):
        return (
            self.service.composite_requests
            or self.service.page_requests
            or self.service.overlay_requests
        )[-1]

    def _forget_requests(self, view):
        view._cancel_optional_base_correction()
        self.service.page_requests.clear()
        self.service.overlay_requests.clear()

    def _loaded(self, **changes):
        view, page = self._load(**changes)
        self._answer(self._first_request())
        self._forget_requests(view)
        return view, page

    def _loaded_apart(self, **changes):
        view, page = self._load_apart(**changes)
        self._answer(self.service.page_requests[-1])
        if self.service.overlay_requests:
            self._answer(self.service.overlay_requests[-1])
        self._forget_requests(view)
        return view, page

    def _corrected(self, **changes):
        view, page = self._loaded(**changes)
        view._base_raster_scale = 2.75
        self._zoom(view, 0.5)
        return view, page

    def _zoom(self, view, view_m11, center=None):
        view.setTransform(QtGui.QTransform.fromScale(view_m11, view_m11))
        if center is not None:
            view.centerOn(*center)
        view._update_tile_coverage(view_m11)

    def _answer_frame(self, call):
        options = call[1]
        frame = options["frame"]
        self._answer(
            call,
            _white_image(
                math.ceil(frame.w_pts * options["scale"]),
                math.ceil(frame.h_pts * options["scale"]),
            ),
        )

    def _seen(self, view):
        return view.mapToScene(view.viewport().rect()).boundingRect()


class OverlayPlacementTests(_PageLoadFixture):
    def test_an_overlay_is_turned_about_its_corner_by_rotation_and_deskew(self):
        view, page = self._load(
            overlay_rotation=0.2, deskew_rotation_overlay=0.05, **_OVERLAY_ONLY
        )
        self._answer(self.service.overlay_requests[-1], _white_image(200, 100))
        view._overlay_pdf_width_pts = 300.0
        view._overlay_pdf_height_pts = 400.0
        picture = view._overlay_items[0].transform()
        frame = view._overlay_pdf_tile_transform()
        x, y, width, height = page.overlay_rect_page_points()
        self.assertGreater(min(x, y, width, height), 0.0)
        cosine, sine = math.cos(0.25), math.sin(0.25)
        for across, down in ((0, 0), (1, 0), (0, 1), (1, 1)):
            expected_x = 2.0 * (x + across * width * cosine - down * height * sine)
            expected_y = 2.0 * (y + across * width * sine + down * height * cosine)
            for name, shown in (
                ("picture", picture.map(QtCore.QPointF(200 * across, 100 * down))),
                ("frame", frame.map(QtCore.QPointF(600 * across, 800 * down))),
            ):
                with self.subTest(name, corner=(across, down)):
                    self.assertAlmostEqual(shown.x(), expected_x, places=6)
                    self.assertAlmostEqual(shown.y(), expected_y, places=6)

    def test_an_overlay_frame_lies_on_the_turned_overlay(self):
        view, _ = self._loaded(
            overlay_rotation=0.2, deskew_rotation_overlay=0.05, **_OVERLAY_ONLY
        )
        view._overlay_pdf_width_pts = 300.0
        view._overlay_pdf_height_pts = 400.0
        self._zoom(view, 4.0)
        self._answer(self.service.frame_requests[-1])
        shown = view._visible_frame_item.transform()
        self.assertEqual(shown, view._overlay_pdf_tile_transform())
        self.assertFalse(shown.isIdentity())

    def test_an_overlay_placed_elsewhere_is_drawn_again(self):
        for name, value in (
            ("overlay_rect", (0.0, 0.0, 384.0, 480.0)),
            ("overlay_rotation", 0.1),
            ("deskew_rotation_overlay", 0.1),
            ("scale_factor1", 0.25),
        ):
            with self.subTest(name):
                view, page = self._loaded(**_OVERLAY_ONLY)
                reloads = []
                view._force_reload_current_page_visuals = lambda reloads=reloads: (
                    reloads.append(1) or True
                )
                page.overlay_rect = list(page.overlay_rect)
                view._update_tile_coverage(1.0)
                self.assertEqual(reloads, [])
                setattr(page, name, value)
                view._update_tile_coverage(1.0)
                self.assertEqual(reloads, [1])


class OverlayWithoutScaleTests(_PageLoadFixture):
    ZOOMS = (0.25, 1.0, 4.0, 16.0)

    def _assert_no_overlay(self, view):
        self.assertEqual(view._overlay_items, [])
        self.assertIsNone(view._visible_frame_item)
        self.assertEqual(
            [
                item
                for item in view._scene.items()
                if isinstance(item, (TileGraphicsItem, QGraphicsPixmapItem))
            ],
            [],
        )

    def test_an_overlay_without_a_scale_is_not_shown_at_any_zoom(self):
        for show_mode in (SHOW_OVERLAY, SHOW_BOTH):
            for scale in ((0.0, 12.0), (0.125, 0.0), (0.0, 0.0)):
                view, _ = self._loaded(
                    **{**_OVERLAY_ONLY, "image_show_mode": show_mode},
                    scale_factor1=scale[0],
                    scale_factor2=scale[1],
                )
                for view_m11 in (*self.ZOOMS, *reversed(self.ZOOMS)):
                    with self.subTest(mode=show_mode, scale=scale, zoom=view_m11):
                        self._zoom(view, view_m11)
                        self.assertEqual(self.service.frame_requests, [])
                        self._assert_no_overlay(view)

    def test_an_overlay_without_width_or_height_is_not_shown_at_any_zoom(self):
        for rect in ((48.0, 24.0, 0.0, 480.0), (48.0, 24.0, 384.0, 0.0)):
            view, _ = self._loaded(**{**_OVERLAY_ONLY, "overlay_rect": rect})
            for view_m11 in self.ZOOMS:
                with self.subTest(rect=rect, zoom=view_m11):
                    self._zoom(view, view_m11)
                    self.assertEqual(self.service.frame_requests, [])
                    self._assert_no_overlay(view)

    def test_an_overlay_returns_at_every_zoom_once_the_page_has_a_scale(self):
        for view_m11 in self.ZOOMS:
            with self.subTest(zoom=view_m11):
                view, page = self._loaded(**_OVERLAY_ONLY, scale_factor1=0.0)
                view._overlay_pdf_width_pts = 300.0
                view._overlay_pdf_height_pts = 400.0
                self._zoom(view, view_m11)
                page.scale_factor1 = 0.125
                view._update_tile_coverage(view_m11)
                self._answer(self.service.overlay_requests[-1])
                self._zoom(view, view_m11)
                (picture,) = view._overlay_items
                self.assertTrue(picture.isVisible())
                x, y, width, height = page.overlay_rect_page_points()
                expected = QtCore.QRectF(2 * x, 2 * y, 2 * width, 2 * height)
                self.assertEqual(picture.sceneBoundingRect(), expected)
                self.assertEqual(len(self.service.frame_requests), int(view_m11 > 1.0))
                for call in self.service.frame_requests:
                    self._answer_frame(call)
                    self.assertTrue(view._visible_frame_item.isVisible())
                    self.assertEqual(
                        view._visible_frame_item.transform(),
                        view._overlay_pdf_tile_transform(),
                    )

    def test_a_frame_that_arrives_after_the_scale_was_removed_is_not_shown(self):
        view, page = self._loaded(**_OVERLAY_ONLY)
        self._zoom(view, 4.0)
        call = self.service.frame_requests[-1]
        page.scale_factor1 = 0.0
        self._answer_frame(call)
        self.assertIsNone(view._visible_frame_item)
        view._update_tile_coverage(4.0)
        self._answer(self.service.overlay_requests[-1])
        self._zoom(view, 4.0)
        self.assertEqual(self.service.frame_requests, [call])
        self._assert_no_overlay(view)


class PageLoadRequestTests(_PageLoadFixture):
    def test_a_drawing_is_asked_for_with_the_page_settings(self):
        view, _ = self._load(invert=True, bitonal=True)
        request_id, options = self.service.page_requests[-1]
        self.assertEqual(
            [
                options[name]
                for name in ("file_path", "page_index", "rotation", "invert", "bitonal")
            ],
            ["base.pdf", 3, 0, True, True],
        )
        self.assertIsNone(options["tint_rgb"])
        self.assertEqual(options["priority"], RenderPriority.REQUIRED_PAGE)
        self.assertEqual(view._current_render_requests, [request_id])

    def test_a_composite_is_asked_for_and_shown_over_the_whole_page(self):
        view, page = self._load(**_BOTH)
        request_id, options = self.service.composite_requests[-1]
        self.assertIs(options["page"], page)
        self.assertEqual((options["bid_ref"], options["rotation"]), (_BID, 0))
        self.assertEqual(options["priority"], RenderPriority.REQUIRED_PAGE)
        self.assertEqual(view._current_render_requests, [request_id])
        self.assertIsNone(view._loaded_visual_kind)
        self._answer((request_id, options))
        self.assertEqual(view._loaded_visual_kind, VISUAL_KIND_COMPOSITE)
        self.assertEqual(view._base_raster_scale, options["render_scale"])
        self.assertIsNone(view._pending_page_data)
        self.assertEqual(view._background_item.sceneBoundingRect(), _PAGE_SCENE_RECT)
        self.assertIs(view._background_item.scene(), view._scene)
        self.assertTrue(view._background_item.isVisible())

    def test_a_page_that_hides_its_overlay_loads_only_the_drawing(self):
        view, _ = self._load(**_OVERLAY)
        call = self.service.page_requests[-1]
        self._answer(call)
        self.assertEqual(view._loaded_visual_kind, VISUAL_KIND_PAGE)
        self.assertEqual(self.service.overlay_requests, [])
        self.assertIsNone(view._pending_page_data)
        self.assertEqual(view._background_item.sceneBoundingRect(), _PAGE_SCENE_RECT)
        self.assertEqual(view._base_raster_scale, call[1]["scale"])

    def test_both_drawings_are_loaded_one_after_the_other(self):
        view, page = self._load_apart()
        self._answer(self.service.page_requests[-1])
        self.assertEqual(len(self.service.overlay_requests), 1)
        request_id, options = self.service.overlay_requests[-1]
        self.assertIs(options["page"], page)
        self.assertEqual((options["show_mode"], options["rotation"]), (SHOW_BOTH, 0))
        self.assertEqual(options["priority"], RenderPriority.REQUIRED_PAGE)
        self.assertEqual(options["render_scale"], baseline_render_scale(is_pdf=True))
        self.assertIsNotNone(view._pending_page_data)
        self._answer((request_id, options))
        self.assertIsNone(view._pending_page_data)
        self.assertEqual(len(view._overlay_items), 1)
        self.assertIs(view._overlay_items[0].scene(), view._scene)
        self.assertIsNotNone(view._background_item)
        self.assertEqual(view._loaded_visual_kind, VISUAL_KIND_OVERLAY)

    def test_only_a_drawing_under_a_shown_overlay_is_tinted(self):
        for changes, tint in (
            ({}, _DRAWING_TINT),
            ({"overlay_image_path": ""}, None),
            ({"image_show_mode": SHOW_ORIGINAL}, None),
        ):
            with self.subTest(changes):
                view, _ = self._load_apart(**changes)
                self._answer(self.service.page_requests[-1])
                view._request_optional_base_correction(1.0, 1)
                self.assertEqual(
                    [call[1]["tint_rgb"] for call in self.service.page_requests],
                    [tint, tint],
                )
                if tint is None:
                    self._zoom(view, 4.0)
                    self.assertIsNone(self.service.frame_requests[-1][1]["tint_rgb"])

    def test_an_image_file_overlay_is_drawn_at_the_scale_of_images(self):
        view, _ = self._load_apart(overlay_image_path="overlay.png")
        self._answer(self.service.page_requests[-1])
        call = self.service.overlay_requests[-1]
        self.assertEqual(call[1]["render_scale"], baseline_render_scale(is_pdf=False))
        self.assertNotEqual(
            baseline_render_scale(is_pdf=False), baseline_render_scale(is_pdf=True)
        )
        self._answer(call)
        self._zoom(view, 4.0)
        self.assertEqual(
            [call[1]["file_path"] for call in self.service.frame_requests],
            ["base.pdf"],
        )

    def test_an_image_file_page_has_the_size_of_the_image(self):
        view, _ = self._loaded(image_path="base.png")
        self.assertEqual(
            view._background_item.sceneBoundingRect(),
            QtCore.QRectF(0.0, 0.0, 122.0, 158.0),
        )

    def test_a_loaded_page_clears_the_missing_file_note(self):
        for changes in ({}, _OVERLAY_ONLY, _BOTH):
            with self.subTest(changes):
                view, _ = self._load(**changes)
                cleared = []
                view._clear_missing_page_file_status = lambda cleared=cleared: (
                    cleared.append(1)
                )
                self._answer(self._first_request())
                self.assertTrue(cleared)

    def test_a_failed_or_late_picture_is_answered_without_showing_anything(self):
        for changes in ({}, _OVERLAY_ONLY, _BOTH):
            for late in (False, True):
                with self.subTest(changes, late=late):
                    view, _ = self._load(**changes)
                    call = self._first_request()
                    if late:
                        view._current_load_token = _FIXTURE_NEW_CREDENTIAL
                    self._answer(call, success=late)
                    self.assertIsNone(view._loaded_visual_kind)
                    self.assertFalse(view._has_loaded_page_visual_items())

    def test_the_paper_has_the_colour_of_the_page_settings(self):
        for changes in ({"invert": True}, {"invert": True, "bitonal": True}, {}):
            with self.subTest(changes):
                view, _ = self._loaded(**_OVERLAY_ONLY, **changes)
                self.assertEqual(
                    view._white_canvas_item.brush().color(), view._page_canvas_color()
                )

    def _load_scan(self, size, **changes):
        sizes = SimpleNamespace(get_page_size=lambda _path, _index: size)
        return self._load(
            load_coordinator=PageLoadStrategyService(sizes),
            image_path="scan.tif",
            width_pts=size[0],
            height_pts=size[1],
            **changes,
        )

    def test_a_reduced_picture_of_a_scan_is_stretched_over_the_whole_page(self):
        for changes in ({}, _BOTH):
            with self.subTest(changes):
                view, _ = self._load_scan((7200.0, 6001.0), **changes)
                self._answer(self._first_request(), _white_image(541, 451))
                self.assertLess(view._base_raster_scale, 1.0)
                self.assertEqual(
                    view._background_item.sceneBoundingRect(),
                    QtCore.QRectF(0.0, 0.0, 7200.0, 6001.0),
                )

    def test_a_scan_is_never_enlarged_when_high_resolution_is_off(self):
        view, _ = self._load_scan((1728.0, 1296.0))
        view._disable_high_resolution_images = True
        self.assertEqual(view._target_base_raster_scale(1.0), 1.0)

    def test_an_answer_without_a_picture_shows_nothing(self):
        view, _ = self._load()
        request_id, options = self._first_request()
        options["callback"](RenderResult(request_id, True, None, None))
        self.assertIsNone(view._background_item)
        self.assertIsNone(view._pending_page_data)

    def test_an_answer_after_the_load_was_dropped_shows_nothing(self):
        view, _ = self._load()
        view._pending_page_data = None
        self._answer(self._first_request())
        self.assertIsNone(view._background_item)


class SharpFrameTests(_PageLoadFixture):
    def test_a_frame_reaches_past_the_view_but_not_past_the_page(self):
        view, _ = self._loaded()
        self._zoom(view, 4.0, (600.0, 800.0))
        context = view._build_visible_frame_context(8.0)
        seen = self._seen(view)
        self.assertAlmostEqual(context["visible_x_pts"], seen.x() / 2.0)
        self.assertAlmostEqual(context["visible_y_pts"], seen.y() / 2.0)
        self.assertLess(context["frame_x_pts"], seen.left() / 2.0)
        self.assertLess(context["frame_y_pts"], seen.top() / 2.0)
        self.assertGreater(
            context["frame_x_pts"] + context["frame_w_pts"], seen.right() / 2.0
        )
        self.assertGreater(
            context["frame_y_pts"] + context["frame_h_pts"], seen.bottom() / 2.0
        )
        self.assertEqual(
            [
                context[name]
                for name in ("kind", "file_path", "page_index", "rotation", "page_uid")
            ],
            ["base", "base.pdf", 3, 0, "p1"],
        )
        for corner in ((0.0, 0.0), (1224.0, 1584.0)):
            with self.subTest(corner):
                view.centerOn(*corner)
                context = view._build_visible_frame_context(8.0)
                self.assertGreaterEqual(context["frame_x_pts"], 0.0)
                self.assertGreaterEqual(context["frame_y_pts"], 0.0)
                self.assertLessEqual(
                    context["frame_x_pts"] + context["frame_w_pts"], 612.0 + 1e-9
                )
                self.assertLessEqual(
                    context["frame_y_pts"] + context["frame_h_pts"], 792.0 + 1e-9
                )

    def test_a_view_beside_the_page_gets_no_frame(self):
        view, _ = self._loaded()
        view.setTransform(QtGui.QTransform.fromScale(4.0, 4.0))
        self.assertIsNone(view._build_visible_frame_context(0.0))
        view.setSceneRect(-20000.0, -20000.0, 40000.0, 40000.0)
        view.centerOn(-9000.0, -9000.0)
        self.assertIsNone(view._build_visible_frame_context(8.0))

    def test_a_frame_of_a_turned_or_mirrored_page_lies_under_the_view(self):
        for changes in (
            {"rotation": 90},
            {"rotation": 180},
            {"rotation": 270},
            {"flip_x": True},
            {"flip_y": True, "rotation": 90},
        ):
            with self.subTest(changes):
                view, _ = self._loaded(**changes)
                self._zoom(view, 4.0, (300.0, 400.0))
                call = self.service.frame_requests[-1]
                self.assertEqual(call[1]["rotation"], 0)
                self._answer_frame(call)
                shown = view._visible_frame_item.sceneBoundingRect()
                page_rect = view._background_item.sceneBoundingRect()
                self.assertTrue(shown.adjusted(-1, -1, 1, 1).contains(self._seen(view)))
                self.assertTrue(page_rect.adjusted(-1, -1, 1, 1).contains(shown))

    def test_a_composite_and_its_frame_turn_with_the_page(self):
        view, _ = self._loaded(rotation=90, **_BOTH)
        self.assertEqual(
            view._background_item.sceneBoundingRect(), _TURNED_PAGE_SCENE_RECT
        )
        self._zoom(view, 4.0, (1000.0, 300.0))
        self._answer_frame(self.service.composite_frame_requests[-1])
        shown = view._visible_frame_item.sceneBoundingRect()
        self.assertTrue(shown.adjusted(-1, -1, 1, 1).contains(self._seen(view)))

    def test_a_frame_is_asked_for_with_the_page_settings(self):
        view, _ = self._loaded(invert=True, bitonal=True)
        self._zoom(view, 4.0)
        options = self.service.frame_requests[-1][1]
        self.assertEqual((options["invert"], options["bitonal"]), (True, True))

    def test_zooming_further_in_asks_for_a_sharper_frame(self):
        view, _ = self._loaded()
        self._zoom(view, 4.0)
        self._answer(self.service.frame_requests[-1])
        self._zoom(view, 8.0)
        self.assertEqual(
            [call[1]["scale"] for call in self.service.frame_requests], [8.0, 16.0]
        )

    def test_leaving_the_covered_area_on_any_side_asks_for_a_new_frame(self):
        view, _ = self._loaded()
        self._zoom(view, 4.0, (600.0, 800.0))
        self._answer(self.service.frame_requests[-1])
        seen = self._seen(view)
        for across, down in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            for part, new_frames in ((0.2, 0), (0.35, 1)):
                with self.subTest(side=(across, down), part=part):
                    count = len(self.service.frame_requests)
                    self._zoom(
                        view,
                        4.0,
                        (
                            600.0 + across * part * seen.width(),
                            800.0 + down * part * seen.height(),
                        ),
                    )
                    self.assertEqual(
                        len(self.service.frame_requests) - count, new_frames
                    )
                    self._zoom(view, 4.0, (600.0, 800.0))
                    self.assertIsNone(view._visible_frame_request_id)

    def test_a_frame_at_the_edge_of_the_page_is_used_again(self):
        view, _ = self._loaded()
        for corner in ((0.0, 0.0), (1224.0, 1584.0)):
            with self.subTest(corner):
                self._zoom(view, 4.0, corner)
                self._answer(self.service.frame_requests[-1])
                count = len(self.service.frame_requests)
                view._update_tile_coverage(4.0)
                self.assertEqual(len(self.service.frame_requests), count)

    def test_going_back_drops_the_waiting_frame_and_keeps_the_shown_one(self):
        view, _ = self._loaded()
        self._zoom(view, 4.0, (600.0, 800.0))
        self._answer(self.service.frame_requests[-1])

        def state():
            return (
                view._visible_frame_key,
                view._visible_frame_kind,
                view._visible_frame_scale,
            )

        shown = state()
        self._zoom(view, 4.0, (100.0, 100.0))
        first = view._visible_frame_request_id
        self._zoom(view, 4.0, (1100.0, 1500.0))
        second = view._visible_frame_request_id
        self.assertIn(first, self.service.cancelled_requests)
        self._zoom(view, 4.0, (600.0, 800.0))
        self.assertIn(second, self.service.cancelled_requests)
        self.assertEqual(state(), shown)
        self.assertFalse(view._render_loading_bar.is_loading)

    def test_a_page_drawn_again_while_zoomed_in_gets_its_frame(self):
        view, _ = self._loaded()
        self._zoom(view, 4.0)
        self._answer(self.service.frame_requests[-1])
        self.assertTrue(view._force_reload_current_page_visuals())
        count = len(self.service.frame_requests)
        self._answer(self.service.page_requests[-1])
        self.assertEqual(len(self.service.frame_requests), count + 1)

    def test_an_image_file_overlay_alone_gets_no_frame(self):
        view, _ = self._loaded(**{**_OVERLAY_ONLY, "overlay_image_path": "overlay.png"})
        self._zoom(view, 4.0)
        self.assertEqual(self.service.frame_requests, [])
        self.assertEqual(self.service.overlay_requests, [])

    def test_nothing_sharp_is_asked_for_while_the_overlay_is_moved(self):
        view, page = self._loaded(**_OVERLAY)
        self._zoom(view, 4.0)
        self._answer(self.service.frame_requests[-1])
        view._overlay_move_original_rect = page.overlay_rect
        count = len(self.service.frame_requests)
        self._zoom(view, 8.0)
        self.assertEqual(len(self.service.frame_requests), count)
        self.assertIsNone(view._visible_frame_item)

    def _covered_by_a_paint(self, view, covered):
        covered.clear()
        viewport = view.viewport()
        QApplication.sendEvent(viewport, QtGui.QPaintEvent(viewport.rect()))
        return covered[-1]

    def test_only_a_picture_fully_under_the_sharp_frame_is_skipped(self):
        for changes in ({}, _OVERLAY_ONLY):
            with self.subTest(changes):
                view, _ = self._loaded(**changes)
                item = (view._overlay_items or [view._background_item])[0]
                covered = []
                item.set_covered_widget = covered.append
                self.assertIsNone(self._covered_by_a_paint(view, covered))
                self._zoom(view, 4.0, (400.0, 400.0))
                self.assertIsNone(self._covered_by_a_paint(view, covered))
                view._overlay_pdf_tile_transform = QtGui.QTransform
                self._answer_frame(self.service.frame_requests[-1])
                viewport = view.viewport()
                self.assertIs(self._covered_by_a_paint(view, covered), viewport)
                for name in (
                    "_overlay_move_normal_visuals_hidden",
                    "_defer_page_visual_reveal",
                ):
                    setattr(view, name, True)
                    self.assertIsNone(self._covered_by_a_paint(view, covered), name)
                    setattr(view, name, False)
                view._visible_frame_item.setVisible(False)
                self.assertIsNone(self._covered_by_a_paint(view, covered))
                view._visible_frame_item.setVisible(True)
                self.assertIs(self._covered_by_a_paint(view, covered), viewport)
                view.centerOn(1000.0, 1000.0)
                self.assertIsNone(self._covered_by_a_paint(view, covered))

    def test_an_overlay_frame_over_both_drawings_hides_neither(self):
        view, _ = self._loaded_apart()
        self._zoom(view, 4.0, (400.0, 400.0))
        call = self.service.frame_requests[-1]
        self.assertEqual(call[1]["file_path"], "overlay.pdf")
        view._overlay_pdf_tile_transform = QtGui.QTransform
        self._answer_frame(call)
        self.assertIsNone(view._low_res_layer_covered_by_frame())


class PageCorrectionTests(_PageLoadFixture):
    def test_a_page_picture_in_a_better_scale_is_asked_for_and_shown(self):
        view, _ = self._corrected(invert=True, bitonal=True)
        self.assertEqual(len(self.service.page_requests), 1)
        call = self.service.page_requests[-1]
        self.assertEqual(
            [
                call[1][name]
                for name in ("file_path", "page_index", "scale", "rotation")
            ],
            ["base.pdf", 3, 1.0, 0],
        )
        self.assertEqual((call[1]["invert"], call[1]["bitonal"]), (True, True))
        self.assertEqual(call[1]["priority"], RenderPriority.OPTIONAL_BASE)
        old = view._background_item
        self._answer(call)
        self.assertIsNot(view._background_item, old)
        self.assertEqual(view._background_item.sceneBoundingRect(), _PAGE_SCENE_RECT)
        self.assertEqual(view._base_raster_scale, 1.0)
        self.assertIsNone(view._base_raster_request_id)
        self._zoom(view, 0.5)
        self.assertEqual(len(self.service.page_requests), 1)

    def test_a_corrected_picture_turns_with_the_page(self):
        view, _ = self._corrected(rotation=90)
        self._answer(self.service.page_requests[-1])
        self.assertEqual(
            view._background_item.sceneBoundingRect(), _TURNED_PAGE_SCENE_RECT
        )

    def test_the_overlay_picture_is_corrected_too(self):
        view, page = self._corrected(rotation=90, **_OVERLAY_ONLY)
        self.assertEqual(len(self.service.overlay_requests), 1)
        call = self.service.overlay_requests[-1]
        self.assertIs(call[1]["page"], page)
        self.assertEqual(
            [call[1][name] for name in ("show_mode", "rotation", "render_scale")],
            [SHOW_OVERLAY, 0, 1.0],
        )
        self.assertEqual(call[1]["priority"], RenderPriority.OPTIONAL_BASE)
        old = view._overlay_items[0]
        self._answer(call)
        self.assertEqual(len(view._overlay_items), 1)
        self.assertIsNot(view._overlay_items[0], old)
        self.assertEqual(view._base_raster_scale, 1.0)
        self._zoom(view, 0.5)
        self.assertEqual(len(self.service.overlay_requests), 1)

    def test_a_correction_that_is_late_or_failed_is_not_used(self):
        def replace_load(view):
            view._current_load_token = _FIXTURE_NEW_CREDENTIAL

        def advance_generation(view):
            view._advance_render_generation()

        def close_page(view):
            view._current_page = None

        for name, spoil, success in (
            ("failed", lambda _view: None, False),
            ("other load", replace_load, True),
            ("newer drawing", advance_generation, True),
            ("page closed", close_page, True),
        ):
            for changes in ({}, _OVERLAY_ONLY):
                with self.subTest(name, changes=changes):
                    view, _ = self._corrected(**changes)
                    call = self._first_request()
                    self.assertEqual(call[0], view._base_raster_request_id)
                    shown = (view._background_item, *view._overlay_items)
                    spoil(view)
                    self._answer(call, success=success)
                    self.assertEqual(
                        (view._background_item, *view._overlay_items), shown
                    )
                    self.assertEqual(view._base_raster_scale, 2.75)
                    self.assertIsNone(view._base_raster_request_id)
                    self.assertEqual(view._base_raster_request_scale, 0.0)

    def test_an_answer_to_a_replaced_correction_is_ignored(self):
        for changes in ({}, _OVERLAY_ONLY):
            with self.subTest(changes):
                view, _ = self._corrected(**changes)
                first = self._first_request()
                self._zoom(view, 0.6)
                second = self._first_request()
                self.assertNotEqual(first[0], second[0])
                self.assertIn(first[0], self.service.cancelled_requests)
                self._answer(first)
                self.assertEqual(view._base_raster_scale, 2.75)
                self.assertEqual(view._base_raster_request_id, second[0])

    def test_zooming_in_to_a_sharp_frame_cancels_the_waiting_correction(self):
        view, _ = self._corrected()
        waiting = view._base_raster_request_id
        self.assertIsNotNone(waiting)
        self._zoom(view, 4.0)
        self.assertIn(waiting, self.service.cancelled_requests)
        self.assertIsNone(view._base_raster_request_id)
        self.assertEqual(len(self.service.frame_requests), 1)

    def test_a_correction_for_a_hidden_layer_stays_hidden(self):
        view, page = self._corrected()
        page.layer_visible = False
        self._answer(self.service.page_requests[-1])
        self.assertFalse(view._background_item.isVisible())

    def test_without_high_resolution_one_plain_picture_is_kept(self):
        for changes, scale_name in (({}, "scale"), (_OVERLAY_ONLY, "render_scale")):
            with self.subTest(changes):
                view, _ = self._loaded(**changes)
                requests = (
                    self.service.overlay_requests
                    if changes
                    else self.service.page_requests
                )
                view._disable_high_resolution_images = True
                view._base_raster_scale = 1.0
                for _ in range(2):
                    view._update_tile_coverage(4.0)
                    self.assertEqual(
                        [call[1][scale_name] for call in requests],
                        [INTERACTIVE_PDF_RENDER_SCALE],
                    )
                    self.assertEqual(self.service.frame_requests, [])
                    self._answer(requests[-1])
                    self.assertEqual(
                        view._base_raster_scale, INTERACTIVE_PDF_RENDER_SCALE
                    )

    def test_a_composite_page_is_never_replaced_by_the_plain_drawing(self):
        for plain, scale in ((False, 2.75), (True, 1.0)):
            with self.subTest(plain=plain):
                view, _ = self._loaded(**_BOTH)
                view._disable_high_resolution_images = plain
                view._base_raster_scale = scale
                self._zoom(view, 0.5)
                self.assertEqual(self.service.page_requests, [])

    def test_with_both_drawings_apart_only_the_drawing_is_corrected(self):
        view, _ = self._loaded_apart()
        view._base_raster_scale = 2.75
        self._zoom(view, 0.5)
        self.assertEqual(len(self.service.page_requests), 1)
        self.assertEqual(self.service.overlay_requests, [])

    def test_the_sharpness_follows_zoom_and_screen_up_to_a_limit(self):
        view, _ = self._loaded()
        for ratio, expected in ((1.0, 1.0), (1.5, 1.5), (0.5, 1.0)):
            with self.subTest(ratio=ratio):
                view.viewport = lambda ratio=ratio: SimpleNamespace(
                    devicePixelRatioF=lambda: ratio
                )
                self.assertEqual(view._device_pixel_ratio(), expected)
        del view.viewport
        view.setTransform(QtGui.QTransform())
        for ratio, view_m11, expected in (
            (1.0, 0.5, 1.0),
            (1.0, 1.0, 2.0),
            (1.25, 1.0, 2.5),
            (1.0, 9.0, 3.0),
            (1.0, None, 2.0),
            (1.0, 0.0, 2.0),
        ):
            with self.subTest(ratio=ratio, view_m11=view_m11):
                view._device_pixel_ratio = lambda ratio=ratio: ratio
                self.assertEqual(
                    view._target_base_raster_scale(2.0, view_m11=view_m11), expected
                )
        view._pdf_width_pts = view._pdf_height_pts = 7200.0
        limit = PageCache.cacheable_base_render_scale(7200.0, 7200.0, 3.0)
        self.assertLess(limit, 3.0)
        self.assertAlmostEqual(
            view._target_base_raster_scale(2.0, view_m11=9.0), limit, places=3
        )

    def test_the_sharpness_of_an_overlay_follows_its_own_size_and_the_screen(self):
        view, _ = self._loaded(**_OVERLAY_ONLY)
        view._device_pixel_ratio = lambda: 1.25
        view._base_raster_scale = 2.0
        for size, expected in (
            (500.0, 2.5),
            (7200.0, PageCache.cacheable_base_render_scale(7200.0, 7200.0, 3.0)),
        ):
            with self.subTest(size=size):
                view._overlay_pdf_width_pts = view._overlay_pdf_height_pts = size
                view._update_optional_overlay_base_coverage(1.0, 1)
                self.assertAlmostEqual(
                    self.service.overlay_requests[-1][1]["render_scale"],
                    expected,
                    places=3,
                )

    def test_an_overlay_without_a_known_size_counts_as_large_as_the_page(self):
        view, _ = self._loaded(**_OVERLAY_ONLY)
        for width, height in ((0.0, 500.0), (500.0, 0.0)):
            with self.subTest(width=width, height=height):
                view._overlay_pdf_width_pts = width
                view._overlay_pdf_height_pts = height
                self.assertEqual(view._overlay_tile_raster_dimensions(), (612.0, 792.0))


class PageLayerAndCleanupTests(_PageLoadFixture):
    def test_hiding_the_image_layer_hides_every_picture_but_not_the_paper(self):
        for changes in ({}, _OVERLAY_ONLY):
            with self.subTest(changes):
                view, page = self._loaded(**changes)
                self._zoom(view, 4.0)
                self._answer(self.service.frame_requests[-1])
                items = [
                    (view._overlay_items or [view._background_item])[0],
                    view._visible_frame_item,
                ]
                for visible in (False, True):
                    page.layer_visible = visible
                    view._sync_page_image_layer_visibility()
                    self.assertEqual(
                        [item.isVisible() for item in items], [visible, visible]
                    )
                    self.assertTrue(view._white_canvas_item.isVisible())

    def test_a_new_load_drops_every_waiting_picture(self):
        view, _ = self._loaded()
        self._zoom(view, 4.0, (600.0, 800.0))
        self._answer(self.service.frame_requests[-1])
        shown = view._visible_frame_item
        self._zoom(view, 4.0, (1200.0, 1500.0))
        waiting = view._visible_frame_request_id
        self.assertIsNotNone(waiting)
        view._current_render_requests.append("page-x")
        view._cancel_pending_renders()
        self.assertLessEqual({waiting, "page-x"}, set(self.service.cancelled_requests))
        self.assertEqual(view._current_render_requests, [])
        self.assertIsNone(shown.scene())
        self.assertIsNone(view._visible_frame_item)
        self.assertIsNone(view._visible_frame_request_id)
        self.assertFalse(view._tiles_active())
        self.assertFalse(view._render_loading_bar.is_loading)

    def test_a_new_load_forgets_the_deferred_page(self):
        view, _ = self._load()
        view.set_page_visual_reveal_deferred(True)
        self._answer(self.service.page_requests[-1])
        self.assertIsNotNone(view._pending_page_data)
        view._cancel_pending_renders()
        self.assertIsNone(view._pending_page_data)
        view.reveal_deferred_page_visual()
        self.assertIsNone(view._loaded_visual_kind)

    def test_a_new_load_ends_the_loading_bar_of_an_unanswered_one(self):
        view, _ = self._load()
        self.assertTrue(view._render_loading_bar.is_loading)
        view._cancel_pending_renders()
        self.assertFalse(view._render_loading_bar.is_loading)

    def test_a_new_load_cancels_the_waiting_correction(self):
        view, _ = self._corrected()
        waiting = view._base_raster_request_id
        self.assertIsNotNone(waiting)
        view._cancel_pending_renders()
        self.assertIn(waiting, self.service.cancelled_requests)

    def test_a_deferred_page_is_shown_when_it_is_revealed(self):
        for kind, changes in (
            (VISUAL_KIND_PAGE, {}),
            (VISUAL_KIND_OVERLAY, _OVERLAY_ONLY),
            (VISUAL_KIND_COMPOSITE, _BOTH),
        ):
            with self.subTest(kind):
                view, _ = self._load(**changes)
                view.set_page_visual_reveal_deferred(True)
                self._answer(self._first_request())
                self.assertIsNone(view._loaded_visual_kind)
                self.assertTrue(view._load_geometry_ready)
                view.reveal_deferred_page_visual()
                self.assertEqual(view._loaded_visual_kind, kind)
                self.assertTrue(
                    (view._overlay_items or [view._background_item])[0].isVisible()
                )
                count = len(view._scene.items())
                view.reveal_deferred_page_visual()
                self.assertEqual(len(view._scene.items()), count)

    def test_a_deferral_forgets_an_older_deferred_page(self):
        view, _ = self._load()
        view.set_page_visual_reveal_deferred(True)
        self._answer(self.service.page_requests[-1])
        view.set_page_visual_reveal_deferred(True)
        view.reveal_deferred_page_visual()
        self.assertIsNone(view._loaded_visual_kind)

    def test_after_a_reveal_the_marks_and_the_next_page_show_at_once(self):
        for answered in (False, True):
            with self.subTest(answered=answered):
                view, _ = self._load()
                view.set_page_visual_reveal_deferred(True)
                marks = []
                view._set_page_overlay_items_visible = marks.append
                call = self.service.page_requests[-1]
                if answered:
                    self._answer(call)
                view.reveal_deferred_page_visual()
                self.assertEqual(marks, [True])
                if not answered:
                    self._answer(call)
                self.assertEqual(view._loaded_visual_kind, VISUAL_KIND_PAGE)

    def test_replaced_pictures_leave_the_scene_and_free_their_image(self):
        view, _ = self._loaded(**_OVERLAY_ONLY)
        self._zoom(view, 4.0)
        self._answer(self.service.frame_requests[-1])
        item = view._overlay_items[0]
        frame = view._visible_frame_item
        self.assertFalse(item.pixmap().isNull())
        view._clear_overlay_items()
        view._clear_visible_frame()
        self.assertTrue(item.pixmap().isNull())
        self.assertIsNone(item.scene())
        self.assertEqual(view._overlay_items, [])
        self.assertTrue(frame._image.isNull())
        self.assertIsNone(frame.scene())

    def test_the_paper_follows_the_page_size(self):
        view, _ = self._loaded()
        canvas = view._white_canvas_item
        self.assertEqual(canvas.rect(), _PAGE_SCENE_RECT)
        view._ensure_page_canvas(500.0, 300.0)
        self.assertIs(view._white_canvas_item, canvas)
        resized = QtCore.QRectF(0.0, 0.0, 500.0, 300.0)
        self.assertEqual(canvas.rect(), resized)
        view._ensure_page_canvas(0.0, 300.0)
        view._ensure_page_canvas(500.0, 0.0)
        self.assertEqual(canvas.rect(), resized)
        view._scene.removeItem(canvas)
        view._ensure_page_canvas(400.0, 200.0)
        self.assertIsNot(view._white_canvas_item, canvas)
        self.assertEqual(
            view._white_canvas_item.rect(), QtCore.QRectF(0.0, 0.0, 400.0, 200.0)
        )
        self.assertIs(view._white_canvas_item.scene(), view._scene)

    def test_a_page_without_a_known_size_gets_its_paper_with_the_picture(self):
        sizes = SimpleNamespace(get_page_size=lambda _path, _index: (0.0, 0.0))
        view, _ = self._load(
            load_coordinator=PageLoadStrategyService(sizes),
            image_path="base.png",
            width_pts=0.0,
            height_pts=0.0,
        )
        self.assertIsNone(view._white_canvas_item)
        self._answer(self._first_request())
        paper = view._white_canvas_item
        self.assertIsNotNone(paper)
        self.assertEqual(paper.rect(), QtCore.QRectF(0.0, 0.0, 122.0, 158.0))
        self.assertIs(paper.scene(), view._scene)

    def test_a_page_counts_as_shown_while_any_picture_of_it_is(self):
        view, _ = self._load()
        self.assertFalse(view._has_loaded_page_visual_items())
        self._answer(self.service.page_requests[-1])
        self.assertTrue(view._has_loaded_page_visual_items())
        view._remove_background_item()
        self.assertFalse(view._has_loaded_page_visual_items())
        self._zoom(view, 4.0)
        self._answer(self.service.frame_requests[-1])
        self.assertTrue(view._has_loaded_page_visual_items())
        view._clear_visible_frame()
        self.assertFalse(view._has_loaded_page_visual_items())
        view, _ = self._loaded(**_OVERLAY_ONLY)
        self.assertTrue(view._has_loaded_page_visual_items())
        view._clear_overlay_items()
        self.assertFalse(view._has_loaded_page_visual_items())
