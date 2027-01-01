import os
import unittest
from copy import deepcopy
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.cover_sheet import JobStatus
from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.dialogs.job_statuses_dialog import (
    JobStatusesDialog,
    JobStatusesDialogCallbacks,
)
from ost_visualizer.presentation.texts import (
    EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
    EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
    JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN,
    JOB_STATUSES_DIALOG_BUTTON_MOVE_UP,
    JOB_STATUSES_DIALOG_HEADER_DESCRIPTION,
    JOB_STATUSES_DIALOG_HEADER_LOCK_PROJECT,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
)
from tests.helpers.workspace_state import (
    with_workspace_state,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider as _master_data_support_FakeIconProvider,
    MasterJobStatusesDialog as _master_data_support_MasterJobStatusesDialog,
    _app as _master_data_support__app,
)

JobStatusesDialog = with_workspace_state(JobStatusesDialog)


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


class FakeIconProvider:
    def set_window_icon(self, _window):
        pass


class JobStatusesDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        warning = patch("ost_visualizer.presentation.utils.dialog.show_warning")
        unexpected = warning.start()
        self.addCleanup(warning.stop)
        self.addCleanup(unexpected.assert_not_called)

    def tearDown(self):
        self.app.processEvents()

    def _make_dialog(self, *, menu_mode=False):
        return JobStatusesDialog(
            FakeIconProvider(),
            job_statuses=[
                JobStatus(uid="1", name="Open", locked=False, sequence=1),
                JobStatus(uid="2", name="Locked", locked=True, sequence=2),
            ],
            menu_mode=menu_mode,
        )

    def test_a_refused_queued_delete_keeps_the_status_and_the_typed_changes(self):
        queued = []

        def save_async(changes, completed):
            queued.append(deepcopy(changes))
            completed(not changes["deleted_uids"], {})
            return True

        dialog = JobStatusesDialog(
            FakeIconProvider(),
            job_statuses=[
                JobStatus(uid="1", name="Open", locked=False, sequence=1),
                JobStatus(uid="2", name="Locked", locked=True, sequence=2),
            ],
            menu_mode=True,
            callbacks=JobStatusesDialogCallbacks(save_async_fn=save_async),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        dialog.tree.topLevelItem(0).setText(1, "Opened")
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
        with patch(
            "ost_visualizer.presentation.utils.dialog.confirm_multi_delete",
            side_effect=lambda _parent, _title, pairs, _used, *, used_by: (
                pairs if used_by == "bids" else None
            ),
        ):
            dialog.btn_delete.click()
        self.assertEqual(queued, [{"new": [], "updated": [], "deleted_uids": ["2"]}])
        self.assertEqual(
            [dialog.tree.topLevelItem(row).text(1) for row in range(2)],
            ["Opened", "Locked"],
        )
        self.assertEqual(dialog.persisted_deleted_uids, frozenset())
        self.assertTrue(dialog.btn_delete.isEnabled())
        dialog.btn_select.click()
        self.assertEqual(queued[1]["deleted_uids"], [])
        self.assertEqual(
            [(row["uid"], row["name"]) for row in queued[1]["updated"]],
            [("1", "Opened"), ("2", "Locked")],
        )
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_the_refusal_names_the_bids_of_the_status(self):
        used = UsedItems({"1": 'bid "Pier"'})
        for sources in (
            {"used_job_status_uids": used},
            {"callbacks": JobStatusesDialogCallbacks(used_uids_fn=lambda: used)},
        ):
            with self.subTest(sources=list(sources)):
                dialog = JobStatusesDialog(
                    FakeIconProvider(),
                    job_statuses=[JobStatus(uid="1", name="Won", sequence=1)],
                    menu_mode=True,
                    **sources,
                )
                self.addCleanup(dialog.deleteLater)
                self.addCleanup(dialog.cleanup)
                dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
                with patch(
                    "ost_visualizer.presentation.utils.messagebox.show_warning"
                ) as warning:
                    dialog.btn_delete.click()
                self.assertEqual(
                    warning.call_args.args[2],
                    'Cannot delete "Won" because it is used by bid "Pier".',
                )

    def test_ok_sends_new_and_stored_rows_apart_in_the_current_order(self):
        saved = []

        def save(changes):
            saved.append(deepcopy(changes))
            return {"new_0": "9"}

        dialog = JobStatusesDialog(
            FakeIconProvider(),
            job_statuses=[
                JobStatus(uid="1", name="Open", locked=False, sequence=1),
                JobStatus(uid="2", name="Locked", locked=True, sequence=2),
            ],
            menu_mode=True,
            callbacks=JobStatusesDialogCallbacks(save_fn=save),
        )
        try:
            dialog._on_new_with_name("Added")
            dialog._on_move_up()
            dialog._on_move_up()
            dialog._on_new_with_name("  ")
            dialog.tree.topLevelItem(1).setText(1, "")
            dialog.accept()
            self.assertEqual(
                saved,
                [
                    {
                        "new": [
                            {
                                "uid": "new_0",
                                "name": "Added",
                                "locked": False,
                                "sequence": 1,
                                "is_new": True,
                            }
                        ],
                        "updated": [
                            {
                                "uid": "1",
                                "name": "",
                                "locked": False,
                                "sequence": 2,
                                "is_new": False,
                            },
                            {
                                "uid": "2",
                                "name": "Locked",
                                "locked": True,
                                "sequence": 3,
                                "is_new": False,
                            },
                        ],
                        "deleted_uids": [],
                    }
                ],
            )
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(
                [(row["uid"], row["is_new"]) for row in dialog._items],
                [("1", False), ("2", False), ("9", False)],
            )
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def _button_column(self, dialog):
        content_row = dialog.layout().itemAt(1).layout()
        column = content_row.itemAt(1).layout()
        return [
            column.itemAt(index).widget().text()
            for index in range(column.count())
            if column.itemAt(index).widget() is not None
        ]

    def test_default_picker_keeps_select_and_cancel_buttons(self):
        dialog = self._make_dialog()
        try:
            self.assertEqual(dialog.btn_select.text(), "Select")
            self.assertIsNotNone(dialog.btn_cancel)
            self.assertEqual(dialog.btn_cancel.text(), "Cancel")
            self.assertFalse(dialog.btn_select.isEnabled())
            self.assertEqual(
                self._button_column(dialog),
                [
                    "Select",
                    "Cancel",
                    "New",
                    "Delete",
                    JOB_STATUSES_DIALOG_BUTTON_MOVE_UP,
                    JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN,
                ],
            )
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
            self.assertTrue(dialog.btn_select.isEnabled())
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.get_result().selected_uid, "2")
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()

    def test_menu_mode_shows_ok_only_above_edit_buttons(self):
        dialog = self._make_dialog(menu_mode=True)
        try:
            self.assertEqual(dialog.btn_select.text(), "OK")
            self.assertIsNone(dialog.btn_cancel)
            self.assertTrue(dialog.btn_select.isEnabled())
            self.assertEqual(
                self._button_column(dialog),
                [
                    "OK",
                    "New",
                    "Delete",
                    JOB_STATUSES_DIALOG_BUTTON_MOVE_UP,
                    JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN,
                ],
            )
            self.assertEqual(dialog.btn_new.text(), "New")
            self.assertEqual(dialog.btn_delete.text(), "Delete")
            self.assertEqual(
                dialog.btn_move_up.text(), JOB_STATUSES_DIALOG_BUTTON_MOVE_UP
            )
            self.assertEqual(
                dialog.btn_move_down.text(), JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN
            )
            dialog.btn_select.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertIsNone(dialog.get_result().selected_uid)
        finally:
            dialog.close()
            dialog.cleanup()
            dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()


class JobStatusesOrderAndLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _master_data_support__app()

    def _dialog(self, *, menu_mode=True, **options):
        saves = []
        dialog = _master_data_support_MasterJobStatusesDialog(
            _master_data_support_FakeIconProvider(),
            job_statuses=[
                JobStatus("1", "Open", False, 1),
                JobStatus("2", "Hidden", True, 2),
                JobStatus("3", "Open again", False, 3),
            ],
            menu_mode=menu_mode,
            callbacks=JobStatusesDialogCallbacks(
                save_fn=lambda changes: saves.append(deepcopy(changes)) or {}
            ),
            **options,
        )
        self.addCleanup(delete, dialog)
        self.addCleanup(dialog.cleanup)
        dialog.show()
        return dialog, saves

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _lock(self, dialog, row):
        container = dialog.tree.itemWidget(dialog.tree.topLevelItem(row), 0)
        return container.findChild(QtWidgets.QCheckBox)

    def _moves(self, dialog):
        return dialog.btn_move_up.isEnabled(), dialog.btn_move_down.isEnabled()

    def _select(self, dialog, row):
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(row))

    def test_the_move_buttons_follow_the_selected_row_and_its_order_is_saved(self):
        dialog, saves = self._dialog()
        self.assertEqual(self._moves(dialog), (False, False))
        for row, moves in ((0, (False, True)), (1, (True, True)), (2, (True, False))):
            self._select(dialog, row)
            self.assertEqual(self._moves(dialog), moves)
        dialog.tree.selectAll()
        self.assertEqual(self._moves(dialog), (False, False))
        self._select(dialog, 0)
        self._click(dialog.btn_move_down)
        self.assertEqual(dialog.tree.currentItem().text(1), "Open")
        self.assertEqual(self._moves(dialog), (True, True))
        self._click(dialog.btn_move_down)
        self.assertEqual(self._moves(dialog), (True, False))
        self._click(dialog.btn_select)
        self.assertEqual(
            {row["uid"]: row["sequence"] for row in saves[0]["updated"]},
            {"2": 1, "3": 2, "1": 3},
        )
        self.assertEqual(
            [(status.uid, status.sequence) for status in dialog.get_result().items],
            [("2", 1), ("3", 2), ("1", 3)],
        )

    def test_a_move_passes_the_rows_hidden_by_the_filter(self):
        dialog, _saves = self._dialog()
        dialog.edit_find.setText("open")
        self._select(dialog, 0)
        self.assertEqual(self._moves(dialog), (False, True))
        self._click(dialog.btn_move_down)
        self.assertEqual(self._moves(dialog), (True, False))
        self.assertEqual(
            [status.uid for status in dialog.get_result().items], ["2", "3", "1"]
        )
        self._click(dialog.btn_move_up)
        self.assertEqual(
            [status.uid for status in dialog.get_result().items], ["2", "1", "3"]
        )

    def test_the_lock_box_shows_and_saves_the_lock_also_after_a_move(self):
        dialog, saves = self._dialog()
        self.assertEqual(
            [self._lock(dialog, row).isChecked() for row in range(3)],
            [False, True, False],
        )
        self._lock(dialog, 1).click()
        self._lock(dialog, 0).click()
        self._select(dialog, 0)
        self._click(dialog.btn_move_down)
        self.assertEqual(
            [self._lock(dialog, row).isChecked() for row in range(3)],
            [False, True, False],
        )
        self._lock(dialog, 2).click()
        self._click(dialog.btn_select)
        self.assertEqual(
            {row["uid"]: row["locked"] for row in saves[0]["updated"]},
            {"2": False, "1": True, "3": True},
        )
        self.assertEqual(
            [(status.uid, status.locked) for status in dialog.get_result().items],
            [("2", False), ("1", True), ("3", True)],
        )

    def test_a_locked_dialog_changes_no_row_and_opens_again(self):
        dialog, _saves = self._dialog()
        self._select(dialog, 1)
        editable = QtCore.Qt.ItemFlag.ItemIsEditable
        for enabled in (False, True):
            dialog.set_interactive(enabled)
            self.assertEqual(self._moves(dialog), (enabled, enabled))
            for row in range(3):
                self.assertEqual(self._lock(dialog, row).isEnabled(), enabled)
                self.assertEqual(
                    bool(dialog.tree.topLevelItem(row).flags() & editable), enabled
                )

    def test_the_picker_opens_on_the_given_status_and_returns_it(self):
        dialog, _saves = self._dialog(menu_mode=False, selected_uid="3")
        self.assertEqual(dialog.tree.currentItem().text(1), "Open again")
        self._click(dialog.btn_select)
        self.assertEqual(dialog.get_result().selected_uid, "3")

    def test_a_typed_name_opens_as_a_new_selected_row(self):
        dialog, saves = self._dialog(menu_mode=False, initial_name="Closed")
        self.assertEqual(dialog.tree.currentItem().text(1), "Closed")
        self._click(dialog.btn_select)
        self.assertEqual(
            [(row["name"], row["sequence"]) for row in saves[0]["new"]],
            [("Closed", 4)],
        )

    def test_a_status_in_use_is_not_deleted(self):
        dialog, saves = self._dialog(selected_uid="1", used_job_status_uids={"1"})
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
            self._click(dialog.btn_delete)
        warning.assert_called_once()
        self.assertEqual(saves, [])
        self.assertEqual(dialog.tree.topLevelItemCount(), 3)

    def test_the_columns_are_named_and_a_header_click_keeps_the_order(self):
        dialog, _saves = self._dialog()
        header = dialog.tree.headerItem()
        self.assertEqual(
            [header.text(column) for column in range(dialog.tree.columnCount())],
            [
                JOB_STATUSES_DIALOG_HEADER_LOCK_PROJECT,
                JOB_STATUSES_DIALOG_HEADER_DESCRIPTION,
            ],
        )
        self.assertFalse(dialog.tree.isSortingEnabled())

    def test_new_and_a_double_click_open_the_description_for_typing(self):
        def add(dialog):
            self._click(dialog.btn_new)

        def rename(dialog):
            dialog._on_item_double_clicked(dialog.tree.topLevelItem(0), 0)
            self.assertIsNone(dialog.tree.findChild(QtWidgets.QLineEdit))
            dialog._on_item_double_clicked(dialog.tree.topLevelItem(0), 1)

        for start, names in (
            (add, ["Open", "Hidden", "Open again", "Typed"]),
            (rename, ["Typed", "Hidden", "Open again"]),
        ):
            with self.subTest(start=start.__name__):
                dialog, _saves = self._dialog()
                dialog.activateWindow()
                self.app.processEvents()
                start(dialog)
                editor = dialog.tree.findChild(QtWidgets.QLineEdit)
                self.assertIsNotNone(editor)
                editor.setText("Typed")
                QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
                self.app.processEvents()
                self.assertEqual(
                    [status.name for status in dialog.get_result().items], names
                )


