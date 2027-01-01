import os
import unittest
from unittest.mock import Mock

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_window_icon_provider import (
    IWindowIconProvider,
)
from ost_visualizer.domain.entities.employee import PayClass
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassListDialog,
)
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from copy import deepcopy
from unittest.mock import patch

from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassDialogSources,
)
from ost_visualizer.presentation.texts import (
    PAYROLL_CLASS_DIALOG_HEADER_PAYROLL_CLASS,
    PAYROLL_CLASS_DIALOG_TITLE_PAYROLL_CLASS_LIST,
    UTILS_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterPayrollClassListDialog as _master_data_support_MasterPayrollClassListDialog,
    _app as _master_data_support__app,
)


class PayrollClassProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_standalone_pay_class_remote_deletion_clears_selected_result(self):
        bus = EventBus()
        classes = [PayClass("1", "Old"), PayClass("2", "Old")]
        reload_classes = Mock(side_effect=lambda: list(classes))
        dialog = PayrollClassListDialog(
            Mock(spec=IWindowIconProvider),
            make_workspace_state_model(),
            pay_classes=list(classes),
            selected_uid="1",
            sources=PayrollClassDialogSources(
                event_bus=bus, database_id="db", reload_pay_classes_fn=reload_classes
            ),
        )
        try:
            self.assertEqual(dialog.tree.currentItem().data(0, dialog._UID_ROLE), "1")
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertEqual(dialog.get_result().selected_uid, "1")
            classes.pop(0)
            bus.publish(
                AppEvents.REMOTE_MASTER_DATA_CHANGED,
                database_id="db",
                families=["pay_classes", "employees"],
            )
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(dialog.tree.topLevelItem(0).data(0, dialog._UID_ROLE), "2")
            self.assertIsNone(dialog.tree.currentItem())
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertFalse(dialog.get_result().selected_uid)
            self.assertEqual(
                [(pc.uid, pc.name) for pc in dialog.get_result().items],
                [("2", "Old")],
            )
            reload_classes.assert_called_once()
        finally:
            dialog.cleanup()
            delete(dialog)

    def test_standalone_pay_class_ignores_other_database_family_and_cleaned_up(self):
        bus = EventBus()
        classes = [PayClass("1", "Old"), PayClass("2", "Old")]
        reload_classes = Mock(side_effect=lambda: list(classes))
        dialog = PayrollClassListDialog(
            Mock(spec=IWindowIconProvider),
            make_workspace_state_model(),
            pay_classes=list(classes),
            selected_uid="1",
            sources=PayrollClassDialogSources(
                event_bus=bus, database_id="db", reload_pay_classes_fn=reload_classes
            ),
        )
        try:
            classes.pop(0)
            bus.publish(
                AppEvents.REMOTE_MASTER_DATA_CHANGED,
                database_id="other-db",
                families=["pay_classes"],
            )
            bus.publish(
                AppEvents.REMOTE_MASTER_DATA_CHANGED,
                database_id="db",
                families=["employees"],
            )
            reload_classes.assert_not_called()
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
            self.assertEqual(dialog.get_result().selected_uid, "1")
            dialog.cleanup()
            bus.publish(
                AppEvents.REMOTE_MASTER_DATA_CHANGED,
                database_id="db",
                families=["pay_classes"],
            )
            reload_classes.assert_not_called()
        finally:
            delete(dialog)


class PayrollPickerButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def tearDown(self):
        self.app.processEvents()

    def _payroll_class_dialog(self, *, menu_mode=False):
        return _master_data_support_MasterPayrollClassListDialog(
            _master_data_support_FakeIconProvider(),
            pay_classes=[PayClass("1", "Hourly")],
            menu_mode=menu_mode,
        )

    def _button_column(self, dialog):
        content_row = dialog.layout().itemAt(1).layout()
        column = content_row.itemAt(1).layout()
        return [
            column.itemAt(index).widget().text()
            for index in range(column.count())
            if column.itemAt(index).widget() is not None
        ]

    def test_payroll_class_picker_keeps_select_and_cancel_buttons(self):
        dialog = self._payroll_class_dialog()
        try:
            self.assertEqual(dialog.btn_select.text(), "Select")
            self.assertIsNotNone(dialog.btn_cancel)
            self.assertEqual(dialog.btn_cancel.text(), "Cancel")
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertEqual(
                self._button_column(dialog), ["Select", "Cancel", "New", "Delete"]
            )
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            self.assertTrue(dialog.btn_select.isEnabled())
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.get_result().selected_uid, "1")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_payroll_class_menu_mode_shows_ok_only_above_edit_buttons(self):
        dialog = self._payroll_class_dialog(menu_mode=True)
        try:
            self.assertEqual(dialog.btn_select.text(), "OK")
            self.assertIsNone(dialog.btn_cancel)
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertEqual(dialog.btn_new.text(), "New")
            self.assertEqual(dialog.btn_delete.text(), "Delete")
            self.assertEqual(self._button_column(dialog), ["OK", "New", "Delete"])
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertIsNone(dialog.get_result().selected_uid)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


