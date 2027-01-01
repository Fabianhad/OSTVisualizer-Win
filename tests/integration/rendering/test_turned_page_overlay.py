import dataclasses
import itertools
import math
import time
import unittest
from typing import ClassVar

from PySide6 import QtCore, QtGui

from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.infrastructure.providers import PageCache
from ost_visualizer.presentation.visualization.pdf.services.composite_renderer import (
    CompositeRenderer,
)
from tests.integration.rendering.test_overlay_zoom_painting import (
    _HEIGHT_PTS,
    _SHOW_BOTH,
    _SHOW_ORIGINAL,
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


def _marked_image(size=_STORED_SIZE, dpi=72, marks=_MARKS):
    pixels = (round(side * dpi / 72) for side in size)
    image = QtGui.QImage(*pixels, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor(255, 255, 255))
    painter = QtGui.QPainter(image)
    painter.scale(dpi / 72, dpi / 72)
    for x, y in marks:
        painter.fillRect(
            QtCore.QRectF(x - _MARK_PTS / 2, y - _MARK_PTS / 2, _MARK_PTS, _MARK_PTS),
            QtGui.QColor(0, 0, 0),
        )
    painter.end()
    image.setDotsPerMeterX(round(dpi / 0.0254))
    image.setDotsPerMeterY(round(dpi / 0.0254))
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


def _is_drawing_ink(color):
    return max(color.green(), color.blue()) < _INK_LIMIT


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

    def assert_mark_at(self, view, point, size_pts, is_ink=_is_ink):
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
            if image.valid(x, y) and is_ink(image.pixelColor(x, y))
        ]
        self.assertTrue(ink, "no mark there")
        self.assertAlmostEqual(sum(x for x, _ in ink) / len(ink), center.x(), delta=1.5)
        self.assertAlmostEqual(sum(y for _, y in ink) / len(ink), center.y(), delta=1.5)

    def preview_loaded(self, view):
        deadline = time.monotonic() + _WAIT_SECONDS
        while time.monotonic() < deadline:
            self.app.processEvents()
            if None not in (
                view._overlay_move_preview_base_item,
                view._overlay_move_preview_overlay_item,
            ):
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


class PageWithoutAStoredSizeTests(LargerDrawingOverlayTests):
    drawing_size = _STORED_SIZE
    overlays: ClassVar = {
        "overlay.pdf": ((0, _NOT_FLIPPED), (90, _NOT_FLIPPED), (0, _FLIPPED_X)),
        "overlay.tif": ((0, _NOT_FLIPPED),),
    }
    stored_size = (0.0, 0.0)

    def page(self, *args):
        width, height = self.stored_size
        return dataclasses.replace(
            super().page(*args), width_pts=width, height_pts=height
        )

    def test_the_plan_looks_like_one_stored_with_the_size_of_its_drawing(self):
        for overlay, show_mode in itertools.product(
            self.overlays, (_SHOW_BOTH, _SHOW_OVERLAY)
        ):
            with self.subTest(overlay=overlay, show_mode=show_mode):
                shown = self.overlays[overlay][0]
                without_a_size = self.page(*shown, show_mode, overlay)
                pictures = []
                for page in (without_a_size, super().page(*shown, show_mode, overlay)):
                    view = self.view(show_mode)
                    self.shown(view, page)
                    pictures.append(view.viewport().grab().toImage())
                self.assertEqual(*pictures)

    def test_an_alignment_in_progress_shows_where_the_overlay_will_be(self):
        view = self.view(_SHOW_BOTH)
        view.set_editing_enabled(True)
        shown = (0, _NOT_FLIPPED)
        self.shown(view, self.page(*shown, _SHOW_BOTH))
        self.assertTrue(view.start_overlay_alignment())
        self.preview_loaded(view)
        x, y = _overlay_mark_on_the_page(_MARKS[0])
        self.assertTrue(view.add_overlay_alignment_point((x, y)))
        self.assertTrue(view.add_overlay_alignment_point((x + 72.0, y + 36.0)))
        moved = (_RECT[0] + 96.0, _RECT[1] + 48.0, *_RECT[2:])
        self.assert_preview_marks(view, shown, moved, _ROTATION + _DESKEW)

    def test_the_zoomed_overlay_alone_is_drawn_sharp(self):
        view = self.view(_SHOW_OVERLAY)
        self.shown(view, self.page(0, _NOT_FLIPPED, _SHOW_OVERLAY))
        self.zoom_in(view)


