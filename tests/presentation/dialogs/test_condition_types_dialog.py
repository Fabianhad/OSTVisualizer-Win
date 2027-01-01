import itertools
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete

from ost_visualizer.application.services.project_write_service import (
    WriteReloadResult,
)
from ost_visualizer.domain.entities.cdn_type import CdnType
from ost_visualizer.presentation.dialogs.condition_types_dialog import (
    ConditionTypesDialog,
    ConditionTypesDialogCallbacks,
)
from ost_visualizer.presentation.texts import (
    CONDITION_TYPES_DIALOG_HEADER_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_MESSAGE_CONDITION_TYPE_ALREADY_EXISTS,
    CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_RENAME_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
    CONDITION_TYPES_DIALOG_TITLE_DELETE_CONDITION_TYPE,
    CONDITION_TYPES_DIALOG_TITLE_DUPLICATE_CONDITION_TYPE,
)
from ost_visualizer.shared.texts import (
    PROJECT_WRITE_SERVICE_MESSAGE_FAILED_TO_VALIDATE_CONDITION_TYPE_DELETION,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)
from tests.helpers.raised import Raised
from tests.helpers.workspace_state import make_workspace_state_model
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterConditionTypesDialog as _master_data_support_MasterConditionTypesDialog,
    _app as _master_data_support__app,
)

_MODULE = "ost_visualizer.presentation.dialogs.condition_types_dialog"


def _write_unavailable() -> RuntimeError:
    return RuntimeError("write unavailable")


class ConditionTypeDialogEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        warning = patch(
            "ost_visualizer.presentation.dialogs.condition_types_dialog.show_warning"
        )
        unexpected = warning.start()
        self.addCleanup(warning.stop)
        self.addCleanup(unexpected.assert_not_called)

    def tearDown(self):
        self.app.processEvents()

    def _condition_types_dialog(self, *, menu_mode=False):
        return _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: {},
                reload_fn=lambda: [CdnType(uid="type-1", name="Concrete")],
            ),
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

    def test_condition_types_picker_keeps_select_and_cancel_buttons(self):
        dialog = self._condition_types_dialog()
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
            self.assertEqual(dialog.selected_uid(), "type-1")
            self.assertEqual(dialog.selected_name(), "Concrete")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_types_menu_mode_shows_ok_only_above_edit_buttons(self):
        dialog = self._condition_types_dialog(menu_mode=True)
        try:
            self.assertEqual(dialog.btn_select.text(), "OK")
            self.assertIsNone(dialog.btn_cancel)
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertEqual(dialog.btn_new.text(), "New")
            self.assertEqual(dialog.btn_delete.text(), "Delete")
            self.assertEqual(self._button_column(dialog), ["OK", "New", "Delete"])
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.selected_uid(), "")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_delete_preserves_surviving_selection_after_reordered_reload(
        self,
    ):
        for asynchronous in (False, True):
            with self.subTest(asynchronous=asynchronous):
                persisted = [
                    CdnType(uid=str(i), name=f"Match {i:02}") for i in range(60)
                ]
                saved_deletions = []

                def save(
                    changes, *, persisted=persisted, saved_deletions=saved_deletions
                ):
                    saved_deletions.append(list(changes["deleted_uids"]))
                    persisted[:] = [
                        item
                        for item in persisted
                        if item.uid not in changes["deleted_uids"]
                    ]
                    persisted.insert(0, CdnType(uid="new", name="Match 00 added"))
                    return {}

                def queue(changes, completed):
                    completed(True, save(changes))
                    return True

                dialog = _master_data_support_MasterConditionTypesDialog(
                    _master_data_support_FakeIconProvider(),
                    condition_types=persisted,
                    callbacks=ConditionTypesDialogCallbacks(
                        save_fn=save,
                        save_async_fn=queue if asynchronous else None,
                        reload_fn=lambda *, persisted=persisted: list(persisted),
                    ),
                )
                try:
                    dialog.show()
                    self.app.processEvents()
                    dialog.edit_find.setText("Match")
                    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(30))
                    dialog.tree.topLevelItem(31).setSelected(True)
                    dialog.tree.topLevelItem(32).setSelected(True)
                    dialog.tree.verticalScrollBar().setValue(20)
                    scroll = dialog.tree.verticalScrollBar().value()
                    with patch(
                        "ost_visualizer.presentation.dialogs.condition_types_dialog.confirm_multi_delete",
                        return_value=[("Match 31", "31")],
                    ) as confirm:
                        dialog.btn_delete.click()
                    self.app.processEvents()
                    self.assertEqual(
                        sorted(confirm.call_args.args[2]),
                        [("Match 30", "30"), ("Match 31", "31"), ("Match 32", "32")],
                    )
                    self.assertEqual(saved_deletions, [["31"]])
                    self.assertEqual(dialog.tree.topLevelItemCount(), 60)
                    uids = {
                        dialog.tree.topLevelItem(row).data(0, dialog._UID_ROLE)
                        for row in range(dialog.tree.topLevelItemCount())
                    }
                    self.assertNotIn("31", uids)
                    self.assertIn("new", uids)
                    self.assertEqual(
                        {
                            item.data(0, dialog._UID_ROLE)
                            for item in dialog.tree.selectedItems()
                        },
                        {"30", "32"},
                    )
                    self.assertEqual(
                        dialog.tree.currentItem().data(0, dialog._UID_ROLE), "30"
                    )
                    self.assertEqual(dialog.tree.verticalScrollBar().value(), scroll)
                    self.assertEqual(dialog.edit_find.text(), "Match")
                    self.assertTrue(dialog.btn_delete.isEnabled())
                    self.assertFalse(dialog.btn_select.isEnabled())
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_rename_of_a_type_that_no_longer_exists_says_so_and_restores_the_name(
        self,
    ):
        module = "ost_visualizer.presentation.dialogs.condition_types_dialog"
        missing = (
            'Nothing was saved because "New" no longer exists. Delete it from the list '
            "and save again."
        )
        for text, message in (
            (missing, missing),
            (
                "driver text",
                CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_RENAME_CONDITION_TYPE,
            ),
        ):
            with self.subTest(message=message):
                error = RuntimeError(text)
                dialog = _master_data_support_MasterConditionTypesDialog(
                    _master_data_support_FakeIconProvider(),
                    condition_types=[CdnType(uid="a", name="Alpha")],
                    callbacks=ConditionTypesDialogCallbacks(
                        save_fn=Mock(side_effect=error)
                    ),
                )
                try:
                    item = dialog.tree.topLevelItem(0)
                    with patch(f"{module}.show_warning") as warning:
                        dialog._save_renamed_item(item, "a", "Alpha", "New")
                    warning.assert_called_once_with(
                        dialog,
                        CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                        message,
                        error,
                    )
                    self.assertEqual(item.text(0), "Alpha")
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def _direct_dialog(self, save_fn, **callbacks):
        stored = [CdnType(uid="type-1", name="Concrete")]
        return _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=stored,
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=save_fn,
                reload_fn=callbacks.pop("reload_fn", lambda: stored),
                **callbacks,
            ),
            menu_mode=True,
        )

    @staticmethod
    def _type_new_name(dialog, name):
        dialog._on_new()
        item = dialog._pending_new_item
        dialog._set_item_text(item, name)
        dialog._on_item_changed(item, 0)
        return item

    def test_a_direct_create_saves_the_name_and_selects_the_created_row(self):
        saved = Mock(return_value={"new_condition_type": "type-9"})
        dialog = self._direct_dialog(
            saved,
            reload_fn=lambda: [
                CdnType(uid="type-1", name="Concrete"),
                CdnType(uid="type-8", name="Asphalt"),
                CdnType(uid="type-9", name="Asphalt"),
            ],
        )
        try:
            self._type_new_name(dialog, " Asphalt ")
            saved.assert_called_once_with(
                {
                    "new": [{"uid": "new_condition_type", "name": "Asphalt"}],
                    "updated": [],
                    "deleted_uids": [],
                }
            )
            self.assertIsNone(dialog._pending_new_item)
            self.assertEqual(dialog.tree.topLevelItemCount(), 3)
            self.assertEqual(
                dialog.tree.currentItem().data(0, dialog._UID_ROLE), "type-9"
            )
            self.assertIs(dialog.create_condition_type("Asphalt"), True)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_failed_direct_create_shows_the_reason_and_keeps_the_typed_row(self):
        missing = (
            'Nothing was saved because "Concrete" no longer exists. Delete it from the '
            "list and save again."
        )
        fallback = CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE
        for outcome, message in (
            (RuntimeError(missing), missing),
            (RuntimeError("driver text"), fallback),
            (None, fallback),
            ({}, fallback),
        ):
            with self.subTest(outcome=outcome):
                raised = [outcome] if isinstance(outcome, Exception) else []
                dialog = self._direct_dialog(
                    Mock(side_effect=raised or None, return_value=outcome)
                )
                shown = (
                    dialog,
                    CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                    message,
                    *raised,
                )
                try:
                    with patch(f"{_MODULE}.show_warning") as warning:
                        item = self._type_new_name(dialog, "Asphalt")
                    warning.assert_called_once_with(*shown)
                    self.assertIs(dialog._pending_new_item, item)
                    self.assertEqual(item.text(0), "Asphalt")
                    self.assertEqual(dialog.tree.topLevelItemCount(), 2)
                    dialog._save_fn.side_effect = raised or None
                    with patch(f"{_MODULE}.show_warning") as warning:
                        self.assertIs(dialog.create_condition_type("Asphalt"), False)
                    warning.assert_called_once_with(*shown)
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_raised_delete_error_shows_the_reason_and_keeps_the_row(self):
        missing = (
            'Nothing was saved because "Concrete" no longer exists. Delete it from the '
            "list and save again."
        )
        for text, message in (
            (missing, missing),
            (
                "driver text",
                CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE,
            ),
        ):
            with self.subTest(message=message):
                error = RuntimeError(text)
                dialog = self._direct_dialog(
                    lambda _changes: self.fail("the delete callback must be used"),
                    delete_fn=Mock(side_effect=error),
                )
                try:
                    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
                    with (
                        patch(
                            f"{_MODULE}.confirm_multi_delete",
                            return_value=[("Concrete", "type-1")],
                        ) as confirm,
                        patch(f"{_MODULE}.show_warning") as warning,
                    ):
                        dialog._on_delete()
                    confirm.assert_called_once_with(
                        dialog,
                        CONDITION_TYPES_DIALOG_TITLE_DELETE_CONDITION_TYPE,
                        [("Concrete", "type-1")],
                        set(),
                        used_by="conditions",
                    )
                    warning.assert_called_once_with(
                        dialog,
                        CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                        message,
                        error,
                    )
                    self.assertEqual(dialog.tree.topLevelItemCount(), 1)
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_queued_rename_waits_for_the_answer(self):
        for accepted, shown in ((False, "Concrete"), (True, "Bitumen")):
            with self.subTest(accepted=accepted):
                queue = Mock(return_value=True)
                dialog = self._direct_dialog(
                    lambda _changes: self.fail("sync save must not run"),
                    save_async_fn=queue,
                    reload_fn=lambda: [
                        CdnType(uid="type-0", name="Asphalt"),
                        CdnType(uid="type-1", name="Bitumen"),
                    ],
                )
                try:
                    item = dialog.tree.topLevelItem(0)
                    dialog.tree.setCurrentItem(None)
                    dialog._set_item_text(item, "Bitumen")
                    dialog._on_item_changed(item, 0)
                    ((changes, completed), _options) = queue.call_args
                    self.assertEqual(
                        changes,
                        {
                            "new": [],
                            "updated": [{"uid": "type-1", "name": "Bitumen"}],
                            "deleted_uids": [],
                        },
                    )
                    completed(accepted, {})
                    if accepted:
                        item = dialog.tree.currentItem()
                        self.assertEqual(dialog.tree.topLevelItemCount(), 2)
                    self.assertEqual(item.data(0, dialog._UID_ROLE), "type-1")
                    self.assertEqual(item.text(0), shown)
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_an_accepted_rename_reloads_the_list_and_selects_the_row(self):
        dialog = self._direct_dialog(
            Mock(return_value={}),
            reload_fn=lambda: [
                CdnType(uid="type-0", name="Asphalt"),
                CdnType(uid="type-1", name="Bitumen"),
            ],
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog._set_item_text(item, "Bitumen")
            dialog._on_item_changed(item, 0)
            dialog._save_fn.assert_called_once_with(
                {
                    "new": [],
                    "updated": [{"uid": "type-1", "name": "Bitumen"}],
                    "deleted_uids": [],
                }
            )
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
            self.assertEqual(
                dialog.tree.currentItem().data(0, dialog._UID_ROLE), "type-1"
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_delete_last_filter_match_does_not_select_hidden_row(self):
        for asynchronous in (False, True):
            for success in (False, True):
                with self.subTest(asynchronous=asynchronous, success=success):
                    persisted = [
                        CdnType(uid="a", name="Alpha"),
                        CdnType(uid="b", name="Match"),
                        CdnType(uid="c", name="Zulu"),
                    ]

                    def save(changes, *, persisted=persisted, success=success):
                        if not success:
                            return False
                        persisted[:] = [
                            item
                            for item in persisted
                            if item.uid not in changes["deleted_uids"]
                        ]
                        return {}

                    def queue(changes, completed):
                        result = save(changes)
                        completed(result is not False, result)
                        return True

                    dialog = _master_data_support_MasterConditionTypesDialog(
                        _master_data_support_FakeIconProvider(),
                        condition_types=persisted,
                        current_uid="b",
                        callbacks=ConditionTypesDialogCallbacks(
                            save_fn=save,
                            save_async_fn=queue if asynchronous else None,
                            reload_fn=lambda *, persisted=persisted: list(persisted),
                        ),
                    )
                    try:
                        dialog.edit_find.setText("Match")
                        with (
                            patch(
                                "ost_visualizer.presentation.dialogs.condition_types_dialog.confirm_multi_delete",
                                return_value=[("Match", "b")],
                            ),
                            patch(
                                "ost_visualizer.presentation.dialogs.condition_types_dialog.show_warning"
                            ) as warning,
                        ):
                            dialog.btn_delete.click()
                        self.assertEqual(dialog.edit_find.text(), "Match")
                        if not success and not asynchronous:
                            warning.assert_called_once_with(
                                dialog,
                                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                                CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE,
                            )
                        else:
                            warning.assert_not_called()
                        self.assertEqual(
                            [item.uid for item in persisted],
                            ["a", "c"] if success else ["a", "b", "c"],
                        )
                        if success:
                            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
                            self.assertIsNone(dialog.tree.currentItem())
                            self.assertEqual(dialog.tree.selectedItems(), [])
                            self.assertFalse(dialog.btn_select.isEnabled())
                            self.assertFalse(dialog.btn_delete.isEnabled())
                            dialog.edit_find.clear()
                            self.assertIsNone(dialog.tree.currentItem())
                        else:
                            self.assertEqual(
                                dialog.tree.currentItem().data(0, dialog._UID_ROLE), "b"
                            )
                            self.assertTrue(dialog.btn_delete.isEnabled())
                    finally:
                        dialog.close()
                        dialog.cleanup()
                        dialog.deleteLater()

    def test_condition_type_picker_uses_uid_for_duplicate_name_selection(self):
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[
                CdnType(uid="type-1", name="Concrete"),
                CdnType(uid="type-2", name="Concrete"),
            ],
            current_name="Concrete",
            current_uid="type-2",
        )
        try:
            self.assertEqual(
                dialog.tree.currentItem().data(0, dialog._UID_ROLE), "type-2"
            )
            dialog._on_select()
            self.assertEqual(dialog.selected_uid(), "type-2")
            self.assertEqual(dialog.selected_name(), "Concrete")
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_condition_type_rename_rolls_back_when_save_fails(self):
        def raising_save(_changes):
            raise _write_unavailable()

        for label, save_fn in (
            ("returns_false", lambda _changes: False),
            ("raises", raising_save),
        ):
            with self.subTest(save=label):
                reload_calls = []
                dialog = _master_data_support_MasterConditionTypesDialog(
                    _master_data_support_FakeIconProvider(),
                    condition_types=[CdnType(uid="type-1", name="Concrete")],
                    callbacks=ConditionTypesDialogCallbacks(
                        save_fn=save_fn,
                        reload_fn=lambda *, reload_calls=reload_calls: (
                            reload_calls.append("reload") or []
                        ),
                    ),
                    menu_mode=True,
                )
                try:
                    item = dialog.tree.topLevelItem(0)
                    dialog._set_item_text(item, "Asphalt")
                    with patch(
                        "ost_visualizer.presentation.dialogs."
                        "condition_types_dialog.show_warning"
                    ) as warning:
                        dialog._on_item_changed(item, 0)
                    warning.assert_called_once_with(
                        dialog,
                        CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                        CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_RENAME_CONDITION_TYPE,
                        *(
                            (Raised("RuntimeError", "write unavailable"),)
                            if label == "raises"
                            else ()
                        ),
                    )
                    self.assertEqual(item.text(0), "Concrete")
                    self.assertEqual(reload_calls, [])
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_an_unexpected_submit_error_shows_the_save_sentence_not_the_raw_text(self):
        failure = KeyError("ConditionTypes.UID")

        def async_save(_changes, _completed):
            raise failure

        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: self.fail("sync save must not run"),
                save_async_fn=async_save,
                reload_fn=list,
            ),
            menu_mode=True,
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Concrete")
            dialog.tree.blockSignals(False)
            with patch(
                "ost_visualizer.presentation.dialogs.condition_types_dialog."
                "show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
            warning.assert_called_once()
            self.assertEqual(
                warning.call_args.args[2:],
                (
                    (
                        "An unexpected error stopped the save. Please try again; if the problem "
                        "continues, contact support."
                    ),
                    failure,
                ),
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_async_create_rejection_removes_provisional_row(self):
        async_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: self.fail("sync save must not run"),
                save_async_fn=lambda changes, _completed: (
                    async_calls.append(changes) or False
                ),
                reload_fn=list,
            ),
            menu_mode=True,
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Concrete")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 0)
            self.assertEqual(len(async_calls), 1)
            self.assertEqual(
                async_calls[0],
                {
                    "new": [{"uid": "new_condition_type", "name": "Concrete"}],
                    "updated": [],
                    "deleted_uids": [],
                },
            )
            self.assertEqual(dialog.tree.topLevelItemCount(), 0)
            self.assertIsNone(dialog._pending_new_item)
            self.assertTrue(dialog._is_interactive)
            self.assertTrue(dialog.btn_new.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_async_create_success_reloads_and_selects_created_uid(self):
        async_calls = []
        persisted = []

        def queue(changes, completed):
            async_calls.append(changes)
            persisted.append(CdnType(uid="type-9", name="Concrete"))
            completed(True, {"new_condition_type": "type-9"})
            return True

        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: self.fail("sync save must not run"),
                save_async_fn=queue,
                reload_fn=lambda: list(persisted),
            ),
            menu_mode=True,
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Concrete")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 0)
            self.assertEqual(len(async_calls), 1)
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            created = dialog.tree.topLevelItem(0)
            self.assertEqual(created.data(0, dialog._UID_ROLE), "type-9")
            self.assertIs(dialog.tree.currentItem(), created)
            self.assertIsNone(dialog._pending_new_item)
            self.assertTrue(dialog._is_interactive)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_delete_keeps_row_when_save_fails(self):
        reload_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: False,
                reload_fn=lambda: reload_calls.append("reload") or [],
            ),
            menu_mode=True,
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.setCurrentItem(item)
            with (
                patch(
                    "ost_visualizer.presentation.dialogs."
                    "condition_types_dialog.confirm_multi_delete",
                    return_value=[("Concrete", "type-1")],
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.condition_types_dialog.show_warning"
                ) as warning,
            ):
                dialog._on_delete()
            warning.assert_called_once_with(
                dialog,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                CONDITION_TYPES_DIALOG_MESSAGE_FAILED_TO_DELETE_CONDITION_TYPE,
            )
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(dialog.tree.topLevelItem(0).text(0), "Concrete")
            self.assertEqual(reload_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_delete_uses_shared_validation_for_blocked_uids(self):
        validate_calls = []
        delete_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: False,
                blocked_delete_uids_fn=lambda uids: (
                    validate_calls.append(list(uids)) or set()
                ),
                delete_fn=lambda uids: (
                    delete_calls.append(list(uids)) or WriteReloadResult({}, True, True)
                ),
                reload_fn=list,
            ),
            menu_mode=True,
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.setCurrentItem(item)
            with patch(
                "ost_visualizer.presentation.dialogs."
                "condition_types_dialog.confirm_multi_delete",
                return_value=[("Concrete", "type-1")],
            ) as confirm_delete:
                dialog._on_delete()
            self.assertEqual(validate_calls, [["type-1"]])
            self.assertEqual(delete_calls, [["type-1"]])
            self.assertEqual(confirm_delete.call_args.args[3], set())
            self.assertEqual(dialog.tree.topLevelItemCount(), 0)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_delete_passes_blocked_uids_and_skips_declined_delete(self):
        delete_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: self.fail("delete_fn owns deletion"),
                blocked_delete_uids_fn=lambda _uids: {"type-1"},
                delete_fn=lambda uids: delete_calls.append(list(uids)) or True,
                reload_fn=list,
            ),
            menu_mode=True,
        )
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                "ost_visualizer.presentation.dialogs."
                "condition_types_dialog.confirm_multi_delete",
                return_value=None,
            ) as confirm_delete:
                dialog._on_delete()
            confirm_delete.assert_called_once_with(
                dialog,
                CONDITION_TYPES_DIALOG_TITLE_DELETE_CONDITION_TYPE,
                [("Concrete", "type-1")],
                {"type-1"},
                used_by="conditions",
            )
            self.assertEqual(delete_calls, [])
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_interactivity_revocation_blocks_inline_writes(self):
        save_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}, reload_fn=list
            ),
            menu_mode=True,
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.set_interactive(False)
            self.assertFalse(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            self.assertEqual(
                dialog.tree.editTriggers(),
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers,
            )
            dialog._set_item_text(item, "Asphalt")
            dialog._on_item_changed(item, 0)
            self.assertEqual(item.text(0), "Concrete")
            self.assertEqual(save_calls, [])
            dialog.tree.setCurrentItem(item)
            dialog._on_new()
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertIsNone(dialog._pending_new_item)
            self.assertFalse(dialog.btn_new.isEnabled())
            self.assertFalse(dialog.btn_delete.isEnabled())
            with patch(
                "ost_visualizer.presentation.dialogs."
                "condition_types_dialog.confirm_multi_delete"
            ) as confirm_delete:
                dialog._on_delete()
            confirm_delete.assert_not_called()
            self.assertEqual(save_calls, [])
            dialog.set_interactive(True)
            self.assertTrue(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            self.assertTrue(dialog.btn_new.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_delete_validation_failure_is_contained(self):
        delete_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda _changes: {},
                blocked_delete_uids_fn=lambda _uids: (_ for _ in ()).throw(
                    RuntimeError("validation unavailable")
                ),
                delete_fn=lambda uids: delete_calls.append(list(uids)),
                reload_fn=list,
            ),
            menu_mode=True,
        )
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with (
                patch(
                    "ost_visualizer.presentation.dialogs."
                    "condition_types_dialog.confirm_multi_delete"
                ) as confirm_delete,
                patch(
                    "ost_visualizer.presentation.dialogs.condition_types_dialog."
                    "show_warning"
                ) as warning,
            ):
                dialog._on_delete()
            confirm_delete.assert_not_called()
            warning.assert_called_once_with(
                dialog,
                CONDITION_TYPES_DIALOG_TITLE_CONDITION_TYPES,
                PROJECT_WRITE_SERVICE_MESSAGE_FAILED_TO_VALIDATE_CONDITION_TYPE_DELETION,
                Raised("RuntimeError", "validation unavailable"),
            )
            self.assertEqual(delete_calls, [])
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_stale_selected_item_does_not_crash_button_update(self):
        save_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}, reload_fn=list
            ),
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.setCurrentItem(item)
            dialog._items = []
            dialog._update_button_states()
            item.setText(0, "Asphalt")
            dialog._on_item_changed(item, 0)
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertFalse(dialog.btn_delete.isEnabled())
            self.assertEqual(save_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_rename_to_blank_restores_the_name_without_saving(self):
        save_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}, reload_fn=list
            ),
            menu_mode=True,
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog._set_item_text(item, "   ")
            dialog._on_item_changed(item, 0)
            self.assertEqual(item.text(0), "Concrete")
            self.assertEqual(save_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_rename_to_duplicate_warns_and_restores_the_name(self):
        save_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[
                CdnType(uid="type-1", name="Concrete"),
                CdnType(uid="type-2", name="Asphalt"),
            ],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}, reload_fn=list
            ),
            menu_mode=True,
        )
        try:
            item = next(
                dialog.tree.topLevelItem(index)
                for index in range(dialog.tree.topLevelItemCount())
                if dialog.tree.topLevelItem(index).text(0) == "Concrete"
            )
            dialog._set_item_text(item, " Asphalt ")
            with patch(
                "ost_visualizer.presentation.dialogs."
                "condition_types_dialog.show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
            warning.assert_called_once_with(
                dialog,
                CONDITION_TYPES_DIALOG_TITLE_DUPLICATE_CONDITION_TYPE,
                CONDITION_TYPES_DIALOG_MESSAGE_CONDITION_TYPE_ALREADY_EXISTS.format(
                    name="Asphalt"
                ),
                validation=True,
            )
            self.assertEqual(item.text(0), "Concrete")
            self.assertEqual(save_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_condition_type_pending_row_edited_while_locked_is_removed(self):
        save_calls = []
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=[CdnType(uid="type-1", name="Concrete")],
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}, reload_fn=list
            ),
            menu_mode=True,
        )
        try:
            dialog._on_new()
            item = dialog._pending_new_item
            self.assertIsNotNone(item)
            dialog._is_interactive = False
            dialog._set_item_text(item, "Asphalt")
            dialog._on_item_changed(item, 0)
            self.assertIsNone(dialog._pending_new_item)
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(save_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


class ConditionTypeListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        patcher = patch(f"{_MODULE}.show_warning")
        self.warning = patcher.start()
        self.addCleanup(patcher.stop)
        self.rows = [
            CdnType(uid="type-1", name="Wood"),
            CdnType(uid="type-2", name="asphalt"),
            CdnType(uid="type-3", name="Concrete"),
        ]
        self.calls = []
        self.answers = []

    def _change(self, changes):
        gone = set(changes["deleted_uids"])
        self.rows = [row for row in self.rows if row.uid not in gone]
        names = {row["uid"]: row["name"] for row in changes["updated"]}
        self.rows = [
            CdnType(uid=row.uid, name=names.get(row.uid, row.name)) for row in self.rows
        ]
        self.rows += [CdnType(uid="type-9", name=row["name"]) for row in changes["new"]]
        return {row["uid"]: "type-9" for row in changes["new"]}

    def _save(self, changes):
        self.calls.append(changes)
        return self._change(changes)

    def _save_async(self, changes, completed):
        self.calls.append(changes)

        def answer(accepted):
            completed(accepted, self._change(changes) if accepted else None)

        self.answers.append(answer)
        return True

    def _dialog(self, *, queued=False, **options):
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=list(self.rows),
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=self._save,
                save_async_fn=self._save_async if queued else None,
                reload_fn=lambda: list(self.rows),
            ),
            **options,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _names(self, dialog):
        items = map(dialog.tree.topLevelItem, range(dialog.tree.topLevelItemCount()))
        return [item.text(0) for item in items if not item.isHidden()]

    def _type_new(self, dialog, name, key=QtCore.Qt.Key.Key_Return):
        self._click(dialog.btn_new)
        editor = dialog.tree.viewport().findChild(QtWidgets.QLineEdit)
        editor.setText(name)
        QTest.keyClick(editor, key)
        self.app.processEvents()

    def test_the_list_is_sorted_filtered_and_returns_the_selected_type(self):
        dialog = self._dialog()
        self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Wood"])
        dialog.edit_find.setText(" CO ")
        self.assertEqual(self._names(dialog), ["Concrete"])
        dialog.edit_find.setText("")
        self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Wood"])
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(2))
        self._click(dialog.btn_select)
        self.assertEqual(
            (dialog.selected_uid(), dialog.selected_name()), ("type-1", "Wood")
        )
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_cancel_returns_no_type(self):
        dialog = self._dialog()
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(2))
        self._click(dialog.btn_cancel)
        self.assertFalse(dialog.isVisible())
        self.assertEqual((dialog.selected_uid(), dialog.selected_name()), ("", ""))
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_a_typed_new_type_is_saved_and_selected(self):
        dialog = self._dialog()
        dialog.edit_find.setText("wood")
        self._type_new(dialog, "  Brick ")
        self.assertEqual(
            self.calls,
            [
                {
                    "new": [{"uid": "new_condition_type", "name": "Brick"}],
                    "updated": [],
                    "deleted_uids": [],
                }
            ],
        )
        self.assertEqual(self._names(dialog), ["asphalt", "Brick", "Concrete", "Wood"])
        self.assertEqual(dialog.tree.currentItem().text(0), "Brick")

    def _failing_saves(self):
        def delete_first(dialog):
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                f"{_MODULE}.confirm_multi_delete", return_value=[("asphalt", "type-2")]
            ):
                self._click(dialog.btn_delete)

        return (
            ("new", lambda dialog: self._type_new(dialog, "Brick")),
            ("rename", lambda dialog: self._double_click_and_type(dialog, 0, "x")),
            ("delete", delete_first),
        )

    def test_an_uncertain_save_closes_the_window_after_one_message(self):
        uncertain = UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
        for menu_mode, text, (name, act) in itertools.product(
            (True, False), (uncertain, "write unavailable"), self._failing_saves()
        ):
            with self.subTest(menu_mode=menu_mode, text=text, act=name):
                self.warning.reset_mock()
                error = RuntimeError(text)
                dialog = self._dialog(menu_mode=menu_mode)
                dialog._save_fn = Mock(side_effect=error)
                act(dialog)
                self.warning.assert_called_once()
                shown = self.warning.call_args.args
                self.assertIs(shown[3], error)
                self.assertEqual(shown[2] == uncertain, text == uncertain)
                self.assertEqual(dialog.isVisible(), text != uncertain)
                self.assertIs(
                    dialog.closing_failure(), error if text == uncertain else None
                )
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
                dialog._save_fn.assert_called_once()

    def _double_click_and_type(self, dialog, row, name):
        viewport = dialog.tree.viewport()
        place = dialog.tree.visualItemRect(dialog.tree.topLevelItem(row)).center()
        button = QtCore.Qt.MouseButton.LeftButton
        QTest.mouseClick(viewport, button, pos=place)
        QTest.mouseDClick(viewport, button, pos=place)
        editor = viewport.findChild(QtWidgets.QLineEdit)
        self.assertIsNotNone(editor)
        editor.setText(name)
        QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    def test_a_double_click_renames_also_by_case_only_and_after_a_reload(self):
        dialog = self._dialog()
        self._double_click_and_type(dialog, 2, "WOOD")
        self._double_click_and_type(dialog, 1, "Brick")
        self.assertEqual(
            [call["updated"] for call in self.calls],
            [
                [{"uid": "type-1", "name": "WOOD"}],
                [{"uid": "type-3", "name": "Brick"}],
            ],
        )
        self.assertEqual(self._names(dialog), ["asphalt", "Brick", "WOOD"])
        self.warning.assert_not_called()

    def test_a_new_type_that_is_not_wanted_leaves_the_list_as_it_was(self):
        key = QtCore.Qt.Key
        for name, pressed, warned in (
            ("Brick", key.Key_Escape, False),
            ("  ", key.Key_Return, False),
            (" WOOD", key.Key_Return, True),
        ):
            with self.subTest(name=name):
                self.warning.reset_mock()
                dialog = self._dialog()
                dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
                self._type_new(dialog, name, pressed)
                self.assertEqual(self.calls, [])
                self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Wood"])
                self.assertEqual(dialog.tree.currentItem().text(0), "Concrete")
                if warned:
                    self.warning.assert_called_once_with(
                        dialog,
                        CONDITION_TYPES_DIALOG_TITLE_DUPLICATE_CONDITION_TYPE,
                        CONDITION_TYPES_DIALOG_MESSAGE_CONDITION_TYPE_ALREADY_EXISTS.format(
                            name="WOOD"
                        ),
                        validation=True,
                    )
                else:
                    self.warning.assert_not_called()

    def test_a_queued_new_type_that_is_refused_returns_to_the_former_selection(self):
        dialog = self._dialog(queued=True)
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
        self._type_new(dialog, "Brick")
        self.answers.pop()(False)
        self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Wood"])
        self.assertEqual(dialog.tree.currentItem().text(0), "Concrete")
        self.assertTrue(dialog.btn_select.isEnabled())

    def test_a_queued_delete_locks_the_dialog_and_shows_the_answer(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                dialog = self._dialog(queued=True)
                dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
                with patch(
                    f"{_MODULE}.confirm_multi_delete",
                    return_value=[("Concrete", "type-3")],
                ):
                    self._click(dialog.btn_delete)
                self.assertEqual(
                    self.calls.pop(),
                    {"new": [], "updated": [], "deleted_uids": ["type-3"]},
                )
                for button in (dialog.btn_select, dialog.btn_new, dialog.btn_delete):
                    self.assertFalse(button.isEnabled())
                self._click(dialog.btn_cancel)
                self.assertFalse(dialog.close())
                self.assertTrue(dialog.isVisible())
                self.answers.pop()(accepted)
                self.assertTrue(dialog.btn_new.isEnabled())
                self.assertEqual(
                    self._names(dialog),
                    ["asphalt", "Wood"]
                    if accepted
                    else ["asphalt", "Concrete", "Wood"],
                )

    def test_locking_takes_away_a_new_row_that_is_being_typed(self):
        dialog = self._dialog()
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
        self._click(dialog.btn_new)
        self.assertEqual(dialog.tree.topLevelItemCount(), 4)
        dialog.set_interactive(False)
        self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Wood"])
        self.assertFalse(dialog.btn_new.isEnabled())
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        dialog.set_interactive(True)
        self.assertTrue(dialog.btn_new.isEnabled())
        self._type_new(dialog, "Steel")
        self.assertEqual([row["name"] for row in self.calls[0]["new"]], ["Steel"])

    def test_a_queued_new_type_that_cannot_be_sent_leaves_the_dialog_usable(self):
        dialog = self._dialog(queued=True)
        with patch.object(self, "_save_async", side_effect=OSError) as failing:
            dialog._save_async_fn = failing
            self._type_new(dialog, "Steel")
        self.warning.assert_called_once()
        self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Wood"])
        self.assertTrue(dialog.btn_new.isEnabled())
        dialog.close()
        self.assertFalse(dialog.isVisible())

    def test_the_dialog_opens_on_the_current_type_by_id_or_by_name(self):
        for options, name in (
            ({"current_uid": "type-3"}, "Concrete"),
            ({"current_name": " ASPHALT "}, "asphalt"),
            ({"current_uid": "type-1", "current_name": "asphalt"}, "Wood"),
        ):
            with self.subTest(options=options):
                dialog = self._dialog(**options)
                self.assertEqual(dialog.tree.currentItem().text(0), name)
                self.assertTrue(dialog.btn_select.isEnabled())
                self.assertEqual(
                    dialog.tree.headerItem().text(0),
                    CONDITION_TYPES_DIALOG_HEADER_CONDITION_TYPE,
                )

    def test_a_selected_row_hidden_by_the_filter_turns_the_buttons_off(self):
        dialog = self._dialog()
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(2))
        dialog.edit_find.setText("asph")
        self.assertFalse(dialog.btn_select.isEnabled())
        self.assertFalse(dialog.btn_delete.isEnabled())

    def test_the_filter_stays_after_a_rename(self):
        dialog = self._dialog()
        dialog.edit_find.setText("wood")
        self._double_click_and_type(dialog, 2, "Woodwork")
        self.assertEqual(self._names(dialog), ["Woodwork"])

    def test_the_dialog_opens_on_a_type_known_by_name_that_is_not_the_first(self):
        dialog = self._dialog(current_name="wood")
        self.assertEqual(dialog.tree.currentItem().text(0), "Wood")

    def test_a_created_type_can_be_chosen_at_once(self):
        dialog = self._dialog()
        self._type_new(dialog, "Brick")
        self.assertTrue(dialog.btn_select.isEnabled())
        self._click(dialog.btn_select)
        self.assertEqual(
            (dialog.selected_uid(), dialog.selected_name()), ("type-9", "Brick")
        )

    def test_a_second_new_type_that_is_not_wanted_leaves_no_empty_row(self):
        dialog = self._dialog()
        for _ in range(2):
            self._type_new(dialog, "", QtCore.Qt.Key.Key_Escape)
            self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Wood"])

    def test_several_types_can_be_deleted_together(self):
        dialog = self._dialog()
        dialog.tree.selectAll()
        with patch(f"{_MODULE}.confirm_multi_delete", return_value=None) as asked:
            self._click(dialog.btn_delete)
        self.assertCountEqual(
            asked.call_args.args[2],
            [("asphalt", "type-2"), ("Concrete", "type-3"), ("Wood", "type-1")],
        )

    def test_a_double_click_renames_again_after_the_lock_returns(self):
        dialog = self._dialog()
        dialog.set_interactive(False)
        dialog.set_interactive(True)
        self._double_click_and_type(dialog, 2, "Timber")
        self.assertEqual(self._names(dialog), ["asphalt", "Concrete", "Timber"])

    def test_a_queued_delete_that_is_not_sent_leaves_the_dialog_usable(self):
        for sent, told in ((OSError("driver detail"), 1), (False, 0)):
            with self.subTest(sent=sent):
                self.warning.reset_mock()
                dialog = self._dialog(queued=True)
                dialog._save_async_fn = Mock(side_effect=[sent])
                dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
                with patch(
                    f"{_MODULE}.confirm_multi_delete",
                    return_value=[("Concrete", "type-3")],
                ):
                    dialog._on_delete()
                self.assertEqual(self.warning.call_count, told)
                self.assertTrue(dialog.btn_delete.isEnabled())

    def test_an_answer_after_the_dialog_is_gone_is_ignored(self):
        dialog = _master_data_support_MasterConditionTypesDialog(
            _master_data_support_FakeIconProvider(),
            condition_types=list(self.rows),
            callbacks=ConditionTypesDialogCallbacks(
                save_async_fn=self._save_async, reload_fn=lambda: list(self.rows)
            ),
        )
        self._type_new(dialog, "Brick")
        dialog.cleanup()
        delete(dialog)
        self.answers.pop()(True)

    def test_without_a_license_the_list_stays_locked(self):
        dialog = self._dialog(has_license=False, menu_mode=True)
        dialog.set_interactive(True)
        self.assertFalse(dialog.btn_new.isEnabled())
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        self.assertFalse(dialog.btn_delete.isEnabled())

    def test_size_and_order_are_kept_for_the_next_opening(self):
        model = make_workspace_state_model()
        dialog = self._dialog(workspace_state_model=model)
        dialog.resize(480, 420)
        size = dialog.size()
        dialog.tree.sortByColumn(0, QtCore.Qt.SortOrder.DescendingOrder)
        dialog.reject()
        reopened = self._dialog(workspace_state_model=model)
        self.assertEqual(reopened.size(), size)
        self.assertEqual(self._names(reopened), ["Wood", "Concrete", "asphalt"])
        self.assertIn("condition_types", model.state.dialog_sizes)
        self.assertIn("condition_types", model.state.header_layouts)


class ConditionTypesDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = ConditionTypesDialog(
            Mock(),
            make_workspace_state_model(),
            condition_types=[],
            callbacks=ConditionTypesDialogCallbacks(save_fn=Mock(), reload_fn=list),
        )
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "Condition Types", ["Find:"]
        )
