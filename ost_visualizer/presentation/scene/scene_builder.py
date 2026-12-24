from typing import Any

from PySide6.QtCore import QRectF
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsScene,
)

from ...application.dtos.collaboration_dtos import is_queued_takeoff_preview_uid
from ...application.dtos.color_dtos import ColorWithOpacity
from ...application.dtos.hotlink_dto import HotlinkDto
from ...application.interfaces.i_coordinate_transformer import ICoordinateTransformer
from ...domain.entities.annotation import BidAnnotation
from ...domain.entities.condition import Condition
from ...domain.entities.page import Page
from ...domain.entities.takeoff import Takeoff
from ..errors import takeoff_uid_must_be_numeric
from ..interfaces.i_annotation_item_renderer import IAnnotationItemRenderer
from ..interfaces.i_takeoff_renderer import ITakeoffRenderer
from ..utils.page_info_builder import build_page_info as build_page_info_util
from .plan_view_z_order import (
    PAGE_CANVAS_Z,
    TAKEOFF_BODY_Z,
    TAKEOFF_LABEL_Z,
    takeoff_z_value,
)


def _numeric_takeoff_uid(uid: str) -> int:
    uid_text = str(uid).strip()
    if not uid_text.isdecimal():
        raise takeoff_uid_must_be_numeric(uid)
    return int(uid_text)


def _takeoffs_in_draw_order(takeoffs: list[Takeoff]) -> list[Takeoff]:
    indexed_takeoffs = list(enumerate(takeoffs))

    def sort_key(indexed_takeoff: tuple[int, Takeoff]) -> tuple[int, int, int]:
        index, takeoff = indexed_takeoff
        uid = str(takeoff.uid)
        if is_queued_takeoff_preview_uid(uid):
            return (1, 0, index)
        return (0, _numeric_takeoff_uid(uid), index)

    return [takeoff for _index, takeoff in sorted(indexed_takeoffs, key=sort_key)]


