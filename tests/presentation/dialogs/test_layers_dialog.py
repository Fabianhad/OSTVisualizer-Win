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
    LAYERS_DIALOG_TITLE_MOVE_LAYER,
    LAYERS_DIALOG_TITLE_RENAME_LAYER,
)
from tests.helpers.workspace_state import make_workspace_state_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore
from PySide6.QtTest import QTest

from ost_visualizer.application.services.project_write_service import (
    BatchWriteResult,
    WriteReloadResult,
)
from ost_visualizer.presentation.dialogs.layers_dialog import (
    LayersDialogCallbacks,
    LayersDialogMode,
)
from ost_visualizer.presentation.texts import (
    LAYERS_DIALOG_TITLE_DELETE_LAYER,
    LAYERS_DIALOG_TITLE_DUPLICATE_LAYER,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterLayersDialog as _master_data_support_MasterLayersDialog,
    _app as _master_data_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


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
