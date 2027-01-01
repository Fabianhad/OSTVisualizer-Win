import sys
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.cover_sheet import CoverSheetData, JobStatus
from ost_visualizer.domain.entities.employee import Employee, PayClass
from ost_visualizer.presentation.dialogs.areas_dialog import BidAreasDialog
from ost_visualizer.presentation.dialogs.cover_sheet.dialog import (
    CoverSheetDialog,
    CoverSheetDialogSources,
)
from ost_visualizer.presentation.dialogs.employee_detail_dialog import (
    EmployeeDetailDialog,
)
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialog
from ost_visualizer.presentation.dialogs.job_statuses_dialog import JobStatusesDialog
from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassListDialog,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)
from tests.helpers.workspace_state import make_workspace_state_model
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
)

_DETAIL = "ost_visualizer.presentation.dialogs.employee_detail_dialog"
_PICKER = "ost_visualizer.presentation.utils.dialog"


class NestedParentCompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_nested_terminal_result_does_not_project_into_closed_cover_sheet(self):
        for kind in ("employee", "status"):
            for closed in (False, True):
                for success in (False, True):
                    with self.subTest(kind=kind, closed=closed, success=success):
                        callbacks = []

                        def queue(changes, completed, *, callbacks=callbacks):
                            callbacks.append(completed)
                            return True

                        employees = [Employee("1", first_name="Old")]
                        statuses = [JobStatus("1", "Old")]
                        reload_employees = Mock(return_value=(employees, []))
                        reload_statuses = Mock(return_value=statuses)
                        parent = CoverSheetDialog(
                            _master_data_support_FakeIconProvider(),
                            None,
                            CoverSheetData(
                                "bid",
                                "1",
                                "Job",
                                "1",
                                "",
                                "",
                                "1",
                                "",
                                employees=employees,
                                job_statuses=statuses,
                            ),
                            make_workspace_state_model(),
                            sources=CoverSheetDialogSources(
                                save_employees_async_fn=queue,
                                save_job_statuses_async_fn=queue,
                                reload_employees_fn=reload_employees,
                                reload_job_statuses_fn=reload_statuses,
                            ),
                        )
                        parent.edit_project_name.setText("Parent draft")
                        draft_combo = (
                            parent.combo_estimator
                            if kind == "employee"
                            else parent.combo_job_status
                        )
                        draft_combo.setEditText("Typed draft")
                        child_type = (
                            EmployeesDialog if kind == "employee" else JobStatusesDialog
                        )
                        executed = []

                        def exercise(
                            child,
                            *,
                            callbacks=callbacks,
                            closed=closed,
                            executed=executed,
                            kind=kind,
                            parent=parent,
                            success=success,
                        ):
                            executed.append(child)
                            child.tree.setCurrentItem(child.tree.topLevelItem(0))
                            if kind == "employee":
                                child._employees[0].first_name = "Edited"
                            else:
                                child.tree.currentItem().setText(0, "Edited")
                            child.accept()
                            self.assertEqual(len(callbacks), 1)
                            if closed:
                                parent.reject()
                                combo = (
                                    parent.combo_estimator
                                    if kind == "employee"
                                    else parent.combo_job_status
                                )
                                combo.setEditText("Retired parent draft")
                            callbacks[0](success, {})
                            if not success:
                                child.reject()
                            return child.result()

                        try:
                            with patch.object(
                                parent,
                                "_replace_combo_items",
                                wraps=parent._replace_combo_items,
                            ) as rebuild:
                                with patch.object(child_type, "exec", exercise):
                                    if kind == "employee":
                                        parent._open_employees_dialog()
                                    else:
                                        parent._open_job_statuses_dialog()
                                self.assertEqual(len(executed), 1)
                                reload_fn = (
                                    reload_employees
                                    if kind == "employee"
                                    else reload_statuses
                                )
                                if closed:
                                    combo = (
                                        parent.combo_estimator
                                        if kind == "employee"
                                        else parent.combo_job_status
                                    )
                                    self.assertEqual(
                                        combo.currentText(), "Retired parent draft"
                                    )
                                self.assertEqual(
                                    reload_fn.call_count, 1 if closed else 2
                                )
                                self.assertEqual(rebuild.call_count, 0 if closed else 1)
                                self.assertEqual(
                                    parent.edit_project_name.text(), "Parent draft"
                                )
                                if not closed:
                                    # A cancelled nested dialog restores the typed
                                    # combo draft; an accepted one replaces it
                                    # with the dialog's selection.
                                    if success:
                                        self.assertNotEqual(
                                            draft_combo.currentText(), "Typed draft"
                                        )
                                    else:
                                        self.assertEqual(
                                            draft_combo.currentText(), "Typed draft"
                                        )
                        finally:
                            parent.reject()
                            delete(parent)

    def test_an_uncertain_entry_is_offered_by_the_cover_sheet_that_stays_open(self):
        statuses = [JobStatus("1", "Open")]
        classes = [PayClass("1", "Regular")]
        employees = [Employee("1", "1", "Ava", "Lee", pay_class_uid="1")]

        def uncertain(rows, kind):
            def save(changes):
                rows.extend(kind("2", row["name"]) for row in changes["new"])
                raise RuntimeError(
                    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
                )

            return save

        parent = CoverSheetDialog(
            _master_data_support_FakeIconProvider(),
            None,
            CoverSheetData(
                *("bid", "1", "Job", "1", "", "", "1", ""),
                employees=list(employees),
                job_statuses=list(statuses),
            ),
            make_workspace_state_model(),
            sources=CoverSheetDialogSources(
                save_job_statuses_fn=uncertain(statuses, JobStatus),
                save_pay_classes_fn=uncertain(classes, PayClass),
                reload_employees_fn=lambda: (list(employees), list(classes)),
                reload_job_statuses_fn=lambda: list(statuses),
            ),
        )
        self.addCleanup(delete, parent)
        self.addCleanup(parent.reject)
        parent.show()

        def add(picker):
            picker._on_new_with_name("Won")
            picker.show()
            picker.btn_select.click()
            self.assertFalse(picker.isVisible())
            return picker.result()

        chosen = []

        def use_the_class(detail):
            detail._btn_pay_class_picker.click()
            detail.combo_pay_class.setEditText("Won")
            detail.btn_ok.click()
            chosen.append(detail.get_results()[0].pay_class_uid)
            return detail.result()

        def change(picker):
            picker.tree.setCurrentItem(picker.tree.topLevelItem(0))
            picker.btn_change.click()
            return picker.result()

        with (
            patch(f"{_PICKER}.show_warning") as warning,
            patch(f"{_DETAIL}.show_warning") as unexpected,
            patch(f"{_DETAIL}.confirm_not_found", return_value=False),
            patch.object(sys, "excepthook") as raised,
            patch.object(JobStatusesDialog, "exec", add),
            patch.object(PayrollClassListDialog, "exec", add),
            patch.object(EmployeeDetailDialog, "exec", use_the_class),
            patch.object(EmployeesDialog, "exec", change),
        ):
            parent._btn_job_status_picker.click()
            parent._btn_employees.click()
        raised.assert_not_called()
        unexpected.assert_not_called()
        self.assertEqual(warning.call_count, 2)
        self.assertTrue(parent.isVisible())
        self.assertGreater(parent.combo_job_status.findText("Won"), -1)
        self.assertEqual(chosen, ["2"])
        self.assertEqual([row.name for row in classes], ["Regular", "Won"])

    def test_bid_areas_return_does_not_refresh_closed_cover_sheet(self):

        for closed in (False, True):
            for accepted in (False, True):
                with self.subTest(closed=closed, accepted=accepted):
                    parent = CoverSheetDialog(
                        _master_data_support_FakeIconProvider(),
                        None,
                        CoverSheetData("bid", "1", "Job", "", "", "", "", ""),
                        make_workspace_state_model(),
                        sources=CoverSheetDialogSources(
                            reload_bid_areas_fn=lambda: [
                                BidArea(
                                    uid="area",
                                    bid_uid="bid",
                                    name="Old",
                                    parent_uid="",
                                    sequence=0,
                                )
                            ],
                            save_bid_areas_fn=lambda changes: {},
                        ),
                    )

                    def refresh(*, parent=parent):
                        parent.edit_project_name.setText("Reloaded")
                        return True

                    refresh_spy = Mock(side_effect=refresh)
                    parent._refresh_fn = refresh_spy
                    executed = []

                    def exercise(
                        child,
                        *,
                        accepted=accepted,
                        closed=closed,
                        executed=executed,
                        parent=parent,
                    ):
                        executed.append(child)
                        child.tree.topLevelItem(0).setText(0, "Saved Area")
                        self.assertTrue(child.flush_pending_save())
                        self.assertTrue(child.has_saved_changes())
                        if closed:
                            parent.reject()
                        parent.edit_project_name.setText("Newer draft")
                        if accepted:
                            child.accept()
                        else:
                            child.reject()
                        return child.result()

                    try:
                        with patch.object(BidAreasDialog, "exec", exercise):
                            parent._open_bid_areas_dialog()
                        self.assertEqual(len(executed), 1)
                        self.assertEqual(
                            parent.edit_project_name.text(),
                            "Newer draft" if closed else "Reloaded",
                        )
                        self.assertEqual(refresh_spy.call_count, 0 if closed else 1)
                    finally:
                        parent.reject()
                        delete(parent)
