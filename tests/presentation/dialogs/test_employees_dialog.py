import os
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.application.interfaces.i_window_icon_provider import (
    IWindowIconProvider,
)
from ost_visualizer.domain.entities.employee import Employee
from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialog
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore
from PySide6.QtTest import QTest

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.employee import PayClass
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialogSources
from ost_visualizer.presentation.dtos.employee_edit_dtos import EmployeeRecord
from ost_visualizer.presentation.texts import (
    EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
    EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
    EMPLOYEES_DIALOG_BUTTON_CANCEL,
    EMPLOYEES_DIALOG_BUTTON_CHANGE,
    EMPLOYEES_DIALOG_BUTTON_DELETE,
    EMPLOYEES_DIALOG_BUTTON_NEW,
    EMPLOYEES_DIALOG_MESSAGE_FAILED_TO_CREATE_EMPLOYEE,
    EMPLOYEES_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
    EMPLOYEES_DIALOG_TITLE_EMPLOYEES,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterEmployeesDialog as _master_data_support_MasterEmployeesDialog,
    _app as _master_data_support__app,
)


def _uncertain_save(*_args) -> None:
    raise RuntimeError(UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE)


def _destroyed_employee_detail() -> AssertionError:
    return AssertionError("destroyed employee detail must not be read")


class EmployeeCreatedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_newly_persisted_employee_can_receive_authoritative_updates(self):

        parent = EmployeesDialog(
            Mock(spec=IWindowIconProvider),
            make_workspace_state_model(),
            sources=EmployeesDialogSources(save_fn=lambda changes: {"new_1": "10"}),
        )
        try:
            employee = EmployeeRecord("new_1", is_new=True, first_name="New")
            self.assertEqual(parent._save_new_employee([employee], "new_1"), "10")
            parent._employees = [employee]
            parent._populate(select_uid="10")
            parent.refresh_employees([Employee("10", first_name="Renamed")])
            self.assertEqual(parent.tree.currentItem().text(1), "Renamed")
            self.assertEqual(parent.tree.currentItem().data(0, parent._UID_ROLE), "10")
            self.assertEqual(parent._employees[0].uid, "10")
            self.assertFalse(parent._employees[0].is_new)
            self.assertEqual(parent._employees[0].first_name, "Renamed")
        finally:
            parent.cleanup()
            delete(parent)


class EmployeesDialogEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        warning = patch(
            "ost_visualizer.presentation.dialogs.employees_dialog.show_warning"
        )
        unexpected = warning.start()
        self.addCleanup(warning.stop)
        self.addCleanup(unexpected.assert_not_called)

    def tearDown(self):
        self.app.processEvents()

    def _employee_dialog(self, *, menu_mode=False):
        return _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=[
                Employee(
                    uid="emp-1",
                    employee_no="1",
                    first_name="Ava",
                    last_name="Lee",
                )
            ],
            menu_mode=menu_mode,
        )

    def _employee_dialog_with_save(self, save_fn, **sources):
        return _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=[
                Employee(
                    uid="emp-1",
                    employee_no="1",
                    first_name="Ava",
                    last_name="Lee",
                )
            ],
            sources=EmployeesDialogSources(save_fn=save_fn, **sources),
            menu_mode=True,
        )

    def _button_column(self, dialog):
        content_row = dialog.layout().itemAt(0).layout()
        column = content_row.itemAt(1).layout()
        return [
            column.itemAt(index).widget().text()
            for index in range(column.count())
            if column.itemAt(index).widget() is not None
        ]

    def test_employees_picker_keeps_select_and_cancel_buttons(self):
        dialog = self._employee_dialog()
        try:
            self.assertEqual(dialog.btn_select.text(), "Select")
            self.assertIsNotNone(dialog.btn_cancel)
            self.assertEqual(dialog.btn_cancel.text(), EMPLOYEES_DIALOG_BUTTON_CANCEL)
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertEqual(
                self._button_column(dialog),
                [
                    "Select",
                    EMPLOYEES_DIALOG_BUTTON_CANCEL,
                    EMPLOYEES_DIALOG_BUTTON_NEW,
                    EMPLOYEES_DIALOG_BUTTON_CHANGE,
                    EMPLOYEES_DIALOG_BUTTON_DELETE,
                ],
            )
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            self.assertTrue(dialog.btn_select.isEnabled())
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.get_result().selected_uid, "emp-1")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employees_menu_mode_shows_ok_only_above_edit_buttons(self):
        dialog = self._employee_dialog(menu_mode=True)
        try:
            self.assertEqual(dialog.btn_select.text(), "OK")
            self.assertIsNone(dialog.btn_cancel)
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertEqual(dialog.btn_new.text(), EMPLOYEES_DIALOG_BUTTON_NEW)
            self.assertEqual(dialog.btn_change.text(), EMPLOYEES_DIALOG_BUTTON_CHANGE)
            self.assertEqual(dialog.btn_delete.text(), EMPLOYEES_DIALOG_BUTTON_DELETE)
            self.assertEqual(
                self._button_column(dialog),
                [
                    "OK",
                    EMPLOYEES_DIALOG_BUTTON_NEW,
                    EMPLOYEES_DIALOG_BUTTON_CHANGE,
                    EMPLOYEES_DIALOG_BUTTON_DELETE,
                ],
            )
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertIsNone(dialog.get_result().selected_uid)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employees_dialog_does_not_accept_when_save_returns_false(self):
        save_calls = []
        dialog = self._employee_dialog_with_save(
            lambda changes: save_calls.append(changes) or False
        )
        try:
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertFalse(dialog._save_done)
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(
                [employee.uid for employee in save_calls[0]["updated"]], ["emp-1"]
            )
            self.assertEqual(save_calls[0]["new"], [])
            self.assertEqual(save_calls[0]["deleted_uids"], [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employees_dialog_accepts_after_successful_save_once(self):
        save_calls = []
        dialog = self._employee_dialog_with_save(
            lambda changes: save_calls.append(changes) or {}
        )
        try:
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertTrue(dialog._save_done)
            self.assertEqual(len(save_calls), 1)
            dialog.done(QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(len(save_calls), 1)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employees_dialog_stops_after_detail_dialog_destroys_parent(self):
        dialog = self._employee_dialog()

        class DestroyingDetailDialog(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_kwargs):
                super().__init__(parent)

            def exec(self):
                delete(self.parent())
                return QtWidgets.QDialog.DialogCode.Rejected

            def get_pay_classes(self):
                raise _destroyed_employee_detail()

            def cleanup(self):
                pass

        with patch(
            "ost_visualizer.presentation.dialogs.employees_dialog.EmployeeDetailDialog",
            DestroyingDetailDialog,
        ):
            dialog._open_detail_dialog(dialog._employees, 0)
        self.assertIsNone(dialog._active_detail_dialog)
        self.assertEqual([employee.uid for employee in dialog._employees], ["emp-1"])
        self.assertEqual(dialog._employees[0].first_name, "Ava")

    def test_employee_detail_new_employee_saves_immediately_and_selects_real_uid(self):
        save_calls = []

        def save_fn(changes):
            employee = changes["new"][0]
            save_calls.append(
                {
                    "new_uid": employee.uid,
                    "new_is_new": employee.is_new,
                    "updated": list(changes["updated"]),
                }
            )
            return {"new_0": "emp-2"}

        dialog = self._employee_dialog_with_save(save_fn)
        try:
            detail_dialog = self._employee_detail_dialog_stub()
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                detail_dialog,
            ):
                dialog._on_new_with_first_name("Mia")
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(save_calls[0]["new_uid"], "new_0")
            self.assertTrue(save_calls[0]["new_is_new"])
            self.assertEqual(save_calls[0]["updated"], [])
            current_item = dialog.tree.currentItem()
            self.assertIsNotNone(current_item)
            self.assertEqual(current_item.data(0, dialog._UID_ROLE), "emp-2")
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertEqual(dialog._employees[-1].uid, "emp-2")
            self.assertFalse(dialog._employees[-1].is_new)
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
            self.assertEqual(current_item.text(0), "2")
            self.assertEqual(current_item.text(1), "Mia Ray")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_new_employee_save_failure_keeps_list_unchanged(self):
        for label, save_result in (("false", False), ("missing_map", {})):
            with self.subTest(save_result=label):
                dialog = self._employee_dialog_with_save(
                    lambda _changes, result=save_result: result
                )
                try:
                    with (
                        patch(
                            "ost_visualizer.presentation.dialogs.employees_dialog."
                            "EmployeeDetailDialog",
                            self._employee_detail_dialog_stub(),
                        ),
                        patch(
                            "ost_visualizer.presentation.dialogs.employees_dialog."
                            "show_warning"
                        ) as warning,
                    ):
                        dialog._on_new_with_first_name("Mia")
                    warning.assert_called_once_with(
                        dialog,
                        EMPLOYEES_DIALOG_TITLE_EMPLOYEES,
                        EMPLOYEES_DIALOG_MESSAGE_FAILED_TO_CREATE_EMPLOYEE,
                    )
                    self.assertEqual(dialog.tree.topLevelItemCount(), 1)
                    self.assertEqual([e.uid for e in dialog._employees], ["emp-1"])
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_raised_save_error_is_shown_and_nothing_changes_in_the_list(self):
        module = "ost_visualizer.presentation.dialogs.employees_dialog"
        missing = (
            'Nothing was saved because "Ann Lee" no longer exists. Delete it from the '
            "list and save again."
        )

        def create(dialog):
            with patch(
                f"{module}.EmployeeDetailDialog", self._employee_detail_dialog_stub()
            ):
                dialog._on_new_with_first_name("Mia")

        def delete(dialog):
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(f"{module}.confirm_multi_delete", return_value=[("x", "emp-1")]):
                dialog._on_delete()

        for action in (create, delete, lambda dialog: dialog.accept()):
            for text, message in (
                (missing, missing),
                (
                    "driver text",
                    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
                ),
            ):
                with self.subTest(action=action, message=message):
                    error = RuntimeError(text)
                    dialog = self._employee_dialog_with_save(Mock(side_effect=error))
                    try:
                        with patch(f"{module}.show_warning") as warning:
                            action(dialog)
                        warning.assert_called_once_with(
                            dialog, EMPLOYEES_DIALOG_TITLE_EMPLOYEES, message, error
                        )
                        self.assertNotEqual(
                            dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                        )
                        self.assertEqual([e.uid for e in dialog._employees], ["emp-1"])
                        self.assertEqual(dialog.tree.topLevelItemCount(), 1)
                    finally:
                        dialog.close()
                        dialog.cleanup()
                        dialog.deleteLater()

    def _delete_one_of_two_selected(self, save_fn, selected_uid, deleted):
        dialog = _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=[
                Employee(uid=uid, employee_no=uid, first_name=name)
                for uid, name in (("1", "Ann"), ("2", "Bob"), ("3", "Cy"))
            ],
            selected_uid=selected_uid,
            sources=EmployeesDialogSources(save_fn=save_fn),
            menu_mode=True,
        )
        dialog.tree.clearSelection()
        for row in (0, 1):
            dialog.tree.topLevelItem(row).setSelected(True)
        with patch(
            "ost_visualizer.presentation.dialogs.employees_dialog.confirm_multi_delete",
            return_value=[deleted],
        ) as confirm:
            dialog._on_delete()
        confirm.assert_called_once_with(
            dialog,
            "Delete Employee",
            [("Ann", "1"), ("Bob", "2")],
            set(),
            used_by="bids",
        )
        return dialog

    def _listed_uids(self, dialog):
        rows = [
            dialog.tree.topLevelItem(row).data(0, dialog._UID_ROLE)
            for row in range(dialog.tree.topLevelItemCount())
        ]
        self.assertEqual([employee.uid for employee in dialog._employees], rows)
        return rows

    def test_an_employee_leaves_the_list_only_after_an_accepted_delete(self):
        for outcome, listed, selected in (
            (None, ["1", "2", "3"], "1"),
            (False, ["1", "2", "3"], "1"),
            ({}, ["2", "3"], None),
        ):
            with self.subTest(outcome=outcome):
                save = Mock(return_value=outcome)
                dialog = self._delete_one_of_two_selected(save, "1", ("Ann", "1"))
                try:
                    save.assert_called_once_with(
                        {"new": [], "updated": [], "deleted_uids": ["1"]}
                    )
                    self.assertEqual(self._listed_uids(dialog), listed)
                    self.assertEqual(dialog._selected_uid, selected)
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_delete_keeps_the_selection_of_another_employee(self):
        for save_fn in (None, Mock(return_value={})):
            with self.subTest(save_fn=save_fn):
                dialog = self._delete_one_of_two_selected(save_fn, "3", ("Bob", "2"))
                try:
                    self.assertEqual(self._listed_uids(dialog), ["1", "3"])
                    self.assertEqual(dialog._selected_uid, "3")
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_delete_checks_the_usage_first_and_can_be_cancelled(self):
        error = RuntimeError("driver text")
        for used, confirmed in (
            (Mock(side_effect=error), 0),
            (Mock(return_value={7}), 1),
        ):
            with self.subTest(used=used):
                save = Mock()
                dialog = self._employee_dialog_with_save(save, used_uids_fn=used)
                try:
                    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
                    with (
                        patch(
                            "ost_visualizer.presentation.dialogs.employees_dialog.confirm_multi_delete",
                            return_value=None,
                        ) as confirm,
                        patch(
                            "ost_visualizer.presentation.dialogs.employees_dialog.show_warning"
                        ) as warning,
                    ):
                        dialog._on_delete()
                    if confirmed:
                        confirm.assert_called_once_with(
                            dialog,
                            "Delete Employee",
                            [("Ava Lee", "emp-1")],
                            {"7"},
                            used_by="bids",
                        )
                        warning.assert_not_called()
                    else:
                        confirm.assert_not_called()
                        warning.assert_called_once_with(
                            dialog,
                            "Delete Employee",
                            "Failed to validate usage.",
                            error,
                        )
                    save.assert_not_called()
                    self.assertEqual(dialog.tree.topLevelItemCount(), 1)
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_queued_delete_is_sent_with_ok(self):
        queue = Mock(return_value=True)
        dialog = self._employee_dialog_with_save(
            lambda _changes: self.fail("sync save must not run"), save_async_fn=queue
        )
        try:
            dialog._employees.append(
                EmployeeRecord("new_0", is_new=True, first_name="Mia")
            )
            dialog._populate()
            dialog.tree.selectAll()
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "confirm_multi_delete",
                return_value=[("Ava Lee", "emp-1"), ("Mia", "new_0")],
            ):
                dialog._on_delete()
            queue.assert_not_called()
            self.assertEqual(self._listed_uids(dialog), [])
            dialog.accept()
            queue.assert_called_once()
            self.assertEqual(
                queue.call_args.args[0],
                {"new": [], "updated": [], "deleted_uids": ["emp-1"]},
            )
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            queue.call_args.args[1](True, {})
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_refused_queued_delete_brings_the_employees_back(self):
        sent = []

        def queue(changes, completed):
            sent.append((changes, completed))
            return True

        for removed_meanwhile, listed in (
            ((), ["1", "2", "3"]),
            (("2",), ["1", "3"]),
        ):
            with self.subTest(removed_meanwhile=removed_meanwhile):
                sent.clear()
                employees = [
                    Employee(uid=uid, employee_no=uid, first_name=name)
                    for uid, name in (("1", "Ann"), ("2", "Bob"), ("3", "Cid"))
                ]
                dialog = _master_data_support_MasterEmployeesDialog(
                    _master_data_support_FakeIconProvider(),
                    employees=employees,
                    sources=EmployeesDialogSources(save_async_fn=queue),
                    menu_mode=True,
                )
                try:
                    dialog._employees[2].first_name = "Typed"
                    for row in (0, 1):
                        dialog.tree.topLevelItem(row).setSelected(True)
                    with patch(
                        "ost_visualizer.presentation.dialogs.employees_dialog."
                        "confirm_multi_delete",
                        return_value=[("Ann", "1"), ("Bob", "2")],
                    ):
                        dialog._on_delete()
                    self.assertEqual(self._listed_uids(dialog), ["3"])
                    dialog.accept()
                    self.assertEqual(sent[0][0]["deleted_uids"], ["1", "2"])
                    for uid in removed_meanwhile:
                        dialog._employee_baselines.pop(uid)
                    sent[0][1](False, None)
                    self.assertEqual(
                        sorted(
                            dialog.tree.topLevelItem(row).text(0)
                            for row in range(dialog.tree.topLevelItemCount())
                        ),
                        listed,
                    )
                    self.assertEqual(
                        max(e.first_name for e in dialog._employees), "Typed"
                    )
                    dialog.accept()
                    self.assertEqual(sent[1][0]["deleted_uids"], [])
                    self.assertEqual(
                        sorted(e.uid for e in sent[1][0]["updated"]), listed
                    )
                    sent[1][1](True, {})
                    self.assertEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                    )
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_the_refusal_names_the_bids_of_the_employee(self):
        used = UsedItems({"1": 'bid "Pier"'})
        for arguments in (
            {"used_uids": used},
            {"sources": EmployeesDialogSources(used_uids_fn=lambda: used)},
        ):
            with self.subTest(arguments=list(arguments)):
                dialog = _master_data_support_MasterEmployeesDialog(
                    _master_data_support_FakeIconProvider(),
                    employees=[Employee(uid="1", employee_no="1", first_name="Ann")],
                    menu_mode=True,
                    **arguments,
                )
                try:
                    dialog.tree.topLevelItem(0).setSelected(True)
                    with patch(
                        "ost_visualizer.presentation.utils.messagebox.show_warning"
                    ) as warning:
                        dialog._on_delete()
                    self.assertEqual(
                        warning.call_args.args[2],
                        'Cannot delete "Ann" because it is used by bid "Pier".',
                    )
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_an_employee_refused_twice_is_listed_once(self):
        sent = []

        def queue(changes, completed):
            sent.append(changes)
            completed(False, None)
            return True

        dialog = _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=[
                Employee(uid="1", employee_no="1", first_name="Ann"),
                Employee(uid="2", employee_no="2", first_name="Bob"),
            ],
            sources=EmployeesDialogSources(save_async_fn=queue),
            menu_mode=True,
        )
        try:
            for attempt in (1, 2):
                dialog.tree.clearSelection()
                for row in range(dialog.tree.topLevelItemCount()):
                    item = dialog.tree.topLevelItem(row)
                    item.setSelected(item.data(0, dialog._UID_ROLE) == "1")
                with patch(
                    "ost_visualizer.presentation.dialogs.employees_dialog."
                    "confirm_multi_delete",
                    return_value=[("Ann", "1")],
                ):
                    dialog._on_delete()
                dialog.accept()
                self.assertEqual(len(sent), attempt)
                self.assertEqual(sent[-1]["deleted_uids"], ["1"])
                self.assertEqual(
                    sorted(
                        dialog.tree.topLevelItem(row).data(0, dialog._UID_ROLE)
                        for row in range(dialog.tree.topLevelItemCount())
                    ),
                    ["1", "2"],
                )
                self.assertEqual(sorted(e.uid for e in dialog._employees), ["1", "2"])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_queued_delete_that_does_not_start_brings_the_employees_back(self):
        for queue in (Mock(return_value=False), Mock(side_effect=OSError("queue"))):
            with self.subTest(queue=queue):
                dialog = _master_data_support_MasterEmployeesDialog(
                    _master_data_support_FakeIconProvider(),
                    employees=[
                        Employee(uid="1", employee_no="1", first_name="Ann"),
                        Employee(uid="2", employee_no="2", first_name="Bob"),
                    ],
                    sources=EmployeesDialogSources(save_async_fn=queue),
                    menu_mode=True,
                )
                try:
                    dialog.tree.topLevelItem(0).setSelected(True)
                    with patch(
                        "ost_visualizer.presentation.dialogs.employees_dialog."
                        "confirm_multi_delete",
                        return_value=[("Ann", "1")],
                    ):
                        dialog._on_delete()
                    self.assertEqual(self._listed_uids(dialog), ["2"])
                    if queue.side_effect is None:
                        dialog.accept()
                    else:
                        with self.assertRaisesRegex(OSError, "queue"):
                            dialog.accept()
                    self.assertEqual(queue.call_args.args[0]["deleted_uids"], ["1"])
                    self.assertEqual(
                        sorted(
                            dialog.tree.topLevelItem(row).data(0, dialog._UID_ROLE)
                            for row in range(dialog.tree.topLevelItemCount())
                        ),
                        ["1", "2"],
                    )
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_ok_on_an_empty_list_closes_without_saving(self):
        for queue in (None, Mock()):
            with self.subTest(queue=queue):
                save = Mock()
                dialog = self._employee_dialog_with_save(save, save_async_fn=queue)
                try:
                    dialog._employees = []
                    dialog.accept()
                    save.assert_not_called()
                    if queue is not None:
                        queue.assert_not_called()
                    self.assertEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                    )
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_detail_without_a_current_employee_leaves_the_list_alone(self):
        detail = self._employee_detail_dialog_stub()
        detail.get_current_uid = lambda _detail: None
        save = Mock()
        dialog = self._employee_dialog_with_save(save)
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                detail,
            ):
                dialog._on_change()
            save.assert_not_called()
            self.assertEqual([e.first_name for e in dialog._employees], ["Ava"])
            self.assertEqual(dialog.tree.topLevelItem(0).text(1), "Ava Lee")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_changed_employee_is_saved_only_with_ok(self):
        save = Mock(return_value={})
        dialog = self._employee_dialog_with_save(save)
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                self._employee_detail_dialog_stub(),
            ):
                dialog._on_change()
            save.assert_not_called()
            dialog.accept()
            ((changes,), _options) = save.call_args
            self.assertEqual([e.first_name for e in changes["updated"]], ["Mia"])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_ok_sends_new_and_stored_employees_apart(self):
        save = Mock(return_value={"new_0": "9"})
        dialog = self._employee_dialog_with_save(save)
        try:
            (stored,) = dialog._employees
            added = EmployeeRecord("new_0", is_new=True, first_name="Mia")
            dialog._employees.append(added)
            dialog.accept()
            save.assert_called_once_with(
                {"new": [added], "updated": [stored], "deleted_uids": []}
            )
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_new_employee_remains_after_reopen_from_saved_source(self):
        saved_employees = []

        def save_fn(changes):
            employee = changes["new"][0]
            saved_employees.append(
                Employee(
                    uid="emp-2",
                    employee_no=employee.employee_no,
                    first_name=employee.first_name,
                    last_name=employee.last_name,
                )
            )
            return {"new_0": "emp-2"}

        dialog = self._employee_dialog_with_save(save_fn)
        try:
            detail_dialog = self._employee_detail_dialog_stub()
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                detail_dialog,
            ):
                dialog._on_new_with_first_name("Mia")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()
        reopened = _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=saved_employees,
            selected_uid="emp-2",
        )
        try:
            self.assertEqual(reopened.tree.topLevelItemCount(), 1)
            self.assertEqual(
                reopened.tree.topLevelItem(0).data(0, reopened._UID_ROLE), "emp-2"
            )
            self.assertEqual(reopened.tree.currentItem().text(1), "Mia Ray")
            self.assertEqual(reopened.tree.currentItem().text(0), "2")
            self.assertEqual([e.uid for e in saved_employees], ["emp-2"])
        finally:
            reopened.close()
            reopened.cleanup()
            reopened.deleteLater()

    def test_employee_detail_cancel_does_not_save_new_employee(self):
        save_calls = []
        dialog = self._employee_dialog_with_save(
            lambda changes: save_calls.append(changes) or {"new_0": "emp-2"}
        )
        try:
            detail_dialog = self._employee_detail_dialog_stub(
                QtWidgets.QDialog.DialogCode.Rejected
            )
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                detail_dialog,
            ):
                dialog._on_new_with_first_name("Mia")
            self.assertEqual(save_calls, [])
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual([e.uid for e in dialog._employees], ["emp-1"])
            self.assertIsNone(dialog._active_detail_dialog)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_cancel_does_not_modify_existing_employee(self):
        dialog = self._employee_dialog()
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            detail_dialog = self._employee_detail_dialog_stub(
                QtWidgets.QDialog.DialogCode.Rejected
            )
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                detail_dialog,
            ):
                dialog._on_change()
            self.assertEqual(dialog._employees[0].first_name, "Ava")
            self.assertEqual(dialog._employees[0].last_name, "Lee")
            self.assertEqual(dialog._employees[0].employee_no, "1")
            self.assertEqual(dialog.tree.topLevelItem(0).text(1), "Ava Lee")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_detail_accept_applies_edits_to_existing_employee(self):
        dialog = self._employee_dialog()
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                self._employee_detail_dialog_stub(),
            ):
                dialog._on_change()
            self.assertEqual(dialog._employees[0].uid, "emp-1")
            self.assertEqual(dialog._employees[0].first_name, "Mia")
            self.assertEqual(dialog._employees[0].last_name, "Ray")
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(dialog.tree.topLevelItem(0).text(0), "2")
            self.assertEqual(dialog.tree.topLevelItem(0).text(1), "Mia Ray")
            self.assertEqual(
                dialog.tree.currentItem().data(0, dialog._UID_ROLE), "emp-1"
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_async_create_requires_authoritative_uid_mapping(self):
        callbacks = []
        dialog = _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=[],
            sources=EmployeesDialogSources(
                save_async_fn=lambda _changes, completed: (
                    callbacks.append(completed) or True
                )
            ),
            menu_mode=True,
        )
        try:
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                self._employee_detail_dialog_stub(),
            ):
                dialog._on_new_with_first_name("Mia")
            dialog.accept()
            self.assertTrue(dialog._operation_pending)
            self.assertEqual(len(callbacks), 1)
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog.show_warning"
            ) as warning:
                callbacks[0](True, {})
            self.assertFalse(dialog._operation_pending)
            self.assertFalse(dialog._save_done)
            self.assertTrue(dialog._employees[0].is_new)
            self.assertEqual(dialog._employees[0].uid, "new_0")
            warning.assert_called_once_with(
                dialog,
                EMPLOYEES_DIALOG_TITLE_EMPLOYEES,
                EMPLOYEES_DIALOG_MESSAGE_FAILED_TO_CREATE_EMPLOYEE,
            )
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_async_create_success_maps_uid_and_accepts(self):
        callbacks = []
        submitted = []
        dialog = _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=[],
            sources=EmployeesDialogSources(
                save_async_fn=lambda changes, completed: (
                    submitted.append(changes) or callbacks.append(completed) or True
                )
            ),
            menu_mode=True,
        )
        try:
            with patch(
                "ost_visualizer.presentation.dialogs.employees_dialog."
                "EmployeeDetailDialog",
                self._employee_detail_dialog_stub(),
            ):
                dialog._on_new_with_first_name("Mia")
            dialog.accept()
            self.assertEqual([e.uid for e in submitted[0]["new"]], ["new_0"])
            self.assertEqual(submitted[0]["updated"], [])
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            callbacks[0](True, {"new_0": "emp-9"})
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertFalse(dialog._operation_pending)
            self.assertTrue(dialog._save_done)
            self.assertEqual(dialog._employees[0].uid, "emp-9")
            self.assertFalse(dialog._employees[0].is_new)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_employee_async_failure_preserves_external_interactivity_block(self):
        callbacks = []
        dialog = _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=[Employee(uid="emp-1", first_name="Ava")],
            sources=EmployeesDialogSources(
                save_async_fn=lambda _changes, completed: (
                    callbacks.append(completed) or True
                )
            ),
            menu_mode=True,
        )
        try:
            dialog._employees[0].first_name = "Mia"
            dialog.accept()
            dialog.set_interactive(False)
            callbacks[0](False, None)
            self.assertFalse(dialog._interactive)
            self.assertFalse(dialog.btn_new.isEnabled())
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertFalse(dialog._operation_pending)
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            dialog.set_interactive(True)
            self.assertTrue(dialog.btn_new.isEnabled())
            self.assertTrue(dialog.btn_select.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    @staticmethod
    def _employee_detail_dialog_stub(
        result=QtWidgets.QDialog.DialogCode.Accepted,
    ):
        class DetailDialog:
            def __init__(
                self,
                _icon_provider,
                employees,
                current_index,
                parent=None,
                pay_classes=None,
                pay_classes_save_fn=None,
                pay_classes_save_async_fn=None,
                pay_class_usage_fn=None,
                employee_baselines=None,
                workspace_state_model=None,
            ):
                self._employees = list(employees)
                self._current_index = current_index
                employee = self._employees[current_index]
                employee.employee_no = "2"
                employee.first_name = "Mia"
                employee.last_name = "Ray"

            def exec(self):
                return result

            def get_results(self):
                return self._employees

            def get_current_uid(self):
                return self._employees[self._current_index].uid

            def get_pay_classes(self):
                return []

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        return DetailDialog


_MODULE = "ost_visualizer.presentation.dialogs.employees_dialog"
_DETAIL_MODULE = "ost_visualizer.presentation.dialogs.employee_detail_dialog"
_DIALOG_MODULE = "ost_visualizer.presentation.utils.dialog"


def _employee(number, name, **fields):
    return Employee(
        f"emp-{number}",
        employee_no=str(number),
        first_name=name,
        last_name="Lee",
        **fields,
    )


class _EmployeesDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        patcher = patch(f"{_MODULE}.show_warning")
        self.warning = patcher.start()
        self.addCleanup(patcher.stop)
        self.employees = [
            _employee(1, "Ava", home_phone="11", mobile_phone="12"),
            _employee(2, "Bo", home_phone="21", mobile_phone="22"),
            _employee(3, "Cy", home_phone="31", mobile_phone="32"),
        ]

    def _dialog(self, *, employees=None, sources=None, shown=True, **options):
        dialog = _master_data_support_MasterEmployeesDialog(
            _master_data_support_FakeIconProvider(),
            employees=self.employees if employees is None else employees,
            sources=EmployeesDialogSources(**(sources or {})),
            **options,
        )
        self.addCleanup(lambda: isValid(dialog) and delete(dialog))
        self.addCleanup(dialog.cleanup)
        dialog.setVisible(shown)
        return dialog

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _rows(self, dialog):
        items = map(dialog.tree.topLevelItem, range(dialog.tree.topLevelItemCount()))
        return [[item.text(column) for column in range(4)] for item in items]

    def _numbers(self, dialog):
        return [row[0] for row in self._rows(dialog)]

    def _select(self, dialog, *rows):
        dialog.tree.clearSelection()
        for row in rows:
            dialog.tree.setCurrentItem(
                dialog.tree.topLevelItem(row),
                0,
                QtCore.QItemSelectionModel.SelectionFlag.Select
                | QtCore.QItemSelectionModel.SelectionFlag.Rows,
            )

    def _buttons(self, dialog):
        return (
            dialog.btn_select.isEnabled(),
            dialog.btn_change.isEnabled(),
            dialog.btn_delete.isEnabled(),
        )


class EmployeesListTests(_EmployeesDialogTests):
    def test_the_rows_are_sorted_by_number_under_named_columns(self):
        dialog = self._dialog(employees=self.employees[::-1])
        header = dialog.tree.headerItem()
        self.assertEqual(
            [header.text(column) for column in range(dialog.tree.columnCount())],
            ["Emp. No.", "Name", "Home Phone", "Mobile Phone"],
        )
        self.assertEqual(self._numbers(dialog), ["1", "2", "3"])
        self.assertEqual(self._rows(dialog)[0][2:], ["11", "12"])

    def test_the_buttons_follow_the_number_of_selected_rows(self):
        for menu_mode in (False, True):
            with self.subTest(menu_mode=menu_mode):
                dialog = self._dialog(menu_mode=menu_mode)
                for rows, buttons in (
                    ((), (menu_mode, False, False)),
                    ((1,), (True, True, True)),
                    ((0, 1), (menu_mode, False, True)),
                ):
                    self._select(dialog, *rows)
                    self.assertEqual(self._buttons(dialog), buttons)
                dialog.set_interactive(False)
                self.assertEqual(self._buttons(dialog), (False, False, False))
                self.assertFalse(dialog.btn_new.isEnabled())
                dialog.set_interactive(True)
                self.assertEqual(self._buttons(dialog), buttons)
                self.assertTrue(dialog.btn_new.isEnabled())

    def test_new_change_and_a_double_click_open_the_right_employee(self):
        opened = []

        def open_detail(_dialog, employees, index):
            employee = employees[index]
            opened.append((employee.uid, employee.is_new, employee.first_name))

        dialog = self._dialog()
        with patch.object(type(dialog), "_open_detail_dialog", open_detail):
            self._select(dialog, 1)
            self._click(dialog.btn_change)
            self._click(dialog.btn_new)
            self._click(dialog.btn_new)
            dialog.tree.itemDoubleClicked.emit(dialog.tree.topLevelItem(1), 0)
            dialog.set_interactive(False)
            dialog.tree.itemDoubleClicked.emit(dialog.tree.topLevelItem(1), 0)
            dialog.set_interactive(True)
            dialog.tree.clearSelection()
            dialog._on_change()
        self.assertEqual(
            opened,
            [
                ("emp-2", False, "Bo"),
                ("new_0", True, ""),
                ("new_1", True, ""),
                ("emp-2", False, "Bo"),
            ],
        )

    def test_delete_asks_and_cancel_closes_without_a_choice(self):
        dialog = self._dialog(selected_uid="emp-2")
        self.assertEqual(dialog.tree.currentItem().text(0), "2")
        with patch(f"{_MODULE}.confirm_multi_delete", return_value=None) as confirm:
            self._click(dialog.btn_delete)
        confirm.assert_called_once()
        self.assertEqual(self._numbers(dialog), ["1", "2", "3"])
        self._click(dialog.btn_cancel)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_select_returns_the_employee_and_every_listed_one(self):
        dialog = self._dialog()
        self._select(dialog, 1)
        self._click(dialog.btn_select)
        result = dialog.get_result()
        self.assertEqual(result.selected_uid, "emp-2")
        self.assertEqual(
            [(item.uid, item.first_name) for item in result.items],
            [("emp-1", "Ava"), ("emp-2", "Bo"), ("emp-3", "Cy")],
        )

    def test_a_typed_name_opens_the_detail_for_a_new_employee(self):
        with patch(f"{_MODULE}.EmployeeDetailDialog") as detail:
            detail.return_value.exec.return_value = 0
            with (
                patch(f"{_MODULE}.isValid", return_value=False),
                patch(f"{_MODULE}.delete_later_if_valid"),
            ):
                self._dialog(initial_first_name="Dana")
        _icons, employees, index = detail.call_args.args
        self.assertEqual(
            (employees[index].first_name, employees[index].is_new), ("Dana", True)
        )

    def test_select_and_change_use_the_highlighted_employee_after_ctrl_clicks(self):
        plain = QtCore.Qt.KeyboardModifier.NoModifier
        control = QtCore.Qt.KeyboardModifier.ControlModifier
        opened = []
        dialog = self._dialog()
        for row, modifier in ((0, plain), (1, control), (1, control)):
            QTest.mouseClick(
                dialog.tree.viewport(),
                QtCore.Qt.MouseButton.LeftButton,
                modifier,
                dialog.tree.visualItemRect(dialog.tree.topLevelItem(row)).center(),
            )
        self.assertEqual([i.text(0) for i in dialog.tree.selectedItems()], ["1"])
        with patch.object(
            dialog,
            "_open_detail_dialog",
            lambda employees, index: opened.append(employees[index].uid),
        ):
            self._click(dialog.btn_change)
        self.assertEqual(opened, ["emp-1"])
        self._click(dialog.btn_select)
        self.assertEqual(dialog.get_result().selected_uid, "emp-1")

    def test_a_name_changed_in_the_detail_window_is_saved_with_ok(self):
        saves = []
        dialog = self._dialog(
            menu_mode=True,
            pay_classes=[PayClass("p-1", "Day")],
            sources={
                "save_fn": lambda changes: (
                    saves.append(
                        [(row.uid, row.first_name) for row in changes["updated"]]
                    )
                    or {}
                )
            },
        )

        def rename(detail):
            detail.edit_first_name.setText("Bea")
            detail.btn_ok.click()
            return detail.result()

        self._select(dialog, 1)
        with patch(f"{_MODULE}.EmployeeDetailDialog.exec", rename):
            self._click(dialog.btn_change)
        self.assertEqual([item.name for item in dialog._pay_classes], ["Day"])
        self._click(dialog.btn_select)
        self.assertEqual(saves, [[("emp-1", "Ava"), ("emp-2", "Bea"), ("emp-3", "Cy")]])
        self.assertFalse(dialog.isVisible())


class EmployeesDetailWindowTests(_EmployeesDialogTests):
    def _in_detail(self, dialog, button, steps):
        with patch(f"{_MODULE}.EmployeeDetailDialog.exec", steps):
            self._click(button)

    def test_the_detail_window_is_locked_while_on_screen_takeoff_runs(self):
        dialog = self._dialog()
        states = []

        def lock_and_unlock(detail):
            for enabled in (False, True):
                dialog.set_interactive(enabled)
                states.append(detail.btn_ok.isEnabled())
            return detail.result()

        self._select(dialog, 0)
        self._in_detail(dialog, dialog.btn_change, lock_and_unlock)
        self.assertEqual(states, [False, True])

    def test_an_earlier_edit_survives_a_change_elsewhere_in_the_next_detail(self):
        dialog = self._dialog(menu_mode=True)

        def rename(detail):
            detail.edit_first_name.setText("Bea")
            detail.btn_ok.click()
            return detail.result()

        def change_elsewhere(detail):
            dialog.refresh_employees(
                [
                    self.employees[0],
                    _employee(2, "Bo", home_phone="99", mobile_phone="22"),
                    self.employees[2],
                ]
            )
            detail.btn_ok.click()
            return detail.result()

        self._select(dialog, 1)
        for steps in (rename, change_elsewhere):
            self._in_detail(dialog, dialog.btn_change, steps)
        employee = dialog.get_result().items[1]
        self.assertEqual((employee.first_name, employee.home_phone), ("Bea", "99"))

    def test_a_pay_class_made_in_the_detail_is_saved_and_offered_next_time(self):
        def add_night(picker):
            picker._on_new_with_name("Night")
            picker.btn_select.click()
            return picker.result()

        def pick(detail):
            with patch(f"{_DETAIL_MODULE}.PayrollClassListDialog.exec", add_night):
                detail._btn_pay_class_picker.click()
            return detail.result()

        for source in ("pay_classes_save_fn", "pay_classes_save_async_fn"):
            with self.subTest(source=source):
                saves = []
                offered = []

                def save(changes, completed=None, *, saves=saves):
                    saves.append([row["name"] for row in changes["new"]])
                    mapping = {"new_0": "pay-9"}
                    if completed is None:
                        return mapping
                    completed(True, mapping)
                    return True

                def look(detail, *, offered=offered):
                    combo = detail.combo_pay_class
                    offered.extend(
                        (combo.itemData(index), combo.itemText(index))
                        for index in range(combo.count())
                    )
                    return detail.result()

                dialog = self._dialog(sources={source: save})
                self._select(dialog, 0)
                for steps in (pick, look):
                    self._in_detail(dialog, dialog.btn_change, steps)
                self.assertEqual(saves, [["Night"]])
                self.assertEqual(offered, [("pay-9", "Night")])

    def test_a_list_that_cannot_be_read_again_leaves_the_rows_alone(self):
        dialog = self._dialog(
            sources={"database_id": "db", "reload_employees_fn": lambda: None}
        )
        dialog._on_master_data_changed("db", {"employees"})
        self.assertEqual(self._numbers(dialog), ["1", "2", "3"])

    def test_a_locked_window_stays_locked_when_a_row_is_chosen(self):
        dialog = self._dialog(menu_mode=True)
        dialog.set_interactive(False)
        self._select(dialog, 1)
        self.assertEqual(self._buttons(dialog), (False, False, False))

    def test_the_detail_window_gets_the_use_of_the_pay_classes(self):
        usage = Mock(return_value=set())
        dialog = self._dialog(sources={"pay_class_usage_fn": usage})
        used = []
        self._select(dialog, 1)
        self._in_detail(
            dialog,
            dialog.btn_change,
            lambda form: used.append(form._pay_class_usage_fn) or form.result(),
        )
        self.assertEqual(used, [usage])

    def test_a_new_employee_of_a_shared_database_waits_for_ok(self):
        save = Mock(return_value={"new_0": "9"})
        queue = Mock(return_value=True)
        dialog = self._dialog(
            menu_mode=True, sources={"save_fn": save, "save_async_fn": queue}
        )

        def fill(form):
            form.edit_first_name.setText("Dana")
            form.edit_last_name.setText("Lee")
            form.edit_employee_no.setText("9")
            form.btn_ok.click()
            return form.result()

        self._in_detail(dialog, dialog.btn_new, fill)
        self.assertEqual(self._numbers(dialog), ["1", "2", "3", "9"])
        save.assert_not_called()
        queue.assert_not_called()

    def test_a_new_employee_is_stored_alone(self):
        save = Mock(return_value={"new_0": "9"})
        dialog = self._dialog(sources={"save_fn": save})

        def fill(form):
            form.edit_first_name.setText("Dana")
            form.edit_last_name.setText("Lee")
            form.edit_employee_no.setText("9")
            form.btn_ok.click()
            return form.result()

        self._in_detail(dialog, dialog.btn_new, fill)
        (changes,) = save.call_args.args
        self.assertEqual([row.first_name for row in changes["new"]], ["Dana"])
        self.assertEqual((changes["updated"], changes["deleted_uids"]), ([], []))

    def _sent(self):
        sent = []
        dialog = self._dialog(
            menu_mode=True,
            sources={
                "save_async_fn": lambda _changes, completed: (
                    sent.append(completed) or True
                )
            },
        )
        return dialog, sent

    def test_the_own_stored_changes_need_no_review(self):
        dialog, sent = self._sent()
        self._select(dialog, 0)
        with patch(
            f"{_MODULE}.confirm_multi_delete", return_value=[("Ava Lee", "emp-1")]
        ):
            self._click(dialog.btn_delete)
        dialog._employees[0].first_name = "Bea"
        self._click(dialog.btn_select)
        dialog.refresh_employees(
            [
                _employee(2, "Bea", home_phone="21", mobile_phone="22"),
                self.employees[2],
            ]
        )
        sent[0](True)
        self.warning.assert_not_called()
        self.assertFalse(dialog.isVisible())

    def test_a_deleted_employee_another_user_changed_meanwhile_needs_a_review(self):
        dialog, sent = self._sent()
        self._select(dialog, 0)
        with patch(
            f"{_MODULE}.confirm_multi_delete", return_value=[("Ava Lee", "emp-1")]
        ):
            self._click(dialog.btn_delete)
        self._click(dialog.btn_select)
        dialog.refresh_employees([_employee(1, "Ann"), *self.employees[1:]])
        sent[0](True, {})
        self.warning.assert_called_once()
        self.assertTrue(dialog.isVisible())

    def test_an_answer_after_the_window_is_gone_is_ignored(self):
        for gone in (lambda dialog: dialog.cleanup(), delete):
            for success in (True, False):
                dialog, sent = self._sent()
                self._click(dialog.btn_select)
                gone(dialog)
                sent[0](success, {})
                self.warning.assert_not_called()


def _add_new_employee(detail) -> int:
    for edit in (
        detail.edit_first_name,
        detail.edit_last_name,
        detail.edit_employee_no,
    ):
        edit.setText("Miller")
    detail.btn_ok.click()
    return detail.result()


class EmployeesUnsavedChangesTests(_EmployeesDialogTests):
    CLOSES = (
        ("esc", lambda dialog: QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)),
        ("x", lambda dialog: dialog.close()),
    )

    def setUp(self):
        super().setUp()
        patcher = patch(f"{_DIALOG_MODULE}.confirm_save_discard_cancel")
        self.question = patcher.start()
        self.addCleanup(patcher.stop)
        self.saves = []

    def _menu(self, *, saves=True, **options):
        def save(changes):
            self.saves.append([row.first_name for row in changes["updated"]])
            return {} if saves else False

        options.setdefault("sources", {"save_fn": save})
        return self._dialog(menu_mode=True, **options)

    def _in_detail(self, dialog, row, name=None):
        def steps(detail):
            if name is not None:
                detail.edit_first_name.setText(name)
            detail.btn_ok.click()
            return detail.result()

        self._select(dialog, row)
        with patch(f"{_MODULE}.EmployeeDetailDialog.exec", steps):
            self._click(dialog.btn_change)

    def test_esc_and_x_ask_and_follow_the_answer(self):
        for name, close in self.CLOSES:
            for reply, saves, visible in (
                (True, [["Ava", "Bea", "Cy"]], False),
                (False, [], False),
                (None, [], True),
            ):
                with self.subTest(close=name, reply=reply):
                    self.saves.clear()
                    self.question.reset_mock()
                    self.question.return_value = reply
                    dialog = self._menu()
                    self._in_detail(dialog, 1, "Bea")
                    close(dialog)
                    self.question.assert_called_once_with(
                        dialog,
                        EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
                        EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
                    )
                    self.assertEqual(self.saves, saves)
                    self.assertEqual(dialog.isVisible(), visible)
                    self.assertIn("Bea", self._rows(dialog)[1][1])

    def test_nothing_is_asked_without_a_change(self):
        self.employees[1] = _employee(2, " Bo", pay_class_uid="gone")
        for name, close in self.CLOSES:
            with self.subTest(close=name):
                dialog = self._menu()
                self._in_detail(dialog, 1)
                dialog.refresh_employees([_employee(1, "Ann"), *self.employees[1:]])
                close(dialog)
                self.assertFalse(dialog.isVisible())
        self.question.assert_not_called()
        self.assertEqual(self.saves, [])

    def test_another_key_does_not_close_the_window(self):
        dialog = self._menu()
        self._in_detail(dialog, 1, "Bea")
        QTest.keyClick(dialog, QtCore.Qt.Key.Key_F2)
        self.question.assert_not_called()
        self.assertTrue(dialog.isVisible())
        QTest.keyClick(dialog, QtCore.Qt.Key.Key_Return)
        self.assertEqual(self.saves, [["Ava", "Bea", "Cy"]])
        self.assertFalse(dialog.isVisible())

    def test_a_new_pay_class_alone_is_a_change(self):
        def choose(detail):
            detail.combo_pay_class.setCurrentIndex(
                detail.combo_pay_class.findText("Day")
            )
            detail.btn_ok.click()
            return detail.result()

        self.question.return_value = None
        dialog = self._menu(pay_classes=[PayClass("p-1", "Day")])
        self._select(dialog, 1)
        with patch(f"{_MODULE}.EmployeeDetailDialog.exec", choose):
            self._click(dialog.btn_change)
        dialog.close()
        self.question.assert_called_once()
        self.assertTrue(dialog.isVisible())

    def test_the_picker_of_the_cover_sheet_closes_without_a_question(self):
        for name, close in self.CLOSES:
            with self.subTest(close=name):
                dialog = self._dialog()
                self._in_detail(dialog, 1, "Bea")
                close(dialog)
                self.assertFalse(dialog.isVisible())
        self.question.assert_not_called()

    def test_an_uncertain_save_closes_the_window_after_one_message(self):
        self.question.return_value = True

        def add(dialog):
            with patch(f"{_MODULE}.EmployeeDetailDialog.exec", _add_new_employee):
                self._click(dialog.btn_new)

        def delete_first(dialog):
            self._select(dialog, 0)
            with patch(
                f"{_MODULE}.confirm_multi_delete", return_value=[("x", "emp-1")]
            ):
                self._click(dialog.btn_delete)

        def rename_and_x(dialog):
            self._in_detail(dialog, 1, "Bea")
            dialog.close()

        for menu_mode in (True, False):
            for name, act in (
                ("new", add),
                ("delete", delete_first),
                ("ok", lambda dialog: dialog.accept()),
                *([("x", rename_and_x)] if menu_mode else []),
            ):
                with self.subTest(menu_mode=menu_mode, act=name):
                    self.warning.reset_mock()
                    save = Mock(side_effect=_uncertain_save)
                    dialog = self._dialog(
                        menu_mode=menu_mode, sources={"save_fn": save}
                    )
                    act(dialog)
                    self.warning.assert_called_once()
                    self.assertEqual(
                        self.warning.call_args.args[:3],
                        (
                            dialog,
                            EMPLOYEES_DIALOG_TITLE_EMPLOYEES,
                            UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
                        ),
                    )
                    self.assertFalse(dialog.isVisible())
                    self.assertEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Rejected
                    )
                    save.assert_called_once()

    def test_a_typed_name_with_an_uncertain_save_never_shows_the_list(self):
        for save, shows in (
            (_uncertain_save, []),
            (Mock(side_effect=OSError("driver text")), [True]),
        ):
            with self.subTest(shows=shows):
                self.warning.reset_mock()
                with patch(f"{_MODULE}.EmployeeDetailDialog.exec", _add_new_employee):
                    dialog = self._dialog(
                        shown=False,
                        initial_first_name="Miller",
                        sources={"save_fn": save},
                    )
                seen = []

                def close(dialog=dialog, seen=seen):
                    if dialog.isVisible():
                        seen.append(True)
                        dialog.reject()

                QtCore.QTimer.singleShot(0, dialog, close)
                self.assertEqual(dialog.exec(), QtWidgets.QDialog.DialogCode.Rejected)
                self.assertEqual(seen, shows)
                self.warning.assert_called_once()

    def test_a_refused_save_keeps_the_window_and_the_typed_name(self):
        self.question.return_value = True
        dialog = self._menu(saves=False)
        self._in_detail(dialog, 1, "Bea")
        dialog.close()
        self.assertEqual(self.saves, [["Ava", "Bea", "Cy"]])
        self.assertTrue(dialog.isVisible())
        self.assertIn("Bea", self._rows(dialog)[1][1])

    def test_a_queued_save_closes_the_window_only_when_it_is_stored(self):
        self.question.return_value = True
        sent = []
        dialog = self._menu(
            sources={
                "save_async_fn": lambda _changes, completed: (
                    sent.append(completed) or True
                )
            }
        )
        self._in_detail(dialog, 1, "Bea")
        dialog.close()
        dialog.close()
        self.question.assert_called_once()
        self.assertTrue(dialog.isVisible())
        sent.pop()(False, None)
        self.assertTrue(dialog.isVisible())
        self.assertIn("Bea", self._rows(dialog)[1][1])
        dialog.close()
        sent.pop()(True, {})
        self.assertFalse(dialog.isVisible())

    def test_a_deleted_or_new_employee_waiting_for_ok_is_a_change(self):
        self.question.return_value = None
        queue = Mock(return_value=True)
        for name in ("deleted", "new"):
            with self.subTest(change=name):
                self.question.reset_mock()
                dialog = self._menu(sources={"save_async_fn": queue})
                if name == "deleted":
                    self._select(dialog, 0)
                    with patch(
                        f"{_MODULE}.confirm_multi_delete",
                        return_value=[("Ava Lee", "emp-1")],
                    ):
                        self._click(dialog.btn_delete)
                else:
                    dialog._employees.append(EmployeeRecord("new_0", is_new=True))
                dialog.close()
                self.question.assert_called_once()
        queue.assert_not_called()

    def test_a_locked_window_saves_nothing(self):
        self.question.return_value = True
        dialog = self._menu()
        self._in_detail(dialog, 1, "Bea")
        dialog.set_interactive(False)
        dialog.close()
        self.assertEqual(self.saves, [])
        self.assertTrue(dialog.isVisible())

    def test_a_lost_edit_lock_closes_without_a_question(self):
        dialog = self._menu()
        self._in_detail(dialog, 1, "Bea")
        dialog.reject()
        self.question.assert_not_called()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.saves, [])

    def test_a_window_closed_during_the_question_saves_nothing(self):
        for closed in (lambda dialog: dialog.reject(), delete):
            dialog = self._menu()
            self._in_detail(dialog, 1, "Bea")
            self.question.side_effect = lambda *_args, closed=closed, dialog=dialog: (
                closed(dialog) or True
            )
            dialog.close()
            self.assertEqual(self.saves, [])


