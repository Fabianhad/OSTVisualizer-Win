from collections.abc import Iterator
from contextlib import contextmanager

from ...domain.aggregates.file_state_aggregate import FileStateAggregate
from ...domain.aggregates.workspace_state_aggregate import WorkspaceStateAggregate
from ...shared.texts import (
    CONFIG_SERVICE_MESSAGE_THE_SETTINGS_FILE_IS_DAMAGED,
    SAVED_FILES_SERVICE_MESSAGE_THE_LIST_OF_FILES_COULD_NOT_BE_READ,
    SAVED_FILES_SERVICE_MESSAGE_THE_LIST_OF_FILES_COULD_NOT_BE_SAVED,
    SAVED_FILES_SERVICE_MESSAGE_THE_LIST_OF_FILES_IS_DAMAGED,
    SAVED_FILES_SERVICE_MESSAGE_THE_WINDOW_LAYOUT_COULD_NOT_BE_READ,
    SAVED_FILES_SERVICE_MESSAGE_THE_WINDOW_LAYOUT_IS_DAMAGED,
)
from ..events.app_events import AppEvents
from ..interfaces.i_event_bus import IEventBus
from .config_service import ConfigService

_NO_NEW_SETTING = frozenset({""})


class SavedFilesService:
    def __init__(
        self,
        config_service: ConfigService,
        file_state_model: FileStateAggregate,
        workspace_state_model: WorkspaceStateAggregate,
        event_bus: IEventBus,
    ) -> None:
        self._config_service = config_service
        self._file_state_model = file_state_model
        self._workspace_state_model = workspace_state_model
        self._event_bus = event_bus
        self._list_damage_was_reported = False
        self._held_messages: list[str] | None = None
        file_state_model.on_changes_kept = self._report_unsaved_list

    def report_files_not_read(self) -> None:
        messages = [
            *self._settings_messages(),
            *self._list_messages(),
            *self._layout_messages(),
        ]
        if messages:
            self._publish(" ".join(messages))

    def _settings_messages(self) -> list[str]:
        service = self._config_service
        if (
            service.damage_was_reported
            or not service.config_model.damaged_file_has_no_copy
        ):
            return []
        service.damage_was_reported = True
        return [CONFIG_SERVICE_MESSAGE_THE_SETTINGS_FILE_IS_DAMAGED]

    def _list_messages(self) -> list[str]:
        if self._file_state_model.damaged_file_has_no_copy:
            if self._list_damage_was_reported:
                return []
            self._list_damage_was_reported = True
            return [SAVED_FILES_SERVICE_MESSAGE_THE_LIST_OF_FILES_IS_DAMAGED]
        if self._file_state_model.file_is_protected:
            return [SAVED_FILES_SERVICE_MESSAGE_THE_LIST_OF_FILES_COULD_NOT_BE_READ]
        return []

    def _layout_messages(self) -> list[str]:
        if self._workspace_state_model.file_was_not_read:
            return [SAVED_FILES_SERVICE_MESSAGE_THE_WINDOW_LAYOUT_COULD_NOT_BE_READ]
        if self._workspace_state_model.damaged_file_has_no_copy:
            return [SAVED_FILES_SERVICE_MESSAGE_THE_WINDOW_LAYOUT_IS_DAMAGED]
        return []

    def _report_unsaved_list(self) -> None:
        if not self._file_state_model.damaged_file_has_no_copy:
            self._publish(
                SAVED_FILES_SERVICE_MESSAGE_THE_LIST_OF_FILES_COULD_NOT_BE_SAVED
            )
            return
        for message in self._list_messages():
            self._publish(message)

    @contextmanager
    def notices_held(self) -> Iterator[None]:
        held = self._held_messages = []
        try:
            yield
        finally:
            self._held_messages = None
            for message in held:
                self._publish(message)

    def _publish(self, message: str) -> None:
        if self._held_messages is not None:
            self._held_messages.append(message)
            return
        self._event_bus.publish(AppEvents.STATUS_NOTICE, message=message)

    def save_kept_changes(self) -> None:
        config_model = self._config_service.config_model
        if config_model.has_unsaved_changes:
            config_model.update_options(config_model.snapshot(), _NO_NEW_SETTING)
        self._file_state_model.save_kept_changes()
