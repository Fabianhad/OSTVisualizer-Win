from typing import Any, Protocol

from PySide6.QtGui import QBrush, QColor, QPainterPath
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem

from ...application.dtos.color_dtos import ColorWithOpacity
from ...application.interfaces.i_coordinate_transformer import ICoordinateTransformer
from ...domain.entities.condition import Condition
from ...domain.entities.takeoff import Takeoff


class ITakeoffRenderer(Protocol):
    @property
    def coordinate_system(self) -> ICoordinateTransformer: ...
    def set_page_info(self, page_info: dict[str, Any]) -> None: ...
    def create_all_path_items(
        self,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, ColorWithOpacity],
        opacity: float = 0.5,
        page_info: dict[str, Any] | None = None,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
    ) -> list[tuple[str, QGraphicsItem | list[QGraphicsItem]]]: ...
    def build_pattern_fill(
        self,
        path: QPainterPath,
        pattern_type: int,
        color: QColor,
        opacity: float,
        spacing: float,
        line_width: float,
        orientation_angle: float | None = None,
    ) -> tuple[QBrush | None, list[QGraphicsPathItem]]: ...
    def build_negative_marker(
        self,
        path: QPainterPath,
        uid: str,
        condition_uid: str,
        center: tuple[float, float] | None = None,
    ) -> QGraphicsPathItem | None: ...
