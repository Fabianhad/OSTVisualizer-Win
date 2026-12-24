import itertools
import os
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.dialogs.areas_dialog import (
    BidAreasDialog,
    BidAreasSaveCallbacks,
)
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore
from PySide6.QtTest import QTest

from ost_visualizer.application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseResult,
    ResourceRef,
)
from ost_visualizer.application.services.project_write_service import (
    WriteReloadResult,
)
from ost_visualizer.domain.entities.area import BidArea
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.services.modal_edit_lease_session import (
    ModalEditLeaseSession,
)
from ost_visualizer.presentation.texts import (
    AREAS_DIALOG_BUTTON_CANCEL,
    AREAS_DIALOG_BUTTON_DELETE,
    AREAS_DIALOG_BUTTON_INDENT,
    AREAS_DIALOG_BUTTON_MOVE_DOWN,
    AREAS_DIALOG_BUTTON_MOVE_UP,
    AREAS_DIALOG_BUTTON_NEW,
    AREAS_DIALOG_BUTTON_OK,
    AREAS_DIALOG_BUTTON_OUTDENT,
    AREAS_DIALOG_BUTTON_SELECT,
    AREAS_DIALOG_TITLE_DELETE_BID_AREA,
    AREAS_DIALOG_TITLE_DUPLICATE_AREA,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterBidAreaPickerDialog as _master_data_support_MasterBidAreaPickerDialog,
    MasterBidAreasDialog as _master_data_support_MasterBidAreasDialog,
    _app as _master_data_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class AreasDialogRepeatedSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_area_draft_uid_mapping_survives_second_save(self):
        changes = []

        def save(change):
            changes.append(change)
            return {"new_0": "42"} if change.new else {}

        dialog = BidAreasDialog(
            Mock(),
            make_workspace_state_model(),
            bid_areas=[],
            save_callbacks=BidAreasSaveCallbacks(save_fn=save),
            bid_ref=BidRef("test.mdb", "7"),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Second")
            dialog.tree.blockSignals(False)
            self.assertTrue(dialog._live_save())
            self.assertEqual(
                [(area.uid, area.name, area.bid_uid) for area in changes[0].new],
                [("new_0", "Second", "7")],
            )
            self.assertEqual(item.data(0, dialog._UID_ROLE), "42")
            dialog.tree.blockSignals(True)
            item.setText(0, "Third")
            dialog.tree.blockSignals(False)
            self.assertTrue(dialog._live_save())
            self.assertEqual(len(changes), 2)
            self.assertEqual(changes[1].new, [])
            self.assertEqual(changes[1].updated[0].uid, "42")
            self.assertEqual(changes[1].updated[0].name, "Third")
            self.assertEqual(len(changes[1].updated), 1)
            self.assertEqual(changes[1].updated[0].bid_uid, "7")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


class AreaDialogEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def tearDown(self):
        self.app.processEvents()

    def _area(self) -> BidArea:
        return BidArea(
            uid="area-1",
            bid_uid="bid-1",
            parent_uid="",
            name="Main",
            sequence=1,
        )

    def test_bid_areas_menu_dialog_shows_ok_only(self):
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(), bid_areas=[self._area()]
        )
        try:
            button_texts = [
                button.text() for button in dialog.findChildren(QtWidgets.QPushButton)
            ]
            self.assertEqual(dialog.btn_ok.text(), AREAS_DIALOG_BUTTON_OK)
            self.assertEqual(
                button_texts,
                [
                    AREAS_DIALOG_BUTTON_OK,
                    AREAS_DIALOG_BUTTON_NEW,
                    AREAS_DIALOG_BUTTON_DELETE,
                    AREAS_DIALOG_BUTTON_INDENT,
                    AREAS_DIALOG_BUTTON_OUTDENT,
                    AREAS_DIALOG_BUTTON_MOVE_UP,
                    AREAS_DIALOG_BUTTON_MOVE_DOWN,
                ],
            )
            self.assertTrue(dialog.btn_ok.isEnabled())
            self.assertEqual(dialog.btn_new.text(), AREAS_DIALOG_BUTTON_NEW)
            self.assertEqual(dialog.btn_delete.text(), AREAS_DIALOG_BUTTON_DELETE)
            dialog.btn_ok.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_interactivity_revocation_blocks_inline_writes(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}
            ),
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.setCurrentItem(item)
            dialog.set_interactive(False)
            self.assertFalse(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            self.assertEqual(
                dialog.tree.editTriggers(),
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers,
            )
            dialog._update_button_states()
            self.assertFalse(dialog.btn_delete.isEnabled())
            self.assertFalse(dialog.btn_move_up.isEnabled())
            self.assertFalse(dialog.btn_move_down.isEnabled())
            dialog._set_item_name(item, "Renamed")
            dialog._on_item_changed(item, 0)
            dialog._on_new()
            dialog._on_delete()
            self.assertEqual(item.text(0), "Main")
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(save_calls, [])
            self.assertFalse(dialog._save_controller.pending)
            self.assertEqual(dialog._deleted_uids, [])
            dialog.set_interactive(True)
            self.assertTrue(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(save_calls, [])
            self.assertEqual(item.text(0), "Main")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_area_picker_selection_cannot_reenable_when_noninteractive(self):
        dialog = _master_data_support_MasterBidAreaPickerDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
        )
        try:
            dialog.set_interactive(False)
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            dialog._update_button_states()
            self.assertFalse(dialog.btn_select.isEnabled())
            dialog._on_select()
            self.assertIsNone(dialog.get_selected_uid())
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            dialog.set_interactive(True)
            self.assertTrue(dialog.btn_select.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_area_picker_keeps_select_and_cancel_buttons(self):
        dialog = _master_data_support_MasterBidAreaPickerDialog(
            _master_data_support_FakeIconProvider(), bid_areas=[self._area()]
        )
        try:
            self.assertEqual(dialog.btn_select.text(), AREAS_DIALOG_BUTTON_SELECT)
            self.assertEqual(dialog.btn_cancel.text(), AREAS_DIALOG_BUTTON_CANCEL)
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertEqual(
                [
                    button.text()
                    for button in dialog.findChildren(QtWidgets.QPushButton)
                ],
                [
                    AREAS_DIALOG_BUTTON_SELECT,
                    AREAS_DIALOG_BUTTON_CANCEL,
                    AREAS_DIALOG_BUTTON_NEW,
                    AREAS_DIALOG_BUTTON_DELETE,
                    AREAS_DIALOG_BUTTON_INDENT,
                    AREAS_DIALOG_BUTTON_OUTDENT,
                    AREAS_DIALOG_BUTTON_MOVE_UP,
                    AREAS_DIALOG_BUTTON_MOVE_DOWN,
                ],
            )
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            self.assertTrue(dialog.btn_select.isEnabled())
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.get_selected_uid(), "area-1")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()
        cancelled = _master_data_support_MasterBidAreaPickerDialog(
            _master_data_support_FakeIconProvider(), bid_areas=[self._area()]
        )
        try:
            cancelled.tree.setCurrentItem(cancelled.tree.topLevelItem(0))
            cancelled.btn_cancel.click()
            self.assertEqual(cancelled.result(), QtWidgets.QDialog.DialogCode.Rejected)
            self.assertIsNone(cancelled.get_selected_uid())
        finally:
            cancelled.close()
            cancelled.cleanup()
            cancelled.deleteLater()

    def test_an_unexpected_submit_error_shows_the_save_sentence_not_the_raw_text(self):
        failure = TypeError("unhashable type: 'list'")
        attempts = []

        def async_save(_changes, _completed):
            attempts.append(_changes)
            if len(attempts) == 1:
                raise failure
            return False

        dialog = _master_data_support_MasterBidAreaPickerDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_async_fn=async_save,
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog._set_item_name(item, "Area 2")
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
                dialog.flush_pending_save()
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

    def test_bid_area_picker_forwards_async_and_existing_constructor_arguments(self):
        async_calls = []

        def async_save(changes, completed):
            async_calls.append((changes, completed))
            return True

        saved = []
        used_uids = {"area-1"}
        dialog = _master_data_support_MasterBidAreaPickerDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_async_fn=async_save,
            used_uids=used_uids,
            on_saved_fn=lambda: saved.append("saved"),
        )
        try:
            self.assertIs(dialog._save_async_fn, async_save)
            self.assertEqual(dialog._used_uids, used_uids)
            self.assertIsNotNone(dialog._on_saved_fn)
            dialog._on_saved_fn()
            self.assertEqual(saved, ["saved"])
            saved.clear()
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog._set_item_name(item, "Area 2")
            dialog._on_item_changed(item, 0)
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(len(async_calls), 1)
            changes, completed = async_calls[0]
            self.assertEqual([area.name for area in changes.new], ["Area 2"])
            self.assertEqual(saved, [])
            completed(True, {"new_0": "area-2"})
            self.assertEqual(saved, ["saved"])
            self.assertEqual(item.data(0, dialog._UID_ROLE), "area-2")
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog."
                "confirm_all_or_nothing_delete",
                return_value=False,
            ) as confirm:
                dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
                dialog._on_delete()
            self.assertEqual(confirm.call_args.args[3], used_uids)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_area_picker_select_new_area_flushes_and_returns_mapped_uid(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreaPickerDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_fn=lambda changes: save_calls.append(changes) or {"new_0": "area-2"},
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Area 2")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 0)
            self.assertEqual(save_calls, [])
            dialog._on_select()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.get_selected_uid(), "area-2")
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(
                [(area.uid, area.name) for area in save_calls[0].new],
                [("new_0", "Area 2")],
            )
            self.assertEqual(
                dialog.tree.topLevelItem(0).data(0, dialog._UID_ROLE), "area-2"
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_area_picker_select_new_area_stays_open_when_uid_map_missing(self):
        dialog = _master_data_support_MasterBidAreaPickerDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_fn=lambda _changes: {},
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog._set_item_name(item, "Area 2")
            dialog._on_item_changed(item, 0)
            dialog._on_select()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            self.assertFalse(dialog.has_saved_changes())
            self.assertEqual(item.data(0, dialog._UID_ROLE), "new_0")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_keeps_new_uid_pending_when_uid_map_missing(self):
        saved = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda _changes: {}, on_saved_fn=lambda: saved.append("saved")
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Area 2")
            dialog.tree.blockSignals(False)
            self.assertFalse(dialog._live_save())
            self.assertEqual(item.data(0, dialog._UID_ROLE), "new_0")
            self.assertIn("new_0", dialog._new_uids)
            self.assertEqual(saved, [])
            self.assertFalse(dialog.has_saved_changes())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_applies_new_uid_map_on_save(self):
        saved = []
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: (
                    save_calls.append(changes) or {"new_0": "area-2"}
                ),
                on_saved_fn=lambda: saved.append("saved"),
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Area 2")
            dialog.tree.blockSignals(False)
            self.assertTrue(dialog._live_save())
            self.assertEqual(item.data(0, dialog._UID_ROLE), "area-2")
            self.assertNotIn("new_0", dialog._new_uids)
            self.assertEqual(saved, ["saved"])
            self.assertTrue(dialog.has_saved_changes())
            self.assertTrue(dialog._live_save())
            self.assertEqual(len(save_calls), 1)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_applies_uid_map_when_refresh_fails(self):
        saved = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda _changes: WriteReloadResult(
                    {"new_0": "area-2"},
                    write_success=True,
                    reload_success=False,
                ),
                on_saved_fn=lambda: saved.append("saved"),
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Area 2")
            dialog.tree.blockSignals(False)
            self.assertTrue(dialog._live_save())
            self.assertEqual(item.data(0, dialog._UID_ROLE), "area-2")
            self.assertNotIn("new_0", dialog._new_uids)
            self.assertEqual(saved, [])
            self.assertTrue(dialog.has_saved_changes())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_new_area_save_does_not_rewrite_existing_areas(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: (
                    save_calls.append(changes) or {"new_0": "area-2"}
                )
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Area 2")
            dialog.tree.blockSignals(False)
            self.assertTrue(dialog._live_save())
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(
                [(area.uid, area.name, area.sequence) for area in save_calls[0].new],
                [("new_0", "Area 2", 1)],
            )
            self.assertEqual(save_calls[0].deleted_uids, [])
            self.assertEqual(save_calls[0].updated, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_move_schedules_save_and_flushes_changed_rows(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[
                self._area(),
                BidArea("area-2", "bid-1", "", "Area 2", 2),
                BidArea("area-3", "bid-1", "", "Area 3", 3),
            ],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}
            ),
        )
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            dialog._on_move_down()
            self.assertEqual(save_calls, [])
            self.assertTrue(dialog._save_controller.pending)
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(
                [(area.uid, area.sequence) for area in save_calls[0].updated],
                [("area-2", 0), ("area-1", 1)],
            )
            self.assertEqual(save_calls[0].new, [])
            self.assertEqual(save_calls[0].deleted_uids, [])
            self.assertTrue(dialog.has_saved_changes())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_rejects_duplicate_new_area_name(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: (
                    save_calls.append(changes) or {"new_0": "area-2"}
                )
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, " main ")
            dialog.tree.blockSignals(False)
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
            warning.assert_called_once_with(
                dialog,
                AREAS_DIALOG_TITLE_DUPLICATE_AREA,
                "Area main already exists.",
                validation=True,
            )
            self.assertEqual(item.text(0), "")
            self.assertEqual(save_calls, [])
            self.assertFalse(dialog._save_controller.pending)
            self.assertIn("new_0", dialog._new_uids)
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(save_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_raised_save_error_is_shown_and_the_edit_stays_pending(self):
        error = RuntimeError("driver text")
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(save_fn=Mock(side_effect=error)),
        )
        try:
            dialog.tree.topLevelItem(0).setText(0, "Renamed")
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
            ) as warning:
                self.assertFalse(dialog.flush_pending_save())
            warning.assert_called_once_with(
                dialog,
                "Bid Areas",
                MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
                error,
            )
            self.assertTrue(dialog._save_controller.pending)
            self.assertFalse(dialog.has_saved_changes())
            self.assertEqual(dialog.tree.topLevelItem(0).text(0), "Renamed")
        finally:
            dialog._save_controller.cancel()
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_a_refused_save_is_told_and_keeps_the_edit_pending(self):
        for refused, reason in (
            (None, "The operation could not be completed."),
            (False, "The operation could not be completed."),
            (WriteReloadResult(), "The operation could not be completed."),
            (
                WriteReloadResult(user_message="The bid is locked."),
                "The bid is locked.",
            ),
        ):
            with self.subTest(refused=refused):
                save = Mock(return_value=refused)
                dialog = _master_data_support_MasterBidAreasDialog(
                    _master_data_support_FakeIconProvider(),
                    bid_areas=[self._area()],
                    save_callbacks=BidAreasSaveCallbacks(save_fn=save),
                )
                try:
                    dialog.tree.topLevelItem(0).setText(0, "Renamed")
                    with patch(
                        "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
                    ) as warning:
                        self.assertFalse(dialog.flush_pending_save())
                    warning.assert_called_once_with(
                        dialog, "Bid Areas", f"Your change was not saved. {reason}"
                    )
                    save.assert_called_once()
                    self.assertTrue(dialog._save_controller.pending)
                    self.assertFalse(dialog.has_saved_changes())
                    self.assertEqual(dialog.tree.topLevelItem(0).text(0), "Renamed")
                finally:
                    dialog._save_controller.cancel()
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_bid_areas_dialog_rejects_duplicate_existing_area_rename(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[
                self._area(),
                BidArea(
                    uid="area-2",
                    bid_uid="bid-1",
                    parent_uid="",
                    name="Secondary",
                    sequence=2,
                ),
            ],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}
            ),
        )
        try:
            item = dialog.tree.topLevelItem(1)
            dialog.tree.blockSignals(True)
            item.setText(0, "Main")
            dialog.tree.blockSignals(False)
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
            warning.assert_called_once_with(
                dialog,
                AREAS_DIALOG_TITLE_DUPLICATE_AREA,
                "Area Main already exists.",
                validation=True,
            )
            self.assertEqual(item.text(0), "Secondary")
            self.assertEqual(save_calls, [])
            self.assertFalse(dialog._save_controller.pending)
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(save_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_current_name_is_noop(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}
            ),
        )
        try:
            item = dialog.tree.topLevelItem(0)
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
            warning.assert_not_called()
            self.assertEqual(save_calls, [])
            self.assertEqual(item.text(0), "Main")
            self.assertFalse(dialog._save_controller.pending)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_confirmed_delete_saves_deleted_uid_and_blocks_used_areas(
        self,
    ):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[
                self._area(),
                BidArea("area-2", "bid-1", "", "Area 2", 2),
            ],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}
            ),
            used_uids_fn=lambda: {"area-2"},
        )
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog."
                "confirm_all_or_nothing_delete",
                return_value=False,
            ) as confirm:
                dialog._on_delete()
            confirm.assert_called_once_with(
                dialog,
                AREAS_DIALOG_TITLE_DELETE_BID_AREA,
                [("Area 2", "area-2")],
                {"area-2"},
                used_by={"area-2": "takeoffs"},
            )
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
            self.assertFalse(dialog._save_controller.pending)
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog."
                "confirm_all_or_nothing_delete",
                return_value=True,
            ):
                dialog._on_delete()
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(save_calls, [])
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(save_calls[0].deleted_uids, ["area-1"])
            self.assertEqual(save_calls[0].new, [])
            self.assertEqual(
                [(area.uid, area.sequence) for area in save_calls[0].updated],
                [("area-2", 0)],
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_duplicate_check_excludes_current_uid(self):
        save_calls = []

        def save_fn(changes):
            save_calls.append(changes)
            return {}

        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(save_fn=save_fn),
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.blockSignals(True)
            item.setText(0, "main")
            dialog.tree.blockSignals(False)
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
            warning.assert_not_called()
            self.assertEqual(save_calls, [])
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(save_calls[0].updated[0].uid, "area-1")
            self.assertEqual(save_calls[0].updated[0].name, "main")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_rejects_empty_existing_area_name(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: save_calls.append(changes) or {}
            ),
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.blockSignals(True)
            item.setText(0, "   ")
            dialog.tree.blockSignals(False)
            with patch(
                "ost_visualizer.presentation.dialogs.areas_dialog.show_warning"
            ) as warning:
                dialog._on_item_changed(item, 0)
            warning.assert_not_called()
            self.assertEqual(item.text(0), "Main")
            self.assertEqual(save_calls, [])
            self.assertFalse(dialog._save_controller.pending)
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(save_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_valid_unique_rename_saves_and_updates_valid_name(self):
        save_calls = []

        def save_fn(changes):
            save_calls.append(changes)
            return {}

        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[self._area()],
            save_callbacks=BidAreasSaveCallbacks(save_fn=save_fn),
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.blockSignals(True)
            item.setText(0, "Level 1")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 0)
            self.assertEqual(save_calls, [])
            self.assertTrue(dialog._save_controller.pending)
            self.assertTrue(dialog.flush_pending_save())
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(save_calls[0].updated[0].name, "Level 1")
            dialog.tree.blockSignals(True)
            item.setText(0, "Main")
            dialog.tree.blockSignals(False)
            self.assertTrue(dialog._live_save())
            self.assertEqual(len(save_calls), 2)
            self.assertEqual(save_calls[1].updated[0].name, "Main")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_dialog_cleanup_flushes_pending_save(self):
        save_calls = []
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=lambda changes: (
                    save_calls.append(changes) or {"new_0": "area-2"}
                )
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Area 2")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 0)
            self.assertEqual(save_calls, [])
            dialog.cleanup()
            self.assertEqual(len(save_calls), 1)
            self.assertEqual(
                [(area.uid, area.name) for area in save_calls[0].new],
                [("new_0", "Area 2")],
            )
            self.assertTrue(dialog.has_saved_changes())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_bid_areas_async_rejection_never_falls_back_to_sync_save(self):
        sync_calls = []
        async_calls = []

        def call_save_fn(changes):
            return sync_calls.append(changes)

        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=call_save_fn,
                save_async_fn=lambda changes, _completed: (
                    async_calls.append(changes) or False
                ),
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(0, "Area 2")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 0)
            self.assertFalse(dialog.flush_pending_save())
            self.assertEqual(len(async_calls), 1)
            self.assertEqual(sync_calls, [])
            self.assertTrue(dialog._save_controller.pending)
            self.assertTrue(dialog.btn_ok.isEnabled())
            self.assertTrue(dialog.btn_new.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_bid_areas_synchronously_completed_failed_save_stays_pending_for_retry(
        self,
    ):
        # Reachability of the deferred-save "change during save" defect: the Qt
        # callback bridge delivers on the main thread synchronously, so an
        # immediately rejected queued save completes BEFORE the dialog's own
        # async submit returns True. The real ModalEditLeaseSession then
        # re-acquires the lease (synchronously here) and calls the dialog's
        # completion with failure from inside the controller's flush; the retry
        # marker that completion sets must survive the "started" success return.

        def lease():
            return EditLeaseHandle(
                database_id="test.mdb",
                draft_id="draft",
                runtime_generation=1,
                operation_id="BidAreasDialog",
                owning_surface="main-window-dialog",
                resources=(ResourceRef("areas_collection", "7", 7),),
            )

        class Owner:
            @staticmethod
            def request_collaboration_edit(_db, _resources, callback, **_options):
                callback(EditLeaseResult(True, handle=lease()))

            @staticmethod
            def end_collaboration_edit(_handle):
                pass

        submits = []

        def rejected_immediately(_handle, mutation_completed):
            submits.append("submit")
            mutation_completed(False, None)
            return True

        session = ModalEditLeaseSession(
            Owner(),
            "test.mdb",
            (ResourceRef("areas_collection", "7", 7),),
            "BidAreasDialog",
            event_bus=EventBus(),
        )
        session.request_initial(lambda result: None)
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=[],
            save_callbacks=BidAreasSaveCallbacks(
                save_async_fn=lambda changes, completed: session.submit_mutation(
                    rejected_immediately, completed
                )
            ),
        )
        session.bind_dialog(dialog)
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog._set_item_name(item, "Area 2")
            dialog._on_item_changed(item, 0)
            self.assertTrue(dialog._save_controller.pending)
            dialog.flush_pending_save()
            self.assertEqual(submits, ["submit"])
            self.assertTrue(dialog._save_controller.pending)
            self.assertTrue(dialog.btn_new.isEnabled())
        finally:
            session.close()
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


