import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.folder import Folder
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.presentation.components.page_combo import (
    PageComboBox,
    SinglePageComboBox,
)
from ost_visualizer.presentation.components.tree_popup_combo import (
    TreePopupComboBoxBase,
)

_ALL_FOLDERS = {"A", "A1", "A11", "B", "C"}


def _bid(uid="bid-1", move_deep_page_to_b=False, drop_c=False, add_d=False):
    deep = Page("a111", "Deep")
    a11 = Folder("A11", "Level 3", pages=[] if move_deep_page_to_b else [deep])
    a1 = Folder("A1", "Level 2", pages=[Page("a11", "Second")], subfolders={"A11": a11})
    folders = {
        "A": Folder("A", "Level 1", pages=[Page("a1", "First")], subfolders={"A1": a1}),
        "B": Folder(
            "B",
            "Other",
            pages=[Page("b1", "Other page")] + ([deep] if move_deep_page_to_b else []),
        ),
    }
    if not drop_c:
        folders["C"] = Folder("C", "Third", pages=[Page("c1", "Third page")])
    if add_d:
        folders["D"] = Folder("D", "Added", pages=[Page("d1", "Added page")])
    return Bid(uid, "Bid", folders=folders, pages_without_folder=[Page("z", "Loose")])


class _ComboFixture(unittest.TestCase):
    combo_class = PageComboBox

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.combo = self.combo_class()
        self.combo.resize(260, 28)
        self.combo.show()
        self.addCleanup(self._close)
        self.combo.load_bid(_bid(), set())

    def _close(self):
        if isValid(self.combo):
            self.combo.hidePopup()
            self.combo.cleanup()
            delete(self.combo)

    def select(self, uid):
        if isinstance(self.combo, PageComboBox):
            self.combo.restore_selection([uid], uid)
        else:
            self.combo.set_current_page_uid(uid)

    def open(self):
        self.combo.showPopup()
        self.app.processEvents()

    def close(self):
        self.combo.hidePopup()
        self.app.processEvents()

    def folder_index(self, uid, root=None):
        model = self.combo.popup_model()
        parent = root or model.invisibleRootItem()
        for row in range(parent.rowCount()):
            child = parent.child(row)
            if child.data(QtCore.Qt.ItemDataRole.UserRole) == "folder":
                if str(child.data(QtCore.Qt.ItemDataRole.UserRole + 1)) == uid:
                    return child.index()
                found = self.folder_index(uid, child)
                if found is not None:
                    return found
        return None

    def expanded(self):
        tree = self.combo._tree
        return {
            uid
            for uid in _ALL_FOLDERS | {"D"}
            if (index := self.folder_index(uid)) is not None and tree.isExpanded(index)
        }

    def user_toggle(self, uid, expand):
        tree = self.combo._tree
        index = self.folder_index(uid)
        if expand:
            tree.expand(index)
        else:
            tree.collapse(index)
        self.app.processEvents()

    def current_page_uid(self):
        index = self.combo._tree.currentIndex()
        if not index.isValid():
            return None
        return str(index.data(QtCore.Qt.ItemDataRole.UserRole + 1))

    def visible_in_viewport(self, uid):
        tree = self.combo._tree
        index = self.combo._tree.currentIndex()
        rect = tree.visualRect(index)
        return (
            self.current_page_uid() == uid
            and rect.isValid()
            and tree.viewport().rect().intersects(rect)
        )


