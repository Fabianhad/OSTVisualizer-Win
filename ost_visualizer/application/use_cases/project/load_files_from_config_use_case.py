import logging
import os

from ....domain.aggregates.file_state_aggregate import FileStateAggregate
from ....domain.entities.database_descriptor import DatabaseBackend
from .load_file_use_case import LoadFileUseCase


class LoadFilesFromConfigUseCase:
    def __init__(
        self,
        load_file_use_case: LoadFileUseCase,
        file_state_model: FileStateAggregate,
        logger: logging.Logger | None = None,
    ):
        self.load_file_use_case = load_file_use_case
        self.file_state_model = file_state_model
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, backends: set[DatabaseBackend]) -> list[str]:
        entries_to_load = [
            entry
            for entry in self.file_state_model.file_entries
            if entry.is_checked and entry.backend in backends
        ]
        successfully_loaded = []
        for entry in entries_to_load:
            locator = entry.runtime_locator
            if entry.backend == DatabaseBackend.ACCESS and not os.path.exists(
                entry.file_path
            ):
                self.logger.warning("File not found, skipping: %s", entry.file_path)
                continue
            try:
                success = self.load_file_use_case.execute(locator)
                if success:
                    successfully_loaded.append(locator)
            except Exception as exc:
                self.logger.error(
                    "Error loading database %s: %s", locator, exc, exc_info=True
                )
        return successfully_loaded
