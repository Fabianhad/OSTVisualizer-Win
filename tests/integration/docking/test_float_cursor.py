"""The cursor over a floating dock window follows the region under the pointer."""

import ctypes
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from ost_visualizer.presentation.components import ost_dock
from ost_visualizer.presentation.utils.dock_items import SIDEBAR_PANELS
from tests.helpers import skips
from tests.integration.cursor.cursor_trace_support import NativeCursor
from tests.integration.docking.test_sidebar_panels import SidebarPanelCase
from tests.presentation.components.dock_support import (
    Event,
    application,
    make_scene,
    send_mouse,
)

Shape = QtCore.Qt.CursorShape
LEFT = QtCore.Qt.MouseButton.LeftButton
NO_BUTTON = QtCore.Qt.MouseButton.NoButton
BORDER = 5
RECT = QtCore.QRect(150, 150, 220, 200)
WIDTH, HEIGHT = RECT.width(), RECT.height()
ZONES = {
    "left": (2, HEIGHT // 2, Shape.SizeHorCursor),
    "right": (WIDTH - 2, HEIGHT // 2, Shape.SizeHorCursor),
    "top": (WIDTH // 2, 2, Shape.SizeVerCursor),
    "bottom": (WIDTH // 2, HEIGHT - 2, Shape.SizeVerCursor),
    "top left": (2, 2, Shape.SizeFDiagCursor),
    "bottom right": (WIDTH - 2, HEIGHT - 2, Shape.SizeFDiagCursor),
    "top right": (WIDTH - 2, 2, Shape.SizeBDiagCursor),
    "bottom left": (2, HEIGHT - 2, Shape.SizeBDiagCursor),
}
SYSTEM_CURSORS = {
    Shape.ArrowCursor: 32512,
    Shape.IBeamCursor: 32513,
    Shape.SizeFDiagCursor: 32642,
    Shape.SizeBDiagCursor: 32643,
    Shape.SizeHorCursor: 32644,
    Shape.SizeVerCursor: 32645,
    Shape.SizeAllCursor: 32646,
}
SETTLE_SECONDS = 2.0


def shape_at(x, y):
    return Shape(ost_dock.float_cursor((WIDTH, HEIGHT), (x, y)))


class CursorDecisionTests(unittest.TestCase):
    def test_every_edge_and_corner_shows_its_direction(self):
        for name, (x, y, shape) in ZONES.items():
            with self.subTest(name):
                self.assertEqual(shape_at(x, y), shape)

    def test_every_other_point_shows_the_arrow(self):
        for x in range(-2, WIDTH + 2):
            for y in range(-2, HEIGHT + 2):
                inner = BORDER <= x < WIDTH - BORDER and BORDER <= y < HEIGHT - BORDER
                outside = not (0 <= x < WIDTH and 0 <= y < HEIGHT)
                self.assertEqual(
                    shape_at(x, y) == Shape.ArrowCursor, inner or outside, (x, y)
                )


class FloatCursorCase(unittest.TestCase):
    def setUp(self):
        self.app = application()
        self.scene = make_scene(self)
        self.host = self.scene.host
        self.content = self.scene.panels["panel0"]
        self.addCleanup(self.host.reset_layout)

    def float_panel(self):
        self.host.float_items(["panel0"], RECT)
        self.app.processEvents()
        self.window = self.content.window()
        self.strip = self.scene.handle("panel0")
        return self.window

    def send(self, kind, x, y, button=NO_BUTTON, buttons=NO_BUTTON):
        send_mouse(
            self.window,
            kind,
            self.window.mapToGlobal(QtCore.QPoint(x, y)),
            button,
            buttons,
        )

    def assert_inside_is_free(self):
        """The strip and the content never take over the arrow of an edge."""
        self.assertEqual(self.strip.cursor().shape(), Shape.ArrowCursor)
        self.assertEqual(self.content.cursor().shape(), Shape.ArrowCursor)
        self.assertEqual(self.content.viewport().cursor().shape(), Shape.ArrowCursor)
        self.assertIsNone(QtGui.QGuiApplication.overrideCursor())


class FloatCursorTests(FloatCursorCase):
    def test_an_edge_cursor_never_reaches_the_strip_or_the_content(self):
        window = self.float_panel()
        field = QtWidgets.QLineEdit(self.content)
        for name, (x, y, shape) in ZONES.items():
            with self.subTest(name):
                self.send(Event.MouseMove, x, y)
                self.assertEqual(window.cursor().shape(), shape)
                self.assert_inside_is_free()
                self.assertEqual(field.cursor().shape(), Shape.IBeamCursor)
        QtCore.QCoreApplication.sendEvent(window, QtCore.QEvent(Event.Leave))
        self.assertEqual(window.cursor().shape(), Shape.ArrowCursor)

    def test_entering_straight_onto_an_edge_shows_its_cursor(self):
        window = self.float_panel()
        for name, (x, y, shape) in ZONES.items():
            with self.subTest(name):
                window.unsetCursor()
                point = QtCore.QPointF(x, y)
                spot = QtCore.QPointF(window.mapToGlobal(point.toPoint()))
                QtCore.QCoreApplication.sendEvent(
                    window, QtGui.QEnterEvent(point, point, spot)
                )
                self.assertEqual(window.cursor().shape(), shape)
                self.assert_inside_is_free()

    def test_dragging_the_strip_shows_the_closed_hand_only_while_it_lasts(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                self.float_panel()
                self.send(Event.MouseMove, *ZONES["top"][:2])
                strip, start = self.scene.press("panel0")
                self.assertIsNone(QtGui.QGuiApplication.overrideCursor())
                end = start + QtCore.QPoint(40, 30)
                self.scene.move(strip, start, end)
                override = QtGui.QGuiApplication.overrideCursor()
                self.assertEqual(override.shape(), Shape.ClosedHandCursor)
                if cancel:
                    self.scene.escape()
                self.scene.release(strip, end)
                self.assert_inside_is_free()

    def test_a_point_resizes_exactly_where_its_cursor_says_so(self):
        for x, y in (
            *((x, y) for x, y, _shape in ZONES.values()),
            (BORDER - 1, 60),
            (BORDER, 60),
            (WIDTH - BORDER - 1, 60),
            (WIDTH - BORDER, 60),
            (60, BORDER),
            (60, HEIGHT - BORDER - 1),
        ):
            with self.subTest(x=x, y=y):
                self.float_panel()
                self.send(Event.MouseButtonPress, x, y, LEFT, LEFT)
                self.assertEqual(
                    self.host.is_interacting(), shape_at(x, y) != Shape.ArrowCursor
                )
                self.send(Event.MouseButtonRelease, x, y, LEFT)
                self.assertFalse(self.host.is_interacting())

    def test_the_cursor_is_checked_again_when_a_resize_ends(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                window = self.float_panel()
                x, y, shape = ZONES["right"]
                self.send(Event.MouseMove, x, y)
                self.send(Event.MouseButtonPress, x, y, LEFT, LEFT)
                self.send(Event.MouseMove, x - 60, y, NO_BUTTON, LEFT)
                self.assertEqual(window.cursor().shape(), shape)
                if cancel:
                    self.scene.escape()
                    self.assertEqual(window.width(), WIDTH)
                    self.send(Event.MouseButtonRelease, x - 60, y, LEFT)
                    self.assertEqual(window.cursor().shape(), Shape.ArrowCursor)
                else:
                    self.send(Event.MouseButtonRelease, window.width() - 2, y, LEFT)
                    self.assertEqual(window.cursor().shape(), shape)
                self.assert_inside_is_free()

    def test_a_docked_or_slid_out_panel_sets_no_cursor_of_its_own(self):
        attribute = QtCore.Qt.WidgetAttribute.WA_SetCursor
        stack = self.content.parentWidget()
        self.assertFalse(stack.testAttribute(attribute))
        window = self.float_panel()
        self.send(Event.MouseMove, *ZONES["left"][:2])
        self.assertTrue(window.testAttribute(attribute))
        self.host.redock_items(["panel0"])
        self.app.processEvents()
        self.assertFalse(self.content.parentWidget().testAttribute(attribute))
        self.host.set_auto_hidden("panel0", True)
        self.host.open_edge_panel("panel0")
        self.window = self.content.window()
        self.send(Event.MouseMove, *ZONES["left"][:2])
        self.assertEqual(self.window.cursor().shape(), Shape.ArrowCursor)
        self.assertIsNone(QtGui.QGuiApplication.overrideCursor())

    def test_a_floating_toolbar_keeps_the_move_cursor_on_its_grip_only(self):
        self.host.float_items(["bar0"], QtCore.QRect(150, 150, 120, 30))
        toolbar = self.scene.toolbars["bar0"]
        self.window = toolbar.window()
        for x, y in ((0, 0), (2, 10), (self.window.width() - 1, 10)):
            self.send(Event.MouseMove, x, y)
            self.assertEqual(self.window.cursor().shape(), Shape.ArrowCursor)
        self.assertEqual(toolbar.cursor().shape(), Shape.ArrowCursor)
        self.assertEqual(
            self.scene.handle("bar0").cursor().shape(), Shape.SizeAllCursor
        )


class RealMouse:
    """Moves the real mouse and waits until Windows shows the expected cursor."""

    def __init__(self, test):
        self.test = test
        self.native = NativeCursor()
        self.user32 = ctypes.WinDLL("user32")
        self.user32.GetCursor.restype = ctypes.c_void_p
        self.user32.LoadCursorW.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        self.user32.LoadCursorW.restype = ctypes.c_void_p
        self.handles = {
            self.user32.LoadCursorW(None, number): shape
            for shape, number in SYSTEM_CURSORS.items()
        }
        test.addCleanup(QtGui.QCursor.setPos, QtGui.QCursor.pos())

    def expect(self, widget, point, shape, step):
        target = widget.mapToGlobal(QtCore.QPoint(*point))
        deadline = time.perf_counter() + SETTLE_SECONDS
        while True:
            QtGui.QCursor.setPos(target)
            QtTest.QTest.qWait(30)
            handle = self.user32.GetCursor()
            shown = self.handles.get(handle, handle)
            if shown == shape or time.perf_counter() >= deadline:
                break
        self.test.assertIsNone(self.native.covering_process(), step)
        self.test.assertEqual(shown, shape, step)
        self.test.assertIsNone(QtGui.QGuiApplication.overrideCursor(), step)


@skips.requires_native_windows_qt
class NativeFloatCursorTests(FloatCursorCase):
    def setUp(self):
        super().setUp()
        self.scene.window.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint)
        self.scene.window.move(100, 100)
        self.scene.window.show()
        self.app.processEvents()
        self.mouse = RealMouse(self)

    def float_over_the_text(self):
        """Over the text editor, so that outside the window is the I-beam."""
        corner = self.scene.central.mapToGlobal(QtCore.QPoint(60, 40))
        self.host.float_items(["panel0"], QtCore.QRect(corner, RECT.size()))
        self.app.processEvents()
        self.window = self.content.window()
        self.strip = self.scene.handle("panel0")

    def test_native_edge_strip_content_and_outside(self):
        self.float_over_the_text()
        middle = (WIDTH // 2, HEIGHT // 2)
        for name, (x, y, shape) in ZONES.items():
            with self.subTest(name):
                self.mouse.expect(self.window, (x, y), shape, "edge")
                self.mouse.expect(self.strip, (40, 8), Shape.ArrowCursor, "strip")
                self.mouse.expect(self.window, (x, y), shape, "edge again")
                self.mouse.expect(self.window, middle, Shape.ArrowCursor, "content")
                self.mouse.expect(self.window, (-20, 90), Shape.IBeamCursor, "outside")
                self.mouse.expect(
                    self.strip, (40, 8), Shape.ArrowCursor, "from outside"
                )

    def test_native_docking_and_closing_under_the_pointer_leave_no_cursor(self):
        for name in ("docked", "closed"):
            with self.subTest(name):
                self.host.set_item_visible("panel0", True)
                self.float_over_the_text()
                x, y, shape = ZONES["right"]
                self.mouse.expect(self.window, (x, y), shape, "edge")
                if name == "docked":
                    self.host.redock_items(["panel0"])
                else:
                    self.window.close()
                self.app.processEvents()
                spot = self.scene.central.mapFromGlobal(QtGui.QCursor.pos())
                self.mouse.expect(
                    self.scene.central, spot.toTuple(), Shape.IBeamCursor, name
                )


@skips.requires_native_windows_qt
class NativeSidebarCursorTests(SidebarPanelCase):
    def test_native_sidebars_of_the_main_window(self):
        siblings = QtCore.Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings
        self.app.setAttribute(siblings, False)
        with self.main_window() as window:
            window.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint)
            window.move(0, 0)
            host = self.open_takeoff(window, (1200, 800))
            window.set_pan_sidebar_visible(True)
            mouse = RealMouse(self)
            for panel in SIDEBAR_PANELS:
                host.float_items([panel.key], QtCore.QRect(500, 300, 360, 260))
                self.app.processEvents()
                floating = self.contents[panel.key].window()
                strip = self.scene.handle(panel.key)
                with self.subTest(panel.key):
                    mouse.expect(floating, (2, 130), Shape.SizeHorCursor, "edge")
                    mouse.expect(strip, (40, 8), Shape.ArrowCursor, "strip")
                    mouse.expect(floating, (358, 258), Shape.SizeFDiagCursor, "corner")
                    mouse.expect(floating, (180, 130), Shape.ArrowCursor, "content")
                host.redock_items([panel.key])
            self.close(window)


if __name__ == "__main__":
    unittest.main()
