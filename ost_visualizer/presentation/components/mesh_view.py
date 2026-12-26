from __future__ import annotations

import contextlib
import logging
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QTimer, Signal

from ...application.dtos.mesh_geometry_dto import (
    MeshSceneIdentity,
    normalize_scene_page_uids,
)
from ...application.render_quality import plan_texture_quality
from ...domain.dtos.tower_crane_placement_dto import (
    INCHES_PER_METRE,
    TowerCranePlacement,
)
from ...domain.entities.config import Config
from ...domain.entities.file_state import normalize_path
from ..actions.action_ids import (
    ACTION_ASSIGN_AREA,
    ACTION_DELETE,
    ACTION_SHOW_ORIGINAL_IMAGE,
    ACTION_SHOW_OVERLAY_IMAGE,
)
from ..config import RIGHT_CLICK_CONTEXT_MENU_MAX_MS, SCENE_FRAME_CHECK_MS
from ..errors import (
    page_elevation_identities_must_belong,
    page_elevations_must_be_finite,
    renderer_did_not_load_kit_parts,
    specify_either_bid_ref_or_file,
    there_is_no_tower_crane_kit,
    unknown_section_cut,
)
from ..managers.context_menu_manager import ContextMenuManager
from ..managers.shortcut_registry import KEY_DELETE_SELECTION
from ..modes.cursor import CURSOR_MODE_DEFAULT, CURSOR_MODE_PAN, CURSOR_MODE_ZOOM
from ..texts import (
    MESH_VIEW_ACTION_ASSIGN_TO_CURRENT_AREA,
    MESH_VIEW_ACTION_COUNT_AS_NEGATIVE_QUANTITY,
    MESH_VIEW_ACTION_SET_AS_CURVED_SEGMENT,
    MESH_VIEW_LABEL_PASTE,
    MESH_VIEW_LOG_TOWER_CRANE_COULD_NOT_BE_LAID,
    MESH_VIEW_LOG_TOWER_CRANE_MODEL_COULD_NOT_BE,
)
from ..utils.overlay_context_menu import resolve_overlay_menu_action
from ..utils.qt_lifecycle import exec_transient_menu
from ..utils.theme import set_palette_background
from ..utils.view_context_menu import (
    SelectedTakeoffContextState,
    add_common_context_submenus,
    add_context_clipboard_actions,
    add_context_command,
    add_context_page_actions,
    add_reassign_condition_submenu,
)
from ..visualization.assets.tower_crane_asset import tower_crane_kit_parts
from ..visualization.assets.tower_crane_models import (
    tower_crane_kit,
    tower_crane_layout,
)
from ..visualization.native_page_plane import PlanTextureLimits
from ..visualization.native_plan_tiles import NativePlanTileController
from ..visualization.render_surface_metrics import RenderSurfaceMetrics
from . import ost_renderer

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from ...domain.entities.identity_refs import BidRef
    from ..visualization.native_page_plane import NativePageImagePlaneData

_ZOOM_EPSILON = 1e-6
_ZOOM_PERCENT_EPSILON = 1e-6
_RGBA_COMPONENT_COUNT = 4
_MIN_CAMERA_DISTANCE_SQUARED = 1e-12
_MAX_CAMERA_FOV_DEGREES = 179.0


logger = logging.getLogger(__name__)
_CLICK_DRAG_THRESHOLD_PX = 3
_ZOOM_CLICK_WHEEL_DELTA = 120
_CameraState = tuple[float, float, float, float, float, float, float]
SECTION_CUT_NORTH_SOUTH = "north_south"
SECTION_CUT_EAST_WEST = "east_west"
_SECTION_CUT_AXES = {SECTION_CUT_NORTH_SOUTH: 1, SECTION_CUT_EAST_WEST: 0}
MODEL_UNITS_PER_FOOT = 12.0


def _clip_planes(view_projection: Sequence[float]) -> tuple[float, float]:
    depth = view_projection[2::4]
    forward = view_projection[3::4]
    slope = -sum(depth[axis] * forward[axis] for axis in range(3))
    offset = depth[3] + slope * forward[3]
    if not math.isfinite(offset) or abs(slope) == 1.0:
        return math.nan, math.nan
    return offset / (slope - 1.0), offset / (slope + 1.0)


@dataclass(frozen=True)
class SceneFrameState:
    widget_size: tuple[int, int]
    viewport: tuple[int, int]
    near: float
    far: float
    bounds_min: tuple[float, ...]
    bounds_max: tuple[float, ...]
    mesh_count: int
    instance_count: int
    scene_generation: int
    suspended: bool
    refresh_pending: bool
    plan_visible: bool
    plan_upload_pending: bool
    camera_finite: bool

    @property
    def is_empty(self) -> bool:
        return self.suspended or not self.camera_finite or min(self.viewport) <= 0


def tower_crane_part_prefix(model_id: str) -> str:
    return f"{model_id}/"


def _require_tower_crane_kit(kit, model_id: str):
    if kit is None:
        raise there_is_no_tower_crane_kit(model_id)
    return kit


def _require_no_missing_kit_parts(missing: list[str]) -> None:
    if missing:
        raise renderer_did_not_load_kit_parts(", ".join(missing))