_DIALOG_MODULE = "ost_visualizer.presentation.utils.dialog"


class JobStatusesUnsavedChangesTests(unittest.TestCase):
    CLOSES = (
        ("esc", lambda dialog: QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)),
        ("x", lambda dialog: dialog.close()),
    )

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        patcher = patch(f"{_DIALOG_MODULE}.confirm_save_discard_cancel")
        self.question = patcher.start()
        self.addCleanup(patcher.stop)
        self.saves = []
        self.stores = True

    def _save(self, changes):
        self.saves.append([row["name"] for row in changes["new"] + changes["updated"]])
        return {} if self.stores else False

    def _dialog(self, *, menu_mode=True, **callbacks):
        dialog = JobStatusesDialog(
            FakeIconProvider(),
            job_statuses=[
                JobStatus(uid="1", name="Open", locked=False, sequence=1),
                JobStatus(uid="2", name="Bid", locked=False, sequence=2),
            ],
            menu_mode=menu_mode,
            callbacks=JobStatusesDialogCallbacks(
                **(callbacks or {"save_fn": self._save})
            ),
        )
        self.addCleanup(delete, dialog)
        self.addCleanup(dialog.cleanup)
        dialog.show()
        return dialog

    def _rename(self, dialog, name="Opened"):
        dialog.tree.topLevelItem(0).setText(1, name)

    def _lock(self, dialog):
        box = dialog.tree.itemWidget(dialog.tree.topLevelItem(0), 0)
        box.findChild(QtWidgets.QCheckBox).click()

    def _move(self, dialog, button):
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        button.click()

    def test_esc_and_x_ask_and_follow_the_answer(self):
        for name, close in self.CLOSES:
            for reply, saves, visible in (
                (True, [["Opened", "Bid"]], False),
                (False, [], False),
                (None, [], True),
            ):
                with self.subTest(close=name, reply=reply):
                    self.saves.clear()
                    self.question.reset_mock()
                    self.question.return_value = reply
                    dialog = self._dialog()
                    self._rename(dialog)
                    close(dialog)
                    self.question.assert_called_once_with(
                        dialog,
                        EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
                        EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
                    )
                    self.assertEqual(self.saves, saves)
                    self.assertEqual(dialog.isVisible(), visible)
                    self.assertEqual(dialog.tree.topLevelItem(0).text(1), "Opened")

    def test_another_key_does_not_close_the_window(self):
        dialog = self._dialog()
        self._rename(dialog)
        QTest.keyClick(dialog, QtCore.Qt.Key.Key_F2)
        self.question.assert_not_called()
        self.assertTrue(dialog.isVisible())
        QTest.keyClick(dialog, QtCore.Qt.Key.Key_Return)
        self.assertEqual(self.saves, [["Opened", "Bid"]])
        self.assertFalse(dialog.isVisible())

    def test_every_kind_of_change_is_asked_about(self):
        self.question.return_value = None
        for name, change in (
            ("lock", self._lock),
            ("order", lambda dialog: self._move(dialog, dialog.btn_move_down)),
            ("new", lambda dialog: dialog._on_new_with_name("Done")),
        ):
            with self.subTest(change=name):
                self.question.reset_mock()
                dialog = self._dialog()
                change(dialog)
                dialog.close()
                self.question.assert_called_once()
                self.assertTrue(dialog.isVisible())

    def test_nothing_is_asked_without_a_change(self):
        def change_and_back(dialog):
            self._rename(dialog)
            self._rename(dialog, "Open")
            self._lock(dialog)
            self._lock(dialog)
            self._move(dialog, dialog.btn_move_down)
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
            dialog.btn_move_up.click()

        def delete_stored(dialog):
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                f"{_DIALOG_MODULE}.confirm_multi_delete", return_value=[("Open", "1")]
            ):
                dialog.btn_delete.click()

        for close_name, close in self.CLOSES:
            for name, steps in (
                ("nothing", lambda _dialog: None),
                ("taken back", change_and_back),
                ("blank new row", lambda dialog: dialog._on_new_with_name("")),
                ("stored delete", delete_stored),
            ):
                with self.subTest(close=close_name, steps=name):
                    dialog = self._dialog()
                    steps(dialog)
                    close(dialog)
                    self.assertFalse(dialog.isVisible())
        self.question.assert_not_called()

    def test_x_asks_about_a_name_still_being_typed(self):
        self.question.return_value = True
        dialog = self._dialog()
        dialog.activateWindow()
        self.app.processEvents()
        dialog.tree.editItem(dialog.tree.topLevelItem(0), 1)
        dialog.tree.findChild(QtWidgets.QLineEdit).setText("Typed")
        dialog.close()
        self.assertEqual(self.saves, [["Typed", "Bid"]])
        self.assertFalse(dialog.isVisible())

    def test_the_picker_of_the_cover_sheet_closes_without_a_question(self):
        for name, close in self.CLOSES:
            with self.subTest(close=name):
                dialog = self._dialog(menu_mode=False)
                self._rename(dialog)
                close(dialog)
                self.assertFalse(dialog.isVisible())
        self.question.assert_not_called()
        self.assertEqual(self.saves, [])

    def test_a_refused_save_keeps_the_window_and_the_typed_name(self):
        self.question.return_value = True
        self.stores = False
        dialog = self._dialog()
        self._rename(dialog)
        dialog.close()
        self.assertEqual(self.saves, [["Opened", "Bid"]])
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.tree.topLevelItem(0).text(1), "Opened")

    def test_another_error_keeps_the_window_and_the_typed_name(self):
        dialog = self._dialog(save_fn=Mock(side_effect=OSError("driver text")))
        self._rename(dialog)
        with patch(f"{_DIALOG_MODULE}.show_warning") as warning:
            dialog.btn_select.click()
        warning.assert_called_once()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.tree.topLevelItem(0).text(1), "Opened")

    def test_an_uncertain_save_closes_the_window_after_one_message(self):
        self.question.return_value = True

        def add(dialog):
            dialog._on_new_with_name("Won")
            dialog.btn_select.click()

        def delete_first(dialog):
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
            with patch(
                f"{_DIALOG_MODULE}.confirm_multi_delete", return_value=[("Open", "1")]
            ):
                dialog.btn_delete.click()

        def rename_and_x(dialog):
            self._rename(dialog)
            dialog.close()

        for menu_mode in (True, False):
            for name, act in (
                ("new", add),
                ("delete", delete_first),
                *([("x", rename_and_x)] if menu_mode else []),
            ):
                with (
                    self.subTest(menu_mode=menu_mode, act=name),
                    patch(f"{_DIALOG_MODULE}.show_warning") as warning,
                ):
                    error = RuntimeError(
                        UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
                    )
                    save = Mock(side_effect=error)
                    dialog = self._dialog(menu_mode=menu_mode, save_fn=save)
                    act(dialog)
                    warning.assert_called_once_with(
                        dialog, "Job Statuses", str(error), error
                    )
                    self.assertFalse(dialog.isVisible())
                    self.assertEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Rejected
                    )
                    save.assert_called_once()

    def test_a_queued_save_closes_the_window_only_when_it_is_stored(self):
        self.question.return_value = True
        sent = []
        dialog = self._dialog(
            save_async_fn=lambda _changes, completed: sent.append(completed) or True
        )
        self._rename(dialog)
        dialog.close()
        dialog.close()
        self.question.assert_called_once()
        self.assertTrue(dialog.isVisible())
        sent.pop()(False, None)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.tree.topLevelItem(0).text(1), "Opened")
        dialog.close()
        sent.pop()(True, {})
        self.assertFalse(dialog.isVisible())

    def test_a_lost_edit_lock_closes_without_a_question(self):
        dialog = self._dialog()
        self._rename(dialog)
        dialog.reject()
        self.question.assert_not_called()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.saves, [])


