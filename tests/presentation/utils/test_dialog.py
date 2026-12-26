import os
import unittest
from unittest.mock import DEFAULT, Mock, patch

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.application.dtos.write_reload_result import WriteReloadResult
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.domain.entities.employee import PayClass
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterBidAreasDialog as _master_data_support_MasterBidAreasDialog,
    MasterPayrollClassListDialog as _master_data_support_MasterPayrollClassListDialog,
    _app as _master_data_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.presentation.dialogs.areas_dialog import BidAreasSaveCallbacks
from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassDialogSources,
)
from ost_visualizer.presentation.texts import (
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
    UTILS_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
)
from ost_visualizer.presentation.utils.dialog import (
    BaseListDialog,
    BasePickerDialog,
    authoritative_save_is_current,
    save_result_mapping,
    save_result_refresh_failed,
    save_result_succeeded,
)

_DIALOG_MODULE = "ost_visualizer.presentation.utils.dialog"
ACCEPTED = QtWidgets.QDialog.DialogCode.Accepted
REJECTED = QtWidgets.QDialog.DialogCode.Rejected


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


class BaseListDialogCloseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def test_the_window_x_saves_a_bid_area_name_still_being_typed(self):
        saves = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[
                BidArea(uid="1", bid_uid="9", parent_uid="", name="One", sequence=1)
            ],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: (
                    saves.append([area.name for area in changes.updated]) or {}
                )
            ),
        )
        self.addCleanup(delete, dialog)
        self.addCleanup(dialog.cleanup)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        item = dialog.tree.topLevelItem(0)
        dialog.tree.setCurrentItem(item)
        dialog.tree.editItem(item, 0)
        dialog.tree.findChild(QtWidgets.QLineEdit).setText("Two")
        dialog.close()
        self.assertEqual(saves, [["Two"]])
        self.assertFalse(dialog.isVisible())


class _Picker(BasePickerDialog):
    _window_title = "Records"
    save_is_current = True

    def __init__(self, *args, **kwargs):
        self.extra = []
        super().__init__(*args, **kwargs)

    def _update_extra_button_states(self, visible_selected):
        self.extra = [item.text(0) for item in visible_selected]

    def _set_extra_interactive(self, enabled):
        self.extra_interactive = enabled

    def _add_tree_item(self, record):
        item = QtWidgets.QTreeWidgetItem(self.tree, [record["name"]])
        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        item.setData(0, self._UID_ROLE, record["uid"])
        return item

    def _make_new_record(self, uid, name):
        return {"uid": uid, "name": name, "is_new": True}

    def _async_save_state_is_current(self, state, mapping):
        return self.save_is_current


class SaveResultTests(unittest.TestCase):
    def test_a_save_is_current_unless_a_changed_record_differs_from_the_submitted(self):
        previous = {"1": "old"}
        submitted = {"1": "mine"}
        for current, changed, expected in (
            ({"1": "mine"}, (), True),
            ({"1": "mine"}, ("1",), True),
            ({"1": "old"}, (), True),
            ({"1": "old"}, ("1",), False),
            ({"1": "theirs"}, (), False),
            ({}, (), False),
        ):
            with self.subTest(current=current, changed=changed):
                self.assertIs(
                    authoritative_save_is_current(
                        previous, current, submitted, {}, changed
                    ),
                    expected,
                )
        self.assertTrue(
            authoritative_save_is_current(
                {}, {"7": "mine"}, {"new_0": "mine"}, {"new_0": 7}
            )
        )
        self.assertFalse(
            authoritative_save_is_current(
                {}, {"7": "theirs"}, {"new_0": "mine"}, {"new_0": 7}, ("7",)
            )
        )

    def test_save_results_of_every_kind_are_read_alike(self):
        for result, succeeded, mapping in (
            (None, False, {}),
            (False, False, {}),
            (True, True, {}),
            ({}, True, {}),
            ({"new_0": "7"}, True, {"new_0": "7"}),
            (WriteReloadResult(write_success=False), False, {}),
            (
                WriteReloadResult(write_success=True, value={"new_0": "7"}),
                True,
                {"new_0": "7"},
            ),
            (WriteReloadResult(write_success=True, value="text"), True, {}),
        ):
            with self.subTest(result=result):
                self.assertIs(save_result_succeeded(result), succeeded)
                self.assertEqual(save_result_mapping(result), mapping)
        self.assertFalse(save_result_refresh_failed({"new_0": "7"}))
        for reloaded in (True, False):
            self.assertIs(
                save_result_refresh_failed(
                    WriteReloadResult(write_success=True, reload_success=reloaded)
                ),
                not reloaded,
            )


class PickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        self.jobs = []

    def _queue(self, changes, completed):
        self.jobs.append((changes, completed))
        return True

    def _dialog(self, **kwargs):
        kwargs.setdefault(
            "items",
            [
                {"uid": "1", "name": "Alpha", "is_new": False},
                {"uid": "2", "name": "Beta", "is_new": False},
            ],
        )
        dialog = _Picker(_master_data_support_FakeIconProvider(), **kwargs)
        self.addCleanup(self._dispose, dialog)
        return dialog

    @staticmethod
    def _dispose(dialog):
        if isValid(dialog):
            delete(dialog)

    @staticmethod
    def _names(dialog):
        return [
            dialog.tree.topLevelItem(index).text(0)
            for index in range(dialog.tree.topLevelItemCount())
        ]

    def _delete(self, dialog, *pairs):
        for index in range(dialog.tree.topLevelItemCount()):
            item = dialog.tree.topLevelItem(index)
            item.setSelected(item.text(0) in [name for name, _uid in pairs])
        with patch(f"{_DIALOG_MODULE}.confirm_multi_delete", return_value=list(pairs)):
            dialog._on_delete()

    def test_selected_record_is_preselected_and_returned(self):
        dialog = self._dialog(selected_uid="2")
        self.assertEqual(dialog.tree.currentItem().text(0), "Beta")
        self.assertTrue(dialog.btn_select.isEnabled())
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        dialog.btn_select.click()
        self.assertEqual(dialog.get_result(), {"selected_uid": "1"})
        self.assertEqual(dialog.result(), ACCEPTED)

    def test_buttons_follow_the_visible_selection(self):
        dialog = self._dialog()

        def states():
            return dialog.btn_select.isEnabled(), dialog.btn_delete.isEnabled()

        dialog.tree.clearSelection()
        self.assertEqual(states(), (False, False))
        dialog.tree.topLevelItem(0).setSelected(True)
        self.assertEqual(states(), (True, True))
        dialog.tree.topLevelItem(1).setSelected(True)
        self.assertEqual(states(), (False, True))
        dialog.edit_find.setText("ALPH")
        self.assertTrue(dialog.tree.topLevelItem(1).isHidden())
        self.assertFalse(dialog.tree.topLevelItem(0).isHidden())
        self.assertEqual(states(), (True, True))
        dialog.edit_find.setText("nothing")
        self.assertEqual(states(), (False, False))
        dialog.edit_find.setText("")
        self.assertFalse(dialog.tree.topLevelItem(1).isHidden())
        self.assertEqual(dialog.extra, ["Alpha", "Beta"])
        dialog.edit_find.setText("alpha")
        dialog.set_interactive(False)
        self.assertEqual((*states(), dialog.btn_new.isEnabled()), (False, False, False))
        self.assertFalse(dialog.extra_interactive)
        dialog.edit_find.setText("")
        dialog.tree.topLevelItem(1).setSelected(False)
        self.assertEqual(states(), (False, False))
        dialog.set_interactive(True)
        self.assertEqual((*states(), dialog.btn_new.isEnabled()), (True, True, True))
        self.assertTrue(dialog.extra_interactive)

    def test_a_refused_queued_delete_keeps_the_row(self):
        dialog = self._dialog(save_async_fn=self._queue)
        self._delete(dialog, ("Alpha", "1"))
        self.assertFalse(dialog.btn_new.isEnabled())
        self.jobs[0][1](False)
        self.assertEqual(self._names(dialog), ["Alpha", "Beta"])
        self.assertEqual(dialog.persisted_deleted_uids, frozenset())
        self.assertTrue(dialog.btn_new.isEnabled())

    def test_dialog_stays_open_until_the_queued_save_ends(self):
        dialog = self._dialog(save_async_fn=self._queue, selected_uid="1")
        finished = []
        dialog.finished.connect(finished.append)
        dialog._on_new_with_name("Gamma")
        dialog._on_new_with_name("  ")
        dialog.accept()
        changes, completed = self.jobs[0]
        self.assertEqual([r["name"] for r in changes["new"]], ["Gamma"])
        self.assertEqual([r["uid"] for r in changes["updated"]], ["1", "2"])
        self.assertEqual(changes["deleted_uids"], [])
        dialog.accept()
        dialog.reject()
        event = QtGui.QCloseEvent()
        dialog.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertEqual((len(self.jobs), finished), (1, []))
        dialog._selected_uid = "new_0"
        completed(True, {"new_0": 7})
        self.assertEqual(finished, [int(ACCEPTED.value)])
        self.assertEqual(
            [(r["uid"], r["is_new"]) for r in dialog._items],
            [("1", False), ("2", False), ("7", False)],
        )
        self.assertEqual(dialog.get_result(), {"selected_uid": "7"})

    def test_failed_or_refused_queued_save_keeps_the_dialog_usable(self):
        for name, start in (("failed", True), ("refused", False)):
            with self.subTest(outcome=name):

                def queue(_changes, completed, *, start=start):
                    if start:
                        completed(False)
                    return start

                dialog = self._dialog(save_async_fn=queue)
                finished = []
                dialog.finished.connect(finished.append)
                dialog.accept()
                self.assertEqual(finished, [])
                self.assertTrue(dialog.btn_new.isEnabled())
                dialog.reject()
                self.assertEqual(finished, [int(REJECTED.value)])

    def test_queue_that_raises_leaves_the_dialog_usable(self):
        dialog = self._dialog(save_async_fn=Mock(side_effect=RuntimeError("closed")))
        with self.assertRaisesRegex(RuntimeError, "closed"):
            dialog.done(ACCEPTED)
        self.assertTrue(dialog.btn_new.isEnabled())
        finished = []
        dialog.finished.connect(finished.append)
        dialog.reject()
        self.assertEqual(finished, [int(REJECTED.value)])

    def test_records_changed_by_others_while_saving_keep_the_dialog_open(self):
        dialog = self._dialog(save_async_fn=self._queue)
        finished = []
        dialog.finished.connect(finished.append)
        dialog.accept()
        dialog.save_is_current = False
        with patch(f"{_DIALOG_MODULE}.show_warning") as warning:
            self.jobs[0][1](True, {})
        warning.assert_called_once_with(
            dialog,
            "Records",
            UTILS_DIALOG_MESSAGE_THESE_RECORDS_CHANGED_WHILE_SAVING_REVIEW,
        )
        self.assertEqual(finished, [])

    def test_queued_save_that_ends_after_the_dialog_is_gone_does_nothing(self):
        for name, end in (("cleaned up", _Picker.cleanup), ("destroyed", delete)):
            with self.subTest(dialog=name):
                self.jobs.clear()
                dialog = self._dialog(save_async_fn=self._queue)
                dialog.accept()
                end(dialog)
                self.jobs[0][1](True, {"1": "9"})
                self.assertFalse(dialog._save_done)

    def test_empty_list_queues_only_a_named_first_record(self):
        for name, queued in ((" ", []), ("Gamma", ["Gamma"])):
            with self.subTest(name=name):
                self.jobs.clear()
                dialog = self._dialog(items=[], save_async_fn=self._queue)
                dialog._on_new_with_name(name)
                dialog.accept()
                self.assertEqual(
                    [r["name"] for changes, _done in self.jobs for r in changes["new"]],
                    queued,
                )
                if not queued:
                    self.assertEqual(dialog.result(), ACCEPTED)
                    self.assertEqual(dialog._items, [])

    def test_initial_name_adds_a_selected_new_record(self):
        dialog = self._dialog(initial_name="Gamma")
        self.assertEqual(self._names(dialog), ["Alpha", "Beta", "Gamma"])
        self.assertEqual(dialog.tree.currentItem().text(0), "Gamma")
        dialog._on_new_with_name("Delta")
        self.assertEqual([r["uid"] for r in dialog._items[2:]], ["new_0", "new_1"])

    def test_renamed_record_is_filtered_by_its_new_name(self):
        dialog = self._dialog()
        dialog.edit_find.setText("alpha")
        dialog.tree.topLevelItem(0).setText(0, "Omega")
        self.assertTrue(dialog.tree.topLevelItem(0).isHidden())

    def test_double_click_edits_only_while_the_dialog_is_interactive(self):
        dialog = self._dialog()
        self.assertEqual(
            dialog.tree.editTriggers(),
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers,
        )
        item = dialog.tree.topLevelItem(1)
        with patch.object(dialog.tree, "editItem") as edit:
            dialog.tree.itemDoubleClicked.emit(item, 0)
            edit.assert_called_once_with(item, 0)
            edit.reset_mock()
            dialog.tree.itemDoubleClicked.emit(item, 1)
            dialog.set_interactive(False)
            dialog.tree.itemDoubleClicked.emit(item, 0)
            edit.assert_not_called()

    def test_accept_without_selection_and_without_cancel_button(self):
        dialog = self._dialog(
            accept_requires_selection=False,
            show_cancel_button=False,
            accept_button_text="OK",
        )
        dialog.tree.clearSelection()
        self.assertIsNone(dialog.btn_cancel)
        self.assertEqual(dialog.btn_select.text(), "OK")
        self.assertTrue(dialog.btn_select.isEnabled())
        dialog.btn_select.click()
        self.assertEqual(dialog.result(), ACCEPTED)

    def test_window_is_modal_titled_and_iconed(self):
        icons = Mock()
        dialog = _Picker(icons)
        self.addCleanup(self._dispose, dialog)
        self.assertEqual(dialog.windowTitle(), "Records")
        self.assertTrue(dialog.isModal())
        icons.set_window_icon.assert_called_once_with(dialog)

    def test_select_is_the_default_button_and_cancel_rejects(self):
        dialog = self._dialog()
        self.assertTrue(dialog.btn_select.isDefault())
        self.assertFalse(dialog.btn_select.isEnabled())
        self.assertFalse(dialog.btn_delete.isEnabled())
        finished = []
        dialog.finished.connect(finished.append)
        dialog.btn_cancel.click()
        self.assertEqual(finished, [int(REJECTED.value)])

    def test_idle_dialog_accepts_the_close_event(self):
        event = QtGui.QCloseEvent()
        event.ignore()
        self._dialog().closeEvent(event)
        self.assertTrue(event.isAccepted())

    def test_select_with_two_rows_keeps_the_former_selection(self):
        dialog = self._dialog(selected_uid="2")
        dialog.tree.clearSelection()
        dialog.tree.topLevelItem(0).setSelected(True)
        dialog.tree.topLevelItem(1).setSelected(True)
        dialog._on_select()
        self.assertEqual(dialog.get_result(), {"selected_uid": "2"})

    def test_ok_without_required_selection_keeps_the_former_selection(self):
        dialog = self._dialog(selected_uid="2", accept_requires_selection=False)
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        dialog.btn_select.click()
        self.assertEqual(dialog.get_result(), {"selected_uid": "2"})

    def test_queued_save_keeps_an_existing_record_whose_name_was_cleared(self):
        dialog = self._dialog(save_async_fn=self._queue)
        dialog._items[0]["name"] = " "
        dialog._pre_save = Mock()
        dialog.accept()
        dialog._pre_save.assert_called_once_with()
        changes, completed = self.jobs[0]
        self.assertEqual([r["uid"] for r in changes["updated"]], ["1", "2"])
        completed(True)
        self.assertEqual([r["uid"] for r in dialog._items], ["1", "2"])
        self.assertEqual(dialog.result(), ACCEPTED)

    def _assert_blocked(self, dialog):
        self.assertEqual(
            (
                dialog.btn_new.isEnabled(),
                dialog.btn_select.isEnabled(),
                dialog.btn_delete.isEnabled(),
                dialog.extra_interactive,
            ),
            (False, False, False, False),
        )
        with patch.object(dialog.tree, "editItem") as edit:
            dialog.tree.itemDoubleClicked.emit(dialog.tree.topLevelItem(0), 0)
        edit.assert_not_called()

    def test_a_save_that_ends_while_on_screen_takeoff_runs_leaves_the_dialog_blocked(
        self,
    ):
        for name, started, error in (
            ("failed", True, None),
            ("refused", False, None),
            ("raised", None, RuntimeError("closed")),
        ):
            with self.subTest(outcome=name):
                queue = Mock(return_value=started)
                dialog = self._dialog(save_async_fn=queue, selected_uid="1")

                def start(_changes, _completed, *, dialog=dialog, error=error):
                    dialog.set_interactive(False)
                    if error is not None:
                        raise error
                    return DEFAULT

                queue.side_effect = start
                if error is not None:
                    with self.assertRaisesRegex(RuntimeError, "closed"):
                        dialog.done(ACCEPTED)
                else:
                    dialog.accept()
                if started:
                    queue.call_args.args[1](False)
                self._assert_blocked(dialog)
                dialog.set_interactive(True)
                self.assertTrue(dialog.btn_new.isEnabled())
                self.assertTrue(dialog.btn_select.isEnabled())

    def test_a_queued_delete_saved_while_on_screen_takeoff_runs_keeps_the_block(self):
        dialog = self._dialog(save_async_fn=self._queue)
        self._delete(dialog, ("Alpha", "1"))
        dialog.set_interactive(False)
        self.jobs[0][1](True, {})
        self.assertEqual(self._names(dialog), ["Beta"])
        self._assert_blocked(dialog)

    def test_ok_saved_while_on_screen_takeoff_runs_still_closes_the_dialog(self):
        dialog = self._dialog(save_async_fn=self._queue)
        dialog.accept()
        dialog.set_interactive(False)
        self.jobs[0][1](True, {})
        self.assertEqual(dialog.result(), ACCEPTED)

    def test_the_end_of_on_screen_takeoff_does_not_unblock_a_running_save(self):
        dialog = self._dialog(save_async_fn=self._queue, selected_uid="1")
        dialog.accept()
        dialog.set_interactive(False)
        dialog.set_interactive(True)
        self._assert_blocked(dialog)
        self.jobs[0][1](False)
        self.assertTrue(dialog.btn_new.isEnabled())
        self.assertTrue(dialog.btn_select.isEnabled())

    def test_cancel_does_not_save(self):
        save = Mock()
        dialog = self._dialog(save_fn=save)
        dialog._on_new_with_name("Gamma")
        dialog.btn_cancel.click()
        save.assert_not_called()
        self.assertEqual(dialog.result(), REJECTED)

    def test_direct_save_sends_each_record_once_and_drops_only_blank_new_ones(self):
        save = Mock(return_value={"new_0": "7"})
        dialog = self._dialog(save_fn=save)
        dialog._pre_save = Mock()
        dialog._items[0]["name"] = " "
        dialog._on_new_with_name("Gamma")
        dialog._on_new_with_name(" ")
        dialog.accept()
        dialog._pre_save.assert_called_once_with()
        ((changes,), _options) = save.call_args
        self.assertEqual([r["name"] for r in changes["new"]], ["Gamma"])
        self.assertEqual([r["uid"] for r in changes["updated"]], ["1", "2"])
        self.assertEqual([r["uid"] for r in dialog._items], ["1", "2", "7"])

    def test_new_and_delete_buttons_work_on_the_row(self):
        dialog = self._dialog()
        for widget in (
            dialog.edit_find,
            dialog.tree,
            dialog.btn_select,
            dialog.btn_cancel,
            dialog.btn_new,
            dialog.btn_delete,
        ):
            self.assertTrue(dialog.isAncestorOf(widget))
        with patch.object(dialog.tree, "editItem") as edit:
            dialog.btn_new.click()
        item = dialog.tree.topLevelItem(2)
        edit.assert_called_once_with(item, 0)
        self.assertEqual(item.text(0), "")
        dialog.edit_find.setText("gam")
        item.setText(0, "Gamma")
        self.assertFalse(item.isHidden())
        item.setText(0, "Omega")
        self.assertTrue(item.isHidden())
        dialog.edit_find.setText("")
        dialog.tree.setCurrentItem(item)
        with patch(
            f"{_DIALOG_MODULE}.confirm_multi_delete", return_value=[("Omega", "new_0")]
        ):
            dialog.btn_delete.click()
        self.assertEqual(self._names(dialog), ["Alpha", "Beta"])
