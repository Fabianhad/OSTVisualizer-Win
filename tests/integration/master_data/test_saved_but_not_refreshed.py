"""A master-data row that was stored although the database could not be read again."""

import os
import unittest
from contextlib import ExitStack, contextmanager
from functools import partial
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseResult,
)
from ost_visualizer.application.dtos.write_reload_result import WriteReloadResult
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.cover_sheet import JobStatus
from ost_visualizer.domain.entities.employee import Employee, PayClass
from ost_visualizer.presentation.coordinators import ui_event_coordinator
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.dialogs import employees_dialog
from ost_visualizer.presentation.dialogs.employee_detail_dialog import (
    EmployeeDetailDialog,
)
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialog
from ost_visualizer.presentation.dialogs.job_statuses_dialog import JobStatusesDialog
from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassListDialog,
)
from ost_visualizer.presentation.utils import dialog as picker_dialog
from tests.helpers.workspace_state import make_workspace_state_model
from tests.integration.ai_takeoff import access_app_support as support
from tests.integration.cover_sheet.test_save_projection import (
    _AccessCoverSheetFixture,
    _driver_error,
)
from tests.presentation.dialogs.master_data_support import FakeIconProvider

_NAME = "Newman"
_COUNT_SQL = "SELECT COUNT(*) FROM [{table}] WHERE [{column}]=?"
_STATUSES_SAVED = (
    "Refresh Error",
    (
        "The job status changes were saved, but the job status list could not be "
        "refreshed. Reopen the database to see the latest job statuses."
    ),
)
_CLASSES_SAVED = (
    "Refresh Error",
    (
        "The payroll class changes were saved, but the payroll class list could not be "
        "refreshed. Reopen the database to see the latest payroll classes."
    ),
)
_EMPLOYEES_SAVED = (
    "Refresh Error",
    (
        "The employee changes were saved, but the employee list could not be "
        "refreshed. Reopen the database to see the latest employees."
    ),
)


def _menu(sheet) -> UIEventCoordinator:
    coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
    coordinator.event_bus = sheet.event_bus
    coordinator.main_window = sheet.window
    coordinator.ui_access_manager = SimpleNamespace(is_allowed=lambda _feature: True)
    coordinator.project_data = sheet.data
    coordinator._project_read_service = sheet.read
    coordinator._project_write_service = sheet.service
    coordinator._icon_provider = FakeIconProvider()
    coordinator._workspace_state_model = make_workspace_state_model()
    coordinator._editable_master_data_file_path = lambda: sheet.path
    lease = EditLeaseHandle(sheet.path, "draft", 1, "edit", "main-window-dialog", ())
    coordinator.request_collaboration_edit = lambda *args, **_options: args[2](
        EditLeaseResult(True, handle=lease)
    )
    coordinator.end_collaboration_edit = lambda _handle: None
    return coordinator


def _select_until_it_closes(picker) -> int:
    for _attempt in range(2):
        if picker.result() != QtWidgets.QDialog.DialogCode.Accepted:
            picker.btn_select.click()
    return picker.result()


def _add_named(picker) -> int:
    picker._on_new_with_name(_NAME)
    return _select_until_it_closes(picker)


def _add_employee(picker) -> int:
    picker.btn_new.click()
    return _select_until_it_closes(picker)


def _add_class_of_new_employee(form) -> int:
    form._open_payroll_class_dialog()
    form.reject()
    return form.result()


def _name_new_employee(form) -> int:
    form.edit_first_name.setText(_NAME)
    form.edit_last_name.setText("Reed")
    form.edit_employee_no.setText("E-77")
    form.btn_ok.click()
    return form.result()


def _leave_after_new(picker) -> int:
    picker.btn_new.click()
    picker.reject()
    return picker.result()


def _driver_fails(*_args, **_payload):
    raise _driver_error()


