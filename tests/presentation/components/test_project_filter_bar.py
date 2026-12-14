import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import delete

from ost_visualizer.presentation.components.project_filter import ProjectFilter
from ost_visualizer.presentation.components.project_filter_bar import (
    ProjectFilterBar,
)
from ost_visualizer.presentation.texts import (
    PROJECT_FILTER_BAR_LABEL_ALL_ESTIMATORS,
    PROJECT_FILTER_BAR_LABEL_ALL_JOB_STATUSES,
    PROJECT_FILTER_BAR_LABEL_ESTIMATOR,
    PROJECT_FILTER_BAR_LABEL_JOB_NO,
    PROJECT_FILTER_BAR_LABEL_JOB_STATUS,
    PROJECT_FILTER_BAR_LABEL_PROJECT_NAME,
)


class ProjectFilterBarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QWidget()
        self.addCleanup(delete, self.window)
        layout = QtWidgets.QVBoxLayout(self.window)
        self.bar = ProjectFilterBar(self.window)
        layout.addWidget(self.bar)
        self.window.show()
        self.changes = []
        self.bar.filter_changed.connect(
            lambda: self.changes.append(self.bar.current_filter())
        )

    def settle(self):
        QtTest.QTest.qWait(self.bar.DEBOUNCE_MS + 60)

    def test_the_bar_shows_the_four_labelled_controls_in_order(self):
        labels = [label.text() for label in self.bar.findChildren(QtWidgets.QLabel)]
        for text in (
            PROJECT_FILTER_BAR_LABEL_PROJECT_NAME,
            PROJECT_FILTER_BAR_LABEL_ESTIMATOR,
            PROJECT_FILTER_BAR_LABEL_JOB_NO,
            PROJECT_FILTER_BAR_LABEL_JOB_STATUS,
        ):
            self.assertIn(text, labels)
        self.assertEqual(
            self.bar.estimator_combo.itemText(0),
            PROJECT_FILTER_BAR_LABEL_ALL_ESTIMATORS,
        )
        self.assertEqual(
            self.bar.status_combo.itemText(0), PROJECT_FILTER_BAR_LABEL_ALL_JOB_STATUSES
        )
        order = self.bar.tab_order()
        self.assertEqual(
            order,
            [
                self.bar.name_edit,
                self.bar.name_clear_button,
                self.bar.estimator_combo,
                self.bar.job_no_edit,
                self.bar.job_no_clear_button,
                self.bar.status_combo,
            ],
        )
        for widget in order:
            self.assertTrue(widget.accessibleName())
            self.assertTrue(widget.toolTip())
        self.assertEqual(self.bar.current_filter(), ProjectFilter())

    def test_typing_applies_once_after_a_short_pause(self):
        QtTest.QTest.keyClicks(self.bar.name_edit, "hos")
        self.assertEqual(self.changes, [])
        self.settle()
        self.assertEqual(self.changes, [ProjectFilter(name="hos")])

    def test_the_x_button_clears_its_box_and_returns_focus_to_it(self):
        self.bar.job_no_edit.setText("25-")
        self.settle()
        self.bar.estimator_combo.setFocus()
        QtTest.QTest.mouseClick(
            self.bar.job_no_clear_button, QtCore.Qt.MouseButton.LeftButton
        )
        self.app.processEvents()
        self.assertEqual(self.bar.job_no_edit.text(), "")
        self.assertTrue(self.bar.job_no_edit.hasFocus())
        self.assertEqual(self.changes[-1], ProjectFilter())

    def test_escape_clears_a_filled_box_and_is_not_consumed_when_empty(self):
        self.bar.name_edit.setText("abc")
        self.bar.name_edit.setFocus()
        QtTest.QTest.keyClick(self.bar.name_edit, QtCore.Qt.Key.Key_Escape)
        self.assertEqual(self.bar.name_edit.text(), "")
        self.assertEqual(self.changes[-1], ProjectFilter())

    def test_combos_list_present_values_after_the_all_entry(self):
        self.bar.set_choices(["Bob", "Ann"], ["Won", "Bidding"])
        self.assertEqual(
            [
                self.bar.estimator_combo.itemText(i)
                for i in range(self.bar.estimator_combo.count())
            ],
            [PROJECT_FILTER_BAR_LABEL_ALL_ESTIMATORS, "Ann", "Bob"],
        )
        self.assertEqual(
            [
                self.bar.status_combo.itemText(i)
                for i in range(self.bar.status_combo.count())
            ],
            [PROJECT_FILTER_BAR_LABEL_ALL_JOB_STATUSES, "Bidding", "Won"],
        )

    def test_a_chosen_value_that_disappears_falls_back_to_all(self):
        self.bar.set_choices(["Ann", "Bob"], ["Won"])
        self.bar.estimator_combo.setCurrentIndex(2)
        self.assertEqual(self.changes[-1], ProjectFilter(estimator="Bob"))
        self.bar.set_choices(["Ann", "Bob", "Cy"], ["Won"])
        self.assertEqual(self.bar.current_filter(), ProjectFilter(estimator="Bob"))
        self.bar.set_choices(["Ann"], ["Won"])
        self.assertEqual(self.bar.current_filter(), ProjectFilter())

    def test_clear_resets_every_control(self):
        self.bar.set_choices(["Ann"], ["Won"])
        self.bar.name_edit.setText("x")
        self.bar.estimator_combo.setCurrentIndex(1)
        self.bar.clear()
        self.assertEqual(self.bar.current_filter(), ProjectFilter())

    def test_escape_is_consumed_only_by_a_filled_box(self):
        from PySide6 import QtGui

        def press():
            return QtGui.QKeyEvent(
                QtCore.QEvent.Type.KeyPress,
                QtCore.Qt.Key.Key_Escape,
                QtCore.Qt.KeyboardModifier.NoModifier,
            )

        self.assertFalse(self.bar.eventFilter(self.bar.name_edit, press()))
        self.bar.name_edit.setText("abc")
        self.assertIs(self.bar.eventFilter(self.bar.name_edit, press()), True)
        self.assertFalse(self.bar.name_edit.hasFocus())
        self.bar.job_no_edit.setText("x")
        self.assertFalse(self.bar.eventFilter(self.bar.estimator_combo, press()))
        self.assertEqual(self.bar.job_no_edit.text(), "x")

    def test_the_x_button_cancels_a_pending_report(self):
        QtTest.QTest.keyClicks(self.bar.name_edit, "hos")
        QtTest.QTest.mouseClick(
            self.bar.name_clear_button, QtCore.Qt.MouseButton.LeftButton
        )
        self.settle()
        self.assertEqual(self.changes, [ProjectFilter()])

    def test_focusing_project_name_selects_its_text(self):
        self.bar.name_edit.setText("hospital")
        self.bar.focus_name()
        self.assertEqual(self.bar.name_edit.selectedText(), "hospital")

    def test_refreshing_the_choices_reports_nothing(self):
        self.bar.set_choices(["Ann"], ["Won"])
        self.bar.estimator_combo.setCurrentIndex(1)
        self.changes.clear()
        self.bar.set_choices(["Bob"], ["Won"])
        self.bar.set_choices(["Ann", "Bob"], ["Lost"])
        self.assertEqual(self.changes, [])

    def test_clear_resets_every_control_and_reports_once(self):
        self.bar.set_choices(["Ann"], ["Won"])
        self.bar.name_edit.setText("x")
        self.bar.job_no_edit.setText("y")
        self.bar.estimator_combo.setCurrentIndex(1)
        self.bar.status_combo.setCurrentIndex(1)
        self.settle()
        self.changes.clear()
        self.bar.clear()
        self.settle()
        self.assertEqual(self.changes, [ProjectFilter()])


if __name__ == "__main__":
    unittest.main()
