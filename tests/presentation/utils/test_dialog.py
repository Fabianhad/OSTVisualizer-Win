import os
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from ost_visualizer.application.dtos.write_reload_result import WriteReloadResult
from ost_visualizer.domain.entities.employee import PayClass
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterPayrollClassListDialog as _master_data_support_MasterPayrollClassListDialog,
    _app as _master_data_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassDialogSources,
)
from ost_visualizer.presentation.texts import (
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
)
from ost_visualizer.presentation.utils.dialog import BaseListDialog

_DIALOG_MODULE = "ost_visualizer.presentation.utils.dialog"


class BasePickerSaveRejectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        warning = patch("ost_visualizer.presentation.utils.dialog.show_warning")
        unexpected = warning.start()
        self.addCleanup(warning.stop)
        self.addCleanup(unexpected.assert_not_called)

    def tearDown(self):
        self.app.processEvents()

    def _payroll_class_dialog_with_save(self, save_fn, **sources):
        return _master_data_support_MasterPayrollClassListDialog(
            _master_data_support_FakeIconProvider(),
            pay_classes=[PayClass(uid="pay-1", name="Regular")],
            sources=PayrollClassDialogSources(save_fn=save_fn, **sources),
            menu_mode=True,
        )

    def test_base_picker_does_not_accept_when_save_returns_false(self):
        calls = []

        def save(changes):
            calls.append(changes)
            return False

        dialog = self._payroll_class_dialog_with_save(save)
        try:
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertFalse(dialog._save_done)
            self.assertEqual(len(calls), 1)
            self.assertEqual(
                [record["uid"] for record in calls[0]["updated"]], ["pay-1"]
            )
            self.assertEqual(calls[0]["new"], [])
            self.assertEqual(calls[0]["deleted_uids"], [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_base_picker_does_not_accept_when_write_reload_result_failed(self):
        dialog = self._payroll_class_dialog_with_save(
            lambda _changes: WriteReloadResult(write_success=False)
        )
        try:
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertFalse(dialog._save_done)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_raised_save_error_is_shown_and_keeps_the_dialog_open(self):
        for error, message in (
            (
                RuntimeError(
                    'Nothing was saved because "Regular" no longer exists. Delete it '
                    "from the list and save again."
                ),
                (
                    'Nothing was saved because "Regular" no longer exists. Delete it '
                    "from the list and save again."
                ),
            ),
            (
                RuntimeError("driver text"),
                MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
            ),
        ):
            with self.subTest(message=message):
                dialog = self._payroll_class_dialog_with_save(Mock(side_effect=error))
                try:
                    with patch(f"{_DIALOG_MODULE}.show_warning") as warning:
                        dialog.accept()
                    warning.assert_called_once_with(
                        dialog, "Payroll Class List", message, error
                    )
                    self.assertNotEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                    )
                    self.assertFalse(dialog._save_done)
                    self.assertEqual([r["uid"] for r in dialog._items], ["pay-1"])
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_raised_delete_error_is_shown_and_keeps_the_row(self):
        error = RuntimeError("driver text")
        dialog = self._payroll_class_dialog_with_save(Mock(side_effect=error))
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with (
                patch(
                    f"{_DIALOG_MODULE}.confirm_multi_delete",
                    return_value=[("Regular", "pay-1")],
                ),
                patch(f"{_DIALOG_MODULE}.show_warning") as warning,
            ):
                dialog._on_delete()
            warning.assert_called_once_with(
                dialog,
                "Payroll Class List",
                MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
                error,
            )
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(dialog.persisted_deleted_uids, frozenset())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_row_leaves_the_list_only_after_an_accepted_delete(self):
        for save_fn, listed, deleted in (
            (Mock(return_value=None), ["pay-1", "pay-2"], frozenset()),
            (Mock(return_value=False), ["pay-1", "pay-2"], frozenset()),
            (Mock(return_value={}), ["pay-2"], frozenset({"pay-1"})),
            (None, ["pay-2"], frozenset()),
        ):
            with self.subTest(save_fn=save_fn):
                dialog = self._payroll_class_dialog_with_save(save_fn)
                try:
                    dialog._items.append(
                        {"uid": "pay-2", "name": "Overtime", "is_new": False}
                    )
                    dialog._populate()
                    dialog.tree.selectAll()
                    with patch(
                        f"{_DIALOG_MODULE}.confirm_multi_delete",
                        return_value=[("Regular", "pay-1")],
                    ) as confirm:
                        dialog._on_delete()
                    confirm.assert_called_once_with(
                        dialog,
                        "Delete Pay Class",
                        [("Overtime", "pay-2"), ("Regular", "pay-1")],
                        set(),
                        used_by="employees",
                    )
                    if save_fn is not None:
                        save_fn.assert_called_once_with(
                            {"new": [], "updated": [], "deleted_uids": ["pay-1"]}
                        )
                    self.assertEqual([r["uid"] for r in dialog._items], listed)
                    self.assertEqual(dialog.tree.topLevelItemCount(), len(listed))
                    self.assertEqual(dialog.persisted_deleted_uids, deleted)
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
                dialog = self._payroll_class_dialog_with_save(save, used_uids_fn=used)
                try:
                    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
                    with (
                        patch(
                            f"{_DIALOG_MODULE}.confirm_multi_delete", return_value=None
                        ) as confirm,
                        patch(f"{_DIALOG_MODULE}.show_warning") as warning,
                    ):
                        dialog._on_delete()
                    if confirmed:
                        confirm.assert_called_once_with(
                            dialog,
                            "Delete Pay Class",
                            [("Regular", "pay-1")],
                            {"7"},
                            used_by="employees",
                        )
                        warning.assert_not_called()
                    else:
                        confirm.assert_not_called()
                        warning.assert_called_once_with(
                            dialog,
                            "Delete Pay Class",
                            "Failed to validate usage.",
                            error,
                        )
                    save.assert_not_called()
                    self.assertEqual(dialog.tree.topLevelItemCount(), 1)
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_queued_delete_removes_the_row_when_it_is_accepted(self):
        queue = Mock(return_value=True)
        dialog = self._payroll_class_dialog_with_save(
            lambda _changes: self.fail("sync save must not run"), save_async_fn=queue
        )
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                f"{_DIALOG_MODULE}.confirm_multi_delete",
                return_value=[("Regular", "pay-1")],
            ):
                dialog._on_delete()
            ((changes, completed), _options) = queue.call_args
            self.assertEqual(
                changes, {"new": [], "updated": [], "deleted_uids": ["pay-1"]}
            )
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            completed(True, {})
            self.assertEqual(dialog.tree.topLevelItemCount(), 0)
            self.assertEqual(dialog.persisted_deleted_uids, frozenset({"pay-1"}))
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            queue.assert_called_once()
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_selected_row_hidden_by_the_filter_is_not_deleted(self):
        dialog = self._payroll_class_dialog_with_save(Mock())
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            dialog.edit_find.setText("zzz")
            with patch(f"{_DIALOG_MODULE}.confirm_multi_delete") as confirm:
                dialog._on_delete()
            confirm.assert_not_called()
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_deleting_a_row_that_was_never_saved_does_not_save(self):
        for queue in (None, Mock()):
            with self.subTest(queue=queue):
                save = Mock()
                dialog = self._payroll_class_dialog_with_save(save, save_async_fn=queue)
                try:
                    dialog._on_new_with_name("Overtime")
                    with patch(
                        f"{_DIALOG_MODULE}.confirm_multi_delete",
                        return_value=[("Overtime", "new_0")],
                    ):
                        dialog._on_delete()
                    save.assert_not_called()
                    if queue is not None:
                        queue.assert_not_called()
                    self.assertEqual([r["uid"] for r in dialog._items], ["pay-1"])
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_ok_saves_the_first_row_of_an_empty_list_and_drops_a_blank_one(self):
        for name, calls, uids in (("Overtime", 1, ["9"]), ("  ", 0, [])):
            with self.subTest(name=name):
                save = Mock(return_value={"new_0": "9"})
                dialog = self._payroll_class_dialog_with_save(save)
                try:
                    dialog._items = []
                    dialog._populate()
                    dialog._on_new_with_name(name)
                    dialog.accept()
                    self.assertEqual(save.call_count, calls)
                    self.assertEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                    )
                    self.assertEqual(
                        [item.uid for item in dialog.get_result().items], uids
                    )
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_base_picker_accepts_and_saves_once_when_save_succeeds(self):
        calls = []
        dialog = self._payroll_class_dialog_with_save(
            lambda changes: calls.append(changes) or {}
        )
        try:
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertTrue(dialog._save_done)
            dialog.accept()
            self.assertEqual(len(calls), 1)
            self.assertEqual(
                [record["uid"] for record in calls[0]["updated"]], ["pay-1"]
            )
            self.assertEqual(calls[0]["new"], [])
            self.assertEqual(calls[0]["deleted_uids"], [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_base_picker_accepts_without_saving_when_nothing_changed(self):
        calls = []
        dialog = self._payroll_class_dialog_with_save(
            lambda changes: calls.append(changes) or False
        )
        try:
            dialog._items = []
            dialog.accept()
            self.assertEqual(calls, [])
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertTrue(dialog._save_done)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


class BaseListDialogCleanupTests(unittest.TestCase):
    def test_base_list_dialog_cleanup_releases_save_callback(self):
        dialog = BaseListDialog.__new__(BaseListDialog)
        retained = object()
        cleanup_calls = []
        dialog.icon_provider = retained
        dialog._save_fn = lambda: retained
        dialog._save_async_fn = lambda: retained
        dialog._on_cleanup = lambda: cleanup_calls.append("cleanup")
        BaseListDialog.cleanup(dialog)
        self.assertIsNone(dialog.icon_provider)
        self.assertIsNone(dialog._save_fn)
        self.assertIsNone(dialog._save_async_fn)
        self.assertEqual(cleanup_calls, ["cleanup"])

    def test_base_picker_cleanup_releases_callbacks_and_clears_records(self):
        _master_data_support__app()
        dialog = _master_data_support_MasterPayrollClassListDialog(
            _master_data_support_FakeIconProvider(),
            pay_classes=[PayClass(uid="pay-1", name="Regular")],
            sources=PayrollClassDialogSources(
                save_fn=lambda _changes: True,
                save_async_fn=lambda _changes, _completed: True,
                used_uids_fn=set,
            ),
            menu_mode=True,
        )
        try:
            dialog._persisted_deleted_uids.add("pay-9")
            self.assertEqual(len(dialog._items), 1)
            self.assertEqual(dialog.persisted_deleted_uids, frozenset({"pay-9"}))
            dialog.cleanup()
            self.assertIsNone(dialog.icon_provider)
            self.assertIsNone(dialog._save_fn)
            self.assertIsNone(dialog._save_async_fn)
            self.assertIsNone(dialog._used_uids_fn)
            self.assertEqual(dialog._items, [])
            self.assertEqual(dialog.persisted_deleted_uids, frozenset())
        finally:
            dialog.close()
            dialog.deleteLater()
