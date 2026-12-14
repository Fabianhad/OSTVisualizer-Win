import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class SaveJobStatusesUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, db_path: str, changes: dict) -> dict[str, str] | None:
        return self._writer.save_job_statuses(db_path, changes)
