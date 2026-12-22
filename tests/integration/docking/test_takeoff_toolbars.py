"""The Takeoff toolbars keep working wherever the user docks them."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets

import tests.integration.surfaces.test_presentation as cross_surface
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.presentation.components.mesh_view import OpenGLViewer
from ost_visualizer.presentation.config import (
    TAB_INDEX_TAKEOFF,
    VIEWER_VERTICAL_COMBO_WIDTH,
)
from ost_visualizer.presentation.utils.dock_items import (
    DOCK_TAB_TAKEOFF,
    DOCK_TOOLBARS,
    TAKEOFF_SIDE_TOOLBARS,
    TAKEOFF_STRIP_TOOLBARS,
)
from ost_visualizer.presentation.utils.palette_themes import build_palette
from tests.presentation.components.dock_support import DockScene, application
from tests.presentation.components.toolbar_visibility_support import (
    register_test_fonts,
)

AREAS = ("top", "left", "right", "bottom")
WIDEST_VERTICAL_TOOLBAR = 100


class TakeoffToolbarDockingTests(unittest.TestCase):
    _main_components = cross_surface.SceneControlPresentationTests._main_components

    def setUp(self):
        self.app = application()
        register_test_fonts()
        for name in ("_ensure_renderer", "_set_palette_background"):
            renderer = patch.object(OpenGLViewer, name, lambda _viewer: False)
            renderer.start()
            self.addCleanup(renderer.stop)
        self.bundle, _zoom = self._main_components()
        self.addCleanup(self.app.processEvents)
        tabs = self.bundle.tab_widget
        tabs.setTabVisible(TAB_INDEX_TAKEOFF, True)
        tabs.setCurrentIndex(TAB_INDEX_TAKEOFF)
        self.bundle.view_stack.setCurrentIndex(1)
        self.window = self.bundle.central_widget.window()
        self.window.resize(1500, 900)
        self.window.show()
        self.addCleanup(self.close_window)
        self.app.processEvents()
        self.host = self.bundle.dock_hosts[DOCK_TAB_TAKEOFF]
        self.toolbars = {
            "takeoff_tools_toolbar": self.bundle.takeoff_tools_toolbar,
            "overlay_toolbar": self.bundle.overlay_toolbar,
            "view_toolbar": self.bundle.view_toolbar,
            **{
                spec.key: self.bundle.takeoff_toolbars[spec.label]
                for spec in TAKEOFF_STRIP_TOOLBARS
            },
        }
        self.scene = DockScene(
            self.window, tabs, self.host, self.toolbars, {}, self.bundle.view_stack
        )

    def close_window(self):
        # Qt's offscreen plugin crashes when a main window dies after a second
        # top-level window was painted; the Windows plugin does not.
        self.host.reset_layout()
        self.app.processEvents()
        self.window.hide()

    def commands(self, key):
        """The commands of one toolbar with everything the user can notice."""
        toolbar = self.toolbars[key]
        found = []
        for item in toolbar.actions():
            widget = toolbar.widgetForAction(item)
            command = item
            if isinstance(widget, QtWidgets.QToolButton):
                command = widget.defaultAction() or item
            found.append(
                (
                    command.text(),
                    command.toolTip(),
                    command.isEnabled(),
                    command.isChecked(),
                    command.isCheckable(),
                    item.isVisible(),
                )
            )
        return found

    def assert_usable(self, key, expected):
        toolbar = self.toolbars[key]
        self.assertEqual(self.commands(key), expected)
        self.assertTrue(toolbar.isVisible())
        area = toolbar.rect()
        for item in toolbar.actions():
            widget = toolbar.widgetForAction(item)
            if item.isVisible() and not item.isSeparator():
                self.assertTrue(widget.isVisible(), item.text())
                self.assertTrue(area.contains(widget.geometry()), item.text())
        self.assertEqual(self.host.layout_problems(), [])

    def test_the_default_layout_is_the_strip_above_everything_and_three_at_the_right(
        self,
    ):
        rects = [self.host.item_rect(spec.key) for spec in TAKEOFF_STRIP_TOOLBARS]
        self.assertEqual({rect.top() for rect in rects}, {rects[0].top()})
        self.assertEqual(
            [rect.left() for rect in rects], sorted(rect.left() for rect in rects)
        )
        sidebar = self.bundle.conditions_sidebar
        origin = self.host.mapToGlobal(QtCore.QPoint())
        self.assertEqual(rects[0].top(), origin.y())
        self.assertLess(rects[0].left() - origin.x(), 20)
        self.assertGreater(sidebar.mapToGlobal(QtCore.QPoint()).y(), rects[0].bottom())
        self.assertEqual(
            {self.host.item_area(spec.key) for spec in TAKEOFF_SIDE_TOOLBARS},
            {"right"},
        )

    def test_each_toolbar_works_in_each_area_floating_and_after_a_restore(self):
        default = self.host.save_layout()
        for spec in DOCK_TOOLBARS:
            expected = self.commands(spec.key)
            for area in AREAS:
                with self.subTest(toolbar=spec.key, area=area):
                    self.host.reset_layout()
                    self.app.processEvents()
                    if self.host.item_area(spec.key) != area:
                        self.scene.drag(spec.key, self.scene.edge(area))
                        self.app.processEvents()
                    self.assertEqual(self.host.item_area(spec.key), area)
                    self.assertEqual(self.host.item_mode(spec.key), "docked")
                    vertical = area in {"left", "right"}
                    self.assertEqual(
                        self.toolbars[spec.key].orientation(),
                        QtCore.Qt.Orientation.Vertical
                        if vertical
                        else QtCore.Qt.Orientation.Horizontal,
                    )
                    if vertical:
                        self.assertLess(
                            self.host.item_rect(spec.key).width(),
                            WIDEST_VERTICAL_TOOLBAR,
                        )
                    self.assert_usable(spec.key, expected)
                    saved = self.host.save_layout()
                    self.host.reset_layout()
                    self.host.restore_layout(saved)
                    self.app.processEvents()
                    self.assertEqual(self.host.save_layout(), saved)
                    self.assert_usable(spec.key, expected)
            with self.subTest(toolbar=spec.key, area="floating"):
                self.host.reset_layout()
                self.app.processEvents()
                self.scene.drag(spec.key, self.scene.at(700, 500))
                self.app.processEvents()
                self.assertEqual(self.host.item_mode(spec.key), "floating")
                self.assert_usable(spec.key, expected)
                self.scene.double_click(spec.key)
                self.app.processEvents()
                self.assertEqual(self.host.save_layout(), default)

    def test_a_tool_button_runs_its_command_from_every_place(self):
        zoom_in = next(
            action
            for action in self.toolbars["zoom_toolbar"].actions()
            if action.objectName() == "zoom_in"
        )
        button = self.toolbars["zoom_toolbar"].widgetForAction(zoom_in)
        fired = []
        button.defaultAction().triggered.connect(lambda: fired.append(1))
        for index, target in enumerate(
            (
                self.scene.edge("left"),
                self.scene.edge("bottom"),
                self.scene.edge("right"),
                self.scene.at(700, 400),
            ),
            start=1,
        ):
            self.scene.drag("zoom_toolbar", target)
            self.app.processEvents()
            button.click()
            self.assertEqual(len(fired), index)

    def test_the_combos_shrink_in_a_vertical_toolbar_and_grow_back(self):
        combos = {
            key: self.toolbars[key].findChildren(QtWidgets.QComboBox)
            for key in (
                "navigation_toolbar",
                "zoom_toolbar",
                "settings_toolbar",
            )
        }
        self.assertTrue(all(combos.values()))
        widths = {
            key: [(c.width(), c.maximumWidth()) for c in found]
            for key, found in combos.items()
        }
        for key, found in combos.items():
            with self.subTest(toolbar=key):
                self.scene.drag(key, self.scene.edge("left"))
                self.app.processEvents()
                self.assertLessEqual(
                    max(combo.width() for combo in found), VIEWER_VERTICAL_COMBO_WIDTH
                )
                self.host.reset_layout()
                self.app.processEvents()
                self.assertEqual(
                    [(combo.width(), combo.maximumWidth()) for combo in found],
                    widths[key],
                )

    def test_the_strip_wraps_and_every_toolbar_stays_inside_a_narrow_window(self):
        wide = {spec.key: self.host.item_rect(spec.key) for spec in DOCK_TOOLBARS}
        self.window.resize(900, 900)
        for _ in range(3):
            self.app.processEvents()
        tops = {self.host.item_rect(spec.key).top() for spec in TAKEOFF_STRIP_TOOLBARS}
        self.assertGreater(len(tops), 1)
        inside = QtCore.QRect(self.host.mapToGlobal(QtCore.QPoint()), self.host.size())
        for spec in TAKEOFF_STRIP_TOOLBARS:
            self.assertTrue(inside.contains(self.host.item_rect(spec.key)), spec.key)
        self.window.resize(1500, 900)
        for _ in range(3):
            self.app.processEvents()
        self.assertEqual(
            {spec.key: self.host.item_rect(spec.key) for spec in DOCK_TOOLBARS}, wide
        )

    def test_a_sidebar_like_panel_shares_the_tab_with_the_strip(self):
        tree = QtWidgets.QTreeWidget()
        tree.setMinimumWidth(320)
        QtWidgets.QTreeWidgetItem(tree, ["Condition"])
        self.host.add_panel("test_sidebar", "Test sidebar", tree, "left")
        self.host.remember_default_layout()
        self.app.processEvents()
        strip = self.host.item_rect(TAKEOFF_STRIP_TOOLBARS[0].key)
        panel = self.host.item_rect("test_sidebar")
        self.assertGreaterEqual(panel.top(), strip.bottom())
        self.assertGreaterEqual(tree.width(), 320)
        self.scene.panels["test_sidebar"] = tree
        for area in ("right", "bottom", "left"):
            with self.subTest(area=area):
                self.scene.drag("test_sidebar", self.scene.edge(area))
                self.app.processEvents()
                self.assertEqual(self.host.item_area("test_sidebar"), area)
                self.assertTrue(tree.isVisible())
        self.host.set_auto_hidden("test_sidebar", True)
        self.app.processEvents()
        self.assertEqual(self.host.item_mode("test_sidebar"), "auto_hidden")
        self.assertFalse(tree.isVisible())
        self.host.reset_layout()
        self.app.processEvents()
        self.assertTrue(tree.isVisible())
        self.assertEqual(self.host.layout_problems(), [])

    def test_every_theme_leaves_the_layout_and_the_commands_unchanged(self):
        palette = self.app.palette()
        self.addCleanup(self.app.setPalette, palette)
        before = {spec.key: self.commands(spec.key) for spec in DOCK_TOOLBARS}
        rects = {spec.key: self.host.item_rect(spec.key) for spec in DOCK_TOOLBARS}
        for theme in Config.PALETTE_THEMES:
            with self.subTest(theme=theme):
                self.app.setPalette(build_palette(theme))
                self.app.processEvents()
                self.assertEqual(
                    {spec.key: self.commands(spec.key) for spec in DOCK_TOOLBARS},
                    before,
                )
                self.assertEqual(
                    {s.key: self.host.item_rect(s.key) for s in DOCK_TOOLBARS}, rects
                )


if __name__ == "__main__":
    unittest.main()
