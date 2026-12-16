import logging
from dataclasses import dataclass
from functools import partial
from math import isclose
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ...application.dtos.detached_view_navigation import (
    DetachedViewNavigationSource,
)
from ...domain.entities.identity_refs import BidRef
from ...shared.texts import (
    EXPORT_SERVICE_TITLE_3D_VIEW,
)
from ..actions.action_ids import (
    ACTION_COPY,
    ACTION_CUT,
    ACTION_DELETE,
    ACTION_DUPLICATE,
    ACTION_NEXT_PAGE,
    ACTION_OPEN_FILES,
    ACTION_PASTE,
    ACTION_PREVIOUS_PAGE,
    ACTION_REDO,
    ACTION_RESET_VIEW,
    ACTION_UNDO,
    ACTION_ZOOM_IN,
    ACTION_ZOOM_OUT,
)
from ..adapters.hotlink_event_adapter import HotlinkEventAdapter
from ..components.condition_summary import ConditionSummaryTab
from ..components.conditions_sidebar import ConditionsSidebar
from ..components.layers_sidebar import BidLayersSidebar
from ..components.mesh_view import OpenGLViewer
from ..components.page_combo import PageComboBox
from ..components.page_settings_bar import (
    PageSettingsBar,
    PageSettingsBarAreaCallbacks,
)
from ..components.pan_sidebar import PanSidebar
from ..components.plan_view.view import TakeoffPlanView
from ..components.popup_tracking_combo import (
    PopupTrackingComboBox,
    parse_zoom_percent,
    update_zoom_combo,
)
from ..components.project_tree_view import ProjectView
from ..components.scene_navigation_controls import SceneNavigationControls
from ..components.section_cut_controls import SectionCutControls
from ..components.status_panel import StatusPanel
from ..components.takeoff_toolbar_visibility import TakeoffToolbarVisibilityController
from ..components.toolbar_overflow import (
    PageSettingsOverflowWidget,
    SyncedComboOverflowWidget,
    add_overflow_widget,
)
from ..components.viewer_cursors import (
    make_move_overlay_cursor,
    make_rotate_cursor,
    make_zoom_cursor,
)
from ..config import (
    COMPACT_SPACING,
    DEFAULT_ICON_SIZE,
    INLINE_MARGINS,
    NO_MARGINS,
    NO_SPACING,
    SIDEBAR_MIN_WIDTH,
    TAB_INDEX_SUMMARY,
    TAB_INDEX_TAKEOFF,
    VIEWER_ZOOM_COMBO_WIDTH,
    VIEWER_ZOOM_FACTOR,
    VIEWER_ZOOM_LEVELS,
    VIEWER_ZOOM_POPUP_HIDDEN_DELAY_MS,
)
from ..controllers.menu_controller import MenuController, MenuDependencies
from ..handlers.plan_view_action_handler import PlanViewActionHandler
from ..managers.icon_manager import IconId, IconManager
from ..managers.shortcut_manager import ShortcutManager
from ..managers.ui_access_manager import Feature
from ..modes.cursor import (
    CURSOR_MODE_ANNOTATION_PLACE,
    CURSOR_MODE_DEFAULT,
    CURSOR_MODE_PAN,
    CURSOR_MODE_PLACE,
    CURSOR_MODE_SELECT,
    CURSOR_MODE_ZOOM,
)
from ..services.undo_redo_service import UndoRedoService
from ..texts import (
    ACTION_ALIGN_OVERLAY_IMAGE_LABEL,
    ACTION_ALIGN_OVERLAY_IMAGE_TOOLTIP,
    ACTION_MOVE_OVERLAY_IMAGE_LABEL,
    ACTION_MOVE_OVERLAY_IMAGE_TOOLTIP,
    ACTION_NEXT_PAGE_LABEL,
    ACTION_NEXT_PAGE_TOOLTIP,
    ACTION_PREVIOUS_PAGE_LABEL,
    ACTION_PREVIOUS_PAGE_TOOLTIP,
    ACTION_REMOVE_OVERLAY_IMAGE_TOOLTIP,
    ACTION_RESET_OVERLAY_IMAGE_LABEL,
    ACTION_RESET_OVERLAY_IMAGE_TOOLTIP,
    ACTION_RESET_VIEW_LABEL,
    ACTION_RESET_VIEW_TOOLTIP,
    ACTION_SELECT_OVERLAY_IMAGE_LABEL,
    ACTION_SELECT_OVERLAY_IMAGE_TOOLTIP,
    ACTION_ZOOM_IN_LABEL,
    ACTION_ZOOM_IN_TOOLTIP,
    ACTION_ZOOM_OUT_LABEL,
    ACTION_ZOOM_OUT_TOOLTIP,
    ANNOTATION_VIEW_WINDOW_ACTION_LABEL,
    ANNOTATION_WINDOW_TITLE,
    COMPONENT_BUILDER_ACCESSIBLE_PAN_SIDEBAR,
    COMPONENT_BUILDER_ACTION_BACKOUT_MODE,
    COMPONENT_BUILDER_ACTION_CONDITIONS_SIDEBAR,
    COMPONENT_BUILDER_ACTION_COPY,
    COMPONENT_BUILDER_ACTION_CUT,
    COMPONENT_BUILDER_ACTION_DATABASE,
    COMPONENT_BUILDER_ACTION_DELETE,
    COMPONENT_BUILDER_ACTION_DUPLICATE,
    COMPONENT_BUILDER_ACTION_FOLDER,
    COMPONENT_BUILDER_ACTION_LAYERS_SIDEBAR,
    COMPONENT_BUILDER_ACTION_OPEN,
    COMPONENT_BUILDER_ACTION_PAN_SIDEBAR,
    COMPONENT_BUILDER_ACTION_PASTE,
    COMPONENT_BUILDER_ACTION_PROJECT,
    COMPONENT_BUILDER_ACTION_REDO,
    COMPONENT_BUILDER_ACTION_UNDO,
    COMPONENT_BUILDER_LABEL_COVER_SHEET,
    COMPONENT_BUILDER_LABEL_NEW,
    COMPONENT_BUILDER_LABEL_PAGE_SETTINGS,
    COMPONENT_BUILDER_LABEL_ZOOM,
    COMPONENT_BUILDER_TAB_PROJECTS,
    COMPONENT_BUILDER_TAB_SUMMARY,
    COMPONENT_BUILDER_TAB_TAKEOFF,
    COMPONENT_BUILDER_TOOLTIP_COPY,
    COMPONENT_BUILDER_TOOLTIP_CUT,
    COMPONENT_BUILDER_TOOLTIP_DELETE,
    COMPONENT_BUILDER_TOOLTIP_DUPLICATE,
    COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_CONDITIONS_SIDEBAR,
    COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_LAYERS_SIDEBAR,
    COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_PAN_SIDEBAR,
    COMPONENT_BUILDER_TOOLTIP_NEW_DATABASE,
    COMPONENT_BUILDER_TOOLTIP_NEW_FOLDER,
    COMPONENT_BUILDER_TOOLTIP_NEW_PROJECT,
    COMPONENT_BUILDER_TOOLTIP_OPEN,
    COMPONENT_BUILDER_TOOLTIP_PASTE,
    COMPONENT_BUILDER_TOOLTIP_REDO,
    COMPONENT_BUILDER_TOOLTIP_SELECT_A_VISIBLE_AREA_TAKEOFF_TO,
    COMPONENT_BUILDER_TOOLTIP_SHOW_COVER_SHEET,
    COMPONENT_BUILDER_TOOLTIP_UNDO,
    DETACH_3D_VIEW_TOOLTIP,
    MAIN_TOOLBAR_LABEL,
    MENU_BUILDER_ACTION_REMOVE_OVERLAY_IMAGE,
    OVERLAY_TOOLS_TOOLBAR_LABEL,
    PLAN_TOOLS_TOOLBAR_LABEL,
    VIEW_LABEL,
    VIEW_TOOLBAR_LABEL,
    VIEW_WINDOW_TITLE,
    VIEWER_2D_LABEL,
    VIEWER_2D_TOOLTIP,
    VIEWER_3D_TOOLTIP,
)
from ..utils.annotation_style_controls import (
    apply_annotation_tool_icon_color,
    create_annotation_tool_split_button,
)
from ..utils.plan_tool_registry import (
    PAGE_SELECTOR_ITEM,
    PAGE_SETTINGS_ITEM,
    PLAN_ANNOTATION_TOOL_SPECS,
    PLAN_TOOL_SPECS,
    ZOOM_SELECTOR_ITEM,
)
from ..visualization.native_page_plane import NativePageImagePlaneProvider

_SELECTABLE_VIEW_COUNT = 2


logger = logging.getLogger(__name__)


class _PlanRibbonToolBar(QtWidgets.QToolBar):
    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self._preferred_docked_height = 0

    def set_preferred_docked_height(self, height: int) -> None:
        height = max(0, int(height))
        if self._preferred_docked_height == height:
            return
        self._preferred_docked_height = height
        self.updateGeometry()

    def sizeHint(self) -> QtCore.QSize:
        hint = super().sizeHint()
        if (
            not self.isFloating()
            and self.orientation() == QtCore.Qt.Orientation.Vertical
            and self._preferred_docked_height > 0
        ):
            hint.setHeight(max(hint.height(), self._preferred_docked_height))
        return hint

    def minimumSizeHint(self) -> QtCore.QSize:
        hint = super().minimumSizeHint()
        if (
            not self.isFloating()
            and self.orientation() == QtCore.Qt.Orientation.Vertical
            and self._preferred_docked_height > 0
        ):
            hint.setHeight(max(hint.height(), self._preferred_docked_height))
        return hint


