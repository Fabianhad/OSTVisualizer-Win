import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from unittest.mock import Mock

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete

from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseBackend,
)
from ost_visualizer.presentation.dialogs.new_database_type_dialog import (
    NewDatabaseTypeDialog,
)
from ost_visualizer.presentation.texts import (
    NEW_DATABASE_TYPE_DIALOG_LABEL_CLICK_HERE_IF_YOU_ARE_A_MEMBER,
    NEW_DATABASE_TYPE_DIALOG_LABEL_CLICK_HERE_IF_YOU_ARE_A_STANDARD_USER,
    NEW_DATABASE_TYPE_DIALOG_TITLE_MICROSOFT_ACCESS_DATABASE_MOST_USERS,
    NEW_DATABASE_TYPE_DIALOG_TITLE_MICROSOFT_SQL_SERVER_DATABASE,
)
from tests.helpers.sql.database_foundation_support import (
    _app as _database_foundation_support__app,
    _IconProvider as _database_foundation_support__IconProvider,
)
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)


class NewDatabaseTypeDialogSqlDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _database_foundation_support__app()
        cls.icon_provider = _database_foundation_support__IconProvider()

    def test_new_database_type_panels_select_expected_backend(self):
        access = NewDatabaseTypeDialog(self.icon_provider)
        try:
            self.assertIsNone(access.selected_backend())
            access.access_button.click()
            self.assertEqual(access.selected_backend(), DatabaseBackend.ACCESS)
            self.assertEqual(access.result(), QtWidgets.QDialog.DialogCode.Accepted)
            access.reject()
            self.assertIsNone(access.selected_backend())
        finally:
            access.cleanup()
            access.deleteLater()
        sql = NewDatabaseTypeDialog(self.icon_provider)
        try:
            sql.sql_server_button.click()
            self.assertEqual(sql.selected_backend(), DatabaseBackend.SQL_SERVER)
            self.assertEqual(sql.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            sql.cleanup()
            sql.deleteLater()

    def test_esc_and_the_window_x_close_without_a_choice(self):
        for close in (
            lambda dialog: QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape),
            lambda dialog: dialog.close(),
        ):
            dialog = NewDatabaseTypeDialog(self.icon_provider)
            self.addCleanup(delete, dialog)
            dialog.show()
            close(dialog)
            self.assertFalse(dialog.isVisible())
            self.assertIsNone(dialog.selected_backend())
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)

    def test_each_panel_describes_the_type_it_selects(self):
        dialog = NewDatabaseTypeDialog(self.icon_provider)
        self.addCleanup(delete, dialog)
        self.assertEqual(
            [
                label.text()
                for label in dialog.access_button.findChildren(QtWidgets.QLabel)
            ],
            [
                NEW_DATABASE_TYPE_DIALOG_TITLE_MICROSOFT_ACCESS_DATABASE_MOST_USERS,
                NEW_DATABASE_TYPE_DIALOG_LABEL_CLICK_HERE_IF_YOU_ARE_A_STANDARD_USER,
            ],
        )
        self.assertEqual(
            [
                label.text()
                for label in dialog.sql_server_button.findChildren(QtWidgets.QLabel)
            ],
            [
                NEW_DATABASE_TYPE_DIALOG_TITLE_MICROSOFT_SQL_SERVER_DATABASE,
                NEW_DATABASE_TYPE_DIALOG_LABEL_CLICK_HERE_IF_YOU_ARE_A_MEMBER,
            ],
        )


class NewDatabaseTypeDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = NewDatabaseTypeDialog(Mock())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(self, dialog, "New Database Type", [])
