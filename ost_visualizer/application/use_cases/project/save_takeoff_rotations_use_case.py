import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class SaveTakeoffRotationsUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, db_path: str, rotations: list[tuple[str, float]]) -> bool:
        return self._writer.save_takeoff_rotations(db_path, rotations)
