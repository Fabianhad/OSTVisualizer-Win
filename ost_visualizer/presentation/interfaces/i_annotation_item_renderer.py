from typing import Any, Protocol

from PySide6.QtWidgets import QGraphicsItem

from ...application.dtos.hotlink_dto import HotlinkDto
from ...application.interfaces.i_coordinate_transformer import ICoordinateTransformer
from ...domain.entities.annotation import BidAnnotation

AnnotationItemResult = tuple[QGraphicsItem, HotlinkDto | None]
AnnotationItemsResult = tuple[
    list[AnnotationItemResult], dict[str, list[QGraphicsItem]]
]


class IAnnotationItemRenderer(Protocol):
    @property
    def coordinate_system(self) -> ICoordinateTransformer: ...
    def set_page_info(self, page_info: dict[str, Any]) -> None: ...
    def create_all_annotation_items(
        self,
        annotations: list[tuple[str, BidAnnotation]],
        page_info: dict[str, Any] | None = None,
        bid_page_uid: str | None = None,
    ) -> AnnotationItemsResult: ...
