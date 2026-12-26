from contextlib import AbstractContextManager
from pathlib import Path
from typing import Protocol

from ..entities.config import Config
from .damaged_file import DamagedFileNotCopiedError


class DamagedSettingsNotCopiedError(DamagedFileNotCopiedError):
    readable: Config


class IConfigRepository(Protocol):
    config_path: Path

    def load(self) -> Config: ...
    def save(self, config: Config) -> None: ...
    def saving_alone(self) -> AbstractContextManager[None]: ...
