import os
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.domain.entities.layer import BidLayer
from ost_visualizer.presentation.components import (
    layers_sidebar as layers_sidebar_module,
)
from ost_visualizer.presentation.components.layers_sidebar import BidLayersSidebar
from ost_visualizer.presentation.texts import (
    LAYERS_SIDEBAR_MESSAGE_LAYER_ALREADY_EXISTS,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtTest import QTest

from ost_visualizer.presentation.texts import (
    LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER,
)
from tests.helpers.deletion_watch import DeletionWatch
from tests.presentation.dialogs.master_data_support import (
    _app as _master_data_support__app,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class LayersSidebarReactivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_hidden_layer_refresh_preserves_logical_scroll_region(self):
        for change in ("rename", "insert_before", "reorder", "delete_current", "empty"):
            with self.subTest(change=change):
                sidebar = BidLayersSidebar(None)

                def layers(ids):
                    return [
                        BidLayer(
                            uid=str(uid),
                            bid_uid="bid",
                            name=f"Layer {uid}",
                            show=True,
                            sequence=rank,
                        )
                        for rank, uid in enumerate(ids)
                    ]

                try:
                    sidebar.resize(300, 250)
                    sidebar.load_layers(layers(range(80)))
                    sidebar.show()
                    self.app.processEvents()
                    sidebar.table.setCurrentItem(sidebar.table.topLevelItem(40))
                    sidebar.table.verticalScrollBar().setValue(30)
                    self.app.processEvents()
                    top = sidebar.table.itemAt(1, 1)
                    anchor_uid = sidebar.get_layers()[
                        sidebar.table.indexOfTopLevelItem(top)
                    ].uid
                    sidebar.hide()
                    ids = list(range(80))
                    if change == "insert_before":
                        ids = list(range(100, 110)) + ids
                    elif change == "reorder":
                        ids = ids[10:] + ids[:10]
                    elif change == "delete_current":
                        ids.remove(40)
                    elif change == "empty":
                        ids = []
                    refreshed = layers(ids)
                    for layer in refreshed:
                        layer.name = "Updated " + layer.uid
                    with patch.object(
                        sidebar, "load_layers", wraps=sidebar.load_layers
                    ) as reload:
                        sidebar.load_layers(refreshed)
                        sidebar.show()
                        self.app.processEvents()
                        self.assertEqual(reload.call_count, 1)
                    if change == "empty":
                        self.assertEqual(sidebar.table.topLevelItemCount(), 0)
                        self.assertFalse(sidebar._delete_btn.isEnabled())
                    else:
                        top = sidebar.table.itemAt(1, 1)
                        self.assertIsNotNone(top)
                        self.assertEqual(
                            sidebar.get_layers()[
                                sidebar.table.indexOfTopLevelItem(top)
                            ].uid,
                            anchor_uid,
                        )
                        self.assertEqual(top.text(1), "Updated " + anchor_uid)
                    if change in ("delete_current", "empty"):
                        self.assertIsNone(sidebar._selected_uid)
                        self.assertEqual(sidebar.table.selectedItems(), [])
                    else:
                        self.assertEqual(sidebar._selected_uid, "40")
                        self.assertEqual(
                            sidebar.table.currentItem().text(1), "Updated 40"
                        )
                finally:
                    sidebar.close()
                    delete(sidebar)

    def test_explicit_new_layer_selection_still_reveals_its_result(self):
        sidebar = BidLayersSidebar(None)
        try:
            layers = [
                BidLayer(uid=str(i), bid_uid="bid", name=str(i), show=True, sequence=i)
                for i in range(80)
            ]
            sidebar.resize(300, 250)
            sidebar.load_layers(layers)
            sidebar.show()
            self.app.processEvents()
            sidebar.table.verticalScrollBar().setValue(30)
            sidebar.hide()
            sidebar.set_pending_selection("new")
            sidebar.load_layers(
                [
                    *layers,
                    BidLayer(
                        uid="new", bid_uid="bid", name="New", show=True, sequence=80
                    ),
                ]
            )
            self.app.processEvents()
            sidebar.show()
            self.app.processEvents()
            current = sidebar.table.currentItem()
            self.assertEqual(sidebar._selected_uid, "new")
            self.assertEqual(current.text(1), "New")
            self.assertGreater(sidebar.table.verticalScrollBar().value(), 30)
            self.assertTrue(
                sidebar.table.viewport()
                .rect()
                .intersects(sidebar.table.visualItemRect(current))
            )
        finally:
            sidebar.close()
            delete(sidebar)


class LayersSidebarInteractionTests(unittest.TestCase):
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

    def _click_checkbox(self, checkbox: QtWidgets.QCheckBox) -> None:
        QTest.mouseClick(checkbox, QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def test_layers_sidebar_checkbox_click_updates_visual_state_and_emits_once(self):
        sidebar = BidLayersSidebar(None)
        calls = []
        sidebar.load_layers([self._layer("layer-1", "Layer 1", 1, show=True)])
        sidebar.set_toggle_callback(lambda uid, show: calls.append((uid, show)))
        try:
            self._click_checkbox(sidebar._checkboxes[0])
            self.assertFalse(sidebar._checkboxes[0].isChecked())
            self.assertEqual(calls, [("layer-1", False)])
            self._click_checkbox(sidebar._checkboxes[0])
            self.assertTrue(sidebar._checkboxes[0].isChecked())
            self.assertEqual(calls, [("layer-1", False), ("layer-1", True)])
        finally:
            sidebar.close()
            sidebar.deleteLater()

    def test_selected_layer_uid_reports_only_a_loaded_selection(self):
        sidebar = BidLayersSidebar(None)
        sidebar.load_layers(
            [self._layer("layer-1", "Layer 1", 1), self._layer("layer-2", "Layer 2", 2)]
        )
        try:
            sidebar._selected_uid = None
            self.assertIsNone(sidebar.selected_layer_uid())
            sidebar._selected_uid = "layer-2"
            self.assertEqual(sidebar.selected_layer_uid(), "layer-2")
            sidebar._selected_uid = "gone"
            self.assertIsNone(sidebar.selected_layer_uid())
        finally:
            sidebar.close()
            sidebar.deleteLater()

    def test_layers_sidebar_toggle_is_gated_by_interactive_state_and_callback(self):
        sidebar = BidLayersSidebar(None)
        calls = []
        sidebar.load_layers([self._layer("layer-1", "Layer 1", 1, show=True)])
        try:
            # No callback registered yet: the click only changes the checkbox.
            self._click_checkbox(sidebar._checkboxes[0])
            self.assertEqual(calls, [])
            sidebar.set_toggle_callback(lambda uid, show: calls.append((uid, show)))
            sidebar.set_interactive(False)
            self.assertFalse(sidebar._checkboxes[0].isEnabled())
            sidebar._checkboxes[0].clicked.emit()
            self.assertEqual(calls, [])
            sidebar.set_interactive(True)
            self.assertTrue(sidebar._checkboxes[0].isEnabled())
            sidebar._checkboxes[0].clicked.emit()
            self.assertEqual(calls, [("layer-1", False)])
            # Programmatic visibility projection updates the checkbox silently.
            sidebar.set_layer_visible("layer-1", False)
            self.assertFalse(sidebar._checkboxes[0].isChecked())
            self.assertEqual(sidebar.get_layer_visibility("layer-1"), False)
            sidebar.set_all_layers_visible(True)
            self.assertEqual(sidebar.get_layer_visibility("layer-1"), True)
            sidebar.set_layer_visibilities({"layer-1": False, "missing": True})
            self.assertEqual(sidebar.get_layer_visibility("layer-1"), False)
            self.assertIsNone(sidebar.get_layer_visibility("missing"))
            self.assertEqual(calls, [("layer-1", False)])
        finally:
            sidebar.close()
            sidebar.deleteLater()

    def test_layers_sidebar_can_add_first_layer_after_last_layer_disappears(self):
        sidebar = BidLayersSidebar(None)
        sidebar.load_layers([self._layer("layer-1", "Layer 1", 1)])
        sidebar.set_interactive(True)
        sidebar.load_layers([])
        try:
            self.assertTrue(sidebar._add_btn.isEnabled())
            self.assertFalse(sidebar._select_all_btn.isEnabled())
            self.assertFalse(sidebar._unselect_all_btn.isEnabled())
            sidebar._add_btn.click()
            self.assertIsNotNone(sidebar._pending_new_item)
            self.assertEqual(sidebar._table.topLevelItemCount(), 1)
            self.assertEqual(sidebar._pending_new_after_sequence, 0)
            added = []
            sidebar.layer_added.connect(
                lambda name, sequence: added.append((name, sequence))
            )
            sidebar._pending_new_item.setText(1, "  First  ")
            self.assertEqual(added, [("First", 0)])
            self.assertIsNone(sidebar._pending_new_item)
            self.assertEqual(sidebar._table.topLevelItemCount(), 0)
        finally:
            sidebar.clear()
            sidebar.close()
            sidebar.deleteLater()

    def test_layers_sidebar_new_layer_is_added_after_selected_layer_unless_blank_or_duplicate(
        self,
    ):
        sidebar = BidLayersSidebar(None)
        sidebar.load_layers(
            [self._layer("layer-1", "Layer 1", 1), self._layer("layer-2", "Layer 2", 2)]
        )
        sidebar.set_interactive(True)
        added = []
        sidebar.layer_added.connect(
            lambda name, sequence: added.append((name, sequence))
        )
        try:
            sidebar.set_pending_selection("layer-1")
            sidebar._on_add_clicked()
            self.assertEqual(sidebar._pending_new_after_sequence, 1)
            pending = sidebar._pending_new_item
            with patch(
                "ost_visualizer.presentation.components.layers_sidebar.show_warning"
            ) as warning:
                pending.setText(1, "   ")
                self.assertEqual(added, [])
                self.assertIs(sidebar._pending_new_item, pending)
                pending.setText(1, " layer 2 ")
                self.assertEqual(added, [])
                self.assertIs(sidebar._pending_new_item, pending)
                self.assertEqual(warning.call_count, 1)
                self.assertEqual(
                    warning.call_args.args[1], LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER
                )
            pending.setText(1, "Layer 1b")
            self.assertEqual(added, [("Layer 1b", 1)])
            self.assertIsNone(sidebar._pending_new_item)
            self.assertEqual(sidebar._table.topLevelItemCount(), 2)
            sidebar.clear()
            sidebar.load_layers(
                [
                    self._layer("layer-1", "Layer 1", 1),
                    self._layer("layer-2", "Layer 2", 5),
                ]
            )
            sidebar._on_add_clicked()
            self.assertEqual(sidebar._pending_new_after_sequence, 5)
        finally:
            sidebar.clear()
            sidebar.close()
            sidebar.deleteLater()

    def test_layers_sidebar_reload_keeps_the_new_layer_and_the_earlier_selection(self):
        sidebar = BidLayersSidebar(None)
        layer = self._layer("layer-1", "Layer 1", 1)
        sidebar.load_layers([layer])
        sidebar.set_pending_selection(layer.uid)
        try:
            sidebar._on_add_clicked()
            self.assertIsNotNone(sidebar._pending_new_item)
            self.assertTrue(sidebar._pending_new_editor_connected)
            sidebar.load_layers([layer])
            self.assertIsNotNone(sidebar._pending_new_item)
            self.assertTrue(sidebar._pending_new_editor_connected)
            self.assertEqual(sidebar._table.topLevelItemCount(), 2)
            sidebar._on_editor_closed()
            self.assertIsNone(sidebar._pending_new_item)
            self.assertFalse(sidebar._pending_new_editor_connected)
            self.assertEqual(sidebar._selected_uid, layer.uid)
            self.assertEqual(sidebar._table.topLevelItemCount(), 1)
        finally:
            sidebar.clear()
            sidebar.close()
            sidebar.deleteLater()

    def test_layers_sidebar_inline_rename_rejects_blank_and_trims_name(self):
        sidebar = BidLayersSidebar(None)
        sidebar.load_layers([self._layer("layer-1", "Layer 1", 1)])
        renamed = []
        sidebar.layer_renamed.connect(
            lambda layer_uid, name: renamed.append((layer_uid, name))
        )
        item = sidebar._table.topLevelItem(0)
        try:
            item.setText(1, "   ")
            self.assertEqual(item.text(1), "Layer 1")
            self.assertEqual(renamed, [])
            item.setText(1, "  Renamed Layer  ")
            self.assertEqual(renamed, [("layer-1", "Renamed Layer")])
        finally:
            sidebar.close()
            sidebar.deleteLater()

    def test_layers_sidebar_inline_rename_rejects_duplicates_and_ignores_locked_rows(
        self,
    ):
        sidebar = BidLayersSidebar(None)
        locked = self._layer("layer-3", "Locked", 3)
        locked.is_locked = True
        template = self._layer("layer-4", "Template", 4)
        template.is_template = True
        sidebar.load_layers(
            [
                self._layer("layer-1", "Layer 1", 1),
                self._layer("layer-2", "Layer 2", 2),
                locked,
                template,
            ]
        )
        renamed = []
        sidebar.layer_renamed.connect(
            lambda layer_uid, name: renamed.append((layer_uid, name))
        )
        item = sidebar._table.topLevelItem(0)
        try:
            editable = QtCore.Qt.ItemFlag.ItemIsEditable
            self.assertTrue(item.flags() & editable)
            self.assertFalse(sidebar._table.topLevelItem(2).flags() & editable)
            self.assertFalse(sidebar._table.topLevelItem(3).flags() & editable)
            with patch(
                "ost_visualizer.presentation.components.layers_sidebar.show_warning"
            ) as warning:
                item.setText(1, " layer 2 ")
                self.assertEqual(warning.call_count, 1)
                self.assertEqual(
                    warning.call_args.args[1], LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER
                )
            self.assertEqual(item.text(1), "Layer 1")
            self.assertEqual(renamed, [])
            item.setText(1, "Layer 1")
            self.assertEqual(renamed, [])
            sidebar._table.topLevelItem(2).setText(1, "Changed")
            sidebar._table.topLevelItem(3).setText(1, "Changed")
            self.assertEqual(renamed, [])
        finally:
            sidebar.close()
            sidebar.deleteLater()

    def test_layers_sidebar_inline_rename_reverts_after_access_loss(self):
        sidebar = BidLayersSidebar(None)
        sidebar.load_layers([self._layer("layer-1", "Layer 1", 1)])
        renamed = []
        sidebar.layer_renamed.connect(
            lambda layer_uid, name: renamed.append((layer_uid, name))
        )
        item = sidebar._table.topLevelItem(0)
        try:
            sidebar.set_interactive(False)
            self.assertEqual(
                sidebar._table.editTriggers(),
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers,
            )
            item.setText(1, "Unauthorized rename")
            self.assertEqual(renamed, [])
            self.assertEqual(item.text(1), "Layer 1")
            sidebar.set_interactive(True)
            self.assertEqual(
                sidebar._table.editTriggers(),
                QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked,
            )
            item.setText(1, "Authorized rename")
            self.assertEqual(renamed, [("layer-1", "Authorized rename")])
        finally:
            sidebar.close()
            sidebar.deleteLater()

    def test_a_name_typed_when_the_list_closes_is_reported_lost(self):
        layers = [self._layer("1", "Old", 1), self._layer("2", "Other", 2)]

        def finish(sidebar, editor):
            delegate = sidebar.table.itemDelegate()
            delegate.commitData.emit(editor)
            delegate.closeEditor.emit(editor)

        for typed, lost in (("New", 1), ("Old", 0), ("  ", 0)):
            with self.subTest(typed=typed):
                sidebar = BidLayersSidebar(None)
                self.addCleanup(delete, sidebar)
                reported, renamed = [], []
                sidebar.typed_name_lost.connect(lambda r=reported: r.append(1))
                sidebar.layer_renamed.connect(lambda *args, r=renamed: r.append(1))
                sidebar.load_layers(layers)
                sidebar._start_edit(0)
                editor = sidebar.table.itemWidget(sidebar.table.currentItem(), 1)
                editor.setText(typed)
                sidebar.set_interactive(False)
                finish(sidebar, editor)
                self.assertEqual((len(reported), renamed), (lost, []))
                self.assertEqual(sidebar.table.topLevelItem(0).text(1), "Old")

    def test_a_new_layer_row_removed_by_closing_is_reported_lost(self):
        layers = [self._layer("1", "Old", 1)]
        for name, typed, end, lost in (
            ("close", "New", lambda sidebar: sidebar.set_interactive(False), 1),
            ("close empty", "", lambda sidebar: sidebar.set_interactive(False), 0),
            ("reload", "New", lambda sidebar: sidebar.load_layers(layers), 0),
            ("stay open", "New", lambda sidebar: sidebar.set_interactive(True), 0),
            ("user leaves", "New", lambda sidebar: sidebar._on_editor_closed(), 0),
        ):
            with self.subTest(name):
                sidebar = BidLayersSidebar(None)
                self.addCleanup(delete, sidebar)
                reported = []
                sidebar.typed_name_lost.connect(lambda r=reported: r.append(1))
                sidebar.load_layers(layers)
                sidebar.set_interactive(True)
                sidebar._on_add_clicked()
                sidebar.table.itemWidget(sidebar._pending_new_item, 1).setText(typed)
                end(sidebar)
                self.assertEqual(len(reported), lost)

    def test_layers_sidebar_access_loss_cancels_pending_new_layer_editor(self):
        sidebar = BidLayersSidebar(None)
        sidebar.load_layers([self._layer("layer-1", "Layer 1", 1)])
        added = []
        sidebar.layer_added.connect(
            lambda name, sequence: added.append((name, sequence))
        )
        try:
            sidebar._on_add_clicked()
            self.assertIsNotNone(sidebar._pending_new_item)
            sidebar.set_interactive(False)
            self.assertIsNone(sidebar._pending_new_item)
            self.assertFalse(sidebar._pending_new_editor_connected)
            self.assertEqual(sidebar._table.topLevelItemCount(), 1)
            self.assertFalse(sidebar._add_btn.isEnabled())
            self.assertEqual(added, [])
        finally:
            sidebar.close()
            sidebar.deleteLater()


class LayersSidebarCommentsNameTests(unittest.TestCase):
    _WARNING = "ost_visualizer.presentation.components.layers_sidebar.show_warning"

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def test_comments_is_always_taken_for_a_new_or_renamed_layer(self):
        sidebar = BidLayersSidebar(None)
        self.addCleanup(lambda: delete(sidebar))
        sidebar.load_layers([BidLayer("9", "7", "Walls", True, 1)])
        added, renamed = [], []
        sidebar.layer_added.connect(lambda name, seq: added.append(name))
        sidebar.layer_renamed.connect(lambda uid, name: renamed.append(name))
        with patch(self._WARNING) as warning:
            sidebar._on_add_clicked()
            sidebar._pending_new_item.setText(1, " Comments ")
        self.assertEqual(
            warning.call_args.args[1:3],
            (
                LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER,
                LAYERS_SIDEBAR_MESSAGE_LAYER_ALREADY_EXISTS.format(name="Comments"),
            ),
        )
        self.assertIs(warning.call_args.kwargs["validation"], True)
        sidebar._remove_pending_new_layer()
        with patch(self._WARNING) as warning:
            sidebar._table.topLevelItem(0).setText(1, "comments")
        self.assertEqual(
            warning.call_args.args[1:3],
            (
                LAYERS_SIDEBAR_TITLE_DUPLICATE_LAYER,
                LAYERS_SIDEBAR_MESSAGE_LAYER_ALREADY_EXISTS.format(name="comments"),
            ),
        )
        self.assertEqual(sidebar._table.topLevelItem(0).text(1), "Walls")
        self.assertEqual((added, renamed), ([], []))

    def test_an_unknown_layer_usage_deletes_nothing_and_asks_nothing(self):
        sidebar = BidLayersSidebar(None)
        self.addCleanup(lambda: delete(sidebar))
        sidebar.load_layers([BidLayer("9", "7", "Walls", True, 1)])
        sidebar._table.setCurrentItem(sidebar._table.topLevelItem(0))
        deleted = []
        sidebar.layer_deleted.connect(deleted.append)
        sidebar.layer_usage_refresh_requested.connect(
            lambda: sidebar.set_used_layer_uids(None)
        )
        with patch(
            "ost_visualizer.presentation.components.layers_sidebar.confirm_all_or_nothing_delete"
        ) as confirm:
            sidebar._on_delete_clicked()
        confirm.assert_not_called()
        self.assertEqual(deleted, [])


class LayersSidebarMultiSelectDeleteTests(unittest.TestCase):
    """Several layers can be selected (Ctrl+click, Shift+click, Ctrl+A, keyboard)
    and deleted in one action with one confirmation; any layer in use refuses
    the whole selection; template and locked layers are left out as today."""

    HELPER = "ost_visualizer.presentation.utils.messagebox"

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _sidebar(self, used=(), extra=()):
        sidebar = BidLayersSidebar(None)
        self.addCleanup(lambda: delete(sidebar))
        layers = [
            BidLayer(str(uid), "7", name, True, rank)
            for rank, (uid, name) in enumerate(
                ((1, "Walls"), (2, "Doors"), (3, "Roof"), (4, "Slab")), start=1
            )
        ] + list(extra)
        sidebar.load_layers(layers)
        sidebar.resize(260, 300)
        sidebar.show()
        self.app.processEvents()
        sidebar.layer_usage_refresh_requested.connect(
            lambda: sidebar.set_used_layer_uids(used)
        )
        self.single, self.many = [], []
        sidebar.layer_deleted.connect(self.single.append)
        sidebar.layers_deleted.connect(self.many.append)
        return sidebar

    def _click(self, sidebar, row, modifier=QtCore.Qt.KeyboardModifier.NoModifier):
        table = sidebar.table
        rect = table.visualItemRect(table.topLevelItem(row))
        QTest.mouseClick(
            table.viewport(), QtCore.Qt.MouseButton.LeftButton, modifier, rect.center()
        )
        self.app.processEvents()

    def _selected_rows(self, sidebar):
        table = sidebar.table
        return sorted(table.indexOfTopLevelItem(i) for i in table.selectedItems())

    def _delete(self, sidebar, reply=QtWidgets.QMessageBox.StandardButton.Yes):
        with (
            patch.object(
                QtWidgets.QMessageBox, "question", return_value=reply
            ) as question,
            patch(f"{self.HELPER}.show_warning") as warning,
        ):
            QTest.mouseClick(sidebar._delete_btn, QtCore.Qt.MouseButton.LeftButton)
            self.app.processEvents()
        return question, warning

    def test_every_selection_gesture_selects_several_layers(self):
        sidebar = self._sidebar()
        self._click(sidebar, 0)
        self._click(sidebar, 2, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self._selected_rows(sidebar), [0, 2])
        self._click(sidebar, 3, QtCore.Qt.KeyboardModifier.ShiftModifier)
        # Qt extends the range from the last clicked row and keeps the
        # Ctrl+clicked one.
        self.assertEqual(self._selected_rows(sidebar), [0, 2, 3])
        sidebar.table.setFocus()
        QTest.keyClick(
            sidebar.table,
            QtCore.Qt.Key.Key_A,
            QtCore.Qt.KeyboardModifier.ControlModifier,
        )
        self.assertEqual(self._selected_rows(sidebar), [0, 1, 2, 3])
        self._click(sidebar, 1)
        QTest.keyClick(
            sidebar.table,
            QtCore.Qt.Key.Key_Down,
            QtCore.Qt.KeyboardModifier.ShiftModifier,
        )
        self.assertEqual(self._selected_rows(sidebar), [1, 2])
        self.assertTrue(sidebar._delete_btn.isEnabled())
        self.assertFalse(sidebar._move_up_btn.isEnabled())
        self.assertFalse(sidebar._move_down_btn.isEnabled())

    def test_several_unused_layers_are_deleted_in_one_action(self):
        sidebar = self._sidebar()
        self._click(sidebar, 0)
        self._click(sidebar, 2, QtCore.Qt.KeyboardModifier.ControlModifier)
        self._click(sidebar, 3, QtCore.Qt.KeyboardModifier.ControlModifier)
        question, warning = self._delete(sidebar)
        question.assert_called_once()
        self.assertEqual(question.call_args.args[2], "Delete 3 items?")
        warning.assert_not_called()
        self.assertEqual(self.many, [["1", "3", "4"]])
        self.assertEqual(self.single, [])

    def test_a_layer_in_use_refuses_the_whole_selection(self):
        sidebar = self._sidebar(used={"3"})
        self._click(sidebar, 0)
        self._click(sidebar, 2, QtCore.Qt.KeyboardModifier.ControlModifier)
        question, warning = self._delete(sidebar)
        question.assert_not_called()
        self.assertEqual(
            warning.call_args.args[1:],
            ("Delete Layer", 'Cannot delete "Roof" because it is in use.'),
        )
        self.assertEqual((self.many, self.single), ([], []))

    def test_the_refusal_names_what_uses_each_layer(self):
        used = UsedItems({"1": "conditions and zones", "2": ""})
        for told in (used, UsedItems()):
            with self.subTest(told=told):
                sidebar = self._sidebar(used=told)
                sidebar.layer_usage_refresh_requested.connect(
                    lambda bar=sidebar: bar.set_used_layer_uids(used)
                )
                self._click(sidebar, 0)
                self._click(sidebar, 1, QtCore.Qt.KeyboardModifier.ShiftModifier)
                _question, warning = self._delete(sidebar)
                self.assertEqual(
                    warning.call_args.args[2],
                    'Cannot delete "Walls" because it is used by conditions and '
                    "zones.\n"
                    'Cannot delete "Doors" because it is in use.',
                )

    def test_all_layers_in_use_are_each_named(self):
        sidebar = self._sidebar(used={"1", "2"})
        self._click(sidebar, 0)
        self._click(sidebar, 1, QtCore.Qt.KeyboardModifier.ShiftModifier)
        question, warning = self._delete(sidebar)
        question.assert_not_called()
        self.assertEqual(
            warning.call_args.args[2],
            'Cannot delete "Walls" because it is in use.\n'
            'Cannot delete "Doors" because it is in use.',
        )
        self.assertEqual((self.many, self.single), ([], []))

    def test_template_and_locked_layers_are_left_out_as_today(self):
        template = BidLayer(
            "90", "7", "Comments", True, 5, is_template=True, is_locked=True
        )
        sidebar = self._sidebar(extra=[template])
        self._click(sidebar, 4)
        self.assertFalse(sidebar._delete_btn.isEnabled())
        self._click(sidebar, 0, QtCore.Qt.KeyboardModifier.ControlModifier)
        self._click(sidebar, 1, QtCore.Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(sidebar._delete_btn.isEnabled())
        question, _warning = self._delete(sidebar)
        self.assertEqual(question.call_args.args[2], "Delete 2 items?")
        self.assertEqual(self.many, [["1", "2"]])

    def test_a_single_selected_layer_behaves_as_before(self):
        sidebar = self._sidebar()
        self._click(sidebar, 1)
        question, _warning = self._delete(sidebar)
        self.assertEqual(question.call_args.args[2], "Delete 1 item?")
        self.assertEqual((self.single, self.many), (["2"], []))
        self.assertTrue(sidebar._move_up_btn.isEnabled())

    def test_a_no_answer_or_a_non_interactive_sidebar_deletes_nothing(self):
        sidebar = self._sidebar()
        self._click(sidebar, 0)
        self._click(sidebar, 1, QtCore.Qt.KeyboardModifier.ControlModifier)
        self._delete(sidebar, reply=QtWidgets.QMessageBox.StandardButton.No)
        sidebar.set_interactive(False)
        self.assertFalse(sidebar._delete_btn.isEnabled())
        with patch.object(QtWidgets.QMessageBox, "question") as question:
            sidebar._on_delete_clicked()
        question.assert_not_called()
        self.assertEqual((self.single, self.many), ([], []))

    def test_the_next_layer_is_chosen_after_a_removal(self):
        sidebar = self._sidebar()
        self.assertEqual(sidebar.uid_after_removal(["2", "3"]), "4")
        self.assertEqual(sidebar.uid_after_removal(["3", "4"]), "2")
        self.assertEqual(sidebar.uid_after_removal(["1", "2", "3", "4"]), None)
        self.assertEqual(sidebar.uid_after_removal([]), None)


class LayersSidebarDeleteEdgeTests(unittest.TestCase):
    """The next layer after a removal skips removed rows on both sides, and a
    template or a locked layer alone can be neither deleted nor moved."""

    _sidebar = LayersSidebarMultiSelectDeleteTests._sidebar
    _click = LayersSidebarMultiSelectDeleteTests._click

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_the_next_layer_skips_removed_rows_on_both_sides(self):
        sidebar = self._sidebar()
        self.assertEqual(sidebar.uid_after_removal(["1", "3"]), "4")
        self.assertEqual(sidebar.uid_after_removal(["2", "4"]), "3")
        self.assertEqual(sidebar.uid_after_removal(["2", "3", "4"]), "1")
        self.assertEqual(sidebar.uid_after_removal(["1"]), "2")

    def test_a_template_or_a_locked_layer_alone_is_not_deletable_or_movable(self):
        for label, layer in (
            ("template", BidLayer("90", "7", "Shared", True, 5, is_template=True)),
            ("locked", BidLayer("91", "7", "Fixed", True, 5, is_locked=True)),
        ):
            with self.subTest(label):
                sidebar = self._sidebar(extra=[layer])
                self._click(sidebar, 4)
                self.assertFalse(sidebar._delete_btn.isEnabled())
                self.assertFalse(sidebar._move_up_btn.isEnabled())
                self._click(sidebar, 3)
                self.assertTrue(sidebar._delete_btn.isEnabled())
                self.assertTrue(sidebar._move_up_btn.isEnabled())


class LayersSidebarRowActionTests(unittest.TestCase):
    _sidebar = LayersSidebarMultiSelectDeleteTests._sidebar
    _click = LayersSidebarMultiSelectDeleteTests._click
    _selected_rows = LayersSidebarMultiSelectDeleteTests._selected_rows
    BUTTONS = ("add", "delete", "select_all", "unselect_all", "move_up", "move_down")

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _enabled(self, sidebar):
        return [
            name
            for name in self.BUTTONS
            if getattr(sidebar, f"_{name}_btn").isEnabled()
        ]

    def _editor(self, sidebar):
        item = sidebar.table.currentItem()
        return sidebar.table.itemWidget(item, 1) if item else None

    def test_the_move_buttons_ask_for_one_step_in_their_direction(self):
        sidebar = self._sidebar()
        moved = []
        sidebar.layer_moved.connect(lambda uid, step: moved.append((uid, step)))
        self._click(sidebar, 1)
        sidebar._move_up_btn.click()
        sidebar._move_down_btn.click()
        self.assertEqual(moved, [("2", -1), ("2", 1)])
        self.assertEqual(
            (sidebar.get_neighbor_uid(-1), sidebar.get_neighbor_uid(1)), ("1", "3")
        )

    def test_the_show_buttons_ask_for_all_or_none(self):
        sidebar = self._sidebar()
        shown = []
        sidebar.layers_show_all.connect(shown.append)
        sidebar._select_all_btn.click()
        sidebar._unselect_all_btn.click()
        self.assertEqual(shown, [True, False])

    def test_a_new_layer_is_selected_by_the_first_reload_only(self):
        sidebar = self._sidebar()
        layers = sidebar.get_layers()
        sidebar.set_pending_selection("5")
        sidebar.load_layers([*layers, BidLayer("5", "7", "New", True, 5)])
        self.assertEqual(sidebar.selected_layer_uid(), "5")
        self._click(sidebar, 0)
        sidebar.load_layers([*layers, BidLayer("5", "7", "New", True, 5)])
        self.assertEqual(sidebar.selected_layer_uid(), "1")

    def test_visibility_reaches_the_rows_of_a_reloaded_list(self):
        sidebar = self._sidebar()
        sidebar.load_layers(sidebar.get_layers())
        sidebar.set_layer_visible("2", False)
        self.assertEqual(
            [sidebar.get_layer_visibility(uid) for uid in "1234"],
            [True, False, True, True],
        )
        self.assertFalse(sidebar._checkboxes[1].isChecked())
        self.assertEqual(
            [layer.show for layer in sidebar.get_layers()], [True, False, True, True]
        )
        self.assertEqual(len(sidebar._checkboxes), 4)
        toggled = []
        sidebar.set_toggle_callback(lambda *args: toggled.append(args))
        QTest.mouseClick(sidebar._checkboxes[1], QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(toggled, [("2", True)])
        sidebar.set_layer_visibilities({"3": False})
        self.assertFalse(sidebar.get_layers()[2].show)
        sidebar.set_all_layers_visible(False)
        self.assertFalse(any(layer.show for layer in sidebar.get_layers()))

    def test_leaving_a_new_layer_row_removes_it_and_returns_to_the_old_row(self):
        sidebar = self._sidebar()
        self._click(sidebar, 0)
        sidebar._on_add_clicked()
        editor = self._editor(sidebar)
        self.assertIsNotNone(editor)
        self.assertEqual(editor.text(), "")
        QTest.keyClicks(editor, "Typed")
        QTest.keyClick(editor, QtCore.Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertEqual(sidebar.table.topLevelItemCount(), 4)
        self.assertIsNone(sidebar._pending_new_item)
        self.assertEqual(self._selected_rows(sidebar), [0])
        self.assertEqual(sidebar.selected_layer_uid(), "1")
        self._click(sidebar, 2)
        sidebar.load_layers(sidebar.get_layers())
        self.assertEqual(sidebar.selected_layer_uid(), "3")

    def test_a_rename_after_a_refused_name_is_still_asked_for(self):
        sidebar = self._sidebar()
        renamed = []
        sidebar.layer_renamed.connect(lambda *args: renamed.append(args))
        item = sidebar.table.topLevelItem(0)
        with patch(
            "ost_visualizer.presentation.components.layers_sidebar.show_warning"
        ):
            item.setText(1, "Doors")
        item.setText(1, " Walls ")
        self.assertEqual(renamed, [])
        item.setText(1, "Outer walls")
        self.assertEqual(renamed, [("1", "Outer walls", "Walls")])

    def test_a_reloaded_list_is_shown_and_painted(self):
        sidebar = self._sidebar()
        sidebar.show_unread()
        self.assertTrue(sidebar.is_unread)
        self.assertEqual(sidebar.table.topLevelItemCount(), 0)
        sidebar.load_layers([BidLayer("1", "7", "Walls", True, 1)])
        self.assertFalse(sidebar.is_unread)
        self.assertTrue(sidebar.table.updatesEnabled())
        self._click(sidebar, 0)
        sidebar.load_layers(sidebar.get_layers())
        self.assertTrue(sidebar.table.hasAutoScroll())

    def test_the_move_buttons_follow_the_place_of_the_selected_layer(self):
        sidebar = self._sidebar()
        for row, up, down in (
            (0, False, True),
            (1, True, True),
            (2, True, True),
            (3, True, False),
        ):
            with self.subTest(row=row):
                sidebar.set_pending_selection(str(row + 1))
                self.assertEqual(self._selected_rows(sidebar), [row])
                self.assertEqual(sidebar._move_up_btn.isEnabled(), up)
                self.assertEqual(sidebar._move_down_btn.isEnabled(), down)
                self.assertEqual(sidebar.get_neighbor_uid(-1) is not None, up)
                self.assertEqual(sidebar.get_neighbor_uid(1) is not None, down)

    def test_a_list_closed_for_editing_stays_closed_after_a_reload(self):
        sidebar = self._sidebar()
        self._click(sidebar, 1)
        self.assertEqual(self._enabled(sidebar), list(self.BUTTONS))
        sidebar.set_interactive(False)
        self.assertEqual(self._enabled(sidebar), [])
        sidebar.load_layers(sidebar.get_layers())
        self.assertEqual(self._enabled(sidebar), [])
        self.assertFalse(any(box.isEnabled() for box in sidebar._checkboxes))

    def test_a_rename_that_changes_only_the_case_is_asked_for(self):
        sidebar = self._sidebar()
        renamed = []
        sidebar.layer_renamed.connect(lambda *args: renamed.append(args))
        with patch(
            "ost_visualizer.presentation.components.layers_sidebar.show_warning"
        ) as warning:
            sidebar.table.topLevelItem(0).setText(1, "WALLS")
        warning.assert_not_called()
        self.assertEqual(renamed, [("1", "WALLS", "Walls")])

    def test_no_layer_is_selected_while_a_new_one_is_typed(self):
        sidebar = self._sidebar()
        self._click(sidebar, 1)
        sidebar._on_add_clicked()
        self.assertIsNone(sidebar.selected_layer_uid())
        self.assertNotIn("move_up", self._enabled(sidebar))

    def test_a_reload_while_the_first_layer_is_typed_keeps_only_its_row(self):
        sidebar = self._sidebar()
        sidebar.load_layers([])
        sidebar._on_add_clicked()
        self.app.processEvents()
        sidebar.load_layers([])
        self.assertEqual(sidebar.table.topLevelItemCount(), 1)
        self.assertEqual(self._enabled(sidebar), ["add"])
        sidebar._on_editor_closed()
        self.assertEqual(sidebar.table.topLevelItemCount(), 0)

    def test_a_cleared_list_keeps_nothing_of_the_closed_bid(self):
        for wish in (None, "5"):
            with self.subTest(wish=wish):
                sidebar = self._sidebar()
                self._click(sidebar, 1)
                sidebar._on_add_clicked()
                if wish:
                    sidebar.set_pending_selection(wish)
                sidebar.clear()
                self.assertEqual(sidebar.table.topLevelItemCount(), 0)
                self.assertEqual(sidebar.get_layers(), [])
                self.assertEqual(self._enabled(sidebar), [])
                lost = []
                sidebar.typed_name_lost.connect(lambda r=lost: r.append(1))
                sidebar.load_layers(
                    [
                        BidLayer(uid, "8", f"Next {uid}", True, rank)
                        for rank, uid in enumerate(("2", "5"))
                    ]
                )
                self.assertEqual(lost, [])
                self.assertIsNone(sidebar.selected_layer_uid())
                sidebar._on_add_clicked()
                self.assertEqual(sidebar.table.topLevelItemCount(), 3)
        sidebar.show_unread()
        sidebar.clear()
        self.assertFalse(sidebar.is_unread)

    def test_the_buttons_stand_in_order_under_the_list_and_start_off(self):
        sidebar = BidLayersSidebar(None)
        self.addCleanup(delete, sidebar)
        buttons = [getattr(sidebar, f"_{name}_btn") for name in self.BUTTONS]
        self.assertEqual(self._enabled(sidebar), [])
        self.assertFalse(any(button.icon().isNull() for button in buttons))
        header = sidebar.table.headerItem()
        self.assertEqual([header.text(0), header.text(1)], ["Show", "Layer"])
        self.assertEqual(sidebar.table.columnCount(), 2)
        sidebar.resize(400, 300)
        sidebar.show()
        self.app.processEvents()
        places = [b.mapTo(sidebar, QtCore.QPoint(0, 0)) for b in buttons]
        lefts = [place.x() for place in places]
        self.assertEqual(lefts, sorted(set(lefts)))
        table = sidebar.table
        bottom = table.mapTo(sidebar, QtCore.QPoint(0, table.height())).y()
        self.assertTrue(all(place.y() >= bottom for place in places))

    def test_a_stored_name_with_outer_blanks_is_never_renamed_by_the_panel(self):
        sidebar = self._sidebar(extra=[BidLayer("5", "7", " Stairs ", True, 5)])
        renamed, lost = [], []
        sidebar.layer_renamed.connect(lambda *args: renamed.append(args))
        sidebar.typed_name_lost.connect(lambda: lost.append(True))
        item = sidebar.table.topLevelItem(4)
        with patch(
            "ost_visualizer.presentation.components.layers_sidebar.show_warning"
        ) as warning:
            for typed in ("", "doors"):
                item.setText(1, typed)
                self.assertEqual(item.text(1), " Stairs ")
        self.assertEqual(warning.call_count, 1)
        self.assertIs(warning.call_args.kwargs["validation"], True)
        self.assertEqual((renamed, lost), ([], []))
        sidebar.set_interactive(False)
        item.setText(1, "New")
        self.assertEqual(item.text(1), " Stairs ")
        self.assertEqual((renamed, lost), ([], [True]))

    def test_a_cleared_list_allows_nothing_and_loses_no_name_later(self):
        for adding in (False, True):
            with self.subTest(adding=adding):
                sidebar = self._sidebar()
                self._click(sidebar, 1)
                if adding:
                    sidebar._on_add_clicked()
                lost = []
                sidebar.typed_name_lost.connect(lambda r=lost: r.append(True))
                sidebar.clear()
                self.assertEqual(self._enabled(sidebar), [])
                self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
                sidebar.set_interactive(False)
                self.assertEqual(lost, [])

    def test_the_list_keeps_its_place_when_the_top_layer_is_deleted(self):
        sidebar = self._sidebar()
        layers = [BidLayer(str(uid), "7", str(uid), True, uid) for uid in range(80)]
        sidebar.load_layers(layers)
        self.app.processEvents()
        sidebar.table.verticalScrollBar().setValue(30)
        table = sidebar.table
        top = table.indexOfTopLevelItem(table.itemAt(1, 1))
        sidebar.load_layers([*layers[:top], *layers[top + 1 :]])
        self.app.processEvents()
        self.assertEqual(table.verticalScrollBar().value(), 30)

    def test_a_dropped_new_layer_is_told_only_when_it_has_a_name(self):
        for typed, told in (("Walls", [True]), (" ", []), (None, [])):
            with self.subTest(typed=typed):
                sidebar = self._sidebar()
                dropped = []
                sidebar.typed_name_dropped.connect(lambda d=dropped: d.append(True))
                sidebar.typed_name_lost.connect(lambda d=dropped: d.append("lost"))
                if typed is not None:
                    sidebar._on_add_clicked()
                    self._editor(sidebar).setText(typed)
                sidebar.drop_new_layer()
                sidebar.set_interactive(False)
                self.assertEqual(sidebar.table.topLevelItemCount(), 4)
                self.assertEqual(dropped, told)

    def test_a_new_layer_is_scrolled_into_view(self):
        layers = [BidLayer(str(uid), "7", str(uid), True, uid) for uid in range(80)]
        added = BidLayer("new", "7", "Roof", True, 80)
        for row, start in ((80, 30), (80, 0), (2, 60)):
            for known_first in (True, False):
                with self.subTest(row=row, start=start, known_first=known_first):
                    sidebar = self._sidebar()
                    sidebar.load_layers(layers)
                    self.app.processEvents()
                    table = sidebar.table
                    table.verticalScrollBar().setValue(start)
                    if known_first:
                        sidebar.set_pending_selection("new")
                    sidebar.load_layers([*layers[:row], added, *layers[row:]])
                    if not known_first:
                        sidebar.set_pending_selection("new")
                    self.app.processEvents()
                    shown = table.visualItemRect(table.topLevelItem(row))
                    self.assertTrue(table.viewport().rect().contains(shown.center()))
                    self.assertEqual(sidebar.selected_layer_uid(), "new")

    def test_a_refresh_without_the_awaited_layer_keeps_the_place_and_the_selection(
        self,
    ):
        layers = [BidLayer(str(uid), "7", str(uid), True, uid) for uid in range(80)]
        sidebar = self._sidebar()
        sidebar.load_layers(layers)
        self.app.processEvents()
        table = sidebar.table
        for top_row, scroll in ((0, 30), (1, 30)):
            with self.subTest(top_deleted=bool(top_row)):
                table.verticalScrollBar().setValue(scroll)
                sidebar.set_pending_selection("gone")
                top = table.indexOfTopLevelItem(table.itemAt(1, 1))
                sidebar.load_layers(
                    [*layers[:top], *layers[top + 1 :]] if top_row else layers
                )
                self.app.processEvents()
                self.assertEqual(table.verticalScrollBar().value(), scroll)
                self.assertIsNone(sidebar.selected_layer_uid())

    def test_add_pressed_again_keeps_one_new_row_and_its_field(self):
        sidebar = self._sidebar()
        sidebar._on_add_clicked()
        self._editor(sidebar).setText("Typed")
        sidebar._on_add_clicked()
        self.assertEqual(sidebar.table.topLevelItemCount(), 5)
        self.assertEqual(self._editor(sidebar).text(), "Typed")


class TypedLayerNameTests(unittest.TestCase):
    """A name being typed survives a refresh, or the user is told that it is lost."""

    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def load(self, sidebar, *, walls=True, bid="7", locked=False, name="Walls"):
        sidebar.load_layers(
            [
                BidLayer(uid, bid, text, True, rank, is_locked=locked)
                for rank, (uid, text) in enumerate(
                    (("1", name), ("2", "Doors"), ("3", "Roof")), 1
                )
                if walls or uid != "1"
            ]
        )

    def typing(self, kind, text=None):
        sidebar = BidLayersSidebar(None)
        self.addCleanup(delete, sidebar)
        self.addCleanup(sidebar.close)
        self.load(sidebar)
        sidebar.set_interactive(True)
        sidebar.resize(300, 300)
        sidebar.show()
        self.app.processEvents()
        told = []
        sidebar.typed_name_lost.connect(lambda: told.append("lost"))
        sidebar.typed_name_dropped.connect(lambda: told.append("dropped"))
        sidebar.layer_renamed.connect(lambda *args: told.append(args))
        sidebar.layer_added.connect(lambda *args: told.append(args))
        if kind == "new":
            sidebar.set_pending_selection("2")
            sidebar._on_add_clicked()
        else:
            sidebar._start_edit(0)
        if text is not None:
            self.editor(sidebar).setText(text)
        return sidebar, told

    def editor(self, sidebar):
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        editors = [
            editor
            for editor in sidebar.table.viewport().findChildren(QtWidgets.QLineEdit)
            if editor.isVisible()
        ]
        self.assertLessEqual(len(editors), 1)
        return editors[0] if editors else None

    def names(self, sidebar):
        table = sidebar.table
        return [
            table.topLevelItem(row).text(1) for row in range(table.topLevelItemCount())
        ]

    def test_a_name_barely_changed_before_the_refresh_keeps_the_name_first_shown(self):
        for typed in ("", " ", "Walls "):
            with self.subTest(typed=typed):
                sidebar, told = self.typing("rename", typed)
                self.load(sidebar, name="By Bob")
                self.assertEqual(self.editor(sidebar).text(), typed)
                self.editor(sidebar).setText("Walls 2")
                QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, [("1", "Walls 2", "Walls")])

    def test_the_name_of_one_layer_only_is_taken_over(self):
        sidebar, _told = self.typing("rename")
        sidebar.set_layer_name("1", "Oak")
        self.assertEqual(
            [layer.name for layer in sidebar.get_layers()], ["Oak", "Doors", "Roof"]
        )

    def test_an_earlier_layer_that_is_saved_meanwhile_does_not_end_the_typing(self):
        for kind, saved in (
            ("new", ("Half typed", 2)),
            ("rename", ("1", "Half typed", "Walls")),
        ):
            for column in (0, 1):
                with self.subTest(kind, column=column):
                    sidebar, told = self.typing(kind, "Half typed")
                    sidebar.table.setCurrentItem(sidebar.table.currentItem(), column)
                    sidebar.set_pending_selection("3")
                    self.load(sidebar)
                    self.app.processEvents()
                    self.assertEqual(told, [])
                    self.assertEqual(self.editor(sidebar).text(), "Half typed")
                    QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(told, [saved])

    def test_a_field_lives_until_its_taken_name_is_told_and_is_deleted_then(self):
        for kind in ("new", "rename"):
            for end in (
                self.load,
                BidLayersSidebar.clear,
                BidLayersSidebar.show_unread,
                BidLayersSidebar.close,
            ):
                with self.subTest(kind, end=end.__name__):
                    sidebar, told = self.typing(kind, "Doors")
                    editor = self.editor(sidebar)
                    watch = DeletionWatch(editor)

                    def meanwhile(*_args, panel=sidebar, end=end, watch=watch, **_kw):
                        end(panel)
                        watch.run_events_as_an_open_message()

                    with patch.object(
                        layers_sidebar_module, "show_warning", side_effect=meanwhile
                    ) as warning:
                        QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
                        self.app.processEvents()
                    warning.assert_called_once()
                    self.assertFalse(watch.deleted)
                    self.assertIsNone(self.editor(sidebar))
                    self.assertFalse(isValid(editor))
                    self.assertEqual(told, [])

    def test_a_name_typed_after_a_refresh_under_the_message_of_a_taken_name_is_saved(
        self,
    ):
        for kind, saved in (
            ("new", ("Walls 2", 3)),
            ("rename", ("1", "Walls 2", "Walls")),
        ):
            for refreshes in (0, 1, 2):
                with self.subTest(kind, refreshes=refreshes):
                    sidebar, told = self.typing(kind, "Doors")

                    def refresh(*_args, panel=sidebar, count=refreshes, **_kwargs):
                        for _refresh in range(count):
                            self.load(panel)

                    with (
                        patch(
                            "ost_visualizer.presentation.components.layers_sidebar.show_warning",
                            side_effect=refresh,
                        ) as warning,
                        patch("sys.excepthook") as unhandled,
                    ):
                        QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
                        self.app.processEvents()
                    warning.assert_called_once()
                    unhandled.assert_not_called()
                    self.assertIsNone(self.editor(sidebar))
                    self.assertEqual(self.names(sidebar), ["Walls", "Doors", "Roof"])
                    if kind == "new":
                        sidebar.set_pending_selection("3")
                        sidebar._on_add_clicked()
                    else:
                        sidebar._start_edit(0)
                    self.editor(sidebar).setText("Walls 2")
                    QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(told, [saved])

    def test_a_new_layer_is_told_once_when_the_right_to_edit_is_lost(self):
        def close(sidebar):
            sidebar.set_interactive(False)

        for text, lost in (("New", ["lost"]), ("  ", []), (None, [])):
            for later in (
                close,
                self.load,
                BidLayersSidebar.drop_new_layer,
                BidLayersSidebar.show_unread,
                BidLayersSidebar.clear,
            ):
                with self.subTest(text=text, later=later.__name__):
                    sidebar, told = self.typing("new", text)
                    close(sidebar)
                    self.assertEqual(told, lost)
                    self.assertIsNone(self.editor(sidebar))
                    self.assertEqual(self.names(sidebar), ["Walls", "Doors", "Roof"])
                    later(sidebar)
                    self.app.processEvents()
                    self.assertEqual(told, lost)

    def test_a_taken_name_is_not_told_again_when_the_right_is_lost_under_its_message(
        self,
    ):
        for kind in ("new", "rename"):
            with self.subTest(kind):
                sidebar, told = self.typing(kind, "Doors")
                with (
                    patch(
                        "ost_visualizer.presentation.components.layers_sidebar.show_warning",
                        side_effect=lambda *_args, panel=sidebar, **_kwargs: (
                            panel.set_interactive(False)
                        ),
                    ) as warning,
                    patch("sys.excepthook") as unhandled,
                ):
                    QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
                    self.app.processEvents()
                warning.assert_called_once()
                unhandled.assert_not_called()
                self.assertEqual(told, [])
                self.assertEqual(self.names(sidebar), ["Walls", "Doors", "Roof"])

    def test_a_kept_name_follows_its_layer_to_another_row(self):
        for key, requested in (
            (QtCore.Qt.Key.Key_Return, [("1", "New name", "Walls")]),
            (QtCore.Qt.Key.Key_Escape, []),
        ):
            with self.subTest(key=key):
                sidebar, told = self.typing("rename", "New name")
                rows = (("9", "By Bob"), ("3", "Roof"), ("1", "Walls"))
                sidebar.load_layers(
                    [
                        BidLayer(uid, "7", name, True, rank)
                        for rank, (uid, name) in enumerate(rows, 1)
                    ]
                )
                self.assertIs(
                    sidebar.table.currentItem(), sidebar.table.topLevelItem(2)
                )
                QTest.keyClick(self.editor(sidebar), key)
                self.app.processEvents()
                self.assertEqual(told, requested)

    def test_a_new_layer_is_kept_when_the_bid_gets_its_first_or_loses_its_last_layer(
        self,
    ):
        layer = BidLayer("9", "7", "By Bob", True, 1)
        for name, before, after in (("first", [], [layer]), ("last", [layer], [])):
            with self.subTest(name):
                sidebar, told = self.typing("new", "New name")
                sidebar._on_editor_closed()
                sidebar.load_layers(before)
                sidebar._on_add_clicked()
                self.editor(sidebar).setText("New name")
                sidebar.load_layers(after)
                self.assertEqual(self.editor(sidebar).text(), "New name")
                self.assertEqual(told, [])

    def test_a_shared_template_does_not_carry_a_new_layer_to_another_bid(self):
        sidebar, told = self.typing("new", "New name")
        sidebar._on_editor_closed()

        def layers(bid):
            return [
                BidLayer("1", bid, "Walls", True, 1),
                BidLayer("90", "0", "Shared", True, 2, is_template=True),
            ]

        sidebar.load_layers(layers("7"))
        sidebar._on_add_clicked()
        self.editor(sidebar).setText("New name")
        sidebar.load_layers(layers("8"))
        self.assertEqual(told, ["dropped"])
        self.assertIsNone(self.editor(sidebar))

    def test_a_refresh_keeps_the_field_the_text_and_the_cursor(self):
        for kind in ("new", "rename"):
            for text, anchor, cursor in (
                ("New \U0001f600 name", 2, 9),
                ("New \U0001f600 name", 9, 2),
                ("New name", 5, 5),
                ("New name", 0, 8),
                ("", 0, 0),
                (" ", 1, 1),
            ):
                with self.subTest(kind, text=text, anchor=anchor, cursor=cursor):
                    sidebar, told = self.typing(kind, text)
                    self.editor(sidebar).setSelection(anchor, cursor - anchor)
                    for _refresh in range(2):
                        self.load(sidebar)
                    editor = self.editor(sidebar)
                    self.assertEqual(editor.text(), text)
                    self.assertEqual(editor.cursorPosition(), cursor)
                    self.assertEqual(editor.selectionLength(), abs(cursor - anchor))
                    self.assertIs(self.app.focusWidget(), editor)
                    self.assertEqual(told, [])

    def test_a_kept_name_is_saved_by_enter_and_given_up_by_escape(self):
        for kind, saved in (
            ("new", ("New name", 2)),
            ("rename", ("1", "New name", "Walls")),
        ):
            for key, requested in (
                (QtCore.Qt.Key.Key_Return, [saved]),
                (QtCore.Qt.Key.Key_Escape, []),
            ):
                with self.subTest(kind, key=key):
                    sidebar, told = self.typing(kind, "New name")
                    self.load(sidebar, name="By Bob")
                    QTest.keyClick(self.editor(sidebar), key)
                    self.app.processEvents()
                    self.assertEqual(told, requested)
                    self.assertIsNone(self.editor(sidebar))
                    self.assertEqual(len(self.names(sidebar)), 3)
                    if not requested:
                        self.assertEqual(self.names(sidebar)[0], "By Bob")

    def test_a_name_typed_over_a_new_name_keeps_the_name_it_was_typed_for(self):
        sidebar, told = self.typing("rename", "New name")
        for name in ("By Bob", "By Eve"):
            self.load(sidebar, name=name)
        QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(told, [("1", "New name", "Walls")])

    def test_a_name_typed_after_the_new_name_was_seen_replaces_that_name(self):
        for typed in (None, "New name"):
            with self.subTest(typed=typed):
                sidebar, told = self.typing("rename", *filter(None, [typed]))
                self.load(sidebar, name="By Bob")
                if typed:
                    QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Escape)
                    self.app.processEvents()
                    sidebar._start_edit(0)
                self.assertEqual(self.editor(sidebar).text(), "By Bob")
                self.editor(sidebar).setText("Next")
                QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(told, [("1", "Next", "By Bob")])

    def test_a_refresh_by_the_save_itself_does_not_open_the_field_again(self):
        for kind, signal in (("new", "layer_added"), ("rename", "layer_renamed")):
            with self.subTest(kind):
                sidebar, told = self.typing(kind, "New name")
                getattr(sidebar, signal).connect(
                    lambda *_args, panel=sidebar: self.load(panel)
                )
                QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertIsNone(self.editor(sidebar))
                self.assertEqual(len(told), 1)
                self.assertEqual(self.names(sidebar), ["Walls", "Doors", "Roof"])

    def test_a_field_nobody_typed_in_shows_the_new_stored_name(self):
        sidebar, told = self.typing("rename")
        self.load(sidebar, name="By Bob")
        self.assertEqual(self.editor(sidebar).text(), "By Bob")
        self.assertEqual(self.editor(sidebar).selectedText(), "By Bob")
        QTest.keyClick(self.editor(sidebar), QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(told, [])

    def test_a_name_whose_layer_can_not_be_edited_any_more_is_told_once(self):
        cases = (
            ("deleted", {"walls": False}, "dropped"),
            ("locked", {"locked": True}, "dropped"),
            ("another bid", {"bid": "8"}, "dropped"),
            ("right lost", {}, "lost"),
        )
        for name, change, signal in cases:
            for text, lost in (("New", [signal]), ("  ", []), (None, [])):
                with self.subTest(name, text=text):
                    sidebar, told = self.typing("rename", text)
                    if name == "right lost":
                        sidebar.set_interactive(False)
                    self.load(sidebar, **change)
                    self.assertEqual(told, lost)
                    self.assertIsNone(self.editor(sidebar))
                    self.load(sidebar)
                    self.assertEqual(told, lost)

    def test_a_new_layer_never_moves_to_another_bid(self):
        sidebar, told = self.typing("new", "New name")
        self.load(sidebar, bid="8")
        self.assertEqual(told, ["dropped"])
        self.assertIsNone(self.editor(sidebar))
        self.assertEqual(self.names(sidebar), ["Walls", "Doors", "Roof"])

    def test_an_emptied_or_unread_panel_tells_once_that_the_name_is_lost(self):
        for end in (BidLayersSidebar.clear, BidLayersSidebar.show_unread):
            for kind in ("new", "rename"):
                for text, lost in (("New", ["dropped"]), ("  ", []), (None, [])):
                    with self.subTest(end.__name__, kind=kind, text=text):
                        sidebar, told = self.typing(kind, text)
                        end(sidebar)
                        end(sidebar)
                        self.assertEqual(self.names(sidebar), [])
                        self.load(sidebar)
                        self.app.processEvents()
                        self.assertEqual(told, lost)
                        self.assertIsNone(self.editor(sidebar))
