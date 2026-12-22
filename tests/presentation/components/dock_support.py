"""A dock host with generated toolbars and panels, driven by real mouse events."""

import os
from dataclasses import dataclass

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import isValid

from ost_visualizer.presentation.components.dock_host import DockHost
from tests.presentation.components.toolbar_visibility_support import (
    register_test_fonts,
)

Qt = QtCore.Qt
Event = QtCore.QEvent.Type
TOOLBARS = ("bar0", "bar1", "bar2")
PANELS = ("panel0", "panel1", "panel2")
PANEL_AREAS = ("left", "left", "right")


def application():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    register_test_fonts()
    return app


def send_mouse(widget, kind, position, button, buttons):
    position = QtCore.QPointF(position)
    event = QtGui.QMouseEvent(
        kind,
        QtCore.QPointF(widget.mapFromGlobal(position)),
        position,
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QtWidgets.QApplication.sendEvent(widget, event)


@dataclass
class DockScene:
    window: QtWidgets.QMainWindow
    tabs: QtWidgets.QTabWidget
    host: DockHost
    toolbars: dict
    panels: dict
    central: QtWidgets.QWidget

    def find(self, name):
        found = [
            widget
            for widget in self.host.findChildren(QtWidgets.QWidget, name)
            if widget.isVisible()
        ]
        return found[0] if found else None

    def handle(self, item):
        """The widget the user grabs: a toolbar grip or a panel title."""
        if item in self.toolbars:
            return self.find(f"dockGrip:{item}")
        return next(
            (
                title
                for title in self.host.findChildren(QtWidgets.QWidget)
                if title.objectName().startswith("dockTitle:")
                and title.isVisible()
                and title.parentWidget() is self.panels[item].parentWidget()
            ),
            None,
        )

    def press(self, item):
        handle = self.handle(item)
        start = handle.mapToGlobal(QtCore.QPoint(5, 5))
        send_mouse(
            handle,
            Event.MouseButtonPress,
            start,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        return handle, start

    def move(self, handle, start, end, steps=4):
        for step in range(1, steps + 1):
            send_mouse(
                handle,
                Event.MouseMove,
                start + (end - start) * step / steps,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
            )

    def release(self, handle, end):
        send_mouse(
            handle,
            Event.MouseButtonRelease,
            end,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
        )

    def drag(self, item, end):
        handle, start = self.press(item)
        self.move(handle, start, end)
        self.release(handle, end)

    def double_click(self, item):
        handle, start = self.press(item)
        self.release(handle, start)
        send_mouse(
            handle,
            Event.MouseButtonDblClick,
            start,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        self.release(handle, start)

    def escape(self):
        QtTest.QTest.keyClick(self.window, Qt.Key.Key_Escape)

    def at(self, x, y):
        """A global position from host coordinates; negatives count from the end."""
        size = self.host.size()
        return self.host.mapToGlobal(
            QtCore.QPoint(
                x if x >= 0 else size.width() + x, y if y >= 0 else size.height() + y
            )
        )

    def edge(self, area):
        return {
            "top": self.at(self.host.width() // 2, 2),
            "bottom": self.at(self.host.width() // 2, -2),
            "left": self.at(2, self.host.height() // 2),
            "right": self.at(-2, self.host.height() // 2),
        }[area]

    def outside(self):
        return self.at(-1, 200) + QtCore.QPoint(120, 0)

    def modes(self):
        return {item: self.host.item_mode(item) for item in self.host.item_ids()}


def make_scene(test, *, panels=True, size=(900, 600)):
    app = application()
    window = QtWidgets.QMainWindow()
    tabs = QtWidgets.QTabWidget()
    tabs.addTab(QtWidgets.QWidget(), "Other")
    host = DockHost()
    central = QtWidgets.QTextEdit()
    host.set_central_widget(central)
    toolbars = {}
    for index, item in enumerate(TOOLBARS):
        toolbar = QtWidgets.QToolBar(window)
        for action in range(3 + index):
            toolbar.addAction(f"a{index}{action}")
        host.add_toolbar(item, f"Bar {index}", toolbar, "top")
        toolbars[item] = toolbar
    contents = {}
    for index, item in enumerate(PANELS if panels else ()):
        content = QtWidgets.QListWidget(window)
        content.addItem(f"Row {index}")
        host.add_panel(item, f"Panel {index}", content, PANEL_AREAS[index])
        contents[item] = content
    host.remember_default_layout()
    tabs.addTab(host, "Docked")
    tabs.setCurrentWidget(host)
    window.setCentralWidget(tabs)
    window.resize(*size)
    window.show()
    app.processEvents()

    def close():
        if isValid(window):
            window.close()
            window.deleteLater()
        app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    test.addCleanup(close)
    return DockScene(window, tabs, host, toolbars, contents, central)
