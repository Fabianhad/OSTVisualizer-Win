import itertools
import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from ost_visualizer.application.interfaces.i_window_icon_provider import (
    IWindowIconProvider,
)
from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.presentation.dialogs.layers_dialog import LayersDialog
from ost_visualizer.presentation.texts import (
    LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER,
    LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS,
    LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE,
    LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE,
    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
    LAYERS_DIALOG_TITLE_LAYERS,
    LAYERS_DIALOG_TITLE_MOVE_LAYER,
    LAYERS_DIALOG_TITLE_RENAME_LAYER,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore
from PySide6.QtTest import QTest
from shiboken6 import delete

from ost_visualizer.application.services.project_write_service import (
    BatchWriteResult,
    WriteReloadResult,
)
from ost_visualizer.presentation.dialogs.layers_dialog import (
    LayersDialogCallbacks,
    LayersDialogMode,
)
from ost_visualizer.presentation.texts import (
    LAYERS_DIALOG_HEADER_LAYER,
    LAYERS_DIALOG_HEADER_SHOW,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_CREATE_LAYER,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_RENAME_LAYER,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_UPDATE_LAYER_VISIBILITY,
    LAYERS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_LAYER_USAGE,
    LAYERS_DIALOG_TITLE_DELETE_LAYER,
    LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
    LAYERS_DIALOG_TITLE_LAYER_UPDATE,
    LAYERS_DIALOG_TITLE_NEW_LAYER,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterLayersDialog as _master_data_support_MasterLayersDialog,
    _app as _master_data_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _uncertain_save(told: str = "") -> RuntimeError:
    return RuntimeError(
        UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE + told
    )


def _database_write_rejected() -> RuntimeError:
    return RuntimeError("Database write rejected")


_LAYER_IN_USE = (
    'Cannot delete "Layer 2" because it is used by conditions in bid "Pier".'
)


def _layer_in_use() -> RuntimeError:
    return RuntimeError(_LAYER_IN_USE)


class LayersDialogRepeatedSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_layers_repeated_rename_reloads_exact_replacement(self):
        original = BidLayer(
            uid="1", bid_uid="7", name="Original", sequence=1, show=True
        )
        layers = [original]
        saved = []

        def rename(uid, name):
            self.assertEqual(uid, "1")
            layers[0] = replace(layers[0], name=name)
            saved.append(layers[0])
            return True

        dialog = LayersDialog(
            Mock(spec=IWindowIconProvider),
            make_workspace_state_model(),
            layers=layers,
            callbacks=LayersDialogCallbacks(
                reload_fn=lambda: layers, update_name_fn=rename
            ),
        )
        try:
            dialog.show()
            self.assertIs(dialog._layers[0], original)
            for name in ("Second", "Third"):
                previous = dialog._layers[0]
                dialog.tree.topLevelItem(0).setText(2, name)
                self.assertIsNot(dialog._layers[0], previous)
                self.assertIs(dialog._layers[0], layers[0])
                self.assertEqual(dialog._layers[0].name, name)
            self.assertEqual(len(saved), 2)
            self.assertEqual([layer.name for layer in saved], ["Second", "Third"])
            self.assertEqual(dialog.tree.topLevelItem(0).text(2), "Third")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


class LayersDialogInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def tearDown(self):
        self.app.processEvents()

    def _layer(
        self, uid: str, name: str, sequence: int, *, show: bool = True
    ) -> BidLayer:
        return BidLayer(
            uid=uid,
            bid_uid="bid-1",
            name=name,
            show=show,
            sequence=sequence,
        )

    def _default_layer(
        self, uid: str, name: str, sequence: int, *, show: bool = True
    ) -> BidLayer:
        return BidLayer(
            uid=uid,
            bid_uid="",
            name=name,
            show=show,
            sequence=sequence,
            is_template=True,
            is_locked=True,
        )

    def _click_checkbox(self, checkbox: QtWidgets.QCheckBox) -> None:
        QTest.mouseClick(checkbox, QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def test_layer_async_create_rejection_removes_provisional_row(self):
        async_calls = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[],
            callbacks=LayersDialogCallbacks(
                insert_fn=lambda _name, _sequence: self.fail(
                    "sync insert must not run"
                ),
                insert_async_fn=lambda name, sequence, _completed: (
                    async_calls.append((name, sequence)) or False
                ),
                reload_fn=list,
            ),
        )
        try:
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(2, "Layer 1")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 2)
            self.assertEqual(async_calls, [("Layer 1", 0)])
            self.assertEqual(dialog.tree.topLevelItemCount(), 0)
            self.assertIsNone(dialog._pending_new_item)
            self.assertTrue(dialog._is_interactive)
            self.assertTrue(dialog.btn_new.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layer_async_create_success_reloads_and_selects_created_uid(self):
        persisted = [self._layer("layer-1", "Layer 1", 1)]
        async_calls = []

        def insert_async(name, sequence, completed):
            async_calls.append((name, sequence))
            persisted.append(self._layer("layer-2", name, 2))
            completed(True, "layer-2")
            return True

        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=list(persisted),
            callbacks=LayersDialogCallbacks(
                insert_fn=lambda _name, _sequence: self.fail(
                    "sync insert must not run"
                ),
                insert_async_fn=insert_async,
                reload_fn=lambda: list(persisted),
            ),
        )
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            dialog._on_new()
            item = dialog.tree.currentItem()
            dialog.tree.blockSignals(True)
            item.setText(2, "Layer 2")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 2)
            self.assertEqual(async_calls, [("Layer 2", 1)])
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
            self.assertEqual(
                dialog.tree.currentItem().data(0, dialog._UID_ROLE), "layer-2"
            )
            self.assertIsNone(dialog._pending_new_item)
            self.assertTrue(dialog._is_interactive)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_select_mode_shows_select_and_cancel(self):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[self._layer("layer-1", "Layer 1", 1)],
        )
        try:
            button_texts = [
                button.text() for button in dialog.findChildren(QtWidgets.QPushButton)
            ]
            self.assertEqual(dialog.btn_select.text(), "Select")
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertIsNotNone(dialog.btn_cancel)
            self.assertEqual(dialog.btn_cancel.text(), "Cancel")
            self.assertEqual(
                button_texts,
                [
                    "Select",
                    "Cancel",
                    "Check All",
                    "Uncheck All",
                    "New",
                    "Delete",
                    "Move Up",
                    "Move Down",
                ],
            )
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            self.assertTrue(dialog.btn_select.isEnabled())
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.selected_name(), "Layer 1")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_interactivity_revocation_blocks_inline_writes(self):
        rename_calls = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[self._layer("layer-1", "Layer 1", 1)],
            callbacks=LayersDialogCallbacks(
                reload_fn=list,
                update_name_fn=lambda uid, name: (
                    rename_calls.append((uid, name)) or True
                ),
            ),
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.set_interactive(False)
            self.assertFalse(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            self.assertEqual(
                dialog.tree.editTriggers(),
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers,
            )
            dialog._set_item_text(item, "Renamed")
            dialog._on_item_changed(item, 2)
            self.assertEqual(item.text(2), "Layer 1")
            self.assertEqual(rename_calls, [])
            dialog._on_new()
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertIsNone(dialog._pending_new_item)
            dialog._on_show_changed("layer-1", False)
            self.assertTrue(dialog._layers[0].show)
            self.assertFalse(dialog._checkboxes[0].isEnabled())
            self.assertFalse(dialog.btn_new.isEnabled())
            self.assertFalse(dialog.btn_check_all.isEnabled())
            with patch(
                "ost_visualizer.presentation.dialogs.layers_dialog."
                "confirm_all_or_nothing_delete"
            ) as confirm_delete:
                dialog._on_delete()
            confirm_delete.assert_not_called()
            dialog.set_interactive(True)
            self.assertTrue(dialog._checkboxes[0].isEnabled())
            self.assertTrue(dialog.btn_new.isEnabled())
            self.assertTrue(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            self.assertEqual(
                dialog.tree.editTriggers(),
                QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked,
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_rename_rejects_duplicate_and_empty_names_without_write(self):
        rename_calls = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[
                self._layer("layer-1", "Layer 1", 1),
                self._layer("layer-2", "Layer 2", 2),
            ],
            callbacks=LayersDialogCallbacks(
                reload_fn=list,
                update_name_fn=lambda uid, name: (
                    rename_calls.append((uid, name)) or True
                ),
            ),
        )
        try:
            item = dialog.tree.topLevelItem(1)
            for typed, expect_warning in (("layer 1", True), ("   ", False)):
                dialog._set_item_text(item, typed)
                with patch(
                    "ost_visualizer.presentation.dialogs.layers_dialog.show_warning"
                ) as warning:
                    dialog._on_item_changed(item, 2)
                if expect_warning:
                    warning.assert_called_once_with(
                        dialog,
                        LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
                        "Layer layer 1 already exists.",
                        validation=True,
                    )
                else:
                    warning.assert_not_called()
                self.assertEqual(item.text(2), "Layer 2")
                self.assertEqual(rename_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_default_layers_dialog_shows_ok_only_for_close_action(self):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[self._default_layer("layer-1", "Layer 1", 1)],
            mode=LayersDialogMode.DEFAULT_LAYERS,
        )
        try:
            button_texts = [
                button.text() for button in dialog.findChildren(QtWidgets.QPushButton)
            ]
            self.assertEqual(dialog.btn_select.text(), "OK")
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertIsNone(dialog.btn_cancel)
            self.assertIn("OK", button_texts)
            self.assertNotIn("Select", button_texts)
            self.assertNotIn("Cancel", button_texts)
            self.assertEqual(
                button_texts,
                [
                    "OK",
                    "Check All",
                    "Uncheck All",
                    "New",
                    "Delete",
                    "Move Up",
                    "Move Down",
                ],
            )
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_default_layers_dialog_allows_template_layer_management(self):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[
                self._default_layer("default-1", "Default 1", 1),
                self._default_layer("default-2", "Default 2", 2),
                self._layer("bid-layer-1", "Bid Layer", 3),
            ],
            mode=LayersDialogMode.DEFAULT_LAYERS,
        )
        try:
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
            default_item = dialog.tree.topLevelItem(0)
            self.assertTrue(default_item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
            dialog.tree.setCurrentItem(default_item)
            dialog._update_button_states()
            self.assertTrue(dialog.btn_delete.isEnabled())
            self.assertFalse(dialog.btn_move_up.isEnabled())
            self.assertTrue(dialog.btn_move_down.isEnabled())
            self.assertEqual(
                [
                    dialog.tree.topLevelItem(row).text(2)
                    for row in range(dialog.tree.topLevelItemCount())
                ],
                ["Default 1", "Default 2"],
            )
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
            self.assertTrue(dialog.btn_move_up.isEnabled())
            self.assertFalse(dialog.btn_move_down.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_multi_delete_uses_batch_callback_once(self):
        delete_many_calls = []
        reload_calls = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[
                self._layer("layer-1", "Layer 1", 1),
                self._layer("layer-2", "Layer 2", 2),
            ],
            callbacks=LayersDialogCallbacks(
                reload_fn=lambda: reload_calls.append("reload") or [],
                delete_many_fn=lambda uids: (
                    delete_many_calls.append(list(uids))
                    or BatchWriteResult(
                        requested_uids=["layer-1", "layer-2"],
                        succeeded_uids=["layer-1", "layer-2"],
                        failed_uids=[],
                        reload_success=True,
                    )
                ),
            ),
        )
        try:
            for i in range(dialog.tree.topLevelItemCount()):
                dialog.tree.topLevelItem(i).setSelected(True)
            with (
                patch(
                    "ost_visualizer.presentation.dialogs.layers_dialog.confirm_all_or_nothing_delete",
                    return_value=True,
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.layers_dialog.show_warning"
                ) as warning,
            ):
                dialog._on_delete()
            self.assertEqual(delete_many_calls, [["layer-1", "layer-2"]])
            self.assertEqual(reload_calls, ["reload"])
            warning.assert_not_called()
            self.assertEqual(dialog.tree.topLevelItemCount(), 0)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_write_exceptions_report_once_and_restore_values(self):
        titles = {
            "rename": "Rename Layer",
            "visibility": "Layer Visibility",
            "all_visibility": "Layer Visibility",
            "move": "Move Layer",
        }
        fallbacks = {
            "rename": "Failed to rename layer.",
            "visibility": "Failed to update layer visibility.",
            "all_visibility": "Failed to update layer visibility.",
            "move": "Failed to move layer.",
        }
        for operation in ("rename", "visibility", "all_visibility", "move"):
            with self.subTest(operation=operation):
                layers = [
                    self._layer("1", "Original", 1),
                    self._layer("2", "Second", 2),
                ]
                writes = []

                def reject(*args, writes=writes):
                    writes.append(args)
                    raise _database_write_rejected()

                dialog = _master_data_support_MasterLayersDialog(
                    _master_data_support_FakeIconProvider(),
                    layers=layers,
                    callbacks=LayersDialogCallbacks(
                        reload_fn=lambda *, layers=layers: list(layers),
                        update_name_fn=reject,
                        update_show_fn=reject,
                        update_all_show_fn=reject,
                        move_fn=reject,
                    ),
                )
                try:
                    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
                    with patch(
                        "ost_visualizer.presentation.dialogs.layers_dialog.show_warning"
                    ) as warning:
                        if operation == "rename":
                            dialog.tree.topLevelItem(0).setText(2, "Unpersisted")
                        elif operation == "visibility":
                            dialog._checkboxes[0].click()
                        elif operation == "all_visibility":
                            dialog.btn_uncheck_all.click()
                        else:
                            dialog.btn_move_down.click()
                    self.assertEqual(len(writes), 1)
                    self.assertEqual(warning.call_count, 1)
                    self.assertEqual(
                        warning.call_args.args[1:3],
                        (titles[operation], fallbacks[operation]),
                    )
                    self.assertEqual(
                        str(warning.call_args.args[3]), "Database write rejected"
                    )
                    self.assertEqual(dialog.tree.topLevelItem(0).text(2), "Original")
                    self.assertEqual(
                        [box.isChecked() for box in dialog._checkboxes], [True, True]
                    )
                    self.assertEqual(
                        dialog.tree.currentItem().data(0, dialog._UID_ROLE), "1"
                    )
                    self.assertTrue(dialog.btn_select.isEnabled())
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_layer_write_failures_show_a_user_sentence_and_pass_the_error(self):
        locked = PermissionError(13, "sharing violation")
        locked.winerror = 32
        in_use = "The file is open in another program. Close it there and try again."
        fallbacks = {
            "rename": ("Rename Layer", "Failed to rename layer."),
            "visibility": (
                "Layer Visibility",
                "Failed to update layer visibility.",
            ),
            "all_visibility": (
                "Layer Visibility",
                "Failed to update layer visibility.",
            ),
            "move": ("Move Layer", "Failed to move layer."),
        }
        for operation, (title, fallback) in fallbacks.items():
            for error, expected in (
                (KeyError("Layer.UID"), fallback),
                (locked, in_use),
                (RuntimeError("BidLayers.UID 7 is not in bid 3"), fallback),
            ):
                with self.subTest(operation=operation, error=error):
                    layers = [
                        self._layer("1", "Original", 1),
                        self._layer("2", "Second", 2),
                    ]

                    def reject(*_args, error=error):
                        raise error

                    dialog = _master_data_support_MasterLayersDialog(
                        _master_data_support_FakeIconProvider(),
                        layers=layers,
                        callbacks=LayersDialogCallbacks(
                            reload_fn=lambda *, layers=layers: list(layers),
                            update_name_fn=reject,
                            update_show_fn=reject,
                            update_all_show_fn=reject,
                            move_fn=reject,
                        ),
                    )
                    try:
                        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
                        with patch(
                            "ost_visualizer.presentation.dialogs.layers_dialog."
                            "show_warning"
                        ) as warning:
                            if operation == "rename":
                                dialog.tree.topLevelItem(0).setText(2, "Unpersisted")
                            elif operation == "visibility":
                                dialog._checkboxes[0].click()
                            elif operation == "all_visibility":
                                dialog.btn_uncheck_all.click()
                            else:
                                dialog.btn_move_down.click()
                        warning.assert_called_once()
                        self.assertEqual(
                            warning.call_args.args[1:], (title, expected, error)
                        )
                    finally:
                        dialog.close()
                        dialog.cleanup()
                        dialog.deleteLater()

    def test_layers_dialog_bulk_visibility_completion_preserves_view_state(self):
        for success in (False, True):
            with self.subTest(success=success):
                layers = [self._layer(str(i), f"Layer {i}", i) for i in range(1, 61)]
                callbacks = []
                dialog = _master_data_support_MasterLayersDialog(
                    _master_data_support_FakeIconProvider(),
                    layers=layers,
                    callbacks=LayersDialogCallbacks(
                        reload_fn=lambda *, layers=layers: list(layers),
                        update_all_show_async_fn=lambda _show, completed, *, callbacks=callbacks: (
                            callbacks.append(completed) or True
                        ),
                    ),
                )
                try:
                    dialog.show()
                    self.app.processEvents()
                    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(30))
                    dialog.tree.topLevelItem(32).setSelected(True)
                    dialog.tree.verticalScrollBar().setValue(20)
                    scroll = dialog.tree.verticalScrollBar().value()
                    dialog.btn_uncheck_all.click()
                    self.assertFalse(dialog.btn_uncheck_all.isEnabled())
                    if success:
                        for layer in layers:
                            layer.show = False
                    callbacks.pop()(success)
                    self.app.processEvents()
                    self.assertEqual(
                        {
                            item.data(0, dialog._UID_ROLE)
                            for item in dialog.tree.selectedItems()
                        },
                        {"31", "33"},
                    )
                    self.assertEqual(
                        dialog.tree.currentItem().data(0, dialog._UID_ROLE), "31"
                    )
                    self.assertEqual(dialog.tree.verticalScrollBar().value(), scroll)
                    self.assertTrue(dialog.btn_delete.isEnabled())
                    self.assertFalse(dialog.btn_select.isEnabled())
                    self.assertEqual(
                        [box.isChecked() for box in dialog._checkboxes],
                        [not success] * 60,
                    )
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_layers_dialog_checkbox_refresh_preserves_surviving_selection_by_uid(self):
        layers = [self._layer(str(i), f"Layer {i}", i) for i in range(1, 5)]
        callbacks = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=layers,
            callbacks=LayersDialogCallbacks(
                reload_fn=lambda: list(layers),
                update_show_async_fn=lambda _uid, _show, completed: (
                    callbacks.append(completed) or True
                ),
            ),
        )
        try:
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
            dialog.tree.topLevelItem(2).setSelected(True)
            dialog._checkboxes[0].click()
            # The authoritative reload removes the current row and reorders survivors.
            layers[:] = [layers[3], layers[2], layers[0]]
            layers[-1].show = False
            callbacks.pop()(True)
            self.assertEqual(
                [
                    item.data(0, dialog._UID_ROLE)
                    for item in dialog.tree.selectedItems()
                ],
                ["3"],
            )
            self.assertIsNone(dialog.tree.currentItem())
            self.assertEqual(
                [
                    dialog.tree.topLevelItem(row).data(0, dialog._UID_ROLE)
                    for row in range(dialog.tree.topLevelItemCount())
                ],
                ["4", "3", "1"],
            )
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertFalse(dialog._checkboxes[-1].isChecked())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_checkbox_click_updates_state_and_visual_immediately(self):
        actual_show = {"layer-1": True}

        def update_show(layer_uid, show):
            actual_show[layer_uid] = bool(show)
            return True

        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[self._layer("layer-1", "Layer 1", 1, show=True)],
            callbacks=LayersDialogCallbacks(
                reload_fn=lambda: [self._layer("layer-1", "Layer 1", 1, show=True)],
                update_show_fn=update_show,
            ),
        )
        try:
            dialog.show()
            self.app.processEvents()
            checkbox = dialog._checkboxes[0]
            self._click_checkbox(checkbox)
            self.assertFalse(actual_show["layer-1"])
            self.assertFalse(checkbox.isChecked())
            self.assertFalse(dialog._layers[0].show)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_checkbox_repeated_clicks_alternate_cleanly(self):
        actual_show = {"layer-1": True}
        calls = []

        def update_show(layer_uid, show):
            calls.append((layer_uid, bool(show)))
            actual_show[layer_uid] = bool(show)
            return True

        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[self._layer("layer-1", "Layer 1", 1, show=True)],
            callbacks=LayersDialogCallbacks(
                reload_fn=lambda: [self._layer("layer-1", "Layer 1", 1, show=True)],
                update_show_fn=update_show,
            ),
        )
        try:
            dialog.show()
            self.app.processEvents()
            checkbox = dialog._checkboxes[0]
            observed = []
            for _ in range(3):
                self._click_checkbox(checkbox)
                observed.append((actual_show["layer-1"], checkbox.isChecked()))
            self.assertEqual(
                observed,
                [(False, False), (True, True), (False, False)],
            )
            self.assertEqual(
                calls,
                [
                    ("layer-1", False),
                    ("layer-1", True),
                    ("layer-1", False),
                ],
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_failed_batch_delete_deletes_nothing_and_warns(self):
        # Replaces test_layers_dialog_partial_batch_delete_reloads_and_warns:
        # the batch delete is all-or-nothing, so a refused member leaves every
        # layer in place and there is no partial-success message any more.
        reload_calls = []
        warnings = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[
                self._layer("layer-1", "Layer 1", 1),
                self._layer("layer-2", "Layer 2", 2),
            ],
            callbacks=LayersDialogCallbacks(
                reload_fn=lambda: reload_calls.append("reload") or [],
                delete_many_fn=lambda _uids: BatchWriteResult(
                    requested_uids=["layer-1", "layer-2"],
                    succeeded_uids=[],
                    failed_uids=["layer-1", "layer-2"],
                    reload_success=True,
                ),
            ),
        )
        try:
            for i in range(dialog.tree.topLevelItemCount()):
                dialog.tree.topLevelItem(i).setSelected(True)
            with (
                patch(
                    "ost_visualizer.presentation.dialogs.layers_dialog."
                    "confirm_all_or_nothing_delete",
                    return_value=True,
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.layers_dialog.show_warning",
                    side_effect=lambda *_args, **_options: warnings.append(_args),
                ),
            ):
                dialog._on_delete()
            self.assertEqual(reload_calls, [])
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
            self.assertEqual(
                warnings,
                [
                    (
                        dialog,
                        LAYERS_DIALOG_TITLE_DELETE_LAYER,
                        "Failed to delete layer.",
                    )
                ],
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_refresh_failure_warning_is_not_partial_delete(self):
        reload_calls = []
        warnings = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[
                self._layer("layer-1", "Layer 1", 1),
                self._layer("layer-2", "Layer 2", 2),
            ],
            callbacks=LayersDialogCallbacks(
                reload_fn=lambda: reload_calls.append("reload") or [],
                delete_many_fn=lambda _uids: BatchWriteResult(
                    requested_uids=["layer-1", "layer-2"],
                    succeeded_uids=["layer-1", "layer-2"],
                    failed_uids=[],
                    reload_success=False,
                ),
            ),
        )
        try:
            for i in range(dialog.tree.topLevelItemCount()):
                dialog.tree.topLevelItem(i).setSelected(True)
            with (
                patch(
                    "ost_visualizer.presentation.dialogs.layers_dialog."
                    "confirm_all_or_nothing_delete",
                    return_value=True,
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.layers_dialog.show_warning",
                    side_effect=lambda *_args, **_options: warnings.append(_args),
                ),
            ):
                dialog._on_delete()
            self.assertEqual(reload_calls, ["reload"])
            self.assertEqual(
                warnings,
                [
                    (
                        dialog,
                        LAYERS_DIALOG_TITLE_DELETE_LAYER,
                        "Layers were deleted, but the refresh failed.",
                    )
                ],
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_stale_selected_item_does_not_crash_button_update(self):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[self._layer("layer-1", "Layer 1", 1)],
        )
        try:
            item = dialog.tree.topLevelItem(0)
            dialog.tree.setCurrentItem(item)
            dialog._layers = []
            dialog._update_button_states()
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertFalse(dialog.btn_delete.isEnabled())
            self.assertFalse(dialog.btn_move_up.isEnabled())
            self.assertFalse(dialog.btn_move_down.isEnabled())
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_layers_dialog_pending_row_edited_while_locked_is_removed(self):
        insert_calls = []
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[self._layer("layer-1", "Layer 1", 1)],
            callbacks=LayersDialogCallbacks(
                insert_fn=lambda name, sequence: insert_calls.append((name, sequence)),
                reload_fn=list,
            ),
        )
        try:
            dialog._on_new()
            item = dialog._pending_new_item
            self.assertIsNotNone(item)
            dialog._is_interactive = False
            dialog.tree.blockSignals(True)
            item.setText(2, "Layer 2")
            dialog.tree.blockSignals(False)
            dialog._on_item_changed(item, 2)
            self.assertIsNone(dialog._pending_new_item)
            self.assertEqual(dialog.tree.topLevelItemCount(), 1)
            self.assertEqual(insert_calls, [])
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


