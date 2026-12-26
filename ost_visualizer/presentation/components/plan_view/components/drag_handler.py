import math
from dataclasses import replace

from PySide6 import QtCore
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
)

from .....domain.entities import pattern as pattern_values
from .....domain.entities.annotation import (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
)
from ....visualization.core.geometry.takeoff_geometry import (
    MINIMUM_RENDERED_LINEAR_THICKNESS,
    compute_line_angle,
)
from ....visualization.pdf.renderers.annotation_item_renderer import (
    DIMENSION_FONT_SIZE_ADJUSTMENT,
    build_dimension_path,
    build_highlight_path,
    create_dimension_text_item,
    update_dimension_text_item,
)
from ....visualization.pdf.renderers.annotation_renderer import (
    calculate_dimension_geometry,
    create_cloud_path_points,
    highlight_position_coordinates,
)
from .geometry_utils import (
    BoxTurn,
    annotation_box_turn,
    attachment_fits_area,
    attachment_overlaps_path,
    path_is_inside,
    polygon_is_valid,
    position_polygon_path,
    signed_area,
    turn_annotation_box,
    visible_area_anchor,
)
from .graphics_items import (
    DIMENSION_LABEL_ITEM_KIND,
    ClippedTextGraphicsItem,
    place_text_on_page,
    set_text_layout,
)
from .placement_mode import PlanOutline

_NO_TURN = BoxTurn()
_PARALLEL_DETERMINANT_EPSILON = 1e-12
_MIN_POLYGON_POINTS = 3
_CURVED_LINE_HANDLE_COUNT = 3
_CURVE_CONTROL_HANDLE_INDEX = 2
_CURVED_POSITION_LENGTH = 6
_MIN_AREA_POSITION_LENGTH = 6
_DEGENERATE_LENGTH_EPSILON = 1e-9
_POSITION_WITH_CURVE_LENGTH = 7
_LINE_ENDPOINT_COUNT = 2
_POINT_COORDINATE_COUNT = 2
_MIN_CURVE_POINTS = 2
_TWO_POINT_POSITION_LENGTH = 4
_TEXT_BOX_POSITION_LENGTH = 4
_BOX_CORNER_COUNT = 4
_MIN_SEGMENT_LENGTH = 0.001
_QUANTITY_LABEL_KIND = "display_dimension"


def _line_line_intersect(
    p1x: float,
    p1y: float,
    d1x: float,
    d1y: float,
    p2x: float,
    p2y: float,
    d2x: float,
    d2y: float,
) -> tuple[float, float] | None:
    det = d1x * d2y - d1y * d2x
    if abs(det) < _PARALLEL_DETERMINANT_EPSILON:
        return None
    t = ((p2x - p1x) * d2y - (p2y - p1y) * d2x) / det
    return p1x + d1x * t, p1y + d1y * t


def _move_curved_line_endpoint(
    pos: list[float], handle_idx: int, new_x: float, new_y: float
) -> None:
    old_lx = pos[2] - pos[0]
    old_ly = pos[3] - pos[1]
    old_len = math.hypot(old_lx, old_ly)
    if old_len > _DEGENERATE_LENGTH_EPSILON:
        old_perp_x, old_perp_y = -old_ly / old_len, old_lx / old_len
        old_mx = (pos[0] + pos[2]) / 2.0
        old_my = (pos[1] + pos[3]) / 2.0
        perp_dist = (pos[4] - old_mx) * old_perp_x + (pos[5] - old_my) * old_perp_y
    else:
        perp_dist = 0.0
    pos[handle_idx * 2] = new_x
    pos[handle_idx * 2 + 1] = new_y
    new_lx = pos[2] - pos[0]
    new_ly = pos[3] - pos[1]
    new_len = math.hypot(new_lx, new_ly)
    new_mx = (pos[0] + pos[2]) / 2.0
    new_my = (pos[1] + pos[3]) / 2.0
    if new_len > _DEGENERATE_LENGTH_EPSILON:
        new_perp_x, new_perp_y = -new_ly / new_len, new_lx / new_len
        pos[4] = new_mx + new_perp_x * perp_dist
        pos[5] = new_my + new_perp_y * perp_dist
    else:
        pos[4] = new_mx
        pos[5] = new_my


def _annotation_line_preview_path(ann, tx: list[float]) -> QPainterPath:
    x1, y1, x2, y2 = tx[0], tx[1], tx[2], tx[3]
    new_path = QPainterPath()
    new_path.moveTo(x1, y1)
    new_path.lineTo(x2, y2)
    if ann.annotation_type == ANNOTATION_TYPE_ARROW:
        arrow_size = max(ann.width * 20, 24.0)
        angle = math.atan2(y2 - y1, x2 - x1)
        arrow_angle = math.radians(30)
        lx = x2 - arrow_size * math.cos(angle - arrow_angle)
        ly = y2 - arrow_size * math.sin(angle - arrow_angle)
        rx = x2 - arrow_size * math.cos(angle + arrow_angle)
        ry = y2 - arrow_size * math.sin(angle + arrow_angle)
        new_path.moveTo(lx, ly)
        new_path.lineTo(x2, y2)
        new_path.lineTo(rx, ry)
    return new_path


