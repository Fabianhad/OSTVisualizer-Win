import logging

from ...dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ...interfaces.i_mdb_writer import IMdbWriter


class DeleteTakeoffsUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, db_path: str, takeoff_uids: list[str]) -> bool:
        return self._writer.delete_takeoffs(db_path, takeoff_uids)

    def removed_rows(self, db_path: str, takeoff_uids: list[str]) -> RemovedTakeoffRows:
        return self._writer.removed_takeoff_rows(db_path, takeoff_uids)
