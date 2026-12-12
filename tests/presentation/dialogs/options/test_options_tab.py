import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import delete, isValid
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.presentation.dialogs.options.dialog import OptionsDialog
from ost_visualizer.presentation.texts import (
    OPTIONS_LABEL_EDGES,
    OPTIONS_LABEL_GRAYSCALE,
    OPTIONS_LABEL_TOWER_CRANE,
    OPTIONS_TOOLTIP_EDGES,
    OPTIONS_TOOLTIP_TOWER_CRANE,
)


class ViewTogglesRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        font_directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for filename in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(font_directory / filename))

    def setUp(self):
        self.dialog = OptionsDialog(Config())
        self.addCleanup(
            lambda: delete(self.dialog) if isValid(self.dialog) else None
        )
        self.dialog.show()
        self.app.processEvents()
        self.checks = [
            self.dialog._grayscale_check,
            self.dialog._edges_check,
            self.dialog._tower_crane_check,
        ]

    def test_the_three_checkboxes_share_one_row_in_order(self):
        self.assertEqual(
            [check.text() for check in self.checks],
            [OPTIONS_LABEL_GRAYSCALE, OPTIONS_LABEL_EDGES, OPTIONS_LABEL_TOWER_CRANE],
        )
        self.assertEqual(
            [check.toolTip() for check in self.checks[1:]],
            [OPTIONS_TOOLTIP_EDGES, OPTIONS_TOOLTIP_TOWER_CRANE],
        )
        parent = self.checks[0].parentWidget()
        tops = [check.mapTo(parent, QtCore.QPoint(0, 0)) for check in self.checks]
        self.assertEqual(len({point.y() for point in tops}), 1, tops)
        lefts = [point.x() for point in tops]
        self.assertEqual(lefts, sorted(lefts))
        self.assertEqual(len(set(lefts)), 3)
        for previous, following in zip(self.checks, self.checks[1:]):
            self.assertLessEqual(
                previous.mapTo(parent, QtCore.QPoint(previous.width(), 0)).x(),
                following.mapTo(parent, QtCore.QPoint(0, 0)).x(),
            )

    def _single_click(self, widget):
        interval = QtGui.QGuiApplication.styleHints().mouseDoubleClickInterval()
        QtTest.QTest.qWait(interval + 50)
        QtTest.QTest.mouseClick(
            widget,
            QtCore.Qt.MouseButton.LeftButton,
            pos=QtCore.QPoint(8, widget.height() // 2),
        )

    def test_the_row_keeps_the_tab_order_and_every_checkbox_works(self):
        self.assertIs(self.checks[0].nextInFocusChain(), self.checks[1])
        self.assertIs(self.checks[1].nextInFocusChain(), self.checks[2])
        for check in self.checks:
            with self.subTest(check=check.text()):
                self.assertTrue(check.isVisible())
                self.assertTrue(check.isEnabled())
                before = check.isChecked()
                self._single_click(check)
                self.assertEqual(check.isChecked(), not before)
                self._single_click(check)
                self.assertEqual(check.isChecked(), before)

    def test_at_the_minimum_size_no_checkbox_is_clipped(self):
        self.dialog.resize(self.dialog.minimumSizeHint())
        self.app.processEvents()
        for check in self.checks:
            with self.subTest(check=check.text()):
                self.assertTrue(check.isVisible())
                self.assertGreaterEqual(check.width(), check.sizeHint().width())
                self.assertGreaterEqual(check.height(), check.sizeHint().height())


if __name__ == "__main__":
    unittest.main()
