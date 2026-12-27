import dataclasses
import itertools
import math
import time
import unittest
from typing import ClassVar

from PySide6 import QtCore, QtGui

from ost_visualizer.domain.entities.page import Page
from ost_visualizer.infrastructure.providers import PageCache
from ost_visualizer.presentation.visualization.pdf.services.composite_renderer import (
    CompositeRenderer,
)
from tests.integration.rendering.test_overlay_zoom_painting import (
    _HEIGHT_PTS,
    _SHOW_BOTH,
    _SHOW_OVERLAY,
    _WIDTH_PTS,
    _PlanViewHarness,
)
from tests.presentation.handlers import test_plan_view_action_handler

_STORED_SIZE = (_WIDTH_PTS, _HEIGHT_PTS)
_LARGER_SIZE = (_WIDTH_PTS + 72.0, _HEIGHT_PTS + 54.0)
_SMALLER_SIZE = (_WIDTH_PTS - 72.0, _HEIGHT_PTS - 54.0)
_TALLER_SIZE = (_WIDTH_PTS, _HEIGHT_PTS + 100.0)
_FRAME = (300.0, 200.0, 400.0, 500.0)
_MARK_PTS = 60.0
_MARKS = ((300.0, 250.0), (1400.0, 350.0), (500.0, 1000.0))
_RECT = (200.0, 100.0, 2000.0, 1500.0)
_ROTATION = 0.02
_DESKEW = 0.015
_TURNED = (90, 180, 270)
_WAIT_SECONDS = 20.0
_NOT_FLIPPED = (False, False)
_FLIPPED_X = (True, False)
_FLIPPED_Y = (False, True)
_INK_LIMIT = 150


def _marked_image(size=_STORED_SIZE):
    image = QtGui.QImage(*map(int, size), QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor(255, 255, 255))
    painter = QtGui.QPainter(image)
    for x, y in _MARKS:
        painter.fillRect(
            QtCore.QRectF(x - _MARK_PTS / 2, y - _MARK_PTS / 2, _MARK_PTS, _MARK_PTS),
            QtGui.QColor(0, 0, 0),
        )
    painter.end()
    image.setDotsPerMeterX(round(72 / 0.0254))
    image.setDotsPerMeterY(round(72 / 0.0254))
    return image


def _write_marked_pdf(path, size=_STORED_SIZE):
    writer = QtGui.QPdfWriter(str(path))
    writer.setResolution(72)
    writer.setPageSize(
        QtGui.QPageSize(
            QtCore.QSizeF(*size),
            QtGui.QPageSize.Unit.Point,
            "",
            QtGui.QPageSize.SizeMatchPolicy.ExactMatch,
        )
    )
    writer.setPageMargins(QtCore.QMarginsF(0, 0, 0, 0))
    painter = QtGui.QPainter(writer)
    for x, y in _MARKS:
        painter.fillRect(
            QtCore.QRectF(x - _MARK_PTS / 2, y - _MARK_PTS / 2, _MARK_PTS, _MARK_PTS),
            QtGui.QColor(0, 0, 0),
        )
    painter.end()


def _overlay_mark_on_the_page(mark, rect=_RECT, angle=_ROTATION + _DESKEW):
    left, top, width, height = (value * 0.75 for value in rect)
    x = mark[0] / _WIDTH_PTS * width
    y = mark[1] / _HEIGHT_PTS * height
    return (
        left + x * math.cos(angle) - y * math.sin(angle),
        top + x * math.sin(angle) + y * math.cos(angle),
    )


def _shown_with_the_page(point, rotation, flips, size=_STORED_SIZE):
    width, height = size
    x, y = point
    x = width - x if flips[0] else x
    y = height - y if flips[1] else y
    offset = (width - height) / 2
    return {
        0: (x, y),
        90: (y + offset, width - x - offset),
        180: (width - x, height - y),
        270: (height - y + offset, x - offset),
    }[rotation]


def _is_ink(color):
    return max(color.red(), color.green()) < _INK_LIMIT