class EmployeesRefreshTests(_EmployeesDialogTests):
    def test_a_refresh_adds_renames_and_removes_rows_and_keeps_the_choice(self):
        dialog = self._dialog(selected_uid="emp-2")
        changed = _employee(2, "Bob", home_phone="91", mobile_phone="92")
        dialog.refresh_employees([changed, self.employees[2], _employee(4, "Di")])
        self.assertEqual(
            self._rows(dialog),
            [
                ["2", dialog._employees[0].display_name, "91", "92"],
                ["3", dialog._employees[1].display_name, "31", "32"],
                ["4", dialog._employees[2].display_name, "", ""],
            ],
        )
        self.assertIn("Bob", self._rows(dialog)[0][1])
        self.assertEqual(dialog.get_result().selected_uid, "emp-2")
        self.assertEqual(
            [item.uid for item in dialog.get_result().items],
            ["emp-2", "emp-3", "emp-4"],
        )
        dialog.refresh_employees([self.employees[2]])
        self.assertIsNone(dialog.get_result().selected_uid)
        self.assertEqual(dialog.tree.selectedItems(), [])
        self.assertEqual(self._buttons(dialog), (False, False, False))

    def test_only_changes_of_this_database_reload_what_changed(self):
        for families, database, names, pay in (
            (["employees"], "db", ["Ann"], ["Night"]),
            (["employees", "pay_classes"], "db", ["Ann"], ["Night"]),
            (["pay_classes"], "db", ["Ava"], ["Night"]),
            (["layers"], "db", ["Ava"], ["Day"]),
            (["employees"], "other", ["Ava"], ["Day"]),
        ):
            with self.subTest(families=families, database=database):
                bus = EventBus()
                dialog = self._dialog(
                    employees=self.employees[:1],
                    pay_classes=[PayClass("p-1", "Day")],
                    sources={
                        "event_bus": bus,
                        "database_id": "db",
                        "reload_employees_fn": lambda: (
                            [_employee(1, "Ann")],
                            [PayClass("p-1", "Night")],
                        ),
                    },
                )
                bus.publish(
                    AppEvents.REMOTE_MASTER_DATA_CHANGED,
                    database_id=database,
                    families=families,
                )
                self.assertEqual(
                    [item.first_name for item in dialog.get_result().items], names
                )
                self.assertEqual([item.name for item in dialog._pay_classes], pay)

    def test_pay_classes_reload_alone_where_employees_cannot_be_read_again(self):
        bus = EventBus()
        dialog = self._dialog(
            sources={
                "event_bus": bus,
                "database_id": "db",
                "reload_pay_classes_fn": lambda: [PayClass("p-1", "Night")],
            }
        )
        bus.publish(
            AppEvents.REMOTE_MASTER_DATA_CHANGED,
            database_id="db",
            families=["pay_classes"],
        )
        self.assertEqual([item.name for item in dialog._pay_classes], ["Night"])

    def test_each_later_change_elsewhere_is_shown_too(self):
        dialog = self._dialog()
        for name in ("Ann", "Amy"):
            dialog.refresh_employees([_employee(1, name), *self.employees[1:]])
            self.assertIn(name, self._rows(dialog)[0][1])
            self.assertEqual(dialog.get_result().items[0].first_name, name)

    def test_pay_classes_changed_elsewhere_reach_the_open_detail_window(self):
        dialog = self._dialog(pay_classes=[PayClass("p-1", "Day")])
        shown = []

        def rename_elsewhere(detail):
            dialog.refresh_pay_classes([PayClass("p-1", "Night")])
            shown.extend(
                detail.combo_pay_class.itemText(index)
                for index in range(detail.combo_pay_class.count())
            )
            return detail.result()

        self._select(dialog, 0)
        with patch(f"{_MODULE}.EmployeeDetailDialog.exec", rename_elsewhere):
            self._click(dialog.btn_change)
        self.assertIn("Night", shown)
        self.assertNotIn("Day", shown)


