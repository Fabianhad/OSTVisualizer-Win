import contextlib
import logging
from collections.abc import Mapping, Sequence
from typing import cast

from PySide6 import QtCore, QtGui, QtWidgets

from ...application.dtos.mesh_geometry_dto import MeshSceneIdentity
from ...application.interfaces.i_window_icon_provider import IWindowIconProvider
from ...domain.dtos.tower_crane_placement_dto import TowerCranePlacement
from ...domain.entities.identity_refs import BidRef
from ...shared.texts import (
    EXPORT_SERVICE_TITLE_3D_VIEW,
)
from ..actions.action_ids import (
    ACTION_REDO,
    ACTION_RESET_VIEW,
    ACTION_UNDO,
    ACTION_ZOOM_IN,
    ACTION_ZOOM_OUT,
)
from ..components.mesh_view import OpenGLViewer
from ..components.popup_tracking_combo import (
    PopupTrackingComboBox,
    parse_zoom_percent,
    update_zoom_combo,
)
from ..components.scene_navigation_controls import SceneNavigationControls
from ..components.section_cut_controls import SectionCutControls
from ..components.viewer_cursors import make_zoom_cursor
from ..config import (
    DEFAULT_ICON_SIZE,
    NO_MARGINS,
    NO_SPACING,
    VIEWER_ZOOM_COMBO_WIDTH,
    VIEWER_ZOOM_FACTOR,
    VIEWER_ZOOM_LEVELS,
    VIEWER_ZOOM_POPUP_HIDDEN_DELAY_MS,
)
from ..managers.icon_manager import IconId, IconManager
from ..managers.shortcut_manager import ShortcutManager
from ..modes.cursor import CURSOR_MODE_DEFAULT, CURSOR_MODE_PAN, CURSOR_MODE_ZOOM
from ..texts import (
    ACTION_ORBIT_LABEL,
    ACTION_ORBIT_TOOLTIP,
    ACTION_PAN_LABEL,
    ACTION_PAN_TOOLTIP,
    ACTION_RESET_VIEW_LABEL,
    ACTION_RESET_VIEW_TOOLTIP,
    ACTION_ZOOM_IN_LABEL,
    ACTION_ZOOM_IN_TOOLTIP,
    ACTION_ZOOM_LABEL,
    ACTION_ZOOM_OUT_LABEL,
    ACTION_ZOOM_OUT_TOOLTIP,
    ACTION_ZOOM_TOOLTIP,
)

_RESIZE_DEBOUNCE_MS = 100
logger = logging.getLogger(__name__)