class TurnedPagePictureTests(_PlanViewHarness):
    def page(self, rotation, angle=0.0):
        return Page(
            uid="p1",
            name="A1",
            image_path=str(self.folder / "base.pdf"),
            overlay_image_path=str(self.folder / "overlay.pdf"),
            width_pts=_WIDTH_PTS,
            height_pts=_HEIGHT_PTS,
            scale_factor1=0.125,
            scale_factor2=12.0,
            rotation=rotation,
            overlay_rect=_RECT,
            overlay_rotation=angle,
            image_show_mode=_SHOW_BOTH,
        )

    def test_a_turned_page_has_the_same_whole_and_zoomed_picture(self):
        renderer = CompositeRenderer(PageCache())
        for angle in (0.0, 0.03):
            page = self.page(0, angle)
            whole = renderer.render_composite(page, None, 0.5, 0)
            frame = renderer.render_composite_frame(page, 1.0, *_FRAME, 0)
            for rotation, flip_x, flip_y in itertools.product(
                (0, *_TURNED), (False, True), (False, True)
            ):
                with self.subTest(
                    angle=angle, rotation=rotation, flip_x=flip_x, flip_y=flip_y
                ):
                    turned = dataclasses.replace(
                        self.page(rotation, angle), flip_x=flip_x, flip_y=flip_y
                    )
                    self.assertEqual(
                        renderer.render_composite(turned, None, 0.5, 0), whole
                    )
                    self.assertEqual(
                        renderer.render_composite_frame(turned, 1.0, *_FRAME, 0), frame
                    )


class _OverlayPictureHarness(_PlanViewHarness):
    base = "base.pdf"
    drawing_size = _STORED_SIZE

    def setUp(self):
        super().setUp()
        _write_marked_pdf(self.folder / "base.pdf", self.drawing_size)
        _write_marked_pdf(self.folder / "overlay.pdf")
        for name, size in (("base", self.drawing_size), ("overlay", _STORED_SIZE)):
            self.assertTrue(_marked_image(size).save(str(self.folder / f"{name}.tif")))

    def place(self, point, shown):
        return _shown_with_the_page(point, *shown, self.drawing_size)

    def place_alone(self, point, shown):
        return self.place(point, shown)

    def page(self, rotation, flips, show_mode, overlay="overlay.pdf"):
        return Page(
            uid="p1",
            name="A1",
            image_path=str(self.folder / self.base),
            overlay_image_path=str(self.folder / overlay),
            width_pts=_WIDTH_PTS,
            height_pts=_HEIGHT_PTS,
            scale_factor1=0.125,
            scale_factor2=12.0,
            rotation=rotation,
            flip_x=flips[0],
            flip_y=flips[1],
            overlay_rect=_RECT,
            overlay_rotation=_ROTATION,
            deskew_rotation_overlay=_DESKEW,
            image_show_mode=show_mode,
        )

    def shown(self, view, page):
        view.load_page(page, [], {}, {})
        self.settle(view)
        view.fit_to_page()
        self.settle(view)

    def assert_mark_at(self, view, point, size_pts):
        scale = view._scene_scale
        center = view.viewportTransform().map(
            QtCore.QPointF(point[0] * scale, point[1] * scale)
        )
        reach = max(4.0, size_pts * scale * view.transform().m11())
        image = view.viewport().grab().toImage()
        ink = [
            (x + 0.5, y + 0.5)
            for x in range(int(center.x() - reach), int(center.x() + reach) + 1)
            for y in range(int(center.y() - reach), int(center.y() + reach) + 1)
            if image.valid(x, y) and _is_ink(image.pixelColor(x, y))
        ]
        self.assertTrue(ink, "no mark there")
        self.assertAlmostEqual(sum(x for x, _ in ink) / len(ink), center.x(), delta=1.5)
        self.assertAlmostEqual(sum(y for _, y in ink) / len(ink), center.y(), delta=1.5)

    def preview_loaded(self, view):
        deadline = time.monotonic() + _WAIT_SECONDS
        while time.monotonic() < deadline:
            self.app.processEvents()
            if view._overlay_move_preview_overlay_item is not None:
                return
            time.sleep(0.01)
        self.fail("no preview")

    def assert_preview_marks(self, view, shown, rect, angle):
        transform = view._overlay_move_preview_overlay_item.sceneTransform()
        pixmap = view._overlay_move_preview_overlay_item.pixmap()
        for mark in _MARKS:
            drawn = transform.map(
                QtCore.QPointF(
                    mark[0] / _WIDTH_PTS * pixmap.width(),
                    mark[1] / _HEIGHT_PTS * pixmap.height(),
                )
            )
            x, y = self.place(_overlay_mark_on_the_page(mark, rect, angle), shown)
            self.assertAlmostEqual(drawn.x() / view._scene_scale, x, delta=0.5)
            self.assertAlmostEqual(drawn.y() / view._scene_scale, y, delta=0.5)


