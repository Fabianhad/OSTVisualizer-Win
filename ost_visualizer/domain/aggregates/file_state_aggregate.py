import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...shared.texts import FILE_STATE_AGGREGATE_LOG_CHANGES_ARE_KEPT_IN_MEMORY_ONLY
from ..entities.file_state import FileEntry, FileState, deduplicate_entries
from ..repositories.i_file_state_repository import (
    DamagedFileListNotCopiedError,
    IFileStateRepository,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


@dataclass(frozen=True)
class _EntryChange:
    entry: FileEntry
    added: bool = True
    descriptor_changed: bool = True
    check_mark_changed: bool = True

    @classmethod
    def between(cls, before: FileEntry | None, entry: FileEntry) -> "_EntryChange":
        if before is None:
            return cls(entry)
        return cls(
            entry,
            added=False,
            descriptor_changed=entry.descriptor != before.descriptor,
            check_mark_changed=entry.is_checked != before.is_checked,
        )

    def after(self, earlier: "_EntryChange") -> "_EntryChange":
        return _EntryChange(
            self.entry,
            added=self.added or earlier.added,
            descriptor_changed=self.descriptor_changed or earlier.descriptor_changed,
            check_mark_changed=self.check_mark_changed or earlier.check_mark_changed,
        )

    def applied_to(self, stored: FileEntry) -> FileEntry:
        descriptor_source = self.entry if self.descriptor_changed else stored
        check_mark_source = self.entry if self.check_mark_changed else stored
        return FileEntry.for_descriptor(
            descriptor_source.descriptor, is_checked=check_mark_source.is_checked
        )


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
        self._changes: dict[str, _EntryChange | None] = {}
        self._changes_before_update: dict[str, _EntryChange | None] = {}
        self._keys_not_shown_yet: frozenset[str] = frozenset()
        self._removed_elsewhere: dict[str, FileEntry] = {}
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
        if not self._changes:
            self._read_state()
            return
        try:
            with self.repository.saving_alone():
                self._read_state()
        except OSError as exc:
            self._log_state_save_failure(exc)

    def _read_state(self) -> None:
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
        self._keep_added_in_both(
            stored,
            [
                key
                for key, change in self._changes.items()
                if change and change.added and key not in self._stored_keys
            ],
        )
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
        entries = []
        for entry in stored.file_entries:
            if entry.identity_key not in self._changes:
                entries.append(entry)
            elif change := self._changes[entry.identity_key]:
                entries.append(change.applied_to(entry))
        stored_keys = _keys(stored.file_entries)
        added = [
            change.entry
            for key, change in self._changes.items()
            if change is not None and change.added and key not in stored_keys
        ]
        return FileState([*entries, *added])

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
            before = self._last_known_entries()
            stored_before = self._stored_keys
            self._changes_before_update = dict(self._changes)
            self._remember_changes(state)
            self._state = self._without_removed_elsewhere(state)
            self.save_kept_changes()
            self._remember_removed_elsewhere(state, self._state)
            gone = stored_before - self._stored_keys - given
            for key in before.keys() & gone:
                self._removed_elsewhere[key] = before[key]
            if self._changes and self.on_changes_kept is not None:
                self.on_changes_kept()
            return
        self._save_into_stored_list(state)
        self._state = state

    def take_back(self, file_entries: list[FileEntry]) -> None:
        known = _keys(self._state.file_entries)
        for entry in file_entries:
            key = entry.identity_key
            if key not in known and key in self._changes:
                del self._changes[key]
                if earlier := self._changes_before_update.get(key):
                    self._changes[key] = earlier
                self._state = FileState([*self._state.file_entries, entry])
        self.update_entries(file_entries)

    def add_entry(self, entry: FileEntry) -> None:
        self.reload()
        key = entry.identity_key
        entries = _by_key(self._state.file_entries)
        if key in entries and not self._file_is_protected:
            return
        added = entries.setdefault(key, entry)
        if self._file_is_protected:
            self._changes[key] = _EntryChange(added)
        try:
            self.update_entries(list(entries.values()))
        except OSError:
            self._protect_file()
            self.update_entries(list(entries.values()))

    def _save_into_stored_list(self, state: FileState) -> None:
        try:
            with self.repository.saving_alone():
                self.repository.save(self._merged_with_stored_list(state))
        except OSError as exc:
            self._log_state_save_failure(exc)
            raise

    def _merged_with_stored_list(self, state: FileState) -> FileState:
        try:
            stored_state = self.repository.load()
        except FileNotFoundError:
            return self._without_removed_elsewhere(state)
        except ValueError as exc:
            self._log_invalid_state(exc)
            return self._without_removed_elsewhere(state)
        stored = _by_key(stored_state.file_entries)
        before = self._last_known_entries()
        self._keep_added_in_both(
            stored_state, _keys(state.file_entries) - before.keys()
        )
        self._remember_removed_elsewhere(self._state, stored_state)
        merged = [
            _EntryChange.between(before.get(key), entry).applied_to(stored[key])
            if key in stored
            else entry
            for key, entry in _by_key(state.file_entries).items()
            if key in stored or key not in before
        ]
        known = _keys([*self._state.file_entries, *state.file_entries])
        added_elsewhere = [entry for key, entry in stored.items() if key not in known]
        return FileState([*merged, *added_elsewhere])

    def _keep_added_in_both(self, stored: FileState, added: "Iterable[str]") -> None:
        self._keys_not_shown_yet |= _keys(stored.file_entries).intersection(added)

    def _without_removed_elsewhere(self, state: FileState) -> FileState:
        return FileState(
            [
                entry
                for entry in state.file_entries
                if entry.identity_key not in self._removed_elsewhere
            ]
        )

    def _last_known_entries(self) -> dict[str, FileEntry]:
        return self._removed_elsewhere | _by_key(self._state.file_entries)

    def _remember_removed_elsewhere(self, given: FileState, left: FileState) -> None:
        self._removed_elsewhere |= _by_key(given.file_entries)
        for key in _keys(left.file_entries):
            self._removed_elsewhere.pop(key, None)

    def _remember_changes(self, state: FileState) -> None:
        before = self._last_known_entries()
        after = _by_key(state.file_entries)
        for key, entry in after.items():
            if before.get(key) != entry:
                change = _EntryChange.between(before.get(key), entry)
                earlier = self._changes.get(key)
                self._changes[key] = change.after(earlier) if earlier else change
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

    def reload(self) -> None:
        self._state = self._without_removed_elsewhere(self._state)
        self._load_state()
        self._keys_not_shown_yet = frozenset()
        self._removed_elsewhere.clear()


def _keys(entries: list[FileEntry]) -> frozenset[str]:
    return frozenset(entry.identity_key for entry in entries)


def _by_key(entries: list[FileEntry]) -> dict[str, FileEntry]:
    return {entry.identity_key: entry for entry in entries}