_SAVE_STOPPED = (
    "An unexpected error stopped the save. Please try again; "
    "if the problem continues, contact support."
)


_AREA_IN_USE = 'Cannot delete "North" because it is used by takeoffs in bid "Pier".'


def _area_in_use():
    return RuntimeError(_AREA_IN_USE)


class BidAreasDialogMultiSelectDeleteTests(unittest.TestCase):
    """Several areas can be selected (Ctrl+click, Shift+click, Ctrl+A, keyboard)
    and deleted in one action; one confirmation names the count; any area in
    use (or with sub-areas, refused as today) refuses the whole selection."""

    HELPER = "ost_visualizer.presentation.utils.messagebox"

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def _dialog(self, used=(), areas=None, **options):
        areas = areas or [
            BidArea(f"area-{rank}", "bid-1", "", name, rank)
            for rank, name in enumerate(("Main", "North", "South", "East"), start=1)
        ]
        save_calls = []
        options.setdefault("save_fn", lambda changes: save_calls.append(changes) or {})
        save_callbacks = BidAreasSaveCallbacks(
            **{
                name: options.pop(name)
                for name in ("save_fn", "save_async_fn", "on_saved_fn")
                if name in options
            }
        )
        dialog = _master_data_support_MasterBidAreasDialog(
            _master_data_support_FakeIconProvider(),
            bid_areas=areas,
            save_callbacks=save_callbacks,
            used_uids_fn=lambda: set(used),
            **options,
        )

        def close():
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

        self.addCleanup(close)
        dialog.show()
        self.app.processEvents()
        return dialog, save_calls

    def _item(self, dialog, name):
        return dialog.tree.findItems(
            name, QtCore.Qt.MatchFlag.MatchExactly | QtCore.Qt.MatchFlag.MatchRecursive
        )[0]

    def _click(self, dialog, name, modifier=QtCore.Qt.KeyboardModifier.NoModifier):
        rect = dialog.tree.visualItemRect(self._item(dialog, name))
        QTest.mouseClick(
            dialog.tree.viewport(),
            QtCore.Qt.MouseButton.LeftButton,
            modifier,
            rect.center(),
        )
        self.app.processEvents()

    def _names(self, dialog, selected=False):
        items = []
        iterator = QtWidgets.QTreeWidgetItemIterator(dialog.tree)
        while iterator.value():
            item = iterator.value()
            if not selected or item.isSelected():
                items.append(item.text(0))
            iterator += 1
        return items

    def _delete(self, dialog, reply=QtWidgets.QMessageBox.StandardButton.Yes):
        with (
            patch.object(
                QtWidgets.QMessageBox, "question", return_value=reply
            ) as question,
            patch(f"{self.HELPER}.show_warning") as warning,
        ):
            QTest.mouseClick(dialog.btn_delete, QtCore.Qt.MouseButton.LeftButton)
            self.app.processEvents()
        return question, warning

    def test_every_selection_gesture_selects_several_areas(self):
        dialog, _saves = self._dialog()
        self._click(dialog, "Main")
        self._click(dialog, "South", QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self._names(dialog, selected=True), ["Main", "South"])
        self._click(dialog, "East", QtCore.Qt.KeyboardModifier.ShiftModifier)
        # Qt extends the range from the last clicked area and keeps the
        # Ctrl+clicked one.
        self.assertEqual(self._names(dialog, selected=True), ["Main", "South", "East"])
        dialog.tree.setFocus()
        QTest.keyClick(
            dialog.tree, QtCore.Qt.Key.Key_A, QtCore.Qt.KeyboardModifier.ControlModifier
        )
        self.assertEqual(
            self._names(dialog, selected=True), ["Main", "North", "South", "East"]
        )
        self._click(dialog, "North")
        QTest.keyClick(
            dialog.tree,
            QtCore.Qt.Key.Key_Down,
            QtCore.Qt.KeyboardModifier.ShiftModifier,
        )
        self.assertEqual(self._names(dialog, selected=True), ["North", "South"])
        self.assertTrue(dialog.btn_delete.isEnabled())
        for button in (
            dialog.btn_indent,
            dialog.btn_outdent,
            dialog.btn_move_up,
            dialog.btn_move_down,
        ):
            self.assertFalse(button.isEnabled())

    def test_several_unused_areas_are_deleted_in_one_action(self):
        dialog, saves = self._dialog()
        self._click(dialog, "Main")
        self._click(dialog, "South", QtCore.Qt.KeyboardModifier.ControlModifier)
        self._click(dialog, "East", QtCore.Qt.KeyboardModifier.ControlModifier)
        question, warning = self._delete(dialog)
        question.assert_called_once()
        self.assertEqual(
            question.call_args.args[1:3],
            (AREAS_DIALOG_TITLE_DELETE_BID_AREA, "Delete 3 items?"),
        )
        warning.assert_not_called()
        self.assertEqual(self._names(dialog), ["North"])
        self.assertEqual(self._names(dialog, selected=True), ["North"])
        self.assertTrue(dialog.flush_pending_save())
        self.assertEqual(len(saves), 1)
        self.assertEqual(saves[0].deleted_uids, ["area-1", "area-3", "area-4"])

    def test_an_area_in_use_refuses_the_whole_selection(self):
        dialog, saves = self._dialog(used={"area-3"})
        self._click(dialog, "Main")
        self._click(dialog, "South", QtCore.Qt.KeyboardModifier.ControlModifier)
        question, warning = self._delete(dialog)
        question.assert_not_called()
        self.assertEqual(
            warning.call_args.args[1:],
            (
                AREAS_DIALOG_TITLE_DELETE_BID_AREA,
                'Cannot delete "South" because it is used by takeoffs.',
            ),
        )
        self.assertEqual(self._names(dialog), ["Main", "North", "South", "East"])
        self.assertFalse(dialog._save_controller.pending)
        self.assertEqual(saves, [])

    def test_all_areas_in_use_are_each_named(self):
        dialog, _saves = self._dialog(used={"area-1", "area-2"})
        self._click(dialog, "Main")
        self._click(dialog, "North", QtCore.Qt.KeyboardModifier.ShiftModifier)
        question, warning = self._delete(dialog)
        question.assert_not_called()
        self.assertEqual(
            warning.call_args.args[2],
            'Cannot delete "Main" because it is used by takeoffs.\n'
            'Cannot delete "North" because it is used by takeoffs.',
        )
        self.assertEqual(len(self._names(dialog)), 4)

    def test_an_area_with_sub_areas_is_refused_as_today_and_deletes_nothing(self):
        areas = [
            BidArea("area-1", "bid-1", "", "Main", 1),
            BidArea("area-5", "bid-1", "area-1", "Main A", 1),
            BidArea("area-2", "bid-1", "", "North", 2),
        ]
        dialog, saves = self._dialog(areas=areas)
        self._click(dialog, "Main")
        self._click(dialog, "North", QtCore.Qt.KeyboardModifier.ControlModifier)
        question, warning = self._delete(dialog)
        question.assert_not_called()
        self.assertEqual(
            warning.call_args.args[2],
            'Cannot delete "Main" because it is used by sub-areas.',
        )
        self.assertEqual(self._names(dialog), ["Main", "Main A", "North"])
        self.assertEqual(saves, [])

    def test_a_non_interactive_dialog_deletes_nothing_silently(self):
        dialog, saves = self._dialog(has_license=False)
        dialog.tree.selectAll()
        self.assertFalse(dialog.btn_delete.isEnabled())
        with (
            patch.object(QtWidgets.QMessageBox, "question") as question,
            patch(f"{self.HELPER}.show_warning") as warning,
        ):
            dialog._on_delete()
        question.assert_not_called()
        warning.assert_not_called()
        self.assertEqual(len(self._names(dialog)), 4)
        self.assertEqual(saves, [])

    def test_a_sql_bid_saves_the_whole_deletion_through_one_queued_change(self):
        queued = []

        def save_async(changes, completed):
            queued.append(changes)
            completed(True, {})
            return True

        dialog, _saves = self._dialog(save_async_fn=save_async)
        self._click(dialog, "North")
        self._click(dialog, "East", QtCore.Qt.KeyboardModifier.ShiftModifier)
        self._delete(dialog)
        self.assertTrue(dialog.flush_pending_save())
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].deleted_uids, ["area-2", "area-3", "area-4"])
        self.assertEqual(self._names(dialog), ["Main"])

    def _record_warnings(self):
        shown = patch("ost_visualizer.presentation.dialogs.areas_dialog.show_warning")
        warning = shown.start()
        self.addCleanup(shown.stop)
        return warning

    def test_only_the_areas_of_the_refused_deletion_come_back(self):
        self._record_warnings()
        saves = []

        def save(changes):
            saves.append(changes.deleted_uids)
            return {} if changes.deleted_uids in ([], ["area-1"]) else None

        dialog, _saves = self._dialog(save_fn=save)
        for name, shown in (
            ("Main", ["North", "South", "East"]),
            ("North", ["North", "South", "East"]),
            ("East", ["North", "South", "East"]),
        ):
            self._click(dialog, name)
            self._delete(dialog)
            dialog.flush_pending_save()
            self.assertEqual(self._names(dialog), shown)
        self.assertEqual(saves, [["area-1"], ["area-2"], ["area-4"]])

    def _new_area(self, dialog, name, under=None):
        dialog.tree.clearSelection()
        dialog._on_new()
        item = dialog.tree.currentItem()
        item.setText(0, name)
        if under is not None:
            dialog._take_item(item)
            self._item(dialog, under).addChild(item)
        return item

    def _refusing_dialog(self):
        self._record_warnings()
        saves = []

        def save(changes):
            saves.append(
                (
                    [area.name for area in changes.new],
                    [area.name for area in changes.updated],
                    changes.deleted_uids,
                )
            )
            refused = changes.deleted_uids or any(
                area.name == "Refused" for area in changes.updated
            )
            return None if refused else {}

        dialog, _saves = self._dialog(save_fn=save)
        return dialog, saves

    def test_a_new_area_deleted_on_its_own_stays_deleted_after_a_refusal(self):
        def saved_between(dialog):
            self._new_area(dialog, "Typo")
            self._delete(dialog)
            self.assertTrue(dialog.flush_pending_save())
            self._click(dialog, "North")
            self._delete(dialog)

        def in_one_save(dialog):
            self._new_area(dialog, "Typo")
            self._delete(dialog)
            self._click(dialog, "North")
            self._delete(dialog)

        def deleted_last(dialog):
            typo = self._new_area(dialog, "Typo")
            dialog._take_item(typo)
            dialog.tree.insertTopLevelItem(0, typo)
            self._click(dialog, "North")
            self._delete(dialog)
            self._click(dialog, "Typo")
            self._delete(dialog)

        def under_an_area_deleted_next(dialog):
            self._new_area(dialog, "Typo", under="North")
            dialog.tree.expandAll()
            self._click(dialog, "Typo")
            self._delete(dialog)
            self._click(dialog, "North")
            self._delete(dialog)

        def several_and_a_refused_rename(dialog):
            for name in ("Typo", "Typo 2"):
                self._new_area(dialog, name)
                self._delete(dialog)
            self._item(dialog, "Main").setText(0, "Refused")
            self.assertFalse(dialog.flush_pending_save())
            self._item(dialog, "Refused").setText(0, "Main")
            self._click(dialog, "North")
            self._delete(dialog)

        for steps in (
            saved_between,
            in_one_save,
            deleted_last,
            under_an_area_deleted_next,
            several_and_a_refused_rename,
        ):
            with self.subTest(steps=steps.__name__):
                dialog, saves = self._refusing_dialog()
                steps(dialog)
                self.assertFalse(dialog.flush_pending_save())
                self.assertEqual(saves[-1], ([], saves[-1][1], ["area-2"]))
                self.assertEqual(
                    self._names(dialog), ["Main", "North", "South", "East"]
                )
                count = len(saves)
                dialog.btn_ok.click()
                self.assertFalse(dialog.isVisible())
                self.assertEqual(saves[count:], [])

    def test_a_refused_deletion_returns_everything_deleted_with_it(self):
        dialog, _saves = self._refusing_dialog()
        self._new_area(dialog, "Draft")
        self._item(dialog, "North").setText(0, "North wing")
        self._click(dialog, "North wing")
        self._click(dialog, "Draft", QtCore.Qt.KeyboardModifier.ControlModifier)
        self._delete(dialog)
        self.assertEqual(self._names(dialog), ["Main", "South", "East"])
        self.assertFalse(dialog.flush_pending_save())
        self.assertEqual(
            self._names(dialog), ["Main", "North wing", "South", "East", "Draft"]
        )
        dialog._save_controller.cancel()

    def test_a_stored_area_returns_under_the_new_area_it_was_moved_to(self):
        dialog, _saves = self._refusing_dialog()
        draft = self._new_area(dialog, "Wing")
        north = self._item(dialog, "North")
        dialog._take_item(north)
        draft.addChild(north)
        dialog.tree.expandAll()
        for name in ("North", "Wing"):
            self._click(dialog, name)
            self._delete(dialog)
        self.assertFalse(dialog.flush_pending_save())
        self.assertEqual(
            self._names(dialog), ["Main", "South", "East", "Wing", "North"]
        )
        self.assertEqual(self._item(dialog, "North").parent().text(0), "Wing")
        dialog._save_controller.cancel()

    def test_a_refused_deletion_puts_the_areas_back_and_keeps_the_typed_changes(self):
        warning = self._record_warnings()
        areas = [
            BidArea("area-1", "bid-1", "", "Main", 1),
            BidArea("area-5", "bid-1", "area-1", "Room A", 1),
            BidArea("area-6", "bid-1", "area-1", "Room B", 2),
            BidArea("area-2", "bid-1", "", "North", 2),
            BidArea("area-3", "bid-1", "", "South", 3),
        ]

        def refused(saves):
            def save(changes):
                saves.append(changes)
                return None if changes.deleted_uids else {}

            return {"save_fn": save}

        def failing(saves):
            def save(changes):
                saves.append(changes)
                if changes.deleted_uids:
                    raise _area_in_use()
                return {}

            return {"save_fn": save}

        def queued_and_refused(saves):
            def save(changes, completed):
                saves.append(changes)
                completed(not changes.deleted_uids, {})
                return True

            return {"save_async_fn": save}

        def not_queued(saves):
            def save(changes, completed):
                saves.append(changes)
                if changes.deleted_uids:
                    return False
                completed(True, {})
                return True

            return {"save_async_fn": save}

        def failing_to_queue(saves):
            def save(changes, completed):
                saves.append(changes)
                if changes.deleted_uids:
                    raise OSError
                completed(True, {})
                return True

            return {"save_async_fn": save}

        for outcome, messages in (
            (
                refused,
                ["Your change was not saved. The operation could not be completed."],
            ),
            (failing, [_AREA_IN_USE]),
            (queued_and_refused, []),
            (not_queued, []),
            (
                failing_to_queue,
                [_SAVE_STOPPED],
            ),
        ):
            with self.subTest(outcome=outcome.__name__):
                saves = []
                dialog, _saves = self._dialog(areas=areas, **outcome(saves))
                self._item(dialog, "Main").setText(0, "Main floor")
                self._click(dialog, "Room A")
                self._click(
                    dialog, "Room B", QtCore.Qt.KeyboardModifier.ControlModifier
                )
                self._click(dialog, "North", QtCore.Qt.KeyboardModifier.ControlModifier)
                self._delete(dialog)
                self.assertEqual(self._names(dialog), ["Main floor", "South"])
                dialog.flush_pending_save()
                self.assertEqual(
                    [shown.args[2] for shown in warning.call_args_list],
                    messages,
                )
                self.assertEqual(
                    self._names(dialog),
                    ["Main floor", "Room A", "Room B", "North", "South"],
                )
                self.assertEqual(
                    self._item(dialog, "Room B").parent().text(0), "Main floor"
                )
                self.assertTrue(dialog.btn_new.isEnabled())
                warning.reset_mock()
                dialog.btn_ok.click()
                self.app.processEvents()
                warning.assert_not_called()
                self.assertFalse(dialog.isVisible())
                self.assertEqual(
                    [save.deleted_uids for save in saves],
                    [["area-5", "area-6", "area-2"], []],
                )
                self.assertIn(
                    ("area-1", "Main floor"),
                    [(area.uid, area.name) for area in saves[1].updated],
                )

    def test_a_single_selected_area_behaves_as_before(self):
        dialog, saves = self._dialog()
        self._click(dialog, "North")
        question, _warning = self._delete(dialog)
        self.assertEqual(question.call_args.args[2], "Delete 1 item?")
        self.assertEqual(self._names(dialog), ["Main", "South", "East"])
        self.assertTrue(dialog.flush_pending_save())
        self.assertEqual(saves[0].deleted_uids, ["area-2"])

    def test_a_no_answer_deletes_nothing(self):
        dialog, _saves = self._dialog()
        dialog.tree.selectAll()
        self._delete(dialog, reply=QtWidgets.QMessageBox.StandardButton.No)
        self.assertEqual(len(self._names(dialog)), 4)
        self.assertFalse(dialog._save_controller.pending)


