"""The dock layout survives closing and reopening the real main window."""

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets

import tests.integration.lifecycle.test_pan_sidebar_workspace as pan_sidebar
from ost_visualizer.presentation.config import TAB_INDEX_PROJECTS, TAB_INDEX_TAKEOFF
from ost_visualizer.presentation.coordinators.workspace_state_coordinator import (
    WorkspaceStateCoordinator,
)
from ost_visualizer.presentation.texts import MENU_BUILDER_ACTION_RESET_LAYOUT
from ost_visualizer.presentation.utils.dock_items import (
    DOCK_TAB_TAKEOFF,
    DOCK_TOOLBARS,
)
from tests.presentation.components.dock_support import application

FLOAT_RECT = QtCore.QRect(220, 240, 260, 40)


class DockLayoutPersistenceTests(unittest.TestCase):
    main_window = pan_sidebar.PanSidebarWorkspaceTests.window

    def setUp(self):
        self.app = application()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.folder = self.home / ".ost_visualizer"
        self.state_path = self.folder / "workspace_state.json"

    def open_takeoff(self, window):
        window.show()
        window.tab_widget.setTabVisible(TAB_INDEX_TAKEOFF, True)
        window.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        self.app.processEvents()
        host = window.get_dock_hosts()[DOCK_TAB_TAKEOFF]
        self.addCleanup(self.app.processEvents)
        return host

    def close(self, window):
        window._workspace_state_coordinator.flush()
        for host in window.get_dock_hosts().values():
            host.blockSignals(True)
            host.reset_layout()
        self.app.processEvents()

    def rearrange(self, host):
        host.float_items(["navigation_toolbar"], FLOAT_RECT)
        host.set_item_visible("overlay_toolbar", False)
        host.set_item_visible("tools_toolbar", False)
        self.app.processEvents()

    def saved(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def write(self, state):
        self.folder.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state), encoding="utf-8")

    def kept_aside(self):
        return sorted(self.folder.glob("workspace_state.unreadable-*"))

    def test_a_changed_layout_returns_exactly_after_a_restart(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            self.rearrange(host)
            layout = host.save_layout()
            visibility = window.get_workspace_toolbar_visibility_state()
            self.close(window)
        self.assertEqual(self.saved()["dock_layouts"][DOCK_TAB_TAKEOFF], layout)
        with self.main_window() as window:
            host = window.get_dock_hosts()[DOCK_TAB_TAKEOFF]
            self.assertEqual(host.save_layout(), layout)
            self.open_takeoff(window)
            self.assertEqual(host.save_layout(), layout)
            self.assertEqual(host.item_mode("navigation_toolbar"), "floating")
            self.assertEqual(
                window.get_workspace_toolbar_visibility_state(), visibility
            )
            self.assertFalse(visibility["overlay_toolbar"])
            self.assertTrue(visibility["view_toolbar"])
            window.tab_widget.setCurrentIndex(TAB_INDEX_PROJECTS)
            self.app.processEvents()
            self.assertFalse(host.item_rect("navigation_toolbar").isValid())
            self.close(window)
        self.assertEqual(self.kept_aside(), [])

    def test_a_layout_change_requests_a_save(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            timer = window._workspace_state_coordinator._save_timer
            timer.stop()
            host.set_item_visible("tools_toolbar", False)
            self.assertTrue(timer.isActive())
            self.close(window)

    def test_each_kind_of_damaged_layout_is_kept_aside_and_the_default_is_used(self):
        with self.main_window() as window:
            default = window.get_dock_hosts()[DOCK_TAB_TAKEOFF].save_layout()
            window._workspace_state_coordinator.flush()
        good = self.saved()
        future = json.dumps({**json.loads(default), "version": 99})
        for name, damaged in (
            ("truncated", default[: len(default) // 2]),
            ("not json", "\x00garbage"),
            ("unknown version", future),
            ("empty", ""),
            ("not text", {"areas": 3}),
        ):
            with self.subTest(damage=name):
                for path in self.kept_aside():
                    path.unlink()
                self.write({**good, "dock_layouts": {DOCK_TAB_TAKEOFF: damaged}})
                before = self.state_path.read_bytes()
                with (
                    self.assertLogs(level="WARNING") as logs,
                    self.main_window() as window,
                ):
                    host = window.get_dock_hosts()[DOCK_TAB_TAKEOFF]
                    self.assertEqual(host.save_layout(), default)
                    self.open_takeoff(window)
                    self.assertEqual(host.layout_problems(), [])
                    self.close(window)
                kept = self.kept_aside()
                self.assertEqual(len(kept), 1)
                self.assertEqual(kept[0].read_bytes(), before)
                about = [line for line in logs.output if kept[0].name in line]
                self.assertEqual(len(about), 1, logs.output)
                self.assertTrue(about[0].startswith("WARNING"))
                self.assertEqual(
                    self.saved()["dock_layouts"][DOCK_TAB_TAKEOFF], default
                )

    def test_a_layout_of_a_tab_this_version_does_not_know_is_kept(self):
        with self.main_window() as window:
            window._workspace_state_coordinator.flush()
        state = self.saved()
        state["dock_layouts"]["estimating"] = "a later version wrote this"
        self.write(state)
        with self.main_window() as window:
            window._workspace_state_coordinator.flush()
        self.assertEqual(
            self.saved()["dock_layouts"]["estimating"], "a later version wrote this"
        )
        self.assertEqual(self.kept_aside(), [])

    def test_layouts_that_are_not_a_table_are_kept_aside(self):
        with self.main_window() as window:
            window._workspace_state_coordinator.flush()
        self.write({**self.saved(), "dock_layouts": ["wrong"]})
        before = self.state_path.read_bytes()
        with self.assertLogs(level="WARNING"), self.main_window() as window:
            window._workspace_state_coordinator.flush()
        self.assertEqual([path.read_bytes() for path in self.kept_aside()], [before])
        self.assertEqual(
            list(self.saved()["dock_layouts"]), ["projects", "takeoff", "summary"]
        )

    def test_a_refused_main_window_state_is_kept_aside_too(self):
        for part in ("state_b64", "geometry_b64"):
            with self.subTest(part=part):
                self.check_refused_main_window_part(part)

    def check_refused_main_window_part(self, part):
        self.state_path.unlink(missing_ok=True)
        for path in self.kept_aside():
            path.unlink()
        with self.main_window() as window:
            window._workspace_state_coordinator.flush()
        state = self.saved()
        state["main_window"][part] = "bm90IGEgc3RhdGU="
        self.write(state)
        before = self.state_path.read_bytes()
        with self.assertLogs(level="WARNING") as logs, self.main_window() as window:
            self.assertFalse(window._main_toolbar.isHidden())
        kept = self.kept_aside()
        self.assertEqual([path.read_bytes() for path in kept], [before])
        self.assertEqual(sum(kept[0].name in line for line in logs.output), 1)

    def old_state(self):
        """A main window state from before docking: all four toolbars in it."""
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.deleteLater)
        areas = QtCore.Qt.ToolBarArea
        for name, area in (
            ("mainToolbar", areas.BottomToolBarArea),
            ("takeoffToolsToolbar", areas.LeftToolBarArea),
            ("overlayToolbar", areas.RightToolBarArea),
            ("viewToolbar", areas.TopToolBarArea),
        ):
            toolbar = QtWidgets.QToolBar()
            toolbar.setObjectName(name)
            window.addToolBar(area, toolbar)
        return bytes(
            window.saveState(
                WorkspaceStateCoordinator.MAIN_WINDOW_STATE_VERSION
            ).toBase64()
        ).decode("ascii")

    def test_a_file_from_before_docking_keeps_its_main_toolbar_and_hidden_ones(self):
        with self.main_window() as window:
            window._workspace_state_coordinator.flush()
        state = self.saved()
        del state["dock_layouts"]
        state["main_window"]["state_b64"] = self.old_state()
        state["toolbar_visibility"]["takeoff_tools_toolbar_visible"] = False
        self.write(state)
        with self.main_window() as window:
            host = self.open_takeoff(window)
            self.assertEqual(
                window.toolBarArea(window._main_toolbar),
                QtCore.Qt.ToolBarArea.BottomToolBarArea,
            )
            self.assertEqual(
                {
                    spec.key
                    for spec in DOCK_TOOLBARS
                    if not host.is_item_visible(spec.key)
                },
                {"takeoff_tools_toolbar"},
            )
            for toolbar in (
                window._takeoff_tools_toolbar,
                window._overlay_toolbar,
                window._view_toolbar,
            ):
                self.assertTrue(host.isAncestorOf(toolbar))
            self.assertEqual(host.layout_problems(), [])
            self.close(window)
        self.assertEqual(self.kept_aside(), [])

    def test_reset_layout_in_the_view_menu_brings_everything_back(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            default = host.save_layout()
            main_window_state = window.saveState()
            self.rearrange(host)
            action = next(
                action
                for menu in window.menuBar().findChildren(QtWidgets.QMenu)
                for action in menu.actions()
                if action.text() == MENU_BUILDER_ACTION_RESET_LAYOUT
            )
            self.assertTrue(action.isEnabled())
            action.trigger()
            self.app.processEvents()
            self.assertEqual(host.save_layout(), default)
            self.assertTrue(
                all(window.get_workspace_toolbar_visibility_state().values())
            )
            self.assertEqual(window.saveState(), main_window_state)
            self.close(window)

    def test_each_tab_has_its_own_layout(self):
        with self.main_window() as window:
            hosts = window.get_dock_hosts()
            self.assertEqual(list(hosts), ["projects", "takeoff", "summary"])
            others = {k: h.save_layout() for k, h in hosts.items() if k != "takeoff"}
            self.rearrange(self.open_takeoff(window))
            self.assertEqual(
                {k: h.save_layout() for k, h in hosts.items() if k != "takeoff"},
                others,
            )
            self.close(window)

    def test_the_grip_menu_lists_the_toolbars_and_the_sidebars(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            host.item_menu_requested.emit(QtCore.QPoint(50, 50))
            menu = QtWidgets.QApplication.activePopupWidget()
            self.assertIsInstance(menu, QtWidgets.QMenu)
            separator = next(a for a in menu.actions() if a.isSeparator())
            before = menu.actions().index(separator)
            self.assertEqual(before, 1 + len(DOCK_TOOLBARS))
            self.assertEqual(
                menu.actions()[before + 1 :],
                [
                    window.get_pan_toggle_action(),
                    window.get_conditions_toggle_action(),
                    window.get_layers_toggle_action(),
                ],
            )
            menu.close()
            self.close(window)


if __name__ == "__main__":
    unittest.main()