class PageComboExpansionTests(_ComboFixture):
    def test_first_open_expands_only_the_path_to_the_selected_page(self):
        self.select("a111")
        self.open()
        self.assertEqual(self.expanded(), {"A", "A1", "A11"})
        self.assertTrue(self.visible_in_viewport("a111"))

    def test_first_open_without_a_selection_collapses_every_folder(self):
        self.open()
        self.assertEqual(self.expanded(), set())

    def test_a_folder_the_user_expands_is_remembered(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        self.close()
        self.open()
        self.assertEqual(self.expanded(), {"B", "C"})

    def test_a_folder_the_user_collapses_is_remembered(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        self.close()
        self.open()
        self.user_toggle("C", False)
        self.close()
        self.open()
        self.assertEqual(self.expanded(), {"B"})

    def test_collapsing_the_selection_path_holds_until_the_selection_changes(self):
        self.select("b1")
        self.open()
        self.user_toggle("B", False)
        self.close()
        self.open()
        self.assertEqual(self.expanded(), set())
        self.close()
        self.select("a1")
        self.open()
        self.assertEqual(self.expanded(), {"A"})
        self.close()
        self.select("b1")
        self.open()
        self.assertEqual(self.expanded(), {"B"})
        self.assertTrue(self.visible_in_viewport("b1"))

    def test_leaving_and_returning_to_a_page_while_closed_reopens_its_path(self):
        self.select("b1")
        self.open()
        self.user_toggle("B", False)
        self.close()
        self.select("a1")
        self.select("b1")
        self.open()
        self.assertEqual(self.expanded(), {"B"})

    def test_paging_away_and_back_while_closed_reopens_the_path(self):
        self.select("b1")
        self.open()
        self.user_toggle("B", False)
        self.close()
        self.combo.go_next()
        self.assertEqual(self.current_selection(), "c1")
        self.combo.go_prev()
        self.assertEqual(self.current_selection(), "b1")
        self.open()
        self.assertEqual(self.expanded(), {"B"})

    def test_a_new_selection_adds_its_path_to_the_remembered_state(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        self.close()
        self.select("a111")
        self.open()
        self.assertEqual(self.expanded(), {"A", "A1", "A11", "C"})
        self.assertTrue(self.visible_in_viewport("a111"))

    def test_keyboard_expand_and_collapse_are_remembered(self):
        self.select("b1")
        self.open()
        tree = self.combo._tree
        tree.setCurrentIndex(self.folder_index("C"))
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key.Key_Right)
        self.close()
        self.open()
        self.assertIn("C", self.expanded())
        tree.setCurrentIndex(self.folder_index("C"))
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key.Key_Left)
        self.close()
        self.open()
        self.assertNotIn("C", self.expanded())

    def test_type_to_search_does_not_change_the_remembered_state(self):
        self.select("b1")
        self.open()
        QtTest.QTest.keyClicks(self.combo._tree, "Th")
        self.close()
        self.open()
        self.assertEqual(self.expanded(), {"B"})

    def test_opening_with_the_keyboard_follows_the_same_rules(self):
        self.select("a111")
        self.combo.setFocus()
        QtTest.QTest.keyClick(self.combo, QtCore.Qt.Key.Key_F4)
        self.app.processEvents()
        self.assertTrue(self.combo._popup.isVisible())
        self.assertEqual(self.expanded(), {"A", "A1", "A11"})

    def test_opening_with_the_mouse_follows_the_same_rules(self):
        self.select("a111")
        QtTest.QTest.mouseClick(
            self.combo,
            QtCore.Qt.MouseButton.LeftButton,
            pos=QtCore.QPoint(self.combo.width() - 8, self.combo.height() // 2),
        )
        self.app.processEvents()
        self.assertTrue(self.combo._popup.isVisible())
        self.assertEqual(self.expanded(), {"A", "A1", "A11"})
        self.assertTrue(self.visible_in_viewport("a111"))

    def test_rapid_open_and_close_keeps_the_state(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        for _ in range(5):
            self.close()
            self.open()
        self.assertEqual(self.expanded(), {"B", "C"})

    def test_another_bid_resets_the_memory(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        self.close()
        self.combo.load_bid(_bid(uid="bid-2"), set())
        self.select("b1")
        self.open()
        self.assertEqual(self.expanded(), {"B"})

    def test_closing_the_bid_or_an_explicit_reset_clears_the_memory(self):
        for reset in ("clear", "reset"):
            with self.subTest(reset=reset):
                self.select("b1")
                self.open()
                self.user_toggle("C", True)
                self.close()
                if reset == "clear":
                    self.combo.clear()
                    self.assertEqual(self.combo.remembered_expansion(), {})
                    self.combo.load_bid(_bid(), set())
                else:
                    self.combo.reset_expansion_memory()
                self.select("b1")
                self.open()
                self.assertEqual(self.expanded(), {"B"})
                self.close()

    def test_a_refresh_keeps_the_memory_and_selection_and_prunes_deleted_folders(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        self.user_toggle("A", True)
        self.close()
        self.combo.load_bid(_bid(drop_c=True, add_d=True), set())
        self.assertEqual(self.current_selection(), "b1")
        self.assertNotIn("C", self.combo.remembered_expansion())
        self.open()
        self.assertEqual(self.expanded(), {"A", "B"})
        self.combo.load_bid(_bid(), set())
        self.close()
        self.open()
        self.assertEqual(self.expanded(), {"A", "B"})

    def test_a_refresh_while_open_reapplies_the_state_for_a_moved_page(self):
        self.select("a111")
        self.open()
        self.assertEqual(self.expanded(), {"A", "A1", "A11"})
        self.combo.load_bid(_bid(move_deep_page_to_b=True), set())
        self.app.processEvents()
        self.assertEqual(self.expanded(), {"B"})
        self.assertTrue(self.visible_in_viewport("a111"))

    def test_a_theme_switch_keeps_the_expansion_and_the_selection(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        original = QtGui.QPalette(self.app.palette())
        self.addCleanup(self.app.setPalette, original)
        dark = QtGui.QPalette(original)
        dark.setColor(QtGui.QPalette.ColorRole.Base, QtGui.QColor("#202124"))
        self.app.setPalette(dark)
        self.app.processEvents()
        self.assertEqual(self.expanded(), {"B", "C"})
        self.assertEqual(self.current_selection(), "b1")
        self.close()
        self.open()
        self.assertEqual(self.expanded(), {"B", "C"})

    def test_an_empty_bid_and_a_single_page_open_without_folders(self):
        self.combo.load_bid(Bid("empty", "Empty"), set())
        self.open()
        self.assertEqual(self.expanded(), set())
        self.close()
        self.combo.load_bid(
            Bid("single", "Single", pages_without_folder=[Page("only", "Only")]),
            set(),
        )
        self.select("only")
        self.open()
        self.assertEqual(self.expanded(), set())
        self.assertTrue(self.visible_in_viewport("only"))

    def current_selection(self):
        return self.combo.get_active_page_uid()


class SinglePageComboExpansionTests(_ComboFixture):
    combo_class = SinglePageComboBox

    def current_selection(self):
        return self.combo._selected_uid

    def test_detached_combo_opens_with_only_the_selection_path(self):
        self.select("a111")
        self.open()
        self.assertEqual(self.expanded(), {"A", "A1", "A11"})
        self.assertTrue(self.visible_in_viewport("a111"))

    def test_detached_combo_remembers_collapse_and_resets_on_another_bid(self):
        self.select("b1")
        self.open()
        self.user_toggle("C", True)
        self.user_toggle("B", False)
        self.close()
        self.open()
        self.assertEqual(self.expanded(), {"C"})
        self.close()
        self.combo.load_bid(_bid(), set())
        self.open()
        self.assertEqual(self.expanded(), {"C"})
        self.close()
        self.combo.load_bid(_bid(uid="bid-2"), set())
        self.select("b1")
        self.open()
        self.assertEqual(self.expanded(), {"B"})

    def test_detached_combo_leaving_and_returning_while_closed_reopens_the_path(self):
        self.select("b1")
        self.open()
        self.user_toggle("B", False)
        self.close()
        self.select("a1")
        self.select("b1")
        self.open()
        self.assertEqual(self.expanded(), {"B"})

    def test_detached_combo_reselecting_the_selected_page_keeps_its_collapse(self):
        self.select("b1")
        self.open()
        self.user_toggle("B", False)
        self.close()
        self.select("b1")
        self.open()
        self.assertEqual(self.expanded(), set())

    def test_detached_combo_opened_by_mouse_follows_the_rules(self):
        self.select("a111")
        QtTest.QTest.mouseClick(self.combo.lineEdit(), QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertTrue(self.combo._popup.isVisible())
        self.assertEqual(self.expanded(), {"A", "A1", "A11"})


class AreaComboStillExpandsAllTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_other_tree_popups_keep_expanding_every_node(self):

        combo = TreePopupComboBoxBase()
        self.addCleanup(lambda: delete(combo) if isValid(combo) else None)
        parent = QtGui.QStandardItem("Parent")
        parent.appendRow(QtGui.QStandardItem("Child"))
        combo.popup_model().appendRow(parent)
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        self.assertTrue(combo._tree.isExpanded(parent.index()))
        combo.hidePopup()
        combo.cleanup_popup()


if __name__ == "__main__":
    unittest.main()
