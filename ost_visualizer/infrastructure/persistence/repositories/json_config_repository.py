import logging
from pathlib import Path

from ....domain.entities.config import Config
from ....domain.repositories.i_config_repository import (
    DamagedSettingsNotCopiedError,
    IConfigRepository,
)
from ....shared.texts import (
    JSON_CONFIG_REPOSITORY_LOG_DAMAGED_FILE_IS_LEFT,
    JSON_CONFIG_REPOSITORY_LOG_UNREADABLE_SETTINGS_ARE_REPLACED,
)
from ...app_paths import get_app_data_dir
from .json_repository_base import JsonLimitedWaitsBase


class JsonConfigRepository(JsonLimitedWaitsBase, IConfigRepository):
    _DAMAGED_FILE_ERROR = DamagedSettingsNotCopiedError
    _DAMAGED_FILE_IS_LEFT_LOG = JSON_CONFIG_REPOSITORY_LOG_DAMAGED_FILE_IS_LEFT
    _DAMAGED_PARTS_LOG = JSON_CONFIG_REPOSITORY_LOG_UNREADABLE_SETTINGS_ARE_REPLACED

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
            data = self._parse_saved(content)
        except ValueError as exc:
            self._keep_damaged_file(content, str(exc), Config())
            raise
        config, unreadable = Config.from_saved(data)
        if unreadable:
            self._keep_damaged_file(content, ", ".join(unreadable), config)
        return config

    def save(self, config: Config) -> None:
        self._save_json(config.to_dict())
