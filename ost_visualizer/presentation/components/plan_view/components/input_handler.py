import math
from collections.abc import Callable
from dataclasses import dataclass, replace

from PySide6 import QtCore
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import (
    QColor,
    QCursor,
    QMouseEvent,
    QPainterPath,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QGraphicsPathItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsTextItem,
    QMenu,
    QRubberBand,
)
from shiboken6 import isValid

from .....domain.entities.annotation import (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CALLOUT,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
)
from .....domain.entities.config import Config
from .....domain.services.takeoff_domain_service import (
    expand_takeoff_uids_with_descendants,
)
from ....actions.action_ids import (
    ACTION_ASSIGN_AREA,
    ACTION_DELETE,
    ACTION_SHOW_ORIGINAL_IMAGE,
    ACTION_SHOW_OVERLAY_IMAGE,
)
from ....config import RIGHT_CLICK_CONTEXT_MENU_MAX_MS
from ....errors import unknown_takeoff_transform
from ....managers.context_menu_manager import ContextMenuManager
from ....managers.shortcut_registry import (
    KEY_APPLY_OVERLAY_ALIGNMENT,
    KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD,
    KEY_CANCEL,
    KEY_COPY,
    KEY_DELETE_SELECTION,
    KEY_DUPLICATE,
    KEY_NUDGE_DOWN,
    KEY_NUDGE_LEFT,
    KEY_NUDGE_RIGHT,
    KEY_NUDGE_UP,
    KEY_PASTE,
    KEY_REDO,
    KEY_REMOVE_ALIGNMENT_POINT,
    KEY_ROTATE,
    KEY_SELECT_ALL,
    KEY_UNDO,
    KEY_ZOOM_MODIFIER,
    NUDGE_KEYS,
)
from ....modes.cursor import (
    CURSOR_MODE_ALIGN_OVERLAY,
    CURSOR_MODE_ANNOTATION_PLACE,
    CURSOR_MODE_MOVE_OVERLAY,
    CURSOR_MODE_MOVE_OVERLAY_HANDLE,
    CURSOR_MODE_PAN,
    CURSOR_MODE_PASTE_BACKOUT,
    CURSOR_MODE_PLACE,
    CURSOR_MODE_ROTATE,
    CURSOR_MODE_SELECT,
    CURSOR_MODE_SLOPE_ROTATE,
    CURSOR_MODE_ZOOM,
    EDITING_CURSOR_MODES,
)
from ....texts import (
    INPUT_HANDLER_ACTION_ADD_CONTROL_POINT,
    INPUT_HANDLER_ACTION_ASSIGN_TO_CURRENT_AREA,
    INPUT_HANDLER_ACTION_COPY,
    INPUT_HANDLER_ACTION_COUNT_AS_NEGATIVE_QUANTITY,
    INPUT_HANDLER_ACTION_SET_AS_CURVED_SEGMENT,
    INPUT_HANDLER_ACTION_SUBTRACT_CONTROL_POINT,
    INPUT_HANDLER_LABEL_DELETE,
    INPUT_HANDLER_LABEL_PASTE,
)
from ....utils.overlay_context_menu import resolve_overlay_menu_action
from ....utils.qt_lifecycle import exec_transient_menu
from ....utils.view_context_menu import (
    SelectedTakeoffContextState,
    add_common_context_submenus,
    add_context_clipboard_actions,
    add_context_command,
    add_context_page_actions,
    add_reassign_condition_submenu,
    add_selected_annotation_style_actions,
    build_selected_annotation_style_context_state,
    build_selected_takeoff_context_state,
    context_command_state,
)
from ....visualization.core.geometry.takeoff_geometry import (
    MINIMUM_RENDERED_LINEAR_THICKNESS,
    MINIMUM_RENDERED_POINT_TAKEOFF_SIZE,
    compute_takeoff_footprint_bounds,
    mirror_point_takeoff_rotation,
)
from .geometry_utils import (
    annotation_box_turn,
    mirror_position_coords,
    polygon_centroid,
    polygon_is_valid,
    rotate_points_around,
    rotate_position_coords,
    turn_annotation_box,
)
from .graphics_items import (
    DIMENSION_LABEL_ITEM_KIND,
    PAGE_TEXT_LAYOUT_DATA,
    ClippedTextGraphicsItem,
    TextTurnPreview,
    is_mirrored,
)

_TWO_POINT_POSITION_LENGTH = 4
_TEXT_BOX_POSITION_LENGTH = 4
_TEXT_POSITION_WITH_ROTATION_LENGTH = 5
_SELECT_BAND_DRAG_THRESHOLD_PX = 5
_ROTATION_EPSILON_DEG = 1e-9
_MIN_SELECT_BAND_SIZE_PX = 2
_MIN_ZOOM_BAND_SIZE_PX = 5
_POINT_COORDINATE_COUNT = 2
_MIN_BOX_EXTENT = 1e-9
_BOTTOM_RIGHT_HANDLE = 2
_BOTTOM_LEFT_HANDLE = 3
_BOTTOM_EDGE = 2
_LEFT_EDGE = 3
_MIN_AREA_POSITION_LENGTH = 6
_MIN_POLYGON_POINTS = 3
_ROTATE_HANDLE_HIT_RADIUS_PX = 16


def _ink_strip_prefix(pos: list[float]) -> list[float]:
    start = 1 if len(pos) % 2 == 1 else 0
    return list(pos[start:])


def _ink_add_prefix(
    coords: list[float], orig_pos: list[float], snapped_deg: float = 0.0
) -> list[float]:
    delta_rad = math.radians(snapped_deg)
    has_prefix = len(orig_pos) % 2 == 1
    if has_prefix:
        return [orig_pos[0] + delta_rad, *coords]
    return [delta_rad, *coords]


def _update_ann_trailing_rotation(pos: list[float], snapped_deg: float) -> None:
    delta_rad = math.radians(snapped_deg)
    if len(pos) % 2 == 1:
        pos[-1] = pos[-1] + delta_rad
    else:
        pos.append(delta_rad)


def _rotate_compact_box_annotation(
    orig_pos: list[float], snapped_deg: float, cx: float, cy: float
) -> list[float] | None:
    n_coords = len(orig_pos) - 1 if len(orig_pos) % 2 == 1 else len(orig_pos)
    if n_coords != _TWO_POINT_POSITION_LENGTH:
        return None
    x1, y1, x2, y2 = orig_pos[:4]
    corners = [x2, y2, x1, y1, x2, y1, x1, y2]
    existing_rad = orig_pos[4] if len(orig_pos) % 2 == 1 else 0.0
    if existing_rad:
        corners = rotate_points_around(
            corners,
            math.degrees(existing_rad),
            (x1 + x2) / 2.0,
            (y1 + y2) / 2.0,
        )
    rotated = rotate_points_around(corners, snapped_deg, cx, cy)
    rotated.append(existing_rad + math.radians(snapped_deg))
    return rotated


def _rotate_annotation(
    ann, orig_pos: list[float], snapped_deg: float, cx: float, cy: float
) -> list[float]:
    if (ann.is_text or ann.annotation_type == ANNOTATION_TYPE_CALLOUT) and len(
        orig_pos
    ) >= _TEXT_BOX_POSITION_LENGTH:
        new_pos = list(orig_pos)
        new_pos[0], new_pos[1] = rotate_points_around(
            orig_pos[:2], snapped_deg, cx, cy
        )[:2]
        delta_rad = math.radians(snapped_deg)
        existing_rot = (
            orig_pos[4] if len(orig_pos) >= _TEXT_POSITION_WITH_ROTATION_LENGTH else 0.0
        )
        new_pos[4:5] = [existing_rot + delta_rad]
        return new_pos
    if ann.is_ink:
        coords = _ink_strip_prefix(orig_pos)
        rotated = rotate_points_around(coords, snapped_deg, cx, cy)
        return _ink_add_prefix(rotated, orig_pos, snapped_deg)
    if ann.annotation_type in (ANNOTATION_TYPE_RECT, ANNOTATION_TYPE_HIGHLIGHT):
        rotated_box = _rotate_compact_box_annotation(orig_pos, snapped_deg, cx, cy)
        if rotated_box is not None:
            return rotated_box
    new_pos = rotate_points_around(orig_pos, snapped_deg, cx, cy)
    if ann.annotation_type not in (
        ANNOTATION_TYPE_CLOUD,
        ANNOTATION_TYPE_POLYGON,
        ANNOTATION_TYPE_HOTLINK,
    ):
        _update_ann_trailing_rotation(new_pos, snapped_deg)
    return new_pos


_UNRESOLVED_CURSOR = object()


@dataclass(frozen=True)
class _DragRelease:
    new_pos: list[float]
    condition: object
    sdx: float
    sdy: float
    commit: object


@dataclass(frozen=True)
class _TakeoffContextActions:
    add_control_point: object
    subtract_control_point: object
    curved: object
    assign: object
    negative: object
    reassign_condition_menu: object


def _polygon_control_point_edited_position(target, raw_pos) -> list[float] | None:
    point_count = len(raw_pos) // 2
    if point_count < _MIN_POLYGON_POINTS or len(raw_pos) % 2 != 0:
        return None
    if target.kind == "edge":
        if target.insert_point is None or not (0 <= target.edge_index < point_count):
            return None
        insert_at = (target.edge_index + 1) * 2
        return [
            *raw_pos[:insert_at],
            float(target.insert_point[0]),
            float(target.insert_point[1]),
            *raw_pos[insert_at:],
        ]
    if target.kind == "vertex":
        if point_count <= _MIN_POLYGON_POINTS or not (
            0 <= target.vertex_index < point_count
        ):
            return None
        remove_at = target.vertex_index * 2
        return raw_pos[:remove_at] + raw_pos[remove_at + 2 :]
    return None


