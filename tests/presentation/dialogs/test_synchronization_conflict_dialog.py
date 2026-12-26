import os
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.conflict_resolution_dtos import (
    ConflictResolutionAction,
)
from ost_visualizer.presentation.dialogs.synchronization_conflict_dialog import (
    SynchronizationConflictDialog,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


class SynchronizationConflictDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_each_button_keeps_its_own_captured_resolution_action(self):
        labels = {
            "Reload": ConflictResolutionAction.RELOAD,
            "Discard Draft": ConflictResolutionAction.DISCARD_DRAFT,
            "Cancel": ConflictResolutionAction.CANCEL_READ_ONLY,
        }
        for label, expected in labels.items():
            with self.subTest(label=label):
                dialog = SynchronizationConflictDialog(
                    Mock(), "Conflict", tuple(labels.values())
                )
                self.addCleanup(delete, dialog)
                box = dialog.findChild(QtWidgets.QDialogButtonBox)
                self.assertCountEqual([b.text() for b in box.buttons()], list(labels))
                self.assertEqual(
                    dialog.selected_action(), ConflictResolutionAction.CANCEL_READ_ONLY
                )
                next(
                    button for button in box.buttons() if button.text() == label
                ).click()
                self.assertEqual(dialog.selected_action(), expected)
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_window_rejection_does_not_select_reload(self):
        dialog = SynchronizationConflictDialog(
            Mock(), "Conflict", (ConflictResolutionAction.RELOAD,)
        )
        self.addCleanup(delete, dialog)
        box = dialog.findChild(QtWidgets.QDialogButtonBox)
        self.assertEqual([b.text() for b in box.buttons()], ["Reload"])
        dialog.reject()
        self.assertEqual(
            dialog.selected_action(), ConflictResolutionAction.CANCEL_READ_ONLY
        )
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_the_dialog_shows_the_message_it_was_given(self):
        dialog = SynchronizationConflictDialog(
            Mock(), "Another user renamed Page 1.", tuple(ConflictResolutionAction)
        )
        self.addCleanup(delete, dialog)
        (label,) = dialog.findChildren(QtWidgets.QLabel)
        self.assertEqual(label.text(), "Another user renamed Page 1.")
        self.assertTrue(label.wordWrap())


class SynchronizationConflictDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = SynchronizationConflictDialog(
            Mock(), "Conflict", tuple(ConflictResolutionAction)
        )
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "SQL Edit Conflict", ["Conflict"]
        )
