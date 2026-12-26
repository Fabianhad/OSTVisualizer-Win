import logging
import os

from ....domain.entities.database_descriptor import DatabaseBackend
from ....domain.entities.file_state import FileEntry, FileState
from ....domain.repositories.i_file_state_repository import IFileStateRepository


class CleanupDeletedFilesUseCase:
    def __init__(
        self,
        file_state_repository: IFileStateRepository,
        logger: logging.Logger | None = None,
    ):
        self.file_state_repository = file_state_repository
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, file_entries: list[FileEntry]) -> tuple[list[FileEntry], int]:
        original_count = len(file_entries)
        cleaned_entries = _without_deleted_files(file_entries)
        removed_count = original_count - len(cleaned_entries)
        return cleaned_entries, removed_count

    def execute_and_save(self) -> int:
        try:
            file_state = self.file_state_repository.load()
        except (FileNotFoundError, OSError, ValueError) as exc:
            self.logger.warning("Could not load file state for cleanup: %s", exc)
            return 0
        kept = _keys(_without_deleted_files(file_state.file_entries))
        deleted = _keys(file_state.file_entries) - kept
        if not deleted:
            return 0
        try:
            return self._remove_from_stored_list(deleted)
        except (OSError, ValueError) as exc:
            self._log_save_failure(exc)
            return 0

    def _remove_from_stored_list(self, deleted: set[str]) -> int:
        with self.file_state_repository.saving_alone():
            stored = self.file_state_repository.load().file_entries
            left = [entry for entry in stored if entry.identity_key not in deleted]
            if len(left) < len(stored):
                self.file_state_repository.save(FileState(left))
        return len(stored) - len(left)

    def _log_save_failure(self, error: OSError | ValueError) -> None:
        self.logger.error("Failed to save file state after cleanup: %s", error)


def _keys(entries: list[FileEntry]) -> set[str]:
    return {entry.identity_key for entry in entries}


def _without_deleted_files(file_entries: list[FileEntry]) -> list[FileEntry]:
    reachable_drives: dict[str, bool] = {}
    return [entry for entry in file_entries if not _is_deleted(entry, reachable_drives)]


def _is_deleted(entry: FileEntry, reachable_drives: dict[str, bool]) -> bool:
    if entry.backend == DatabaseBackend.SQL_SERVER:
        return False
    try:
        os.stat(entry.file_path)
    except (FileNotFoundError, NotADirectoryError):
        drive = os.path.splitdrive(entry.file_path)[0]
        if drive not in reachable_drives:
            reachable_drives[drive] = not drive or os.path.exists(drive + os.sep)
        return reachable_drives[drive]
    except OSError:
        return False
    except ValueError:
        return True
    else:
        return False
