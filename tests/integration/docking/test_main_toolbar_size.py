"""The Main toolbar takes the room its buttons need and looks like the dock
toolbars, at 100 % and at a higher screen scale."""

import os
import subprocess
import sys
import unittest

from PySide6 import QtCore, QtGui, QtWidgets

import tests.integration.docking.test_layout_persistence as persistence
from ost_visualizer.presentation.components.content_tool_bar import ContentToolBar
from tests.helpers.child_environment import isolated_child_environment

SCALE_VARIABLE = "QT_SCALE_FACTOR"
METRIC = QtWidgets.QStyle.PixelMetric.PM_ToolBarHandleExtent


def rules(toolbar):
    margins = toolbar.layout().contentsMargins()
    button = toolbar.widgetForAction(toolbar.actions()[1])
    return {
        "icon": toolbar.iconSize().toTuple(),
        "spacing": toolbar.layout().spacing(),
        "margins": (margins.left(), margins.top(), margins.right(), margins.bottom()),
        "grip": toolbar.style().pixelMetric(METRIC, None, toolbar),
        "button": button.size().toTuple(),
        "separators": sum(action.isSeparator() for action in toolbar.actions()),
    }


def content_width(toolbar):
    rule = rules(toolbar)
    widths = [toolbar.widgetForAction(a).width() for a in toolbar.actions()]
    return (
        rule["grip"]
        + rule["margins"][0]
        + sum(widths)
        + rule["spacing"] * (len(widths) - 1)
        + rule["margins"][2]
    )


def color_under_the_buttons(widget):
    image = widget.grab().toImage()
    return QtGui.QColor(
        image.pixelColor(image.width() // 2, image.height() - 1)
    ).getRgb()


class MainToolbarSizeTests(persistence.DockLayoutPersistenceTests):
    def test_width_height_and_look_follow_the_dock_toolbars(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.resize(1500, 900)
            self.app.processEvents()
            scale = float(os.environ.get(SCALE_VARIABLE, "1"))
            self.assertEqual(window.devicePixelRatioF(), scale)
            main = window._main_toolbar
            frame = host.findChild(QtWidgets.QWidget, "dockToolbar:tools_toolbar")
            dock = frame.findChild(QtWidgets.QToolBar)
            self.assertEqual(rules(main), rules(dock))
            self.assertEqual(frame.width(), content_width(dock))
            self.assertEqual(main.width(), content_width(main))
            self.assertLess(main.width(), window.width() // 2)
            self.assertEqual(main.height(), frame.height())
            self.assertEqual(
                color_under_the_buttons(main), color_under_the_buttons(frame)
            )
            self.close(window)

    def test_the_width_follows_the_text_on_the_buttons(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            main = window._main_toolbar
            with_text = main.width()
            button = window._cover_sheet_button
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
            self.app.processEvents()
            self.assertLess(main.width(), with_text)
            self.assertEqual(main.width(), content_width(main))
            button.setToolButtonStyle(
                QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            )
            self.app.processEvents()
            self.assertEqual(main.width(), with_text)
            self.close(window)

    def test_at_the_side_it_is_as_long_as_its_buttons_and_back_on_top_as_wide(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            main = window._main_toolbar
            wide = main.width()
            areas = QtCore.Qt.ToolBarArea
            window.addToolBar(areas.LeftToolBarArea, main)
            self.app.processEvents()
            self.assertEqual(main.size(), main.sizeHint())
            self.assertLess(main.width(), main.height())
            long = main.height()
            for visible in (False, True):
                main.actions()[1].setVisible(visible)
                self.app.processEvents()
                self.assertEqual(main.height(), main.sizeHint().height())
                self.assertEqual(main.height() == long, visible)
            window.addToolBar(areas.TopToolBarArea, main)
            self.app.processEvents()
            self.assertEqual(main.width(), wide)
            self.close(window)

    def test_a_floating_toolbar_has_no_limit_until_it_docks_again(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.deleteLater)
        toolbar = ContentToolBar(window)
        window.addToolBar(toolbar)
        toolbar.addAction("Button")
        window.show()
        self.app.processEvents()
        docked = toolbar.maximumWidth()
        self.assertEqual(docked, toolbar.sizeHint().width())
        floating = QtCore.Qt.WindowType.Tool | QtCore.Qt.WindowType.FramelessWindowHint
        toolbar.setParent(window, floating)
        self.assertTrue(toolbar.isFloating())
        toolbar.addAction("Another")
        toolbar.topLevelChanged.emit(True)
        self.assertGreater(toolbar.maximumWidth(), 10 * docked)

    def test_a_narrow_window_keeps_every_button_reachable(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.deleteLater)
        window.setCentralWidget(QtWidgets.QWidget())
        toolbar = ContentToolBar(window)
        window.addToolBar(toolbar)
        for index in range(8):
            toolbar.addAction(f"Button {index}")
        more = toolbar.findChild(QtWidgets.QToolButton, "qt_toolbar_ext_button")
        window.resize(1200, 300)
        window.show()
        self.app.processEvents()
        wide = toolbar.width()
        self.assertEqual((wide, more.isVisible()), (content_width(toolbar), False))
        window.resize(wide - 40, 300)
        self.app.processEvents()
        self.assertEqual((toolbar.width(), more.isVisible()), (wide - 40, True))
        toolbar.actions()[0].setText("A much longer first button")
        self.app.processEvents()
        self.assertEqual((toolbar.width(), more.isVisible()), (wide - 40, True))
        window.resize(1200, 300)
        self.app.processEvents()
        self.assertEqual(toolbar.width(), content_width(toolbar))
        self.assertGreater(toolbar.width(), wide)
        self.assertFalse(more.isVisible())

    def test_the_rules_hold_at_a_higher_scale(self):
        names = [
            f"{__name__}.MainToolbarSizeTests.{name}"
            for name in vars(MainToolbarSizeTests)
            if name.startswith("test_") and name != self._testMethodName
        ]
        for scale in ("1.5", "2"):
            with self.subTest(scale=scale):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", *names],
                    env=isolated_child_environment(self, **{SCALE_VARIABLE: scale}),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=120,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"Ran {len(names)} tests", result.stderr)


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(
        MainToolbarSizeTests(name)
        for name in loader.getTestCaseNames(MainToolbarSizeTests)
        if name in vars(MainToolbarSizeTests)
    )


if __name__ == "__main__":
    unittest.main()
