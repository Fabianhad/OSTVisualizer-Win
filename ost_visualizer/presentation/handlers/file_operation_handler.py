import logging
import os
import threading
from dataclasses import dataclass

from PySide6 import QtWidgets
from shiboken6 import isValid

from ...application.events.app_events import AppEvents
from ...application.interfaces.i_database_maintenance import DatabaseMaintenanceError
from ...application.interfaces.i_window_icon_provider import IWindowIconProvider
from ...application.utils.failure_messages import maintenance_failure_message
from ...domain.entities.database_descriptor import (
    DatabaseBackend,
    DatabaseDescriptor,
    SqlAuthenticationMode,
    credential_target_for,
)
from ...domain.entities.file_state import FileEntry
from ...shared.texts import (
    DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_DID_NOT_COMPLETE,
)
from ..components.progress_dialog import ProgressDialog
from ..dialogs.open_files_dialog import OpenFilesDialog
from ..dialogs.sql_database_dialog import (
    SqlDatabasePropertiesDialog,
    SqlDatabasePropertiesMode,
)
from ..managers.ui_access_manager import Feature
from ..texts import (
    FILE_OPERATION_HANDLER_MESSAGE_A_DATABASE_COULD_NOT_BE_LOADED,
    FILE_OPERATION_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_UNLOAD,
    FILE_OPERATION_HANDLER_MESSAGE_CLOSE_OTHER_EDITORS_BEFORE_DATABASE_MAINTENANCE,
    FILE_OPERATION_HANDLER_MESSAGE_COMPACT_AND_REPAIR_THE_SELECTED_DATABASE,
    FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SAVED_BEFORE_RECONNECTING,
    FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SAVED_BEFORE_UNLOAD,
    FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SUBMITTED_BEFORE_RECONNECTING,
    FILE_OPERATION_HANDLER_MESSAGE_FAILED_TO_LOAD,
    FILE_OPERATION_HANDLER_MESSAGE_FAILED_TO_UNLOAD,
    FILE_OPERATION_HANDLER_MESSAGE_OPEN_FILES_STATE_NOT_SAVED_DATABASE_NOT_UNLOADED,
    FILE_OPERATION_HANDLER_MESSAGE_OPEN_FILES_STATE_NOT_SAVED_NO_DATABASE_CHANGES,
    FILE_OPERATION_HANDLER_MESSAGE_OPENING_COULD_NOT_COMPLETE,
    FILE_OPERATION_HANDLER_MESSAGE_OPENING_HAS_NOT_COMPLETED_WITHIN_THE,
    FILE_OPERATION_HANDLER_MESSAGE_SOME_TEMPORARY_FILES_COULD_NOT_BE_REMOVED,
    FILE_OPERATION_HANDLER_MESSAGE_SQL_CREDENTIALS_NOT_FINALIZED_NO_DATABASE_CHANGES,
    FILE_OPERATION_HANDLER_MESSAGE_SQL_CREDENTIALS_NOT_FINALIZED_STATE_NOT_RESTORED,
    FILE_OPERATION_HANDLER_MESSAGE_SQL_SERVER_SUPPORT_IS_UNAVAILABLE_IN,
    FILE_OPERATION_HANDLER_MESSAGE_THE_CHECKED_SQL_STATE_COULD_NOT,
    FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_AND_CONNECTION_WERE_SAVED,
    FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_COULD_NOT_BE_UNLOADED,
    FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_AND_ITS,
    FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_BUT_ITS,
    FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_BUT_ITS_CREDENTIAL,
    FILE_OPERATION_HANDLER_MESSAGE_THE_EXISTING_SQL_COLLABORATION_SESSION_COULD,
    FILE_OPERATION_HANDLER_MESSAGE_THE_FINAL_CHECKED_DATABASE_STATE_COULD,
    FILE_OPERATION_HANDLER_MESSAGE_THE_SAVED_DATABASE_ENTRY_WAS_REMOVED,
    FILE_OPERATION_HANDLER_MESSAGE_THERE_IS_NO_FILE_CURRENTLY_LOADED,
    FILE_OPERATION_HANDLER_MESSAGE_THIS_SQL_SERVER_DATABASE_IS_ALREADY,
    FILE_OPERATION_HANDLER_MESSAGE_WAIT_FOR_THE_CURRENT_DATABASE_OPERATION,
    FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR,
    FILE_OPERATION_HANDLER_TITLE_DATABASE_OPERATION_PENDING,
    FILE_OPERATION_HANDLER_TITLE_ERROR_LOADING_FILE,
    FILE_OPERATION_HANDLER_TITLE_NO_FILE_LOADED,
    FILE_OPERATION_HANDLER_TITLE_OPEN_FILES,
    FILE_OPERATION_HANDLER_TITLE_RECONNECT_SQL_SERVER_DATABASE,
    FILE_OPERATION_HANDLER_TITLE_REMOVE_SQL_SERVER_CONNECTION,
    FILE_OPERATION_HANDLER_TITLE_SQL_DATABASE_NOT_READY,
    FILE_OPERATION_HANDLER_TITLE_SQL_SERVER,
    FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE,
    PROGRESS_DIALOG_LABEL_COMPACTING_REPAIRING,
    PROGRESS_DIALOG_LABEL_OPENING_SQL_DATABASE,
)
from ..utils.messagebox import confirm, log_user_notice, show_info, show_warning
from ..utils.qt_lifecycle import delete_later_if_valid

