import logging
from typing import TYPE_CHECKING

from ...shared.texts import FILE_STATE_AGGREGATE_LOG_CHANGES_ARE_KEPT_IN_MEMORY_ONLY
from ..entities.file_state import FileEntry, FileState, deduplicate_entries
from ..repositories.i_file_state_repository import (
    DamagedFileListNotCopiedError,
    IFileStateRepository,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class FileStateAggregate:
    def __init__(
        self,
        repository: IFileStateRepository,
        logger: logging.Logger | None = None,
    ):
        self.logger = logger or logging.getLogger(__name__)
        self.repository = repository
        self._state = FileState()
        self._file_is_protected = False
        self._damaged_file_has_no_copy = False
        self._stored_keys: frozenset[str] = frozenset()
        self._changes: dict[str, FileEntry | None] = {}
        self._keys_not_shown_yet: frozenset[str] = frozenset()
        self._database_ids_read_late: frozenset[str] = frozenset()
        self.on_changes_kept: Callable[[], None] | None = None
        self._load_state()

    @property
    def file_is_protected(self) -> bool:
        return self._file_is_protected

    @property
    def damaged_file_has_no_copy(self) -> bool:
        return self._damaged_file_has_no_copy

    @property
    def has_unsaved_changes(self) -> bool:
        return bool(self._changes)

    @property
    def database_ids_read_late(self) -> frozenset[str]:
        return self._database_ids_read_late

    def forget_files_read_late(self, database_ids: frozenset[str]) -> None:
        self._database_ids_read_late -= database_ids

    def _load_state(self) -> None:
        try:
            state = self.repository.load()
        except FileNotFoundError:
            self._write_kept_changes()
        except ValueError as exc:
            self._log_invalid_state(exc)
            self._write_kept_changes()
        except DamagedFileListNotCopiedError as exc:
            self._log_unreadable_state(exc)
            self._protect_file()
            self._damaged_file_has_no_copy = True
            if exc.readable is not None:
                self._stored_keys = _keys(exc.readable.file_entries)
                self._state = self._with_changes(exc.readable)
        except OSError as exc:
            self._log_unreadable_state(exc)
            self._protect_file()
            self._damaged_file_has_no_copy = False
        else:
            self._use_stored_state(state)

    def _protect_file(self) -> None:
        if not self._file_is_protected:
            self._file_is_protected = True
            self._stored_keys = _keys(self._state.file_entries)

    def _use_stored_state(self, stored: FileState) -> None:
        if not self._file_is_protected:
            self._state = stored
            return
        known = _keys(self._state.file_entries)
        late = [
            entry for entry in stored.file_entries if entry.identity_key not in known
        ]
        self._state = self._with_changes(stored)
        self._stored_keys = _keys(stored.file_entries)
        kept = _keys(self._state.file_entries)
        late = [entry for entry in late if entry.identity_key in kept]
        self._keys_not_shown_yet |= _keys(late)
        self._database_ids_read_late |= {entry.database_id for entry in late}
        self._write_kept_changes()

    def _with_changes(self, stored: FileState) -> FileState:
        entries = [
            self._changes.get(entry.identity_key, entry)
            for entry in stored.file_entries
        ]
        stored_keys = _keys(stored.file_entries)
        added = [
            entry for key, entry in self._changes.items() if key not in stored_keys
        ]
        return FileState([entry for entry in [*entries, *added] if entry is not None])

    def _write_kept_changes(self) -> None:
        if self._changes:
            try:
                self._save_state(self._state)
            except OSError:
                self._damaged_file_has_no_copy = False
                return
        self._changes.clear()
        self._file_is_protected = False
        self._damaged_file_has_no_copy = False

    def _log_invalid_state(self, error: ValueError) -> None:
        self.logger.error("%s; keeping current file state", error)

    def _log_unreadable_state(self, error: OSError) -> None:
        self.logger.error("Error reading file state: %s", error)

    def _log_state_save_failure(self, error: OSError) -> None:
        self.logger.error("Error saving file state: %s", error)

    def _save_state(self, state: FileState) -> None:
        try:
            self.repository.save(state)
        except OSError as exc:
            self._log_state_save_failure(exc)
            raise

    @property
    def file_entries(self) -> list[FileEntry]:
        return [
            entry.with_checked(entry.is_checked) for entry in self._state.file_entries
        ]

    def update_entries(self, file_entries: list[FileEntry]) -> None:
        given = _keys(file_entries)
        not_shown = [
            entry
            for entry in self._state.file_entries
            if entry.identity_key in self._keys_not_shown_yet - given
        ]
        state = FileState(
            file_entries=[
                entry.with_checked(entry.is_checked)
                for entry in deduplicate_entries([*file_entries, *not_shown])
            ]
        )
        if self._file_is_protected:
            self._remember_changes(state)
            self._state = state
            self.save_kept_changes()
            if self._changes and self.on_changes_kept is not None:
                self.on_changes_kept()
            return
        self._save_state(state)
        self._state = state

    def _remember_changes(self, state: FileState) -> None:
        before = {entry.identity_key: entry for entry in self._state.file_entries}
        after = {entry.identity_key: entry for entry in state.file_entries}
        for key, entry in after.items():
            if before.get(key) != entry:
                self._changes[key] = entry
        for key in before.keys() - after.keys():
            if key in self._stored_keys:
                self._changes[key] = None
            else:
                self._changes.pop(key, None)

    def save_kept_changes(self) -> None:
        if not self._changes:
            return
        self._load_state()
        if self._changes:
            self.logger.warning(
                FILE_STATE_AGGREGATE_LOG_CHANGES_ARE_KEPT_IN_MEMORY_ONLY,
                len(self._changes),
            )

    def contains_path(self, file_path: str) -> bool:
        return self._state.contains_path(file_path)

    def reload(self) -> None:
        self._load_state()
        self._keys_not_shown_yet = frozenset()


def _keys(entries: list[FileEntry]) -> frozenset[str]:
    return frozenset(entry.identity_key for entry in entries)
