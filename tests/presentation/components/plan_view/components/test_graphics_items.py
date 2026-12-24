import os
import unittest
from pathlib import Path

from PySide6 import QtCore, QtTest, QtWidgets
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
)
from PySide6.QtWidgets import (
    QApplication,
    QStyleOptionGraphicsItem,
)

from ost_visualizer.presentation.components.plan_view.components.graphics_items import (
    ClippedTextGraphicsItem,
    ImageBackgroundItem,
    TextTurnPreview,
    TileGraphicsItem,
    apply_page_transform,
    center_upright_label,
    is_mirrored,
    place_text_on_page,
    put_upright_label_below,
    set_text_layout,
    set_upright_label_layout,
    text_layout_position,
    update_text_on_page,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtGui

from tests.presentation.dialogs.options.preference_support import (
    _app as _preferences_support__app,
    _FakePainter as _preferences_support__FakePainter,
)

_OVERFLOW_TEXT_Y = 24
_TEXTBOX_WIDTH = 60
_TEXTBOX_HEIGHT = 18


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ClippedTextGraphicsItemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def test_clipped_text_item_inline_edit_bounds_use_textbox_not_text_height(self):
        item = ClippedTextGraphicsItem(
            "Short",
            QtCore.QRectF(0.0, 0.0, 140.0, 90.0),
        )
        item.setFont(QFont("Arial", 10))
        item.setTextWidth(140.0)
        natural_text_rect = item.text_bounding_rect()
        self.assertEqual(item.boundingRect(), QtCore.QRectF(0.0, 0.0, 140.0, 90.0))
        self.assertLess(natural_text_rect.height(), item.boundingRect().height())
        item.setPlainText("Line 1\nLine 2\nLine 3\nLine 4\nLine 5\nLine 6")
        overflowing_text_rect = item.text_bounding_rect()
        self.assertEqual(item.boundingRect(), QtCore.QRectF(0.0, 0.0, 140.0, 90.0))
        self.assertGreater(overflowing_text_rect.height(), item.boundingRect().height())

    def test_clipped_text_item_clip_rect_is_copied_and_drives_bounding_rect(self):
        source_rect = QtCore.QRectF(0.0, 0.0, 140.0, 90.0)
        item = ClippedTextGraphicsItem("Short", source_rect)
        source_rect.setWidth(10.0)
        self.assertEqual(item.clip_rect(), QtCore.QRectF(0.0, 0.0, 140.0, 90.0))
        returned_rect = item.clip_rect()
        returned_rect.setHeight(1.0)
        self.assertEqual(item.clip_rect(), QtCore.QRectF(0.0, 0.0, 140.0, 90.0))
        replacement_rect = QtCore.QRectF(5.0, 6.0, 30.0, 20.0)
        item.set_clip_rect(replacement_rect)
        replacement_rect.setWidth(99.0)
        self.assertEqual(item.clip_rect(), QtCore.QRectF(5.0, 6.0, 30.0, 20.0))
        self.assertEqual(item.boundingRect(), QtCore.QRectF(5.0, 6.0, 30.0, 20.0))

    def test_clipped_text_annotation_paints_only_inside_textbox(self):
        item = ClippedTextGraphicsItem(
            "Line 1\nLine 2\nLine 3",
            QtCore.QRectF(0.0, 0.0, 60.0, 18.0),
        )
        item.setFont(QFont("Arial", 24))
        item.setDefaultTextColor(QColor("black"))
        item.setTextWidth(120.0)

        def painted_alpha_pixels(clip_rect):
            item.set_clip_rect(clip_rect)
            image = QImage(160, 100, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QPainter(image)
            try:
                item.paint(painter, QStyleOptionGraphicsItem(), None)
            finally:
                painter.end()
            return {
                (x, y)
                for y in range(image.height())
                for x in range(image.width())
                if QColor.fromRgba(image.pixel(x, y)).alpha() > 0
            }

        unclipped_pixels = painted_alpha_pixels(QtCore.QRectF(0.0, 0.0, 160.0, 100.0))
        self.assertTrue(
            any(y >= _OVERFLOW_TEXT_Y for _x, y in unclipped_pixels),
            "control: unclipped text must extend below the 18px textbox",
        )
        self.assertTrue(
            any(x >= _TEXTBOX_WIDTH for x, _y in unclipped_pixels),
            "control: unclipped text must extend right of the 60px textbox",
        )
        clipped_pixels = painted_alpha_pixels(QtCore.QRectF(0.0, 0.0, 60.0, 18.0))
        self.assertTrue(clipped_pixels)
        self.assertEqual(
            {
                (x, y)
                for x, y in clipped_pixels
                if y >= _TEXTBOX_HEIGHT or x >= _TEXTBOX_WIDTH
            },
            set(),
        )
        self.assertEqual(
            clipped_pixels,
            {
                (x, y)
                for x, y in unclipped_pixels
                if y < _TEXTBOX_HEIGHT and x < _TEXTBOX_WIDTH
            },
        )


class GraphicsItemsPreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def tearDown(self):
        self.app.processEvents()

    def test_background_images_smooth_but_high_resolution_tiles_stay_crisp_at_one_to_one(
        self,
    ):
        image = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        background = ImageBackgroundItem(image, 100.0, 100.0)
        tile = TileGraphicsItem(
            image,
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
        )
        self.assertTrue(
            background._should_smooth_transform(_preferences_support__FakePainter())
        )
        self.assertFalse(
            tile._should_smooth_transform(_preferences_support__FakePainter())
        )
        self.assertTrue(
            tile._should_smooth_transform(
                _preferences_support__FakePainter(
                    transform=QtGui.QTransform().scale(2.0, 2.0)
                )
            )
        )
        self.assertTrue(
            tile._should_smooth_transform(
                _preferences_support__FakePainter(device_pixel_ratio=2.0)
            )
        )

    def test_tile_smoothing_follows_effective_device_scale_within_tolerance(self):
        image = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        tile = TileGraphicsItem(
            image,
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
        )

        def scale(x, y):
            return QtGui.QTransform().scale(x, y)

        cases = (
            ("within tolerance above", scale(1.009, 1.009), 1.0, False),
            ("within tolerance below", scale(0.991, 0.991), 1.0, False),
            ("beyond tolerance above", scale(1.02, 1.02), 1.0, True),
            ("beyond tolerance below", scale(0.98, 0.98), 1.0, True),
            ("downscaled", scale(0.5, 0.5), 1.0, True),
            ("only x crisp", scale(1.0, 2.0), 1.0, True),
            ("only y crisp", scale(2.0, 1.0), 1.0, True),
            ("hidpi compensated", scale(0.5, 0.5), 2.0, False),
            ("rotated one to one", QtGui.QTransform().rotate(30.0), 1.0, False),
        )
        for label, transform, device_pixel_ratio, expected in cases:
            with self.subTest(case=label):
                painter = _preferences_support__FakePainter(
                    transform=transform, device_pixel_ratio=device_pixel_ratio
                )
                self.assertIs(tile._should_smooth_transform(painter), expected)

    def test_tile_smoothing_accounts_for_scene_rect_versus_image_size(self):
        image = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        enlarged_tile = TileGraphicsItem(
            image,
            QtCore.QRectF(0.0, 0.0, 200.0, 200.0),
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
        )
        self.assertTrue(
            enlarged_tile._should_smooth_transform(_preferences_support__FakePainter())
        )
        self.assertFalse(
            enlarged_tile._should_smooth_transform(
                _preferences_support__FakePainter(
                    transform=QtGui.QTransform().scale(0.5, 0.5)
                )
            )
        )

    def test_cleared_tile_image_is_never_smoothed_and_paint_leaves_hint_alone(self):
        image = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        tile = TileGraphicsItem(
            image,
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
        )
        tile.clear_image()
        self.assertFalse(
            tile._should_smooth_transform(
                _preferences_support__FakePainter(
                    transform=QtGui.QTransform().scale(2.0, 2.0)
                )
            )
        )
        target = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        painter = QtGui.QPainter(target)
        try:
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
            tile.paint(painter, None)
            self.assertTrue(
                painter.testRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            )
        finally:
            painter.end()

    def test_paint_sets_smooth_render_hint_from_the_smoothing_decision(self):
        image = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        image.fill(QtGui.QColor("red"))
        scene_rect = QtCore.QRectF(0.0, 0.0, 100.0, 100.0)
        background = ImageBackgroundItem(image, 100.0, 100.0)
        tile = TileGraphicsItem(image, scene_rect, scene_rect)
        for label, item, scale, expected_hint in (
            ("background at one to one", background, 1.0, True),
            ("tile at one to one", tile, 1.0, False),
            ("tile upscaled", tile, 2.0, True),
        ):
            with self.subTest(case=label):
                target = QtGui.QImage(200, 200, QtGui.QImage.Format.Format_ARGB32)
                painter = QtGui.QPainter(target)
                try:
                    painter.setRenderHint(
                        QtGui.QPainter.RenderHint.SmoothPixmapTransform,
                        not expected_hint,
                    )
                    painter.scale(scale, scale)
                    item.paint(painter, None)
                    self.assertIs(
                        painter.testRenderHint(
                            QtGui.QPainter.RenderHint.SmoothPixmapTransform
                        ),
                        expected_hint,
                    )
                finally:
                    painter.end()


def _quadrant_image():
    """4x2 image: red/blue on the top row, green/yellow on the bottom row."""
    image = QtGui.QImage(4, 2, QtGui.QImage.Format.Format_ARGB32)
    image.setPixelColor(0, 0, QtGui.QColor(255, 0, 0))
    image.setPixelColor(1, 0, QtGui.QColor(255, 0, 0))
    image.setPixelColor(2, 0, QtGui.QColor(0, 0, 255))
    image.setPixelColor(3, 0, QtGui.QColor(0, 0, 255))
    image.setPixelColor(0, 1, QtGui.QColor(0, 255, 0))
    image.setPixelColor(1, 1, QtGui.QColor(0, 255, 0))
    image.setPixelColor(2, 1, QtGui.QColor(255, 255, 0))
    image.setPixelColor(3, 1, QtGui.QColor(255, 255, 0))
    return image


class GraphicsItemsGeometryAndPaintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()

    def tearDown(self):
        self.app.processEvents()

    def assertColourNear(self, actual, expected, tolerance=24):
        # Smoothed scaling blends neighbouring blocks slightly; the four test colours
        # are far apart, so a small per-channel tolerance still identifies the block.
        for channel in ("red", "green", "blue", "alpha"):
            self.assertLessEqual(
                abs(getattr(actual, channel)() - getattr(expected, channel)()),
                tolerance,
                msg=f"{channel}: {actual.getRgb()} vs {expected.getRgb()}",
            )

    @staticmethod
    def _paint(item, size, transform=None):
        target = QtGui.QImage(size[0], size[1], QtGui.QImage.Format.Format_ARGB32)
        target.fill(QtGui.QColor(0, 0, 0, 0))
        painter = QtGui.QPainter(target)
        try:
            if transform is not None:
                painter.setTransform(transform)
            item.paint(painter, None)
        finally:
            painter.end()
        return target

    def test_bounding_rects_are_the_scene_rects_given_at_construction(self):
        image = _quadrant_image()
        background = ImageBackgroundItem(image, 120.0, 80.0)
        tile = TileGraphicsItem(
            image,
            QtCore.QRectF(10.0, 20.0, 30.0, 40.0),
            QtCore.QRectF(2.0, 0.0, 2.0, 2.0),
        )
        self.assertEqual(
            background.boundingRect(), QtCore.QRectF(0.0, 0.0, 120.0, 80.0)
        )
        self.assertEqual(tile.boundingRect(), QtCore.QRectF(10.0, 20.0, 30.0, 40.0))

    def test_background_item_paints_the_whole_image_scaled_into_the_scene_rect(self):
        item = ImageBackgroundItem(_quadrant_image(), 32.0, 16.0)
        target = self._paint(item, (32, 16))
        # Block centres only: the item smooths, so block edges are interpolated.
        expected = {
            (8, 4): QtGui.QColor(255, 0, 0),
            (24, 4): QtGui.QColor(0, 0, 255),
            (8, 12): QtGui.QColor(0, 255, 0),
            (24, 12): QtGui.QColor(255, 255, 0),
        }
        for (x, y), colour in expected.items():
            with self.subTest(pixel=(x, y)):
                self.assertColourNear(target.pixelColor(x, y), colour)

    def test_tile_paints_only_its_source_rect_into_its_scene_rect(self):
        tile = TileGraphicsItem(
            _quadrant_image(),
            QtCore.QRectF(10.0, 10.0, 20.0, 10.0),
            QtCore.QRectF(2.0, 0.0, 2.0, 2.0),
        )
        target = self._paint(tile, (40, 30))
        # The right half of the image (blue over yellow) fills the 20x10 scene rect.
        self.assertColourNear(target.pixelColor(20, 12), QtGui.QColor(0, 0, 255))
        self.assertColourNear(target.pixelColor(20, 18), QtGui.QColor(255, 255, 0))
        for x, y in ((5, 15), (35, 15), (20, 5), (20, 25)):
            with self.subTest(outside=(x, y)):
                self.assertEqual(target.pixelColor(x, y).alpha(), 0)

    def test_smoothing_ratio_pairs_each_axis_with_its_own_dimensions(self):
        image = QtGui.QImage(80, 40, QtGui.QImage.Format.Format_ARGB32)

        def tile(width, height):
            return TileGraphicsItem(
                image,
                QtCore.QRectF(0.0, 0.0, width, height),
                QtCore.QRectF(0.0, 0.0, 80.0, 40.0),
            )

        def smooth(item, transform=None):
            return item._should_smooth_transform(
                _preferences_support__FakePainter(transform=transform)
            )

        self.assertIs(smooth(tile(80.0, 40.0)), False)
        self.assertIs(smooth(tile(160.0, 40.0)), True)
        self.assertIs(smooth(tile(80.0, 80.0)), True)
        self.assertIs(smooth(tile(40.0, 40.0)), True)
        self.assertIs(smooth(tile(80.0, 20.0)), True)
        # Anisotropic transforms are matched axis by axis with the item geometry.
        self.assertIs(
            smooth(tile(160.0, 20.0), QtGui.QTransform().scale(0.5, 2.0)), False
        )
        self.assertIs(
            smooth(tile(80.0, 40.0), QtGui.QTransform().scale(2.0, 0.5)), True
        )

    def test_smoothing_ignores_translation_and_keeps_inclusive_tolerance_edges(self):
        image = QtGui.QImage(100, 100, QtGui.QImage.Format.Format_ARGB32)
        tile = TileGraphicsItem(
            image,
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
            QtCore.QRectF(0.0, 0.0, 100.0, 100.0),
        )

        def smooth(transform):
            return tile._should_smooth_transform(
                _preferences_support__FakePainter(transform=transform)
            )

        moved = QtGui.QTransform().translate(30.0, 50.0)
        self.assertIs(smooth(moved), False)
        self.assertIs(smooth(moved.rotate(30.0)), False)
        self.assertIs(
            smooth(QtGui.QTransform().translate(7.0, 3.0).scale(2.0, 2.0)), True
        )
        # Both edges of the 1% band are still crisp; just beyond them is smoothed.
        self.assertIs(smooth(QtGui.QTransform().scale(0.99, 0.99)), False)
        self.assertIs(smooth(QtGui.QTransform().scale(1.01, 1.01)), False)
        # 0.99005 is inside the band, while its reciprocal (1.01005) would not be.
        self.assertIs(smooth(QtGui.QTransform().scale(0.99005, 0.99005)), False)
        self.assertIs(smooth(QtGui.QTransform().scale(1.0101, 1.0101)), True)
        self.assertIs(smooth(QtGui.QTransform().scale(0.9899, 0.9899)), True)
        # Each axis must be crisp on its own.
        self.assertIs(smooth(QtGui.QTransform().scale(1.0, 1.0101)), True)
        self.assertIs(smooth(QtGui.QTransform().scale(1.0101, 1.0)), True)

    def test_images_one_pixel_wide_or_tall_are_still_measured(self):
        for width, height in ((1, 1), (1, 5), (5, 1)):
            with self.subTest(size=(width, height)):
                image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_ARGB32)
                tile = TileGraphicsItem(
                    image,
                    QtCore.QRectF(0.0, 0.0, float(width), float(height)),
                    QtCore.QRectF(0.0, 0.0, float(width), float(height)),
                )
                self.assertIs(
                    tile._should_smooth_transform(_preferences_support__FakePainter()),
                    False,
                )
                self.assertIs(
                    tile._should_smooth_transform(
                        _preferences_support__FakePainter(
                            transform=QtGui.QTransform().scale(2.0, 2.0)
                        )
                    ),
                    True,
                )

    def test_cleared_image_reports_a_plain_false_and_stops_painting(self):
        tile = TileGraphicsItem(
            _quadrant_image(),
            QtCore.QRectF(0.0, 0.0, 8.0, 4.0),
            QtCore.QRectF(0.0, 0.0, 4.0, 2.0),
        )
        tile.clear_image()
        self.assertIs(
            tile._should_smooth_transform(_preferences_support__FakePainter()), False
        )
        target = self._paint(tile, (8, 4))
        self.assertEqual(target.pixelColor(2, 2).alpha(), 0)

    def test_clipped_text_set_clip_rect_notifies_the_scene_of_old_and_new_bounds(self):
        scene = QtWidgets.QGraphicsScene(QtCore.QRectF(0.0, 0.0, 400.0, 400.0))
        item = ClippedTextGraphicsItem("Text", QtCore.QRectF(0.0, 0.0, 20.0, 20.0))
        scene.addItem(item)
        QtTest.QTest.qWait(30)
        changed = []

        def extend(rects):
            return changed.extend(rects)

        scene.changed.connect(extend)
        item.set_clip_rect(QtCore.QRectF(200.0, 200.0, 20.0, 20.0))
        QtTest.QTest.qWait(30)
        union = QtCore.QRectF()
        for rect in changed:
            union = union.united(rect)
        self.assertTrue(union.contains(QtCore.QRectF(0.0, 0.0, 20.0, 20.0)))
        self.assertTrue(union.contains(QtCore.QRectF(200.0, 200.0, 20.0, 20.0)))

    def test_clipped_text_paint_restores_the_painter_state(self):
        item = ClippedTextGraphicsItem("Text", QtCore.QRectF(0.0, 0.0, 30.0, 20.0))
        target = QtGui.QImage(60, 40, QtGui.QImage.Format.Format_ARGB32)
        painter = QtGui.QPainter(target)
        try:
            painter.setPen(QtGui.QColor("red"))
            painter.setTransform(QtGui.QTransform().translate(3.0, 4.0))
            self.assertFalse(painter.hasClipping())
            item.paint(painter, QStyleOptionGraphicsItem(), None)
            self.assertFalse(painter.hasClipping())
            self.assertEqual(painter.pen().color(), QtGui.QColor("red"))
            self.assertEqual(
                painter.worldTransform(), QtGui.QTransform().translate(3.0, 4.0)
            )
        finally:
            painter.end()


class _UpdateRecordingTextItem(ClippedTextGraphicsItem):
    def __init__(self, text, clip_rect):
        super().__init__(text, clip_rect)
        self.update_calls = 0

    def update(self, *args):
        self.update_calls += 1
        super().update(*args)


class ClippedTextRepaintRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()

    def test_set_clip_rect_requests_a_repaint_and_stores_a_copy(self):
        item = _UpdateRecordingTextItem("Text", QtCore.QRectF(0.0, 0.0, 20.0, 20.0))
        new_rect = QtCore.QRectF(5.0, 6.0, 30.0, 40.0)
        item.set_clip_rect(new_rect)
        self.assertEqual(item.update_calls, 1)
        self.assertEqual(item.clip_rect(), QtCore.QRectF(5.0, 6.0, 30.0, 40.0))
        self.assertEqual(item.boundingRect(), QtCore.QRectF(5.0, 6.0, 30.0, 40.0))
        new_rect.setWidth(99.0)
        self.assertEqual(item.clip_rect().width(), 30.0)


class PageTextLayoutTests(unittest.TestCase):
    """The place of a text on a turned page comes from its place on the plain page."""

    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()

    QUARTER = QtGui.QTransform().rotate(-90.0)
    MIRROR = QtGui.QTransform().scale(-1.0, 1.0)

    def _note(self, angle=0.0):
        item = ClippedTextGraphicsItem("Text", QtCore.QRectF(0.0, 0.0, 40.0, 20.0))
        item.setPos(100.0, 50.0)
        item.setTransformOriginPoint(20.0, 10.0)
        item.setRotation(angle)
        return item

    @staticmethod
    def _center(item):
        return item.mapToScene(item.boundingRect().center())

    @staticmethod
    def _state(item):
        return item.pos(), item.transformOriginPoint(), item.rotation()

    def _assert_center(self, item, x, y):
        center = self._center(item)
        self.assertAlmostEqual(center.x(), x, places=6)
        self.assertAlmostEqual(center.y(), y, places=6)

    def test_a_note_turns_with_the_page_and_goes_back_exactly(self):
        for angle, turned, mirrored in ((0.0, 270.0, 0.0), (30.0, 300.0, 330.0)):
            with self.subTest(angle=angle):
                item = self._note(angle)
                before = self._state(item)
                place_text_on_page(item, self.QUARTER)
                self._assert_center(item, 60.0, -120.0)
                self.assertAlmostEqual(item.rotation(), turned)
                place_text_on_page(item, self.MIRROR)
                self._assert_center(item, -120.0, 60.0)
                self.assertAlmostEqual(item.rotation(), mirrored)
                place_text_on_page(item, None)
                self.assertEqual(self._state(item), before)
                self.assertTrue(item.transform().isIdentity())

    def test_the_place_uses_the_turning_point_of_the_note(self):
        item = self._note(90.0)
        item.setTransformOriginPoint(0.0, 0.0)
        self._assert_center(item, 90.0, 70.0)
        before = self._state(item)
        place_text_on_page(item, self.QUARTER)
        self._assert_center(item, 70.0, -90.0)
        place_text_on_page(item, None)
        self.assertEqual(self._state(item), before)
        TextTurnPreview.of(item).turn(QtCore.QPointF(), 0.0)
        self.assertEqual(self._state(item), before)

    def test_a_turn_preview_goes_back_to_the_first_turning_point(self):
        item = self._note(90.0)
        item.setTransformOriginPoint(0.0, 0.0)
        before = self._state(item)
        preview = TextTurnPreview.of(item)
        preview.turn(QtCore.QPointF(90.0, 0.0), 90.0)
        self._assert_center(item, 20.0, 0.0)
        preview.turn(QtCore.QPointF(90.0, 0.0), 0.0)
        self.assertEqual(self._state(item), before)

    def test_a_note_of_a_mirrored_and_turned_page_reads_forwards(self):
        item = self._note(30.0)
        place_text_on_page(item, QtGui.QTransform().rotate(-90.0).scale(-1.0, 1.0))
        self._assert_center(item, 60.0, 120.0)
        self.assertAlmostEqual(item.rotation(), 240.0)

    def test_the_same_page_again_keeps_a_dragged_text_where_it_is(self):
        item = self._note()
        place_text_on_page(item, self.QUARTER)
        item.moveBy(7.0, 9.0)
        place_text_on_page(item, QtGui.QTransform(self.QUARTER))
        self._assert_center(item, 67.0, -111.0)
        self.assertEqual(text_layout_position(item), QtCore.QPointF(100.0, 50.0))
        place_text_on_page(item, self.MIRROR)
        self._assert_center(item, -120.0, 60.0)

    def test_a_line_label_is_never_upside_down(self):
        for direction, transform, angle in (
            ((1.0, 0.0), QtGui.QTransform().rotate(-180.0), 0.0),
            ((3.0, 0.0), self.QUARTER, 270.0),
            ((-3.0, 0.0), self.QUARTER, 90.0),
            ((0.0, 5.0), QtGui.QTransform().rotate(-180.0), 270.0),
            ((1.0, 1.0), self.MIRROR, 315.0),
            ((1.0, 0.0), QtGui.QTransform().translate(0.0, 500.0), 0.0),
        ):
            with self.subTest(direction=direction, angle=angle):
                item = self._note()
                set_text_layout(item, QtCore.QPointF(*direction))
                place_text_on_page(item, transform)
                self.assertAlmostEqual(item.rotation() % 360.0, angle, places=6)

    def test_an_upright_label_keeps_its_distance_to_the_turned_anchor(self):
        item = self._note()
        set_upright_label_layout(item, QtCore.QRectF(0.0, 0.0, 60.0, 10.0), 4.0)
        self.assertEqual(item.pos(), QtCore.QPointF(10.0, 14.0))
        place_text_on_page(item, self.QUARTER)
        self.assertEqual(item.pos(), QtCore.QPointF(-15.0, 4.0))
        self.assertEqual(item.rotation(), 0.0)

    def test_a_label_below_another_one_stays_below_it(self):
        upper, lower = self._note(), self._note()
        lower.set_clip_rect(QtCore.QRectF(0.0, 0.0, 60.0, 20.0))
        center_upright_label(upper, (200.0, 100.0))
        put_upright_label_below(lower, upper, 4.0)
        for transform, x, y in (
            (None, 200.0, 100.0),
            (self.QUARTER, 100.0, -200.0),
            (self.MIRROR, -200.0, 100.0),
        ):
            with self.subTest(center=(x, y)):
                place_text_on_page(upper, transform)
                place_text_on_page(lower, transform)
                self._assert_center(upper, x, y)
                self._assert_center(lower, x, y + 24.0)

    def test_a_grown_text_is_placed_again_from_its_corner(self):
        item = self._note()
        update_text_on_page(item)
        self.assertEqual(text_layout_position(item), QtCore.QPointF(100.0, 50.0))
        place_text_on_page(item, self.QUARTER)
        item.set_clip_rect(QtCore.QRectF(0.0, 0.0, 80.0, 20.0))
        update_text_on_page(item)
        self._assert_center(item, 60.0, -140.0)
        self.assertEqual(text_layout_position(item), QtCore.QPointF(100.0, 50.0))
        place_text_on_page(item, self.MIRROR)
        self._assert_center(item, -140.0, 60.0)
        item.set_clip_rect(QtCore.QRectF(0.0, 0.0, 40.0, 20.0))
        update_text_on_page(item)
        self._assert_center(item, -120.0, 60.0)

    def test_a_shape_takes_the_page_transform_itself(self):
        shape = QtWidgets.QGraphicsRectItem(0.0, 0.0, 5.0, 5.0)
        note = self._note()
        for item in (shape, note):
            apply_page_transform(item, self.QUARTER)
        self.assertEqual(shape.transform(), self.QUARTER)
        self.assertTrue(note.transform().isIdentity())
        self._assert_center(note, 60.0, -120.0)

    def test_only_one_flip_mirrors_a_page(self):
        for x, y, mirrored in (
            (1.0, 1.0, False),
            (-1.0, 1.0, True),
            (1.0, -1.0, True),
            (-1.0, -1.0, False),
        ):
            with self.subTest(flips=(x, y)):
                transform = QtGui.QTransform().rotate(-90.0).scale(x, y)
                self.assertEqual(is_mirrored(transform), mirrored)

    def test_a_turn_preview_starts_again_from_the_first_place(self):
        item = self._note(30.0)
        place_text_on_page(item, self.QUARTER)
        before = self._state(item)
        preview = TextTurnPreview.of(item)
        pivot = QtCore.QPointF(60.0, -100.0)
        for degrees in (45.0, 90.0):
            preview.turn(pivot, degrees)
        self._assert_center(item, 80.0, -100.0)
        self.assertAlmostEqual(item.rotation() % 360.0, 30.0)
        preview.turn(pivot, 0.0)
        self.assertEqual(self._state(item), before)

    def test_a_turned_line_label_stays_readable(self):
        for transform, degrees, angle in (
            (None, 90.0, 90.0),
            (None, 135.0, 315.0),
            (self.QUARTER, 90.0, 0.0),
            (self.QUARTER, -45.0, 45.0),
        ):
            with self.subTest(degrees=degrees, angle=angle):
                item = self._note()
                set_text_layout(item, QtCore.QPointF(1.0, 0.0))
                if transform is not None:
                    place_text_on_page(item, transform)
                center = self._center(item)
                TextTurnPreview.of(item).turn(center, degrees)
                self.assertAlmostEqual(item.rotation() % 360.0, angle, places=6)
                self._assert_center(item, center.x(), center.y())
