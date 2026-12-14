import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class DeleteConditionsUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, db_path: str, bid_uid: str, condition_uids: list[str]) -> bool:
        return self._writer.delete_conditions(db_path, bid_uid, condition_uids)
