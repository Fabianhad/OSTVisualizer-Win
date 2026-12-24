import os
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.interfaces.i_window_icon_provider import (
    IWindowIconProvider,
)
from ost_visualizer.domain.entities.employee import Employee
from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialog
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialogSources
from ost_visualizer.presentation.dtos.employee_edit_dtos import EmployeeRecord
from ost_visualizer.presentation.texts import (
    EMPLOYEES_DIALOG_BUTTON_CANCEL,
    EMPLOYEES_DIALOG_BUTTON_CHANGE,
    EMPLOYEES_DIALOG_BUTTON_DELETE,
    EMPLOYEES_DIALOG_BUTTON_NEW,
    EMPLOYEES_DIALOG_MESSAGE_FAILED_TO_CREATE_EMPLOYEE,
    EMPLOYEES_DIALOG_TITLE_EMPLOYEES,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterEmployeesDialog as _master_data_support_MasterEmployeesDialog,
    _app as _master_data_support__app,
)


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