class SceneBuilder:
    def __init__(
        self,
        takeoff_renderer: ITakeoffRenderer,
        annotation_renderer: IAnnotationItemRenderer,
    ):
        self._takeoff_renderer = takeoff_renderer
        self._annotation_renderer = annotation_renderer

    def get_coordinate_system(self) -> ICoordinateTransformer:
        return self._takeoff_renderer.coordinate_system

    def build_pattern_fill(
        self,
        path: QPainterPath,
        pattern_type: int,
        color: QColor,
        opacity: float,
        spacing: float,
        line_width: float,
        orientation_angle: float | None = None,
    ) -> tuple[QBrush | None, list[QGraphicsPathItem]]:
        return self._takeoff_renderer.build_pattern_fill(
            path,
            pattern_type,
            color,
            opacity,
            spacing,
            line_width,
            orientation_angle,
        )

    def build_negative_marker(
        self,
        path: QPainterPath,
        uid: str,
        condition_uid: str,
        center: tuple[float, float] | None = None,
    ) -> QGraphicsPathItem | None:
        return self._takeoff_renderer.build_negative_marker(
            path, uid, condition_uid, center
        )

    def create_white_canvas(
        self,
        scene: QGraphicsScene,
        width: float,
        height: float,
        color: QColor | None = None,
    ) -> QGraphicsRectItem:
        canvas = QGraphicsRectItem(0, 0, width, height)
        canvas.setBrush(QBrush(color or QColor(255, 255, 255)))
        canvas.setPen(QPen(QColor(200, 200, 200)))
        canvas.setZValue(PAGE_CANVAS_Z)
        scene.addItem(canvas)
        return canvas

    def build_page_info(
        self,
        page: Page,
        pdf_width_pts: float,
        pdf_height_pts: float,
        view_scale: float,
        rotation: int,
    ) -> dict:
        return build_page_info_util(
            page, pdf_width_pts, pdf_height_pts, view_scale, rotation
        )

    def add_takeoff_overlays(
        self,
        scene: QGraphicsScene,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, ColorWithOpacity],
        page_info: dict,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
    ) -> tuple[list[Any], dict[str, list[Any]]]:
        return self.add_takeoff_overlays_subset(
            scene=scene,
            all_takeoffs=takeoffs,
            render_takeoffs=takeoffs,
            conditions=conditions,
            color_map=color_map,
            page_info=page_info,
            page_area_selections=page_area_selections,
            inactive_object_color=inactive_object_color,
        )

    def add_takeoff_overlays_subset(
        self,
        scene: QGraphicsScene,
        all_takeoffs: list[Takeoff],
        render_takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, ColorWithOpacity],
        page_info: dict,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
    ) -> tuple[list[Any], dict[str, list[Any]]]:
        takeoff_items = []
        uid_to_items: dict[str, list[Any]] = {}
        ordered_takeoffs = _takeoffs_in_draw_order(all_takeoffs)
        uid_to_draw_index = {
            str(takeoff.uid): draw_index
            for draw_index, takeoff in enumerate(ordered_takeoffs)
        }
        render_uids = {str(render.uid) for render in render_takeoffs}
        ordered_render_takeoffs = [
            takeoff for takeoff in ordered_takeoffs if str(takeoff.uid) in render_uids
        ]
        items = self._takeoff_renderer.create_all_path_items(
            takeoffs=ordered_render_takeoffs,
            conditions=conditions,
            color_map=color_map,
            opacity=0.5,
            page_info=page_info,
            page_area_selections=page_area_selections,
            inactive_object_color=inactive_object_color,
        )
        for uid, item_or_items in items:
            uid_key = str(uid)
            items_to_add = (
                item_or_items if isinstance(item_or_items, list) else [item_or_items]
            )
            for item in items_to_add:
                draw_index = uid_to_draw_index[uid_key]
                if item.data(2) == "condition_label":
                    item.setZValue(takeoff_z_value(TAKEOFF_LABEL_Z, draw_index))
                else:
                    item.setZValue(takeoff_z_value(TAKEOFF_BODY_Z, draw_index))
                scene.addItem(item)
                takeoff_items.append(item)
            uid_to_items[uid_key] = items_to_add
        return takeoff_items, uid_to_items

    def update_takeoff_overlay_z_values(
        self,
        takeoffs: list[Takeoff],
        uid_to_items: dict[str, list[Any]],
    ) -> None:
        for draw_index, takeoff in enumerate(_takeoffs_in_draw_order(takeoffs)):
            for item in uid_to_items.get(str(takeoff.uid), []):
                base_z = (
                    TAKEOFF_LABEL_Z
                    if item.data(2) == "condition_label"
                    else TAKEOFF_BODY_Z
                )
                item.setZValue(takeoff_z_value(base_z, draw_index))

    def add_annotation_overlays(
        self,
        scene: QGraphicsScene,
        annotations: list[tuple[str, BidAnnotation]],
        page_info: dict,
        current_bid_page_uid: str | None,
    ) -> tuple[
        list[QGraphicsItem],
        list[tuple[QGraphicsItem, HotlinkDto]],
        dict[str, list[Any]],
    ]:
        annotation_items = []
        hotlink_items = []
        results, uid_to_items = self._annotation_renderer.create_all_annotation_items(
            annotations, page_info, current_bid_page_uid
        )
        for item, hotlink_info in results:
            scene.addItem(item)
            annotation_items.append(item)
            if hotlink_info is not None:
                hotlink_items.append((item, hotlink_info))
        return annotation_items, hotlink_items, uid_to_items

    def update_scene_rect(self, scene: QGraphicsScene):
        items_rect = scene.itemsBoundingRect()
        if not items_rect.isNull():
            margin = 50
            expanded = items_rect.adjusted(-margin, -margin, margin, margin)
            scene.setSceneRect(expanded)
        else:
            scene.setSceneRect(QRectF())
