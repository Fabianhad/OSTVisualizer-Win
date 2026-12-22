import json
import os
import unittest
from types import SimpleNamespace

from PySide6 import QtCore, QtWidgets
from shiboken6 import delete

from ost_visualizer.presentation.actions.action_ids import (
    ACTION_CONDITIONS_SIDEBAR,
    ACTION_LAYERS_SIDEBAR,
    ACTION_PAN_SIDEBAR,
)
from ost_visualizer.presentation.builders.component_builder import (
    _TakeoffViewSelectorController,
)
from ost_visualizer.presentation.components.menu_builder import MenuBuilder
from ost_visualizer.presentation.config import SIDEBAR_MIN_WIDTH
from ost_visualizer.presentation.managers.icon_manager import IconId, IconManager
from ost_visualizer.presentation.utils.dock_items import (
    DOCK_TAB_TAKEOFF,
    SIDEBAR_PANELS,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import patch

import tests.integration.surfaces.test_presentation as cross_surface
from ost_visualizer.presentation.components.mesh_view import OpenGLViewer
from ost_visualizer.presentation.components.section_cut_controls import (
    SectionCutControls,
)
from ost_visualizer.presentation.texts import (
    COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_PAN_SIDEBAR,
    NAVIGATION_TOOLBAR_LABEL,
)
from tests.presentation.components.toolbar_visibility_support import (
    register_test_fonts as _toolbar_visibility_support_register_test_fonts,
)


class ComponentBuilderLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _view_selector(
        self,
        current_index=0,
        *,
        view_3d_visible=True,
        view_2d_visible=True,
    ):
        host = QtWidgets.QWidget()
        host.resize(400, 300)
        layout = QtWidgets.QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QtWidgets.QToolBar(host)
        view_3d_action = toolbar.addWidget(QtWidgets.QToolButton())
        view_2d_action = toolbar.addWidget(QtWidgets.QToolButton())
        view_3d_action.setVisible(view_3d_visible)
        view_2d_action.setVisible(view_2d_visible)
        view_stack = QtWidgets.QStackedWidget(host)
        view_3d = QtWidgets.QWidget()
        view_2d = QtWidgets.QWidget()
        view_stack.addWidget(view_3d)
        view_stack.addWidget(view_2d)
        view_stack.setCurrentIndex(current_index)
        layout.addWidget(toolbar)
        layout.addWidget(view_stack, 1)
        controller = _TakeoffViewSelectorController(
            toolbar,
            view_stack,
            view_3d_action,
            view_2d_action,
        )
        host.show()
        self.app.processEvents()
        return SimpleNamespace(
            host=host,
            toolbar=toolbar,
            view_stack=view_stack,
            view_3d=view_3d,
            view_2d=view_2d,
            view_3d_action=view_3d_action,
            view_2d_action=view_2d_action,
            controller=controller,
        )

    def test_view_selector_initial_availability_matrix(self):
        for view_3d_visible, view_2d_visible, initial_index, expected in (
            (True, True, 1, (True, 1)),
            (False, True, 0, (False, 1)),
            (True, False, 1, (False, 0)),
            (False, False, 1, (False, 1)),
        ):
            with self.subTest(
                view_3d_visible=view_3d_visible,
                view_2d_visible=view_2d_visible,
            ):
                ui = self._view_selector(
                    current_index=initial_index,
                    view_3d_visible=view_3d_visible,
                    view_2d_visible=view_2d_visible,
                )
                self.assertEqual(ui.toolbar.isVisible(), expected[0])
                self.assertEqual(ui.view_stack.currentIndex(), expected[1])
                self.assertEqual(ui.view_stack.count(), 2)
                self.assertTrue(ui.view_stack.currentWidget().isVisible())
                ui.host.close()

    def test_view_selector_shows_only_when_both_views_are_available(self):
        ui = self._view_selector(current_index=0)
        both_views_height = ui.view_stack.height()
        self.assertTrue(ui.toolbar.isVisible())
        self.assertTrue(ui.view_3d.isVisible())
        ui.view_3d_action.setVisible(False)
        self.app.processEvents()
        self.assertFalse(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 1)
        self.assertTrue(ui.view_2d.isVisible())
        self.assertGreater(ui.view_stack.height(), both_views_height)
        ui.view_3d_action.setVisible(True)
        self.app.processEvents()
        self.assertTrue(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 1)
        ui.view_2d_action.setVisible(False)
        self.app.processEvents()
        self.assertFalse(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 0)
        self.assertTrue(ui.view_3d.isVisible())
        ui.view_2d_action.setVisible(True)
        self.app.processEvents()
        self.assertTrue(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 0)
        ui.host.close()

    def test_view_selector_handles_disabled_and_unavailable_views(self):
        ui = self._view_selector(current_index=1)
        changes = []
        ui.view_stack.currentChanged.connect(changes.append)
        ui.view_2d_action.setEnabled(False)
        self.assertFalse(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 0)
        self.assertEqual(changes, [0])
        ui.view_3d_action.setEnabled(False)
        self.assertFalse(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 0)
        self.assertEqual(changes, [0])
        ui.view_2d_action.setEnabled(True)
        self.assertFalse(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 1)
        self.assertEqual(changes, [0, 1])
        ui.view_3d_action.setEnabled(True)
        self.assertTrue(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 1)
        self.assertEqual(changes, [0, 1])
        ui.view_3d_action.setVisible(False)
        ui.view_3d_action.setEnabled(False)
        self.assertFalse(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 1)
        self.assertEqual(changes, [0, 1])
        ui.host.close()

    def test_view_selector_refresh_is_idempotent_and_preserves_valid_selection(self):
        ui = self._view_selector(current_index=1)
        changes = []
        ui.view_stack.currentChanged.connect(changes.append)
        for _ in range(5):
            ui.controller.refresh()
        self.assertTrue(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 1)
        self.assertEqual(changes, [])
        ui.view_3d_action.setVisible(False)
        for _ in range(5):
            ui.controller.refresh()
        self.assertFalse(ui.toolbar.isVisible())
        self.assertEqual(ui.view_stack.currentIndex(), 1)
        self.assertEqual(changes, [])
        ui.host.close()


class TakeoffToolbarVisibilityTests(unittest.TestCase):
    _main_components = cross_surface.SceneControlPresentationTests._main_components

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _toolbar_visibility_support_register_test_fonts()

    def setUp(self):
        self.bundle, self.zoom = self._main_components()
        self.controller = self.bundle.takeoff_toolbar_visibility
        self.host = self.controller.parent()
        self.controller.apply_hidden_items(())

    def item(self, key):
        result = self.host.findChild(QtWidgets.QWidgetAction, key)
        self.assertIsNotNone(result)
        return result

    def test_wrapped_command_buttons_preserve_native_toolbar_presentation(self):
        reference = QtWidgets.QToolBar()
        self.addCleanup(lambda: delete(reference))
        native_action = reference.addAction("Select")
        native_button = reference.widgetForAction(native_action)
        self.assertTrue(native_button.autoRaise())
        self.assertEqual(native_button.focusPolicy(), QtCore.Qt.FocusPolicy.NoFocus)
        self.assertEqual(
            native_button.toolButtonStyle(),
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly,
        )
        for key in (
            "select_tool",
            "place_tool",
            "pan_tool",
            "zoom_tool",
            "reset_view",
            "zoom_in",
            "zoom_out",
        ):
            action = self.item(key)
            toolbar = next(
                bar
                for bar in self.bundle.takeoff_toolbars.values()
                if action in bar.actions()
            )
            button = toolbar.widgetForAction(action)
            with self.subTest(key=key):
                self.assertIsInstance(button, QtWidgets.QToolButton)
                self.assertIsNotNone(button.defaultAction())
                self.assertEqual(button.defaultAction().text(), action.text())
                self.assertEqual(button.autoRaise(), native_button.autoRaise())
                self.assertEqual(button.focusPolicy(), native_button.focusPolicy())
                self.assertEqual(
                    button.toolButtonStyle(), native_button.toolButtonStyle()
                )


class SidebarToggleBuilderTests(unittest.TestCase):
    _main_components = cross_surface.SceneControlPresentationTests._main_components

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _toolbar_visibility_support_register_test_fonts()

    def setUp(self):
        self.bundle, _zoom = self._main_components()
        self.addCleanup(self.app.processEvents)

    def sidebar_actions(self):
        return {
            ACTION_CONDITIONS_SIDEBAR: self.bundle.conditions_toggle_action,
            ACTION_LAYERS_SIDEBAR: self.bundle.layers_toggle_action,
            ACTION_PAN_SIDEBAR: self.bundle.pan_toggle_action,
        }

    def test_the_toolbar_and_the_view_menu_list_the_sidebar_toggles_in_the_same_order(
        self,
    ):
        by_action = {id(action): key for key, action in self.sidebar_actions().items()}
        toolbar_order = [
            by_action[id(action)]
            for action in self.bundle.view_toolbar.actions()
            if id(action) in by_action
        ]
        menu_items = MenuBuilder(None, {})._get_menu_definition()["View"]
        menu_order = [
            item[1]
            for item in menu_items
            if item[0] == "shared" and item[1] in self.sidebar_actions()
        ]
        expected = [
            ACTION_PAN_SIDEBAR,
            ACTION_CONDITIONS_SIDEBAR,
            ACTION_LAYERS_SIDEBAR,
        ]
        self.assertEqual(toolbar_order, expected)
        self.assertEqual(menu_order, expected)
        self.assertEqual(toolbar_order, menu_order)

    def test_the_toggles_follow_the_on_screen_sidebar_layout_top_to_bottom(self):
        host = self.bundle.dock_hosts[DOCK_TAB_TAKEOFF]
        left = json.loads(host.save_layout())["areas"]["left"]
        self.assertEqual(
            [stack["tabs"] for stack in left["stacks"]],
            [["pan_panel"], ["conditions_panel"], ["layers_panel"]],
        )
        self.assertEqual(left["extent"], SIDEBAR_MIN_WIDTH)

    def test_the_pan_toggle_is_checkable_labelled_and_themed_like_its_siblings(self):
        pan = self.bundle.pan_toggle_action
        sibling = self.bundle.layers_toggle_action
        self.assertTrue(pan.isCheckable())
        self.assertEqual(pan.isChecked(), not self.bundle.pan_sidebar.isHidden())
        self.assertEqual(pan.text(), "Pan Sidebar")
        self.assertEqual(pan.toolTip(), COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_PAN_SIDEBAR)
        self.assertFalse(pan.icon().isNull())
        self.assertEqual(
            pan.icon().cacheKey(), IconManager.icon(IconId.PAN_SIDEBAR).cacheKey()
        )
        self.assertEqual(pan.isCheckable(), sibling.isCheckable())
        self.assertIs(pan.parent(), sibling.parent())

    def test_the_pan_toggle_button_has_an_accessible_name_and_tooltip(self):
        button = self.bundle.view_toolbar.widgetForAction(self.bundle.pan_toggle_action)
        self.assertIsInstance(button, QtWidgets.QToolButton)
        self.assertEqual(button.accessibleName(), "Pan Sidebar")
        self.assertEqual(
            button.toolTip(), COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_PAN_SIDEBAR
        )
        self.assertTrue(button.isCheckable())

    def test_the_pan_sidebar_starts_hidden_and_the_two_others_shown(self):
        host = self.bundle.dock_hosts[DOCK_TAB_TAKEOFF]
        for action in self.sidebar_actions().values():
            shown = action is not self.bundle.pan_toggle_action
            self.assertEqual(action.isChecked(), shown)
        self.assertEqual(
            [host.is_item_visible(panel.key) for panel in SIDEBAR_PANELS],
            [False, True, True],
        )


def _native_renderer_off(_viewer):
    return False


class DockedThreeDControlStripLayoutTests(unittest.TestCase):
    """2026-11-20: the docked 3D control strip (section cuts, Edges, Tower crane)
    took half of the 3D view. It is one row as tall as the takeoff toolbar (page,
    tools, zoom, scale) and the 3D scene gets the rest. Real ComponentBuilder;
    only the native renderer, which cannot start offscreen, is skipped."""

    _main_components = cross_surface.SceneControlPresentationTests._main_components

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _toolbar_visibility_support_register_test_fonts()

    def setUp(self):

        renderer = patch.object(OpenGLViewer, "_ensure_renderer", _native_renderer_off)
        renderer.start()
        self.addCleanup(renderer.stop)
        self.bundle, _zoom = self._main_components()
        self.addCleanup(self.app.processEvents)
        self.host = self.bundle.central_widget.window()
        self.addCleanup(self.host.hide)
        container = self.bundle.view_stack.parentWidget()
        self.toolbar = self.bundle.takeoff_toolbars[NAVIGATION_TOOLBAR_LABEL]
        self.strip = self.bundle.view_stack.findChild(SectionCutControls)
        self.viewer = self.bundle.opengl_viewer
        self.frame = self.viewer.parentWidget()
        self.bundle.view_stack.setCurrentIndex(0)
        tabs = self.host.findChild(QtWidgets.QTabWidget)
        for index in range(tabs.count() if tabs is not None else 0):
            if tabs.widget(index).isAncestorOf(container):
                tabs.setCurrentIndex(index)

    def _show(self, width, height):
        self.host.resize(width, height)
        self.host.show()
        for _ in range(5):
            self.app.processEvents()

    def test_strip_matches_the_toolbar_and_the_scene_takes_the_rest(self):
        for width, height in ((1600, 900), (1000, 700)):
            with self.subTest(size=(width, height)):
                self._show(width, height)
                self.assertTrue(self.strip.isVisible())
                self.assertLessEqual(
                    abs(self.strip.height() - self.toolbar.height()), 1
                )
                self.assertGreaterEqual(self.viewer.height(), 0.9 * self.frame.height())

    def test_a_narrow_view_keeps_the_strip_height(self):
        self._show(1600, 900)
        wide = self.strip.height()
        self._show(700, 900)
        self.assertEqual(self.strip.height(), wide)
        self.assertLessEqual(abs(self.strip.height() - self.toolbar.height()), 1)
