import itertools
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete

from ost_visualizer.domain.entities.employee import Employee, PayClass
from ost_visualizer.presentation.dialogs.employee_detail_dialog import (
    EmployeeDetailDialog,
)
from ost_visualizer.presentation.dtos.employee_edit_dtos import EmployeeRecord
from ost_visualizer.presentation.dtos.picker_dialog_result_dto import (
    PickerDialogResult,
)
from ost_visualizer.presentation.texts import (
    COMBO_IDENTITY_MESSAGE_MATCHES_MORE_THAN_ONE_ITEM,
    EMPLOYEE_DETAIL_DIALOG_MESSAGE_THE_CHOSEN_CLASS_NO_LONGER_EXISTS,
    EMPLOYEE_DETAIL_DIALOG_TITLE_EMPLOYEE_DETAIL,
)
from tests.helpers.workspace_state import (
    make_workspace_state_model,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    _app as _master_data_support__app,
)


def _destroyed_payroll_dialog() -> AssertionError:
    return AssertionError("destroyed payroll dialog must not be read")


class EmployeeDetailValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def tearDown(self):
        self.app.processEvents()

    def test_employee_detail_cannot_navigate_past_invalid_required_fields(self):
        employees = [
            EmployeeRecord(
                uid="emp-1",
                employee_no="1",
                first_name="Ava",
                last_name="Lee",
            ),
            EmployeeRecord(
                uid="emp-2",
                employee_no="2",
                first_name="Mia",
                last_name="Ray",
            ),
        ]
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            employees,
            0,
            make_workspace_state_model(),
        )
        try:
            dialog.edit_first_name.clear()
            with patch(
                "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                "show_warning"
            ) as warning:
                dialog._on_next()
            self.assertEqual(dialog._current_index, 0)
            self.assertEqual(dialog.get_results()[0].first_name, "Ava")
            warning.assert_called_once_with(
                dialog,
                EMPLOYEE_DETAIL_DIALOG_TITLE_EMPLOYEE_DETAIL,
                "First Name is required.",
                validation=True,
            )
            self.assertEqual(dialog.edit_last_name.text(), "Lee")
            dialog.edit_last_name.clear()
            dialog.edit_employee_no.clear()
            with patch(
                "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                "show_warning"
            ) as warning:
                dialog._on_next()
            warning.assert_called_once_with(
                dialog,
                EMPLOYEE_DETAIL_DIALOG_TITLE_EMPLOYEE_DETAIL,
                "First Name is required.\nLast Name is required.\n"
                "Employee Number is required.",
                validation=True,
            )
            self.assertEqual(dialog._current_index, 0)
            self.assertEqual(dialog.get_results()[0].employee_no, "1")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_navigation_saves_valid_edits_before_moving(self):
        employees = [
            EmployeeRecord(
                uid="emp-1", employee_no="1", first_name="Ava", last_name="Lee"
            ),
            EmployeeRecord(
                uid="emp-2", employee_no="2", first_name="Mia", last_name="Ray"
            ),
        ]
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            employees,
            0,
            make_workspace_state_model(),
        )
        try:
            self.assertFalse(dialog.btn_previous.isEnabled())
            self.assertTrue(dialog.btn_next.isEnabled())
            dialog.edit_first_name.setText("  Zed ")
            with patch(
                "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                "show_warning"
            ) as warning:
                dialog._on_next()
            warning.assert_not_called()
            self.assertEqual(dialog._current_index, 1)
            self.assertEqual(dialog.get_results()[0].first_name, "Zed")
            self.assertEqual(dialog.edit_first_name.text(), "Mia")
            self.assertTrue(dialog.btn_previous.isEnabled())
            self.assertFalse(dialog.btn_next.isEnabled())
            dialog._on_previous()
            self.assertEqual(dialog._current_index, 0)
            self.assertEqual(dialog.edit_first_name.text(), "Zed")
            self.assertEqual(dialog.get_current_uid(), "emp-1")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_cannot_navigate_past_unknown_pay_class(self):
        employees = [
            EmployeeRecord(
                uid="emp-1",
                employee_no="1",
                first_name="Ava",
                last_name="Lee",
                pay_class_uid="pay-1",
            ),
            EmployeeRecord(
                uid="emp-2",
                employee_no="2",
                first_name="Mia",
                last_name="Ray",
            ),
        ]
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            employees,
            0,
            make_workspace_state_model(),
            pay_classes=[PayClass(uid="pay-1", name="Regular")],
        )
        try:
            dialog.combo_pay_class.setEditText("Unknown")
            with patch(
                "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                "confirm_not_found",
                return_value=False,
            ) as confirm:
                dialog._on_next()
            self.assertEqual(dialog._current_index, 0)
            self.assertEqual(dialog.get_results()[0].pay_class_uid, "pay-1")
            confirm.assert_called_once_with(dialog, "Unknown")
            with (
                patch(
                    "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                    "confirm_not_found",
                    return_value=True,
                ),
                patch.object(dialog, "_open_payroll_class_dialog") as open_picker,
            ):
                dialog._on_next()
            open_picker.assert_called_once_with(initial_name="Unknown")
            self.assertEqual(dialog._current_index, 0)
            self.assertEqual(dialog.get_results()[0].pay_class_uid, "pay-1")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_preserves_selected_duplicate_pay_class_uid(self):
        employees = [
            EmployeeRecord(
                uid="emp-1",
                employee_no="1",
                first_name="Ava",
                last_name="Lee",
                pay_class_uid="pay-2",
            )
        ]
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            employees,
            0,
            make_workspace_state_model(),
            pay_classes=[
                PayClass(uid="pay-1", name="Regular"),
                PayClass(uid="pay-2", name="Regular"),
            ],
        )
        try:
            self.assertEqual(dialog.combo_pay_class.currentData(), "pay-2")
            dialog._save_current()
            self.assertEqual(dialog.get_results()[0].pay_class_uid, "pay-2")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_rejects_case_colliding_employee_number(self):
        employees = [
            EmployeeRecord(
                uid="emp-1",
                employee_no="E100",
                first_name="Ava",
                last_name="Lee",
            ),
            EmployeeRecord(
                uid="emp-2",
                employee_no="e100",
                first_name="Mia",
                last_name="Ray",
            ),
        ]
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            employees,
            1,
            make_workspace_state_model(),
        )
        try:
            with patch(
                "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                "show_warning"
            ) as warning:
                self.assertFalse(dialog._validate_current())
            warning.assert_called_once_with(
                dialog,
                EMPLOYEE_DETAIL_DIALOG_TITLE_EMPLOYEE_DETAIL,
                "Employee Number is already in use by another employee.",
                validation=True,
            )
            dialog.edit_employee_no.setText("E101")
            with patch(
                "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                "show_warning"
            ) as warning:
                self.assertTrue(dialog._validate_current())
            warning.assert_not_called()
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_rejects_typed_ambiguous_pay_class_name(self):
        employees = [
            EmployeeRecord(
                uid="emp-1",
                employee_no="1",
                first_name="Ava",
                last_name="Lee",
            )
        ]
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            employees,
            0,
            make_workspace_state_model(),
            pay_classes=[
                PayClass(uid="pay-1", name="Regular"),
                PayClass(uid="pay-2", name="Regular"),
            ],
        )
        try:
            dialog.combo_pay_class.setCurrentIndex(-1)
            dialog.combo_pay_class.setEditText("Regular")
            with patch(
                "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                "show_warning"
            ) as warning:
                self.assertFalse(dialog._validate_current())
            warning.assert_called_once_with(
                dialog,
                EMPLOYEE_DETAIL_DIALOG_TITLE_EMPLOYEE_DETAIL,
                COMBO_IDENTITY_MESSAGE_MATCHES_MORE_THAN_ONE_ITEM.format(
                    entered_name="Regular"
                ),
                validation=True,
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_stops_after_payroll_dialog_destroys_parent(self):
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            [EmployeeRecord(uid="emp-1", first_name="Ava")],
            0,
            make_workspace_state_model(),
            pay_classes=[PayClass(uid="pay-1", name="Regular")],
        )

        class DestroyingPayrollDialog(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(parent)

            def exec(self):
                delete(self.parent())
                return QtWidgets.QDialog.DialogCode.Rejected

            @property
            def was_cancelled(self):
                raise _destroyed_payroll_dialog()

            def cleanup(self):
                pass

        with patch(
            "ost_visualizer.presentation.dialogs.employee_detail_dialog."
            "PayrollClassListDialog",
            DestroyingPayrollDialog,
        ):
            dialog._open_payroll_class_dialog()
        self.assertIsNone(dialog._active_payroll_dialog)
        self.assertEqual(
            [(pc.uid, pc.name) for pc in dialog._pay_classes],
            [("pay-1", "Regular")],
        )

    def test_employee_detail_payroll_dialog_result_updates_pay_class_combo(self):
        class ResultPayrollDialog(QtWidgets.QDialog):
            accepted_result = True
            deleted_uids = frozenset()

            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(parent)

            def exec(self):
                if self.accepted_result:
                    return QtWidgets.QDialog.DialogCode.Accepted
                return QtWidgets.QDialog.DialogCode.Rejected

            @property
            def was_cancelled(self):
                return not self.accepted_result

            @property
            def persisted_deleted_uids(self):
                return self.deleted_uids

            def get_result(self):
                return PickerDialogResult(
                    selected_uid="pay-2",
                    items=[
                        PayClass(uid="pay-1", name="Regular"),
                        PayClass(uid="pay-2", name="Night"),
                    ],
                )

            def cleanup(self):
                pass

        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                dialog = EmployeeDetailDialog(
                    _master_data_support_FakeIconProvider(),
                    [
                        EmployeeRecord(
                            uid="emp-1", first_name="Ava", pay_class_uid="pay-1"
                        )
                    ],
                    0,
                    make_workspace_state_model(),
                    pay_classes=[PayClass(uid="pay-1", name="Regular")],
                )
                self.addCleanup(delete, dialog)

                class Variant(ResultPayrollDialog):
                    accepted_result = accepted
                    deleted_uids = frozenset({"pay-1"})

                with patch(
                    "ost_visualizer.presentation.dialogs.employee_detail_dialog."
                    "PayrollClassListDialog",
                    Variant,
                ):
                    dialog._open_payroll_class_dialog()
                if accepted:
                    self.assertEqual(dialog.combo_pay_class.currentData(), "pay-2")
                    self.assertEqual(dialog.combo_pay_class.currentText(), "Night")
                    self.assertEqual(
                        [pc.uid for pc in dialog.get_pay_classes()],
                        ["pay-1", "pay-2"],
                    )
                else:
                    self.assertEqual(dialog.get_pay_classes(), [])
                    self.assertEqual(dialog.combo_pay_class.count(), 0)
                    self.assertEqual(dialog.combo_pay_class.currentText(), "")


_MODULE = "ost_visualizer.presentation.dialogs.employee_detail_dialog"


_FIELDS = (
    "employee_no",
    "first_name",
    "last_name",
    "address1",
    "address2",
    "city",
    "state",
    "zip",
    "home_phone",
    "mobile_phone",
    "email",
)


def _values(mark):
    return {name: f"{name} {mark}" for name in _FIELDS}


class EmployeeDetailFieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def _dialog(self, index=0, *, added=(), names=("Regular", "Night")):
        dialog = EmployeeDetailDialog(
            _master_data_support_FakeIconProvider(),
            [
                *(
                    EmployeeRecord(f"emp-{mark}", pay_class_uid=pay, **_values(mark))
                    for mark, pay in (("1", "pay-1"), ("2", "pay-2"), ("3", ""))
                ),
                *added,
            ],
            index,
            make_workspace_state_model(),
            pay_classes=[
                PayClass(f"pay-{number}", name) for number, name in enumerate(names, 1)
            ],
        )
        self.addCleanup(delete, dialog)
        self.addCleanup(dialog.cleanup)
        dialog.show()
        return dialog

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _shown(self, dialog):
        return {name: getattr(dialog, f"edit_{name}").text() for name in _FIELDS}

    def _stored(self, record):
        return {name: getattr(record, name) for name in _FIELDS}

    def test_every_field_is_shown_and_ok_returns_every_typed_value(self):
        dialog = self._dialog(1)
        self.assertEqual(self._shown(dialog), _values("2"))
        self.assertEqual(dialog.combo_pay_class.currentText(), "Night")
        for name in _FIELDS:
            getattr(dialog, f"edit_{name}").setText(f"  {name} typed ")
        dialog.combo_pay_class.setCurrentIndex(0)
        self._click(dialog.btn_ok)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertFalse(dialog.isVisible())
        results = dialog.get_results()
        self.assertEqual(self._stored(results[1]), _values("typed"))
        self.assertEqual(results[1].pay_class_uid, "pay-1")
        self.assertEqual(self._stored(results[0]), _values("1"))
        self.assertEqual(self._stored(results[2]), _values("3"))

    def test_ok_with_a_missing_name_stays_open_and_returns_nothing_typed(self):
        dialog = self._dialog()
        dialog.edit_last_name.clear()
        dialog.edit_city.setText("Typed")
        with patch(
            "ost_visualizer.presentation.dialogs.employee_detail_dialog.show_warning"
        ) as warning:
            self._click(dialog.btn_ok)
        warning.assert_called_once()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self._stored(dialog.get_results()[0]), _values("1"))

    def test_the_buttons_walk_the_employees_and_stop_at_a_missing_name(self):
        dialog = self._dialog(1)
        self._click(dialog.btn_next)
        self.assertEqual(self._shown(dialog), _values("3"))
        self.assertEqual(dialog.combo_pay_class.currentText(), "")
        self.assertFalse(dialog.btn_next.isEnabled())
        self._click(dialog.btn_previous)
        self._click(dialog.btn_previous)
        self.assertEqual(self._shown(dialog), _values("1"))
        self.assertFalse(dialog.btn_previous.isEnabled())
        self._click(dialog.btn_next)
        dialog.edit_first_name.clear()
        with patch(
            "ost_visualizer.presentation.dialogs.employee_detail_dialog.show_warning"
        ) as warning:
            self._click(dialog.btn_previous)
        warning.assert_called_once()
        self.assertEqual(dialog.get_current_uid(), "emp-2")

    def test_cancel_closes_without_the_typed_values(self):
        dialog = self._dialog()
        dialog.edit_city.setText("Typed")
        self._click(dialog.btn_cancel)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        self.assertEqual(self._stored(dialog.get_results()[0]), _values("1"))

    def test_a_locked_dialog_accepts_no_input_and_opens_again(self):
        dialog = self._dialog(1)
        controls = [
            *(getattr(dialog, f"edit_{name}") for name in _FIELDS),
            dialog.combo_pay_class,
            dialog._btn_pay_class_picker,
            dialog.btn_ok,
            dialog.btn_previous,
            dialog.btn_next,
        ]
        dialog.set_interactive(False)
        self.assertFalse(any(control.isEnabled() for control in controls))
        self.assertTrue(dialog.btn_cancel.isEnabled())
        dialog.set_interactive(True)
        self.assertTrue(all(control.isEnabled() for control in controls))

    def test_a_refresh_shows_every_field_changed_elsewhere(self):
        dialog = self._dialog()
        dialog.refresh_employees(
            [
                Employee(f"emp-{mark}", pay_class_uid="pay-2", **_values("new"))
                for mark in ("1", "2", "3")
            ]
        )
        self.assertEqual(self._shown(dialog), _values("new"))
        self.assertEqual(dialog.combo_pay_class.currentText(), "Night")

    def test_a_refresh_keeps_every_typed_field(self):
        dialog = self._dialog()
        for name in _FIELDS:
            getattr(dialog, f"edit_{name}").setText(f"{name} typed")
        dialog.refresh_employees(
            [
                Employee(f"emp-{mark}", pay_class_uid="pay-1", **_values("new"))
                for mark in ("1", "2", "3")
            ]
        )
        self.assertEqual(self._shown(dialog), _values("typed"))

    def _employees(self, *marks, pay="pay-1"):
        return [
            Employee(f"emp-{mark}", pay_class_uid=pay, **_values(mark))
            for mark in marks
        ]

    def _walk(self, dialog):
        return dialog.btn_previous.isEnabled(), dialog.btn_next.isEnabled()

    def test_values_typed_before_previous_and_next_are_returned(self):
        dialog = self._dialog(1)
        dialog.edit_city.setText("Second")
        self._click(dialog.btn_previous)
        dialog.edit_city.setText("First")
        self._click(dialog.btn_next)
        self._click(dialog.btn_ok)
        self.assertEqual(
            [record.city for record in dialog.get_results()],
            ["First", "Second", "city 3"],
        )

    def test_a_locked_dialog_at_either_end_unlocks_only_the_way_that_exists(self):
        for index, walk in ((0, (False, True)), (2, (True, False))):
            with self.subTest(index=index):
                dialog = self._dialog(index)
                dialog.set_interactive(False)
                self.assertEqual(self._walk(dialog), (False, False))
                dialog.set_interactive(True)
                self.assertEqual(self._walk(dialog), walk)

    def test_the_shown_employee_stays_when_neighbours_are_deleted_elsewhere(self):
        for marks, walk in (
            (("1", "2", "3"), (True, True)),
            (("2", "3"), (False, True)),
            (("1", "2"), (True, False)),
            (("2",), (False, False)),
        ):
            with self.subTest(marks=marks):
                dialog = self._dialog(1)
                dialog.edit_city.setText("Typed")
                dialog.refresh_employees(self._employees(*marks))
                self.assertEqual(dialog.get_current_uid(), "emp-2")
                self.assertEqual(self._walk(dialog), walk)
                self._click(dialog.btn_ok)
                self.assertEqual(
                    {record.uid: record.city for record in dialog.get_results()},
                    {
                        f"emp-{mark}": "Typed" if mark == "2" else f"city {mark}"
                        for mark in marks
                    },
                )

    def test_the_dialog_closes_when_its_employee_is_deleted_elsewhere(self):
        dialog = self._dialog(2)
        dialog.refresh_employees(self._employees("1", "2"))
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        self.assertIsNone(dialog.get_current_uid())
        dialog.set_interactive(True)
        self.assertFalse(dialog.btn_ok.isEnabled())
        self.assertEqual(self._walk(dialog), (False, False))

    def test_a_typed_pay_class_name_survives_a_refresh(self):
        dialog = self._dialog()
        dialog.combo_pay_class.setEditText("Weekend")
        dialog.refresh_employees(
            self._employees("1", "2", "3", pay="pay-2"),
            [PayClass("pay-1", "Regular"), PayClass("pay-2", "Late")],
        )
        self.assertEqual(dialog.combo_pay_class.currentText(), "Weekend")

    def test_a_new_employee_being_typed_survives_a_change_elsewhere(self):
        dialog = self._dialog(3, added=[EmployeeRecord("new_0", is_new=True)])
        for name in _FIELDS:
            getattr(dialog, f"edit_{name}").setText(f"{name} typed")
        dialog.combo_pay_class.setCurrentIndex(1)
        dialog.refresh_employees(self._employees("1", "2"))
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self._shown(dialog), _values("typed"))
        self._click(dialog.btn_ok)
        results = dialog.get_results()
        self.assertEqual(
            [record.uid for record in results], ["emp-1", "emp-2", "new_0"]
        )
        self.assertEqual(self._stored(results[2]), _values("typed"))
        self.assertEqual((results[2].is_new, results[2].pay_class_uid), (True, "pay-2"))

    def test_a_chosen_pay_class_survives_a_change_elsewhere(self):
        dialog = self._dialog()
        dialog.combo_pay_class.setCurrentIndex(1)
        dialog.refresh_employees(
            [Employee("emp-1", pay_class_uid="pay-1", **_values("new"))]
        )
        self.assertEqual(dialog.combo_pay_class.currentText(), "Night")
        self._click(dialog.btn_ok)
        self.assertEqual(dialog.get_results()[0].pay_class_uid, "pay-2")

    def test_a_typed_pay_class_name_survives_a_change_of_the_employee(self):
        dialog = self._dialog()
        dialog.combo_pay_class.setEditText("Weekend")
        dialog.refresh_employees(self._employees("1", "2", "3", pay="pay-2"))
        self.assertEqual(dialog.combo_pay_class.currentText(), "Weekend")

    def test_the_pay_class_list_is_locked_while_on_screen_takeoff_runs(self):
        dialog = self._dialog()
        states = []

        def lock_and_unlock(picker):
            for enabled in (False, True):
                dialog.set_interactive(enabled)
                states.append(picker.btn_new.isEnabled())
            return picker.result()

        with patch(f"{_MODULE}.PayrollClassListDialog.exec", lock_and_unlock):
            self._click(dialog._btn_pay_class_picker)
        self.assertEqual(states, [False, True])

    def test_the_pay_class_list_opens_for_a_typed_name_that_two_classes_have(self):
        dialog = self._dialog(2, names=("Regular", "Regular"))
        dialog.combo_pay_class.setEditText("Regular")
        opened = []

        def look(picker):
            opened.append(
                (picker.tree.topLevelItemCount(), len(picker.tree.selectedItems()))
            )
            return picker.result()

        with patch(f"{_MODULE}.PayrollClassListDialog.exec", look):
            self._click(dialog._btn_pay_class_picker)
        self.assertEqual(opened, [(2, 0)])

    @contextmanager
    def _told_once(self):
        with patch(f"{_MODULE}.show_warning") as warning:
            yield
            QtCore.QCoreApplication.processEvents()
        self.assertEqual(
            [shown.args[1:] for shown in warning.call_args_list],
            [
                (
                    EMPLOYEE_DETAIL_DIALOG_TITLE_EMPLOYEE_DETAIL,
                    EMPLOYEE_DETAIL_DIALOG_MESSAGE_THE_CHOSEN_CLASS_NO_LONGER_EXISTS,
                )
            ],
        )

    def _delete_elsewhere(self, dialog, *left, stored=("1", "2"), employees=False):
        classes = [PayClass(f"pay-{n}", f"Class {n}") for n in left]
        if employees:
            rows = [
                Employee(
                    f"emp-{mark}",
                    pay_class_uid=f"pay-{mark}" if mark in stored else "",
                    **_values(mark),
                )
                for mark in ("1", "2", "3")
            ]
            dialog.refresh_employees(rows, classes)
        else:
            dialog.refresh_pay_classes(classes)

    def test_a_chosen_pay_class_deleted_elsewhere_goes_back_to_the_previous_one(self):
        for employees in (False, True):
            with self.subTest(employees=employees):
                dialog = self._dialog(names=("Regular", "Night", "Day"))
                dialog.combo_pay_class.setCurrentIndex(2)
                with self._told_once():
                    self._delete_elsewhere(dialog, "1", "2", employees=employees)
                self.assertEqual(dialog.combo_pay_class.currentText(), "Class 1")
                self._click(dialog.btn_ok)
                self.assertEqual(dialog.get_results()[0].pay_class_uid, "pay-1")

    def test_a_stored_pay_class_deleted_elsewhere_leaves_the_field_empty(self):
        for chosen, employees in itertools.product((0, 2), (False, True)):
            with self.subTest(chosen=chosen, employees=employees):
                dialog = self._dialog(names=("Regular", "Night", "Day"))
                dialog.combo_pay_class.setCurrentIndex(chosen)
                with self._told_once():
                    self._delete_elsewhere(
                        dialog, "2", stored=("2",), employees=employees
                    )
                self.assertEqual(dialog.combo_pay_class.currentText(), "")
                self._click(dialog.btn_ok)
                self.assertEqual(dialog.get_results()[0].pay_class_uid, "")

    def test_a_pay_class_chosen_before_leaving_the_employee_is_the_previous_one(self):
        for employees in (False, True):
            with self.subTest(employees=employees):
                dialog = self._dialog(names=("Regular", "Night", "Day"))
                dialog.combo_pay_class.setCurrentIndex(1)
                self._click(dialog.btn_next)
                self._click(dialog.btn_previous)
                dialog.combo_pay_class.setCurrentIndex(2)
                with self._told_once():
                    self._delete_elsewhere(dialog, "1", "2", employees=employees)
                self.assertEqual(dialog.combo_pay_class.currentData(), "pay-2")
                with self._told_once():
                    self._delete_elsewhere(dialog, "1", employees=employees)
                self.assertEqual(dialog.combo_pay_class.currentData(), "pay-1")

    def test_a_new_employee_without_a_stored_pay_class_gets_an_empty_field(self):
        dialog = self._dialog(3, added=[EmployeeRecord("new_0", is_new=True)])
        dialog.combo_pay_class.setCurrentIndex(1)
        for name in ("first_name", "last_name", "employee_no"):
            getattr(dialog, f"edit_{name}").setText("Typed")
        self._click(dialog.btn_previous)
        self._click(dialog.btn_next)
        with self._told_once():
            self._delete_elsewhere(dialog, "1", employees=True)
        self.assertEqual(dialog.combo_pay_class.currentText(), "")

    def test_a_deleted_pay_class_is_not_told_when_none_is_chosen(self):
        dialog = self._dialog(2)
        with patch(f"{_MODULE}.show_warning") as warning:
            self._delete_elsewhere(dialog, "2")
            QtCore.QCoreApplication.processEvents()
        warning.assert_not_called()

    def test_an_employee_not_shown_goes_back_to_the_stored_pay_class(self):
        dialog = self._dialog(names=("Regular", "Night", "Day"))
        dialog.combo_pay_class.setCurrentIndex(2)
        self._click(dialog.btn_next)
        with patch(f"{_MODULE}.show_warning") as warning:
            self._delete_elsewhere(dialog, "1", "2")
            QtCore.QCoreApplication.processEvents()
        warning.assert_not_called()
        self.assertEqual(
            [record.pay_class_uid for record in dialog.get_results()],
            ["pay-1", "pay-2", ""],
        )

    def test_an_emptied_pay_class_stays_empty_when_another_is_deleted_elsewhere(self):
        dialog = self._dialog(names=("Regular", "Night", "Day"))
        dialog.combo_pay_class.setEditText("")
        self._click(dialog.btn_next)
        self._delete_elsewhere(dialog, "1", "2")
        self.assertEqual(
            [record.pay_class_uid for record in dialog.get_results()],
            ["", "pay-2", ""],
        )

    def test_a_deleted_pay_class_is_not_told_over_a_typed_name_or_after_closing(self):
        for name in ("typed", "closed", "cleaned"):
            with (
                self.subTest(case=name),
                patch(f"{_MODULE}.show_warning") as warning,
            ):
                dialog = self._dialog()
                if name == "typed":
                    dialog.combo_pay_class.setEditText("Weekend")
                self._delete_elsewhere(dialog, "2")
                if name == "closed":
                    dialog.reject()
                elif name == "cleaned":
                    dialog.cleanup()
                else:
                    self.assertEqual(dialog.combo_pay_class.currentText(), "Weekend")
                QtCore.QCoreApplication.processEvents()
                warning.assert_not_called()

    def test_a_pay_class_deleted_elsewhere_is_cleared_for_its_employees(self):
        for left, shown, uids in (
            (PayClass("pay-1", "Regular"), "Regular", ["pay-1", "", ""]),
            (PayClass("pay-2", "Night"), "", ["", "pay-2", ""]),
        ):
            with self.subTest(left=left.name):
                dialog = self._dialog()
                dialog.refresh_pay_classes([left])
                self.assertEqual(dialog.combo_pay_class.currentText(), shown)
                self._click(dialog.btn_ok)
                self.assertEqual(
                    [record.pay_class_uid for record in dialog.get_results()], uids
                )

    def test_the_pay_class_list_gets_the_choice_the_used_ones_and_a_new_name(self):
        for text, chosen, name in (
            ("Regular", "pay-1", None),
            ("Weekend", "", "Weekend"),
        ):
            with (
                self.subTest(text=text),
                patch(f"{_MODULE}.PayrollClassListDialog") as picker,
                patch(f"{_MODULE}.confirm_not_found", return_value=True),
                patch(f"{_MODULE}.isValid", return_value=False),
                patch(f"{_MODULE}.delete_later_if_valid"),
            ):
                dialog = self._dialog()
                dialog.combo_pay_class.setEditText(text)
                self._click(
                    dialog._btn_pay_class_picker if name is None else dialog.btn_ok
                )
                picker.assert_called_once()
                options = picker.call_args.kwargs
                self.assertEqual(options["selected_uid"], chosen)
                self.assertEqual(options["used_pay_class_uids"], {"pay-1", "pay-2"})
                self.assertEqual(options["initial_name"] or None, name)
                self.assertTrue(dialog.isVisible())

    def test_a_chosen_pay_class_stays_when_another_one_is_deleted_elsewhere(self):
        for employees in (False, True):
            with (
                self.subTest(employees=employees),
                patch(f"{_MODULE}.show_warning") as warning,
            ):
                dialog = self._dialog(names=("Regular", "Night", "Day"))
                dialog.combo_pay_class.setCurrentIndex(2)
                self._delete_elsewhere(dialog, "1", "3", employees=employees)
                QtCore.QCoreApplication.processEvents()
                warning.assert_not_called()
                self.assertEqual(dialog.combo_pay_class.currentData(), "pay-3")

    def test_each_change_of_another_user_is_shown(self):
        dialog = self._dialog()
        for mark in ("new", "newer"):
            dialog.refresh_employees(
                [Employee("emp-1", pay_class_uid="pay-1", **_values(mark))]
            )
            self.assertEqual(dialog.edit_city.text(), _values(mark)["city"])

    def test_the_open_pay_class_list_follows_another_user(self):
        dialog = self._dialog()
        seen = []

        def change(picker):
            dialog.refresh_pay_classes([PayClass("pay-1", "Days")])
            seen.append([entry.name for entry in picker.get_result().items])
            picker.reject()
            return picker.result()

        with patch(f"{_MODULE}.PayrollClassListDialog.exec", change):
            self._click(dialog._btn_pay_class_picker)
        self.assertEqual(seen, [["Days"]])

    def test_the_open_pay_class_list_closes_when_its_employee_is_deleted(self):
        dialog = self._dialog()
        seen = []

        def remove(picker):
            picker.show()
            dialog.refresh_employees([])
            seen.append(picker.isVisible())
            return picker.result()

        with patch(f"{_MODULE}.PayrollClassListDialog.exec", remove):
            self._click(dialog._btn_pay_class_picker)
        self.assertEqual(seen, [False])
        self.assertFalse(dialog.isVisible())

    def test_a_listed_or_empty_pay_class_is_accepted_without_reading_the_list(self):
        for name in ("Regular", ""):
            with self.subTest(name=name):
                dialog = self._dialog()
                dialog.set_pay_class_reader(lambda: None)
                dialog.combo_pay_class.setEditText(name)
                self._click(dialog.btn_ok)
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_a_typed_pay_class_does_not_undo_a_change_of_another_employee(self):
        dialog = self._dialog()
        dialog.combo_pay_class.setEditText("Night")
        dialog.refresh_employees(self._employees("1", "2", "3"))
        self._click(dialog.btn_ok)
        self.assertEqual(
            [record.pay_class_uid for record in dialog.get_results()],
            ["pay-2", "pay-1", "pay-1"],
        )

    def test_a_pay_class_given_elsewhere_is_shown_for_an_employee_without_one(self):
        dialog = self._dialog(2)
        dialog.refresh_employees(self._employees("1", "2", "3"))
        self.assertEqual(dialog.combo_pay_class.currentData(), "pay-1")

    def test_a_name_of_two_classes_stays_typed_when_one_is_deleted_in_the_list(self):
        dialog = self._dialog(names=("Regular", "Night", "Night"))
        dialog.combo_pay_class.setEditText("Night")

        def delete_one(picker):
            picker._persisted_deleted_uids.add("pay-3")
            picker.reject()
            return picker.result()

        with patch(f"{_MODULE}.PayrollClassListDialog.exec", delete_one):
            self._click(dialog._btn_pay_class_picker)
        self.assertEqual(dialog.combo_pay_class.currentText(), "Night")


class EmployeeDetailDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = EmployeeDetailDialog(
            Mock(), [EmployeeRecord("1")], 0, make_workspace_state_model()
        )
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self,
            dialog,
            "Employee Detail",
            [
                "First name:",
                "Emp. No.:",
                "Last name:",
                "Pay class:",
                "Address 1:",
                "Address 2:",
                "City:",
                "State:",
                "Zip:",
                "Home phone:",
                "Mobile phone:",
                "E-mail:",
            ],
        )
