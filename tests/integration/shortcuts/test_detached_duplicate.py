import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtTest, QtWidgets

from tests.integration.selection.real_window_support import (
    RealWindow,
    in_access_child,
    pump,
    rect_annotation_uids,
    takeoff_uids,
)

_CTRL = QtCore.Qt.KeyboardModifier.ControlModifier


def _annotation_key(plan):
    keys = sorted(plan._current_annotations)
    if len(keys) != 1:
        raise AssertionError(keys)
    return keys[0]


def _new_annotation(plan, existing):
    added = [key for key in plan._current_annotations if key not in existing]
    if len(added) != 1:
        raise AssertionError(added)
    annotation = plan._current_annotations[added[0]]
    xs, ys = annotation.position[0::2], annotation.position[1::2]
    shape = (
        annotation.annotation_type,
        annotation.color,
        round(max(xs) - min(xs), 6),
        round(max(ys) - min(ys), 6),
    )
    return shape, [round(value, 6) for value in annotation.position]


class DetachedDuplicateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _open_detached(self, real):
        real.window.menu_controller._actions["annotation_window"].trigger()
        pump(1.5)
        detached = real.window._annotation_view_manager._window
        self.assertIsNotNone(detached)
        return detached

    def _press(self, widget, key, window=None):
        if window is not None:
            window.activateWindow()
        widget.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        QtTest.QTest.keyClick(widget, key, _CTRL)
        pump(1.5)

    @in_access_child
    def test_ctrl_d_in_a_detached_window_duplicates_like_the_main_window(self):
        real = RealWindow(self)
        db = real.seeded.db
        main_plan = real.plan
        key = _annotation_key(main_plan)
        main_plan.set_selected_uids({key}, emit=True)
        existing = set(main_plan._current_annotations)
        self._press(main_plan, QtCore.Qt.Key.Key_D, real.window)
        self.assertEqual(len(rect_annotation_uids(db)), 2)
        main_result = _new_annotation(main_plan, existing)
        self.assertTrue(real.window._undo_service.undo())
        pump(1.5)
        self.assertEqual(len(rect_annotation_uids(db)), 1)
        detached = self._open_detached(real)
        plan = detached.plan_view
        plan.set_selected_uids({_annotation_key(plan)}, emit=True)
        existing = set(plan._current_annotations)
        takeoffs_before = takeoff_uids(db)
        undo_before = len(detached._undo_svc._undo_stack)
        self._press(plan, QtCore.Qt.Key.Key_D, detached)
        self.assertEqual(len(rect_annotation_uids(db)), 2)
        self.assertEqual(takeoff_uids(db), takeoffs_before)
        duplicate_shape, duplicate_position = _new_annotation(plan, existing)
        self.assertEqual(duplicate_shape, main_result[0])
        self.assertEqual(len(detached._undo_svc._undo_stack), undo_before + 1)
        self._press(plan, QtCore.Qt.Key.Key_Z, detached)
        self.assertEqual(len(rect_annotation_uids(db)), 1)
        self._press(plan, QtCore.Qt.Key.Key_Y, detached)
        self.assertEqual(len(rect_annotation_uids(db)), 2)
        self._press(plan, QtCore.Qt.Key.Key_Z, detached)
        self.assertEqual(len(rect_annotation_uids(db)), 1)
        plan.set_selected_uids({_annotation_key(plan)}, emit=True)
        existing = set(plan._current_annotations)
        self._press(plan, QtCore.Qt.Key.Key_C, detached)
        self._press(plan, QtCore.Qt.Key.Key_V, detached)
        self.assertEqual(
            _new_annotation(plan, existing), (duplicate_shape, duplicate_position)
        )
        self.assertEqual(real.dialogs, [])

    @in_access_child
    def test_ctrl_d_on_a_locked_bid_in_a_detached_window_does_nothing_silently(self):
        real = RealWindow(self, locked=True)
        detached = self._open_detached(real)
        plan = detached.plan_view
        plan.set_selected_uids({_annotation_key(plan)}, emit=True)
        undo_before = len(detached._undo_svc._undo_stack)
        self._press(plan, QtCore.Qt.Key.Key_D, detached)
        self.assertEqual(len(rect_annotation_uids(real.seeded.db)), 1)
        self.assertEqual(len(detached._undo_svc._undo_stack), undo_before)
        self.assertEqual(real.dialogs, [])

    @in_access_child
    def test_ctrl_x_cuts_nothing_in_a_detached_window_or_the_main_window(self):
        real = RealWindow(self)
        db = real.seeded.db
        real.plan.set_selected_uids({_annotation_key(real.plan)}, emit=True)
        self._press(real.plan, QtCore.Qt.Key.Key_X, real.window)
        self.assertEqual(len(rect_annotation_uids(db)), 1)
        detached = self._open_detached(real)
        plan = detached.plan_view
        plan.set_selected_uids({_annotation_key(plan)}, emit=True)
        self._press(plan, QtCore.Qt.Key.Key_X, detached)
        self.assertEqual(len(rect_annotation_uids(db)), 1)
        self.assertEqual(len(takeoff_uids(db)), 6)


if __name__ == "__main__":
    unittest.main()