class PageWithoutAStoredWidthTests(PageWithoutAStoredSizeTests):
    overlays: ClassVar = {"overlay.pdf": ((90, _NOT_FLIPPED),)}
    stored_size = (0.0, _HEIGHT_PTS)


class TallerScanOverlayTests(LargerDrawingOverlayTests):
    base = "base.tif"
    drawing_size = _TALLER_SIZE
    overlays: ClassVar = {
        "overlay.pdf": ((0, _NOT_FLIPPED), (90, _NOT_FLIPPED)),
        "overlay.tif": ((0, _FLIPPED_Y),),
    }

    def place_alone(self, point, shown):
        return _shown_with_the_page(point, *shown)


class EditStartedWithTheOverlayAloneTests(_OverlayPictureHarness):
    drawings = (
        ("base.pdf", _STORED_SIZE, 72),
        ("base.tif", _STORED_SIZE, 150),
        ("base.tif", _STORED_SIZE, 50),
        ("base.tif", _TALLER_SIZE, 150),
    )
    turns = (
        (0, _NOT_FLIPPED),
        (90, _FLIPPED_X),
        (180, _FLIPPED_Y),
        (270, (True, True)),
    )

    def place_alone(self, point, shown):
        return _shown_with_the_page(point, *shown)

    def check_each_drawing_and_turn(self, check):
        for (base, size, dpi), overlay in itertools.product(
            self.drawings, ("overlay.pdf", "overlay.tif")
        ):
            self.base = base
            self.assertTrue(
                _marked_image(size, dpi).save(str(self.folder / "base.tif"))
            )
            view = self.view(_SHOW_OVERLAY, base=base, overlay=overlay)
            view.set_editing_enabled(True)
            view.set_overlay_placement_save_handler(lambda *_args: True)
            for shown in self.turns:
                with self.subTest(
                    base=base, size=size, dpi=dpi, overlay=overlay, shown=shown
                ):
                    self.shown(view, self.page(*shown, _SHOW_OVERLAY, overlay))
                    check(view, shown, size)

    def assert_drawing_marks(self, view, shown, size):
        item = view._overlay_move_preview_base_item
        rect = item.boundingRect()
        for mark in _MARKS:
            drawn = item.sceneTransform().map(
                QtCore.QPointF(
                    mark[0] / size[0] * rect.width(), mark[1] / size[1] * rect.height()
                )
            )
            x, y = self.place_alone(mark, shown)
            self.assertAlmostEqual(drawn.x() / view._scene_scale, x, delta=0.5)
            self.assertAlmostEqual(drawn.y() / view._scene_scale, y, delta=0.5)

    def drawing_mark_in_the_picture(self, view, mark, shown):
        point = QtCore.QPointF(*self.place_alone(mark, shown)) * view._scene_scale
        center = view.mapFromScene(point)
        reach = round(_MARK_PTS * view._scene_scale * view.transform().m11())
        image = view.viewport().grab().toImage()
        inked = [
            (x, y)
            for x in range(center.x() - reach, center.x() + reach + 1)
            for y in range(center.y() - reach, center.y() + reach + 1)
            if image.valid(x, y) and image.pixelColor(x, y).blue() < _INK_LIMIT
        ]
        self.assertTrue(inked, "no drawing mark there")
        xs, ys = zip(*inked, strict=True)
        return QtCore.QPoint(round(sum(xs) / len(xs)), round(sum(ys) / len(ys)))

    def check_move(self, view, shown, size):
        self.assertTrue(view.show_overlay_move_handle())
        self.preview_loaded(view)
        self.assert_drawing_marks(view, shown, size)

    def check_alignment(self, view, shown, size):
        self.assertTrue(view.start_overlay_alignment())
        self.preview_loaded(view)
        self.assert_drawing_marks(view, shown, size)
        drawing_marks = [
            self.drawing_mark_in_the_picture(view, mark, shown) for mark in _MARKS
        ]
        for mark, drawing_mark in zip(_MARKS, drawing_marks, strict=True):
            on_page = view._overlay_align_placement.to_page(
                mark[0] / _WIDTH_PTS, mark[1] / _HEIGHT_PTS
            )
            scene = QtCore.QPointF(*self.place_alone(on_page, shown))
            clicks = (
                view.mapFromScene(scene * view._scene_scale),
                drawing_mark,
            )
            for click in clicks:
                view._handle_overlay_align_press(click)
            self.assertEqual(view._overlay_align_message, "")
        self.assertTrue(view.apply_overlay_alignment())
        self.settle(view)
        page = view._current_page
        for mark in _MARKS:
            aligned = _overlay_mark_on_the_page(
                mark,
                page.overlay_rect,
                page.overlay_rotation + page.deskew_rotation_overlay,
            )
            self.assertLess(math.dist(aligned, mark), 6.0)

    def test_a_point_of_a_scan_below_the_stored_page_aligns_the_overlay(self):
        self.base = "base.tif"
        below = (500.0, _HEIGHT_PTS + 60.0)
        scan = _marked_image(_TALLER_SIZE, marks=(below,))
        self.assertTrue(scan.save(str(self.folder / "base.tif")))
        for show_mode in (_SHOW_ORIGINAL, _SHOW_OVERLAY, _SHOW_BOTH):
            view = self.view(show_mode, base="base.tif")
            view.set_editing_enabled(True)
            view.set_overlay_placement_save_handler(lambda *_args: True)
            size = _STORED_SIZE if show_mode == _SHOW_OVERLAY else _TALLER_SIZE
            for shown in self.turns:
                with self.subTest(show_mode=show_mode, shown=shown):
                    self.shown(view, self.page(*shown, show_mode))
                    self.assertTrue(view.start_overlay_alignment())
                    self.preview_loaded(view)
                    for point in (_overlay_mark_on_the_page(_MARKS[0]), below):
                        scene = QtCore.QPointF(
                            *_shown_with_the_page(point, *shown, size)
                        )
                        view._handle_overlay_align_press(
                            view.mapFromScene(scene * view._scene_scale)
                        )
                    self.assertEqual(view._overlay_align_message, "")
                    self.assertTrue(view.apply_overlay_alignment())
                    self.settle(view)
                    page = view._current_page
                    aligned = _overlay_mark_on_the_page(_MARKS[0], page.overlay_rect)
                    self.assertLess(math.dist(aligned, below), 6.0)

    def test_a_scan_below_the_stored_page_can_be_scrolled_to_during_an_alignment(self):
        self.assertTrue(_marked_image(_TALLER_SIZE).save(str(self.folder / "base.tif")))
        self.base = "base.tif"
        view = self.view(_SHOW_OVERLAY, base="base.tif")
        view.set_editing_enabled(True)
        view.set_overlay_placement_save_handler(lambda *_args: True)
        end_of_the_scan = (500.0, _TALLER_SIZE[1])

        def can_be_scrolled_to():
            scene = QtCore.QPointF(*_shown_with_the_page(end_of_the_scan, *shown))
            view.set_zoom_percent(300.0)
            view.centerOn(scene * view._scene_scale)
            return (
                view.viewport()
                .rect()
                .contains(view.mapFromScene(scene * view._scene_scale))
            )

        def leave_by_applying():
            view.add_overlay_alignment_point(_overlay_mark_on_the_page(_MARKS[0]))
            view.add_overlay_alignment_point(_MARKS[0])
            self.assertTrue(view.apply_overlay_alignment())

        for shown, leave in itertools.product(
            self.turns, (view.cancel_overlay_move_mode, leave_by_applying)
        ):
            with self.subTest(shown=shown, leave=leave.__name__):
                self.shown(view, self.page(*shown, _SHOW_OVERLAY))
                before = view.sceneRect()
                self.assertFalse(can_be_scrolled_to())
                self.assertTrue(view.start_overlay_alignment())
                self.preview_loaded(view)
                self.assertTrue(can_be_scrolled_to())
                leave()
                self.settle(view)
                self.assertEqual(view.sceneRect(), before)

    def test_the_move_preview_shows_the_drawing_at_its_place(self):
        self.check_each_drawing_and_turn(self.check_move)

    def test_clicking_the_marks_in_the_picture_aligns_the_overlay(self):
        self.check_each_drawing_and_turn(self.check_alignment)


