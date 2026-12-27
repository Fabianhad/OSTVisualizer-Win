import os
import unittest
from unittest.mock import patch

from PySide6 import QtGui, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.presentation.dialogs.rename_page_dialog import (
    PageRenameTarget,
    RenamePageDialog,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock

from PySide6 import QtCore
from PySide6.QtTest import QTest

from ost_visualizer.domain.entities.page import PAGE_NAME_MAX_LENGTH
from ost_visualizer.presentation.texts import (
    EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
    EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
    RENAME_PAGE_DIALOG_MESSAGE_FAILED_TO_RENAME_PAGE,
    RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_EMPTY,
    RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_LONGER_THAN,
    RENAME_PAGE_DIALOG_TITLE_SAVE_FAILED,
    RENAME_PAGE_DIALOG_TITLE_VALIDATION_ERROR,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class RenamePageFocusContinuationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_queued_initial_selection_does_not_override_newer_state(self):
        for transition in (
            "current",
            "hide",
            "close",
            "reopen",
            "edit",
            "navigate",
            "disabled",
            "destroy",
            "repeat_show",
            "cleanup",
            "navigate_same_name",
        ):
            with self.subTest(transition=transition):
                second_name = (
                    "Page A" if transition == "navigate_same_name" else "Page B"
                )
                dialog = RenamePageDialog(
                    None,
                    None,
                    [
                        PageRenameTarget("a", "Page A"),
                        PageRenameTarget("b", second_name),
                    ],
                    "a",
                    lambda uid, name: True,
                )
                edit = dialog._new_name_edit
                with patch.object(
                    dialog, "_select_new_name", wraps=dialog._select_new_name
                ) as select:
                    dialog.show()
                    if transition == "hide":
                        dialog.hide()
                    elif transition == "close":
                        dialog.reject()
                    elif transition == "reopen":
                        dialog.hide()
                        dialog.show()
                    elif transition in ("navigate", "navigate_same_name"):
                        dialog._go_next()
                        self.assertEqual(dialog._current_page().uid, "b")
                    elif transition == "disabled":
                        dialog.set_interactive(False)
                    elif transition == "cleanup":
                        dialog.cleanup()
                    elif transition == "repeat_show":
                        dialog.showEvent(QtGui.QShowEvent())
                    if transition not in (
                        "current",
                        "repeat_show",
                        "destroy",
                        "navigate_same_name",
                    ):
                        edit.setText("New draft")
                        edit.setSelection(1, 2)
                    if transition == "destroy":
                        delete(dialog)
                        dialog.cleanup()
                    select.reset_mock()
                    try:
                        self.app.processEvents()
                        self.assertEqual(
                            select.call_count,
                            1 if transition in ("current", "repeat_show") else 0,
                        )
                        if transition in ("current", "repeat_show"):
                            self.assertEqual(edit.selectedText(), "Page A")
                        if transition not in (
                            "current",
                            "repeat_show",
                            "destroy",
                            "navigate_same_name",
                        ):
                            self.assertEqual(edit.selectedText(), "ew")
                    finally:
                        if transition != "destroy":
                            delete(dialog)


class RenamePageDialogAsyncLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_rename_page_focus_timer_is_dropped_after_dialog_destruction(self):
        dialog = RenamePageDialog(
            None,
            None,
            [PageRenameTarget("page-1", "Page 1")],
            "page-1",
            lambda _uid, _name: True,
        )
        calls = []
        dialog._select_new_name = lambda: calls.append(True)
        dialog.show()
        delete(dialog)
        self.app.processEvents()
        self.assertEqual(calls, [])
        control = RenamePageDialog(
            None,
            None,
            [PageRenameTarget("page-1", "Page 1")],
            "page-1",
            lambda _uid, _name: True,
        )
        self.addCleanup(lambda: delete(control) if isValid(control) else None)
        control_calls = []
        control._select_new_name = lambda: control_calls.append(True)
        control.show()
        self.app.processEvents()
        self.assertEqual(control_calls, [True])

    def test_rename_page_completion_is_dropped_after_dialog_destruction(self):
        callbacks = []
        dialog = RenamePageDialog(
            None,
            None,
            [PageRenameTarget("page-1", "Page 1")],
            "page-1",
            lambda _uid, _name: self.fail("SQL must not use synchronous save"),
            save_async_fn=lambda _uid, _name, completed: (
                callbacks.append(completed) or True
            ),
        )
        dialog._new_name_edit.setText("Renamed")
        dialog._on_ok()
        self.assertEqual(len(callbacks), 1)
        delete(dialog)
        with patch(
            "ost_visualizer.presentation.dialogs.rename_page_dialog.show_warning"
        ) as show_warning:
            callbacks[0](True)
            callbacks[0](False)
        show_warning.assert_not_called()

    def test_rename_page_async_completion_accepts_or_warns_and_restores_controls(self):
        calls = []
        callbacks = []
        dialog = RenamePageDialog(
            None,
            None,
            [PageRenameTarget("page-1", "Page 1")],
            "page-1",
            lambda _uid, _name: self.fail("SQL must not use synchronous save"),
            save_async_fn=lambda uid, name, completed: (
                calls.append((uid, name)) or callbacks.append(completed) or True
            ),
        )
        self.addCleanup(lambda: delete(dialog) if isValid(dialog) else None)
        dialog._new_name_edit.setText("Renamed")
        dialog._on_ok()
        self.assertEqual(calls, [("page-1", "Renamed")])
        self.assertFalse(dialog._ok_btn.isEnabled())
        self.assertFalse(dialog._new_name_edit.isEnabled())
        dialog.reject()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        with patch(
            "ost_visualizer.presentation.dialogs.rename_page_dialog.show_warning"
        ) as show_warning:
            callbacks[0](False)
        show_warning.assert_called_once_with(
            dialog,
            RENAME_PAGE_DIALOG_TITLE_SAVE_FAILED,
            RENAME_PAGE_DIALOG_MESSAGE_FAILED_TO_RENAME_PAGE,
        )
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        self.assertTrue(dialog._ok_btn.isEnabled())
        self.assertTrue(dialog._new_name_edit.isEnabled())
        dialog._on_ok()
        self.assertEqual(calls, [("page-1", "Renamed"), ("page-1", "Renamed")])
        callbacks[1](True)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)


class RenamePageNameLengthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_a_name_longer_than_the_page_name_column_is_refused_before_saving(self):
        saved = []
        dialog = RenamePageDialog(
            None,
            None,
            [PageRenameTarget("page-1", "Old")],
            "page-1",
            lambda uid, name: saved.append((uid, name)) or True,
        )
        self.addCleanup(dialog.deleteLater)
        dialog._new_name_edit.setText("N" * (PAGE_NAME_MAX_LENGTH + 1))
        with patch(
            "ost_visualizer.presentation.dialogs.rename_page_dialog.show_warning"
        ) as warning:
            dialog._on_ok()
            self.assertEqual(saved, [])
            warning.assert_called_once_with(
                dialog,
                RENAME_PAGE_DIALOG_TITLE_VALIDATION_ERROR,
                RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_LONGER_THAN.format(
                    max_length=PAGE_NAME_MAX_LENGTH
                ),
                validation=True,
            )
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            dialog._new_name_edit.setText("N" * PAGE_NAME_MAX_LENGTH)
            dialog._on_ok()
            self.assertEqual(warning.call_count, 1)
        self.assertEqual(saved, [("page-1", "N" * PAGE_NAME_MAX_LENGTH)])


class RenamePageSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        patcher = patch(
            "ost_visualizer.presentation.dialogs.rename_page_dialog.show_warning"
        )
        self.warning = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch(
            "ost_visualizer.presentation.dialogs.rename_page_dialog"
            ".confirm_save_discard_cancel"
        )
        self.question = patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog(self, *, current="b", saves=True, pages=("a", "b", "c"), **options):
        self.saved = []
        dialog = RenamePageDialog(
            None,
            None,
            [PageRenameTarget(uid, f"Page {uid.upper()}") for uid in pages],
            current,
            lambda uid, name: self.saved.append((uid, name)) or saves,
            **options,
        )
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        return dialog

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _state(self, dialog):
        return (
            dialog._old_name_edit.text(),
            dialog._new_name_edit.text(),
            dialog._previous_btn.isEnabled(),
            dialog._next_btn.isEnabled(),
        )

    def test_the_page_buttons_walk_the_pages_and_the_new_name_goes_to_that_page(self):
        dialog = self._dialog()
        self.assertEqual(self._state(dialog), ("Page B", "Page B", True, True))
        self._click(dialog._next_btn)
        self.assertEqual(self._state(dialog), ("Page C", "Page C", True, False))
        self._click(dialog._previous_btn)
        self._click(dialog._previous_btn)
        self.assertEqual(self._state(dialog), ("Page A", "Page A", False, True))
        dialog._new_name_edit.setText("  Site plan ")
        self._click(dialog._ok_btn)
        self.assertEqual(self.saved, [("a", "Site plan")])
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.warning.assert_not_called()

    def test_a_typed_name_is_asked_about_before_another_page_is_shown(self):
        for button, target in (("_next_btn", "Page C"), ("_previous_btn", "Page A")):
            for reply, saved, shown in (
                (True, [("b", "Renamed")], target),
                (False, [], target),
                (None, [], "Renamed"),
            ):
                with self.subTest(button=button, reply=reply):
                    self.question.reset_mock()
                    self.question.return_value = reply
                    dialog = self._dialog()
                    dialog._new_name_edit.setText(" Renamed ")
                    self._click(getattr(dialog, button))
                    self.question.assert_called_once_with(
                        dialog,
                        EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
                        EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
                    )
                    self.assertEqual(self.saved, saved)
                    self.assertEqual(dialog._new_name_edit.text().strip(), shown)
                    self.assertTrue(dialog.isVisible())

    def test_a_page_saved_on_the_way_shows_its_new_name_afterwards(self):
        self.question.return_value = True
        dialog = self._dialog()
        dialog._new_name_edit.setText("Renamed")
        self._click(dialog._next_btn)
        self._click(dialog._previous_btn)
        self.assertEqual(self._state(dialog), ("Renamed", "Renamed", True, True))
        self.question.assert_called_once()
        self._click(dialog._ok_btn)
        self.assertEqual(self.saved, [("b", "Renamed")])

    def test_an_unchanged_name_goes_straight_to_the_other_page(self):
        dialog = self._dialog(pages=("a", " b", "c"), current=" b")
        self._click(dialog._next_btn)
        dialog._new_name_edit.setText("Page C ")
        self._click(dialog._previous_btn)
        self.assertEqual(dialog._current_page().uid, " b")
        self.question.assert_not_called()
        self.assertEqual(self.saved, [])

    def test_an_untouched_name_with_outer_spaces_goes_straight_to_the_other_page(self):
        dialog = self._dialog()
        dialog._pages[1] = PageRenameTarget("b", " Page B ")
        dialog._load_current_page()
        self._click(dialog._next_btn)
        self.assertEqual(dialog._current_page().uid, "c")
        self.question.assert_not_called()
        self.assertEqual(self.saved, [])

    def test_a_name_that_cannot_be_saved_stays_on_its_page(self):
        self.question.return_value = True
        for typed, saved in (("Renamed", [("b", "Renamed")]), ("  ", [])):
            with self.subTest(typed=typed):
                self.warning.reset_mock()
                dialog = self._dialog(saves=False)
                dialog._new_name_edit.setText(typed)
                self._click(dialog._next_btn)
                self.assertEqual(self.saved, saved)
                self.warning.assert_called_once()
                self.assertEqual(self._state(dialog), ("Page B", typed, True, True))

    def test_a_queued_name_shows_the_other_page_only_when_it_is_stored(self):
        self.question.return_value = True
        sent = []
        dialog = self._dialog(
            save_async_fn=lambda uid, name, done: sent.append((uid, name, done)) or True
        )
        dialog._new_name_edit.setText("Renamed")
        self._click(dialog._next_btn)
        waiting = ("Page B", "Renamed", False, False)
        self.assertEqual(self._state(dialog), waiting)
        dialog.set_interactive(True)
        dialog._go_next()
        self.assertEqual(self._state(dialog), waiting)
        self.assertEqual(len(sent), 1)
        sent.pop()[2](False)
        self.warning.assert_called_once()
        self.assertEqual(self._state(dialog), ("Page B", "Renamed", True, True))
        self._click(dialog._next_btn)
        uid, name, done = sent.pop()
        self.assertEqual((uid, name), ("b", "Renamed"))
        done(True)
        self.assertEqual(self._state(dialog), ("Page C", "Page C", True, False))
        self.assertTrue(dialog._new_name_edit.isEnabled())
        self.assertTrue(dialog.isVisible())

    def test_a_locked_dialog_saves_no_name_on_the_way(self):
        self.question.return_value = True
        dialog = self._dialog()
        dialog._new_name_edit.setText("Renamed")
        dialog.set_interactive(False)
        self._click(dialog._next_btn)
        self.assertEqual(self.saved, [])
        self.assertEqual(dialog._new_name_edit.text(), "Renamed")

    def test_a_window_closed_during_the_question_saves_nothing(self):
        dialog = self._dialog()
        dialog._new_name_edit.setText("Renamed")
        self.question.side_effect = lambda *_args: dialog.reject() or True
        self._click(dialog._next_btn)
        self.assertEqual(self.saved, [])
        self.assertEqual(dialog._current_page().uid, "b")

    def test_an_unknown_current_page_opens_the_first_page(self):
        dialog = self._dialog(current="gone")
        self.assertEqual(self._state(dialog), ("Page A", "Page A", False, True))

    def test_a_single_page_has_no_other_page_to_go_to(self):
        dialog = self._dialog(current="a", pages=("a",))
        self.assertEqual(self._state(dialog), ("Page A", "Page A", False, False))

    def test_two_pages_can_be_walked_and_previous_goes_back_one_page(self):
        dialog = self._dialog(pages=("a", "b"), current="a")
        self.assertEqual(self._state(dialog), ("Page A", "Page A", False, True))
        self._click(dialog._next_btn)
        self.assertEqual(self._state(dialog), ("Page B", "Page B", True, False))
        dialog = self._dialog(current="c")
        self._click(dialog._previous_btn)
        self.assertEqual(self._state(dialog), ("Page B", "Page B", True, True))
        self.assertTrue(dialog._old_name_edit.isReadOnly())

    def test_a_locked_dialog_takes_no_name_and_the_window_x_closes_it(self):
        dialog = self._dialog()
        for enabled in (False, True, False):
            dialog.set_interactive(enabled)
            self.assertEqual(dialog._new_name_edit.isEnabled(), enabled)
            self.assertEqual(dialog._ok_btn.isEnabled(), enabled)
        dialog.close()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        self.assertEqual(self.saved, [])

    def test_an_empty_name_is_refused_before_saving(self):
        dialog = self._dialog()
        dialog._new_name_edit.setText("   ")
        self._click(dialog._ok_btn)
        self.warning.assert_called_once_with(
            dialog,
            RENAME_PAGE_DIALOG_TITLE_VALIDATION_ERROR,
            RENAME_PAGE_DIALOG_MESSAGE_PAGE_NAME_CANNOT_BE_EMPTY,
            validation=True,
        )
        self.assertEqual(self.saved, [])
        self.assertTrue(dialog.isVisible())

    def test_an_unchanged_name_closes_without_a_save(self):
        dialog = self._dialog()
        self._click(dialog._ok_btn)
        self.assertEqual(self.saved, [])
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertFalse(dialog.isVisible())

    def test_a_refused_save_is_told_and_keeps_the_typed_name(self):
        dialog = self._dialog(saves=False)
        dialog._new_name_edit.setText("Renamed")
        self._click(dialog._ok_btn)
        self.assertEqual(self.saved, [("b", "Renamed")])
        self.warning.assert_called_once_with(
            dialog,
            RENAME_PAGE_DIALOG_TITLE_SAVE_FAILED,
            RENAME_PAGE_DIALOG_MESSAGE_FAILED_TO_RENAME_PAGE,
        )
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog._new_name_edit.text(), "Renamed")

    def test_cancel_closes_without_a_save(self):
        dialog = self._dialog()
        dialog._new_name_edit.setText("Renamed")
        self._click(dialog._cancel_btn)
        self.assertEqual(self.saved, [])
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_the_dialog_cannot_close_while_a_queued_save_is_open(self):
        callbacks = []
        dialog = self._dialog(
            save_async_fn=lambda _uid, _name, done: callbacks.append(done) or True
        )
        dialog._new_name_edit.setText("Renamed")
        self._click(dialog._ok_btn)
        self._click(dialog._cancel_btn)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.close())
        self.assertTrue(dialog.isVisible())
        dialog.set_interactive(True)
        self.assertFalse(dialog._ok_btn.isEnabled())
        callbacks[0](True)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.saved, [])

    def test_a_save_that_does_not_start_leaves_the_dialog_usable(self):
        def failing(_uid, _name, _completed):
            raise ValueError(_name)

        for name, save_async in (
            ("refused", lambda _uid, _name, _completed: False),
            ("failing", failing),
        ):
            with self.subTest(save=name):
                dialog = self._dialog(save_async_fn=save_async)
                dialog._new_name_edit.setText("Renamed")
                if name == "failing":
                    with self.assertRaises(ValueError):
                        dialog._on_ok()
                else:
                    dialog._on_ok()
                self.assertTrue(dialog.isVisible())
                self.assertTrue(dialog._ok_btn.isEnabled())
                self.assertTrue(dialog._new_name_edit.isEnabled())
                self._click(dialog._cancel_btn)
                self.assertFalse(dialog.isVisible())

    def test_a_window_destroyed_during_the_question_saves_nothing(self):
        saved = []
        dialog = RenamePageDialog(
            None,
            None,
            [PageRenameTarget(uid, uid) for uid in ("a", "b")],
            "a",
            lambda uid, name: saved.append((uid, name)) or True,
        )
        dialog.show()
        dialog._new_name_edit.setText("Renamed")
        self.question.side_effect = lambda *_args: delete(dialog) or True
        dialog._go_next()
        self.question.assert_called_once()
        self.assertEqual(saved, [])

    def test_the_name_is_ready_to_be_typed_over_on_each_page_and_after_a_refusal(self):
        dialog = self._dialog()
        dialog.activateWindow()
        self.app.processEvents()
        dialog._next_btn.setFocus()
        self._click(dialog._next_btn)
        self.assertEqual(dialog._new_name_edit.selectedText(), "Page C")
        self.assertIs(dialog.focusWidget(), dialog._new_name_edit)
        for refused in ("   ", "N" * (PAGE_NAME_MAX_LENGTH + 1)):
            dialog._new_name_edit.setText(refused)
            dialog._ok_btn.setFocus()
            self._click(dialog._ok_btn)
            self.assertEqual(dialog._new_name_edit.selectedText(), refused)
            self.assertIs(dialog.focusWidget(), dialog._new_name_edit)


class RenamePageDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = RenamePageDialog(
            None, None, [PageRenameTarget("a", "Page A")], "a", Mock()
        )
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "Rename Page", ["Old name:", "New name:"]
        )