class EmployeesQueuedSaveTests(_EmployeesDialogTests):
    def _queued(self, *, menu_mode=True):
        self.sent = []
        return self._dialog(
            menu_mode=menu_mode,
            sources={
                "save_async_fn": lambda changes, completed: (
                    self.sent.append((changes, completed)) or True
                )
            },
        )

    def test_a_running_save_locks_the_dialog_until_the_answer(self):
        dialog = self._queued()
        self._click(dialog.btn_select)
        self.assertFalse(dialog.btn_new.isEnabled())
        for close in (dialog.close, dialog.reject, dialog.accept):
            close()
            self.assertTrue(dialog.isVisible())
        self.assertEqual(len(self.sent), 1)
        self.sent[0][1](False, None)
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.btn_new.isEnabled())
        self._click(dialog.btn_select)
        self.sent[1][1](True, {})
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_a_change_elsewhere_during_the_save_asks_for_a_review(self):
        changed = [_employee(1, "Ann"), *self.employees[1:]]
        for name, reads in (
            ("changed", (changed,)),
            ("changed and changed back", (changed, self.employees)),
        ):
            with self.subTest(name):
                self.warning.reset_mock()
                dialog = self._queued()
                dialog._employees[0].first_name = "Bea"
                self._click(dialog.btn_select)
                for employees in reads:
                    dialog.refresh_employees(employees)
                self.sent[0][1](True, {})
                self.warning.assert_called_once_with(
                    dialog,
                    EMPLOYEES_DIALOG_TITLE_EMPLOYEES,
                    EMPLOYEES_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
                )
                self.assertTrue(dialog.isVisible())

    def _delete_first(self, dialog):
        self._select(dialog, 0)
        with patch(
            f"{_MODULE}.confirm_multi_delete", return_value=[("Ava Lee", "emp-1")]
        ):
            self._click(dialog.btn_delete)

    def test_a_deleted_employee_stays_away_when_another_one_changes_elsewhere(self):
        dialog = self._queued()
        self._delete_first(dialog)
        dialog.refresh_employees(
            [self.employees[0], _employee(2, "Bob"), self.employees[2]]
        )
        self.assertEqual(self._numbers(dialog), ["2", "3"])
        self._click(dialog.btn_select)
        changes = self.sent[0][0]
        self.assertEqual(changes["deleted_uids"], ["emp-1"])
        self.assertEqual([row.uid for row in changes["updated"]], ["emp-2", "emp-3"])

    def test_a_refused_delete_brings_back_what_another_user_stored_meanwhile(self):
        dialog = self._queued()
        self._delete_first(dialog)
        dialog.refresh_employees([_employee(1, "Ann"), *self.employees[1:]])
        self._click(dialog.btn_select)
        self.sent[0][1](False, None)
        self.assertEqual(self._numbers(dialog), ["1", "2", "3"])
        self._click(dialog.btn_select)
        changes = self.sent[1][0]
        self.assertEqual(changes["deleted_uids"], [])
        self.assertEqual(
            {row.uid: row.first_name for row in changes["updated"]},
            {"emp-1": "Ann", "emp-2": "Bo", "emp-3": "Cy"},
        )

    def test_a_refused_delete_leaves_out_an_employee_deleted_elsewhere(self):
        dialog = self._queued()
        self._delete_first(dialog)
        dialog.refresh_employees(self.employees[1:])
        self._click(dialog.btn_select)
        self.sent[0][1](False, None)
        self.assertEqual(self._numbers(dialog), ["2", "3"])

    def test_a_change_elsewhere_while_the_detail_is_open_keeps_the_delete(self):
        dialog = self._queued()
        self._delete_first(dialog)

        def change_elsewhere(detail):
            dialog.refresh_employees(
                [self.employees[0], _employee(2, "Bob"), self.employees[2]]
            )
            detail.btn_ok.click()
            return detail.result()

        self._select(dialog, 0)
        with patch(f"{_MODULE}.EmployeeDetailDialog.exec", change_elsewhere):
            self._click(dialog.btn_change)
        self.assertEqual(self._numbers(dialog), ["2", "3"])
        self.assertEqual(
            [item.first_name for item in dialog.get_result().items], ["Bob", "Cy"]
        )

    def test_an_employee_added_elsewhere_during_the_save_needs_no_review(self):
        dialog = self._queued()
        dialog._employees[0].first_name = "Bea"
        self._click(dialog.btn_select)
        dialog.refresh_employees([*self.employees, _employee(4, "Di")])
        self.sent[0][1](True, {})
        self.warning.assert_not_called()
        self.assertFalse(dialog.isVisible())

    def _add(self, dialog, number, name):
        def fill(detail):
            detail.edit_employee_no.setText(str(number))
            detail.edit_first_name.setText(name)
            detail.edit_last_name.setText("Lee")
            detail.btn_ok.click()
            return detail.result()

        with patch(f"{_MODULE}.EmployeeDetailDialog.exec", fill):
            self._click(dialog.btn_new)

    def test_cancel_sends_nothing_after_a_new_employee(self):
        dialog = self._queued(menu_mode=False)
        self._add(dialog, 9, "Zoe")
        self._click(dialog.btn_cancel)
        self.assertEqual(self.sent, [])
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_an_own_new_employee_stays_when_another_user_changes_the_list(self):
        dialog = self._queued()
        self._add(dialog, 9, "Zoe")
        for name in ("Di", "Dora"):
            dialog.refresh_employees([*self.employees, _employee(4, name)])
        self.assertEqual(self._numbers(dialog), ["1", "2", "3", "4", "9"])
        self.assertIn("Dora", self._rows(dialog)[3][1])
        self._click(dialog.btn_select)
        changes = self.sent[0][0]
        self.assertEqual([row.first_name for row in changes["new"]], ["Zoe"])
        self.assertEqual(
            [row.uid for row in changes["updated"]],
            ["emp-1", "emp-2", "emp-3", "emp-4"],
        )

    def test_a_new_chosen_employee_is_returned_with_its_stored_uid(self):
        dialog = self._queued(menu_mode=False)
        self._add(dialog, 9, "Zoe")
        self._click(dialog.btn_select)
        self.sent[0][1](True, {"new_0": "emp-9"})
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.get_result().selected_uid, "emp-9")

    def test_a_save_that_does_not_start_leaves_the_dialog_usable(self):
        for save, error in (
            (Mock(return_value=False), None),
            (Mock(side_effect=OSError), OSError),
        ):
            with self.subTest(error=error):
                dialog = self._dialog(menu_mode=True, sources={"save_async_fn": save})
                if error is None:
                    dialog.accept()
                else:
                    with self.assertRaises(error):
                        dialog.accept()
                save.assert_called_once()
                self.assertTrue(dialog.isVisible())
                self.assertTrue(dialog.btn_new.isEnabled())
                self.assertTrue(dialog.btn_select.isEnabled())
                dialog.reject()
                self.assertFalse(dialog.isVisible())

    def test_the_window_x_closes_an_idle_dialog(self):
        dialog = self._queued()
        self.assertTrue(dialog.close())
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.sent, [])


class EmployeesDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = EmployeesDialog(Mock(), make_workspace_state_model())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(self, dialog, "Employees", [])