class BidAreasRefusedSaveCloseTests(unittest.TestCase):
    CLOSES = (
        (
            "escape",
            lambda dialog: QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape),
        ),
        ("title bar", lambda dialog: dialog.close()),
        ("cancel", lambda dialog: dialog.btn_cancel.click()),
    )

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        shown = patch("ost_visualizer.presentation.dialogs.areas_dialog.show_warning")
        self.warning = shown.start()
        self.addCleanup(shown.stop)
        self.saves = []
        self.running = []
        self.refused = True

    def _dialog(self, *, picker, queued):
        def save(changes):
            self.saves.append([area.name for area in changes.updated])
            return None if self.refused else {}

        def save_async(changes, completed):
            self.saves.append([area.name for area in changes.updated])
            self.running.append(completed)
            return True

        callbacks = {"save_async_fn": save_async} if queued else {"save_fn": save}
        areas = [BidArea("area-1", "bid-1", "", "Main", 1)]
        icons = _master_data_support_FakeIconProvider()
        if picker:
            dialog = _master_data_support_MasterBidAreaPickerDialog(
                icons, bid_areas=areas, **callbacks
            )
        else:
            dialog = _master_data_support_MasterBidAreasDialog(
                icons,
                bid_areas=areas,
                save_callbacks=BidAreasSaveCallbacks(**callbacks),
            )

        def close():
            dialog.cleanup()
            dialog.deleteLater()

        self.addCleanup(close)
        dialog.show()
        return dialog

    def _type(self, dialog, name):
        item = dialog.tree.topLevelItem(0)
        item.setText(0, name)
        dialog.tree.setCurrentItem(item)

    def _finish(self):
        self.running.pop()(not self.refused, None)

    def _cases(self):
        return [
            (picker, queued, name, close)
            for picker, queued in itertools.product((False, True), repeat=2)
            for name, close in self.CLOSES
            if picker or name != "cancel"
        ]

    @contextmanager
    def _case(self, picker, queued, name, close):
        with self.subTest(picker=picker, queued=queued, close=name):
            self.saves.clear()
            self.warning.reset_mock()
            self.refused = True
            yield self._dialog(picker=picker, queued=queued), queued, close

    def test_closing_after_a_refused_ok_discards_the_typed_change(self):
        for case in self._cases():
            with self._case(*case) as (dialog, queued, close):
                self._type(dialog, "Typed")
                dialog.accept()
                if queued:
                    self._finish()
                self.assertTrue(dialog.isVisible())
                told = self.warning.call_count
                close(dialog)
                self.assertFalse(dialog.isVisible())
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
                self.assertFalse(dialog.has_saved_changes())
                dialog.cleanup()
                self.assertEqual(self.saves, [["Typed"]])
                self.assertEqual(self.warning.call_count, told)

    def test_closing_discards_what_was_typed_after_the_refusal_too(self):
        for case in self._cases():
            with self._case(*case) as (dialog, queued, close):
                self._type(dialog, "Typed")
                dialog.flush_pending_save()
                if queued:
                    self._finish()
                self._type(dialog, "Typed later")
                self.assertTrue(dialog._save_controller.pending)
                close(dialog)
                self.assertFalse(dialog.isVisible())
                dialog.cleanup()
                self.assertEqual(self.saves, [["Typed"]])

    def test_closing_a_disabled_window_after_a_refusal_works(self):
        for case in self._cases():
            with self._case(*case) as (dialog, queued, close):
                self._type(dialog, "Typed")
                dialog.accept()
                if queued:
                    self._finish()
                dialog.set_interactive(False)
                close(dialog)
                self.assertFalse(dialog.isVisible())
                self.assertEqual(self.saves, [["Typed"]])

    def test_ok_after_a_refusal_tries_again_and_stays_open_while_refused(self):
        for case in self._cases():
            with self._case(*case) as (dialog, queued, _close):
                self._type(dialog, "Typed")
                for attempt, refused in enumerate((True, True, False), start=1):
                    self.refused = refused
                    dialog.accept()
                    if queued:
                        self._finish()
                    else:
                        self.assertEqual(self.warning.call_count, min(attempt, 2))
                    self.assertEqual(self.saves, [["Typed"]] * attempt)
                    self.assertEqual(dialog.isVisible(), refused)
                self.assertTrue(dialog.has_saved_changes())

    def test_a_save_before_the_refusal_stays_known_to_the_caller(self):
        for case in self._cases():
            with self._case(*case) as (dialog, queued, close):
                for name, refused in (("Stored", False), ("Typed", True)):
                    self.refused = refused
                    self._type(dialog, name)
                    dialog.flush_pending_save()
                    if queued:
                        self._finish()
                close(dialog)
                self.assertFalse(dialog.isVisible())
                self.assertTrue(dialog.has_saved_changes())
                self.assertEqual(self.saves, [["Stored"], ["Typed"]])

    def test_closing_without_a_refusal_before_still_saves_first(self):
        for case in self._cases():
            with self._case(*case) as (dialog, queued, close):
                for name, refused in (("Refused", True), ("Stored", False)):
                    self.refused = refused
                    self._type(dialog, name)
                    dialog.flush_pending_save()
                    if queued:
                        self._finish()
                self.refused = True
                self._type(dialog, "Typed")
                close(dialog)
                if queued:
                    self._finish()
                self.assertTrue(dialog.isVisible())
                self.assertEqual(self.saves, [["Refused"], ["Stored"], ["Typed"]])
                close(dialog)
                self.assertFalse(dialog.isVisible())
                self.assertEqual(len(self.saves), 3)

    def test_the_first_close_stores_the_typed_change_once(self):
        for case in self._cases():
            with self._case(*case) as (dialog, queued, close):
                self.refused = False
                self._type(dialog, "Typed")
                close(dialog)
                if queued:
                    self._finish()
                self.assertFalse(dialog.isVisible())
                self.assertTrue(dialog.has_saved_changes())
                dialog.cleanup()
                self.assertEqual(self.saves, [["Typed"]])
                self.warning.assert_not_called()

    def test_closing_while_a_repeated_save_runs_waits_for_its_end(self):
        for picker in (False, True):
            for refused_again in (False, True):
                with self.subTest(picker=picker, refused_again=refused_again):
                    self.saves.clear()
                    self.refused = True
                    dialog = self._dialog(picker=picker, queued=True)
                    self._type(dialog, "Typed")
                    dialog.accept()
                    self._finish()
                    dialog.accept()
                    dialog.close()
                    self.assertTrue(dialog.isVisible())
                    self.refused = refused_again
                    self._finish()
                    self.assertFalse(dialog.isVisible())
                    dialog.cleanup()
                    self.assertEqual(self.saves, [["Typed"]] * 2)
                    self.assertEqual(dialog.has_saved_changes(), not refused_again)
                    self.assertEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Rejected
                    )


