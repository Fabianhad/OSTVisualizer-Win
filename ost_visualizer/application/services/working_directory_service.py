import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ...domain.entities.file_state import FileEntry, normalize_path
from ..interfaces.i_database_creator import IDatabaseCreator

_FIRST_PRINTABLE_CODEPOINT = 32


_INVALID_DATABASE_NAME_CHARS = frozenset('<>:"/\\|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
)


def _validated_database_name(name: str) -> str | None:
    value = str(name).strip()
    if (
        not value
        or value.endswith(".")
        or any(
            char in _INVALID_DATABASE_NAME_CHARS
            or ord(char) < _FIRST_PRINTABLE_CODEPOINT
            for char in value
        )
        or value.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES
    ):
        return None
    return value


class WorkingDirectoryService:
    def __init__(
        self,
        database_creator: IDatabaseCreator,
        working_dir: Path,
        logger: logging.Logger | None = None,
    ) -> None:
        self._database_creator = database_creator
        self._logger = logger or logging.getLogger(__name__)
        self._working_dir = working_dir

    @property
    def working_dir(self) -> Path:
        return self._working_dir

    def ensure_working_dir(self) -> None:
        self._working_dir.mkdir(parents=True, exist_ok=True)

    def discover_databases(self) -> list[Path]:
        if not self._working_dir.exists():
            return []
        return sorted(
            path for path in self._working_dir.glob("*.mdb") if path.is_file()
        )

    def merge_discovered_into_file_state(
        self, existing_entries: list[FileEntry]
    ) -> list[FileEntry]:
        discovered = self.discover_databases()
        if not discovered:
            return existing_entries
        known_paths = {normalize_path(e.file_path) for e in existing_entries}
        merged = list(existing_entries)
        for db_path in discovered:
            norm = normalize_path(str(db_path))
            if norm not in known_paths:
                merged.append(FileEntry(file_path=str(db_path), is_checked=True))
        return merged

    def create_database(
        self,
        name: str | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> Path | None:
        self.ensure_working_dir()
        if not name:
            name = self._generate_default_name()
        else:
            name = _validated_database_name(name)
            if name is None:
                return None
        file_name = f"{name}.mdb"
        db_path = self._working_dir / file_name
        if db_path.exists():
            return None
        success = self._database_creator.create_database(
            db_path,
            name,
            progress_callback=progress_callback,
        )
        return db_path if success else None

    def _generate_default_name(self) -> str:
        return datetime.now().strftime("%#m-%#d-%Y %#H-%#M-%#S")
