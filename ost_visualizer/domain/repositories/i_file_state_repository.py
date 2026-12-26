from contextlib import AbstractContextManager
from typing import Protocol

from ..entities.file_state import FileState
from .damaged_file import DamagedFileNotCopiedError


class DamagedFileListNotCopiedError(DamagedFileNotCopiedError):
    readable: FileState | None


class IFileStateRepository(Protocol):
    def load(self) -> FileState: ...
    def save(self, file_state: FileState) -> None: ...
    def saving_alone(self) -> AbstractContextManager[None]: ...