class ResetOverlayOnALargerDrawingTests(ResetOverlayPictureTests):
    drawing_size = _LARGER_SIZE


class VeryLargeScanTests(_OverlayPictureHarness):
    base = "base.tif"
    native = (4800.0, 4800.0)
    larger = (7200.0, 6000.0)

    def large_view(self, size, show_mode):
        width, height = self.drawing_size = size
        self.marks = (
            (width - 300.0, height - 250.0),
            (width - 300.0, 300.0),
            (300.0, height - 250.0),
        )
        scan = _marked_image(size, marks=self.marks)
        scan = scan.convertToFormat(QtGui.QImage.Format.Format_Grayscale8)
        self.assertTrue(scan.save(str(self.folder / self.base)))
        return self.view(show_mode, base=self.base, size_pts=size)

    def page(self, rotation, flips, show_mode, overlay="overlay.pdf"):
        width, height = self.drawing_size
        return dataclasses.replace(
            super().page(rotation, flips, show_mode, overlay),
            width_pts=width,
            height_pts=height,
        )

    def assert_full_size(self, view, shown):
        rect = view._background_item.boundingRect()
        self.assertEqual((rect.width(), rect.height()), self.drawing_size)
        self.assertEqual(view._scene_scale, 1.0)
        for mark in self.marks:
            self.assert_mark_at(
                view, self.place(mark, shown), _MARK_PTS, _is_drawing_ink
            )

    def assert_overlay_marks(self, view, shown):
        for mark in _MARKS:
            point = self.place(_overlay_mark_on_the_page(mark), shown)
            self.assert_mark_at(view, point, _MARK_PTS)

    def test_every_mode_shows_the_sheet_in_its_full_size(self):
        for size, turns in (
            (self.native, ((0, _NOT_FLIPPED), (180, _FLIPPED_Y))),
            (self.larger, ((0, _NOT_FLIPPED), (90, _FLIPPED_X), (270, (True, True)))),
        ):
            view = self.large_view(size, _SHOW_ORIGINAL)
            for shown, mode in itertools.product(
                turns, (_SHOW_ORIGINAL, _SHOW_OVERLAY, _SHOW_BOTH)
            ):
                with self.subTest(size=size, shown=shown, mode=mode):
                    self.shown(view, self.page(*shown, mode))
                    if mode != _SHOW_OVERLAY:
                        self.assert_full_size(view, shown)
                    if mode != _SHOW_ORIGINAL:
                        self.assert_overlay_marks(view, shown)

    def test_the_picture_is_native_as_long_as_it_can_be_cached(self):
        for size in (self.native, self.larger):
            with self.subTest(size=size):
                view = self.large_view(size, _SHOW_BOTH)
                picture = view._background_item._image
                self.assertLessEqual(
                    picture.sizeInBytes(), PageCache.PAGE_CACHE_MAX_SINGLE_IMAGE_BYTES
                )
                self.assertEqual(
                    (picture.width(), picture.height()) == size, size == self.native
                )

    def test_a_detached_plan_shows_the_same_full_size(self):
        view = self.large_view(self.larger, _SHOW_BOTH)
        view.set_owns_page_view_state(False)
        shown = (90, _NOT_FLIPPED)
        self.shown(view, self.page(*shown, _SHOW_BOTH))
        self.assert_full_size(view, shown)
        self.assert_overlay_marks(view, shown)

    def test_a_takeoff_lies_on_the_drawing_it_was_drawn_on(self):
        view = self.large_view(self.larger, _SHOW_ORIGINAL)
        condition = Condition(uid="2", condition_type=Condition.TYPE_AREA)
        x, y = self.marks[0]
        left, top, right, bottom = (
            side * 96.0 / 72.0
            for side in (x - _MARK_PTS, y - _MARK_PTS, x + _MARK_PTS, y + _MARK_PTS)
        )
        corners = [left, top, right, top, right, bottom, left, bottom]
        for shown in ((0, _NOT_FLIPPED), (90, _FLIPPED_X)):
            with self.subTest(shown=shown):
                page = self.page(*shown, _SHOW_ORIGINAL)
                self.shown(view, page)
                self.assert_full_size(view, shown)
                takeoff = Takeoff("1", "2", "p1", position=corners)
                view.load_page(page, [takeoff], {"2": condition}, {"2": "#00aa00"})
                self.settle(view)
                (item,) = view._uid_to_items["1"]
                center = item.sceneBoundingRect().center()
                place = self.place(self.marks[0], shown)
                self.assertAlmostEqual(center.x(), place[0], delta=1.0)
                self.assertAlmostEqual(center.y(), place[1], delta=1.0)

    def test_an_alignment_on_such_a_sheet_ends_on_the_drawing(self):
        for mode, shown in (
            (_SHOW_BOTH, (90, _FLIPPED_X)),
            (_SHOW_OVERLAY, (0, _NOT_FLIPPED)),
        ):
            with self.subTest(mode=mode, shown=shown):
                view = self.large_view(self.larger, _SHOW_BOTH)
                view.set_editing_enabled(True)
                view.set_overlay_placement_save_handler(lambda *_args: True)
                self.shown(view, self.page(*shown, mode))
                self.assertTrue(view.start_overlay_alignment())
                self.preview_loaded(view)
                rect = view._overlay_move_preview_base_item.boundingRect()
                scale = view._scene_scale
                for side, expected in zip(
                    (rect.width(), rect.height()), self.drawing_size, strict=True
                ):
                    self.assertAlmostEqual(side / scale, expected, delta=2.0)
                for mark in self.marks:
                    self.assert_mark_at(
                        view, self.place(mark, shown), _MARK_PTS, _is_drawing_ink
                    )
                for mark in _MARKS:
                    on_page = view._overlay_align_placement.to_page(
                        mark[0] / _WIDTH_PTS, mark[1] / _HEIGHT_PTS
                    )
                    target = (mark[0] * 3.0, mark[1] * 3.0)
                    self.assertTrue(view.add_overlay_alignment_point(on_page))
                    self.assertTrue(view.add_overlay_alignment_point(target))
                self.assertTrue(view.apply_overlay_alignment())
                self.settle(view)
                for mark in _MARKS:
                    target = (mark[0] * 3.0, mark[1] * 3.0)
                    self.assert_mark_at(view, self.place(target, shown), _MARK_PTS * 3)


class ScanWithoutHighResolutionTests(_OverlayPictureHarness):
    base = "base.tif"

    def test_a_scan_keeps_the_size_of_the_page(self):
        view = self.view(_SHOW_BOTH, base=self.base)
        view.set_disable_high_resolution_images(True)
        for mode in (_SHOW_ORIGINAL, _SHOW_BOTH):
            with self.subTest(mode=mode):
                self.shown(view, self.page(0, _NOT_FLIPPED, mode))
                rect = view._background_item.boundingRect()
                self.assertEqual((rect.width(), rect.height()), _STORED_SIZE)


if __name__ == "__main__":
    unittest.main()
