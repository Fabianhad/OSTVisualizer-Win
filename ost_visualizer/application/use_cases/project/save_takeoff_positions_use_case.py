import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class SaveTakeoffPositionsUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, db_path: str, positions: list[tuple[str, list[float]]]) -> bool:
        return self._writer.save_takeoff_positions(db_path, positions)
