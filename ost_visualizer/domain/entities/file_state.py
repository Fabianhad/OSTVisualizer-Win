from __future__ import annotations

import os
from dataclasses import dataclass, field

from ..errors import (
    saved_access_database_entry,
    saved_access_file_path_invalid,
    saved_checked_state_invalid,
    saved_database_entries_use_an_unsupported,
    saved_database_entries_use_an_unsupported_2,
    saved_database_entry_has_an_unsupported,
)
from .database_descriptor import DatabaseBackend, DatabaseDescriptor

_DATABASE_ENTRIES_VERSION = 2


def normalize_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def deduplicate_entries(entries: list[FileEntry]) -> list[FileEntry]:
    seen: dict[str, int] = {}
    result: list[FileEntry] = []
    for entry in entries:
        norm = entry.identity_key
        if norm in seen:
            idx = seen[norm]
            if entry.is_checked and not result[idx].is_checked:
                result[idx] = result[idx].with_checked(True)
        else:
            seen[norm] = len(result)
            result.append(entry)
    return result


@dataclass(init=False)
class FileEntry:
    descriptor: DatabaseDescriptor
    is_checked: bool

    def __init__(
        self,
        file_path: str = "",
        is_checked: bool = True,
        descriptor: DatabaseDescriptor | None = None,
    ) -> None:
        self.descriptor = descriptor or DatabaseDescriptor.for_access(file_path)
        self.is_checked = is_checked

    @property
    def file_path(self) -> str:
        return self.descriptor.access_path

    @classmethod
    def for_descriptor(
        cls, descriptor: DatabaseDescriptor, *, is_checked: bool = True
    ) -> FileEntry:
        return cls(
            is_checked=is_checked,
            descriptor=descriptor,
        )

    @property
    def database_id(self) -> str:
        return self.descriptor.database_id

    @property
    def backend(self) -> DatabaseBackend:
        return self.descriptor.backend

    @property
    def identity_key(self) -> str:
        if self.backend == DatabaseBackend.ACCESS:
            return f"access:{self.normalized_path}"
        return f"sql_server:{self.database_id.casefold()}"

    @property
    def normalized_path(self) -> str:
        if self.backend != DatabaseBackend.ACCESS:
            return self.database_id.casefold()
        return normalize_path(self.file_path)

    @property
    def runtime_locator(self) -> str:
        if self.backend == DatabaseBackend.ACCESS:
            return self.file_path
        return self.database_id

    def with_checked(self, checked: bool) -> FileEntry:
        return FileEntry.for_descriptor(self.descriptor, is_checked=checked)

    def to_dict(self) -> dict:
        return {
            "descriptor": self.descriptor.to_dict(),
            "is_checked": self.is_checked,
        }

    @classmethod
    def from_dict(cls, data: dict) -> FileEntry:
        descriptor_data = data.get("descriptor")
        if isinstance(descriptor_data, dict):
            if set(data) != {"descriptor", "is_checked"}:
                raise saved_database_entry_has_an_unsupported()
            return cls.for_descriptor(
                DatabaseDescriptor.from_dict(descriptor_data),
                is_checked=_saved_checked(data),
            )
        if set(data) != {"file_path", "is_checked"}:
            raise saved_access_database_entry()
        file_path = data.get("file_path")
        if not isinstance(file_path, str):
            raise saved_access_file_path_invalid()
        return cls(
            file_path=file_path,
            is_checked=_saved_checked(data),
        )


@dataclass
class FileState:
    file_entries: list[FileEntry] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "version": 2,
            "database_entries": [entry.to_dict() for entry in self.file_entries],
        }

    @classmethod
    def from_saved(cls, data: dict) -> tuple[FileState, tuple[str, ...]]:
        if not data:
            return cls(), ()
        unreadable = []
        key = "database_entries" if "database_entries" in data else "file_entries"
        if key == "database_entries":
            try:
                _require_supported_version(data)
            except ValueError as exc:
                unreadable.append(str(exc))
        saved_entries = data.get(key)
        if not isinstance(saved_entries, list):
            return cls(), (*unreadable, key)
        entries = []
        for number, saved_entry in enumerate(saved_entries, start=1):
            try:
                entries.append(_saved_entry(saved_entry, key))
            except (TypeError, ValueError):
                unreadable.append(f"entry {number}")
        return cls(deduplicate_entries(entries)), tuple(unreadable)

    def contains_path(self, file_path: str) -> bool:
        norm = normalize_path(file_path)
        return any(e.normalized_path == norm for e in self.file_entries)


def _require_supported_version(data: dict) -> None:
    if data.get("version") != _DATABASE_ENTRIES_VERSION:
        raise saved_database_entries_use_an_unsupported()


def _saved_entry(saved_entry: object, key: str) -> FileEntry:
    if isinstance(saved_entry, dict):
        return FileEntry.from_dict(saved_entry)
    if key == "file_entries" and isinstance(saved_entry, str):
        return FileEntry(file_path=saved_entry)
    raise saved_database_entries_use_an_unsupported_2()


def _saved_checked(data: dict) -> bool:
    checked = data.get("is_checked")
    if not isinstance(checked, bool):
        raise saved_checked_state_invalid()
    return checked
