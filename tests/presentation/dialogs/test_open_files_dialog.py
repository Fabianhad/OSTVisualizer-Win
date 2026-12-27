import json
import os
import secrets
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
    SqlDatabaseCatalogEntry,
)
from ost_visualizer.domain.aggregates.workspace_state_aggregate import (
    WorkspaceStateAggregate,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseBackend,
    DatabaseDescriptor,
    SqlAuthenticationMode,
    SqlServerDatabaseLocation,
    credential_target_for,
)
from ost_visualizer.domain.entities.file_state import FileEntry
from ost_visualizer.infrastructure.persistence.repositories.json_workspace_state_repository import (
    JsonWorkspaceStateRepository,
)
from ost_visualizer.infrastructure.sql.schema_definition import (
    SQL_SCHEMA_V1,
)
from ost_visualizer.presentation.dialogs.open_files_dialog import OpenFilesDialog
from ost_visualizer.presentation.dialogs.sql_connection_dialog import (
    SqlConnectionDialogResult,
)
from ost_visualizer.presentation.dialogs.sql_database_dialog import (
    SqlDatabasePropertiesResult,
)
from ost_visualizer.presentation.texts import (
    OPEN_FILES_DIALOG_MESSAGE_ARE_YOU_SURE_YOU_WANT_TO,
    OPEN_FILES_DIALOG_MESSAGE_SQL_SERVER_SUPPORT_IS_UNAVAILABLE_IN,
    OPEN_FILES_DIALOG_MESSAGE_THE_SAVED_SQL_SERVER_CONNECTION_WAS,
    OPEN_FILES_DIALOG_MESSAGE_THE_SQL_SERVER_CONNECTION_COULD_NOT,
    OPEN_FILES_DIALOG_MESSAGE_THIS_FILE_IS_ALREADY_IN_THE,
    OPEN_FILES_DIALOG_MESSAGE_THIS_REMOVES_ONLY_THE_SAVED_CONNECTION,
    OPEN_FILES_DIALOG_TITLE_CONFIRM_REMOVAL,
    OPEN_FILES_DIALOG_TITLE_DATABASE_CONNECTION_UPDATED,
    OPEN_FILES_DIALOG_TITLE_FILE_ALREADY_ADDED,
    OPEN_FILES_DIALOG_TITLE_SQL_SERVER,
)
from tests.helpers.sql.database_foundation_support import (
    OpenFilesDialog as _database_foundation_support_OpenFilesDialog,
    _app as _database_foundation_support__app,
    _Catalog as _database_foundation_support__Catalog,
    _CredentialStore as _database_foundation_support__CredentialStore,
    _IconProvider as _database_foundation_support__IconProvider,
    _SqlDatabaseCreator as _database_foundation_support__SqlDatabaseCreator,
)
from tests.helpers.startup_database import (
    StartupOpenFilesDialog as _startup_database_StartupOpenFilesDialog,
)
from tests.helpers.workspace_state import make_workspace_state_model
from tests.presentation.dialogs.dialog_layout_support import (
    assert_every_control_has_its_own_place,
)
from tests.presentation.utils.header_support import (
    _app as _header_support__app,
    _IconProvider as _header_support__IconProvider,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class OpenFilesDialogSqlDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _database_foundation_support__app()
        cls.icon_provider = _database_foundation_support__IconProvider()

    def test_access_choice_delegates_to_existing_file_picker(self):
        class _AcceptedAccessDialog:
            def __init__(self, _icon_provider, _parent=None):
                pass

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

            def selected_backend(self):
                return DatabaseBackend.ACCESS

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        with tempfile.TemporaryDirectory() as temp_dir:
            path = str(Path(temp_dir) / "sample.mdb")
            Path(path).touch()
            dialog = _database_foundation_support_OpenFilesDialog(
                self.icon_provider, None, [], None
            )
            try:
                with (
                    patch(
                        "ost_visualizer.presentation.dialogs.open_files_dialog."
                        "SelectDatabaseTypeDialog",
                        _AcceptedAccessDialog,
                    ),
                    patch.object(
                        QtWidgets.QFileDialog,
                        "getOpenFileName",
                        return_value=(path, "Microsoft Access Database (*.mdb)"),
                    ),
                ):
                    dialog._on_find()
                self.assertEqual(len(dialog.file_entries), 1)
                self.assertEqual(dialog.file_entries[0].file_path, path)
                self.assertEqual(dialog.file_entries[0].backend, DatabaseBackend.ACCESS)
                self.assertTrue(dialog.file_entries[0].is_checked)
                self.assertEqual(dialog.table.topLevelItemCount(), 1)
                self.assertEqual(dialog.table.topLevelItem(0).text(1), "Access")
                with (
                    patch(
                        "ost_visualizer.presentation.dialogs.open_files_dialog."
                        "SelectDatabaseTypeDialog",
                        _AcceptedAccessDialog,
                    ),
                    patch.object(
                        QtWidgets.QFileDialog,
                        "getOpenFileName",
                        return_value=(path, "Microsoft Access Database (*.mdb)"),
                    ),
                    patch(
                        "ost_visualizer.presentation.dialogs.open_files_dialog.show_info"
                    ) as info,
                ):
                    dialog._on_find()
                info.assert_called_once_with(
                    dialog,
                    OPEN_FILES_DIALOG_TITLE_FILE_ALREADY_ADDED,
                    OPEN_FILES_DIALOG_MESSAGE_THIS_FILE_IS_ALREADY_IN_THE,
                )
                self.assertEqual(len(dialog.file_entries), 1)
            finally:
                dialog.cleanup()
                dialog.deleteLater()

    def test_database_type_choice_routes_to_matching_picker_or_nothing(self):
        def type_dialog(backend, result):
            class _TypeDialog:
                def __init__(self, _icon_provider, _parent=None):
                    pass

                def exec(self):
                    return result

                def selected_backend(self):
                    return backend

                def cleanup(self):
                    pass

                def deleteLater(self):
                    pass

            return _TypeDialog

        accepted = QtWidgets.QDialog.DialogCode.Accepted
        rejected = QtWidgets.QDialog.DialogCode.Rejected
        cases = (
            ("access", DatabaseBackend.ACCESS, accepted, "_open_access_file_picker"),
            (
                "sql",
                DatabaseBackend.SQL_SERVER,
                accepted,
                "_open_sql_server_connection",
            ),
            ("cancelled", DatabaseBackend.ACCESS, rejected, None),
        )
        for label, backend, result, expected in cases:
            with self.subTest(choice=label):
                dialog = _database_foundation_support_OpenFilesDialog(
                    self.icon_provider, None, [], None
                )
                try:
                    with (
                        patch(
                            "ost_visualizer.presentation.dialogs.open_files_dialog."
                            "SelectDatabaseTypeDialog",
                            type_dialog(backend, result),
                        ),
                        patch.object(
                            dialog, "_open_access_file_picker"
                        ) as access_picker,
                        patch.object(
                            dialog, "_open_sql_server_connection"
                        ) as sql_picker,
                    ):
                        dialog._on_find()
                    self.assertEqual(
                        access_picker.call_count,
                        1 if expected == "_open_access_file_picker" else 0,
                    )
                    self.assertEqual(
                        sql_picker.call_count,
                        1 if expected == "_open_sql_server_connection" else 0,
                    )
                finally:
                    dialog.cleanup()
                    dialog.deleteLater()

    def test_sql_selection_saves_descriptor_and_credential_separately(self):
        password = secrets.token_urlsafe(24)
        initial_location = SqlServerDatabaseLocation(
            server="localhost",
            database="",
            authentication_mode=SqlAuthenticationMode.SQL_SERVER,
            username="test-user",
        )
        result = SqlConnectionDialogResult(initial_location, password)
        selected = SqlDatabaseCatalogEntry(
            name="OSTV_TEST_123",
            database_guid="00000000-0000-0000-0000-000000000123",
            state="ONLINE",
            is_compatible=True,
        )

        class _ConnectionDialog:
            def __init__(self, _icon_provider, _parent=None):
                pass

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

            def result_data(self):
                return result

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        class _DatabaseDialog:
            def __init__(
                self,
                _icon_provider,
                _mode,
                _sql_catalog,
                _sql_database_creator,
                _parent=None,
                *,
                connection=None,
                databases=(),
                schema_change_allowed_fn=None,
            ):
                _ = connection, databases, schema_change_allowed_fn

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

            def result_data(self):
                return SqlDatabasePropertiesResult(
                    location=SqlServerDatabaseLocation(
                        server="localhost",
                        database=selected.name,
                        authentication_mode=SqlAuthenticationMode.SQL_SERVER,
                        username="test-user",
                        database_guid=selected.database_guid,
                    ),
                    schema_version=selected.schema_version,
                    password=password,
                )

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        store = _database_foundation_support__CredentialStore()
        catalog = _database_foundation_support__Catalog([selected])
        dialog = _database_foundation_support_OpenFilesDialog(
            self.icon_provider,
            None,
            [],
            None,
            sql_catalog=catalog,
            credential_store=store,
            sql_database_creator=_database_foundation_support__SqlDatabaseCreator(),
        )
        try:
            with (
                patch(
                    "ost_visualizer.presentation.dialogs.open_files_dialog."
                    "SqlConnectionDialog",
                    _ConnectionDialog,
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.open_files_dialog."
                    "SqlDatabasePropertiesDialog",
                    _DatabaseDialog,
                ),
            ):
                dialog._open_sql_server_connection()
            self.assertEqual(len(dialog.file_entries), 1)
            entry = dialog.file_entries[0]
            self.assertEqual(entry.backend, DatabaseBackend.SQL_SERVER)
            self.assertEqual(entry.descriptor.sql_location.database, selected.name)
            self.assertEqual(entry.descriptor.sql_location.username, "test-user")
            self.assertTrue(entry.is_checked)
            self.assertEqual(catalog.calls, [(initial_location, password)])
            self.assertEqual(store.deleted, [])
            serialized = json.dumps(entry.to_dict())
            self.assertNotIn(password, serialized)
            target = credential_target_for(entry.database_id)
            self.assertEqual(store.passwords[target], ("test-user", password))
        finally:
            dialog.cleanup()
            dialog.deleteLater()

    def test_reconnecting_duplicate_sql_descriptor_refreshes_credential(self):
        password = secrets.token_urlsafe(24)
        guid = "00000000-0000-0000-0000-000000000123"
        existing_location = SqlServerDatabaseLocation(
            server="localhost",
            database="OSTV_TEST_123",
            authentication_mode=SqlAuthenticationMode.SQL_SERVER,
            username="test-user",
            database_guid=guid,
        )
        result = SqlConnectionDialogResult(
            SqlServerDatabaseLocation(
                server="localhost",
                database="",
                authentication_mode=SqlAuthenticationMode.SQL_SERVER,
                username="test-user",
            ),
            password,
        )
        selected = SqlDatabaseCatalogEntry(
            name="OSTV_TEST_123",
            database_guid=guid,
            state="ONLINE",
            is_compatible=True,
        )

        class _ConnectionDialog:
            def __init__(self, _icon_provider, _parent=None):
                pass

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

            def result_data(self):
                return result

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        class _DatabaseDialog:
            def __init__(
                self,
                _icon_provider,
                _mode,
                _sql_catalog,
                _sql_database_creator,
                _parent=None,
                *,
                connection=None,
                databases=(),
                schema_change_allowed_fn=None,
            ):
                _ = connection, databases, schema_change_allowed_fn

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

            def result_data(self):
                return SqlDatabasePropertiesResult(
                    location=existing_location,
                    schema_version=selected.schema_version,
                    password=password,
                )

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        store = _database_foundation_support__CredentialStore()
        dialog = _database_foundation_support_OpenFilesDialog(
            self.icon_provider,
            None,
            [
                FileEntry.for_descriptor(
                    DatabaseDescriptor.for_sql_server(
                        existing_location, schema_version=SQL_SCHEMA_V1.version
                    ),
                    is_checked=False,
                )
            ],
            None,
            sql_catalog=_database_foundation_support__Catalog([selected]),
            credential_store=store,
            sql_database_creator=_database_foundation_support__SqlDatabaseCreator(),
        )
        try:
            with (
                patch(
                    "ost_visualizer.presentation.dialogs.open_files_dialog."
                    "SqlConnectionDialog",
                    _ConnectionDialog,
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.open_files_dialog."
                    "SqlDatabasePropertiesDialog",
                    _DatabaseDialog,
                ),
                patch(
                    "ost_visualizer.presentation.dialogs.open_files_dialog.show_info"
                ) as info,
            ):
                dialog._open_sql_server_connection()
            info.assert_called_once_with(
                dialog,
                OPEN_FILES_DIALOG_TITLE_DATABASE_CONNECTION_UPDATED,
                OPEN_FILES_DIALOG_MESSAGE_THE_SAVED_SQL_SERVER_CONNECTION_WAS,
            )
            self.assertEqual(store.deleted, [])
            self.assertEqual(dialog.table.topLevelItemCount(), 1)
            self.assertEqual(len(dialog.file_entries), 1)
            self.assertTrue(dialog.file_entries[0].is_checked)
            target = credential_target_for(dialog.file_entries[0].database_id)
            self.assertEqual(store.passwords[target], ("test-user", password))
        finally:
            dialog.cleanup()
            dialog.deleteLater()

    def test_cancelled_open_files_dialog_removes_new_sql_credential(self):
        password = secrets.token_urlsafe(24)
        location = SqlServerDatabaseLocation(
            server="localhost",
            database="OSTV_TEST_CANCELLED",
            authentication_mode=SqlAuthenticationMode.SQL_SERVER,
            username="test-user",
            database_guid="00000000-0000-0000-0000-000000000222",
        )
        store = _database_foundation_support__CredentialStore()
        dialog = _database_foundation_support_OpenFilesDialog(
            self.icon_provider,
            None,
            [],
            None,
            credential_store=store,
        )
        target = credential_target_for(
            DatabaseDescriptor.for_sql_server(
                location, schema_version=SQL_SCHEMA_V1.version
            ).database_id
        )
        dialog._save_sql_result(
            SqlDatabasePropertiesResult(location, SQL_SCHEMA_V1.version, password)
        )
        self.assertIn(target, store.passwords)
        dialog.cleanup()
        dialog.deleteLater()
        self.assertNotIn(target, store.passwords)
        self.assertEqual(store.deleted, [target])

    def test_cancelled_reconnect_restores_previous_sql_credential(self):
        old_password = secrets.token_urlsafe(24)
        new_password = secrets.token_urlsafe(24)
        location = SqlServerDatabaseLocation(
            server="localhost",
            database="OSTV_TEST_RECONNECT",
            authentication_mode=SqlAuthenticationMode.SQL_SERVER,
            username="test-user",
            database_guid="00000000-0000-0000-0000-000000000223",
        )
        descriptor = DatabaseDescriptor.for_sql_server(
            location, schema_version=SQL_SCHEMA_V1.version
        )
        target = credential_target_for(descriptor.database_id)
        store = _database_foundation_support__CredentialStore()
        store.write_password(target, location.username, old_password)
        dialog = _database_foundation_support_OpenFilesDialog(
            self.icon_provider,
            None,
            [FileEntry.for_descriptor(descriptor)],
            None,
            credential_store=store,
        )
        with patch("ost_visualizer.presentation.dialogs.open_files_dialog.show_info"):
            dialog._save_sql_result(
                SqlDatabasePropertiesResult(
                    location, SQL_SCHEMA_V1.version, new_password
                )
            )
        self.assertEqual(store.passwords[target][1], new_password)
        dialog.cleanup()
        dialog.deleteLater()
        self.assertEqual(store.passwords[target][1], old_password)

    def test_committed_open_files_dialog_retains_new_sql_credential(self):
        password = secrets.token_urlsafe(24)
        location = SqlServerDatabaseLocation(
            server="localhost",
            database="OSTV_TEST_COMMITTED",
            authentication_mode=SqlAuthenticationMode.SQL_SERVER,
            username="test-user",
            database_guid="00000000-0000-0000-0000-000000000224",
        )
        descriptor = DatabaseDescriptor.for_sql_server(
            location, schema_version=SQL_SCHEMA_V1.version
        )
        target = credential_target_for(descriptor.database_id)
        store = _database_foundation_support__CredentialStore()
        dialog = _database_foundation_support_OpenFilesDialog(
            self.icon_provider,
            None,
            [],
            None,
            credential_store=store,
        )
        dialog._save_sql_result(
            SqlDatabasePropertiesResult(location, SQL_SCHEMA_V1.version, password)
        )
        self.assertEqual(dialog.commit_credential_changes(), {descriptor.database_id})
        dialog.cleanup()
        dialog.deleteLater()
        self.assertEqual(store.passwords[target], (location.username, password))
        self.assertEqual(store.deleted, [])

    def test_committed_dialog_restores_credential_of_entry_removed_before_commit(self):
        password = secrets.token_urlsafe(24)
        location = SqlServerDatabaseLocation(
            server="localhost",
            database="OSTV_TEST_REMOVED",
            authentication_mode=SqlAuthenticationMode.SQL_SERVER,
            username="test-user",
            database_guid="00000000-0000-0000-0000-000000000225",
        )
        descriptor = DatabaseDescriptor.for_sql_server(
            location, schema_version=SQL_SCHEMA_V1.version
        )
        target = credential_target_for(descriptor.database_id)
        store = _database_foundation_support__CredentialStore()
        dialog = _database_foundation_support_OpenFilesDialog(
            self.icon_provider,
            None,
            [],
            None,
            credential_store=store,
        )
        dialog._save_sql_result(
            SqlDatabasePropertiesResult(location, SQL_SCHEMA_V1.version, password)
        )
        self.assertIn(target, store.passwords)
        dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
        with patch(
            "ost_visualizer.presentation.dialogs.open_files_dialog.confirm",
            return_value=True,
        ) as confirm:
            dialog._on_remove()
        self.assertIn(
            "The server database will not be deleted.", confirm.call_args.args[2]
        )
        self.assertEqual(dialog.file_entries, [])
        self.assertEqual(dialog.commit_credential_changes(), set())
        self.assertNotIn(target, store.passwords)
        dialog.cleanup()
        dialog.deleteLater()


class OpenFilesSortedIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _header_support__app()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_path = Path(self.temp_dir.name) / "workspace_state.json"
        self.model = WorkspaceStateAggregate(
            JsonWorkspaceStateRepository(self.state_path)
        )

    def tearDown(self):
        self.app.processEvents()
        self.temp_dir.cleanup()

    def test_open_databases_remove_uses_stable_identity_after_sorting(self):
        zulu_path = Path(self.temp_dir.name) / "Zulu.mdb"
        alpha_path = Path(self.temp_dir.name) / "Alpha.mdb"
        zulu_path.touch()
        alpha_path.touch()
        dialog = OpenFilesDialog(
            _header_support__IconProvider(),
            None,
            [FileEntry(str(zulu_path)), FileEntry(str(alpha_path))],
            None,
            workspace_state_model=self.model,
        )
        self.assertEqual(dialog.table.topLevelItem(0).text(2), "Alpha")
        dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
        self.assertTrue(dialog.remove_button.isEnabled())
        with mock.patch(
            "ost_visualizer.presentation.dialogs.open_files_dialog.confirm",
            return_value=False,
        ) as declined:
            dialog._on_remove()
        declined.assert_called_once_with(
            dialog,
            OPEN_FILES_DIALOG_TITLE_CONFIRM_REMOVAL,
            'Are you sure you want to remove "Alpha" from the list?',
        )
        self.assertEqual(len(dialog.file_entries), 2)
        with mock.patch(
            "ost_visualizer.presentation.dialogs.open_files_dialog.confirm",
            return_value=True,
        ):
            dialog._on_remove()
        self.assertEqual(
            [entry.descriptor.display_name for entry in dialog.file_entries],
            ["Zulu"],
        )
        self.assertEqual(dialog.table.topLevelItemCount(), 1)
        self.assertEqual(dialog.table.topLevelItem(0).text(2), "Zulu")
        dialog.close()
        dialog.cleanup()
        dialog.deleteLater()


class OpenFilesStartupStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_saved_sql_checkbox_remains_enabled_and_interactive(self):
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="UNAVAILABLE_SQL"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        dialog = _startup_database_StartupOpenFilesDialog(
            SimpleNamespace(set_window_icon=lambda _widget: None),
            None,
            [FileEntry.for_descriptor(descriptor, is_checked=True)],
            None,
        )
        try:
            checkbox = dialog._checkboxes[0]
            self.assertTrue(checkbox.isEnabled())
            checkbox.click()
            self.assertFalse(dialog.get_file_entries()[0].is_checked)
            checkbox.click()
            self.assertTrue(dialog.get_file_entries()[0].is_checked)
        finally:
            dialog.cleanup()
            dialog.deleteLater()

    def test_open_files_cleanup_tolerates_destroyed_parent(self):
        parent = QtWidgets.QDialog()
        dialog = _startup_database_StartupOpenFilesDialog(
            SimpleNamespace(set_window_icon=lambda _widget: None),
            parent,
            [],
            None,
        )
        delete(parent)
        self.assertFalse(isValid(dialog))
        dialog.cleanup()
        dialog.cleanup()
        self.assertEqual(dialog.file_entries, [])
        self.assertIsNone(dialog.table)
        self.assertIsNone(dialog.close_button)
        self.assertIsNone(dialog.remove_button)


_MODULE = "ost_visualizer.presentation.dialogs.open_files_dialog"


class OpenFilesTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _database_foundation_support__app()

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.folder = Path(temp_dir.name)

    def _file(self, name, size=0):
        path = self.folder / name
        path.write_bytes(bytes(size))
        return path

    def _dialog(self, entries, working_directory_service=None, **options):
        dialog = _database_foundation_support_OpenFilesDialog(
            _database_foundation_support__IconProvider(),
            None,
            entries,
            working_directory_service,
            **options,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        dialog.show()
        return dialog

    def _texts(self, dialog, row):
        item = dialog.table.topLevelItem(row)
        return [item.text(column) for column in range(1, 6)]

    def test_the_rows_show_type_place_date_and_size(self):
        path = self._file("Alpha.mdb", 2048)
        moment = datetime(2024, 3, 5, 14, 7, 9)
        os.utime(path, (moment.timestamp(), moment.timestamp()))
        odd = self._file("Beta.mdb", 1536)
        os.utime(odd, (moment.timestamp(), moment.timestamp()))
        server = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="srv-1", database="Shared"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        dialog = self._dialog(
            [
                FileEntry.for_descriptor(server),
                FileEntry(str(self.folder / "Gone.mdb")),
                FileEntry(str(odd)),
                FileEntry(str(path)),
            ]
        )
        shown = "03/05/2024 02:07:09 PM"
        self.assertEqual(
            [self._texts(dialog, row) for row in range(4)],
            [
                ["Access", "Alpha", str(path), shown, "2 KB"],
                ["Access", "Beta", str(odd), shown, "1.50 KB"],
                ["Access", "Gone", str(self.folder / "Gone.mdb"), "N/A", "N/A"],
                ["SQL Server", server.display_name, "srv-1", "", ""],
            ],
        )

    def test_the_box_of_a_sorted_row_opens_that_database(self):
        entries = [
            FileEntry(str(self._file("Zulu.mdb")), is_checked=False),
            FileEntry(str(self._file("Alpha.mdb")), is_checked=True),
        ]
        dialog = self._dialog(entries)
        first = dialog.table.topLevelItem(0)
        self.assertEqual(first.text(2), "Alpha")
        box = dialog.table.itemWidget(first, 0).findChild(QtWidgets.QCheckBox)
        self.assertTrue(box.isChecked())
        box.click()
        second = dialog.table.topLevelItem(1)
        dialog.table.itemWidget(second, 0).findChild(QtWidgets.QCheckBox).click()
        self.assertEqual(
            {
                Path(entry.file_path).name: entry.is_checked
                for entry in dialog.get_file_entries()
            },
            {"Zulu.mdb": True, "Alpha.mdb": False},
        )
        self.assertEqual([entry.is_checked for entry in entries], [False, True])

    def test_a_database_of_the_working_directory_cannot_be_removed(self):
        inside = self._file("Inside.mdb")
        (self.folder / "other").mkdir()
        outside = self._file("other/Outside.mdb")
        server = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="srv-1", database="Shared"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        dialog = self._dialog(
            [
                FileEntry(str(inside)),
                FileEntry(str(outside)),
                FileEntry.for_descriptor(server),
            ],
            SimpleNamespace(working_dir=self.folder),
        )
        self.assertFalse(dialog.remove_button.isEnabled())
        removable = {}
        for row in range(3):
            item = dialog.table.topLevelItem(row)
            dialog.table.setCurrentItem(item)
            removable[item.text(2)] = dialog.remove_button.isEnabled()
        self.assertEqual(
            removable,
            {"Inside": False, "Outside": True, server.display_name: True},
        )

    def test_the_close_button_the_window_x_and_esc_all_keep_the_list(self):
        for close in (
            lambda dialog: QTest.mouseClick(
                dialog.close_button, QtCore.Qt.MouseButton.LeftButton
            ),
            lambda dialog: dialog.close(),
            lambda dialog: QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape),
        ):
            dialog = self._dialog([FileEntry(str(self._file("Alpha.mdb")))])
            close(dialog)
            self.assertFalse(dialog.isVisible())
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(len(dialog.get_file_entries()), 1)

    def test_another_key_does_not_close_the_window(self):
        dialog = self._dialog([FileEntry(str(self._file("Alpha.mdb")))])
        QTest.keyClick(dialog, QtCore.Qt.Key.Key_F2)
        self.assertTrue(dialog.isVisible())

    def test_a_cancelled_file_choice_adds_nothing(self):
        dialog = self._dialog([])
        with patch.object(
            QtWidgets.QFileDialog, "getOpenFileName", return_value=("", "")
        ):
            dialog._open_access_file_picker()
        self.assertEqual(dialog.get_file_entries(), [])

    def test_a_database_whose_folder_cannot_be_resolved_can_be_removed(self):
        service = Mock(working_dir=self.folder / "elsewhere")
        dialog = self._dialog([FileEntry(str(self._file("Alpha.mdb")))], service)
        with patch.object(Path, "resolve", side_effect=OSError("no such volume")):
            dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
            dialog.refresh_maintenance_access()
        self.assertTrue(dialog.remove_button.isEnabled())

    def test_enter_closes_the_window_and_keeps_the_list(self):
        dialog = self._dialog([FileEntry(str(self._file("Alpha.mdb")))])
        QTest.keyClick(dialog, QtCore.Qt.Key.Key_Return)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)


