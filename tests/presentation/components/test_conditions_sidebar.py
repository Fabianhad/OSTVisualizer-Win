import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from ost_visualizer.application.dtos.condition_summary_dtos import (
    ConditionSummaryGrouping,
)
from ost_visualizer.application.use_cases.project.condition_summary_service import (
    ConditionSummaryService,
)
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.cdn_type import CdnType
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.condition_folder import BidConditionFolder
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.pattern import SOLID
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.uom_service import CALC_COUNT, UOM_EACH
from ost_visualizer.presentation.components import (
    conditions_sidebar as conditions_sidebar_module,
)
from ost_visualizer.presentation.components.condition_summary import ConditionSummaryTab
from ost_visualizer.presentation.components.conditions_sidebar import ConditionsSidebar
from ost_visualizer.presentation.managers.icon_manager import IconId, IconManager
from ost_visualizer.presentation.managers.shortcut_manager import ShortcutManager
from ost_visualizer.presentation.texts import (
    CONDITIONS_SIDEBAR_LABEL_COPY,
    CONDITIONS_SIDEBAR_LABEL_DELETE,
    CONDITIONS_SIDEBAR_LABEL_GROUP_BY_TYPE,
    CONDITIONS_SIDEBAR_LABEL_PASTE,
    CONDITIONS_SIDEBAR_LABEL_RENAME,
    CONDITIONS_SIDEBAR_TITLE_DUPLICATE_CONDITION,
    CONDITIONS_SIDEBAR_TITLE_DUPLICATE_FOLDER,
    CONDITIONS_SIDEBAR_TOOLTIP_NEW_FOLDER,
    COVER_SHEET_DIALOG_LABEL_NEW_FOLDER,
)
from ost_visualizer.presentation.utils.compact_context_menu import (
    COMPACT_CONTEXT_MENU_MAX_VISIBLE_ROWS,
    COMPACT_CONTEXT_MENU_NEXT_TEXT,
    COMPACT_CONTEXT_MENU_PREVIOUS_TEXT,
)
from ost_visualizer.presentation.utils.condition_icon import make_condition_color_icon
from ost_visualizer.presentation.utils.persistent_header import (
    PersistentHeaderController,
)
from ost_visualizer.presentation.utils.theme import get_app_disabled_text_color
from tests.helpers.child_environment import isolated_child_environment
from tests.helpers.deletion_watch import DeletionWatch
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _flatten_tree_item(item):
    result = [item]
    for index in range(item.childCount()):
        result.extend(_flatten_tree_item(item.child(index)))
    return result


def _attach_summary_header(tab):
    controller = PersistentHeaderController(
        tab.tree,
        "condition_summary_test",
        tab.column_keys,
        make_workspace_state_model(),
        sorting=True,
        movable=True,
        default_sort_column="name",
    )
    tab.columns_about_to_change.connect(controller.begin_columns_update)
    tab.columns_changed.connect(controller.end_columns_update)
    return controller


