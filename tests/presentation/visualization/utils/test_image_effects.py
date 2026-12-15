import unittest

from PySide6 import QtCore, QtGui, QtWidgets

from ost_visualizer.presentation.visualization.utils import ost_image
from ost_visualizer.presentation.visualization.utils.image_bands import BAND_PIXELS
from ost_visualizer.presentation.visualization.utils.image_effects import (
    apply_page_image_effects,
    bitonal_image,
    invert_image,
    page_effect_paper_color,
    tint_image,
)
from tests.presentation.visualization.utils.image_op_spy import (
    largest_operation,
    recorded_image_operations,
)

_TINTED_COLUMN = 2


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _gray_image(*grays):
    image = QtGui.QImage(len(grays), 1, QtGui.QImage.Format.Format_ARGB32)
    for x, gray in enumerate(grays):
        image.setPixelColor(x, 0, QtGui.QColor(gray, gray, gray))
    return image


def _gray_values(image):
    return [image.pixelColor(x, 0).red() for x in range(image.width())]


class TintImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_tint_image_ignores_grayscale_scanline_padding(self):
        image = QtGui.QImage(5, 2, QtGui.QImage.Format.Format_ARGB32)
        image.fill(QtGui.QColor(255, 255, 255))
        image.setPixelColor(2, 0, QtGui.QColor(0, 0, 0))
        image.setPixelColor(2, 1, QtGui.QColor(0, 0, 0))
        tinted = tint_image(image, 80, 80, 255)
        for y in range(2):
            for x in range(5):
                pixel = tinted.pixelColor(x, y)
                if x == _TINTED_COLUMN:
                    self.assertEqual(pixel, QtGui.QColor(80, 80, 255, 255))
                else:
                    self.assertEqual(pixel.alpha(), 0)

    def test_tint_image_alpha_scales_with_darkness_below_white_threshold(self):
        # Native ost_image.tint_grayscale is real. Opaque tint at black fading
        # linearly to transparent at gray 235 (255 * (1 - gray / 235)); a width
        # of 4 has no scanline padding, covering the unpadded copy path.
        image = QtGui.QImage(4, 2, QtGui.QImage.Format.Format_ARGB32)
        grays = [(0, 128, 200, 255), (255, 200, 128, 0)]
        for y, row in enumerate(grays):
            for x, gray in enumerate(row):
                image.setPixelColor(x, y, QtGui.QColor(gray, gray, gray))
        tinted = tint_image(image, 10, 20, 30)
        expected_alpha = [(255, 116, 38, 0), (0, 38, 116, 255)]
        self.assertEqual((tinted.width(), tinted.height()), (4, 2))
        for y in range(2):
            for x in range(4):
                with self.subTest(x=x, y=y):
                    pixel = tinted.pixelColor(x, y)
                    self.assertEqual(pixel.alpha(), expected_alpha[y][x])
                    if expected_alpha[y][x]:
                        self.assertEqual(pixel.getRgb()[:3], (10, 20, 30))


class BitonalImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_bitonal_image_ignores_null_image_without_qpainter_warning(self):
        messages = []

        def capture_qt_message(_mode, _context, message):
            messages.append(message)

        previous_handler = QtCore.qInstallMessageHandler(capture_qt_message)
        try:
            result = bitonal_image(QtGui.QImage())
        finally:
            QtCore.qInstallMessageHandler(previous_handler)
        self.assertTrue(result.isNull())
        self.assertEqual(
            [message for message in messages if message.startswith("QPainter::")],
            [],
        )

    def test_bitonal_image_clamps_paper_to_220_and_keeps_darker_pixels(self):
        source = _gray_image(255, 220, 200, 0)
        result = bitonal_image(source)
        self.assertEqual(
            [result.pixelColor(x, 0).getRgb() for x in range(4)],
            [
                (220, 220, 220, 255),
                (220, 220, 220, 255),
                (200, 200, 200, 255),
                (0, 0, 0, 255),
            ],
        )
        self.assertEqual(_gray_values(source), [255, 220, 200, 0])


class InvertImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_invert_image_inverts_rgb_keeps_alpha_and_leaves_source_unchanged(self):
        source = QtGui.QImage(2, 1, QtGui.QImage.Format.Format_ARGB32)
        source.setPixelColor(0, 0, QtGui.QColor(10, 20, 30, 128))
        source.setPixelColor(1, 0, QtGui.QColor(255, 255, 255, 255))
        result = invert_image(source)
        self.assertEqual(result.pixelColor(0, 0).getRgb(), (245, 235, 225, 128))
        self.assertEqual(result.pixelColor(1, 0).getRgb(), (0, 0, 0, 255))
        self.assertEqual(source.pixelColor(0, 0).getRgb(), (10, 20, 30, 128))


