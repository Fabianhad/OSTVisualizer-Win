import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class SetTakeoffsNegativeUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, db_path: str, takeoff_uids: list[str], is_negative: bool) -> bool:
        return self._writer.set_takeoffs_negative(db_path, takeoff_uids, is_negative)