class OpenFilesSqlConnectionTests(unittest.TestCase):
    GUID = "00000000-0000-0000-0000-000000000123"

    @classmethod
    def setUpClass(cls):
        cls.app = _database_foundation_support__app()

    def setUp(self):
        self.store = _database_foundation_support__CredentialStore()
        self.password = secrets.token_urlsafe(24)
        for name in ("show_warning", "show_info"):
            patcher = patch(f"{_MODULE}.{name}")
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def _location(self, mode):
        sql_login = mode == SqlAuthenticationMode.SQL_SERVER
        return SqlServerDatabaseLocation(
            server="localhost",
            database="OSTV_TEST_123",
            authentication_mode=mode,
            username="test-user" if sql_login else "",
            database_guid=self.GUID,
        )

    def _dialog(self, entries=(), **options):
        options = {
            "sql_catalog": Mock(),
            "credential_store": self.store,
            "sql_database_creator": _database_foundation_support__SqlDatabaseCreator(),
            **options,
        }
        dialog = _database_foundation_support_OpenFilesDialog(
            _database_foundation_support__IconProvider(),
            None,
            list(entries),
            None,
            **options,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        return dialog

    def _sql_login_entry(self):
        descriptor = DatabaseDescriptor.for_sql_server(
            self._location(SqlAuthenticationMode.SQL_SERVER),
            schema_version=SQL_SCHEMA_V1.version,
        )
        target = credential_target_for(descriptor.database_id)
        self.store.write_password(target, "test-user", self.password)
        return FileEntry.for_descriptor(descriptor), target

    def _connect(self, dialog, *, connection=True, properties=None):
        accepted = QtWidgets.QDialog.DialogCode.Accepted
        rejected = QtWidgets.QDialog.DialogCode.Rejected
        location = self._location(SqlAuthenticationMode.WINDOWS)
        with (
            patch(f"{_MODULE}.SqlConnectionDialog") as connection_dialog,
            patch(f"{_MODULE}.SqlDatabasePropertiesDialog") as properties_dialog,
        ):
            connection_dialog.return_value.exec.return_value = (
                accepted if connection else rejected
            )
            connection_dialog.return_value.result_data.return_value = (
                SqlConnectionDialogResult(location, "")
            )
            properties_dialog.return_value.exec.return_value = (
                accepted if properties else rejected
            )
            properties_dialog.return_value.result_data.return_value = properties
            dialog._open_sql_server_connection()
        return connection_dialog, properties_dialog

    def test_without_sql_support_the_dialog_says_so_and_asks_nothing(self):
        for missing in ("sql_catalog", "credential_store", "sql_database_creator"):
            with self.subTest(missing=missing):
                self.show_warning.reset_mock()
                dialog = self._dialog(**{missing: None})
                connection_dialog, _ = self._connect(dialog)
                connection_dialog.assert_not_called()
                self.show_warning.assert_called_once_with(
                    dialog,
                    OPEN_FILES_DIALOG_TITLE_SQL_SERVER,
                    OPEN_FILES_DIALOG_MESSAGE_SQL_SERVER_SUPPORT_IS_UNAVAILABLE_IN,
                )

    def test_a_cancel_in_either_step_adds_no_database(self):
        dialog = self._dialog()
        _, properties_dialog = self._connect(dialog, connection=False)
        properties_dialog.assert_not_called()
        dialog._sql_catalog.list_databases.assert_not_called()
        _, properties_dialog = self._connect(dialog)
        properties_dialog.assert_called_once()
        self.assertEqual(dialog.get_file_entries(), [])
        self.show_warning.assert_not_called()

    def test_a_server_that_cannot_be_read_is_told_and_adds_no_database(self):
        catalog_error = DatabaseCatalogError("The login was refused.")
        system_error = OSError("driver detail")
        for error, message in (
            (catalog_error, "The login was refused."),
            (
                system_error,
                OPEN_FILES_DIALOG_MESSAGE_THE_SQL_SERVER_CONNECTION_COULD_NOT,
            ),
        ):
            with self.subTest(error=error):
                self.show_warning.reset_mock()
                dialog = self._dialog()
                dialog._sql_catalog.list_databases.side_effect = error
                self._connect(dialog)
                self.show_warning.assert_called_once_with(
                    dialog, OPEN_FILES_DIALOG_TITLE_SQL_SERVER, message, error
                )
                self.assertEqual(dialog.get_file_entries(), [])

    def test_a_second_database_is_added_and_leaves_the_first_one_alone(self):
        entry, target = self._sql_login_entry()
        dialog = self._dialog([entry])
        second = replace(
            self._location(SqlAuthenticationMode.WINDOWS),
            database="OSTV_TEST_456",
            database_guid="00000000-0000-0000-0000-000000000456",
        )
        self._connect(
            dialog,
            properties=SqlDatabasePropertiesResult(second, SQL_SCHEMA_V1.version, ""),
        )
        self.assertEqual(
            [
                item.descriptor.sql_location.database
                for item in dialog.get_file_entries()
            ],
            ["OSTV_TEST_123", "OSTV_TEST_456"],
        )
        self.assertEqual(list(self.store.passwords), [target])
        self.show_info.assert_not_called()

    def test_the_database_choice_gets_the_connection_databases_and_permission(self):
        allowed = Mock()
        dialog = self._dialog(schema_change_allowed_fn=allowed)
        databases = dialog._sql_catalog.list_databases.return_value
        connection_dialog, properties_dialog = self._connect(dialog)
        options = properties_dialog.call_args.kwargs
        connection = connection_dialog.return_value.result_data.return_value
        self.assertIs(options["connection"], connection)
        self.assertIs(options["databases"], databases)
        self.assertIs(options["schema_change_allowed_fn"], allowed)

    def test_esc_keeps_the_last_password_unless_the_list_could_not_be_saved(self):
        for committed in (True, False):
            with self.subTest(committed=committed):
                entry, target = self._sql_login_entry()
                dialog = self._dialog([entry])
                for _change in range(2):
                    last = secrets.token_urlsafe(24)
                    self._connect(
                        dialog,
                        properties=SqlDatabasePropertiesResult(
                            self._location(SqlAuthenticationMode.SQL_SERVER),
                            SQL_SCHEMA_V1.version,
                            last,
                        ),
                    )
                dialog.show()
                QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
                if committed:
                    dialog.commit_credential_changes()
                dialog.cleanup()
                expected = last if committed else self.password
                self.assertTrue(self.store.read_password(target) == expected)

    def test_changing_to_windows_login_drops_the_password_until_cancelled(self):
        windows = SqlDatabasePropertiesResult(
            self._location(SqlAuthenticationMode.WINDOWS), SQL_SCHEMA_V1.version, ""
        )
        for committed in (True, False):
            with self.subTest(committed=committed):
                entry, target = self._sql_login_entry()
                dialog = self._dialog([entry])
                self._connect(dialog, properties=windows)
                self.assertNotIn(target, self.store.passwords)
                (updated,) = dialog.get_file_entries()
                self.assertEqual(
                    updated.descriptor.sql_location.authentication_mode,
                    SqlAuthenticationMode.WINDOWS,
                )
                if committed:
                    self.assertEqual(
                        dialog.commit_credential_changes(), {entry.database_id}
                    )
                dialog.cleanup()
                self.assertEqual(
                    self.store.passwords.get(target),
                    None if committed else ("test-user", self.password),
                )

    def test_a_password_that_cannot_be_restored_does_not_stop_the_closing(self):
        entry, _target = self._sql_login_entry()
        dialog = self._dialog([entry])
        dialog._save_sql_result(
            SqlDatabasePropertiesResult(
                self._location(SqlAuthenticationMode.SQL_SERVER),
                SQL_SCHEMA_V1.version,
                secrets.token_urlsafe(24),
            )
        )
        with (
            patch.object(self.store, "write_password", side_effect=OSError("locked")),
            self.assertLogs(_MODULE, "ERROR") as logs,
        ):
            dialog.cleanup()
        self.assertEqual(len(logs.records), 1)
        self.assertIsNone(dialog.table)

    def _reconnect(self, dialog):
        self._connect(
            dialog,
            properties=SqlDatabasePropertiesResult(
                self._location(SqlAuthenticationMode.SQL_SERVER),
                SQL_SCHEMA_V1.version,
                secrets.token_urlsafe(24),
            ),
        )

    def test_a_database_connected_again_is_shown_as_open(self):
        entry, _target = self._sql_login_entry()
        dialog = self._dialog([entry.with_checked(False)])
        self.assertFalse(dialog._checkboxes[0].isChecked())
        self._reconnect(dialog)
        self.assertTrue(dialog.get_file_entries()[0].is_checked)
        self.assertTrue(dialog._checkboxes[0].isChecked())

    def test_a_password_that_was_not_stored_before_is_removed_when_not_committed(self):
        entry, target = self._sql_login_entry()
        self.store.delete_password(target)
        dialog = self._dialog([entry])
        self._reconnect(dialog)
        self.assertIn(target, self.store.passwords)
        dialog.cleanup()
        self.assertNotIn(target, self.store.passwords)


class OpenFilesMaintenanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _database_foundation_support__app()

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.folder = Path(temp_dir.name)
        self.entries = []
        for name in ("Alpha.mdb", "Beta.mdb"):
            path = self.folder / name
            path.write_bytes(bytes(1024))
            self.entries.append(FileEntry(str(path)))
        self.server = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="srv-1", database="Shared"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        self.entries.append(FileEntry.for_descriptor(self.server))

    def _dialog(self, allowed=lambda entry: entry.file_path):
        dialog = _database_foundation_support_OpenFilesDialog(
            _database_foundation_support__IconProvider(),
            None,
            self.entries,
            None,
            maintenance_allowed_fn=allowed,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.cleanup)
        dialog.show()
        return dialog

    def _select(self, dialog, row):
        dialog.table.setCurrentItem(dialog.table.topLevelItem(row))

    def _click(self, button):
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    def _buttons(self, dialog):
        return dialog.compact_button.isEnabled(), dialog.remove_button.isEnabled()

    def test_compact_is_offered_only_for_a_chosen_database_that_allows_it(self):
        dialog = self._dialog()
        requested = []
        dialog.maintenance_requested.connect(requested.append)
        self.assertEqual(self._buttons(dialog), (False, False))
        self.assertIsNone(dialog.maintenance_target())
        for row, buttons in ((0, (True, True)), (1, (True, True)), (2, (False, True))):
            self._select(dialog, row)
            self.assertEqual(self._buttons(dialog), buttons)
            self._click(dialog.compact_button)
        self.assertEqual(
            [entry.file_path for entry in requested],
            [entry.file_path for entry in self.entries[:2]],
        )
        dialog.table.clearSelection()
        self.assertEqual(self._buttons(dialog), (False, False))

    def test_compact_follows_the_permission_when_it_changes(self):
        allowed = Mock(return_value=False)
        dialog = self._dialog(allowed)
        requested = []
        dialog.maintenance_requested.connect(requested.append)
        self._select(dialog, 0)
        self.assertFalse(dialog.compact_button.isEnabled())
        allowed.return_value = True
        dialog.refresh_maintenance_access()
        self.assertTrue(dialog.compact_button.isEnabled())
        allowed.return_value = False
        self._click(dialog.compact_button)
        self.assertEqual(requested, [])

    def test_without_a_permission_function_nothing_can_be_compacted(self):
        dialog = self._dialog(None)
        self._select(dialog, 0)
        self.assertEqual(self._buttons(dialog), (False, True))

    def test_a_running_compact_locks_the_dialog_until_it_ends(self):
        dialog = self._dialog()
        requested = []
        dialog.maintenance_requested.connect(requested.append)
        self._select(dialog, 0)
        controls = (
            dialog.table,
            dialog.close_button,
            dialog.find_button,
            dialog.remove_button,
            dialog.compact_button,
        )
        dialog.set_maintenance_busy(True)
        self.assertFalse(any(control.isEnabled() for control in controls))
        for close in (dialog.close, dialog.reject, dialog.accept):
            close()
            self.assertTrue(dialog.isVisible())
        dialog._on_compact()
        self.assertEqual(requested, [])
        dialog.set_maintenance_busy(False)
        self.assertTrue(all(control.isEnabled() for control in controls))
        dialog.close()
        self.assertFalse(dialog.isVisible())

    def test_the_new_size_is_shown_only_for_the_compacted_database(self):
        dialog = self._dialog()
        for entry in self.entries[:2]:
            Path(entry.file_path).write_bytes(bytes(4096))
        dialog.refresh_database_metadata(self.entries[1].database_id)
        self.assertEqual(
            [dialog.table.topLevelItem(row).text(5) for row in range(3)],
            ["1 KB", "4 KB", ""],
        )
        os.utime(self.entries[1].file_path, (0, 0))
        before = dialog.table.topLevelItem(1).text(4)
        dialog.refresh_database_metadata(self.entries[1].database_id)
        self.assertNotEqual(dialog.table.topLevelItem(1).text(4), before)

    def test_remove_asks_first_and_takes_only_the_chosen_database(self):
        for row, answer, suffix in (
            (1, False, ""),
            (1, True, ""),
            (2, True, OPEN_FILES_DIALOG_MESSAGE_THIS_REMOVES_ONLY_THE_SAVED_CONNECTION),
        ):
            with (
                self.subTest(row=row, answer=answer),
                patch(f"{_MODULE}.confirm", return_value=answer) as confirm,
            ):
                dialog = self._dialog()
                name = dialog.table.topLevelItem(row).text(2)
                self._select(dialog, row)
                self._click(dialog.remove_button)
                confirm.assert_called_once_with(
                    dialog,
                    OPEN_FILES_DIALOG_TITLE_CONFIRM_REMOVAL,
                    OPEN_FILES_DIALOG_MESSAGE_ARE_YOU_SURE_YOU_WANT_TO.format(
                        item_name=name
                    )
                    + suffix,
                )
                left = [
                    entry.database_id
                    for index, entry in enumerate(self.entries)
                    if not (answer and index == row)
                ]
                self.assertEqual(
                    [entry.database_id for entry in dialog.get_file_entries()], left
                )
                self.assertEqual(dialog.table.topLevelItemCount(), len(left))
                self.assertTrue(Path(self.entries[1].file_path).exists())

    def test_find_asks_for_the_kind_of_database(self):
        dialog = self._dialog()
        with patch(f"{_MODULE}.SelectDatabaseTypeDialog") as chooser:
            chooser.return_value.exec.return_value = (
                QtWidgets.QDialog.DialogCode.Rejected
            )
            self._click(dialog.find_button)
        chooser.assert_called_once()
        self.assertEqual(len(dialog.get_file_entries()), 3)

    def test_the_columns_are_named_and_rows_cannot_be_edited(self):
        dialog = self._dialog()
        header = dialog.table.headerItem()
        self.assertEqual(
            [header.text(column) for column in range(dialog.table.columnCount())],
            ["Open", "Type", "Database", "Location", "Date Modified", "Size"],
        )
        for row in range(3):
            self.assertFalse(
                dialog.table.topLevelItem(row).flags()
                & QtCore.Qt.ItemFlag.ItemIsEditable
            )

    def test_compact_is_not_offered_after_the_choice_was_cleared(self):
        dialog = self._dialog()
        self._select(dialog, 0)
        self.assertEqual(self._buttons(dialog), (True, True))
        dialog.table.clearSelection()
        self.assertEqual(self._buttons(dialog), (False, False))
        self.assertIsNone(dialog.maintenance_target())

    def test_no_button_waits_for_a_removed_database(self):
        dialog = self._dialog()
        self._select(dialog, 0)
        with patch(f"{_MODULE}.confirm", return_value=True):
            self._click(dialog.remove_button)
        self.assertEqual(self._buttons(dialog), (False, False))

    def test_a_permission_change_after_the_window_was_destroyed_is_ignored(self):
        dialog = _database_foundation_support_OpenFilesDialog(
            _database_foundation_support__IconProvider(),
            None,
            self.entries,
            None,
        )
        self.addCleanup(dialog.cleanup)
        delete(dialog)
        dialog.refresh_maintenance_access()


class OpenFilesDialogLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_every_control_is_shown_in_its_own_place(self):
        dialog = OpenFilesDialog(Mock(), None, [], None, make_workspace_state_model())
        self.addCleanup(delete, dialog)
        assert_every_control_has_its_own_place(self, dialog, "Open Databases", [])
