"""The dock host behind its adapter: real widgets and real mouse events."""

import ast
import json
import re
import unittest
from pathlib import Path

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.domain.entities.config import Config
from ost_visualizer.presentation.components import dock_host
from ost_visualizer.presentation.components.dock_host import (
    DockHost,
    ost_dock,
    require_dock_api,
)
from ost_visualizer.presentation.errors import dock_module_unavailable
from ost_visualizer.presentation.utils.palette_themes import build_palette
from tests.presentation.components.dock_support import (
    TOOLBARS,
    Event,
    Qt,
    application,
    make_scene,
    send_mouse,
)

AREAS = ("bottom", "left", "right", "top")
SETTLE_MS = 450


class UnshownDockHostTests(unittest.TestCase):
    def test_a_host_that_was_never_shown_leaves_its_central_widget_a_usable_size(
        self,
    ):
        application()
        page = QtWidgets.QWidget()
        self.addCleanup(page.deleteLater)
        host = DockHost(page)
        central = QtWidgets.QTextEdit()
        host.add_toolbar("bar", "Bar", QtWidgets.QToolBar())
        host.set_central_widget(central)
        host.remember_default_layout()
        self.assertEqual(central.size(), central.sizeHint())


class DockModuleTests(unittest.TestCase):
    def test_the_module_was_built_with_the_qt_version_pyside_runs(self):
        self.assertEqual(ost_dock.QT_VERSION, QtCore.qVersion())

    def test_an_old_interface_and_a_load_failure_name_the_remedy(self):
        require_dock_api(dock_host.DOCK_API_VERSION)
        with self.assertRaisesRegex(ImportError, r"old build.*setup-cpp\.ps1"):
            require_dock_api(dock_host.DOCK_API_VERSION + 1)
        self.assertRegex(
            str(dock_module_unavailable(ImportError("DLL load failed"))),
            r"DLL load failed.*setup-cpp\.ps1",
        )

    def test_the_adapter_uses_only_bound_names(self):
        tree = ast.parse(Path(dock_host.__file__).read_text(encoding="utf-8"))
        used = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "_native"
        }
        self.assertGreater(len(used), 20)
        self.assertEqual(used - set(dir(ost_dock.DockHost)), set())

    def test_a_deleted_host_raises_instead_of_crashing(self):
        application()
        host = DockHost()
        native = host._native
        delete(host)
        self.assertFalse(native.alive())
        with self.assertRaisesRegex(RuntimeError, "already deleted"):
            native.save()

    def test_a_wrong_widget_type_is_refused(self):
        application()
        host = DockHost()
        self.addCleanup(host.deleteLater)
        with self.assertRaises(ValueError):
            host.add_toolbar("x", "X", QtWidgets.QLabel("x", host))
        self.assertEqual(host.item_ids(), ())