class TurnedPageOverlayTests(_OverlayPictureHarness):
    overlays: ClassVar = {
        "overlay.pdf": tuple((turn, _NOT_FLIPPED) for turn in (0, *_TURNED)),
        "overlay.tif": ((90, _NOT_FLIPPED), (180, _NOT_FLIPPED)),
    }

    def test_the_overlay_alone_turns_with_the_page(self):
        for overlay, cases in self.overlays.items():
            view = self.view(_SHOW_OVERLAY, overlay=overlay)
            for shown in cases:
                with self.subTest(overlay=overlay, shown=shown):
                    self.shown(view, self.page(*shown, _SHOW_OVERLAY, overlay))
                    points = [
                        self.place_alone(_overlay_mark_on_the_page(mark), shown)
                        for mark in _MARKS
                    ]
                    for point in points:
                        self.assert_mark_at(view, point, _MARK_PTS)
                    view.set_zoom_percent(300.0)
                    view.centerOn(
                        QtCore.QPointF(*points[0]) * view._scene_scale,
                    )
                    self.settle(view)
                    self.assert_mark_at(view, points[0], _MARK_PTS)

    def test_the_move_preview_is_the_saved_result_and_follows_the_mouse(self):
        for overlay, cases in self.overlays.items():
            view = self.view(_SHOW_BOTH, overlay=overlay)
            view.set_editing_enabled(True)
            view.set_overlay_rect_save_handler(lambda _rect: True)
            for shown in cases:
                with self.subTest(overlay=overlay, shown=shown):
                    self.shown(view, self.page(*shown, _SHOW_BOTH, overlay))
                    self.assertTrue(view.show_overlay_move_handle())
                    self.preview_loaded(view)
                    angle = _ROTATION + _DESKEW
                    self.assert_preview_marks(view, shown, _RECT, angle)
                    start = view.viewport().rect().center()
                    view._begin_overlay_move(start)
                    scene = view.mapToScene(start) + QtCore.QPointF(
                        72.0 * view._scene_scale, 36.0 * view._scene_scale
                    )
                    view._finish_overlay_move_drag(scene)
                    dx, dy = {
                        0: (96.0, 48.0),
                        90: (-48.0, 96.0),
                        180: (-96.0, -48.0),
                        270: (48.0, -96.0),
                    }[shown[0]]
                    dx, dy = (
                        -d if flip else d
                        for d, flip in zip((dx, dy), shown[1], strict=True)
                    )
                    moved = (_RECT[0] + dx, _RECT[1] + dy, *_RECT[2:])
                    self.assert_preview_marks(view, shown, moved, angle)
                    view._commit_overlay_move()
                    self.settle(view)
                    for value, expected in zip(
                        view._current_page.overlay_rect, moved, strict=True
                    ):
                        self.assertAlmostEqual(value, expected, places=6)
                    for mark in _MARKS:
                        point = _overlay_mark_on_the_page(mark, moved, angle)
                        self.assert_mark_at(view, self.place(point, shown), _MARK_PTS)

    def test_aligning_with_clicks_puts_the_marks_on_the_drawing(self):
        for overlay, cases in self.overlays.items():
            view = self.view(_SHOW_BOTH, overlay=overlay)
            view.set_editing_enabled(True)
            view.set_overlay_placement_save_handler(lambda *_args: True)
            for shown in cases:
                with self.subTest(overlay=overlay, shown=shown):
                    self.shown(view, self.page(*shown, _SHOW_BOTH, overlay))
                    self.assertTrue(view.start_overlay_alignment())
                    self.preview_loaded(view)
                    scale = view._scene_scale
                    for number, mark in enumerate(_MARKS, 1):
                        placement = view._overlay_align_placement
                        on_page = placement.to_page(
                            mark[0] / _WIDTH_PTS, mark[1] / _HEIGHT_PTS
                        )
                        for point in (on_page, mark):
                            scene = QtCore.QPointF(*self.place(point, shown)) * scale
                            view._handle_overlay_align_press(view.mapFromScene(scene))
                        self.assertEqual(view._overlay_align_message, "")
                        self.assertEqual(len(view._overlay_align_pairs), number)
                        for item, point in zip(
                            view._overlay_align_marker_items[-1:], (mark,), strict=True
                        ):
                            x, y = self.place(point, shown)
                            self.assertAlmostEqual(item.pos().x() / scale, x, delta=4.0)
                            self.assertAlmostEqual(item.pos().y() / scale, y, delta=4.0)
                    self.assertTrue(view.apply_overlay_alignment())
                    self.settle(view)
                    page = view._current_page
                    for mark in _MARKS:
                        x, y = _overlay_mark_on_the_page(
                            mark,
                            page.overlay_rect,
                            page.overlay_rotation + page.deskew_rotation_overlay,
                        )
                        self.assertAlmostEqual(x, mark[0], delta=6.0)
                        self.assertAlmostEqual(y, mark[1], delta=6.0)