class LayersDialogBuiltInDeleteTests(unittest.TestCase):
    """The writer refuses the locked built-in default layers (uids 1-4), so the
    dialog must not offer to delete them."""

    _DELETE_TITLE = "Delete Layer"

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def _template(
        self, uid: str, name: str, *, locked: bool = True, template: bool = True
    ) -> BidLayer:
        return BidLayer(
            uid=uid,
            bid_uid="",
            name=name,
            show=True,
            sequence=int(uid) if uid.isdigit() else 9,
            is_template=template,
            is_locked=locked,
        )

    def _dialog(self, layers, mode=LayersDialogMode.DEFAULT_LAYERS, **callbacks):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=layers,
            mode=mode,
            callbacks=LayersDialogCallbacks(**callbacks),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        self.addCleanup(dialog.close)
        return dialog

    def _select(self, dialog, *uids):
        dialog.tree.clearSelection()
        for row in range(dialog.tree.topLevelItemCount()):
            item = dialog.tree.topLevelItem(row)
            if item.data(0, dialog._UID_ROLE) in uids:
                item.setSelected(True)
        dialog._update_button_states()

    def test_each_locked_built_in_default_layer_cannot_be_deleted(self):
        layers = [self._template(str(uid), f"Built-in {uid}") for uid in range(1, 5)]
        dialog = self._dialog(layers)
        for uid in ("1", "2", "3", "4"):
            with self.subTest(uid=uid):
                self._select(dialog, uid)
                self.assertFalse(dialog.btn_delete.isEnabled())
        self._select(dialog, "1", "2", "3", "4")
        self.assertFalse(dialog.btn_delete.isEnabled())

    def test_other_default_layers_can_still_be_deleted(self):
        cases = (
            ("an app-created locked template", self._template("5", "Mine")),
            ("a locked template with a non-numeric uid", self._template("d-1", "D")),
            (
                "an unlocked template with a built-in uid",
                self._template("1", "U", locked=False),
            ),
        )
        for label, layer in cases:
            with self.subTest(label):
                dialog = self._dialog([layer])
                self._select(dialog, layer.uid)
                self.assertTrue(dialog.btn_delete.isEnabled())

    def test_bid_layers_mode_is_unchanged_for_a_layer_with_a_built_in_uid(self):
        bid_layer = BidLayer("1", "bid-1", "Bid layer", True, 1)
        dialog = self._dialog([bid_layer], mode=LayersDialogMode.SELECT)
        self._select(dialog, "1")
        self.assertTrue(dialog.btn_delete.isEnabled())

    def test_a_mixed_selection_enables_delete_but_only_sends_the_deletable_layers(self):
        deleted = []
        layers = [self._template("1", "Default"), self._template("7", "Custom")]
        dialog = self._dialog(
            layers,
            reload_fn=lambda: list(layers),
            delete_many_fn=lambda uids: (
                deleted.append(list(uids))
                or BatchWriteResult(
                    requested_uids=list(uids),
                    succeeded_uids=list(uids),
                    failed_uids=[],
                    reload_success=True,
                )
            ),
        )
        self._select(dialog, "1", "7")
        self.assertTrue(dialog.btn_delete.isEnabled())
        with patch(
            "ost_visualizer.presentation.dialogs.layers_dialog.confirm_all_or_nothing_delete",
            side_effect=lambda _parent, _title, _pairs, _used: True,
        ) as confirm:
            dialog._on_delete()
        self.assertEqual(confirm.call_args.args[2], [("Custom", "7")])
        self.assertEqual(deleted, [["7"]])

    def test_only_built_in_layers_selected_never_reaches_the_confirmation(self):
        layers = [self._template("2", "Annotation")]
        dialog = self._dialog(
            layers,
            delete_many_fn=lambda _uids: self.fail("a built-in layer was deleted"),
        )
        self._select(dialog, "2")
        with (
            patch(
                "ost_visualizer.presentation.dialogs.layers_dialog.confirm_all_or_nothing_delete"
            ) as confirm,
            patch(
                "ost_visualizer.presentation.dialogs.layers_dialog.show_warning"
            ) as warn,
        ):
            dialog._on_delete()
        confirm.assert_not_called()
        warn.assert_not_called()