class JobStatusesOfAnotherUserTests(unittest.TestCase):
    OPENED = (("1", "Open", False), ("2", "Bid", False), ("3", "Won", True))

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        self.bus = EventBus()
        self.stored = self._statuses(*self.OPENED)
        self.saves = []

    @staticmethod
    def _statuses(*rows):
        return [JobStatus(*row, place) for place, row in enumerate(rows, start=1)]

    def _save(self, changes):
        self.saves.append(deepcopy(changes))
        return {}

    def _dialog(self, *, menu_mode=True, **callbacks):
        dialog = JobStatusesDialog(
            FakeIconProvider(),
            job_statuses=self.stored,
            menu_mode=menu_mode,
            callbacks=JobStatusesDialogCallbacks(
                **{
                    "save_fn": self._save,
                    "event_bus": self.bus,
                    "database_id": "db",
                    "reload_fn": lambda: self.stored,
                    **callbacks,
                }
            ),
        )
        self.addCleanup(delete, dialog)
        self.addCleanup(dialog.cleanup)
        dialog.show()
        return dialog

    def _change(self, *rows, database_id="db", families=("job_statuses",)):
        self.stored = self._statuses(*rows)
        self.bus.publish(
            AppEvents.REMOTE_MASTER_DATA_CHANGED,
            database_id=database_id,
            families=list(families),
        )

    def _box(self, dialog, row):
        holder = dialog.tree.itemWidget(dialog.tree.topLevelItem(row), 0)
        return holder.findChild(QtWidgets.QCheckBox)

    def _shown(self, dialog):
        return [
            (
                dialog.tree.topLevelItem(row).data(1, dialog._UID_ROLE),
                dialog.tree.topLevelItem(row).text(1),
                self._box(dialog, row).isChecked(),
            )
            for row in range(dialog.tree.topLevelItemCount())
        ]

    def _selected(self, dialog):
        return [item.text(1) for item in dialog.tree.selectedItems()]

    def test_deleted_added_renamed_locked_and_moved_statuses_are_shown(self):
        for menu_mode in (True, False):
            for name, rows in (
                ("deleted", self.OPENED[1:]),
                ("added in the middle", (*self.OPENED[:1], ("4", "New", True))),
                ("renamed", (("1", "Opened", False), *self.OPENED[1:])),
                ("locked", (("1", "Open", True), *self.OPENED[1:])),
                ("moved", (self.OPENED[2], self.OPENED[0], self.OPENED[1])),
                ("nothing left", ()),
            ):
                with self.subTest(name, menu_mode=menu_mode):
                    self.stored = self._statuses(*self.OPENED)
                    dialog = self._dialog(menu_mode=menu_mode)
                    self._change(*rows)
                    self.assertEqual(self._shown(dialog), list(rows))
                    self.assertFalse(dialog._has_unsaved_changes())
                    self.assertEqual(
                        [
                            (row.uid, row.name, row.locked, row.sequence)
                            for row in dialog.get_result().items
                        ],
                        [(*row, place) for place, row in enumerate(rows, start=1)],
                    )

    def test_only_a_readable_change_of_this_list_is_followed(self):
        dialog = self._dialog()
        unreadable = self._dialog(reload_fn=lambda: None)
        self._change(*self.OPENED[1:], database_id="other")
        self._change(*self.OPENED[1:], families=("employees",))
        self.assertEqual(self._shown(dialog), list(self.OPENED))
        self._change(*self.OPENED[1:])
        self.assertEqual(self._shown(unreadable), list(self.OPENED))
        self.assertEqual(self._shown(dialog), list(self.OPENED[1:]))
        dialog.cleanup()
        self._change(*self.OPENED)
        self.assertEqual(self._shown(dialog), list(self.OPENED[1:]))

    def test_a_saved_window_ignores_later_changes(self):
        dialog = self._dialog(save_fn=lambda _changes: {"new_0": "9"})
        dialog._on_new_with_name("Mine")
        dialog.btn_select.click()
        self._change(*self.OPENED, ("9", "Mine", False))
        self.assertEqual(
            [row.uid for row in dialog.get_result().items], ["1", "2", "3", "9"]
        )

    def test_typed_changes_stay_and_are_saved_with_the_new_list(self):
        dialog = self._dialog()
        dialog.tree.topLevelItem(0).setText(1, "Typed")
        self._box(dialog, 1).click()
        dialog._on_new_with_name("Mine")
        self._change(
            ("1", "Other", True), ("4", "Added", False), ("2", "Bid now", False)
        )
        self.assertEqual(
            self._shown(dialog),
            [
                ("1", "Typed", True),
                ("4", "Added", False),
                ("2", "Bid now", True),
                ("new_0", "Mine", False),
            ],
        )
        self.assertEqual(self._selected(dialog), ["Mine"])
        self.assertTrue(dialog._has_unsaved_changes())
        dialog.btn_select.click()
        (changes,) = self.saves
        self.assertEqual(
            [
                (row["uid"], row["name"], row["locked"], row["sequence"])
                for row in changes["updated"] + changes["new"]
            ],
            [
                ("1", "Typed", True, 1),
                ("2", "Bid now", True, 3),
                ("4", "Added", False, 2),
                ("new_0", "Mine", False, 4),
            ],
        )

    def test_an_order_changed_here_stays(self):
        dialog = self._dialog()
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        dialog.btn_move_down.click()
        dialog._on_new_with_name("Mine")
        self._change(self.OPENED[2], ("4", "Added", False), *self.OPENED[:2])
        self.assertEqual(
            [name for _uid, name, _locked in self._shown(dialog)],
            ["Bid", "Open", "Won", "Mine", "Added"],
        )
        self.assertEqual(self._selected(dialog), ["Mine"])
        self.assertTrue(dialog._has_unsaved_changes())

    def test_the_order_of_another_user_is_followed_after_an_own_delete(self):
        dialog = self._dialog()
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        with patch(
            f"{_DIALOG_MODULE}.confirm_multi_delete", return_value=[("Open", "1")]
        ):
            dialog.btn_delete.click()
        self._change(self.OPENED[2], self.OPENED[1])
        self.assertEqual(self._shown(dialog), [self.OPENED[2], self.OPENED[1]])

    def test_the_selection_stays_on_its_status_and_never_moves_to_another(self):
        for name, selected, rows, left in (
            ("another deleted", ("Won",), self.OPENED[1:], ["Won"]),
            ("selected deleted", ("Open",), self.OPENED[1:], []),
            ("one of two deleted", ("Open", "Won"), self.OPENED[1:], ["Won"]),
            ("moved", ("Won",), self.OPENED[::-1], ["Won"]),
        ):
            with self.subTest(name):
                self.stored = self._statuses(*self.OPENED)
                dialog = self._dialog(menu_mode=False)
                for row, (_uid, text, _locked) in enumerate(self.OPENED):
                    if text == selected[0]:
                        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(row))
                for row, (_uid, text, _locked) in enumerate(self.OPENED):
                    dialog.tree.topLevelItem(row).setSelected(text in selected)
                self._change(*rows)
                current = dialog.tree.currentItem()
                self.assertEqual(
                    current.text(1) if current else None,
                    selected[0] if selected[0] in left else None,
                )
                self.assertEqual(self._selected(dialog), left)
                self.assertEqual(dialog.btn_select.isEnabled(), len(left) == 1)
                self.assertEqual(dialog.btn_delete.isEnabled(), bool(left))

    def test_the_filter_covers_the_new_rows(self):
        dialog = self._dialog()
        dialog.edit_find.setText("won")
        self._change(*self.OPENED, ("4", "Lost", False), ("5", "Won twice", False))
        self.assertEqual(
            [
                dialog.tree.topLevelItem(row).text(1)
                for row in range(dialog.tree.topLevelItemCount())
                if not dialog.tree.topLevelItem(row).isHidden()
            ],
            ["Won", "Won twice"],
        )

    def test_a_name_being_typed_survives_another_users_change(self):
        dialog = self._dialog()
        dialog.tree.editItem(dialog.tree.topLevelItem(1), 1)
        editor = dialog.tree.viewport().findChild(QtWidgets.QLineEdit)
        editor.setText("Being typed")
        self._change(*self.OPENED[1:], ("4", "Added", False))
        self.assertEqual(editor.text(), "Being typed")
        QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(self._shown(dialog)[0], ("2", "Being typed", False))

    def test_a_blocked_window_shows_new_rows_it_does_not_let_change(self):
        dialog = self._dialog()
        editable = QtCore.Qt.ItemFlag.ItemIsEditable
        self._change(("1", "Opened", False), *self.OPENED[1:])
        self.assertTrue(self._box(dialog, 0).isEnabled())
        self.assertTrue(dialog.tree.topLevelItem(0).flags() & editable)
        dialog.set_interactive(False)
        self._change(*self.OPENED, ("4", "Added", False))
        self.assertFalse(self._box(dialog, 3).isEnabled())
        self.assertFalse(dialog.tree.topLevelItem(3).flags() & editable)
        dialog.set_interactive(True)
        self.assertTrue(self._box(dialog, 3).isEnabled())
        self.assertTrue(dialog.tree.topLevelItem(3).flags() & editable)

    def test_the_own_queued_delete_and_its_announced_change_remove_the_row_once(self):
        def save_async(_changes, completed):
            self._change(*self.OPENED[1:])
            completed(True, {})
            return True

        dialog = self._dialog(save_async_fn=save_async)
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
        with patch(
            f"{_DIALOG_MODULE}.confirm_multi_delete", return_value=[("Open", "1")]
        ):
            dialog.btn_delete.click()
        self.assertEqual(self._shown(dialog), list(self.OPENED[1:]))


class JobStatusesDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = JobStatusesDialog(Mock())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(self, dialog, "Job Statuses", ["Find:"])
