import logging
from collections.abc import Mapping

from ...dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ...dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ...interfaces.i_mdb_writer import IMdbWriter


class InsertTakeoffsUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(
        self,
        db_path: str,
        bid_uid: str,
        takeoff_specs: list[InsertTakeoffSpec],
    ) -> list[str]:
        return self._writer.insert_takeoffs(db_path, bid_uid, takeoff_specs)

    def restore_removed_rows(
        self,
        db_path: str,
        bid_uid: str,
        removed: RemovedTakeoffRows,
        restored_uids: Mapping[str, str],
        moved_uids: Mapping[str, str],
    ) -> int:
        return self._writer.restore_removed_takeoff_rows(
            db_path, bid_uid, removed, restored_uids, moved_uids
        )
