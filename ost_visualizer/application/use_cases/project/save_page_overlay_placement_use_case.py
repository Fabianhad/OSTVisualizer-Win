import logging
from typing import Optional, Tuple
from ...interfaces.i_mdb_writer import IMdbWriter


class SavePageOverlayPlacementUseCase:
    def __init__(
        self, mdb_writer: IMdbWriter, logger: Optional[logging.Logger] = None
    ) -> None:
        self._writer = mdb_writer
        self.logger = logger or logging.getLogger(__name__)

    def execute(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: Tuple[float, float, float, float],
        overlay_rotation: float,
        overlay_resized: bool,
        deskew_rotation: float,
    ) -> bool:
        return self._writer.save_page_overlay_placement(
            db_path,
            page_uid,
            overlay_rect,
            overlay_rotation,
            overlay_resized,
            deskew_rotation,
        )