class DragHandlerMixin:
    _drag_child_uids: frozenset[str] = frozenset()

    def _build_area_annotation_path(
        self, annotation_type: str, area_pts: list[tuple[float, float]]
    ) -> QPainterPath:
        path = QPainterPath()
        if not area_pts:
            return path
        if (
            annotation_type == ANNOTATION_TYPE_CLOUD
            and len(area_pts) >= _MIN_POLYGON_POINTS
        ):
            segments = create_cloud_path_points(area_pts)
            for idx, (_start, cp1, cp2, end) in enumerate(segments):
                if idx == 0:
                    path.moveTo(area_pts[0][0], area_pts[0][1])
                path.cubicTo(cp1[0], cp1[1], cp2[0], cp2[1], end[0], end[1])
            path.closeSubpath()
            return path
        path.moveTo(area_pts[0][0], area_pts[0][1])
        for px, py in area_pts[1:]:
            path.lineTo(px, py)
        if len(area_pts) >= _MIN_POLYGON_POINTS:
            path.closeSubpath()
        return path

    def _polygon_edit_geometry_valid(
        self, new_pos: list[float], area_pts: list[tuple[float, float]]
    ) -> bool:
        if len(area_pts) < _MIN_POLYGON_POINTS or not polygon_is_valid(area_pts):
            return False
        if self._drag_last_valid_new_pos:
            orig_sign = signed_area(self._drag_last_valid_new_pos)
            new_sign = signed_area(new_pos)
            if orig_sign and new_sign and (orig_sign > 0) != (new_sign > 0):
                return False
        return True

    def _update_dimension_preview_items(self, ann, uid: str, new_pos, cs) -> None:
        dimension = calculate_dimension_geometry(
            ann, new_pos, cs.transform_vertices_to_2d
        )
        if not dimension:
            return
        items = self._uid_to_items.get(uid, [])
        if not items or not isinstance(items[0], QGraphicsPathItem):
            return
        path_item = items[0]
        path_item.setPos(0.0, 0.0)
        path_item.setPath(build_dimension_path(dimension, cs))
        text_item = None
        for item in items[1:]:
            if isinstance(item, QGraphicsTextItem):
                text_item = item
                break
        if text_item is None:
            text_item = create_dimension_text_item(
                dimension,
                ann.color,
                cs,
                DIMENSION_FONT_SIZE_ADJUSTMENT,
            )
            if text_item is None:
                return
            text_item.setData(0, uid)
            text_item.setData(2, DIMENSION_LABEL_ITEM_KIND)
            text_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
            self._scene.addItem(text_item)
            items.append(text_item)
            if text_item not in self._takeoff_items:
                self._takeoff_items.append(text_item)
        else:
            updated = update_dimension_text_item(
                text_item,
                dimension,
                ann.color,
                cs,
                DIMENSION_FONT_SIZE_ADJUSTMENT,
            )
            if not updated:
                if text_item.scene() is self._scene:
                    self._scene.removeItem(text_item)
                items.remove(text_item)
                if text_item in self._takeoff_items:
                    self._takeoff_items.remove(text_item)
                return
        place_text_on_page(text_item, self._current_page_transform())

    def _drag_preview_color_for_takeoff(self, takeoff, condition):
        return self._color_service.get_2d_color_for_takeoff(
            takeoff,
            condition,
            self._current_color_map,
            self._current_page_area_selections,
            inactive_object_color=self._inactive_object_color,
        )

    def _refresh_takeoff_pattern_preview(
        self,
        uid: str,
        path_item: QGraphicsPathItem,
        path: QPainterPath,
        condition,
        pattern_angle: float | None = None,
    ) -> None:
        color_hex, opacity = self._drag_preview_color_for_takeoff(
            self._current_takeoffs[uid], condition
        )
        qcolor = QColor(color_hex)
        pattern_type = condition.pattern or 1
        spacing = condition.spacing or 4.0
        fill_brush, pattern_items = self._scene_builder.build_pattern_fill(
            path, pattern_type, qcolor, opacity, spacing, 2.0, pattern_angle
        )
        border_pen = QPen(qcolor)
        border_pen.setWidthF(2.0)
        border_pen.setCosmetic(True)
        path_item.setPen(border_pen)
        path_item.setBrush(
            fill_brush if fill_brush is not None else QBrush(Qt.BrushStyle.NoBrush)
        )
        existing_items = list(self._uid_to_items.get(uid, []))
        preserved_items: list = []
        for item in existing_items[1:]:
            is_pattern_line = (
                isinstance(item, QGraphicsPathItem)
                and item.brush().style() == Qt.BrushStyle.NoBrush
            )
            if is_pattern_line:
                if item.scene() is self._scene:
                    self._scene.removeItem(item)
                if item in self._takeoff_items:
                    self._takeoff_items.remove(item)
            else:
                preserved_items.append(item)
        transform = self._current_page_transform()
        if transform is None:
            transform = path_item.transform()
        new_items: list = [path_item]
        if self._current_takeoffs[uid].is_negative:
            marker = self._scene_builder.build_negative_marker(
                path,
                uid,
                condition.uid,
                visible_area_anchor(path) if self._has_area_backout(uid) else None,
            )
            if marker is not None:
                pattern_items = [*pattern_items, marker]
        for pattern_item in pattern_items:
            pattern_item.setData(0, uid)
            pattern_item.setData(1, condition.uid)
            pattern_item.setZValue(path_item.zValue())
            pattern_item.setVisible(path_item.isVisible())
            pattern_item.setTransform(transform)
            self._scene.addItem(pattern_item)
            if pattern_item not in self._takeoff_items:
                self._takeoff_items.append(pattern_item)
            new_items.append(pattern_item)
        new_items.extend(preserved_items)
        self._uid_to_items[uid] = new_items

    def _apply_hole_cutout_preview_style(
        self, uid: str, path_item: QGraphicsPathItem, path: QPainterPath
    ) -> None:
        path_item.setPos(0.0, 0.0)
        path_item.setPath(path)
        path_item.setPen(QPen(Qt.PenStyle.NoPen))
        path_item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        existing_items = list(self._uid_to_items.get(uid, []))
        preserved_items: list = []
        for item in existing_items[1:]:
            if isinstance(item, QGraphicsPathItem):
                if item.scene() is self._scene:
                    self._scene.removeItem(item)
                if item in self._takeoff_items:
                    self._takeoff_items.remove(item)
            else:
                preserved_items.append(item)
        self._uid_to_items[uid] = [path_item, *preserved_items]

    def scene_to_ost_delta(self, dx: float, dy: float) -> tuple[float, float]:
        cs = self._scene_builder.get_coordinate_system()
        factor = cs.scale_ratio / (72.0 * cs.view_scale)
        transform = self._current_page_transform()
        if transform is not None:
            inv, ok = transform.inverted()
            if ok:
                origin = inv.map(QtCore.QPointF(0.0, 0.0))
                mapped = inv.map(QtCore.QPointF(dx, dy))
                dx = mapped.x() - origin.x()
                dy = mapped.y() - origin.y()
        return dx * factor, dy * factor

    def ost_to_scene_delta(self, ost_dx: float, ost_dy: float) -> tuple[float, float]:
        cs = self._scene_builder.get_coordinate_system()
        inv_factor = 72.0 * cs.view_scale / cs.scale_ratio
        sdx = ost_dx * inv_factor
        sdy = ost_dy * inv_factor
        transform = self._current_page_transform()
        if transform is not None:
            origin = transform.map(QtCore.QPointF(0.0, 0.0))
            mapped = transform.map(QtCore.QPointF(sdx, sdy))
            sdx = mapped.x() - origin.x()
            sdy = mapped.y() - origin.y()
        return sdx, sdy

    def snap_ost(self, val: float) -> float:
        if self._snap_increments <= 0:
            return val
        return round(val / self._snap_increments) * self._snap_increments

    def _snap_if_moved(self, old: float, new: float) -> float:
        if math.isclose(old, new, rel_tol=0.0, abs_tol=_DEGENERATE_LENGTH_EPSILON):
            return old
        return self.snap_ost(new)

    def intelligent_paste_guided_axes(self) -> tuple[bool, bool]:
        return False, False

    def _snapped_anchor_move(
        self, anchor_x: float, anchor_y: float, ost_dx: float, ost_dy: float
    ) -> tuple[float, float]:
        guided_x, guided_y = self.intelligent_paste_guided_axes()
        return (
            ost_dx if guided_x else self.snap_ost(anchor_x + ost_dx) - anchor_x,
            ost_dy if guided_y else self.snap_ost(anchor_y + ost_dy) - anchor_y,
        )

    @staticmethod
    def _positions_meaningfully_different(
        original: list[float], candidate: list[float]
    ) -> bool:
        if len(original) != len(candidate):
            return True
        return any(
            not math.isclose(
                original_value,
                candidate_value,
                rel_tol=0.0,
                abs_tol=1e-9,
            )
            for original_value, candidate_value in zip(
                original, candidate, strict=False
            )
        )

    def compute_new_position(
        self,
        orig_pos: list[float],
        ost_dx: float,
        ost_dy: float,
        handle_idx: int,
        corner_count: int,
        move_only_first_pair: bool = False,
        free_mode: bool = False,
    ) -> list[float]:
        pos = list(orig_pos)
        n_pairs = len(pos) // 2
        if handle_idx == -1:
            snapped_dx, snapped_dy = self._snapped_anchor_move(
                pos[0], pos[1], ost_dx, ost_dy
            )
            limit = 2 if move_only_first_pair else len(pos) - 1
            for i in range(0, limit, 2):
                pos[i] = pos[i] + snapped_dx
                pos[i + 1] = pos[i + 1] + snapped_dy
        elif corner_count > 0 and handle_idx >= corner_count:
            pos = self._move_edge_handle(
                pos, ost_dx, ost_dy, handle_idx, corner_count, free_mode=free_mode
            )
        elif (
            handle_idx == _CURVE_CONTROL_HANDLE_INDEX
            and corner_count == 0
            and len(pos) >= _CURVED_POSITION_LENGTH
        ):
            self._move_curve_control_handle(pos, ost_dx, ost_dy)
        elif 0 <= handle_idx < n_pairs:
            self._move_vertex_handle(pos, ost_dx, ost_dy, handle_idx, corner_count)
        return pos

    def _move_edge_handle(
        self,
        pos: list[float],
        ost_dx: float,
        ost_dy: float,
        handle_idx: int,
        corner_count: int,
        *,
        free_mode: bool,
    ) -> list[float]:
        edge_i = handle_idx - corner_count
        ci0 = edge_i
        ci1 = (edge_i + 1) % corner_count
        if free_mode or corner_count < _MIN_POLYGON_POINTS:
            snapped_dx, snapped_dy = self._snap_angle(0.0, 0.0, ost_dx, ost_dy)
            for corner in (ci0, ci1):
                x, y = pos[corner * 2], pos[corner * 2 + 1]
                pos[corner * 2] = self._snap_if_moved(x, x + snapped_dx)
                pos[corner * 2 + 1] = self._snap_if_moved(y, y + snapped_dy)
            return pos
        return self._constrained_edge_resize(
            pos, ost_dx, ost_dy, ci0, ci1, corner_count
        )

    @staticmethod
    def _move_curve_control_handle(
        pos: list[float], ost_dx: float, ost_dy: float
    ) -> None:
        lx, ly = pos[2] - pos[0], pos[3] - pos[1]
        line_len = math.hypot(lx, ly)
        if line_len <= _DEGENERATE_LENGTH_EPSILON:
            return
        dx_n, dy_n = lx / line_len, ly / line_len
        perp_x, perp_y = -dy_n, dx_n
        perp_proj = ost_dx * perp_x + ost_dy * perp_y
        mx = (pos[0] + pos[2]) * 0.5
        my = (pos[1] + pos[3]) * 0.5
        if len(pos) >= _POSITION_WITH_CURVE_LENGTH:
            pos[6] = pos[6] - perp_proj
            offset = -pos[6]
            pos[4] = mx + perp_x * offset
            pos[5] = my + perp_y * offset
        else:
            pos[4] = pos[4] + perp_x * perp_proj
            pos[5] = pos[5] + perp_y * perp_proj

    def _move_vertex_handle(
        self,
        pos: list[float],
        ost_dx: float,
        ost_dy: float,
        handle_idx: int,
        corner_count: int,
    ) -> None:
        n_pairs = len(pos) // 2
        if n_pairs == 1:
            move_dx, move_dy = self._snapped_anchor_move(pos[0], pos[1], ost_dx, ost_dy)
            new_x, new_y = pos[0] + move_dx, pos[1] + move_dy
        else:
            new_x = self.snap_ost(pos[handle_idx * 2] + ost_dx)
            new_y = self.snap_ost(pos[handle_idx * 2 + 1] + ost_dy)
        if (
            n_pairs >= _LINE_ENDPOINT_COUNT
            and corner_count == 0
            and handle_idx < _LINE_ENDPOINT_COUNT
        ):
            other_idx = 1 - handle_idx
            ox, oy = pos[other_idx * 2], pos[other_idx * 2 + 1]
            new_x, new_y = self._snap_angle(ox, oy, new_x, new_y)
        elif corner_count > 0:
            prev_idx = (handle_idx - 1) % corner_count
            ox, oy = pos[prev_idx * 2], pos[prev_idx * 2 + 1]
            new_x, new_y = self._snap_angle(ox, oy, new_x, new_y)
        if (
            corner_count == 0
            and len(pos) >= _CURVED_POSITION_LENGTH
            and handle_idx < _LINE_ENDPOINT_COUNT
        ):
            _move_curved_line_endpoint(pos, handle_idx, new_x, new_y)
        else:
            pos[handle_idx * 2] = new_x
            pos[handle_idx * 2 + 1] = new_y

    def _constrained_edge_resize(
        self,
        pos: list[float],
        ost_dx: float,
        ost_dy: float,
        ci0: int,
        ci1: int,
        corner_count: int,
    ) -> list[float]:
        ex = pos[ci1 * 2] - pos[ci0 * 2]
        ey = pos[ci1 * 2 + 1] - pos[ci0 * 2 + 1]
        edge_len = math.hypot(ex, ey)
        if edge_len < _DEGENERATE_LENGTH_EPSILON:
            return pos
        nx = -ey / edge_len
        ny = ex / edge_len
        proj = ost_dx * nx + ost_dy * ny
        moved_c0x = pos[ci0 * 2] + nx * proj
        moved_c0y = pos[ci0 * 2 + 1] + ny * proj
        moved_c1x = pos[ci1 * 2] + nx * proj
        moved_c1y = pos[ci1 * 2 + 1] + ny * proj
        prev = (ci0 - 1) % corner_count
        nxt = (ci1 + 1) % corner_count
        new_c0 = _line_line_intersect(
            pos[prev * 2],
            pos[prev * 2 + 1],
            pos[ci0 * 2] - pos[prev * 2],
            pos[ci0 * 2 + 1] - pos[prev * 2 + 1],
            moved_c0x,
            moved_c0y,
            ex,
            ey,
        )
        new_c1 = _line_line_intersect(
            pos[nxt * 2],
            pos[nxt * 2 + 1],
            pos[ci1 * 2] - pos[nxt * 2],
            pos[ci1 * 2 + 1] - pos[nxt * 2 + 1],
            moved_c1x,
            moved_c1y,
            ex,
            ey,
        )
        for corner, moved in ((ci0, new_c0), (ci1, new_c1)):
            if moved:
                x, y = pos[corner * 2], pos[corner * 2 + 1]
                pos[corner * 2] = self._snap_if_moved(x, moved[0])
                pos[corner * 2 + 1] = self._snap_if_moved(y, moved[1])
        return pos

    def update_drag_handle_positions(
        self,
        new_pos: list[float],
        uid: str,
        scene_dx: float = 0.0,
        scene_dy: float = 0.0,
    ) -> None:
        cs = self._scene_builder.get_coordinate_system()
        ann = self._current_annotations.get(uid)
        is_ann = ann is not None and ann.is_interactive
        takeoff = None
        condition = None
        if not is_ann:
            takeoff = self._current_takeoffs.get(uid)
            if not takeoff:
                return
            condition = self._current_conditions.get(takeoff.condition_uid)
            if not condition:
                return
        if condition is not None and condition.is_attachment:
            if not self._attachment_position_valid(takeoff, new_pos):
                return
            self._drag_last_valid_new_pos = list(new_pos)
        if is_ann and ann.annotation_type not in ann.LINEAR_TYPES:
            self._update_ann_drag(ann, new_pos, uid, cs, scene_dx, scene_dy)
            return
        tx = cs.transform_vertices_to_2d(new_pos)
        if not tx or len(tx) < _POINT_COORDINATE_COUNT:
            return
        n_h = len(self._handle_infos)
        if not n_h:
            return
        is_curved_linear = (
            not is_ann
            and condition is not None
            and condition.is_linear
            and n_h >= _CURVED_LINE_HANDLE_COUNT
            and len(new_pos) >= _CURVED_POSITION_LENGTH
        )
        if is_ann or condition.is_linear:
            self._update_linear_drag_handles(
                new_pos, cs, tx, n_h, is_curved_linear=is_curved_linear
            )
        elif condition.is_area:
            self._update_area_drag_preview(uid, takeoff, condition, new_pos, tx, n_h)
        elif len(tx) >= _POINT_COORDINATE_COUNT and n_h >= 1:
            self._handle_infos[0].item.setPos(self._pt_to_scene(tx[0], tx[1]))
        if self._drag_handle_index >= 0 and len(tx) >= _TWO_POINT_POSITION_LENGTH:
            self._update_line_drag_path(
                ann if is_ann else None,
                condition,
                uid,
                new_pos,
                cs,
                tx,
                is_curved_linear=is_curved_linear,
            )
        is_body_move = self._drag_handle_index == -1 or (
            not is_ann
            and not condition.is_linear
            and not condition.is_area
            and self._drag_handle_index >= 0
        )
        if self._drag_item_orig_positions and is_body_move:
            self._move_dragged_body_items(
                uid, takeoff, condition, new_pos, cs, scene_dx, scene_dy
            )

    def _curved_control_vertices(self, new_pos: list[float], cs) -> list[float]:
        rx = list(new_pos[:6])
        rx[0], rx[1], rx[2], rx[3], rx[4], rx[5] = self._linear_geom.proc_curved_pos(
            new_pos, rx[0], rx[1], rx[2], rx[3], rx[4], rx[5]
        )
        return cs.transform_vertices_to_2d(rx)

    def _update_linear_drag_handles(
        self,
        new_pos: list[float],
        cs,
        tx: list[float],
        n_h: int,
        *,
        is_curved_linear: bool,
    ) -> None:
        if len(tx) >= _TWO_POINT_POSITION_LENGTH and n_h >= _LINE_ENDPOINT_COUNT:
            self._handle_infos[0].item.setPos(self._pt_to_scene(tx[0], tx[1]))
            self._handle_infos[1].item.setPos(self._pt_to_scene(tx[2], tx[3]))
        if is_curved_linear and len(new_pos) >= _CURVED_POSITION_LENGTH:
            ctrl_tx = self._curved_control_vertices(new_pos, cs)
            if len(ctrl_tx) >= _CURVED_POSITION_LENGTH:
                self._handle_infos[2].item.setPos(
                    self._pt_to_scene(ctrl_tx[4], ctrl_tx[5])
                )

    def _set_area_drag_handle_positions(
        self, area_pts: list[tuple[float, float]], n_h: int
    ) -> None:
        n = len(area_pts)
        for i in range(min(n, n_h)):
            self._handle_infos[i].item.setPos(
                self._pt_to_scene(area_pts[i][0], area_pts[i][1])
            )
        for i in range(n):
            mid_i = n + i
            if mid_i < n_h:
                p1, p2 = area_pts[i], area_pts[(i + 1) % n]
                mx, my = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
                self._handle_infos[mid_i].item.setPos(self._pt_to_scene(mx, my))

    def _update_area_drag_preview(
        self,
        uid: str,
        takeoff,
        condition,
        new_pos: list[float],
        tx: list[float],
        n_h: int,
    ) -> None:
        area_pts: list[tuple[float, float]] = [
            (tx[i], tx[i + 1]) for i in range(0, len(tx) - 1, 2)
        ]
        is_area_vertex_drag = (
            self._drag_handle_index >= 0 and len(tx) >= _MIN_AREA_POSITION_LENGTH
        )
        area_valid = True
        if is_area_vertex_drag:
            area_valid = self._polygon_edit_geometry_valid(new_pos, area_pts)
        if area_valid and takeoff.is_hole:
            area_valid = self._validate_hole_position(takeoff, new_pos)
        if area_valid and is_area_vertex_drag:
            area_valid = self._validate_parent_contains_holes(uid, new_pos)
        if not area_valid:
            return
        self._set_area_drag_handle_positions(area_pts, n_h)
        self._drag_last_valid_new_pos = list(new_pos)
        if is_area_vertex_drag:
            self._refresh_area_quantity_text(
                takeoff.parent_uid if takeoff.is_hole else uid, {uid: new_pos}
            )
            self._apply_area_vertex_drag_path(uid, takeoff, condition, area_pts)

    def _refresh_area_quantity_text(
        self, area_uid: str, positions: dict[str, list[float]]
    ) -> None:
        area = self._current_takeoffs.get(area_uid)
        condition = self._current_conditions.get(area.condition_uid) if area else None
        if condition is None or not (condition.is_area and condition.display_dimension):
            return
        label = self._condition_label_text_item(area_uid, _QUANTITY_LABEL_KIND)
        if label is None:
            return
        family = [
            replace(takeoff, position=positions.get(takeoff.uid, takeoff.position))
            for takeoff in self._current_takeoffs.values()
            if area_uid in (takeoff.uid, takeoff.parent_uid)
        ]
        plain_condition = replace(condition, pattern=pattern_values.SOLID, grid=False)
        scene = QGraphicsScene()
        _items, drawn = self._scene_builder.add_takeoff_overlays(
            scene,
            family,
            {**self._current_conditions, condition.uid: plain_condition},
            self._current_color_map,
            {},
            inactive_object_color=self._inactive_object_color,
        )
        label.setPlainText(
            next(
                (
                    item.toPlainText()
                    for item in drawn.get(area_uid, [])
                    if item.data(3) == _QUANTITY_LABEL_KIND
                ),
                "",
            )
        )

    def _apply_area_vertex_drag_path(
        self,
        uid: str,
        takeoff,
        condition,
        area_pts: list[tuple[float, float]],
    ) -> None:
        new_path = QPainterPath()
        new_path.moveTo(area_pts[0][0], area_pts[0][1])
        for px, py in area_pts[1:]:
            new_path.lineTo(px, py)
        new_path.closeSubpath()
        items_for_uid = self._uid_to_items.get(uid, [])
        if items_for_uid and isinstance(items_for_uid[0], QGraphicsPathItem):
            if takeoff.is_hole:
                self._apply_hole_cutout_preview_style(uid, items_for_uid[0], new_path)
            else:
                items_for_uid[0].setPos(0.0, 0.0)
                items_for_uid[0].setPath(new_path)
                self._refresh_takeoff_pattern_preview(
                    uid, items_for_uid[0], new_path, condition
                )
        if takeoff.is_hole:
            self._update_parent_hole_path(takeoff.parent_uid, uid, new_path)
        elif self._has_child_holes(uid):
            self._rebuild_parent_with_holes(uid, new_path)
        else:
            self._refresh_condition_text_labels_for_takeoff(uid)

    def _update_line_drag_path(
        self,
        ann,
        condition,
        uid: str,
        new_pos: list[float],
        cs,
        tx: list[float],
        *,
        is_curved_linear: bool,
    ) -> None:
        items_for_uid = self._uid_to_items.get(uid, [])
        path_item = (
            items_for_uid[0]
            if items_for_uid and isinstance(items_for_uid[0], QGraphicsPathItem)
            else None
        )
        if path_item is None:
            return
        if ann is not None:
            if ann.is_dimension:
                self._update_dimension_preview_items(ann, uid, new_pos, cs)
            else:
                path_item.setPos(0.0, 0.0)
                path_item.setPath(_annotation_line_preview_path(ann, tx))
        elif condition.is_linear:
            self._update_linear_takeoff_drag_path(
                condition,
                uid,
                new_pos,
                cs,
                tx,
                path_item,
                is_curved_linear=is_curved_linear,
            )

    def _update_linear_takeoff_drag_path(
        self,
        condition,
        uid: str,
        new_pos: list[float],
        cs,
        tx: list[float],
        path_item,
        *,
        is_curved_linear: bool,
    ) -> None:
        x1, y1, x2, y2 = tx[0], tx[1], tx[2], tx[3]
        thickness_ost = condition.thickness or 1.0
        thickness_px = max(
            cs.ost_to_screen_pixels(thickness_ost),
            MINIMUM_RENDERED_LINEAR_THICKNESS,
        )
        new_path = None
        if is_curved_linear and len(new_pos) >= _CURVED_POSITION_LENGTH:
            new_path = self._curved_linear_drag_path(new_pos, cs, thickness_px)
        if new_path is None:
            new_path = self._straight_linear_drag_path(x1, y1, x2, y2, thickness_px)
        if new_path is not None:
            path_item.setPos(0.0, 0.0)
            path_item.setPath(new_path)
            pattern_angle = compute_line_angle(x1, y1, x2, y2)
            self._refresh_takeoff_pattern_preview(
                uid, path_item, new_path, condition, pattern_angle
            )
            self._refresh_condition_text_labels_for_takeoff(uid)

    def _curved_linear_drag_path(
        self, new_pos: list[float], cs, thickness_px: float
    ) -> QPainterPath | None:
        ctrl_tx = self._curved_control_vertices(new_pos, cs)
        if len(ctrl_tx) < _CURVED_POSITION_LENGTH:
            return None
        cx1, cy1 = ctrl_tx[0], ctrl_tx[1]
        cx2, cy2 = ctrl_tx[2], ctrl_tx[3]
        ccx, ccy = ctrl_tx[4], ctrl_tx[5]
        curve_pts = self._linear_geom.gen_curve_pts(cx1, cy1, cx2, cy2, ccx, ccy, 24)
        if len(curve_pts) < _MIN_CURVE_POINTS:
            return None
        inner, outer = self._linear_geom.gen_thick_curve_offsets(
            curve_pts, thickness_px
        )
        new_path = QPainterPath()
        new_path.moveTo(inner[0][0], inner[0][1])
        for px, py in inner[1:]:
            new_path.lineTo(px, py)
        for px, py in reversed(outer):
            new_path.lineTo(px, py)
        new_path.closeSubpath()
        return new_path

    def _straight_linear_drag_path(
        self, x1: float, y1: float, x2: float, y2: float, thickness_px: float
    ) -> QPainterPath | None:
        seg_len = self._linear_geom.calc_chord_length(x1, y1, x2, y2)
        if seg_len < _MIN_SEGMENT_LENGTH:
            return None
        ddx = (x2 - x1) / seg_len
        ddy = (y2 - y1) / seg_len
        ox = -ddy * thickness_px / 2
        oy = ddx * thickness_px / 2
        new_path = QPainterPath()
        new_path.moveTo(x1 + ox, y1 + oy)
        new_path.lineTo(x1 - ox, y1 - oy)
        new_path.lineTo(x2 - ox, y2 - oy)
        new_path.lineTo(x2 + ox, y2 + oy)
        new_path.closeSubpath()
        return new_path

    def _move_dragged_body_items(
        self,
        uid: str,
        takeoff,
        condition,
        new_pos: list[float],
        cs,
        scene_dx: float,
        scene_dy: float,
    ) -> None:
        use_pos = self._drag_last_valid_new_pos or new_pos
        if (
            self._drag_orig_position
            and len(use_pos) >= _POINT_COORDINATE_COUNT
            and len(self._drag_orig_position) >= _POINT_COORDINATE_COUNT
        ):
            ost_dx = use_pos[0] - self._drag_orig_position[0]
            ost_dy = use_pos[1] - self._drag_orig_position[1]
            sdx, sdy = self.ost_to_scene_delta(ost_dx, ost_dy)
        else:
            sdx, sdy = scene_dx, scene_dy
        delta = QtCore.QPointF(sdx, sdy)
        for moved_uid in (uid, *self._drag_child_uids):
            for item in self._uid_to_items.get(moved_uid, []):
                orig = self._drag_item_orig_positions.get(id(item))
                if orig is not None:
                    item.setPos(orig + delta)
        if (
            condition is not None
            and condition.is_area
            and takeoff.is_hole
            and self._drag_last_valid_new_pos
        ):
            hole_tx = cs.transform_vertices_to_2d(use_pos)
            moved_hole_path = QPainterPath()
            moved_hole_path.moveTo(hole_tx[0], hole_tx[1])
            for hi in range(2, len(hole_tx) - 1, 2):
                moved_hole_path.lineTo(hole_tx[hi], hole_tx[hi + 1])
            moved_hole_path.closeSubpath()
            self._update_parent_hole_path(takeoff.parent_uid, uid, moved_hole_path)

    def _update_ann_drag(self, ann, new_pos, uid, cs, scene_dx, scene_dy):
        atype = ann.annotation_type
        n_h = len(self._handle_infos)
        is_body = self._drag_handle_index == -1
        if atype in (
            ANNOTATION_TYPE_TEXT,
            ANNOTATION_TYPE_RECT,
            ANNOTATION_TYPE_OVAL,
            ANNOTATION_TYPE_HIGHLIGHT,
            ANNOTATION_TYPE_NAMED_VIEW,
        ):
            if not is_body:
                self._update_ann_box_drag(ann, new_pos, uid, cs, n_h)
        elif (
            atype in (ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD)
            and len(new_pos) >= _TWO_POINT_POSITION_LENGTH
        ) and not self._update_ann_area_drag(
            atype, new_pos, uid, cs, n_h, is_body=is_body
        ):
            return
        if is_body and self._drag_item_orig_positions:
            self._move_ann_body_items(ann, new_pos, uid, scene_dx, scene_dy)
        self._drag_last_valid_new_pos = list(new_pos)

    def _update_ann_box_drag(self, ann, new_pos, uid, cs, n_h):
        atype = ann.annotation_type
        turn = annotation_box_turn(ann, new_pos if ann.is_text else ann.position)
        box_pos = new_pos
        if turn.degrees:
            box_pos = turn_annotation_box(ann, new_pos, turn, -turn.degrees)
            turn = BoxTurn(
                turn.degrees, *cs.transform_to_2d(turn.center_x, turn.center_y)
            )
        if atype == ANNOTATION_TYPE_TEXT and len(new_pos) >= _TEXT_BOX_POSITION_LENGTH:
            cx, cy, w, h = box_pos[:4]
            bx1, by1, bx2, by2 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
        elif len(new_pos) >= _TWO_POINT_POSITION_LENGTH:
            n_pairs = len(box_pos) // 2
            xs = [box_pos[i * 2] for i in range(n_pairs)]
            ys = [box_pos[i * 2 + 1] for i in range(n_pairs)]
            bx1, by1, bx2, by2 = min(xs), min(ys), max(xs), max(ys)
        else:
            bx1 = by1 = bx2 = by2 = 0
        if n_h >= _BOX_CORNER_COUNT:
            self._update_bbox_handles(cs, bx1, by1, bx2, by2, n_h, turn)
            self._update_annotation_selection_outline_from_box(
                uid, cs, bx1, by1, bx2, by2, turn
            )
        tx = cs.transform_vertices_to_2d([bx1, by1, bx2, by2])
        highlight_points = None
        if atype == ANNOTATION_TYPE_HIGHLIGHT:
            highlight_tx = cs.transform_vertices_to_2d(
                highlight_position_coordinates(new_pos)
            )
            highlight_points = [
                (highlight_tx[index], highlight_tx[index + 1])
                for index in range(0, len(highlight_tx) - 1, 2)
            ]
        self._rebuild_ann_shape_path(
            atype,
            uid,
            tx[0],
            tx[1],
            tx[2],
            tx[3],
            highlight_points,
            turn,
        )

    def _update_ann_area_drag(self, atype, new_pos, uid, cs, n_h, *, is_body):
        tx = cs.transform_vertices_to_2d(new_pos)
        area_pts = [(tx[i], tx[i + 1]) for i in range(0, len(tx) - 1, 2)]
        is_vertex_drag = (
            self._drag_handle_index >= 0 and len(area_pts) >= _MIN_POLYGON_POINTS
        )
        if is_vertex_drag and not self._polygon_edit_geometry_valid(new_pos, area_pts):
            return False
        if n_h >= len(area_pts):
            self._set_area_drag_handle_positions(area_pts, n_h)
        if not is_body:
            new_path = self._build_area_annotation_path(atype, area_pts)
            items = self._uid_to_items.get(uid, [])
            if items and isinstance(items[0], QGraphicsPathItem):
                items[0].setPos(0.0, 0.0)
                items[0].setPath(new_path)
        return True

    def _move_ann_body_items(self, ann, new_pos, uid, scene_dx, scene_dy):
        orig = self._drag_orig_position
        start = 1 if ann.is_ink and len(new_pos) % 2 == 1 else 0
        if orig and len(new_pos) >= start + 2 and len(orig) >= start + 2:
            ost_dx = new_pos[start] - orig[start]
            ost_dy = new_pos[start + 1] - orig[start + 1]
            sdx, sdy = self.ost_to_scene_delta(ost_dx, ost_dy)
        else:
            sdx, sdy = scene_dx, scene_dy
        delta = QPointF(sdx, sdy)
        for item in self._uid_to_items.get(uid, []):
            orig_p = self._drag_item_orig_positions.get(id(item))
            if orig_p is not None:
                item.setPos(orig_p + delta)
        for item in self._selection_items:
            orig_p = self._drag_item_orig_positions.get(id(item))
            if orig_p is not None:
                item.setPos(orig_p + delta)

    def _box_corners_in_scene(self, cs, ox1, oy1, ox2, oy2, turn) -> list:
        corners_ost = [ox1, oy1, ox2, oy1, ox2, oy2, ox1, oy2]
        tx = cs.transform_vertices_to_2d(corners_ost)
        transform = turn.transform()
        return [
            self._pt_to_scene(*transform.map(tx[i], tx[i + 1]))
            for i in range(0, len(tx), 2)
        ]

    def _update_bbox_handles(self, cs, ox1, oy1, ox2, oy2, n_h, turn=_NO_TURN):
        pts = self._box_corners_in_scene(cs, ox1, oy1, ox2, oy2, turn)
        n = len(pts)
        for i in range(min(n, n_h)):
            self._handle_infos[i].item.setPos(pts[i])
        for i in range(n):
            mid_i = n + i
            if mid_i < n_h:
                p1, p2 = pts[i], pts[(i + 1) % n]
                self._handle_infos[mid_i].item.setPos(
                    type(p1)((p1.x() + p2.x()) / 2, (p1.y() + p2.y()) / 2)
                )

    def _update_annotation_selection_outline_from_box(
        self,
        uid: str,
        cs,
        ox1: float,
        oy1: float,
        ox2: float,
        oy2: float,
        turn: BoxTurn = _NO_TURN,
    ) -> None:
        pts = self._box_corners_in_scene(cs, ox1, oy1, ox2, oy2, turn)
        if len(pts) < _BOX_CORNER_COUNT:
            return
        polygon = QPolygonF(pts)
        for item in self._selection_items:
            if isinstance(item, QGraphicsPolygonItem) and item.data(0) == uid:
                item.setPolygon(polygon)
                return

    def _rebuild_ann_shape_path(
        self, atype, uid, x1, y1, x2, y2, highlight_points=None, turn=_NO_TURN
    ):
        items = self._uid_to_items.get(uid, [])
        if not items:
            return
        main = items[0]
        rect = QRectF(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
        if isinstance(main, QGraphicsPathItem):
            if atype == ANNOTATION_TYPE_HIGHLIGHT:
                new_path = build_highlight_path(
                    highlight_points or [(x1, y1), (x2, y2)]
                )
            else:
                new_path = QPainterPath()
            if atype == ANNOTATION_TYPE_OVAL:
                main.setRotation(turn.degrees)
                new_path.addEllipse(rect)
            elif atype != ANNOTATION_TYPE_HIGHLIGHT:
                new_path.addRect(rect)
                new_path = turn.transform().map(new_path)
            main.setPos(0.0, 0.0)
            main.setPath(new_path)
            return
        if isinstance(main, QGraphicsRectItem):
            old_top_left = main.mapToScene(main.rect().topLeft())
            main.setPos(0.0, 0.0)
            main.setRect(rect)
            moved = main.mapToScene(rect.topLeft()) - old_top_left
            for follow in items[1:]:
                follow.setPos(follow.pos() + moved)
            return
        if isinstance(main, QGraphicsTextItem):
            main.setPos(rect.topLeft())
            main.setRotation(turn.degrees)
            main.setTransformOriginPoint(rect.width() / 2.0, rect.height() / 2.0)
            main.setTextWidth(rect.width())
            if isinstance(main, ClippedTextGraphicsItem):
                main.set_clip_rect(QRectF(0.0, 0.0, rect.width(), rect.height()))
            set_text_layout(main)
            place_text_on_page(main, self._current_page_transform())

    def _update_parent_hole_path(
        self, parent_uid: str, dragged_hole_uid: str, new_hole_path: QPainterPath
    ) -> None:
        parent = self._current_takeoffs.get(parent_uid)
        if not parent:
            return
        cs = self._scene_builder.get_coordinate_system()
        parent_pos = cs.parse_position(parent.position)
        if not parent_pos or len(parent_pos) < _MIN_AREA_POSITION_LENGTH:
            return
        parent_tx = cs.transform_vertices_to_2d(parent_pos)
        combined = QPainterPath()
        combined.moveTo(parent_tx[0], parent_tx[1])
        for i in range(2, len(parent_tx) - 1, 2):
            combined.lineTo(parent_tx[i], parent_tx[i + 1])
        combined.closeSubpath()
        for child in self._current_takeoffs.values():
            if child.parent_uid != parent_uid:
                continue
            if child.uid == dragged_hole_uid:
                combined = combined.subtracted(new_hole_path)
            else:
                child_pos = cs.parse_position(child.position)
                if child_pos and len(child_pos) >= _MIN_AREA_POSITION_LENGTH:
                    child_tx = cs.transform_vertices_to_2d(child_pos)
                    child_path = QPainterPath()
                    child_path.moveTo(child_tx[0], child_tx[1])
                    for i in range(2, len(child_tx) - 1, 2):
                        child_path.lineTo(child_tx[i], child_tx[i + 1])
                    child_path.closeSubpath()
                    combined = combined.subtracted(child_path)
        parent_items = self._uid_to_items.get(parent_uid, [])
        for item in parent_items:
            if isinstance(item, QGraphicsPathItem):
                item.setPos(0.0, 0.0)
                item.setPath(combined)
                parent_condition = self._current_conditions.get(parent.condition_uid)
                if parent_condition is not None:
                    self._refresh_takeoff_pattern_preview(
                        parent_uid, item, combined, parent_condition
                    )
                self._refresh_condition_text_labels_for_takeoff(parent_uid)
                break

    def _has_child_holes(self, parent_uid: str) -> bool:
        return any(t.parent_uid == parent_uid for t in self._current_takeoffs.values())

    def _rebuild_parent_with_holes(
        self, parent_uid: str, parent_path: QPainterPath
    ) -> None:
        cs = self._scene_builder.get_coordinate_system()
        combined = QPainterPath(parent_path)
        for child in self._current_takeoffs.values():
            if child.parent_uid != parent_uid:
                continue
            child_pos = cs.parse_position(child.position)
            if child_pos and len(child_pos) >= _MIN_AREA_POSITION_LENGTH:
                child_tx = cs.transform_vertices_to_2d(child_pos)
                child_path = QPainterPath()
                child_path.moveTo(child_tx[0], child_tx[1])
                for i in range(2, len(child_tx) - 1, 2):
                    child_path.lineTo(child_tx[i], child_tx[i + 1])
                child_path.closeSubpath()
                combined = combined.subtracted(child_path)
        parent_items = self._uid_to_items.get(parent_uid, [])
        for item in parent_items:
            if isinstance(item, QGraphicsPathItem):
                item.setPos(0.0, 0.0)
                item.setPath(combined)
                parent = self._current_takeoffs.get(parent_uid)
                parent_condition = (
                    self._current_conditions.get(parent.condition_uid)
                    if parent
                    else None
                )
                if parent_condition is not None:
                    self._refresh_takeoff_pattern_preview(
                        parent_uid, item, combined, parent_condition
                    )
                self._refresh_condition_text_labels_for_takeoff(parent_uid)
                break

    def _attachment_position_valid(
        self,
        takeoff,
        position: list[float],
        parent_position=None,
        takeoff_positions=None,
        rotation=None,
    ) -> bool:
        parent = self._current_takeoffs.get(takeoff.parent_uid)
        if parent is None or parent.page_uid != takeoff.page_uid:
            return False
        parent_condition = self._current_conditions.get(parent.condition_uid)
        condition = self._current_conditions.get(takeoff.condition_uid)
        if (
            parent_condition is None
            or not parent_condition.is_area
            or parent.is_hole
            or condition is None
            or not condition.is_attachment
        ):
            return False
        cs = self._scene_builder.get_coordinate_system()
        parent_pos = cs.parse_position(
            parent.position if parent_position is None else parent_position
        )
        position_overrides = takeoff_positions or {}
        backout_positions = (
            position_overrides.get(child.uid, child.position)
            for child in self._current_takeoffs.values()
            if child.parent_uid == parent.uid
            and (child_condition := self._current_conditions.get(child.condition_uid))
            is not None
            and child_condition.is_area
        )
        return attachment_fits_area(
            cs,
            condition,
            position,
            takeoff.rotation if rotation is None else rotation,
            parent_pos,
            backout_positions,
        )

    def _backout_overlaps_attachment(
        self, parent_uid: str, backout_path: QPainterPath, moved_uids=frozenset()
    ) -> bool:
        cs = self._scene_builder.get_coordinate_system()
        return any(
            child.parent_uid == parent_uid
            and child.uid not in moved_uids
            and (condition := self._current_conditions.get(child.condition_uid))
            is not None
            and attachment_overlaps_path(
                cs, condition, child.position, child.rotation, backout_path
            )
            for child in self._current_takeoffs.values()
        )

    def _takeoff_children_valid_for_geometry_changes(
        self,
        position_overrides: dict,
        rotation_overrides=None,
    ) -> bool:
        rotation_overrides = rotation_overrides or {}
        affected_parent_uids = set()
        moved_uids = position_overrides.keys() | rotation_overrides.keys()
        moved_backout_parent_uids = set()
        for uid in moved_uids:
            takeoff = self._current_takeoffs.get(uid)
            if takeoff is None:
                continue
            condition = self._current_conditions.get(takeoff.condition_uid)
            if condition is None:
                continue
            if (
                condition.is_attachment or (condition.is_area and takeoff.is_hole)
            ) and takeoff.is_hole:
                affected_parent_uids.add(takeoff.parent_uid)
            if condition.is_area:
                affected_parent_uids.add(takeoff.uid)
                if takeoff.is_hole and takeoff.parent_uid not in moved_uids:
                    moved_backout_parent_uids.add(takeoff.parent_uid)
        if not affected_parent_uids:
            return True
        cs = self._scene_builder.get_coordinate_system()
        sibling_outlines: dict[str, list[tuple[PlanOutline, bool]]] = {}
        for child in self._current_takeoffs.values():
            if child.parent_uid not in affected_parent_uids:
                continue
            condition = self._current_conditions.get(child.condition_uid)
            if condition is None:
                return False
            parent = self._current_takeoffs.get(child.parent_uid)
            parent_condition = (
                self._current_conditions.get(parent.condition_uid) if parent else None
            )
            if (
                parent is None
                or parent.page_uid != child.page_uid
                or (parent_condition is None or not parent_condition.is_area)
            ):
                return False
            is_backout_move = parent.uid in moved_backout_parent_uids
            is_checked = child.uid in moved_uids or not is_backout_move
            if condition.is_area:
                position = position_overrides.get(child.uid, child.position)
                child_path = position_polygon_path(cs, position)
                if child_path.isEmpty() and not is_checked:
                    continue
                parent_path = position_polygon_path(
                    cs, position_overrides.get(parent.uid, parent.position)
                )
                if is_checked and not path_is_inside(child_path, parent_path):
                    return False
                if (
                    is_checked
                    and is_backout_move
                    and self._backout_overlaps_attachment(
                        parent.uid, child_path, moved_uids
                    )
                ):
                    return False
                outline = PlanOutline(cs.transform_vertices_to_2d(position))
                siblings = sibling_outlines.setdefault(parent.uid, [])
                if any(
                    (is_checked or is_sibling_checked) and outline.overlaps(sibling)
                    for sibling, is_sibling_checked in siblings
                ):
                    return False
                siblings.append((outline, is_checked))
                continue
            if (
                condition.is_attachment
                and is_checked
                and not self._attachment_position_valid(
                    child,
                    position_overrides.get(child.uid, child.position),
                    position_overrides.get(child.parent_uid),
                    takeoff_positions=position_overrides,
                    rotation=rotation_overrides.get(child.uid, child.rotation),
                )
            ):
                return False
        return True

    def _validate_parent_contains_holes(
        self, parent_uid: str, new_parent_pos: list[float]
    ) -> bool:
        cs = self._scene_builder.get_coordinate_system()
        parent_path = position_polygon_path(cs, new_parent_pos)
        for child in self._current_takeoffs.values():
            if child.parent_uid != parent_uid:
                continue
            condition = self._current_conditions.get(child.condition_uid)
            if condition is not None and condition.is_attachment:
                if not self._attachment_position_valid(
                    child, child.position, new_parent_pos
                ):
                    return False
                continue
            if condition is None or not condition.is_area:
                continue
            child_pos = cs.parse_position(child.position)
            if not child_pos or len(child_pos) < _MIN_AREA_POSITION_LENGTH:
                continue
            child_path = position_polygon_path(cs, child_pos)
            if not path_is_inside(child_path, parent_path):
                return False
        return True

    def _validate_hole_position(
        self,
        takeoff,
        new_pos: list[float],
    ) -> bool:
        cs = self._scene_builder.get_coordinate_system()
        parent = self._current_takeoffs.get(takeoff.parent_uid)
        if not parent:
            return False
        parent_pos = cs.parse_position(parent.position)
        if not parent_pos or len(parent_pos) < _MIN_AREA_POSITION_LENGTH:
            return False
        parent_path = position_polygon_path(cs, parent_pos)
        new_hole_path = position_polygon_path(cs, new_pos)
        if not path_is_inside(new_hole_path, parent_path):
            return False
        if self._backout_overlaps_attachment(takeoff.parent_uid, new_hole_path):
            return False
        new_outline = PlanOutline(cs.transform_vertices_to_2d(new_pos))
        for sibling in self._current_takeoffs.values():
            if sibling.parent_uid != takeoff.parent_uid:
                continue
            if sibling.uid == takeoff.uid:
                continue
            sibling_condition = self._current_conditions.get(sibling.condition_uid)
            if sibling_condition is None or not sibling_condition.is_area:
                continue
            sib_pos = cs.parse_position(sibling.position)
            if not sib_pos or len(sib_pos) < _MIN_AREA_POSITION_LENGTH:
                continue
            if new_outline.overlaps(PlanOutline(cs.transform_vertices_to_2d(sib_pos))):
                return False
        return True
