import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class DeleteBidsUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, db_path: str, bid_uids: list[str]) -> bool:
        return self._writer.delete_bids(db_path, bid_uids)
