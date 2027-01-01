import dataclasses
import math
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.infrastructure.providers import (
    AnnotationItemRenderer,
    ColorService,
    LinearGeometry,
    PageCache,
    PageLoadStrategyService,
    PDFRenderingService,
    TakeoffRenderer,
)
from ost_visualizer.presentation.components.plan_view.components.graphics_items import (
    _ImageGraphicsItem,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.visualization.utils.image_bands import BAND_PIXELS
from tests.presentation.visualization.utils.image_op_spy import (
    largest_operation,
    recorded_image_operations,
)

_ALIGNMENT_TIMEOUT_SECONDS = 30.0
_PREVIEW_TIMEOUT_SECONDS = 60.0
_MARK_BAND_START = 14
_MARK_BAND_END = 18


_WIDTH_PTS = 1728.0
_HEIGHT_PTS = 1296.0
_SHOW_ORIGINAL = 0
_SHOW_OVERLAY = 1
_SHOW_BOTH = 2


_LARGE_WIDTH_PTS = 2592.0
_LARGE_HEIGHT_PTS = 3456.0


def _write_pdf(
    path: Path, seed: int, width_pts=_WIDTH_PTS, height_pts=_HEIGHT_PTS
) -> None:
    lines = [b"0 0 0 RG 1 w"]
    for index in range(80):
        x = (index * 37 + seed * 11) % int(width_pts)
        lines.append(f"{x} 0 m {width_pts - x:.0f} {height_pts:.0f} l S".encode())
    content = b"\n".join(lines) + b"\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pts:g} "
            f"{height_pts:g}] /Resources << >> /Contents 4 0 R >>"
        ).encode(),
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"endstream",
    ]
    pdf = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n"
        f"{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(bytes(pdf))


def _image_pixels(item) -> int:
    if isinstance(item, QtWidgets.QGraphicsPixmapItem):
        return item.pixmap().width() * item.pixmap().height()
    if isinstance(item, _ImageGraphicsItem):
        return item._image.width() * item._image.height()
    return 0


class _PlanViewHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="ostv_overlay_zoom_")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        _write_pdf(self.folder / "base.pdf", 1)
        _write_pdf(self.folder / "overlay.pdf", 2)

    def view(
        self,
        show_mode,
        rotation_deg=0.5,
        base="base.pdf",
        overlay="overlay.pdf",
        size_pts=(_WIDTH_PTS, _HEIGHT_PTS),
    ):
        coordinates = OSTCoordinateSystem()
        colors = ColorService()
        cache = PageCache()
        view = TakeoffPlanView(
            colors,
            PDFRenderingService(cache, num_workers=1),
            PageLoadStrategyService(cache),
            TakeoffRenderer(coordinates, colors),
            AnnotationItemRenderer(coordinates),
            LinearGeometry(),
        )
        self.addCleanup(self.release, view)
        view.resize(800, 600)
        view.show()
        self.app.processEvents()
        page = Page(
            uid="p1",
            name="A1",
            image_path=str(self.folder / base) if base else "",
            overlay_image_path=str(self.folder / overlay),
            width_pts=size_pts[0],
            height_pts=size_pts[1],
            scale_factor1=0.125,
            scale_factor2=12.0,
            overlay_rect=(
                0.0,
                0.0,
                size_pts[0] / 72.0 * 96.0,
                size_pts[1] / 72.0 * 96.0,
            ),
            overlay_rotation=math.radians(rotation_deg),
            deskew_rotation_overlay=math.radians(0.1),
            image_show_mode=show_mode,
        )
        view.load_page(page, [], {}, {})
        self.settle(view)
        view.fit_to_page()
        self.settle(view)
        return view

    def release(self, view):
        if isValid(view):
            view.cleanup()
            view.close()
            delete(view)
        self.app.processEvents()

    def settle(self, view, quiet=0.4, limit=30.0):
        start = time.perf_counter()
        last_state = None
        last_change = start
        while time.perf_counter() - start < limit:
            self.app.processEvents()
            time.sleep(0.01)
            state = (
                view._pending_page_data is None,
                view._visible_frame_request_id,
                view._base_raster_request_id,
                view._zoom_debouncer._timer.isActive(),
                id(view._visible_frame_item),
            )
            if state != last_state:
                last_state = state
                last_change = time.perf_counter()
            if (
                time.perf_counter() - last_change > quiet
                and view._pending_page_data is None
                and not view._visible_frame_request_id
                and not view._base_raster_request_id
                and not view._zoom_debouncer._timer.isActive()
            ):
                return
        self.fail("the view did not settle")

    def painted_image_pixels(self, view):
        view.viewport().repaint()
        return sum(
            _image_pixels(item)
            for item in view.scene().items()
            if item.isVisible() and self.paints_on_view(view, item)
        )

    def paints_on_view(self, view, item):
        paints_on = getattr(item, "paints_on", None)
        return paints_on is None or paints_on(view.viewport())

    def viewport_pixels(self, view):
        ratio = view.viewport().devicePixelRatioF()
        size = view.viewport().size()
        return size.width() * size.height() * ratio * ratio

    def zoom_in(self, view, percent=1600.0):
        view.set_zoom_percent(percent)
        self.settle(view)
        self.assertIsNotNone(view._visible_frame_item)


