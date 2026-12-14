import logging

from ...interfaces.i_mdb_writer import IMdbWriter


class SavePageOverlayRectUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: logging.Logger | None = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
    ) -> bool:
        return self._writer.save_page_overlay_rect(db_path, page_uid, overlay_rect)