class LayersDialogMatchesTheStoredLayersTests(unittest.TestCase):
    _WARNING = "ost_visualizer.presentation.dialogs.layers_dialog.show_warning"

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def _dialog(self, layers, **callbacks):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=layers,
            callbacks=LayersDialogCallbacks(
                **{"reload_fn": lambda: list(layers), **callbacks}
            ),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        self.addCleanup(dialog.close)
        return dialog

    def _own(self, uid, name, sequence):
        return BidLayer(uid, "7", name, True, sequence)

    def _shared(self, uid, name, sequence):
        return BidLayer(uid, "", name, True, sequence, is_template=True, is_locked=True)

    def test_hide_all_leaves_shared_rows_ticked_as_a_reload_shows_them(self):
        layers = [self._own("9", "Walls", 1), self._shared("100", "Grid", 2)]
        dialog = self._dialog(layers, update_all_show_fn=lambda _show: True)
        dialog.btn_uncheck_all.click()
        self.assertEqual([box.isChecked() for box in dialog._checkboxes], [False, True])
        self.assertEqual([layer.show for layer in dialog._layers], [False, True])
        dialog.btn_check_all.click()
        self.assertEqual([box.isChecked() for box in dialog._checkboxes], [True, True])

    def test_hide_all_refused_with_a_reason_shows_that_reason(self):
        layers = [self._shared("100", "Grid", 2)]
        refused = WriteReloadResult(
            None, False, False, user_message="This bid has no layers of its own."
        )
        dialog = self._dialog(layers, update_all_show_fn=lambda _show: refused)
        with patch(self._WARNING) as warning:
            dialog.btn_uncheck_all.click()
        warning.assert_called_once()
        self.assertEqual(
            warning.call_args.args[1:],
            ("Layer Visibility", "This bid has no layers of its own."),
        )
        self.assertEqual([box.isChecked() for box in dialog._checkboxes], [True])

    def test_a_single_toggle_refused_with_a_reason_shows_that_reason(self):
        layers = [self._own("9", "Walls", 1), self._shared("100", "Grid", 2)]
        refused = WriteReloadResult(
            None, False, False, user_message="This layer is shared."
        )
        dialog = self._dialog(layers, update_show_fn=lambda _uid, _show: refused)
        with patch(self._WARNING) as warning:
            dialog._checkboxes[1].click()
        warning.assert_called_once()
        self.assertEqual(
            warning.call_args.args[1:],
            ("Layer Visibility", "This layer is shared."),
        )
        self.assertEqual([box.isChecked() for box in dialog._checkboxes], [True, True])

    def test_a_move_onto_a_shared_neighbour_shows_the_move_text_not_the_raw_error(self):
        layers = [self._own("9", "Walls", 1), self._shared("100", "Survey", 2)]
        failure = RuntimeError(
            "BidLayers mutation targets do not belong to one authoritative bid."
        )

        def refuse(_uid, _neighbor):
            raise failure

        dialog = self._dialog(layers, move_fn=refuse)
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        with patch(self._WARNING) as warning:
            dialog.btn_move_down.click()
        warning.assert_called_once()
        self.assertEqual(
            warning.call_args.args[1:],
            (
                LAYERS_DIALOG_TITLE_MOVE_LAYER,
                LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER,
                failure,
            ),
        )

    def test_comments_is_always_taken_for_a_new_or_renamed_layer(self):
        layers = [self._own("9", "Walls", 1)]
        dialog = self._dialog(
            layers,
            insert_fn=lambda *_args: self.fail("Comments was created"),
            update_name_fn=lambda *_args: self.fail("a layer was renamed to Comments"),
        )
        for name in ("Comments", " comments "):
            with self.subTest(new=name), patch(self._WARNING) as warning:
                dialog._on_new()
                dialog._pending_new_item.setText(2, name)
                self.assertEqual(
                    warning.call_args.args[1:3],
                    (
                        LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
                        LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS.format(
                            name=name.strip()
                        ),
                    ),
                )
                self.assertIs(warning.call_args.kwargs["validation"], True)
                dialog._remove_pending_new_item()
        with patch(self._WARNING) as warning:
            dialog.tree.topLevelItem(0).setText(2, "COMMENTS")
        self.assertEqual(
            warning.call_args.args[1:3],
            (
                LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
                LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS.format(name="COMMENTS"),
            ),
        )
        self.assertEqual(dialog.tree.topLevelItem(0).text(2), "Walls")

    def test_a_committed_rename_or_move_whose_refresh_failed_is_not_reported_failed(
        self,
    ):
        stored = [self._own("9", "Walls", 1), self._own("10", "Roads", 2)]
        committed = WriteReloadResult(None, write_success=True, reload_success=False)

        def rename(uid, name):
            stored[0] = replace(stored[0], name=name)
            return committed

        dialog = self._dialog(
            stored, update_name_fn=rename, move_fn=lambda *_a: committed
        )
        with patch(self._WARNING) as warning:
            dialog.tree.topLevelItem(0).setText(2, "Walls 2")
        self.assertEqual(dialog.tree.topLevelItem(0).text(2), "Walls 2")
        self.assertEqual(
            warning.call_args.args[1:],
            (
                LAYERS_DIALOG_TITLE_RENAME_LAYER,
                LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE,
            ),
        )
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        with patch(self._WARNING) as warning:
            dialog.btn_move_down.click()
        self.assertEqual(
            warning.call_args.args[1:],
            (
                LAYERS_DIALOG_TITLE_MOVE_LAYER,
                LAYERS_DIALOG_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE,
            ),
        )