class _PayrollClassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _dialog(self, classes, selected_uid="", sources=None, **options):
        self.bus = EventBus()
        self.stored = list(classes)
        dialog = PayrollClassListDialog(
            Mock(spec=IWindowIconProvider),
            make_workspace_state_model(),
            pay_classes=list(classes),
            selected_uid=selected_uid,
            sources=PayrollClassDialogSources(
                event_bus=self.bus,
                database_id="db",
                reload_pay_classes_fn=lambda: list(self.stored),
                **(sources or {}),
            ),
            **options,
        )
        self.addCleanup(delete, dialog)
        self.addCleanup(dialog.cleanup)
        return dialog

    def _publish(self, *classes):
        self.stored = list(classes)
        self.bus.publish(
            AppEvents.REMOTE_MASTER_DATA_CHANGED,
            database_id="db",
            families=["pay_classes"],
        )

    def _shown(self, dialog):
        return [
            (
                dialog.tree.topLevelItem(row).data(0, dialog._UID_ROLE),
                dialog.tree.topLevelItem(row).text(0),
            )
            for row in range(dialog.tree.topLevelItemCount())
        ]

    def _result(self, dialog):
        return sorted((pc.uid, pc.name) for pc in dialog.get_result().items)


class PayrollClassRefreshTests(_PayrollClassTests):
    def test_classes_added_and_renamed_elsewhere_appear_and_the_choice_stays(self):
        dialog = self._dialog(
            [PayClass("1", "Hourly"), PayClass("2", "Salary")], selected_uid="1"
        )
        self._publish(
            PayClass("1", "By the hour"), PayClass("2", "Salary"), PayClass("3", "Temp")
        )
        rows = [("1", "By the hour"), ("2", "Salary"), ("3", "Temp")]
        self.assertEqual(self._shown(dialog), rows)
        self.assertEqual(self._result(dialog), rows)
        self.assertEqual(dialog.get_result().selected_uid, "1")
        self.assertEqual(dialog.tree.currentItem().text(0), "By the hour")
        self.assertTrue(dialog.btn_select.isEnabled())
        self._publish(PayClass("1", "Hourly again"), PayClass("3", "Temporary"))
        rows = [("1", "Hourly again"), ("3", "Temporary")]
        self.assertEqual(self._shown(dialog), rows)
        self.assertEqual(self._result(dialog), rows)

    def test_own_unsaved_names_and_new_rows_survive_a_change_elsewhere(self):
        dialog = self._dialog([PayClass("1", "Hourly"), PayClass("2", "Salary")])
        dialog.btn_new.click()
        dialog.tree.currentItem().setText(0, "Weekly")
        dialog.tree.topLevelItem(0).setText(0, "My hourly")
        self._publish(PayClass("1", "By the hour"), PayClass("2", "Fixed"))
        rows = [("1", "My hourly"), ("2", "Fixed"), ("new_0", "Weekly")]
        self.assertEqual(sorted(self._shown(dialog)), rows)
        self.assertEqual(self._result(dialog), rows)

    def test_no_other_class_is_chosen_when_the_chosen_one_is_among_those_deleted(self):
        dialog = self._dialog(
            [PayClass("1", "A"), PayClass("2", "B"), PayClass("3", "C")],
            selected_uid="1",
        )
        self._publish(PayClass("3", "C"))
        self.assertEqual(self._shown(dialog), [("3", "C")])
        self.assertEqual(dialog.tree.selectedItems(), [])
        self.assertFalse(dialog.btn_select.isEnabled())

    def test_a_class_added_elsewhere_obeys_the_filter(self):
        dialog = self._dialog([PayClass("1", "Hourly")])
        dialog.edit_find.setText("hour")
        self._publish(
            PayClass("1", "Hourly"), PayClass("2", "Salary"), PayClass("3", "Two hours")
        )
        self.assertEqual(
            {
                dialog.tree.topLevelItem(row).text(0): dialog.tree.topLevelItem(
                    row
                ).isHidden()
                for row in range(dialog.tree.topLevelItemCount())
            },
            {"Hourly": False, "Salary": True, "Two hours": False},
        )

    def test_a_class_added_elsewhere_is_saved_as_an_existing_one(self):
        saves = []
        dialog = self._dialog(
            [PayClass("1", "Hourly")],
            sources={"save_fn": lambda changes: saves.append(deepcopy(changes)) or {}},
        )
        self._publish(PayClass("1", "Hourly"), PayClass("2", "Salary"))
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
        dialog.btn_select.click()
        self.assertEqual(saves[0]["new"], [])
        self.assertEqual(
            sorted((row["uid"], row["name"]) for row in saves[0]["updated"]),
            [("1", "Hourly"), ("2", "Salary")],
        )
        self.assertEqual(dialog.get_result().selected_uid, "2")