class DockToolbarTests(unittest.TestCase):
    def setUp(self):
        self.app = application()
        self.scene = make_scene(self)
        self.host = self.scene.host

    def assert_sound(self):
        self.assertEqual(self.host.layout_problems(), [])
        self.assertFalse(self.host.is_interacting())
        self.assertIsNone(self.scene.find("dockIndicator"))
        self.assertIsNone(self.scene.find("dockGhost"))
        self.assertIsNone(QtGui.QGuiApplication.overrideCursor())

    def lines(self, area="top"):
        return json.loads(self.host.save_layout())["areas"][area]["lines"]

    def test_each_toolbar_docks_in_each_area_with_its_orientation(self):
        for item in TOOLBARS:
            for area in AREAS:
                with self.subTest(item=item, area=area):
                    self.scene.drag(item, self.scene.edge(area))
                    self.assertEqual(self.host.item_area(item), area)
                    vertical = area in ("left", "right")
                    self.assertEqual(
                        self.scene.toolbars[item].orientation(),
                        Qt.Orientation.Vertical
                        if vertical
                        else Qt.Orientation.Horizontal,
                    )
                    self.assertTrue(self.scene.toolbars[item].isVisible())
                    self.assert_sound()

    def test_a_toolbar_floats_and_a_double_click_returns_it_to_its_place(self):
        before = self.host.save_layout()
        self.scene.drag("bar1", self.scene.outside())
        self.assertEqual(self.host.item_mode("bar1"), "floating")
        window = self.scene.toolbars["bar1"].window()
        self.assertIsNot(window, self.scene.window)
        self.assertEqual(window.windowType(), Qt.WindowType.Tool)
        self.assertTrue(window.isVisible())
        self.scene.double_click("bar1")
        self.assertEqual(self.host.save_layout(), before)
        self.assertIs(self.scene.toolbars["bar1"].window(), self.scene.window)
        self.assert_sound()

    def test_a_horizontal_drag_of_the_grip_reorders_the_row(self):
        target = self.host.item_rect("bar0")
        self.scene.drag("bar2", target.topLeft() + QtCore.QPoint(3, 14))
        self.assertEqual(self.lines(), [["bar2", "bar0", "bar1"]])
        self.assertLess(
            self.host.item_rect("bar2").x(), self.host.item_rect("bar0").x()
        )
        self.assert_sound()

    def test_escape_cancels_at_any_moment_and_the_late_release_does_nothing(self):
        for item, end in (
            ("bar1", self.scene.edge("left")),
            ("bar1", self.scene.outside()),
            ("panel0", self.scene.edge("bottom")),
        ):
            with self.subTest(item=item, end=end):
                before = self.host.save_layout()
                handle, start = self.scene.press(item)
                self.scene.move(handle, start, end)
                self.assertTrue(self.host.is_interacting())
                self.scene.escape()
                self.assert_sound()
                self.scene.release(handle, end)
                self.assertEqual(self.host.save_layout(), before)
                self.assert_sound()

    def test_escape_puts_a_moved_floating_window_back(self):
        self.host.float_items(["bar1"], QtCore.QRect(100, 300, 150, 30))
        window = self.scene.toolbars["bar1"].window()
        before = (window.geometry(), self.host.save_layout())
        handle, start = self.scene.press("bar1")
        self.scene.move(handle, start, start + QtCore.QPoint(90, 60))
        self.assertNotEqual(window.geometry(), before[0])
        self.scene.escape()
        self.assertEqual((window.geometry(), self.host.save_layout()), before)

    def test_escape_reaches_the_application_when_nothing_is_dragged(self):
        pressed = []
        shortcut = QtGui.QShortcut(
            QtGui.QKeySequence(Qt.Key.Key_Escape), self.scene.window
        )
        shortcut.activated.connect(lambda: pressed.append(True))
        self.scene.window.activateWindow()
        handle, start = self.scene.press("bar1")
        self.scene.move(handle, start, self.scene.outside())
        self.scene.escape()
        self.assertEqual(pressed, [])
        self.scene.escape()
        self.assertEqual(pressed, [True])

    def test_a_small_movement_is_not_a_drag(self):
        before = self.host.save_layout()
        handle, start = self.scene.press("bar1")
        self.scene.move(handle, start, start + QtCore.QPoint(3, 2))
        self.scene.release(handle, start + QtCore.QPoint(3, 2))
        self.assertEqual(self.host.save_layout(), before)
        self.assert_sound()

    def test_a_lost_mouse_button_a_hidden_tab_and_a_dialog_end_the_drag(self):
        def lost_button(handle, position):
            send_mouse(
                handle,
                Event.MouseMove,
                position,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
            )

        def blocked(_handle, _position):
            QtWidgets.QApplication.sendEvent(
                self.scene.window, QtCore.QEvent(Event.WindowBlocked)
            )

        def other_tab(_handle, _position):
            self.scene.tabs.setCurrentIndex(0)

        for name, interruption in (
            ("button", lost_button),
            ("dialog", blocked),
            ("tab", other_tab),
        ):
            with self.subTest(name):
                self.scene.tabs.setCurrentIndex(1)
                before = self.host.save_layout()
                end = self.scene.edge("left")
                handle, start = self.scene.press("bar1")
                self.scene.move(handle, start, end)
                interruption(handle, end)
                self.assertEqual(self.host.save_layout(), before)
                self.assert_sound()

    def test_the_indicator_marks_the_drop_and_ignores_the_mouse(self):
        handle, start = self.scene.press("bar1")
        self.scene.move(handle, start, self.scene.edge("left"))
        indicator = self.scene.find("dockIndicator")
        self.assertIsNotNone(indicator)
        self.assertTrue(
            indicator.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        )
        self.assertLess(
            abs(indicator.x() - self.host.mapToGlobal(QtCore.QPoint()).x()), 8
        )
        self.assertIsNotNone(self.scene.find("dockGhost"))
        self.scene.move(handle, start, self.scene.outside())
        self.assertIsNone(self.scene.find("dockIndicator"))
        self.scene.escape()

    def test_rows_wrap_when_the_window_narrows_and_unwrap_when_it_widens(self):
        rows = {self.host.item_rect(item).y() for item in TOOLBARS}
        self.assertEqual(len(rows), 1)
        saved = self.host.save_layout()
        self.scene.window.resize(330, 600)
        self.app.processEvents()
        rows = {self.host.item_rect(item).y() for item in TOOLBARS}
        self.assertGreater(len(rows), 1)
        right = self.host.mapToGlobal(QtCore.QPoint(self.host.width(), 0)).x()
        for item in TOOLBARS:
            self.assertLessEqual(self.host.item_rect(item).right(), right)
        self.assertEqual(self.host.save_layout(), saved)
        self.scene.window.resize(900, 600)
        self.app.processEvents()
        self.assertEqual(len({self.host.item_rect(item).y() for item in TOOLBARS}), 1)

    def test_floating_items_follow_their_tab(self):
        self.scene.drag("bar1", self.scene.outside())
        self.scene.drag("panel0", self.scene.outside() + QtCore.QPoint(0, 90))
        windows = [
            self.scene.toolbars["bar1"].window(),
            self.scene.panels["panel0"].window(),
        ]
        geometry = [window.geometry() for window in windows]
        self.assertTrue(all(window.isVisible() for window in windows))
        self.scene.tabs.setCurrentIndex(0)
        self.assertFalse(any(window.isVisible() for window in windows))
        self.scene.tabs.setCurrentIndex(1)
        self.assertTrue(all(window.isVisible() for window in windows))
        self.assertEqual([window.geometry() for window in windows], geometry)

    def test_a_layout_restored_in_a_hidden_tab_floats_only_when_it_opens(self):
        self.scene.drag("bar1", self.scene.outside())
        saved = self.host.save_layout()
        self.host.reset_layout()
        self.scene.tabs.setCurrentIndex(0)
        self.host.restore_layout(saved)
        self.assertFalse(self.scene.toolbars["bar1"].isVisible())
        self.scene.tabs.setCurrentIndex(1)
        self.assertTrue(self.scene.toolbars["bar1"].isVisible())

    def test_items_saved_off_screen_come_back_and_keep_their_saved_place(self):
        room = self.app.primaryScreen().availableGeometry()
        self.host.float_items(["bar1"], QtCore.QRect(9000, 9000, 150, 30))
        self.host.float_items(["panel0"], QtCore.QRect(-9000, 50, 200, 200))
        for widget in (self.scene.toolbars["bar1"], self.scene.panels["panel0"]):
            self.assertTrue(room.contains(widget.window().geometry()))
        self.assertIn("[9000,9000,150,30]", self.host.save_layout())

    def test_floating_stays_floating_after_reset_and_an_immediate_restore(self):
        """Native Qt docked the toolbar again once its queued work ran."""
        self.scene.drag("bar2", self.scene.outside())
        saved = self.host.save_layout()
        self.host.reset_layout()
        self.host.restore_layout(saved)
        geometry = self.scene.toolbars["bar2"].window().geometry()
        for wait in (0, SETTLE_MS):
            QtTest.QTest.qWait(wait)
            self.assertEqual(self.host.item_mode("bar2"), "floating")
            window = self.scene.toolbars["bar2"].window()
            self.assertIsNot(window, self.scene.window)
            self.assertEqual(window.geometry(), geometry)
            self.assertEqual(self.host.save_layout(), saved)

    def test_a_restore_during_a_drag_ends_the_drag(self):
        saved = self.host.save_layout()
        handle, start = self.scene.press("bar1")
        self.scene.move(handle, start, self.scene.edge("left"))
        self.host.restore_layout(saved)
        self.assert_sound()
        self.scene.release(handle, self.scene.edge("left"))
        self.assertEqual(self.host.save_layout(), saved)

    def test_an_unreadable_layout_raises_and_changes_nothing(self):
        self.scene.drag("bar1", self.scene.edge("left"))
        before = self.host.save_layout()
        for text in ("", before[:-5], '{"version":99}', "\ud800"):
            with self.subTest(text=text[:10]), self.assertRaises(ValueError):
                self.host.restore_layout(text)
            self.assertEqual(self.host.save_layout(), before)

    def test_hiding_reports_once_and_available_does_not(self):
        reported = []
        self.host.item_visibility_changed.connect(
            lambda item, visible: reported.append((item, visible))
        )
        self.host.set_item_visible("bar1", False)
        self.host.set_item_visible("bar1", False)
        self.assertFalse(self.scene.toolbars["bar1"].isVisible())
        self.host.set_item_available("bar0", False)
        self.assertFalse(self.scene.toolbars["bar0"].isVisible())
        self.assertTrue(self.host.is_item_visible("bar0"))
        self.host.reset_layout()
        self.assertEqual(reported, [("bar1", False), ("bar1", True)])
        self.assertTrue(self.scene.toolbars["bar1"].isVisible())
        self.assertFalse(self.scene.toolbars["bar0"].isVisible())

    def test_the_grip_asks_for_the_item_menu(self):
        asked = []
        self.host.item_menu_requested.connect(asked.append)
        grip = self.scene.handle("bar1")
        position = grip.mapToGlobal(QtCore.QPoint(2, 2))
        QtWidgets.QApplication.sendEvent(
            grip,
            QtGui.QContextMenuEvent(
                QtGui.QContextMenuEvent.Reason.Mouse, QtCore.QPoint(2, 2), position
            ),
        )
        self.assertEqual(asked, [position])

    def test_a_toolbar_that_grows_pushes_its_neighbour(self):
        before = self.host.item_rect("bar1").x()
        self.scene.toolbars["bar0"].addAction("a much longer action")
        self.app.processEvents()
        self.assertGreater(self.host.item_rect("bar1").x(), before)