class LayersDialogAllOrNothingDeleteTests(unittest.TestCase):
    """The Layers dialog shares the sidebar rule: a layer in use among the
    selection refuses the whole delete before anything is written."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_a_layer_in_use_refuses_the_whole_selection(self):

        deletes = []

        def delete_many_fn(uids):
            return deletes.append(uids)

        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[
                BidLayer("layer-1", "bid-1", "Layer 1", True, 1),
                BidLayer("layer-2", "bid-1", "Layer 2", True, 2),
            ],
            callbacks=LayersDialogCallbacks(delete_many_fn=delete_many_fn),
            used_uids_fn=lambda: {"layer-2"},
        )
        try:
            dialog.tree.selectAll()
            with (
                patch.object(QtWidgets.QMessageBox, "question") as question,
                patch(
                    "ost_visualizer.presentation.utils.messagebox.show_warning"
                ) as warning,
            ):
                dialog._on_delete()
            question.assert_not_called()
            self.assertEqual(
                warning.call_args.args[1:],
                (
                    LAYERS_DIALOG_TITLE_DELETE_LAYER,
                    'Cannot delete "Layer 2" because it is in use.',
                ),
            )
            self.assertEqual(deletes, [])
            self.assertEqual(dialog.tree.topLevelItemCount(), 2)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_the_refusal_names_what_uses_the_layer(self):
        used = UsedItems({"layer-2": "highlights"})
        for sources in ({"used_uids": used}, {"used_uids_fn": lambda: used}):
            with self.subTest(sources=list(sources)):
                dialog = _master_data_support_MasterLayersDialog(
                    _master_data_support_FakeIconProvider(),
                    layers=[BidLayer("layer-2", "bid-1", "Layer 2", True, 2)],
                    callbacks=LayersDialogCallbacks(delete_many_fn=self.fail),
                    **sources,
                )
                try:
                    dialog.tree.selectAll()
                    with patch(
                        "ost_visualizer.presentation.utils.messagebox.show_warning"
                    ) as warning:
                        dialog._on_delete()
                    self.assertEqual(
                        warning.call_args.args[2],
                        'Cannot delete "Layer 2" because it is used by highlights.',
                    )
                finally:
                    dialog.close()
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_a_layer_taken_into_use_before_the_write_stays_in_the_list(self):
        def raise_in_use(_uids):
            raise _layer_in_use()

        def refuse_queued(_uids, completed):
            completed(False)
            return True

        for callbacks, messages in (
            (
                {"delete_many_fn": raise_in_use},
                [_LAYER_IN_USE],
            ),
            ({"delete_many_async_fn": refuse_queued}, []),
        ):
            with self.subTest(callbacks=list(callbacks)):
                dialog = _master_data_support_MasterLayersDialog(
                    _master_data_support_FakeIconProvider(),
                    layers=[
                        BidLayer("layer-1", "bid-1", "Layer 1", True, 1),
                        BidLayer("layer-2", "bid-1", "Layer 2", True, 2),
                    ],
                    callbacks=LayersDialogCallbacks(**callbacks),
                    used_uids_fn=set,
                )
                self.addCleanup(dialog.deleteLater)
                self.addCleanup(dialog.cleanup)
                dialog.tree.selectAll()
                with (
                    patch(
                        "ost_visualizer.presentation.dialogs.layers_dialog."
                        "confirm_all_or_nothing_delete",
                        return_value=True,
                    ),
                    patch(
                        "ost_visualizer.presentation.dialogs.layers_dialog.show_warning"
                    ) as warning,
                ):
                    dialog.btn_delete.click()
                self.assertEqual(
                    [shown.args[2] for shown in warning.call_args_list], messages
                )
                self.assertEqual(
                    [dialog.tree.topLevelItem(row).text(2) for row in range(2)],
                    ["Layer 1", "Layer 2"],
                )
                self.assertTrue(dialog.btn_delete.isEnabled())


class _StoredLayers:
    """Three stored layers; each write is recorded and changes the stored rows."""

    def __init__(self, *, queued=False):
        self.rows = [
            BidLayer(f"layer-{n}", "bid-1", f"Layer {n}", True, n) for n in (1, 2, 3)
        ]
        self.calls = []
        self.callbacks = []
        self.queued = queued

    def _write(self, call, change, value, completed):
        self.calls.append(call)
        if not self.queued:
            change()
            return value

        def answer(success):
            if success:
                change()
            completed(success, value if success else None)

        self.callbacks.append(answer)
        return True

    def insert(self, name, after, completed=None):
        return self._write(
            ("insert", name, after),
            lambda: self.rows.insert(
                after, BidLayer("layer-9", "bid-1", name, True, after + 1)
            ),
            "layer-9",
            completed,
        )

    def rename(self, uid, name, completed=None):
        def change():
            self.rows = [
                replace(row, name=name) if row.uid == uid else row for row in self.rows
            ]

        return self._write(("rename", uid, name), change, True, completed)

    def move(self, uid, neighbor, completed=None):
        def change():
            uids = [row.uid for row in self.rows]
            first, second = uids.index(uid), uids.index(neighbor)
            rows = self.rows
            rows[first], rows[second] = rows[second], rows[first]

        return self._write(("move", uid, neighbor), change, True, completed)

    def delete(self, uids, completed=None):
        def change():
            self.rows = [row for row in self.rows if row.uid not in uids]

        return self._write(("delete", *uids), change, True, completed)

    def show_all(self, show, completed=None):
        def change():
            self.rows = [replace(row, show=show) for row in self.rows]

        return self._write(("show all", show), change, True, completed)


class LayersDialogStoredRowsTests(unittest.TestCase):
    HELPER = "ost_visualizer.presentation.dialogs.layers_dialog"

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def setUp(self):
        patcher = patch(f"{self.HELPER}.show_warning")
        self.warning = patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog(
        self, stored, used_uids_fn=None, mode=LayersDialogMode.SELECT, **callbacks
    ):
        suffix = "_async_fn" if stored.queued else "_fn"
        writes = {
            f"insert{suffix}": stored.insert,
            f"update_name{suffix}": stored.rename,
            f"move{suffix}": stored.move,
            f"delete_many{suffix}": stored.delete,
            f"update_all_show{suffix}": stored.show_all,
            "reload_fn": lambda: list(stored.rows),
            **callbacks,
        }
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=list(stored.rows),
            used_uids_fn=used_uids_fn,
            mode=mode,
            callbacks=LayersDialogCallbacks(**writes),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def test_a_direct_save_that_raises_shows_the_reason_meant_for_the_user(self):
        def fail(*_args):
            raise _uncertain_save()

        def rename(dialog):
            dialog.tree.topLevelItem(1).setText(2, "Other")

        def move(dialog):
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            dialog._move_selected(1)

        for name, act in (
            ("insert_fn", lambda dialog: self._type_new(dialog, "New")),
            ("update_name_fn", rename),
            (
                "update_show_fn",
                lambda dialog: dialog._on_show_changed("layer-1", False),
            ),
            ("update_all_show_fn", lambda dialog: dialog._set_all_show(False)),
            ("move_fn", move),
        ):
            with self.subTest(callback=name):
                self.warning.reset_mock()
                act(self._dialog(_StoredLayers(), **{name: fail}))
                self.warning.assert_called_once()
                self.assertEqual(
                    self.warning.call_args.args[2],
                    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
                )

    def test_an_uncertain_save_closes_only_the_default_layers(self):
        def fail(*_args):
            raise _uncertain_save()

        def delete(dialog):
            self._select(dialog, 1)
            with patch(
                f"{self.HELPER}.confirm_all_or_nothing_delete", return_value=True
            ):
                self._click(dialog.btn_delete)

        def move(dialog):
            self._select(dialog, 0)
            self._click(dialog.btn_move_down)

        acts = {
            "insert_fn": lambda dialog: self._type_new(dialog, "Doors"),
            "update_name_fn": lambda dialog: dialog.tree.topLevelItem(1).setText(
                2, "Doors"
            ),
            "delete_many_fn": delete,
            "move_fn": move,
            "update_show_fn": lambda dialog: dialog._checkboxes[0].click(),
            "update_all_show_fn": lambda dialog: self._click(dialog.btn_uncheck_all),
        }
        for mode, (callback, act) in itertools.product(LayersDialogMode, acts.items()):
            with self.subTest(mode=mode, callback=callback):
                self.warning.reset_mock()
                stored = _StoredLayers()
                closes = mode == LayersDialogMode.DEFAULT_LAYERS
                stored.rows = [replace(row, is_template=closes) for row in stored.rows]
                reads = Mock(side_effect=lambda stored=stored: list(stored.rows))
                dialog = self._dialog(
                    stored, mode=mode, **{"reload_fn": reads, callback: fail}
                )
                act(dialog)
                self.warning.assert_called_once()
                self.assertEqual(
                    self.warning.call_args.args[2],
                    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
                )
                self.assertEqual(dialog.isVisible(), not closes)
                if closes:
                    reads.assert_not_called()

    def test_an_uncertain_save_that_was_stored_is_shown_in_the_layers_of_a_bid(self):
        def rename(dialog):
            dialog.tree.topLevelItem(1).setText(2, "Doors")

        def delete(dialog):
            self._select(dialog, 1)
            with patch(
                f"{self.HELPER}.confirm_all_or_nothing_delete", return_value=True
            ):
                self._click(dialog.btn_delete)

        for callback, write, act, names in (
            (
                "insert_fn",
                "insert",
                lambda dialog: self._type_new(dialog, "Doors"),
                ["Layer 1", "Doors", "Layer 2", "Layer 3"],
            ),
            ("update_name_fn", "rename", rename, ["Layer 1", "Doors", "Layer 3"]),
            ("delete_many_fn", "delete", delete, ["Layer 1", "Layer 3"]),
        ):
            with self.subTest(callback=callback):
                self.warning.reset_mock()
                stored = _StoredLayers()
                store = getattr(stored, write)

                def store_uncertainly(*args, store=store):
                    store(*args)
                    raise _uncertain_save()

                dialog = self._dialog(stored, **{callback: store_uncertainly})
                self._select(dialog, 0)
                act(dialog)
                self.warning.assert_called_once()
                self.assertEqual(
                    self.warning.call_args.args[2],
                    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
                )
                self.assertEqual(self._names(dialog), names)
                self.assertEqual([layer.name for layer in dialog._layers], names)

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _select(self, dialog, row):
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(row))

    def _names(self, dialog):
        return [
            dialog.tree.topLevelItem(row).text(2)
            for row in range(dialog.tree.topLevelItemCount())
        ]

    def _type_new(self, dialog, name, key=QtCore.Qt.Key.Key_Return):
        self._click(dialog.btn_new)
        editor = dialog.tree.viewport().findChild(QtWidgets.QLineEdit)
        editor.setText(name)
        QTest.keyClick(editor, key)
        self.app.processEvents()

    def test_a_typed_new_layer_is_inserted_after_the_selected_one(self):
        stored = _StoredLayers()
        dialog = self._dialog(stored)
        self._select(dialog, 0)
        self._type_new(dialog, "  Doors ")
        self.assertEqual(stored.calls, [("insert", "Doors", 1)])
        self.assertEqual(
            self._names(dialog), ["Layer 1", "Doors", "Layer 2", "Layer 3"]
        )
        self.assertEqual(dialog.tree.currentItem().text(2), "Doors")
        self._click(dialog.btn_select)
        self.assertEqual(dialog.selected_name(), "Doors")
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_a_new_layer_without_a_selection_goes_last(self):
        stored = _StoredLayers()
        dialog = self._dialog(stored)
        dialog.tree.clearSelection()
        self._type_new(dialog, "Doors")
        self.assertEqual(stored.calls, [("insert", "Doors", 3)])

    def test_escape_or_an_empty_name_takes_the_new_row_away(self):
        for name, key in (
            ("Doors", QtCore.Qt.Key.Key_Escape),
            ("  ", QtCore.Qt.Key.Key_Return),
        ):
            with self.subTest(key=key):
                stored = _StoredLayers()
                dialog = self._dialog(stored)
                self._select(dialog, 1)
                self._type_new(dialog, name, key)
                self.assertEqual(stored.calls, [])
                self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])
                self.assertEqual(dialog.tree.currentItem().text(2), "Layer 2")

    def test_a_new_layer_that_is_not_stored_is_told_and_taken_away(self):
        error = OSError("driver detail")

        def failing(_name, _after):
            raise error

        for insert, details in ((lambda _name, _after: None, ()), (failing, (error,))):
            with self.subTest(details=details):
                self.warning.reset_mock()
                dialog = self._dialog(_StoredLayers(), insert_fn=insert)
                self._type_new(dialog, "Doors")
                self.warning.assert_called_once_with(
                    dialog,
                    LAYERS_DIALOG_TITLE_NEW_LAYER,
                    LAYERS_DIALOG_MESSAGE_FAILED_TO_CREATE_LAYER,
                    *details,
                )
                self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])

    def test_the_move_buttons_swap_with_the_neighbour_and_keep_the_selection(self):
        for queued in (False, True):
            with self.subTest(queued=queued):
                stored = _StoredLayers(queued=queued)
                dialog = self._dialog(stored)
                states = []
                for row in range(3):
                    self._select(dialog, row)
                    states.append(
                        (
                            dialog.btn_move_up.isEnabled(),
                            dialog.btn_move_down.isEnabled(),
                        )
                    )
                self.assertEqual(states, [(False, True), (True, True), (True, False)])
                self._select(dialog, 1)
                for button, call, names in (
                    (
                        dialog.btn_move_down,
                        ("move", "layer-2", "layer-3"),
                        ["Layer 1", "Layer 3", "Layer 2"],
                    ),
                    (
                        dialog.btn_move_up,
                        ("move", "layer-2", "layer-3"),
                        ["Layer 1", "Layer 2", "Layer 3"],
                    ),
                ):
                    self._click(button)
                    if queued:
                        stored.callbacks.pop()(True)
                    self.assertEqual(stored.calls.pop(), call)
                    self.assertEqual(self._names(dialog), names)
                    self.assertEqual(dialog.tree.currentItem().text(2), "Layer 2")
                self.warning.assert_not_called()

    def test_a_refused_move_or_rename_is_told_and_shows_the_stored_rows(self):
        dialog = self._dialog(
            _StoredLayers(),
            move_fn=lambda _uid, _neighbor: False,
            update_name_fn=lambda _uid, _name: False,
        )
        self._select(dialog, 1)
        self._click(dialog.btn_move_up)
        self.warning.assert_called_once_with(
            dialog,
            LAYERS_DIALOG_TITLE_MOVE_LAYER,
            LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER,
        )
        self.warning.reset_mock()
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self.warning.assert_called_once_with(
            dialog,
            LAYERS_DIALOG_TITLE_RENAME_LAYER,
            LAYERS_DIALOG_MESSAGE_FAILED_TO_RENAME_LAYER,
        )
        self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])

    def test_a_queued_rename_locks_the_dialog_and_shows_the_answer(self):
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                stored = _StoredLayers(queued=True)
                dialog = self._dialog(stored)
                self._select(dialog, 1)
                dialog.tree.topLevelItem(1).setText(2, "Doors")
                self.assertEqual(stored.calls, [("rename", "layer-2", "Doors")])
                self.assertFalse(dialog.btn_new.isEnabled())
                self._click(dialog.btn_cancel)
                self.assertFalse(dialog.close())
                self.assertTrue(dialog.isVisible())
                stored.callbacks.pop()(accepted)
                self.assertEqual(
                    self._names(dialog),
                    ["Layer 1", "Doors" if accepted else "Layer 2", "Layer 3"],
                )
                self.assertEqual(dialog.tree.currentItem(), dialog.tree.topLevelItem(1))
                self.assertTrue(dialog.btn_new.isEnabled())
                self._click(dialog.btn_cancel)
                self.assertFalse(dialog.isVisible())
                self.assertEqual(dialog.selected_name(), "")

    def test_after_a_delete_the_next_layer_is_selected(self):
        for queued in (False, True):
            for row, selected in ((0, "Layer 2"), (2, "Layer 2")):
                with self.subTest(queued=queued, row=row):
                    stored = _StoredLayers(queued=queued)
                    callbacks = {}
                    if not queued:

                        def delete_many(uids, delete=stored.delete):
                            delete(uids)
                            return _Deleted()

                        callbacks["delete_many_fn"] = delete_many
                    dialog = self._dialog(stored, **callbacks)
                    self._select(dialog, row)
                    with patch(
                        f"{self.HELPER}.confirm_all_or_nothing_delete",
                        return_value=True,
                    ):
                        self._click(dialog.btn_delete)
                    if queued:
                        stored.callbacks.pop()(True)
                    self.assertEqual(stored.calls, [("delete", f"layer-{row + 1}")])
                    self.assertEqual(dialog.tree.topLevelItemCount(), 2)
                    self.assertEqual(dialog.tree.currentItem().text(2), selected)

    def test_a_delete_whose_usage_cannot_be_read_is_told_and_deletes_nothing(self):
        error = OSError("driver detail")

        def failing():
            raise error

        stored = _StoredLayers()
        dialog = self._dialog(stored, used_uids_fn=failing)
        self._select(dialog, 0)
        self._click(dialog.btn_delete)
        self.warning.assert_called_once_with(
            dialog,
            LAYERS_DIALOG_TITLE_DELETE_LAYER,
            LAYERS_DIALOG_MESSAGE_FAILED_TO_VALIDATE_LAYER_USAGE,
            error,
        )
        self.assertEqual(stored.calls, [])

    def test_a_rename_may_change_only_upper_and_lower_case(self):
        stored = _StoredLayers()
        dialog = self._dialog(stored)
        dialog.tree.topLevelItem(1).setText(2, "LAYER 2")
        self.warning.assert_not_called()
        self.assertEqual(stored.calls, [("rename", "layer-2", "LAYER 2")])
        self.assertEqual(self._names(dialog), ["Layer 1", "LAYER 2", "Layer 3"])

    def test_a_locked_and_a_shared_layer_cannot_be_renamed_moved_or_deleted(self):
        for fixed in ({"is_locked": True}, {"is_template": True, "bid_uid": ""}):
            with self.subTest(fixed=fixed):
                stored = _StoredLayers()
                stored.rows[1] = replace(stored.rows[1], **fixed)
                dialog = self._dialog(stored)
                for row, changeable in ((0, True), (1, False)):
                    self._select(dialog, row)
                    self.assertEqual(
                        bool(
                            dialog.tree.topLevelItem(row).flags()
                            & QtCore.Qt.ItemFlag.ItemIsEditable
                        ),
                        changeable,
                    )
                    self.assertEqual(dialog.btn_delete.isEnabled(), changeable)
                    self.assertEqual(dialog.btn_move_down.isEnabled(), changeable)
                    self.assertEqual(
                        dialog.btn_move_up.isEnabled(), changeable and row > 0
                    )
                    self.assertTrue(dialog.btn_select.isEnabled())
                dialog.tree.topLevelItem(1).setText(2, "Doors")
                self.assertEqual(stored.calls, [])

    def test_the_picked_layer_is_known_by_its_name_and_its_uid(self):
        dialog = self._dialog(_StoredLayers())
        self.assertEqual((dialog.selected_name(), dialog.selected_uid()), ("", ""))
        self._select(dialog, 1)
        self._click(dialog.btn_select)
        self.assertEqual(
            (dialog.selected_name(), dialog.selected_uid()), ("Layer 2", "layer-2")
        )

    def test_the_check_buttons_change_every_default_layer_shown(self):
        written = []
        layers = [
            replace(row, bid_uid="", is_template=True) for row in _StoredLayers().rows
        ]
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=layers,
            mode=LayersDialogMode.DEFAULT_LAYERS,
            callbacks=LayersDialogCallbacks(
                update_all_show_fn=lambda show: written.append(show) or True
            ),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        for button, shown in (
            (dialog.btn_uncheck_all, False),
            (dialog.btn_check_all, True),
        ):
            button.click()
            self.assertEqual(written.pop(), shown)
            self.assertEqual(
                [box.isChecked() for box in dialog._checkboxes], [shown] * 3
            )
            self.assertEqual([layer.show for layer in layers], [shown] * 3)

    def test_the_check_buttons_show_or_hide_every_layer(self):
        for queued in (False, True):
            with self.subTest(queued=queued):
                stored = _StoredLayers(queued=queued)
                dialog = self._dialog(stored)
                for button, shown in (
                    (dialog.btn_uncheck_all, False),
                    (dialog.btn_check_all, True),
                ):
                    self._click(button)
                    if queued:
                        stored.callbacks.pop()(True)
                    self.assertEqual(stored.calls.pop(), ("show all", shown))
                    self.assertEqual(
                        [box.isChecked() for box in dialog._checkboxes], [shown] * 3
                    )

    def test_a_queued_new_layer_is_selected_or_taken_away_by_the_answer(self):
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                stored = _StoredLayers(queued=True)
                dialog = self._dialog(stored)
                self._select(dialog, 1)
                self._type_new(dialog, "Doors")
                self.assertEqual(stored.calls, [("insert", "Doors", 2)])
                self.assertFalse(dialog.btn_new.isEnabled())
                stored.callbacks.pop()(accepted)
                self.assertEqual(
                    self._names(dialog),
                    ["Layer 1", "Layer 2", *["Doors"] * accepted, "Layer 3"],
                )
                self.assertEqual(
                    dialog.tree.currentItem().text(2),
                    "Doors" if accepted else "Layer 2",
                )
                self.assertTrue(dialog.btn_new.isEnabled())

    def test_a_queued_change_that_cannot_be_sent_is_told_and_taken_back(self):
        error = OSError("driver detail")

        def failing(*_args):
            raise error

        for name, change, title_count in (
            (
                "rename",
                lambda dialog: dialog.tree.topLevelItem(1).setText(2, "Doors"),
                1,
            ),
            ("show", lambda dialog: dialog._checkboxes[1].click(), 1),
            ("not sent", lambda dialog: dialog._checkboxes[1].click(), 0),
        ):
            with self.subTest(name=name):
                self.warning.reset_mock()
                submit = failing if title_count else lambda *_args: False
                dialog = self._dialog(
                    _StoredLayers(queued=True),
                    update_name_async_fn=submit,
                    update_show_async_fn=submit,
                )
                self._select(dialog, 1)
                change(dialog)
                self.assertEqual(self.warning.call_count, title_count)
                if title_count:
                    self.assertEqual(
                        self.warning.call_args.args,
                        (
                            dialog,
                            LAYERS_DIALOG_TITLE_LAYER_UPDATE,
                            MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
                            error,
                        ),
                    )
                self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])
                self.assertTrue(dialog._checkboxes[1].isChecked())
                self.assertTrue(dialog.btn_new.isEnabled())
                dialog.close()
                self.assertFalse(dialog.isVisible())

    def test_locking_takes_away_a_new_row_that_is_being_typed(self):
        stored = _StoredLayers()
        dialog = self._dialog(stored)
        self._select(dialog, 1)
        self._click(dialog.btn_new)
        self.assertEqual(dialog.tree.topLevelItemCount(), 4)
        dialog.set_interactive(False)
        self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])
        self.assertFalse(dialog.btn_new.isEnabled())
        self.assertFalse(any(box.isEnabled() for box in dialog._checkboxes))
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        dialog.set_interactive(True)
        self._type_new(dialog, "Doors")
        self.assertEqual([call[:2] for call in stored.calls], [("insert", "Doors")])

    def test_the_rows_are_numbered_under_named_columns_with_the_current_layer(self):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=_StoredLayers().rows,
            current_name=" layer 3 ",
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        header = dialog.tree.headerItem()
        self.assertEqual(
            [header.text(column) for column in range(dialog.tree.columnCount())],
            ["", LAYERS_DIALOG_HEADER_SHOW, LAYERS_DIALOG_HEADER_LAYER],
        )
        self.assertEqual(
            [
                [dialog.tree.topLevelItem(row).text(column) for column in range(3)]
                for row in range(3)
            ],
            [["1", "", "Layer 1"], ["2", "", "Layer 2"], ["3", "", "Layer 3"]],
        )
        for row, box in enumerate(dialog._checkboxes):
            cell = dialog.tree.itemWidget(dialog.tree.topLevelItem(row), 1)
            self.assertTrue(cell.isAncestorOf(box))
        self.assertEqual(dialog.tree.currentItem().text(2), "Layer 3")

    def test_a_refused_result_is_not_told_as_saved(self):
        refused = WriteReloadResult(None, write_success=False, reload_success=False)
        dialog = self._dialog(
            _StoredLayers(),
            update_name_fn=lambda _uid, _name: refused,
            move_fn=lambda _uid, _neighbor: refused,
        )
        self._select(dialog, 1)
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self._click(dialog.btn_move_up)
        self.assertEqual(
            [shown.args[2] for shown in self.warning.call_args_list],
            [
                LAYERS_DIALOG_MESSAGE_FAILED_TO_RENAME_LAYER,
                LAYERS_DIALOG_MESSAGE_FAILED_TO_MOVE_LAYER,
            ],
        )
        self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])

    def test_a_list_that_cannot_be_read_after_an_uncertain_save_is_told_too(self):
        def fail(*_args):
            raise _uncertain_save()

        dialog = self._dialog(
            _StoredLayers(), update_name_fn=fail, reload_fn=lambda: None
        )
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self.assertEqual(
            [shown.args[1:3] for shown in self.warning.call_args_list],
            [
                (
                    LAYERS_DIALOG_TITLE_RENAME_LAYER,
                    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
                ),
                (
                    LAYERS_DIALOG_TITLE_LAYERS,
                    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
                ),
            ],
        )
        self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])

    def test_an_unreadable_database_after_an_uncertain_save_is_told_once(self):
        told = " The data could not be read again, so what is shown may be out of date."

        def fail(*_args):
            raise _uncertain_save(told)

        dialog = self._dialog(
            _StoredLayers(),
            update_name_fn=fail,
            move_fn=fail,
            reload_fn=lambda: None,
        )
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self._select(dialog, 1)
        dialog._move_selected(1)
        self.assertEqual(
            [shown.args[1:3] for shown in self.warning.call_args_list],
            [
                (title, str(_uncertain_save(told)))
                for title in (
                    LAYERS_DIALOG_TITLE_RENAME_LAYER,
                    LAYERS_DIALOG_TITLE_MOVE_LAYER,
                )
            ],
        )
        self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])

    def test_every_button_can_be_used_again_after_a_queued_change(self):
        stored = _StoredLayers(queued=True)
        dialog = self._dialog(stored)
        self._select(dialog, 1)
        buttons = (
            dialog.btn_select,
            dialog.btn_check_all,
            dialog.btn_uncheck_all,
            dialog.btn_new,
            dialog.btn_delete,
            dialog.btn_move_up,
            dialog.btn_move_down,
        )
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self.assertEqual([button.isEnabled() for button in buttons], [False] * 7)
        stored.callbacks.pop()(True)
        self.assertEqual([button.isEnabled() for button in buttons], [True] * 7)

    def test_the_default_layers_window_offers_ok_again_after_a_lock(self):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=[],
            mode=LayersDialogMode.DEFAULT_LAYERS,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        for enabled in (False, True):
            dialog.set_interactive(enabled)
            self.assertEqual(dialog.btn_select.isEnabled(), enabled)

    def test_a_window_without_a_license_stays_locked(self):
        dialog = _master_data_support_MasterLayersDialog(
            _master_data_support_FakeIconProvider(),
            layers=_StoredLayers().rows,
            has_license=False,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        dialog.set_interactive(True)
        self.assertFalse(dialog.btn_new.isEnabled())

    def test_an_answer_after_the_window_is_gone_does_nothing(self):
        stored = _StoredLayers(queued=True)
        dialog = LayersDialog(
            Mock(),
            make_workspace_state_model(),
            layers=stored.rows,
            callbacks=LayersDialogCallbacks(
                update_name_async_fn=stored.rename, reload_fn=lambda: stored.rows
            ),
        )
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        delete(dialog)
        stored.callbacks.pop()(True)

    def test_a_new_layer_with_a_name_in_use_is_refused(self):
        stored = _StoredLayers()
        dialog = self._dialog(stored)
        self._type_new(dialog, " layer 2 ")
        self.assertEqual(
            self.warning.call_args.args[1:],
            (
                LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
                LAYERS_DIALOG_MESSAGE_LAYER_ALREADY_EXISTS.format(name="layer 2"),
            ),
        )
        self.assertEqual(stored.calls, [])
        self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])

    def test_hide_all_reaches_the_rows_after_a_shared_one(self):
        stored = _StoredLayers()
        stored.rows[0] = replace(
            stored.rows[0], bid_uid="", is_template=True, is_locked=True
        )
        dialog = self._dialog(stored, update_all_show_fn=lambda _show: True)
        self._click(dialog.btn_uncheck_all)
        self.assertEqual(
            [box.isChecked() for box in dialog._checkboxes], [True, False, False]
        )

    def test_a_second_new_layer_works_like_the_first(self):
        stored = _StoredLayers()
        dialog = self._dialog(stored)
        self._select(dialog, 2)
        self._type_new(dialog, "Doors")
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        self._type_new(dialog, "Roof", QtCore.Qt.Key.Key_Escape)
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        self.assertEqual(
            self._names(dialog), ["Layer 1", "Layer 2", "Layer 3", "Doors"]
        )
        self._type_new(dialog, "Roof")
        self.assertEqual([call[1] for call in stored.calls], ["Doors", "Roof"])

    def test_a_queued_delete_that_is_refused_gives_the_window_back(self):
        error = OSError("driver detail")

        def failing(*_args):
            raise error

        for name, submit, told in (
            ("refused", None, 0),
            ("cannot be sent", failing, 1),
            ("not sent", lambda *_args: False, 0),
        ):
            with self.subTest(name):
                self.warning.reset_mock()
                stored = _StoredLayers(queued=True)
                callbacks = {"delete_many_async_fn": submit} if submit else {}
                dialog = self._dialog(stored, **callbacks)
                self._select(dialog, 1)
                with patch(
                    f"{self.HELPER}.confirm_all_or_nothing_delete", return_value=True
                ):
                    dialog._on_delete()
                if submit is None:
                    stored.callbacks.pop()(False)
                self.assertEqual(self.warning.call_count, told)
                self.assertEqual(self._names(dialog), ["Layer 1", "Layer 2", "Layer 3"])
                self.assertTrue(dialog.btn_delete.isEnabled())

    def test_a_shared_layer_stays_fixed_after_a_lock_and_a_typed_row_stays(self):
        stored = _StoredLayers()
        stored.rows[1] = replace(stored.rows[1], is_template=True, bid_uid="")
        dialog = self._dialog(stored)
        for enabled in (False, True):
            dialog.set_interactive(enabled)
        self.assertEqual(
            [
                bool(
                    dialog.tree.topLevelItem(row).flags()
                    & QtCore.Qt.ItemFlag.ItemIsEditable
                )
                for row in range(3)
            ],
            [True, False, True],
        )
        self._click(dialog.btn_new)
        dialog.set_interactive(True)
        self.assertEqual(dialog.tree.topLevelItemCount(), 4)

    def test_a_refusal_without_a_reason_shows_the_general_text(self):
        refused = WriteReloadResult(None, write_success=False, reload_success=False)
        for change in (
            lambda dialog: dialog._checkboxes[1].click(),
            lambda dialog: dialog.btn_uncheck_all.click(),
        ):
            self.warning.reset_mock()
            dialog = self._dialog(
                _StoredLayers(),
                update_show_fn=lambda _uid, _show: refused,
                update_all_show_fn=lambda _show: refused,
            )
            change(dialog)
            self.assertEqual(
                self.warning.call_args.args[2],
                LAYERS_DIALOG_MESSAGE_FAILED_TO_UPDATE_LAYER_VISIBILITY,
            )

    def test_a_renamed_layer_whose_refresh_failed_is_picked_by_its_new_name(self):
        stored = _StoredLayers()

        def rename(uid, name):
            stored.rename(uid, name)
            return WriteReloadResult(None, write_success=True, reload_success=False)

        dialog = self._dialog(stored, update_name_fn=rename)
        self._select(dialog, 1)
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self._click(dialog.btn_select)
        self.assertEqual(dialog.selected_name(), "Doors")

    def test_another_error_keeps_the_default_layers_open(self):
        fail = Mock(side_effect=OSError("driver detail"))
        stored = _StoredLayers()
        stored.rows = [replace(row, is_template=True) for row in stored.rows]
        dialog = self._dialog(
            stored,
            mode=LayersDialogMode.DEFAULT_LAYERS,
            **{f"{name}_fn": fail for name in ("update_name", "update_all_show")},
        )
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self._click(dialog.btn_uncheck_all)
        self.assertEqual(fail.call_count, 2)
        self.assertTrue(dialog.isVisible())

    def test_only_an_uncertain_save_reads_the_layers_again(self):
        reads = []
        dialog = self._dialog(
            _StoredLayers(),
            update_name_fn=Mock(side_effect=OSError("driver detail")),
            reload_fn=lambda: reads.append(1),
        )
        dialog.tree.topLevelItem(1).setText(2, "Doors")
        self.assertEqual(reads, [])
        self.warning.assert_called_once()

    def test_a_double_click_on_a_name_starts_the_rename(self):
        stored = _StoredLayers()
        dialog = self._dialog(stored)
        index = dialog.tree.indexFromItem(dialog.tree.topLevelItem(1), 2)
        cell = dialog.tree.visualRect(index).center()
        for click in (QTest.mouseClick, QTest.mouseDClick):
            click(dialog.tree.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=cell)
        editor = dialog.tree.viewport().findChild(QtWidgets.QLineEdit)
        self.assertIsNotNone(editor)
        editor.setText("Doors")
        QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(stored.calls, [("rename", "layer-2", "Doors")])

    def test_an_answer_that_comes_while_the_window_is_locked_keeps_it_locked(self):
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                stored = _StoredLayers(queued=True)
                dialog = self._dialog(stored)
                self._click(dialog.btn_uncheck_all)
                dialog.set_interactive(False)
                stored.callbacks.pop()(accepted)
                self.assertFalse(any(box.isEnabled() for box in dialog._checkboxes))
                self.assertFalse(dialog.btn_new.isEnabled())
                dialog.set_interactive(True)
                self.assertTrue(all(box.isEnabled() for box in dialog._checkboxes))

    def test_moved_columns_are_back_when_the_window_opens_again(self):
        state = make_workspace_state_model()
        places = []
        for _ in range(2):
            dialog = LayersDialog(Mock(), state, layers=_StoredLayers().rows)
            self.addCleanup(dialog.deleteLater)
            self.addCleanup(dialog.cleanup)
            header = dialog.tree.header()
            self.assertTrue(header.sectionsMovable())
            places.append([header.logicalIndex(place) for place in range(3)])
            header.moveSection(2, 0)
            dialog.reject()
        self.assertEqual(places, [[0, 1, 2], [2, 0, 1]])


class _Deleted:
    any_success = True


class LayersDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = LayersDialog(Mock(), make_workspace_state_model())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(self, dialog, "Layers", [])