class SavedButNotRefreshedTests(_AccessCoverSheetFixture):
    FAILURES = ("one reload", "every reload", "a subscriber")

    @contextmanager
    def _failing(self, sheet, failure):
        if failure == "a subscriber":
            sheet.event_bus.subscribe(AppEvents.DATABASE_REFRESHED, _driver_fails)
            try:
                yield
            finally:
                sheet.event_bus.unsubscribe(AppEvents.DATABASE_REFRESHED, _driver_fails)
            return
        reload_database = sheet.service._reload_database
        outcomes = iter((False,))
        with ExitStack() as stack:

            def reload(path):
                if failure == "every reload and list":
                    for read in ("get_job_statuses", "get_employees_and_pay_classes"):
                        stack.enter_context(
                            patch.object(sheet.read._reader, read, _driver_fails)
                        )
                if failure != "one reload" or next(outcomes, None) is not None:
                    return False
                return reload_database(path)

            stack.enter_context(patch.object(sheet.service, "_reload_database", reload))
            yield

    def _save_while(self, sheet, failure, action, **executions):
        shown = []
        with ExitStack() as stack:
            stack.enter_context(self._failing(sheet, failure))
            stack.enter_context(
                patch.object(
                    QtWidgets.QMessageBox,
                    "warning",
                    lambda _parent, title, message, *_options: shown.append(
                        (title, message)
                    ),
                )
            )
            for window, execute in (
                (JobStatusesDialog, executions.get("status")),
                (EmployeesDialog, executions.get("employee")),
                (EmployeeDetailDialog, executions.get("detail")),
                (PayrollClassListDialog, executions.get("pay_class")),
            ):
                if execute is not None:
                    stack.enter_context(patch.object(window, "exec", execute))
            action()
        return shown

    @staticmethod
    def _stored(sheet, table, column="Name") -> int:
        connection = support.access._connect_mdb(Path(sheet.path))
        try:
            return (
                connection.cursor()
                .execute(_COUNT_SQL.format(table=table, column=column), _NAME)
                .fetchone()[0]
            )
        finally:
            connection.close()

    @support.in_access_child
    def test_the_menu_windows_store_one_row_and_tell_it(self):
        for (opener, table, message), failure in product(
            (
                ("open_job_statuses_dialog", "JobStatuses", _STATUSES_SAVED),
                ("open_payroll_classes_dialog", "PayClasses", _CLASSES_SAVED),
            ),
            self.FAILURES,
        ):
            with self.subTest(table, failure=failure), self._app() as sheet:
                results = []

                def execute(dialog, _bus, results=results):
                    results.append(_add_named(dialog))

                with patch.object(
                    ui_event_coordinator, "exec_with_ost_blocking", execute
                ):
                    shown = self._save_while(
                        sheet, failure, getattr(_menu(sheet), opener)
                    )
                self.assertEqual(self._stored(sheet, table), 1)
                self.assertEqual(results, [QtWidgets.QDialog.DialogCode.Accepted])
                self.assertEqual(shown, [message])

    @support.in_access_child
    def test_the_cover_sheet_stores_one_row_takes_it_and_tells_it(self):
        for start, failure in product(("open", "new_bid"), self.FAILURES):
            with self.subTest(start, failure=failure), self._app() as sheet:
                chosen = []

                def drive(dialog, chosen=chosen):
                    dialog._btn_job_status_picker.click()
                    chosen.append(dialog.combo_job_status.currentText())

                shown = self._save_while(
                    sheet,
                    failure,
                    partial(getattr(sheet, start), drive),
                    status=_add_named,
                )
                self.assertEqual(self._stored(sheet, "JobStatuses"), 1)
                self.assertEqual(chosen, [_NAME])
                self.assertEqual(shown, [_STATUSES_SAVED])

                def drive_class(dialog):
                    dialog._btn_employees.click()

                shown = self._save_while(
                    sheet,
                    failure,
                    partial(getattr(sheet, start), drive_class),
                    employee=_leave_after_new,
                    detail=_add_class_of_new_employee,
                    pay_class=_add_named,
                )
                self.assertEqual(self._stored(sheet, "PayClasses"), 1)
                self.assertEqual(shown, [_CLASSES_SAVED])

    @support.in_access_child
    def test_the_cover_sheet_tells_that_a_saved_employee_was_not_refreshed(self):
        for start, failure in product(("open", "new_bid"), self.FAILURES):
            with self.subTest(start, failure=failure), self._app() as sheet:
                chosen = []

                def drive(dialog, chosen=chosen):
                    dialog._btn_employees.click()
                    chosen.append(dialog.combo_estimator.currentText())

                shown = self._save_while(
                    sheet,
                    failure,
                    partial(getattr(sheet, start), drive),
                    employee=_add_employee,
                    detail=_name_new_employee,
                )
                self.assertEqual(self._stored(sheet, "Employees", "FirstName"), 1)
                self.assertEqual(chosen, [f"{_NAME} Reed"])
                self.assertEqual(shown, [_EMPLOYEES_SAVED])

    @support.in_access_child
    def test_a_failed_refresh_and_an_unreadable_list_are_told_once(self):
        for button, table, column, message in (
            ("_btn_job_status_picker", "JobStatuses", "Name", _STATUSES_SAVED),
            ("_btn_employees", "Employees", "FirstName", _EMPLOYEES_SAVED),
        ):
            with self.subTest(table), self._app() as sheet:

                def drive(dialog, button=button):
                    getattr(dialog, button).click()

                shown = self._save_while(
                    sheet,
                    "every reload and list",
                    partial(sheet.open, drive),
                    status=_add_named,
                    employee=_add_employee,
                    detail=_name_new_employee,
                )
                self.assertEqual(self._stored(sheet, table, column), 1)
                self.assertEqual(shown, [message])