logger = logging.getLogger(__name__)


def _require_prepared_maintenance(prepared, error: BaseException | None) -> None:
    if error is not None:
        raise error
    if prepared is None:
        raise DatabaseMaintenanceError(
            DATABASE_MAINTENANCE_SERVICE_MESSAGE_DATABASE_MAINTENANCE_DID_NOT_COMPLETE
        )


@dataclass(frozen=True)
class _MaintenanceResources:
    target: object
    prepared: object
    error_reported: bool


@dataclass(frozen=True)
class FileOperationHandlerServices:
    cleanup_deleted_files_use_case: object
    file_loading_service: object
    working_directory_service: object
    unload_file_fn: object
    deferred_persistence_manager: object
    ui_access_manager: object
    sql_collaboration_coordinator: object
    ui_state_manager: object = None
    close_guard: object = None


@dataclass(frozen=True)
class FileOperationDatabaseServices:
    database_catalog: object = None
    credential_store: object = None
    database_descriptor_registry: object = None
    sql_database_creator: object = None
    database_capability_service: object = None
    database_maintenance_service: object = None


_NO_DATABASE_SERVICES = FileOperationDatabaseServices()


class FileOperationHandler:
    def __init__(
        self,
        window,
        icon_provider: IWindowIconProvider,
        event_bus,
        file_state_model,
        services: FileOperationHandlerServices,
        workspace_state_model,
        database_services: FileOperationDatabaseServices = _NO_DATABASE_SERVICES,
    ):
        self._database_maintenance = database_services.database_maintenance_service
        self.window = window
        self.icon_provider = icon_provider
        self.event_bus = event_bus
        self._file_state_model = file_state_model
        self._cleanup_deleted_files_use_case = services.cleanup_deleted_files_use_case
        self._file_loading_service = services.file_loading_service
        self._working_directory_service = services.working_directory_service
        self._unload_file_fn = services.unload_file_fn
        self.ui_state_manager = services.ui_state_manager
        self._deferred_persistence = services.deferred_persistence_manager
        self._ui_access_manager = services.ui_access_manager
        self._sql_collaboration = services.sql_collaboration_coordinator
        self._close_guard = services.close_guard
        self._database_catalog = database_services.database_catalog
        self._credential_store = database_services.credential_store
        self._database_descriptor_registry = (
            database_services.database_descriptor_registry
        )
        self._sql_database_creator = database_services.sql_database_creator
        self._database_capability_service = (
            database_services.database_capability_service
        )
        self._workspace_state_model = workspace_state_model
        self._file_operation_pending = False
        self._maintenance_active = False
        self._sql_creation_active = False
        self._file_operation_serial = 0
        self._unloading_without_reload: set[str] = set()

    def open_files(self) -> None:
        if self._file_operation_pending:
            self._warn_file_operation_pending()
            return
        self._file_state_model.reload()
        self._cleanup_deleted_files_use_case.execute_and_save()
        self._file_state_model.reload()
        original_entries = list(self._file_state_model.file_entries)
        read_late = self._file_state_model.database_ids_read_late
        old_checked_files = {
            entry.database_id: entry
            for entry in self._file_state_model.file_entries
            if entry.is_checked and not self._waits_to_be_opened(entry)
        }
        self._register_entries(original_entries)
        dialog = OpenFilesDialog(
            self.icon_provider,
            self.window,
            self._file_state_model.file_entries,
            self._working_directory_service,
            workspace_state_model=self._workspace_state_model,
            maintenance_allowed_fn=self._maintenance_allowed,
            sql_catalog=self._database_catalog,
            credential_store=self._credential_store,
            sql_database_creator=self._sql_database_creator,
            schema_change_allowed_fn=lambda: self._ui_access_manager.is_allowed(
                Feature.CREATE_DATABASE
            ),
        )
        dialog.maintenance_requested.connect(
            lambda entry: self._compact_database(dialog, entry)
        )
        file_entries = None
        reconfigured_database_ids: set[str] = set()
        try:
            if self._database_maintenance is not None:
                self._ui_access_manager.subscribe_access_state_changed(
                    dialog.refresh_maintenance_access
                )
            result = dialog.exec()
            if not isValid(self.window) or not isValid(dialog):
                return
            if result == QtWidgets.QDialog.DialogCode.Accepted:
                selected_entries = dialog.get_file_entries()
                try:
                    self._file_state_model.update_entries(selected_entries)
                except OSError as exc:
                    show_warning(
                        self.window,
                        FILE_OPERATION_HANDLER_TITLE_OPEN_FILES,
                        FILE_OPERATION_HANDLER_MESSAGE_OPEN_FILES_STATE_NOT_SAVED_NO_DATABASE_CHANGES,
                        exc,
                    )
                else:
                    try:
                        reconfigured_database_ids = dialog.commit_credential_changes()
                    except OSError as exc:
                        try:
                            self._take_back_changes(original_entries, selected_entries)
                        except OSError as rollback_error:
                            show_warning(
                                self.window,
                                FILE_OPERATION_HANDLER_TITLE_OPEN_FILES,
                                FILE_OPERATION_HANDLER_MESSAGE_SQL_CREDENTIALS_NOT_FINALIZED_STATE_NOT_RESTORED,
                                rollback_error,
                            )
                        else:
                            show_warning(
                                self.window,
                                FILE_OPERATION_HANDLER_TITLE_OPEN_FILES,
                                FILE_OPERATION_HANDLER_MESSAGE_SQL_CREDENTIALS_NOT_FINALIZED_NO_DATABASE_CHANGES,
                                exc,
                            )
                    else:
                        file_entries = selected_entries
        finally:
            try:
                if self._database_maintenance is not None:
                    self._ui_access_manager.unsubscribe_access_state_changed(
                        dialog.refresh_maintenance_access
                    )
            finally:
                try:
                    dialog.cleanup()
                finally:
                    delete_later_if_valid(dialog)
        if file_entries is None:
            return
        self._file_state_model.forget_files_read_late(read_late)
        self._prepare_open_files_changes(
            file_entries,
            old_checked_files,
            original_entries,
            reconfigured_database_ids,
        )

    def _waits_to_be_opened(self, entry: FileEntry) -> bool:
        return (
            entry.database_id in self._file_state_model.database_ids_read_late
            and not self._file_loading_service.is_loaded(entry.runtime_locator)
            and (
                entry.backend == DatabaseBackend.SQL_SERVER
                or os.path.exists(entry.file_path)
            )
        )

    @property
    def sql_creation_pending(self) -> bool:
        return self._sql_creation_active

    @property
    def maintenance_pending(self) -> bool:
        return self._maintenance_active

    def _maintenance_allowed(self, entry: FileEntry) -> bool:
        return bool(
            self._database_maintenance is not None
            and not self._file_operation_pending
            and self._ui_access_manager.can_maintain_database(entry.runtime_locator)
        )

    def _compact_database(self, dialog: OpenFilesDialog, entry: FileEntry) -> None:
        if (
            not isValid(self.window)
            or not isValid(dialog)
            or dialog.maintenance_target() is not entry
            or not self._maintenance_allowed(entry)
        ):
            return
        token = self._begin_pending_file_operation()
        self._maintenance_active = True
        target = None
        prepared = None
        error_reported = False
        dialog.set_maintenance_busy(True)
        try:
            if self._maintenance_blocked(dialog, entry):
                return
            if not self._deferred_persistence.flush_for_file(entry.runtime_locator):
                return
            target = self._database_maintenance.capture_target(entry.runtime_locator)
            if not confirm(
                dialog,
                FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR,
                FILE_OPERATION_HANDLER_MESSAGE_COMPACT_AND_REPAIR_THE_SELECTED_DATABASE,
            ):
                return
            if (
                not isValid(self.window)
                or not isValid(dialog)
                or dialog.maintenance_target() is not entry
                or not self._ui_access_manager.can_maintain_database(
                    entry.runtime_locator
                )
            ):
                return
            if not self._database_maintenance.is_target_current(target):
                return
            progress = ProgressDialog(
                entry.descriptor.display_name,
                lambda: self._database_maintenance.prepare(target),
                parent=dialog,
                label_text=PROGRESS_DIALOG_LABEL_COMPACTING_REPAIRING,
            )
            try:
                progress.exec()
                error = progress.error
                prepared = progress.result if error is None else None
            finally:
                progress.cleanup()
                delete_later_if_valid(progress)
            if (
                not isValid(self.window)
                or not isValid(dialog)
                or dialog.maintenance_target() is not entry
                or not self._ui_access_manager.can_maintain_database(
                    entry.runtime_locator
                )
            ):
                return
            _require_prepared_maintenance(prepared, error)
            current_prepared, prepared = prepared, None
            result = self._database_maintenance.finish(
                target, current_prepared, self._unload_file_fn
            )
            if result.success:
                dialog.refresh_database_metadata(entry.database_id)
            if result.success:
                show_info(
                    dialog, FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR, result.message
                )
            else:
                show_warning(
                    dialog, FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR, result.message
                )
        except Exception as exc:
            error_reported = True
            if isValid(dialog):
                show_warning(
                    dialog,
                    FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR,
                    maintenance_failure_message(exc),
                    exc,
                )
        finally:
            self._finish_maintenance(
                dialog,
                entry,
                token,
                _MaintenanceResources(
                    target=target, prepared=prepared, error_reported=error_reported
                ),
            )

    def _maintenance_blocked(self, dialog: OpenFilesDialog, entry: FileEntry) -> bool:
        reason = self._database_maintenance.unavailable_reason(entry.runtime_locator)
        if reason:
            show_warning(dialog, FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR, reason)
            return True
        if any(
            child is not dialog and child.isVisible()
            for child in self.window.findChildren(QtWidgets.QDialog)
        ):
            show_warning(
                dialog,
                FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR,
                FILE_OPERATION_HANDLER_MESSAGE_CLOSE_OTHER_EDITORS_BEFORE_DATABASE_MAINTENANCE,
            )
            return True
        return False

    def _finish_maintenance(
        self,
        dialog: OpenFilesDialog,
        entry: FileEntry,
        token,
        resources: _MaintenanceResources,
    ) -> None:
        try:
            try:
                if resources.prepared is not None:
                    self._database_maintenance.discard(resources.prepared)
            finally:
                if resources.target is not None:
                    self._database_maintenance.release_target(resources.target)
        except Exception as exc:
            if (
                not resources.error_reported
                and isValid(dialog)
                and dialog.maintenance_target() is entry
            ):
                show_warning(
                    dialog,
                    FILE_OPERATION_HANDLER_TITLE_COMPACT_REPAIR,
                    FILE_OPERATION_HANDLER_MESSAGE_SOME_TEMPORARY_FILES_COULD_NOT_BE_REMOVED,
                    exc,
                )
            else:
                logger.warning("Maintenance temporary-file cleanup failed: %s", exc)
        finally:
            self._maintenance_active = False
            self._finish_pending_file_operation(token)
            if isValid(dialog):
                dialog.set_maintenance_busy(False)

    def _prepare_open_files_changes(
        self,
        file_entries: list[FileEntry],
        old_checked_files: dict[str, FileEntry],
        original_entries: list[FileEntry],
        reconfigured_database_ids: set[str],
    ) -> None:
        new_checked_ids = {
            entry.database_id for entry in file_entries if entry.is_checked
        }
        sql_unloads = {
            database_id: entry
            for database_id, entry in old_checked_files.items()
            if database_id not in new_checked_ids
            and entry.backend == DatabaseBackend.SQL_SERVER
            and self._file_loading_service.is_loaded(entry.runtime_locator)
        }
        if not sql_unloads:
            self._apply_open_files_changes(
                file_entries,
                old_checked_files,
                original_entries,
                reconfigured_database_ids,
                {},
            )
            return
        interim_entries = list(self._file_state_model.file_entries)
        for entry in sql_unloads.values():
            self._restore_entry(interim_entries, entry)
        try:
            self._file_state_model.update_entries(interim_entries)
        except OSError as error:
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_OPEN_FILES,
                FILE_OPERATION_HANDLER_MESSAGE_THE_CHECKED_SQL_STATE_COULD_NOT,
                error,
            )
            return
        failures: dict[str, str] = {}
        pending = set(sql_unloads)
        for database_id, entry in sql_unloads.items():
            if not self._saves_settled_before_unload(entry):
                failures[database_id] = ""
                pending.discard(database_id)
        applied = False
        operation_token = None

        def complete(database_id: str, success: bool, message: str) -> None:
            nonlocal applied
            if not success:
                failures[database_id] = message or (
                    FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SAVED_BEFORE_UNLOAD
                )
            pending.discard(database_id)
            if pending or applied:
                return
            if operation_token is not None and not self._finish_pending_file_operation(
                operation_token
            ):
                return
            applied = True
            self._apply_open_files_changes(
                file_entries,
                old_checked_files,
                original_entries,
                reconfigured_database_ids,
                failures,
            )

        drain_ids = set(pending)
        if not drain_ids:
            complete("", True, "")
            return
        operation_token = self._begin_pending_file_operation()
        for database_id in drain_ids:
            try:
                self._drain_before_unload(
                    database_id,
                    lambda success, message, current=database_id: complete(
                        current, success, message
                    ),
                )
            except Exception:
                logger.exception(
                    "Mutation drain for %s could not be started", database_id
                )
                complete(
                    database_id,
                    False,
                    FILE_OPERATION_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_UNLOAD,
                )

    def _apply_open_files_changes(
        self,
        file_entries: list[FileEntry],
        old_checked_files: dict[str, FileEntry],
        original_entries: list[FileEntry],
        reconfigured_database_ids: set[str],
        sql_drain_failures: dict[str, str],
    ) -> None:
        self._register_entries(file_entries)
        new_checked_entries = {
            entry.database_id: entry for entry in file_entries if entry.is_checked
        }
        files_to_unload = old_checked_files.keys() - new_checked_entries.keys()
        final_entries = self._current_entries(file_entries, files_to_unload)
        state_needs_update = any(
            old_checked_files[database_id].backend == DatabaseBackend.SQL_SERVER
            and self._file_loading_service.is_loaded(
                old_checked_files[database_id].runtime_locator
            )
            for database_id in files_to_unload
        )
        for database_id in files_to_unload:
            if self._unload_unchecked_entry(
                database_id,
                old_checked_files[database_id],
                final_entries,
                sql_drain_failures,
            ):
                state_needs_update = True
        if state_needs_update:
            try:
                self._file_state_model.update_entries(final_entries)
            except OSError as exc:
                show_warning(
                    self.window,
                    FILE_OPERATION_HANDLER_TITLE_OPEN_FILES,
                    FILE_OPERATION_HANDLER_MESSAGE_THE_FINAL_CHECKED_DATABASE_STATE_COULD,
                    exc,
                )
                return
        database_ids_to_load = new_checked_entries.keys() - old_checked_files
        if database_ids_to_load:
            loaded_database_ids = self._load_specific_entries(
                [new_checked_entries[key] for key in database_ids_to_load]
            )
            failed_database_ids = database_ids_to_load - loaded_database_ids
            for database_id in failed_database_ids:
                for entry in final_entries:
                    if entry.database_id == database_id:
                        entry.is_checked = False
                        break
            if failed_database_ids:
                try:
                    self._file_state_model.update_entries(final_entries)
                except OSError as exc:
                    show_warning(
                        self.window,
                        FILE_OPERATION_HANDLER_TITLE_OPEN_FILES,
                        FILE_OPERATION_HANDLER_MESSAGE_A_DATABASE_COULD_NOT_BE_LOADED,
                        exc,
                    )
        for database_id in old_checked_files.keys() & new_checked_entries.keys():
            entry = new_checked_entries[database_id]
            descriptor_changed = (
                old_checked_files[database_id].descriptor != entry.descriptor
            )
            if entry.backend == DatabaseBackend.SQL_SERVER and (
                descriptor_changed or database_id in reconfigured_database_ids
            ):
                self._restart_sql_connection(database_id)
        retained_ids = {entry.database_id for entry in (*file_entries, *final_entries)}
        self._cleanup_removed_entries(original_entries, retained_ids)

    def _current_entries(
        self, file_entries: list[FileEntry], files_to_unload: set[str]
    ) -> list[FileEntry]:
        chosen_ids = {entry.database_id for entry in file_entries}
        entries = []
        for entry in self._file_state_model.file_entries:
            if entry.database_id not in files_to_unload:
                entries.append(entry)
            elif entry.database_id in chosen_ids:
                entries.append(entry.with_checked(False))
        return entries

    def _unload_unchecked_entry(
        self,
        database_id: str,
        original_entry: FileEntry,
        final_entries: list[FileEntry],
        sql_drain_failures: dict[str, str],
    ) -> bool:
        raw = original_entry.runtime_locator
        is_sql = original_entry.backend == DatabaseBackend.SQL_SERVER
        if database_id in sql_drain_failures:
            self._deferred_persistence.keep_after_failed_unload(raw)
            self._restore_entry(final_entries, original_entry)
            if message := sql_drain_failures[database_id]:
                show_warning(
                    self.window, FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE, message
                )
            return True
        if not is_sql and not self._saves_settled_before_unload(original_entry):
            self._restore_entry(final_entries, original_entry)
            return True
        if is_sql and not self._file_loading_service.is_loaded(raw):
            self._deferred_persistence.cancel_for_file(raw)
            if any(entry.database_id == database_id for entry in final_entries):
                self._sql_collaboration.stop_database_async(
                    database_id,
                    "unchecked",
                )
            if self._database_capability_service is not None:
                self._database_capability_service.mark_disconnected(database_id)
            return False
        if not self._unload_file_fn(raw):
            self._deferred_persistence.keep_after_failed_unload(raw)
            self._restore_entry(final_entries, original_entry)
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE,
                FILE_OPERATION_HANDLER_MESSAGE_FAILED_TO_UNLOAD.format(raw=raw),
            )
            return True
        self._deferred_persistence.cancel_for_file(raw)
        if self._database_capability_service is not None:
            self._database_capability_service.mark_disconnected(database_id)
        return False

    def create_sql_database(self) -> bool:
        if self._file_operation_pending:
            self._warn_file_operation_pending()
            return False
        token = self._begin_pending_file_operation()
        self._sql_creation_active = True
        try:
            return self._create_sql_database()
        finally:
            self._sql_creation_active = False
            self._finish_pending_file_operation(token)

    def _create_sql_database(self) -> bool:
        if not self._ui_access_manager.is_allowed(Feature.CREATE_DATABASE):
            return False
        if (
            self._database_catalog is None
            or self._credential_store is None
            or self._sql_database_creator is None
        ):
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_SQL_SERVER,
                FILE_OPERATION_HANDLER_MESSAGE_SQL_SERVER_SUPPORT_IS_UNAVAILABLE_IN,
            )
            return False
        dialog = SqlDatabasePropertiesDialog(
            self.icon_provider,
            SqlDatabasePropertiesMode.CREATE,
            self._database_catalog,
            self._sql_database_creator,
            self.window,
            schema_change_allowed_fn=lambda: self._ui_access_manager.is_allowed(
                Feature.CREATE_DATABASE
            ),
        )
        result = None
        try:
            rc = dialog.exec()
            if not isValid(self.window) or not isValid(dialog):
                return False
            if rc == QtWidgets.QDialog.DialogCode.Accepted:
                result = dialog.result_data()
        finally:
            try:
                dialog.cleanup()
            finally:
                delete_later_if_valid(dialog)
        if result is None:
            return False
        descriptor = DatabaseDescriptor.for_sql_server(
            result.location, schema_version=result.schema_version
        )
        entry = FileEntry.for_descriptor(descriptor)
        original_entries = self._file_state_model.file_entries
        if any(
            existing.identity_key == entry.identity_key for existing in original_entries
        ):
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_SQL_SERVER,
                FILE_OPERATION_HANDLER_MESSAGE_THIS_SQL_SERVER_DATABASE_IS_ALREADY,
            )
            return False
        target = credential_target_for(descriptor.database_id)
        credential_written = False
        try:
            if (
                result.location.authentication_mode == SqlAuthenticationMode.SQL_SERVER
                and result.password
            ):
                self._credential_store.write_password(
                    target, result.location.username, result.password
                )
                credential_written = True
            self._file_state_model.update_entries([*original_entries, entry])
        except OSError as exc:
            self._file_state_model.reload()
            credential_cleanup_failed = False
            if credential_written:
                try:
                    self._credential_store.delete_password(target)
                except OSError:
                    credential_cleanup_failed = True
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_SQL_SERVER,
                (
                    FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_BUT_ITS_CREDENTIAL
                    if credential_cleanup_failed
                    else FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_BUT_ITS
                ),
                exc,
            )
            return False
        self._register_entries([entry])
        return self._open_created_sql_database(entry)

    def _open_created_sql_database(self, entry: FileEntry) -> bool:
        completed = threading.Event()
        outcome = [False, ""]

        def on_initial_open(ready: bool, message: str) -> None:
            outcome[:] = [ready, message]
            completed.set()

        if not self._sql_collaboration.start_database(
            entry.database_id,
            retry_initial_failure=False,
            on_initial_open=on_initial_open,
        ):
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_SQL_SERVER,
                FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_AND_CONNECTION_WERE_SAVED,
            )
            return False
        location = entry.descriptor.sql_location
        timeout = max(
            30,
            location.connection_timeout_seconds + 4 * location.command_timeout_seconds,
        )

        def wait_for_open():
            if not completed.wait(timeout):
                return (
                    False,
                    FILE_OPERATION_HANDLER_MESSAGE_OPENING_HAS_NOT_COMPLETED_WITHIN_THE,
                )
            return tuple(outcome)

        progress = ProgressDialog(
            entry.descriptor.display_name,
            wait_for_open,
            parent=self.window,
            label_text=PROGRESS_DIALOG_LABEL_OPENING_SQL_DATABASE,
        )
        try:
            progress.exec()
            error = progress.error
            result = progress.result if error is None else None
        finally:
            progress.cleanup()
            delete_later_if_valid(progress)
        if not isValid(self.window):
            return False
        if completed.is_set():
            result = tuple(outcome)
        if result and result[0]:
            return True
        detail = (
            result[1]
            if result
            else FILE_OPERATION_HANDLER_MESSAGE_OPENING_COULD_NOT_COMPLETE
        )
        show_warning(
            self.window,
            FILE_OPERATION_HANDLER_TITLE_SQL_DATABASE_NOT_READY,
            FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_WAS_CREATED_AND_ITS.format(
                detail=detail
            ),
            error,
        )
        return False

    def _load_specific_entries(self, entries) -> set:
        loaded_database_ids = set()
        for entry in entries:
            if entry.backend == DatabaseBackend.SQL_SERVER:
                loaded_database_ids.add(entry.database_id)
                self._restart_sql_connection(entry.database_id)
                continue
            locator = entry.runtime_locator
            result = self._file_loading_service.load_file(locator)
            if result.success:
                loaded_database_ids.add(entry.database_id)
                self.event_bus.publish(
                    AppEvents.FILE_OPENED,
                    file_path=result.file_path,
                )
            else:
                if self._database_capability_service is not None:
                    self._database_capability_service.mark_disconnected(
                        entry.database_id
                    )
                show_warning(
                    self.window,
                    FILE_OPERATION_HANDLER_TITLE_ERROR_LOADING_FILE,
                    FILE_OPERATION_HANDLER_MESSAGE_FAILED_TO_LOAD.format(
                        display_name=entry.descriptor.display_name,
                        reason=result.error_message,
                    ),
                )
        return loaded_database_ids

    def _register_entries(self, entries) -> None:
        if self._database_descriptor_registry is None:
            return
        self._database_descriptor_registry.register_all(
            entry.descriptor for entry in entries
        )

    @staticmethod
    def _restore_entry(entries, original_entry) -> None:
        for index, entry in enumerate(entries):
            if entry.database_id == original_entry.database_id:
                entries[index] = entry.with_checked(True)
                return
        entries.append(original_entry.with_checked(True))

    def _take_back_changes(
        self, before: list[FileEntry], changed: list[FileEntry]
    ) -> None:
        own = {entry.database_id: entry for entry in changed}
        current = {
            entry.database_id: entry for entry in self._file_state_model.file_entries
        }
        entries = []
        for entry in before:
            mine = own.get(entry.database_id)
            now = current.get(entry.database_id)
            if mine is None:
                entries.append(entry)
            elif now is not None:
                same_connection = mine.descriptor == entry.descriptor
                same_mark = mine.is_checked == entry.is_checked
                entries.append(
                    FileEntry.for_descriptor(
                        now.descriptor if same_connection else entry.descriptor,
                        is_checked=now.is_checked if same_mark else entry.is_checked,
                    )
                )
        self._file_state_model.take_back(entries)

    def _cleanup_removed_entries(self, original_entries, retained_ids) -> None:
        for entry in original_entries:
            if entry.database_id in retained_ids:
                continue
            if entry.backend == DatabaseBackend.ACCESS:
                if self._database_descriptor_registry is not None:
                    self._database_descriptor_registry.unregister(entry.database_id)
                continue
            self._sql_collaboration.stop_database_async(
                entry.database_id,
                "connection-removed",
                lambda success, message, removed_entry=entry: (
                    self._complete_sql_connection_removal(
                        removed_entry, success, message
                    )
                ),
            )

    def _saves_settled_before_unload(self, entry: FileEntry) -> bool:
        locator = entry.runtime_locator
        self._unloading_without_reload.discard(locator)
        if (
            entry.backend == DatabaseBackend.SQL_SERVER
            and self._close_guard.changes_waiting_for_a_reload(locator)
        ):
            if not self._close_guard.confirm_unload_without_reload(
                self.window, entry.descriptor.display_name, locator
            ):
                return False
            self._unloading_without_reload.add(locator)
            self._sql_collaboration.withdraw_waiting_writes_once_unloaded(locator)
            self._deferred_persistence.hold_until_unloaded(locator)
            return True
        if self._submit_delayed_saves(locator):
            return True
        if not self._close_guard.confirm_unload_without_settings(
            self.window,
            entry.descriptor.display_name,
            self._deferred_persistence.waiting_settings(locator),
        ):
            return False
        self._deferred_persistence.hold_until_unloaded(locator)
        return True

    def _drain_before_unload(self, database_id: str, callback) -> None:
        if (
            database_id in self._unloading_without_reload
            and self._close_guard.changes_waiting_for_a_reload(database_id)
        ):
            callback(True, "")
            return
        self._sql_collaboration.drain_database_mutations_async(database_id, callback)

    def _submit_delayed_saves(self, locator: str) -> bool:
        if not self._deferred_persistence.flush_for_file(locator):
            return False
        if self._deferred_persistence.has_held_settings(locator):
            if self._sql_collaboration.keeps_writes_for_reconnect(locator):
                return False
            self._deferred_persistence.forget_after_hold(locator)
            self._deferred_persistence.give_up_held_saves(locator)
        return True

    def _restart_sql_connection(self, database_id: str) -> None:
        entry = next(
            (
                candidate
                for candidate in self._file_state_model.file_entries
                if candidate.database_id == database_id
            ),
            None,
        )
        if entry is not None and self._file_loading_service.is_loaded(
            entry.runtime_locator
        ):
            if not self._submit_delayed_saves(entry.runtime_locator):
                if self._deferred_persistence.has_held_settings(entry.runtime_locator):
                    self._deferred_persistence.run_after_hold(
                        entry.runtime_locator,
                        lambda: self._restart_sql_connection(database_id),
                    )
                show_warning(
                    self.window,
                    FILE_OPERATION_HANDLER_TITLE_RECONNECT_SQL_SERVER_DATABASE,
                    FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SUBMITTED_BEFORE_RECONNECTING,
                )
                return
            self._sql_collaboration.drain_database_mutations_async(
                database_id,
                lambda success, message: self._restart_sql_connection_after_drain(
                    database_id,
                    success,
                    message,
                ),
            )
            return
        self._stop_sql_connection_for_restart(database_id)

    def _restart_sql_connection_after_drain(
        self,
        database_id: str,
        success: bool,
        message: str,
    ) -> None:
        if not success:
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_RECONNECT_SQL_SERVER_DATABASE,
                message
                or FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SAVED_BEFORE_RECONNECTING,
            )
            return
        self._stop_sql_connection_for_restart(database_id)

    def _stop_sql_connection_for_restart(self, database_id: str) -> None:
        self._sql_collaboration.stop_database_async(
            database_id,
            "reconfigured",
            lambda success, message: self._complete_sql_connection_restart(
                database_id, success, message
            ),
        )

    def _complete_sql_connection_restart(
        self, database_id: str, success: bool, message: str
    ) -> None:
        connection_is_still_enabled = any(
            entry.database_id == database_id
            and entry.backend == DatabaseBackend.SQL_SERVER
            and entry.is_checked
            for entry in self._file_state_model.file_entries
        )
        if not connection_is_still_enabled:
            return
        if success:
            self._sql_collaboration.start_database(database_id)
            return
        show_warning(
            self.window,
            FILE_OPERATION_HANDLER_TITLE_RECONNECT_SQL_SERVER_DATABASE,
            message
            or FILE_OPERATION_HANDLER_MESSAGE_THE_EXISTING_SQL_COLLABORATION_SESSION_COULD,
        )

    def _complete_sql_connection_removal(
        self, entry: FileEntry, _success: bool, _message: str
    ) -> None:
        current_entry = next(
            (
                current
                for current in self._file_state_model.file_entries
                if current.database_id == entry.database_id
            ),
            None,
        )
        if current_entry is not None:
            if current_entry.is_checked:
                self._sql_collaboration.start_database(entry.database_id)
            return
        if self._database_capability_service is not None:
            self._database_capability_service.mark_disconnected(entry.database_id)
        if self._database_descriptor_registry is not None:
            current = self._database_descriptor_registry.resolve(entry.database_id)
            if current is not None and current != entry.descriptor:
                return
            self._database_descriptor_registry.unregister(entry.database_id)
        if self._credential_store is None:
            return
        try:
            self._credential_store.delete_password(
                credential_target_for(entry.database_id)
            )
        except OSError as exc:
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_REMOVE_SQL_SERVER_CONNECTION,
                FILE_OPERATION_HANDLER_MESSAGE_THE_SAVED_DATABASE_ENTRY_WAS_REMOVED,
                exc,
            )

    def unload_file(self) -> None:
        file_path = (
            self.ui_state_manager.selected_file_path if self.ui_state_manager else None
        )
        self.unload_file_path(file_path)

    def unload_file_path(self, file_path) -> None:
        if self._file_operation_pending:
            self._warn_file_operation_pending()
            return
        selected_entry = None
        if file_path:
            selected_entry = next(
                (
                    entry
                    for entry in self._file_state_model.file_entries
                    if entry.runtime_locator == file_path
                ),
                None,
            )
            is_sql = (
                selected_entry is not None
                and selected_entry.backend == DatabaseBackend.SQL_SERVER
            )
            if is_sql and not self._file_loading_service.is_loaded(file_path):
                self._complete_file_unload(file_path, selected_entry)
                return
            if not self._saves_settled_before_unload(
                selected_entry or FileEntry(file_path)
            ):
                return
            if is_sql:
                operation_token = self._begin_pending_file_operation()
                try:
                    self._drain_before_unload(
                        selected_entry.database_id,
                        lambda success, message: self._complete_sql_file_unload(
                            file_path,
                            selected_entry,
                            operation_token,
                            success,
                            message,
                        ),
                    )
                except Exception as exc:
                    self._complete_sql_file_unload(
                        file_path,
                        selected_entry,
                        operation_token,
                        False,
                        FILE_OPERATION_HANDLER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_UNLOAD,
                        exc,
                    )
                return
        self._complete_file_unload(file_path, selected_entry)

    def _complete_sql_file_unload(
        self,
        file_path: str,
        selected_entry: FileEntry,
        operation_token: int,
        success: bool,
        message: str,
        exc: BaseException | None = None,
    ) -> None:
        if not self._finish_pending_file_operation(operation_token):
            return
        if not success:
            self._deferred_persistence.keep_after_failed_unload(file_path)
            shown = (
                message
                or FILE_OPERATION_HANDLER_MESSAGE_DATABASE_SETTING_NOT_SAVED_BEFORE_UNLOAD
            )
            if exc is None:
                show_warning(
                    self.window, FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE, shown
                )
            else:
                show_warning(
                    self.window, FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE, shown, exc
                )
            return
        self._complete_file_unload(file_path, selected_entry)

    def _complete_file_unload(
        self,
        file_path,
        selected_entry,
    ) -> None:
        is_sql = (
            selected_entry is not None
            and selected_entry.backend == DatabaseBackend.SQL_SERVER
        )
        if file_path:
            original_entries = self._file_state_model.file_entries
            entries = [
                (
                    entry.with_checked(False)
                    if entry.runtime_locator == file_path
                    else entry
                )
                for entry in original_entries
            ]
            try:
                self._file_state_model.update_entries(entries)
            except OSError as exc:
                self._deferred_persistence.keep_after_failed_unload(file_path)
                show_warning(
                    self.window,
                    FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE,
                    FILE_OPERATION_HANDLER_MESSAGE_OPEN_FILES_STATE_NOT_SAVED_DATABASE_NOT_UNLOADED,
                    exc,
                )
                return
            if is_sql and not self._file_loading_service.is_loaded(file_path):
                self._deferred_persistence.cancel_for_file(file_path)
                self._sql_collaboration.stop_database_async(
                    selected_entry.database_id,
                    "unchecked",
                )
                if self._database_capability_service is not None:
                    self._database_capability_service.mark_disconnected(
                        selected_entry.database_id
                    )
                return
        success = self._unload_file_fn(file_path)
        if not success:
            if file_path:
                self._deferred_persistence.keep_after_failed_unload(file_path)
                try:
                    self._take_back_changes(original_entries, entries)
                except OSError as exc:
                    show_warning(
                        self.window,
                        FILE_OPERATION_HANDLER_TITLE_UNLOAD_FILE,
                        FILE_OPERATION_HANDLER_MESSAGE_THE_DATABASE_COULD_NOT_BE_UNLOADED,
                        exc,
                    )
                    return
            show_warning(
                self.window,
                FILE_OPERATION_HANDLER_TITLE_NO_FILE_LOADED,
                FILE_OPERATION_HANDLER_MESSAGE_THERE_IS_NO_FILE_CURRENTLY_LOADED,
            )
            return
        if file_path:
            self._deferred_persistence.cancel_for_file(file_path)
            if (
                selected_entry is not None
                and self._database_capability_service is not None
            ):
                self._database_capability_service.mark_disconnected(
                    selected_entry.database_id
                )

    def _begin_pending_file_operation(self) -> int:
        self._file_operation_serial += 1
        self._file_operation_pending = True
        return self._file_operation_serial

    def _finish_pending_file_operation(self, operation_token: int) -> bool:
        if operation_token != self._file_operation_serial:
            return False
        self._file_operation_pending = False
        return True

    def _warn_file_operation_pending(self) -> None:
        log_user_notice(
            logging.INFO,
            FILE_OPERATION_HANDLER_TITLE_DATABASE_OPERATION_PENDING,
            FILE_OPERATION_HANDLER_MESSAGE_WAIT_FOR_THE_CURRENT_DATABASE_OPERATION,
        )
        self.event_bus.publish(
            AppEvents.STATUS_NOTICE,
            message=FILE_OPERATION_HANDLER_MESSAGE_WAIT_FOR_THE_CURRENT_DATABASE_OPERATION,
        )
