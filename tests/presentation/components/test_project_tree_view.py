import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.cover_sheet import JobStatus
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.loaded_file import LoadedFile
from ost_visualizer.domain.entities.project import Project
from ost_visualizer.presentation.components.project_tree_view import (
    _BID_STATUS_UID_ROLE,
    _DELETED_PROJECT_UID,
    ProjectView,
    SortableTreeWidgetItem,
    _BidTreeWidget,
)
from ost_visualizer.presentation.managers.icon_manager import IconId, IconManager
from ost_visualizer.presentation.managers.ui_access_manager import (
    Feature,
)
from ost_visualizer.presentation.texts import (
    PROJECT_TREE_VIEW_ACTION_EMPTY_DELETED_BIDS_FOLDER,
    PROJECT_TREE_VIEW_ACTION_RENUMBER_CONDITIONS,
    PROJECT_TREE_VIEW_ACTION_RESTORE_BIDS,
    PROJECT_TREE_VIEW_MENU_CHANGE_JOB_STATUS,
    PROJECT_TREE_VIEW_MENU_EXPORT,
    PROJECT_TREE_VIEW_MENU_IMPORT,
    PROJECT_TREE_VIEW_MENU_NEW,
)
from tests.presentation.components.project_tree_support import (
    _app as _project_tree_support__app,
    _EventBus as _project_tree_support__EventBus,
)
from tests.presentation.managers.permission_support import (
    _FakeAccess as _permissions__FakeAccess,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ProjectTreeReactivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_project_tree_hidden_refresh_preserves_logical_viewport(self):
        for change in ("rename", "insert", "delete_before"):
            with self.subTest(change=change):
                view = ProjectView(None, SimpleNamespace(publish=lambda *args: None))

                def files(ids, prefix="Bid"):
                    return [
                        LoadedFile(
                            file_path="C:/test.mdb",
                            display_name="test",
                            projects=[
                                Project(
                                    uid="p",
                                    name="Project",
                                    bids=[
                                        Bid(
                                            uid=str(i),
                                            name=f"{prefix} {i:03}",
                                            bid_no=i,
                                        )
                                        for i in ids
                                    ],
                                )
                            ],
                        )
                    ]

                try:
                    view.resize(600, 300)
                    view.build_complete_structure(files(range(80)))
                    view.show()
                    self.app.processEvents()
                    view.restore_bid_selection(
                        BidRef(file_path="C:/test.mdb", bid_uid="5")
                    )
                    view.top_tree.verticalScrollBar().setValue(30)
                    self.app.processEvents()
                    top = view.top_tree.itemAt(1, 1)
                    anchor = view._get_node_key(top)
                    self.assertNotEqual(view._get_item_info(top)[1], "5")
                    view.hide()
                    ids = list(range(80))
                    if change == "insert":
                        ids = list(range(-10, 0)) + ids
                    elif change == "delete_before":
                        ids = [i for i in ids if i not in (10, 11, 12)]
                    with patch.object(
                        view,
                        "_build_multi_file_structure",
                        wraps=view._build_multi_file_structure,
                    ) as rebuild:
                        view.build_complete_structure(files(ids, "Renamed"))
                        view.show()
                        self.app.processEvents()
                        self.assertEqual(rebuild.call_count, 1)
                    self.assertEqual(
                        view._get_node_key(view.top_tree.itemAt(1, 1)), anchor
                    )
                    self.assertEqual(view.current_bid_ref.bid_uid, "5")
                    self.assertEqual(view.top_tree.currentItem().text(1), "Renamed 005")
                finally:
                    view.close()
                    view.cleanup()
                    delete(view)


class ProjectTreeViewExpansionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _project_tree_support__app()

    def tearDown(self):
        self.view.deleteLater()
        self.app.processEvents()

    def setUp(self):
        self.view = ProjectView(None, _project_tree_support__EventBus())

        def can_delete_bids(refs):
            return bool(refs)

        def can_edit_bid_structure(refs):
            return bool(refs)

        self.view.set_ui_access_manager(
            SimpleNamespace(
                is_allowed=lambda _feature: True,
                can_edit_project=lambda _file_path, _project_uid: True,
                can_delete_bids=can_delete_bids,
                can_edit_bid_structure=can_edit_bid_structure,
            )
        )

        def call_bool(refs):
            return bool(refs)

        self.view.on_can_delete_bids = call_bool
        self.view.on_can_delete_projects = lambda _file_path, project_uids: bool(
            project_uids
        )

    def _loaded_file(
        self,
        source_bid_uids,
        deleted_bid_uids=(),
        orphan_bid_uids=(),
        file_path="C:/jobs/test.mdb",
    ):
        return [
            LoadedFile(
                file_path=file_path,
                display_name="test.mdb",
                projects=[
                    Project(
                        uid="project-1",
                        name="Source",
                        bids=[
                            Bid(uid=uid, name=uid, bid_no=index + 1)
                            for index, uid in enumerate(source_bid_uids)
                        ],
                    ),
                    Project(
                        uid="project-2",
                        name="Target",
                        bids=[],
                    ),
                    Project(
                        uid=_DELETED_PROJECT_UID,
                        name="Deleted Bids",
                        bids=[
                            Bid(uid=uid, name=uid, bid_no=index + 1)
                            for index, uid in enumerate(deleted_bid_uids)
                        ],
                    ),
                ],
                orphan_bids=[
                    Bid(uid=uid, name=uid, bid_no=index + 1)
                    for index, uid in enumerate(orphan_bid_uids)
                ],
            )
        ]

    def test_pending_rename_is_dropped_after_project_view_destruction(self):
        calls = []
        view = ProjectView(None, _project_tree_support__EventBus())
        view._find_project_item = lambda *_args: calls.append(True) or (None, None)
        view.schedule_rename("project-1", "C:/jobs/test.mdb")
        calls.clear()
        delete(view)
        self.app.processEvents()
        self.assertEqual(calls, [])

    def _find_item(self, uid):
        found = None

        def walk(item):
            nonlocal found
            data = item.data(0, self.view._ITEM_ROLE)
            if data and data[1] == uid:
                found = item
                return
            for index in range(item.childCount()):
                walk(item.child(index))

        for index in range(self.view.top_tree.topLevelItemCount()):
            walk(self.view.top_tree.topLevelItem(index))
        return found

    def _select_bid_items(self, *uids):
        self.view.top_tree.clearSelection()
        selected = []
        for uid in uids:
            item = self._find_item(uid)
            selected.append(item)
        if selected:
            self.view.top_tree.setCurrentItem(selected[0])
            for item in selected:
                item.setSelected(True)
        self.app.processEvents()
        return selected

    def _context_menu_for(self, item):
        self.view._prepare_context_menu_selection(item)
        context = self.view._context_for_item(item)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        return menu

    @staticmethod
    def _menu_action(menu, text):
        return next(action for action in menu.actions() if action.text() == text)

    def _submenu(self, menu, title):
        return next(
            submenu
            for submenu in menu.findChildren(QtWidgets.QMenu)
            if submenu.title() == title
        )

    def test_authoritative_master_labels_project_by_bid_identity(self):
        loaded = self._loaded_file(["bid-1", "bid-2"])
        loaded[0].projects[0].bids[0].estimator = "Old employee"
        loaded[0].projects[0].bids[0].status = "Old status"
        self.view.build_complete_structure(loaded)
        self._select_bid_items("bid-1")
        for estimator, status in (("Same", "Same"), ("", "")):
            replacement = self._loaded_file(["bid-1", "bid-2"])
            replacement[0].projects[0].bids[0].estimator = estimator
            replacement[0].projects[0].bids[0].status = status
            replacement[0].projects[0].bids[1].estimator = "Same"
            replacement[0].projects[0].bids[1].status = "Same"
            self.view.build_complete_structure(replacement)
            item = self._find_item("bid-1")
            self.assertEqual(item.text(5), estimator)
            self.assertEqual(item.text(2), self.view._display_status(status))
            self.assertTrue(item.isSelected())
            self.assertFalse(self._find_item("bid-2").isSelected())

    def test_bid_content_count_projection_survives_tree_rebuild(self):
        loaded = self._loaded_file(["bid-1"])
        bid = loaded[0].projects[0].bids[0]
        bid.page_count = 1
        bid.condition_count = 2
        self.view.build_complete_structure(loaded)
        bid_ref = BidRef(loaded[0].file_path, bid.uid)
        self.view.update_bid_content_counts(
            bid_ref,
            page_count=3,
            condition_count=4,
        )
        item = self._find_item(bid.uid)
        self.assertEqual((item.text(6), item.text(7)), ("3", "4"))
        self.view.set_group_by_job_status(True, notify=False)
        item = self._find_item(bid.uid)
        self.assertEqual((item.text(6), item.text(7)), ("3", "4"))

    def test_bid_content_count_update_is_partial_and_ignores_unknown_bids(self):
        loaded = self._loaded_file(["bid-1", "bid-2"])
        for bid in loaded[0].projects[0].bids:
            bid.page_count = 1
            bid.condition_count = 2
        self.view.build_complete_structure(loaded)
        bid_ref = BidRef("C:/jobs/test.mdb", "bid-1")
        self.view.update_bid_content_counts(bid_ref, page_count=7)
        item = self._find_item("bid-1")
        self.assertEqual((item.text(6), item.text(7)), ("7", "2"))
        self.view.update_bid_content_counts(bid_ref, condition_count=9)
        self.assertEqual((item.text(6), item.text(7)), ("7", "9"))
        self.view.update_bid_content_counts(bid_ref)
        self.view.update_bid_content_counts(
            BidRef("C:/jobs/test.mdb", "missing"), page_count=5, condition_count=5
        )
        self.view.update_bid_content_counts(
            BidRef("C:/jobs/other.mdb", "bid-1"), page_count=5, condition_count=5
        )
        other = self._find_item("bid-2")
        self.assertEqual((item.text(6), item.text(7)), ("7", "9"))
        self.assertEqual((other.text(6), other.text(7)), ("1", "2"))
        bids = loaded[0].projects[0].bids
        self.assertEqual(
            [(bid.page_count, bid.condition_count) for bid in bids],
            [(7, 9), (1, 2)],
        )

    def test_delete_replacement_selects_next_bid_in_same_folder(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        self._select_bid_items("bid-1")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "bid")
        self.assertEqual(state["file_path"], "C:/jobs/test.mdb")
        self.assertEqual(state["bid_uid"], "bid-2")

    def test_delete_replacement_selects_next_bid_for_middle_selection(self):
        self.view.build_complete_structure(
            self._loaded_file(["bid-1", "bid-2", "bid-3"])
        )
        self._select_bid_items("bid-2")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "bid")
        self.assertEqual(state["file_path"], "C:/jobs/test.mdb")
        self.assertEqual(state["bid_uid"], "bid-3")

    def test_delete_replacement_selects_previous_bid_for_last_selection(self):
        self.view.build_complete_structure(
            self._loaded_file(["bid-1", "bid-2", "bid-3"])
        )
        self._select_bid_items("bid-3")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "bid")
        self.assertEqual(state["file_path"], "C:/jobs/test.mdb")
        self.assertEqual(state["bid_uid"], "bid-2")

    def test_delete_replacement_falls_back_to_parent_when_only_bid_selected(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self._select_bid_items("bid-1")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "project")
        self.assertEqual(state["file_path"], "C:/jobs/test.mdb")
        self.assertEqual(state["project_uid"], "project-1")

    def test_project_copy_shortcut_wins_over_enabled_window_action(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        window.setCentralWidget(self.view)
        copied = []
        plan_copy_calls = []
        self.view.on_copy_bids = lambda refs: copied.append(list(refs))
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self._select_bid_items("bid-1")
        shared_copy = QtGui.QAction("Copy", window)
        shared_copy.setShortcut(QtGui.QKeySequence("Ctrl+C"))
        shared_copy.triggered.connect(lambda: plan_copy_calls.append(True))
        window.addAction(shared_copy)
        window.show()
        self.view.top_tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        QtTest.QTest.keyClick(
            self.view.top_tree,
            QtCore.Qt.Key.Key_C,
            QtCore.Qt.KeyboardModifier.ControlModifier,
        )
        QtTest.QTest.keyRelease(self.view.top_tree, QtCore.Qt.Key.Key_Control)
        self.app.processEvents()
        self.assertEqual(copied, [[BidRef("C:/jobs/test.mdb", "bid-1")]])
        self.assertEqual(plan_copy_calls, [])

    def test_project_context_submenus_remain_owned_until_menu_execution(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        item = self._select_bid_items("bid-1")[0]
        context = self.view._context_for_item(item)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        submenus = {
            action.text(): action.menu()
            for action in menu.actions()
            if action.text() in {"New", "Import", "Export", "Change Job Status"}
        }
        self.assertEqual(
            set(submenus),
            {
                PROJECT_TREE_VIEW_MENU_NEW,
                PROJECT_TREE_VIEW_MENU_IMPORT,
                PROJECT_TREE_VIEW_MENU_EXPORT,
                PROJECT_TREE_VIEW_MENU_CHANGE_JOB_STATUS,
            },
        )
        for title, submenu in submenus.items():
            with self.subTest(submenu=title):
                self.assertIsNotNone(submenu)
                self.assertTrue(isValid(submenu))
                self.assertIs(submenu.parent(), menu)
        self.assertEqual(
            [
                action.text()
                for action in submenus[PROJECT_TREE_VIEW_MENU_NEW].actions()
                if not action.isSeparator()
            ],
            ["Project", "Folder", "Database"],
        )

    def test_job_status_submenu_uses_uid_when_display_names_collide(self):
        bid = Bid(
            uid="bid-1",
            name="Bid",
            status="Duplicate",
            status_uid="status-current",
        )
        loaded = self._loaded_file([])
        loaded[0].projects[0].bids = [bid]
        self.view.on_get_job_statuses = lambda _file_path: [
            JobStatus(uid="status-other", name="Duplicate"),
            JobStatus(uid="status-current", name="Duplicate"),
        ]
        self.view.on_can_update_bid_job_status = lambda _bid_ref: True
        updates = []
        self.view.on_update_bid_job_status = lambda bid_ref, status_uid: updates.append(
            (bid_ref, status_uid)
        )
        self.view.build_complete_structure(loaded)
        item = self._select_bid_items("bid-1")[0]
        context = self.view._context_for_item(item)
        menu = QtWidgets.QMenu(self.view)
        self.view._add_job_status_submenu(menu, context)
        actions = menu.actions()[0].menu().actions()
        self.assertEqual([action.text() for action in actions], ["Duplicate"] * 2)
        self.assertFalse(actions[0].isChecked())
        self.assertTrue(actions[0].isEnabled())
        self.assertTrue(actions[1].isChecked())
        self.assertFalse(actions[1].isEnabled())
        actions[0].trigger()
        self.assertEqual(
            updates, [(BidRef("C:/jobs/test.mdb", "bid-1"), "status-other")]
        )

    def test_job_status_submenu_is_disabled_for_project_and_unauthorized_bid(self):
        self.view.on_get_job_statuses = lambda _file_path: [
            JobStatus(uid="status-a", name="Won")
        ]
        self.view.on_can_update_bid_job_status = lambda _bid_ref: False
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        project_item, _ = self.view._find_project_item("project-1", "C:/jobs/test.mdb")
        for label, item in (
            ("project", project_item),
            ("unauthorized bid", self._find_item("bid-1")),
        ):
            with self.subTest(context=label):
                context = self.view._context_for_item(item)
                menu = QtWidgets.QMenu(self.view)
                self.view._add_job_status_submenu(menu, context)
                status_menu = menu.actions()[0].menu()
                self.assertEqual(
                    [action.isEnabled() for action in status_menu.actions()], [False]
                )
                self.assertEqual(status_menu.isEnabled(), label == "unauthorized bid")
        self.view.on_can_update_bid_job_status = lambda _bid_ref: True
        context = self.view._context_for_item(self._find_item("bid-1"))
        menu = QtWidgets.QMenu(self.view)
        self.view._add_job_status_submenu(menu, context)
        self.assertEqual(
            [action.isEnabled() for action in menu.actions()[0].menu().actions()],
            [True],
        )

    def test_delete_replacement_selects_orphan_sibling_in_same_database(self):
        self.view.build_complete_structure(
            self._loaded_file([], orphan_bid_uids=["orphan-1", "orphan-2"])
        )
        self._select_bid_items("orphan-1")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "bid")
        self.assertEqual(state["file_path"], "C:/jobs/test.mdb")
        self.assertEqual(state["bid_uid"], "orphan-2")

    def test_delete_replacement_does_not_cross_database_for_only_bid(self):
        loaded_files = self._loaded_file(["bid-1"], file_path="C:/jobs/one.mdb")
        loaded_files.extend(self._loaded_file(["bid-2"], file_path="C:/jobs/two.mdb"))
        self.view.build_complete_structure(loaded_files)
        self._select_bid_items("bid-1")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "project")
        self.assertEqual(state["file_path"], "C:/jobs/one.mdb")

    def test_delete_replacement_selects_after_multi_bid_range(self):
        self.view.build_complete_structure(
            self._loaded_file(["bid-1", "bid-2", "bid-3", "bid-4"])
        )
        self._select_bid_items("bid-1", "bid-2")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "bid")
        self.assertEqual(state["bid_uid"], "bid-3")

    def test_delete_replacement_skips_selected_siblings_in_both_directions(self):
        self.view.build_complete_structure(
            self._loaded_file(["bid-1", "bid-2", "bid-3", "bid-4"])
        )
        for selected, expected in (
            (("bid-3", "bid-4"), "bid-2"),
            (("bid-1", "bid-3"), "bid-4"),
            (("bid-2", "bid-4"), "bid-1"),
            (("bid-1", "bid-2", "bid-3"), "bid-4"),
        ):
            with self.subTest(selected=selected):
                self._select_bid_items(*selected)
                state = self.view.get_delete_replacement_selection_state()
                self.assertEqual(state["kind"], "bid")
                self.assertEqual(state["file_path"], "C:/jobs/test.mdb")
                self.assertEqual(state["bid_uid"], expected)
        self._select_bid_items("bid-1", "bid-2", "bid-3", "bid-4")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "project")
        self.assertEqual(state["project_uid"], "project-1")

    def test_delete_replacement_selects_next_deleted_bid_for_permanent_delete(self):
        self.view.build_complete_structure(
            self._loaded_file([], deleted_bid_uids=["deleted-1", "deleted-2"])
        )
        self._select_bid_items("deleted-1")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "bid")
        self.assertEqual(state["bid_uid"], "deleted-2")

    def test_delete_replacement_selects_previous_deleted_bid_for_permanent_delete(self):
        self.view.build_complete_structure(
            self._loaded_file([], deleted_bid_uids=["deleted-1", "deleted-2"])
        )
        self._select_bid_items("deleted-2")
        state = self.view.get_delete_replacement_selection_state()
        self.assertEqual(state["kind"], "bid")
        self.assertEqual(state["bid_uid"], "deleted-1")

    def assert_item_icon(self, item, icon_id):
        self.assertFalse(item.icon(0).isNull())
        self.assertEqual(item.icon(0).cacheKey(), IconManager.icon(icon_id).cacheKey())

    def test_project_tree_applies_node_icons(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        database_item = self._find_item("C:/jobs/test.mdb")
        project_item = self._find_item("project-1")
        bid_item = self._find_item("bid-1")
        self.assert_item_icon(database_item, IconId.PROJECT_TREE_DATABASE)
        self.assert_item_icon(project_item, IconId.FOLDER)
        self.assert_item_icon(bid_item, IconId.PROJECT_TREE_BID)
        self.assertEqual(
            len(
                {
                    item.icon(0).cacheKey()
                    for item in (database_item, project_item, bid_item)
                }
            ),
            3,
        )

    def test_project_tree_status_groups_use_folder_icon(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.view.set_group_by_job_status(True, notify=False)
        database_item = self._find_item("C:/jobs/test.mdb")
        status_group = database_item.child(0)
        self.assert_item_icon(status_group, IconId.FOLDER)

    def test_selection_restore_records_expanded_parent_nodes_for_rebuild(self):
        self.view.set_expanded_node_keys([])
        self.view.set_selected_node_state(
            {
                "kind": "bid",
                "file_path": "C:/jobs/test.mdb",
                "bid_uid": "bid-1",
                "project_uid": None,
            }
        )
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        source_project = self._find_item("project-1")
        self.assertTrue(source_project.isExpanded())
        self.assertTrue(self._find_item("C:/jobs/test.mdb").isExpanded())
        self.assertEqual(
            self.view.get_expanded_node_keys(),
            [
                "file_root|C:/jobs/test.mdb|C:/jobs/test.mdb",
                "project|C:/jobs/test.mdb|project-1",
            ],
        )

    def test_missing_saved_bid_selection_falls_back_to_its_database(self):
        self.view.set_selected_node_state(
            {
                "kind": "bid",
                "file_path": "C:/jobs/test.mdb",
                "bid_uid": "remotely-deleted",
                "project_uid": None,
            }
        )
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.assertEqual(
            self.view.get_selected_node_state(),
            {
                "kind": "database",
                "file_path": "C:/jobs/test.mdb",
                "bid_uid": None,
                "project_uid": None,
            },
        )

    def test_rebuild_preserves_orphan_bid_selection_by_file_and_uid(self):
        selected_state = {
            "kind": "bid",
            "file_path": "C:/jobs/test.mdb",
            "bid_uid": "orphan-1",
            "project_uid": None,
        }
        self.view.set_selected_node_state(selected_state)
        self.view.build_complete_structure(
            self._loaded_file([], orphan_bid_uids=["orphan-1"])
        )
        self.view.build_complete_structure(
            self._loaded_file([], orphan_bid_uids=["orphan-1", "imported-bid"])
        )
        self.assertEqual(self.view.get_selected_node_state(), selected_state)

    def test_blank_bid_status_displays_unassigned(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        bid_item = self._find_item("bid-1")
        self.assertEqual("(unassigned)", bid_item.text(2))
        for status, expected in (
            ("", "(unassigned)"),
            ("   ", "(unassigned)"),
            (" Won ", "Won"),
        ):
            with self.subTest(status=status):
                self.assertEqual(self.view._display_status(status), expected)

    def test_default_expansion_is_recorded_and_survives_rebuild(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.assertIn(
            "project|C:/jobs/test.mdb|project-1",
            self.view.get_expanded_node_keys(),
        )
        self.view.build_complete_structure(self._loaded_file(["bid-2"], ["bid-1"]))
        source_project = self._find_item("project-1")
        self.assertTrue(source_project.isExpanded())
        self.view.top_tree.collapseItem(source_project)
        self.assertNotIn(
            "project|C:/jobs/test.mdb|project-1",
            self.view.get_expanded_node_keys(),
        )
        self.view.build_complete_structure(self._loaded_file(["bid-2"], ["bid-1"]))
        self.assertFalse(self._find_item("project-1").isExpanded())

    def test_multi_select_bids_does_not_switch_active_bid(self):
        bid_selections = []
        multi_selections = []

        def append(bid_ref):
            return bid_selections.append(bid_ref)

        self.view.on_bid_selection = append
        self.view.on_multi_selection = lambda bids, projects, file_path: (
            multi_selections.append((list(bids), list(projects), file_path))
        )
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        bid_1 = self._find_item("bid-1")
        bid_2 = self._find_item("bid-2")
        self.view.top_tree.setCurrentItem(bid_1)
        bid_1.setSelected(True)
        self.assertEqual([ref.bid_uid for ref in bid_selections], ["bid-1"])
        bid_2.setSelected(True)
        self.assertEqual([ref.bid_uid for ref in bid_selections], ["bid-1"])
        self.assertEqual(self.view.current_bid_ref.bid_uid, "bid-1")
        self.assertEqual(
            sorted(ref.bid_uid for ref in multi_selections[-1][0]),
            ["bid-1", "bid-2"],
        )

    def test_multi_select_projects_rejects_cross_database_write_scope(self):
        loaded_files = self._loaded_file([], file_path="C:/jobs/one.mdb")
        loaded_files[0].projects[0].uid = "project-one"
        loaded_files.extend(self._loaded_file([], file_path="C:/jobs/two.mdb"))
        loaded_files[1].projects[0].uid = "project-two"
        self.view.build_complete_structure(loaded_files)
        project_one, _ = self.view._find_project_item("project-one", "C:/jobs/one.mdb")
        project_two, _ = self.view._find_project_item("project-two", "C:/jobs/two.mdb")
        project_one.setSelected(True)
        project_two.setSelected(True)
        bid_refs, project_uids, project_file_path = self.view._collect_multi_selection()
        self.assertEqual(bid_refs, [])
        self.assertEqual(project_uids, [])
        self.assertIsNone(project_file_path)

    def test_grouped_project_multi_selection_deduplicates_project_uid(self):
        loaded_file = LoadedFile(
            file_path="C:/jobs/test.mdb",
            display_name="test.mdb",
            projects=[
                Project(
                    uid="project-shared",
                    name="Shared",
                    bids=[
                        Bid(uid="bid-open", name="Open", status="Open"),
                        Bid(uid="bid-won", name="Won", status="Won"),
                    ],
                )
            ],
            orphan_bids=[],
        )
        self.view._group_by_job_status = True
        self.view.build_complete_structure([loaded_file])
        project_items = []

        def collect(item):
            data = item.data(0, self.view._ITEM_ROLE)
            if data and data[:2] == ("project", "project-shared"):
                project_items.append(item)
            for index in range(item.childCount()):
                collect(item.child(index))

        for index in range(self.view.top_tree.topLevelItemCount()):
            collect(self.view.top_tree.topLevelItem(index))
        self.assertEqual(len(project_items), 2)
        for item in project_items:
            item.setSelected(True)
        _bid_refs, project_uids, project_file_path = (
            self.view._collect_multi_selection()
        )
        self.assertEqual(project_uids, ["project-shared"])
        self.assertEqual(project_file_path, "C:/jobs/test.mdb")

    def test_group_by_job_status_does_not_merge_same_name_status_uids(self):
        loaded_file = LoadedFile(
            file_path="C:/jobs/test.mdb",
            display_name="test.mdb",
            projects=[
                Project(
                    uid="project-1",
                    name="Project",
                    bids=[
                        Bid(
                            uid="bid-a",
                            name="A",
                            status="Duplicate",
                            status_uid="status-a",
                        ),
                        Bid(
                            uid="bid-b",
                            name="B",
                            status="Duplicate",
                            status_uid="status-b",
                        ),
                    ],
                )
            ],
        )
        self.view._group_by_job_status = True
        self.view.build_complete_structure([loaded_file])
        file_item = self.view.top_tree.topLevelItem(0)
        self.assertEqual(file_item.childCount(), 2)
        self.assertEqual(
            [file_item.child(index).text(0) for index in range(2)],
            ["Duplicate", "Duplicate"],
        )

    def test_group_by_job_status_merges_same_status_uid_and_same_unidentified_label(
        self,
    ):
        loaded_file = LoadedFile(
            file_path="C:/jobs/test.mdb",
            display_name="test.mdb",
            projects=[
                Project(
                    uid="project-1",
                    name="Project",
                    bids=[
                        Bid(uid="a", name="A", status="Won", status_uid="status-won"),
                        Bid(uid="b", name="B", status="Won", status_uid="status-won"),
                        Bid(uid="c", name="C", status="Lost"),
                        Bid(uid="d", name="D", status="Lost"),
                        Bid(uid="e", name="E", status=""),
                    ],
                )
            ],
        )
        self.view._group_by_job_status = True
        self.view.build_complete_structure([loaded_file])
        file_item = self.view.top_tree.topLevelItem(0)
        groups = {
            file_item.child(index).text(0): file_item.child(index)
            for index in range(file_item.childCount())
        }
        self.assertEqual(file_item.childCount(), 3)
        self.assertEqual(set(groups), {"Won", "Lost", "(unassigned)"})
        for label, expected in (
            ("Won", ["a", "b"]),
            ("Lost", ["c", "d"]),
            ("(unassigned)", ["e"]),
        ):
            with self.subTest(group=label):
                self.assertEqual(groups[label].childCount(), 1)
                project_item = groups[label].child(0)
                self.assertEqual(
                    self.view._get_item_info(project_item)[:2],
                    ("project", "project-1"),
                )
                self.assertEqual(
                    sorted(
                        self.view._get_item_info(project_item.child(index))[1]
                        for index in range(project_item.childCount())
                    ),
                    expected,
                )

    def test_queued_project_rename_does_not_edit_replacement_or_hidden_owner(self):
        for transition in (
            "current",
            "replace",
            "hide",
            "disabled",
            "reopen",
            "repeat",
            "new",
        ):
            with self.subTest(transition=transition):
                self.view.setEnabled(True)
                self.view.build_complete_structure(
                    [] if transition == "new" else self._loaded_file([])
                )
                self.view.show()
                with patch.object(
                    self.view,
                    "_start_project_rename",
                    wraps=self.view._start_project_rename,
                ) as start:
                    self.view.schedule_rename("project-1", "C:/jobs/test.mdb")
                    if transition == "repeat":
                        self.view.schedule_rename("project-1", "C:/jobs/test.mdb")
                    elif transition == "reopen":
                        self.view.hide()
                        self.view.show()
                    elif transition in ("replace", "new"):
                        self.view.build_complete_structure(self._loaded_file([]))
                    elif transition == "hide":
                        self.view.hide()
                    elif transition == "disabled":
                        self.view.setEnabled(False)
                    self.app.processEvents()
                    self.assertEqual(
                        start.call_count,
                        1 if transition in ("current", "repeat", "new") else 0,
                    )
                    if transition not in ("current", "repeat", "new"):
                        self.assertIsNone(self.view._rename_item)
                self.view.reset()

    def test_scheduled_rename_targets_matching_database_for_duplicate_project_uid(self):
        loaded_files = self._loaded_file([], file_path="C:/jobs/one.mdb")
        loaded_files[0].projects[0].uid = "project-shared"
        loaded_files.extend(self._loaded_file([], file_path="C:/jobs/two.mdb"))
        loaded_files[1].projects[0].uid = "project-shared"
        self.view.build_complete_structure(loaded_files)
        self.view.show()
        self.view.schedule_rename("project-shared", "C:/jobs/two.mdb")
        self.app.processEvents()
        self.assertIsNotNone(self.view._rename_item)
        second_project, _ = self.view._find_project_item(
            "project-shared", "C:/jobs/two.mdb"
        )
        self.assertIs(self.view._rename_item[0], second_project)
        self.assertEqual(self.view._rename_item[1], "project-shared")
        self.assertEqual(self.view._rename_item[2], "C:/jobs/two.mdb")
        self.view.reset()

    def test_project_inline_rename_rejection_and_escape_keep_authoritative_label(self):
        for completion in ("enter", "focus_loss", "escape"):
            with self.subTest(completion=completion):
                calls = []
                self.view.on_rename_project = lambda *args, calls=calls: (
                    calls.append(args) or False
                )
                self.view.build_complete_structure(self._loaded_file([]))
                self.view.show()
                item = self._find_item("project-1")
                self.view._start_project_rename(item, "project-1", "C:/jobs/test.mdb")
                self.app.processEvents()
                editor = self.view.top_tree.viewport().focusWidget()
                self.assertIsInstance(editor, QtWidgets.QLineEdit)
                QtTest.QTest.keyClicks(editor, "Rejected name")
                if completion == "focus_loss":
                    self.view.top_tree.setFocus()
                else:
                    key = (
                        QtCore.Qt.Key.Key_Escape
                        if completion == "escape"
                        else QtCore.Qt.Key.Key_Return
                    )
                    QtTest.QTest.keyClick(editor, key)
                self.app.processEvents()
                self.view.top_tree.setFocus()
                self.app.processEvents()
                self.assertEqual(item.text(0), "Source")
                self.assertEqual(
                    calls,
                    (
                        []
                        if completion == "escape"
                        else [("project-1", "Rejected name", "C:/jobs/test.mdb")]
                    ),
                )
                self.assertIs(self.view.top_tree.currentItem(), item)
                self.assertIsNone(self.view._rename_item)

    def _rename_project_through_editor(self, text):
        self.view.build_complete_structure(self._loaded_file([]))
        self.view.show()
        item = self._find_item("project-1")
        self.view._start_project_rename(item, "project-1", "C:/jobs/test.mdb")
        self.app.processEvents()
        editor = self.view.top_tree.viewport().focusWidget()
        self.assertIsInstance(editor, QtWidgets.QLineEdit)
        if text is not None:
            editor.setText(text)
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        return item

    def test_project_inline_rename_commits_changed_name_and_ignores_blank_or_unchanged(
        self,
    ):
        for text, expected_label, expected_calls in (
            (
                "  Renamed  ",
                "  Renamed  ",
                [("project-1", "Renamed", "C:/jobs/test.mdb")],
            ),
            (None, "Source", []),
            ("Source", "Source", []),
            ("   ", "Source", []),
        ):
            with self.subTest(text=text):
                calls = []
                self.view.on_rename_project = lambda *args, calls=calls: calls.append(
                    args
                )
                item = self._rename_project_through_editor(text)
                self.assertEqual(calls, expected_calls)
                self.assertEqual(item.text(0), expected_label)
                self.assertIsNone(self.view._rename_item)
                self.assertFalse(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
                self.view.reset()

    def test_reset_cancels_active_rename_before_deleting_tree_item(self):
        rename_calls = []
        self.view.on_rename_project = lambda *args: rename_calls.append(args)
        self.view.build_complete_structure(self._loaded_file([]))
        item = self._find_item("project-1")
        self.view._start_project_rename(item, "project-1", "C:/jobs/test.mdb")
        self.app.processEvents()
        editor = self.view.top_tree.viewport().focusWidget()
        self.assertIsInstance(editor, QtWidgets.QLineEdit)
        editor.setText("Changed")
        self.view.reset()
        self.view._on_rename_editor_closed()
        self.assertIsNone(self.view._rename_item)
        self.assertFalse(self.view._rename_editor_connected)
        self.assertEqual(rename_calls, [])

    def test_tree_rebuild_preserves_outer_signal_block(self):
        self.view.top_tree.blockSignals(True)
        try:
            self.view.build_complete_structure(self._loaded_file(["bid-1"]))
            self.view._select_item(self._find_item("bid-1"))
            self.assertTrue(self.view.top_tree.signalsBlocked())
        finally:
            self.view.top_tree.blockSignals(False)

    def test_right_click_project_selects_target_and_emits_context_menu(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.view.top_tree.expandAll()
        bid_item = self._find_item("bid-1")
        target_project = self._find_item("project-2")
        self.view.top_tree.setCurrentItem(bid_item)
        bid_item.setSelected(True)
        emitted_positions = []
        self.view.top_tree.customContextMenuRequested.disconnect()

        def record_context(pos):
            emitted_positions.append(pos)
            item = self.view.top_tree.itemAt(pos)
            if item is not None:
                self.view._prepare_context_menu_selection(item)

        self.view.top_tree.customContextMenuRequested.connect(record_context)
        self.view.top_tree.scrollToItem(target_project)
        self.app.processEvents()
        pos = self.view.top_tree.visualItemRect(target_project).center()
        QtTest.QTest.mouseClick(
            self.view.top_tree.viewport(),
            QtCore.Qt.MouseButton.RightButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            pos,
        )
        self.assertEqual(
            [
                item.data(0, self.view._ITEM_ROLE)[1]
                for item in self.view.top_tree.selectedItems()
            ],
            ["project-2"],
        )
        self.assertEqual(emitted_positions, [pos])
        self.assertIs(self.view.top_tree.currentItem(), target_project)

    def test_right_click_selected_bid_preserves_multi_selection(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        self.view.top_tree.expandAll()
        bid_1 = self._find_item("bid-1")
        bid_2 = self._find_item("bid-2")
        bid_1.setSelected(True)
        bid_2.setSelected(True)
        self.view.top_tree._set_current_item_preserving_selection(bid_2)
        self.assertIs(self.view.top_tree.currentItem(), bid_2)
        emitted_positions = []
        self.view.top_tree.customContextMenuRequested.disconnect()

        def append(pos):
            return emitted_positions.append(pos)

        self.view.top_tree.customContextMenuRequested.connect(append)
        self.view.top_tree.scrollToItem(bid_1)
        self.app.processEvents()
        pos = self.view.top_tree.visualItemRect(bid_1).center()
        QtTest.QTest.mouseClick(
            self.view.top_tree.viewport(),
            QtCore.Qt.MouseButton.RightButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            pos,
        )
        self.assertEqual(
            sorted(
                item.data(0, self.view._ITEM_ROLE)[1]
                for item in self.view.top_tree.selectedItems()
            ),
            ["bid-1", "bid-2"],
        )
        self.assertEqual(emitted_positions, [pos])
        self.assertIs(self.view.top_tree.currentItem(), bid_1)

    def test_context_duplicate_rejects_rebuilt_tree_owner(self):
        duplicate_calls = []
        self.view.on_duplicate_bid = duplicate_calls.append
        self.view.on_can_duplicate_bid = lambda _bid_ref: True
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        bid_item = self._find_item("bid-1")
        self.view._prepare_context_menu_selection(bid_item)
        context = self.view._context_for_item(bid_item)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        duplicate_action = next(
            action for action in menu.actions() if action.text() == "Duplicate"
        )
        duplicate_action.trigger()
        self.assertEqual(duplicate_calls, [BidRef("C:/jobs/test.mdb", "bid-1")])
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        duplicate_action.trigger()
        self.assertEqual(duplicate_calls, [BidRef("C:/jobs/test.mdb", "bid-1")])

    def test_context_import_targets_right_clicked_project(self):
        imports = []
        active_target = ("C:/jobs/active.mdb", "active-project")
        self.view.on_import_project_file = lambda format_key, file_path, project_uid: (
            imports.append((format_key, file_path, project_uid))
        )
        self.view.on_can_import_project_file = (
            lambda _format_key, _file_path, _project_uid: True
        )
        self.view.on_menu_command = lambda command: (
            imports.append((command, *active_target))
            if command in {"import_ost", "import_osp"}
            else None
        )
        self.view.on_menu_command_enabled = lambda _command: True
        files = self._loaded_file([], file_path="C:/jobs/active.mdb")
        files[0].projects[0].uid = "active-project"
        other_files = self._loaded_file([], file_path="C:/jobs/other.mdb")
        other_files[0].projects[0].uid = "other-project"
        files.extend(other_files)
        self.view.build_complete_structure(files)
        other_project, _ = self.view._find_project_item(
            "other-project", "C:/jobs/other.mdb"
        )
        self.view._prepare_context_menu_selection(other_project)
        context = self.view._context_for_item(other_project)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        import_menu = next(
            submenu
            for submenu in menu.findChildren(QtWidgets.QMenu)
            if submenu.title() == "Import"
        )
        import_actions = {action.text(): action for action in import_menu.actions()}
        self.assertEqual(set(import_actions), {".ost File...", ".osp File..."})
        import_actions[".ost File..."].trigger()
        import_actions[".osp File..."].trigger()
        self.assertEqual(
            imports,
            [
                ("ost", "C:/jobs/other.mdb", "other-project"),
                ("osp", "C:/jobs/other.mdb", "other-project"),
            ],
        )

    def test_context_new_project_and_import_are_unavailable_for_deleted_bids_folder(
        self,
    ):
        self.view.on_can_create_bid = lambda _file_path, _project_uid: True
        self.view.on_can_create_project = lambda _file_path: True
        self.view.on_can_import_project_file = lambda *_args: True
        self.view.on_menu_command_enabled = lambda _command: True
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        deleted, _ = self.view._find_project_item(
            _DELETED_PROJECT_UID, "C:/jobs/test.mdb"
        )
        menu = self._context_menu_for(deleted)
        new_actions = {
            action.text(): action.isEnabled()
            for action in self._submenu(menu, "New").actions()
            if action.text()
        }
        self.assertEqual(
            new_actions, {"Project": False, "Folder": True, "Database": True}
        )
        self.assertFalse(self._submenu(menu, PROJECT_TREE_VIEW_MENU_IMPORT).isEnabled())
        source, _ = self.view._find_project_item("project-1", "C:/jobs/test.mdb")
        menu = self._context_menu_for(source)
        self.assertTrue(
            self._menu_action(
                self._submenu(menu, PROJECT_TREE_VIEW_MENU_NEW), "Project"
            ).isEnabled()
        )
        self.assertTrue(self._submenu(menu, PROJECT_TREE_VIEW_MENU_IMPORT).isEnabled())

    def test_context_new_commands_use_right_clicked_database_and_project(self):
        creates = []
        active_target = ("C:/jobs/active.mdb", "active-project")
        self.view.on_create_bid = lambda file_path, project_uid: creates.append(
            ("bid", file_path, project_uid)
        )
        self.view.on_create_project = lambda file_path: creates.append(
            ("project", file_path, None)
        )
        self.view.on_can_create_bid = lambda _file_path, _project_uid: True
        self.view.on_can_create_project = lambda _file_path: True
        self.view.on_menu_command = lambda command: (
            creates.append(
                (
                    "bid" if command == "new_project" else "project",
                    *active_target,
                )
            )
            if command in {"new_project", "new_folder"}
            else None
        )
        self.view.on_menu_command_enabled = lambda _command: True
        files = self._loaded_file([], file_path="C:/jobs/active.mdb")
        files[0].projects[0].uid = "active-project"
        other_files = self._loaded_file([], file_path="C:/jobs/other.mdb")
        other_files[0].projects[0].uid = "other-project"
        files.extend(other_files)
        self.view.build_complete_structure(files)
        other_project, _ = self.view._find_project_item(
            "other-project", "C:/jobs/other.mdb"
        )
        self.view._prepare_context_menu_selection(other_project)
        context = self.view._context_for_item(other_project)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        new_menu = next(
            submenu
            for submenu in menu.findChildren(QtWidgets.QMenu)
            if submenu.title() == "New"
        )
        next(
            action for action in new_menu.actions() if action.text() == "Project"
        ).trigger()
        next(
            action for action in new_menu.actions() if action.text() == "Folder"
        ).trigger()
        self.assertEqual(
            creates,
            [
                ("bid", "C:/jobs/other.mdb", "other-project"),
                ("project", "C:/jobs/other.mdb", None),
            ],
        )

    def test_nonactive_bid_context_disables_active_only_export_and_renumber(self):
        active_ref = ("C:/jobs/test.mdb", "bid-1")
        self.view.on_is_active_bid_context = lambda bid_ref: (
            (
                bid_ref.file_path,
                bid_ref.bid_uid,
            )
            == active_ref
        )
        self.view.on_menu_command_enabled = lambda _command: True
        self.view.on_export_formats = lambda: ["html"]
        self.view.on_can_renumber_conditions = lambda: True
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        bid_1 = self._find_item("bid-1")
        bid_2 = self._find_item("bid-2")
        bid_1.setSelected(True)
        bid_2.setSelected(True)
        self.view._prepare_context_menu_selection(bid_2)
        context = self.view._context_for_item(bid_2)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        export_menu = next(
            submenu
            for submenu in menu.findChildren(QtWidgets.QMenu)
            if submenu.title() == "Export"
        )
        renumber_action = next(
            action
            for action in menu.actions()
            if action.text() == "Renumber Conditions"
        )
        self.assertFalse(export_menu.isEnabled())
        self.assertFalse(renumber_action.isEnabled())
        active_menu = self._context_menu_for(bid_1)
        self.assertTrue(
            self._submenu(active_menu, PROJECT_TREE_VIEW_MENU_EXPORT).isEnabled()
        )
        self.assertTrue(
            self._menu_action(
                active_menu, PROJECT_TREE_VIEW_ACTION_RENUMBER_CONDITIONS
            ).isEnabled()
        )

    def test_active_bid_export_rechecks_owner_before_trigger(self):
        active = {"uid": "bid-1"}
        commands = []
        self.view.on_is_active_bid_context = lambda bid_ref: (
            bid_ref.bid_uid == active["uid"]
        )
        self.view.on_menu_command_enabled = lambda _command: True
        self.view.on_menu_command = commands.append
        self.view.on_export_formats = list
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        bid_1 = self._find_item("bid-1")
        self.view._prepare_context_menu_selection(bid_1)
        context = self.view._context_for_item(bid_1)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        export_menu = next(
            submenu
            for submenu in menu.findChildren(QtWidgets.QMenu)
            if submenu.title() == "Export"
        )
        pdf_action = next(
            action
            for action in export_menu.actions()
            if action.text() == "To .pdf File"
        )
        self.assertTrue(pdf_action.isEnabled())
        pdf_action.trigger()
        self.assertEqual(commands, ["export_as_pdf"])
        active["uid"] = "bid-2"
        pdf_action.trigger()
        self.assertEqual(commands, ["export_as_pdf"])

    def test_project_context_delete_is_disabled_for_mixed_bid_selection(self):
        self.view.on_menu_command_enabled = lambda _command: True
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        project, _ = self.view._find_project_item("project-1", "C:/jobs/test.mdb")
        bid = self._find_item("bid-1")
        project.setSelected(True)
        bid.setSelected(True)
        self.view._prepare_context_menu_selection(project)
        context = self.view._context_for_item(project)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        delete_action = next(
            action for action in menu.actions() if action.text() == "Delete"
        )
        self.assertFalse(delete_action.isEnabled())

    def test_project_context_delete_is_disabled_across_databases(self):
        self.view.on_menu_command_enabled = lambda _command: True
        files = self._loaded_file([], file_path="C:/jobs/active.mdb")
        files[0].projects[0].uid = "active-project"
        other = self._loaded_file([], file_path="C:/jobs/other.mdb")
        other[0].projects[0].uid = "other-project"
        files.extend(other)
        self.view.build_complete_structure(files)
        active_project, _ = self.view._find_project_item(
            "active-project", "C:/jobs/active.mdb"
        )
        other_project, _ = self.view._find_project_item(
            "other-project", "C:/jobs/other.mdb"
        )
        active_project.setSelected(True)
        other_project.setSelected(True)
        self.view._prepare_context_menu_selection(other_project)
        context = self.view._context_for_item(other_project)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        delete_action = next(
            action for action in menu.actions() if action.text() == "Delete"
        )
        self.assertFalse(delete_action.isEnabled())

    def test_project_context_delete_uses_captured_database_and_projects(self):
        deletes = []
        self.view.on_delete_projects = lambda file_path, project_uids: deletes.append(
            (file_path, list(project_uids))
        )
        self.view.on_can_delete_projects = lambda _file_path, _project_uids: True
        self.view.on_menu_command = lambda command: (
            deletes.append(("C:/jobs/active.mdb", ["active-project"]))
            if command == "delete"
            else None
        )
        self.view.on_menu_command_enabled = lambda _command: True
        files = self._loaded_file([], file_path="C:/jobs/active.mdb")
        other = self._loaded_file([], file_path="C:/jobs/other.mdb")
        other[0].projects[0].uid = "other-project-1"
        other[0].projects[1].uid = "other-project-2"
        files.extend(other)
        self.view.build_complete_structure(files)
        first, _ = self.view._find_project_item("other-project-1", "C:/jobs/other.mdb")
        second, _ = self.view._find_project_item("other-project-2", "C:/jobs/other.mdb")
        first.setSelected(True)
        second.setSelected(True)
        self.view._prepare_context_menu_selection(second)
        context = self.view._context_for_item(second)
        menu = QtWidgets.QMenu(self.view)
        self.view._build_project_context_menu(menu, context)
        next(action for action in menu.actions() if action.text() == "Delete").trigger()
        self.assertEqual(
            deletes,
            [
                (
                    "C:/jobs/other.mdb",
                    ["other-project-1", "other-project-2"],
                )
            ],
        )

    def test_project_multi_selection_carries_owning_database(self):
        selections = []
        self.view.on_multi_selection = lambda *args: selections.append(args)
        files = self._loaded_file([], file_path="C:/jobs/active.mdb")
        other = self._loaded_file([], file_path="C:/jobs/other.mdb")
        other[0].projects[0].uid = "other-project-1"
        other[0].projects[1].uid = "other-project-2"
        files.extend(other)
        self.view.build_complete_structure(files)
        first, _ = self.view._find_project_item("other-project-1", "C:/jobs/other.mdb")
        second, _ = self.view._find_project_item("other-project-2", "C:/jobs/other.mdb")
        first.setSelected(True)
        second.setSelected(True)
        self.view._on_top_selection_change()
        self.assertEqual(
            selections[-1],
            ([], ["other-project-1", "other-project-2"], "C:/jobs/other.mdb"),
        )

    def test_right_click_empty_space_preserves_selection_and_emits_context_menu(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.view.top_tree.expandAll()
        bid_item = self._find_item("bid-1")
        self.view.top_tree.setCurrentItem(bid_item)
        bid_item.setSelected(True)
        emitted_positions = []
        self.view.top_tree.customContextMenuRequested.disconnect()

        def append(pos):
            return emitted_positions.append(pos)

        self.view.top_tree.customContextMenuRequested.connect(append)
        pos = self.view.top_tree.viewport().rect().bottomRight() - QtCore.QPoint(4, 4)
        QtTest.QTest.mouseClick(
            self.view.top_tree.viewport(),
            QtCore.Qt.MouseButton.RightButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            pos,
        )
        self.assertEqual(
            [
                item.data(0, self.view._ITEM_ROLE)[1]
                for item in self.view.top_tree.selectedItems()
            ],
            ["bid-1"],
        )
        self.assertEqual(emitted_positions, [pos])

    def test_tree_rebuild_cancels_context_menu_press_from_previous_rows(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.view.top_tree.expandAll()
        old_item = self._find_item("bid-1")
        self.view.top_tree.scrollToItem(old_item)
        self.app.processEvents()
        pos = self.view.top_tree.visualItemRect(old_item).center()
        emitted_positions = []
        self.view.top_tree.customContextMenuRequested.disconnect()

        def append(emitted_pos):
            return emitted_positions.append(emitted_pos)

        self.view.top_tree.customContextMenuRequested.connect(append)
        QtTest.QTest.mousePress(
            self.view.top_tree.viewport(),
            QtCore.Qt.MouseButton.RightButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            pos,
        )
        self.view.build_complete_structure(self._loaded_file(["bid-2"]))
        self.view.top_tree.expandAll()
        self.app.processEvents()
        QtTest.QTest.mouseRelease(
            self.view.top_tree.viewport(),
            QtCore.Qt.MouseButton.RightButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            pos,
        )
        self.assertEqual(emitted_positions, [])

    def test_context_menu_paste_target_uses_right_clicked_project(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        target_project = self._find_item("project-2")
        self.view.on_can_paste_bids = lambda file_path, project_uid: (
            file_path == "C:/jobs/test.mdb" and project_uid == "project-2"
        )
        self.assertEqual(
            self.view._paste_target_for_item(target_project),
            ("C:/jobs/test.mdb", "project-2"),
        )
        self.assertTrue(
            self.view._can_paste_to_target(
                self.view._paste_target_for_item(target_project)
            )
        )
        self.assertFalse(
            self.view._can_paste_to_target(
                self.view._paste_target_for_item(self._find_item("project-1"))
            )
        )

    def test_paste_targets_follow_node_kind_and_paste_only_when_authorized(self):
        files = self._loaded_file(
            ["bid-1"], deleted_bid_uids=["deleted-1"], orphan_bid_uids=["orphan-1"]
        )
        self.view.build_complete_structure(files)
        file_path = "C:/jobs/test.mdb"
        deleted_project, _ = self.view._find_project_item(
            _DELETED_PROJECT_UID, file_path
        )
        for label, item, expected in (
            ("database", self._find_item(file_path), (file_path, None)),
            ("project", self._find_item("project-2"), (file_path, "project-2")),
            ("bid", self._find_item("bid-1"), (file_path, "project-1")),
            ("orphan bid", self._find_item("orphan-1"), (file_path, None)),
            ("deleted folder", deleted_project, None),
            ("deleted bid", self._find_item("deleted-1"), None),
        ):
            with self.subTest(item=label):
                self.assertEqual(self.view._paste_target_for_item(item), expected)
        self.assertIsNone(self.view._paste_target_for_item(None))
        self.view._group_by_job_status = True
        self.view.build_complete_structure(files)
        self.assertEqual(
            self.view._paste_target_for_item(self._find_item("orphan-1")),
            (file_path, None),
        )
        self.assertEqual(
            self.view._paste_target_for_item(self._find_item("bid-1")),
            (file_path, "project-1"),
        )
        pastes = []
        self.view.on_paste_bids = lambda path, project_uid: pastes.append(
            (path, project_uid)
        )
        self.view.on_can_paste_bids = lambda _path, project_uid: (
            project_uid == "project-2"
        )
        self.view._paste_to_target((file_path, "project-1"))
        self.view._paste_to_target(None)
        self.assertEqual(pastes, [])
        self.view._paste_to_target((file_path, "project-2"))
        self.assertEqual(pastes, [(file_path, "project-2")])

    def test_context_copy_uses_right_clicked_unselected_bid(self):
        copied = []
        self.view.on_copy_bids = lambda refs: copied.append(list(refs))
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        bid_1 = self._find_item("bid-1")
        bid_2 = self._find_item("bid-2")
        self.view.top_tree.setCurrentItem(bid_1)
        bid_1.setSelected(True)
        context = self.view._context_for_item(bid_2)
        self.view._copy_bid_refs(context.copy_refs)
        self.assertEqual(
            [[ref.bid_uid for ref in refs] for refs in copied], [["bid-2"]]
        )

    def test_copy_refs_follow_selection_scope_permission_and_deleted_folder(self):
        self.view.build_complete_structure(
            self._loaded_file(["bid-1", "bid-2"], deleted_bid_uids=["deleted-1"])
        )
        bid_1 = self._find_item("bid-1")
        bid_2 = self._find_item("bid-2")
        deleted = self._find_item("deleted-1")
        self._select_bid_items("bid-1", "bid-2")
        refs = self.view._copy_bid_refs_for_context(bid_1)
        self.assertEqual(sorted(ref.bid_uid for ref in refs), ["bid-1", "bid-2"])
        self.assertEqual({ref.file_path for ref in refs}, {"C:/jobs/test.mdb"})
        self.assertEqual(self.view._copy_bid_refs_for_context(deleted), [])
        self._select_bid_items("bid-1", "deleted-1")
        refs = self.view._copy_bid_refs_for_context(bid_1)
        self.assertEqual([ref.bid_uid for ref in refs], ["bid-1"])
        copied = []
        self.view.on_copy_bids = lambda refs: copied.append(list(refs))
        self.view._copy_selected_bids()
        self.assertEqual(
            [[ref.bid_uid for ref in refs] for refs in copied], [["bid-1"]]
        )
        self.view.set_ui_access_manager(
            SimpleNamespace(is_allowed=lambda feature: feature != Feature.COPY_BID)
        )
        self.assertEqual(self.view._copy_bid_refs_for_context(bid_1), [])
        self.assertEqual(self.view._copy_bid_refs_for_context(bid_2), [])
        self.view._copy_selected_bids()
        self.assertEqual(len(copied), 1)

    def test_copy_refs_are_empty_when_selection_spans_databases(self):
        files = self._loaded_file(["bid-1"], file_path="C:/jobs/one.mdb")
        files.extend(self._loaded_file(["bid-2"], file_path="C:/jobs/two.mdb"))
        self.view.build_complete_structure(files)
        self._select_bid_items("bid-1", "bid-2")
        self.assertEqual(self.view._selected_copy_bid_refs(), [])
        self._select_bid_items("bid-2")
        self.assertEqual(
            self.view._selected_copy_bid_refs(),
            [BidRef("C:/jobs/two.mdb", "bid-2")],
        )

    def test_stale_project_context_rename_is_rejected_after_tree_rebuild(self):
        self.view.build_complete_structure(self._loaded_file([]))
        original_item = self._find_item("project-1")
        context = self.view._context_for_item(original_item)
        replacement_files = self._loaded_file([])
        replacement_files[0].projects[0].name = "Replacement"
        self.view.build_complete_structure(replacement_files)
        self.view._rename_context(context)
        self.assertIsNone(self.view._rename_item)
        self.assertEqual(self._find_item("project-1").text(0), "Replacement")
        fresh = self.view._context_for_item(self._find_item("project-1"))
        self.view._rename_context(fresh)
        self.assertIs(self.view._rename_item[0], self._find_item("project-1"))
        self.assertEqual(self.view._rename_item[1], "project-1")
        self.view.reset()

    def test_context_rename_uses_right_clicked_project_permission(self):
        self.view.set_ui_access_manager(
            SimpleNamespace(
                is_allowed=lambda _feature: True,
                can_edit_project=lambda file_path, _project_uid: (
                    file_path == "C:/jobs/active.mdb"
                ),
            )
        )
        files = self._loaded_file([], file_path="C:/jobs/active.mdb")
        other_files = self._loaded_file([], file_path="C:/jobs/other.mdb")
        other_files[0].projects[0].uid = "other-project"
        files.extend(other_files)
        self.view.build_complete_structure(files)
        other_project, _ = self.view._find_project_item(
            "other-project", "C:/jobs/other.mdb"
        )
        context = self.view._context_for_item(other_project)
        self.assertFalse(self.view._can_rename_context(context))
        active_project, _ = self.view._find_project_item(
            "project-1", "C:/jobs/active.mdb"
        )
        self.assertTrue(
            self.view._can_rename_context(self.view._context_for_item(active_project))
        )
        deleted_project, _ = self.view._find_project_item(
            _DELETED_PROJECT_UID, "C:/jobs/active.mdb"
        )
        self.assertFalse(
            self.view._can_rename_context(self.view._context_for_item(deleted_project))
        )
        file_item = self._find_item("C:/jobs/active.mdb")
        self.assertFalse(
            self.view._can_rename_context(self.view._context_for_item(file_item))
        )

    def test_project_tree_rebuild_cancels_active_drag_items(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.view.top_tree._drag_items = [self._find_item("bid-1")]
        self.view.top_tree._drag_file_path = "C:/jobs/test.mdb"
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.assertEqual(self.view.top_tree._drag_items, [])
        self.assertIsNone(self.view.top_tree._drag_file_path)

    def test_project_drop_after_model_rebuild_is_ignored_without_mutation(self):
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        tree = self.view.top_tree
        tree._drag_items = [self._find_item("bid-1")]
        tree._drag_file_path = "C:/jobs/test.mdb"
        moved = []
        tree.on_move_bids = lambda refs, project_uid: moved.append(
            (list(refs), project_uid)
        )
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        target, _file_item = self.view._find_project_item(
            "project-2",
            "C:/jobs/test.mdb",
        )
        tree.itemAt = lambda _position: target
        accepted = []
        ignored = []

        def position():
            return QtCore.QPointF()

        event = SimpleNamespace(
            position=position,
            acceptProposedAction=lambda: accepted.append(True),
            ignore=lambda: ignored.append(True),
        )
        tree.dropEvent(event)
        self.assertEqual(accepted, [])
        self.assertEqual(ignored, [True])
        self.assertEqual(moved, [])

    def test_project_drop_moves_bids_only_onto_valid_same_database_targets(self):
        files = self._loaded_file(["bid-1"])
        files.extend(self._loaded_file([], file_path="C:/jobs/other.mdb"))
        self.view.build_complete_structure(files)
        tree = self.view.top_tree
        moved = []
        authorized = []
        tree.on_move_bids = lambda refs, project_uid: moved.append(
            (list(refs), project_uid)
        )
        tree.on_can_move_bids = lambda refs, project_uid: (
            authorized.append((list(refs), project_uid)) or True
        )
        source_ref = BidRef("C:/jobs/test.mdb", "bid-1")
        source = self._find_item("bid-1")
        targets = {
            "other folder": (
                self.view._find_project_item("project-2", "C:/jobs/test.mdb")[0],
                True,
                "project-2",
            ),
            "database root": (self._find_item("C:/jobs/test.mdb"), True, None),
            "current folder": (
                self.view._find_project_item("project-1", "C:/jobs/test.mdb")[0],
                False,
                None,
            ),
            "deleted folder": (
                self.view._find_project_item(_DELETED_PROJECT_UID, "C:/jobs/test.mdb")[
                    0
                ],
                False,
                None,
            ),
            "other database folder": (
                self.view._find_project_item("project-2", "C:/jobs/other.mdb")[0],
                False,
                None,
            ),
            "bid row": (source, False, None),
        }
        for label, (target, expect_move, project_uid) in targets.items():
            with self.subTest(target=label):
                tree._drag_items = [source]
                tree._drag_file_path = "C:/jobs/test.mdb"
                moved.clear()
                authorized.clear()
                tree.itemAt = lambda _position, item=target: item
                accepted = []
                ignored = []

                def position_2():
                    return QtCore.QPointF()

                event = SimpleNamespace(
                    position=position_2,
                    acceptProposedAction=lambda *, accepted=accepted: accepted.append(
                        True
                    ),
                    ignore=lambda *, ignored=ignored: ignored.append(True),
                )
                tree.dropEvent(event)
                self.assertEqual(accepted, [True] if expect_move else [])
                self.assertEqual(ignored, [] if expect_move else [True])
                self.assertEqual(
                    moved, [([source_ref], project_uid)] if expect_move else []
                )
                self.assertEqual(
                    authorized, [([source_ref], project_uid)] if expect_move else []
                )
        tree.on_can_move_bids = lambda _refs, _project_uid: False
        tree._drag_items = [source]
        tree._drag_file_path = "C:/jobs/test.mdb"
        moved.clear()
        ignored = []
        tree.itemAt = lambda _position: targets["other folder"][0]

        def position():
            return QtCore.QPointF()

        tree.dropEvent(
            SimpleNamespace(
                position=position,
                acceptProposedAction=lambda: self.fail("unauthorized drop accepted"),
                ignore=lambda: ignored.append(True),
            )
        )
        self.assertEqual(ignored, [True])
        self.assertEqual(moved, [])

    def test_project_context_command_rejects_replaced_tree_owner(self):
        deletes = []
        self.view.on_delete_bids = lambda refs, _state: deletes.append(list(refs))
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        bid_item = self._find_item("bid-1")
        self.view._prepare_context_menu_selection(bid_item)
        context = self.view._context_for_item(bid_item)
        menu = QtWidgets.QMenu()
        self.view._build_project_context_menu(menu, context)
        delete_action = self._menu_action(menu, "Delete")
        self.assertTrue(delete_action.isEnabled())
        delete_action.trigger()
        self.assertEqual(deletes, [[BidRef("C:/jobs/test.mdb", "bid-1")]])
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        delete_action.trigger()
        self.assertEqual(deletes, [[BidRef("C:/jobs/test.mdb", "bid-1")]])

    def test_project_context_command_rejects_changed_selection(self):
        deletes = []
        self.view.on_delete_bids = lambda refs, _state: deletes.append(list(refs))
        self.view.build_complete_structure(self._loaded_file(["bid-1", "bid-2"]))
        bid_1 = self._find_item("bid-1")
        self.view._prepare_context_menu_selection(bid_1)
        context = self.view._context_for_item(bid_1)
        menu = QtWidgets.QMenu()
        self.view._build_project_context_menu(menu, context)
        delete_action = self._menu_action(menu, "Delete")
        delete_action.trigger()
        self.assertEqual(deletes, [[BidRef("C:/jobs/test.mdb", "bid-1")]])
        bid_2 = self._find_item("bid-2")
        self.view.top_tree.clearSelection()
        self.view.top_tree.setCurrentItem(bid_2)
        bid_2.setSelected(True)
        delete_action.trigger()
        self.assertEqual(deletes, [[BidRef("C:/jobs/test.mdb", "bid-1")]])
        fresh_menu = self._context_menu_for(bid_2)
        self._menu_action(fresh_menu, "Delete").trigger()
        self.assertEqual(
            deletes,
            [
                [BidRef("C:/jobs/test.mdb", "bid-1")],
                [BidRef("C:/jobs/test.mdb", "bid-2")],
            ],
        )

    def test_project_context_expand_and_collapse_actions_ignore_checked_argument(self):
        option_changes = []
        self.view.on_project_view_options_changed = lambda: option_changes.append(True)
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        bid_item = self._find_item("bid-1")
        project_item = bid_item.parent()
        project_item.setExpanded(False)
        self.assertFalse(project_item.isExpanded())
        self.view._prepare_context_menu_selection(bid_item)
        context = self.view._context_for_item(bid_item)
        menu = QtWidgets.QMenu()
        self.view._build_project_context_menu(menu, context)
        self._menu_action(menu, "Expand All").trigger()
        self.assertTrue(project_item.isExpanded())
        self.assertIn(
            "project|C:/jobs/test.mdb|project-1", self.view.get_expanded_node_keys()
        )
        self._menu_action(menu, "Collapse All").trigger()
        self.assertFalse(project_item.isExpanded())
        self.assertEqual(self.view.get_expanded_node_keys(), [])
        self.assertEqual(option_changes, [True, True])

    def test_context_paste_blocks_different_database_target(self):
        self.view.build_complete_structure(
            [
                LoadedFile(
                    file_path="C:/jobs/source.mdb",
                    display_name="source.mdb",
                    projects=[
                        Project(
                            uid="project-source",
                            name="Source",
                            bids=[Bid(uid="bid-1", name="bid-1")],
                        )
                    ],
                ),
                LoadedFile(
                    file_path="C:/jobs/target.mdb",
                    display_name="target.mdb",
                    projects=[
                        Project(uid="project-target", name="Target", bids=[]),
                    ],
                ),
            ]
        )
        target_project = self._find_item("project-target")
        checked = []
        self.view.on_can_paste_bids = lambda file_path, project_uid: (
            checked.append((file_path, project_uid))
            or file_path == "C:/jobs/source.mdb"
        )
        self.assertFalse(
            self.view._can_paste_to_target(
                self.view._paste_target_for_item(target_project)
            )
        )
        self.assertEqual(checked, [("C:/jobs/target.mdb", "project-target")])
        self.assertTrue(
            self.view._can_paste_to_target(
                self.view._paste_target_for_item(self._find_item("project-source"))
            )
        )
        self.assertEqual(checked[-1], ("C:/jobs/source.mdb", "project-source"))

    def test_context_close_restore_and_empty_deleted_use_right_clicked_owner(self):
        closed = []
        emptied = []
        restored = []
        self.view.on_can_close_database = lambda file_path: (
            file_path == "C:/jobs/other.mdb"
        )
        self.view.on_close_database = closed.append
        self.view.on_empty_deleted_bids = lambda refs: emptied.append(list(refs))
        self.view.on_restore_bid = lambda refs: restored.append(list(refs))
        self.view.on_menu_command_enabled = lambda _command: True
        files = self._loaded_file(
            ["active-bid"],
            deleted_bid_uids=["active-deleted"],
            file_path="C:/jobs/active.mdb",
        )
        files.extend(
            self._loaded_file(
                ["other-bid"],
                deleted_bid_uids=["deleted-1", "deleted-2"],
                file_path="C:/jobs/other.mdb",
            )
        )
        self.view.build_complete_structure(files)
        active_menu = self._context_menu_for(self._find_item("C:/jobs/active.mdb"))
        self.assertFalse(self._menu_action(active_menu, "Close").isEnabled())
        other_menu = self._context_menu_for(self._find_item("C:/jobs/other.mdb"))
        close_action = self._menu_action(other_menu, "Close")
        self.assertTrue(close_action.isEnabled())
        close_action.trigger()
        self.assertEqual(closed, ["C:/jobs/other.mdb"])
        empty_action = self._menu_action(other_menu, "Empty Deleted Bids Folder")
        self.assertTrue(empty_action.isEnabled())
        empty_action.trigger()
        self.assertEqual(
            emptied,
            [
                [
                    BidRef("C:/jobs/other.mdb", "deleted-1"),
                    BidRef("C:/jobs/other.mdb", "deleted-2"),
                ]
            ],
        )
        bid_menu = self._context_menu_for(self._find_item("other-bid"))
        self.assertFalse(
            self._menu_action(
                bid_menu, PROJECT_TREE_VIEW_ACTION_EMPTY_DELETED_BIDS_FOLDER
            ).isEnabled()
        )
        self.assertNotIn("Restore", [action.text() for action in bid_menu.actions()])
        self._select_bid_items("deleted-1")
        single_menu = self._context_menu_for(self._find_item("deleted-1"))
        self._menu_action(single_menu, "Restore").trigger()
        self.assertEqual(restored, [[BidRef("C:/jobs/other.mdb", "deleted-1")]])
        self._select_bid_items("deleted-1", "deleted-2")
        pair_menu = self._context_menu_for(self._find_item("deleted-1"))
        self._menu_action(
            pair_menu, PROJECT_TREE_VIEW_ACTION_RESTORE_BIDS.format(bid_count=2)
        ).trigger()
        self.assertEqual(
            sorted(ref.bid_uid for ref in restored[-1]), ["deleted-1", "deleted-2"]
        )
        self.assertEqual(len(restored), 2)

    def test_double_click_activates_bid_and_edits_project_but_not_database(self):
        activated = []
        self.view.on_bid_activated = activated.append
        self.view.build_complete_structure(self._loaded_file(["bid-1"]))
        self.view._on_item_double_clicked(self._find_item("C:/jobs/test.mdb"), 0)
        self.assertEqual(activated, [])
        self.assertIsNone(self.view._rename_item)
        self.view._on_item_double_clicked(self._find_item("bid-1"), 0)
        self.assertEqual(activated, [BidRef("C:/jobs/test.mdb", "bid-1")])
        self.assertIsNone(self.view._rename_item)
        project_item = self._find_item("project-1")
        self.view._on_item_double_clicked(project_item, 0)
        self.assertEqual(
            self.view._rename_item,
            (project_item, "project-1", "C:/jobs/test.mdb", "Source"),
        )
        self.view._on_item_double_clicked(self._find_item("bid-1"), 0)
        self.assertEqual(len(activated), 1)
        self.view.reset()

    def test_drag_eligibility_excludes_deleted_bids_and_cross_database_selection(
        self,
    ):
        files = self._loaded_file(["bid-1", "bid-2"], deleted_bid_uids=["deleted-1"])
        files.extend(self._loaded_file(["other-bid"], file_path="C:/jobs/other.mdb"))
        self.view.build_complete_structure(files)
        tree = self.view.top_tree

        def eligible():
            return sorted(
                item.data(0, tree._ITEM_ROLE)[1] for item in tree._eligible_drag_items()
            )

        self._select_bid_items("bid-1", "deleted-1", "bid-2")
        self.assertEqual(eligible(), ["bid-1", "bid-2"])
        self._select_bid_items("bid-1", "other-bid")
        self.assertEqual(eligible(), [])
        self._select_bid_items("deleted-1")
        self.assertEqual(eligible(), [])
        tree.clearSelection()
        self.view._find_project_item("project-1", "C:/jobs/test.mdb")[0].setSelected(
            True
        )
        self.assertEqual(eligible(), [])

    def test_default_bid_order_is_numeric_and_keeps_status_uid_separate_from_sort_value(
        self,
    ):
        bids = [
            Bid(
                uid=f"bid-{number}", name=f"Bid {number}", bid_no=number, status_uid="s"
            )
            for number in (10, 2, 33, 1, 100)
        ]
        loaded = self._loaded_file([])
        loaded[0].projects[0].bids = bids
        self.view.build_complete_structure(loaded)
        project_item = self._find_item("project-1")
        self.assertEqual(
            [project_item.child(index).text(0) for index in range(5)],
            ["1", "2", "10", "33", "100"],
        )
        bid_item = self._find_item("bid-10")
        self.assertEqual(bid_item.data(0, SortableTreeWidgetItem._SORT_ROLE), 10)
        self.assertEqual(bid_item.data(0, _BID_STATUS_UID_ROLE), "s")
        self.view.set_group_by_job_status(True, notify=False)
        self.assertEqual(
            self.view._context_for_item(self._find_item("bid-10")).bid_status_uid, "s"
        )

    def test_bid_columns_sort_by_typed_values_not_display_text(self):
        bids = [
            Bid(uid="a", name="Zed", bid_no=10),
            Bid(uid="b", name="alpha", bid_no=2),
            Bid(uid="c", name="Mid", bid_no=33),
        ]
        for bid, pages in zip(bids, (3, 12, 100), strict=False):
            bid.page_count = pages
        loaded = self._loaded_file([])
        loaded[0].projects[0].bids = bids
        self.view.build_complete_structure(loaded)
        project_item = self._find_item("project-1")

        def order():
            return [
                project_item.child(index).data(0, self.view._ITEM_ROLE)[1]
                for index in range(project_item.childCount())
            ]

        tree = self.view.top_tree
        tree.sortByColumn(6, QtCore.Qt.SortOrder.DescendingOrder)
        self.assertEqual(order(), ["c", "b", "a"])
        tree.sortByColumn(6, QtCore.Qt.SortOrder.AscendingOrder)
        self.assertEqual(order(), ["a", "b", "c"])
        tree.sortByColumn(0, QtCore.Qt.SortOrder.AscendingOrder)
        self.assertEqual(order(), ["b", "a", "c"])
        tree.sortByColumn(1, QtCore.Qt.SortOrder.AscendingOrder)
        self.assertEqual(order(), ["b", "c", "a"])


class BidLockPermissionTests(unittest.TestCase):
    def test_project_tree_drag_affordance_uses_exact_source_authorization(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(app)

        class Access:
            def __init__(self):
                self.allowed = False
                self.checked = []

            @staticmethod
            def is_allowed(_feature):
                return True

            def can_edit_bid_structure(self, bid_refs):
                self.checked.append(list(bid_refs))
                return self.allowed

        access = Access()
        tree = _BidTreeWidget()
        self.addCleanup(tree.deleteLater)
        tree.set_ui_access_manager(access)
        item = QtWidgets.QTreeWidgetItem(["Bid"])
        item.setData(0, tree._ITEM_ROLE, ("bid", "bid-1", "db.mdb"))
        tree.addTopLevelItem(item)
        tree._drag_items = [item]
        tree._drag_file_path = "db.mdb"
        self.assertFalse(tree._move_bids_allowed())
        self.assertEqual(access.checked, [[BidRef("db.mdb", "bid-1")]])
        access.allowed = True
        self.assertTrue(tree._move_bids_allowed())
        self.assertEqual(access.checked[-1], [BidRef("db.mdb", "bid-1")])

    def test_project_tree_drop_affordance_uses_exact_destination_authorization(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(app)
        tree = _BidTreeWidget()
        self.addCleanup(tree.deleteLater)
        tree.set_ui_access_manager(
            _permissions__FakeAccess({Feature.EDIT_PROJECT_TREE_STRUCTURE})
        )
        source = QtWidgets.QTreeWidgetItem(["Bid"])
        source.setData(0, tree._ITEM_ROLE, ("bid", "bid-1", "db.mdb"))
        target = QtWidgets.QTreeWidgetItem(["Project"])
        target.setData(0, tree._ITEM_ROLE, ("project", "project-2", "db.mdb"))
        tree.addTopLevelItems([source, target])
        tree._drag_items = [source]
        tree._drag_file_path = "db.mdb"
        checked = []
        tree.on_can_move_bids = lambda refs, project_uid: (
            checked.append((refs, project_uid)) or False
        )
        self.assertFalse(tree._move_bids_allowed(target))
        self.assertEqual(
            checked,
            [([BidRef("db.mdb", "bid-1")], "project-2")],
        )
        tree.on_can_move_bids = lambda _refs, _project_uid: True
        self.assertTrue(tree._move_bids_allowed(target))
        tree.on_can_move_bids = None
        self.assertFalse(tree._move_bids_allowed(target))


class ProjectTreeFilterTests(unittest.TestCase):
    """The filter bar above the Projects tree (Project Name, Estimator, Job No.,
    Job Status): in-memory, AND-combined, keeps sort and matching selection."""

    @classmethod
    def setUpClass(cls):
        cls.app = _project_tree_support__app()

    def setUp(self):
        self.window = QtWidgets.QWidget()
        self.addCleanup(lambda: delete(self.window) if isValid(self.window) else None)
        layout = QtWidgets.QVBoxLayout(self.window)
        self.selected = []
        self.activated = []
        self.view = ProjectView(
            self.window,
            _project_tree_support__EventBus(),
            on_bid_selection=self.selected.append,
            on_bid_activated=self.activated.append,
        )
        layout.addWidget(self.view)
        self.window.resize(900, 500)
        self.window.show()
        self.bar = self.view.filter_bar
        self.view.build_complete_structure(self.files())

    @staticmethod
    def files(extra_bid=None, estimator_of_b2="Bob"):
        bids = [
            Bid(
                uid="b1",
                name="Hospital",
                bid_no=3,
                job_id="25-051",
                estimator="Ann",
                status="Bidding",
            ),
            Bid(
                uid="b2",
                name="School",
                bid_no=1,
                job_id="25-052",
                estimator=estimator_of_b2,
                status="Won",
            ),
            Bid(
                uid="b3",
                name="hospital annex",
                bid_no=2,
                job_id="24-001",
                estimator="",
                status="",
            ),
        ]
        annex = bids[2:]
        if extra_bid is not None:
            annex.append(extra_bid)
        return [
            LoadedFile(
                file_path="C:/jobs/test.mdb",
                display_name="test.mdb",
                projects=[
                    Project(uid="project-1", name="Marriott", bids=bids[:2]),
                    Project(uid="project-2", name="Annex", bids=annex),
                    Project(uid="project-3", name="Empty", bids=[]),
                ],
            )
        ]

    def settle(self):
        QtTest.QTest.qWait(self.bar.DEBOUNCE_MS + 60)

    def visible_bids(self):
        found = []

        def walk(item, hidden):
            hidden = hidden or item.isHidden()
            kind, uid, _path = self.view._get_item_info(item)
            if kind == "bid" and not hidden:
                found.append(uid)
            for index in range(item.childCount()):
                walk(item.child(index), hidden)

        for index in range(self.view.top_tree.topLevelItemCount()):
            walk(self.view.top_tree.topLevelItem(index), False)
        return found

    def bid_item(self, uid):
        found = []

        def walk(item):
            if self.view._get_item_info(item)[:2] == ("bid", uid):
                found.append(item)
            for index in range(item.childCount()):
                walk(item.child(index))

        for index in range(self.view.top_tree.topLevelItemCount()):
            walk(self.view.top_tree.topLevelItem(index))
        return found[0]

    def select(self, uid):
        item = self.bid_item(uid)
        self.view.top_tree.setCurrentItem(item)
        item.setSelected(True)

    def test_the_bar_sits_above_the_tree_and_tab_goes_from_the_bar_to_the_tree(self):
        layout = self.view.layout()
        self.assertIs(layout.itemAt(0).widget(), self.bar)
        self.assertGreater(layout.indexOf(self.view.top_tree), layout.indexOf(self.bar))
        self.window.activateWindow()
        QtTest.QTest.qWaitForWindowActive(self.window)
        self.bar.status_combo.setFocus()
        QtTest.QTest.keyClick(self.bar.status_combo, QtCore.Qt.Key.Key_Tab)
        self.assertTrue(self.view.top_tree.hasFocus())

    def test_name_and_job_no_filter_as_you_type_and_combine(self):
        QtTest.QTest.keyClicks(self.bar.name_edit, "HOSP")
        self.settle()
        self.assertEqual(sorted(self.visible_bids()), ["b1", "b3"])
        QtTest.QTest.keyClicks(self.bar.job_no_edit, "25-")
        self.settle()
        self.assertEqual(self.visible_bids(), ["b1"])

    def test_the_project_folder_name_matches_and_empty_folders_hide(self):
        self.bar.name_edit.setText("marriott")
        self.settle()
        self.assertEqual(sorted(self.visible_bids()), ["b1", "b2"])
        empty = self.view._find_project_item("project-3", "C:/jobs/test.mdb")[0]
        self.assertTrue(empty.isHidden())

    def test_combos_come_from_the_loaded_bids_and_fall_back_after_a_refresh(self):
        combo = self.bar.estimator_combo
        self.assertEqual(
            [combo.itemText(i) for i in range(1, combo.count())], ["Ann", "Bob"]
        )
        statuses = self.bar.status_combo
        self.assertEqual(
            [statuses.itemText(i) for i in range(1, statuses.count())],
            ["(unassigned)", "Bidding", "Won"],
        )
        combo.setCurrentIndex(2)
        self.assertEqual(self.visible_bids(), ["b2"])
        self.view.build_complete_structure(self.files(estimator_of_b2="Cy"))
        self.assertEqual(combo.currentIndex(), 0)
        self.assertEqual(len(self.visible_bids()), 3)

    def test_status_includes_bids_without_a_status(self):
        index = self.bar.status_combo.findText("(unassigned)")
        self.bar.status_combo.setCurrentIndex(index)
        self.assertEqual(self.visible_bids(), ["b3"])

    def test_a_filtered_out_selection_is_cleared_and_a_kept_one_stays(self):
        self.select("b1")
        self.assertEqual(self.selected[-1].bid_uid, "b1")
        self.bar.name_edit.setText("hosp")
        self.settle()
        self.assertEqual(self.view.current_bid_ref.bid_uid, "b1")
        self.bar.name_edit.setText("school")
        self.settle()
        self.assertEqual(self.view.top_tree.selectedItems(), [])
        self.assertIsNone(self.view.current_bid_ref)
        self.assertIsNone(self.selected[-1])

    def test_the_sort_column_and_order_stay_while_filtering(self):
        self.view.top_tree.sortByColumn(1, QtCore.Qt.SortOrder.DescendingOrder)
        self.bar.name_edit.setText("o")
        self.settle()
        self.bar.name_edit.clear()
        self.settle()
        header = self.view.top_tree.header()
        self.assertEqual(header.sortIndicatorSection(), 1)
        self.assertEqual(
            header.sortIndicatorOrder(), QtCore.Qt.SortOrder.DescendingOrder
        )

    def test_the_count_and_the_empty_state_show_only_while_filtering(self):
        label = self.view.filter_status_label
        self.assertTrue(label.isHidden())
        self.bar.name_edit.setText("hosp")
        self.settle()
        self.assertFalse(label.isHidden())
        self.assertEqual(label.text(), "2 of 3 projects")
        self.bar.name_edit.setText("nothing like it")
        self.settle()
        self.assertEqual(label.text(), "No projects match the filters.")
        self.bar.name_edit.clear()
        self.settle()
        self.assertTrue(label.isHidden())

    def test_enter_in_a_filter_box_never_opens_a_project(self):
        self.select("b1")
        self.bar.name_edit.setFocus()
        QtTest.QTest.keyClick(self.bar.name_edit, QtCore.Qt.Key.Key_Return)
        QtTest.QTest.keyClick(self.bar.job_no_edit, QtCore.Qt.Key.Key_Enter)
        self.assertEqual(self.activated, [])

    def test_ctrl_f_focuses_the_project_name_box(self):
        self.addCleanup(QtTest.QTest.keyClick, self.window, QtCore.Qt.Key.Key_Shift)
        self.window.activateWindow()
        QtTest.QTest.qWaitForWindowActive(self.window)
        self.view.top_tree.setFocus()
        QtTest.QTest.keyClick(
            self.view.top_tree,
            QtCore.Qt.Key.Key_F,
            QtCore.Qt.KeyboardModifier.ControlModifier,
        )
        self.app.processEvents()
        self.assertTrue(self.bar.name_edit.hasFocus())

    def test_a_refresh_keeps_the_filters_and_the_selection(self):
        self.select("b1")
        self.bar.name_edit.setText("hosp")
        self.settle()
        self.view.build_complete_structure(
            self.files(extra_bid=Bid(uid="b4", name="Hospice", bid_no=4))
        )
        self.assertEqual(self.bar.name_edit.text(), "hosp")
        self.assertEqual(sorted(self.visible_bids()), ["b1", "b3", "b4"])
        self.assertEqual(self.view.current_bid_ref.bid_uid, "b1")

    def test_grouped_rows_show_a_group_with_a_match_and_expand_it(self):
        self.view.set_group_by_job_status(True, notify=False)
        self.view.build_complete_structure(self.files())
        self.view.collapse_all_nodes()
        remembered = set(self.view.expanded_nodes)
        self.bar.name_edit.setText("school")
        self.settle()
        self.assertEqual(self.visible_bids(), ["b2"])
        parent = self.bid_item("b2").parent()
        while parent is not None:
            self.assertTrue(parent.isExpanded())
            self.assertFalse(parent.isHidden())
            parent = parent.parent()
        self.assertEqual(self.view.expanded_nodes, remembered)
        self.bar.name_edit.clear()
        self.settle()
        self.assertFalse(self.bid_item("b2").parent().isExpanded())

    def test_an_empty_list_and_a_theme_switch_keep_working(self):
        self.bar.name_edit.setText("x")
        self.settle()
        self.view.build_complete_structure([])
        self.assertEqual(self.bar.name_edit.text(), "x")
        self.assertFalse(self.view.top_tree.topLevelItem(0).isHidden())
        app = QtWidgets.QApplication.instance()
        palette = app.palette()
        self.addCleanup(app.setPalette, palette)
        dark = QtGui.QPalette(palette)
        dark.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor("#202020"))
        app.setPalette(dark)
        self.app.processEvents()
        self.assertEqual(self.bar.name_edit.text(), "x")

    def test_duplicate_and_very_long_names_both_show(self):
        long_name = "Tower " + "x" * 400
        self.view.build_complete_structure(
            self.files(extra_bid=Bid(uid="b4", name=long_name, bid_no=4))
        )
        self.bar.name_edit.setText("x" * 300)
        self.settle()
        self.assertEqual(self.visible_bids(), ["b4"])
        self.view.build_complete_structure(
            self.files(extra_bid=Bid(uid="b4", name="Hospital", bid_no=4))
        )
        self.bar.name_edit.setText("Hospital")
        self.settle()
        self.assertEqual(sorted(self.visible_bids()), ["b1", "b3", "b4"])

    def test_thousands_of_projects_filter_quickly_in_memory(self):

        bids = [
            Bid(
                uid=f"m{index}",
                name=f"Project {index}",
                bid_no=index,
                job_id=f"J-{index:05d}",
                estimator=f"Estimator {index % 7}",
                status=("Bidding", "Won", "Lost")[index % 3],
            )
            for index in range(3000)
        ]
        self.view.build_complete_structure(
            [
                LoadedFile(
                    file_path="C:/jobs/big.mdb",
                    display_name="big.mdb",
                    projects=[Project(uid="p", name="All", bids=bids)],
                )
            ]
        )
        started = time.perf_counter()
        self.bar.name_edit.setText("Project 12")
        self.view.apply_filter()
        elapsed = time.perf_counter() - started
        self.assertEqual(len(self.visible_bids()), 111)
        self.assertLess(elapsed, 1.0)

    def test_no_filter_never_expands_or_collapses_the_tree(self):
        self.view.collapse_all_nodes()
        self.view.apply_filter()
        root = self.view.top_tree.topLevelItem(0)
        self.assertFalse(root.isExpanded())

    def test_typing_more_keeps_the_matching_folders_expanded(self):
        self.view.collapse_all_nodes()
        self.bar.name_edit.setText("hosp")
        self.settle()
        self.bar.name_edit.setText("hospi")
        self.settle()
        self.assertTrue(self.bid_item("b1").parent().isExpanded())

    def test_orphan_bids_and_empty_values_take_part(self):
        loaded = self.files()
        loaded[0].orphan_bids.append(
            Bid(uid="o1", name="Loose", bid_no=9, job_id=None, estimator="Dee")
        )
        loaded[0].projects[0].bids.append(
            Bid(uid="n1", name=None, bid_no=8, job_id=None, estimator=None)
        )
        self.view.build_complete_structure(loaded)
        combo = self.bar.estimator_combo
        self.assertIn("Dee", [combo.itemText(i) for i in range(combo.count())])
        self.bar.job_no_edit.setText("25")
        self.settle()
        self.assertEqual(sorted(self.visible_bids()), ["b1", "b2"])

    def test_a_job_status_group_name_does_not_match_project_name(self):
        loaded = self.files()
        loaded[0].orphan_bids.append(Bid(uid="o1", name="Loose", status="Won"))
        self.view.set_group_by_job_status(True, notify=False)
        self.view.build_complete_structure(loaded)
        self.bar.name_edit.setText("won")
        self.settle()
        self.assertEqual(self.visible_bids(), [])

    def test_one_project_uses_the_singular_count(self):
        self.view.build_complete_structure(
            [
                LoadedFile(
                    file_path="C:/jobs/one.mdb",
                    display_name="one.mdb",
                    projects=[
                        Project(uid="p", name="P", bids=[Bid(uid="x", name="X")])
                    ],
                )
            ]
        )
        self.bar.name_edit.setText("x")
        self.settle()
        self.assertEqual(self.view.filter_status_label.text(), "1 of 1 project")

    def test_an_empty_list_empties_the_choices_and_shows_no_match(self):
        self.bar.name_edit.setText("x")
        self.settle()
        self.view.build_complete_structure([])
        self.assertEqual(self.bar.estimator_combo.count(), 1)
        self.assertEqual(
            self.view.filter_status_label.text(), "No projects match the filters."
        )