class MeshViewWindow(QtWidgets.QMainWindow):
    mesh_clicked = QtCore.Signal(list)
    elements_deleted = QtCore.Signal(list)
    assign_to_area_requested = QtCore.Signal(list)
    reassign_condition_requested = QtCore.Signal(list, str)
    set_negative_requested = QtCore.Signal(list, bool)
    set_curved_requested = QtCore.Signal(list, bool)
    overlay_display_mode_requested = QtCore.Signal(int)
    edges_visibility_requested = QtCore.Signal(bool)
    tower_crane_visibility_requested = QtCore.Signal(bool)
    undo_requested = QtCore.Signal()
    redo_requested = QtCore.Signal()

    def __init__(
        self,
        icon_provider: IWindowIconProvider,
        color_service,
        negative_check_fn=None,
        curved_check_fn=None,
        selected_context_state_fn=None,
        context_menu_conditions_fn=None,
        parent: QtWidgets.QWidget | None = None,
    ):
        super().__init__(parent)
        self._is_closing = False
        self._initial_geometry = QtCore.QByteArray()
        self._initial_show_maximized = True
        self.icon_provider = icon_provider
        self._color_service = color_service
        self.viewer: OpenGLViewer | None = None
        self._zoom_combo: QtWidgets.QComboBox | None = None
        self._context_menu_command_trigger = None
        self._context_menu_action_state = None
        self.setWindowTitle(EXPORT_SERVICE_TITLE_3D_VIEW)
        self.setWindowFlags(
            QtCore.Qt.WindowType.Window
            | QtCore.Qt.WindowType.WindowMinimizeButtonHint
            | QtCore.Qt.WindowType.WindowMaximizeButtonHint
            | QtCore.Qt.WindowType.WindowCloseButtonHint
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.icon_provider.set_window_icon(self)
        self._resize_timer = QtCore.QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(_RESIZE_DEBOUNCE_MS)
        self._resize_timer.timeout.connect(self._on_resize_settled)
        self._setup_ui(
            negative_check_fn,
            curved_check_fn,
            selected_context_state_fn,
            context_menu_conditions_fn,
        )
        ShortcutManager.register_shortcut(self, "undo", self._request_undo)
        ShortcutManager.register_shortcut(self, "redo", self._request_redo)

    def _context_action_enabled(self, action_key: str) -> bool:
        if self._context_menu_action_state is None:
            return False
        state = self._context_menu_action_state(action_key) or {}
        return bool(state.get("enabled", False))

    def _request_undo(self) -> None:
        if self._context_action_enabled(ACTION_UNDO):
            self.undo_requested.emit()

    def _request_redo(self) -> None:
        if self._context_action_enabled(ACTION_REDO):
            self.redo_requested.emit()

    def set_initial_window_state(
        self, geometry: QtCore.QByteArray, is_maximized: bool
    ) -> None:
        self._initial_geometry = QtCore.QByteArray(geometry)
        self._initial_show_maximized = bool(is_maximized)
        if self._initial_geometry and not self._initial_geometry.isEmpty():
            self.restoreGeometry(self._initial_geometry)

    def show_initial_window(self) -> None:
        geometry = self._initial_geometry
        if self._initial_show_maximized:
            if geometry and not geometry.isEmpty():
                self.restoreGeometry(geometry)
            self.showMaximized()
            return
        if geometry and not geometry.isEmpty():
            if self.isMaximized() or self.isMinimized():
                self.showNormal()
            self.restoreGeometry(geometry)
            self.show()
            return
        self.show()

    def _setup_ui(
        self,
        negative_check_fn,
        curved_check_fn,
        selected_context_state_fn,
        context_menu_conditions_fn,
    ) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        main_layout = QtWidgets.QVBoxLayout(central)
        main_layout.setContentsMargins(*NO_MARGINS)
        main_layout.setSpacing(NO_SPACING)
        toolbar = QtWidgets.QToolBar(self)
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
        cursor_actions = self._add_cursor_actions(toolbar)
        camera_actions = self._add_camera_actions(toolbar)
        self._add_zoom_combo(toolbar)
        main_layout.addWidget(toolbar)
        self._build_viewer(central, main_layout, toolbar)
        self._install_viewer_callbacks(
            negative_check_fn,
            curved_check_fn,
            selected_context_state_fn,
            context_menu_conditions_fn,
        )
        self._connect_viewer_signals()
        self._connect_toolbar_actions(cursor_actions, camera_actions)
        SceneNavigationControls(
            self.viewer,
            [*cursor_actions, *camera_actions],
            self._zoom_combo,
            toolbar,
        )

    def _add_cursor_actions(
        self, toolbar: QtWidgets.QToolBar
    ) -> tuple[QtGui.QAction, QtGui.QAction, QtGui.QAction]:
        cursor_group = QtGui.QActionGroup(toolbar)
        cursor_group.setExclusive(True)
        default_action = QtGui.QAction(ACTION_ORBIT_LABEL, toolbar)
        IconManager.apply(default_action, IconId.SELECT_TOOL)
        default_action.setCheckable(True)
        default_action.setChecked(True)
        default_action.setToolTip(ACTION_ORBIT_TOOLTIP)
        cursor_group.addAction(default_action)
        toolbar.addAction(default_action)
        pan_action = QtGui.QAction(ACTION_PAN_LABEL, toolbar)
        IconManager.apply(pan_action, IconId.PAN_TOOL)
        pan_action.setCheckable(True)
        pan_action.setToolTip(ACTION_PAN_TOOLTIP)
        cursor_group.addAction(pan_action)
        toolbar.addAction(pan_action)
        zoom_mode_action = QtGui.QAction(ACTION_ZOOM_LABEL, toolbar)
        IconManager.apply(zoom_mode_action, IconId.ZOOM_TOOL)
        zoom_mode_action.setCheckable(True)
        zoom_mode_action.setToolTip(ACTION_ZOOM_TOOLTIP)
        cursor_group.addAction(zoom_mode_action)
        toolbar.addAction(zoom_mode_action)
        return default_action, pan_action, zoom_mode_action

    def _add_camera_actions(
        self, toolbar: QtWidgets.QToolBar
    ) -> tuple[QtGui.QAction, QtGui.QAction, QtGui.QAction]:
        fit_action = QtGui.QAction(ACTION_RESET_VIEW_LABEL, toolbar)
        IconManager.apply(fit_action, IconId.RESET_VIEW)
        fit_action.setToolTip(ACTION_RESET_VIEW_TOOLTIP)
        toolbar.addAction(fit_action)
        zoom_in_action = QtGui.QAction(ACTION_ZOOM_IN_LABEL, toolbar)
        IconManager.apply(zoom_in_action, IconId.ZOOM_IN)
        zoom_in_action.setToolTip(ACTION_ZOOM_IN_TOOLTIP)
        toolbar.addAction(zoom_in_action)
        zoom_out_action = QtGui.QAction(ACTION_ZOOM_OUT_LABEL, toolbar)
        IconManager.apply(zoom_out_action, IconId.ZOOM_OUT)
        zoom_out_action.setToolTip(ACTION_ZOOM_OUT_TOOLTIP)
        toolbar.addAction(zoom_out_action)
        self._camera_actions = {
            ACTION_ZOOM_IN: zoom_in_action,
            ACTION_ZOOM_OUT: zoom_out_action,
            ACTION_RESET_VIEW: fit_action,
        }
        return fit_action, zoom_in_action, zoom_out_action

    def _add_zoom_combo(self, toolbar: QtWidgets.QToolBar) -> None:
        self._zoom_combo = PopupTrackingComboBox(
            popup_hidden_delay_ms=VIEWER_ZOOM_POPUP_HIDDEN_DELAY_MS
        )
        self._zoom_combo.setEditable(True)
        self._zoom_combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self._zoom_combo.setFixedWidth(VIEWER_ZOOM_COMBO_WIDTH)
        for lvl in VIEWER_ZOOM_LEVELS:
            self._zoom_combo.addItem(f"{lvl}%", lvl)
        self._zoom_combo.setCurrentIndex(-1)
        self._zoom_combo.setEditText("100%")
        toolbar.addWidget(self._zoom_combo)

    def _build_viewer(
        self,
        central: QtWidgets.QWidget,
        main_layout: QtWidgets.QVBoxLayout,
        toolbar: QtWidgets.QToolBar,
    ) -> None:
        self.viewer = OpenGLViewer(central, self._color_service)
        self.viewer.set_zoom_cursor(make_zoom_cursor())
        self.viewer.set_context_menu_command_handlers(
            self._trigger_context_command,
            self._context_command_state,
        )
        self.section_cut_controls = SectionCutControls(self.viewer, central)
        self.section_cut_controls.set_height_reference(toolbar)
        main_layout.addWidget(self.section_cut_controls)
        main_layout.addWidget(self.viewer, 1)

    def _install_viewer_callbacks(
        self,
        negative_check_fn,
        curved_check_fn,
        selected_context_state_fn,
        context_menu_conditions_fn,
    ) -> None:
        if negative_check_fn:
            self.viewer.set_negative_check_fn(negative_check_fn)
        if curved_check_fn:
            self.viewer.set_curved_check_fn(curved_check_fn)
        if selected_context_state_fn:
            self.viewer.set_selected_context_state_fn(selected_context_state_fn)
        if context_menu_conditions_fn:
            self.viewer.set_context_menu_conditions_fn(context_menu_conditions_fn)

    def _connect_viewer_signals(self) -> None:
        self.viewer.mesh_clicked.connect(self.mesh_clicked)
        self.viewer.elements_deleted.connect(self.elements_deleted)
        self.viewer.assign_to_area_requested.connect(self.assign_to_area_requested)
        self.viewer.reassign_condition_requested.connect(
            self.reassign_condition_requested
        )
        self.viewer.set_negative_requested.connect(self.set_negative_requested)
        self.viewer.set_curved_requested.connect(self.set_curved_requested)
        self.viewer.overlay_display_mode_requested.connect(
            self.overlay_display_mode_requested
        )
        self.viewer.edges_visibility_requested.connect(self.edges_visibility_requested)
        self.viewer.tower_crane_visibility_requested.connect(
            self.tower_crane_visibility_requested
        )

    def _connect_toolbar_actions(
        self,
        cursor_actions: tuple[QtGui.QAction, QtGui.QAction, QtGui.QAction],
        camera_actions: tuple[QtGui.QAction, QtGui.QAction, QtGui.QAction],
    ) -> None:
        default_action, pan_action, zoom_mode_action = cursor_actions
        fit_action, zoom_in_action, zoom_out_action = camera_actions
        default_action.toggled.connect(
            lambda checked: (
                self.viewer.set_cursor_mode(CURSOR_MODE_DEFAULT) if checked else None
            )
        )
        pan_action.toggled.connect(
            lambda checked: self.viewer.set_cursor_mode(
                CURSOR_MODE_PAN if checked else CURSOR_MODE_DEFAULT
            )
        )
        zoom_mode_action.toggled.connect(
            lambda checked: self.viewer.set_cursor_mode(
                CURSOR_MODE_ZOOM if checked else CURSOR_MODE_DEFAULT
            )
        )
        fit_action.triggered.connect(self._on_reset_view)
        zoom_in_action.triggered.connect(self._on_zoom_in)
        zoom_out_action.triggered.connect(self._on_zoom_out)
        self.viewer.zoom_changed.connect(self._update_zoom_combo)
        self._popup_open = False
        self._zoom_combo.popup_shown.connect(self._on_zoom_popup_shown)
        self._zoom_combo.popup_hidden.connect(self._on_zoom_popup_hidden)
        self._zoom_combo.activated.connect(self._on_zoom_combo_activated)
        self._zoom_combo.lineEdit().returnPressed.connect(self._on_zoom_text_entered)

    def _on_zoom_popup_shown(self) -> None:
        self._popup_open = True

    def _on_zoom_popup_hidden(self) -> None:
        self._popup_open = False

    def _update_zoom_combo(self, factor: float) -> None:
        if not self._zoom_combo:
            return
        update_zoom_combo(self._zoom_combo, factor)

    def _on_reset_view(self) -> None:
        if self.viewer:
            self.viewer.reset_view()
            self._update_zoom_combo(self.viewer.get_zoom_percent() / 100.0)

    def _on_zoom_in(self) -> None:
        if not self.viewer:
            return
        pct = self.viewer.get_zoom_percent() * VIEWER_ZOOM_FACTOR
        self.viewer.set_zoom_percent(pct)
        self._update_zoom_combo(self.viewer.get_zoom_percent() / 100.0)

    def _on_zoom_out(self) -> None:
        if not self.viewer:
            return
        pct = self.viewer.get_zoom_percent() / VIEWER_ZOOM_FACTOR
        self.viewer.set_zoom_percent(pct)
        self._update_zoom_combo(self.viewer.get_zoom_percent() / 100.0)

    def _on_zoom_combo_activated(self, index: int) -> None:
        if not self._popup_open or not self.viewer or index < 0:
            return
        percent = self._zoom_combo.itemData(index)
        if percent is None:
            return
        self.viewer.set_zoom_percent(float(percent))
        self._update_zoom_combo(self.viewer.get_zoom_percent() / 100.0)

    def _on_zoom_text_entered(self) -> None:
        if not self.viewer or not self._zoom_combo:
            return
        percent = parse_zoom_percent(self._zoom_combo.currentText())
        if percent is None:
            self._update_zoom_combo(self.viewer.get_zoom_percent() / 100.0)
            return
        self.viewer.set_zoom_percent(percent)
        self._update_zoom_combo(self.viewer.get_zoom_percent() / 100.0)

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
        if self._is_closing:
            return
        cast("OpenGLViewer", self.viewer).apply_mesh_data(
            vertices_list,
            normals_list,
            indices_list,
            colors,
            scene_identity=scene_identity,
            page_floor_elevations=page_floor_elevations,
            condition_uids=condition_uids,
            takeoff_uids=takeoff_uids,
            tower_cranes=tower_cranes,
        )

    def begin_scene_load(self, bid_ref: BidRef) -> None:
        if self._is_closing:
            return
        cast("OpenGLViewer", self.viewer).begin_scene_load(bid_ref)

    def prepare_scene_refresh(self, bid_ref: BidRef, page_uids: Sequence[str]) -> None:
        if self._is_closing:
            return
        cast("OpenGLViewer", self.viewer).prepare_scene_refresh(bid_ref, page_uids)

    def present_displayed_scene(self, scene_identity: MeshSceneIdentity) -> bool:
        if self._is_closing:
            return False
        return cast("OpenGLViewer", self.viewer).present_displayed_scene(scene_identity)

    def apply_scene_failure(self, scene_identity: MeshSceneIdentity) -> None:
        if self._is_closing:
            return
        cast("OpenGLViewer", self.viewer).apply_scene_failure(scene_identity)

    def discard_saved_camera_states(
        self,
        *,
        bid_ref: BidRef | None = None,
        file_path: str | None = None,
    ) -> None:
        if self._is_closing:
            return
        cast("OpenGLViewer", self.viewer).discard_saved_camera_states(
            bid_ref=bid_ref,
            file_path=file_path,
        )

    def set_plan_texture_provider(self, provider) -> None:
        if self.viewer:
            self.viewer.set_plan_texture_provider(provider)

    def update_plan_texture(self) -> None:
        if self.viewer:
            self.viewer.update_plan_texture()

    def set_edges_visible(self, visible: bool) -> None:
        if self.viewer:
            self.viewer.set_edges_visible(visible)

    def set_tower_crane_visible(self, visible: bool) -> None:
        if self.viewer:
            self.viewer.set_tower_crane_visible(visible)

    def set_plan_texture_quality(self, quality: str) -> None:
        if self.viewer:
            self.viewer.set_plan_texture_quality(quality)

    def set_selected_takeoffs(self, takeoff_uids: list) -> None:
        if self.viewer:
            self.viewer.set_selected_takeoffs(takeoff_uids)

    def get_selected_takeoff_uids(self) -> list:
        return self.viewer.get_selected_takeoff_uids() if self.viewer else []

    def set_pending_mutation_uids(self, takeoff_uids: set[str]) -> None:
        if self.viewer:
            self.viewer.set_pending_mutation_uids(takeoff_uids)

    def get_pending_mutation_uids(self) -> set[str]:
        return self.viewer.get_pending_mutation_uids() if self.viewer else set()

    def set_pick_enabled(self, enabled: bool) -> None:
        if self.viewer:
            self.viewer.set_pick_enabled(enabled)

    def set_editing_enabled(self, enabled: bool) -> None:
        if self.viewer:
            self.viewer.set_editing_enabled(enabled)

    def set_overlay_display_mode(self, mode: int) -> None:
        if self.viewer:
            self.viewer.set_overlay_display_mode(mode)

    def set_context_menu_command_handlers(self, trigger_fn, action_state_fn) -> None:
        self._context_menu_command_trigger = trigger_fn
        self._context_menu_action_state = action_state_fn
        if self.viewer:
            self.viewer.set_context_menu_command_handlers(
                self._trigger_context_command, self._context_command_state
            )

    def _trigger_context_command(self, action_key: str) -> None:
        if self._is_closing:
            return
        action = self._camera_actions.get(action_key)
        if action is not None:
            if action.isEnabled():
                action.trigger()
        elif self._context_menu_command_trigger is not None:
            self._context_menu_command_trigger(action_key)

    def _context_command_state(self, action_key: str) -> dict:
        if self._is_closing:
            return {"enabled": False}
        action = self._camera_actions.get(action_key)
        if action is not None:
            return {
                "text": action.text(),
                "enabled": action.isEnabled(),
                "checkable": action.isCheckable(),
                "checked": action.isChecked(),
            }
        if self._context_menu_action_state is not None:
            return self._context_menu_action_state(action_key)
        return {}

    def set_selected_context_state_fn(self, fn) -> None:
        if self.viewer:
            self.viewer.set_selected_context_state_fn(fn)

    def set_context_menu_conditions_fn(self, fn) -> None:
        if self.viewer:
            self.viewer.set_context_menu_conditions_fn(fn)

    def clear_scene(self) -> None:
        if self.viewer:
            self.viewer.clear_scene()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self._is_closing:
            self._resize_timer.start()

    def _on_resize_settled(self) -> None:
        if self._is_closing:
            return
        cast("OpenGLViewer", self.viewer).refresh_viewport()

    def cleanup(self) -> None:
        if self._is_closing:
            return
        self._is_closing = True
        resize_timer = self._resize_timer
        self._resize_timer = None
        viewer = self.viewer
        self.viewer = None
        self._zoom_combo = None
        self._context_menu_command_trigger = None
        self._context_menu_action_state = None
        self.icon_provider = None
        self._color_service = None
        if resize_timer is not None:
            try:
                resize_timer.stop()
            except Exception:
                logger.exception("Failed to stop the mesh-window resize timer")
            with contextlib.suppress(RuntimeError, TypeError):
                resize_timer.timeout.disconnect(self._on_resize_settled)
            try:
                resize_timer.deleteLater()
            except Exception:
                logger.exception("Failed to delete the mesh-window resize timer")
        if viewer is not None:
            try:
                viewer.blockSignals(True)
            except Exception:
                logger.exception("Failed to block mesh-viewer signals during cleanup")
            try:
                viewer.cleanup()
            except Exception:
                logger.exception("Failed to clean up the mesh viewer")

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self.cleanup()
        super().closeEvent(event)
