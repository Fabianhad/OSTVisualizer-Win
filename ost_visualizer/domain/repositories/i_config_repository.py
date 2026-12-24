from pathlib import Path
from typing import Protocol

from ..entities.config import Config


class DamagedSettingsNotCopiedError(OSError):
    def __init__(self, message: str, readable: Config) -> None:
        super().__init__(message)
        self.readable = readable


class IConfigRepository(Protocol):
    config_path: Path

    def load(self) -> Config: ...
    def save(self, config: Config) -> None: ...