class DockPanelTests(unittest.TestCase):
    def setUp(self):
        self.app = application()
        self.scene = make_scene(self)
        self.host = self.scene.host

    def stacks(self, area):
        stacks = json.loads(self.host.save_layout())["areas"][area]["stacks"]
        return [stack["tabs"] for stack in stacks]

    def button(self, name):
        button = self.scene.find(name)
        self.assertIsNotNone(button, name)
        QtTest.QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def title_of(self, item):
        return self.host.item_rect(item).topLeft() + QtCore.QPoint(60, -8)

    def test_dropping_on_a_title_makes_tabs_and_on_an_end_makes_a_stack(self):
        self.scene.drag("panel2", self.title_of("panel0"))
        self.assertEqual(self.stacks("left"), [["panel0", "panel2"], ["panel1"]])
        self.assertTrue(self.scene.panels["panel2"].isVisible())
        self.assertFalse(self.scene.panels["panel0"].isVisible())
        target = self.host.item_rect("panel1")
        self.scene.drag(
            "panel1", self.host.item_rect("panel2").topLeft() + QtCore.QPoint(50, 5)
        )
        self.assertEqual(self.stacks("left"), [["panel1"], ["panel0", "panel2"]])
        self.assertGreater(target.y(), self.host.item_rect("panel1").y())

    def test_a_tab_click_changes_the_panel_and_a_tab_drag_takes_only_that_panel(self):
        self.scene.drag("panel2", self.title_of("panel0"))
        tabs = self.scene.find("dockTabs:panel0")
        position = tabs.mapToGlobal(tabs.tabRect(0).center())
        send_mouse(
            tabs,
            Event.MouseButtonPress,
            position,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        self.assertTrue(self.scene.panels["panel0"].isVisible())
        self.scene.move(tabs, position, self.scene.outside())
        self.scene.release(tabs, self.scene.outside())
        self.assertEqual(self.host.item_mode("panel0"), "floating")
        self.assertEqual(self.host.item_mode("panel2"), "docked")
        self.assertTrue(self.scene.panels["panel2"].isVisible())
        self.assertFalse(self.host.is_interacting())

    def test_floating_panels_tab_together_and_the_group_drags_as_one(self):
        self.scene.drag("panel0", self.scene.at(300, 200))
        self.host.float_items(["panel1"], QtCore.QRect(520, 60, 200, 200))
        self.scene.drag("panel1", self.title_of("panel0"))
        window = self.scene.panels["panel1"].window()
        self.assertIs(self.scene.panels["panel0"].window(), window)
        before = window.pos()
        start = self.scene.handle("panel1").mapToGlobal(QtCore.QPoint(5, 5))
        self.scene.drag("panel1", start + QtCore.QPoint(40, 30))
        self.assertEqual(
            self.scene.panels["panel1"].window().pos(), before + QtCore.QPoint(40, 30)
        )
        for _ in range(30):
            self.scene.drag("panel1", self.scene.edge("bottom"))
            self.assertEqual(self.stacks("bottom"), [["panel0", "panel1"]])
            self.scene.drag("panel1", self.scene.at(450, 250))
            self.assertEqual(self.host.item_mode("panel0"), "floating")
            self.app.processEvents()
        self.assertEqual(self.host.layout_problems(), [])

    def test_title_buttons_detach_attach_close_and_hide_at_the_edge(self):
        self.button("dockDetach:panel0")
        self.assertEqual(self.host.item_mode("panel0"), "floating")
        self.button("dockDetach:panel0")
        self.assertEqual(self.host.item_mode("panel0"), "docked")
        self.button("dockClose:panel0")
        self.assertFalse(self.host.is_item_visible("panel0"))
        self.host.set_item_visible("panel0", True)
        self.assertTrue(self.scene.panels["panel0"].isVisible())
        self.button("dockHide:panel0")
        self.assertEqual(self.host.item_mode("panel0"), "auto_hidden")
        self.assertFalse(self.scene.panels["panel0"].isVisible())
        self.assertIsNotNone(self.scene.find("dockEdge:panel0"))

    def test_an_edge_tab_slides_out_and_closes_in_every_way(self):
        self.host.set_auto_hidden("panel0", True)
        panel = self.scene.panels["panel0"]

        def outside():
            QtTest.QTest.mouseClick(
                self.scene.central.viewport(), Qt.MouseButton.LeftButton
            )

        for name, close in (
            ("same tab", lambda: self.button("dockEdge:panel0")),
            ("escape", self.scene.escape),
            ("click outside", outside),
            ("resize", lambda: self.scene.window.resize(880, 580)),
            ("other tab", lambda: self.scene.tabs.setCurrentIndex(0)),
        ):
            with self.subTest(name):
                self.scene.tabs.setCurrentIndex(1)
                self.button("dockEdge:panel0")
                self.assertTrue(panel.isVisible())
                self.assertEqual(self.host.open_edge_panel_id(), "panel0")
                QtTest.QTest.mouseClick(panel.viewport(), Qt.MouseButton.LeftButton)
                self.assertTrue(panel.isVisible())
                close()
                self.app.processEvents()
                self.assertFalse(panel.isVisible())
                self.assertEqual(self.host.open_edge_panel_id(), "")

    def test_escape_in_an_editor_or_a_dialog_leaves_the_edge_panel_open(self):
        panel = self.scene.panels["panel0"]
        editor = QtWidgets.QLineEdit(panel)
        self.host.set_auto_hidden("panel0", True)
        self.host.open_edge_panel("panel0")
        editor.show()
        editor.window().activateWindow()
        editor.setFocus()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), editor)
        QtTest.QTest.keyClick(editor, Qt.Key.Key_Escape)
        self.assertTrue(panel.isVisible())
        dialog = QtWidgets.QDialog(self.scene.window)
        dialog.open()
        self.app.processEvents()
        QtTest.QTest.mouseClick(dialog, Qt.MouseButton.LeftButton)
        self.assertTrue(panel.isVisible())
        QtTest.QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertTrue(panel.isVisible())
        panel.setFocus()
        self.scene.escape()
        self.assertFalse(panel.isVisible())

    def test_panels_with_rules_keep_their_length_and_their_least_width(self):
        scene = make_scene(self, panels=False)
        host = scene.host
        for item, stretch in (("small", 0), ("wide", 2), ("middle", 1)):
            content = QtWidgets.QListWidget(scene.window)
            host.add_panel(
                item, item, content, "left", least_width=320, stretch=stretch
            )
            scene.panels[item] = content
        host.set_area_extent("left", 100)
        for item, length in (("small", 150), ("wide", 200), ("middle", 130)):
            host.set_panel_length(item, length)

        def heights():
            self.app.processEvents()
            return {
                item: widget.parentWidget().height()
                for item, widget in scene.panels.items()
                if widget.isVisible()
            }

        before = heights()
        self.assertEqual((before["small"], before["middle"]), (150, 130))
        self.assertEqual(scene.panels["small"].width(), 320)
        scene.window.resize(900, 760)
        self.assertEqual(heights(), {**before, "wide": before["wide"] + 160})
        host.set_item_visible("wide", False)
        self.assertEqual(heights()["small"], 150)
        host.set_item_visible("wide", True)
        scene.window.resize(900, 600)
        self.assertEqual(heights(), before)
        splitter = next(
            widget
            for widget in host.findChildren(QtWidgets.QWidget, "dockSplitter")
            if widget.isVisible() and widget.width() > widget.height()
        )
        start = splitter.mapToGlobal(splitter.rect().center())
        left = Qt.MouseButton.LeftButton
        send_mouse(splitter, Event.MouseButtonPress, start, left, left)
        end = start + QtCore.QPoint(0, 35)
        scene.move(splitter, start, end)
        scene.release(splitter, end)
        self.assertEqual(
            heights(), {"small": 185, "wide": before["wide"] - 35, "middle": 130}
        )
        least = host.minimumSizeHint().width()
        host.set_item_visible("small", False)
        self.assertEqual(host.minimumSizeHint().width(), least)
        host.set_item_visible("wide", False)
        host.set_item_visible("middle", False)
        self.assertLess(host.minimumSizeHint().width(), least - 300)
        host.set_item_visible("wide", True)
        host.set_auto_hidden("wide", True)
        host.open_edge_panel("wide")
        self.assertGreaterEqual(scene.panels["wide"].window().width(), 320)

    def test_a_wide_column_leaves_room_for_the_other_one_and_the_middle(self):
        scene = make_scene(self, panels=False)
        host = scene.host
        scene.central.setMinimumWidth(200)
        contents = {}
        for item, area in (("one", "left"), ("two", "right")):
            contents[item] = QtWidgets.QListWidget(scene.window)
            host.add_panel(item, item, contents[item], area, least_width=300)
        for area in ("left", "right"):
            with self.subTest(wide=area):
                host.set_area_extent("left", 300)
                host.set_area_extent("right", 300)
                host.set_area_extent(area, 5000)
                self.app.processEvents()
                for content in contents.values():
                    self.assertGreaterEqual(content.parentWidget().width(), 300)
                self.assertEqual(scene.central.width(), 200)
                left, right = (host.item_rect(item) for item in ("one", "two"))
                corner = scene.central.mapToGlobal(QtCore.QPoint())
                self.assertGreater(corner.x(), left.right())
                self.assertLess(corner.x() + 199, right.left())
        host.set_item_visible("two", False)
        self.app.processEvents()
        splitter = scene.find("dockSplitter")
        start = splitter.mapToGlobal(splitter.rect().center())
        left = Qt.MouseButton.LeftButton
        for end in (scene.edge("left"), scene.edge("right")):
            send_mouse(splitter, Event.MouseButtonPress, start, left, left)
            scene.move(splitter, start, end)
            scene.release(splitter, end)
            self.app.processEvents()
            start = splitter.mapToGlobal(splitter.rect().center())
            saved = json.loads(host.save_layout())["areas"]["left"]["extent"]
            self.assertEqual(saved, contents["one"].parentWidget().width())
        self.assertGreaterEqual(scene.central.width(), 200)
        self.assertGreater(contents["one"].parentWidget().width(), 600)

    def test_the_pin_of_an_open_edge_panel_docks_it_again(self):
        before = self.host.save_layout()
        self.host.set_auto_hidden("panel0", True)
        self.host.open_edge_panel("panel0")
        self.button("dockHide:panel0")
        self.assertEqual(self.host.save_layout(), before)
        self.assertTrue(self.scene.panels["panel0"].isVisible())
        self.assertIs(self.scene.panels["panel0"].window(), self.scene.window)

    def test_splitters_resize_and_escape_restores(self):
        before = self.host.save_layout()
        splitters = [
            widget
            for widget in self.host.findChildren(QtWidgets.QWidget, "dockSplitter")
            if widget.isVisible()
        ]
        self.assertEqual(len(splitters), 3)
        for splitter in splitters:
            start = splitter.mapToGlobal(splitter.rect().center())
            self.scene.window.activateWindow()
            sizes = [self.host.item_rect(item) for item in self.scene.panels]
            for cancel in (True, False):
                send_mouse(
                    splitter,
                    Event.MouseButtonPress,
                    start,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                )
                self.scene.move(splitter, start, start + QtCore.QPoint(-30, -30))
                self.assertNotEqual(
                    [self.host.item_rect(item) for item in self.scene.panels], sizes
                )
                if cancel:
                    self.scene.escape()
                    self.assertEqual(self.host.save_layout(), before)
                self.scene.release(splitter, start + QtCore.QPoint(-30, -30))
            self.assertNotEqual(self.host.save_layout(), before)
            self.host.reset_layout()

    def test_a_floating_panel_resizes_from_its_border(self):
        self.host.float_items(["panel0"], QtCore.QRect(100, 100, 220, 200))
        window = self.scene.panels["panel0"].window()
        corner = window.mapToGlobal(QtCore.QPoint(218, 198))
        send_mouse(
            window,
            Event.MouseButtonPress,
            corner,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        self.scene.move(window, corner, corner + QtCore.QPoint(50, 40))
        self.scene.release(window, corner + QtCore.QPoint(50, 40))
        self.assertEqual(window.size(), QtCore.QSize(270, 240))
        self.assertIn("[100,100,270,240]", self.host.save_layout())

    def test_closing_a_floating_window_hides_a_panel_and_docks_a_toolbar(self):
        self.host.float_items(["panel0"], QtCore.QRect(100, 100, 220, 200))
        self.host.float_items(["bar0"], QtCore.QRect(100, 400, 120, 30))
        self.scene.panels["panel0"].window().close()
        self.scene.toolbars["bar0"].window().close()
        self.assertFalse(self.host.is_item_visible("panel0"))
        self.assertEqual(self.host.item_mode("bar0"), "docked")

    def test_maximize_and_restore_keep_the_layout(self):
        self.scene.drag("panel2", self.title_of("panel0"))
        saved = self.host.save_layout()
        for change in (self.scene.window.showMaximized, self.scene.window.showNormal):
            change()
            self.app.processEvents()
            self.assertEqual(self.host.save_layout(), saved)
            for item in ("panel1", "panel2", "bar0"):
                self.assertFalse(self.host.item_rect(item).isEmpty())

    def test_buttons_have_names_and_take_the_keyboard(self):
        for name in ("dockHide:panel0", "dockDetach:panel0", "dockClose:panel0"):
            button = self.scene.find(name)
            self.assertTrue(button.accessibleName())
            self.assertEqual(button.toolTip(), button.accessibleName())
            self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.TabFocus)
        button = self.scene.find("dockHide:panel0")
        QtTest.QTest.keyClick(button, Qt.Key.Key_Space)
        self.assertEqual(self.host.item_mode("panel0"), "auto_hidden")


