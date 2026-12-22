import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from shiboken6 import isValid

import tests.integration.surfaces.test_presentation as cross_surface
from ost_visualizer.presentation.components.takeoff_toolbar_visibility import (
    TakeoffToolbarVisibilityController,
)
from ost_visualizer.presentation.texts import (
    NAVIGATION_TOOLBAR_LABEL,
    ZOOM_TOOLBAR_LABEL,
)
from ost_visualizer.presentation.utils.dock_items import TAKEOFF_STRIP_TOOLBARS
from ost_visualizer.presentation.utils.plan_tool_registry import (
    PAGE_SELECTOR_ITEM,
    PAGE_SETTINGS_ITEM,
    PLAN_ANNOTATION_TOOL_SPECS,
    TAKEOFF_TOOLBAR_ITEMS,
    ZOOM_SELECTOR_ITEM,
)
from tests.presentation.components.toolbar_visibility_support import (
    register_test_fonts as _toolbar_visibility_support_register_test_fonts,
)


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
        self.toolbars = tuple(self.bundle.takeoff_toolbars.values())
        self.controller.apply_hidden_items(())

    def item(self, key):
        result = self.host.findChild(QtWidgets.QWidgetAction, key)
        self.assertIsNotNone(result)
        return result

    def widget(self, action):
        toolbar = next(bar for bar in self.toolbars if action in bar.actions())
        return toolbar.widgetForAction(action)

    def shown_groups(self):
        return [
            spec.label
            for spec in TAKEOFF_STRIP_TOOLBARS
            if self.host.is_item_shown(spec.key)
        ]

    def test_default_layout_and_each_registered_item(self):
        self.controller.apply_hidden_items(("removed_or_future_tool",))
        by_group = {
            label: [action.objectName() for action in toolbar.actions()]
            for label, toolbar in self.bundle.takeoff_toolbars.items()
        }
        self.assertEqual(
            list(by_group), [spec.label for spec in TAKEOFF_STRIP_TOOLBARS]
        )
        self.assertEqual(
            by_group,
            {
                label: [s.key for s in TAKEOFF_TOOLBAR_ITEMS if s.group == label]
                for label in by_group
            },
        )
        keys = [key for group in by_group.values() for key in group]
        self.assertEqual(keys, [s.key for s in TAKEOFF_TOOLBAR_ITEMS])
        self.assertEqual(len(keys), 24)
        self.assertTrue(all(self.item(key).isVisible() for key in keys))

    def test_buttons_and_embedded_widgets_hide_without_destruction(self):
        for key in (
            "line_annotation_tool",
            "arrow_annotation_tool",
            "dimension_tool",
            PAGE_SELECTOR_ITEM,
            ZOOM_SELECTOR_ITEM,
            PAGE_SETTINGS_ITEM,
        ):
            with self.subTest(key=key):
                action = self.item(key)
                widget = self.widget(action)
                self.assertIsNotNone(widget)
                self.controller.apply_hidden_items((key,))
                self.assertFalse(action.isVisible())
                self.assertTrue(isValid(widget))
                self.controller.apply_hidden_items(())
                self.assertTrue(action.isVisible())
                self.assertIs(self.widget(action), widget)

    def test_action_refresh_keeps_mask_and_restores_current_command_state(self):
        command = self.bundle.plan_tool_actions["line_annotation_tool"]
        triggered = []
        command.triggered.connect(triggered.append)
        self.controller.apply_hidden_items(("line_annotation_tool",))
        for enabled in (False, True, False):
            command.setEnabled(enabled)
            command.setChecked(True)
            self.assertFalse(self.item("line_annotation_tool").isVisible())
            self.assertTrue(command.isVisible())
        self.controller.apply_hidden_items(())
        self.assertTrue(self.item("line_annotation_tool").isVisible())
        self.assertFalse(command.isEnabled())
        self.assertTrue(command.isChecked())
        self.assertEqual(triggered, [])

    def test_hide_show_preserves_widget_enablement_and_updates_while_hidden(self):
        for key in ("select_tool", "zoom_in", PAGE_SELECTOR_ITEM, ZOOM_SELECTOR_ITEM):
            with self.subTest(key=key):
                action = self.item(key)
                widget = self.widget(action)
                command = (
                    widget.defaultAction()
                    if isinstance(widget, QtWidgets.QToolButton)
                    else None
                )
                owner = command if command is not None else widget
                owner.setEnabled(False)
                self.controller.apply_hidden_items((key,))
                self.controller.apply_hidden_items(())
                self.assertFalse(widget.isEnabled())
                self.controller.apply_hidden_items((key,))
                owner.setEnabled(True)
                self.controller.apply_hidden_items(())
                self.assertTrue(widget.isEnabled())
                self.controller.apply_hidden_items((key,))
                owner.setEnabled(False)
                self.controller.apply_hidden_items(())
                self.assertFalse(widget.isEnabled())

    def test_hide_show_during_toolbar_disable_does_not_disable_children_permanently(
        self,
    ):
        combo = self.widget(self.item(ZOOM_SELECTOR_ITEM))
        toolbar = self.bundle.takeoff_toolbars[ZOOM_TOOLBAR_LABEL]
        combo.setEnabled(True)
        toolbar.setEnabled(False)
        self.controller.apply_hidden_items((ZOOM_SELECTOR_ITEM,))
        self.controller.apply_hidden_items(())
        toolbar.setEnabled(True)
        self.assertTrue(combo.isEnabled())

    def test_a_group_disappears_with_its_last_item_and_returns_with_any(self):
        labels = [spec.label for spec in TAKEOFF_STRIP_TOOLBARS]
        for label in labels:
            with self.subTest(group=label):
                keys = tuple(s.key for s in TAKEOFF_TOOLBAR_ITEMS if s.group == label)
                self.controller.apply_hidden_items(keys[:-1])
                self.assertEqual(self.shown_groups(), labels)
                self.controller.apply_hidden_items(keys)
                self.assertEqual(
                    self.shown_groups(), [other for other in labels if other != label]
                )
        self.controller.apply_hidden_items(
            tuple(spec.key for spec in TAKEOFF_TOOLBAR_ITEMS)
        )
        self.assertEqual(self.shown_groups(), [])
        self.controller.apply_hidden_items(())
        self.assertEqual(self.shown_groups(), labels)

    def test_hidden_tools_do_not_change_the_saved_layout_or_the_menu_choice(self):
        saved = self.host.save_layout()
        navigation = tuple(
            s.key for s in TAKEOFF_TOOLBAR_ITEMS if s.group == NAVIGATION_TOOLBAR_LABEL
        )
        self.controller.apply_hidden_items(navigation)
        self.assertEqual(self.host.save_layout(), saved)
        self.assertTrue(self.host.is_item_visible(TAKEOFF_STRIP_TOOLBARS[0].key))

    def test_repeated_annotation_group_cycles_preserve_ownership_and_other_toolbars(
        self,
    ):
        originals = [
            (a, self.widget(a)) for bar in self.toolbars for a in bar.actions()
        ]
        other_actions = [
            (a, a.isVisible())
            for toolbar in (
                self.bundle.main_toolbar,
                self.bundle.view_toolbar,
                self.bundle.takeoff_tools_toolbar,
                self.bundle.overlay_toolbar,
            )
            for a in toolbar.actions()
        ]
        hidden = tuple(spec.action_key for spec in PLAN_ANNOTATION_TOOL_SPECS)
        default_hints = [bar.sizeHint() for bar in self.toolbars]
        for _ in range(20):
            self.controller.apply_hidden_items(hidden)
            self.controller.apply_hidden_items(())
        self.assertEqual(
            [a for bar in self.toolbars for a in bar.actions()],
            [a for a, _w in originals],
        )
        for action, widget in originals:
            self.assertIs(self.widget(action), widget)
            self.assertTrue(isValid(widget))
        self.assertEqual([bar.sizeHint() for bar in self.toolbars], default_hints)
        self.assertTrue(all(a.isVisible() == visible for a, visible in other_actions))

    def test_source_visibility_still_limits_user_visible_item(self):
        command = self.bundle.plan_tool_actions["dimension_tool"]
        command.setVisible(False)
        self.controller.apply_hidden_items(())
        self.assertFalse(self.item("dimension_tool").isVisible())
        command.setVisible(True)
        self.assertTrue(self.item("dimension_tool").isVisible())
        self.controller.apply_hidden_items(("dimension_tool",))
        command.setVisible(False)
        command.setVisible(True)
        self.assertFalse(self.item("dimension_tool").isVisible())
        self.controller.apply_hidden_items(())
        self.assertTrue(self.item("dimension_tool").isVisible())
        command.setVisible(False)
        self.controller.apply_hidden_items(("dimension_tool",))
        self.controller.apply_hidden_items(())
        self.assertFalse(self.item("dimension_tool").isVisible())

    def test_constructor_rejects_bindings_that_differ_from_the_item_catalog(self):
        actions = {
            spec.key: QtWidgets.QWidgetAction(self.host)
            for spec in TAKEOFF_TOOLBAR_ITEMS
        }
        reordered = dict(reversed(list(actions.items())))
        missing = dict(list(actions.items())[:-1])
        for label, bindings in (("reordered", reordered), ("missing", missing)):
            with (
                self.subTest(bindings=label),
                self.assertRaises(ValueError),
            ):
                TakeoffToolbarVisibilityController(self.host, bindings)