class _PlanToolbarLayoutSyncFilter(QtCore.QObject):
    def __init__(self, callback, parent: QtCore.QObject | None = None):
        super().__init__(parent)
        self._callback = callback
        self._sync_pending = False

    def eventFilter(self, watched, event) -> bool:
        if (
            event.type()
            in (
                QtCore.QEvent.Type.Show,
                QtCore.QEvent.Type.Resize,
                QtCore.QEvent.Type.LayoutRequest,
            )
            and not self._sync_pending
        ):
            self._sync_pending = True
            QtCore.QTimer.singleShot(0, self._run_callback)
        return super().eventFilter(watched, event)

    def _run_callback(self) -> None:
        if not isValid(self):
            return
        self._sync_pending = False
        self._callback()


class _TakeoffViewSelectorController(QtCore.QObject):
    def __init__(
        self,
        toolbar: QtWidgets.QToolBar,
        view_stack: QtWidgets.QStackedWidget,
        view_3d_action: QtGui.QAction,
        view_2d_action: QtGui.QAction,
    ) -> None:
        super().__init__(toolbar)
        self._toolbar = toolbar
        self._view_stack = view_stack
        self._actions_by_index = {
            0: view_3d_action,
            1: view_2d_action,
        }
        for action in self._actions_by_index.values():
            action.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        available_indexes = [
            index
            for index, action in self._actions_by_index.items()
            if action.isVisible() and action.isEnabled()
        ]
        selector_visible = len(available_indexes) == _SELECTABLE_VIEW_COUNT
        if self._toolbar.isHidden() == selector_visible:
            self._toolbar.setVisible(selector_visible)
        if (
            len(available_indexes) == 1
            and self._view_stack.currentIndex() != available_indexes[0]
        ):
            self._view_stack.setCurrentIndex(available_indexes[0])


@dataclass
class ComponentBundle:
    central_widget: QtWidgets.QWidget
    tab_widget: QtWidgets.QTabWidget
    takeoff_tab: QtWidgets.QWidget
    summary_tab: QtWidgets.QWidget
    project_view: ProjectView
    takeoff_sidebar: PageComboBox
    conditions_sidebar: ConditionsSidebar
    condition_summary_tab: ConditionSummaryTab
    opengl_viewer: OpenGLViewer
    plan_view: TakeoffPlanView
    view_stack: QtWidgets.QStackedWidget
    status_panel: StatusPanel
    plan_tools_toolbar: QtWidgets.QToolBar
    overlay_tools_toolbar: QtWidgets.QToolBar
    view_toolbar: QtWidgets.QToolBar
    main_toolbar: QtWidgets.QToolBar
    takeoff_toolbar_visibility: TakeoffToolbarVisibilityController
    view_2d_action: QtGui.QAction
    view_3d_action: QtGui.QAction
    new_project_action: QtGui.QAction
    new_folder_action: QtGui.QAction
    new_database_action: QtGui.QAction
    open_files_action: QtGui.QAction
    copy_action: QtGui.QAction
    cut_action: QtGui.QAction
    paste_action: QtGui.QAction
    delete_action: QtGui.QAction
    undo_action: QtGui.QAction
    redo_action: QtGui.QAction
    duplicate_action: QtGui.QAction
    zoom_in_action: QtGui.QAction
    zoom_out_action: QtGui.QAction
    reset_view_action: QtGui.QAction
    next_page_action: QtGui.QAction
    previous_page_action: QtGui.QAction
    plan_tool_actions: dict[str, QtGui.QAction]
    select_action: QtGui.QAction
    pan_action: QtGui.QAction
    zoom_mode_action: QtGui.QAction
    backout_action: QtGui.QAction
    add_overlay_image_action: QtGui.QAction
    remove_overlay_image_action: QtGui.QAction
    move_overlay_action: QtGui.QAction
    align_overlay_action: QtGui.QAction
    reset_overlay_image_action: QtGui.QAction
    cover_sheet_button: QtWidgets.QToolButton
    page_settings_bar: PageSettingsBar
    bid_layers_sidebar: BidLayersSidebar
    takeoff_splitter: QtWidgets.QSplitter
    left_splitter: QtWidgets.QSplitter
    layers_toggle_action: QtGui.QAction
    conditions_toggle_action: QtGui.QAction
    annotation_window_action: QtGui.QAction
    view_window_action: QtGui.QAction
    place_action: QtGui.QAction = None
    mesh_window_action: QtGui.QAction = None
    pan_sidebar: PanSidebar = None
    left_column_splitter: QtWidgets.QSplitter = None
    pan_toggle_action: QtGui.QAction = None
    plan_view_handler: object = None
    undo_service: object = None


@dataclass(frozen=True)
class ComponentBuildServices:
    event_bus: object
    color_service: object
    coordinate_transformer_factory: object
    infrastructure_provider: object
    project_read_service: object
    project_write_service: object
    project_data_service: object
    annotation_write_service: object
    register_hotlink_adapter_fn: object
    ui_state_manager: object
    ui_event_handler: object
    deferred_persistence_manager: object
    page_visualization_metadata_service: object
    workspace_state_model: object
    ui_access_manager: object = None


class _ComponentBuildState(SimpleNamespace):
    """Widgets and collaborators shared between the component build steps."""