class DockThemeTests(unittest.TestCase):
    def test_no_colour_is_written_in_the_sources(self):
        folder = Path(__file__).resolve().parents[3] / "cpp_extensions" / "src" / "dock"
        sources = sorted(folder.glob("dock_*.cpp"))
        self.assertEqual(len(sources), 2)
        for path in sources:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"QColor\(|Qt::(?:black|white|red)|#[0-9a-fA-F]{6}\"", text)
            )

    def test_every_theme_repaints_the_titles_without_moving_anything(self):
        app = application()
        scene = make_scene(self)
        original = app.palette()
        self.addCleanup(app.setPalette, original)
        saved = scene.host.save_layout()
        seen = set()
        for theme in Config.PALETTE_THEMES:
            with self.subTest(theme):
                palette = build_palette(theme)
                app.setPalette(palette)
                app.processEvents()
                title = scene.handle("panel0")
                shown = title.grab().toImage().pixelColor(title.width() // 2, 2).name()
                self.assertEqual(
                    shown, palette.color(QtGui.QPalette.ColorRole.Button).name()
                )
                seen.add(shown)
                self.assertEqual(scene.host.save_layout(), saved)
        self.assertGreater(len(seen), 5)


class DockLifetimeTests(unittest.TestCase):
    @staticmethod
    def dock_windows(app):
        return sorted(
            widget.objectName()
            for widget in app.topLevelWidgets()
            if widget.objectName().startswith("dock")
        )

    def test_hosted_widgets_live_and_die_with_the_window(self):
        app = application()
        before = self.dock_windows(app)
        scene = make_scene(self)
        scene.host.float_items(["bar0"], QtCore.QRect(100, 400, 120, 30))
        scene.host.float_items(["panel0"], QtCore.QRect(100, 100, 220, 200))
        scene.host.set_auto_hidden("panel1", True)
        scene.host.open_edge_panel("panel1")
        hosted = [*scene.toolbars.values(), *scene.panels.values(), scene.central]
        self.assertTrue(all(isValid(widget) for widget in hosted))
        self.assertGreater(len(self.dock_windows(app)), len(before))
        delete(scene.window)
        app.processEvents()
        self.assertFalse(any(isValid(widget) for widget in hosted))
        self.assertEqual(self.dock_windows(app), before)


if __name__ == "__main__":
    unittest.main()
