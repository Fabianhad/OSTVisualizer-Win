import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import delete

from ost_visualizer.presentation.dialogs.select_named_view_dialog import (
    SelectNamedViewDialog,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


def _ensure_app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class SelectNamedViewDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()

    def _click(self, dialog, button):
        dialog.findChild(QtWidgets.QDialogButtonBox).button(button).click()

    def test_named_view_combo_is_editable_with_contains_completion(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Page A", "Office Ceiling"),
                ("nv-2", "p2", "Page B", "Lobby Wall"),
            ]
        )
        self.addCleanup(delete, dialog)
        combo = dialog._named_view_combo
        completer = combo.completer()
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())],
            ["Office Ceiling (Page A)", "Lobby Wall (Page B)"],
        )
        self.assertEqual(
            [combo.itemData(index) for index in range(combo.count())],
            ["nv-1", "nv-2"],
        )
        self.assertTrue(combo.isEditable())
        self.assertEqual(
            combo.insertPolicy(), QtWidgets.QComboBox.InsertPolicy.NoInsert
        )
        self.assertIsNotNone(completer)
        self.assertEqual(
            completer.caseSensitivity(), QtCore.Qt.CaseSensitivity.CaseInsensitive
        )
        self.assertEqual(completer.filterMode(), QtCore.Qt.MatchFlag.MatchContains)
        self.assertEqual(
            completer.completionMode(),
            QtWidgets.QCompleter.CompletionMode.PopupCompletion,
        )
        self.assertTrue(combo.lineEdit().isClearButtonEnabled())

    def test_named_view_search_text_is_focused_and_selected(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Page A", "Office Ceiling"),
                ("nv-2", "p2", "Page B", "Lobby Wall"),
            ]
        )
        self.addCleanup(delete, dialog)
        line_edit = dialog._named_view_combo.lineEdit()
        self.assertIsNotNone(line_edit)
        self.assertTrue(line_edit.hasSelectedText())
        self.assertEqual(line_edit.selectedText(), "Office Ceiling (Page A)")
        self.assertEqual(
            line_edit.selectedText(), dialog._named_view_combo.currentText()
        )
        dialog.show()
        self.app.processEvents()
        self.assertTrue(line_edit.hasFocus())
        self.assertEqual(line_edit.selectedText(), "Office Ceiling (Page A)")

    def test_without_named_views_defaults_to_create_new(self):
        dialog = SelectNamedViewDialog([])
        self.addCleanup(delete, dialog)
        self.assertTrue(dialog._new_radio.isChecked())
        self.assertFalse(dialog._existing_radio.isEnabled())
        self.assertFalse(dialog._named_view_combo.isEnabled())
        self._click(dialog, QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertTrue(dialog.result_data().create_new)
        self.assertEqual(dialog.result_data().named_view_uid, "")

    def test_accept_uses_exact_typed_named_view_match(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Page A", "Office Ceiling"),
                ("nv-2", "p2", "Page B", "Lobby Wall"),
            ]
        )
        self.addCleanup(delete, dialog)
        self.assertEqual(dialog._named_view_combo.currentIndex(), 0)
        dialog._named_view_combo.setEditText("lobby wall (page b)")
        self._click(dialog, QtWidgets.QDialogButtonBox.StandardButton.Ok)
        result = dialog.result_data()
        self.assertFalse(result.create_new)
        self.assertEqual(result.named_view_uid, "nv-2")
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_accept_ignores_unmatched_typed_text(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Page A", "Office Ceiling"),
                ("nv-2", "p2", "Page B", "Lobby Wall"),
            ]
        )
        self.addCleanup(delete, dialog)
        dialog._named_view_combo.setCurrentIndex(0)
        dialog._named_view_combo.setEditText("Lobby")
        self._click(dialog, QtWidgets.QDialogButtonBox.StandardButton.Ok)
        result = dialog.result_data()
        self.assertFalse(result.create_new)
        self.assertEqual(result.named_view_uid, "")
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_cancel_button_closes_the_dialog_without_a_choice(self):
        dialog = SelectNamedViewDialog([("nv-1", "p1", "Page A", "Office Ceiling")])
        self.addCleanup(delete, dialog)
        finished = []
        dialog.finished.connect(finished.append)
        dialog.show()
        self._click(dialog, QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.assertEqual(finished, [QtWidgets.QDialog.DialogCode.Rejected])
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog.result_data().create_new)
        self.assertEqual(dialog.result_data().named_view_uid, "")

    def test_named_view_list_is_enabled_only_for_an_existing_named_view(self):
        dialog = SelectNamedViewDialog([("nv-1", "p1", "Page A", "Office Ceiling")])
        self.addCleanup(delete, dialog)
        self.assertTrue(dialog._named_view_combo.isEnabled())
        dialog._new_radio.click()
        self.assertFalse(dialog._named_view_combo.isEnabled())
        dialog._existing_radio.click()
        self.assertTrue(dialog._named_view_combo.isEnabled())

    def test_refocusing_search_reopens_current_filtered_matches(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Page A", "Level 6 East"),
                ("nv-2", "p2", "Page B", "Level 6 West"),
                ("nv-3", "p3", "Page C", "Lobby"),
            ]
        )
        self.addCleanup(delete, dialog)
        line_edit = dialog._named_view_combo.lineEdit()
        completer = dialog._named_view_combo.completer()
        self.assertIsNotNone(line_edit)
        self.assertIsNotNone(completer)
        dialog.show()
        self.app.processEvents()
        dialog._named_view_combo.setEditText("6")
        completer.setCompletionPrefix("")
        focus_event = QtGui.QFocusEvent(
            QtCore.QEvent.Type.FocusIn,
            QtCore.Qt.FocusReason.MouseFocusReason,
        )
        dialog.eventFilter(line_edit, focus_event)
        self.app.processEvents()
        popup = completer.popup()
        self.assertEqual(line_edit.text(), "6")
        self.assertEqual(completer.completionPrefix(), "6")
        self.assertEqual(completer.completionCount(), 2)
        self.assertTrue(popup.isVisible())
        self.assertGreaterEqual(popup.width(), line_edit.width())
        matches = []
        self.assertEqual(popup.model().rowCount(), 2)
        for row in range(popup.model().rowCount()):
            index = popup.model().index(row, 0)
            matches.append(index.data())
        self.assertEqual(
            matches,
            ["Level 6 East (Page A)", "Level 6 West (Page B)"],
        )

    def test_empty_refocus_clears_stale_named_view_completion(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Page A", "Level 6 East"),
                ("nv-2", "p2", "Page B", "Lobby"),
            ]
        )
        self.addCleanup(delete, dialog)
        dialog.show()
        line_edit = dialog._named_view_combo.lineEdit()
        completer = dialog._named_view_combo.completer()
        self.assertIsNotNone(line_edit)
        self.assertIsNotNone(completer)
        completer.setCompletionPrefix("6")
        dialog._named_view_combo.setEditText("")
        dialog._show_current_completions()
        self.assertEqual(completer.completionPrefix(), "")
        self.assertFalse(completer.popup().isVisible())

    def test_programmatic_focus_does_not_open_popup_but_mouse_release_does(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Page A", "Level 6 East"),
                ("nv-2", "p2", "Page B", "Lobby"),
            ]
        )
        self.addCleanup(delete, dialog)
        dialog.show()
        self.app.processEvents()
        line_edit = dialog._named_view_combo.lineEdit()
        completer = dialog._named_view_combo.completer()
        dialog._named_view_combo.setEditText("Lobby")
        completer.popup().hide()
        programmatic_focus = QtGui.QFocusEvent(
            QtCore.QEvent.Type.FocusIn,
            QtCore.Qt.FocusReason.OtherFocusReason,
        )
        dialog.eventFilter(line_edit, programmatic_focus)
        self.app.processEvents()
        self.assertFalse(completer.popup().isVisible())
        QtTest.QTest.mouseRelease(line_edit, QtCore.Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertTrue(completer.popup().isVisible())
        self.assertEqual(completer.completionPrefix(), "Lobby")
        completer.popup().hide()

    def test_queued_completion_popup_is_dropped_after_dialog_destruction(self):
        calls = []
        with patch.object(
            SelectNamedViewDialog,
            "_show_current_completions",
            lambda _dialog: calls.append(True),
        ):
            control = SelectNamedViewDialog([("nv-1", "p1", "Page A", "Level 6 East")])
            self.addCleanup(delete, control)
            control._queue_show_current_completions()
            self.app.processEvents()
            self.assertEqual(calls, [True])
            dialog = SelectNamedViewDialog([("nv-1", "p1", "Page A", "Level 6 East")])
            dialog._queue_show_current_completions()
            delete(dialog)
            self.app.processEvents()
        self.assertEqual(calls, [True])


class NamedViewPopupContinuationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_queued_popup_obeys_dialog_lifetime_and_coalesces_requests(self):
        for transition in ("current", "close", "reopen", "disabled", "destroy"):
            with self.subTest(transition=transition):
                dialog = SelectNamedViewDialog([("v", "p", "Page", "Lobby")])
                dialog.show()
                self.app.processEvents()
                completer = dialog._named_view_combo.completer()
                completer.popup().hide()
                with patch.object(
                    completer, "complete", wraps=completer.complete
                ) as complete:
                    dialog._queue_show_current_completions()
                    dialog._queue_show_current_completions()
                    if transition in ("close", "reopen"):
                        dialog.reject()
                        if transition == "reopen":
                            dialog.show()
                    elif transition == "disabled":
                        dialog._named_view_combo.setEnabled(False)
                    elif transition == "destroy":
                        delete(dialog)
                    try:
                        self.app.processEvents()
                        self.assertEqual(
                            complete.call_count, 1 if transition == "current" else 0
                        )
                        if transition != "destroy":
                            self.assertEqual(
                                completer.popup().isVisible(), transition == "current"
                            )
                    finally:
                        if transition != "destroy":
                            completer.popup().hide()
                            delete(dialog)
                        QtCore.QCoreApplication.sendPostedEvents(
                            None, QtCore.QEvent.Type.DeferredDelete
                        )


class SelectNamedViewLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_each_view_is_listed_by_its_name_and_page_as_far_as_known(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Plan", "Detail"),
                ("nv-2", "p2", "", "Stair"),
                ("nv-3", "p3", "Plan", ""),
                ("nv-4", "p4", None, None),
            ]
        )
        self.addCleanup(delete, dialog)
        combo = dialog._named_view_combo
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())],
            ["Detail (Plan)", "Stair", "nv-3 (Plan)", "nv-4"],
        )
        dialog.show()
        combo.setCurrentText("stair")
        dialog.accept()
        self.assertEqual(dialog.result_data().named_view_uid, "nv-2")

    def test_the_chosen_one_of_two_views_with_the_same_label_is_linked(self):
        dialog = SelectNamedViewDialog(
            [
                ("nv-1", "p1", "Plan", "Detail"),
                ("nv-2", "p2", "Plan", "Detail"),
                ("nv-3", "p3", "Plan", "Stair"),
            ]
        )
        self.addCleanup(delete, dialog)
        dialog.show()
        combo = dialog._named_view_combo
        QtTest.QTest.keyClick(combo, QtCore.Qt.Key.Key_Down)
        self.assertEqual(combo.currentIndex(), 1)
        dialog.accept()
        self.assertEqual(dialog.result_data().named_view_uid, "nv-2")


class SelectNamedViewDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = SelectNamedViewDialog([("nv", "p", "Page", "Lobby")])
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "Select Named View", ["Connect Hotlink"]
        )
