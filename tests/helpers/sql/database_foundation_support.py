import ctypes
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
)
from ost_visualizer.infrastructure.sql.credential_store import (
    _CREDENTIALW,
)
from ost_visualizer.presentation.dialogs.open_files_dialog import OpenFilesDialog
from ost_visualizer.presentation.handlers.file_operation_handler import (
    FileOperationHandler,
)
from tests.helpers.workspace_state import with_workspace_state

FileOperationHandler = with_workspace_state(FileOperationHandler)
OpenFilesDialog = with_workspace_state(OpenFilesDialog)


def _selected_database_is_no_longer_available() -> DatabaseCatalogError:
    return DatabaseCatalogError(
        "The selected database is no longer available to this login."
    )


def _creation_was_not_requested() -> AssertionError:
    return AssertionError("creation was not requested")


def _app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class _IconProvider:
    def set_window_icon(self, _widget):
        pass


class _CredentialStore:
    def __init__(self):
        self.passwords = {}
        self.deleted = []

    def write_password(self, target, username, password):
        self.passwords[target] = (username, password)

    def read_password(self, target):
        value = self.passwords.get(target)
        return value[1] if value else None

    def delete_password(self, target):
        self.deleted.append(target)
        self.passwords.pop(target, None)


class _Catalog:
    def __init__(self, entries):
        self.entries = entries
        self.calls = []

    def list_databases(self, location, password=""):
        self.calls.append((location, password))
        return list(self.entries)

    def get_database(self, location, database_name, password=""):
        self.calls.append((location, database_name, password))
        for entry in self.entries:
            if entry.name == database_name:
                return entry
        raise _selected_database_is_no_longer_available()


class _SqlDatabaseCreator:
    def create_database(
        self,
        _location,
        _database_name,
        _password="",
        *,
        application_version,
        actor="",
    ):
        _ = application_version, actor
        raise _creation_was_not_requested()


class _FakeApiFunction:
    def __init__(self, callback):
        self._callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self._callback(*args)


class _FakeCredentialApi:
    def __init__(self):
        self._records = {}
        self._read_buffers = []
        self.CredWriteW = _FakeApiFunction(self._write)
        self.CredReadW = _FakeApiFunction(self._read)
        self.CredDeleteW = _FakeApiFunction(self._delete)
        self.CredFree = _FakeApiFunction(lambda _pointer: None)

    def _write(self, credential_pointer, _flags):
        credential = credential_pointer._obj
        blob = ctypes.string_at(
            credential.CredentialBlob, credential.CredentialBlobSize
        )
        self._records[credential.TargetName] = (credential.UserName, blob)
        return True

    def _read(self, target, _credential_type, _flags, result_pointer):
        username, blob_bytes = self._records[target]
        blob = (ctypes.c_ubyte * len(blob_bytes)).from_buffer_copy(blob_bytes)
        credential = _CREDENTIALW()
        credential.UserName = username
        credential.CredentialBlobSize = len(blob_bytes)
        credential.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
        pointer = ctypes.pointer(credential)
        ctypes.cast(
            result_pointer,
            ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
        )[0] = pointer
        self._read_buffers.append((blob, credential, pointer))
        return True

    def _delete(self, target, _credential_type, _flags):
        self._records.pop(target, None)
        return True
