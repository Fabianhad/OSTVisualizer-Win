"""Every toolbar carries its reference name, and layouts saved under the old
identifiers open unchanged under the new ones."""

import json
import re
import unittest
from pathlib import Path

from PySide6 import QtCore, QtWidgets

import tests.integration.docking.test_layout_persistence as persistence
from ost_visualizer.presentation.dialogs.options.takeoff_toolbar_tab import (
    TakeoffToolbarTab,
)
from ost_visualizer.presentation.texts import MENU_BUILDER_MENU_TOOLBARS
from ost_visualizer.presentation.utils.dock_items import (
    DOCK_TAB_TAKEOFF,
    DOCK_TOOLBARS,
)

NAMES = {
    "view_toolbar": "View",
    "takeoff_tools_toolbar": "Takeoff Tools",
    "overlay_toolbar": "Overlay",
    "navigation_toolbar": "Navigation",
    "tools_toolbar": "Tools",
    "annotation_toolbar": "Annotation",
    "zoom_toolbar": "Zoom",
    "settings_toolbar": "Settings",
}
OLD_KEYS = {
    "takeoff_tools_toolbar": "plan_tools_toolbar",
    "overlay_toolbar": "overlay_tools_toolbar",
    "navigation_toolbar": "page_navigation_toolbar",
    "tools_toolbar": "cursor_tools_toolbar",
    "annotation_toolbar": "annotation_tools_toolbar",
    "zoom_toolbar": "view_controls_toolbar",
    "settings_toolbar": "page_settings_toolbar",
}
ROOT = Path(__file__).resolve().parents[3]


def under_old_keys(layout, keys=tuple(OLD_KEYS)):
    for key in keys:
        layout = layout.replace(f'"{key}"', f'"{OLD_KEYS[key]}"')
    return layout


class ToolbarNameTests(persistence.DockLayoutPersistenceTests):
    def test_the_items_use_the_reference_names(self):
        self.assertEqual({spec.key: spec.label for spec in DOCK_TOOLBARS}, NAMES)

    def test_the_view_menu_and_the_grip_menu_show_the_reference_names(self):
        wanted = ["Main", *NAMES.values()]
        with self.main_window() as window:
            host = self.open_takeoff(window)
            menus = [
                menu
                for menu in window.menuBar().findChildren(QtWidgets.QMenu)
                if menu.title().replace("&", "") == MENU_BUILDER_MENU_TOOLBARS
            ]
            self.assertEqual(len(menus), 1)
            self.assertEqual(
                [a.text().replace("&", "") for a in menus[0].actions()], wanted
            )
            host.item_menu_requested.emit(QtCore.QPoint(50, 50))
            popup = QtWidgets.QApplication.activePopupWidget()
            self.assertEqual(
                [a.text().replace("&", "") for a in popup.actions()][: len(wanted)],
                wanted,
            )
            popup.close()
            self.close(window)

    def test_grips_and_floating_windows_show_the_reference_names(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            for key, name in NAMES.items():
                grip = host.findChild(QtWidgets.QWidget, f"dockGrip:{key}")
                self.assertEqual((grip.toolTip(), grip.accessibleName()), (name, name))
                host.float_items([key], persistence.FLOAT_RECT)
                self.assertEqual(grip.window().windowTitle(), name)
                host.redock_items([key])
            self.close(window)

    def test_the_options_groups_show_the_reference_names(self):
        self.enterContext(self.main_window())
        tab = TakeoffToolbarTab()
        self.addCleanup(tab.deleteLater)
        self.assertEqual(
            {group.title() for group in tab.findChildren(QtWidgets.QGroupBox)},
            {"Navigation", "Tools", "Annotation", "Zoom", "Settings"},
        )

    def test_the_old_identifiers_are_left_only_in_the_migration(self):
        old = re.compile("|".join(OLD_KEYS.values()))
        found = {
            path.relative_to(ROOT).as_posix()
            for path in (ROOT / "ost_visualizer").rglob("*.py")
            if old.search(path.read_text(encoding="utf-8"))
        }
        self.assertEqual(found, {"ost_visualizer/domain/entities/workspace_state.py"})


class OldToolbarLayoutTests(persistence.DockLayoutPersistenceTests):
    def changed_layout(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            host.float_items(["navigation_toolbar"], persistence.FLOAT_RECT)
            host.set_item_visible("overlay_toolbar", False)
            host.set_item_visible("tools_toolbar", False)
            layout = host.save_layout()
            self.close(window)
        return layout

    def check(self, saved, version, wanted):
        state = self.saved()
        state["dock_layouts"][DOCK_TAB_TAKEOFF] = saved
        state["schema_version"] = version
        self.write(state)
        with self.assertNoLogs(level="WARNING"), self.main_window() as window:
            host = window.get_dock_hosts()[DOCK_TAB_TAKEOFF]
            self.assertEqual(host.save_layout(), wanted)
            self.close(window)
        self.assertEqual(self.kept_aside(), [])
        after = self.saved()
        self.assertEqual(after["dock_layouts"][DOCK_TAB_TAKEOFF], wanted)
        self.assertGreater(after["schema_version"], 3)

    def test_old_mixed_and_new_layouts_open_as_they_were(self):
        layout = self.changed_layout()
        self.assertEqual(
            json.loads(layout)["floats"][0]["tabs"], ["navigation_toolbar"]
        )
        for name, saved, version in (
            ("old", under_old_keys(layout), 3),
            ("mixed", under_old_keys(layout, ("zoom_toolbar", "overlay_toolbar")), 3),
            ("new", layout, 4),
        ):
            with self.subTest(layout=name):
                self.check(saved, version, layout)

    def test_a_damaged_old_layout_is_still_kept_aside(self):
        layout = under_old_keys(self.changed_layout())
        for damaged in (layout[:-20], "[" * 100_000, json.dumps({"items": 3})):
            with self.subTest(damaged=damaged[:20]):
                for path in self.kept_aside():
                    path.unlink()
                state = self.saved()
                state["dock_layouts"][DOCK_TAB_TAKEOFF] = damaged
                state["schema_version"] = 3
                self.write(state)
                before = self.state_path.read_bytes()
                with (
                    self.assertLogs(level="WARNING"),
                    self.main_window() as window,
                ):
                    self.close(window)
                self.assertEqual(
                    [path.read_bytes() for path in self.kept_aside()], [before]
                )


def load_tests(loader, _tests, _pattern):
    suite = unittest.TestSuite()
    for case in (ToolbarNameTests, OldToolbarLayoutTests):
        suite.addTests(
            case(name) for name in loader.getTestCaseNames(case) if name in vars(case)
        )
    return suite


if __name__ == "__main__":
    unittest.main()