class ResetOverlayPictureTests(_OverlayPictureHarness):
    def test_a_reset_overlay_is_drawn_in_place_at_every_zoom(self):
        fixture = (
            test_plan_view_action_handler.PlanViewActionHandlerOverlayPlacementTests()
        )
        self.addCleanup(fixture.doCleanups)
        view = self.view(_SHOW_BOTH)
        for shown in ((0, _NOT_FLIPPED), (0, _FLIPPED_X), (90, _FLIPPED_Y)):
            with self.subTest(shown=shown):
                handler = fixture.saving_handler(sql=False)
                page = self.page(*shown, _SHOW_BOTH)
                fixture.data.pages["p1"] = page
                handler._plan_view = view
                self.shown(view, page)
                moved = [
                    self.place(_overlay_mark_on_the_page(mark), shown)
                    for mark in _MARKS
                ]
                for point in moved:
                    self.assertTrue(self.has_ink(view, point))
                self.assertTrue(handler.reset_current_page_overlay_image())
                self.settle(view)
                for point in moved:
                    self.assertFalse(self.has_ink(view, point))
                places = [self.place(mark, shown) for mark in _MARKS]
                for place in places:
                    self.assert_mark_at(view, place, _MARK_PTS)
                view.set_zoom_percent(300.0)
                view.centerOn(QtCore.QPointF(*places[0]) * view._scene_scale)
                self.settle(view)
                self.assert_mark_at(view, places[0], _MARK_PTS)

    def has_ink(self, view, point):
        scale = view._scene_scale
        center = view.viewportTransform().map(
            QtCore.QPointF(point[0] * scale, point[1] * scale)
        )
        image = view.viewport().grab().toImage()
        return _is_ink(image.pixelColor(int(center.x()), int(center.y())))


class FlippedPageOverlayTests(TurnedPageOverlayTests):
    overlays: ClassVar = {
        "overlay.pdf": (
            (0, _FLIPPED_X),
            (0, _FLIPPED_Y),
            (90, _FLIPPED_X),
            (270, _FLIPPED_Y),
        ),
        "overlay.tif": ((0, _FLIPPED_X), (180, (True, True))),
    }


class LargerDrawingOverlayTests(TurnedPageOverlayTests):
    drawing_size = _LARGER_SIZE
    overlays: ClassVar = {
        "overlay.pdf": (
            (0, _NOT_FLIPPED),
            (90, _NOT_FLIPPED),
            (180, _NOT_FLIPPED),
            (270, _FLIPPED_Y),
        ),
        "overlay.tif": ((0, _FLIPPED_X),),
    }

    def test_both_drawings_keep_the_overlay_in_place_at_every_zoom(self):
        for overlay, cases in self.overlays.items():
            view = self.view(_SHOW_BOTH, base=self.base, overlay=overlay)
            for shown in cases:
                with self.subTest(overlay=overlay, shown=shown):
                    self.shown(view, self.page(*shown, _SHOW_BOTH, overlay))
                    points = [
                        self.place(_overlay_mark_on_the_page(mark), shown)
                        for mark in _MARKS
                    ]
                    for point in points:
                        self.assert_mark_at(view, point, _MARK_PTS)
                    for point in points[1:]:
                        view._clear_visible_frame()
                        view.set_zoom_percent(150.0)
                        view.centerOn(QtCore.QPointF(*point) * view._scene_scale)
                        self.assertIsNone(view._visible_frame_item)
                        self.assert_mark_at(view, point, _MARK_PTS)
                        self.settle(view)
                        self.assertEqual(
                            view._visible_frame_item is not None,
                            self.base == "base.pdf",
                        )
                        self.assert_mark_at(view, point, _MARK_PTS)


class SmallerDrawingOverlayTests(LargerDrawingOverlayTests):
    drawing_size = _SMALLER_SIZE
    overlays: ClassVar = {
        "overlay.pdf": ((0, _FLIPPED_Y), (270, _NOT_FLIPPED)),
        "overlay.tif": ((90, _FLIPPED_X),),
    }


class TallerScanOverlayTests(LargerDrawingOverlayTests):
    base = "base.tif"
    drawing_size = _TALLER_SIZE
    overlays: ClassVar = {
        "overlay.pdf": ((0, _NOT_FLIPPED), (90, _NOT_FLIPPED)),
        "overlay.tif": ((0, _FLIPPED_Y),),
    }

    def place_alone(self, point, shown):
        return _shown_with_the_page(point, *shown)


class ResetOverlayOnALargerDrawingTests(ResetOverlayPictureTests):
    drawing_size = _LARGER_SIZE


if __name__ == "__main__":
    unittest.main()
