import logging
from pathlib import Path

from ....domain.entities.file_state import FileState
from ....domain.repositories.i_file_state_repository import (
    DamagedFileListNotCopiedError,
    IFileStateRepository,
)
from ....shared.texts import (
    JSON_FILE_STATE_REPOSITORY_LOG_DAMAGED_LIST_OF_FILES_IS_LEFT,
    JSON_FILE_STATE_REPOSITORY_LOG_UNREADABLE_PARTS_ARE_LEFT_OUT,
)
from ...app_paths import get_app_data_dir
from .json_repository_base import JsonLimitedWaitsBase


class JsonFileStateRepository(JsonLimitedWaitsBase, IFileStateRepository):
    _DAMAGED_FILE_ERROR = DamagedFileListNotCopiedError
    _DAMAGED_FILE_IS_LEFT_LOG = (
        JSON_FILE_STATE_REPOSITORY_LOG_DAMAGED_LIST_OF_FILES_IS_LEFT
    )
    _DAMAGED_PARTS_LOG = JSON_FILE_STATE_REPOSITORY_LOG_UNREADABLE_PARTS_ARE_LEFT_OUT

    def __init__(
        self,
        file_state_path: Path | None = None,
        logger: logging.Logger | None = None,
    ):
        path = file_state_path or (get_app_data_dir() / "file_state.json")
        super().__init__(path, "file state", logger)
        self.file_state_path = path
        self._copied: bytes | None = None

    def load(self) -> FileState:
        content = self._read_content_when_free()
        try:
            data = self._parse_saved(content)
        except ValueError as exc:
            self._keep_damaged_file(content, str(exc), None)
            raise
        file_state, unreadable = FileState.from_saved(data)
        if unreadable:
            self._keep_damaged_file(content, ", ".join(unreadable), file_state)
        return file_state

    def _keep_damaged_file(self, content: bytes, reason: str, readable: object) -> None:
        if content == self._copied:
            return
        super()._keep_damaged_file(content, reason, readable)
        self._copied = content

    def save(self, file_state: FileState) -> None:
        self._save_json(file_state.to_dict())
