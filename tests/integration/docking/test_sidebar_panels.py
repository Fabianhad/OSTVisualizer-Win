"""The Pan, Layers and Conditions sidebars are dock panels of the Takeoff tab."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

import tests.integration.lifecycle.test_pan_sidebar_workspace as pan_sidebar
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.config import (
    TAB_INDEX_PROJECTS,
    TAB_INDEX_SUMMARY,
    TAB_INDEX_TAKEOFF,
)
from ost_visualizer.presentation.texts import MENU_BUILDER_ACTION_RESET_LAYOUT
from ost_visualizer.presentation.utils.dock_items import (
    CONDITIONS_PANEL,
    DOCK_TAB_TAKEOFF,
    LAYERS_PANEL,
    PAN_PANEL,
    SIDEBAR_PANELS,
)
from ost_visualizer.presentation.utils.palette_themes import (
    DARK_PALETTE_THEMES,
    LIGHT_PALETTE_THEMES,
    build_palette,
)
from tests.presentation.components.dock_support import (
    DockScene,
    Event,
    application,
    send_mouse,
)

LEFT = QtCore.Qt.MouseButton.LeftButton
FLOAT_RECT = QtCore.QRect(500, 300, 360, 260)
OLD_VERSION = 4
STRIP_PADDING = 4


class SidebarPanelCase(unittest.TestCase):
    main_window = pan_sidebar.PanSidebarWorkspaceTests.window

    def setUp(self):
        self.app = application()
        # Qt's offscreen plugin crashes when a window goes away whose native
        # children were also painted by a floating window. The native 3D view
        # makes its siblings native; the Windows plugin has no problem with it.
        siblings = QtCore.Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings
        self.addCleanup(
            self.app.setAttribute, siblings, self.app.testAttribute(siblings)
        )
        self.app.setAttribute(siblings, True)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.state_path = self.home / ".ost_visualizer" / "workspace_state.json"

    def open_takeoff(self, window, size=(1500, 900)):
        window.resize(*size)
        window.show()
        for index in (TAB_INDEX_TAKEOFF, TAB_INDEX_SUMMARY):
            window.tab_widget.setTabVisible(index, True)
        window.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        self.app.processEvents()
        self.host = window.get_dock_hosts()[DOCK_TAB_TAKEOFF]
        self.contents = {
            PAN_PANEL.key: window._pan_sidebar,
            CONDITIONS_PANEL.key: window._conditions_sidebar,
            LAYERS_PANEL.key: window._bid_layers_sidebar,
        }
        self.toggles = {
            PAN_PANEL.key: window.get_pan_toggle_action(),
            CONDITIONS_PANEL.key: window.get_conditions_toggle_action(),
            LAYERS_PANEL.key: window.get_layers_toggle_action(),
        }
        self.scene = DockScene(
            window, window.tab_widget, self.host, {}, self.contents, window._view_stack
        )
        self.window = window
        return self.host

    def close(self, window):
        window._workspace_state_coordinator.flush()
        for host in window.get_dock_hosts().values():
            host.blockSignals(True)
            host.reset_layout()
        self.app.processEvents()

    def frame(self, key):
        """The whole panel with its title, in host coordinates."""
        stack = self.contents[key].parentWidget()
        corner = self.host.mapFromGlobal(stack.mapToGlobal(QtCore.QPoint()))
        return QtCore.QRect(corner, stack.size())

    def heights(self):
        return {
            key: self.frame(key).height()
            for key, content in self.contents.items()
            if content.isVisible()
        }

    def stacks(self, area):
        layout = json.loads(self.host.save_layout())
        return [stack["tabs"] for stack in layout["areas"][area]["stacks"]]

    def click(self, name):
        button = self.scene.find(name)
        self.assertIsNotNone(button, name)
        QtTest.QTest.mouseClick(button, LEFT)
        self.app.processEvents()

    def drag_splitter(self, distance, *, upright):
        """Drag the first splitter between panels, or the one beside the column."""
        splitter = min(
            (
                widget
                for widget in self.host.findChildren(QtWidgets.QWidget, "dockSplitter")
                if widget.isVisible() and (widget.height() > widget.width()) == upright
            ),
            key=lambda widget: widget.mapToGlobal(QtCore.QPoint()).y(),
        )
        start = splitter.mapToGlobal(splitter.rect().center())
        end = start + distance
        send_mouse(splitter, Event.MouseButtonPress, start, LEFT, LEFT)
        self.scene.move(splitter, start, end)
        self.scene.release(splitter, end)
        self.app.processEvents()

    def saved(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def write(self, state):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state), encoding="utf-8")


class DefaultLayoutTests(SidebarPanelCase):
    """The numbers were measured on the splitters the panels replaced."""

    def test_the_default_places_are_those_of_the_old_sidebars(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            self.assertFalse(window.is_pan_sidebar_visible())
            conditions = self.frame(CONDITIONS_PANEL.key)
            layers = self.frame(LAYERS_PANEL.key)
            top = self.host.item_rect("navigation_toolbar").bottom()
            top -= self.host.mapToGlobal(QtCore.QPoint()).y()
            self.assertGreater(conditions.top(), top)
            self.assertEqual((conditions.left(), conditions.width()), (0, 320))
            self.assertEqual((layers.left(), layers.width()), (0, 320))
            self.assertEqual(layers.height(), 221)
            self.assertEqual(layers.top() - conditions.bottom() - 1, 4)
            self.assertEqual(layers.bottom(), self.host.height() - 1)
            center = window._view_stack.parentWidget()
            corner = self.host.mapFromGlobal(center.mapToGlobal(QtCore.QPoint()))
            self.assertEqual(corner, QtCore.QPoint(324, conditions.top()))
            window.set_pan_sidebar_visible(True)
            self.app.processEvents()
            self.assertEqual(self.frame(PAN_PANEL.key).topLeft(), conditions.topLeft())
            self.assertEqual(
                self.heights(),
                {
                    PAN_PANEL.key: 220,
                    CONDITIONS_PANEL.key: conditions.height() - 224,
                    LAYERS_PANEL.key: 221,
                },
            )
            self.close(window)

    def test_a_taller_window_only_changes_the_conditions(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            self.app.processEvents()
            before = self.heights()
            window.resize(1500, 1010)
            self.app.processEvents()
            after = self.heights()
            self.assertEqual(
                after,
                {**before, CONDITIONS_PANEL.key: before[CONDITIONS_PANEL.key] + 110},
            )
            window.set_conditions_sidebar_visible(False)
            self.app.processEvents()
            self.assertEqual(self.heights()[PAN_PANEL.key], 220)
            window.set_layers_sidebar_visible(False)
            self.app.processEvents()
            self.assertGreater(self.heights()[PAN_PANEL.key], 700)
            for show in (
                window.set_layers_sidebar_visible,
                window.set_conditions_sidebar_visible,
            ):
                show(True)
            self.app.processEvents()
            self.assertEqual(self.heights(), after)
            self.close(window)

    def test_a_drag_between_two_panels_only_resizes_those(self):
        for hidden in ((), (LAYERS_PANEL.key,)):
            for distance in (-60, 60):
                with (
                    self.subTest(hidden=hidden, distance=distance),
                    self.main_window() as window,
                ):
                    self.open_takeoff(window)
                    window.set_pan_sidebar_visible(True)
                    for key in hidden:
                        self.host.set_item_visible(key, False)
                    self.app.processEvents()
                    before = self.heights()
                    self.drag_splitter(QtCore.QPoint(0, distance), upright=False)
                    before[PAN_PANEL.key] += distance
                    before[CONDITIONS_PANEL.key] -= distance
                    self.assertEqual(self.heights(), before)
                    self.close(window)

    def test_sizes_survive_hiding_everything_and_a_restart(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            self.app.processEvents()
            self.drag_splitter(QtCore.QPoint(0, 40), upright=False)
            self.drag_splitter(QtCore.QPoint(90, 0), upright=True)
            heights = self.heights()
            self.assertEqual(heights[PAN_PANEL.key], 260)
            for toggle in self.toggles.values():
                toggle.setChecked(False)
            self.app.processEvents()
            center = window._view_stack.parentWidget()
            self.assertEqual(center.mapTo(window, QtCore.QPoint()).x(), 5)
            window.set_pan_sidebar_visible(True)
            self.app.processEvents()
            self.assertEqual(self.frame(PAN_PANEL.key).width(), 410)
            for toggle in self.toggles.values():
                toggle.setChecked(True)
            self.app.processEvents()
            self.assertEqual(self.heights(), heights)
            self.close(window)
        with self.main_window() as window:
            self.open_takeoff(window)
            self.assertEqual(self.heights(), heights)
            self.assertEqual(self.frame(LAYERS_PANEL.key).width(), 410)
            self.close(window)

    def test_a_drag_while_the_conditions_are_hidden_keeps_the_layers_height(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            window.set_conditions_sidebar_visible(False)
            self.app.processEvents()
            self.drag_splitter(QtCore.QPoint(0, 60), upright=False)
            self.assertEqual(self.heights()[PAN_PANEL.key], 280)
            window.set_conditions_sidebar_visible(True)
            self.app.processEvents()
            heights = self.heights()
            self.assertEqual(
                (heights[PAN_PANEL.key], heights[LAYERS_PANEL.key]), (280, 221)
            )
            self.close(window)

    def test_the_column_splitter_sets_one_width_for_every_panel(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            for distance, width in ((90, 410), (-300, 320)):
                self.drag_splitter(QtCore.QPoint(distance, 0), upright=True)
                self.assertEqual(self.frame(CONDITIONS_PANEL.key).width(), width)
                self.assertEqual(self.frame(LAYERS_PANEL.key).width(), width)
            self.close(window)


class PanelContract:
    """What each of the three panels must do; run in the order they were converted."""

    KEY = ""

    def test_it_docks_in_each_area_floats_and_returns(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            host.set_item_visible(self.KEY, True)
            self.app.processEvents()
            default = host.save_layout()
            content = self.contents[self.KEY]
            for area in ("right", "bottom", "top", "left"):
                with self.subTest(area=area):
                    below_the_others = self.scene.at(100, -5)
                    end = below_the_others if area == "left" else self.scene.edge(area)
                    self.scene.drag(self.KEY, end)
                    self.app.processEvents()
                    self.assertEqual(host.item_area(self.KEY), area)
                    self.assertEqual(host.item_mode(self.KEY), "docked")
                    self.assertTrue(content.isVisible())
                    self.assertGreaterEqual(content.width(), 300)
                    self.assertIn([self.KEY], self.stacks(area))
                    self.assertEqual(host.layout_problems(), [])
            with self.subTest(area="floating"):
                self.scene.drag(self.KEY, self.scene.at(800, 400))
                self.app.processEvents()
                self.assertEqual(host.item_mode(self.KEY), "floating")
                self.assertIsNot(content.window(), window)
                self.assertTrue(host.owns_window(content.window()))
                window.tab_widget.setCurrentIndex(TAB_INDEX_PROJECTS)
                self.app.processEvents()
                self.assertFalse(content.isVisible())
                self.assertTrue(self.toggles[self.KEY].isChecked())
                window.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
                self.app.processEvents()
                self.assertTrue(content.isVisible())
                self.scene.double_click(self.KEY)
                self.app.processEvents()
                self.assertEqual(host.item_mode(self.KEY), "docked")
            host.reset_layout()
            host.set_item_visible(self.KEY, True)
            self.assertEqual(host.save_layout(), default)
            self.close(window)

    def test_it_stacks_and_tabs_with_the_other_panels(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            self.app.processEvents()
            other = next(p.key for p in reversed(SIDEBAR_PANELS) if p.key != self.KEY)
            title = self.scene.handle(other)
            self.scene.drag(self.KEY, title.mapToGlobal(title.rect().center()))
            self.app.processEvents()
            self.assertIn([other, self.KEY], self.stacks("left"))
            self.assertTrue(self.contents[self.KEY].isVisible())
            self.assertFalse(self.contents[other].isVisible())
            host.set_current_panel(other)
            self.app.processEvents()
            self.assertTrue(self.contents[other].isVisible())
            self.toggles[self.KEY].setChecked(False)
            self.toggles[self.KEY].setChecked(True)
            self.app.processEvents()
            self.assertTrue(self.contents[self.KEY].isVisible())
            bar = self.contents[self.KEY].parentWidget().findChild(QtWidgets.QTabBar)
            tab = bar.mapToGlobal(bar.tabRect(1).center())
            send_mouse(bar, Event.MouseButtonPress, tab, LEFT, LEFT)
            end = self.scene.edge("right")
            self.scene.move(bar, tab, end)
            self.scene.release(bar, end)
            self.app.processEvents()
            self.assertEqual(self.stacks("right"), [[self.KEY]])
            below = self.contents[self.KEY].parentWidget()
            self.scene.drag(
                other, below.mapToGlobal(QtCore.QPoint(100, below.height() - 5))
            )
            self.app.processEvents()
            self.assertEqual(self.stacks("right"), [[self.KEY], [other]])
            self.assertLess(self.frame(self.KEY).bottom(), self.frame(other).top())
            self.close(window)

    def test_close_and_every_toggle_stay_in_step(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            toggle = self.toggles[self.KEY]
            content = self.contents[self.KEY]
            self.assertIn(toggle, pan_sidebar.view_menu_actions(window))
            self.assertIn(toggle, window._view_toolbar.actions())
            toggle.setChecked(True)
            self.app.processEvents()
            for prepare in (
                lambda: None,
                lambda: host.float_items([self.KEY], FLOAT_RECT),
            ):
                prepare()
                self.app.processEvents()
                self.assertTrue(content.isVisible())
                self.click(f"dockClose:{self.KEY}")
                self.assertFalse(content.isVisible())
                self.assertFalse(toggle.isChecked())
                self.assertFalse(host.is_item_visible(self.KEY))
                toggle.trigger()
                self.app.processEvents()
                self.assertTrue(content.isVisible())
                self.assertTrue(toggle.isChecked())
            host.item_menu_requested.emit(QtCore.QPoint(50, 50))
            menu = QtWidgets.QApplication.activePopupWidget()
            self.assertIn(toggle, menu.actions())
            menu.close()
            self.close(window)

    def test_the_pin_hides_it_at_the_edge_and_brings_it_back(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            host.set_item_visible(self.KEY, True)
            self.app.processEvents()
            docked = host.save_layout()
            content = self.contents[self.KEY]
            self.click(f"dockHide:{self.KEY}")
            self.assertFalse(content.isVisible())
            self.assertTrue(self.toggles[self.KEY].isChecked())
            self.click(f"dockEdge:{self.KEY}")
            self.assertTrue(content.isVisible())
            self.assertGreaterEqual(content.window().width(), 320)
            self.scene.escape()
            self.assertFalse(content.isVisible())
            self.click(f"dockEdge:{self.KEY}")
            self.click(f"dockHide:{self.KEY}")
            self.assertEqual(host.save_layout(), docked)
            self.close(window)

    def test_a_restart_returns_it_where_it_was(self):
        for name, change in (
            ("floating", lambda host: host.float_items([self.KEY], FLOAT_RECT)),
            ("hidden at the edge", lambda host: host.set_auto_hidden(self.KEY, True)),
            ("closed", lambda host: host.set_item_visible(self.KEY, False)),
        ):
            with self.subTest(name):
                self.state_path.unlink(missing_ok=True)
                with self.main_window() as window:
                    host = self.open_takeoff(window)
                    host.set_item_visible(self.KEY, True)
                    change(host)
                    self.app.processEvents()
                    layout = host.save_layout()
                    self.close(window)
                with self.main_window() as window:
                    host = self.open_takeoff(window)
                    self.assertEqual(host.save_layout(), layout)
                    self.assertEqual(
                        self.toggles[self.KEY].isChecked(), name != "closed"
                    )
                    self.close(window)


class PanPanelTests(PanelContract, SidebarPanelCase):
    KEY = PAN_PANEL.key

    def test_it_draws_and_follows_the_page_while_floating(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            window.set_active_takeoff_view("2d")
            host.float_items([self.KEY], FLOAT_RECT)
            self.app.processEvents()
            sidebar = window._pan_sidebar
            for uid, width in (("one", 612.0), ("two", 1224.0)):
                window.plan_view.load_page(
                    page=Page(uid=uid, name=uid, width_pts=width, height_pts=792.0),
                    takeoffs=[],
                    conditions={},
                    color_map={},
                    bid_ref=BidRef("bid.mdb", "1"),
                )
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(sidebar.is_interactive)
                self.assertFalse(sidebar.visible_map_rect().isEmpty())
            before = sidebar.visible_map_rect()
            host.redock_items([self.KEY])
            self.app.processEvents()
            after = sidebar.visible_map_rect()
            self.assertAlmostEqual(
                before.width() / before.height(), after.width() / after.height(), 2
            )
            self.close(window)


class LayersPanelTests(PanelContract, SidebarPanelCase):
    KEY = LAYERS_PANEL.key

    def test_the_shortcut_works_while_it_floats(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.menu_controller.update_menu_states()
            toggle = self.toggles[self.KEY]
            self.assertEqual(toggle.shortcut().toString(), "Ctrl+L")
            host.float_items([self.KEY], FLOAT_RECT)
            self.app.processEvents()
            table = window._bid_layers_sidebar.table
            table.window().activateWindow()
            table.setFocus()
            self.app.processEvents()
            QtTest.QTest.keyClick(
                table, QtCore.Qt.Key.Key_L, QtCore.Qt.KeyboardModifier.ControlModifier
            )
            self.assertFalse(toggle.isChecked())
            self.assertFalse(host.is_item_visible(self.KEY))
            self.close(window)


class ConditionsPanelTests(PanelContract, SidebarPanelCase):
    KEY = CONDITIONS_PANEL.key

    def test_the_columns_keep_their_widths_and_hidden_columns_everywhere(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            header = window._conditions_sidebar.tree.header()
            header.resizeSection(0, 77)
            header.setSectionHidden(2, True)
            before = [header.sectionSize(i) for i in range(header.count())]
            for change in (
                lambda: host.float_items([self.KEY], FLOAT_RECT),
                lambda: host.redock_items([self.KEY]),
                lambda: self.scene.drag(self.KEY, self.scene.edge("bottom")),
                lambda: host.set_auto_hidden(self.KEY, True),
                host.reset_layout,
            ):
                change()
                self.app.processEvents()
                self.assertTrue(header.isSectionHidden(2))
                self.assertEqual(header.sectionSize(0), 77)
            after = [header.sectionSize(i) for i in range(header.count())]
            self.assertEqual(after, before)
            self.close(window)

    def test_area_placement_blocks_the_lists_but_not_the_pan(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            host.float_items([self.KEY], FLOAT_RECT)
            for active in (True, False):
                window.plan_view.area_placement_in_progress.emit(active)
                self.assertEqual(window._conditions_sidebar.isEnabled(), not active)
                self.assertEqual(window._bid_layers_sidebar.isEnabled(), not active)
                self.assertTrue(window._pan_sidebar.isEnabled())
            self.close(window)

    def test_focus_in_a_floating_panel_still_belongs_to_the_main_window(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.plan_view.load_page(
                page=Page(uid="p", name="p", width_pts=612.0, height_pts=792.0),
                takeoffs=[],
                conditions={},
                color_map={},
                bid_ref=BidRef("bid.mdb", "1"),
            )
            window.activateWindow()
            window.plan_view.setFocus()
            self.app.processEvents()
            docked = window.resolve_current_area_selection_context()
            self.assertIs(docked.plan_view, window.plan_view)
            host.float_items([self.KEY], FLOAT_RECT)
            tree = window._conditions_sidebar.tree
            tree.window().activateWindow()
            tree.setFocus()
            self.app.processEvents()
            self.assertIs(self.app.focusWidget().window(), tree.window())
            self.assertEqual(window.resolve_current_area_selection_context(), docked)
            self.close(window)


class PanelNameTests(SidebarPanelCase):
    """The strip above a panel holds its buttons only; the name stays for screen
    readers, the hidden window title, shared tabs, edge buttons and the menus."""

    # Saved by the version that still drew the names.
    EARLIER_LAYOUT: ClassVar = {
        "version": 1,
        "items": {
            **{
                key: {"kind": "toolbar", "mode": "docked", "visible": True}
                for key in (
                    "annotation_toolbar",
                    "navigation_toolbar",
                    "overlay_toolbar",
                    "settings_toolbar",
                    "takeoff_tools_toolbar",
                    "tools_toolbar",
                    "view_toolbar",
                    "zoom_toolbar",
                )
            },
            "pan_panel": {"kind": "panel", "mode": "floating", "visible": True},
            "conditions_panel": {"kind": "panel", "mode": "docked", "visible": True},
            "layers_panel": {"kind": "panel", "mode": "auto_hidden", "visible": True},
        },
        "areas": {
            "top": {
                "lines": [
                    [
                        "navigation_toolbar",
                        "tools_toolbar",
                        "annotation_toolbar",
                        "zoom_toolbar",
                        "settings_toolbar",
                    ]
                ],
                "stacks": [],
                "extent": 240,
            },
            "left": {
                "lines": [],
                "stacks": [
                    {"tabs": ["pan_panel"], "current": "pan_panel", "weight": 220},
                    {
                        "tabs": ["conditions_panel"],
                        "current": "conditions_panel",
                        "weight": 100,
                    },
                    {
                        "tabs": ["layers_panel"],
                        "current": "layers_panel",
                        "weight": 221,
                    },
                ],
                "extent": 320,
            },
            "right": {
                "lines": [["takeoff_tools_toolbar", "overlay_toolbar", "view_toolbar"]],
                "stacks": [],
                "extent": 240,
            },
            "bottom": {"lines": [], "stacks": [], "extent": 240},
        },
        "floats": [
            {
                "tabs": ["pan_panel"],
                "current": "pan_panel",
                "rect": [200, 200, 360, 260],
                "screen": {"name": "", "rect": [0, 0, 800, 800], "scale": 100},
            }
        ],
    }

    def setUp(self):
        super().setUp()
        original = QtGui.QPalette(self.app.palette())
        self.addCleanup(self.app.setPalette, original)
        # The themes give the strip the color of the window around it.
        palette = QtGui.QPalette(original)
        palette.setColor(QtGui.QPalette.ColorRole.Button, QtGui.QColor("#345678"))
        self.app.setPalette(palette)

    def assert_strip_without_text(self, key, label):
        """One plain color up to the first button, which still draws its glyph."""
        strip = self.scene.handle(key)
        image = strip.grab().toImage()
        buttons = [
            button.geometry().left()
            for button in strip.findChildren(QtWidgets.QAbstractButton)
        ]
        self.assertEqual(len(buttons), 3)
        button_color = self.app.palette().color(QtGui.QPalette.ColorRole.Button).rgb()

        def colors(start, end):
            return {
                image.pixel(x, y)
                for x in range(start, end)
                for y in range(image.height())
            }

        self.assertEqual(colors(0, min(buttons)), {button_color})
        self.assertGreater(len(colors(min(buttons), image.width())), 1)
        self.assertEqual(strip.accessibleName(), label)
        self.assertEqual(strip.toolTip(), "")
        names = {panel.label for panel in SIDEBAR_PANELS}
        shown = {
            child.text()
            for kind in (QtWidgets.QLabel, QtWidgets.QAbstractButton)
            for child in strip.window().findChildren(kind)
            if child.isVisible()
            and strip.parentWidget().isAncestorOf(child)
            and child.text()
        }
        self.assertEqual(shown & names, set())

    def test_no_panel_draws_its_name_docked_floating_or_slid_out(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            self.app.processEvents()
            for panel in SIDEBAR_PANELS:
                with self.subTest(panel.key, state="docked"):
                    self.assert_strip_without_text(panel.key, panel.label)
                host.float_items([panel.key], FLOAT_RECT)
                self.app.processEvents()
                with self.subTest(panel.key, state="floating"):
                    self.assert_strip_without_text(panel.key, panel.label)
                    float_window = self.contents[panel.key].window()
                    self.assertEqual(float_window.windowTitle(), panel.label)
                    self.assertTrue(
                        float_window.windowFlags()
                        & QtCore.Qt.WindowType.FramelessWindowHint
                    )
                host.redock_items([panel.key])
                host.set_auto_hidden(panel.key, True)
                host.open_edge_panel(panel.key)
                self.app.processEvents()
                with self.subTest(panel.key, state="slid out"):
                    self.assert_strip_without_text(panel.key, panel.label)
                    edge = self.scene.find(f"dockEdge:{panel.key}")
                    self.assertEqual(edge.text(), panel.label)
                host.set_auto_hidden(panel.key, False)
                self.app.processEvents()
            self.close(window)

    def test_panels_that_share_a_space_keep_their_names_on_the_tabs(self):
        with self.main_window() as window:
            self.open_takeoff(window)
            target = self.scene.handle(CONDITIONS_PANEL.key)
            self.scene.drag(
                LAYERS_PANEL.key, target.mapToGlobal(target.rect().center())
            )
            tabs = self.scene.find(f"dockTabs:{CONDITIONS_PANEL.key}")
            self.assertEqual(
                [tabs.tabText(index) for index in range(tabs.count())],
                [CONDITIONS_PANEL.label, LAYERS_PANEL.label],
            )
            self.assert_strip_without_text(LAYERS_PANEL.key, LAYERS_PANEL.label)
            self.close(window)

    def test_a_layout_saved_with_the_names_loads_unchanged(self):
        saved = json.dumps(self.EARLIER_LAYOUT)
        self.write(
            {
                "schema_version": OLD_VERSION + 1,
                "dock_layouts": {DOCK_TAB_TAKEOFF: saved},
            }
        )
        with self.main_window() as window:
            host = self.open_takeoff(window)
            self.assertEqual(json.loads(host.save_layout()), self.EARLIER_LAYOUT)
            self.assertEqual(
                [host.item_mode(panel.key) for panel in SIDEBAR_PANELS],
                ["floating", "docked", "auto_hidden"],
            )
            self.assertEqual(
                [self.toggles[panel.key].isChecked() for panel in SIDEBAR_PANELS],
                [True, True, True],
            )
            strip = self.scene.handle(CONDITIONS_PANEL.key)
            button = strip.findChild(QtWidgets.QAbstractButton)
            self.assertEqual(strip.height(), button.height() + STRIP_PADDING)
            self.close(window)
        self.assertEqual(list(self.state_path.parent.glob("*unreadable*")), [])


class PanelWorkspaceTests(SidebarPanelCase):
    def test_floating_panels_survive_themes_bids_pages_and_tabs(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            for offset, panel in enumerate(SIDEBAR_PANELS):
                host.float_items([panel.key], FLOAT_RECT.translated(40 * offset, 0))
            self.app.processEvents()
            layout = host.save_layout()
            original = QtGui.QPalette(self.app.palette())
            self.addCleanup(self.app.setPalette, original)
            for theme in (*DARK_PALETTE_THEMES, *LIGHT_PALETTE_THEMES):
                self.app.setPalette(build_palette(theme.theme_id))
                self.app.processEvents()
            for bid, page in (("1", "a"), ("1", "b"), ("2", "a")):
                window.plan_view.load_page(
                    page=Page(uid=page, name=page, width_pts=612.0, height_pts=792.0),
                    takeoffs=[],
                    conditions={},
                    color_map={},
                    bid_ref=BidRef("bid.mdb", bid),
                )
                self.app.processEvents()
            for index in (TAB_INDEX_PROJECTS, TAB_INDEX_SUMMARY, TAB_INDEX_TAKEOFF):
                window.tab_widget.setCurrentIndex(index)
                self.app.processEvents()
                for content in self.contents.values():
                    self.assertEqual(content.isVisible(), index == TAB_INDEX_TAKEOFF)
            self.assertEqual(host.save_layout(), layout)
            self.assertEqual(host.layout_problems(), [])
            self.close(window)

    def test_reset_layout_restores_the_panels_and_their_toggles(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            default = host.save_layout()
            window.set_pan_sidebar_visible(True)
            host.float_items([CONDITIONS_PANEL.key], FLOAT_RECT)
            host.set_auto_hidden(LAYERS_PANEL.key, True)
            window.set_layers_sidebar_visible(False)
            self.drag_splitter(QtCore.QPoint(80, 0), upright=True)
            reset = next(
                action
                for menu in window.menuBar().findChildren(QtWidgets.QMenu)
                for action in menu.actions()
                if action.text() == MENU_BUILDER_ACTION_RESET_LAYOUT
            )
            reset.trigger()
            self.app.processEvents()
            self.assertEqual(host.save_layout(), default)
            self.assertEqual(
                [self.toggles[panel.key].isChecked() for panel in SIDEBAR_PANELS],
                [False, True, True],
            )
            self.close(window)

    def test_a_narrow_window_keeps_every_panel_reachable(self):
        with self.main_window() as window:
            host = self.open_takeoff(window)
            window.set_pan_sidebar_visible(True)
            window.resize(window.minimumSizeHint())
            self.app.processEvents()
            for key, content in self.contents.items():
                with self.subTest(key):
                    self.assertTrue(content.isVisible())
                    self.assertGreaterEqual(self.frame(key).width(), 320)
                    self.assertTrue(host.rect().contains(self.frame(key)))
            self.close(window)


class SidebarMigrationTests(SidebarPanelCase):
    SIZES: ClassVar = {
        "takeoff_splitter_sizes": [410, 1000],
        "left_column_pan_first_sizes": [260, 540],
        "left_splitter_sizes": [360, 176],
        "pan_sidebar_visible": True,
        "conditions_sidebar_visible": True,
        "layers_sidebar_visible": True,
    }

    def layout_before_panels(self):
        """A docking layout that only knows the toolbars, one of them floating."""
        with self.main_window() as window:
            host = self.open_takeoff(window)
            host.float_items(["overlay_toolbar"], FLOAT_RECT)
            layout = json.loads(host.save_layout())
            self.close(window)
        self.state_path.unlink()
        for area in layout["areas"].values():
            area["stacks"] = []
        panels = {panel.key for panel in SIDEBAR_PANELS}
        for key in panels:
            del layout["items"][key]
        return json.dumps(layout)

    def assert_migrated(self, window):
        self.assertEqual(self.frame(PAN_PANEL.key).width(), 410)
        heights = self.heights()
        self.assertEqual(
            (heights[PAN_PANEL.key], heights[LAYERS_PANEL.key]), (260, 176)
        )
        self.assertTrue(all(toggle.isChecked() for toggle in self.toggles.values()))

    def test_old_sizes_and_visibility_move_into_the_layout_once(self):
        for name, extra in (
            ("no docking layout", {}),
            (
                "toolbars only",
                {"dock_layouts": {DOCK_TAB_TAKEOFF: self.layout_before_panels()}},
            ),
        ):
            with self.subTest(name):
                self.write(
                    {
                        "schema_version": OLD_VERSION,
                        "takeoff_workspace": self.SIZES,
                        **extra,
                    }
                )
                with self.main_window() as window:
                    host = self.open_takeoff(window)
                    self.assert_migrated(window)
                    self.assertEqual(
                        host.item_mode("overlay_toolbar"),
                        "floating" if extra else "docked",
                    )
                    layout = host.save_layout()
                    self.close(window)
                saved = self.saved()
                self.assertEqual(saved["schema_version"], OLD_VERSION + 1)
                self.assertEqual(
                    set(self.SIZES) & set(saved["takeoff_workspace"]), set()
                )
                with self.main_window() as window:
                    host = self.open_takeoff(window)
                    self.assertEqual(host.save_layout(), layout)
                    self.close(window)
        self.assertEqual(list(self.state_path.parent.glob("*unreadable*")), [])

    def test_hidden_sidebars_stay_hidden_and_keep_their_sizes(self):
        hidden = {
            "pan_sidebar_visible": False,
            "conditions_sidebar_visible": False,
            "layers_sidebar_visible": False,
        }
        self.write(
            {
                "schema_version": OLD_VERSION,
                "takeoff_workspace": {**self.SIZES, **hidden},
            }
        )
        with self.main_window() as window:
            self.open_takeoff(window)
            self.assertEqual(self.heights(), {})
            for toggle in self.toggles.values():
                self.assertFalse(toggle.isChecked())
                toggle.setChecked(True)
            self.app.processEvents()
            self.assert_migrated(window)
            self.close(window)

    def test_damaged_old_values_use_the_defaults(self):
        for sizes in ([], [0, 900], ["a", 5], [500], [10**30, 1], "wide", None):
            with self.subTest(sizes=sizes):
                self.write(
                    {
                        "schema_version": OLD_VERSION,
                        "takeoff_workspace": {
                            "takeoff_splitter_sizes": sizes,
                            "left_column_pan_first_sizes": sizes,
                            "left_splitter_sizes": 7,
                            "pan_sidebar_visible": "yes",
                            "conditions_sidebar_visible": None,
                        },
                    }
                )
                with self.main_window() as window:
                    host = self.open_takeoff(window)
                    self.assertGreaterEqual(self.frame(LAYERS_PANEL.key).width(), 320)
                    self.assertTrue(window._view_stack.isVisible())
                    self.assertFalse(window.is_pan_sidebar_visible())
                    self.assertTrue(window.is_conditions_sidebar_visible())
                    layout = host.save_layout()
                    host.reset_layout()
                    host.restore_layout(layout)
                    self.close(window)

    def test_a_damaged_layout_still_takes_over_the_old_sizes(self):
        self.write(
            {
                "schema_version": OLD_VERSION,
                "takeoff_workspace": self.SIZES,
                "dock_layouts": {DOCK_TAB_TAKEOFF: "{"},
            }
        )
        with self.assertLogs(level="WARNING"), self.main_window() as window:
            self.open_takeoff(window)
            self.assert_migrated(window)
            self.close(window)
        self.assertEqual(len(list(self.state_path.parent.glob("*unreadable*"))), 1)

    def test_a_save_before_the_window_opens_keeps_the_old_sizes(self):
        self.write({"schema_version": OLD_VERSION, "takeoff_workspace": self.SIZES})
        with self.main_window() as window:
            pass
        with self.main_window() as window:
            model = window._workspace_state_coordinator.workspace_state_model
            state = model.state
            state.dialog_sizes = {"early": [300, 200]}
            model.update_state(state)
        with self.main_window() as window:
            self.open_takeoff(window)
            self.assert_migrated(window)
            self.close(window)


if __name__ == "__main__":
    unittest.main()