class MenuWindowVisitTests(unittest.TestCase):
    """One visit of a window that saves more than once tells a failed refresh once."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _visit(self, opener, steps):
        def save(_path, changes):
            saves.append(changes)
            created = {str(record.uid): "9" for record in changes["new"]}
            return WriteReloadResult(created, write_success=True, reload_success=False)

        saves = []
        writes = Mock()
        writes.uses_sql_collaboration_mutations.return_value = False
        for name in ("save_employees_result", "save_job_statuses", "save_pay_classes"):
            getattr(writes, name).side_effect = save
        reads = Mock()
        reads.get_master_data_uids_in_use.return_value = set()
        reads.get_job_statuses.return_value = [
            JobStatus("1", "First"),
            JobStatus("2", "Second"),
        ]
        reads.get_employees_and_pay_classes.return_value = (
            [Employee("1", first_name="First"), Employee("2", first_name="Second")],
            [PayClass("1", "First"), PayClass("2", "Second")],
        )
        coordinator = _menu(
            SimpleNamespace(
                event_bus=Mock(),
                window=None,
                data=SimpleNamespace(
                    get_hierarchy=lambda: SimpleNamespace(loaded_files=[])
                ),
                read=reads,
                service=writes,
                path="a.mdb",
            )
        )
        warned = []

        def confirm(_parent, _title, pairs, *_args, **_options):
            return pairs

        with (
            patch.object(picker_dialog, "confirm_multi_delete", confirm),
            patch.object(employees_dialog, "confirm_multi_delete", confirm),
            patch.object(EmployeeDetailDialog, "exec", _name_new_employee),
            patch.object(
                ui_event_coordinator,
                "exec_with_ost_blocking",
                lambda dialog, _bus: steps(dialog),
            ),
            patch.object(
                ui_event_coordinator,
                "show_warning",
                lambda _parent, *message: warned.append(message),
            ),
        ):
            getattr(coordinator, opener)()
        return len(saves), warned

    @staticmethod
    def _delete_and_accept(dialog):
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        dialog.btn_delete.click()
        dialog.done(QtWidgets.QDialog.DialogCode.Accepted)

    def test_a_deleted_row_and_ok_tell_the_failed_refresh_once(self):
        for opener, message in (
            ("open_employees_dialog", _EMPLOYEES_SAVED),
            ("open_job_statuses_dialog", _STATUSES_SAVED),
            ("open_payroll_classes_dialog", _CLASSES_SAVED),
        ):
            with self.subTest(opener):
                self.assertEqual(
                    self._visit(opener, self._delete_and_accept), (2, [message])
                )

    def test_a_new_employee_and_ok_tell_the_failed_refresh_once(self):
        def add_and_accept(dialog):
            dialog.btn_new.click()
            dialog.done(QtWidgets.QDialog.DialogCode.Accepted)

        self.assertEqual(
            self._visit("open_employees_dialog", add_and_accept),
            (2, [_EMPLOYEES_SAVED]),
        )

    def test_every_visit_tells_its_failed_refresh(self):
        def accept(dialog):
            dialog.done(QtWidgets.QDialog.DialogCode.Accepted)

        for _visit in range(2):
            self.assertEqual(
                self._visit("open_employees_dialog", accept), (1, [_EMPLOYEES_SAVED])
            )


class MenuSaveResultTests(unittest.TestCase):
    def test_only_a_failed_reload_after_the_save_is_told(self):
        for save, write, message in (
            ("_save_master_job_statuses", "save_job_statuses", _STATUSES_SAVED),
            ("_save_master_pay_classes", "save_pay_classes", _CLASSES_SAVED),
        ):
            for stored, reloaded, told in (
                (True, True, False),
                (True, False, True),
                (False, False, False),
            ):
                with self.subTest(save, stored=stored, reloaded=reloaded):
                    result = WriteReloadResult({}, stored, reloaded)
                    coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
                    coordinator.main_window = object()
                    coordinator.ui_access_manager = Mock()
                    coordinator._project_write_service = Mock()
                    service_save = getattr(coordinator._project_write_service, write)
                    service_save.return_value = result
                    with patch.object(ui_event_coordinator, "show_warning") as warning:
                        self.assertIs(
                            getattr(coordinator, save)("a.mdb", "x", []), result
                        )
                    service_save.assert_called_once_with("a.mdb", "x")
                    self.assertEqual(
                        [call.args for call in warning.call_args_list],
                        [(coordinator.main_window, *message)] if told else [],
                    )