def _large_frame(width=1100, height=800):
    image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_ARGB32)
    destination = image.bits()
    size = len(destination)
    pattern = bytes((index * 37 + 11) % 256 for index in range(251))
    destination[:] = (pattern * (size // len(pattern) + 1))[:size]
    return image


def _whole_image_bitonal(image):
    result = image.convertToFormat(QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    painter = QtGui.QPainter(result)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Darken)
    painter.fillRect(result.rect(), QtGui.QColor(220, 220, 220))
    painter.end()
    return result


def _whole_image_invert(image):
    inverted = image.copy()
    inverted.invertPixels(QtGui.QImage.InvertMode.InvertRgb)
    return inverted


def _whole_image_tint(image, r, g, b):
    gray = image.convertToFormat(QtGui.QImage.Format.Format_Grayscale8)
    width, height = gray.width(), gray.height()
    per_line = gray.bytesPerLine()
    raw = bytes(gray.constBits())
    data = b"".join(
        raw[row * per_line : row * per_line + width] for row in range(height)
    )
    result = ost_image.tint_grayscale(data, width, height, r, g, b, 235)
    return QtGui.QImage(
        result.to_bytes(), width, height, QtGui.QImage.Format.Format_ARGB32
    ).copy()


class LargeFrameEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def assert_banded_and_identical(self, effect, reference, image):
        self.assertGreater(image.width() * image.height(), 2 * BAND_PIXELS)
        expected = reference(image)
        with recorded_image_operations() as operations:
            actual = effect(image)
        self.assertEqual(actual.format(), expected.format())
        self.assertEqual(bytes(actual.constBits()), bytes(expected.constBits()))
        self.assertLessEqual(largest_operation(operations), BAND_PIXELS)

    def test_bitonal_on_a_large_frame_is_banded_and_unchanged(self):
        self.assert_banded_and_identical(
            bitonal_image, _whole_image_bitonal, _large_frame()
        )

    def test_invert_on_a_large_frame_is_banded_and_unchanged(self):
        self.assert_banded_and_identical(
            invert_image, _whole_image_invert, _large_frame()
        )

    def test_tint_on_a_large_frame_is_banded_and_unchanged(self):
        self.assert_banded_and_identical(
            lambda image: tint_image(image, 80, 80, 255),
            lambda image: _whole_image_tint(image, 80, 80, 255),
            _large_frame(),
        )

    def test_the_native_tint_only_builds_the_colour_table(self):
        """The native tint keeps the interpreter lock for its whole call, so a
        large picture is mapped through its 256 colours in Qt bands, which let
        the UI thread run while a render worker tints a sheet."""
        image = _large_frame()
        with recorded_image_operations() as operations:
            tint_image(image, 255, 80, 80)
        tints = [pixels for name, pixels in operations if name == "tint_grayscale"]
        self.assertEqual(tints, [256])

    def test_tint_matches_the_native_tint_for_every_gray_level_and_width(self):
        ramp = QtGui.QImage(256, 3, QtGui.QImage.Format.Format_Grayscale8)
        for x in range(256):
            for y in range(3):
                ramp.setPixelColor(x, y, QtGui.QColor(x, x, x))
        for color in ((80, 80, 255), (255, 80, 80), (10, 20, 30)):
            for image in (ramp, ramp.copy(0, 0, 253, 3), _large_frame(1101, 801)):
                with self.subTest(color=color, width=image.width()):
                    expected = _whole_image_tint(image, *color)
                    actual = tint_image(image, *color)
                    self.assertEqual(actual.format(), expected.format())
                    self.assertEqual(actual.size(), expected.size())
                    self.assertEqual(
                        bytes(actual.constBits()), bytes(expected.constBits())
                    )

    def test_tint_of_a_null_image_is_null(self):
        self.assertTrue(tint_image(QtGui.QImage(), 80, 80, 255).isNull())

    def test_bitonal_and_invert_together_on_a_large_frame_are_banded_and_unchanged(
        self,
    ):
        self.assert_banded_and_identical(
            lambda image: apply_page_image_effects(image, invert=True, bitonal=True),
            lambda image: _whole_image_invert(_whole_image_bitonal(image)),
            _large_frame(),
        )


class PageImageEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_paper_color_follows_bitonal_then_invert(self):
        self.assertEqual(page_effect_paper_color().getRgb(), (255, 255, 255, 255))
        self.assertEqual(
            page_effect_paper_color(bitonal=True).getRgb(), (220, 220, 220, 255)
        )
        self.assertEqual(page_effect_paper_color(invert=True).getRgb(), (0, 0, 0, 255))
        self.assertEqual(
            page_effect_paper_color(invert=True, bitonal=True).getRgb(),
            (35, 35, 35, 255),
        )

    def test_no_effects_returns_the_same_image_object(self):
        source = _gray_image(255, 0)
        self.assertIs(apply_page_image_effects(source), source)

    def test_effects_render_paper_exactly_as_the_paper_color_predicts(self):
        paper = _gray_image(255, 255)
        for invert in (False, True):
            for bitonal in (False, True):
                if not (invert or bitonal):
                    continue
                with self.subTest(invert=invert, bitonal=bitonal):
                    result = apply_page_image_effects(
                        paper, invert=invert, bitonal=bitonal
                    )
                    expected = page_effect_paper_color(invert=invert, bitonal=bitonal)
                    self.assertEqual(
                        result.pixelColor(0, 0).getRgb()[:3], expected.getRgb()[:3]
                    )
        # Bitonal runs before invert: ink 0 stays 0 then inverts to 255, while
        # invert-first would darken the inverted ink back down to 220.
        ink = _gray_image(0)
        inked = apply_page_image_effects(ink, invert=True, bitonal=True)
        self.assertEqual(inked.pixelColor(0, 0).getRgb()[:3], (255, 255, 255))
        self.assertEqual(_gray_values(paper), [255, 255])