class PayrollClassSaveTests(_PayrollClassTests):
    def test_a_typed_name_is_saved_and_selected_under_its_new_id(self):
        saves = []

        def save(changes):
            saves.append(deepcopy(changes))
            return {"new_0": "7"}

        dialog = self._dialog(
            [PayClass("1", "Hourly")], sources={"save_fn": save}, initial_name="Weekly"
        )
        self.assertEqual(dialog.tree.currentItem().text(0), "Weekly")
        dialog.btn_select.click()
        self.assertEqual([row["name"] for row in saves[0]["new"]], ["Weekly"])
        self.assertEqual(dialog.get_result().selected_uid, "7")
        self.assertEqual(self._result(dialog), [("1", "Hourly"), ("7", "Weekly")])

    def test_an_uncertain_save_closes_the_window_as_cancelled(self):
        for menu_mode in (True, False):
            with (
                self.subTest(menu_mode=menu_mode),
                patch(
                    "ost_visualizer.presentation.utils.dialog.show_warning"
                ) as warning,
            ):
                error = RuntimeError(
                    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
                )
                dialog = self._dialog(
                    [PayClass("1", "Hourly")],
                    sources={"save_fn": Mock(side_effect=error)},
                    initial_name="Weekly",
                    menu_mode=menu_mode,
                )
                dialog.show()
                dialog.btn_select.click()
                warning.assert_called_once_with(
                    dialog,
                    PAYROLL_CLASS_DIALOG_TITLE_PAYROLL_CLASS_LIST,
                    str(error),
                    error,
                )
                self.assertFalse(dialog.isVisible())
                self.assertTrue(dialog.was_cancelled)

    def test_a_class_in_use_is_not_deleted(self):
        deletes = []
        dialog = self._dialog(
            [PayClass("1", "Hourly")],
            selected_uid="1",
            used_pay_class_uids={"1"},
            sources={"save_fn": lambda changes: deletes.append(changes) or {}},
        )
        with (
            patch.object(
                QtWidgets.QMessageBox,
                "question",
                return_value=QtWidgets.QMessageBox.StandardButton.Yes,
            ),
            patch(
                "ost_visualizer.presentation.utils.messagebox.show_warning"
            ) as warning,
        ):
            dialog.btn_delete.click()
        warning.assert_called_once()
        self.assertEqual(deletes, [])
        self.assertEqual(self._shown(dialog), [("1", "Hourly")])

    def test_rows_are_sorted_by_name(self):
        dialog = self._dialog([PayClass("1", "Salary"), PayClass("2", "Hourly")])
        self.assertEqual(self._shown(dialog), [("2", "Hourly"), ("1", "Salary")])
        self.assertEqual(
            dialog.tree.headerItem().text(0),
            PAYROLL_CLASS_DIALOG_HEADER_PAYROLL_CLASS,
        )

    def test_a_class_deleted_here_but_renamed_elsewhere_is_kept_for_review(self):
        queued = []
        dialog = self._dialog(
            [PayClass("1", "Hourly"), PayClass("2", "Salary")],
            selected_uid="1",
            sources={
                "save_async_fn": lambda changes, completed: (
                    queued.append((changes, completed)) or True
                )
            },
        )
        with patch.object(
            QtWidgets.QMessageBox,
            "question",
            return_value=QtWidgets.QMessageBox.StandardButton.Yes,
        ):
            dialog.btn_delete.click()
        self.assertEqual(queued[0][0]["deleted_uids"], ["1"])
        self._publish(PayClass("1", "By the hour"), PayClass("2", "Salary"))
        with patch("ost_visualizer.presentation.utils.dialog.show_warning") as warning:
            queued[0][1](True, {})
        warning.assert_called_once_with(
            dialog,
            PAYROLL_CLASS_DIALOG_TITLE_PAYROLL_CLASS_LIST,
            UTILS_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
        )
        self.assertEqual(self._shown(dialog), [("1", "By the hour"), ("2", "Salary")])

    def test_another_class_renamed_elsewhere_does_not_stop_a_running_delete(self):
        queued = []
        dialog = self._dialog(
            [PayClass("1", "Hourly"), PayClass("2", "Salary")],
            selected_uid="1",
            sources={
                "save_async_fn": lambda _changes, completed: (
                    queued.append(completed) or True
                )
            },
        )
        with (
            patch.object(
                QtWidgets.QMessageBox,
                "question",
                return_value=QtWidgets.QMessageBox.StandardButton.Yes,
            ),
            patch("ost_visualizer.presentation.utils.dialog.show_warning") as warning,
        ):
            dialog.btn_delete.click()
            self._publish(PayClass("1", "Hourly"), PayClass("2", "Fixed"))
            queued[0](True, {})
        warning.assert_not_called()
        self.assertEqual(self._shown(dialog), [("2", "Fixed")])


