import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class UpdateLayerNameUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> bool:
        return self._writer.update_layer_name(db_path, layer_uid, name, shown_name)

    def execute_default(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> bool:
        return self._writer.update_default_layer_name(
            db_path, layer_uid, name, shown_name
        )