class OverlayZoomPaintingTests(_PlanViewHarness):
    """Zoomed in, a view paints only the sharp frame of the visible area, not
    the whole-page picture it covers; the whole-page picture comes back as
    soon as part of the view is no longer covered by the frame."""

    def test_zoomed_in_on_a_turned_overlay_only_the_sharp_frame_is_painted(self):
        view = self.view(_SHOW_OVERLAY)
        self.zoom_in(view)
        self.assertLessEqual(
            self.painted_image_pixels(view), 3.0 * self.viewport_pixels(view)
        )

    def test_zoomed_in_on_both_drawings_only_the_sharp_frame_is_painted(self):
        view = self.view(_SHOW_BOTH)
        self.zoom_in(view)
        self.assertLessEqual(
            self.painted_image_pixels(view), 3.0 * self.viewport_pixels(view)
        )

    def test_zoomed_in_on_the_original_only_the_sharp_frame_is_painted(self):
        view = self.view(_SHOW_ORIGINAL)
        self.zoom_in(view)
        self.assertLessEqual(
            self.painted_image_pixels(view), 3.0 * self.viewport_pixels(view)
        )

    def test_the_whole_page_picture_returns_before_an_uncovered_pan_is_painted(self):
        view = self.view(_SHOW_OVERLAY)
        self.zoom_in(view)
        frame = view._visible_frame_item
        overlay_items = [item for item in view._overlay_items if isValid(item)]
        self.assertTrue(overlay_items)
        view.viewport().repaint()
        self.assertFalse(any(self.paints_on_view(view, item) for item in overlay_items))
        bar = view.horizontalScrollBar()
        bar.setValue(bar.value() + 3 * view.viewport().width())
        self.assertIs(view._visible_frame_item, frame)
        view.viewport().repaint()
        self.assertTrue(all(self.paints_on_view(view, item) for item in overlay_items))
        self.assertTrue(all(item.isVisible() for item in overlay_items))
        self.settle(view)
        view.viewport().repaint()
        self.assertFalse(any(self.paints_on_view(view, item) for item in overlay_items))

    def test_a_pan_partly_past_the_frame_paints_the_whole_page_picture(self):
        for show_mode in (_SHOW_OVERLAY, _SHOW_BOTH):
            with self.subTest(show_mode=show_mode):
                view = self.view(show_mode)
                self.zoom_in(view)
                frame = view._visible_frame_item
                layer = (
                    view._overlay_items
                    if show_mode == _SHOW_OVERLAY
                    else [view._background_item]
                )
                bar = view.horizontalScrollBar()
                bar.setValue(bar.value() + view.viewport().width() // 2)
                self.assertIs(view._visible_frame_item, frame)
                view.viewport().repaint()
                self.assertTrue(all(self.paints_on_view(view, item) for item in layer))

    def drawn_by(self, item, widget):
        image = QtGui.QImage(160, 120, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QtCore.Qt.GlobalColor.transparent)
        blank = QtGui.QImage(image)
        bounds = item.boundingRect()
        painter = QtGui.QPainter(image)
        painter.scale(160.0 / bounds.width(), 120.0 / bounds.height())
        painter.translate(-bounds.x(), -bounds.y())
        item.paint(painter, QtWidgets.QStyleOptionGraphicsItem(), widget)
        painter.end()
        return image != blank

    def test_a_covered_picture_draws_nothing_on_the_view_but_still_on_a_render(self):
        for show_mode, layer in ((_SHOW_OVERLAY, "_overlay_items"), (_SHOW_BOTH, None)):
            with self.subTest(show_mode=show_mode):
                view = self.view(show_mode)
                self.zoom_in(view)
                view.viewport().repaint()
                items = getattr(view, layer) if layer else [view._background_item]
                for item in items:
                    self.assertFalse(self.drawn_by(item, view.viewport()))
                    self.assertTrue(self.drawn_by(item, None))

    def test_a_hidden_frame_never_hides_the_whole_page_picture(self):
        view = self.view(_SHOW_OVERLAY)
        self.zoom_in(view)
        view._visible_frame_item.setVisible(False)
        view.viewport().repaint()
        self.assertTrue(
            all(self.paints_on_view(view, item) for item in view._overlay_items)
        )

    def test_both_drawings_without_a_base_drawing_keep_the_whole_page_overlay(self):
        view = self.view(_SHOW_BOTH, base="")
        self.zoom_in(view)
        self.assertTrue(view._uses_both_overlay_pdf_tiles())
        view.viewport().repaint()
        self.assertTrue(view._overlay_items)
        self.assertTrue(
            all(self.paints_on_view(view, item) for item in view._overlay_items)
        )

    def test_zooming_out_shows_the_whole_page_picture_again(self):
        view = self.view(_SHOW_BOTH)
        self.zoom_in(view)
        background = view._background_item
        view.viewport().repaint()
        self.assertFalse(self.paints_on_view(view, background))
        view.fit_to_page()
        view.viewport().repaint()
        self.assertTrue(self.paints_on_view(view, background))

    def test_the_picture_at_rest_is_unchanged_by_skipping_the_covered_layer(self):
        for show_mode in (_SHOW_ORIGINAL, _SHOW_OVERLAY, _SHOW_BOTH):
            with self.subTest(show_mode=show_mode):
                view = self.view(show_mode)
                self.zoom_in(view)
                skipped = view.grab().toImage()
                self.assertLess(
                    self.painted_image_pixels(view), self.all_image_pixels(view)
                )
                with mock.patch.object(view, "_sync_low_res_layers_under_frame"):
                    for item in [view._background_item, *view._overlay_items]:
                        if item is not None:
                            item.set_covered_widget(None)
                    painted = view.grab().toImage()
                    self.assertEqual(
                        self.painted_image_pixels(view), self.all_image_pixels(view)
                    )
                self.assertEqual(skipped, painted)

    def all_image_pixels(self, view):
        return sum(
            _image_pixels(item) for item in view.scene().items() if item.isVisible()
        )

    def scene_overview(self, view):
        image = QtGui.QImage(400, 300, QtGui.QImage.Format.Format_RGB32)
        image.fill(QtCore.Qt.GlobalColor.white)
        painter = QtGui.QPainter(image)
        view.scene().render(
            painter,
            QtCore.QRectF(0.0, 0.0, 400.0, 300.0),
            view.scene().sceneRect(),
            QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
        )
        painter.end()
        return image

    def test_the_pan_overview_still_shows_the_whole_page_when_zoomed_in(self):
        for show_mode in (_SHOW_OVERLAY, _SHOW_BOTH):
            with self.subTest(show_mode=show_mode):
                view = self.view(show_mode)
                at_fit = self.scene_overview(view)
                self.zoom_in(view)
                view.viewport().repaint()
                self.app.processEvents()
                frame = view._visible_frame_item
                frame.setVisible(False)
                zoomed = self.scene_overview(view)
                frame.setVisible(True)
                self.assertEqual(at_fit, zoomed)


class OverlayPlacementAtEveryZoomTests(_PlanViewHarness):
    """After a placement change at one zoom, every zoom level shows the new
    placement, exactly as a view opened with that placement does."""

    NEW_RECT = (96.0, 48.0, 22.0 * 96.0, 17.0 * 96.0)

    def fresh_view(self, show_mode):
        fresh = self.view(show_mode, rotation_deg=0.0)
        page = fresh._current_page
        page.overlay_rect = self.NEW_RECT
        page.deskew_rotation_overlay = 0.0
        fresh.load_page(page, [], {}, {})
        self.settle(fresh)
        return fresh

    def overlay_geometry(self, view):
        if view._current_page.image_show_mode != _SHOW_OVERLAY:
            return []
        return [
            tuple(
                round(value, 3)
                for value in (
                    item.sceneBoundingRect().x(),
                    item.sceneBoundingRect().y(),
                    item.sceneBoundingRect().width(),
                    item.sceneBoundingRect().height(),
                )
            )
            for item in view._overlay_items
        ]

    def assert_every_zoom_shows_the_new_placement(self, view, fresh):
        for percent in (1600.0, 400.0, 100.0, None):
            with self.subTest(percent=percent):
                if percent is None:
                    view.fit_to_page()
                else:
                    view.set_zoom_percent(percent)
                self.settle(view)
                identity = view._current_render_identity
                self.assertEqual(tuple(identity["overlay_rect"]), self.NEW_RECT)
                self.assertEqual(identity["overlay_rotation"], 0.0)
                self.assertEqual(identity["overlay_deskew"], 0.0)
                self.assertEqual(
                    self.overlay_geometry(view), self.overlay_geometry(fresh)
                )
        fresh.fit_to_page()
        self.settle(fresh)
        self.assertEqual(view.grab().toImage(), fresh.grab().toImage())

    def change_by_projection(self, view):
        self.assertTrue(view.project_overlay_placement("p1", self.NEW_RECT, 0.0, 0.0))

    def change_by_rect_projection(self, view):
        page = view._current_page
        page.overlay_rotation = 0.0
        page.deskew_rotation_overlay = 0.0
        self.assertTrue(view.project_overlay_rect("p1", self.NEW_RECT))

    def change_in_place(self, view):
        page = view._current_page
        page.overlay_rect = self.NEW_RECT
        page.overlay_rotation = 0.0
        page.deskew_rotation_overlay = 0.0

    def change_one_field_in_place(self, view, field):
        page = view._current_page
        new_values = {
            "overlay_rect": self.NEW_RECT,
            "overlay_rotation": 0.0,
            "deskew_rotation_overlay": 0.0,
        }
        old_value = getattr(page, field)
        for name, value in new_values.items():
            setattr(page, name, value)
        setattr(page, field, old_value)
        view._current_render_identity = view._build_render_identity(
            page, view._current_bid_ref
        )
        self.assertNotEqual(old_value, new_values[field])
        setattr(page, field, new_values[field])

    def change_rect_in_place(self, view):
        self.change_one_field_in_place(view, "overlay_rect")

    def change_rotation_in_place(self, view):
        self.change_one_field_in_place(view, "overlay_rotation")

    def change_deskew_in_place(self, view):
        self.change_one_field_in_place(view, "deskew_rotation_overlay")

    def change_by_reload(self, view):
        changed = dataclasses.replace(
            view._current_page,
            overlay_rect=self.NEW_RECT,
            overlay_rotation=0.0,
            deskew_rotation_overlay=0.0,
        )
        view.load_page(changed, [], {}, {})

    def test_every_zoom_shows_the_new_placement_after_each_kind_of_change(self):
        changes = (
            self.change_by_projection,
            self.change_by_rect_projection,
            self.change_in_place,
            self.change_rect_in_place,
            self.change_rotation_in_place,
            self.change_deskew_in_place,
            self.change_by_reload,
        )
        for show_mode in (_SHOW_OVERLAY, _SHOW_BOTH):
            fresh = self.fresh_view(show_mode)
            for change in changes:
                with self.subTest(show_mode=show_mode, change=change.__name__):
                    view = self.view(show_mode)
                    self.zoom_in(view)
                    change(view)
                    self.settle(view)
                    self.assert_every_zoom_shows_the_new_placement(view, fresh)
                self.release(view)


class AlignMagnifierCostTests(_PlanViewHarness):
    """In Align Overlay Image, a mouse move magnifies the pixels already on
    screen around the cursor; it never renders the scene again at the
    magnifier scale, which grows with the square of the zoom."""

    def aligning_view(self, show_mode, percent):
        view = self.view(show_mode)
        view.set_editing_enabled(True)
        view.set_zoom_percent(percent)
        self.settle(view)
        self.assertTrue(view.start_overlay_alignment())
        self.settle(view)
        start = time.perf_counter()
        while time.perf_counter() - start < _ALIGNMENT_TIMEOUT_SECONDS:
            self.app.processEvents()
            time.sleep(0.01)
            if all(
                item is not None and isValid(item)
                for item in (
                    view._overlay_move_preview_base_item,
                    view._overlay_move_preview_overlay_item,
                )
            ):
                break
        self.app.processEvents()
        return view

    def hover(self, view, pos):
        event = QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseMove,
            QtCore.QPointF(pos),
            QtCore.QPointF(view.viewport().mapToGlobal(pos)),
            QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        view.mouseMoveEvent(event)

    def test_a_mouse_move_reads_only_the_pixels_around_the_cursor(self):
        for percent in (100.0, 1600.0):
            with self.subTest(percent=percent):
                view = self.aligning_view(_SHOW_BOTH, percent)
                captured = []
                original = view._overlay_align_magnifier_source

                def record(source, _original=original, *, captured=captured):
                    image = _original(source)
                    captured.append(image.width() * image.height())
                    return image

                view._overlay_align_magnifier_source = record
                ratio = view.viewport().devicePixelRatioF()
                with mock.patch.object(
                    QtWidgets.QGraphicsView,
                    "render",
                    side_effect=AssertionError("scene rendered for the magnifier"),
                ):
                    for step in range(3):
                        self.hover(view, QtCore.QPoint(300 + 9 * step, 200 + 5 * step))
                self.assertEqual(len(captured), 3)
                for pixels in captured:
                    self.assertLessEqual(pixels, (32 * ratio) ** 2)
                self.assertTrue(view._overlay_align_magnifier.isVisible())

    def inked_position(self, view):
        image = view.viewport().grab().toImage()
        white = QtGui.QColor("white").rgb()
        banner = view._overlay_align_banner
        for y in range(image.height() // 2, image.height() - 60, 4):
            for x in range(image.width() // 3, image.width() - 200, 4):
                if banner is not None and banner.geometry().adjusted(
                    -20, -20, 20, 20
                ).contains(x, y):
                    continue
                if image.pixel(x, y) != white:
                    return QtCore.QPoint(x, y)
        self.fail("no ink on screen")
        return None

    def test_the_magnifier_shows_the_pixels_on_screen(self):
        view = self.aligning_view(_SHOW_OVERLAY, 100.0)
        view._snap_to_pdf_lines_enabled = False
        view._snap_to_takeoffs_enabled = False
        pos = self.inked_position(view)
        screen = view.viewport().grab(QtCore.QRect(pos.x() - 16, pos.y() - 16, 32, 32))
        screen = screen.toImage().convertToFormat(QtGui.QImage.Format.Format_RGB32)
        self.hover(view, pos)
        shown = view._overlay_align_magnifier.pixmap().toImage()
        shown = shown.convertToFormat(QtGui.QImage.Format.Format_RGB32)
        ink = 0
        for y in range(2, 30, 3):
            for x in range(2, 30, 3):
                if (
                    _MARK_BAND_START <= x <= _MARK_BAND_END
                    or _MARK_BAND_START <= y <= _MARK_BAND_END
                ):
                    continue
                expected = screen.pixel(x, y)
                ink += expected != QtGui.QColor("white").rgb()
                self.assertEqual(shown.pixel(4 * x + 2, 4 * y + 2), expected)
        self.assertGreater(ink, 0)


class OverlayEditPreviewSizeTests(_PlanViewHarness):
    """While the overlay is moved or aligned on a large sheet, the preview
    pictures stay within the whole-page picture budget instead of rendering
    both drawings at the full interactive scale."""

    def setUp(self):
        super().setUp()
        size = (_LARGE_WIDTH_PTS, _LARGE_HEIGHT_PTS)
        _write_pdf(self.folder / "large_base.pdf", 3, *size)
        _write_pdf(self.folder / "large_overlay.pdf", 4, *size)

    def large_view(self, show_mode):
        view = self.view(
            show_mode,
            base="large_base.pdf",
            overlay="large_overlay.pdf",
            size_pts=(_LARGE_WIDTH_PTS, _LARGE_HEIGHT_PTS),
        )
        view.set_editing_enabled(True)
        return view

    def preview_pixels(self, view):
        start = time.perf_counter()
        while time.perf_counter() - start < _PREVIEW_TIMEOUT_SECONDS:
            self.app.processEvents()
            time.sleep(0.01)
            items = (
                view._overlay_move_preview_base_item,
                view._overlay_move_preview_overlay_item,
            )
            if all(item is not None and isValid(item) for item in items):
                return [_image_pixels(item) for item in items]
        self.fail("the preview did not load")
        return None

    def test_the_alignment_preview_of_a_large_sheet_stays_within_budget(self):
        view = self.large_view(_SHOW_BOTH)
        self.zoom_in(view)
        self.assertTrue(view.start_overlay_alignment())
        for pixels in self.preview_pixels(view):
            self.assertLessEqual(pixels, PageCache.BASE_RASTER_MAX_PIXELS)

    def test_the_alignment_preview_keeps_the_whole_page_picture_size(self):
        view = self.large_view(_SHOW_OVERLAY)
        self.assertTrue(view.start_overlay_alignment())
        base, overlay = self.preview_pixels(view)
        self.assertGreater(base, PageCache.BASE_RASTER_MAX_PIXELS * 0.9)
        self.assertGreater(overlay, PageCache.BASE_RASTER_MAX_PIXELS * 0.9)


class SharpFrameAlignmentTests(_PlanViewHarness):
    """The sharp frame of a PDF overlay lands on the same place as the
    whole-page overlay picture at every zoom, also after the overlay was
    rendered again for an alignment preview. The whole-page picture stretches
    the page over its rounded pixel size; the frame is laid out in points, so
    it needs the exact page size, never one read back from a pixel count."""

    TOLERANCE_DEVICE_PX = 0.05

    def overlay_page_size(self, view):
        return PageCache().get_page_size(view._current_page.overlay_image_path, 0)

    def frame_gap_device_px(self, view):
        frame = view._visible_frame_item
        self.assertTrue(frame is not None and isValid(frame))
        whole = view._overlay_items[0]
        center = QtCore.QPointF(view.mapToScene(view.viewport().rect().center()))
        inverse, invertible = frame.sceneTransform().inverted()
        self.assertTrue(invertible)
        local = inverse.map(center)
        width, height = self.overlay_page_size(view)
        pixmap = whole.pixmap()
        whole_scene = whole.sceneTransform().map(
            QtCore.QPointF(
                local.x() / view._scene_scale * pixmap.width() / width,
                local.y() / view._scene_scale * pixmap.height() / height,
            )
        )
        on_view = view.transform().map(center)
        whole_on_view = view.transform().map(whole_scene)
        return (
            math.hypot(on_view.x() - whole_on_view.x(), on_view.y() - whole_on_view.y())
            * view.viewport().devicePixelRatioF()
        )

    def preview_round_trip(self, view):
        view.set_editing_enabled(True)
        self.assertTrue(view.start_overlay_alignment())
        start = time.perf_counter()
        while time.perf_counter() - start < _ALIGNMENT_TIMEOUT_SECONDS:
            self.app.processEvents()
            time.sleep(0.01)
            item = view._overlay_move_preview_overlay_item
            if item is not None and isValid(item):
                break
        view.cancel_overlay_move_mode()
        self.settle(view)

    def test_the_sharp_frame_lines_up_with_the_whole_page_overlay_at_every_zoom(self):
        cases = (
            ("fractional sheet", (1728.37, 1296.61), None, 0),
            ("large fractional sheet", (2592.29, 3456.71), None, 0),
            ("page turned a quarter", (1728.37, 1296.61), None, 90),
            ("overlay of another size", (1728.0, 1296.0), (1801.43, 1213.77), 0),
        )
        for name, base_size, overlay_size, page_rotation in cases:
            _write_pdf(self.folder / "sheet.pdf", 1, *base_size)
            _write_pdf(
                self.folder / "sheet_overlay.pdf", 2, *(overlay_size or base_size)
            )
            view = self.view(
                _SHOW_OVERLAY,
                base="sheet.pdf",
                overlay="sheet_overlay.pdf",
                size_pts=base_size,
            )
            if page_rotation:
                view.load_page(
                    dataclasses.replace(view._current_page, rotation=page_rotation),
                    [],
                    {},
                    {},
                )
                self.settle(view)
            for percent in (100.0, 400.0, 1600.0):
                for moment in ("loaded", "after an alignment preview"):
                    with self.subTest(case=name, zoom=percent, moment=moment):
                        view.set_zoom_percent(percent)
                        self.settle(view)
                        if moment != "loaded":
                            self.preview_round_trip(view)
                        self.assertLessEqual(
                            self.frame_gap_device_px(view), self.TOLERANCE_DEVICE_PX
                        )
            view.fit_to_page()
            self.settle(view)
            if view._visible_frame_item is not None:
                self.assertLessEqual(
                    self.frame_gap_device_px(view), self.TOLERANCE_DEVICE_PX
                )


def _write_scan(path: Path, width_px: int, height_px: int) -> None:
    image = QtGui.QImage(width_px, height_px, QtGui.QImage.Format.Format_Grayscale8)
    image.fill(245)
    painter = QtGui.QPainter(image)
    painter.setPen(QtGui.QPen(QtGui.QColor(20, 20, 20), 2))
    for x in range(0, width_px, 97):
        painter.drawLine(x, 0, width_px - x, height_px)
    painter.end()
    image.save(str(path), "TIFF")


class ScannedPageAlignmentStartTests(_PlanViewHarness):
    """Starting Align Overlay Image on a scanned sheet renders its preview on
    the render worker in bands, so the worker never holds the interpreter for
    a whole sheet and the UI keeps running while the preview is built."""

    def setUp(self):
        super().setUp()
        size = (_LARGE_WIDTH_PTS, _LARGE_HEIGHT_PTS)
        _write_pdf(self.folder / "large_base.pdf", 3, *size)
        _write_pdf(self.folder / "large_overlay.pdf", 4, *size)
        _write_scan(self.folder / "scan.tif", *(int(side) for side in size))

    def test_starting_alignment_on_a_scanned_sheet_renders_off_the_ui_thread_in_bands(
        self,
    ):
        size = (_LARGE_WIDTH_PTS, _LARGE_HEIGHT_PTS)
        for base, overlay in (
            ("scan.tif", "large_overlay.pdf"),
            ("large_base.pdf", "scan.tif"),
        ):
            with self.subTest(base=base, overlay=overlay):
                view = self.view(_SHOW_BOTH, base=base, overlay=overlay, size_pts=size)
                view.set_editing_enabled(True)
                view.set_zoom_percent(400.0)
                self.settle(view)
                render_threads = []

                def recording(method, *, render_threads=render_threads):
                    def record(cache, *args, _render_threads=render_threads, **kwargs):
                        _render_threads.append(threading.current_thread())
                        return method(cache, *args, **kwargs)

                    return record

                with (
                    recorded_image_operations() as operations,
                    mock.patch.object(
                        PageCache, "get_page", recording(PageCache.get_page)
                    ),
                    mock.patch.object(
                        PageCache,
                        "get_tinted_page",
                        recording(PageCache.get_tinted_page),
                    ),
                ):
                    self.assertTrue(view.start_overlay_alignment())
                    self.wait_for_previews(view)
                self.assertTrue(render_threads)
                self.assertNotIn(threading.main_thread(), render_threads)
                self.assertLessEqual(largest_operation(operations), BAND_PIXELS)
                view.cancel_overlay_move_mode()
                self.settle(view)

    def wait_for_previews(self, view):
        start = time.perf_counter()
        while time.perf_counter() - start < _PREVIEW_TIMEOUT_SECONDS:
            self.app.processEvents()
            time.sleep(0.01)
            if all(
                item is not None and isValid(item)
                for item in (
                    view._overlay_move_preview_base_item,
                    view._overlay_move_preview_overlay_item,
                )
            ):
                return
        self.fail("the preview did not load")


if __name__ == "__main__":
    unittest.main()
