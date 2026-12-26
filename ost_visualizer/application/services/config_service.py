from collections.abc import Mapping

from ...domain.aggregates.config_aggregate import ConfigAggregate
from ...domain.entities.config import Config
from ...shared.texts import (
    CONFIG_SERVICE_MESSAGE_THE_SETTINGS_COULD_NOT_BE_SAVED,
    CONFIG_SERVICE_MESSAGE_THE_SETTINGS_FILE_IS_DAMAGED,
)
from ..errors import app_config_updates
from ..events.app_events import AppEvents


class ConfigService:
    def __init__(self, config_model: ConfigAggregate, event_bus):
        self.config_model = config_model
        self.event_bus = event_bus
        self.damage_was_reported = False

    def get_config_snapshot(self):
        return self.config_model.snapshot()

    def update_app_options(
        self, config, *, keep_unsaved: bool = False, replace_stored: bool = False
    ):
        chosen = frozenset(config) if isinstance(config, Mapping) else frozenset()
        config = self._config_from_update(config)
        changed = self.config_model.update_options(
            config,
            chosen,
            keep_unsaved=keep_unsaved,
            replace_stored=replace_stored,
        )
        if changed:
            current = self.config_model.snapshot().to_dict()
            self.event_bus.publish(
                AppEvents.APP_CONFIG_UPDATED,
                setting="options",
                value={key: current[key] for key in changed},
            )
        if (changed or chosen) and self.config_model.has_unsaved_changes:
            self._report_unsaved_changes()
        return changed

    def _report_unsaved_changes(self) -> None:
        message = CONFIG_SERVICE_MESSAGE_THE_SETTINGS_COULD_NOT_BE_SAVED
        if self.config_model.damaged_file_has_no_copy:
            if self.damage_was_reported:
                return
            self.damage_was_reported = True
            message = CONFIG_SERVICE_MESSAGE_THE_SETTINGS_FILE_IS_DAMAGED
        self.event_bus.publish(AppEvents.STATUS_NOTICE, message=message)

    def _config_from_update(self, config) -> Config:
        if isinstance(config, Config):
            return config
        if not isinstance(config, Mapping):
            raise app_config_updates()
        current = self.config_model.snapshot().to_dict()
        current.update(config)
        return Config.from_dict(current)