class InputHandlerMixin:
    _advanced_mouse_controls_enabled: bool = True
    _intelligent_paste_active: bool = False
    _use_full_window_crosshairs: bool = False
    _pdf_text_drag_anchor: tuple | None = None
    _editing_text_annotation_uid: str | None = None
    _drag_model_orig_position: list[float] | None = None
    _drag_position_before_edit_existed: bool = False

    def _request_crosshair_repaint(self) -> None:
        if not self._use_full_window_crosshairs:
            return
        viewport = self.viewport()
        if viewport is not None:
            viewport.update()

    def _advanced_mouse_controls_active(self) -> bool:
        return self._advanced_mouse_controls_enabled

    def apply_intelligent_paste_axis_snap(
        self, ost_dx: float, ost_dy: float
    ) -> tuple[float, float]:
        return ost_dx, ost_dy

    def begin_intelligent_paste_drag_if_pending(self, _drag_positions) -> bool:
        return False

    def request_geometry_edit_lease(self, _uids) -> bool:
        return True

    def finish_intelligent_paste_placement(self) -> None:
        pass

    def _on_selection_changed(self) -> None:
        pass

    def _leave_rotate_mode_for_selection_change(self) -> None:
        if (
            self._cursor_mode not in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
            or self._rotation_drag_active
        ):
            return
        self._remove_rotate_handle()
        self._apply_cursor_mode(CURSOR_MODE_SELECT)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)

    def _roping_item_selection_mode(self):
        if self._roping_selection_method == Config.ROPING_SELECTION_INCLUSIVE:
            return Qt.ItemSelectionMode.ContainsItemShape
        return Qt.ItemSelectionMode.IntersectsItemShape

    def _restore_drag_preview_positions(self) -> None:
        if (
            not self._drag_item_orig_positions
            and not self._drag_item_orig_paths
            and not self._drag_item_orig_text_states
            and not self._drag_uid_orig_items
        ):
            return
        uids = set()
        if self._drag_plan_item_uid:
            uids.add(self._drag_plan_item_uid)
        uids.update(self._drag_multi_orig_positions.keys())
        uids.update(self._drag_child_uids)
        uids.update(self._drag_uid_orig_items)
        for uid in uids:
            original_items = self._drag_uid_orig_items.get(uid)
            if original_items is not None:
                original_item_ids = {id(item) for item in original_items}
                for item in list(self._uid_to_items.get(uid, [])):
                    if id(item) not in original_item_ids:
                        if item.scene() is self._scene:
                            self._scene.removeItem(item)
                        if item in self._takeoff_items:
                            self._takeoff_items.remove(item)
                self._uid_to_items[uid] = list(original_items)
                for item in original_items:
                    if item.scene() is not self._scene:
                        self._scene.addItem(item)
                    if item not in self._takeoff_items:
                        self._takeoff_items.append(item)
            for item in self._uid_to_items.get(uid, []):
                orig = self._drag_item_orig_positions.get(id(item))
                if orig is not None:
                    item.setPos(orig)
                self._restore_dragged_item_shape(item)
                orig_text_state = self._drag_item_orig_text_states.get(id(item))
                if orig_text_state is not None and isinstance(item, QGraphicsTextItem):
                    (
                        text,
                        text_width,
                        rotation,
                        transform_origin,
                        font,
                        color,
                        *clip_rects,
                    ) = orig_text_state
                    item.setPlainText(text)
                    item.setTextWidth(text_width)
                    item.setRotation(rotation)
                    item.setTransformOriginPoint(transform_origin)
                    item.setFont(font)
                    item.setDefaultTextColor(color)
                    for clip_rect in clip_rects:
                        item.set_clip_rect(clip_rect)
        for item in self._selection_items:
            orig = self._drag_item_orig_positions.get(id(item))
            if orig is not None:
                item.setPos(orig)
            self._restore_dragged_item_shape(item)

    def _restore_dragged_item_shape(self, item) -> None:
        shape = self._drag_item_orig_paths.get(id(item))
        if shape is None:
            return
        if isinstance(item, QGraphicsPathItem):
            item.setPath(shape)
        elif isinstance(item, QGraphicsRectItem):
            item.setRect(shape)
        elif isinstance(item, QGraphicsPolygonItem):
            item.setPolygon(shape)
        else:
            item.setData(PAGE_TEXT_LAYOUT_DATA, shape)

    def _clear_drag_tracking(self, restore_preview: bool = False) -> None:
        if (
            restore_preview
            and self._drag_model_orig_position is not None
            and self._drag_plan_item_uid is not None
        ):
            ann = self._current_annotations.get(self._drag_plan_item_uid)
            if ann is not None:
                ann.position = list(self._drag_model_orig_position)
            if not self._drag_position_before_edit_existed:
                self._position_before_edit.pop(self._drag_plan_item_uid, None)
        if restore_preview:
            self._restore_drag_preview_positions()
        self._drag_plan_item_uid = None
        self._drag_child_uids = frozenset()
        self._drag_handle_index = -2
        self._drag_orig_position = []
        self._drag_handle_corner_count = 0
        self._drag_item_orig_positions = {}
        self._drag_item_orig_paths = {}
        self._drag_item_orig_text_states = {}
        self._drag_uid_orig_items = {}
        self._drag_multi_orig_positions = {}
        self._drag_last_valid_new_pos = []
        self._drag_model_orig_position = None
        self._drag_position_before_edit_existed = False

    def _has_active_drag_interaction(self) -> bool:
        return (
            self._rubber_band_origin is not None
            or self._select_band_origin is not None
            or self._select_band_active
            or self._select_band_dragged
            or self._zoom_press_ctrl
            or self._drag_handle_index >= -1
            or self._drag_plan_item_uid is not None
            or bool(self._drag_multi_orig_positions)
        )

    def _cancel_active_drag_interaction(self, restore_preview: bool = True) -> bool:
        if not self._has_active_drag_interaction():
            return False
        if self._rubber_band is not None:
            self._rubber_band.hide()
        self._rubber_band_origin = None
        self._select_band_origin = None
        self._select_band_active = False
        self._select_band_dragged = False
        self._zoom_press_ctrl = False
        self._clear_drag_tracking(restore_preview=restore_preview)
        return True

    def _clear_stale_drag_tracking_if_mouse_released(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            return
        self._cancel_active_drag_interaction(restore_preview=True)
        self._cancel_rotation_drag_interaction()

    def _apply_pan_update(self, cur_vp: QtCore.QPoint) -> bool:
        if not self._panning or self._last_pan_point is None:
            return False
        delta = cur_vp - self._last_pan_point
        if delta.isNull():
            return False
        self._last_pan_point = cur_vp
        self._mark_user_view_changed_during_load()
        self.horizontalScrollBar().setValue(
            self.horizontalScrollBar().value() - delta.x()
        )
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
        self._pan_view_changed = True
        return True

    def _finish_pan_interaction(self) -> None:
        pan_view_changed = self._pan_view_changed
        restore_persistent_mode = self._right_pan_active
        self._right_pan_active = False
        self._panning = False
        self._pan_view_changed = False
        self._last_pan_point = None
        self._right_pan_press_pos = None
        self._right_pan_dragged = False
        if restore_persistent_mode:
            self._persistent_cursor_mode = self._pre_pan_persistent_mode
            self._pre_pan_persistent_mode = None
            self.cursor_mode_change_requested.emit(self._persistent_cursor_mode)
        self._update_cursor()
        if pan_view_changed:
            self._publish_current_page_view_state()

    def _cancel_rotation_drag_interaction(self) -> bool:
        if not self._rotation_drag_active:
            return False
        self._turn_rotation_preview_items(0.0)
        for handle_item, orig_pos in self._rotation_drag_handle_origins:
            handle_item.setPos(orig_pos)
        self._update_rotation_handle_preview(0.0)
        if self._rotation_drag_snapped_deg:
            self._update_rotation_drag_hole_preview(0.0)
        self._rotation_drag_active = False
        self._rotation_drag_uid = None
        self._rotation_drag_last_angle = 0.0
        self._rotation_drag_accumulated_deg = 0.0
        self._rotation_drag_snapped_deg = 0.0
        self._rotation_drag_preview_items = []
        self._rotation_drag_text_previews = []
        self._rotation_drag_handle_origins = []
        self._rotation_drag_orig_positions = {}
        self._rotation_drag_orig_rotations = {}
        self._update_cursor()
        return True

    def _apply_wheel_zoom(self, event: QWheelEvent, delta_y: float) -> None:
        if delta_y == 0:
            return
        factor = self.ZOOM_FACTOR if delta_y > 0 else 1.0 / self.ZOOM_FACTOR
        cursor_vp = event.position().toPoint()
        scene_before = self.mapToScene(cursor_vp)
        self._mark_user_view_changed_during_load()
        self._apply_zoom(factor)
        new_vp = self.mapFromScene(scene_before)
        self.horizontalScrollBar().setValue(
            self.horizontalScrollBar().value() + new_vp.x() - cursor_vp.x()
        )
        self.verticalScrollBar().setValue(
            self.verticalScrollBar().value() + new_vp.y() - cursor_vp.y()
        )
        self._publish_current_page_view_state()

    def wheelEvent(self, event: QWheelEvent):
        advanced_mouse_controls = self._advanced_mouse_controls_active()
        mods = event.modifiers()
        pixel_delta = event.pixelDelta()
        delta_y = (
            pixel_delta.y()
            if not pixel_delta.isNull()
            else event.angleDelta().y() / 120.0 * 80
        )
        if self._cursor_mode == CURSOR_MODE_ZOOM:
            if not (mods & Qt.KeyboardModifier.ControlModifier):
                self._apply_wheel_zoom(event, delta_y)
            self._sync_rubber_band_to_viewport()
            event.accept()
            return
        if advanced_mouse_controls and mods & Qt.KeyboardModifier.ControlModifier:
            self._apply_wheel_zoom(event, delta_y)
        elif advanced_mouse_controls and mods & Qt.KeyboardModifier.ShiftModifier:
            self._mark_user_view_changed_during_load()
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - int(delta_y)
            )
        else:
            self._mark_user_view_changed_during_load()
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - int(delta_y)
            )
        self._sync_rubber_band_to_viewport()
        event.accept()

    def _sync_rubber_band_to_viewport(self) -> None:
        if self._last_mouse_vp_pos is None:
            return
        if (
            self._select_band_active
            and self._rubber_band
            and self._select_band_origin is not None
        ):
            vp_origin = self.mapFromScene(self._select_band_origin)
            self._rubber_band.setGeometry(
                QRect(vp_origin, self._last_mouse_vp_pos).normalized()
            )
        elif self._rubber_band_origin is not None and self._rubber_band is not None:
            vp_origin = self.mapFromScene(self._rubber_band_origin)
            self._rubber_band.setGeometry(
                QRect(vp_origin, self._last_mouse_vp_pos).normalized()
            )
        else:
            self._update_cursor()

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if self._cursor_mode in (
            CURSOR_MODE_PLACE,
            CURSOR_MODE_MOVE_OVERLAY,
            CURSOR_MODE_MOVE_OVERLAY_HANDLE,
            CURSOR_MODE_ALIGN_OVERLAY,
        ):
            event.accept()
            return
        vp_pos = event.position().toPoint()
        self._last_mouse_vp_pos = vp_pos
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._cursor_mode not in (CURSOR_MODE_ZOOM, CURSOR_MODE_PASTE_BACKOUT)
            and self._selection_enabled
        ):
            scene_pos = self.mapToScene(vp_pos)
            named_view_label = self._named_view_label_at(vp_pos)
            if named_view_label is not None:
                named_view_uid = named_view_label.data(0)
                if named_view_uid is not None:
                    self._flush_dirty_positions()
                    self._selected_uids = {str(named_view_uid)}
                    self._on_selection_changed()
                    self.update_selection_visuals()
                    self._begin_named_view_rename(str(named_view_uid))
                    event.accept()
                    return
            text_uid = self.find_text_annotation_at(scene_pos)
            if text_uid:
                self._flush_dirty_positions()
                self._selected_uids = {text_uid}
                self._on_selection_changed()
                self.update_selection_visuals()
                self._select_text_annotation_label(text_uid)
                self._begin_text_annotation_edit(text_uid)
                event.accept()
                return
        self.mousePressEvent(event)

    def mousePressEvent(self, event: QMouseEvent):
        if (
            self._cursor_mode in EDITING_CURSOR_MODES
            and not self._editing_cursor_mode_allowed()
        ):
            event.accept()
            return
        advanced_mouse_controls = self._advanced_mouse_controls_active()
        vp_pos = event.position().toPoint()
        self._last_mouse_vp_pos = vp_pos
        if self._mouse_press_in_overlay_mode(event, vp_pos, advanced_mouse_controls):
            return
        if self._mouse_press_in_inline_text_edit(event, vp_pos):
            return
        if self._mouse_press_selects_text_label(event, vp_pos):
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._mouse_press_middle_button(event, advanced_mouse_controls)
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._mouse_press_right_button(event, vp_pos, advanced_mouse_controls)
            return
        if self._mouse_press_in_cursor_mode(event, vp_pos):
            return
        self._mouse_press_in_interaction_mode(event, vp_pos, advanced_mouse_controls)

    def _mouse_press_in_overlay_mode(
        self, event: QMouseEvent, vp_pos, advanced_mouse_controls: bool
    ) -> bool:
        if self._cursor_mode == CURSOR_MODE_MOVE_OVERLAY:
            event.accept()
            return True
        if self._cursor_mode == CURSOR_MODE_MOVE_OVERLAY_HANDLE:
            if (
                event.button() == Qt.MouseButton.LeftButton
                and self._is_over_overlay_move_handle(vp_pos)
            ) and self._begin_overlay_move(vp_pos):
                event.accept()
                return True
            if event.button() == Qt.MouseButton.LeftButton:
                self._commit_overlay_move()
                event.accept()
                return True
            if (
                event.button() != Qt.MouseButton.RightButton
                or not advanced_mouse_controls
            ):
                event.accept()
                return True
        if self._cursor_mode == CURSOR_MODE_ALIGN_OVERLAY:
            if event.button() == Qt.MouseButton.LeftButton:
                self._handle_overlay_align_press(vp_pos)
                event.accept()
                return True
            if (
                event.button() != Qt.MouseButton.RightButton
                or not advanced_mouse_controls
            ):
                event.accept()
                return True
        return False

    def _mouse_press_in_inline_text_edit(self, event: QMouseEvent, vp_pos) -> bool:
        if not (
            event.button() == Qt.MouseButton.LeftButton
            and self.is_text_annotation_inline_edit_active()
        ):
            return False
        scene_pos = self.mapToScene(vp_pos)
        if self._active_inline_text_editor_contains_scene_point(scene_pos):
            super().mousePressEvent(event)
            return True
        self._finish_active_inline_text_edit(commit=True)
        event.accept()
        return True

    def _mouse_press_selects_text_label(self, event: QMouseEvent, vp_pos) -> bool:
        rotate_handle_press = (
            event.button() == Qt.MouseButton.LeftButton
            and self._editing_enabled
            and self._cursor_mode in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
            and self._is_over_rotate_handle(vp_pos)
        )
        if not (
            event.button() == Qt.MouseButton.LeftButton
            and self._cursor_mode
            not in (
                CURSOR_MODE_PLACE,
                CURSOR_MODE_ANNOTATION_PLACE,
                CURSOR_MODE_PASTE_BACKOUT,
            )
            and not rotate_handle_press
        ):
            return False
        dimension_label = self._dimension_text_label_at(vp_pos)
        if dimension_label is not None and self._select_dimension_text_label(
            dimension_label
        ):
            self._clear_pdf_text_selection()
            event.accept()
            return True
        text_label = self._condition_text_label_at(vp_pos)
        if text_label is not None:
            self._clear_pdf_text_selection()
            self._select_condition_text_label(text_label)
            event.accept()
            return True
        scene_pos = self.mapToScene(vp_pos)
        text_uid = (
            self.find_text_annotation_at(scene_pos) if self._selection_enabled else None
        )
        if not self._should_defer_text_annotation_press_side_effects(
            scene_pos, event, text_uid
        ):
            self._clear_text_selection()
            if text_uid is not None:
                self._clear_pdf_text_selection()
                self._select_text_annotation_label(text_uid)
        return False

    def _mouse_press_middle_button(
        self, event: QMouseEvent, advanced_mouse_controls: bool
    ) -> None:
        if not advanced_mouse_controls:
            super().mousePressEvent(event)
            return
        if self._ctrl_held or self._cursor_mode == CURSOR_MODE_PLACE:
            event.accept()
            return
        if (
            self._persistent_cursor_mode == CURSOR_MODE_ZOOM
            and self._pre_zoom_persistent_mode
        ):
            self._persistent_cursor_mode = self._pre_zoom_persistent_mode
            self.cursor_mode_change_requested.emit(self._persistent_cursor_mode)
            event.accept()
            return
        if not self._pre_zoom_persistent_mode:
            self._pre_zoom_persistent_mode = self._persistent_cursor_mode
        self._persistent_cursor_mode = CURSOR_MODE_ZOOM
        self.cursor_mode_change_requested.emit(CURSOR_MODE_ZOOM)
        event.accept()

    def _mouse_press_right_button(
        self, event: QMouseEvent, vp_pos, advanced_mouse_controls: bool
    ) -> None:
        self._suppress_next_context_menu = False
        if not advanced_mouse_controls:
            super().mousePressEvent(event)
            return
        if self._cursor_mode == CURSOR_MODE_PLACE:
            event.accept()
            return
        if self._cursor_mode == CURSOR_MODE_ZOOM or self._ctrl_held:
            self._mark_user_view_changed_during_load()
            self._apply_zoom(1.0 / self.ZOOM_FACTOR)
            self._publish_current_page_view_state()
        self._right_pan_active = True
        self._right_pan_press_pos = vp_pos
        self._right_pan_press_timer.restart()
        self._right_pan_dragged = False
        self._pre_pan_persistent_mode = self._persistent_cursor_mode
        self._panning = True
        self._pan_view_changed = False
        self._last_pan_point = vp_pos
        if not self._ctrl_held:
            self.cursor_mode_change_requested.emit(CURSOR_MODE_PAN)
        self._update_cursor()
        event.accept()

    def _mouse_press_in_cursor_mode(self, event: QMouseEvent, vp_pos) -> bool:
        if self._cursor_mode == CURSOR_MODE_ZOOM:
            if event.button() == Qt.MouseButton.LeftButton:
                self._rubber_band_origin = self.mapToScene(vp_pos)
                if self._rubber_band is None:
                    self._rubber_band = QRubberBand(QRubberBand.Shape.Rectangle, self)
                self._rubber_band.setGeometry(QRect(vp_pos, vp_pos))
                self._rubber_band.show()
                event.accept()
            else:
                super().mousePressEvent(event)
            return False
        if (
            self._cursor_mode == CURSOR_MODE_PLACE
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.handle_place_press(event)
            return False
        if (
            self._cursor_mode == CURSOR_MODE_ANNOTATION_PLACE
            and event.button() == Qt.MouseButton.LeftButton
        ):
            return bool(self.handle_annotation_place_press(event))
        if (
            self._cursor_mode == CURSOR_MODE_PASTE_BACKOUT
            and event.button() == Qt.MouseButton.LeftButton
        ):
            return bool(self.handle_paste_backout_press(event))
        if (
            self._cursor_mode in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
            and self._editing_enabled
            and event.button() == Qt.MouseButton.LeftButton
        ):
            return self._mouse_press_in_rotate_mode(event, vp_pos)
        return False

    def _mouse_press_in_rotate_mode(self, event: QMouseEvent, vp_pos) -> bool:
        if self._is_over_rotate_handle(vp_pos):
            self._begin_rotation_handle_drag(event, vp_pos)
            return True
        scene_pos = self.mapToScene(vp_pos)
        hit_uid = self.find_takeoff_at(scene_pos)
        if not (hit_uid and hit_uid in self._selected_uids):
            self._remove_rotate_handle()
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        else:
            self._remove_rotate_handle()
        return False

    def _begin_rotation_handle_drag(self, event: QMouseEvent, vp_pos) -> None:
        rotation_preview_uids = self._selected_rotation_preview_uids()
        if self._cursor_mode == CURSOR_MODE_SLOPE_ROTATE:
            rotation_preview_uids = {self._rotate_handle_uid}
        if not self.request_geometry_edit_lease(rotation_preview_uids):
            event.accept()
            return
        scene_pos = self.mapToScene(vp_pos)
        dx = scene_pos.x() - self._rotate_center_scene.x()
        dy = scene_pos.y() - self._rotate_center_scene.y()
        self._rotation_drag_last_angle = math.degrees(math.atan2(dy, dx))
        self._rotation_drag_accumulated_deg = 0.0
        self._rotation_drag_uid = self._rotate_handle_uid
        self._rotation_drag_active = True
        self._rotation_drag_snapped_deg = 0.0
        self._rotation_drag_orig_positions = {}
        self._rotation_drag_orig_rotations = {}
        self._rotation_drag_preview_items = []
        self._rotation_drag_text_previews = []
        if self._cursor_mode == CURSOR_MODE_SLOPE_ROTATE:
            uid = self._rotate_handle_uid
            takeoff = self._current_takeoffs.get(uid)
            if takeoff is not None:
                self._rotation_drag_uid = uid
                self._rotation_drag_orig_rotations[uid] = takeoff.rotation
            else:
                self._rotation_drag_active = False
            event.accept()
            return
        self._capture_rotation_drag_origins(rotation_preview_uids)
        self._rotation_drag_handle_origins = [
            (info.item, QtCore.QPointF(info.item.pos())) for info in self._handle_infos
        ]
        self._register_rotation_preview_items(rotation_preview_uids)
        event.accept()

    def _capture_rotation_drag_origins(self, rotation_preview_uids) -> None:
        for sel_uid in rotation_preview_uids:
            t = self._current_takeoffs.get(sel_uid)
            if t:
                self._rotation_drag_orig_positions[sel_uid] = list(t.position)
                self._rotation_drag_orig_rotations[sel_uid] = t.rotation
            else:
                ann = self._current_annotations.get(sel_uid)
                if ann and ann.is_interactive:
                    self._rotation_drag_orig_positions[sel_uid] = list(ann.position)

    @staticmethod
    def _bake_item_rotation(item) -> None:
        if item.rotation() != 0.0:
            origin = item.transformOriginPoint()
            rot = item.rotation()
            bake = QTransform()
            bake.translate(origin.x(), origin.y())
            bake.rotate(rot)
            bake.translate(-origin.x(), -origin.y())
            item.setTransform(bake * item.transform())
            item.setRotation(0)
            item.setTransformOriginPoint(0, 0)

    def _register_rotation_preview_item(self, item, seen_preview_items: set) -> None:
        if item.data(2) == "condition_label":
            return
        key = id(item)
        if key in seen_preview_items:
            return
        seen_preview_items.add(key)
        local_center = item.mapFromScene(self._rotate_center_scene)
        item.setTransformOriginPoint(local_center)
        self._rotation_drag_preview_items.append(item)

    def _register_rotation_preview_items(self, rotation_preview_uids) -> None:
        seen_preview_items = set()
        for sel_uid in rotation_preview_uids:
            for item in self._uid_to_items.get(sel_uid, []):
                if isinstance(item, QGraphicsTextItem):
                    if item.data(2) != "condition_label":
                        self._rotation_drag_text_previews.append(
                            TextTurnPreview.of(item)
                        )
                    continue
                self._bake_item_rotation(item)
                self._register_rotation_preview_item(item, seen_preview_items)
        for item in self._selection_items:
            if (
                isinstance(item, (QGraphicsPathItem, QGraphicsPolygonItem))
                and item.data(0) in rotation_preview_uids
                and item.data(2) != DIMENSION_LABEL_ITEM_KIND
            ):
                self._bake_item_rotation(item)
                self._register_rotation_preview_item(item, seen_preview_items)

    def _mouse_press_in_interaction_mode(
        self, event: QMouseEvent, vp_pos, advanced_mouse_controls: bool
    ) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._cursor_mode not in (
            CURSOR_MODE_ZOOM,
            CURSOR_MODE_PLACE,
        ):
            if (
                self._cursor_mode
                in (CURSOR_MODE_SELECT, CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
                and self._selection_enabled
            ):
                self._mouse_press_in_select_mode(event, vp_pos, advanced_mouse_controls)
            elif (
                self._cursor_mode == CURSOR_MODE_PAN
                and self._ctrl_held
                and advanced_mouse_controls
            ):
                self._zoom_press_ctrl = True
                self._select_band_origin = self.mapToScene(vp_pos)
                self._select_band_active = False
                self._select_band_dragged = False
                event.accept()
            elif self._cursor_mode == CURSOR_MODE_PAN:
                if not self._panning:
                    self._pan_view_changed = False
                self._panning = True
                self._last_pan_point = vp_pos
                self._update_cursor()
                event.accept()
            else:
                scene_pos = self.mapToScene(vp_pos)
                hotlink_info = self.find_hotlink_at(scene_pos)
                if hotlink_info:
                    self.hotlink_clicked.emit(hotlink_info)
                    event.accept()
                else:
                    super().mousePressEvent(event)
        else:
            super().mousePressEvent(event)

    def _mouse_press_in_select_mode(
        self, event: QMouseEvent, vp_pos, advanced_mouse_controls: bool
    ) -> None:
        ctrl_zoom_requested = advanced_mouse_controls and (
            bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            or self._ctrl_held
        )
        self._zoom_press_ctrl = (
            ctrl_zoom_requested and self._cursor_mode == CURSOR_MODE_SELECT
        )
        self._select_band_origin = self.mapToScene(vp_pos)
        self._select_band_active = False
        self._select_band_dragged = False
        self._press_changed_selection = False
        self._clear_drag_tracking(restore_preview=True)
        if self._zoom_press_ctrl:
            event.accept()
            return
        scene_pos = self.mapToScene(vp_pos)
        multi = bool(
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        )
        can_start_drag = self._mouse_press_can_start_drag(vp_pos, scene_pos, multi)
        if can_start_drag and not self._editing_enabled:
            event.accept()
            return
        if can_start_drag and not self._mouse_press_begin_drag_tracking(event, vp_pos):
            return
        if can_start_drag:
            self._begin_pending_paste_drag(vp_pos)
        else:
            self.finish_intelligent_paste_placement()
            if (
                not multi
                and not self.find_hotlink_at(scene_pos)
                and self._begin_pdf_text_selection(scene_pos)
            ):
                self._select_band_origin = None
                self._select_band_active = False
                self._select_band_dragged = False
                event.accept()
                return
        event.accept()

    def _mouse_press_can_start_drag(self, vp_pos, scene_pos, multi: bool) -> bool:
        if self._editing_enabled and len(self._selected_uids) == 1:
            for info in self._handle_infos:
                if self._is_handle_info_at_viewport_pos(info, vp_pos):
                    return True
        hit_uid = (
            self.find_selected_movable_at(scene_pos) if self._editing_enabled else None
        )
        if not hit_uid:
            hit_uid = self.find_takeoff_at(scene_pos)
        hit_ann = self._current_annotations.get(hit_uid) if hit_uid else None
        if hit_ann and hit_ann.is_hotlink and hit_uid not in self._selected_uids:
            hit_uid = None
        if not hit_uid:
            return False
        if hit_uid in self._selected_uids:
            return True
        if multi:
            return False
        if any(u in self._selected_uids for u in self.find_takeoffs_at(scene_pos)):
            return True
        self._flush_dirty_positions()
        self._selection_before_press = set(self._selected_uids)
        self._selected_uids = {hit_uid}
        self._on_selection_changed()
        self.update_selection_visuals()
        self._update_cursor(vp_pos)
        self._press_changed_selection = True
        return True

    def _mouse_press_begin_drag_tracking(self, event: QMouseEvent, vp_pos) -> bool:
        if not self.request_geometry_edit_lease(set(self._selected_uids)):
            self._clear_drag_tracking(restore_preview=True)
            self._select_band_origin = None
            event.accept()
            return False
        if len(self._selected_uids) == 1:
            self._track_single_item_drag(vp_pos)
        elif len(self._selected_uids) > 1:
            self._track_multi_item_drag()
        return True

    def _track_single_item_drag(self, vp_pos) -> None:
        uid = next(iter(self._selected_uids))
        takeoff = self._current_takeoffs.get(uid)
        ann = self._current_annotations.get(uid) if not takeoff else None
        elem_pos = list(takeoff.position if takeoff else ann.position if ann else [])
        if not elem_pos:
            return
        self._drag_plan_item_uid = uid
        self._drag_orig_position = elem_pos
        self._snapshot_drag_item_state(uid)
        self._drag_handle_index = -1
        if ann is None or not ann.is_hotlink:
            for i, info in enumerate(self._handle_infos):
                if self._is_handle_info_at_viewport_pos(info, vp_pos):
                    self._drag_handle_index = i
                    break
        if takeoff:
            self._init_area_drag_corners(takeoff)
        elif ann and ann.can_resize:
            self._init_annotation_resize_corners(ann, uid)

    def _track_dragged_children(self, uid: str) -> None:
        self._drag_child_uids = frozenset(
            self._expanded_takeoff_transform_uids({uid}) - {uid}
        )
        for child_uid in self._drag_child_uids:
            for item in self._uid_to_items.get(child_uid, []):
                self._drag_item_orig_positions[id(item)] = item.pos()

    def _snapshot_drag_item_state(self, uid: str) -> None:
        self._drag_item_orig_positions = {}
        self._drag_item_orig_paths = {}
        self._drag_item_orig_text_states = {}
        self._drag_uid_orig_items = {}
        self._snapshot_uid_items(uid)
        for info in self._handle_infos:
            self._drag_item_orig_positions[id(info.item)] = info.item.pos()
        for item in self._selection_items:
            self._drag_item_orig_positions.setdefault(id(item), item.pos())
            if isinstance(item, QGraphicsPolygonItem):
                self._drag_item_orig_paths[id(item)] = item.polygon()

    def _snapshot_uid_items(self, uid: str) -> None:
        items = list(self._uid_to_items.get(uid, []))
        self._drag_uid_orig_items[uid] = items
        for item in items:
            self._drag_item_orig_positions[id(item)] = item.pos()
            if isinstance(item, QGraphicsPathItem):
                self._drag_item_orig_paths[id(item)] = QPainterPath(item.path())
            elif isinstance(item, QGraphicsRectItem):
                self._drag_item_orig_paths[id(item)] = item.rect()
            elif isinstance(item, QGraphicsTextItem):
                self._drag_item_orig_paths[id(item)] = item.data(PAGE_TEXT_LAYOUT_DATA)
                self._drag_item_orig_text_states[id(item)] = (
                    item.toPlainText(),
                    item.textWidth(),
                    item.rotation(),
                    item.transformOriginPoint(),
                    item.font(),
                    item.defaultTextColor(),
                    *(
                        (item.clip_rect(),)
                        if isinstance(item, ClippedTextGraphicsItem)
                        else ()
                    ),
                )

    def _init_area_drag_corners(self, takeoff) -> None:
        condition = self._current_conditions.get(takeoff.condition_uid)
        if condition and condition.is_area:
            self._drag_handle_corner_count = len(takeoff.position) // 2
            self._drag_last_valid_new_pos = list(takeoff.position)
            if self._drag_handle_index == -1:
                self._track_dragged_children(takeoff.uid)
            if takeoff.is_hole:
                self._snapshot_uid_items(takeoff.parent_uid)

    def _init_annotation_resize_corners(self, ann, uid: str) -> None:
        atype = ann.annotation_type
        if atype in (ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD):
            self._drag_handle_corner_count = len(ann.position) // 2
            self._drag_last_valid_new_pos = list(ann.position)
        elif atype in (
            ANNOTATION_TYPE_RECT,
            ANNOTATION_TYPE_OVAL,
            ANNOTATION_TYPE_HIGHLIGHT,
            ANNOTATION_TYPE_NAMED_VIEW,
            ANNOTATION_TYPE_TEXT,
        ) and (
            atype != ANNOTATION_TYPE_TEXT
            or len(ann.position) >= _TEXT_BOX_POSITION_LENGTH
        ):
            self._drag_handle_corner_count = 4
            if self._drag_handle_index >= 0 and ann.is_namedview:
                self._unrotate_named_view_for_resize(ann, uid)

    def _track_multi_item_drag(self) -> None:
        self._drag_item_orig_positions = {}
        drag_uids = set(self._selected_uids)
        drag_uids.update(self._area_child_parent_map(self._selected_uids))
        for uid in drag_uids:
            takeoff = self._current_takeoffs.get(uid)
            ann = self._current_annotations.get(uid) if not takeoff else None
            pos = (
                list(takeoff.position)
                if takeoff
                else list(ann.position)
                if ann
                else None
            )
            if pos:
                self._drag_multi_orig_positions[uid] = pos
                for item in self._uid_to_items.get(uid, []):
                    self._drag_item_orig_positions[id(item)] = item.pos()
        for item in self._selection_items:
            self._drag_item_orig_positions[id(item)] = item.pos()

    def _begin_pending_paste_drag(self, vp_pos) -> None:
        drag_positions = {}
        if self._drag_plan_item_uid and self._drag_orig_position:
            drag_positions[self._drag_plan_item_uid] = self._drag_orig_position
        elif self._drag_multi_orig_positions:
            drag_positions = self._drag_multi_orig_positions
        self.begin_intelligent_paste_drag_if_pending(drag_positions)
        self._update_cursor(vp_pos)

    def mouseMoveEvent(self, event: QMouseEvent):
        if (
            self._cursor_mode in EDITING_CURSOR_MODES
            and not self._editing_cursor_mode_allowed()
        ):
            event.accept()
            return
        cur_vp = event.position().toPoint()
        self._last_mouse_vp_pos = cur_vp
        self._request_crosshair_repaint()
        self._clear_stale_drag_tracking_if_mouse_released(event)
        if self._mouse_move_in_preview_mode(event, cur_vp):
            return
        if self._rotation_drag_active:
            self._mouse_move_rotation_drag(event, cur_vp)
            return
        if self._pdf_text_drag_anchor is not None:
            self._update_pdf_text_selection_drag(self.mapToScene(cur_vp))
            event.accept()
            return
        if self._select_band_origin is not None and self._mouse_move_select_band(
            event, cur_vp
        ):
            return
        if self._rubber_band is not None and self._rubber_band_origin is not None:
            vp_origin = self.mapFromScene(self._rubber_band_origin)
            self._rubber_band.setGeometry(QRect(vp_origin, cur_vp).normalized())
            event.accept()
            return
        if self._panning and self._last_pan_point is not None:
            self._mouse_move_pan(cur_vp)
            event.accept()
        else:
            super().mouseMoveEvent(event)
            self._update_cursor(cur_vp)

    def _mouse_move_in_preview_mode(self, event: QMouseEvent, cur_vp) -> bool:
        if self._cursor_mode in (
            CURSOR_MODE_PLACE,
            CURSOR_MODE_ANNOTATION_PLACE,
            CURSOR_MODE_PASTE_BACKOUT,
        ):
            if not self._apply_pan_update(cur_vp):
                self._mouse_move_update_mode_preview(cur_vp)
            event.accept()
            return True
        if self._cursor_mode == CURSOR_MODE_MOVE_OVERLAY:
            self._preview_overlay_move(self.mapToScene(cur_vp))
            event.accept()
            return True
        if self._cursor_mode == CURSOR_MODE_ALIGN_OVERLAY:
            if not self._apply_pan_update(cur_vp):
                self._update_overlay_align_magnifier(cur_vp)
            event.accept()
            return True
        return False

    def _mouse_move_update_mode_preview(self, cur_vp) -> None:
        if self._cursor_mode == CURSOR_MODE_PLACE:
            if not self._place_flashing:
                scene_pos = self.mapToScene(cur_vp)
                condition = self._current_conditions.get(
                    self._backout_active_uid or self._place_session_uid
                )
                cond_type = condition.condition_type if condition else -1
                if self._should_update_place_preview(cond_type):
                    self.update_place_preview(scene_pos)
        elif self._cursor_mode == CURSOR_MODE_ANNOTATION_PLACE:
            self.update_annotation_place_preview(self.mapToScene(cur_vp))
        else:
            self.update_paste_backout_preview(self.mapToScene(cur_vp))

    def _mouse_move_rotation_drag(self, event: QMouseEvent, cur_vp) -> None:
        scene_pos = self.mapToScene(cur_vp)
        dx = scene_pos.x() - self._rotate_center_scene.x()
        dy = scene_pos.y() - self._rotate_center_scene.y()
        current_angle = math.degrees(math.atan2(dy, dx))
        angle_step = current_angle - self._rotation_drag_last_angle
        angle_step = (angle_step + 180) % 360 - 180
        self._rotation_drag_last_angle = current_angle
        self._rotation_drag_accumulated_deg += angle_step
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ShiftModifier:
            snapped_deg = self._rotation_drag_accumulated_deg
        elif mods & Qt.KeyboardModifier.ControlModifier:
            snapped_deg = round(self._rotation_drag_accumulated_deg / 45.0) * 45.0
        else:
            snapped_deg = round(self._rotation_drag_accumulated_deg / 15.0) * 15.0
        if snapped_deg != self._rotation_drag_snapped_deg:
            self._apply_rotation_drag_snap(snapped_deg)
        event.accept()

    def _apply_rotation_drag_snap(self, snapped_deg: float) -> None:
        single = len(self._selected_uids) == 1
        if self._cursor_mode == CURSOR_MODE_SLOPE_ROTATE:
            self._rotation_drag_snapped_deg = snapped_deg
            self._update_rotation_handle_preview(snapped_deg)
            return
        model_deg = self._model_rotation_degrees(snapped_deg)
        if not self._rotation_drag_candidate_valid(single, model_deg):
            return
        self._rotation_drag_snapped_deg = snapped_deg
        self._turn_rotation_preview_items(snapped_deg)
        self._update_rotation_handle_preview(snapped_deg)
        rad = math.radians(snapped_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        cx = self._rotate_center_scene.x()
        cy = self._rotate_center_scene.y()
        for handle_item, orig_pos in self._rotation_drag_handle_origins:
            hdx = orig_pos.x() - cx
            hdy = orig_pos.y() - cy
            handle_item.setPos(
                cx + hdx * cos_a - hdy * sin_a,
                cy + hdx * sin_a + hdy * cos_a,
            )
        if single:
            self._update_rotation_drag_hole_preview(model_deg)

    def _model_rotation_degrees(self, scene_degrees: float) -> float:
        transform = self._current_page_transform()
        if transform is not None and is_mirrored(transform):
            return -scene_degrees
        return scene_degrees

    def _model_flip_is_horizontal(self, horizontal: bool) -> bool:
        transform = self._current_page_transform()
        if transform is not None and abs(transform.m12()) > abs(transform.m11()):
            return not horizontal
        return horizontal

    def _turn_rotation_preview_items(self, scene_degrees: float) -> None:
        model_degrees = self._model_rotation_degrees(scene_degrees)
        for item in self._rotation_drag_preview_items:
            item.setRotation(
                scene_degrees
                if isinstance(item, QGraphicsPolygonItem)
                else model_degrees
            )
        for text_preview in self._rotation_drag_text_previews:
            text_preview.turn(self._rotate_center_scene, scene_degrees)
            if text_preview.item.data(2) == DIMENSION_LABEL_ITEM_KIND:
                self._fit_dimension_label_border(text_preview.item)

    def _fit_dimension_label_border(self, label: QGraphicsTextItem) -> None:
        uid = label.data(0)
        for border in self._selection_items:
            if isinstance(border, QGraphicsPolygonItem) and border.data(0) == uid:
                border.setPolygon(label.mapToScene(label.boundingRect()))

    def _rotation_drag_candidate_valid(self, single: bool, snapped_deg: float):
        if not single:
            positions, rotations = self._multi_rotation_takeoff_candidates(snapped_deg)
            return self._takeoff_children_valid_for_geometry_changes(
                positions, rotations
            )
        takeoff = self._current_takeoffs.get(self._rotation_drag_uid)
        condition = (
            self._current_conditions.get(takeoff.condition_uid) if takeoff else None
        )
        if condition and condition.is_attachment:
            return self._attachment_position_valid(
                takeoff,
                self._rotation_drag_orig_positions[takeoff.uid],
                rotation=self._rotation_drag_orig_rotations[takeoff.uid]
                + math.radians(snapped_deg),
            )
        if takeoff and takeoff.is_hole and condition and condition.is_area:
            candidate_pos = rotate_position_coords(
                self._rotation_drag_orig_positions[self._rotation_drag_uid],
                snapped_deg,
                is_area=True,
            )
            return self._validate_hole_position(
                takeoff,
                candidate_pos,
            )
        return True

    def _update_rotation_drag_hole_preview(self, snapped_deg: float) -> None:
        takeoff = self._current_takeoffs.get(self._rotation_drag_uid)
        if takeoff is not None and takeoff.is_hole:
            self._update_hole_cutout_preview(
                takeoff,
                rotate_position_coords(
                    self._rotation_drag_orig_positions[self._rotation_drag_uid],
                    snapped_deg,
                    is_area=True,
                ),
            )

    def _update_hole_cutout_preview(self, takeoff, position: list[float]) -> None:
        condition = self._current_conditions.get(takeoff.condition_uid)
        if takeoff.is_hole and condition and condition.is_area:
            cs = self._scene_builder.get_coordinate_system()
            hole_tx = cs.transform_vertices_to_2d(position)
            hole_path = QPainterPath()
            hole_path.moveTo(hole_tx[0], hole_tx[1])
            for hi in range(2, len(hole_tx) - 1, 2):
                hole_path.lineTo(hole_tx[hi], hole_tx[hi + 1])
            hole_path.closeSubpath()
            self._update_parent_hole_path(takeoff.parent_uid, takeoff.uid, hole_path)

    def _mouse_move_select_band(self, event: QMouseEvent, cur_vp) -> bool:
        vp_origin = self.mapFromScene(self._select_band_origin)
        delta = cur_vp - vp_origin
        if (
            abs(delta.x()) > _SELECT_BAND_DRAG_THRESHOLD_PX
            or abs(delta.y()) > _SELECT_BAND_DRAG_THRESHOLD_PX
        ):
            self._select_band_dragged = True
        if (
            self._zoom_press_ctrl
            and self._select_band_dragged
            and not self._select_band_active
        ):
            self._promote_select_band_to_zoom_band(cur_vp)
            event.accept()
            return True
        if (
            not self._select_band_active
            and (
                abs(delta.x()) > _SELECT_BAND_DRAG_THRESHOLD_PX
                or abs(delta.y()) > _SELECT_BAND_DRAG_THRESHOLD_PX
            )
            and not self._drag_plan_item_uid
            and not self._drag_multi_orig_positions
        ):
            self._select_band_active = True
            if self._rubber_band is None:
                self._rubber_band = QRubberBand(QRubberBand.Shape.Rectangle, self)
            self._rubber_band.setGeometry(QRect(vp_origin, vp_origin))
            self._rubber_band.show()
        if self._select_band_active and self._rubber_band is not None:
            self._rubber_band.setGeometry(QRect(vp_origin, cur_vp).normalized())
            event.accept()
            return True
        if (
            self._drag_plan_item_uid
            and self._drag_handle_index >= -1
            and self._drag_orig_position
        ):
            self._mouse_move_single_drag(event, cur_vp, delta)
            event.accept()
            return True
        if self._drag_multi_orig_positions and self._drag_item_orig_positions:
            sdx, sdy, ost_dx, ost_dy = self._scene_drag_delta(
                self.mapToScene(cur_vp), self._select_band_origin
            )
            preview_changed = self._update_snapped_multi_drag_preview(
                sdx, sdy, ost_dx, ost_dy
            )
            if preview_changed and not delta.isNull():
                self._select_band_dragged = True
            event.accept()
            return True
        return False

    def _promote_select_band_to_zoom_band(self, cur_vp) -> None:
        self._rubber_band_origin = self._select_band_origin
        self._select_band_origin = None
        self._clear_drag_tracking(restore_preview=True)
        if self._rubber_band is None:
            self._rubber_band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        vp_rb = self.mapFromScene(self._rubber_band_origin)
        self._rubber_band.setGeometry(QRect(vp_rb, cur_vp).normalized())
        self._rubber_band.show()

    def _scene_drag_delta(self, scene_point, origin):
        sdx = scene_point.x() - origin.x()
        sdy = scene_point.y() - origin.y()
        ost_dx, ost_dy = self.scene_to_ost_delta(sdx, sdy)
        ost_dx, ost_dy = self.apply_intelligent_paste_axis_snap(ost_dx, ost_dy)
        return sdx, sdy, ost_dx, ost_dy

    def _tracked_drag_new_position(
        self, drag_ann, ost_dx: float, ost_dy: float, event: QMouseEvent
    ) -> list[float]:
        if drag_ann and drag_ann.is_interactive and self._drag_handle_index >= 0:
            if not drag_ann.can_resize:
                return list(self._drag_orig_position)
            return self._compute_ann_resize(
                drag_ann,
                self._drag_orig_position,
                ost_dx,
                ost_dy,
                self._drag_handle_index,
                self._drag_handle_corner_count,
            )
        text_move = bool(
            drag_ann is not None and drag_ann.is_text and self._drag_handle_index == -1
        )
        if drag_ann and drag_ann.is_ink:
            return self._compute_ink_drag_position(
                self._drag_orig_position, ost_dx, ost_dy
            )
        free_mode = bool(event.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier)
        return self.compute_new_position(
            self._drag_orig_position,
            ost_dx,
            ost_dy,
            self._drag_handle_index,
            self._drag_handle_corner_count,
            move_only_first_pair=text_move,
            free_mode=free_mode,
        )

    def _mouse_move_single_drag(self, event: QMouseEvent, cur_vp, delta) -> None:
        sdx, sdy, ost_dx, ost_dy = self._scene_drag_delta(
            self.mapToScene(cur_vp), self._select_band_origin
        )
        drag_ann = self._current_annotations.get(self._drag_plan_item_uid)
        new_pos = self._tracked_drag_new_position(drag_ann, ost_dx, ost_dy, event)
        self.update_drag_handle_positions(new_pos, self._drag_plan_item_uid, sdx, sdy)
        if (
            self._drag_handle_index == -1
            and not delta.isNull()
            and self._positions_meaningfully_different(
                self._drag_orig_position,
                self._drag_last_valid_new_pos or new_pos,
            )
        ):
            self._select_band_dragged = True

    def _mouse_move_pan(self, cur_vp) -> None:
        if self._right_pan_active:
            total = cur_vp - self._right_pan_press_pos
            threshold = QApplication.startDragDistance()
            if total.manhattanLength() >= threshold:
                self._right_pan_dragged = True
                self._suppress_next_context_menu = True
        self._apply_pan_update(cur_vp)
        if self._uses_dynamic_tile_coverage():
            self._zoom_debouncer.handle_scale_changed(self.transform().m11())

    def mouseReleaseEvent(self, event: QMouseEvent):
        if (
            self._cursor_mode in EDITING_CURSOR_MODES
            and not self._editing_cursor_mode_allowed()
        ):
            event.accept()
            return
        vp_pos = event.position().toPoint()
        self._last_mouse_vp_pos = vp_pos
        if event.button() == Qt.MouseButton.RightButton and self._right_pan_active:
            held_ms = self._right_pan_press_timer.elapsed()
            if self._right_pan_dragged or held_ms > RIGHT_CLICK_CONTEXT_MENU_MAX_MS:
                self._suppress_next_context_menu = True
            self._finish_pan_interaction()
            event.accept()
            return
        if self._mouse_release_consumed_by_mode(event, vp_pos):
            return
        if self._rotation_drag_active and event.button() == Qt.MouseButton.LeftButton:
            self._finish_rotation_drag()
            event.accept()
            return
        if (
            self._pdf_text_drag_anchor is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._finish_pdf_text_drag(vp_pos)
            event.accept()
            return
        if (
            self._select_band_origin is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._mouse_release_select_band(event, vp_pos)
            return
        if (
            self._rubber_band is not None
            and self._rubber_band_origin is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._mouse_release_zoom_band(vp_pos)
            event.accept()
        elif self._panning and event.button() == Qt.MouseButton.LeftButton:
            self._finish_pan_interaction()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def _mouse_release_consumed_by_mode(self, event: QMouseEvent, vp_pos) -> bool:
        if (
            self._cursor_mode == CURSOR_MODE_PLACE
            and event.button() == Qt.MouseButton.LeftButton
        ):
            if self.handle_place_release_area(event):
                return True
            if self.handle_place_release_linear(event):
                return True
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.handle_annotation_place_release(event)
        ):
            return True
        if (
            self._cursor_mode == CURSOR_MODE_MOVE_OVERLAY
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._finish_overlay_move_drag(self.mapToScene(vp_pos))
            event.accept()
            return True
        if self._cursor_mode == CURSOR_MODE_MOVE_OVERLAY_HANDLE:
            event.accept()
            return True
        if (
            self._cursor_mode == CURSOR_MODE_ALIGN_OVERLAY
            and event.button() == Qt.MouseButton.LeftButton
        ):
            event.accept()
            return True
        return False

    def _finish_rotation_drag(self) -> None:
        snapped_deg = self._rotation_drag_snapped_deg
        single = len(self._selected_uids) == 1
        slope_mode = self._cursor_mode == CURSOR_MODE_SLOPE_ROTATE
        rotation_drag_uid = self._rotation_drag_uid
        self._rotation_drag_active = False
        self._rotation_drag_uid = None
        self._rotation_drag_last_angle = 0.0
        self._rotation_drag_accumulated_deg = 0.0
        self._rotation_drag_snapped_deg = 0.0
        self._rotation_drag_preview_items = []
        self._rotation_drag_text_previews = []
        self._rotation_drag_handle_origins = []
        if abs(snapped_deg) > _ROTATION_EPSILON_DEG:
            if slope_mode:
                self._apply_slope_rotation(rotation_drag_uid, snapped_deg)
            elif single:
                uid = next(iter(self._selected_uids))
                self._apply_single_rotation(
                    uid, self._model_rotation_degrees(snapped_deg)
                )
            else:
                self._apply_multi_rotation(self._model_rotation_degrees(snapped_deg))
        self._restore_rotation_handles_if_needed()
        self._update_cursor()

    def _finish_pdf_text_drag(self, vp_pos) -> None:
        self._update_pdf_text_selection_drag(self.mapToScene(vp_pos))
        self._finish_pdf_text_selection_drag()
        self._selected_uids.clear()
        self._on_selection_changed()
        self.update_selection_visuals()
        self._update_cursor()

    def _mouse_release_select_band(self, event: QMouseEvent, vp_pos) -> None:
        origin = self._select_band_origin
        was_drag = self._select_band_active
        was_dragged = self._select_band_dragged
        zoom_click = self._zoom_press_ctrl
        self._select_band_origin = None
        self._select_band_active = False
        self._select_band_dragged = False
        self._zoom_press_ctrl = False
        if zoom_click and not was_dragged and self._drag_plan_item_uid is None:
            self._mark_user_view_changed_during_load()
            self._apply_zoom(self.ZOOM_FACTOR)
            self._publish_current_page_view_state()
            event.accept()
            return
        if was_drag and self._rubber_band:
            self._mouse_release_band_selection(event, vp_pos, origin)
            event.accept()
            return
        if self._mouse_release_tracked_drag(event, vp_pos, origin, was_dragged):
            return
        self._mouse_release_click_selection(event, origin)

    def _mouse_release_band_selection(self, event: QMouseEvent, vp_pos, origin) -> None:
        self._rubber_band.hide()
        vp_origin = self.mapFromScene(origin)
        rect = QRect(vp_origin, vp_pos).normalized()
        if not (
            rect.width() > _MIN_SELECT_BAND_SIZE_PX
            and rect.height() > _MIN_SELECT_BAND_SIZE_PX
        ):
            return
        scene_rect = self.mapToScene(rect).boundingRect()
        new_uids = set()
        for item in self._scene.items(scene_rect, self._roping_item_selection_mode()):
            uid = item.data(0)
            if uid and self._is_selectable(uid):
                new_uids.add(uid)
        multi = bool(
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        )
        self._flush_dirty_positions()
        if multi:
            self._selected_uids ^= new_uids
        else:
            self._selected_uids = new_uids
        self._on_selection_changed()
        self.update_selection_visuals()
        self._update_cursor()

    def _mouse_release_tracked_drag(
        self, event: QMouseEvent, vp_pos, origin, was_dragged: bool
    ) -> bool:
        tracked_drag = bool(
            self._drag_plan_item_uid is not None or self._drag_multi_orig_positions
        )
        resize_release = bool(
            self._drag_plan_item_uid is not None
            and self._drag_orig_position
            and self._drag_handle_index >= 0
        )
        commit_tracked_drag = was_dragged
        release = None
        if (
            self._drag_plan_item_uid
            and self._drag_orig_position
            and (was_dragged or resize_release)
        ):
            release = self._compute_drag_release(event, vp_pos, origin)
            commit_tracked_drag = release.commit
        if not commit_tracked_drag and tracked_drag:
            self._clear_drag_tracking(restore_preview=True)
            if was_dragged:
                self.finish_intelligent_paste_placement()
                self._update_cursor()
                event.accept()
                return True
        if commit_tracked_drag and tracked_drag:
            if self._drag_plan_item_uid and self._drag_orig_position:
                self._commit_single_item_drag(release)
            if self._drag_multi_orig_positions:
                self._commit_multi_item_drag(vp_pos, origin)
            self._flush_dirty_positions()
            self._clear_drag_tracking()
            self.finish_intelligent_paste_placement()
            self._update_cursor()
            event.accept()
            return True
        return False

    def _compute_drag_release(self, event: QMouseEvent, vp_pos, origin) -> _DragRelease:
        release_sdx, release_sdy, ost_dx, ost_dy = self._scene_drag_delta(
            self.mapToScene(vp_pos), origin
        )
        release_drag_ann = self._current_annotations.get(self._drag_plan_item_uid)
        release_new_pos = self._tracked_drag_new_position(
            release_drag_ann, ost_dx, ost_dy, event
        )
        release_takeoff = self._current_takeoffs.get(self._drag_plan_item_uid)
        release_condition = (
            self._current_conditions.get(release_takeoff.condition_uid)
            if release_takeoff
            else None
        )
        if (
            release_condition
            and release_condition.is_area
            and self._drag_last_valid_new_pos
        ):
            release_new_pos = self._drag_last_valid_new_pos
        if (
            release_drag_ann
            and release_drag_ann.annotation_type
            in (ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD)
            and self._drag_handle_index >= 0
            and self._drag_last_valid_new_pos
        ):
            release_new_pos = self._drag_last_valid_new_pos
        commit_tracked_drag = self._positions_meaningfully_different(
            self._drag_orig_position,
            release_new_pos,
        )
        if release_condition and release_condition.is_attachment:
            if not self._attachment_position_valid(release_takeoff, release_new_pos):
                release_new_pos = (
                    self._drag_last_valid_new_pos or self._drag_orig_position
                )
            commit_tracked_drag = self._attachment_position_valid(
                release_takeoff, release_new_pos
            ) and self._positions_meaningfully_different(
                self._drag_orig_position, release_new_pos
            )
        return _DragRelease(
            new_pos=release_new_pos,
            condition=release_condition,
            sdx=release_sdx,
            sdy=release_sdy,
            commit=commit_tracked_drag,
        )

    def _commit_single_item_drag(self, release: _DragRelease) -> None:
        new_pos = release.new_pos
        uid = self._drag_plan_item_uid
        if uid in self._current_takeoffs:
            takeoff = self._current_takeoffs.get(uid)
            if takeoff:
                takeoff.position = new_pos
            if uid not in self._position_before_edit:
                self._position_before_edit[uid] = list(self._drag_orig_position)
            self._dirty_positions[uid] = new_pos
            condition = release.condition
            if self._drag_handle_index == -1 and condition and condition.is_area:
                self._translate_area_children_after_drag(uid, new_pos)
        elif uid in self._current_annotations:
            ann = self._current_annotations.get(uid)
            if ann:
                if ann.is_dimension:
                    self.update_drag_handle_positions(
                        new_pos,
                        uid,
                        release.sdx,
                        release.sdy,
                    )
                ann.position = new_pos
                if uid not in self._position_before_edit:
                    self._position_before_edit[uid] = list(self._drag_orig_position)
                self._dirty_ann_positions[uid] = (
                    ann.annotation_type,
                    new_pos,
                )

    def _translate_area_children_after_drag(self, uid: str, new_pos) -> None:
        parent_dx = new_pos[0] - self._drag_orig_position[0]
        parent_dy = new_pos[1] - self._drag_orig_position[1]
        child_uids = self._expanded_takeoff_transform_uids({uid}) - {uid}
        for child in self._current_takeoffs.values():
            if child.uid in child_uids:
                orig_child_pos = list(child.position)
                if child.uid not in self._position_before_edit:
                    self._position_before_edit[child.uid] = orig_child_pos
                new_child_pos = self._translate_position(
                    orig_child_pos, parent_dx, parent_dy
                )
                child.position = new_child_pos
                self._dirty_positions[child.uid] = new_child_pos

    def _commit_multi_item_drag(self, vp_pos, origin) -> None:
        _sdx, _sdy, ost_dx, ost_dy = self._scene_drag_delta(
            self.mapToScene(vp_pos), origin
        )
        new_positions = self._compute_group_translation_positions(
            self._drag_multi_orig_positions, ost_dx, ost_dy
        )
        for uid, new_pos in new_positions.items():
            orig_pos = self._drag_multi_orig_positions[uid]
            if new_pos == orig_pos:
                continue
            if uid in self._current_takeoffs:
                takeoff = self._current_takeoffs.get(uid)
                if takeoff:
                    takeoff.position = new_pos
                if uid not in self._position_before_edit:
                    self._position_before_edit[uid] = list(orig_pos)
                self._dirty_positions[uid] = new_pos
            elif uid in self._current_annotations:
                ann = self._current_annotations.get(uid)
                if ann:
                    ann.position = new_pos
                    if uid not in self._position_before_edit:
                        self._position_before_edit[uid] = list(orig_pos)
                    self._dirty_ann_positions[uid] = (
                        ann.annotation_type,
                        new_pos,
                    )

    def _mouse_release_click_selection(self, event: QMouseEvent, scene_pos) -> None:
        self._drag_handle_index = -2
        multi = bool(
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        )
        cycle_uid = None
        if (
            not multi
            and not self._press_changed_selection
            and len(self._selected_uids) == 1
        ):
            current_uid = next(iter(self._selected_uids))
            hits = self.find_takeoffs_at(scene_pos)
            if current_uid in hits and len(hits) > 1:
                cycle_uid = current_uid
        hotlink_info = self.find_hotlink_at(scene_pos)
        if hotlink_info:
            self._clear_pdf_text_selection()
            self.hotlink_clicked.emit(hotlink_info)
        else:
            self._mouse_release_select_at(scene_pos, multi, cycle_uid)
        if (
            self._cursor_mode == CURSOR_MODE_ROTATE and len(self._selected_uids) == 1
        ) and not self._create_rotate_handle(next(iter(self._selected_uids))):
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        self._update_cursor()
        event.accept()

    def _mouse_release_select_at(self, scene_pos, multi: bool, cycle_uid) -> None:
        uid = self.find_takeoff_at(scene_pos, cycle_from_uid=cycle_uid)
        if uid:
            self._clear_pdf_text_selection()
            if multi:
                if uid in self._selected_uids:
                    self._flush_dirty_positions()
                    self._selected_uids.discard(uid)
                else:
                    self._selected_uids.add(uid)
            else:
                if uid not in self._selected_uids:
                    self._flush_dirty_positions()
                self._selected_uids = {uid}
            self._on_selection_changed()
            self.update_selection_visuals()
            ann = self._current_annotations.get(uid)
            if not multi and ann is not None and ann.is_text:
                self._select_text_annotation_label(uid)
        else:
            selected_pdf_text = self.select_pdf_text_at(scene_pos)
            if not multi:
                self._flush_dirty_positions()
                self._selected_uids.clear()
            self._on_selection_changed()
            self.update_selection_visuals()
            if not selected_pdf_text:
                self._clear_pdf_text_selection()

    def _mouse_release_zoom_band(self, vp_pos) -> None:
        self._rubber_band.hide()
        vp_origin = self.mapFromScene(self._rubber_band_origin)
        self._rubber_band_origin = None
        self._zoom_press_ctrl = False
        rect = QRect(vp_origin, vp_pos).normalized()
        if (
            rect.width() > _MIN_ZOOM_BAND_SIZE_PX
            and rect.height() > _MIN_ZOOM_BAND_SIZE_PX
        ):
            scene_rect = self.mapToScene(rect).boundingRect()
            if scene_rect.isValid():
                self._mark_user_view_changed_during_load()
                self.fitInView(scene_rect, Qt.AspectRatioMode.KeepAspectRatio)
                if self.transform().m11() > self.MAX_ZOOM:
                    self.setTransform(
                        QTransform.fromScale(self.MAX_ZOOM, self.MAX_ZOOM)
                    )
                    self.centerOn(scene_rect.center())
                new_scale = self.transform().m11()
                self._zoom_debouncer.handle_scale_changed(new_scale)
                self.zoom_changed.emit(new_scale * self._scene_scale * 0.333)
                self._publish_current_page_view_state()
        elif self._cursor_mode == CURSOR_MODE_ZOOM:
            self._mark_user_view_changed_during_load()
            self._apply_zoom(self.ZOOM_FACTOR)
            self._publish_current_page_view_state()

    def _should_defer_text_annotation_press_side_effects(
        self, scene_pos: QtCore.QPointF, event: QMouseEvent, text_uid: str | None
    ) -> bool:
        if text_uid is None or not self._selected_uids:
            return False
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        ):
            return False
        hits = self.find_takeoffs_at(scene_pos)
        return len(hits) > 1 and any(uid in self._selected_uids for uid in hits)

    def _unrotate_named_view_for_resize(self, ann, uid: str) -> None:
        stored_rad = ann.stored_rotation_rad
        if stored_rad == 0.0:
            return
        coord_pos = list(ann.position[:-1])
        point_count = len(coord_pos) // 2
        cx = sum(coord_pos[0::2]) / point_count
        cy = sum(coord_pos[1::2]) / point_count
        pos = rotate_points_around(coord_pos, -math.degrees(stored_rad), cx, cy)
        self._drag_model_orig_position = list(ann.position)
        self._drag_position_before_edit_existed = uid in self._position_before_edit
        if uid not in self._position_before_edit:
            self._position_before_edit[uid] = list(ann.position)
        ann.position = pos
        self._drag_orig_position = list(pos)

    def _compute_ink_drag_position(
        self, orig_pos: list, ost_dx: float, ost_dy: float
    ) -> list:
        pos = list(orig_pos)
        start = 1 if len(pos) % 2 == 1 else 0
        if len(pos) - start < _POINT_COORDINATE_COUNT:
            return pos
        snapped_dx, snapped_dy = self._snapped_anchor_move(
            pos[start], pos[start + 1], ost_dx, ost_dy
        )
        for index in range(start, len(pos) - 1, 2):
            pos[index] = pos[index] + snapped_dx
            pos[index + 1] = pos[index + 1] + snapped_dy
        return pos

    def _translate_group_plan_item_position(
        self, uid: str, orig_pos: list, ost_dx: float, ost_dy: float
    ) -> list:
        ann = self._current_annotations.get(uid)
        if ann and ann.is_ink:
            pos = list(orig_pos)
            start = 1 if len(pos) % 2 == 1 else 0
            for index in range(start, len(pos) - 1, 2):
                pos[index] += ost_dx
                pos[index + 1] += ost_dy
            return pos
        if ann and ann.is_text:
            pos = list(orig_pos)
            if len(pos) >= _POINT_COORDINATE_COUNT:
                pos[0] += ost_dx
                pos[1] += ost_dy
            return pos
        return self._translate_position(orig_pos, ost_dx, ost_dy)

    def _snapped_group_translation_delta(
        self, ost_dx: float, ost_dy: float
    ) -> tuple[float, float]:
        guided_x, guided_y = self.intelligent_paste_guided_axes()
        return (
            ost_dx if guided_x else self.snap_ost(ost_dx),
            ost_dy if guided_y else self.snap_ost(ost_dy),
        )

    def _snapped_multi_drag_scene_delta(
        self,
        uid: str,
        orig_pos: list,
        new_pos: list,
        fallback_sdx: float,
        fallback_sdy: float,
    ) -> QtCore.QPointF:
        ann = self._current_annotations.get(uid)
        start = 1 if ann and ann.is_ink and len(orig_pos) % 2 == 1 else 0
        if (
            len(orig_pos) - start < _POINT_COORDINATE_COUNT
            or len(new_pos) - start < _POINT_COORDINATE_COUNT
        ):
            return QtCore.QPointF(fallback_sdx, fallback_sdy)
        item_sdx, item_sdy = self.ost_to_scene_delta(
            new_pos[start] - orig_pos[start],
            new_pos[start + 1] - orig_pos[start + 1],
        )
        return QtCore.QPointF(item_sdx, item_sdy)

    def _area_child_parent_map(self, parent_uids, child_uids=None) -> dict:
        parent_uids = set(parent_uids)
        expanded = self._expanded_takeoff_transform_uids(parent_uids)
        candidates = expanded if child_uids is None else set(child_uids)
        result = {}
        for uid in candidates:
            child = self._current_takeoffs.get(uid)
            if child is None:
                continue
            ancestor = child.parent_uid
            seen = {uid}
            while ancestor in expanded and ancestor not in seen:
                seen.add(ancestor)
                parent = self._current_takeoffs.get(ancestor)
                condition = (
                    self._current_conditions.get(parent.condition_uid)
                    if parent
                    else None
                )
                if condition is None or not condition.is_area:
                    break
                if ancestor in parent_uids:
                    result[uid] = ancestor
                ancestor = parent.parent_uid
        return result

    @staticmethod
    def _translate_position(position: list, ost_dx: float, ost_dy: float) -> list:
        translated = list(position)
        for index in range(0, len(translated) - 1, 2):
            translated[index] += ost_dx
            translated[index + 1] += ost_dy
        return translated

    def _compute_group_translation_positions(
        self,
        orig_positions: dict,
        ost_dx: float,
        ost_dy: float,
        *,
        preserve_zero_axes: bool = False,
    ) -> dict:
        group_dx, group_dy = self._snapped_group_translation_delta(ost_dx, ost_dy)
        child_parent_by_uid = self._area_child_parent_map(
            orig_positions, child_uids=orig_positions
        )
        new_positions = {}
        for uid, orig_pos in orig_positions.items():
            if uid in child_parent_by_uid:
                continue
            new_pos = self._translate_group_plan_item_position(
                uid, orig_pos, group_dx, group_dy
            )
            if preserve_zero_axes:
                ann = self._current_annotations.get(uid)
                start = 1 if ann and ann.is_ink and len(orig_pos) % 2 == 1 else 0
                if ost_dx == 0:
                    for index in range(start, len(new_pos) - 1, 2):
                        new_pos[index] = orig_pos[index]
                if ost_dy == 0:
                    for index in range(start + 1, len(new_pos), 2):
                        new_pos[index] = orig_pos[index]
            new_positions[uid] = new_pos
        for child_uid, parent_uid in child_parent_by_uid.items():
            child_orig = orig_positions.get(child_uid)
            parent_orig = orig_positions.get(parent_uid)
            parent_new = new_positions.get(parent_uid)
            if (
                child_orig is None
                or parent_orig is None
                or parent_new is None
                or len(parent_orig) < _POINT_COORDINATE_COUNT
                or len(parent_new) < _POINT_COORDINATE_COUNT
            ):
                continue
            parent_dx = parent_new[0] - parent_orig[0]
            parent_dy = parent_new[1] - parent_orig[1]
            new_positions[child_uid] = self._translate_position(
                child_orig, parent_dx, parent_dy
            )
        if not self._takeoff_children_valid_for_geometry_changes(new_positions):
            return {uid: list(position) for uid, position in orig_positions.items()}
        return new_positions

    def _update_snapped_multi_drag_preview(
        self, scene_dx: float, scene_dy: float, ost_dx: float, ost_dy: float
    ) -> bool:
        group_dx, group_dy = self._snapped_group_translation_delta(ost_dx, ost_dy)
        fallback_sdx, fallback_sdy = self.ost_to_scene_delta(group_dx, group_dy)
        fallback_delta = QtCore.QPointF(fallback_sdx, fallback_sdy)
        preview_delta_by_uid = {}
        new_positions = self._compute_group_translation_positions(
            self._drag_multi_orig_positions, ost_dx, ost_dy
        )
        for uid, new_pos in new_positions.items():
            orig_pos = self._drag_multi_orig_positions[uid]
            delta = self._snapped_multi_drag_scene_delta(
                uid, orig_pos, new_pos, scene_dx, scene_dy
            )
            preview_delta_by_uid[uid] = delta
            for item in self._uid_to_items.get(uid, []):
                orig = self._drag_item_orig_positions.get(id(item))
                if orig is not None:
                    item.setPos(orig + delta)
        for item in self._selection_items:
            orig = self._drag_item_orig_positions.get(id(item))
            if orig is not None:
                delta = preview_delta_by_uid.get(item.data(0), fallback_delta)
                item.setPos(orig + delta)
        return any(
            self._positions_meaningfully_different(
                self._drag_multi_orig_positions[uid], position
            )
            for uid, position in new_positions.items()
        )

    def _move_selection_items_by_uid_delta(
        self, delta_by_uid: dict, fallback_delta: QtCore.QPointF
    ) -> None:
        for item in self._selection_items:
            delta = delta_by_uid.get(item.data(0), fallback_delta)
            item.moveBy(delta.x(), delta.y())

    def _apply_position_keyboard_move(self, ost_dx: float, ost_dy: float) -> bool:
        group_dx, group_dy = self._snapped_group_translation_delta(ost_dx, ost_dy)
        fallback_sdx, fallback_sdy = self.ost_to_scene_delta(group_dx, group_dy)
        fallback_delta = QtCore.QPointF(fallback_sdx, fallback_sdy)
        delta_by_uid = {}
        moved = False
        orig_positions = {}
        for uid in self._selected_uids:
            takeoff = self._current_takeoffs.get(uid)
            ann = self._current_annotations.get(uid)
            if takeoff is not None:
                orig_pos = list(takeoff.position)
            elif ann is not None and ann.is_interactive and ann.has_valid_position:
                orig_pos = list(ann.position)
            else:
                continue
            if not orig_pos:
                continue
            orig_positions[uid] = orig_pos
        for child_uid in self._area_child_parent_map(orig_positions):
            child = self._current_takeoffs.get(child_uid)
            if child is not None and child.position:
                orig_positions[child_uid] = list(child.position)
        new_positions = self._compute_group_translation_positions(
            orig_positions,
            ost_dx,
            ost_dy,
            preserve_zero_axes=True,
        )
        for uid, new_pos in new_positions.items():
            orig_pos = orig_positions[uid]
            if new_pos == orig_pos:
                continue
            takeoff = self._current_takeoffs.get(uid)
            ann = self._current_annotations.get(uid)
            delta = self._snapped_multi_drag_scene_delta(
                uid, orig_pos, new_pos, fallback_sdx, fallback_sdy
            )
            delta_by_uid[uid] = delta
            for item in self._uid_to_items.get(uid, []):
                item.moveBy(delta.x(), delta.y())
            if uid not in self._position_before_edit:
                self._position_before_edit[uid] = orig_pos
            if takeoff is not None:
                takeoff.position = new_pos
                self._dirty_positions[uid] = new_pos
            else:
                ann.position = new_pos
                self._dirty_ann_positions[uid] = (ann.annotation_type, new_pos)
            moved = True
        if moved:
            self._move_selection_items_by_uid_delta(delta_by_uid, fallback_delta)
            self._keyboard_move_dirty = True
        return moved

    def _compute_ann_resize(
        self, ann, orig_pos, ost_dx, ost_dy, handle_idx, corner_count
    ):
        atype = ann.annotation_type
        if atype in (ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD):
            return self.compute_new_position(
                orig_pos,
                ost_dx,
                ost_dy,
                handle_idx,
                corner_count,
            )
        if atype in (
            ANNOTATION_TYPE_LINE,
            ANNOTATION_TYPE_ARROW,
            ANNOTATION_TYPE_DIMENSION,
        ):
            return self.compute_new_position(
                orig_pos,
                ost_dx,
                ost_dy,
                handle_idx,
                0,
            )
        turn = annotation_box_turn(ann, orig_pos)
        if not turn.degrees:
            return self._compute_box_resize(
                ann, orig_pos, ost_dx, ost_dy, handle_idx, corner_count
            )
        straight = replace(
            ann, position=turn_annotation_box(ann, orig_pos, turn, -turn.degrees)
        )
        resized = self._compute_box_resize(
            straight,
            straight.position,
            *rotate_points_around([ost_dx, ost_dy], -turn.degrees, 0.0, 0.0),
            handle_idx,
            corner_count,
        )
        return turn_annotation_box(ann, resized, turn, turn.degrees)

    def _compute_box_resize(
        self, ann, orig_pos, ost_dx, ost_dy, handle_idx, corner_count
    ):
        atype = ann.annotation_type
        bbox = ann.get_bbox_ost()
        if not bbox:
            return list(orig_pos)
        ox1, oy1, ox2, oy2 = bbox
        dx = self.snap_ost(ost_dx)
        dy = self.snap_ost(ost_dy)
        nx1, ny1, nx2, ny2 = self._apply_bbox_handle(
            ox1,
            oy1,
            ox2,
            oy2,
            handle_idx,
            corner_count,
            dx,
            dy,
        )
        pos = list(orig_pos)
        if atype == ANNOTATION_TYPE_TEXT and len(pos) >= _TEXT_BOX_POSITION_LENGTH:
            pos[2] = abs(nx2 - nx1)
            pos[3] = abs(ny2 - ny1)
            pos[0] = (nx1 + nx2) / 2
            pos[1] = (ny1 + ny2) / 2
            return pos
        ow = ox2 - ox1
        oh = oy2 - oy1
        n_pairs = len(pos) // 2
        for i in range(n_pairs):
            px, py = pos[i * 2], pos[i * 2 + 1]
            pos[i * 2] = (
                nx1 + (px - ox1) / ow * (nx2 - nx1)
                if abs(ow) > _MIN_BOX_EXTENT
                else nx1
            )
            pos[i * 2 + 1] = (
                ny1 + (py - oy1) / oh * (ny2 - ny1)
                if abs(oh) > _MIN_BOX_EXTENT
                else ny1
            )
        return pos

    @staticmethod
    def _apply_bbox_handle(x1, y1, x2, y2, handle_idx, corner_count, dx, dy):
        if handle_idx < corner_count:
            if handle_idx == 0:
                x1 += dx
                y1 += dy
            elif handle_idx == 1:
                x2 += dx
                y1 += dy
            elif handle_idx == _BOTTOM_RIGHT_HANDLE:
                x2 += dx
                y2 += dy
            elif handle_idx == _BOTTOM_LEFT_HANDLE:
                x1 += dx
                y2 += dy
        else:
            edge = handle_idx - corner_count
            if edge == 0:
                y1 += dy
            elif edge == 1:
                x2 += dx
            elif edge == _BOTTOM_EDGE:
                y2 += dy
            elif edge == _LEFT_EDGE:
                x1 += dx
        return x1, y1, x2, y2

    def _is_handle_info_at_viewport_pos(self, info, vp_pos) -> bool:
        center = info.item.mapToScene(QtCore.QPointF(0.0, 0.0))
        handle_vp = self.mapFromScene(center)
        half = info.item.rect().width() / 2
        return (
            abs(vp_pos.x() - handle_vp.x()) <= half + 2
            and abs(vp_pos.y() - handle_vp.y()) <= half + 2
        )

    def _update_rotation_handle_preview(self, snapped_deg: float) -> None:
        if (
            self._rotate_handle_item is None
            or self._rotate_line_item is None
            or self._rotate_line_outline_item is None
        ):
            return
        new_angle_rad = math.radians(self._rotate_handle_start_angle_deg + snapped_deg)
        cx = self._rotate_center_scene.x()
        cy = self._rotate_center_scene.y()
        new_hx = cx + self._rotate_handle_radius * math.cos(new_angle_rad)
        new_hy = cy + self._rotate_handle_radius * math.sin(new_angle_rad)
        self._rotate_handle_item.setPos(new_hx, new_hy)
        self._rotate_line_item.setLine(cx, cy, new_hx, new_hy)
        self._rotate_line_outline_item.setLine(cx, cy, new_hx, new_hy)

    def _selected_area_slope_uid(self) -> str:
        if not self._editing_enabled or len(self._selected_uids) != 1:
            return ""
        uid = next(iter(self._selected_uids))
        takeoff = self._current_takeoffs.get(uid)
        if (
            not takeoff
            or takeoff.is_hole
            or len(takeoff.position) < _MIN_AREA_POSITION_LENGTH
        ):
            return ""
        condition = self._current_conditions.get(takeoff.condition_uid)
        if (
            not condition
            or not condition.is_area
            or not condition.layer_visible
            or not abs(condition.rise)
            or not abs(condition.run)
        ):
            return ""
        return uid

    def _create_slope_rotate_handle(self) -> bool:
        uid = self._selected_area_slope_uid()
        if not uid:
            return False
        takeoff = self._current_takeoffs[uid]
        return self._create_rotate_handle(
            {uid},
            start_angle_degrees=math.degrees(takeoff.rotation),
            slope_mode=True,
        )

    def _apply_slope_rotation(self, uid: str | None, snapped_deg: float) -> None:
        if not uid:
            return
        takeoff = self._current_takeoffs.get(uid)
        if takeoff is None:
            return
        orig_rotation = self._rotation_drag_orig_rotations.get(uid, takeoff.rotation)
        if uid not in self._rotation_before_edit:
            self._rotation_before_edit[uid] = orig_rotation
        new_rotation = orig_rotation + math.radians(snapped_deg)
        takeoff.rotation = new_rotation
        self._dirty_rotations[uid] = new_rotation
        self._flush_dirty_rotations()

    def _apply_single_rotation(self, uid: str, snapped_deg: float) -> None:
        ann = self._current_annotations.get(uid)
        if ann and ann.is_interactive:
            if not ann.can_rotate:
                return
            orig_pos = self._rotation_drag_orig_positions[uid]
            sc = self._element_center(
                uid, self._scene_builder.get_coordinate_system(), "ost"
            )
            cx, cy = sc or (orig_pos[0], orig_pos[1])
            new_pos = _rotate_annotation(ann, orig_pos, snapped_deg, cx, cy)
            ann.position = new_pos
            if uid not in self._position_before_edit:
                self._position_before_edit[uid] = list(orig_pos)
            self._dirty_ann_positions[uid] = (ann.annotation_type, new_pos)
            self._flush_dirty_positions()
            return
        takeoff = self._current_takeoffs[uid]
        condition = self._current_conditions.get(takeoff.condition_uid)
        is_count = condition is not None and condition.is_count
        is_attachment = condition is not None and condition.is_attachment
        is_area = condition is not None and condition.is_area
        is_linear = condition is not None and condition.is_linear
        is_curved = is_linear and takeoff.curve >= 0
        orig_pos = self._rotation_drag_orig_positions[uid]
        if is_count or is_attachment:
            orig_rot = self._rotation_drag_orig_rotations[uid]
            new_rotation = orig_rot + math.radians(snapped_deg)
            if is_attachment and not self._attachment_position_valid(
                takeoff,
                orig_pos,
                rotation=new_rotation,
            ):
                return
            if uid not in self._rotation_before_edit:
                self._rotation_before_edit[uid] = orig_rot
            takeoff.rotation = new_rotation
            self._dirty_rotations[uid] = new_rotation
            self._flush_dirty_rotations()
        else:
            new_pos = rotate_position_coords(
                orig_pos,
                snapped_deg,
                is_area,
                is_curved,
                is_linear,
                linear_geom=self._linear_geom,
            )
            if (
                is_area
                and takeoff.is_hole
                and takeoff.parent_uid
                and not self._validate_hole_position(
                    takeoff,
                    new_pos,
                )
            ):
                for item in self._uid_to_items.get(uid, []):
                    if isinstance(item, QGraphicsPathItem):
                        item.setRotation(0.0)
                        item.setTransformOriginPoint(0.0, 0.0)
                self.update_selection_visuals()
                self._create_rotate_handle(uid)
                return
            if uid not in self._position_before_edit:
                self._position_before_edit[uid] = list(orig_pos)
            takeoff.position = new_pos
            self._dirty_positions[uid] = new_pos
            if is_area:
                self._rotate_area_children(uid, orig_pos, snapped_deg)
            if self._dirty_rotations:
                self._flush_rotation_group()
            else:
                self._flush_dirty_positions()

    def _rotate_area_children(
        self,
        parent_uid: str,
        orig_pos: list[float],
        snapped_deg: float,
        excluded_uids=None,
    ) -> None:
        n_parent = len(orig_pos) // 2
        if n_parent < _MIN_POLYGON_POINTS:
            return
        excluded_uids = excluded_uids or set()
        pcx, pcy = polygon_centroid(orig_pos, n_parent)
        descendants = self._expanded_takeoff_transform_uids({parent_uid}) - {parent_uid}
        for child in self._current_takeoffs.values():
            if child.uid not in descendants or child.uid in excluded_uids:
                continue
            child_orig = list(child.position)
            if child.uid not in self._position_before_edit:
                self._position_before_edit[child.uid] = child_orig
            child_new = rotate_points_around(child_orig, snapped_deg, pcx, pcy)
            child.position = child_new
            self._dirty_positions[child.uid] = child_new
            condition = self._current_conditions.get(child.condition_uid)
            if condition is not None and (
                condition.is_count or condition.is_attachment
            ):
                child_orig_rotation = child.rotation
                if child.uid not in self._rotation_before_edit:
                    self._rotation_before_edit[child.uid] = child_orig_rotation
                child_new_rotation = child_orig_rotation + math.radians(snapped_deg)
                child.rotation = child_new_rotation
                self._dirty_rotations[child.uid] = child_new_rotation

    def _multi_rotation_takeoff_candidates(
        self, snapped_deg: float
    ) -> tuple[dict, dict]:
        ost_cx, ost_cy = self._rotate_ost_center
        position_overrides = {}
        rotation_overrides = {}
        selected_takeoff_uids = set()
        for uid in self._selected_uids:
            takeoff = self._current_takeoffs.get(uid)
            orig_pos = self._rotation_drag_orig_positions.get(uid)
            if takeoff is None or orig_pos is None:
                continue
            selected_takeoff_uids.add(uid)
            position_overrides[uid] = rotate_points_around(
                orig_pos, snapped_deg, ost_cx, ost_cy
            )
            condition = self._current_conditions.get(takeoff.condition_uid)
            if condition is not None and (
                condition.is_count or condition.is_attachment
            ):
                rotation_overrides[uid] = self._rotation_drag_orig_rotations[
                    uid
                ] + math.radians(snapped_deg)
        for uid in (
            self._expanded_takeoff_transform_uids(selected_takeoff_uids)
            - selected_takeoff_uids
        ):
            child = self._current_takeoffs[uid]
            position_overrides[uid] = rotate_points_around(
                child.position, snapped_deg, ost_cx, ost_cy
            )
            child_condition = self._current_conditions.get(child.condition_uid)
            if child_condition is not None and (
                child_condition.is_count or child_condition.is_attachment
            ):
                rotation_overrides[uid] = child.rotation + math.radians(snapped_deg)
        return position_overrides, rotation_overrides

    def _apply_multi_rotation(self, snapped_deg: float) -> None:
        ost_cx, ost_cy = self._rotate_ost_center
        position_overrides, rotation_overrides = (
            self._multi_rotation_takeoff_candidates(snapped_deg)
        )
        if not self._takeoff_children_valid_for_geometry_changes(
            position_overrides, rotation_overrides
        ):
            return
        has_positions = False
        has_rotations = False
        rotated_uids = set()
        for uid in self._selected_uids:
            if uid not in self._rotation_drag_orig_positions:
                continue
            orig_pos = self._rotation_drag_orig_positions[uid]
            if uid not in self._position_before_edit:
                self._position_before_edit[uid] = list(orig_pos)
            ann = self._current_annotations.get(uid)
            if ann and ann.is_interactive:
                if not ann.can_rotate:
                    continue
                new_pos = _rotate_annotation(ann, orig_pos, snapped_deg, ost_cx, ost_cy)
                ann.position = new_pos
                self._dirty_ann_positions[uid] = (ann.annotation_type, new_pos)
                has_positions = True
                continue
            takeoff = self._current_takeoffs[uid]
            condition = self._current_conditions.get(takeoff.condition_uid)
            new_pos = position_overrides[uid]
            takeoff.position = new_pos
            self._dirty_positions[uid] = new_pos
            rotated_uids.add(uid)
            has_positions = True
            if condition and (condition.is_count or condition.is_attachment):
                orig_rot = self._rotation_drag_orig_rotations[uid]
                if uid not in self._rotation_before_edit:
                    self._rotation_before_edit[uid] = orig_rot
                new_rotation = rotation_overrides[uid]
                takeoff.rotation = new_rotation
                self._dirty_rotations[uid] = new_rotation
                has_rotations = True
        for uid in position_overrides.keys() - rotated_uids:
            takeoff = self._current_takeoffs[uid]
            self._position_before_edit.setdefault(uid, list(takeoff.position))
            takeoff.position = position_overrides[uid]
            self._dirty_positions[uid] = position_overrides[uid]
            if uid in rotation_overrides:
                self._rotation_before_edit.setdefault(uid, takeoff.rotation)
                takeoff.rotation = rotation_overrides[uid]
                self._dirty_rotations[uid] = rotation_overrides[uid]
        if has_positions or has_rotations:
            self._flush_rotation_group()

    def _selected_rotation_preview_uids(self) -> set:
        selected = {uid for uid in self._selected_uids if self._is_rotatable_uid(uid)}
        return self._expanded_takeoff_transform_uids(selected)

    def rotate_selected_takeoffs(self, degrees: float) -> None:
        self._transform_selected_takeoffs("rotate", degrees=degrees)

    def flip_selected_takeoffs(self, horizontal: bool) -> None:
        self._transform_selected_takeoffs("flip", horizontal=horizontal)

    def _selected_takeoff_uids_for_transform(self) -> set:
        if not self._editing_enabled:
            return set()
        return {
            uid
            for uid in self._selected_uids
            if uid in self._current_takeoffs and self._current_takeoffs[uid].position
        }

    def _takeoff_transform_center(self, uids: set):
        coordinate_system = self._scene_builder.get_coordinate_system()
        screen_pixels_per_ost = coordinate_system.ost_to_screen_pixels(1.0)
        minimum_point_dimension = (
            MINIMUM_RENDERED_POINT_TAKEOFF_SIZE / screen_pixels_per_ost
        )
        minimum_linear_thickness = (
            MINIMUM_RENDERED_LINEAR_THICKNESS / screen_pixels_per_ost
        )
        left = None
        top = None
        right = None
        bottom = None
        for uid in uids:
            takeoff = self._current_takeoffs[uid]
            condition = self._current_conditions[takeoff.condition_uid]
            bounds = compute_takeoff_footprint_bounds(
                takeoff,
                condition,
                self._linear_geom,
                minimum_point_dimension,
                minimum_linear_thickness,
            )
            if bounds is None:
                return None
            item_left, item_top, item_right, item_bottom = bounds
            left = item_left if left is None else min(left, item_left)
            top = item_top if top is None else min(top, item_top)
            right = item_right if right is None else max(right, item_right)
            bottom = item_bottom if bottom is None else max(bottom, item_bottom)
        if left is None or top is None or right is None or bottom is None:
            return None
        return (left + right) / 2.0, (top + bottom) / 2.0

    def _expanded_takeoff_transform_uids(self, selected_uids: set) -> set:
        parents = {
            uid
            for uid in selected_uids
            if (takeoff := self._current_takeoffs.get(uid)) is not None
            and (condition := self._current_conditions.get(takeoff.condition_uid))
            is not None
            and condition.is_area
        }
        return set(selected_uids) | expand_takeoff_uids_with_descendants(
            self._current_takeoffs.values(), parents
        )

    def _can_transform_now(
        self, transform_kind: str, degrees: float, horizontal: bool
    ) -> bool:
        if self.request_geometry_edit_lease(set(self._selected_uids)):
            return True
        if self._transform_waiting_for_lease is None:
            self._transform_waiting_for_lease = (
                frozenset(self._selected_uids),
                transform_kind,
                degrees,
                horizontal,
            )
        return False

    def _transform_selected_takeoffs(
        self, transform_kind: str, degrees: float = 0.0, horizontal: bool = False
    ) -> None:
        if transform_kind not in ("rotate", "flip"):
            raise unknown_takeoff_transform(transform_kind)
        selected_uids = self._selected_takeoff_uids_for_transform()
        if not selected_uids:
            return
        if not self._can_transform_now(transform_kind, degrees, horizontal):
            return
        center = self._takeoff_transform_center(selected_uids)
        if center is None:
            return
        center_x, center_y = center
        degrees = self._model_rotation_degrees(degrees)
        horizontal = self._model_flip_is_horizontal(horizontal)
        affected_uids = self._expanded_takeoff_transform_uids(selected_uids)
        position_overrides = {}
        rotation_overrides = {}
        for uid in affected_uids:
            takeoff = self._current_takeoffs.get(uid)
            if not takeoff or not takeoff.position:
                continue
            condition = self._current_conditions.get(takeoff.condition_uid)
            if transform_kind == "rotate":
                position_overrides[uid] = rotate_points_around(
                    takeoff.position, degrees, center_x, center_y
                )
            else:
                position_overrides[uid] = mirror_position_coords(
                    takeoff.position,
                    center_x,
                    center_y,
                    horizontal,
                    is_curved=bool(
                        condition and condition.is_linear and takeoff.curve >= 0
                    ),
                )
            if condition and (condition.is_count or condition.is_attachment):
                if transform_kind == "rotate":
                    rotation_overrides[uid] = takeoff.rotation + math.radians(degrees)
                else:
                    rotation_overrides[uid] = mirror_point_takeoff_rotation(
                        takeoff.rotation, horizontal
                    )
        if not self._takeoff_children_valid_for_geometry_changes(
            position_overrides, rotation_overrides
        ):
            return
        has_changes = False
        for uid in affected_uids:
            takeoff = self._current_takeoffs.get(uid)
            if not takeoff or not takeoff.position:
                continue
            condition = self._current_conditions.get(takeoff.condition_uid)
            orig_pos = list(takeoff.position)
            new_pos = position_overrides[uid]
            if uid not in self._position_before_edit:
                self._position_before_edit[uid] = orig_pos
            takeoff.position = new_pos
            self._dirty_positions[uid] = new_pos
            has_changes = True
            if condition and (condition.is_count or condition.is_attachment):
                orig_rotation = takeoff.rotation
                if uid not in self._rotation_before_edit:
                    self._rotation_before_edit[uid] = orig_rotation
                new_rotation = rotation_overrides[uid]
                takeoff.rotation = new_rotation
                self._dirty_rotations[uid] = new_rotation
        if has_changes:
            self._flush_rotation_group()
            self._restore_rotation_handles_if_needed()

    def _restore_rotation_handles_if_needed(self) -> None:
        if self._cursor_mode == CURSOR_MODE_SLOPE_ROTATE:
            if not self._create_slope_rotate_handle():
                self._apply_cursor_mode(CURSOR_MODE_SELECT)
                self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
            return
        if self._cursor_mode != CURSOR_MODE_ROTATE:
            return
        if not self._selected_uids:
            self._remove_rotate_handle()
            return
        self.update_selection_visuals(emit=False)
        if not self._create_rotate_handle(self._selected_uids):
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)

    def _handle_align_key(self, event) -> bool:
        key = event.key()
        if key == KEY_CANCEL:
            self.cancel_overlay_move_mode(restore_preview=True)
        elif key in (KEY_APPLY_OVERLAY_ALIGNMENT, KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD):
            self.apply_overlay_alignment()
        elif key == KEY_REMOVE_ALIGNMENT_POINT:
            self.remove_last_overlay_alignment_point()
            self._update_overlay_align_magnifier(self._last_mouse_vp_pos)
        else:
            return False
        event.accept()
        return True

    def keyPressEvent(self, event) -> None:
        if event.key() == KEY_CANCEL and self.is_text_annotation_inline_edit_active():
            self._finish_active_inline_text_edit(commit=False)
            event.accept()
            return
        if self.is_text_annotation_inline_edit_active():
            super().keyPressEvent(event)
            return
        if (
            self._advanced_mouse_controls_active()
            and event.key() == KEY_ZOOM_MODIFIER
            and not event.isAutoRepeat()
        ):
            self._ctrl_held = True
            self._update_cursor()
        if (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ) and self._handle_control_key_press(event):
            return
        if self._handle_mode_cancel_key(event):
            return
        if self._handle_selection_key_press(event):
            return
        super().keyPressEvent(event)

    def focusNextPrevChild(self, forward: bool) -> bool:
        item = self._active_inline_text_item()
        if (
            self._editing_text_annotation_uid is not None
            and item is not None
            and item.hasFocus()
        ):
            self._finish_active_inline_text_edit(commit=True)
        return super().focusNextPrevChild(forward)

    def _handle_control_key_press(self, event) -> bool:
        if event.key() == KEY_UNDO and self._editing_enabled:
            self.undo_requested.emit()
        elif event.key() == KEY_REDO and self._editing_enabled:
            self.redo_requested.emit()
        elif event.key() == KEY_COPY and self.copy_selected_pdf_text():
            pass
        elif event.key() == KEY_COPY and self._selected_uids:
            self.copy_requested.emit(list(self._selected_uids))
        elif event.key() == KEY_PASTE and self._paste_allowed():
            self.paste_requested.emit()
        elif (
            event.key() == KEY_DUPLICATE
            and self._editing_enabled
            and self._selected_uids
        ):
            self.duplicate_selected()
        elif (
            event.key() == KEY_ROTATE
            and self._selection_enabled
            and self._editing_enabled
            and self._selected_uids
        ):
            self._toggle_rotate_mode_from_key(event)
        else:
            return False
        event.accept()
        return True

    def _toggle_rotate_mode_from_key(self, event) -> None:
        if self._cursor_mode == CURSOR_MODE_PLACE:
            self._exit_place_mode()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            if self._cursor_mode == CURSOR_MODE_SLOPE_ROTATE:
                self._remove_rotate_handle()
                self._apply_cursor_mode(CURSOR_MODE_SELECT)
                self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
            else:
                self.clear_place_preview()
                if self._create_slope_rotate_handle():
                    self._apply_cursor_mode(CURSOR_MODE_SLOPE_ROTATE)
                    self.cursor_mode_change_requested.emit(CURSOR_MODE_SLOPE_ROTATE)
            return
        if self._rotate_handle_uid is not None:
            self._remove_rotate_handle()
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        else:
            self.clear_place_preview()
            if self._create_rotate_handle(self._selected_uids):
                self._apply_cursor_mode(CURSOR_MODE_ROTATE)
                self.cursor_mode_change_requested.emit(CURSOR_MODE_ROTATE)

    def _is_dragging_items(self) -> bool:
        return self._drag_plan_item_uid is not None or bool(
            self._drag_multi_orig_positions
        )

    def _cancel_item_drag(self) -> None:
        self._cancel_active_drag_interaction(restore_preview=True)
        self.finish_intelligent_paste_placement()
        if self._press_changed_selection:
            self._press_changed_selection = False
            self.set_selected_uids(self._selection_before_press)
        else:
            self.update_selection_visuals(emit=False)
            self._restore_rotation_handles_if_needed()
        self._update_cursor()

    def _handle_mode_cancel_key(self, event) -> bool:
        if event.key() == KEY_CANCEL and self._is_dragging_items():
            self._cancel_item_drag()
        elif (
            self._cursor_mode in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
            and event.key() == KEY_CANCEL
        ):
            self._remove_rotate_handle()
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        elif self._intelligent_paste_active and event.key() == KEY_CANCEL:
            self._cancel_active_drag_interaction(restore_preview=True)
            self.finish_intelligent_paste_placement()
            self._update_cursor()
        elif (
            self._cursor_mode == CURSOR_MODE_PASTE_BACKOUT and event.key() == KEY_CANCEL
        ):
            self.cancel_paste_backout()
        elif (
            self._cursor_mode
            in (CURSOR_MODE_MOVE_OVERLAY, CURSOR_MODE_MOVE_OVERLAY_HANDLE)
            and event.key() == KEY_CANCEL
        ):
            self.cancel_overlay_move_mode(restore_preview=True)
        elif self._cursor_mode == CURSOR_MODE_ALIGN_OVERLAY and self._handle_align_key(
            event
        ):
            return True
        elif self._cursor_mode == CURSOR_MODE_PLACE and event.key() == KEY_CANCEL:
            self.finish_intelligent_paste_placement()
            self._cancel_last_place_point()
        elif (
            self._cursor_mode == CURSOR_MODE_ANNOTATION_PLACE
            and event.key() == KEY_CANCEL
        ):
            self.finish_intelligent_paste_placement()
            self._exit_annotation_place_mode()
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        else:
            return False
        event.accept()
        return True

    def _cancel_last_place_point(self) -> None:
        if self._place_points:
            self._place_points.pop()
            self.clear_place_preview()
            if self._place_points:
                if self._last_mouse_vp_pos is not None:
                    scene_pos = self.mapToScene(self._last_mouse_vp_pos)
                    self.update_place_preview(scene_pos)
                self.viewport().update()
            else:
                self._place_linear_dragging = False
                self._place_area_rect_dragging = False
                self._set_area_placement_in_progress(False)
        else:
            self._place_linear_dragging = False
            self._place_area_rect_dragging = False
            self.clear_place_preview()
            self._set_area_placement_in_progress(False)

    def _handle_selection_key_press(self, event) -> bool:
        if (
            self._editing_enabled
            and self._selected_uids
            and event.key() == KEY_DELETE_SELECTION
        ):
            self.delete_selected()
            event.accept()
            return True
        if (
            self._selection_enabled
            and self._cursor_mode == CURSOR_MODE_SELECT
            and event.key() == KEY_SELECT_ALL
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self.select_all()
            event.accept()
            return True
        if (
            self._selection_enabled
            and self._editing_enabled
            and self._cursor_mode
            in (
                CURSOR_MODE_SELECT,
                CURSOR_MODE_PLACE,
                CURSOR_MODE_ANNOTATION_PLACE,
                CURSOR_MODE_ROTATE,
            )
            and self._selected_uids
            and event.key() in NUDGE_KEYS
        ):
            return self._nudge_selection_from_key(event)
        return False

    def _nudge_selection_from_key(self, event) -> bool:
        if self._rotation_drag_active or self._is_dragging_items():
            event.accept()
            return True
        if not self.request_geometry_edit_lease(set(self._selected_uids)):
            event.accept()
            return True
        step = self._snap_increments if self._snap_increments > 0 else 1.0
        key = event.key()
        ost_dx = (
            -step
            if key == KEY_NUDGE_LEFT
            else (step if key == KEY_NUDGE_RIGHT else 0.0)
        )
        ost_dy = (
            -step if key == KEY_NUDGE_UP else (step if key == KEY_NUDGE_DOWN else 0.0)
        )
        moved = self._apply_position_keyboard_move(ost_dx, ost_dy)
        if moved:
            self._restore_rotation_handles_if_needed()
        attachment_selected = any(
            (takeoff := self._current_takeoffs.get(uid)) is not None
            and (condition := self._current_conditions.get(takeoff.condition_uid))
            is not None
            and condition.is_attachment
            for uid in self._selected_uids
        )
        if moved or attachment_selected:
            event.accept()
            return True
        return False

    def keyReleaseEvent(self, event) -> None:
        if event.key() in NUDGE_KEYS:
            if event.isAutoRepeat():
                event.accept()
                return
            if self._keyboard_move_dirty:
                self._keyboard_move_dirty = False
                self._flush_dirty_positions()
                event.accept()
                return
        if event.key() == KEY_ZOOM_MODIFIER and not event.isAutoRepeat():
            self._ctrl_held = False
            if self._zoom_press_ctrl:
                self._cancel_active_drag_interaction(restore_preview=True)
            self._update_cursor()
        super().keyReleaseEvent(event)

    def _is_over_rotate_handle(self, vp_pos) -> bool:
        if self._rotate_handle_item is None or vp_pos is None:
            return False
        handle_vp = self.mapFromScene(self._rotate_handle_item.pos())
        return (
            math.hypot(vp_pos.x() - handle_vp.x(), vp_pos.y() - handle_vp.y())
            <= _ROTATE_HANDLE_HIT_RADIUS_PX
        )

    def _has_active_cursor_press(self) -> bool:
        return bool(
            self._select_band_origin is not None
            and QApplication.mouseButtons() & Qt.MouseButton.LeftButton
        )

    def _current_viewport_cursor_pos(self):
        viewport = self.viewport()
        if viewport is None:
            return None
        vp_pos = viewport.mapFromGlobal(QCursor.pos())
        if not viewport.rect().contains(vp_pos):
            return None
        return vp_pos

    def _resolve_cursor(self, vp_pos) -> Qt.CursorShape:
        cursor = self._resolve_interaction_cursor(vp_pos)
        if cursor is not _UNRESOLVED_CURSOR:
            return cursor
        active_press = self._has_active_cursor_press()
        if active_press:
            if self._drag_handle_index == -1:
                return Qt.CursorShape.SizeAllCursor
            if 0 <= self._drag_handle_index < len(self._handle_infos):
                return self._handle_infos[self._drag_handle_index].cursor
        if (
            self._advanced_mouse_controls_active()
            and self._ctrl_held
            and self._cursor_mode not in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
            and not active_press
        ) or self._cursor_mode == CURSOR_MODE_ZOOM:
            return self._zoom_cursor
        if self._cursor_mode == CURSOR_MODE_PAN:
            return Qt.CursorShape.OpenHandCursor
        if self._inline_edit_cursor_applies(vp_pos):
            return Qt.CursorShape.IBeamCursor
        return self._resolve_idle_mode_cursor(vp_pos)

    def _resolve_interaction_cursor(self, vp_pos):
        if self._panning and not (self._right_pan_active and self._ctrl_held):
            return Qt.CursorShape.ClosedHandCursor
        if self._rotation_drag_active:
            return self._rotate_cursor
        if self._cursor_mode == CURSOR_MODE_MOVE_OVERLAY:
            return self._move_overlay_cursor
        if self._cursor_mode == CURSOR_MODE_MOVE_OVERLAY_HANDLE:
            if self._is_over_overlay_move_handle(vp_pos):
                return self._move_overlay_cursor
            return Qt.CursorShape.ArrowCursor
        if self._cursor_mode in (
            CURSOR_MODE_PLACE,
            CURSOR_MODE_ANNOTATION_PLACE,
            CURSOR_MODE_PASTE_BACKOUT,
            CURSOR_MODE_ALIGN_OVERLAY,
        ):
            return Qt.CursorShape.CrossCursor
        if self._zoom_press_ctrl:
            return self._zoom_cursor
        return _UNRESOLVED_CURSOR

    def _inline_edit_cursor_applies(self, vp_pos) -> bool:
        return bool(
            (
                self._editing_text_annotation_uid is not None
                and vp_pos is not None
                and self._inline_text_annotation_box_contains_scene_point(
                    self.mapToScene(vp_pos)
                )
            )
            or (
                self._editing_named_view_uid is not None
                and vp_pos is not None
                and self._named_view_label_contains_scene_point(
                    self._editing_named_view_uid, self.mapToScene(vp_pos)
                )
            )
        )

    def _resolve_idle_mode_cursor(self, vp_pos) -> Qt.CursorShape:
        if self._cursor_mode in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE):
            if self._is_over_rotate_handle(vp_pos):
                return self._rotate_cursor
            if vp_pos is not None:
                return self._resolve_select_cursor(vp_pos)
            return Qt.CursorShape.ArrowCursor
        if self._cursor_mode == CURSOR_MODE_SELECT and vp_pos is not None:
            return self._resolve_select_cursor(vp_pos)
        return Qt.CursorShape.ArrowCursor

    def _update_cursor(self, vp_pos=None) -> None:
        if vp_pos is None:
            vp_pos = self._current_viewport_cursor_pos()
        if vp_pos is None:
            vp_pos = self._last_mouse_vp_pos
        self.viewport().setCursor(self._resolve_cursor(vp_pos))

    def _trigger_context_command(self, action_key: str) -> None:
        if self._context_menu_command_trigger:
            self._context_menu_command_trigger(action_key)

    def _context_menu_owner(self):
        return self._current_bid_ref, self._current_page, frozenset(self._selected_uids)

    def _context_menu_owner_is_current(self, owner) -> bool:
        bid_ref, page, selected_uids = owner
        return bool(
            isValid(self)
            and not self._is_cleaning_up
            and self._current_bid_ref == bid_ref
            and self._current_page is page
            and frozenset(self._selected_uids) == selected_uids
        )

    def _trigger_owned_context_command(self, owner, action_key: str) -> None:
        if self._context_menu_owner_is_current(owner):
            self._trigger_context_command(action_key)

    def _add_context_command(self, menu: QMenu, label: str, action_key: str) -> None:
        owner = self._context_menu_owner()
        add_context_command(
            menu,
            label,
            action_key,
            lambda key: self._trigger_owned_context_command(owner, key),
            self._context_menu_action_state,
        )

    def _add_common_context_submenus(self, menu: QMenu):
        owner = self._context_menu_owner()
        current_mode = (
            self._current_page.image_show_mode if self._current_page is not None else 0
        )
        has_overlay = bool(
            self._current_page is not None and self._current_page.overlay_image_path
        )
        overlay_action, original_action = add_common_context_submenus(
            menu,
            current_mode,
            lambda key: self._trigger_owned_context_command(owner, key),
            self._context_menu_action_state,
            has_overlay_image=has_overlay,
        )
        return current_mode, overlay_action, original_action

    def _add_context_clipboard_actions(self, menu: QMenu) -> None:
        owner = self._context_menu_owner()
        add_context_clipboard_actions(
            menu,
            lambda key: self._trigger_owned_context_command(owner, key),
            self._context_menu_action_state,
        )

    def _add_context_page_actions(
        self, menu: QMenu, separate_delete: bool = False
    ) -> None:
        owner = self._context_menu_owner()
        add_context_page_actions(
            menu,
            lambda key: self._trigger_owned_context_command(owner, key),
            self._context_menu_action_state,
            separate_delete=separate_delete,
        )

    def _resolve_context_overlay_action(
        self,
        action,
        current_mode: int,
        overlay_action,
        original_action,
    ) -> bool:
        overlay_mode = resolve_overlay_menu_action(
            action,
            current_mode,
            overlay_action,
            original_action,
        )
        if overlay_mode is None:
            return False
        if overlay_mode != current_mode:
            self._trigger_context_command(
                ACTION_SHOW_OVERLAY_IMAGE
                if action == overlay_action
                else ACTION_SHOW_ORIGINAL_IMAGE
            )
        return True

    def _selected_takeoff_context_state(self) -> SelectedTakeoffContextState:
        takeoff_uids = [
            uid for uid in self._selected_uids if uid in self._current_takeoffs
        ]
        return build_selected_takeoff_context_state(
            takeoff_uids,
            self._current_takeoffs.get,
            self._current_conditions,
        )

    def _polygon_control_point_position(self, target) -> list[float] | None:
        if not self._editing_enabled:
            return None
        uid = target.plan_item_uid
        raw_pos = self._polygon_control_point_model_position(uid)
        if raw_pos is None:
            return None
        takeoff = self._current_takeoffs.get(uid)
        annotation = self._current_annotations.get(uid)
        if takeoff is None and annotation is None:
            return None
        new_pos = _polygon_control_point_edited_position(target, raw_pos)
        if new_pos is None or not self._polygon_control_point_geometry_valid(
            uid, takeoff, new_pos
        ):
            return None
        return new_pos

    def _polygon_control_point_geometry_valid(self, uid, takeoff, new_pos) -> bool:
        cs = self._scene_builder.get_coordinate_system()
        tx_pos = cs.transform_vertices_to_2d(new_pos)
        area_pts = [
            (tx_pos[index], tx_pos[index + 1]) for index in range(0, len(tx_pos), 2)
        ]
        if len(area_pts) < _MIN_POLYGON_POINTS or not polygon_is_valid(area_pts):
            return False
        if (
            takeoff is not None
            and takeoff.is_hole
            and not self._validate_hole_position(takeoff, new_pos)
        ):
            return False
        return not (
            takeoff is not None
            and self._has_child_holes(uid)
            and not self._validate_parent_contains_holes(uid, new_pos)
        )

    def _add_polygon_control_point_context_action(self, menu: QMenu, target):
        if target is None or self._polygon_control_point_position(target) is None:
            return None, None
        if target.kind == "edge":
            return (
                ContextMenuManager.add_action(
                    menu,
                    ContextMenuManager.action_spec(
                        None, INPUT_HANDLER_ACTION_ADD_CONTROL_POINT
                    ),
                ),
                None,
            )
        if target.kind == "vertex":
            return (
                None,
                ContextMenuManager.add_action(
                    menu,
                    ContextMenuManager.action_spec(
                        None, INPUT_HANDLER_ACTION_SUBTRACT_CONTROL_POINT
                    ),
                ),
            )
        return None, None

    def _apply_polygon_control_point_target(self, target) -> bool:
        new_pos = self._polygon_control_point_position(target)
        if new_pos is None:
            return False
        uid = target.plan_item_uid
        takeoff = self._current_takeoffs.get(uid)
        annotation = self._current_annotations.get(uid)
        plan_item = takeoff if takeoff is not None else annotation
        old_pos = list(plan_item.position)
        if uid not in self._position_before_edit:
            self._position_before_edit[uid] = old_pos
        plan_item.position = list(new_pos)
        if takeoff is not None:
            self._dirty_positions[uid] = list(new_pos)
        else:
            self._dirty_ann_positions[uid] = (
                annotation.annotation_type,
                list(new_pos),
            )
        self._rebuild_current_overlays_from_model()
        self.update_selection_visuals()
        self._flush_dirty_positions()
        return True

    def _selected_annotation_style_context_state(self):
        annotation_uids = [
            uid for uid in self._selected_uids if uid in self._current_annotations
        ]
        return build_selected_annotation_style_context_state(
            annotation_uids,
            self._current_annotations.get,
        )

    def _plan_item_edit_actions_enabled(self) -> bool:
        if self._context_menu_action_state is None:
            return False
        return bool(
            context_command_state(
                self._context_menu_action_state,
                ACTION_DELETE,
                INPUT_HANDLER_LABEL_DELETE,
            )["enabled"]
        )

    def _context_annotations_are_current(self, owner, annotations: dict) -> bool:
        return bool(
            self._context_menu_owner_is_current(owner)
            and set(annotations)
            == {uid for uid in self._selected_uids if uid in self._current_annotations}
            and all(
                self._current_annotations.get(uid) is annotation
                for uid, annotation in annotations.items()
            )
        )

    def _select_context_annotation_color(self, owner, annotations: dict) -> None:
        if (
            not annotations
            or not self._context_annotations_are_current(owner, annotations)
            or not self._plan_item_edit_actions_enabled()
        ):
            return
        first_annotation = next(iter(annotations.values()))
        initial_color = first_annotation.color if first_annotation else "#ff0000"
        color = QColorDialog.getColor(QColor(initial_color), self)
        if (
            not isValid(self)
            or not self._context_annotations_are_current(owner, annotations)
            or not self._plan_item_edit_actions_enabled()
        ):
            return
        if color.isValid():
            self.apply_annotation_style_to_selection(color=color.name())

    def _apply_context_annotation_width(
        self, owner, annotations: dict, width: float
    ) -> None:
        if (
            self._context_annotations_are_current(owner, annotations)
            and self._plan_item_edit_actions_enabled()
        ):
            self.apply_annotation_style_to_selection(width=width)

    def _show_annotation_context_menu(
        self, event, annotation_state, control_point_target
    ) -> None:
        owner = self._context_menu_owner()
        annotations = {
            uid: self._current_annotations.get(uid)
            for uid in annotation_state.annotation_uids
        }
        menu = QMenu(self.window())
        add_control_point_action, subtract_control_point_action = (
            self._add_polygon_control_point_context_action(menu, control_point_target)
        )
        if add_control_point_action or subtract_control_point_action:
            menu.addSeparator()
        style_actions = add_selected_annotation_style_actions(
            menu,
            annotation_state,
            select_color_callback=lambda: self._select_context_annotation_color(
                owner, annotations
            ),
            line_width_callback=lambda width: self._apply_context_annotation_width(
                owner, annotations, width
            ),
            enabled=self._plan_item_edit_actions_enabled(),
        )
        if style_actions.color_action or style_actions.width_actions:
            menu.addSeparator()
        current_mode, overlay_action, original_action = (
            self._add_common_context_submenus(menu)
        )
        menu.addSeparator()
        self._add_context_clipboard_actions(menu)
        menu.addSeparator()
        self._add_context_page_actions(menu)
        self.reset_ctrl_held()
        action = exec_transient_menu(menu, event.globalPos())
        if action is None:
            event.accept()
            return
        if not self._context_annotations_are_current(owner, annotations):
            event.accept()
            return
        if (add_control_point_action and action == add_control_point_action) or (
            subtract_control_point_action and action == subtract_control_point_action
        ):
            if self._plan_item_edit_actions_enabled():
                self._apply_polygon_control_point_target(control_point_target)
        else:
            self._resolve_context_overlay_action(
                action, current_mode, overlay_action, original_action
            )
        event.accept()

    def _show_common_context_menu(
        self, event, add_clipboard_actions: Callable[[QMenu], None]
    ) -> None:
        owner = self._context_menu_owner()
        menu = QMenu(self.window())
        current_mode, overlay_action, original_action = (
            self._add_common_context_submenus(menu)
        )
        menu.addSeparator()
        add_clipboard_actions(menu)
        menu.addSeparator()
        self._add_context_page_actions(menu, separate_delete=True)
        self.reset_ctrl_held()
        action = exec_transient_menu(menu, event.globalPos())
        if action is None:
            return
        if not self._context_menu_owner_is_current(owner):
            return
        self._resolve_context_overlay_action(
            action, current_mode, overlay_action, original_action
        )

    def _show_background_context_menu(self, event) -> None:
        self._show_common_context_menu(
            event,
            lambda menu: self._add_context_command(
                menu, INPUT_HANDLER_LABEL_PASTE, "paste"
            ),
        )

    def _add_pdf_text_context_clipboard_actions(self, menu: QMenu) -> None:
        owner = self._context_menu_owner()
        selection = self._selected_pdf_text_selection

        def copy_owned_text() -> None:
            if (
                self._context_menu_owner_is_current(owner)
                and self._selected_pdf_text_selection is selection
            ):
                self.copy_selected_pdf_text()

        ContextMenuManager.add_action(
            menu,
            ContextMenuManager.action_spec(
                None,
                INPUT_HANDLER_ACTION_COPY,
                callback=copy_owned_text,
                enabled=self.has_selected_pdf_text(),
                action_key="copy",
            ),
        )
        self._add_context_command(menu, INPUT_HANDLER_LABEL_PASTE, "paste")

    def _show_pdf_text_context_menu(self, event) -> None:
        self._show_common_context_menu(
            event, self._add_pdf_text_context_clipboard_actions
        )

    def contextMenuEvent(self, event) -> None:
        if self._right_pan_active or self._suppress_next_context_menu:
            self._suppress_next_context_menu = False
            event.accept()
            return
        scene_pos = self.mapToScene(event.pos())
        control_point_target = self.polygon_control_point_target_at(scene_pos)
        if (
            control_point_target is not None
            and control_point_target.plan_item_uid not in self._selected_uids
        ):
            self._flush_dirty_positions()
            self._selected_uids = {control_point_target.plan_item_uid}
            self._on_selection_changed()
            self.update_selection_visuals()
        selected_state = self._selected_takeoff_context_state()
        annotation_state = self._selected_annotation_style_context_state()
        if not selected_state.takeoff_uids and annotation_state.annotation_uids:
            self._show_annotation_context_menu(
                event, annotation_state, control_point_target
            )
            return
        if not selected_state.takeoff_uids and self.has_selected_pdf_text():
            self._show_pdf_text_context_menu(event)
            event.accept()
            return
        if not selected_state.takeoff_uids:
            self._show_background_context_menu(event)
            event.accept()
            return
        self._show_takeoff_context_menu(event, selected_state, control_point_target)

    def _add_takeoff_context_actions(
        self, menu: QMenu, selected_state, edit_enabled: bool
    ):
        curved_action = None
        assign_action = None
        negative_action = None
        if selected_state.show_curved:
            curved_action = ContextMenuManager.add_action(
                menu,
                ContextMenuManager.action_spec(
                    None,
                    INPUT_HANDLER_ACTION_SET_AS_CURVED_SEGMENT,
                    enabled=edit_enabled,
                    checkable=True,
                    checked=selected_state.all_curved,
                ),
            )
        if selected_state.show_assign:
            assign_action = ContextMenuManager.add_action(
                menu,
                ContextMenuManager.action_spec(
                    None,
                    INPUT_HANDLER_ACTION_ASSIGN_TO_CURRENT_AREA,
                    enabled=edit_enabled
                    and context_command_state(
                        self._context_menu_action_state,
                        ACTION_ASSIGN_AREA,
                        INPUT_HANDLER_ACTION_ASSIGN_TO_CURRENT_AREA,
                    )["enabled"],
                ),
            )
        if selected_state.show_negative:
            negative_action = ContextMenuManager.add_action(
                menu,
                ContextMenuManager.action_spec(
                    None,
                    INPUT_HANDLER_ACTION_COUNT_AS_NEGATIVE_QUANTITY,
                    enabled=edit_enabled,
                    checkable=True,
                    checked=selected_state.all_negative,
                ),
            )
        return curved_action, assign_action, negative_action

    def _show_takeoff_context_menu(
        self, event, selected_state, control_point_target
    ) -> None:
        owner = self._context_menu_owner()
        takeoff_owners = {
            uid: self._current_takeoffs.get(uid) for uid in selected_state.takeoff_uids
        }
        menu = QMenu(self.window())
        edit_enabled = self._plan_item_edit_actions_enabled()
        add_control_point_action, subtract_control_point_action = (
            self._add_polygon_control_point_context_action(menu, control_point_target)
        )
        curved_action, assign_action, negative_action = (
            self._add_takeoff_context_actions(menu, selected_state, edit_enabled)
        )
        if (
            add_control_point_action
            or subtract_control_point_action
            or curved_action
            or assign_action
            or negative_action
        ):
            menu.addSeparator()
        current_mode, overlay_action, original_action = (
            self._add_common_context_submenus(menu)
        )
        reassign_condition_menu = None
        if selected_state.reassign_geometry_type is not None:
            reassign_condition_menu = add_reassign_condition_submenu(
                menu,
                self._current_conditions,
                selected_state.reassign_geometry_type,
                enabled=edit_enabled,
            )
        menu.addSeparator()
        self._add_context_clipboard_actions(menu)
        menu.addSeparator()
        self._add_context_page_actions(menu)
        self.reset_ctrl_held()
        action = exec_transient_menu(menu, event.globalPos())
        if (
            action is None
            or not self._context_menu_owner_is_current(owner)
            or any(
                self._current_takeoffs.get(uid) is not takeoff
                for uid, takeoff in takeoff_owners.items()
            )
            or self._resolve_context_overlay_action(
                action, current_mode, overlay_action, original_action
            )
            or not self._plan_item_edit_actions_enabled()
        ):
            event.accept()
            return
        self._dispatch_takeoff_context_action(
            action,
            _TakeoffContextActions(
                add_control_point=add_control_point_action,
                subtract_control_point=subtract_control_point_action,
                curved=curved_action,
                assign=assign_action,
                negative=negative_action,
                reassign_condition_menu=reassign_condition_menu,
            ),
            selected_state,
            control_point_target,
        )
        event.accept()

    def _dispatch_takeoff_context_action(
        self,
        action,
        actions: _TakeoffContextActions,
        selected_state,
        control_point_target,
    ) -> None:
        selected_takeoff_uids = list(selected_state.takeoff_uids)
        reassign_condition_menu = actions.reassign_condition_menu
        if (actions.add_control_point and action == actions.add_control_point) or (
            actions.subtract_control_point and action == actions.subtract_control_point
        ):
            self._apply_polygon_control_point_target(control_point_target)
        elif reassign_condition_menu and action in reassign_condition_menu.actions:
            self.reassign_condition_requested.emit(
                selected_takeoff_uids, reassign_condition_menu.actions[action]
            )
        elif actions.assign and action == actions.assign:
            self.assign_to_area_requested.emit(selected_takeoff_uids)
        elif actions.negative and action == actions.negative:
            self.set_negative_requested.emit(
                selected_takeoff_uids, not selected_state.all_negative
            )
        elif actions.curved and action == actions.curved:
            self.set_curved_requested.emit(
                selected_takeoff_uids, not selected_state.all_curved
            )

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_pending_visible_view_state()
        if not self._load_view_applied:
            QtCore.QTimer.singleShot(0, self._finalize_queued_page_load_if_valid)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_pending_visible_view_state()
        if (
            self._load_waiting_for_visibility
            and not self._load_view_applied
            and self.isVisible()
            and self.viewport().size().isValid()
        ):
            QtCore.QTimer.singleShot(0, self._finalize_queued_page_load_if_valid)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if self._keyboard_move_dirty:
            self._keyboard_move_dirty = False
            self._flush_dirty_positions()
        if self._panning:
            if self._right_pan_active:
                self._suppress_next_context_menu = True
            self._finish_pan_interaction()
        self._cancel_rotation_drag_interaction()
        if self._pdf_text_drag_anchor is not None:
            self._finish_pdf_text_selection_drag()
        self._cancel_active_drag_interaction(restore_preview=True)
        self.reset_ctrl_held()

    def leaveEvent(self, event) -> None:
        if not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._cancel_active_drag_interaction(restore_preview=True)
        if self._selection_enabled and self._cursor_mode == CURSOR_MODE_SELECT:
            self.unsetCursor()
            self.viewport().unsetCursor()
        self._last_mouse_vp_pos = None
        self.viewport().update()
        super().leaveEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.PaletteChange:
            self._set_palette_background()
