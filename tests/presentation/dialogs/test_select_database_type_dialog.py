import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock

from PySide6 import QtCore, QtWidgets
from shiboken6 import delete

from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseBackend,
)
from ost_visualizer.presentation.config import (
    COMPACT_MARGINS,
    COMPACT_SPACING,
    SELECT_DATABASE_TYPE_DIALOG_WIDTH,
)
from ost_visualizer.presentation.dialogs.select_database_type_dialog import (
    SelectDatabaseTypeDialog,
)
from ost_visualizer.presentation.texts import (
    SELECT_DATABASE_TYPE_DIALOG_OPTION_MICROSOFT_ACCESS,
    SELECT_DATABASE_TYPE_DIALOG_OPTION_MICROSOFT_SQL_SERVER,
)
from tests.helpers.sql.database_foundation_support import (
    _app as _database_foundation_support__app,
    _IconProvider as _database_foundation_support__IconProvider,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


class SelectDatabaseTypeDialogSqlDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _database_foundation_support__app()
        cls.icon_provider = _database_foundation_support__IconProvider()

    def test_database_type_defaults_to_access(self):
        self.assertEqual(SELECT_DATABASE_TYPE_DIALOG_WIDTH, 270)
        dialog = SelectDatabaseTypeDialog(self.icon_provider)
        try:
            margins = dialog.layout().contentsMargins()
            self.assertEqual(
                (margins.left(), margins.top(), margins.right(), margins.bottom()),
                COMPACT_MARGINS,
            )
            self.assertEqual(dialog.layout().spacing(), COMPACT_SPACING)
            self.assertEqual(dialog.size().width(), SELECT_DATABASE_TYPE_DIALOG_WIDTH)
            self.assertEqual(dialog.minimumSize(), dialog.maximumSize())
            self.assertEqual(
                dialog.button_box.orientation(), QtCore.Qt.Orientation.Vertical
            )
            self.assertEqual(
                dialog.layout().itemAt(1).alignment(),
                QtCore.Qt.AlignmentFlag.AlignBottom,
            )
            self.assertTrue(dialog.access_radio.isChecked())
            self.assertEqual(dialog.selected_backend(), DatabaseBackend.ACCESS)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
            dialog.sql_server_radio.setChecked(True)
            self.assertFalse(dialog.access_radio.isChecked())
            self.assertEqual(dialog.selected_backend(), DatabaseBackend.SQL_SERVER)
            dialog.button_box.button(
                QtWidgets.QDialogButtonBox.StandardButton.Ok
            ).click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.cleanup()
            dialog.deleteLater()

    def test_each_option_names_its_type_and_cancel_closes_the_dialog(self):
        dialog = SelectDatabaseTypeDialog(self.icon_provider)
        self.addCleanup(delete, dialog)
        for option, text, backend in (
            (
                dialog.sql_server_radio,
                SELECT_DATABASE_TYPE_DIALOG_OPTION_MICROSOFT_SQL_SERVER,
                DatabaseBackend.SQL_SERVER,
            ),
            (
                dialog.access_radio,
                SELECT_DATABASE_TYPE_DIALOG_OPTION_MICROSOFT_ACCESS,
                DatabaseBackend.ACCESS,
            ),
        ):
            option.click()
            self.assertEqual(option.text(), text)
            self.assertEqual(dialog.selected_backend(), backend)
        dialog.show()
        dialog.button_box.button(
            QtWidgets.QDialogButtonBox.StandardButton.Cancel
        ).click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)


class SelectDatabaseTypeDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = SelectDatabaseTypeDialog(Mock())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(
            self, dialog, "Select Database Type", ["Select database type:"]
        )