class ComponentBuilder:
    def __init__(self, window: QtWidgets.QMainWindow):
        self.window = window

    def build_components(self, services: ComponentBuildServices) -> ComponentBundle:
        parts = _ComponentBuildState(
            event_bus=services.event_bus,
            color_service=services.color_service,
            coordinate_transformer_factory=services.coordinate_transformer_factory,
            infrastructure_provider=services.infrastructure_provider,
            project_read_service=services.project_read_service,
            project_write_service=services.project_write_service,
            project_data_service=services.project_data_service,
            annotation_write_service=services.annotation_write_service,
            register_hotlink_adapter_fn=services.register_hotlink_adapter_fn,
            ui_state_manager=services.ui_state_manager,
            ui_event_handler=services.ui_event_handler,
            deferred_persistence_manager=services.deferred_persistence_manager,
            page_visualization_metadata_service=services.page_visualization_metadata_service,
            workspace_state_model=services.workspace_state_model,
            ui_access_manager=services.ui_access_manager,
        )
        self._build_projects_tab(parts)
        self._build_view_switcher(parts)
        self._build_viewer_stack(parts)
        self._build_page_navigation(parts)
        self._build_plan_tool_actions(parts)
        self._build_zoom_combo(parts)
        self._build_zoom_handlers(parts)
        self._build_page_settings_bar(parts)
        self._connect_view_navigation(parts)
        self._connect_cursor_tools(parts)
        self._build_ribbon_toolbars(parts)
        self._build_window_actions(parts)
        self._build_new_button(parts)
        self._build_edit_actions(parts)
        self._dock_toolbars(parts)
        self._build_sidebars(parts)
        self._build_sidebar_toggles(parts)
        self._build_summary_tab(parts)
        self._sync_toolbar_layout(parts)
        return ComponentBundle(
            central_widget=parts.central_widget,
            tab_widget=parts.tab_widget,
            takeoff_tab=parts.takeoff_tab,
            summary_tab=parts.summary_tab,
            project_view=parts.project_view,
            takeoff_sidebar=parts.page_combo,
            conditions_sidebar=parts.conditions_sidebar,
            condition_summary_tab=parts.condition_summary_tab,
            opengl_viewer=parts.canvas,
            plan_view=parts.plan_view,
            view_stack=parts.view_stack,
            status_panel=parts.status_panel,
            plan_tools_toolbar=parts.plan_tools_toolbar,
            overlay_tools_toolbar=parts.overlay_tools_toolbar,
            view_toolbar=parts.workspace_view_toolbar,
            main_toolbar=parts.workspace_main_toolbar,
            takeoff_toolbar_visibility=parts.takeoff_toolbar_visibility,
            view_2d_action=parts.btn_2d_action,
            view_3d_action=parts.btn_3d_action,
            new_project_action=parts.new_project_action,
            new_folder_action=parts.new_folder_action,
            new_database_action=parts.new_database_action,
            open_files_action=parts.open_files_action,
            copy_action=parts.copy_action,
            cut_action=parts.cut_action,
            paste_action=parts.paste_action,
            delete_action=parts.delete_action,
            undo_action=parts.undo_action,
            redo_action=parts.redo_action,
            duplicate_action=parts.duplicate_action,
            zoom_in_action=parts.zoom_in_action,
            zoom_out_action=parts.zoom_out_action,
            reset_view_action=parts.fit_action,
            next_page_action=parts.next_page_action,
            previous_page_action=parts.previous_page_action,
            plan_tool_actions=parts.plan_tool_actions,
            select_action=parts.select_action,
            pan_action=parts.pan_action,
            zoom_mode_action=parts.zoom_mode_action,
            backout_action=parts.backout_action,
            add_overlay_image_action=parts.add_overlay_image_action,
            remove_overlay_image_action=parts.remove_overlay_image_action,
            move_overlay_action=parts.move_overlay_action,
            align_overlay_action=parts.align_overlay_action,
            reset_overlay_image_action=parts.reset_overlay_image_action,
            cover_sheet_button=parts.cover_sheet_button,
            page_settings_bar=parts.page_settings_bar,
            bid_layers_sidebar=parts.bid_layers_sidebar,
            takeoff_splitter=parts.takeoff_splitter,
            left_splitter=parts.left_splitter,
            layers_toggle_action=parts.layers_toggle_action,
            conditions_toggle_action=parts.conditions_toggle_action,
            annotation_window_action=parts.ann_action,
            view_window_action=parts.view_window_action,
            place_action=parts.place_action,
            mesh_window_action=parts.mesh_window_action,
            pan_sidebar=parts.pan_sidebar,
            left_column_splitter=parts.left_column_splitter,
            pan_toggle_action=parts.pan_toggle_action,
            plan_view_handler=parts._plan_view_handler,
            undo_service=parts._undo_svc,
        )

    def _build_projects_tab(self, parts: _ComponentBuildState) -> None:
        parts.central_widget = QtWidgets.QWidget()
        parts.central_layout = QtWidgets.QVBoxLayout(parts.central_widget)
        parts.central_layout.setContentsMargins(*INLINE_MARGINS)
        parts.central_layout.setSpacing(NO_SPACING)
        parts.tab_widget = QtWidgets.QTabWidget(parts.central_widget)
        parts.tab_widget.setDocumentMode(True)
        projects_tab = QtWidgets.QWidget()
        bids_layout = QtWidgets.QVBoxLayout(projects_tab)
        bids_layout.setContentsMargins(*NO_MARGINS)
        bids_layout.setSpacing(COMPACT_SPACING)
        parts.project_view = ProjectView(
            parent=projects_tab,
            event_bus=parts.event_bus,
            on_bid_selection=parts.ui_event_handler.handle_bid_selection,
            on_bid_activated=lambda _bid_ref: parts.tab_widget.setCurrentIndex(
                TAB_INDEX_TAKEOFF
            ),
        )
        bids_layout.addWidget(parts.project_view)
        parts.tab_widget.addTab(projects_tab, COMPONENT_BUILDER_TAB_PROJECTS)

    def _build_view_switcher(self, parts: _ComponentBuildState) -> None:
        parts.takeoff_tab = QtWidgets.QWidget()
        parts.takeoff_layout = QtWidgets.QHBoxLayout(parts.takeoff_tab)
        parts.takeoff_layout.setContentsMargins(*NO_MARGINS)
        parts.takeoff_layout.setSpacing(NO_SPACING)
        parts.page_combo = PageComboBox()
        parts.page_combo.page_selection_changed.connect(
            parts.ui_event_handler.handle_page_selection
        )
        parts.page_combo.active_page_changed.connect(
            parts.ui_event_handler.handle_active_page_changed
        )
        parts.viewer_container = QtWidgets.QWidget(parts.takeoff_tab)
        parts.viewer_container_layout = QtWidgets.QVBoxLayout(parts.viewer_container)
        parts.viewer_container_layout.setContentsMargins(*NO_MARGINS)
        parts.viewer_container_layout.setSpacing(NO_SPACING)
        parts.view_toolbar = QtWidgets.QToolBar(parts.viewer_container)
        parts.view_toolbar.setMovable(False)
        parts.view_toolbar.setFloatable(False)
        parts.view_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.btn_3d = QtWidgets.QToolButton()
        parts.btn_3d.setText(EXPORT_SERVICE_TITLE_3D_VIEW)
        parts.btn_3d.setCheckable(True)
        parts.btn_3d.setChecked(True)
        parts.btn_3d.setToolTip(VIEWER_3D_TOOLTIP)
        parts.btn_2d = QtWidgets.QToolButton()
        parts.btn_2d.setText(VIEWER_2D_LABEL)
        parts.btn_2d.setCheckable(True)
        parts.btn_2d.setToolTip(VIEWER_2D_TOOLTIP)
        view_group = QtWidgets.QButtonGroup(parts.takeoff_tab)
        view_group.addButton(parts.btn_3d, 0)
        view_group.addButton(parts.btn_2d, 1)
        parts.btn_3d_action = parts.view_toolbar.addWidget(parts.btn_3d)
        parts.btn_2d_action = parts.view_toolbar.addWidget(parts.btn_2d)

    def _build_viewer_stack(self, parts: _ComponentBuildState) -> None:
        parts.view_stack = QtWidgets.QStackedWidget(parts.viewer_container)
        viewer_frame_3d = QtWidgets.QFrame()
        viewer_frame_3d.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        viewer_layout_3d = QtWidgets.QVBoxLayout(viewer_frame_3d)
        viewer_layout_3d.setContentsMargins(*NO_MARGINS)
        viewer_layout_3d.setSpacing(NO_SPACING)
        parts.canvas = OpenGLViewer(viewer_frame_3d, parts.color_service)
        parts.canvas.setContentsMargins(*NO_MARGINS)
        parts.section_cut_controls = SectionCutControls(parts.canvas, viewer_frame_3d)
        viewer_layout_3d.addWidget(parts.section_cut_controls)
        viewer_layout_3d.addWidget(parts.canvas, 1)
        viewer_frame_2d = QtWidgets.QFrame()
        viewer_frame_2d.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        viewer_layout_2d = QtWidgets.QVBoxLayout(viewer_frame_2d)
        viewer_layout_2d.setContentsMargins(*NO_MARGINS)
        viewer_layout_2d.setSpacing(NO_SPACING)
        coord_system = parts.coordinate_transformer_factory.create()
        renderers = parts.infrastructure_provider.create_plan_view_renderers(
            coord_system, parts.color_service
        )
        page_plane_provider = NativePageImagePlaneProvider(
            parts.project_data_service,
            parts.ui_state_manager,
            renderers.page_cache,
            parts.page_visualization_metadata_service,
        )
        parts.ui_event_handler.set_plan_texture_provider(
            page_plane_provider.build_for_scene
        )
        parts.plan_view = TakeoffPlanView(
            parts.color_service,
            renderers.rendering_service,
            renderers.load_coordinator,
            renderers.takeoff_renderer,
            renderers.annotation_renderer,
            renderers.linear_geometry,
            renderers.prefetch_coordinator,
            viewer_frame_2d,
        )
        if parts.ui_access_manager:

            def _main_plan_access():
                return parts.ui_access_manager.get_plan_surface_access(
                    parts.ui_access_manager.current_plan_surface_context()
                )

            parts.plan_view.set_text_annotation_inline_edit_allowed_fn(
                lambda: _main_plan_access().can_edit_annotation_text
            )

            def _annotation_placement_allowed() -> bool:
                access = _main_plan_access()
                if parts.plan_view.annotation_place_type:
                    return access.can_continue_annotation_placement
                return access.can_place_annotations

            parts.plan_view.set_annotation_placement_allowed_fn(
                _annotation_placement_allowed
            )
        parts.plan_view.setContentsMargins(*NO_MARGINS)
        viewer_layout_2d.addWidget(parts.plan_view)
        hotlink_adapter = HotlinkEventAdapter(parts.event_bus)
        hotlink_adapter.set_plan_view(parts.plan_view)
        parts.register_hotlink_adapter_fn(hotlink_adapter)
        parts.view_stack.addWidget(viewer_frame_3d)
        parts.view_stack.addWidget(viewer_frame_2d)
        parts.plan_view.setEnabled(False)
        parts.btn_3d.clicked.connect(lambda: parts.view_stack.setCurrentIndex(0))
        parts.btn_2d.clicked.connect(lambda: parts.view_stack.setCurrentIndex(1))

    def _build_page_navigation(self, parts: _ComponentBuildState) -> None:
        parts.main_toolbar = QtWidgets.QToolBar(parts.viewer_container)
        parts.main_toolbar.setMovable(False)
        parts.main_toolbar.setFloatable(False)
        parts.main_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.section_cut_controls.set_height_reference(parts.main_toolbar)
        parts.main_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        parts.takeoff_toolbar_items = {}

        def _create_action_button(
            parent: QtWidgets.QWidget, action: QtGui.QAction
        ) -> QtWidgets.QToolButton:
            button = QtWidgets.QToolButton(parent)
            button.setDefaultAction(action)
            button.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
            if isinstance(parent, QtWidgets.QToolBar):
                button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            return button

        parts._create_action_button = _create_action_button

        parts.previous_page_action = QtGui.QAction(
            ACTION_PREVIOUS_PAGE_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.previous_page_action, IconId.PREVIOUS_PAGE)
        parts.previous_page_action.setToolTip(ACTION_PREVIOUS_PAGE_TOOLTIP)
        parts.previous_page_action.triggered.connect(parts.page_combo.go_prev)
        btn_prev_page = QtWidgets.QToolButton()
        btn_prev_page.setDefaultAction(parts.previous_page_action)
        btn_prev_page.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.takeoff_toolbar_items[ACTION_PREVIOUS_PAGE] = add_overflow_widget(
            parts.main_toolbar,
            btn_prev_page,
            overflow_factory=lambda parent: parts._create_action_button(
                parent, parts.previous_page_action
            ),
            text=parts.previous_page_action.text(),
            visibility_action=parts.previous_page_action,
        )
        parts.takeoff_toolbar_items[PAGE_SELECTOR_ITEM] = parts.main_toolbar.addWidget(
            parts.page_combo
        )
        parts.next_page_action = QtGui.QAction(
            ACTION_NEXT_PAGE_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.next_page_action, IconId.NEXT_PAGE)
        parts.next_page_action.setToolTip(ACTION_NEXT_PAGE_TOOLTIP)
        parts.next_page_action.triggered.connect(self.window.go_next_takeoff_page)
        btn_next_page = QtWidgets.QToolButton()
        btn_next_page.setDefaultAction(parts.next_page_action)
        btn_next_page.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.takeoff_toolbar_items[ACTION_NEXT_PAGE] = add_overflow_widget(
            parts.main_toolbar,
            btn_next_page,
            overflow_factory=lambda parent: parts._create_action_button(
                parent, parts.next_page_action
            ),
            text=parts.next_page_action.text(),
            visibility_action=parts.next_page_action,
        )

        def _update_page_nav_actions(_uid=None) -> None:
            order = parts.page_combo.get_page_order()
            active_uid = parts.page_combo.get_active_page_uid()
            active_index = order.index(active_uid) if active_uid in order else -1
            can_go_prev = active_index > 0
            can_go_next = active_index >= 0 and (
                active_index < len(order) - 1
                or (
                    active_index == len(order) - 1
                    and self.window.can_add_page_from_takeoff_tab()
                )
            )
            parts.previous_page_action.setEnabled(can_go_prev)
            parts.next_page_action.setEnabled(can_go_next)

        _update_page_nav_actions()
        parts.page_combo.active_page_changed.connect(_update_page_nav_actions)
        parts.page_combo.navigation_state_changed.connect(_update_page_nav_actions)
        page_nav_spacer = QtWidgets.QWidget()
        page_nav_spacer.setFixedWidth(6)
        parts.page_nav_spacer_action = parts.main_toolbar.addWidget(page_nav_spacer)

    def _build_plan_tool_actions(self, parts: _ComponentBuildState) -> None:
        plan_tool_group = QtGui.QActionGroup(parts.viewer_container)
        plan_tool_group.setExclusive(True)
        parts.plan_tool_actions = {}

        def _create_annotation_split_button(
            parent: QtWidgets.QWidget,
            action: QtGui.QAction,
            annotation_type: str,
        ) -> QtWidgets.QWidget:
            button = QtWidgets.QToolButton(parent)
            button.setDefaultAction(action)
            button.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
            split_button, _ = create_annotation_tool_split_button(
                parent,
                button,
                lambda: self.window.get_annotation_style_for_tool(annotation_type),
                lambda **style_updates: self.window.set_annotation_style_for_tool(
                    annotation_type, **style_updates
                ),
                icon_size=QtCore.QSize(*DEFAULT_ICON_SIZE),
                annotation_type=annotation_type,
            )
            return split_button

        for spec in PLAN_TOOL_SPECS:
            action = QtGui.QAction(spec.label, parts.viewer_container)
            IconManager.apply(action, spec.icon_id)
            action.setCheckable(True)
            action.setToolTip(spec.tooltip)
            if spec.action_key == "select_tool":
                action.setChecked(True)
            plan_tool_group.addAction(action)
            parts.plan_tool_actions[spec.action_key] = action
            if spec.annotation_type is not None:
                split_button = _create_annotation_split_button(
                    parts.viewer_container,
                    action,
                    spec.annotation_type,
                )
                parts.takeoff_toolbar_items[spec.action_key] = add_overflow_widget(
                    parts.main_toolbar,
                    split_button,
                    overflow_factory=(
                        lambda parent, tool_action=action, annotation_type=spec.annotation_type: (
                            _create_annotation_split_button(
                                parent, tool_action, annotation_type
                            )
                        )
                    ),
                    text=action.text(),
                    visibility_action=action,
                )
            else:
                parts.takeoff_toolbar_items[spec.action_key] = add_overflow_widget(
                    parts.main_toolbar,
                    parts._create_action_button(parts.main_toolbar, action),
                    overflow_factory=lambda parent, command=action: (
                        parts._create_action_button(parent, command)
                    ),
                    text=action.text(),
                    visibility_action=action,
                )
        apply_annotation_tool_icon_color(parts.plan_tool_actions)
        parts.select_action = parts.plan_tool_actions["select_tool"]
        parts.place_action = parts.plan_tool_actions["place_tool"]
        parts.pan_action = parts.plan_tool_actions["pan_tool"]
        parts.zoom_mode_action = parts.plan_tool_actions["zoom_tool"]
        _zoom_cursor = make_zoom_cursor()
        parts.plan_view.set_zoom_cursor(_zoom_cursor)
        parts.canvas.set_zoom_cursor(_zoom_cursor)
        parts.plan_view.set_rotate_cursor(make_rotate_cursor())
        parts.plan_view.set_move_overlay_cursor(make_move_overlay_cursor())
        parts.fit_action = QtGui.QAction(
            ACTION_RESET_VIEW_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.fit_action, IconId.RESET_VIEW)
        parts.fit_action.setToolTip(ACTION_RESET_VIEW_TOOLTIP)
        parts.zoom_in_action = QtGui.QAction(
            ACTION_ZOOM_IN_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.zoom_in_action, IconId.ZOOM_IN)
        parts.zoom_in_action.setToolTip(ACTION_ZOOM_IN_TOOLTIP)
        parts.zoom_out_action = QtGui.QAction(
            ACTION_ZOOM_OUT_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.zoom_out_action, IconId.ZOOM_OUT)
        parts.zoom_out_action.setToolTip(ACTION_ZOOM_OUT_TOOLTIP)
        for key, command in (
            (ACTION_RESET_VIEW, parts.fit_action),
            (ACTION_ZOOM_IN, parts.zoom_in_action),
            (ACTION_ZOOM_OUT, parts.zoom_out_action),
        ):
            parts.takeoff_toolbar_items[key] = add_overflow_widget(
                parts.main_toolbar,
                parts._create_action_button(parts.main_toolbar, command),
                overflow_factory=lambda parent, action=command: (
                    parts._create_action_button(parent, action)
                ),
                text=command.text(),
                visibility_action=command,
            )

    def _build_zoom_combo(self, parts: _ComponentBuildState) -> None:
        parts.zoom_combo = PopupTrackingComboBox(
            popup_hidden_delay_ms=VIEWER_ZOOM_POPUP_HIDDEN_DELAY_MS
        )
        parts.zoom_combo.setEditable(True)
        parts.zoom_combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        parts.zoom_combo.setFixedWidth(VIEWER_ZOOM_COMBO_WIDTH)
        for _lvl in VIEWER_ZOOM_LEVELS:
            parts.zoom_combo.addItem(f"{_lvl}%", _lvl)
        parts.zoom_combo.setCurrentIndex(-1)
        parts.zoom_combo.setEditText("100%")
        parts._last_2d_zoom = [1.0]
        parts._zoom_drafts = {}
        parts._popup_open = [False]
        parts.zoom_combo.popup_shown.connect(
            lambda: parts._popup_open.__setitem__(0, True)
        )
        parts.zoom_combo.popup_hidden.connect(
            lambda: parts._popup_open.__setitem__(0, False)
        )

        def _zoom_context():
            return (
                parts.ui_state_manager.get_selected_bid_ref(),
                parts.plan_view.current_page_uid,
            )

        parts._zoom_context = _zoom_context

        def _update_combo(factor: float) -> None:
            index = parts.view_stack.currentIndex()
            draft = parts._zoom_drafts.get(index)
            if draft is not None:
                context, draft_factor, text = draft
                if context == parts._zoom_context() and isclose(draft_factor, factor):
                    with QtCore.QSignalBlocker(parts.zoom_combo):
                        parts.zoom_combo.setCurrentIndex(-1)
                        parts.zoom_combo.setEditText(text)
                    return
                parts._zoom_drafts.pop(index)
            update_zoom_combo(parts.zoom_combo, factor)

        parts._update_combo = _update_combo

        def _remember_zoom_draft(text: str) -> None:
            index = parts.view_stack.currentIndex()
            factor = (
                parts.canvas.get_zoom_percent() / 100.0
                if index == 0
                else parts._last_2d_zoom[0]
            )
            parts._zoom_drafts[index] = (parts._zoom_context(), factor, text)

        parts.zoom_combo.lineEdit().textEdited.connect(_remember_zoom_draft)

        def _discard_replaced_zoom_contexts() -> None:
            context = parts._zoom_context()
            for index, draft in list(parts._zoom_drafts.items()):
                if draft[0] != context:
                    parts._zoom_drafts.pop(index)

        parts.plan_view.page_geometry_ready.connect(_discard_replaced_zoom_contexts)

    def _build_zoom_handlers(self, parts: _ComponentBuildState) -> None:
        def _on_zoom_changed(factor: float) -> None:
            if parts.plan_view.current_page_uid is None:
                return
            draft = parts._zoom_drafts.get(1)
            if draft is not None and (
                draft[0] != parts._zoom_context() or not isclose(draft[1], factor)
            ):
                parts._zoom_drafts.pop(1)
            parts._last_2d_zoom[0] = factor
            if parts.view_stack.currentIndex() == 1:
                parts._update_combo(factor)

        parts._on_zoom_changed = _on_zoom_changed

        def _apply_zoom_combo_index(index: int) -> None:
            if index < 0:
                return
            percent = parts.zoom_combo.itemData(index)
            if percent is None:
                return
            parts._zoom_drafts.pop(parts.view_stack.currentIndex(), None)
            percent = float(percent)
            if parts.view_stack.currentIndex() == 0:
                parts.canvas.set_zoom_percent(percent)
                parts._update_combo(parts.canvas.get_zoom_percent() / 100.0)
            else:
                parts.plan_view.set_zoom_percent(percent)

        def _on_zoom_combo_activated(index: int) -> None:
            if parts._popup_open[0]:
                _apply_zoom_combo_index(index)

        parts._on_zoom_combo_activated = _on_zoom_combo_activated

        def _apply_zoom_text(text: str) -> None:
            parts._zoom_drafts.pop(parts.view_stack.currentIndex(), None)
            percent = parse_zoom_percent(text)
            if percent is None:
                factor = (
                    parts.canvas.get_zoom_percent() / 100.0
                    if parts.view_stack.currentIndex() == 0
                    else parts._last_2d_zoom[0]
                )
                parts._update_combo(factor)
                return
            if parts.view_stack.currentIndex() == 0:
                parts.canvas.set_zoom_percent(percent)
                parts._update_combo(parts.canvas.get_zoom_percent() / 100.0)
            else:
                parts.plan_view.set_zoom_percent(percent)

        def _on_zoom_text_entered() -> None:
            _apply_zoom_text(parts.zoom_combo.currentText())

        parts._on_zoom_text_entered = _on_zoom_text_entered

        def _on_overflow_zoom_activated(index: int) -> None:
            parts.zoom_combo.setCurrentIndex(index)
            _apply_zoom_combo_index(index)

        def _on_overflow_zoom_text_submitted(text: str) -> None:
            parts.zoom_combo.setEditText(text)
            _apply_zoom_text(text)

        def _create_zoom_overflow_widget(
            parent: QtWidgets.QWidget,
        ) -> SyncedComboOverflowWidget:
            return SyncedComboOverflowWidget(
                parts.zoom_combo,
                COMPONENT_BUILDER_LABEL_ZOOM,
                _on_overflow_zoom_activated,
                parent,
                on_text_submitted=_on_overflow_zoom_text_submitted,
            )

        parts.takeoff_toolbar_items[ZOOM_SELECTOR_ITEM] = add_overflow_widget(
            parts.main_toolbar,
            parts.zoom_combo,
            overflow_factory=_create_zoom_overflow_widget,
            text=COMPONENT_BUILDER_LABEL_ZOOM,
        )

    def _build_page_settings_bar(self, parts: _ComponentBuildState) -> None:
        def load_bid_areas(file_path, bid_uid):
            if parts.project_write_service.uses_sql_collaboration_mutations(file_path):
                return parts.project_data_service.get_bid_area_snapshot()
            return parts.project_read_service.get_bid_areas(file_path, bid_uid)

        def refresh_bid_areas(file_path, bid_uid, deleted_uids):
            try:
                areas = parts.project_read_service.get_area_family(file_path, bid_uid)
            except Exception:
                logger.warning("Area-family refresh failed after save", exc_info=True)
                return None
            if not parts.project_data_service.replace_bid_areas_after_local_save(
                BidRef(file_path, str(bid_uid)), areas, deleted_uids
            ):
                return None
            return areas

        parts.page_settings_bar = PageSettingsBar(
            get_page_fn=parts.project_data_service.get_page,
            icon_provider=self.window.icon_provider,
            event_bus=parts.event_bus,
            area_callbacks=PageSettingsBarAreaCallbacks(
                load_areas_fn=load_bid_areas,
                used_area_uids_fn=parts.project_data_service.get_area_uids_with_takeoff,
                save_areas_fn=parts.project_write_service.save_bid_areas_result,
                save_areas_async_fn=parts.ui_event_handler.save_bid_areas_async,
                uses_async_areas_fn=parts.project_write_service.uses_sql_collaboration_mutations,
            ),
            refresh_areas_fn=refresh_bid_areas,
            parent=parts.viewer_container,
            ui_access_manager=parts.ui_access_manager,
            workspace_state_model=parts.workspace_state_model,
        )
        parts.takeoff_toolbar_items[PAGE_SETTINGS_ITEM] = add_overflow_widget(
            parts.main_toolbar,
            parts.page_settings_bar,
            overflow_factory=lambda parent: PageSettingsOverflowWidget(
                parts.page_settings_bar, parent
            ),
            text=COMPONENT_BUILDER_LABEL_PAGE_SETTINGS,
        )
        parts.takeoff_toolbar_visibility = TakeoffToolbarVisibilityController(
            parts.main_toolbar,
            parts.takeoff_toolbar_items,
            parts.page_nav_spacer_action,
        )
        parts.plan_view.set_selection_enabled(True)
        parts._undo_svc = UndoRedoService(event_bus=parts.event_bus)
        parts._undo_svc.set_dialog_parent(parts.plan_view)
        if parts.ui_access_manager:
            parts._undo_svc.set_write_guard(
                lambda: parts.ui_access_manager.is_allowed(Feature.EDIT_PLAN_ITEMS)
            )
        parts._plan_view_handler = PlanViewActionHandler(
            plan_view=parts.plan_view,
            ui_state_manager=parts.ui_state_manager,
            project_data_svc=parts.project_data_service,
            project_write_svc=parts.project_write_service,
            annotation_write_svc=parts.annotation_write_service,
            page_settings_bar=parts.page_settings_bar,
            undo_svc=parts._undo_svc,
            event_bus=parts.event_bus,
            ui_access_manager=parts.ui_access_manager,
            deferred_persistence_manager=parts.deferred_persistence_manager,
        )
        parts._plan_view_handler.connect_signals()
        parts.plan_view.set_paste_allowed_fn(
            parts._plan_view_handler.can_paste_to_current_bid
        )

    def _connect_view_navigation(self, parts: _ComponentBuildState) -> None:
        def _on_view_changed(index: int) -> None:
            parts.btn_3d.blockSignals(True)
            parts.btn_2d.blockSignals(True)
            parts.btn_3d.setChecked(index == 0)
            parts.btn_2d.setChecked(index == 1)
            parts.btn_3d.blockSignals(False)
            parts.btn_2d.blockSignals(False)
            parts.canvas.setEnabled(index == 0)
            parts.plan_view.setEnabled(index == 1)
            if index == 0:
                parts.ui_event_handler.placement.force_exit()
                parts.select_action.setChecked(True)
                parts._update_combo(parts.canvas.get_zoom_percent() / 100.0)
            else:
                parts._update_combo(parts._last_2d_zoom[0])
            parts.ui_event_handler.refresh_toolbar()

        def _on_zoom_in() -> None:
            parts._zoom_drafts.pop(parts.view_stack.currentIndex(), None)
            if parts.view_stack.currentIndex() == 0:
                pct = parts.canvas.get_zoom_percent() * VIEWER_ZOOM_FACTOR
                parts.canvas.set_zoom_percent(pct)
                parts._update_combo(parts.canvas.get_zoom_percent() / 100.0)
            else:
                parts.plan_view.zoom_in()

        parts._on_zoom_in = _on_zoom_in

        def _on_zoom_out() -> None:
            parts._zoom_drafts.pop(parts.view_stack.currentIndex(), None)
            if parts.view_stack.currentIndex() == 0:
                pct = parts.canvas.get_zoom_percent() / VIEWER_ZOOM_FACTOR
                parts.canvas.set_zoom_percent(pct)
                parts._update_combo(parts.canvas.get_zoom_percent() / 100.0)
            else:
                parts.plan_view.zoom_out()

        parts._on_zoom_out = _on_zoom_out

        def _on_3d_zoom_changed(factor: float) -> None:
            draft = parts._zoom_drafts.get(0)
            if draft is not None and (
                draft[0] != parts._zoom_context() or not isclose(draft[1], factor)
            ):
                parts._zoom_drafts.pop(0)
            if parts.view_stack.currentIndex() == 0:
                parts._update_combo(factor)

        def _on_3d_content_changed() -> None:
            if not parts.canvas.has_renderable_content:
                parts._zoom_drafts.pop(0, None)

        parts.plan_view.zoom_changed.connect(parts._on_zoom_changed)
        parts.canvas.zoom_changed.connect(_on_3d_zoom_changed)
        parts.canvas.scene_content_changed.connect(_on_3d_content_changed)
        parts.view_stack.currentChanged.connect(_on_view_changed)
        SceneNavigationControls(
            parts.canvas,
            [
                parts.pan_action,
                parts.zoom_mode_action,
                parts.fit_action,
                parts.zoom_in_action,
                parts.zoom_out_action,
            ],
            parts.zoom_combo,
            parts.viewer_container,
            parts.view_stack,
            refresh_zoom_fn=lambda: parts._update_combo(
                parts.canvas.get_zoom_percent() / 100.0
                if parts.view_stack.currentIndex() == 0
                else parts._last_2d_zoom[0]
            ),
            plan_view=parts.plan_view,
        )
        _TakeoffViewSelectorController(
            parts.view_toolbar,
            parts.view_stack,
            parts.btn_3d_action,
            parts.btn_2d_action,
        )
        parts.zoom_combo.activated.connect(parts._on_zoom_combo_activated)
        parts.zoom_combo.lineEdit().returnPressed.connect(parts._on_zoom_text_entered)
        parts.select_action.toggled.connect(
            lambda checked: (
                parts.plan_view.set_cursor_mode(CURSOR_MODE_SELECT) if checked else None
            )
        )

    def _connect_cursor_tools(self, parts: _ComponentBuildState) -> None:
        def _on_place_toggled(checked: bool) -> None:
            if not checked:
                return
            if parts.view_stack.currentIndex() != 1:
                parts.select_action.setChecked(True)
                return
            if parts.plan_view.place_condition_uid:
                return
            selected = (
                parts.conditions_sidebar.get_selected_condition_uids()
                if parts.conditions_sidebar
                else []
            )
            placement = parts.ui_event_handler.placement
            if selected:
                active_uid = parts.conditions_sidebar.get_active_condition_uid()
                if active_uid and placement.enter(active_uid, selected):
                    return
            selected_takeoff_condition_uid = (
                parts.plan_view.selected_takeoff_condition_uid()
            )
            if selected_takeoff_condition_uid and placement.enter(
                selected_takeoff_condition_uid,
                [selected_takeoff_condition_uid],
            ):
                return
            parts.select_action.setChecked(True)

        parts.place_action.toggled.connect(_on_place_toggled)
        parts.pan_action.toggled.connect(
            lambda checked: (
                parts.plan_view.set_cursor_mode(CURSOR_MODE_PAN) if checked else None,
                parts.canvas.set_cursor_mode(
                    CURSOR_MODE_PAN if checked else CURSOR_MODE_DEFAULT
                ),
            )
        )

        def _on_annotation_tool_toggled(checked: bool, annotation_type: str) -> None:
            if not checked:
                return
            if parts.plan_view.activate_annotation_placement(annotation_type):
                return
            parts.select_action.setChecked(True)

        for spec in PLAN_ANNOTATION_TOOL_SPECS:
            action = parts.plan_tool_actions[spec.action_key]
            action.toggled.connect(
                lambda checked, annotation_type=spec.annotation_type: (
                    _on_annotation_tool_toggled(checked, annotation_type)
                )
            )
        parts.zoom_mode_action.toggled.connect(
            lambda checked: (
                parts.plan_view.set_cursor_mode(CURSOR_MODE_ZOOM) if checked else None,
                parts.canvas.set_cursor_mode(
                    CURSOR_MODE_ZOOM if checked else CURSOR_MODE_DEFAULT
                ),
            )
        )

        def _on_cursor_mode_change_requested(mode: str) -> None:
            action_map = {
                CURSOR_MODE_SELECT: parts.select_action,
                CURSOR_MODE_PLACE: parts.place_action,
                CURSOR_MODE_PAN: parts.pan_action,
                CURSOR_MODE_ZOOM: parts.zoom_mode_action,
            }
            action = action_map.get(mode)
            if mode == CURSOR_MODE_ANNOTATION_PLACE:
                annotation_type = parts.plan_view.annotation_place_type
                action = next(
                    (
                        parts.plan_tool_actions[spec.action_key]
                        for spec in PLAN_ANNOTATION_TOOL_SPECS
                        if spec.annotation_type == annotation_type
                    ),
                    None,
                )
                if action is None:
                    action = next(
                        (
                            parts.plan_tool_actions[spec.action_key]
                            for spec in PLAN_ANNOTATION_TOOL_SPECS
                            if parts.plan_tool_actions[spec.action_key].isChecked()
                        ),
                        parts.plan_tool_actions[
                            PLAN_ANNOTATION_TOOL_SPECS[0].action_key
                        ],
                    )
            if action and not action.isChecked():
                action.setChecked(True)

        parts.plan_view.cursor_mode_change_requested.connect(
            _on_cursor_mode_change_requested
        )

        def _on_fit() -> None:
            parts._zoom_drafts.pop(parts.view_stack.currentIndex(), None)
            if parts.view_stack.currentIndex() == 0:
                parts.canvas.reset_view()
                parts._update_combo(parts.canvas.get_zoom_percent() / 100.0)
            else:
                parts.plan_view.reset_view()

        parts.fit_action.triggered.connect(_on_fit)
        parts.zoom_in_action.triggered.connect(parts._on_zoom_in)
        parts.zoom_out_action.triggered.connect(parts._on_zoom_out)

    def _build_ribbon_toolbars(self, parts: _ComponentBuildState) -> None:
        parts.plan_tools_toolbar = _PlanRibbonToolBar(self.window)
        parts.plan_tools_toolbar.setObjectName("planToolsToolbar")
        parts.plan_tools_toolbar.setWindowTitle(PLAN_TOOLS_TOOLBAR_LABEL)
        parts.plan_tools_toolbar.setMovable(True)
        parts.plan_tools_toolbar.setFloatable(True)
        parts.plan_tools_toolbar.setOrientation(QtCore.Qt.Orientation.Vertical)
        parts.plan_tools_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.plan_tools_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        parts.plan_tools_toolbar.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.MinimumExpanding,
        )
        parts.workspace_view_toolbar = _PlanRibbonToolBar(self.window)
        parts.workspace_view_toolbar.setObjectName("viewToolbar")
        parts.workspace_view_toolbar.setWindowTitle(VIEW_TOOLBAR_LABEL)
        parts.workspace_view_toolbar.setMovable(True)
        parts.workspace_view_toolbar.setFloatable(True)
        parts.workspace_view_toolbar.setOrientation(QtCore.Qt.Orientation.Vertical)
        parts.workspace_view_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.workspace_view_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        parts.workspace_view_toolbar.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.MinimumExpanding,
        )
        parts.overlay_tools_toolbar = _PlanRibbonToolBar(self.window)
        parts.overlay_tools_toolbar.setObjectName("overlayToolsToolbar")
        parts.overlay_tools_toolbar.setWindowTitle(OVERLAY_TOOLS_TOOLBAR_LABEL)
        parts.overlay_tools_toolbar.setMovable(True)
        parts.overlay_tools_toolbar.setFloatable(True)
        parts.overlay_tools_toolbar.setOrientation(QtCore.Qt.Orientation.Vertical)
        parts.overlay_tools_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.overlay_tools_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        parts.overlay_tools_toolbar.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.MinimumExpanding,
        )

    def _build_window_actions(self, parts: _ComponentBuildState) -> None:
        parts.ann_action = QtGui.QAction(
            ANNOTATION_VIEW_WINDOW_ACTION_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.ann_action, IconId.ANNOTATION_WINDOW)
        parts.ann_action.setCheckable(True)
        parts.ann_action.setToolTip(ANNOTATION_WINDOW_TITLE)
        parts.ann_action.toggled.connect(
            partial(
                self.window.set_annotation_window_visible,
                navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
            )
        )
        parts.view_window_action = QtGui.QAction(VIEW_LABEL, parts.viewer_container)
        IconManager.apply(parts.view_window_action, IconId.VIEW_WINDOW)
        parts.view_window_action.setCheckable(True)
        parts.view_window_action.setEnabled(False)
        parts.view_window_action.setToolTip(VIEW_WINDOW_TITLE)
        parts.view_window_action.toggled.connect(
            partial(
                self.window.set_view_window_visible,
                navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
            )
        )
        parts.mesh_window_action = QtGui.QAction(
            EXPORT_SERVICE_TITLE_3D_VIEW, parts.viewer_container
        )
        IconManager.apply(parts.mesh_window_action, IconId.VIEW_3D)
        parts.mesh_window_action.setCheckable(True)
        parts.mesh_window_action.setToolTip(DETACH_3D_VIEW_TOOLTIP)
        parts.mesh_window_action.toggled.connect(self.window.set_mesh_window_visible)
        parts.ui_event_handler.set_mesh_window_action(parts.mesh_window_action)
        parts.backout_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_BACKOUT_MODE, parts.viewer_container
        )
        IconManager.apply(parts.backout_action, IconId.BACKOUT_MODE)
        _BACKOUT_DISABLED_TOOLTIP = (
            COMPONENT_BUILDER_TOOLTIP_SELECT_A_VISIBLE_AREA_TAKEOFF_TO
        )
        parts.backout_action.setToolTip(_BACKOUT_DISABLED_TOOLTIP)
        parts.backout_action.setCheckable(True)
        parts.backout_action.setEnabled(False)
        parts.plan_tools_toolbar.addAction(parts.backout_action)
        parts.add_overlay_image_action = QtGui.QAction(
            ACTION_SELECT_OVERLAY_IMAGE_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.add_overlay_image_action, IconId.ADD_OVERLAY_IMAGE)
        parts.add_overlay_image_action.setToolTip(ACTION_SELECT_OVERLAY_IMAGE_TOOLTIP)
        parts.add_overlay_image_action.setEnabled(False)
        parts.overlay_tools_toolbar.addAction(parts.add_overlay_image_action)
        parts.remove_overlay_image_action = QtGui.QAction(
            MENU_BUILDER_ACTION_REMOVE_OVERLAY_IMAGE, parts.viewer_container
        )
        IconManager.apply(
            parts.remove_overlay_image_action, IconId.REMOVE_OVERLAY_IMAGE
        )
        parts.remove_overlay_image_action.setToolTip(
            ACTION_REMOVE_OVERLAY_IMAGE_TOOLTIP
        )
        parts.remove_overlay_image_action.setEnabled(False)
        parts.overlay_tools_toolbar.addAction(parts.remove_overlay_image_action)
        parts.move_overlay_action = QtGui.QAction(
            ACTION_MOVE_OVERLAY_IMAGE_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.move_overlay_action, IconId.MOVE_OVERLAY_IMAGE)
        parts.move_overlay_action.setToolTip(ACTION_MOVE_OVERLAY_IMAGE_TOOLTIP)
        parts.move_overlay_action.setEnabled(False)
        parts.move_overlay_action.triggered.connect(
            lambda _checked=False: parts.plan_view.show_overlay_move_handle()
        )
        parts.overlay_tools_toolbar.addAction(parts.move_overlay_action)
        parts.align_overlay_action = QtGui.QAction(
            ACTION_ALIGN_OVERLAY_IMAGE_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.align_overlay_action, IconId.ALIGN_OVERLAY_IMAGE)
        parts.align_overlay_action.setToolTip(ACTION_ALIGN_OVERLAY_IMAGE_TOOLTIP)
        parts.align_overlay_action.setEnabled(False)
        parts.align_overlay_action.triggered.connect(
            lambda _checked=False: parts.plan_view.start_overlay_alignment()
        )
        parts.overlay_tools_toolbar.addAction(parts.align_overlay_action)
        parts.reset_overlay_image_action = QtGui.QAction(
            ACTION_RESET_OVERLAY_IMAGE_LABEL, parts.viewer_container
        )
        IconManager.apply(parts.reset_overlay_image_action, IconId.RESET_OVERLAY_IMAGE)
        parts.reset_overlay_image_action.setToolTip(ACTION_RESET_OVERLAY_IMAGE_TOOLTIP)
        parts.reset_overlay_image_action.setEnabled(False)
        parts.overlay_tools_toolbar.addAction(parts.reset_overlay_image_action)

    def _build_new_button(self, parts: _ComponentBuildState) -> None:
        parts.workspace_main_toolbar = QtWidgets.QToolBar(self.window)
        parts.workspace_main_toolbar.setWindowTitle(MAIN_TOOLBAR_LABEL)
        parts.workspace_main_toolbar.setMovable(True)
        parts.workspace_main_toolbar.setFloatable(True)
        parts.workspace_main_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        parts.workspace_main_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        parts.new_project_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_PROJECT, self.window
        )
        IconManager.apply(parts.new_project_action, IconId.NEW_PROJECT)
        parts.new_project_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_PROJECT)
        parts.new_folder_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_FOLDER, self.window
        )
        IconManager.apply(parts.new_folder_action, IconId.NEW_FOLDER)
        parts.new_folder_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_FOLDER)
        parts.new_database_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_DATABASE, self.window
        )
        IconManager.apply(parts.new_database_action, IconId.NEW_DATABASE)
        parts.new_database_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_DATABASE)
        new_menu = QtWidgets.QMenu(parts.workspace_main_toolbar)
        new_menu.addAction(parts.new_project_action)
        new_menu.addSeparator()
        new_menu.addAction(parts.new_folder_action)
        new_menu.addAction(parts.new_database_action)
        parts.new_button = QtWidgets.QToolButton()
        parts.new_button.setText(COMPONENT_BUILDER_LABEL_NEW)
        IconManager.apply(parts.new_button, IconId.NEW_PROJECT)
        parts.new_button.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_PROJECT)
        parts.new_button.setMenu(new_menu)
        parts.new_button.setPopupMode(
            QtWidgets.QToolButton.ToolButtonPopupMode.MenuButtonPopup
        )
        parts.new_button.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))

        def _sync_new_button_enabled() -> None:
            parts.new_button.setEnabled(
                parts.new_project_action.isEnabled()
                or parts.new_folder_action.isEnabled()
                or parts.new_database_action.isEnabled()
            )

        parts.new_project_action.changed.connect(_sync_new_button_enabled)
        parts.new_folder_action.changed.connect(_sync_new_button_enabled)
        parts.new_database_action.changed.connect(_sync_new_button_enabled)
        parts.new_button.clicked.connect(
            lambda _checked=False: (
                parts.new_project_action.trigger()
                if parts.new_project_action.isEnabled()
                else None
            )
        )

    def _build_edit_actions(self, parts: _ComponentBuildState) -> None:
        parts.open_files_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_OPEN, self.window
        )
        IconManager.apply(parts.open_files_action, IconId.OPEN_FILES)
        ShortcutManager.apply_to_action(parts.open_files_action, ACTION_OPEN_FILES)
        parts.open_files_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_OPEN)
        parts.copy_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_COPY, self.window)
        IconManager.apply(parts.copy_action, IconId.COPY)
        ShortcutManager.apply_to_action(parts.copy_action, ACTION_COPY)
        parts.copy_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_COPY)
        parts.copy_action.setEnabled(False)
        parts.cut_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_CUT, self.window)
        IconManager.apply(parts.cut_action, IconId.CUT)
        ShortcutManager.apply_to_action(parts.cut_action, ACTION_CUT)
        parts.cut_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_CUT)
        parts.cut_action.setEnabled(False)
        parts.paste_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_PASTE, self.window)
        IconManager.apply(parts.paste_action, IconId.PASTE)
        ShortcutManager.apply_to_action(parts.paste_action, ACTION_PASTE)
        parts.paste_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_PASTE)
        parts.paste_action.setEnabled(False)
        parts.duplicate_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_DUPLICATE, self.window
        )
        IconManager.apply(parts.duplicate_action, IconId.DUPLICATE)
        ShortcutManager.apply_to_action(parts.duplicate_action, ACTION_DUPLICATE)
        parts.duplicate_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_DUPLICATE)
        parts.duplicate_action.setEnabled(False)
        parts.delete_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_DELETE, self.window
        )
        IconManager.apply(parts.delete_action, IconId.DELETE)
        ShortcutManager.apply_to_action(parts.delete_action, ACTION_DELETE)
        parts.delete_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_DELETE)
        parts.delete_action.setEnabled(False)
        parts.undo_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_UNDO, self.window)
        IconManager.apply(parts.undo_action, IconId.UNDO)
        ShortcutManager.apply_to_action(parts.undo_action, ACTION_UNDO)
        parts.undo_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_UNDO)
        parts.undo_action.setEnabled(False)
        parts.redo_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_REDO, self.window)
        IconManager.apply(parts.redo_action, IconId.REDO)
        ShortcutManager.apply_to_action(parts.redo_action, ACTION_REDO)
        parts.redo_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_REDO)
        parts.redo_action.setEnabled(False)
        parts.workspace_main_toolbar.addWidget(parts.new_button)
        parts.workspace_main_toolbar.addAction(parts.open_files_action)
        parts.workspace_main_toolbar.addAction(parts.copy_action)
        parts.workspace_main_toolbar.addAction(parts.cut_action)
        parts.workspace_main_toolbar.addAction(parts.paste_action)
        parts.workspace_main_toolbar.addAction(parts.duplicate_action)
        parts.workspace_main_toolbar.addAction(parts.delete_action)
        parts.workspace_main_toolbar.addAction(parts.undo_action)
        parts.workspace_main_toolbar.addAction(parts.redo_action)

    def _dock_toolbars(self, parts: _ComponentBuildState) -> None:
        parts.cover_sheet_button = QtWidgets.QToolButton()
        parts.cover_sheet_button.setText(COMPONENT_BUILDER_LABEL_COVER_SHEET)
        IconManager.apply(parts.cover_sheet_button, IconId.COVER_SHEET)
        parts.cover_sheet_button.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        parts.cover_sheet_button.setToolTip(COMPONENT_BUILDER_TOOLTIP_SHOW_COVER_SHEET)
        parts.cover_sheet_button.setEnabled(False)
        parts.workspace_main_toolbar.addWidget(parts.cover_sheet_button)
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.TopToolBarArea, parts.workspace_main_toolbar
        )
        parts.viewer_container_layout.addWidget(parts.view_toolbar)
        parts.viewer_container_layout.addWidget(parts.main_toolbar)
        parts.viewer_container_layout.addWidget(parts.view_stack, 1)
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.RightToolBarArea, parts.plan_tools_toolbar
        )
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.RightToolBarArea, parts.overlay_tools_toolbar
        )
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.RightToolBarArea, parts.workspace_view_toolbar
        )
        parts.plan_tools_toolbar.setVisible(False)
        parts.overlay_tools_toolbar.setVisible(False)
        parts.workspace_view_toolbar.setVisible(False)

    def _build_sidebars(self, parts: _ComponentBuildState) -> None:
        parts.conditions_sidebar = ConditionsSidebar(
            parts.takeoff_tab, uom_label_fn=parts.project_read_service.get_uom_label
        )
        parts.bid_layers_sidebar = BidLayersSidebar(parts.takeoff_tab)
        parts.left_splitter = QtWidgets.QSplitter(
            QtCore.Qt.Orientation.Vertical, parts.takeoff_tab
        )
        parts.left_splitter.addWidget(parts.conditions_sidebar)
        parts.left_splitter.addWidget(parts.bid_layers_sidebar)
        parts.left_splitter.setMinimumWidth(SIDEBAR_MIN_WIDTH)
        parts.left_splitter.setStretchFactor(0, 1)
        parts.left_splitter.setStretchFactor(1, 0)
        parts.pan_sidebar = PanSidebar(parts.takeoff_tab)
        parts.pan_sidebar.setVisible(False)
        parts.left_column_splitter = QtWidgets.QSplitter(
            QtCore.Qt.Orientation.Vertical, parts.takeoff_tab
        )
        parts.left_column_splitter.addWidget(parts.pan_sidebar)
        parts.left_column_splitter.addWidget(parts.left_splitter)
        parts.left_column_splitter.setMinimumWidth(SIDEBAR_MIN_WIDTH)
        parts.left_column_splitter.setStretchFactor(0, 0)
        parts.left_column_splitter.setStretchFactor(1, 1)
        parts.left_column_splitter.setCollapsible(0, False)
        parts.left_column_splitter.setCollapsible(1, True)
        parts.takeoff_splitter = QtWidgets.QSplitter(
            QtCore.Qt.Orientation.Horizontal, parts.takeoff_tab
        )
        parts.takeoff_splitter.addWidget(parts.left_column_splitter)
        parts.takeoff_splitter.addWidget(parts.viewer_container)
        parts.takeoff_splitter.setStretchFactor(0, 0)
        parts.takeoff_splitter.setStretchFactor(1, 1)

    def _build_sidebar_toggles(self, parts: _ComponentBuildState) -> None:
        def _sync_left_sidebar_visibility() -> None:
            left_splitter_shown = (
                not parts.conditions_sidebar.isHidden()
                or not parts.bid_layers_sidebar.isHidden()
            )
            parts.left_splitter.setVisible(left_splitter_shown)
            parts.left_column_splitter.setVisible(left_splitter_shown)

        parts.layers_toggle_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_LAYERS_SIDEBAR, parts.viewer_container
        )
        parts.layers_toggle_action.setCheckable(True)
        parts.layers_toggle_action.setChecked(not parts.bid_layers_sidebar.isHidden())
        parts.layers_toggle_action.setToolTip(
            COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_LAYERS_SIDEBAR
        )
        IconManager.apply(parts.layers_toggle_action, IconId.LAYERS_SIDEBAR)
        parts.conditions_toggle_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_CONDITIONS_SIDEBAR, parts.viewer_container
        )
        parts.conditions_toggle_action.setCheckable(True)
        parts.conditions_toggle_action.setChecked(
            not parts.conditions_sidebar.isHidden()
        )
        parts.conditions_toggle_action.setToolTip(
            COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_CONDITIONS_SIDEBAR
        )
        IconManager.apply(parts.conditions_toggle_action, IconId.CONDITIONS_SIDEBAR)
        parts.pan_toggle_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_PAN_SIDEBAR, parts.viewer_container
        )
        parts.pan_toggle_action.setCheckable(True)
        parts.pan_toggle_action.setChecked(not parts.pan_sidebar.isHidden())
        parts.pan_toggle_action.setToolTip(
            COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_PAN_SIDEBAR
        )
        IconManager.apply(parts.pan_toggle_action, IconId.PAN_SIDEBAR)
        parts.workspace_view_toolbar.addAction(parts.pan_toggle_action)
        parts.workspace_view_toolbar.widgetForAction(
            parts.pan_toggle_action
        ).setAccessibleName(COMPONENT_BUILDER_ACCESSIBLE_PAN_SIDEBAR)
        parts.workspace_view_toolbar.addAction(parts.conditions_toggle_action)
        parts.workspace_view_toolbar.addAction(parts.layers_toggle_action)
        parts.workspace_view_toolbar.addAction(parts.ann_action)
        parts.workspace_view_toolbar.addAction(parts.view_window_action)
        parts.workspace_view_toolbar.addAction(parts.mesh_window_action)
        parts.takeoff_layout.addWidget(parts.takeoff_splitter)
        _sync_left_sidebar_visibility()
        parts.tab_widget.addTab(parts.takeoff_tab, COMPONENT_BUILDER_TAB_TAKEOFF)
        parts.tab_widget.setTabVisible(TAB_INDEX_TAKEOFF, False)

    def _build_summary_tab(self, parts: _ComponentBuildState) -> None:
        parts.summary_tab = QtWidgets.QWidget()
        summary_layout = QtWidgets.QVBoxLayout(parts.summary_tab)
        summary_layout.setContentsMargins(*NO_MARGINS)
        summary_layout.setSpacing(NO_SPACING)
        parts.condition_summary_tab = ConditionSummaryTab(
            parts.summary_tab,
            uom_label_fn=parts.project_read_service.get_uom_label,
            copy_allowed_fn=lambda: bool(
                parts.ui_access_manager
                and parts.ui_access_manager.is_allowed(Feature.COPY_CONDITION)
            ),
            delete_allowed_fn=lambda: bool(
                parts.ui_access_manager
                and parts.ui_access_manager.is_allowed(Feature.DELETE_CONDITION)
            ),
        )
        summary_layout.addWidget(parts.condition_summary_tab)
        parts.tab_widget.addTab(parts.summary_tab, COMPONENT_BUILDER_TAB_SUMMARY)
        parts.tab_widget.setTabVisible(TAB_INDEX_SUMMARY, False)
        parts.central_layout.addWidget(parts.tab_widget)
        parts.status_panel = StatusPanel(parts.central_widget)

    def _sync_toolbar_layout(self, parts: _ComponentBuildState) -> None:
        def _sync_plan_toolbar_heights() -> None:
            docked_toolbars = (
                parts.plan_tools_toolbar,
                parts.overlay_tools_toolbar,
                parts.workspace_view_toolbar,
            )
            if not isValid(self.window) or any(
                not isValid(toolbar) for toolbar in docked_toolbars
            ):
                return
            if any(
                toolbar.isFloating()
                or self.window.toolBarArea(toolbar)
                != QtCore.Qt.ToolBarArea.RightToolBarArea
                for toolbar in docked_toolbars
            ):
                for toolbar in docked_toolbars:
                    toolbar.set_preferred_docked_height(0)
                return
            host = self.window.centralWidget() or self.window
            available_height = host.height()
            if available_height <= 0:
                available_height = self.window.contentsRect().height()
            if available_height <= 0:
                return
            target_height = max(1, available_height // len(docked_toolbars))
            for toolbar in docked_toolbars:
                toolbar.set_preferred_docked_height(target_height)

        def _schedule_plan_toolbar_height_sync(*_args) -> None:
            QtCore.QTimer.singleShot(0, _sync_plan_toolbar_heights)

        toolbar_layout_sync_filter = _PlanToolbarLayoutSyncFilter(
            _sync_plan_toolbar_heights, self.window
        )
        self.window.installEventFilter(toolbar_layout_sync_filter)
        parts.plan_tools_toolbar.topLevelChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        parts.overlay_tools_toolbar.topLevelChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        parts.workspace_view_toolbar.topLevelChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        parts.plan_tools_toolbar.visibilityChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        parts.overlay_tools_toolbar.visibilityChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        parts.workspace_view_toolbar.visibilityChanged.connect(
            _schedule_plan_toolbar_height_sync
        )

        def _on_area_placement_in_progress(in_progress: bool) -> None:
            parts.left_splitter.setEnabled(not in_progress)
            parts.main_toolbar.setEnabled(not in_progress)
            parts.view_toolbar.setEnabled(not in_progress)
            parts.tab_widget.tabBar().setEnabled(not in_progress)
            parts.workspace_main_toolbar.setEnabled(not in_progress)
            parts.plan_tools_toolbar.setEnabled(not in_progress)
            parts.overlay_tools_toolbar.setEnabled(not in_progress)
            parts.workspace_view_toolbar.setEnabled(not in_progress)
            self.window.menuBar().setEnabled(not in_progress)
            if in_progress:
                self.window.setCursor(QtCore.Qt.CursorShape.CrossCursor)
            else:
                self.window.unsetCursor()

        parts.plan_view.area_placement_in_progress.connect(
            _on_area_placement_in_progress
        )
        parts.workspace_main_toolbar.setObjectName("mainToolbar")
        _sync_plan_toolbar_heights()

    def create_menu(self, dependencies: MenuDependencies) -> MenuController:
        menu_controller = MenuController(
            self.window, self.window.icon_provider, dependencies
        )
        menu_bar = menu_controller.create_menu()
        self.window.setMenuBar(menu_bar)
        return menu_controller
