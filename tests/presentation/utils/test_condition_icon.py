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


if __name__ == "__main__":
    unittest.main()
