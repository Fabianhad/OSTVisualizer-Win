import logging

from ..entities.file_state import FileEntry, FileState, deduplicate_entries
from ..repositories.i_file_state_repository import IFileStateRepository


class FileStateAggregate:
    def __init__(
        self,
        repository: IFileStateRepository,
        logger: logging.Logger | None = None,
    ):
        self.logger = logger or logging.getLogger(__name__)
        self.repository = repository
        self._state = FileState()
        self._load_state()

    def _load_state(self) -> None:
        try:
            state = self.repository.load()
        except FileNotFoundError:
            return
        except ValueError as exc:
            self._log_invalid_state(exc)
            return
        except OSError as exc:
            self._log_unreadable_state(exc)
            return
        self._state = state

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
        state = FileState(
            file_entries=[
                entry.with_checked(entry.is_checked)
                for entry in deduplicate_entries(file_entries)
            ]
        )
        self._save_state(state)
        self._state = state

    def contains_path(self, file_path: str) -> bool:
        return self._state.contains_path(file_path)

    def reload(self) -> None:
        self._load_state()
