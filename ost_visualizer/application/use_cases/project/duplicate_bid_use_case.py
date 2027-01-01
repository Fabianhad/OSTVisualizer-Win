import logging

from ...dtos.left_out_notes_dto import LeftOutNotes
from ...interfaces.i_mdb_writer import IMdbWriter


class DuplicateBidUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(
        self, db_path: str, bid_uid: str, left_out_notes: LeftOutNotes | None = None
    ) -> str | None:
        return self._writer.duplicate_bid(db_path, bid_uid, left_out_notes)
