import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui

from ost_visualizer.domain.entities import pattern
from ost_visualizer.presentation.utils.condition_icon import (
    COLOR_BOX_SIZE,
    make_condition_color_icon,
)
from tests.presentation.dialogs.options.preference_support import (
    _app as _preferences_support__app,
)

_RED_BGR = 0x0000FF
_EXPECTED_TOP_LEFT_FILL = {
    pattern.NONE: "................",
    pattern.SOLID: "################",
    pattern.HORIZONTAL: "####............",
    pattern.VERTICAL: "#...#...#...#...",
    pattern.BACKWARD_DIAG: "#....#....#....#",
    pattern.FORWARD_DIAG: "#......#..#..#..",
    pattern.CROSSHATCH: "#####...#...#...",
    pattern.DIAG_CROSSHATCH: "#....#.#..#..#.#",
    pattern.TRANSPARENT: "#.#..#.##.#..#.#",
    pattern.TRANSPARENT + 1: "................",
}


class ConditionIconPatternTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _preferences_support__app()

    def test_each_pattern_fills_its_own_pixels_with_the_condition_color(self):
        for icon_pattern, expected in _EXPECTED_TOP_LEFT_FILL.items():
            with self.subTest(pattern=icon_pattern):
                image = (
                    make_condition_color_icon(_RED_BGR, icon_pattern)
                    .pixmap(QtCore.QSize(COLOR_BOX_SIZE, COLOR_BOX_SIZE))
                    .toImage()
                )
                filled = "".join(
                    "#"
                    if image.pixelColor(col, row) == QtGui.QColor(255, 0, 0)
                    else "."
                    for row in range(4)
                    for col in range(4)
                )
                self.assertEqual(filled, expected)

    @staticmethod
    def _image(*args):
        icon = make_condition_color_icon(*args)
        return icon.pixmap(QtCore.QSize(12, 12)).toImage()

    def test_the_hatch_repeats_over_the_whole_box_on_white(self):
        rows = {
            pattern.HORIZONTAL: ("############", "............"),
            pattern.VERTICAL: ("#...#...#...", "#...#...#..."),
            pattern.BACKWARD_DIAG: ("#...#...#...", ".#...#...#.."),
            pattern.FORWARD_DIAG: ("#...#...#...", "...#...#...#"),
            pattern.CROSSHATCH: ("############", "#...#...#..."),
            pattern.DIAG_CROSSHATCH: ("#...#...#...", ".#.#.#.#.#.#"),
            pattern.TRANSPARENT: ("#.#.#.#.#.#.", ".#.#.#.#.#.#"),
        }
        names = {"#ff0000": "#", "#ffffff": "."}
        for icon_pattern, expected in rows.items():
            image = self._image(0x0000FF, icon_pattern)
            for row in (0, 1, 4, 5, 8, 9):
                with self.subTest(pattern=icon_pattern, row=row):
                    self.assertEqual(
                        "".join(
                            names[image.pixelColor(col, row).name()]
                            for col in range(12)
                        ),
                        expected[row % 4],
                    )

    def test_each_channel_and_its_gray_come_from_the_bgr_color(self):
        for color, name, gray in (
            (0x563412, "#123456", "#2e2e2e"),
            (0xFF0000, "#0000ff", "#1d1d1d"),
            (0x00FF00, "#00ff00", "#969696"),
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    self._image(color, pattern.SOLID).pixelColor(6, 6).name(), name
                )
                self.assertEqual(
                    self._image(color, pattern.SOLID, True).pixelColor(6, 6).name(),
                    gray,
                )

    def test_white_and_neutral_grays_keep_their_color_in_grayscale(self):
        for level in (0, 2, 128, 254, 255):
            color = level * 0x010101
            with self.subTest(level=level):
                self.assertEqual(
                    self._image(color, pattern.SOLID, True).pixelColor(6, 6).name(),
                    f"#{color:06x}",
                )


if __name__ == "__main__":
    unittest.main()
