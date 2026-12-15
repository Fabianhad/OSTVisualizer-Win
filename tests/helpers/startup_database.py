from types import SimpleNamespace

from PySide6 import QtWidgets

from ost_visualizer.presentation.dialogs.open_files_dialog import (
    OpenFilesDialog as StartupOpenFilesDialog,
)
from ost_visualizer.presentation.handlers.file_operation_handler import (
    FileOperationHandler as StartupFileOperationHandler,
)
from tests.helpers.workspace_state import with_workspace_state

StartupFileOperationHandler = with_workspace_state(StartupFileOperationHandler)
StartupOpenFilesDialog = with_workspace_state(StartupOpenFilesDialog)


class _OpenFilesDialogStub:
    maintenance_requested = SimpleNamespace(connect=lambda _callback: None)

    def __init__(
        self,
        icon_provider,
        parent,
        file_entries,
        working_directory_service,
        workspace_state_model,
        *,
        sql_catalog=None,
        credential_store=None,
        sql_database_creator=None,
        schema_change_allowed_fn=None,
        maintenance_allowed_fn=None,
    ):
        del (
            icon_provider,
            parent,
            file_entries,
            working_directory_service,
            workspace_state_model,
            sql_catalog,
            credential_store,
            sql_database_creator,
            schema_change_allowed_fn,
            maintenance_allowed_fn,
        )

    def exec(self):
        return QtWidgets.QDialog.DialogCode.Accepted

    def cleanup(self):
        pass

    def deleteLater(self):
        pass