class ConditionsSidebarConditionBehaviorTests(unittest.TestCase):
    def _make_conditions(self, count: int, prefix: str = "c"):
        return {
            f"{prefix}{index}": Condition(
                uid=f"{prefix}{index}",
                name=f"Condition {index}",
                ref_no=index,
            )
            for index in range(1, count + 1)
        }

    def _foldered_conditions(self):
        conditions = {
            "c1": Condition(uid="c1", name="Condition 1", ref_no=1, folder_uid="f1"),
            "c2": Condition(uid="c2", name="Condition 2", ref_no=2, folder_uid="f2"),
        }
        folders = {
            "f1": BidConditionFolder(uid="f1", name="Folder 1"),
            "f2": BidConditionFolder(uid="f2", name="Folder 2"),
        }
        return conditions, folders

    def _show_compact_sidebar(self, sidebar: ConditionsSidebar) -> None:
        sidebar.resize(260, 180)
        sidebar.show()
        self.app.processEvents()

    def test_condition_assignment_context_submenus_use_compact_overflow_menus(self):
        sidebar = ConditionsSidebar(None)
        try:
            sidebar._conditions = {
                "c1": Condition(
                    uid="c1",
                    layer_uid="layer-10",
                    cdn_type_uid="type-10",
                )
            }
            sidebar.set_available_layers(
                [
                    BidLayer(
                        uid=f"layer-{index}",
                        bid_uid="bid",
                        name=f"Layer {index:02d}",
                        show=True,
                        sequence=index,
                    )
                    for index in range(1, 81)
                ]
            )
            sidebar.set_available_condition_types(
                [
                    CdnType(uid=f"type-{index}", name=f"Type {index:02d}")
                    for index in range(1, 81)
                ]
            )
            menu = QtWidgets.QMenu()
            try:
                sidebar._add_condition_assignment_submenus(menu, ["c1"], True)
                submenus = [action.menu() for action in menu.actions()]
                self.assertEqual(
                    [submenu.title() for submenu in submenus],
                    ["Set Layer", "Set Type"],
                )
                for submenu in submenus:
                    with self.subTest(submenu=submenu.title()):
                        self.assertTrue(submenu.isEnabled())
                        self.assertTrue(submenu.property("ost_compact_overflow_menu"))
                        self.assertEqual(
                            submenu.property("ost_compact_overflow_max_visible_rows"),
                            COMPACT_CONTEXT_MENU_MAX_VISIBLE_ROWS,
                        )
                        self.assertEqual(
                            submenu.property("ost_compact_overflow_item_count"), 80
                        )
                        self.assertEqual(
                            len(submenu.actions()),
                            COMPACT_CONTEXT_MENU_MAX_VISIBLE_ROWS,
                        )
                        self.assertEqual(
                            submenu.actions()[-1].text(),
                            COMPACT_CONTEXT_MENU_NEXT_TEXT,
                        )
                        checked = [
                            action.data()
                            for action in submenu.actions()
                            if action.isChecked()
                        ]
                        self.assertEqual(len(checked), 1)
                        self.assertTrue(str(checked[0]).endswith("-10"))
                        submenu.show()
                        submenu.actions()[-1].defaultWidget().click()
                        self.app.processEvents()
                        submenu.close()
                        self.assertEqual(
                            submenu.actions()[0].text(),
                            COMPACT_CONTEXT_MENU_PREVIOUS_TEXT,
                        )
            finally:
                menu.deleteLater()
        finally:
            sidebar.deleteLater()

    def test_delayed_condition_assignment_overflow_rejects_rebuilt_tree(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        assigned = []
        sidebar.condition_layer_change_requested.connect(
            lambda uids, layer_uid: assigned.append((list(uids), layer_uid))
        )
        sidebar.load_conditions(self._make_conditions(1), {}, "Project")
        sidebar.set_edit_enabled(True)
        sidebar.set_available_layers(
            [
                BidLayer(
                    uid=f"layer-{index}",
                    bid_uid="bid",
                    name=f"Layer {index:02d}",
                    show=True,
                    sequence=index,
                )
                for index in range(1, 81)
            ]
        )
        menu = QtWidgets.QMenu()
        sidebar._add_layer_submenu(menu, ["c1"], True)
        submenu = menu.actions()[0].menu()
        submenu.show()
        submenu.actions()[-1].defaultWidget().click()
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Replacement", ref_no=1)},
            {},
            "Project",
        )
        self.app.processEvents()
        submenu.close()
        next(
            action
            for action in submenu.actions()
            if action.data() and str(action.data()).startswith("layer-")
        ).trigger()
        self.assertEqual(assigned, [])

    def test_condition_assignment_overflow_page_requests_assignment_for_current_tree(
        self,
    ):
        for edit_allowed in (True, False):
            with self.subTest(edit_allowed=edit_allowed):
                sidebar = ConditionsSidebar(None)
                self.addCleanup(sidebar.deleteLater)
                assigned = []
                sidebar.condition_layer_change_requested.connect(
                    lambda uids, layer_uid, *, assigned=assigned: assigned.append(
                        (list(uids), layer_uid)
                    )
                )
                sidebar.load_conditions(self._make_conditions(1), {}, "Project")
                sidebar.set_edit_enabled(edit_allowed)
                sidebar.set_available_layers(
                    [
                        BidLayer(
                            uid=f"layer-{index}",
                            bid_uid="bid",
                            name=f"Layer {index:02d}",
                            show=True,
                            sequence=index,
                        )
                        for index in range(1, 81)
                    ]
                )
                menu = QtWidgets.QMenu()
                self.addCleanup(menu.deleteLater)
                sidebar._add_layer_submenu(menu, ["c1"], True)
                submenu = menu.actions()[0].menu()
                self.assertTrue(submenu.isEnabled())
                submenu.show()
                submenu.actions()[-1].defaultWidget().click()
                self.app.processEvents()
                submenu.close()
                layer_actions = [
                    action
                    for action in submenu.actions()
                    if action.data() and str(action.data()).startswith("layer-")
                ]
                self.assertTrue(layer_actions)
                self.assertNotEqual(layer_actions[0].data(), "layer-1")
                layer_actions[0].trigger()
                self.assertEqual(
                    assigned,
                    [(["c1"], layer_actions[0].data())] if edit_allowed else [],
                )

    def test_condition_sidebar_rebuild_clears_stale_selection_cache(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Condition 1", ref_no=1)},
            {},
            "Project",
        )
        sidebar.set_delete_enabled(True)
        sidebar.set_duplicate_enabled(True)
        sidebar.highlight_conditions({"c1"})
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        self.assertTrue(sidebar._delete_btn.isEnabled())
        self.assertTrue(sidebar._duplicate_btn.isEnabled())
        sidebar.load_conditions(
            {"c2": Condition(uid="c2", name="Condition 2", ref_no=2)},
            {},
            "Project",
        )
        self.assertEqual(sidebar.get_selected_condition_uids(), [])
        self.assertIsNone(sidebar.get_active_condition_uid())
        self.assertFalse(sidebar._delete_btn.isEnabled())
        self.assertFalse(sidebar._duplicate_btn.isEnabled())

    def test_condition_sidebar_passive_reload_does_not_reapply_stale_scroll(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80, "a"), {}, "Project A")
        self.app.processEvents()
        scrollbar = sidebar.tree.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.assertGreater(scrollbar.value(), 0)
        sidebar.load_conditions(self._make_conditions(80, "b"), {}, "Project B")
        self.app.processEvents()
        self.assertEqual(scrollbar.value(), 0)
        # A different project loads fully expanded, so the zero scroll position is
        # not an artifact of collapsed branches.
        self.assertTrue(sidebar.tree.topLevelItem(0).isExpanded())
        self.assertTrue(sidebar.tree.topLevelItem(0).child(0).isExpanded())
        self.assertGreater(scrollbar.maximum(), 0)

    def test_condition_sidebar_highlight_scrolls_to_revealed_condition(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        scrollbar = sidebar.tree.verticalScrollBar()
        scrollbar.setValue(0)
        sidebar.highlight_conditions({"c80"})
        self.app.processEvents()
        self.assertGreater(scrollbar.value(), 0)
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c80"])
        item = sidebar._condition_items["c80"]
        self.assertIs(sidebar.tree.currentItem(), item)
        rect = sidebar.tree.visualItemRect(item)
        viewport_rect = sidebar.tree.viewport().rect()
        self.assertGreaterEqual(rect.top(), viewport_rect.top())
        self.assertLessEqual(rect.bottom(), viewport_rect.bottom())

    def test_condition_sidebar_explicit_highlight_expands_condition_path(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions, folders = self._foldered_conditions()
        sidebar.load_conditions(conditions, folders, "Project")
        folder = sidebar._folder_items["f1"]
        cdn_type = folder.child(0)
        folder.setExpanded(False)
        cdn_type.setExpanded(False)
        sidebar.highlight_conditions({"c1"})
        self.assertTrue(folder.isExpanded())
        self.assertTrue(cdn_type.isExpanded())
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        self.assertIs(sidebar.tree.currentItem(), sidebar._condition_items["c1"])
        self.assertTrue(sidebar._condition_items["c1"].isSelected())
        self.assertFalse(sidebar._folder_items["f2"].isSelected())

    def test_programmatic_multi_highlight_uses_focused_condition_as_active(self):
        class OrderedUidSet(set):
            def __iter__(self):
                return iter(("linear", "area"))

        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions = {
            "linear": Condition(
                uid="linear",
                name="Linear",
                ref_no=1,
                condition_type=Condition.TYPE_LINEAR,
            ),
            "area": Condition(
                uid="area",
                name="Area",
                ref_no=2,
                condition_type=Condition.TYPE_AREA,
            ),
        }
        sidebar.load_conditions(conditions, {}, "Project")
        sidebar.highlight_conditions(OrderedUidSet(("linear", "area")))
        current_data = sidebar.tree.currentItem().data(
            0, QtCore.Qt.ItemDataRole.UserRole
        )
        self.assertEqual(current_data, ("condition", "linear"))
        self.assertEqual(sidebar.get_selected_condition_uids(), ["linear", "area"])
        self.assertEqual(sidebar.get_active_condition_uid(), "linear")
        emitted = []
        sidebar.condition_selected.connect(emitted.append)
        sidebar._emit_selected_conditions()
        self.assertEqual(emitted, ["linear"])

    def test_passive_multi_highlight_preserves_active_condition_after_rebuild(self):
        class ForwardUidSet(set):
            def __iter__(self):
                return iter(("linear", "area"))

        class ReverseUidSet(set):
            def __iter__(self):
                return iter(("area", "linear"))

        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions = {
            "linear": Condition(
                uid="linear",
                name="Linear",
                ref_no=1,
                condition_type=Condition.TYPE_LINEAR,
            ),
            "area": Condition(
                uid="area",
                name="Area",
                ref_no=2,
                condition_type=Condition.TYPE_AREA,
            ),
        }
        selected = ForwardUidSet(("linear", "area"))
        sidebar.load_conditions(conditions, {}, "Project")
        sidebar.highlight_conditions(selected)
        self.assertEqual(sidebar.get_active_condition_uid(), "linear")
        # The authoritative rebuild preserves the current row. Passive state
        # projection must not replace it based on a set's iteration order.
        sidebar.load_conditions(conditions, {}, "Project")
        sidebar.highlight_conditions(ReverseUidSet(("linear", "area")), reveal=False)
        self.assertEqual(set(sidebar.get_selected_condition_uids()), {"linear", "area"})
        self.assertEqual(sidebar.get_active_condition_uid(), "linear")

    def test_condition_sidebar_passive_restore_does_not_expand_condition_path(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions, folders = self._foldered_conditions()
        sidebar.load_conditions(conditions, folders, "Project")
        folder = sidebar._folder_items["f1"]
        folder.setExpanded(False)
        sidebar._restore_context_selection(["c1"], [])
        self.assertFalse(folder.isExpanded())
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        self.assertTrue(sidebar._condition_items["c1"].isSelected())
        self.assertIsNot(sidebar.tree.currentItem(), sidebar._condition_items["c1"])

    def test_condition_sidebar_passive_reload_preserves_visible_highlight_without_scroll(
        self,
    ):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        scrollbar = sidebar.tree.verticalScrollBar()
        scrollbar.setValue(0)
        sidebar.highlight_conditions({"c1"}, reveal=False)
        self.app.processEvents()
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        self.assertTrue(sidebar._condition_items["c1"].isSelected())
        self.assertEqual(scrollbar.value(), 0)

    def test_condition_sidebar_passive_reload_preserves_hidden_selection_without_expanding(
        self,
    ):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions, folders = self._foldered_conditions()
        sidebar.load_conditions(conditions, folders, "Project")
        folder = sidebar._folder_items["f1"]
        folder.setExpanded(False)
        sidebar._restore_context_selection(["c1"], [])
        sidebar.load_conditions(dict(conditions), folders, "Project")
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])

    def test_condition_sidebar_passive_reload_preserves_scroll_for_same_project(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        scrollbar = sidebar.tree.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum() // 2)
        expected = scrollbar.value()
        self.assertGreater(expected, 0)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        self.assertEqual(scrollbar.value(), expected)

    def test_condition_sidebar_highlight_visible_condition_does_not_scroll(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        scrollbar = sidebar.tree.verticalScrollBar()
        scrollbar.setValue(0)
        sidebar.highlight_conditions({"c1"})
        self.app.processEvents()
        self.assertEqual(scrollbar.value(), 0)

    def test_condition_sidebar_reveal_above_viewport_positions_near_top(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        sidebar.tree.verticalScrollBar().setValue(
            sidebar.tree.verticalScrollBar().maximum()
        )
        sidebar.highlight_conditions({"c1"})
        self.app.processEvents()
        rect = sidebar.tree.visualItemRect(sidebar._condition_items["c1"])
        self.assertLess(rect.center().y(), sidebar.tree.viewport().rect().center().y())

    def test_condition_sidebar_reveal_below_viewport_positions_near_bottom(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        sidebar.tree.verticalScrollBar().setValue(0)
        sidebar.highlight_conditions({"c80"})
        self.app.processEvents()
        rect = sidebar.tree.visualItemRect(sidebar._condition_items["c80"])
        self.assertGreater(
            rect.center().y(), sidebar.tree.viewport().rect().center().y()
        )

    def test_condition_sidebar_reveal_positions_item_without_qt_auto_scroll(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self._show_compact_sidebar(sidebar)
        sidebar.load_conditions(self._make_conditions(80), {}, "Project")
        self.app.processEvents()
        sidebar.tree.setAutoScroll(False)
        scrollbar = sidebar.tree.verticalScrollBar()
        viewport_center = sidebar.tree.viewport().rect().center().y()
        scrollbar.setValue(scrollbar.maximum())
        sidebar.highlight_conditions({"c20"})
        self.app.processEvents()
        rect = sidebar.tree.visualItemRect(sidebar._condition_items["c20"])
        self.assertGreaterEqual(rect.top(), 0)
        self.assertLess(rect.center().y(), viewport_center)
        scrollbar.setValue(0)
        sidebar.highlight_conditions({"c60"})
        self.app.processEvents()
        rect = sidebar.tree.visualItemRect(sidebar._condition_items["c60"])
        self.assertLessEqual(rect.bottom(), sidebar.tree.viewport().rect().bottom())
        self.assertGreater(rect.center().y(), viewport_center)
        scrollbar.setValue(0)
        value = scrollbar.value()
        sidebar.highlight_conditions({"c1"})
        self.app.processEvents()
        self.assertEqual(scrollbar.value(), value)

    def test_condition_sidebar_reload_preserves_expanded_state(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions, folders = self._foldered_conditions()
        sidebar.load_conditions(conditions, folders, "Project")
        sidebar._folder_items["f1"].setExpanded(False)
        sidebar._folder_items["f2"].setExpanded(True)
        sidebar.load_conditions(dict(conditions), folders, "Project")
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        self.assertTrue(sidebar._folder_items["f2"].isExpanded())

    def test_condition_sidebar_delete_refresh_preserves_expanded_state(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions, folders = self._foldered_conditions()
        sidebar.load_conditions(conditions, folders, "Project")
        sidebar._folder_items["f1"].setExpanded(False)
        sidebar._folder_items["f2"].setExpanded(False)
        replacement_uid = sidebar.condition_selection_after_delete(["c2"])
        self.assertEqual(replacement_uid, "c1")
        remaining = {"c1": conditions["c1"]}
        sidebar.load_conditions(remaining, folders, "Project")
        sidebar.highlight_conditions({replacement_uid}, reveal=False)
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        self.assertFalse(sidebar._folder_items["f2"].isExpanded())
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])

    def test_condition_sidebar_duplicate_refresh_preserves_expanded_state(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions, folders = self._foldered_conditions()
        sidebar.load_conditions(conditions, folders, "Project")
        sidebar._folder_items["f1"].setExpanded(False)
        sidebar._folder_items["f2"].setExpanded(False)
        duplicated = dict(conditions)
        duplicated["c3"] = Condition(
            uid="c3", name="Condition 3", ref_no=3, folder_uid="f2"
        )
        sidebar.load_conditions(duplicated, folders, "Project")
        sidebar.highlight_conditions({"c3"}, reveal=False)
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        self.assertFalse(sidebar._folder_items["f2"].isExpanded())
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c3"])

    def test_condition_sidebar_delete_replacement_selects_previous_logical_condition(
        self,
    ):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions = self._make_conditions(4)
        sidebar.load_conditions(conditions, {}, "Project")
        self.assertEqual(sidebar.condition_selection_after_delete(["c3"]), "c2")

    def test_condition_sidebar_delete_replacement_uses_next_when_no_previous(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions = self._make_conditions(3)
        sidebar.load_conditions(conditions, {}, "Project")
        self.assertEqual(sidebar.condition_selection_after_delete(["c1"]), "c2")

    def test_condition_sidebar_delete_replacement_uses_previous_for_multi_delete(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions = self._make_conditions(5)
        sidebar.load_conditions(conditions, {}, "Project")
        self.assertEqual(sidebar.condition_selection_after_delete(["c3", "c4"]), "c2")

    def test_condition_sidebar_delete_replacement_clears_when_all_deleted(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions = self._make_conditions(2)
        sidebar.load_conditions(conditions, {}, "Project")
        self.assertIsNone(sidebar.condition_selection_after_delete(["c1", "c2"]))

    def test_condition_sidebar_delete_replacement_skips_deleted_neighbours(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        sidebar.load_conditions(self._make_conditions(4), {}, "Project")
        self.assertEqual(sidebar.condition_selection_after_delete(["c1", "c2"]), "c3")
        self.assertEqual(sidebar.condition_selection_after_delete(["c2", "c4"]), "c1")
        self.assertEqual(sidebar.condition_selection_after_delete(["c2", "c3"]), "c1")
        self.assertIsNone(sidebar.condition_selection_after_delete([]))
        self.assertIsNone(sidebar.condition_selection_after_delete(["missing"]))

    def test_condition_sidebar_layer_visibility_update_preserves_quantities(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        condition = Condition(uid="c1", name="Condition 1", ref_no=1)
        sidebar.load_conditions({"c1": condition}, {}, "Project")
        sidebar.update_quantities({"c1": (12.0, 0.0, 0.0)})
        item = sidebar._condition_items["c1"]
        before = [item.text(col) for col in range(2, 5)]
        self.assertEqual(before[0], "12")
        self.assertTrue(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        condition.layer_visible = False
        sidebar.apply_layer_visibility_state({"c1": condition})
        self.assertEqual([item.text(col) for col in range(2, 5)], before)
        self.assertFalse(sidebar.is_condition_placeable("c1"))
        self.assertFalse(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        self.assertEqual(item.foreground(1).color(), get_app_disabled_text_color())

    def test_condition_sidebar_layer_visibility_updates_only_matching_layer_rows(self):
        sidebar = ConditionsSidebar(None)
        condition_a = Condition(
            uid="c1", name="Condition 1", ref_no=1, layer_uid="layer-a"
        )
        condition_b = Condition(
            uid="c2", name="Condition 2", ref_no=2, layer_uid="layer-b"
        )
        try:
            sidebar.load_conditions(
                {"c1": condition_a, "c2": condition_b}, {}, "Project"
            )
            condition_a.layer_visible = False
            with patch.object(
                conditions_sidebar_module,
                "make_condition_color_icon",
                wraps=conditions_sidebar_module.make_condition_color_icon,
            ) as make_icon:
                sidebar.apply_layer_visibility_state(
                    {"c1": condition_a, "c2": condition_b},
                    layer_uid="layer-a",
                )
            self.assertEqual(make_icon.call_count, 1)
            self.assertFalse(sidebar.is_condition_placeable("c1"))
            self.assertTrue(sidebar.is_condition_placeable("c2"))
            item_a = sidebar._condition_items["c1"]
            item_b = sidebar._condition_items["c2"]
            self.assertFalse(item_a.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            self.assertEqual(
                item_a.foreground(1).color(),
                get_app_disabled_text_color(),
            )
            self.assertTrue(item_b.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        finally:
            sidebar.deleteLater()

    def test_condition_sidebar_refreshes_restore_caller_owned_tree_state(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        condition = Condition(uid="c1", name="Condition 1", ref_no=1)
        sidebar.load_conditions({"c1": condition}, {}, "Project")
        sidebar.tree.setSortingEnabled(False)
        sidebar.tree.setUpdatesEnabled(False)
        sidebar.tree.blockSignals(True)
        sidebar._block_item_changed = True
        sidebar.load_conditions({"c1": condition}, {}, "Project")
        sidebar.apply_layer_visibility_state({"c1": condition})
        sidebar.update_quantities({"c1": (12.0, 0.0, 0.0)})
        self.assertEqual(sidebar._condition_items["c1"].text(2), "12")
        self.assertFalse(sidebar.tree.isSortingEnabled())
        self.assertFalse(sidebar.tree.updatesEnabled())
        self.assertTrue(sidebar.tree.signalsBlocked())
        self.assertTrue(sidebar._block_item_changed)

    def test_condition_sidebar_rebuild_restores_tree_state_after_failure(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        condition = Condition(uid="c1", name="Condition 1", ref_no=1)
        original_state = (
            sidebar.tree.isSortingEnabled(),
            sidebar.tree.updatesEnabled(),
            sidebar.tree.signalsBlocked(),
            sidebar._block_item_changed,
        )
        with (
            patch.object(
                sidebar, "_build_folder_tree", side_effect=RuntimeError("build failed")
            ),
            self.assertRaisesRegex(RuntimeError, "build failed"),
        ):
            sidebar.load_conditions({"c1": condition}, {}, "Project")
        self.assertEqual(
            (
                sidebar.tree.isSortingEnabled(),
                sidebar.tree.updatesEnabled(),
                sidebar.tree.signalsBlocked(),
                sidebar._block_item_changed,
            ),
            original_state,
        )

    def test_condition_cut_paste_to_root_and_folder_uses_structure_permission(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        pasted = []
        sidebar.paste_requested.connect(
            lambda uids, target: pasted.append((list(uids), dict(target)))
        )
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Condition 1", ref_no=1)},
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        sidebar.set_duplicate_enabled(False)
        sidebar.set_copy_enabled(True)
        sidebar.set_edit_enabled(False)
        sidebar.set_create_folder_enabled(True)
        sidebar.highlight_conditions({"c1"})
        sidebar._cut_selected_conditions()
        root = sidebar.tree.topLevelItem(0)
        folder = sidebar._folder_items["f1"]
        self.assertTrue(sidebar._can_paste_to_item(root))
        self.assertTrue(sidebar._can_paste_context_target("root", root))
        sidebar._paste_copied_conditions(folder)
        self.assertEqual(len(pasted), 1)
        self.assertEqual(pasted[0][0], ["c1"])
        self.assertEqual(pasted[0][1]["kind"], "folder")
        self.assertEqual(pasted[0][1]["folder_uid"], "f1")
        self.assertTrue(pasted[0][1]["cut"])
        self.assertEqual(
            pasted[0][1]["clipboard_revision"], sidebar._condition_clipboard_revision
        )
        sidebar._paste_copied_conditions(root)
        self.assertEqual(pasted[1][1]["kind"], "root")
        self.assertIsNone(pasted[1][1]["folder_uid"])

    def test_condition_clipboard_paste_permission_follows_clipboard_mode(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        pasted = []
        sidebar.paste_requested.connect(
            lambda uids, target: pasted.append((list(uids), dict(target)))
        )
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Condition 1", ref_no=1)},
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        folder = sidebar._folder_items["f1"]
        sidebar.set_copy_enabled(True)
        sidebar.set_duplicate_enabled(True)
        sidebar.highlight_conditions({"c1"})
        # Cutting needs structure permission, which this user lacks.
        sidebar._cut_selected_conditions()
        self.assertEqual(sidebar._copied_condition_uids, [])
        self.assertFalse(sidebar._condition_clipboard_cut)
        sidebar._copy_selected_conditions()
        self.assertEqual(sidebar._copied_condition_uids, ["c1"])
        self.assertFalse(sidebar._condition_clipboard_cut)
        self.assertTrue(sidebar._can_paste_to_item(folder))
        sidebar._paste_copied_conditions(folder)
        self.assertEqual(len(pasted), 1)
        self.assertFalse(pasted[0][1]["cut"])
        self.assertEqual(
            pasted[0][1]["clipboard_revision"], sidebar._condition_clipboard_revision
        )
        sidebar.set_duplicate_enabled(False)
        self.assertFalse(sidebar._can_paste_to_item(folder))
        sidebar._paste_copied_conditions(folder)
        self.assertEqual(len(pasted), 1)
        sidebar.set_create_folder_enabled(True)
        sidebar._cut_selected_conditions()
        self.assertTrue(sidebar._condition_clipboard_cut)
        self.assertTrue(sidebar._can_paste_to_item(folder))
        sidebar.set_create_folder_enabled(False)
        self.assertFalse(sidebar._can_paste_to_item(folder))
        sidebar._paste_copied_conditions(folder)
        self.assertEqual(len(pasted), 1)

    def test_condition_cut_clipboard_retains_unconfirmed_and_partial_sources(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        sidebar.load_conditions(
            {
                "c1": Condition(uid="c1", name="First", ref_no=1),
                "c2": Condition(uid="c2", name="Second", ref_no=2),
            },
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        sidebar.set_copy_enabled(True)
        sidebar.set_create_folder_enabled(True)
        sidebar.highlight_conditions({"c1", "c2"})
        sidebar._cut_selected_conditions()
        sidebar._paste_copied_conditions(sidebar._folder_items["f1"])
        self.assertEqual(set(sidebar._copied_condition_uids), {"c1", "c2"})
        self.assertTrue(sidebar._condition_clipboard_cut)
        clipboard_revision = sidebar._condition_clipboard_revision
        sidebar.complete_cut_paste(["c1"], clipboard_revision)
        self.assertEqual(sidebar._copied_condition_uids, ["c2"])
        self.assertTrue(sidebar._condition_clipboard_cut)
        self.assertTrue(sidebar._can_paste_to_item(sidebar._folder_items["f1"]))
        sidebar.complete_cut_paste(["c2"], sidebar._condition_clipboard_revision)
        self.assertEqual(sidebar._copied_condition_uids, [])
        self.assertFalse(sidebar._condition_clipboard_cut)

    def test_older_condition_cut_completion_preserves_newer_cut_clipboard(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        pasted = []
        sidebar.paste_requested.connect(
            lambda uids, target: pasted.append((list(uids), dict(target)))
        )
        sidebar.load_conditions(
            {
                "c1": Condition(uid="c1", name="First", ref_no=1),
                "c2": Condition(uid="c2", name="Second", ref_no=2),
            },
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        sidebar.set_copy_enabled(True)
        sidebar.set_create_folder_enabled(True)
        sidebar.highlight_conditions({"c1"})
        sidebar._cut_selected_conditions()
        sidebar._paste_copied_conditions(sidebar._folder_items["f1"])
        clipboard_revision = pasted[0][1]["clipboard_revision"]
        sidebar.highlight_conditions({"c1"})
        sidebar._cut_selected_conditions()
        sidebar.complete_cut_paste(["c1"], clipboard_revision)
        self.assertTrue(sidebar._condition_clipboard_cut)
        self.assertEqual(sidebar._copied_condition_uids, ["c1"])

    def test_stale_condition_context_targets_are_rejected_after_tree_rebuild(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        pasted = []
        sidebar.paste_requested.connect(
            lambda uids, target: pasted.append((list(uids), dict(target)))
        )
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Original", ref_no=1)},
            {},
            "Project",
        )
        sidebar.set_edit_enabled(True)
        sidebar.set_duplicate_enabled(True)
        sidebar._copied_condition_uids = ["c1"]
        original_item = sidebar._condition_items["c1"]
        sidebar.highlight_conditions({"c1"})
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Replacement", ref_no=1)},
            {},
            "Project",
        )
        sidebar._rename_context_target(original_item)
        sidebar._paste_copied_conditions(original_item)
        self.assertEqual(pasted, [])
        self.assertNotEqual(
            sidebar.tree.state(),
            QtWidgets.QAbstractItemView.State.EditingState,
        )
        # The same operations are accepted for the rebuilt tree's live item.
        self.addCleanup(sidebar.close)
        sidebar.show()
        self.app.processEvents()
        current_item = sidebar._condition_items["c1"]
        sidebar._paste_copied_conditions(current_item)
        self.assertEqual([uids for uids, _target in pasted], [["c1"]])
        sidebar._rename_context_target(current_item)
        self.assertEqual(
            sidebar.tree.state(),
            QtWidgets.QAbstractItemView.State.EditingState,
        )

    def test_condition_clipboard_drops_sources_deleted_by_remote_rebuild(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        pasted = []
        sidebar.paste_requested.connect(
            lambda uids, target: pasted.append((list(uids), dict(target)))
        )
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Original", ref_no=1)},
            {},
            "Project",
        )
        sidebar.set_duplicate_enabled(True)
        sidebar.set_copy_enabled(True)
        sidebar.highlight_conditions({"c1"})
        sidebar._copy_selected_conditions()
        sidebar.load_conditions({}, {}, "Project")
        root = sidebar.tree.topLevelItem(0)
        self.assertFalse(sidebar._can_paste_to_item(root))
        sidebar._paste_copied_conditions(root)
        self.assertEqual(pasted, [])
        self.assertEqual(sidebar._copied_condition_uids, [])
        self.assertFalse(sidebar._condition_clipboard_cut)

    def test_condition_clipboard_pastes_only_survivors_of_remote_rebuild(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        pasted = []
        sidebar.paste_requested.connect(
            lambda uids, target: pasted.append((list(uids), dict(target)))
        )
        sidebar.load_conditions(
            {
                "c1": Condition(uid="c1", name="First", ref_no=1),
                "c2": Condition(uid="c2", name="Second", ref_no=2),
            },
            {},
            "Project",
        )
        sidebar.set_duplicate_enabled(True)
        sidebar.set_copy_enabled(True)
        sidebar.highlight_conditions({"c1", "c2"})
        sidebar._copy_selected_conditions()
        sidebar.load_conditions(
            {"c2": Condition(uid="c2", name="Second", ref_no=2)},
            {},
            "Project",
        )
        root = sidebar.tree.topLevelItem(0)
        sidebar._paste_copied_conditions(root)
        self.assertEqual(len(pasted), 1)
        self.assertEqual(pasted[0][0], ["c2"])
        self.assertEqual(pasted[0][1]["kind"], "root")
        self.assertFalse(pasted[0][1]["cut"])

    def test_condition_context_delete_keeps_original_selection_target(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        deleted = []
        sidebar.delete_requested.connect(lambda uids: deleted.append(list(uids)))
        sidebar.load_conditions(self._make_conditions(2), {}, "Project")
        sidebar.set_delete_enabled(True)
        sidebar.highlight_conditions({"c1"})
        menu = QtWidgets.QMenu()
        sidebar._add_condition_command_actions(
            menu,
            sidebar._condition_items["c1"],
            conditions_sidebar_module._TYPE_CONDITION,
            ["c1"],
            False,
            False,
        )
        sidebar.highlight_conditions({"c2"})
        next(action for action in menu.actions() if action.text() == "Delete").trigger()
        self.assertEqual(deleted, [["c1"]])

    def test_condition_context_folder_delete_keeps_original_selection_target(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        deleted_folders = []
        deleted_conditions = []
        sidebar.folder_delete_requested.connect(
            lambda uids: deleted_folders.append(list(uids))
        )
        sidebar.delete_requested.connect(
            lambda uids: deleted_conditions.append(list(uids))
        )
        sidebar.load_conditions(
            {},
            {
                "f1": BidConditionFolder(uid="f1", name="First"),
                "f2": BidConditionFolder(uid="f2", name="Second"),
            },
            "Project",
        )
        sidebar.set_create_folder_enabled(True)
        sidebar.tree.clearSelection()
        sidebar._folder_items["f1"].setSelected(True)
        menu = QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        sidebar._add_condition_command_actions(
            menu,
            sidebar._folder_items["f1"],
            conditions_sidebar_module._TYPE_FOLDER,
            [],
            False,
            False,
        )
        sidebar.tree.clearSelection()
        sidebar._folder_items["f2"].setSelected(True)
        delete_action = next(
            action for action in menu.actions() if action.text() == "Delete"
        )
        self.assertTrue(delete_action.isEnabled())
        delete_action.trigger()
        self.assertEqual(deleted_folders, [["f1"]])
        self.assertEqual(deleted_conditions, [])

    def test_condition_context_new_keeps_right_clicked_folder_target(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        created = []
        sidebar.create_requested.connect(created.append)
        sidebar.load_conditions(
            {},
            {
                "f1": BidConditionFolder(uid="f1", name="First"),
                "f2": BidConditionFolder(uid="f2", name="Second"),
            },
            "Project",
        )
        sidebar.set_create_enabled(True)
        first = sidebar._folder_items["f1"]
        second = sidebar._folder_items["f2"]
        sidebar.tree.setCurrentItem(first)
        first.setSelected(True)
        menu = QtWidgets.QMenu(sidebar)
        sidebar._add_new_submenu(menu, first)
        sidebar.tree.setCurrentItem(second)
        second.setSelected(True)
        new_menu = menu.actions()[0].menu()
        next(
            action for action in new_menu.actions() if action.text() == "Condition"
        ).trigger()
        self.assertEqual(created, ["f1"])

    def test_condition_context_new_folder_uses_clicked_target_and_root_is_top_level(
        self,
    ):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        created_folders = []
        created_conditions = []
        sidebar.create_folder_requested.connect(created_folders.append)
        sidebar.create_requested.connect(created_conditions.append)
        sidebar.load_conditions(
            {},
            {
                "f1": BidConditionFolder(uid="f1", name="First"),
                "f2": BidConditionFolder(uid="f2", name="Second"),
            },
            "Project",
        )
        sidebar.set_create_enabled(True)
        sidebar.set_create_folder_enabled(True)
        first = sidebar._folder_items["f1"]
        root = sidebar.tree.topLevelItem(0)
        sidebar.tree.setCurrentItem(first)
        for target in (first, root):
            menu = QtWidgets.QMenu(sidebar)
            sidebar._add_new_submenu(menu, target)
            sidebar.tree.setCurrentItem(sidebar._folder_items["f2"])
            new_menu = menu.actions()[0].menu()
            actions = {action.text(): action for action in new_menu.actions()}
            self.assertTrue(actions["Folder"].isEnabled())
            actions["Folder"].trigger()
            actions["Condition"].trigger()
        # Menus were built for a different current item than the one used at
        # trigger time; the clicked target decides the parent folder.
        self.assertEqual(created_folders, ["f1", ""])
        self.assertEqual(created_conditions, ["f1", ""])

    def test_condition_context_new_actions_are_disabled_without_permission(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        created = []
        sidebar.create_requested.connect(created.append)
        sidebar.create_folder_requested.connect(created.append)
        sidebar.load_conditions(
            {}, {"f1": BidConditionFolder(uid="f1", name="First")}, "Project"
        )
        first = sidebar._folder_items["f1"]
        sidebar.tree.setCurrentItem(first)
        menu = QtWidgets.QMenu(sidebar)
        sidebar._add_new_submenu(menu, first)
        new_menu = menu.actions()[0].menu()
        for action in new_menu.actions():
            self.assertFalse(action.isEnabled(), action.text())
            action.trigger()
        sidebar._request_create_in_context(first, folder=False)
        sidebar._request_create_in_context(first, folder=True)
        self.assertEqual(created, [])

    def test_condition_tree_rebuild_cancels_active_drag_identity(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_conditions(self._make_conditions(1), {}, "Project")
        sidebar.tree._drag_uid = "c1"
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Replacement", ref_no=1)},
            {},
            "Project",
        )
        self.assertIsNone(sidebar.tree._drag_uid)

    def test_condition_drop_after_model_rebuild_is_ignored_without_mutation(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        moved = []
        sidebar.condition_folder_move_requested.connect(
            lambda condition_uid, folder_uid: moved.append((condition_uid, folder_uid))
        )
        sidebar.load_conditions(self._make_conditions(1), {}, "Project")
        sidebar.set_create_folder_enabled(True)
        sidebar.tree._drag_uid = "c1"
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Replacement", ref_no=1)},
            {},
            "Project",
        )
        target = sidebar.tree.topLevelItem(0)
        sidebar.tree.itemAt = lambda _position: target
        accepted = []
        ignored = []

        def position():
            return QtCore.QPointF()

        event = SimpleNamespace(
            position=position,
            acceptProposedAction=lambda: accepted.append(True),
            ignore=lambda: ignored.append(True),
        )
        sidebar.tree.dropEvent(event)
        self.assertEqual(accepted, [])
        self.assertEqual(ignored, [True])
        self.assertEqual(moved, [])

    def test_condition_drop_requests_move_only_for_valid_targets_and_permission(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        moved = []
        sidebar.condition_folder_move_requested.connect(
            lambda condition_uid, folder_uid: moved.append((condition_uid, folder_uid))
        )
        sidebar.load_conditions(
            self._make_conditions(1),
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        root = sidebar.tree.topLevelItem(0)
        folder = sidebar._folder_items["f1"]
        condition_item = sidebar._condition_items["c1"]

        def drop_on(target):
            accepted = []
            ignored = []
            sidebar.tree.itemAt = lambda _position: target

            def position():
                return QtCore.QPointF()

            event = SimpleNamespace(
                position=position,
                acceptProposedAction=lambda: accepted.append(True),
                ignore=lambda: ignored.append(True),
            )
            sidebar.tree.dropEvent(event)
            return accepted, ignored

        sidebar.tree._drag_uid = "c1"
        self.assertEqual(drop_on(folder), ([], [True]))
        self.assertEqual(moved, [])
        sidebar.set_create_folder_enabled(True)
        self.assertEqual(drop_on(condition_item), ([], [True]))
        self.assertEqual(drop_on(None), ([], [True]))
        self.assertEqual(moved, [])
        self.assertEqual(drop_on(folder), ([True], []))
        self.assertEqual(moved, [("c1", "f1")])
        self.assertEqual(drop_on(root), ([True], []))
        self.assertEqual(moved, [("c1", "f1"), ("c1", "")])
        sidebar.tree.cancel_drag()
        self.assertEqual(drop_on(folder), ([], [True]))
        self.assertEqual(len(moved), 2)

    def test_condition_tree_rebuild_continues_the_active_folder_editor(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_conditions(
            {}, {"f1": BidConditionFolder(uid="f1", name="Original")}, "Project"
        )
        sidebar.set_create_folder_enabled(True)
        sidebar.start_folder_edit("f1")
        self.assertIsNotNone(sidebar._editing_folder)
        self.assertTrue(sidebar._folder_editor_connected)
        sidebar.load_conditions(
            {}, {"f1": BidConditionFolder(uid="f1", name="Replacement")}, "Project"
        )
        item = sidebar._folder_items["f1"]
        self.assertEqual(sidebar._editing_folder, (item, "f1", "Replacement"))
        self.assertTrue(sidebar._folder_editor_connected)
        sidebar._on_folder_editor_closed()
        self.assertIsNone(sidebar._editing_folder)
        self.assertFalse(sidebar._folder_editor_connected)
        self.assertEqual(sidebar._folder_items["f1"].text(0), "Replacement")

    def test_condition_folder_rename_reverts_when_structure_access_is_revoked(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        renamed = []
        sidebar.folder_renamed.connect(lambda uid, name: renamed.append((uid, name)))
        sidebar.load_conditions(
            {}, {"f1": BidConditionFolder(uid="f1", name="Original")}, "Project"
        )
        sidebar.set_create_folder_enabled(True)
        sidebar.start_folder_edit("f1")
        item = sidebar._folder_items["f1"]
        item.setText(0, "Unauthorized rename")
        sidebar.set_create_folder_enabled(False)
        sidebar._on_folder_editor_closed()
        self.assertEqual(renamed, [])
        self.assertEqual(item.text(0), "Original")

    def test_a_name_typed_when_the_list_closes_or_is_emptied_is_reported_lost(self):
        def load(sidebar):
            sidebar.load_conditions(
                {"c1": Condition(uid="c1", name="Old", ref_no=1)},
                {"f1": BidConditionFolder(uid="f1", name="Old")},
                "Project",
            )

        def close(sidebar, editor):
            sidebar.set_edit_enabled(False)
            sidebar.set_create_folder_enabled(False)
            delegate = sidebar.tree.itemDelegate()
            delegate.commitData.emit(editor)
            delegate.closeEditor.emit(editor)

        def empty(sidebar, _editor):
            sidebar.clear()
            load(sidebar)

        for kind, column in (("condition", 1), ("folder", 0)):
            for name, end in (("close", close), ("empty", empty)):
                for typed, lost in (("New", 1), ("Old", 0), ("  ", 0)):
                    with self.subTest(kind, end=name, typed=typed):
                        sidebar = ConditionsSidebar(None)
                        self.addCleanup(delete, sidebar)
                        reported, renamed = [], []
                        signal = {
                            "close": sidebar.typed_name_lost,
                            "empty": sidebar.typed_name_dropped,
                        }[name]
                        signal.connect(lambda r=reported: r.append(1))
                        for signal in (
                            sidebar.condition_renamed,
                            sidebar.folder_renamed,
                        ):
                            signal.connect(lambda *_args, r=renamed: r.append(1))
                        load(sidebar)
                        sidebar.set_edit_enabled(True)
                        sidebar.set_create_folder_enabled(True)
                        items = {
                            "condition": sidebar._condition_items["c1"],
                            "folder": sidebar._folder_items["f1"],
                        }
                        sidebar.tree.setCurrentItem(items[kind])
                        sidebar._sync_button_states()
                        if kind == "folder":
                            sidebar.start_folder_edit("f1")
                        else:
                            sidebar._on_item_double_clicked(items[kind], column)
                        editor = sidebar.tree.itemWidget(items[kind], column)
                        editor.setText(typed)
                        end(sidebar, editor)
                        self.assertEqual((len(reported), renamed), (lost, []))
                        self.assertEqual(sidebar._condition_items["c1"].text(1), "Old")
                        self.assertEqual(sidebar._folder_items["f1"].text(0), "Old")

    def test_pending_condition_folder_edit_does_not_open_after_access_loss(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_conditions(
            {}, {"f1": BidConditionFolder(uid="f1", name="Original")}, "Project"
        )
        sidebar.start_folder_edit("f1")
        self.assertIsNone(sidebar._editing_folder)

    def test_pending_condition_folder_edit_is_rejected_when_access_is_lost_before_rebuild(
        self,
    ):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        sidebar.set_create_folder_enabled(True)
        sidebar.show()
        self.app.processEvents()
        sidebar.load_conditions({}, {}, "Project")
        sidebar.set_pending_folder_edit("f1")
        sidebar.set_create_folder_enabled(False)
        with patch.object(
            sidebar.tree, "editItem", wraps=sidebar.tree.editItem
        ) as edit:
            sidebar.load_conditions(
                {}, {"f1": BidConditionFolder(uid="f1", name="Original")}, "Project"
            )
            self.assertEqual(edit.call_count, 0)
        self.assertIsNone(sidebar._editing_folder)
        self.assertIsNone(sidebar._pending_folder_edit_uid)
        # With access retained the same pending request opens the editor.
        sidebar.set_create_folder_enabled(True)
        sidebar.load_conditions({}, {}, "Project")
        sidebar.set_pending_folder_edit("f1")
        sidebar.load_conditions(
            {}, {"f1": BidConditionFolder(uid="f1", name="Original")}, "Project"
        )
        self.assertIsNotNone(sidebar._editing_folder)
        self.assertEqual(sidebar._editing_folder[1], "f1")

    def test_condition_folder_rename_emits_trimmed_name_and_keeps_label_authoritative(
        self,
    ):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        renamed = []
        sidebar.folder_renamed.connect(lambda uid, name: renamed.append((uid, name)))
        sidebar.load_conditions(
            {},
            {
                "f1": BidConditionFolder(uid="f1", name="Original"),
                "f2": BidConditionFolder(uid="f2", name="Other"),
            },
            "Project",
        )
        sidebar.set_create_folder_enabled(True)
        item = sidebar._folder_items["f1"]
        with patch.object(conditions_sidebar_module, "show_warning") as warning:
            for typed, expected_label in (
                ("  Renamed  ", "Original"),
                ("   ", "Original"),
                ("Original", "Original"),
                ("other", "Original"),
            ):
                sidebar.start_folder_edit("f1")
                item.setText(0, typed)
                sidebar._on_folder_editor_closed()
                self.assertEqual(item.text(0), expected_label, typed)
                self.assertIsNone(sidebar._editing_folder)
        self.assertEqual(renamed, [("f1", "Renamed")])
        self.assertEqual(warning.call_count, 1)
        self.assertEqual(
            warning.call_args.args[1], CONDITIONS_SIDEBAR_TITLE_DUPLICATE_FOLDER
        )

    def test_condition_folder_delete_uses_structure_not_condition_delete(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        deleted = []
        sidebar.folder_delete_requested.connect(lambda uids: deleted.append(list(uids)))
        sidebar.load_conditions(
            {},
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        sidebar.set_delete_enabled(False)
        sidebar.set_create_folder_enabled(True)
        folder = sidebar._folder_items["f1"]
        sidebar.tree.setCurrentItem(folder)
        folder.setSelected(True)
        sidebar._sync_button_states()
        self.assertTrue(sidebar._delete_btn.isEnabled())
        sidebar._delete_btn.click()
        self.assertEqual(deleted, [["f1"]])
        sidebar.set_create_folder_enabled(False)
        sidebar.set_delete_enabled(True)
        sidebar._request_folder_delete()
        self.assertEqual(deleted, [["f1"]])

    def test_condition_folder_nodes_use_folder_icon(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_conditions(
            {},
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        folder = sidebar._folder_items["f1"]
        self.assertFalse(folder.icon(0).isNull())
        self.assertEqual(
            folder.icon(0).cacheKey(),
            IconManager.icon(IconId.FOLDER).cacheKey(),
        )

    def test_condition_sidebar_cdn_type_group_rows_are_bold(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.load_conditions(
            {
                "c1": Condition(
                    uid="c1",
                    name="Condition 1",
                    ref_no=1,
                    cdn_type_uid="type-1",
                    cdn_type_name="Type 1",
                )
            },
            {},
            "Project",
        )
        root = sidebar.tree.topLevelItem(0)
        cdn_type_item = root.child(0)
        condition_item = cdn_type_item.child(0)
        self.assertEqual(cdn_type_item.text(0), "Type 1")
        self.assertTrue(cdn_type_item.font(0).bold())
        self.assertFalse(condition_item.font(0).bold())
        self.assertEqual(
            cdn_type_item.data(0, QtCore.Qt.ItemDataRole.UserRole)[1], "type-1"
        )
        self.assertEqual(condition_item.text(1), "Condition 1")
        self.assertTrue(root.font(0).bold())

    def test_condition_sidebar_groups_unassigned_conditions_before_named_types(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        conditions = {
            "c1": Condition(
                uid="c1",
                name="Typed",
                ref_no=1,
                cdn_type_uid="type-1",
                cdn_type_name="Type B",
            ),
            "c2": Condition(uid="c2", name="Untyped", ref_no=2),
        }
        sidebar.load_conditions(conditions, {}, "Project")
        root = sidebar.tree.topLevelItem(0)
        groups = [root.child(index) for index in range(root.childCount())]
        self.assertEqual(
            [(group.text(0), group.child(0).text(1)) for group in groups],
            [("(unassigned)", "Untyped"), ("Type B", "Typed")],
        )
        self.assertEqual(
            groups[0].data(0, QtCore.Qt.ItemDataRole.UserRole), ("cdn_type", "")
        )

    def test_group_by_type_toggle_rebuilds_tree_restores_selection_and_notifies(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        notifications = []
        sidebar.group_by_type_changed.connect(notifications.append)
        sidebar.load_conditions(
            {
                "c1": Condition(
                    uid="c1",
                    name="Typed",
                    ref_no=1,
                    cdn_type_uid="type-1",
                    cdn_type_name="Type 1",
                )
            },
            {},
            "Project",
        )
        sidebar.highlight_conditions({"c1"})
        root = sidebar.tree.topLevelItem(0)
        self.assertTrue(sidebar.is_group_by_type_enabled())
        self.assertEqual(root.child(0).text(0), "Type 1")
        sidebar.set_group_by_type(False)
        root = sidebar.tree.topLevelItem(0)
        self.assertFalse(sidebar.is_group_by_type_enabled())
        self.assertEqual(root.childCount(), 1)
        self.assertEqual(root.child(0).text(1), "Typed")
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        self.assertEqual(notifications, [False])
        sidebar.set_group_by_type(False)
        self.assertEqual(notifications, [False])
        sidebar.set_group_by_type(True, notify=False)
        self.assertEqual(sidebar.tree.topLevelItem(0).child(0).text(0), "Type 1")
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        self.assertEqual(notifications, [False])

    @classmethod
    def setUpClass(cls):
        cls.app = _app()
        cls._quit_on_last_window_closed = cls.app.quitOnLastWindowClosed()
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.setQuitOnLastWindowClosed(cls._quit_on_last_window_closed)

    def tearDown(self):
        self.app.processEvents()

    @staticmethod
    def _ctrl_key_click(widget, key):
        QTest.keyClick(widget, key, Qt.KeyboardModifier.ControlModifier)
        QTest.keyRelease(widget, Qt.Key.Key_Control)

    def _make_sidebar_with_selected_condition(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        deleted = []
        sidebar.delete_requested.connect(lambda uids: deleted.append(list(uids)))
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Condition 1", ref_no=1)},
            {},
            "Project",
        )
        sidebar.set_delete_enabled(True)
        sidebar.highlight_conditions({"c1"})
        return sidebar, deleted

    def test_resolve_paste_target_maps_each_tree_item_kind(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        sidebar.load_conditions(
            {
                "c1": Condition(
                    uid="c1",
                    name="Typed",
                    ref_no=1,
                    folder_uid="f1",
                    cdn_type_uid="type-1",
                    cdn_type_name="Type 1",
                ),
            },
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        root = sidebar.tree.topLevelItem(0)
        folder = sidebar._folder_items["f1"]
        cdn_type = folder.child(0)
        condition = sidebar._condition_items["c1"]
        self.assertIsNone(sidebar._resolve_paste_target(None))
        self.assertIsNone(
            sidebar._resolve_paste_target(QtWidgets.QTreeWidgetItem(["plain"]))
        )
        self.assertEqual(
            sidebar._resolve_paste_target(root),
            {"kind": "root", "folder_uid": None, "cdn_type_uid": None},
        )
        self.assertEqual(
            sidebar._resolve_paste_target(folder),
            {"kind": "folder", "folder_uid": "f1", "cdn_type_uid": None},
        )
        self.assertEqual(
            sidebar._resolve_paste_target(cdn_type),
            {"kind": "cdn_type", "folder_uid": "f1", "cdn_type_uid": "type-1"},
        )
        self.assertEqual(
            sidebar._resolve_paste_target(condition),
            {"kind": "cdn_type", "folder_uid": "f1", "cdn_type_uid": "type-1"},
        )
        sidebar.set_group_by_type(False)
        self.assertEqual(
            sidebar._resolve_paste_target(sidebar._condition_items["c1"]),
            {"kind": "folder", "folder_uid": "f1", "cdn_type_uid": None},
        )
        orphan = QtWidgets.QTreeWidgetItem(["orphan"])
        orphan.setData(0, QtCore.Qt.ItemDataRole.UserRole, ("condition", "c9"))
        self.assertIsNone(sidebar._resolve_paste_target(orphan))
        unlabeled_parent = QtWidgets.QTreeWidgetItem(["parent"])
        unlabeled_parent.addChild(orphan)
        self.assertIsNone(sidebar._resolve_paste_target(orphan))
        unknown = QtWidgets.QTreeWidgetItem(["unknown"])
        unknown.setData(0, QtCore.Qt.ItemDataRole.UserRole, ("other", "x"))
        self.assertIsNone(sidebar._resolve_paste_target(unknown))

    def test_pending_condition_selection_is_applied_by_next_rebuild(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Condition 1", ref_no=1)},
            {},
            "Project",
        )
        sidebar.highlight_conditions({"c1"})
        sidebar.set_pending_condition_selection("c2")
        self.assertEqual(sidebar._pending_condition_select_uid, "c2")
        sidebar.load_conditions(
            {
                "c1": Condition(uid="c1", name="Condition 1", ref_no=1),
                "c2": Condition(uid="c2", name="Condition 2", ref_no=2),
            },
            {},
            "Project",
        )
        self.assertIsNone(sidebar._pending_condition_select_uid)
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])

    def test_delete_key_invokes_condition_delete_for_tree_selection(self):
        sidebar, deleted = self._make_sidebar_with_selected_condition()
        sidebar.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        QTest.keyClick(sidebar.tree, Qt.Key.Key_Delete)
        self.app.processEvents()
        self.assertEqual(deleted, [["c1"]])
        sidebar.close()

    def test_delete_key_respects_condition_and_folder_permissions(self):
        sidebar, deleted = self._make_sidebar_with_selected_condition()
        self.addCleanup(sidebar.close)
        deleted_folders = []
        sidebar.folder_delete_requested.connect(
            lambda uids: deleted_folders.append(list(uids))
        )
        sidebar.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        sidebar.set_delete_enabled(False)
        QTest.keyClick(sidebar.tree, Qt.Key.Key_Delete)
        self.app.processEvents()
        self.assertEqual(deleted, [])
        self.assertEqual(deleted_folders, [])
        sidebar.load_conditions(
            {}, {"f1": BidConditionFolder(uid="f1", name="Folder")}, "Project"
        )
        sidebar.tree.clearSelection()
        sidebar._folder_items["f1"].setSelected(True)
        sidebar.tree.setCurrentItem(sidebar._folder_items["f1"])
        QTest.keyClick(sidebar.tree, Qt.Key.Key_Delete)
        self.app.processEvents()
        self.assertEqual(deleted_folders, [])
        sidebar.set_create_folder_enabled(True)
        QTest.keyClick(sidebar.tree, Qt.Key.Key_Delete)
        self.app.processEvents()
        self.assertEqual(deleted_folders, [["f1"]])
        self.assertEqual(deleted, [])

    def test_condition_delete_shortcut_wins_over_enabled_window_action(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(self.app.processEvents)
        self.addCleanup(window.close)
        sidebar = ConditionsSidebar(window)
        window.setCentralWidget(sidebar)
        deleted = []
        plan_delete_calls = []
        sidebar.delete_requested.connect(lambda uids: deleted.append(list(uids)))
        sidebar.load_conditions(self._make_conditions(1), {}, "Project")
        sidebar.set_delete_enabled(True)
        sidebar.highlight_conditions({"c1"})
        shared_delete = QtGui.QAction("Delete", window)
        ShortcutManager.apply_to_action(shared_delete, "delete")
        shared_delete.triggered.connect(lambda: plan_delete_calls.append(True))
        window.addAction(shared_delete)
        window.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        QTest.keyClick(sidebar.tree, Qt.Key.Key_Delete)
        self.app.processEvents()
        self.assertEqual(deleted, [["c1"]])
        self.assertEqual(plan_delete_calls, [])

    def test_condition_duplicate_shortcut_wins_over_enabled_window_action(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(self.app.processEvents)
        self.addCleanup(window.close)
        sidebar = ConditionsSidebar(window)
        window.setCentralWidget(sidebar)
        duplicated = []
        plan_duplicate_calls = []
        sidebar.duplicate_requested.connect(lambda uids: duplicated.append(list(uids)))
        sidebar.load_conditions(self._make_conditions(1), {}, "Project")
        sidebar.set_duplicate_enabled(True)
        sidebar.highlight_conditions({"c1"})
        shared_duplicate = QtGui.QAction("Duplicate", window)
        ShortcutManager.apply_to_action(shared_duplicate, "duplicate")
        shared_duplicate.triggered.connect(lambda: plan_duplicate_calls.append(True))
        window.addAction(shared_duplicate)
        window.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        QTest.keyClick(
            sidebar.tree,
            Qt.Key.Key_D,
            Qt.KeyboardModifier.ControlModifier,
        )
        QTest.keyRelease(sidebar.tree, Qt.Key.Key_Control)
        self.app.processEvents()
        self.assertEqual(duplicated, [["c1"]])
        self.assertEqual(plan_duplicate_calls, [])

    def test_condition_cut_shortcut_owns_condition_clipboard(self):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        self.addCleanup(self.app.processEvents)
        self.addCleanup(sidebar.close)
        sidebar.set_create_folder_enabled(True)
        sidebar.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        QTest.keyClick(
            sidebar.tree,
            Qt.Key.Key_X,
            Qt.KeyboardModifier.ControlModifier,
        )
        QTest.keyRelease(sidebar.tree, Qt.Key.Key_Control)
        self.app.processEvents()
        self.assertEqual(sidebar._copied_condition_uids, ["c1"])
        self.assertTrue(sidebar._condition_clipboard_cut)

    def test_condition_copy_and_paste_shortcuts_own_condition_clipboard(self):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        self.addCleanup(self.app.processEvents)
        self.addCleanup(sidebar.close)
        pasted = []
        sidebar.paste_requested.connect(
            lambda uids, target: pasted.append((list(uids), dict(target)))
        )
        sidebar.set_copy_enabled(True)
        sidebar.set_duplicate_enabled(True)
        sidebar.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self._ctrl_key_click(sidebar.tree, Qt.Key.Key_V)
        self.assertEqual(pasted, [])
        self._ctrl_key_click(sidebar.tree, Qt.Key.Key_C)
        self.assertEqual(sidebar._copied_condition_uids, ["c1"])
        self.assertFalse(sidebar._condition_clipboard_cut)
        self._ctrl_key_click(sidebar.tree, Qt.Key.Key_V)
        self.assertEqual(len(pasted), 1)
        self.assertEqual(pasted[0][0], ["c1"])
        self.assertEqual(pasted[0][1]["kind"], "cdn_type")
        self.assertFalse(pasted[0][1]["cut"])

    def test_cut_shortcut_without_structure_permission_leaves_clipboard_untouched(
        self,
    ):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        self.addCleanup(sidebar.close)
        sidebar.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self._ctrl_key_click(sidebar.tree, Qt.Key.Key_X)
        self.assertEqual(sidebar._copied_condition_uids, [])
        self.assertFalse(sidebar._condition_clipboard_cut)

    def test_delete_shortcut_override_is_claimed_by_tree_unless_text_input_has_focus(
        self,
    ):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        self.addCleanup(sidebar.close)
        text_input = QtWidgets.QLineEdit(sidebar)
        sidebar.show()
        text_input.show()
        sidebar.tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()

        def delete_override_accepted():
            event = QtGui.QKeyEvent(
                QtCore.QEvent.Type.ShortcutOverride,
                Qt.Key.Key_Delete,
                Qt.KeyboardModifier.NoModifier,
            )
            event.ignore()
            QtWidgets.QApplication.sendEvent(sidebar.tree, event)
            return event.isAccepted()

        self.assertTrue(delete_override_accepted())
        text_input.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self.assertIs(QtWidgets.QApplication.focusWidget(), text_input)
        self.assertFalse(delete_override_accepted())

    def test_delete_key_is_ignored_while_text_input_has_focus(self):
        sidebar, deleted = self._make_sidebar_with_selected_condition()
        text_input = QtWidgets.QLineEdit(sidebar.tree)
        text_input.setText("typing")
        text_input.show()
        sidebar.show()
        text_input.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        QTest.keyClick(text_input, Qt.Key.Key_Delete)
        self.app.processEvents()
        self.assertEqual(deleted, [])
        sidebar.close()

    def test_double_click_non_name_condition_cell_requests_edit_dialog(self):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        edits = []
        sidebar.edit_requested.connect(lambda uids: edits.append(list(uids)))
        sidebar.set_edit_enabled(True)
        sidebar._on_item_double_clicked(sidebar._condition_items["c1"], 0)
        self.assertEqual(edits, [["c1"]])
        sidebar.close()

    def test_double_click_edit_dialog_follows_properties_permission_and_placeability(
        self,
    ):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        self.addCleanup(sidebar.close)
        edits = []
        sidebar.edit_requested.connect(lambda uids: edits.append(list(uids)))
        item = sidebar._condition_items["c1"]
        sidebar._on_item_double_clicked(item, 0)
        self.assertEqual(edits, [])
        sidebar.set_edit_enabled(False, read_only_enabled=True)
        sidebar._on_item_double_clicked(item, 0)
        self.assertEqual(edits, [["c1"]])
        edits.clear()
        sidebar.set_edit_enabled(True)
        folder_conditions = {
            "c1": Condition(uid="c1", name="Condition 1", ref_no=1, layer_visible=False)
        }
        sidebar.load_conditions(folder_conditions, {}, "Project")
        sidebar._on_item_double_clicked(sidebar._condition_items["c1"], 0)
        self.assertEqual(edits, [])
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Condition 1", ref_no=1)},
            {"f1": BidConditionFolder(uid="f1", name="Folder")},
            "Project",
        )
        sidebar._on_item_double_clicked(sidebar._folder_items["f1"], 0)
        sidebar._on_item_double_clicked(sidebar.tree.topLevelItem(0), 0)
        self.assertEqual(edits, [])

    def test_double_click_name_condition_cell_keeps_inline_rename_behavior(self):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        edits = []
        sidebar.edit_requested.connect(lambda uids: edits.append(list(uids)))
        sidebar.set_edit_enabled(True)
        item = sidebar._condition_items["c1"]
        with patch.object(sidebar.tree, "editItem") as edit_item:
            sidebar._on_item_double_clicked(item, 1)
            edit_item.assert_called_once_with(item, 1)
            edit_item.reset_mock()
            sidebar.set_edit_enabled(False, read_only_enabled=True)
            sidebar._on_item_double_clicked(item, 1)
            edit_item.assert_not_called()
        self.assertEqual(edits, [])
        sidebar.close()

    def test_inline_condition_rename_reverts_when_edit_access_is_revoked(self):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        renamed = []
        sidebar.condition_renamed.connect(lambda uid, name: renamed.append((uid, name)))
        sidebar.set_edit_enabled(True)
        item = sidebar._condition_items["c1"]
        sidebar.set_edit_enabled(False)
        item.setText(1, "Unauthorized rename")
        self.assertEqual(renamed, [])
        self.assertEqual(item.text(1), "Condition 1")
        sidebar.close()

    def test_inline_condition_rename_requests_trimmed_name_and_keeps_label_authoritative(
        self,
    ):
        sidebar, _deleted = self._make_sidebar_with_selected_condition()
        self.addCleanup(sidebar.close)
        sidebar.load_conditions(
            {
                "c1": Condition(uid="c1", name="Condition 1", ref_no=1),
                "c2": Condition(uid="c2", name="Condition 2", ref_no=2),
            },
            {},
            "Project",
        )
        renamed = []
        sidebar.condition_renamed.connect(lambda uid, name: renamed.append((uid, name)))
        sidebar.set_edit_enabled(True)
        item = sidebar._condition_items["c1"]
        with patch.object(conditions_sidebar_module, "show_warning") as warning:
            item.setText(1, "  Renamed  ")
            self.assertEqual(renamed, [("c1", "Renamed")])
            self.assertEqual(item.text(1), "Condition 1")
            self.assertEqual(
                item.data(1, conditions_sidebar_module._SORT_ROLE), "Condition 1"
            )
            warning.assert_not_called()
            item.setText(1, "   ")
            self.assertEqual(item.text(1), "Condition 1")
            item.setText(1, "Condition 1")
            self.assertEqual(renamed, [("c1", "Renamed")])
            item.setText(1, " condition 2 ")
            self.assertEqual(renamed, [("c1", "Renamed")])
            self.assertEqual(item.text(1), "Condition 1")
            self.assertEqual(warning.call_count, 1)
            self.assertEqual(
                warning.call_args.args[1], CONDITIONS_SIDEBAR_TITLE_DUPLICATE_CONDITION
            )


class ConditionsSidebarTreeActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def sidebar(self, conditions=(), folders=(), *, grouped=True, grayscale=False):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.set_group_by_type(grouped)
        sidebar.load_conditions(
            {condition.uid: condition for condition in conditions},
            {folder.uid: folder for folder in folders},
            "Project",
            grayscale,
        )
        return sidebar

    def shape(self, item):
        return [
            (child.text(0), self.shape(child)) if child.childCount() else child.text(0)
            for child in (item.child(index) for index in range(item.childCount()))
        ]

    def root_shape(self, sidebar):
        return self.shape(sidebar.tree.topLevelItem(0))

    def emitted(self, signal):
        values = []
        signal.connect(lambda *args: values.append(args))
        return values

    def context_actions(self, sidebar, item):
        sidebar.resize(400, 400)
        sidebar.show()
        self.app.processEvents()
        menus = []
        with patch.object(
            conditions_sidebar_module,
            "exec_transient_menu",
            lambda menu, _position: menus.append(menu),
        ):
            sidebar._on_context_menu(sidebar.tree.visualItemRect(item).center())
        (menu,) = menus
        return {action.text(): action for action in menu.actions() if action.text()}

    def test_folders_nest_and_nothing_with_an_unknown_parent_is_lost(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="Inside", ref_no=1, folder_uid="f2"),
                Condition(uid="c2", name="Lost", ref_no=2, folder_uid="gone"),
                Condition(uid="c3", name="Free", ref_no=3),
            ],
            [
                BidConditionFolder(uid="f1", name="Outer"),
                BidConditionFolder(uid="f2", name="Inner", parent_uid="f1"),
                BidConditionFolder(uid="f3", name="Stray", parent_uid="gone"),
            ],
        )
        self.assertEqual(
            self.root_shape(sidebar),
            [
                ("(unassigned)", ["2", "3"]),
                ("Outer", [("Inner", [("(unassigned)", ["1"])])]),
                "Stray",
            ],
        )

    def test_the_tree_sorts_names_without_case_and_numbers_by_value(self):
        def condition(uid, ref_no, type_name, name):
            return Condition(
                uid=uid,
                name=name,
                ref_no=ref_no,
                cdn_type_uid=type_name,
                cdn_type_name=type_name,
            )

        sidebar = self.sidebar(
            [
                condition("c1", 10, "Post", "beam"),
                condition("c2", 9, "Post", "Column"),
                condition("c3", 11, "Post", "Arch"),
                condition("c4", 1, "door", "x"),
                condition("c5", 2, "Edge", "y"),
            ],
            [
                BidConditionFolder(uid="f1", name="B"),
                BidConditionFolder(uid="f2", name="a"),
                BidConditionFolder(uid="f3", name="C"),
            ],
        )
        post = ("Post", ["9", "10", "11"])
        self.assertEqual(
            self.root_shape(sidebar),
            ["a", "B", "C", ("door", ["1"]), ("Edge", ["2"]), post],
        )
        sidebar.update_quantities({"c1": (100.0, 0, 0), "c2": (20.0, 0, 0)})
        for column, expected in (
            (1, ["11", "10", "9"]),
            (2, ["11", "9", "10"]),
        ):
            with self.subTest(column=column):
                sidebar.tree.sortByColumn(column, Qt.SortOrder.AscendingOrder)
                self.assertIn(("Post", expected), self.root_shape(sidebar))
                sidebar.tree.sortByColumn(column, Qt.SortOrder.DescendingOrder)
                self.assertIn(("Post", expected[::-1]), self.root_shape(sidebar))

    def test_folders_and_conditions_side_by_side_sort_without_type_groups(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="Ten", ref_no=10),
                Condition(uid="c2", name="Two", ref_no=2),
            ],
            [
                BidConditionFolder(uid="f1", name="Walls"),
                BidConditionFolder(uid="f2", name="1st floor"),
            ],
            grouped=False,
        )
        self.assertEqual(self.root_shape(sidebar), ["1st floor", "Walls", "2", "10"])
        sidebar.tree.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.assertEqual(self.root_shape(sidebar), ["10", "2", "Walls", "1st floor"])
        sidebar.tree.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        self.assertEqual(self.root_shape(sidebar)[2:], ["10", "2"])

    def icon_image(self, icon):
        return icon.pixmap(16, 16).toImage()

    def test_hidden_layers_and_grayscale_show_grey_icons_and_free_the_buttons(self):
        def conditions(*, visible):
            return {
                "c1": Condition(
                    uid="c1",
                    name="Wall",
                    ref_no=1,
                    layer_uid="l1",
                    layer_visible=visible,
                    color_fill=255,
                    pattern=SOLID,
                )
            }

        coloured, grey = (
            self.icon_image(make_condition_color_icon(255, SOLID, grayscale))
            for grayscale in (False, True)
        )
        self.assertNotEqual(coloured, grey)
        sidebar = self.sidebar(conditions(visible=True).values())
        sidebar.set_edit_enabled(True)
        sidebar.highlight_conditions({"c1"})
        item = sidebar._condition_items["c1"]
        for visible, grayscale, expected in (
            (False, False, grey),
            (True, False, coloured),
            (True, True, grey),
            (True, False, coloured),
        ):
            with self.subTest(visible=visible, grayscale=grayscale):
                sidebar.apply_layer_visibility_state(
                    conditions(visible=visible), grayscale, "l1"
                )
                self.assertEqual(self.icon_image(item.icon(0)), expected)
                self.assertIs(sidebar._edit_btn.isEnabled(), visible)
        for visible, grayscale, expected in (
            (True, False, coloured),
            (False, False, grey),
            (True, True, grey),
        ):
            with self.subTest("load", visible=visible, grayscale=grayscale):
                sidebar.load_conditions(
                    conditions(visible=visible), {}, "Project", grayscale
                )
                self.assertEqual(
                    self.icon_image(sidebar._condition_items["c1"].icon(0)), expected
                )

    def test_a_grayscale_change_lasts_through_a_rebuild(self):
        conditions = {
            "c1": Condition(uid="c1", name="W", color_fill=255, pattern=SOLID)
        }
        sidebar = self.sidebar(conditions.values())
        sidebar.apply_layer_visibility_state(conditions, grayscale=True)
        sidebar.set_group_by_type(False)
        self.assertEqual(
            self.icon_image(sidebar._condition_items["c1"].icon(0)),
            self.icon_image(make_condition_color_icon(255, SOLID, True)),
        )

    def test_only_one_condition_can_be_dragged_and_only_with_permission(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="One", ref_no=1),
                Condition(uid="c2", name="Two", ref_no=2),
            ],
            [BidConditionFolder(uid="f1", name="Folder")],
        )
        tree = sidebar.tree
        rows = {**sidebar._condition_items, **sidebar._folder_items}
        for allowed, selected, dragged in (
            (False, ("c1",), []),
            (True, (), []),
            (True, ("f1",), []),
            (True, ("c1", "c2"), []),
            (True, ("c2",), ["c2"]),
        ):
            with self.subTest(allowed=allowed, selected=selected):
                sidebar.set_create_folder_enabled(allowed)
                tree.clearSelection()
                for uid in selected:
                    rows[uid].setSelected(True)
                started = []
                with patch.object(
                    QtWidgets.QTreeWidget,
                    "startDrag",
                    lambda dragging, _actions, started=started: started.append(
                        dragging._drag_uid
                    ),
                ):
                    tree.startDrag(Qt.DropAction.MoveAction)
                self.assertEqual(started, dragged)
                self.assertIsNone(tree._drag_uid)

    def test_a_drag_is_accepted_only_for_a_condition_over_a_folder_or_the_root(self):
        sidebar = self.sidebar(
            [Condition(uid="c1", name="One", ref_no=1)],
            [BidConditionFolder(uid="f1", name="Folder")],
        )
        tree = sidebar.tree
        root, folder = tree.topLevelItem(0), sidebar._folder_items["f1"]
        row = sidebar._condition_items["c1"]

        def answer(handler, target=None):
            answers = []
            tree.itemAt = lambda _position: target
            handler(
                SimpleNamespace(
                    position=QtCore.QPointF,
                    acceptProposedAction=lambda: answers.append(True),
                    ignore=lambda: answers.append(False),
                )
            )
            return answers

        sidebar.set_create_folder_enabled(True)
        self.assertEqual(answer(tree.dragEnterEvent), [False])
        self.assertEqual(answer(tree.dragMoveEvent, folder), [False])
        tree._drag_uid = "c1"
        self.assertEqual(answer(tree.dragEnterEvent), [True])
        for target, accepted in (
            (folder, True),
            (root, True),
            (row, False),
            (row.parent(), False),
            (None, False),
        ):
            self.assertEqual(answer(tree.dragMoveEvent, target), [accepted])
        sidebar.set_create_folder_enabled(False)
        self.assertEqual(answer(tree.dragMoveEvent, folder), [False])

    def test_the_context_menu_sets_the_layer_and_type_of_the_selected_conditions(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="One", ref_no=1, cdn_type_uid="t1"),
                Condition(uid="c2", name="Two", ref_no=2, cdn_type_uid="t2"),
            ],
            grouped=False,
        )
        sidebar.set_edit_enabled(True)
        sidebar.highlight_conditions({"c1", "c2"})
        row = sidebar._condition_items["c1"]
        for name, supply, items, signal in (
            (
                "Set Type",
                sidebar.set_available_condition_types,
                [CdnType("t1", "Base"), CdnType("t2", "Slab")],
                sidebar.condition_type_change_requested,
            ),
            (
                "Set Layer",
                sidebar.set_available_layers,
                [
                    BidLayer("l1", "7", "Low", True, 1),
                    BidLayer("l2", "7", "Up", True, 2),
                ],
                sidebar.condition_layer_change_requested,
            ),
        ):
            with self.subTest(name):
                sidebar.set_edit_enabled(True)
                requested = self.emitted(signal)
                supply([])
                action = self.context_actions(sidebar, row)[name]
                self.assertFalse(action.menu().isEnabled())
                supply(items)
                choices = self.context_actions(sidebar, row)[name].menu()
                self.assertTrue(choices.isEnabled())
                first, last = choices.actions()
                self.assertEqual([first.isChecked(), last.isChecked()], [False, False])
                last.trigger()
                ((uids, item_uid),) = requested
                self.assertEqual((sorted(uids), item_uid), (["c1", "c2"], items[1].uid))
                sidebar.set_edit_enabled(False)
                first.trigger()
                self.assertEqual(len(requested), 1)
                action = self.context_actions(sidebar, row)[name]
                self.assertFalse(action.menu().isEnabled())

    def test_the_new_folder_button_creates_inside_the_selected_folder(self):
        sidebar = self.sidebar(folders=[BidConditionFolder(uid="f1", name="Folder")])
        requested = self.emitted(sidebar.create_folder_requested)
        sidebar._new_folder_btn.click()
        sidebar._on_new_folder_clicked()
        self.assertEqual(requested, [])
        sidebar.set_create_folder_enabled(True)
        sidebar._new_folder_btn.click()
        sidebar.tree.setCurrentItem(sidebar._folder_items["f1"])
        sidebar._new_folder_btn.click()
        self.assertEqual(requested, [("",), ("f1",)])

    def test_the_context_menu_deletes_a_folder_only_while_that_is_allowed(self):
        folders = [
            BidConditionFolder(uid="f1", name="First"),
            BidConditionFolder(uid="f2", name="Second"),
        ]
        sidebar = self.sidebar(folders=folders)
        requested = self.emitted(sidebar.folder_delete_requested)
        sidebar.set_create_folder_enabled(True)
        delete_folder = self.context_actions(sidebar, sidebar._folder_items["f1"])[
            "Delete"
        ]
        delete_folder.trigger()
        self.assertEqual(requested, [(["f1"],)])
        sidebar.set_create_folder_enabled(False)
        delete_folder.trigger()
        sidebar.set_create_folder_enabled(True)
        sidebar.load_conditions({}, {"f2": folders[1]}, "Project")
        delete_folder.trigger()
        self.assertEqual(requested, [(["f1"],)])

    def test_a_cleared_panel_keeps_nothing_of_the_closed_bid(self):
        layers = [BidLayer("l1", "7", "Low", True, 1)]
        condition = Condition(uid="c1", name="One", ref_no=1, folder_uid="f1")
        folder = BidConditionFolder(uid="f1", name="Folder")
        sidebar = self.sidebar([condition], [folder])
        sidebar.set_available_layers(layers)
        sidebar.set_available_condition_types([CdnType("t1", "Base")])
        for allow in (
            sidebar.set_copy_enabled,
            sidebar.set_create_enabled,
            sidebar.set_create_folder_enabled,
            sidebar.set_delete_enabled,
            sidebar.set_duplicate_enabled,
        ):
            allow(True)
        sidebar.set_edit_enabled(True)
        sidebar.highlight_conditions({"c1"})
        sidebar._folder_items["f1"].setSelected(True)
        sidebar._cut_selected_conditions()
        cut_revision = sidebar._condition_clipboard_revision
        sidebar.tree._drag_uid = "c1"
        sidebar.set_pending_condition_selection("c9")
        sidebar.set_unread(True)
        sidebar.clear()
        self.assertFalse(sidebar.is_unread)
        self.assertEqual(sidebar.tree.topLevelItemCount(), 0)
        self.assertEqual(sidebar.collect_ordered_condition_uids(), [])
        self.assertEqual(sidebar.get_condition_name("c1"), "c1")
        self.assertEqual(sidebar.get_selected_condition_uids(), [])
        self.assertIsNone(sidebar.get_active_condition_uid())
        self.assertEqual(
            (sidebar._available_layers, sidebar._available_condition_types), ([], [])
        )
        self.assertIsNone(sidebar.tree._drag_uid)
        for button in sidebar.findChildren(QtWidgets.QPushButton):
            self.assertFalse(button.isEnabled())
        pasted = self.emitted(sidebar.paste_requested)
        deleted = self.emitted(sidebar.folder_delete_requested)
        sidebar.load_conditions(
            {"c1": condition, "c9": Condition(uid="c9", name="Nine", ref_no=9)},
            {"f1": folder},
            "Other",
        )
        self.assertEqual(sidebar.get_selected_condition_uids(), [])
        sidebar.set_create_folder_enabled(True)
        sidebar.set_duplicate_enabled(True)
        sidebar._on_delete_clicked()
        sidebar._paste_copied_conditions(sidebar._folder_items["f1"])
        self.assertEqual((pasted, deleted), ([], []))
        sidebar.highlight_conditions({"c1"})
        sidebar._cut_selected_conditions()
        sidebar.complete_cut_paste(["c1"], cut_revision)
        sidebar._paste_copied_conditions(sidebar._folder_items["f1"])
        self.assertEqual(len(pasted), 1)

    def test_a_menu_of_a_closed_bid_does_nothing(self):
        sidebar = self.sidebar([Condition(uid="c1", name="One", ref_no=1)])
        actions = self.context_actions(sidebar, sidebar._condition_items["c1"])
        sidebar.clear()
        toggled = self.emitted(sidebar.group_by_type_changed)
        actions["Group by Type"].trigger()
        self.assertEqual(toggled, [])

    def test_clearing_ends_an_open_folder_rename(self):
        sidebar = self.sidebar(folders=[BidConditionFolder(uid="f1", name="Folder")])
        renamed = self.emitted(sidebar.folder_renamed)
        sidebar.set_create_folder_enabled(True)
        sidebar.start_folder_edit("f1")
        sidebar.clear()
        sidebar._on_folder_editor_closed()
        self.assertEqual(renamed, [])
        folder = BidConditionFolder(uid="f2", name="Next")
        sidebar.load_conditions({}, {"f2": folder}, "Project")
        sidebar.set_create_folder_enabled(True)
        sidebar.start_folder_edit("f2")
        item = sidebar._folder_items["f2"]
        self.assertTrue(item.flags() & Qt.ItemFlag.ItemIsEditable)
        item.setText(0, "Renamed")
        sidebar._on_folder_editor_closed()
        self.assertEqual(renamed, [("f2", "Renamed")])

    def test_a_condition_renamed_to_its_own_name_asks_for_nothing(self):
        sidebar = self.sidebar([Condition(uid="c1", name="Wall", ref_no=1)])
        sidebar.set_edit_enabled(True)
        renamed = self.emitted(sidebar.condition_renamed)
        sidebar._condition_items["c1"].setText(1, "Wall ")
        sidebar._condition_items["c1"].setText(0, "7")
        self.assertEqual(renamed, [])

    def test_a_folder_may_be_named_like_a_condition_number_and_is_locked_again(self):
        sidebar = self.sidebar(
            [Condition(uid="c1", name="Wall", ref_no=5)],
            [BidConditionFolder(uid="f1", name="Folder")],
            grouped=False,
        )
        sidebar.set_create_folder_enabled(True)
        renamed = self.emitted(sidebar.folder_renamed)
        item = sidebar._folder_items["f1"]
        sidebar.start_folder_edit("f1")
        item.setText(0, "5")
        with patch.object(conditions_sidebar_module, "show_warning") as warning:
            sidebar._on_folder_editor_closed()
        warning.assert_not_called()
        self.assertEqual(renamed, [("f1", "5")])
        self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEditable)
        self.assertTrue(item.flags() & Qt.ItemFlag.ItemIsSelectable)

    def test_a_passive_highlight_moves_the_current_row_only_in_open_folders(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="One", ref_no=1, folder_uid="f1"),
                Condition(uid="c2", name="Two", ref_no=2, folder_uid="f2"),
            ],
            [
                BidConditionFolder(uid="f1", name="Closed"),
                BidConditionFolder(uid="f2", name="Open"),
            ],
        )
        closed, opened = (sidebar._folder_items[uid] for uid in ("f1", "f2"))
        closed.setExpanded(False)
        sidebar.tree.setCurrentItem(opened)
        selections = self.emitted(sidebar.condition_selected)
        sidebar.highlight_conditions({"c1"}, reveal=False)
        self.assertFalse(closed.isExpanded())
        self.assertIs(sidebar.tree.currentItem(), opened)
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c1"])
        sidebar.highlight_conditions({"c2"}, reveal=False)
        self.assertIs(sidebar.tree.currentItem(), sidebar._condition_items["c2"])
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
        sidebar.highlight_conditions({"c1"})
        self.assertTrue(closed.isExpanded())
        self.assertIs(sidebar.tree.currentItem(), sidebar._condition_items["c1"])
        self.assertEqual(selections, [])
        opened.setSelected(True)
        self.assertEqual(selections, [("c1",)])

    RIGHTS = ("copy", "create", "create_folder", "delete", "duplicate", "edit")
    ALWAYS = frozenset(
        {
            "Group by Type",
            "Expand All Types",
            "Collapse All Types",
            "Expand All Folders",
            "Collapse All Folders",
        }
    )

    def allow(self, sidebar, *rights):
        for right in self.RIGHTS:
            getattr(sidebar, f"set_{right}_enabled")(right in rights)

    def two_and_a_folder(self, **options):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="One", ref_no=1),
                Condition(uid="c2", name="Two", ref_no=2),
            ],
            [BidConditionFolder(uid="f1", name="Folder")],
            **options,
        )
        rows = {
            **sidebar._condition_items,
            **sidebar._folder_items,
            "root": sidebar.tree.topLevelItem(0),
            "type": sidebar._condition_items["c1"].parent(),
        }
        return sidebar, rows

    def select(self, sidebar, rows, *uids):
        sidebar.tree.clearSelection()
        for uid in uids:
            sidebar.tree.setCurrentItem(
                rows[uid], 0, QtCore.QItemSelectionModel.SelectionFlag.Select
            )

    def enabled_actions(self, sidebar, item):
        actions = self.context_actions(sidebar, item)
        offered = {
            name
            for name, action in actions.items()
            if action.isEnabled() and action.menu() is None
        }
        self.assertLessEqual(self.ALWAYS, offered)
        offered -= self.ALWAYS
        for action in actions["New"].menu().actions():
            if action.isEnabled():
                offered.add(f"New {action.text()}")
        return offered

    def test_each_right_offers_its_own_context_actions(self):
        sidebar, rows = self.two_and_a_folder()
        allowed = {
            (): (set(), set(), set()),
            ("copy",): ({"Copy"}, set(), set()),
            ("create",): ({"New Condition"},) * 3,
            ("create_folder",): (
                {"New Folder", "Cut"},
                {"New Folder", "Delete", "Rename"},
                {"New Folder"},
            ),
            ("delete",): ({"Delete"}, set(), set()),
            ("duplicate",): ({"Duplicate"}, set(), set()),
            ("edit",): ({"Change Properties", "Rename"}, set(), set()),
        }
        for rights, expected in allowed.items():
            self.allow(sidebar, *rights)
            for selected, wanted in zip(
                (("c1",), ("f1",), ("root",)), expected, strict=True
            ):
                with self.subTest(rights=rights, selected=selected):
                    self.select(sidebar, rows, *selected)
                    self.assertEqual(
                        self.enabled_actions(sidebar, rows[selected[0]]), wanted
                    )
        self.allow(sidebar)
        sidebar.set_edit_enabled(False, read_only_enabled=True)
        self.select(sidebar, rows, "c1")
        self.assertEqual(
            self.enabled_actions(sidebar, rows["c1"]), {"Change Properties"}
        )

    def test_the_context_actions_follow_what_is_selected(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        create = {"New Condition", "New Folder"}
        self.select(sidebar, rows, "c1", "c2")
        self.assertEqual(
            self.enabled_actions(sidebar, rows["c1"]),
            create | {"Duplicate", "Cut", "Copy", "Delete"},
        )
        for target in ("type", "root"):
            with self.subTest(target):
                self.select(sidebar, rows, "c1")
                self.assertEqual(self.enabled_actions(sidebar, rows[target]), create)
        self.select(sidebar, rows, "c1", "f1")
        self.context_actions(sidebar, rows["c2"])
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
        self.assertFalse(rows["f1"].isSelected())
        self.assertIs(sidebar.tree.currentItem(), rows["c2"])
        sidebar._copy_selected_conditions()
        for target in ("c1", "f1", "root", "type"):
            with self.subTest(paste=target):
                self.assertIn("Paste", self.enabled_actions(sidebar, rows[target]))
        sidebar.set_duplicate_enabled(False)
        self.assertNotIn("Paste", self.enabled_actions(sidebar, rows["f1"]))

    def test_the_context_actions_act_on_the_clicked_conditions(self):
        for name, right, signal, expected in (
            ("Change Properties", "edit", "edit_requested", (["c1"],)),
            ("Duplicate", "duplicate", "duplicate_requested", (["c1"],)),
            ("Delete", "delete", "delete_requested", (["c1"],)),
        ):
            with self.subTest(name):
                sidebar, rows = self.two_and_a_folder()
                requested = self.emitted(getattr(sidebar, signal))
                self.allow(sidebar, right)
                action = self.context_actions(sidebar, rows["c1"])[name]
                self.select(sidebar, rows, "c2")
                action.trigger()
                self.assertEqual(requested, [expected])
                self.allow(sidebar)
                action.trigger()
                self.assertEqual(requested, [expected])

    def test_context_cut_and_copy_fill_the_clipboard_while_allowed(self):
        for name, right, cut in (
            ("Copy", "copy", False),
            ("Cut", "create_folder", True),
        ):
            with self.subTest(name):
                sidebar, rows = self.two_and_a_folder()
                pasted = self.emitted(sidebar.paste_requested)
                self.allow(sidebar, right)
                action = self.context_actions(sidebar, rows["c1"])[name]
                self.allow(sidebar)
                action.trigger()
                self.allow(sidebar, "duplicate", "create_folder")
                sidebar._paste_copied_conditions(rows["f1"])
                self.assertEqual(pasted, [])
                self.allow(sidebar, *self.RIGHTS)
                self.select(sidebar, rows, "c2")
                sidebar._cut_selected_conditions()
                sidebar._copy_selected_conditions()
                older = sidebar._condition_clipboard_revision
                action.trigger()
                self.context_actions(sidebar, rows["f1"])["Paste"].trigger()
                ((uids, target),) = pasted
                self.assertEqual(
                    (uids, target["cut"], target["folder_uid"]), (["c1"], cut, "f1")
                )
                self.assertGreater(target["clipboard_revision"], older)

    def test_a_copy_replaces_a_cut_and_outdates_its_completion(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        pasted = self.emitted(sidebar.paste_requested)
        self.select(sidebar, rows, "c1")
        sidebar._cut_selected_conditions()
        sidebar._paste_copied_conditions(rows["f1"])
        sidebar._copy_selected_conditions()
        sidebar._cut_selected_conditions()
        sidebar.complete_cut_paste(["c1"], pasted[0][1]["clipboard_revision"])
        sidebar._paste_copied_conditions(rows["f1"])
        sidebar._copy_selected_conditions()
        sidebar._paste_copied_conditions(rows["f1"])
        self.assertEqual(
            [target["cut"] for _uids, target in pasted], [True, True, False]
        )

    def test_the_context_rename_opens_the_editor_of_the_clicked_row(self):
        for uid, right, column in (("c1", "edit", 1), ("f1", "create_folder", 0)):
            with self.subTest(uid):
                sidebar, rows = self.two_and_a_folder()
                self.allow(sidebar, right)
                rename = self.context_actions(sidebar, rows[uid])["Rename"]
                with patch.object(sidebar.tree, "editItem") as edit:
                    self.allow(sidebar)
                    rename.trigger()
                    edit.assert_not_called()
                    self.allow(sidebar, right)
                    rename.trigger()
                    edit.assert_called_once_with(rows[uid], column)

    def test_a_folder_name_typed_in_the_editor_is_requested_once_per_edit(self):
        sidebar, _rows = self.two_and_a_folder()
        sidebar.set_create_folder_enabled(True)
        sidebar.show()
        renamed = self.emitted(sidebar.folder_renamed)
        for name in ("First", "Second"):
            sidebar.start_folder_edit("f1")
            (editor,) = [
                found
                for found in sidebar.tree.viewport().findChildren(QtWidgets.QLineEdit)
                if found.isVisible()
            ]
            editor.setText(name)
            QTest.keyClick(editor, Qt.Key.Key_Return)
            self.app.processEvents()
        self.assertEqual(renamed, [("f1", "First"), ("f1", "Second")])

    def test_the_context_menu_groups_expands_and_collapses(self):
        sidebar = self.sidebar(
            [Condition(uid="c1", name="One", ref_no=1, folder_uid="f1")],
            [BidConditionFolder(uid="f1", name="Folder")],
        )
        folder = sidebar._folder_items["f1"]
        kind = folder.child(0)
        actions = self.context_actions(sidebar, folder)
        for name, expected in (
            ("Collapse All Types", (True, False)),
            ("Collapse All Folders", (False, False)),
            ("Expand All Types", (False, True)),
            ("Expand All Folders", (True, True)),
        ):
            with self.subTest(name):
                actions[name].trigger()
                self.assertEqual((folder.isExpanded(), kind.isExpanded()), expected)
        self.assertTrue(sidebar.tree.topLevelItem(0).isExpanded())
        toggle = actions["Group by Type"]
        self.assertTrue(toggle.isChecked())
        toggle.trigger()
        self.assertEqual(self.root_shape(sidebar), [("Folder", ["1"])])
        toggle = self.context_actions(sidebar, sidebar._folder_items["f1"])[
            "Group by Type"
        ]
        self.assertTrue(toggle.isCheckable())
        self.assertFalse(toggle.isChecked())

    def test_the_supplied_condition_commands_run_from_the_context_menu(self):
        visible = Condition(uid="c1", name="One", ref_no=1)
        hidden = Condition(uid="c2", name="Two", ref_no=2, layer_visible=False)
        sidebar = self.sidebar([visible, hidden])
        rows = sidebar._condition_items
        ran = []
        for name, set_factory, hidden_offered in (
            ("Select Objects", sidebar.set_select_objects_command_factory, False),
            (
                "Duplicate and Reassign Takeoff",
                sidebar.set_duplicate_reassign_command_factory,
                True,
            ),
        ):
            with self.subTest(name):
                sidebar.set_duplicate_enabled(True)
                action = self.context_actions(sidebar, rows["c1"])[name]
                self.assertFalse(action.isEnabled())
                set_factory(lambda condition: lambda: ran.append(condition.uid))
                action = self.context_actions(sidebar, rows["c1"])[name]
                self.assertTrue(action.isEnabled())
                ran.clear()
                action.trigger()
                self.assertEqual(ran, ["c1"])
                action = self.context_actions(sidebar, rows["c2"])[name]
                self.assertIs(action.isEnabled(), hidden_offered)
                set_factory(lambda _condition: None)
                action = self.context_actions(sidebar, rows["c1"])[name]
                self.assertFalse(action.isEnabled())
        sidebar.set_duplicate_reassign_command_factory(lambda _condition: ran.clear)
        sidebar.set_duplicate_enabled(False)
        name = "Duplicate and Reassign Takeoff"
        action = self.context_actions(sidebar, rows["c1"])[name]
        self.assertFalse(action.isEnabled())

    def test_the_buttons_follow_the_rights_and_the_selection(self):
        sidebar, rows = self.two_and_a_folder()
        buttons = {
            "new": sidebar._new_btn,
            "edit": sidebar._edit_btn,
            "delete": sidebar._delete_btn,
            "duplicate": sidebar._duplicate_btn,
            "folder": sidebar._new_folder_btn,
        }

        def enabled():
            return {name for name, button in buttons.items() if button.isEnabled()}

        self.assertEqual(enabled(), set())
        for right, nothing, one, two, folder in (
            ("copy", set(), set(), set(), set()),
            ("create", {"new"}, {"new"}, {"new"}, {"new"}),
            ("create_folder", {"folder"}, {"folder"}, {"folder"}, {"folder", "delete"}),
            ("delete", set(), {"delete"}, {"delete"}, set()),
            ("duplicate", set(), {"duplicate"}, {"duplicate"}, set()),
            ("edit", set(), {"edit"}, set(), set()),
        ):
            for selected, expected in (
                ((), nothing),
                (("c1",), one),
                (("c1", "c2"), two),
                (("f1",), folder),
            ):
                with self.subTest(right=right, selected=selected):
                    self.allow(sidebar)
                    self.select(sidebar, rows, *selected)
                    self.assertEqual(enabled(), set())
                    self.allow(sidebar, right)
                    self.assertEqual(enabled(), expected)
                    self.select(sidebar, rows)
                    self.select(sidebar, rows, *selected)
                    self.assertEqual(enabled(), expected)

    def test_the_edit_right_of_each_condition_decides(self):
        sidebar, rows = self.two_and_a_folder()
        edited = self.emitted(sidebar.edit_requested)

        def shown(uid):
            self.select(sidebar, rows, uid)
            return sidebar._edit_btn.isEnabled()

        for edit, read_only, check, expected in (
            (True, False, lambda uid: uid == "c2", (False, True)),
            (False, True, lambda _uid: False, (True, True)),
            (False, True, None, (True, True)),
            (True, False, None, (True, True)),
            (False, False, None, (False, False)),
        ):
            with self.subTest(edit=edit, read_only=read_only):
                sidebar.set_edit_enabled(edit, read_only, check)
                self.assertEqual((shown("c1"), shown("c2")), expected)
                edited.clear()
                sidebar._on_edit_clicked()
                self.assertEqual(edited, [(["c2"],)] if expected[1] else [])

    def test_the_buttons_act_on_the_selection(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        self.select(sidebar, rows, "c1")
        for button, signal, expected in (
            (sidebar._edit_btn, sidebar.edit_requested, (["c1"],)),
            (sidebar._duplicate_btn, sidebar.duplicate_requested, (["c1"],)),
            (sidebar._delete_btn, sidebar.delete_requested, (["c1"],)),
            (sidebar._new_btn, sidebar.create_requested, ("",)),
        ):
            requested = self.emitted(signal)
            button.click()
            self.assertEqual(requested, [expected])
        created = self.emitted(sidebar.create_requested)
        self.select(sidebar, rows, "f1")
        sidebar._new_btn.click()
        self.assertEqual(created, [("f1",)])
        sidebar.set_create_enabled(False)
        sidebar._on_new_clicked()
        self.assertEqual(created, [("f1",)])
        edited = self.emitted(sidebar.edit_requested)
        self.select(sidebar, rows, "c1", "c2")
        sidebar._on_edit_clicked()
        self.assertEqual(edited, [])

    def test_a_new_or_cleared_panel_allows_nothing_until_rights_are_given(self):
        conditions = {"c1": Condition(uid="c1", name="One", ref_no=1)}
        folders = {"f1": BidConditionFolder(uid="f1", name="Folder")}
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        for cleared in (False, True):
            with self.subTest(cleared=cleared):
                if cleared:
                    sidebar.set_edit_enabled(True, True, lambda _uid: True)
                    self.allow(sidebar, *self.RIGHTS)
                    sidebar.set_edit_enabled(True, True, lambda _uid: True)
                    sidebar.clear()
                sidebar.load_conditions(conditions, folders, "Project")
                for uid, row in (
                    ("c1", sidebar._condition_items["c1"]),
                    ("f1", sidebar._folder_items["f1"]),
                ):
                    self.select(sidebar, {uid: row}, uid)
                    self.assertEqual(self.enabled_actions(sidebar, row), set())
                    for button in sidebar.findChildren(QtWidgets.QPushButton):
                        self.assertFalse(button.isEnabled())

    def click(self, sidebar, item, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.mouseClick(
            sidebar.tree.viewport(),
            Qt.MouseButton.LeftButton,
            modifiers,
            sidebar.tree.visualItemRect(item).center(),
        )

    def test_mouse_and_keys_select_edit_and_open_the_menu(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        sidebar.resize(500, 400)
        sidebar.show()
        self.app.processEvents()
        selected = self.emitted(sidebar.condition_selected)
        self.click(sidebar, rows["c1"])
        self.assertEqual(selected[-1], ("c1",))
        selected.clear()
        self.click(sidebar, rows["c1"])
        self.assertEqual(selected, [("c1",)])
        self.click(sidebar, rows["c2"], Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(sorted(sidebar.get_selected_condition_uids()), ["c1", "c2"])
        selected.clear()
        self.click(sidebar, rows["c2"], Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(selected, [("c1",)])
        self.click(sidebar, rows["f1"])
        self.assertEqual(selected[1:], [("",)])
        removed = self.emitted(sidebar.folder_delete_requested)
        deleted = self.emitted(sidebar.delete_requested)
        self.click(sidebar, rows["c1"])
        QTest.keyClick(sidebar.tree, Qt.Key.Key_Down)
        self.assertIs(sidebar.tree.currentItem(), rows["c2"])
        self.assertEqual((removed, deleted), ([], []))
        edited = self.emitted(sidebar.edit_requested)
        sidebar.tree.itemDoubleClicked.emit(rows["c1"], 0)
        self.assertEqual(edited, [(["c1"],)])
        menus = []
        with patch.object(
            conditions_sidebar_module,
            "exec_transient_menu",
            lambda menu, _position: menus.append(menu),
        ):
            for row, count in ((rows["c1"], 1), (None, 1)):
                where = (
                    sidebar.tree.visualItemRect(row).center()
                    if row
                    else QtCore.QPoint(5, sidebar.tree.viewport().height() - 2)
                )
                QtWidgets.QApplication.sendEvent(
                    sidebar.tree.viewport(),
                    QtGui.QContextMenuEvent(
                        QtGui.QContextMenuEvent.Reason.Mouse, where
                    ),
                )
                self.assertEqual(len(menus), count)

    def test_conditions_can_be_dragged_and_rows_accept_drops(self):
        tree = self.sidebar().tree
        self.assertTrue(tree.dragEnabled())
        self.assertTrue(tree.acceptDrops())
        self.assertEqual(
            tree.dragDropMode(), QtWidgets.QAbstractItemView.DragDropMode.DragDrop
        )

    def test_each_quantity_stands_in_its_column_with_its_unit(self):
        sidebar = ConditionsSidebar(None, uom_label_fn=lambda code: f"unit{code}")
        self.addCleanup(delete, sidebar)
        condition = Condition(uid="c1", name="One", ref_no=1, uom1=1, uom2=2, uom3=3)
        sidebar.load_conditions({"c1": condition}, {}, "Project")
        header = sidebar.tree.headerItem()
        self.assertEqual(
            [header.text(column) for column in range(sidebar.tree.columnCount())],
            ["No.", "Name", "Qty 1", "Qty 2", "Qty 3"],
        )
        row = sidebar._condition_items["c1"]
        for quantities, expected in (
            ({"c1": (10.0, 20.0, 30.0)}, ("10", "20", "30")),
            ({}, ("0", "0", "0")),
        ):
            sidebar.update_quantities(quantities)
            for column, (number, unit) in enumerate(
                zip(expected, ("unit1", "unit2", "unit3"), strict=True), start=2
            ):
                self.assertTrue(row.text(column).startswith(number), row.text(column))
                self.assertIn(unit, row.text(column))

    def test_a_theme_change_recolours_the_conditions_of_hidden_layers(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="One", ref_no=1),
                Condition(uid="c2", name="Two", ref_no=2, layer_visible=False),
            ]
        )
        visible, hidden = (sidebar._condition_items[uid] for uid in ("c1", "c2"))
        shown = visible.foreground(1)
        colour = QtGui.QColor(1, 2, 3)
        renamed = self.emitted(sidebar.condition_renamed)
        with patch.object(
            conditions_sidebar_module, "get_app_disabled_text_color", lambda: colour
        ):
            QtWidgets.QApplication.sendEvent(
                sidebar, QtCore.QEvent(QtCore.QEvent.Type.FontChange)
            )
            self.assertNotEqual(hidden.foreground(1).color(), colour)
            QtWidgets.QApplication.sendEvent(
                sidebar, QtCore.QEvent(QtCore.QEvent.Type.PaletteChange)
            )
        self.assertEqual(hidden.foreground(1).color(), colour)
        self.assertEqual(visible.foreground(1), shown)
        sidebar.set_edit_enabled(True)
        visible.setText(1, "New")
        self.assertEqual(renamed, [("c1", "New")])

    def test_a_disabled_or_hidden_panel_forgets_the_folder_to_rename(self):
        folder = {"f1": BidConditionFolder(uid="f1", name="Folder")}
        for interrupt, expected in (
            (lambda sidebar: None, True),
            (lambda sidebar: sidebar.setFont(QtGui.QFont("Arial", 17)), True),
            (
                lambda sidebar: (sidebar.setEnabled(False), sidebar.setEnabled(True)),
                False,
            ),
            (lambda sidebar: (sidebar.hide(), sidebar.show()), False),
        ):
            sidebar = self.sidebar()
            sidebar.show()
            sidebar.set_create_folder_enabled(True)
            sidebar.set_pending_folder_edit("f1")
            interrupt(sidebar)
            sidebar.load_conditions({}, folder, "Project")
            self.assertIs(sidebar._editing_folder is not None, expected)

    def test_a_row_that_is_already_shown_is_edited_or_selected_at_once(self):
        sidebar, rows = self.two_and_a_folder()
        sidebar.set_create_folder_enabled(True)
        sidebar.set_pending_condition_selection("c2")
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
        sidebar.set_pending_folder_edit("f1")
        self.assertIsNotNone(sidebar._editing_folder)
        self.assertIs(sidebar.tree.currentItem(), rows["f1"])

    def test_an_update_leaves_the_tree_usable(self):
        conditions = {
            uid: Condition(uid=uid, name=name, ref_no=ref_no, layer_uid=layer)
            for uid, name, ref_no, layer in (
                ("c1", "One", 1, "l1"),
                ("c2", "Two", 2, "l2"),
                ("c3", "Three", 3, None),
            )
        }
        for name, update in (
            ("reload", lambda bar: bar.load_conditions(conditions, {}, "Project")),
            ("layers", lambda bar: bar.apply_layer_visibility_state(conditions)),
            ("quantities", lambda bar: bar.update_quantities({"c1": (1.0, 0, 0)})),
            ("colours", lambda bar: bar._refresh_condition_text_colors()),
        ):
            with self.subTest(name):
                sidebar = self.sidebar(conditions.values())
                sidebar.set_edit_enabled(True)
                self.select(sidebar, sidebar._condition_items, "c1")
                selected = self.emitted(sidebar.condition_selected)
                renamed = self.emitted(sidebar.condition_renamed)
                update(sidebar)
                self.assertEqual((selected, renamed), ([], []))
                self.assertTrue(sidebar.tree.updatesEnabled())
                self.select(sidebar, sidebar._condition_items, "c2")
                self.assertEqual(selected[-1], ("c2",))
                sidebar._condition_items["c2"].setText(1, "New")
                self.assertEqual(renamed, [("c2", "New")])

    def test_a_layer_update_with_a_newer_name_asks_for_no_rename(self):
        sidebar = self.sidebar([Condition(uid="c1", name="Old", ref_no=1)])
        sidebar.set_edit_enabled(True)
        renamed = self.emitted(sidebar.condition_renamed)
        sidebar.apply_layer_visibility_state(
            {"c1": Condition(uid="c1", name="New", ref_no=1, layer_visible=False)}
        )
        self.assertEqual(renamed, [])

    def test_a_layer_change_greys_only_the_conditions_of_that_layer(self):
        def conditions(*, visible):
            return {
                uid: Condition(
                    uid=uid,
                    name=uid,
                    ref_no=ref_no,
                    layer_uid=layer,
                    layer_visible=visible,
                )
                for uid, ref_no, layer in (
                    ("c1", 1, None),
                    ("c2", 2, "l2"),
                    ("c3", 3, "l1"),
                    ("c4", 4, "l1"),
                )
            }

        for layer_uid, greyed in (
            ("l1", ["c3", "c4"]),
            ("", ["c1"]),
            (None, ["c1", "c2", "c3", "c4"]),
        ):
            with self.subTest(layer_uid=layer_uid):
                sidebar = self.sidebar(conditions(visible=True).values())
                sidebar.apply_layer_visibility_state(
                    conditions(visible=False), layer_uid=layer_uid
                )
                self.assertEqual(
                    [
                        uid
                        for uid, item in sidebar._condition_items.items()
                        if not item.flags() & Qt.ItemFlag.ItemIsEditable
                    ],
                    greyed,
                )
        changed = conditions(visible=False)
        del changed["c1"]
        sidebar = self.sidebar(conditions(visible=True).values())
        sidebar.apply_layer_visibility_state(changed)
        flags = sidebar._condition_items["c4"].flags()
        self.assertFalse(flags & Qt.ItemFlag.ItemIsEditable)

    def test_another_project_starts_open_with_nothing_selected(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, rows = self.two_and_a_folder()
                rows["type"].setExpanded(False)
                self.select(sidebar, rows, uid)
                sidebar.load_conditions(sidebar._conditions, sidebar._folders, "Other")
                self.assertEqual(sidebar.tree.selectedItems(), [])
                self.assertEqual(sidebar.get_selected_condition_uids(), [])
                kind = sidebar._condition_items["c1"].parent()
                self.assertTrue(kind.isExpanded())

    def test_a_passive_highlight_replaces_the_selection(self):
        sidebar, rows = self.two_and_a_folder()
        rows["type"].setExpanded(False)
        self.select(sidebar, rows, "c1")
        sidebar.highlight_conditions({"c2"}, reveal=False)
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
        self.assertEqual(sidebar.get_active_condition_uid(), "c2")
        sidebar.highlight_conditions(set(), reveal=False)
        self.assertEqual(sidebar.get_selected_condition_uids(), [])
        self.assertIsNone(sidebar.get_active_condition_uid())

    def test_a_condition_of_a_hidden_layer_can_not_be_edited(self):
        hidden = Condition(uid="c1", name="One", ref_no=1, layer_visible=False)
        shown = Condition(uid="c1", name="One", ref_no=1)
        sidebar = self.sidebar([shown])
        edited = self.emitted(sidebar.edit_requested)
        self.allow(sidebar, "edit")
        row = sidebar._condition_items["c1"]
        change = self.context_actions(sidebar, row)["Change Properties"]
        sidebar.apply_layer_visibility_state({"c1": hidden})
        self.assertEqual(self.enabled_actions(sidebar, row), set())
        self.allow(sidebar, "edit")
        self.assertFalse(sidebar._edit_btn.isEnabled())
        change.trigger()
        sidebar._on_edit_clicked()
        self.assertEqual(edited, [])

    def test_a_menu_creates_with_the_right_it_needs_and_only_while_it_has_it(self):
        for right, name, signal in (
            ("create", "Condition", "create_requested"),
            ("create_folder", "Folder", "create_folder_requested"),
        ):
            with self.subTest(name):
                sidebar, rows = self.two_and_a_folder()
                requested = self.emitted(getattr(sidebar, signal))
                self.allow(sidebar, right)
                menu = self.context_actions(sidebar, rows["f1"])["New"].menu()
                (action,) = [a for a in menu.actions() if a.text() == name]
                action.trigger()
                self.assertEqual(requested, [("f1",)])
                self.allow(sidebar, *(r for r in self.RIGHTS if r != right))
                action.trigger()
                self.assertEqual(requested, [("f1",)])

    def test_a_context_copy_right_after_a_cut_pastes_as_a_copy(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        pasted = self.emitted(sidebar.paste_requested)
        copy = self.context_actions(sidebar, rows["c1"])["Copy"]
        sidebar._cut_selected_conditions()
        copy.trigger()
        sidebar._paste_copied_conditions(rows["f1"])
        self.assertIs(pasted[0][1]["cut"], False)

    def test_names_differing_only_in_case_clash_only_with_other_rows(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name="wall", ref_no=1),
                Condition(uid="c2", name="Slab", ref_no=2),
            ],
            [
                BidConditionFolder(uid="f1", name="First"),
                BidConditionFolder(uid="f2", name="Second"),
            ],
        )
        self.allow(sidebar, *self.RIGHTS)
        conditions = self.emitted(sidebar.condition_renamed)
        folders = self.emitted(sidebar.folder_renamed)
        self.assertEqual(
            self.root_shape(sidebar), [("(unassigned)", ["1", "2"]), "First", "Second"]
        )
        with patch.object(conditions_sidebar_module, "show_warning") as warning:
            sidebar._condition_items["c1"].setText(1, "Wall")
            warning.assert_not_called()
            sidebar.start_folder_edit("f1")
            sidebar._folder_items["f1"].setText(0, "SECOND")
            sidebar._on_folder_editor_closed()
            self.assertEqual(warning.call_count, 1)
        self.assertEqual((conditions, folders), ([("c1", "Wall")], []))
        self.assertEqual(sidebar._folder_items["f1"].text(0), "First")

    def test_editing_an_unknown_folder_does_nothing(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        sidebar.start_folder_edit("gone")
        sidebar.start_folder_edit("f1")
        self.assertTrue(rows["f1"].flags() & Qt.ItemFlag.ItemIsEditable)

    def test_the_clipboard_keys_need_their_right_and_a_target(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        pasted = self.emitted(sidebar.paste_requested)
        self.select(sidebar, rows, "c1")
        sidebar._cut_selected_conditions()
        self.allow(sidebar)
        self.select(sidebar, rows, "c2")
        sidebar._copy_selected_conditions()
        sidebar._cut_selected_conditions()
        sidebar._paste_copied_conditions(rows["f1"])
        self.assertEqual(pasted, [])
        self.allow(sidebar, *self.RIGHTS)
        sidebar.tree.setCurrentItem(None)
        sidebar._paste_copied_conditions()
        self.assertEqual(pasted, [])
        sidebar._paste_copied_conditions(rows["f1"])
        ((uids, target),) = pasted
        self.assertEqual((uids, target["cut"]), (["c1"], True))

    def test_the_edit_keys_do_nothing_without_the_right_or_a_selection(self):
        for right, handler, signal in (
            ("duplicate", "_on_duplicate_clicked", "duplicate_requested"),
            ("delete", "_on_delete_clicked", "delete_requested"),
        ):
            with self.subTest(right):
                sidebar, rows = self.two_and_a_folder()
                requested = self.emitted(getattr(sidebar, signal))
                self.select(sidebar, rows, "c1")
                getattr(sidebar, handler)()
                self.allow(sidebar, right)
                self.select(sidebar, rows)
                getattr(sidebar, handler)()
                self.assertEqual(requested, [])
                self.select(sidebar, rows, "c1")
                getattr(sidebar, handler)()
                self.assertEqual(requested, [(["c1"],)])

    def test_the_tree_claims_only_its_own_shortcuts(self):
        sidebar, _rows = self.two_and_a_folder()
        for sequence, claimed in (
            (ShortcutManager.sequence("copy"), True),
            (QtGui.QKeySequence("Ctrl+Shift+F9"), False),
        ):
            with self.subTest(sequence.toString()):
                keys = sequence[0]
                event = QtGui.QKeyEvent(
                    QtCore.QEvent.Type.ShortcutOverride,
                    keys.key(),
                    keys.keyboardModifiers(),
                )
                event.ignore()
                sidebar.tree.event(event)
                self.assertIs(event.isAccepted(), claimed)

    def test_the_last_selected_condition_is_active_when_the_current_row_is_not(self):
        sidebar, rows = self.two_and_a_folder()
        self.select(sidebar, rows, "c1", "c2")
        sidebar.tree.setCurrentItem(
            rows["f1"], 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
        )
        self.assertEqual(
            sidebar.get_active_condition_uid(),
            sidebar.get_selected_condition_uids()[-1],
        )
        self.assertEqual(len(sidebar.get_selected_condition_uids()), 2)

    def test_closed_groups_stay_closed_only_within_the_open_bid(self):
        sidebar, _rows = self.two_and_a_folder()

        def closed():
            return {
                uid
                for uid, item in (
                    ("root", sidebar.tree.topLevelItem(0)),
                    ("f1", sidebar._folder_items["f1"]),
                    ("type", sidebar._condition_items["c1"].parent()),
                )
                if not item.isExpanded()
            }

        conditions = {
            **sidebar._conditions,
            "c3": Condition(uid="c3", name="Three", ref_no=3, folder_uid="f1"),
        }
        sidebar.load_conditions(conditions, sidebar._folders, "Project")
        sidebar.expand_all_folders()
        sidebar.collapse_all_types()
        sidebar.tree.topLevelItem(0).setExpanded(False)
        renamed = {"f1": BidConditionFolder(uid="f1", name="Renamed")}
        sidebar.load_conditions(conditions, renamed, "Project")
        self.assertEqual(closed(), {"type"})
        sidebar.collapse_all_folders()
        sidebar.set_group_by_type(False)
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        sidebar.set_group_by_type(True)
        sidebar.clear()
        sidebar.load_conditions(conditions, renamed, "Project")
        self.assertEqual(closed(), set())

    def test_a_reload_keeps_a_selected_folder_and_another_project_frees_it(self):
        sidebar, rows = self.two_and_a_folder()
        sidebar.set_create_folder_enabled(True)
        self.select(sidebar, rows, "f1")
        self.assertTrue(sidebar._delete_btn.isEnabled())
        for project, selected in (("Project", ["f1"]), ("Other", [])):
            with self.subTest(project):
                sidebar.load_conditions(sidebar._conditions, sidebar._folders, project)
                self.assertEqual(
                    [
                        uid
                        for uid, item in sidebar._folder_items.items()
                        if item.isSelected()
                    ],
                    selected,
                )
                self.assertIs(sidebar._delete_btn.isEnabled(), bool(selected))

    def test_the_folder_right_alone_frees_delete_for_a_selected_folder(self):
        sidebar, rows = self.two_and_a_folder()
        for uid in ("f1", "root"):
            self.select(sidebar, rows, uid)
            for allowed in (True, False):
                with self.subTest(uid=uid, allowed=allowed):
                    sidebar.set_create_folder_enabled(allowed)
                    self.assertIs(
                        sidebar._delete_btn.isEnabled(), allowed and uid == "f1"
                    )

    def test_an_empty_panel_stays_empty_when_grouping_changes(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        sidebar.set_group_by_type(False)
        self.assertEqual(sidebar.tree.topLevelItemCount(), 0)

    def test_grouping_makes_the_first_selected_row_current(self):
        for uids in (("f1", "c1"), ("c1", "c2")):
            with self.subTest(uids):
                sidebar, rows = self.two_and_a_folder()
                self.select(sidebar, rows, *uids)
                first = (
                    sidebar._selected_folder_uids + sidebar._selected_condition_uids
                )[0]
                sidebar.set_group_by_type(False)
                rows = {**sidebar._condition_items, **sidebar._folder_items}
                self.assertIs(sidebar.tree.currentItem(), rows[first])
                self.assertEqual(
                    {uid for uid, row in rows.items() if row.isSelected()}, set(uids)
                )

    def test_a_condition_missing_from_an_update_is_left_alone(self):
        sidebar, rows = self.two_and_a_folder()
        sidebar.set_edit_enabled(True)
        self.assertEqual([rows["c1"].text(column) for column in (2, 3, 4)], [""] * 3)
        self.assertEqual(sidebar.get_condition_name("c1"), "One")
        self.select(sidebar, rows, "c1")
        sidebar.apply_layer_visibility_state({"c2": sidebar._conditions["c2"]})
        self.assertFalse(sidebar._edit_btn.isEnabled())
        sidebar._refresh_condition_text_colors()
        sidebar.update_quantities({"c2": (1.0, 0, 0)})
        self.assertEqual(rows["c1"].text(0), "1")

    def test_highlighting_keeps_the_active_condition_and_skips_unknown_ones(self):
        conditions = [
            Condition(uid=f"c{number}", name=str(number), ref_no=number)
            for number in range(1, 5)
        ]
        sidebar = self.sidebar(conditions)
        for uid in ("c2", "c3"):
            sidebar.tree.setCurrentItem(sidebar._condition_items[uid])
            sidebar.highlight_conditions({"c1", "c2", "c3", "c4"}, reveal=False)
            self.assertEqual(sidebar.get_active_condition_uid(), uid)
        for reveal in (True, False):
            sidebar.highlight_conditions({"gone"}, reveal=reveal)
            self.assertEqual(sidebar.get_selected_condition_uids(), [])

    def test_equal_ids_of_types_folders_and_conditions_are_not_mixed_up(self):
        sidebar = self.sidebar(
            [Condition(uid="7", name="Wall", ref_no=1, cdn_type_uid="7")],
            [BidConditionFolder(uid="7", name="Folder")],
        )
        self.allow(sidebar, *self.RIGHTS)
        edited = self.emitted(sidebar.edit_requested)
        condition = sidebar._condition_items["7"]
        with patch.object(sidebar.tree, "editItem") as edit:
            for row in (condition.parent(), sidebar._folder_items["7"]):
                for column in (0, 1):
                    sidebar.tree.itemDoubleClicked.emit(row, column)
            edit.assert_not_called()
        self.assertEqual(edited, [])
        sidebar.tree.itemDoubleClicked.emit(condition, 0)
        self.assertEqual(edited, [(["7"],)])

    def test_type_rows_can_not_be_selected_and_names_open_only_on_request(self):
        sidebar, rows = self.two_and_a_folder()
        self.assertFalse(rows["type"].flags() & Qt.ItemFlag.ItemIsSelectable)
        self.assertEqual(
            sidebar.tree.editTriggers(),
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers,
        )

    def test_a_menu_ignores_conditions_selected_with_a_folder_or_the_root(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        create = {"New Condition", "New Folder"}
        for target, expected in (
            ("f1", create | {"Delete", "Rename"}),
            ("root", create),
        ):
            with self.subTest(target):
                self.select(sidebar, rows, "c1", target)
                self.assertEqual(self.enabled_actions(sidebar, rows[target]), expected)
                self.assertNotIn(
                    "Set Layer", self.context_actions(sidebar, rows[target])
                )

    def test_two_selected_folders_can_be_deleted_but_not_renamed(self):
        sidebar = self.sidebar(
            folders=[
                BidConditionFolder(uid="f1", name="First"),
                BidConditionFolder(uid="f2", name="Second"),
            ]
        )
        self.allow(sidebar, "create_folder")
        self.select(sidebar, sidebar._folder_items, "f1", "f2")
        self.assertEqual(
            self.enabled_actions(sidebar, sidebar._folder_items["f1"]),
            {"New Folder", "Delete"},
        )
        sidebar.start_folder_edit("f1")
        sidebar.start_folder_edit("f2")
        self.assertEqual(
            [
                bool(item.flags() & Qt.ItemFlag.ItemIsEditable)
                for item in sidebar._folder_items.values()
            ],
            [True, False],
        )

    def test_grouping_changes_also_in_a_bid_without_a_name(self):
        condition = Condition(uid="c1", name="One", ref_no=1)
        sidebar = self.sidebar()
        sidebar.load_conditions({"c1": condition}, {}, "")
        self.assertEqual(self.root_shape(sidebar), [("(unassigned)", ["1"])])
        sidebar.set_group_by_type(False)
        self.assertEqual(self.root_shape(sidebar), ["1"])

    def test_a_right_click_below_the_rows_opens_no_menu(self):
        sidebar, _rows = self.two_and_a_folder()
        sidebar.resize(400, 400)
        with patch.object(conditions_sidebar_module, "exec_transient_menu") as menu:
            sidebar._on_context_menu(QtCore.QPoint(5, 5000))
        menu.assert_not_called()

    def test_the_context_menu_shows_the_shortcut_of_each_command(self):
        sidebar, rows = self.two_and_a_folder()
        actions = self.context_actions(sidebar, rows["c1"])
        create = {action.text(): action for action in actions["New"].menu().actions()}
        for action, key in (
            (create["Condition"], "add"),
            (create["Folder"], "new_folder"),
            (actions["Change Properties"], "edit"),
            (actions["Duplicate"], "duplicate"),
            (actions["Cut"], "cut"),
            (actions["Copy"], "copy"),
            (actions["Paste"], "paste"),
            (actions["Delete"], "delete"),
        ):
            with self.subTest(key):
                self.assertEqual(action.shortcut(), ShortcutManager.sequence(key))
                self.assertFalse(action.icon().isNull())
                self.assertFalse(action.isCheckable())

    def test_a_new_folder_is_named_once_the_panel_is_visible_and_enabled(self):
        for hidden, disabled, edited in (
            (False, False, True),
            (True, False, False),
            (False, True, False),
        ):
            with self.subTest(hidden=hidden, disabled=disabled):
                sidebar, _rows = self.two_and_a_folder()
                sidebar.set_create_folder_enabled(True)
                sidebar.setVisible(not hidden)
                sidebar.setEnabled(not disabled)
                sidebar.set_pending_folder_edit("f2")
                folder = BidConditionFolder(uid="f2", name="New")
                sidebar.load_conditions({}, {"f2": folder}, "Project")
                flags = sidebar._folder_items["f2"].flags()
                self.assertIs(bool(flags & Qt.ItemFlag.ItemIsEditable), edited)
        sidebar.set_pending_folder_edit("f3")
        sidebar.setEnabled(True)
        folder = BidConditionFolder(uid="f3", name="Next")
        sidebar.load_conditions({}, {"f3": folder}, "Project")
        flags = sidebar._folder_items["f3"].flags()
        self.assertTrue(flags & Qt.ItemFlag.ItemIsEditable)

    def test_the_clipboard_survives_keys_without_a_selection_or_in_a_text_field(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, *self.RIGHTS)
        pasted = self.emitted(sidebar.paste_requested)
        self.select(sidebar, rows, "c1")
        sidebar._copy_selected_conditions()
        self.select(sidebar, rows)
        sidebar._copy_selected_conditions()
        sidebar._cut_selected_conditions()
        self.select(sidebar, rows, "c2")
        field = QtWidgets.QLineEdit()
        self.addCleanup(delete, field)
        with patch.object(QtWidgets.QApplication, "focusWidget", return_value=field):
            sidebar._copy_selected_conditions()
            sidebar._cut_selected_conditions()
            sidebar._paste_copied_conditions(rows["f1"])
        self.assertEqual(pasted, [])
        sidebar._paste_copied_conditions(rows["f1"])
        ((uids, target),) = pasted
        self.assertEqual((uids, target["cut"]), (["c1"], False))

    def test_new_without_a_current_row_uses_the_selected_folder(self):
        sidebar, rows = self.two_and_a_folder()
        self.allow(sidebar, "create")
        created = self.emitted(sidebar.create_requested)
        rows["f1"].setSelected(True)
        sidebar.tree.setCurrentItem(
            None, 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
        )
        sidebar._new_btn.click()
        sidebar.tree.clearSelection()
        sidebar._new_btn.click()
        sidebar.tree.setCurrentItem(
            rows["f1"], 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
        )
        sidebar._new_btn.click()
        self.assertEqual(created, [("f1",), ("",), ("f1",)])

    def test_after_the_first_condition_is_deleted_the_next_is_selected(self):
        sidebar = self.sidebar(
            Condition(uid=f"c{number}", name=str(number), ref_no=number)
            for number in range(1, 5)
        )
        self.assertEqual(sidebar.condition_selection_after_delete(["c1"]), "c2")
        self.assertEqual(sidebar.condition_selection_after_delete(["c1", "c2"]), "c3")

    def test_a_closed_bid_can_not_be_reached_and_the_next_one_works(self):
        sidebar, _rows = self.two_and_a_folder()
        conditions, folders = sidebar._conditions, sidebar._folders
        sidebar.clear()
        sidebar.set_create_folder_enabled(True)
        sidebar.highlight_conditions({"c1"})
        sidebar.update_quantities({"c1": (1.0, 0, 0)})
        sidebar.start_folder_edit("f1")
        self.assertEqual(sidebar.get_selected_condition_uids(), [])
        sidebar.load_conditions(conditions, folders, "Project")
        sidebar.set_edit_enabled(True)
        renamed = self.emitted(sidebar.condition_renamed)
        sidebar._condition_items["c1"].setText(1, "New")
        self.assertEqual(renamed, [("c1", "New")])

    def test_a_menu_of_a_closed_bid_does_nothing_in_the_next_one(self):
        sidebar = self.sidebar([Condition(uid="c1", name="One", ref_no=1)])
        self.allow(sidebar, *self.RIGHTS)
        sidebar.tree.setCurrentItem(sidebar._condition_items["c1"])
        actions = self.context_actions(sidebar, sidebar._condition_items["c1"])
        deleted = self.emitted(sidebar.delete_requested)
        sidebar.clear()
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Of the next bid", ref_no=1)}, {}, "Next"
        )
        self.allow(sidebar, *self.RIGHTS)
        actions["Delete"].trigger()
        self.assertEqual(deleted, [])

    def test_a_reload_does_not_take_a_type_row_for_the_folder_with_its_id(self):
        sidebar = self.sidebar(
            [Condition(uid="1", name="Wall", ref_no=1, cdn_type_uid="7")],
            [BidConditionFolder(uid="7", name="Folder")],
        )
        self.allow(sidebar, *self.RIGHTS)
        created = self.emitted(sidebar.create_requested)
        condition = sidebar._condition_items["1"]
        condition.setSelected(True)
        sidebar.tree.setCurrentItem(
            condition.parent(), 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate
        )
        sidebar.load_conditions(sidebar._conditions, sidebar._folders, "Project")
        sidebar._new_btn.click()
        self.assertEqual(created, [("",)])

    def test_a_stored_name_with_outer_blanks_is_never_renamed_by_the_panel(self):
        sidebar = self.sidebar(
            [
                Condition(uid="c1", name=" Wall ", ref_no=1),
                Condition(uid="c2", name="Door", ref_no=2),
                Condition(uid="c3", name=" Roof ", ref_no=3, layer_visible=False),
            ]
        )
        renamed = self.emitted(sidebar.condition_renamed)
        lost = self.emitted(sidebar.typed_name_lost)
        item = sidebar._condition_items["c1"]
        sidebar.set_edit_enabled(True)
        with patch.object(
            conditions_sidebar_module,
            "get_app_disabled_text_color",
            return_value=QtGui.QColor("#123456"),
        ):
            sidebar.changeEvent(QtCore.QEvent(QtCore.QEvent.Type.PaletteChange))
        sidebar.update_quantities({"c1": (1.0, 2.0, 3.0)})
        sidebar.apply_layer_visibility_state(sidebar._conditions)
        with patch.object(conditions_sidebar_module, "show_warning") as warning:
            for typed in ("", "door"):
                item.setText(1, typed)
                self.assertEqual(item.text(1), " Wall ")
        self.assertEqual(warning.call_count, 1)
        self.assertEqual((renamed, lost), ([], []))
        sidebar.set_edit_enabled(False)
        item.setText(1, "New")
        self.assertEqual(item.text(1), " Wall ")
        self.assertEqual((renamed, lost), ([], [()]))

    def test_the_buttons_stand_in_order_under_the_tree_and_start_off(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        buttons = [
            getattr(sidebar, f"_{name}_btn")
            for name in ("new", "edit", "delete", "duplicate", "new_folder")
        ]
        self.assertFalse(any(button.isEnabled() for button in buttons))
        self.assertFalse(any(button.icon().isNull() for button in buttons))
        self.assertEqual(buttons[-1].toolTip(), CONDITIONS_SIDEBAR_TOOLTIP_NEW_FOLDER)
        sidebar.resize(400, 300)
        sidebar.show()
        self.app.processEvents()
        places = [b.mapTo(sidebar, QtCore.QPoint(0, 0)) for b in buttons]
        lefts = [place.x() for place in places]
        self.assertEqual(lefts, sorted(set(lefts)))
        tree = sidebar.tree
        bottom = tree.mapTo(sidebar, QtCore.QPoint(0, tree.height())).y()
        self.assertTrue(all(place.y() >= bottom for place in places))

    def test_a_finished_cut_is_completed_once(self):
        sidebar = self.sidebar(
            [
                Condition(uid=uid, name=uid, ref_no=ref_no)
                for ref_no, uid in enumerate(("c1", "c2", "c3"), 1)
            ]
        )
        sidebar.set_create_folder_enabled(True)
        sidebar.highlight_conditions({"c1", "c2"})
        sidebar._cut_selected_conditions()
        revision = sidebar._condition_clipboard_revision
        sidebar.complete_cut_paste(["c1"], revision)
        sidebar.complete_cut_paste(["c2"], revision)
        self.assertEqual(sidebar._current_copied_condition_uids(), ["c2"])
        sidebar.highlight_conditions({"c3"})
        sidebar._cut_selected_conditions()
        sidebar.complete_cut_paste(["c3"], revision)
        self.assertEqual(sidebar._current_copied_condition_uids(), ["c3"])


class ConditionsSidebarTypedNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def load(self, sidebar, names=(), *, conditions=True, folders=True, **values):
        names = {"c1": "Wall", "f1": "Rooms", **dict(names)}
        sidebar.load_conditions(
            {
                uid: Condition(uid=uid, name=name, ref_no=ref_no, **extra)
                for ref_no, (uid, name, extra) in enumerate(
                    (("c1", names["c1"], values), ("c2", "Door", {})), 1
                )
                if conditions or uid != "c1"
            },
            {
                uid: BidConditionFolder(uid=uid, name=name)
                for uid, name in (("f1", names["f1"]), ("f2", "Other"))
                if folders or uid != "f1"
            },
            "Project",
        )

    def typing(self, uid, text=None):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self.load(sidebar)
        sidebar.set_edit_enabled(True)
        sidebar.set_create_folder_enabled(True)
        sidebar.resize(400, 300)
        sidebar.show()
        self.app.processEvents()
        told = []
        sidebar.typed_name_lost.connect(lambda: told.append("lost"))
        sidebar.typed_name_dropped.connect(lambda: told.append("dropped"))
        for signal in (sidebar.condition_renamed, sidebar.folder_renamed):
            signal.connect(lambda *args: told.append(args))
        if uid == "f1":
            sidebar.start_folder_edit(uid)
        else:
            item = sidebar._condition_items[uid]
            sidebar.tree.setCurrentItem(item, 1)
            sidebar._on_item_double_clicked(item, 1)
        if text is not None:
            self.editor(sidebar).setText(text)
        return sidebar, told

    def editor(self, sidebar):
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        editors = [
            editor
            for editor in sidebar.tree.viewport().findChildren(QtWidgets.QLineEdit)
            if editor.isVisible()
        ]
        self.assertLessEqual(len(editors), 1)
        return editors[0] if editors else None

    def row_name(self, sidebar, uid):
        items = sidebar._folder_items if uid == "f1" else sidebar._condition_items
        return items[uid].text(0 if uid == "f1" else 1)

    def test_a_new_folder_that_is_saved_meanwhile_does_not_end_the_typing(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid, "Half typed")
                sidebar.set_pending_folder_edit("f2")
                self.app.processEvents()
                self.assertEqual(told, [])
                self.assertEqual(self.editor(sidebar).text(), "Half typed")
                self.load(sidebar)
                QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, [(uid, "Half typed")])

    def test_each_kind_of_name_is_kept_by_its_own_right(self):
        for uid, revoke in (
            ("c1", "set_edit_enabled"),
            ("f1", "set_create_folder_enabled"),
        ):
            for lost in (revoke, None):
                with self.subTest(uid, lost=lost):
                    sidebar, told = self.typing(uid, "New name")
                    for name in ("set_edit_enabled", "set_create_folder_enabled"):
                        getattr(sidebar, name)(
                            name != revoke if lost else name == revoke
                        )
                    self.load(sidebar)
                    self.assertEqual(told, ["lost"] if lost else [])
                    self.assertEqual(self.editor(sidebar) is None, bool(lost))

    def test_a_refresh_keeps_the_field_the_text_and_the_cursor(self):
        for uid in ("c1", "f1"):
            for text, anchor, cursor in (
                ("New \U0001f600 name", 2, 9),
                ("New \U0001f600 name", 9, 2),
                ("New name", 5, 5),
                ("New name", 0, 8),
                ("", 0, 0),
                (" ", 1, 1),
            ):
                with self.subTest(uid, text=text, anchor=anchor, cursor=cursor):
                    sidebar, told = self.typing(uid, text)
                    self.editor(sidebar).setSelection(anchor, cursor - anchor)
                    for _refresh in range(2):
                        self.load(sidebar)
                    editor = self.editor(sidebar)
                    self.assertEqual(editor.text(), text)
                    self.assertEqual(editor.cursorPosition(), cursor)
                    self.assertEqual(editor.selectionLength(), abs(cursor - anchor))
                    if anchor != cursor:
                        self.assertEqual(editor.selectionStart(), min(anchor, cursor))
                    self.assertIs(self.app.focusWidget(), editor)
                    self.assertEqual(told, [])

    def test_a_kept_name_is_saved_by_enter_and_given_up_by_escape(self):
        for uid in ("c1", "f1"):
            for names in ({}, {uid: "Renamed by Bob"}):
                for key, requested in (
                    (Qt.Key.Key_Return, [(uid, "New name")]),
                    (Qt.Key.Key_Escape, []),
                ):
                    with self.subTest(uid, names=names, key=key):
                        sidebar, told = self.typing(uid, "New name")
                        self.load(sidebar, names)
                        stored = self.row_name(sidebar, uid)
                        QTest.keyClick(self.editor(sidebar), key)
                        self.app.processEvents()
                        self.assertEqual(told, requested)
                        self.assertIsNone(self.editor(sidebar))
                        self.assertEqual(self.row_name(sidebar, uid), stored)
                        self.assertIsNone(sidebar._editing_folder)

    def test_a_refresh_by_the_save_itself_does_not_open_the_field_again(self):
        for uid in ("c1", "f1"):
            for saved in ({uid: "New name"}, {}):
                with self.subTest(uid, saved=saved):
                    sidebar, told = self.typing(uid, "New name")
                    for signal in (sidebar.condition_renamed, sidebar.folder_renamed):
                        signal.connect(
                            lambda *_args, panel=sidebar, names=saved: self.load(
                                panel, names
                            )
                        )
                    QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertIsNone(self.editor(sidebar))
                    self.assertEqual(told, [(uid, "New name")])

    def test_a_field_nobody_typed_in_shows_the_new_stored_name(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid)
                self.load(sidebar, {uid: "Renamed by Bob"})
                editor = self.editor(sidebar)
                self.assertEqual(editor.text(), "Renamed by Bob")
                self.assertEqual(editor.selectedText(), "Renamed by Bob")
                QTest.keyClick(editor, Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, [])

    def test_the_field_follows_a_condition_into_another_folder(self):
        sidebar, told = self.typing("c1", "New name")
        sidebar.collapse_all_folders()
        self.load(sidebar, folder_uid="f2")
        self.assertEqual(self.editor(sidebar).text(), "New name")
        self.assertTrue(sidebar._folder_items["f2"].isExpanded())
        row = sidebar.tree.visualItemRect(sidebar._condition_items["c1"])
        self.assertTrue(sidebar.tree.viewport().rect().contains(row.center()))
        self.assertEqual(told, [])

    def test_a_name_whose_row_can_not_be_edited_any_more_is_told_lost_once(self):
        cases = (
            ("c1", "deleted", {"conditions": False}, "dropped"),
            ("c1", "layer hidden", {"layer_visible": False}, "dropped"),
            ("c1", "right lost", {}, "lost"),
            ("f1", "deleted", {"folders": False}, "dropped"),
            ("f1", "right lost", {}, "lost"),
        )
        for uid, name, change, signal in cases:
            for text, lost in (("New", [signal]), ("  ", []), (None, [])):
                with self.subTest(uid, change=name, text=text):
                    sidebar, told = self.typing(uid, text)
                    if name == "right lost":
                        sidebar.set_edit_enabled(False)
                        sidebar.set_create_folder_enabled(False)
                    self.load(sidebar, **change)
                    self.assertEqual(told, lost)
                    self.assertIsNone(self.editor(sidebar))
                    self.assertIsNone(sidebar._editing_folder)
                    self.load(sidebar)
                    self.assertEqual(told, lost)

    def test_a_highlighted_condition_does_not_end_the_typing(self):
        for uid in ("c1", "f1"):
            for reveal in (False, True):
                with self.subTest(uid, reveal=reveal):
                    sidebar, told = self.typing(uid, "New name")
                    self.load(sidebar)
                    sidebar.highlight_conditions({"c2"}, reveal=reveal)
                    self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
                    self.load(sidebar)
                    self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
                    editor = self.editor(sidebar)
                    self.assertEqual(editor.text(), "New name")
                    QTest.keyClick(editor, Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(told, [(uid, "New name")])

    def right_click(self, sidebar, place, choose=None):
        viewport = sidebar.tree.viewport()
        menus = []

        def execute(menu, _position):
            menus.append(menu)
            if choose:
                (action,) = [a for a in menu.actions() if a.text() == choose]
                self.assertTrue(action.isEnabled())
                action.trigger()

        viewport.setAttribute(Qt.WidgetAttribute.WA_UnderMouse)
        with patch.object(conditions_sidebar_module, "exec_transient_menu", execute):
            QTest.mousePress(viewport, Qt.MouseButton.RightButton, pos=place)
            QTest.mouseRelease(viewport, Qt.MouseButton.RightButton, pos=place)
            self.app.sendEvent(
                viewport,
                QtGui.QContextMenuEvent(
                    QtGui.QContextMenuEvent.Reason.Mouse,
                    place,
                    viewport.mapToGlobal(place),
                ),
            )
            self.app.processEvents()
        return len(menus)

    def rows(self, sidebar):
        return {
            "project": sidebar.tree.topLevelItem(0),
            "type": sidebar._condition_items["c2"].parent(),
            "c1": sidebar._condition_items["c1"],
            "c2": sidebar._condition_items["c2"],
            "f1": sidebar._folder_items["f1"],
            "f2": sidebar._folder_items["f2"],
        }

    def place(self, sidebar, row):
        rect = sidebar.tree.visualItemRect(self.rows(sidebar)[row])
        return QtCore.QPoint(sidebar.tree.columnWidth(0) - 10, rect.center().y())

    def test_grouping_by_type_keeps_the_field_and_the_typed_text(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid, "Half typed")
                self.editor(sidebar).setSelection(2, 3)
                for enabled in (False, True):
                    sidebar.set_group_by_type(enabled)
                    self.app.processEvents()
                    self.assertEqual(told, [])
                    self.assertEqual(self.editor(sidebar).text(), "Half typed")
                    self.assertEqual(self.editor(sidebar).selectedText(), "lf ")
                QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, [(uid, "Half typed")])

    def test_grouping_by_type_tells_once_that_a_name_without_the_right_is_lost(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid, "Half typed")
                sidebar.set_edit_enabled(False)
                sidebar.set_create_folder_enabled(False)
                sidebar.set_group_by_type(False)
                sidebar.set_group_by_type(True)
                self.app.processEvents()
                self.assertEqual(told, ["lost"])
                self.assertIsNone(self.editor(sidebar))

    def test_grouping_by_type_from_the_row_menu_keeps_the_typed_name(self):
        for uid in ("c1", "f1"):
            for row in ("project", "type", "c1", "c2", "f1", "f2"):
                with self.subTest(uid, row=row):
                    sidebar, told = self.typing(uid, "Half typed")
                    self.editor(sidebar).setCursorPosition(4)
                    self.assertEqual(
                        self.right_click(
                            sidebar,
                            self.place(sidebar, row),
                            CONDITIONS_SIDEBAR_LABEL_GROUP_BY_TYPE,
                        ),
                        1,
                    )
                    self.assertFalse(sidebar.is_group_by_type_enabled())
                    editor = self.editor(sidebar)
                    self.assertEqual((told, editor.text()), ([], "Half typed"))
                    self.assertIs(self.app.focusWidget(), editor)
                    QTest.keyClicks(editor, "-")
                    QTest.keyClick(editor, Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(told, [(uid, "Half- typed")])

    def test_a_row_menu_that_is_left_or_not_offered_keeps_the_typed_name(self):
        for uid in ("c1", "f1"):
            for row, menus in (("c2", 1), (None, 0)):
                with self.subTest(uid, row=row):
                    sidebar, told = self.typing(uid, "Half typed")
                    place = (
                        self.place(sidebar, row)
                        if row
                        else sidebar.tree.viewport().rect().bottomLeft()
                        + QtCore.QPoint(5, -5)
                    )
                    self.assertEqual(self.right_click(sidebar, place), menus)
                    self.assertEqual(told, [])
                    self.assertIs(self.app.focusWidget(), self.editor(sidebar))
                    QTest.mouseClick(
                        sidebar.tree.viewport(),
                        Qt.MouseButton.LeftButton,
                        pos=self.place(sidebar, "c2"),
                    )
                    self.app.processEvents()
                    self.assertEqual(told, [(uid, "Half typed")])
                    self.assertIsNone(self.editor(sidebar))

    def test_a_right_press_released_outside_the_list_goes_on_with_the_typed_name(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid, "Half typed")
                viewport = sidebar.tree.viewport()
                viewport.setAttribute(Qt.WidgetAttribute.WA_UnderMouse)
                place = self.place(sidebar, "c2")
                QTest.mousePress(viewport, Qt.MouseButton.RightButton, pos=place)
                self.assertIsNot(self.app.focusWidget(), self.editor(sidebar))
                QTest.mouseRelease(
                    viewport, Qt.MouseButton.RightButton, pos=QtCore.QPoint(-50, 5)
                )
                self.assertEqual(told, [])
                self.assertIs(self.app.focusWidget(), self.editor(sidebar))
                QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=place)
                self.app.processEvents()
                self.assertEqual(told, [(uid, "Half typed")])
                self.assertIsNone(self.editor(sidebar))

    def test_a_right_press_selects_its_row_when_no_name_is_typed(self):
        sidebar, _told = self.typing("c1")
        QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Escape)
        self.app.processEvents()
        viewport = sidebar.tree.viewport()
        place = self.place(sidebar, "c2")
        QTest.mousePress(viewport, Qt.MouseButton.RightButton, pos=place)
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
        QTest.mouseRelease(viewport, Qt.MouseButton.RightButton, pos=place)

    def test_a_panel_deleted_under_its_row_menu_is_left_alone(self):
        sidebar = ConditionsSidebar(None)
        self.load(sidebar)
        place = sidebar.tree.visualItemRect(sidebar.tree.topLevelItem(0)).center()
        with patch.object(
            conditions_sidebar_module,
            "exec_transient_menu",
            side_effect=lambda *_args: delete(sidebar),
        ) as menu:
            sidebar._on_context_menu(place)
        menu.assert_called_once()

    def test_a_right_click_outside_the_rows_saves_the_typed_name(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid, "Half typed")
                QTest.mouseClick(
                    sidebar.tree.header().viewport(), Qt.MouseButton.RightButton
                )
                self.app.processEvents()
                self.assertEqual(told, [(uid, "Half typed")])
                self.assertIsNone(self.editor(sidebar))

    def test_renaming_another_row_from_the_menu_saves_the_typed_name_first(self):
        for uid, other in (("c1", "c2"), ("c1", "f2"), ("f1", "c2"), ("f1", "f2")):
            with self.subTest(uid, other=other):
                sidebar, told = self.typing(uid, "Typed")
                for signal in (sidebar.condition_renamed, sidebar.folder_renamed):
                    signal.connect(
                        lambda renamed, name, panel=sidebar: (
                            self.load(panel, {renamed: name}),
                            panel.highlight_conditions({"c1"}),
                        )
                    )
                self.right_click(
                    sidebar,
                    self.place(sidebar, other),
                    CONDITIONS_SIDEBAR_LABEL_RENAME,
                )
                self.assertEqual(told, [(uid, "Typed")])
                editor = self.editor(sidebar)
                self.assertEqual(editor.text(), {"c2": "Door", "f2": "Other"}[other])
                self.assertIs(self.app.focusWidget(), editor)
                editor.setText("Second")
                QTest.keyClick(editor, Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, [(uid, "Typed"), (other, "Second")])

    def test_renaming_the_typed_row_from_its_menu_goes_on_with_the_typed_name(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid, "Half typed")
                self.right_click(
                    sidebar, self.place(sidebar, uid), CONDITIONS_SIDEBAR_LABEL_RENAME
                )
                self.assertEqual(told, [])
                self.assertEqual(self.editor(sidebar).text(), "Half typed")

    def test_the_row_menu_works_on_its_row_while_another_name_is_typed(self):
        sidebar, told = self.typing("c1", "Half typed")
        sidebar.set_delete_enabled(True)
        sidebar.set_duplicate_enabled(True)
        sidebar.set_copy_enabled(True)
        deleted, pasted = [], []
        sidebar.delete_requested.connect(deleted.append)
        sidebar.paste_requested.connect(lambda uids, _target: pasted.append(uids))
        for label in (
            CONDITIONS_SIDEBAR_LABEL_COPY,
            CONDITIONS_SIDEBAR_LABEL_PASTE,
            CONDITIONS_SIDEBAR_LABEL_DELETE,
        ):
            self.right_click(sidebar, self.place(sidebar, "c2"), label)
        self.assertEqual((deleted, pasted), ([["c2"]], [["c2"]]))
        self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
        self.assertEqual((told, self.editor(sidebar).text()), ([], "Half typed"))

    def test_a_field_lives_until_its_taken_name_is_told_and_is_deleted_then(self):
        for end in (
            self.load,
            ConditionsSidebar.clear,
            ConditionsSidebar.close,
        ):
            with self.subTest(end=end.__name__):
                sidebar, told = self.typing("c1", "Door")
                editor = self.editor(sidebar)
                watch = DeletionWatch(editor)

                def meanwhile(*_args, panel=sidebar, end=end, watch=watch, **_kw):
                    end(panel)
                    watch.run_events_as_an_open_message()

                with patch.object(
                    conditions_sidebar_module, "show_warning", side_effect=meanwhile
                ) as warning:
                    QTest.keyClick(editor, Qt.Key.Key_Return)
                    self.app.processEvents()
                warning.assert_called_once()
                self.assertFalse(watch.deleted)
                self.assertIsNone(self.editor(sidebar))
                self.assertFalse(isValid(editor))
                self.assertEqual(told, [])

    def test_a_name_typed_after_a_refresh_under_the_message_of_a_taken_name_is_saved(
        self,
    ):
        for uid, taken in (("c1", "Door"), ("f1", "Other")):
            for refreshes in (0, 1, 2):
                with self.subTest(uid, refreshes=refreshes):
                    sidebar, told = self.typing(uid, taken)
                    stored = self.row_name(sidebar, uid)

                    def refresh(*_args, panel=sidebar, count=refreshes, **_kwargs):
                        for _refresh in range(count):
                            self.load(panel)

                    with (
                        patch.object(
                            conditions_sidebar_module,
                            "show_warning",
                            side_effect=refresh,
                        ) as warning,
                        patch("sys.excepthook") as unhandled,
                    ):
                        QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                        self.app.processEvents()
                    warning.assert_called_once()
                    unhandled.assert_not_called()
                    self.assertIsNone(self.editor(sidebar))
                    self.assertEqual(self.row_name(sidebar, uid), stored)
                    if uid == "f1":
                        sidebar.start_folder_edit(uid)
                    else:
                        item = sidebar._condition_items[uid]
                        sidebar.tree.setCurrentItem(item, 1)
                        sidebar._on_item_double_clicked(item, 1)
                    self.editor(sidebar).setText("Walls 2")
                    QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(told, [(uid, "Walls 2")])

    def test_a_new_folder_shown_under_the_message_of_a_taken_name_can_be_named(self):
        for uid, taken in (("c1", "Door"), ("f1", "Other")):
            for awaited in (True, False):
                with self.subTest(uid, awaited=awaited):
                    sidebar, told = self.typing(uid, taken)

                    def folder_saved(*_args, panel=sidebar, awaited=awaited, **_kwargs):
                        if awaited:
                            panel.set_pending_folder_edit("new")
                        panel.load_conditions(
                            dict(panel._conditions),
                            {
                                **panel._folders,
                                "new": BidConditionFolder(uid="new", name="New"),
                            },
                            "Project",
                        )
                        if not awaited:
                            panel.set_pending_folder_edit("new")

                    with patch.object(
                        conditions_sidebar_module,
                        "show_warning",
                        side_effect=folder_saved,
                    ) as warning:
                        QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                        self.app.processEvents()
                    warning.assert_called_once()
                    self.assertEqual(self.editor(sidebar).text(), "New")
                    self.editor(sidebar).setText("Walls 2")
                    QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(told, [("new", "Walls 2")])

    def test_the_tab_key_ends_a_folder_name_like_enter_and_opens_no_other_field(self):
        warning = self.enterContext(
            patch.object(conditions_sidebar_module, "show_warning")
        )
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            for grouped in (True, False):
                for name, answer in (
                    ("Typed", [("f1", "Typed")]),
                    ("Other", []),
                    ("", []),
                    ("Rooms", []),
                ):
                    with self.subTest(key=key, grouped=grouped, name=name):
                        warning.reset_mock()
                        sidebar, told = self.typing("f1", name)
                        self.load(sidebar, folder_uid="f2")
                        sidebar.set_group_by_type(grouped)
                        sidebar.tree.expandAll()
                        QTest.keyClick(self.editor(sidebar), key)
                        self.app.processEvents()
                        self.assertEqual(told, answer)
                        self.assertEqual(warning.call_count, int(name == "Other"))
                        self.assertEqual(self.row_name(sidebar, "f1"), "Rooms")
                        self.assertIsNone(self.editor(sidebar))

    def test_the_tab_key_saves_a_condition_name_and_opens_the_next_one(self):
        sidebar, told = self.typing("c1", "Typed")
        QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Tab)
        self.app.processEvents()
        self.assertEqual(told, [("c1", "Typed")])
        self.assertEqual(self.editor(sidebar).text(), "Door")

    def test_no_number_field_opens_after_a_condition_name_is_left_with_the_tab_key(
        self,
    ):
        for name, answer in (("Typed", [("c1", "Typed")]), ("Door", [])):
            for key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                for grouped in (True, False):
                    with self.subTest(name=name, key=key, grouped=grouped):
                        sidebar, told = self.typing("c1", name)
                        sidebar.set_group_by_type(grouped)
                        sidebar.tree.expandAll()

                        def refresh(*_args, panel=sidebar, **_kwargs):
                            self.load(panel)

                        sidebar.condition_renamed.connect(refresh)
                        with patch.object(
                            conditions_sidebar_module,
                            "show_warning",
                            side_effect=refresh,
                        ):
                            QTest.keyClick(self.editor(sidebar), key)
                            self.app.processEvents()
                        self.assertEqual(told, answer)
                        self.assertIsNone(self.editor(sidebar))

    def test_an_awaited_new_folder_or_condition_does_not_end_the_typing(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, told = self.typing(uid, "New name")
                sidebar._pending_folder_edit_uid = "f2"
                sidebar._pending_condition_select_uid = "c2"
                self.load(sidebar)
                self.assertEqual(self.editor(sidebar).text(), "New name")
                self.assertEqual(sidebar.get_selected_condition_uids(), ["c2"])
                self.assertIsNone(sidebar._pending_folder_edit_uid)
                QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, [(uid, "New name")])

    def test_a_changed_layer_does_not_overwrite_the_typed_name(self):
        for visible, told_at_enter in (
            (True, [("c1", "New name")]),
            (False, ["dropped"]),
        ):
            with self.subTest(visible=visible):
                sidebar, told = self.typing("c1", "New name")
                conditions = dict(sidebar._conditions)
                conditions["c1"] = Condition(
                    uid="c1", name="Wall", ref_no=1, layer_visible=visible
                )
                sidebar.apply_layer_visibility_state(conditions)
                self.assertEqual(self.editor(sidebar).text(), "New name")
                self.assertEqual(told, [])
                QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, told_at_enter)
                self.assertEqual(self.row_name(sidebar, "c1"), "Wall")

    def test_an_emptied_panel_tells_once_that_the_typed_name_is_lost(self):
        for uid in ("c1", "f1"):
            for text, lost in (("New", ["dropped"]), ("  ", []), (None, [])):
                with self.subTest(uid, text=text):
                    sidebar, told = self.typing(uid, text)
                    sidebar.clear()
                    sidebar.clear()
                    self.load(sidebar)
                    self.app.processEvents()
                    self.assertEqual(told, lost)
                    self.assertIsNone(self.editor(sidebar))

    def test_a_name_already_taken_is_told_as_a_check_of_the_typed_value(self):
        for uid, taken in (("c1", "door"), ("f1", "other")):
            with (
                self.subTest(uid),
                patch(
                    "ost_visualizer.presentation.components.conditions_sidebar.show_warning"
                ) as warning,
            ):
                sidebar, told = self.typing(uid, taken)
                QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(warning.call_count, 1)
                self.assertIs(warning.call_args.kwargs["validation"], True)
                self.assertEqual(told, [])

    def test_drawing_a_stored_name_with_outer_blanks_never_renames_it(self):
        sidebar, told = self.typing("c2")
        self.load(sidebar, {"c1": " Wall "})
        hidden = Condition(uid="c1", name=" Wall ", ref_no=1, layer_visible=False)
        shown = Condition(uid="c1", name=" Wall ", ref_no=1)
        for conditions in (hidden, shown, hidden):
            sidebar.apply_layer_visibility_state({"c1": conditions})
        with patch(
            "ost_visualizer.presentation.components.conditions_sidebar.get_app_disabled_text_color",
            return_value=QtGui.QColor("#123456"),
        ):
            sidebar.changeEvent(QtCore.QEvent(QtCore.QEvent.Type.PaletteChange))
        self.assertEqual(told, [])
        self.assertEqual(self.row_name(sidebar, "c1"), " Wall ")

    def test_a_folder_opened_for_its_name_is_the_selected_row_in_view(self):
        sidebar, _told = self.typing("c2")
        folders = {
            f"f{n}": BidConditionFolder(uid=f"f{n}", name=f"Folder {n:02}")
            for n in range(60)
        }
        sidebar.load_conditions(
            {"c1": Condition(uid="c1", name="Wall", ref_no=1)}, folders, "Project"
        )
        sidebar.highlight_conditions({"c1"})
        self.app.processEvents()
        sidebar.start_folder_edit("f50")
        self.assertEqual(sidebar._selected_folder_uids, ["f50"])
        self.assertEqual(sidebar.get_selected_condition_uids(), [])
        self.assertIsNotNone(self.editor(sidebar))
        QTest.keyClick(self.editor(sidebar), Qt.Key.Key_Escape)
        self.app.processEvents()
        sidebar.tree.verticalScrollBar().setValue(0)
        self.app.processEvents()
        sidebar.start_folder_edit("f50")
        field = self.editor(sidebar)
        self.assertTrue(
            sidebar.tree.viewport().rect().contains(field.geometry().center())
        )

    def test_a_cleared_panel_has_no_selection_and_forgets_its_folders(self):
        for uid in ("c1", "f1"):
            with self.subTest(uid):
                sidebar, _told = self.typing("c2")
                sidebar.set_delete_enabled(True)
                sidebar.set_duplicate_enabled(True)
                items = (
                    sidebar._folder_items if uid == "f1" else sidebar._condition_items
                )
                sidebar.tree.setCurrentItem(items[uid])
                sidebar.clear()
                self.assertEqual(sidebar.get_selected_condition_uids(), [])
                self.assertEqual(sidebar._selected_folder_uids, [])
                buttons = sidebar.findChildren(QtWidgets.QPushButton)
                self.assertFalse(any(b.isEnabled() for b in buttons))
                sidebar.set_group_by_type(not sidebar.is_group_by_type_enabled())
                self.assertEqual(sidebar._folder_items, {})

    def test_the_project_folder_and_type_names_use_the_whole_row(self):
        sidebar, _told = self.typing("c2")
        sidebar.set_group_by_type(True)
        root = sidebar.tree.topLevelItem(0)
        folder = sidebar._folder_items["f1"]
        group = sidebar._condition_items["c1"].parent()
        for item in (root, folder, group):
            self.assertTrue(item.isFirstColumnSpanned(), item.text(0))
        self.assertFalse(sidebar._condition_items["c1"].isFirstColumnSpanned())


class ConditionsSidebarOpenTypeGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def load(self, sidebar, project="Project"):
        sidebar.load_conditions(
            {
                uid: Condition(
                    uid=uid,
                    name=uid,
                    ref_no=ref_no,
                    cdn_type_uid=type_uid,
                    cdn_type_name=type_uid or "",
                    folder_uid=folder_uid,
                )
                for ref_no, (uid, type_uid, folder_uid) in enumerate(
                    (
                        ("c1", "Post", None),
                        ("c2", "Beam", None),
                        ("c3", None, None),
                        ("c4", "Post", "f1"),
                    ),
                    1,
                )
            },
            {"f1": BidConditionFolder(uid="f1", name="Rooms")},
            project,
        )

    def sidebar(self):
        sidebar = ConditionsSidebar(None)
        self.addCleanup(delete, sidebar)
        self.load(sidebar)
        return sidebar

    def group(self, sidebar, condition_uid):
        return sidebar._condition_items[condition_uid].parent()

    def open_groups(self, sidebar):
        return {
            uid
            for uid in ("c1", "c2", "c3", "c4")
            if self.group(sidebar, uid).isExpanded()
        }

    def test_group_by_type_off_and_on_keeps_the_open_groups_open(self):
        for closed in ((), ("c1",), ("c2", "c3"), ("c4",), ("c1", "c2", "c3", "c4")):
            with self.subTest(closed=closed):
                sidebar = self.sidebar()
                for uid in closed:
                    self.group(sidebar, uid).setExpanded(False)
                kept = {"c1", "c2", "c3", "c4"} - set(closed)
                for _again in range(2):
                    sidebar.set_group_by_type(False)
                    self.load(sidebar)
                    sidebar.set_group_by_type(True)
                    self.assertEqual(self.open_groups(sidebar), kept)

    def test_a_group_closed_later_stays_closed_at_the_next_refresh(self):
        sidebar = self.sidebar()
        sidebar.set_group_by_type(False)
        sidebar.set_group_by_type(True)
        self.group(sidebar, "c1").setExpanded(False)
        self.load(sidebar)
        self.assertEqual(self.open_groups(sidebar), {"c2", "c3", "c4"})

    def test_the_open_groups_of_another_project_are_forgotten(self):
        sidebar = self.sidebar()
        sidebar.set_group_by_type(False)
        self.load(sidebar, "Other")
        sidebar.set_group_by_type(True)
        self.assertEqual(self.open_groups(sidebar), set())

    def test_another_bid_of_the_same_name_does_not_get_the_open_groups(self):
        sidebar = self.sidebar()
        sidebar.set_group_by_type(False)
        sidebar.clear()
        self.load(sidebar)
        sidebar.set_group_by_type(True)
        self.assertEqual(self.open_groups(sidebar), set())

    def test_a_folder_closed_without_groups_stays_closed(self):
        sidebar = self.sidebar()
        sidebar.set_group_by_type(False)
        sidebar.collapse_all_folders()
        self.load(sidebar)
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        sidebar.set_group_by_type(True)
        self.assertFalse(sidebar._folder_items["f1"].isExpanded())
        self.assertEqual(self.open_groups(sidebar), {"c1", "c2", "c3", "c4"})


class ConditionFolderContinuationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_pending_folder_editor_does_not_survive_owner_transition(self):
        for transition in (
            "current",
            "hide",
            "close",
            "reopen",
            "disable",
            "reenable",
            "access",
            "clear",
            "repeat",
        ):
            with self.subTest(transition=transition):
                sidebar = ConditionsSidebar(None)
                try:
                    sidebar.load_conditions({}, {}, "Project")
                    sidebar.set_create_folder_enabled(True)
                    sidebar.show()
                    self.app.processEvents()
                    sidebar.set_pending_folder_edit("new")
                    if transition == "repeat":
                        sidebar.set_pending_folder_edit("new")
                    elif transition in ("hide", "reopen"):
                        sidebar.hide()
                        if transition == "reopen":
                            sidebar.show()
                    elif transition == "close":
                        sidebar.close()
                    elif transition in ("disable", "reenable"):
                        sidebar.setEnabled(False)
                        if transition == "reenable":
                            sidebar.setEnabled(True)
                    elif transition == "access":
                        sidebar.set_create_folder_enabled(False)
                    elif transition == "clear":
                        sidebar.clear()
                        sidebar.set_create_folder_enabled(True)
                    with patch.object(
                        sidebar.tree, "editItem", wraps=sidebar.tree.editItem
                    ) as edit:
                        sidebar.load_conditions(
                            {},
                            {"new": BidConditionFolder(uid="new", name="New")},
                            "Project",
                        )
                        self.assertEqual(
                            edit.call_count, int(transition in ("current", "repeat"))
                        )
                        self.assertIsNone(sidebar._pending_folder_edit_uid)
                        if transition in ("current", "repeat"):
                            self.assertEqual(sidebar._editing_folder[1], "new")
                        else:
                            self.assertIsNone(sidebar._editing_folder)
                finally:
                    sidebar.close()
                    delete(sidebar)


class ConditionsSidebarReactivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_hidden_condition_refresh_preserves_valid_selection_and_current_row(self):
        for change in ("rename", "delete_current", "delete_all"):
            with self.subTest(change=change):
                sidebar = ConditionsSidebar(None)
                try:
                    conditions = {
                        uid: Condition(uid=uid, name=uid, ref_no=int(uid))
                        for uid in ("3", "5", "7")
                    }
                    sidebar.load_conditions(conditions, {}, "Project")
                    sidebar.resize(500, 300)
                    sidebar.show()
                    self.app.processEvents()
                    sidebar.tree.setCurrentItem(sidebar._condition_items["3"])
                    sidebar._condition_items["5"].setSelected(True)
                    sidebar.tree.setCurrentItem(
                        sidebar._condition_items["5"],
                        0,
                        QtCore.QItemSelectionModel.SelectionFlag.NoUpdate,
                    )
                    sidebar.hide()
                    surviving = (
                        ("3", "5", "7")
                        if change == "rename"
                        else (("3", "7") if change == "delete_current" else ("7",))
                    )
                    refreshed = {
                        uid: Condition(uid=uid, name="Updated " + uid, ref_no=int(uid))
                        for uid in surviving
                    }
                    with patch.object(
                        sidebar, "_rebuild_tree", wraps=sidebar._rebuild_tree
                    ) as rebuild:
                        sidebar.load_conditions(refreshed, {}, "Project")
                        sidebar.show()
                        self.app.processEvents()
                        self.assertEqual(rebuild.call_count, 1)
                    expected = (
                        {"3", "5"}
                        if change == "rename"
                        else ({"3"} if change == "delete_current" else set())
                    )
                    self.assertEqual(
                        set(sidebar.get_selected_condition_uids()), expected
                    )
                    self.assertEqual(
                        sorted(sidebar._condition_items), sorted(surviving)
                    )
                    current = sidebar.tree.currentItem()
                    if change == "rename":
                        self.assertIs(current, sidebar._condition_items["5"])
                        self.assertEqual(current.text(1), "Updated 5")
                    else:
                        self.assertIsNone(current)
                    self.assertIs(sidebar._conditions, refreshed)
                finally:
                    sidebar.close()
                    delete(sidebar)

    def test_hidden_refresh_keeps_folder_current_without_losing_condition_selection(
        self,
    ):
        sidebar = ConditionsSidebar(None)
        try:
            sidebar.load_conditions(
                {"same": Condition(uid="same", name="Condition")},
                {"same": BidConditionFolder(uid="same", name="Folder")},
                "Project",
            )
            sidebar.show()
            self.app.processEvents()
            sidebar.tree.setCurrentItem(sidebar._condition_items["same"])
            sidebar._folder_items["same"].setSelected(True)
            sidebar.tree.setCurrentItem(
                sidebar._folder_items["same"],
                0,
                QtCore.QItemSelectionModel.SelectionFlag.NoUpdate,
            )
            sidebar.hide()
            sidebar.load_conditions(
                {"same": Condition(uid="same", name="New Condition")},
                {
                    "same": BidConditionFolder(
                        uid="same", name=COVER_SHEET_DIALOG_LABEL_NEW_FOLDER
                    )
                },
                "Project",
            )
            sidebar.show()
            self.app.processEvents()
            self.assertEqual(sidebar.get_selected_condition_uids(), ["same"])
            self.assertTrue(sidebar._folder_items["same"].isSelected())
            self.assertIs(sidebar.tree.currentItem(), sidebar._folder_items["same"])
            self.assertEqual(
                sidebar.tree.currentItem().text(0), COVER_SHEET_DIALOG_LABEL_NEW_FOLDER
            )
        finally:
            sidebar.close()
            delete(sidebar)


class ConditionsSidebarUnusedRowsTests(unittest.TestCase):
    def setUp(self):
        _app()
        self.service = ConditionSummaryService()
        self.condition = Condition(
            uid="c1",
            name="Fdn1",
            condition_type=Condition.TYPE_COUNT,
            height=24.0,
            color_fill=0x336699,
            cdn_type_uid="t1",
            cdn_type_name="AB - Spread Interior FTG",
            uom1=UOM_EACH,
            calc_type1=CALC_COUNT,
            ref_no=1,
        )
        self.conditions = {"c1": self.condition}
        self.pages = [Page(uid="p1", name="S-100.pdf", sequence=1)]
        self.areas = [
            BidArea(uid="a1", bid_uid="b1", parent_uid="", name="L-0 FDN", sequence=1),
            BidArea(uid="a2", bid_uid="b1", parent_uid="", name="L-2 FDN", sequence=2),
        ]
        self.takeoffs = [
            Takeoff(uid="tk1", condition_uid="c1", page_uid="p1", area_uid="a1"),
            Takeoff(uid="tk2", condition_uid="c1", page_uid="p1", area_uid="a2"),
        ]
        self.tab = ConditionSummaryTab(
            None,
            uom_label_fn=lambda code: "EA" if code == UOM_EACH else "",
            copy_allowed_fn=lambda: True,
            delete_allowed_fn=lambda: True,
        )
        self.header_controller = _attach_summary_header(self.tab)

    def tearDown(self):
        self.tab.deleteLater()

    def test_conditions_sidebar_still_shows_unused_conditions(self):
        sidebar = ConditionsSidebar(None, uom_label_fn=lambda _code: "")
        try:
            sidebar.load_conditions(
                {
                    "c1": self.condition,
                    "unused": Condition(uid="unused", name="Unused", ref_no=2),
                },
                {},
                "Project",
            )
            self.assertEqual(
                set(sidebar.collect_ordered_condition_uids()), {"c1", "unused"}
            )
            root = sidebar.tree.topLevelItem(0)
            groups = {
                root.child(index).text(0): root.child(index).child(0).text(1)
                for index in range(root.childCount())
            }
            self.assertEqual(
                groups, {"AB - Spread Interior FTG": "Fdn1", "(unassigned)": "Unused"}
            )
            # The Summary projection of the same data has no row for the Condition
            # without takeoffs; only the sidebar lists it.
            summary_root = self.service.build_summary(
                conditions={
                    "c1": self.condition,
                    "unused": sidebar._conditions["unused"],
                },
                folders={},
                takeoffs=self.takeoffs,
                pages=self.pages,
                areas=self.areas,
                grouping=ConditionSummaryGrouping(by_type=True),
            )
            self.tab.load_summary(summary_root, ConditionSummaryGrouping(by_type=True))
            summary_names = {
                item.text(1)
                for index in range(self.tab.tree.topLevelItemCount())
                for item in _flatten_tree_item(self.tab.tree.topLevelItem(index))
            }
            self.assertIn("Fdn1", summary_names)
            self.assertNotIn("Unused", summary_names)
        finally:
            sidebar.deleteLater()


class ConditionsSidebarZeroQuantityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_zero_remaining_quantity_keeps_the_condition_uom_visible(self):
        sidebar = ConditionsSidebar(
            None, uom_label_fn=lambda code: {7: "EA"}.get(code, "")
        )
        condition = Condition(uid="condition-1", name="Concrete", uom1=7)
        try:
            sidebar.load_conditions(
                {condition.uid: condition}, {}, "Bid", grayscale=False
            )
            sidebar.update_quantities({})
            item = sidebar._condition_items[condition.uid]
            self.assertEqual(item.text(2), "0 EA")
            self.assertEqual(item.data(2, conditions_sidebar_module._SORT_ROLE), 0.0)
            sidebar.update_quantities({condition.uid: (4.0, 0.0, 0.0)})
            self.assertEqual(item.text(2), "4 EA")
            sidebar.update_quantities({})
            self.assertEqual(item.text(2), "0 EA")
        finally:
            sidebar.deleteLater()

    def test_partial_quantity_update_leaves_unlisted_conditions_untouched(self):
        sidebar = ConditionsSidebar(
            None, uom_label_fn=lambda code: {7: "EA"}.get(code, "")
        )
        first = Condition(uid="c1", name="First", ref_no=1, uom1=7)
        second = Condition(uid="c2", name="Second", ref_no=2, uom1=7)
        try:
            sidebar.load_conditions({"c1": first, "c2": second}, {}, "Bid")
            sidebar.update_quantities({"c1": (1.0, 0.0, 0.0), "c2": (2.0, 0.0, 0.0)})
            sidebar.update_quantities({"c1": (5.0, 0.0, 0.0)}, partial=True)
            self.assertEqual(sidebar._condition_items["c1"].text(2), "5 EA")
            self.assertEqual(sidebar._condition_items["c2"].text(2), "2 EA")
            sidebar.update_quantities({"unknown": (9.0, 0.0, 0.0)}, partial=True)
            self.assertEqual(sidebar._condition_items["c2"].text(2), "2 EA")
            sidebar.update_quantities({"c1": (6.0, 0.0, 0.0)})
            self.assertEqual(sidebar._condition_items["c1"].text(2), "6 EA")
            self.assertEqual(sidebar._condition_items["c2"].text(2), "0 EA")
        finally:
            sidebar.deleteLater()


_REVEAL_BAND_WIDTHS = tuple(range(342, 355))
_REVEAL_BAND_HEIGHTS = (240, 263, 300, 333)


def _numbered_conditions(count=80):
    return {
        f"c{index}": Condition(uid=f"c{index}", name=f"Condition {index}", ref_no=index)
        for index in range(1, count + 1)
    }


def _shown_sidebar(app, width, height):
    host = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    sidebar = ConditionsSidebar(host)
    layout.addWidget(sidebar)
    host.resize(width, height)
    host.show()
    app.processEvents()
    sidebar.load_conditions(_numbered_conditions(), {}, "Project")
    app.processEvents()
    return host, sidebar


def _row_clip(sidebar, uid):
    rect = sidebar.tree.visualItemRect(sidebar._condition_items[uid])
    viewport = sidebar.tree.viewport().rect()
    return (
        max(0, viewport.top() - rect.top()),
        max(0, rect.bottom() - viewport.bottom()),
    )


def _clipped_rows_in_width_band():
    app = _app()
    clipped = []
    for width in _REVEAL_BAND_WIDTHS:
        for height in _REVEAL_BAND_HEIGHTS:
            host, sidebar = _shown_sidebar(app, width, height)
            try:
                sidebar.tree.verticalScrollBar().setValue(0)
                app.processEvents()
                sidebar.load_conditions(_numbered_conditions(), {}, "Project")
                sidebar.highlight_conditions({"c70"})
                for _ in range(3):
                    app.processEvents()
                above, below = _row_clip(sidebar, "c70")
                if above or below:
                    clipped.append((width, height, above, below))
            finally:
                host.close()
                delete(host)
    return {
        "device_pixel_ratio": app.primaryScreen().devicePixelRatio(),
        "clipped": clipped,
    }


class ConditionsSidebarRevealGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _sidebar(self, width, height):
        host, sidebar = _shown_sidebar(self.app, width, height)
        self.addCleanup(lambda: (host.close(), delete(host)))
        return sidebar

    def test_highlighting_a_fully_visible_row_in_a_narrow_sidebar_does_not_scroll(self):
        sidebar = self._sidebar(260, 300)
        tree = sidebar.tree
        self.assertGreater(tree.header().length(), tree.viewport().width())
        tree.verticalScrollBar().setValue(30)
        self.app.processEvents()
        self.assertEqual(_row_clip(sidebar, "c34"), (0, 0))
        sidebar.highlight_conditions({"c34"})
        self.app.processEvents()
        self.assertEqual(tree.verticalScrollBar().value(), 30)
        self.assertIs(tree.currentItem(), sidebar._condition_items["c34"])

    def test_previous_onto_a_visible_row_from_the_bottom_row_does_not_scroll(self):
        sidebar = self._sidebar(260, 300)
        tree = sidebar.tree
        tree.verticalScrollBar().setValue(0)
        sidebar.highlight_conditions({"c60"})
        self.app.processEvents()
        revealed = tree.verticalScrollBar().value()
        self.assertGreater(revealed, 0)
        self.assertEqual(_row_clip(sidebar, "c60"), (0, 0))
        for uid in ("c59", "c58", "c57"):
            sidebar.highlight_conditions({uid})
            self.app.processEvents()
            self.assertEqual(tree.verticalScrollBar().value(), revealed, uid)

    def test_rows_touching_the_top_or_bottom_edge_count_as_fully_visible(self):
        for width, height in ((260, 281), (420, 287), (352, 333)):
            with self.subTest(width=width, height=height):
                sidebar = self._sidebar(width, height)
                tree = sidebar.tree
                tree.verticalScrollBar().setValue(20)
                self.app.processEvents()
                viewport = tree.viewport().rect()
                edge_rows = [
                    uid
                    for uid, item in sidebar._condition_items.items()
                    if tree.visualItemRect(item).top() == viewport.top()
                    or tree.visualItemRect(item).bottom() == viewport.bottom()
                ]
                self.assertTrue(edge_rows)
                for uid in edge_rows:
                    sidebar.highlight_conditions({uid})
                    self.app.processEvents()
                    self.assertEqual(tree.verticalScrollBar().value(), 20, uid)

    def test_a_partly_visible_row_scrolls_only_until_it_is_whole(self):
        sidebar = self._sidebar(260, 300)
        tree = sidebar.tree
        tree.verticalScrollBar().setValue(10)
        self.app.processEvents()
        above, below = _row_clip(sidebar, "c20")
        self.assertEqual(above, 0)
        self.assertGreater(below, 0)
        sidebar.highlight_conditions({"c20"})
        self.app.processEvents()
        self.assertEqual(_row_clip(sidebar, "c20"), (0, 0))
        self.assertEqual(tree.verticalScrollBar().value(), 11)

    def test_reveal_after_a_rebuild_leaves_the_whole_row_visible_once_settled(self):
        sidebar = self._sidebar(352, 333)
        tree = sidebar.tree
        self.assertTrue(tree.horizontalScrollBar().isVisible())
        tree.verticalScrollBar().setValue(0)
        self.app.processEvents()
        sidebar.load_conditions(_numbered_conditions(), {}, "Project")
        sidebar.highlight_conditions({"c70"})
        for _ in range(3):
            self.app.processEvents()
        self.assertTrue(tree.horizontalScrollBar().isVisible())
        self.assertEqual(_row_clip(sidebar, "c70"), (0, 0))

    def test_no_revealed_row_is_clipped_across_the_scrollbar_width_band(self):
        report = _clipped_rows_in_width_band()
        self.assertEqual(report["clipped"], [])

    def test_no_revealed_row_is_clipped_across_the_band_at_125_and_150_percent(self):

        root = Path(__file__).resolve().parents[3]
        script = (
            "import json\n"
            "import tests.presentation.components.test_conditions_sidebar as m\n"
            "print('REPORT ' + json.dumps(m._clipped_rows_in_width_band()))\n"
        )
        for scale in ("1.25", "1.5"):
            with self.subTest(scale=scale):
                result = subprocess.run(
                    [sys.executable, "-B", "-c", script],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    env=isolated_child_environment(
                        self,
                        QT_QPA_PLATFORM="offscreen",
                        QT_SCALE_FACTOR=scale,
                        PYTHONDONTWRITEBYTECODE="1",
                    ),
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                line = next(
                    line
                    for line in result.stdout.splitlines()
                    if line.startswith("REPORT ")
                )
                report = json.loads(line[len("REPORT ") :])
                self.assertAlmostEqual(report["device_pixel_ratio"], float(scale))
                self.assertEqual(report["clipped"], [])