class OpenGLViewer(QtWidgets.QWidget):
    zoom_changed = Signal(float)
    scene_content_changed = Signal()
    mesh_clicked = Signal(list)
    elements_deleted = Signal(list)
    assign_to_area_requested = Signal(list)
    reassign_condition_requested = Signal(list, str)
    set_negative_requested = Signal(list, bool)
    set_curved_requested = Signal(list, bool)
    overlay_display_mode_requested = Signal(int)
    view_options_changed = Signal()
    edges_visibility_requested = Signal(bool)
    tower_crane_visibility_requested = Signal(bool)
    scene_frame_missing = Signal(object)
    _mesh_data_ready = Signal(object)
    _displayed_scene_identity: MeshSceneIdentity | None = None
    _plan_tiles: NativePlanTileController | None = None
    _plan_texture_quality: str = Config.DEFAULT_PLAN_TEXTURE_QUALITY

    def __init__(self, parent: QtWidgets.QWidget | None, color_service) -> None:
        super().__init__(parent)
        self._init_scene_state(color_service)
        self._edges_visible = False
        self._tower_crane_visible = True
        self._tower_crane_count = 0
        self._tower_crane_kits_loaded: dict[str, bool] = {}
        self._section_cut_fractions = dict.fromkeys(_SECTION_CUT_AXES, 1.0)
        self.scene_content_changed.connect(self._apply_section_cuts)
        self.setAttribute(QtCore.Qt.WA_PaintOnScreen)
        self.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(QtCore.Qt.WA_NativeWindow)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground)
        self._set_palette_background()
        self._last_mouse_pos: QtCore.QPointF | None = None
        self._zoom_reference_distance: float = 0.0
        self._cursor_mode: str = CURSOR_MODE_DEFAULT
        self._zoom_cursor: QtGui.QCursor | None = None
        self._animation_timer = QTimer(self)
        self._animation_timer.timeout.connect(self._on_animation_frame)
        self._animation_timer.setInterval(0)
        self._surface_metrics_timer = QTimer(self)
        self._surface_metrics_timer.setSingleShot(True)
        self._surface_metrics_timer.timeout.connect(self._refresh_surface_metrics)
        self._scene_frame_timer = QTimer(self)
        self._scene_frame_timer.setSingleShot(True)
        self._scene_frame_timer.setInterval(SCENE_FRAME_CHECK_MS)
        self._scene_frame_timer.timeout.connect(self._check_scene_frame)
        self._mesh_data_ready.connect(
            self._apply_queued_mesh_data, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self._init_interaction_state()
        self.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.DefaultContextMenu)

    def _init_scene_state(self, color_service) -> None:
        self._destroyed = False
        self._renderer: ost_renderer.Renderer | None = None
        self._render_surface_size: tuple[int, int] | None = None
        self._surface_window: QtGui.QWindow | None = None
        self._surface_screen: QtGui.QScreen | None = None
        self._current_bid_ref: BidRef | None = None
        self._displayed_scene_page_uids: tuple[str, ...] = ()
        self._loading_bid_ref: BidRef | None = None
        self._accepted_scene_bid_ref: BidRef | None = None
        self._requested_scene_page_uids: tuple[str, ...] | None = None
        self._page_floor_elevations: dict[str, float] = {}
        self._latest_scene_generation = 0
        self._scene_refresh_pending = False
        self._camera_initialized_for_scene = False
        self._saved_camera_states: dict[BidRef, _CameraState] = {}
        self._pending_camera_reset = False
        self._render_suspended = True
        self._surface_hidden = True
        self._color_service = color_service

    def _init_interaction_state(self) -> None:
        self._camera_moving = False
        self._click_pos: QtCore.QPointF | None = None
        self._click_threshold = _CLICK_DRAG_THRESHOLD_PX
        self._dragged = False
        self._right_button_press_pos: QtCore.QPointF | None = None
        self._right_button_press_timer = QtCore.QElapsedTimer()
        self._right_button_dragged = False
        self._suppress_next_context_menu = False
        self._selected_takeoff_uids: list = []
        self._pending_mutation_uids: set[str] = set()
        self._pick_enabled: bool = True
        self._editing_enabled: bool = False
        self._negative_check_fn = lambda _uids: False
        self._curved_check_fn = lambda _uids: (False, False)
        self._selected_context_state_fn = None
        self._plan_texture_provider: (
            Callable[
                [Sequence[str], Mapping[str, float]], NativePageImagePlaneData | None
            ]
            | None
        ) = None
        self._current_plan_texture: NativePageImagePlaneData | None = None
        self._has_visible_plan_texture = False
        self._image_show_mode: int = 0
        self._context_menu_command_trigger = None
        self._context_menu_action_state = None
        self._context_menu_conditions_fn = dict

    def paintEngine(self) -> None:
        return None

    def _start_right_context_tracking(self, pos: QtCore.QPointF) -> None:
        self._suppress_next_context_menu = False
        self._right_button_press_pos = pos
        self._right_button_press_timer.restart()
        self._right_button_dragged = False

    def _update_right_context_drag(self, pos: QtCore.QPointF) -> None:
        if self._right_button_press_pos is None:
            return
        total = pos - self._right_button_press_pos
        if total.manhattanLength() >= QtWidgets.QApplication.startDragDistance():
            self._right_button_dragged = True
            self._suppress_next_context_menu = True

    def _finish_right_context_tracking(self) -> None:
        if (
            self._right_button_dragged
            or self._right_button_press_timer.elapsed()
            > RIGHT_CLICK_CONTEXT_MENU_MAX_MS
        ):
            self._suppress_next_context_menu = True
        self._right_button_press_pos = None
        self._right_button_dragged = False

    def _on_animation_frame(self) -> None:
        if self._destroyed:
            return
        if not self._renderer:
            self._animation_timer.stop()
            return
        has_velocity = self._renderer.camera.has_velocity()
        if not self._camera_moving and not has_velocity:
            self._animation_timer.stop()
            return
        self.update()

    def _ensure_renderer(self) -> bool:
        if self._destroyed:
            return False
        if self._renderer is not None:
            return True
        if not self.winId():
            return False
        try:
            self._renderer = ost_renderer.Renderer(int(self.winId()))
            self._connect_surface_notifications()
            self._resize_render_surface()
            self._set_palette_background()
            self._renderer.set_edges_visible(self._edges_visible)
            self._renderer.set_model_instances_visible(self._tower_crane_visible)
            self._tower_crane_kits_loaded = {}
            self._apply_section_cuts()
            self._renderer.suspend()
            if self._pending_camera_reset:
                self._renderer.camera.reset()
                self._pending_camera_reset = False
            self._plan_tiles = NativePlanTileController(
                self._renderer,
                self.update,
                plan_texture_quality(self._plan_texture_quality),
            )
        except Exception:
            renderer = self._renderer
            self._renderer = None
            self._render_surface_size = None
            self._disconnect_surface_notifications()
            if renderer is not None:
                try:
                    renderer.shutdown()
                except Exception:
                    logger.exception("Failed to release an incomplete ost_renderer")
            logger.exception("Failed to initialize ost_renderer")
            return False
        else:
            return True

    def paintEvent(self, event: QtGui.QPaintEvent | None = None) -> None:
        if self._ensure_renderer():
            if self._plan_tiles is not None:
                self._plan_tiles.prepare_frame()
            self._renderer.render()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._resize_render_surface()

    def refresh_viewport(self) -> None:
        if self._resize_render_surface() and self._render_suspended:
            self._renderer.clear_frame()
        self.update()

    def _current_render_surface_metrics(self) -> RenderSurfaceMetrics:
        return RenderSurfaceMetrics.from_logical_size(
            self.width(), self.height(), self.devicePixelRatioF()
        )

    def _resize_render_surface(self) -> bool:
        if self._renderer is None or not self.isVisible():
            return False
        metrics = self._current_render_surface_metrics()
        if not metrics.has_render_target:
            return False
        if metrics.physical_size != self._render_surface_size:
            self._renderer.resize(*metrics.physical_size)
            self._render_surface_size = metrics.physical_size
        return True

    def _connect_surface_notifications(self) -> None:
        top_level = self.window()
        surface_window = (
            top_level.windowHandle()
            if top_level is not None and top_level.isWindow() and top_level.isVisible()
            else None
        )
        if surface_window is not self._surface_window:
            if self._surface_window is not None:
                with contextlib.suppress(RuntimeError, TypeError):
                    self._surface_window.screenChanged.disconnect(
                        self._on_surface_screen_changed
                    )
            self._surface_window = surface_window
            if surface_window is not None:
                surface_window.screenChanged.connect(self._on_surface_screen_changed)
        screen = surface_window.screen() if surface_window is not None else None
        self._connect_surface_screen(screen)

    def _connect_surface_screen(self, screen: QtGui.QScreen | None) -> None:
        if screen is self._surface_screen:
            return
        if self._surface_screen is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._surface_screen.logicalDotsPerInchChanged.disconnect(
                    self._on_surface_dpi_changed
                )
        self._surface_screen = screen
        if screen is not None:
            screen.logicalDotsPerInchChanged.connect(self._on_surface_dpi_changed)

    @QtCore.Slot(QtGui.QScreen)
    def _on_surface_screen_changed(self, screen: QtGui.QScreen | None) -> None:
        self._connect_surface_screen(screen)
        self._queue_surface_metrics_refresh()

    @QtCore.Slot(float)
    def _on_surface_dpi_changed(self, _dpi: float = 0.0) -> None:
        self._queue_surface_metrics_refresh()

    def _queue_surface_metrics_refresh(self) -> None:
        if not self._destroyed and not self._surface_metrics_timer.isActive():
            self._surface_metrics_timer.start(0)

    @QtCore.Slot()
    def _refresh_surface_metrics(self) -> None:
        if self._destroyed:
            return
        self._connect_surface_notifications()
        self._resize_render_surface()
        self.update()

    def event(self, event: QtCore.QEvent) -> bool:
        handled = super().event(event)
        if event.type() in (
            QtCore.QEvent.Type.DevicePixelRatioChange,
            QtCore.QEvent.Type.ScreenChangeInternal,
            QtCore.QEvent.Type.WinIdChange,
        ):
            self._queue_surface_metrics_refresh()
        return handled

    def set_zoom_cursor(self, cursor: QtGui.QCursor) -> None:
        self._zoom_cursor = cursor

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        self.setFocus(QtCore.Qt.FocusReason.MouseFocusReason)
        position = event.position()
        if self._cursor_mode == CURSOR_MODE_ZOOM and self._renderer:
            if event.button() == QtCore.Qt.MouseButton.RightButton:
                self._start_right_context_tracking(position)
            if event.button() == QtCore.Qt.MouseButton.MiddleButton:
                self._last_mouse_pos = position
                self._camera_moving = True
                self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
                if not self._animation_timer.isActive():
                    self._animation_timer.start()
            else:
                delta = (
                    _ZOOM_CLICK_WHEEL_DELTA
                    if event.button() == QtCore.Qt.MouseButton.LeftButton
                    else -_ZOOM_CLICK_WHEEL_DELTA
                )
                self._renderer.camera.zoom(delta)
                if self._zoom_reference_distance > _ZOOM_EPSILON:
                    dist = self._get_camera_distance()
                    self.zoom_changed.emit(self._zoom_reference_distance / dist)
                self.update()
            event.accept()
            return
        self._last_mouse_pos = position
        self._click_pos = position
        self._dragged = False
        if event.button() == QtCore.Qt.MouseButton.RightButton:
            self._start_right_context_tracking(position)
        self._camera_moving = True
        if self._cursor_mode == CURSOR_MODE_PAN:
            self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
        if not self._animation_timer.isActive():
            self._animation_timer.start()
        event.accept()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._cursor_mode == CURSOR_MODE_ZOOM:
            if event.button() == QtCore.Qt.MouseButton.RightButton:
                self._finish_right_context_tracking()
            if event.button() == QtCore.Qt.MouseButton.MiddleButton:
                self._last_mouse_pos = None
                self._camera_moving = False
                if self._zoom_cursor:
                    self.setCursor(self._zoom_cursor)
            event.accept()
            return
        if (
            self._click_pos is not None
            and not self._dragged
            and self._renderer
            and event.button() == QtCore.Qt.MouseButton.LeftButton
        ):
            additive = bool(
                event.modifiers()
                & (
                    QtCore.Qt.KeyboardModifier.ControlModifier
                    | QtCore.Qt.KeyboardModifier.ShiftModifier
                )
            )
            self._handle_pick(event.position(), additive)
        self._click_pos = None
        self._last_mouse_pos = None
        if event.button() == QtCore.Qt.MouseButton.RightButton:
            self._finish_right_context_tracking()
        self._camera_moving = False
        if self._cursor_mode == CURSOR_MODE_PAN:
            self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        event.accept()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        position = event.position()
        if self._cursor_mode == CURSOR_MODE_ZOOM:
            if event.buttons() & QtCore.Qt.RightButton:
                self._update_right_context_drag(position)
            if (
                self._last_mouse_pos is not None
                and self._renderer
                and event.buttons() & QtCore.Qt.MiddleButton
            ):
                delta = position - self._last_mouse_pos
                self._renderer.camera.pan(delta.x(), delta.y())
                self._last_mouse_pos = position
                self.update()
            event.accept()
            return
        if self._last_mouse_pos is None or not self._renderer:
            event.ignore()
            return
        if self._click_pos is not None and not self._dragged:
            total = position - self._click_pos
            if (
                abs(total.x()) > self._click_threshold
                or abs(total.y()) > self._click_threshold
            ):
                self._dragged = True
        if event.buttons() & QtCore.Qt.RightButton:
            self._update_right_context_drag(position)
        delta = position - self._last_mouse_pos
        if self._cursor_mode == CURSOR_MODE_PAN:
            if event.buttons() & QtCore.Qt.LeftButton:
                self._renderer.camera.pan(delta.x(), delta.y())
            elif event.buttons() & QtCore.Qt.RightButton:
                self._renderer.camera.rotate(delta.x(), delta.y())
        elif event.buttons() & QtCore.Qt.LeftButton:
            self._renderer.camera.rotate(delta.x(), delta.y())
        elif event.buttons() & QtCore.Qt.RightButton:
            self._renderer.camera.pan(delta.x(), delta.y())
        self._last_mouse_pos = position
        self.update()
        event.accept()

    def set_pick_enabled(self, enabled: bool) -> None:
        self._pick_enabled = enabled

    def set_editing_enabled(self, enabled: bool) -> None:
        self._editing_enabled = bool(enabled)

    def _cancel_scene_pointer_interaction(
        self, suppress_context_menu: bool = True
    ) -> None:
        if suppress_context_menu and self._right_button_press_pos is not None:
            self._suppress_next_context_menu = True
        self._right_button_press_pos = None
        self._right_button_dragged = False
        self._last_mouse_pos = None
        self._click_pos = None
        self._dragged = False
        self._camera_moving = False

    def focusOutEvent(self, event: QtGui.QFocusEvent) -> None:
        super().focusOutEvent(event)
        if (
            self._last_mouse_pos is not None
            or self._camera_moving
            or self._right_button_press_pos is not None
        ):
            self._cancel_scene_pointer_interaction(suppress_context_menu=False)
            self._apply_cursor_mode_cursor()

    def _stop_native_camera_inertia(self) -> None:
        if self._renderer and self._renderer.camera.has_velocity():
            self._stabilize_preserved_camera_for_current_scene()

    def _handle_pick(self, pos: QtCore.QPointF | QtCore.QPoint, additive: bool) -> None:
        if not self._renderer or not self._pick_enabled:
            return
        px, py = self._current_render_surface_metrics().to_physical_point(
            pos.x(), pos.y()
        )
        mesh_idx = self._renderer.pick(px, py)
        scene = self._renderer.scene
        if mesh_idx < 0 or mesh_idx >= scene.mesh_count():
            if not additive:
                scene.clear_selection()
                self._selected_takeoff_uids = []
                self.mesh_clicked.emit([])
                self.update()
            return
        cond_uid = scene.get_condition_uid(mesh_idx)
        tk_uid = scene.get_takeoff_uid(mesh_idx)
        if tk_uid in self._pending_mutation_uids:
            return
        if additive and tk_uid:
            if tk_uid in self._selected_takeoff_uids:
                self._selected_takeoff_uids.remove(tk_uid)
                for i in range(scene.mesh_count()):
                    if scene.get_takeoff_uid(i) == tk_uid:
                        scene.set_selected(i, False)
            else:
                self._selected_takeoff_uids.append(tk_uid)
                for i in range(scene.mesh_count()):
                    if scene.get_takeoff_uid(i) == tk_uid:
                        scene.set_selected(i, True)
        else:
            scene.clear_selection()
            selected_uids = []
            for i in range(scene.mesh_count()):
                if tk_uid:
                    if scene.get_takeoff_uid(i) == tk_uid:
                        scene.set_selected(i, True)
                        if tk_uid not in selected_uids:
                            selected_uids.append(tk_uid)
                elif cond_uid and scene.get_condition_uid(i) == cond_uid:
                    scene.set_selected(i, True)
                    uid = scene.get_takeoff_uid(i)
                    if uid and uid not in selected_uids:
                        selected_uids.append(uid)
            self._selected_takeoff_uids = selected_uids
        self.mesh_clicked.emit(list(self._selected_takeoff_uids))
        self.update()

    def set_selected_takeoffs(self, takeoff_uids: list) -> None:
        takeoff_uids = [
            uid for uid in takeoff_uids if uid not in self._pending_mutation_uids
        ]
        self._selected_takeoff_uids = list(takeoff_uids)
        if not self._renderer:
            return
        scene = self._renderer.scene
        scene.clear_selection()
        if not takeoff_uids:
            self.update()
            return
        uid_set = set(takeoff_uids)
        for i in range(scene.mesh_count()):
            if scene.get_takeoff_uid(i) in uid_set:
                scene.set_selected(i, True)
        self.update()

    def get_selected_takeoff_uids(self) -> list:
        return list(self._selected_takeoff_uids)

    def set_pending_mutation_uids(self, takeoff_uids: set[str]) -> None:
        self._pending_mutation_uids = {str(uid) for uid in takeoff_uids if uid}
        self.set_selected_takeoffs(self._selected_takeoff_uids)

    def get_pending_mutation_uids(self) -> set[str]:
        return set(self._pending_mutation_uids)

    def _reconcile_selected_takeoffs_with_scene(self) -> None:
        if not self._renderer:
            return
        scene = self._renderer.scene
        available_uids = {
            uid for i in range(scene.mesh_count()) if (uid := scene.get_takeoff_uid(i))
        }
        reconciled = [
            uid for uid in self._selected_takeoff_uids if uid in available_uids
        ]
        self._selected_takeoff_uids = reconciled
        scene.clear_selection()
        if reconciled:
            uid_set = set(reconciled)
            for i in range(scene.mesh_count()):
                if scene.get_takeoff_uid(i) in uid_set:
                    scene.set_selected(i, True)

    def set_negative_check_fn(self, fn) -> None:
        self._negative_check_fn = fn

    def set_curved_check_fn(self, fn) -> None:
        self._curved_check_fn = fn

    def set_selected_context_state_fn(self, fn) -> None:
        self._selected_context_state_fn = fn

    def set_overlay_display_mode(self, mode: int) -> None:
        self._image_show_mode = int(mode)

    def set_context_menu_command_handlers(self, trigger_fn, action_state_fn) -> None:
        self._context_menu_command_trigger = trigger_fn
        self._context_menu_action_state = action_state_fn

    def set_context_menu_conditions_fn(self, fn) -> None:
        self._context_menu_conditions_fn = fn or dict

    def set_cursor_mode(self, mode: str) -> None:
        self._cursor_mode = mode
        self._apply_cursor_mode_cursor()

    def _apply_cursor_mode_cursor(self) -> None:
        mode = self._cursor_mode
        if mode == CURSOR_MODE_ZOOM and self._zoom_cursor:
            self.setCursor(self._zoom_cursor)
        elif mode == CURSOR_MODE_PAN:
            self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == KEY_DELETE_SELECTION and self.delete_selected():
            event.accept()
            return
        super().keyPressEvent(event)

    def delete_selected(self) -> bool:
        if not self._editing_enabled or not self._selected_takeoff_uids:
            return False
        uids = list(self._selected_takeoff_uids)
        self._selected_takeoff_uids = []
        if self._renderer:
            self._renderer.scene.clear_selection()
            self.update()
        self.elements_deleted.emit(uids)
        return True

    def _trigger_context_command(self, action_key: str) -> None:
        if self._context_menu_command_trigger:
            self._context_menu_command_trigger(action_key)

    def _context_menu_owner(self):
        return (
            self._current_bid_ref,
            self._displayed_scene_page_uids,
            self._latest_scene_generation,
            tuple(self._selected_takeoff_uids),
        )

    def _context_menu_owner_is_current(self, owner) -> bool:
        return owner == self._context_menu_owner()

    def _trigger_owned_context_command(self, owner, action_key: str) -> None:
        if self._context_menu_owner_is_current(owner):
            self._trigger_context_command(action_key)

    def _add_context_command(
        self, menu: QtWidgets.QMenu, label: str, action_key: str
    ) -> None:
        owner = self._context_menu_owner()
        add_context_command(
            menu,
            label,
            action_key,
            lambda key: self._trigger_owned_context_command(owner, key),
            self._context_menu_action_state,
        )

    def _plan_item_edit_actions_enabled(self) -> bool:
        return self._context_command_enabled(ACTION_DELETE)

    def _context_command_enabled(self, action_key: str) -> bool:
        if self._context_menu_action_state is None:
            return False
        state = self._context_menu_action_state(action_key) or {}
        return bool(state.get("enabled", False))

    def _add_common_context_submenus(self, menu: QtWidgets.QMenu):
        owner = self._context_menu_owner()
        return add_common_context_submenus(
            menu,
            self._image_show_mode,
            lambda key: self._trigger_owned_context_command(owner, key),
            self._context_menu_action_state,
        )

    def _add_context_clipboard_actions(self, menu: QtWidgets.QMenu) -> None:
        owner = self._context_menu_owner()
        add_context_clipboard_actions(
            menu,
            lambda key: self._trigger_owned_context_command(owner, key),
            self._context_menu_action_state,
        )

    def _add_context_page_actions(
        self, menu: QtWidgets.QMenu, separate_delete: bool = False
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
        overlay_action,
        original_action,
    ) -> bool:
        overlay_mode = resolve_overlay_menu_action(
            action,
            self._image_show_mode,
            overlay_action,
            original_action,
        )
        if overlay_mode is None:
            return False
        if overlay_mode != self._image_show_mode:
            command_key = (
                ACTION_SHOW_OVERLAY_IMAGE
                if action == overlay_action
                else ACTION_SHOW_ORIGINAL_IMAGE
            )
            if self._context_menu_command_trigger:
                self._trigger_context_command(command_key)
            else:
                self.overlay_display_mode_requested.emit(overlay_mode)
        return True

    def _selected_takeoff_context_state(self) -> SelectedTakeoffContextState:
        if self._selected_context_state_fn:
            state = self._selected_context_state_fn(list(self._selected_takeoff_uids))
            if state is not None:
                return state
        all_negative = self._negative_check_fn(self._selected_takeoff_uids)
        all_linear, all_curved = self._curved_check_fn(self._selected_takeoff_uids)
        return SelectedTakeoffContextState(
            takeoff_uids=list(self._selected_takeoff_uids),
            show_assign=bool(self._selected_takeoff_uids),
            show_negative=bool(self._selected_takeoff_uids),
            show_curved=all_linear,
            all_negative=all_negative,
            all_curved=all_curved,
        )

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:
        if self._suppress_next_context_menu:
            self._suppress_next_context_menu = False
            event.accept()
            return
        owner = self._context_menu_owner()
        menu = QtWidgets.QMenu(self.window())
        selected_state = (
            self._selected_takeoff_context_state()
            if self._pick_enabled and self._selected_takeoff_uids
            else None
        )
        has_selected_takeoffs = bool(selected_state and selected_state.takeoff_uids)
        edit_enabled = self._plan_item_edit_actions_enabled()
        assign_action = None
        negative_action = None
        curved_action = None
        reassign_condition_menu = None
        if has_selected_takeoffs:
            if selected_state.show_curved:
                curved_action = ContextMenuManager.add_action(
                    menu,
                    ContextMenuManager.action_spec(
                        None,
                        MESH_VIEW_ACTION_SET_AS_CURVED_SEGMENT,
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
                        MESH_VIEW_ACTION_ASSIGN_TO_CURRENT_AREA,
                        enabled=edit_enabled
                        and self._context_command_enabled(ACTION_ASSIGN_AREA),
                    ),
                )
            if selected_state.show_negative:
                negative_action = ContextMenuManager.add_action(
                    menu,
                    ContextMenuManager.action_spec(
                        None,
                        MESH_VIEW_ACTION_COUNT_AS_NEGATIVE_QUANTITY,
                        enabled=edit_enabled,
                        checkable=True,
                        checked=selected_state.all_negative,
                    ),
                )
            if curved_action or assign_action or negative_action:
                menu.addSeparator()
        overlay_action, original_action = self._add_common_context_submenus(menu)
        if has_selected_takeoffs and selected_state.reassign_geometry_type is not None:
            reassign_condition_menu = add_reassign_condition_submenu(
                menu,
                dict(self._context_menu_conditions_fn() or {}),
                selected_state.reassign_geometry_type,
                enabled=edit_enabled,
            )
        menu.addSeparator()
        if has_selected_takeoffs:
            self._add_context_clipboard_actions(menu)
            menu.addSeparator()
            self._add_context_page_actions(menu)
        else:
            self._add_context_command(menu, MESH_VIEW_LABEL_PASTE, "paste")
            menu.addSeparator()
            self._add_context_page_actions(menu, separate_delete=True)
        action = exec_transient_menu(menu, event.globalPos())
        if action is None:
            event.accept()
            return
        if not self._context_menu_owner_is_current(owner):
            event.accept()
            return
        if self._resolve_context_overlay_action(
            action, overlay_action, original_action
        ):
            event.accept()
            return
        if not has_selected_takeoffs:
            event.accept()
            return
        if not self._plan_item_edit_actions_enabled():
            event.accept()
            return
        if reassign_condition_menu and action in reassign_condition_menu.actions:
            self.reassign_condition_requested.emit(
                list(selected_state.takeoff_uids),
                reassign_condition_menu.actions[action],
            )
        elif action == assign_action:
            self.assign_to_area_requested.emit(list(selected_state.takeoff_uids))
        elif action == negative_action:
            self.set_negative_requested.emit(
                list(selected_state.takeoff_uids), not selected_state.all_negative
            )
        elif curved_action and action == curved_action:
            self.set_curved_requested.emit(
                list(selected_state.takeoff_uids), not selected_state.all_curved
            )
        event.accept()

    def _get_camera_distance(self) -> float:
        pos = self._renderer.camera.position
        tgt = self._renderer.camera.target
        dx, dy, dz = pos.x - tgt.x, pos.y - tgt.y, pos.z - tgt.z
        return math.sqrt(dx * dx + dy * dy + dz * dz)

    def get_zoom_percent(self) -> float:
        if not self._renderer or self._zoom_reference_distance < _ZOOM_EPSILON:
            return 100.0
        dist = self._get_camera_distance()
        if dist < _ZOOM_EPSILON:
            return 100.0
        return self._zoom_reference_distance / dist * 100.0

    def reset_view(self) -> None:
        if not self._renderer:
            return
        bounds = self._current_view_bounds()
        if bounds is None:
            return
        self._renderer.camera.show_object(bounds)
        self._zoom_reference_distance = self._get_camera_distance()
        self.zoom_changed.emit(1.0)
        self.update()

    def set_zoom_percent(self, percent: float) -> None:
        if (
            not self._renderer
            or self._zoom_reference_distance < _ZOOM_EPSILON
            or percent < _ZOOM_PERCENT_EPSILON
        ):
            return
        target_dist = self._zoom_reference_distance / (percent / 100.0)
        current_dist = self._get_camera_distance()
        if current_dist < _ZOOM_EPSILON:
            return
        pos = self._renderer.camera.position
        tgt = self._renderer.camera.target
        dx = (pos.x - tgt.x) / current_dist
        dy = (pos.y - tgt.y) / current_dist
        dz = (pos.z - tgt.z) / current_dist
        self._renderer.camera.position = ost_renderer.Vec3(
            tgt.x + dx * target_dist,
            tgt.y + dy * target_dist,
            tgt.z + dz * target_dist,
        )
        self.update()

    def wheelEvent(self, event: QtGui.QWheelEvent) -> None:
        if not self._renderer or not self.isVisible():
            event.ignore()
            return
        self._renderer.camera.zoom(event.angleDelta().y())
        if self._zoom_reference_distance > _ZOOM_EPSILON:
            dist = self._get_camera_distance()
            self.zoom_changed.emit(self._zoom_reference_distance / dist)
        self.update()
        event.accept()

    def edges_visible(self) -> bool:
        return self._edges_visible

    def set_edges_visible(self, visible: bool) -> None:
        visible = bool(visible)
        if visible == self._edges_visible:
            return
        self._edges_visible = visible
        if self._renderer is not None:
            self._renderer.set_edges_visible(visible)
        self.update()
        self.view_options_changed.emit()

    def request_edges_visible(self, visible: bool) -> None:
        visible = bool(visible)
        self.set_edges_visible(visible)
        self.edges_visibility_requested.emit(visible)

    def tower_crane_visible(self) -> bool:
        return self._tower_crane_visible

    def set_tower_crane_visible(self, visible: bool) -> None:
        visible = bool(visible)
        if visible == self._tower_crane_visible:
            return
        self._tower_crane_visible = visible
        if self._renderer is not None:
            self._renderer.set_model_instances_visible(visible)
        self.update()
        self.view_options_changed.emit()

    def request_tower_crane_visible(self, visible: bool) -> None:
        visible = bool(visible)
        self.set_tower_crane_visible(visible)
        self.tower_crane_visibility_requested.emit(visible)

    def tower_crane_count(self) -> int:
        return self._tower_crane_count

    def _ensure_tower_crane_kit(self, model_id: str) -> bool:
        if self._renderer is None:
            return False
        loaded = self._tower_crane_kits_loaded.get(model_id)
        if loaded is None:
            try:
                kit = _require_tower_crane_kit(tower_crane_kit(model_id), model_id)
                prefix = tower_crane_part_prefix(model_id)
                self._renderer.add_instanced_model(
                    kit.read_bytes(),
                    INCHES_PER_METRE,
                    list(kit.parts_without_edges),
                    prefix,
                )
                components = set(self._renderer.instanced_model_components())
                missing = [
                    part
                    for part in tower_crane_kit_parts(kit.metadata)
                    if prefix + part not in components
                ]
                _require_no_missing_kit_parts(missing)
                loaded = True
            except (OSError, ValueError):
                logger.warning(
                    MESH_VIEW_LOG_TOWER_CRANE_MODEL_COULD_NOT_BE.format(
                        model_id=model_id
                    ),
                    exc_info=True,
                )
                loaded = False
            self._tower_crane_kits_loaded[model_id] = loaded
        return loaded

    def _add_tower_cranes(
        self,
        tower_cranes: Sequence[TowerCranePlacement],
        footing_colors: Mapping[str, tuple[float, float, float]],
    ) -> None:
        self._tower_crane_count = 0
        if not tower_cranes or self._renderer is None:
            return
        scene = self._renderer.scene
        layouts: dict = {}
        for crane in tower_cranes:
            spec = crane.spec
            if spec is None or not self._ensure_tower_crane_kit(spec.model):
                continue
            layout_index = layouts.get(spec)
            if layout_index is None:
                try:
                    layout = tower_crane_layout(spec)
                except (OSError, ValueError, KeyError):
                    logger.warning(
                        MESH_VIEW_LOG_TOWER_CRANE_COULD_NOT_BE_LAID.format(spec=spec),
                        exc_info=True,
                    )
                    continue
                prefix = tower_crane_part_prefix(spec.model)
                layout_index = scene.add_model_layout(
                    [prefix + part for part in layout.parts],
                    list(layout.flat_matrices),
                )
                layouts[spec] = layout_index
            tint = ost_renderer.Color(0.0, 0.0, 0.0, 0.0)
            footing_color = footing_colors.get(crane.takeoff_uid)
            if crane.inactive and footing_color is not None:
                tint = ost_renderer.Color(*footing_color, 1.0)
            scene.add_model_instance(
                ost_renderer.Vec3(crane.x, crane.y, crane.z),
                crane.rotation,
                tint,
                layout_index,
            )
            self._tower_crane_count += 1

    def section_cut_fraction(self, cut: str) -> float:
        return self._section_cut_fractions[cut]

    def set_section_cut(self, cut: str, fraction: float) -> None:
        if cut not in _SECTION_CUT_AXES:
            raise unknown_section_cut(cut)
        fraction = min(1.0, max(0.0, float(fraction)))
        if fraction == self._section_cut_fractions[cut]:
            return
        self._section_cut_fractions[cut] = fraction
        self._apply_section_cuts()
        self.update()

    def section_cut_offset_feet(self, cut: str) -> float | None:
        fraction = self._section_cut_fractions[cut]
        if fraction >= 1.0:
            return None
        extent = self._section_cut_extent(_SECTION_CUT_AXES[cut])
        if extent is None:
            return None
        return fraction * (extent[1] - extent[0]) / MODEL_UNITS_PER_FOOT

    def _section_cut_extent(self, axis: int) -> tuple[float, float] | None:
        if self._renderer is None:
            return None
        bounds = self._renderer.scene.get_bounds()
        if bounds.is_empty():
            return None
        low = bounds.min.x if axis == 0 else bounds.min.y
        high = bounds.max.x if axis == 0 else bounds.max.y
        return (float(low), float(high))

    def _apply_section_cuts(self) -> None:
        if self._renderer is None:
            return
        for cut, axis in _SECTION_CUT_AXES.items():
            fraction = self._section_cut_fractions[cut]
            extent = None if fraction >= 1.0 else self._section_cut_extent(axis)
            if extent is None:
                self._renderer.set_section_cut(axis, False, 0.0)
                continue
            position = extent[0] + fraction * (extent[1] - extent[0])
            self._renderer.set_section_cut(axis, True, position)

    def set_background_color(self, color: QtGui.QColor | Sequence[float]) -> None:
        if isinstance(color, QtGui.QColor):
            r, g, b, a = color.getRgbF()
        else:
            vals = list(color)
            r, g, b, a = (
                vals[:4] if len(vals) >= _RGBA_COMPONENT_COUNT else (*vals[:3], 1.0)
            )
        if self._renderer:
            self._renderer.set_background_color(r, g, b, a)
            if self._render_suspended:
                self._renderer.clear_frame()
        self.update()

    def suspend_rendering(self) -> None:
        self._render_suspended = True
        if self._renderer:
            self._renderer.suspend()

    def resume_rendering(self) -> None:
        if self._surface_hidden or not self._has_renderable_content():
            return
        self._render_suspended = False
        self._renderer.resume()
        self.update()

    def set_plan_texture_provider(
        self,
        provider: Callable[
            [Sequence[str], Mapping[str, float]], NativePageImagePlaneData | None
        ]
        | None,
    ) -> None:
        self._plan_texture_provider = provider

    def set_plan_texture_quality(self, quality: str) -> None:
        if quality == self._plan_texture_quality:
            return
        self._plan_texture_quality = quality
        if self._plan_tiles is not None:
            self._plan_tiles.configure(plan_texture_quality(quality))
        self.update_plan_texture()

    def _plan_texture_limits(self) -> PlanTextureLimits:
        max_texture_size = int(self._renderer.max_texture_size() or 0)
        if max_texture_size <= 0:
            max_texture_size = PlanTextureLimits().max_texture_size
        return PlanTextureLimits(
            max_texture_size=max_texture_size,
            base_max_pixels=plan_texture_quality(
                self._plan_texture_quality
            ).base_max_pixels,
        )

    def _clear_plan_texture(self) -> None:
        self._renderer.clear_plan_texture()
        if self._plan_tiles is not None:
            self._plan_tiles.set_plane(None)

    def update_plan_texture(self) -> None:
        if (
            not self._renderer
            or self._scene_refresh_pending
            or not self._requested_scene_page_uids
        ):
            return
        self._replace_plan_texture()
        self._update_after_plan_texture_change()

    def apply_mesh_data(
        self,
        vertices_list: Sequence[Sequence[float]],
        normals_list: Sequence[Sequence[float]],
        indices_list: Sequence[Sequence[int]],
        colors: Sequence[object],
        *,
        scene_identity: MeshSceneIdentity,
        page_floor_elevations: Mapping[str, float],
        condition_uids: Sequence[str] | None = None,
        takeoff_uids: Sequence[str] | None = None,
        tower_cranes: Sequence[TowerCranePlacement] = (),
    ) -> None:
        if self._destroyed:
            return
        if QtCore.QThread.currentThread() != self.thread():
            self._validate_mesh_buffer_lengths(
                vertices_list,
                normals_list,
                indices_list,
                colors,
                condition_uids,
                takeoff_uids,
            )
            self._mesh_data_ready.emit(
                {
                    "vertices": vertices_list,
                    "normals": normals_list,
                    "indices": indices_list,
                    "colors": colors,
                    "scene_identity": scene_identity,
                    "page_floor_elevations": dict(page_floor_elevations),
                    "condition_uids": condition_uids,
                    "takeoff_uids": takeoff_uids,
                    "tower_cranes": tuple(tower_cranes),
                }
            )
            return
        self._do_apply_mesh_data(
            vertices_list,
            normals_list,
            indices_list,
            colors,
            scene_identity,
            page_floor_elevations,
            condition_uids,
            takeoff_uids,
            tuple(tower_cranes),
        )

    def _claim_scene_result(self, scene_identity: MeshSceneIdentity) -> bool:
        if not self._scene_result_matches_request(scene_identity):
            return False
        self._latest_scene_generation = scene_identity.generation
        return True

    def _scene_result_matches_request(self, scene_identity: MeshSceneIdentity) -> bool:
        if self._accepted_scene_bid_ref is None:
            return False
        if scene_identity.bid_ref != self._accepted_scene_bid_ref:
            return False
        if scene_identity.page_uids != self._requested_scene_page_uids:
            return False
        return not scene_identity.generation <= self._latest_scene_generation

    @staticmethod
    def _validate_mesh_buffer_lengths(
        vertices_list: Sequence[Sequence[float]],
        normals_list: Sequence[Sequence[float]],
        indices_list: Sequence[Sequence[int]],
        colors: Sequence[object],
        condition_uids: Sequence[str] | None = None,
        takeoff_uids: Sequence[str] | None = None,
    ) -> None:
        expected = len(vertices_list)
        lengths = {
            "normals": len(normals_list),
            "indices": len(indices_list),
            "colors": len(colors),
        }
        if condition_uids is not None:
            lengths["condition_uids"] = len(condition_uids)
        if takeoff_uids is not None:
            lengths["takeoff_uids"] = len(takeoff_uids)
        mismatched = {
            name: length for name, length in lengths.items() if length != expected
        }
        if mismatched:
            raise ValueError(
                "Mesh render buffers must have matching lengths: "
                f"vertices={expected}, "
                + ", ".join(f"{name}={length}" for name, length in mismatched.items())
            )

    @staticmethod
    def _validated_page_floor_elevations(
        scene_identity: MeshSceneIdentity,
        page_floor_elevations: Mapping[str, float],
    ) -> dict[str, float]:
        validated = {
            str(page_uid): float(elevation)
            for page_uid, elevation in page_floor_elevations.items()
        }
        unexpected = set(validated).difference(scene_identity.page_uids)
        if unexpected:
            raise page_elevation_identities_must_belong(sorted(unexpected))
        if not all(math.isfinite(elevation) for elevation in validated.values()):
            raise page_elevations_must_be_finite()
        return validated

    @QtCore.Slot(object)
    def _apply_queued_mesh_data(self, data: dict) -> None:
        if self._destroyed:
            return
        self._do_apply_mesh_data(
            data["vertices"],
            data["normals"],
            data["indices"],
            data["colors"],
            data["scene_identity"],
            data["page_floor_elevations"],
            data["condition_uids"],
            data["takeoff_uids"],
            data.get("tower_cranes", ()),
        )

    def _do_apply_mesh_data(
        self,
        vertices_list: Sequence[Sequence[float]],
        normals_list: Sequence[Sequence[float]],
        indices_list: Sequence[Sequence[int]],
        colors: Sequence[object],
        scene_identity: MeshSceneIdentity,
        page_floor_elevations: Mapping[str, float],
        condition_uids: Sequence[str] | None = None,
        takeoff_uids: Sequence[str] | None = None,
        tower_cranes: Sequence[TowerCranePlacement] = (),
    ) -> None:
        self._validate_mesh_buffer_lengths(
            vertices_list,
            normals_list,
            indices_list,
            colors,
            condition_uids,
            takeoff_uids,
        )
        if not self._scene_result_matches_request(scene_identity):
            return
        validated_page_floor_elevations = self._validated_page_floor_elevations(
            scene_identity,
            page_floor_elevations,
        )
        if not self._ensure_renderer():
            return
        meshes, footing_colors = self._build_scene_meshes(
            vertices_list,
            normals_list,
            indices_list,
            colors,
            condition_uids,
            takeoff_uids,
        )
        if not self._claim_scene_result(scene_identity):
            return
        bid_ref = scene_identity.bid_ref
        was_loading = bid_ref == self._loading_bid_ref
        is_same_bid = bid_ref == self._current_bid_ref
        is_new_bid = bid_ref != self._current_bid_ref
        if not is_same_bid:
            self.suspend_rendering()
        self._current_bid_ref = bid_ref
        self._displayed_scene_page_uids = scene_identity.page_uids
        self._displayed_scene_identity = scene_identity
        self._loading_bid_ref = None
        self._scene_refresh_pending = False
        self._page_floor_elevations = validated_page_floor_elevations
        self._cancel_scene_pointer_interaction()
        if is_new_bid:
            self._selected_takeoff_uids.clear()
            self._camera_initialized_for_scene = False
        self._replace_scene_content(
            meshes,
            tower_cranes,
            footing_colors,
            has_pages=bool(scene_identity.page_uids),
        )
        self._reconcile_selected_takeoffs_with_scene()
        if is_same_bid and self._camera_initialized_for_scene:
            self._stabilize_preserved_camera_for_current_scene()
        self.scene_content_changed.emit()
        self._present_applied_scene(is_same_bid=is_same_bid, was_loading=was_loading)

    def _build_scene_meshes(
        self,
        vertices_list: Sequence[Sequence[float]],
        normals_list: Sequence[Sequence[float]],
        indices_list: Sequence[Sequence[int]],
        colors: Sequence[object],
        condition_uids: Sequence[str] | None,
        takeoff_uids: Sequence[str] | None,
    ) -> tuple[list, dict[str, tuple[float, float, float]]]:
        meshes = []
        footing_colors: dict[str, tuple[float, float, float]] = {}
        for i, (verts, norms, idxs, color) in enumerate(
            zip(vertices_list, normals_list, indices_list, colors, strict=False)
        ):
            if not verts or not idxs:
                continue
            mesh = ost_renderer.MeshData()
            mesh.set_vertices(verts)
            mesh.set_normals(norms)
            mesh.indices = idxs
            r, g, b, a = self._color_service.convert_to_rgba(color)
            mesh.color = ost_renderer.Color(r, g, b, a)
            if condition_uids and i < len(condition_uids):
                mesh.condition_uid = condition_uids[i]
            if takeoff_uids and i < len(takeoff_uids):
                mesh.takeoff_uid = takeoff_uids[i]
                footing_colors[str(takeoff_uids[i])] = (r, g, b)
            meshes.append(mesh)
        return meshes, footing_colors

    def _replace_scene_content(
        self,
        meshes: list,
        tower_cranes: Sequence[TowerCranePlacement],
        footing_colors: dict[str, tuple[float, float, float]],
        *,
        has_pages: bool,
    ) -> None:
        self._renderer.scene.clear()
        for mesh in meshes:
            self._renderer.scene.add_mesh(mesh)
        self._add_tower_cranes(tower_cranes, footing_colors)
        if has_pages:
            self._replace_plan_texture()
        else:
            self._current_plan_texture = None
            self._has_visible_plan_texture = False
            self._clear_plan_texture()

    def _present_applied_scene(self, *, is_same_bid: bool, was_loading: bool) -> None:
        if not self._has_renderable_content():
            if not is_same_bid or was_loading:
                self._camera_initialized_for_scene = False
                self._renderer.camera.reset()
            self.suspend_rendering()
            self.update()
            return
        if is_same_bid and self._camera_initialized_for_scene:
            if self._surface_hidden:
                self.suspend_rendering()
                self.update()
                return
            if self._render_suspended:
                self.resume_rendering()
            else:
                self.update()
            return
        self._initialize_camera_for_current_scene()
        if self._surface_hidden:
            self.suspend_rendering()
            self.update()
        else:
            self.resume_rendering()

    def begin_scene_load(self, bid_ref: BidRef) -> None:
        if self._destroyed:
            return
        self._cancel_scene_pointer_interaction()
        self._stop_native_camera_inertia()
        self._save_current_camera()
        self._loading_bid_ref = bid_ref
        self._set_scene_request(bid_ref, ())
        self._camera_initialized_for_scene = False
        self._displayed_scene_page_uids = ()
        self._displayed_scene_identity = None
        self._page_floor_elevations = {}
        self._tower_crane_count = 0
        if self._renderer:
            self._renderer.scene.clear()
            self._clear_plan_texture()
        self.suspend_rendering()
        if self._renderer:
            self._renderer.clear_frame()
        self._current_plan_texture = None
        self._has_visible_plan_texture = False
        self.scene_content_changed.emit()
        self.update()

    def prepare_scene_refresh(self, bid_ref: BidRef, page_uids: Sequence[str]) -> None:
        if self._destroyed:
            return
        self._set_scene_request(bid_ref, page_uids)

    def present_displayed_scene(self, scene_identity: MeshSceneIdentity) -> bool:
        if self._destroyed or self._displayed_scene_identity != scene_identity:
            return False
        refresh_pending = self._scene_refresh_pending
        self._accepted_scene_bid_ref = scene_identity.bid_ref
        self._requested_scene_page_uids = scene_identity.page_uids
        self._scene_refresh_pending = False
        if refresh_pending:
            self.update_plan_texture()
        return True

    def apply_scene_failure(self, scene_identity: MeshSceneIdentity) -> None:
        if self._destroyed or not self._claim_scene_result(scene_identity):
            return
        bid_ref = scene_identity.bid_ref
        if (
            bid_ref == self._current_bid_ref
            and scene_identity.page_uids == self._displayed_scene_page_uids
            and self._has_renderable_content()
        ):
            self._loading_bid_ref = None
            self._scene_refresh_pending = False
            self.update_plan_texture()
            return
        is_new_bid = bid_ref != self._current_bid_ref
        if is_new_bid:
            self._selected_takeoff_uids.clear()
            self._camera_initialized_for_scene = False
        self._current_bid_ref = bid_ref
        self._displayed_scene_page_uids = ()
        self._displayed_scene_identity = None
        self._loading_bid_ref = None
        self._scene_refresh_pending = True
        self._page_floor_elevations = {}
        self._cancel_scene_pointer_interaction()
        self._stop_native_camera_inertia()
        if self._renderer:
            self._renderer.scene.clear()
            self._clear_plan_texture()
        self._current_plan_texture = None
        self._has_visible_plan_texture = False
        self.suspend_rendering()
        self.scene_content_changed.emit()
        self.update()

    def _set_scene_request(self, bid_ref: BidRef, page_uids: Sequence[str]) -> None:
        self._accepted_scene_bid_ref = bid_ref
        self._requested_scene_page_uids = normalize_scene_page_uids(page_uids)
        self._scene_refresh_pending = True

    def _save_current_camera(self) -> None:
        bid_ref = self._current_bid_ref
        renderer = self._renderer
        if (
            bid_ref is None
            or renderer is None
            or not self._camera_initialized_for_scene
        ):
            return
        camera = renderer.camera
        state = (
            float(camera.position.x),
            float(camera.position.y),
            float(camera.position.z),
            float(camera.target.x),
            float(camera.target.y),
            float(camera.target.z),
            float(camera.fov),
        )
        if self._valid_camera_state(state):
            self._saved_camera_states[bid_ref] = state

    def discard_saved_camera_states(
        self,
        *,
        bid_ref: BidRef | None = None,
        file_path: str | None = None,
    ) -> None:
        if bid_ref is not None and file_path is not None:
            raise specify_either_bid_ref_or_file()
        if bid_ref is not None:
            self._saved_camera_states.pop(bid_ref, None)
            return
        if not file_path:
            return
        target_path = normalize_path(file_path)
        self._saved_camera_states = {
            cached_bid_ref: state
            for cached_bid_ref, state in self._saved_camera_states.items()
            if normalize_path(cached_bid_ref.file_path) != target_path
        }

    @staticmethod
    def _valid_camera_state(state: _CameraState) -> bool:
        if not all(math.isfinite(value) for value in state):
            return False
        dx = state[0] - state[3]
        dy = state[1] - state[4]
        dz = state[2] - state[5]
        return (
            dx * dx + dy * dy + dz * dz > _MIN_CAMERA_DISTANCE_SQUARED
            and 1.0 < state[6] < _MAX_CAMERA_FOV_DEGREES
        )

    def _restore_saved_camera(self, bid_ref: BidRef | None, bounds) -> bool:
        if bid_ref is None:
            return False
        state = self._saved_camera_states.get(bid_ref)
        if state is None:
            return False
        camera = self._renderer.camera
        camera.restore_state(
            ost_renderer.Vec3(*state[:3]),
            ost_renderer.Vec3(*state[3:6]),
            state[6],
            bounds,
        )
        return True

    def _initialize_camera_for_current_scene(self) -> None:
        if self._camera_initialized_for_scene:
            return
        bounds = self._current_view_bounds()
        if not self._restore_saved_camera(self._current_bid_ref, bounds):
            self._renderer.camera.show_object(bounds)
        self._camera_initialized_for_scene = True
        self._zoom_reference_distance = self._get_camera_distance()
        self.zoom_changed.emit(1.0)

    def _stabilize_preserved_camera_for_current_scene(self) -> None:
        camera = self._renderer.camera
        bounds = self._current_view_bounds() or ost_renderer.Box3()
        camera.restore_state(camera.position, camera.target, camera.fov, bounds)

    def _replace_plan_texture(self) -> None:
        self._current_plan_texture = None
        self._has_visible_plan_texture = False
        if not self._plan_texture_provider:
            self._clear_plan_texture()
            return
        data = self._plan_texture_provider(
            self._requested_scene_page_uids or (),
            self._page_floor_elevations,
            self._plan_texture_limits(),
        )
        if data is None:
            self._clear_plan_texture()
            return
        self._renderer.set_plan_texture(
            data.pixels_rgba,
            data.width_px,
            data.height_px,
            data.page_width,
            data.page_height,
            data.plane_x,
            data.plane_y,
            data.plane_z,
            data.opacity,
            data.visible,
            data.flip_u,
            data.flip_v,
        )
        self._current_plan_texture = data
        self._has_visible_plan_texture = bool(data.visible)
        if self._plan_tiles is not None:
            self._plan_tiles.set_plane(data)

    @property
    def has_renderable_content(self) -> bool:
        return self._has_renderable_content()

    def _has_renderable_content(self) -> bool:
        return bool(
            self._renderer
            and (not self._renderer.scene.empty() or self._has_visible_plan_texture)
        )

    def _update_after_plan_texture_change(self) -> None:
        self.scene_content_changed.emit()
        if not self._has_renderable_content():
            self.suspend_rendering()
            self.update()
            return
        self._initialize_camera_for_current_scene()
        if self._surface_hidden:
            self.suspend_rendering()
            self.update()
            return
        if self._render_suspended:
            self.resume_rendering()
        else:
            self.update()

    def _current_view_bounds(self):
        has_scene = not self._renderer.scene.empty()
        has_plan = (
            self._has_visible_plan_texture and self._current_plan_texture is not None
        )
        if not has_scene and not has_plan:
            return None
        bounds = self._renderer.scene.get_bounds() if has_scene else ost_renderer.Box3()
        if has_plan:
            plan = self._current_plan_texture
            padding = max(max(plan.page_width, plan.page_height) * 0.001, 0.05)
            min_x = plan.plane_x - plan.page_width * 0.5
            max_x = plan.plane_x + plan.page_width * 0.5
            min_y = plan.plane_y - plan.page_height * 0.5
            max_y = plan.plane_y + plan.page_height * 0.5
            min_z = plan.plane_z - padding
            max_z = plan.plane_z + padding
            if bounds.is_empty():
                bounds.min = ost_renderer.Vec3(min_x, min_y, min_z)
                bounds.max = ost_renderer.Vec3(max_x, max_y, max_z)
            else:
                bounds.min = ost_renderer.Vec3(
                    min(bounds.min.x, min_x),
                    min(bounds.min.y, min_y),
                    min(bounds.min.z, min_z),
                )
                bounds.max = ost_renderer.Vec3(
                    max(bounds.max.x, max_x),
                    max(bounds.max.y, max_y),
                    max(bounds.max.z, max_z),
                )
        return bounds

    def clear_scene(self) -> None:
        if self._destroyed:
            return
        self._cancel_scene_pointer_interaction()
        self._save_current_camera()
        self._zoom_reference_distance = 0.0
        self._selected_takeoff_uids = []
        self._current_bid_ref = None
        self._displayed_scene_page_uids = ()
        self._displayed_scene_identity = None
        self._loading_bid_ref = None
        self._accepted_scene_bid_ref = None
        self._requested_scene_page_uids = None
        self._page_floor_elevations = {}
        self._scene_refresh_pending = False
        self._camera_initialized_for_scene = False
        if self._renderer:
            self._renderer.scene.clear()
            self._clear_plan_texture()
            self._renderer.camera.reset()
        else:
            self._pending_camera_reset = True
        self._current_plan_texture = None
        self._has_visible_plan_texture = False
        self.suspend_rendering()
        self.scene_content_changed.emit()
        self.update()

    def check_scene_frame_later(self) -> None:
        if not self._destroyed and not self._surface_hidden:
            self._scene_frame_timer.start()

    @QtCore.Slot()
    def _check_scene_frame(self) -> None:
        if (
            self._destroyed
            or self._surface_hidden
            or not self._has_renderable_content()
        ):
            return
        state = self._scene_frame_state()
        if not state.camera_finite:
            self._camera_initialized_for_scene = False
        if state.is_empty:
            self.scene_frame_missing.emit(state)

    def _scene_frame_state(self) -> SceneFrameState:
        renderer = self._renderer
        view = renderer.plan_view_state()
        view_projection = tuple(view["view_projection"])
        near, far = _clip_planes(view_projection)
        bounds = self._current_view_bounds()
        return SceneFrameState(
            widget_size=(self.width(), self.height()),
            viewport=tuple(view["viewport"]),
            near=near,
            far=far,
            bounds_min=(bounds.min.x, bounds.min.y, bounds.min.z),
            bounds_max=(bounds.max.x, bounds.max.y, bounds.max.z),
            mesh_count=renderer.scene.mesh_count(),
            instance_count=renderer.scene.model_instance_count(),
            scene_generation=self._latest_scene_generation,
            suspended=self._render_suspended,
            refresh_pending=self._scene_refresh_pending,
            plan_visible=self._has_visible_plan_texture,
            plan_upload_pending=bool(
                self._plan_tiles is not None and self._plan_tiles.has_pending_uploads()
            ),
            camera_finite=all(math.isfinite(value) for value in view_projection),
        )

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        self._surface_hidden = False
        if not self._ensure_renderer():
            return
        self.check_scene_frame_later()
        self._connect_surface_notifications()
        self._resize_render_surface()
        if self._scene_refresh_pending or not self._has_renderable_content():
            self._render_suspended = True
            self._renderer.suspend()
            return
        self._render_suspended = False
        self._renderer.resume()
        self._renderer.render()

    def hideEvent(self, event: QtGui.QHideEvent) -> None:
        self._surface_hidden = True
        self._scene_frame_timer.stop()
        self._cancel_scene_pointer_interaction()
        self._apply_cursor_mode_cursor()
        self._stop_native_camera_inertia()
        self.suspend_rendering()
        super().hideEvent(event)

    def cleanup(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        self._current_bid_ref = None
        self._displayed_scene_page_uids = ()
        self._displayed_scene_identity = None
        self._loading_bid_ref = None
        self._accepted_scene_bid_ref = None
        self._requested_scene_page_uids = None
        self._page_floor_elevations = {}
        self._scene_refresh_pending = False
        self._camera_initialized_for_scene = False
        self._saved_camera_states = {}
        self._pending_camera_reset = False
        self._render_suspended = True
        self._surface_hidden = True
        self._negative_check_fn = lambda _uids: False
        self._curved_check_fn = lambda _uids: (False, False)
        self._selected_context_state_fn = None
        self._plan_texture_provider = None
        self._current_plan_texture = None
        self._has_visible_plan_texture = False
        self._context_menu_command_trigger = None
        self._context_menu_action_state = None
        self._context_menu_conditions_fn = dict
        self._zoom_cursor = None
        self._disconnect_surface_notifications()
        self._animation_timer.stop()
        self._animation_timer.timeout.disconnect(self._on_animation_frame)
        self._animation_timer.deleteLater()
        self._animation_timer = None
        self._mesh_data_ready.disconnect(self._apply_queued_mesh_data)
        self._surface_metrics_timer.stop()
        self._surface_metrics_timer.timeout.disconnect(self._refresh_surface_metrics)
        self._surface_metrics_timer.deleteLater()
        self._surface_metrics_timer = None
        self._scene_frame_timer.stop()
        plan_tiles = self._plan_tiles
        self._plan_tiles = None
        if plan_tiles is not None:
            try:
                plan_tiles.shutdown()
            except Exception:
                logger.exception("Failed to stop the plan tile worker during cleanup")
        renderer = self._renderer
        self._renderer = None
        if renderer is not None:
            try:
                renderer.shutdown()

            except Exception:
                logger.exception("Failed to shut down ost_renderer during cleanup")
        self._render_surface_size = None

    def _disconnect_surface_notifications(self) -> None:
        if self._surface_window is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._surface_window.screenChanged.disconnect(
                    self._on_surface_screen_changed
                )
        if self._surface_screen is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                self._surface_screen.logicalDotsPerInchChanged.disconnect(
                    self._on_surface_dpi_changed
                )
        self._surface_window = None
        self._surface_screen = None

    def closeEvent(self, event: QtCore.QEvent) -> None:
        self.cleanup()
        super().closeEvent(event)

    def destroy(
        self, destroyWindow: bool = True, destroySubWindows: bool = True
    ) -> None:
        self.cleanup()
        super().destroy(destroyWindow, destroySubWindows)

    def _set_palette_background(self) -> None:
        def set_background_color(c):
            return self.set_background_color(c)

        set_palette_background(self, set_background_color)

    def changeEvent(self, event: QtCore.QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.PaletteChange:
            self._set_palette_background()
