import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class CreateBidUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(
        self, db_path: str, project_uid: str | None, updates: dict
    ) -> str | None:
        return self._writer.create_bid(db_path, project_uid, updates)
