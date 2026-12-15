from __future__ import annotations

import contextlib
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING

from PySide6 import QtWidgets
from shiboken6 import isValid

from ...application.dtos.application_info import APPLICATION_VERSION
from ...application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
    IDatabaseCatalog,
    SqlDatabaseCatalogEntry,
)
from ...application.interfaces.i_sql_database_creator import (
    ISqlDatabaseCreator,
    SqlDatabaseRuntimeCredentials,
)
from ...application.utils.user_text import user_error_message
from ...domain.entities.database_descriptor import (
    SqlServerDatabaseLocation,
    validate_sql_database_creation_name,
)
from ...domain.services.file_error_reasons import user_failure_message
from ..components.progress_dialog import ProgressDialog, ProgressReporter
from ..config import (
    COMPACT_SPACING,
    RELAXED_MARGINS,
    RELAXED_SPACING,
    SQL_DATABASE_PROPERTIES_DIALOG_WIDTH,
)
from ..errors import open_mode_requires_authenticated_sql_connection
from ..texts import (
    PROGRESS_DIALOG_LABEL_DATABASE_SETUP,
    SQL_DATABASE_DIALOG_LABEL_DATABASE,
    SQL_DATABASE_DIALOG_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING,
    SQL_DATABASE_DIALOG_MESSAGE_DATABASE_SETUP_DID_NOT_COMPLETE_INSPECT,
    SQL_DATABASE_DIALOG_MESSAGE_SELECT_A_DATABASE,
    SQL_DATABASE_DIALOG_MESSAGE_SETUP_FAILED_UNEXPECTEDLY,
    SQL_DATABASE_DIALOG_MESSAGE_THE_SQL_SERVER_COULD_NOT_BE_REACHED,
    SQL_DATABASE_DIALOG_MESSAGE_YOU_DO_NOT_HAVE_PERMISSION_TO,
    SQL_DATABASE_DIALOG_TITLE_DATABASE_PROPERTIES_SQL_SERVER,
    SQL_DATABASE_DIALOG_TITLE_SQL_SERVER,
    SQL_DATABASE_DIALOG_TOOLTIP_THE_ACCOUNT_SELECTED_HERE_IS_USED,
)
from ..utils.messagebox import show_warning
from ..utils.qt_lifecycle import delete_later_if_valid
from ..utils.windows import remove_minimize_maximize, set_fixed_width_auto_height
from .sql_connection_dialog import (
    SqlConnectionDialog,
    SqlConnectionDialogResult,
    SqlConnectionFormMixin,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ...application.interfaces.i_window_icon_provider import IWindowIconProvider


class SqlDatabasePropertiesMode(StrEnum):
    OPEN = "open"
    CREATE = "create"


@dataclass(frozen=True, repr=False)
class SqlDatabasePropertiesResult:
    location: SqlServerDatabaseLocation
    schema_version: int
    password: str = ""

    def __repr__(self) -> str:
        return (
            "SqlDatabasePropertiesResult("
            f"location={self.location!r}, schema_version={self.schema_version!r}, "
            "password=<redacted>)"
        )


class SqlDatabasePropertiesDialog(SqlConnectionFormMixin, QtWidgets.QDialog):
    def __init__(
        self,
        icon_provider: IWindowIconProvider,
        mode: SqlDatabasePropertiesMode,
        sql_catalog: IDatabaseCatalog,
        sql_database_creator: ISqlDatabaseCreator,
        parent: QtWidgets.QWidget | None = None,
        *,
        connection: SqlConnectionDialogResult | None = None,
        databases: Iterable[SqlDatabaseCatalogEntry] = (),
        schema_change_allowed_fn=None,
    ) -> None:
        super().__init__(parent)
        if mode == SqlDatabasePropertiesMode.OPEN and connection is None:
            raise open_mode_requires_authenticated_sql_connection()
        self._mode = mode
        self._icon_provider = icon_provider
        self._creation_in_progress = False
        self._catalog = sql_catalog
        self._database_creator = sql_database_creator
        self._initial_connection = connection
        self._result_data: SqlDatabasePropertiesResult | None = None
        self._schema_change_allowed_fn = schema_change_allowed_fn
        self._databases = tuple(databases)
        self.setWindowTitle(SQL_DATABASE_DIALOG_TITLE_DATABASE_PROPERTIES_SQL_SERVER)
        self.setModal(True)
        remove_minimize_maximize(self)
        icon_provider.set_window_icon(self)
        self._build_ui()
        self._apply_initial_connection()
        self._sync_authentication_fields()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(*RELAXED_MARGINS)
        layout.setSpacing(RELAXED_SPACING)
        self._build_connection_form(
            layout,
            read_only=self._initial_connection is not None
            or self._mode == SqlDatabasePropertiesMode.OPEN,
        )
        database_form = QtWidgets.QFormLayout()
        database_form.setSpacing(COMPACT_SPACING)
        self.database_combo = QtWidgets.QComboBox(self)
        self.database_name_input = QtWidgets.QLineEdit(self)
        self.database_name_input.setClearButtonEnabled(True)
        if self._mode == SqlDatabasePropertiesMode.OPEN:
            self.database_name_input.hide()
            database_form.addRow(
                SQL_DATABASE_DIALOG_LABEL_DATABASE, self.database_combo
            )
            self._populate_databases()
        else:
            self.database_combo.hide()
            database_form.addRow(
                SQL_DATABASE_DIALOG_LABEL_DATABASE, self.database_name_input
            )
        layout.addLayout(database_form)
        layout.addWidget(self._build_transport_options())
        layout.addStretch()
        self.button_box = QtWidgets.QDialogButtonBox(self)
        self.ok_button = self.button_box.addButton(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
        )
        self.cancel_button = self.button_box.addButton(
            QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self._accept_if_valid)
        self.cancel_button.clicked.connect(self.reject)
        self.server_input.returnPressed.connect(self._accept_if_valid)
        self.username_input.returnPressed.connect(self._accept_if_valid)
        self.password_input.returnPressed.connect(self._accept_if_valid)
        self.database_name_input.returnPressed.connect(self._accept_if_valid)
        layout.addWidget(self.button_box)
        if self._mode == SqlDatabasePropertiesMode.CREATE:
            self.ok_button.setToolTip(
                SQL_DATABASE_DIALOG_TOOLTIP_THE_ACCOUNT_SELECTED_HERE_IS_USED
            )
        set_fixed_width_auto_height(self, SQL_DATABASE_PROPERTIES_DIALOG_WIDTH)

    def _apply_initial_connection(self) -> None:
        if self._initial_connection is None:
            return
        self._apply_connection(
            self._initial_connection,
            lock_authentication=True,
        )

    def _populate_databases(self) -> None:
        self.database_combo.clear()
        for database in self._databases:
            self.database_combo.addItem(database.name, database)

    def _connection_details(self) -> SqlConnectionDialogResult | None:
        return self._validated_connection(self._initial_connection)

    def _accept_if_valid(self) -> None:
        if self._creation_in_progress:
            return
        connection = self._connection_details()
        if connection is None:
            return
        try:
            if self._mode == SqlDatabasePropertiesMode.OPEN:
                result = self._validate_open_selection(connection)
            else:
                result = self._create_database(connection)
        except (DatabaseCatalogError, OSError, ValueError) as exc:
            show_warning(
                self,
                SQL_DATABASE_DIALOG_TITLE_SQL_SERVER,
                self._failure_message(exc),
                exc,
            )
            return
        if result is None:
            return
        self._result_data = result
        self.accept()

    def _failure_message(self, error: BaseException) -> str:
        if isinstance(error, OSError):
            return user_failure_message(
                error, SQL_DATABASE_DIALOG_MESSAGE_THE_SQL_SERVER_COULD_NOT_BE_REACHED
            )
        if isinstance(error, DatabaseCatalogError):
            return str(error)
        return user_error_message(
            error,
            (
                SQL_DATABASE_DIALOG_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING
                if self._mode == SqlDatabasePropertiesMode.OPEN
                else SQL_DATABASE_DIALOG_MESSAGE_SETUP_FAILED_UNEXPECTEDLY
            ),
        )

    def _validate_open_selection(
        self, connection: SqlConnectionDialogResult
    ) -> SqlDatabasePropertiesResult | None:
        selected_name = self.database_combo.currentText().strip()
        if not selected_name:
            show_warning(
                self,
                SQL_DATABASE_DIALOG_TITLE_SQL_SERVER,
                SQL_DATABASE_DIALOG_MESSAGE_SELECT_A_DATABASE,
                validation=True,
            )
            return None
        selected = self._catalog.get_database(
            connection.location,
            selected_name,
            connection.password,
        )
        if not selected.is_compatible:
            show_warning(
                self,
                SQL_DATABASE_DIALOG_TITLE_SQL_SERVER,
                selected.compatibility_message,
                validation=True,
            )
            return None
        selected_location = replace(
            connection.location,
            database=selected.name,
            database_guid=selected.database_guid,
        )
        return SqlDatabasePropertiesResult(
            selected_location, selected.schema_version, connection.password
        )

    def _create_database(
        self, connection: SqlConnectionDialogResult
    ) -> SqlDatabasePropertiesResult | None:
        if not (self._schema_change_allowed_fn and self._schema_change_allowed_fn()):
            show_warning(
                self,
                SQL_DATABASE_DIALOG_TITLE_SQL_SERVER,
                SQL_DATABASE_DIALOG_MESSAGE_YOU_DO_NOT_HAVE_PERMISSION_TO,
            )
            return None
        database_name = self.database_name_input.text().strip()
        try:
            validate_sql_database_creation_name(database_name)
        except ValueError as exc:
            show_warning(
                self,
                SQL_DATABASE_DIALOG_TITLE_SQL_SERVER,
                user_error_message(
                    exc, SQL_DATABASE_DIALOG_MESSAGE_SETUP_FAILED_UNEXPECTEDLY
                ),
                validation=True,
            )
            return None
        credentials = SqlDatabaseRuntimeCredentials(
            connection.location.authentication_mode,
            connection.location.username,
            connection.password,
        )
        creator_connection = self._request_creator_connection(connection.location)
        if creator_connection is None:
            return None
        creator_location = replace(
            connection.location,
            authentication_mode=creator_connection.location.authentication_mode,
            username=creator_connection.location.username,
        )
        creator = self._database_creator
        reporter = ProgressReporter()

        def create():
            return creator.create_database_for_client(
                creator_location,
                database_name,
                creator_connection.password,
                runtime_credentials=credentials,
                application_version=APPLICATION_VERSION,
                actor=creator_location.username,
                progress=reporter.report,
            )

        progress = ProgressDialog(
            database_name,
            create,
            parent=self,
            reporter=reporter,
            label_text=PROGRESS_DIALOG_LABEL_DATABASE_SETUP,
        )
        self._creation_in_progress = True
        try:
            progress.exec()
            error = progress.error
            created = progress.result if error is None else None
        finally:
            progress.cleanup()
            delete_later_if_valid(progress)
            self._creation_in_progress = False
        if not isValid(self) or self._database_creator is not creator:
            return None
        if error is not None:
            if isinstance(error, (DatabaseCatalogError, OSError, ValueError)):
                raise error
            raise DatabaseCatalogError(
                SQL_DATABASE_DIALOG_MESSAGE_SETUP_FAILED_UNEXPECTEDLY
            ) from None
        if created is None:
            show_warning(
                self,
                SQL_DATABASE_DIALOG_TITLE_SQL_SERVER,
                SQL_DATABASE_DIALOG_MESSAGE_DATABASE_SETUP_DID_NOT_COMPLETE_INSPECT,
            )
            return None
        return SqlDatabasePropertiesResult(
            created.location, created.schema_version, credentials.password
        )

    def _request_creator_connection(
        self, location: SqlServerDatabaseLocation
    ) -> SqlConnectionDialogResult | None:
        dialog = SqlConnectionDialog(self._icon_provider, self, creator_for=location)
        self._creation_in_progress = True
        try:
            accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
            if (
                not isValid(self)
                or not isValid(dialog)
                or self._database_creator is None
            ):
                return None
            return dialog.result_data() if accepted else None
        finally:
            dialog.cleanup()
            delete_later_if_valid(dialog)
            self._creation_in_progress = False

    def result_data(self) -> SqlDatabasePropertiesResult | None:
        return self._result_data

    def reject(self) -> None:
        if self._creation_in_progress:
            return
        self._result_data = None
        self._clear_connection_secret()
        super().reject()

    def cleanup(self) -> None:
        self._clear_connection_secret()
        self._result_data = None
        self._initial_connection = None
        self._databases = ()
        if isValid(self):
            self._disconnect_connection_form()
            for signal in (
                self.ok_button.clicked,
                self.cancel_button.clicked,
                self.server_input.returnPressed,
                self.username_input.returnPressed,
                self.password_input.returnPressed,
                self.database_name_input.returnPressed,
            ):
                with contextlib.suppress(TypeError, RuntimeError):
                    signal.disconnect()
            self.database_combo.clear()
        self._icon_provider = None
        self._catalog = None
        self._database_creator = None
