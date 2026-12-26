import json
import logging
import os
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets

from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.infrastructure.logging.logger_factory import LoggerFactory
from ost_visualizer.presentation.actions.action_ids import (
    ACTION_CONDITIONS_SIDEBAR,
    ACTION_LAYERS_SIDEBAR,
    ACTION_PAN_SIDEBAR,
)
from ost_visualizer.presentation.config import (
    PAN_SIDEBAR_DEFAULT_HEIGHT,
    TAB_INDEX_TAKEOFF,
)
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.managers.icon_manager import IconId, IconManager
from tests.helpers.app_composition import compose_isolated_application


def _view_menu_not_found() -> AssertionError:
    return AssertionError("View menu not found")


def view_menu_actions(window):
    for action in window.menuBar().actions():
        if action.text().replace("&", "") == "View":
            return [item for item in action.menu().actions() if not item.isSeparator()]
    raise _view_menu_not_found()


class PanSidebarWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.state_path = self.home / ".ost_visualizer" / "workspace_state.json"

    @contextmanager
    def window(self):
        win = None
        controller = None
        with ExitStack() as stack:
            stack.enter_context(patch.object(Path, "home", return_value=self.home))
            stack.enter_context(patch.object(LoggerFactory, "configure"))
            stack.enter_context(
                patch.object(
                    LoggerFactory,
                    "get_logger",
                    return_value=logging.getLogger("test.pan_sidebar.workspace"),
                )
            )
            stack.enter_context(patch.object(QtCore.QTimer, "singleShot"))
            stack.enter_context(
                patch(
                    "ost_visualizer.presentation.utils.annotation_defaults."
                    "resolve_font_definition",
                    side_effect=lambda definition: definition,
                )
            )
            try:
                container = compose_isolated_application(stack, self.home)
                controller = container.get("app_controller")
                win = MainWindow(controller)
                win.resize(1200, 800)
                yield win
            finally:
                if win is not None:
                    win._workspace_state_coordinator.cleanup()
                    win.event_coordinator.cleanup()
                    win.handlers.ui_event.cleanup()
                    win.license_coordinator.cleanup()
                    win.ui_access_manager.cleanup()
                    win._mcp_context_bridge.cleanup()
                    win.hide()
                    win.deleteLater()
                if controller is not None:
                    controller.cleanup()
                if win is not None:
                    self.app.sendPostedEvents(win, QtCore.QEvent.Type.DeferredDelete)

    def test_the_main_plan_view_is_bound_and_the_pan_sidebar_starts_hidden(self):
        with self.window() as win:
            self.assertFalse(win.is_pan_sidebar_visible())
            self.assertFalse(win.get_pan_toggle_action().isChecked())
            self.assertIs(win._pan_sidebar._plan_view, win.plan_view)

    def test_the_button_the_menu_and_the_setter_stay_in_sync(self):
        with self.window() as win:
            win.show()
            self.app.processEvents()
            toggle = win.get_pan_toggle_action()
            menu_items = view_menu_actions(win)
            menu_pan = [item for item in menu_items if item is toggle]
            self.assertEqual(len(menu_pan), 1)
            toggle.setChecked(True)
            self.assertTrue(win.is_pan_sidebar_visible())
            self.assertFalse(win._pan_sidebar.isHidden())
            self.assertTrue(menu_pan[0].isChecked())
            menu_pan[0].setChecked(False)
            self.assertFalse(win.is_pan_sidebar_visible())
            self.assertFalse(toggle.isChecked())
            win.set_pan_sidebar_visible(True)
            self.assertTrue(toggle.isChecked())
            self.assertFalse(win._pan_sidebar.isHidden())
            win.set_pan_sidebar_visible(False)
            self.assertFalse(toggle.isChecked())
            self.assertTrue(win._pan_sidebar.isHidden())

    def test_the_view_menu_lists_the_sidebars_in_the_toolbar_order(self):
        with self.window() as win:
            by_action = {
                id(win.get_conditions_toggle_action()): ACTION_CONDITIONS_SIDEBAR,
                id(win.get_layers_toggle_action()): ACTION_LAYERS_SIDEBAR,
                id(win.get_pan_toggle_action()): ACTION_PAN_SIDEBAR,
            }
            order = [
                by_action[id(item)]
                for item in view_menu_actions(win)
                if id(item) in by_action
            ]
            self.assertEqual(
                order,
                [ACTION_PAN_SIDEBAR, ACTION_CONDITIONS_SIDEBAR, ACTION_LAYERS_SIDEBAR],
            )

    def test_old_workspace_files_without_the_keys_start_with_the_sidebar_hidden(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(
                {
                    "schema_version": 3,
                    "takeoff_workspace": {
                        "conditions_sidebar_visible": True,
                        "layers_sidebar_visible": False,
                        "left_splitter_sizes": [400, 300],
                    },
                }
            ),
            encoding="utf-8",
        )
        with self.window() as win:
            self.assertFalse(win.is_pan_sidebar_visible())
            self.assertTrue(win.is_conditions_sidebar_visible())
            self.assertFalse(win.is_layers_sidebar_visible())

    def test_toggling_the_pan_toggle_requests_a_workspace_save(self):
        with self.window() as win:
            requests = []
            coordinator = win._workspace_state_coordinator
            with patch.object(
                coordinator._save_timer,
                "start",
                side_effect=lambda *a: requests.append(a),
            ):
                win.get_pan_toggle_action().setChecked(True)
            self.assertTrue(requests)

    def test_reset_to_defaults_hides_the_pan_sidebar(self):
        with self.window() as win:
            win.show()
            win.set_pan_sidebar_visible(True)
            self.app.processEvents()
            win._workspace_state_coordinator.reset_to_defaults()
            self.app.processEvents()
            self.assertFalse(win.is_pan_sidebar_visible())

    def write_workspace(self, **takeoff):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps({"schema_version": 3, "takeoff_workspace": takeoff}),
            encoding="utf-8",
        )

    def show_like_startup_then_open_takeoff(self, win):
        with patch.object(
            QtCore.QTimer, "singleShot", side_effect=lambda _delay, callback: callback()
        ):
            win._workspace_state_coordinator.show_main_window()
        self.app.processEvents()
        win.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        self.app.processEvents()

    def test_a_file_saved_with_the_pre_reorder_size_key_is_not_read_swapped(self):
        self.write_workspace(
            pan_sidebar_visible=True, left_column_splitter_sizes=[600, 220]
        )
        with self.window() as win:
            self.show_like_startup_then_open_takeoff(win)
            pan = win._pan_sidebar.parentWidget()
            conditions = win._conditions_sidebar.parentWidget()
            self.assertEqual(pan.height(), PAN_SIDEBAR_DEFAULT_HEIGHT)
            self.assertLess(pan.y(), conditions.y())

    def test_the_pan_toggle_keeps_its_state_across_tab_switches_and_follows_the_tab(
        self,
    ):
        with self.window() as win:
            win.show()
            toggle = win.get_pan_toggle_action()
            win.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
            self.app.processEvents()
            self.assertTrue(toggle.isEnabled())
            toggle.setChecked(True)
            win.tab_widget.setCurrentIndex(0)
            self.app.processEvents()
            self.assertFalse(toggle.isEnabled())
            self.assertTrue(toggle.isChecked())
            self.assertTrue(win.is_pan_sidebar_visible())
            win.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
            self.app.processEvents()
            self.assertTrue(toggle.isEnabled())
            self.assertTrue(toggle.isChecked())

    def test_the_sidebar_toggles_have_distinct_accessible_names_and_no_shortcuts(self):
        with self.window() as win:
            actions = (
                win.get_pan_toggle_action(),
                win.get_conditions_toggle_action(),
                win.get_layers_toggle_action(),
            )
            names = [
                win._view_toolbar.widgetForAction(action).accessibleName()
                or action.text()
                for action in actions
            ]
            self.assertEqual(len(set(names)), 3)
            self.assertTrue(win.get_pan_toggle_action().shortcut().isEmpty())
            shortcuts = [
                action.shortcut().toString()
                for action in win.findChildren(QtGui.QAction)
                if not action.shortcut().isEmpty()
            ]
            self.assertEqual(len(shortcuts), len(set(shortcuts)))

    def test_switching_pages_on_the_3d_view_still_shows_the_2d_viewport(self):
        bid_ref = BidRef("bid.mdb", "1")

        def load(win, uid):
            win.plan_view.load_page(
                page=Page(uid=uid, name=uid, width_pts=612.0, height_pts=792.0),
                takeoffs=[],
                conditions={},
                color_map={},
                bid_ref=bid_ref,
            )
            self.app.processEvents()
            self.app.processEvents()

        with self.window() as win:
            win.show()
            win.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
            win.set_pan_sidebar_visible(True)
            win.set_active_takeoff_view("2d")
            self.app.processEvents()
            load(win, "first")
            self.assertTrue(win.plan_view.is_view_state_stable)
            win.set_active_takeoff_view("3d")
            self.app.processEvents()
            load(win, "second")
            sidebar = win._pan_sidebar
            self.assertFalse(sidebar.is_interactive)
            predicted = sidebar.visible_map_rect()
            self.assertFalse(predicted.isEmpty())
            win.set_active_takeoff_view("2d")
            self.app.processEvents()
            self.app.processEvents()
            self.assertTrue(sidebar.is_interactive)
            actual = sidebar.visible_map_rect()
            self.assertAlmostEqual(predicted.x(), actual.x(), delta=2.0)
            self.assertAlmostEqual(predicted.y(), actual.y(), delta=2.0)
            self.assertAlmostEqual(predicted.width(), actual.width(), delta=2.0)
            self.assertAlmostEqual(predicted.height(), actual.height(), delta=2.0)

    def test_the_menu_actions_use_the_shared_toggle_icon(self):
        with self.window() as win:
            toggle = win.get_pan_toggle_action()
            self.assertEqual(
                toggle.icon().cacheKey(),
                IconManager.icon(IconId.PAN_SIDEBAR).cacheKey(),
            )


if __name__ == "__main__":
    unittest.main()
