import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets
from shiboken6 import delete

from tests.helpers.qt_leaks import (
    guard_top_level_widgets,
    leaked_top_levels,
    mark_live_top_levels,
)


def _run_guarded(action):
    """Run ``action`` as the body of a guarded test and return its result."""

    class Guarded(unittest.TestCase):
        def runTest(self):
            guard_top_level_widgets(self)
            action(self)

    result = unittest.TestResult()
    Guarded().run(result)
    return result


class GuardTopLevelWidgetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_a_parentless_widget_left_alive_fails_the_test(self):
        leaked = []

        def leave_one(_case):
            widget = QtWidgets.QWidget()
            widget.show()
            leaked.append(widget)

        result = _run_guarded(leave_one)
        self.addCleanup(delete, leaked[0])
        self.assertEqual(len(result.failures), 1)
        self.assertIn(
            "left top-level widgets alive: ['QWidget']", result.failures[0][1]
        )

    def test_a_deleted_or_parented_widget_passes(self):
        def tidy(case):
            gone = QtWidgets.QWidget()
            gone.show()
            case.addCleanup(delete, gone)
            later = QtWidgets.QWidget()
            later.show()
            case.addCleanup(later.deleteLater)
            parent = QtWidgets.QWidget()
            QtWidgets.QMenu(parent)
            case.addCleanup(delete, parent)

        result = _run_guarded(tidy)
        self.assertEqual((result.errors, result.failures), ([], []))

    def test_every_leak_is_found_in_the_memory_of_deleted_windows(self):
        owner = QtWidgets.QWidget()
        for _ in range(40):
            QtWidgets.QWidget(owner, QtCore.Qt.WindowType.Window)
        leaked = []

        def replace_the_windows(_case):
            delete(owner)
            leaked.extend(QtWidgets.QWidget() for _ in range(40))

        result = _run_guarded(replace_the_windows)
        for widget in leaked:
            delete(widget)
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.failures[0][1].count("'QWidget'"), 40)

    def test_an_inner_guard_does_not_hide_a_leak_from_the_outer_one(self):
        leaked = []

        def leave_one_then_guard_again(case):
            leaked.append(QtWidgets.QWidget())
            guard_top_level_widgets(case)

        result = _run_guarded(leave_one_then_guard_again)
        delete(leaked[0])
        self.assertEqual(len(result.failures), 1)

    def test_a_popup_owned_by_a_live_parent_is_not_a_leak(self):
        parent = QtWidgets.QWidget()
        self.addCleanup(delete, parent)
        mark = mark_live_top_levels()
        menu = QtWidgets.QMenu(parent)
        menu.show()
        self.addCleanup(menu.hide)
        self.assertEqual(leaked_top_levels(mark), [])


if __name__ == "__main__":
    unittest.main()