class BidAreasDialogDeleteSelectionTests(unittest.TestCase):
    _dialog = BidAreasDialogMultiSelectDeleteTests._dialog
    _item = BidAreasDialogMultiSelectDeleteTests._item
    _click = BidAreasDialogMultiSelectDeleteTests._click
    _names = BidAreasDialogMultiSelectDeleteTests._names
    _delete = BidAreasDialogMultiSelectDeleteTests._delete
    HELPER = BidAreasDialogMultiSelectDeleteTests.HELPER

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def _current(self, dialog):
        item = dialog.tree.currentItem()
        return None if item is None else item.text(0)

    def test_the_next_area_is_selected_after_a_delete_or_none(self):
        dialog, _saves = self._dialog()
        self._click(dialog, "North")
        self._click(dialog, "South", QtCore.Qt.KeyboardModifier.ControlModifier)
        self._delete(dialog)
        self.assertEqual(self._current(dialog), "East")
        self.assertEqual(self._names(dialog, selected=True), ["East"])
        self._delete(dialog)
        self.assertEqual(self._current(dialog), "Main")
        self.assertEqual(self._names(dialog, selected=True), ["Main"])
        self._delete(dialog)
        self.assertEqual(self._names(dialog), [])
        self.assertIsNone(self._current(dialog))
        self.assertEqual(self._names(dialog, selected=True), [])

    def test_a_new_area_is_not_reported_as_deleted(self):
        areas = [
            BidArea("area-1", "bid-1", "", "Main", 1),
            BidArea("new_9", "bid-1", "", "Draft", 2),
        ]
        dialog, _saves = self._dialog(areas=areas)
        self._click(dialog, "Main")
        self._click(dialog, "Draft", QtCore.Qt.KeyboardModifier.ControlModifier)
        self._delete(dialog)
        self.assertEqual(dialog._deleted_uids, ["area-1"])

    def test_an_unnamed_area_in_use_is_named_empty(self):
        areas = [BidArea("area-1", "bid-1", "", "", 1)]
        dialog, _saves = self._dialog(areas=areas, used=("area-1",))
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        question, warning = self._delete(dialog)
        question.assert_not_called()
        self.assertEqual(
            warning.call_args.args[2],
            'Cannot delete "(empty)" because it is used by takeoffs.',
        )
