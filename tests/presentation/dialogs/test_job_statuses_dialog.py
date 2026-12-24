import os
import unittest
from copy import deepcopy
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.domain.entities.cover_sheet import JobStatus
from ost_visualizer.domain.entities.identity_refs import UsedItems
from ost_visualizer.presentation.dialogs.job_statuses_dialog import (
    JobStatusesDialog,
    JobStatusesDialogCallbacks,
)
from ost_visualizer.presentation.texts import (
    JOB_STATUSES_DIALOG_BUTTON_MOVE_DOWN,
    JOB_STATUSES_DIALOG_BUTTON_MOVE_UP,
)
from tests.helpers.workspace_state import with_workspace_state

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
