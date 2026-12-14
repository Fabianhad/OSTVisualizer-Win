import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtTest, QtWidgets

from tests.integration.selection.real_window_support import (
    RealWindow,
    in_access_child,
    pump,
    takeoff_uids,
)


class DeleteFocusRoutingTests(unittest.TestCase):
    """The 3D view shows every checked page; the plan view shows the active page.
    Delete removes what the focused view shows as selected, through one handler."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _deletions(self, real):
        emitted = []
        real.viewer.elements_deleted.connect(
            lambda uids: emitted.append(("3d", sorted(uids)))
        )
        real.plan.elements_deleted.connect(
            lambda uids: emitted.append(("plan", sorted(uids)))
        )
        return emitted

    def _press_delete(self, widget):
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Delete)
        pump(1.5)

    @in_access_child
    def test_3d_focus_deletes_everything_selected_in_3d_in_one_undo_entry(self):
        real = RealWindow(self)
        t = real.seeded.takeoffs
        picked = [t["area_p1"], t["linear_p1"], t["area_p2"], t["parent_p2"]]
        real.pick_in_3d(picked)
        self.assertEqual(
            sorted(real.viewer.get_selected_takeoff_uids()), sorted(picked)
        )
        self.assertEqual(
            sorted(real.plan._selected_uids), sorted([t["area_p1"], t["linear_p1"]])
        )
        emitted = self._deletions(real)
        before = len(real.undo_stack)
        real.focus(real.viewer)
        self._press_delete(real.viewer)
        self.assertEqual(emitted, [("3d", sorted(picked))])
        self.assertEqual(takeoff_uids(real.seeded.db), [t["area_p1_other"]])
        self.assertNotIn(t["area_p1"], real.plan._current_takeoffs)
        self.assertNotIn(t["linear_p1"], real.plan._current_takeoffs)
        self.assertIn(t["area_p1_other"], real.plan._current_takeoffs)
        self.assertEqual(len(real.undo_stack), before + 1)
        self.assertEqual(real.viewer.get_selected_takeoff_uids(), [])
        self.assertEqual(real.dialogs, [])
        self.assertTrue(real.window._undo_service.undo())
        pump(1.5)
        self.assertEqual(len(takeoff_uids(real.seeded.db)), 6)
        self.assertTrue(real.window._undo_service.redo())
        pump(1.5)
        self.assertEqual(len(takeoff_uids(real.seeded.db)), 1)

    @in_access_child
    def test_plan_focus_deletes_only_the_plan_selection(self):
        real = RealWindow(self)
        t = real.seeded.takeoffs
        real.pick_in_3d([t["area_p1"], t["area_p2"]])
        emitted = self._deletions(real)
        before = len(real.undo_stack)
        real.focus(real.plan)
        self._press_delete(real.plan)
        self.assertEqual(emitted, [("plan", [t["area_p1"]])])
        self.assertEqual(
            takeoff_uids(real.seeded.db),
            sorted(
                [
                    t["area_p1_other"],
                    t["linear_p1"],
                    t["area_p2"],
                    t["parent_p2"],
                    t["hole_p2"],
                ],
                key=int,
            ),
        )
        self.assertEqual(len(real.undo_stack), before + 1)

    @in_access_child
    def test_3d_focus_with_only_other_page_items_selected_deletes_them(self):
        real = RealWindow(self)
        t = real.seeded.takeoffs
        real.pick_in_3d([t["area_p2"]])
        self.assertEqual(sorted(real.plan._selected_uids), [])
        emitted = self._deletions(real)
        before = len(real.undo_stack)
        real.focus(real.viewer)
        self._press_delete(real.viewer)
        self.assertEqual(emitted, [("3d", [t["area_p2"]])])
        self.assertNotIn(t["area_p2"], takeoff_uids(real.seeded.db))
        self.assertEqual(len(takeoff_uids(real.seeded.db)), 5)
        self.assertEqual(len(real.undo_stack), before + 1)

    @in_access_child
    def test_a_locked_bid_deletes_nothing_from_either_view_and_says_nothing(self):
        real = RealWindow(self, locked=True)
        self.assertTrue(real.window.ui_access_manager.is_bid_locked())
        t = real.seeded.takeoffs
        real.pick_in_3d([t["area_p1"], t["area_p2"]])
        before_rows = takeoff_uids(real.seeded.db)
        before_undo = len(real.undo_stack)
        for widget in (real.viewer, real.plan):
            with self.subTest(focus=type(widget).__name__):
                real.focus(widget)
                self._press_delete(widget)
                self.assertEqual(takeoff_uids(real.seeded.db), before_rows)
                self.assertEqual(len(real.undo_stack), before_undo)
                self.assertEqual(real.dialogs, [])


if __name__ == "__main__":
    unittest.main()
