import codecs
import logging
import time
from pathlib import Path

from ....domain.entities.config import Config
from ....domain.repositories.i_config_repository import (
    DamagedSettingsNotCopiedError,
    IConfigRepository,
)
from ....shared.texts import (
    JSON_CONFIG_REPOSITORY_LOG_DAMAGED_FILE_IS_LEFT,
    JSON_CONFIG_REPOSITORY_LOG_UNREADABLE_SETTINGS_ARE_REPLACED,
    WORKSPACE_STATE_LOG_KEPT,
)
from ...app_paths import get_app_data_dir
from .json_repository_base import JsonLimitedWaitsBase


class JsonConfigRepository(JsonLimitedWaitsBase, IConfigRepository):
    def __init__(
        self,
        config_path: Path | None = None,
        logger: logging.Logger | None = None,
    ):
        path = config_path or (get_app_data_dir() / "config.json")
        super().__init__(path, "configuration", logger)
        self.config_path = path

    def load(self) -> Config:
        content = self._read_content_when_free()
        try:
            data = self._parse_json_object(content.removeprefix(codecs.BOM_UTF8))
        except ValueError as exc:
            self._keep_damaged_file(content, str(exc), Config())
            raise
        config, unreadable = Config.from_saved(data)
        if unreadable:
            self._keep_damaged_file(content, ", ".join(unreadable), config)
        return config

    def _keep_damaged_file(self, content: bytes, reason: str, readable: Config) -> None:
        try:
            name = self._keep_unreadable_copy(content)
        except OSError as exc:
            name = self._existing_copy(content)
            if name is None:
                raise DamagedSettingsNotCopiedError(
                    JSON_CONFIG_REPOSITORY_LOG_DAMAGED_FILE_IS_LEFT.format(
                        path=self.config_path, reason=reason, error=exc
                    ),
                    readable,
                ) from exc
        self.logger.warning(
            JSON_CONFIG_REPOSITORY_LOG_UNREADABLE_SETTINGS_ARE_REPLACED,
            reason,
            WORKSPACE_STATE_LOG_KEPT.format(name=name),
        )

    def _existing_copy(self, content: bytes) -> str | None:
        copy_path = self._unreadable_copy_path(content)
        try:
            return copy_path.name if copy_path.read_bytes() == content else None
        except OSError:
            return None

    def save(self, config: Config) -> None:
        self._save_json(config.to_dict())

    def _read_content_when_free(self) -> bytes:
        waits = self._file_in_use_waits()
        while True:
            try:
                return self._read_content()
            except OSError as exc:
                if not isinstance(exc.__cause__, PermissionError):
                    raise
                wait_seconds = next(waits, None)
                if wait_seconds is None:
                    raise
                time.sleep(wait_seconds)