class PayrollClassTypingTests(_PayrollClassTests):
    def test_a_name_is_typed_in_the_list_for_a_new_and_a_stored_class(self):
        dialog = self._dialog([PayClass("1", "Hourly")])
        dialog.show()

        def type_name(name):
            editor = dialog.tree.viewport().findChild(QtWidgets.QLineEdit)
            self.assertIsNotNone(editor)
            editor.setText(name)
            QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
            self.app.processEvents()
            self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

        dialog.btn_new.click()
        type_name("Weekly")
        dialog.tree.itemDoubleClicked.emit(dialog.tree.topLevelItem(0), 0)
        type_name("Daily")
        self.assertEqual(self._result(dialog), [("1", "Daily"), ("new_0", "Weekly")])

    def test_choosing_a_stored_class_closes_the_window(self):
        dialog = self._dialog(
            [PayClass("1", "Hourly")],
            selected_uid="1",
            sources={"save_fn": lambda _changes: {}},
        )
        dialog.show()
        dialog.btn_select.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_a_second_change_elsewhere_keeps_every_class_once(self):
        dialog = self._dialog([PayClass("1", "Hourly")])
        dialog.btn_new.click()
        dialog.tree.currentItem().setText(0, "Weekly")
        self._publish(PayClass("1", "Hourly"), PayClass("2", "Salary"))
        self._publish(PayClass("1", "Hourly"), PayClass("2", "Fixed"))
        rows = [("1", "Hourly"), ("2", "Fixed"), ("new_0", "Weekly")]
        self.assertEqual(sorted(self._shown(dialog)), rows)
        self.assertEqual(self._result(dialog), rows)


class PayrollClassDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = PayrollClassListDialog(Mock(), make_workspace_state_model())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "Payroll Class List", ["Find:"]
        )

    def test_size_and_order_are_kept_for_the_next_opening(self):
        model = make_workspace_state_model()

        def opened():
            dialog = PayrollClassListDialog(
                Mock(),
                model,
                pay_classes=[PayClass("1", "Hourly"), PayClass("2", "Salary")],
            )
            self.addCleanup(delete, dialog)
            self.addCleanup(dialog.cleanup)
            dialog.show()
            return dialog

        dialog = opened()
        dialog.resize(480, 420)
        size = dialog.size()
        dialog.tree.sortByColumn(0, QtCore.Qt.SortOrder.DescendingOrder)
        dialog.reject()
        reopened = opened()
        self.assertEqual(reopened.size(), size)
        self.assertEqual(reopened.tree.topLevelItem(0).text(0), "Salary")
        self.assertIn("payroll_classes", model.state.dialog_sizes)
        self.assertIn("payroll_classes", model.state.header_layouts)
