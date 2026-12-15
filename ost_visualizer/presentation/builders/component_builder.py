import logging
from dataclasses import dataclass
from functools import partial
from math import isclose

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
from ..components.page_settings_bar import PageSettingsBar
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
from ..controllers.menu_controller import MenuController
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
    ACTION_RESET_OVERLAY_IMAGE_LABEL,
    ACTION_RESET_OVERLAY_IMAGE_TOOLTIP,
    ACTION_RESET_VIEW_LABEL,
    ACTION_RESET_VIEW_TOOLTIP,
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


class ComponentBuilder:
    def __init__(self, window: QtWidgets.QMainWindow):
        self.window = window

    def build_components(
        self,
        event_bus,
        color_service,
        coordinate_transformer_factory,
        infrastructure_provider,
        project_read_service,
        project_write_service,
        project_data_service,
        annotation_write_service,
        register_hotlink_adapter_fn,
        ui_state_manager,
        ui_event_handler,
        deferred_persistence_manager,
        page_visualization_metadata_service,
        workspace_state_model,
        ui_access_manager=None,
    ) -> ComponentBundle:
        central_widget = QtWidgets.QWidget()
        central_layout = QtWidgets.QVBoxLayout(central_widget)
        central_layout.setContentsMargins(*INLINE_MARGINS)
        central_layout.setSpacing(NO_SPACING)
        tab_widget = QtWidgets.QTabWidget(central_widget)
        tab_widget.setDocumentMode(True)
        projects_tab = QtWidgets.QWidget()
        bids_layout = QtWidgets.QVBoxLayout(projects_tab)
        bids_layout.setContentsMargins(*NO_MARGINS)
        bids_layout.setSpacing(COMPACT_SPACING)
        project_view = ProjectView(
            parent=projects_tab,
            event_bus=event_bus,
            on_bid_selection=ui_event_handler.handle_bid_selection,
            on_bid_activated=lambda _bid_ref: tab_widget.setCurrentIndex(
                TAB_INDEX_TAKEOFF
            ),
        )
        bids_layout.addWidget(project_view)
        tab_widget.addTab(projects_tab, COMPONENT_BUILDER_TAB_PROJECTS)
        takeoff_tab = QtWidgets.QWidget()
        takeoff_layout = QtWidgets.QHBoxLayout(takeoff_tab)
        takeoff_layout.setContentsMargins(*NO_MARGINS)
        takeoff_layout.setSpacing(NO_SPACING)
        page_combo = PageComboBox()
        page_combo.page_selection_changed.connect(
            ui_event_handler.handle_page_selection
        )
        page_combo.active_page_changed.connect(
            ui_event_handler.handle_active_page_changed
        )
        viewer_container = QtWidgets.QWidget(takeoff_tab)
        viewer_container_layout = QtWidgets.QVBoxLayout(viewer_container)
        viewer_container_layout.setContentsMargins(*NO_MARGINS)
        viewer_container_layout.setSpacing(NO_SPACING)
        view_toolbar = QtWidgets.QToolBar(viewer_container)
        view_toolbar.setMovable(False)
        view_toolbar.setFloatable(False)
        view_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        btn_3d = QtWidgets.QToolButton()
        btn_3d.setText(EXPORT_SERVICE_TITLE_3D_VIEW)
        btn_3d.setCheckable(True)
        btn_3d.setChecked(True)
        btn_3d.setToolTip(VIEWER_3D_TOOLTIP)
        btn_2d = QtWidgets.QToolButton()
        btn_2d.setText(VIEWER_2D_LABEL)
        btn_2d.setCheckable(True)
        btn_2d.setToolTip(VIEWER_2D_TOOLTIP)
        view_group = QtWidgets.QButtonGroup(takeoff_tab)
        view_group.addButton(btn_3d, 0)
        view_group.addButton(btn_2d, 1)
        btn_3d_action = view_toolbar.addWidget(btn_3d)
        btn_2d_action = view_toolbar.addWidget(btn_2d)
        view_stack = QtWidgets.QStackedWidget(viewer_container)
        viewer_frame_3d = QtWidgets.QFrame()
        viewer_frame_3d.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        viewer_layout_3d = QtWidgets.QVBoxLayout(viewer_frame_3d)
        viewer_layout_3d.setContentsMargins(*NO_MARGINS)
        viewer_layout_3d.setSpacing(NO_SPACING)
        canvas = OpenGLViewer(viewer_frame_3d, color_service)
        canvas.setContentsMargins(*NO_MARGINS)
        section_cut_controls = SectionCutControls(canvas, viewer_frame_3d)
        viewer_layout_3d.addWidget(section_cut_controls)
        viewer_layout_3d.addWidget(canvas, 1)
        viewer_frame_2d = QtWidgets.QFrame()
        viewer_frame_2d.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        viewer_layout_2d = QtWidgets.QVBoxLayout(viewer_frame_2d)
        viewer_layout_2d.setContentsMargins(*NO_MARGINS)
        viewer_layout_2d.setSpacing(NO_SPACING)
        coord_system = coordinate_transformer_factory.create()
        renderers = infrastructure_provider.create_plan_view_renderers(
            coord_system, color_service
        )
        page_plane_provider = NativePageImagePlaneProvider(
            project_data_service,
            ui_state_manager,
            renderers.page_cache,
            page_visualization_metadata_service,
        )
        ui_event_handler.set_plan_texture_provider(page_plane_provider.build_for_scene)
        plan_view = TakeoffPlanView(
            color_service,
            renderers.rendering_service,
            renderers.load_coordinator,
            renderers.takeoff_renderer,
            renderers.annotation_renderer,
            renderers.linear_geometry,
            renderers.prefetch_coordinator,
            viewer_frame_2d,
        )
        if ui_access_manager:

            def _main_plan_access():
                return ui_access_manager.get_plan_surface_access(
                    ui_access_manager.current_plan_surface_context()
                )

            plan_view.set_text_annotation_inline_edit_allowed_fn(
                lambda: _main_plan_access().can_edit_annotation_text
            )

            def _annotation_placement_allowed() -> bool:
                access = _main_plan_access()
                if plan_view.annotation_place_type:
                    return access.can_continue_annotation_placement
                return access.can_place_annotations

            plan_view.set_annotation_placement_allowed_fn(_annotation_placement_allowed)
        plan_view.setContentsMargins(*NO_MARGINS)
        viewer_layout_2d.addWidget(plan_view)
        hotlink_adapter = HotlinkEventAdapter(event_bus)
        hotlink_adapter.set_plan_view(plan_view)
        register_hotlink_adapter_fn(hotlink_adapter)
        view_stack.addWidget(viewer_frame_3d)
        view_stack.addWidget(viewer_frame_2d)
        plan_view.setEnabled(False)
        btn_3d.clicked.connect(lambda: view_stack.setCurrentIndex(0))
        btn_2d.clicked.connect(lambda: view_stack.setCurrentIndex(1))
        main_toolbar = QtWidgets.QToolBar(viewer_container)
        main_toolbar.setMovable(False)
        main_toolbar.setFloatable(False)
        main_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        section_cut_controls.set_height_reference(main_toolbar)
        main_toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
        takeoff_toolbar_items = {}

        def _create_action_button(
            parent: QtWidgets.QWidget, action: QtGui.QAction
        ) -> QtWidgets.QToolButton:
            button = QtWidgets.QToolButton(parent)
            button.setDefaultAction(action)
            button.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
            if isinstance(parent, QtWidgets.QToolBar):
                button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            return button

        previous_page_action = QtGui.QAction(
            ACTION_PREVIOUS_PAGE_LABEL, viewer_container
        )
        IconManager.apply(previous_page_action, IconId.PREVIOUS_PAGE)
        previous_page_action.setToolTip(ACTION_PREVIOUS_PAGE_TOOLTIP)
        previous_page_action.triggered.connect(page_combo.go_prev)
        btn_prev_page = QtWidgets.QToolButton()
        btn_prev_page.setDefaultAction(previous_page_action)
        btn_prev_page.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        takeoff_toolbar_items[ACTION_PREVIOUS_PAGE] = add_overflow_widget(
            main_toolbar,
            btn_prev_page,
            overflow_factory=lambda parent: _create_action_button(
                parent, previous_page_action
            ),
            text=previous_page_action.text(),
            visibility_action=previous_page_action,
        )
        takeoff_toolbar_items[PAGE_SELECTOR_ITEM] = main_toolbar.addWidget(page_combo)
        next_page_action = QtGui.QAction(ACTION_NEXT_PAGE_LABEL, viewer_container)
        IconManager.apply(next_page_action, IconId.NEXT_PAGE)
        next_page_action.setToolTip(ACTION_NEXT_PAGE_TOOLTIP)
        next_page_action.triggered.connect(self.window.go_next_takeoff_page)
        btn_next_page = QtWidgets.QToolButton()
        btn_next_page.setDefaultAction(next_page_action)
        btn_next_page.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        takeoff_toolbar_items[ACTION_NEXT_PAGE] = add_overflow_widget(
            main_toolbar,
            btn_next_page,
            overflow_factory=lambda parent: _create_action_button(
                parent, next_page_action
            ),
            text=next_page_action.text(),
            visibility_action=next_page_action,
        )

        def _update_page_nav_actions(_uid=None) -> None:
            order = page_combo.get_page_order()
            active_uid = page_combo.get_active_page_uid()
            active_index = order.index(active_uid) if active_uid in order else -1
            can_go_prev = active_index > 0
            can_go_next = active_index >= 0 and (
                active_index < len(order) - 1
                or (
                    active_index == len(order) - 1
                    and self.window.can_add_page_from_takeoff_tab()
                )
            )
            previous_page_action.setEnabled(can_go_prev)
            next_page_action.setEnabled(can_go_next)

        _update_page_nav_actions()
        page_combo.active_page_changed.connect(_update_page_nav_actions)
        page_combo.navigation_state_changed.connect(_update_page_nav_actions)
        page_nav_spacer = QtWidgets.QWidget()
        page_nav_spacer.setFixedWidth(6)
        page_nav_spacer_action = main_toolbar.addWidget(page_nav_spacer)
        plan_tool_group = QtGui.QActionGroup(viewer_container)
        plan_tool_group.setExclusive(True)
        plan_tool_actions = {}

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
            action = QtGui.QAction(spec.label, viewer_container)
            IconManager.apply(action, spec.icon_id)
            action.setCheckable(True)
            action.setToolTip(spec.tooltip)
            if spec.action_key == "select_tool":
                action.setChecked(True)
            plan_tool_group.addAction(action)
            plan_tool_actions[spec.action_key] = action
            if spec.annotation_type is not None:
                split_button = _create_annotation_split_button(
                    viewer_container,
                    action,
                    spec.annotation_type,
                )
                takeoff_toolbar_items[spec.action_key] = add_overflow_widget(
                    main_toolbar,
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
                takeoff_toolbar_items[spec.action_key] = add_overflow_widget(
                    main_toolbar,
                    _create_action_button(main_toolbar, action),
                    overflow_factory=lambda parent, command=action: (
                        _create_action_button(parent, command)
                    ),
                    text=action.text(),
                    visibility_action=action,
                )
        apply_annotation_tool_icon_color(plan_tool_actions)
        select_action = plan_tool_actions["select_tool"]
        place_action = plan_tool_actions["place_tool"]
        pan_action = plan_tool_actions["pan_tool"]
        zoom_mode_action = plan_tool_actions["zoom_tool"]
        _zoom_cursor = make_zoom_cursor()
        plan_view.set_zoom_cursor(_zoom_cursor)
        canvas.set_zoom_cursor(_zoom_cursor)
        plan_view.set_rotate_cursor(make_rotate_cursor())
        plan_view.set_move_overlay_cursor(make_move_overlay_cursor())
        fit_action = QtGui.QAction(ACTION_RESET_VIEW_LABEL, viewer_container)
        IconManager.apply(fit_action, IconId.RESET_VIEW)
        fit_action.setToolTip(ACTION_RESET_VIEW_TOOLTIP)
        zoom_in_action = QtGui.QAction(ACTION_ZOOM_IN_LABEL, viewer_container)
        IconManager.apply(zoom_in_action, IconId.ZOOM_IN)
        zoom_in_action.setToolTip(ACTION_ZOOM_IN_TOOLTIP)
        zoom_out_action = QtGui.QAction(ACTION_ZOOM_OUT_LABEL, viewer_container)
        IconManager.apply(zoom_out_action, IconId.ZOOM_OUT)
        zoom_out_action.setToolTip(ACTION_ZOOM_OUT_TOOLTIP)
        for key, command in (
            (ACTION_RESET_VIEW, fit_action),
            (ACTION_ZOOM_IN, zoom_in_action),
            (ACTION_ZOOM_OUT, zoom_out_action),
        ):
            takeoff_toolbar_items[key] = add_overflow_widget(
                main_toolbar,
                _create_action_button(main_toolbar, command),
                overflow_factory=lambda parent, action=command: _create_action_button(
                    parent, action
                ),
                text=command.text(),
                visibility_action=command,
            )
        zoom_combo = PopupTrackingComboBox(
            popup_hidden_delay_ms=VIEWER_ZOOM_POPUP_HIDDEN_DELAY_MS
        )
        zoom_combo.setEditable(True)
        zoom_combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        zoom_combo.setFixedWidth(VIEWER_ZOOM_COMBO_WIDTH)
        for _lvl in VIEWER_ZOOM_LEVELS:
            zoom_combo.addItem(f"{_lvl}%", _lvl)
        zoom_combo.setCurrentIndex(-1)
        zoom_combo.setEditText("100%")
        _last_2d_zoom = [1.0]
        _zoom_drafts = {}
        _popup_open = [False]
        zoom_combo.popup_shown.connect(lambda: _popup_open.__setitem__(0, True))
        zoom_combo.popup_hidden.connect(lambda: _popup_open.__setitem__(0, False))

        def _zoom_context():
            return (
                ui_state_manager.get_selected_bid_ref(),
                plan_view.current_page_uid,
            )

        def _update_combo(factor: float) -> None:
            index = view_stack.currentIndex()
            draft = _zoom_drafts.get(index)
            if draft is not None:
                context, draft_factor, text = draft
                if context == _zoom_context() and isclose(draft_factor, factor):
                    with QtCore.QSignalBlocker(zoom_combo):
                        zoom_combo.setCurrentIndex(-1)
                        zoom_combo.setEditText(text)
                    return
                _zoom_drafts.pop(index)
            update_zoom_combo(zoom_combo, factor)

        def _remember_zoom_draft(text: str) -> None:
            index = view_stack.currentIndex()
            factor = (
                canvas.get_zoom_percent() / 100.0 if index == 0 else _last_2d_zoom[0]
            )
            _zoom_drafts[index] = (_zoom_context(), factor, text)

        zoom_combo.lineEdit().textEdited.connect(_remember_zoom_draft)

        def _discard_replaced_zoom_contexts() -> None:
            context = _zoom_context()
            for index, draft in list(_zoom_drafts.items()):
                if draft[0] != context:
                    _zoom_drafts.pop(index)

        plan_view.page_geometry_ready.connect(_discard_replaced_zoom_contexts)

        def _on_zoom_changed(factor: float) -> None:
            if plan_view.current_page_uid is None:
                return
            draft = _zoom_drafts.get(1)
            if draft is not None and (
                draft[0] != _zoom_context() or not isclose(draft[1], factor)
            ):
                _zoom_drafts.pop(1)
            _last_2d_zoom[0] = factor
            if view_stack.currentIndex() == 1:
                _update_combo(factor)

        def _apply_zoom_combo_index(index: int) -> None:
            if index < 0:
                return
            percent = zoom_combo.itemData(index)
            if percent is None:
                return
            _zoom_drafts.pop(view_stack.currentIndex(), None)
            percent = float(percent)
            if view_stack.currentIndex() == 0:
                canvas.set_zoom_percent(percent)
                _update_combo(canvas.get_zoom_percent() / 100.0)
            else:
                plan_view.set_zoom_percent(percent)

        def _on_zoom_combo_activated(index: int) -> None:
            if _popup_open[0]:
                _apply_zoom_combo_index(index)

        def _apply_zoom_text(text: str) -> None:
            _zoom_drafts.pop(view_stack.currentIndex(), None)
            percent = parse_zoom_percent(text)
            if percent is None:
                factor = (
                    canvas.get_zoom_percent() / 100.0
                    if view_stack.currentIndex() == 0
                    else _last_2d_zoom[0]
                )
                _update_combo(factor)
                return
            if view_stack.currentIndex() == 0:
                canvas.set_zoom_percent(percent)
                _update_combo(canvas.get_zoom_percent() / 100.0)
            else:
                plan_view.set_zoom_percent(percent)

        def _on_zoom_text_entered() -> None:
            _apply_zoom_text(zoom_combo.currentText())

        def _on_overflow_zoom_activated(index: int) -> None:
            zoom_combo.setCurrentIndex(index)
            _apply_zoom_combo_index(index)

        def _on_overflow_zoom_text_submitted(text: str) -> None:
            zoom_combo.setEditText(text)
            _apply_zoom_text(text)

        def _create_zoom_overflow_widget(
            parent: QtWidgets.QWidget,
        ) -> SyncedComboOverflowWidget:
            return SyncedComboOverflowWidget(
                zoom_combo,
                COMPONENT_BUILDER_LABEL_ZOOM,
                _on_overflow_zoom_activated,
                parent,
                on_text_submitted=_on_overflow_zoom_text_submitted,
            )

        takeoff_toolbar_items[ZOOM_SELECTOR_ITEM] = add_overflow_widget(
            main_toolbar,
            zoom_combo,
            overflow_factory=_create_zoom_overflow_widget,
            text=COMPONENT_BUILDER_LABEL_ZOOM,
        )

        def load_bid_areas(file_path, bid_uid):
            if project_write_service.uses_sql_collaboration_mutations(file_path):
                return project_data_service.get_bid_area_snapshot()
            return project_read_service.get_bid_areas(file_path, bid_uid)

        def refresh_bid_areas(file_path, bid_uid, deleted_uids):
            try:
                areas = project_read_service.get_area_family(file_path, bid_uid)
            except Exception:
                logger.warning("Area-family refresh failed after save", exc_info=True)
                return None
            if not project_data_service.replace_bid_areas_after_local_save(
                BidRef(file_path, str(bid_uid)), areas, deleted_uids
            ):
                return None
            return areas

        page_settings_bar = PageSettingsBar(
            get_page_fn=project_data_service.get_page,
            icon_provider=self.window.icon_provider,
            event_bus=event_bus,
            load_areas_fn=load_bid_areas,
            used_area_uids_fn=project_data_service.get_area_uids_with_takeoff,
            save_areas_fn=project_write_service.save_bid_areas_result,
            save_areas_async_fn=ui_event_handler.save_bid_areas_async,
            uses_async_areas_fn=(
                project_write_service.uses_sql_collaboration_mutations
            ),
            refresh_areas_fn=refresh_bid_areas,
            parent=viewer_container,
            ui_access_manager=ui_access_manager,
            workspace_state_model=workspace_state_model,
        )
        takeoff_toolbar_items[PAGE_SETTINGS_ITEM] = add_overflow_widget(
            main_toolbar,
            page_settings_bar,
            overflow_factory=lambda parent: PageSettingsOverflowWidget(
                page_settings_bar, parent
            ),
            text=COMPONENT_BUILDER_LABEL_PAGE_SETTINGS,
        )
        takeoff_toolbar_visibility = TakeoffToolbarVisibilityController(
            main_toolbar, takeoff_toolbar_items, page_nav_spacer_action
        )
        plan_view.set_selection_enabled(True)
        _undo_svc = UndoRedoService(event_bus=event_bus)
        _undo_svc.set_dialog_parent(plan_view)
        if ui_access_manager:
            _undo_svc.set_write_guard(
                lambda: ui_access_manager.is_allowed(Feature.EDIT_PLAN_ITEMS)
            )
        _plan_view_handler = PlanViewActionHandler(
            plan_view=plan_view,
            ui_state_manager=ui_state_manager,
            project_data_svc=project_data_service,
            project_write_svc=project_write_service,
            annotation_write_svc=annotation_write_service,
            page_settings_bar=page_settings_bar,
            undo_svc=_undo_svc,
            event_bus=event_bus,
            ui_access_manager=ui_access_manager,
            deferred_persistence_manager=deferred_persistence_manager,
        )
        _plan_view_handler.connect_signals()
        plan_view.set_paste_allowed_fn(_plan_view_handler.can_paste_to_current_bid)

        def _on_view_changed(index: int) -> None:
            btn_3d.blockSignals(True)
            btn_2d.blockSignals(True)
            btn_3d.setChecked(index == 0)
            btn_2d.setChecked(index == 1)
            btn_3d.blockSignals(False)
            btn_2d.blockSignals(False)
            canvas.setEnabled(index == 0)
            plan_view.setEnabled(index == 1)
            if index == 0:
                ui_event_handler.placement.force_exit()
                select_action.setChecked(True)
                _update_combo(canvas.get_zoom_percent() / 100.0)
            else:
                _update_combo(_last_2d_zoom[0])
            ui_event_handler.refresh_toolbar()

        def _on_zoom_in() -> None:
            _zoom_drafts.pop(view_stack.currentIndex(), None)
            if view_stack.currentIndex() == 0:
                pct = canvas.get_zoom_percent() * VIEWER_ZOOM_FACTOR
                canvas.set_zoom_percent(pct)
                _update_combo(canvas.get_zoom_percent() / 100.0)
            else:
                plan_view.zoom_in()

        def _on_zoom_out() -> None:
            _zoom_drafts.pop(view_stack.currentIndex(), None)
            if view_stack.currentIndex() == 0:
                pct = canvas.get_zoom_percent() / VIEWER_ZOOM_FACTOR
                canvas.set_zoom_percent(pct)
                _update_combo(canvas.get_zoom_percent() / 100.0)
            else:
                plan_view.zoom_out()

        def _on_3d_zoom_changed(factor: float) -> None:
            draft = _zoom_drafts.get(0)
            if draft is not None and (
                draft[0] != _zoom_context() or not isclose(draft[1], factor)
            ):
                _zoom_drafts.pop(0)
            if view_stack.currentIndex() == 0:
                _update_combo(factor)

        def _on_3d_content_changed() -> None:
            if not canvas.has_renderable_content:
                _zoom_drafts.pop(0, None)

        plan_view.zoom_changed.connect(_on_zoom_changed)
        canvas.zoom_changed.connect(_on_3d_zoom_changed)
        canvas.scene_content_changed.connect(_on_3d_content_changed)
        view_stack.currentChanged.connect(_on_view_changed)
        SceneNavigationControls(
            canvas,
            [pan_action, zoom_mode_action, fit_action, zoom_in_action, zoom_out_action],
            zoom_combo,
            viewer_container,
            view_stack,
            refresh_zoom_fn=lambda: _update_combo(
                canvas.get_zoom_percent() / 100.0
                if view_stack.currentIndex() == 0
                else _last_2d_zoom[0]
            ),
            plan_view=plan_view,
        )
        _TakeoffViewSelectorController(
            view_toolbar,
            view_stack,
            btn_3d_action,
            btn_2d_action,
        )
        zoom_combo.activated.connect(_on_zoom_combo_activated)
        zoom_combo.lineEdit().returnPressed.connect(_on_zoom_text_entered)
        select_action.toggled.connect(
            lambda checked: (
                plan_view.set_cursor_mode(CURSOR_MODE_SELECT) if checked else None
            )
        )

        def _on_place_toggled(checked: bool) -> None:
            if not checked:
                return
            if view_stack.currentIndex() != 1:
                select_action.setChecked(True)
                return
            if plan_view.place_condition_uid:
                return
            selected = (
                conditions_sidebar.get_selected_condition_uids()
                if conditions_sidebar
                else []
            )
            placement = ui_event_handler.placement
            if selected:
                active_uid = conditions_sidebar.get_active_condition_uid()
                if active_uid and placement.enter(active_uid, selected):
                    return
            selected_takeoff_condition_uid = plan_view.selected_takeoff_condition_uid()
            if selected_takeoff_condition_uid and placement.enter(
                selected_takeoff_condition_uid,
                [selected_takeoff_condition_uid],
            ):
                return
            select_action.setChecked(True)

        place_action.toggled.connect(_on_place_toggled)
        pan_action.toggled.connect(
            lambda checked: (
                plan_view.set_cursor_mode(CURSOR_MODE_PAN) if checked else None,
                canvas.set_cursor_mode(
                    CURSOR_MODE_PAN if checked else CURSOR_MODE_DEFAULT
                ),
            )
        )

        def _on_annotation_tool_toggled(checked: bool, annotation_type: str) -> None:
            if not checked:
                return
            if plan_view.activate_annotation_placement(annotation_type):
                return
            select_action.setChecked(True)

        for spec in PLAN_ANNOTATION_TOOL_SPECS:
            action = plan_tool_actions[spec.action_key]
            action.toggled.connect(
                lambda checked, annotation_type=spec.annotation_type: (
                    _on_annotation_tool_toggled(checked, annotation_type)
                )
            )
        zoom_mode_action.toggled.connect(
            lambda checked: (
                plan_view.set_cursor_mode(CURSOR_MODE_ZOOM) if checked else None,
                canvas.set_cursor_mode(
                    CURSOR_MODE_ZOOM if checked else CURSOR_MODE_DEFAULT
                ),
            )
        )

        def _on_cursor_mode_change_requested(mode: str) -> None:
            action_map = {
                CURSOR_MODE_SELECT: select_action,
                CURSOR_MODE_PLACE: place_action,
                CURSOR_MODE_PAN: pan_action,
                CURSOR_MODE_ZOOM: zoom_mode_action,
            }
            action = action_map.get(mode)
            if mode == CURSOR_MODE_ANNOTATION_PLACE:
                annotation_type = plan_view.annotation_place_type
                action = next(
                    (
                        plan_tool_actions[spec.action_key]
                        for spec in PLAN_ANNOTATION_TOOL_SPECS
                        if spec.annotation_type == annotation_type
                    ),
                    None,
                )
                if action is None:
                    action = next(
                        (
                            plan_tool_actions[spec.action_key]
                            for spec in PLAN_ANNOTATION_TOOL_SPECS
                            if plan_tool_actions[spec.action_key].isChecked()
                        ),
                        plan_tool_actions[PLAN_ANNOTATION_TOOL_SPECS[0].action_key],
                    )
            if action and not action.isChecked():
                action.setChecked(True)

        plan_view.cursor_mode_change_requested.connect(_on_cursor_mode_change_requested)

        def _on_fit() -> None:
            _zoom_drafts.pop(view_stack.currentIndex(), None)
            if view_stack.currentIndex() == 0:
                canvas.reset_view()
                _update_combo(canvas.get_zoom_percent() / 100.0)
            else:
                plan_view.reset_view()

        fit_action.triggered.connect(_on_fit)
        zoom_in_action.triggered.connect(_on_zoom_in)
        zoom_out_action.triggered.connect(_on_zoom_out)
        plan_tools_toolbar = _PlanRibbonToolBar(self.window)
        plan_tools_toolbar.setObjectName("planToolsToolbar")
        plan_tools_toolbar.setWindowTitle(PLAN_TOOLS_TOOLBAR_LABEL)
        plan_tools_toolbar.setMovable(True)
        plan_tools_toolbar.setFloatable(True)
        plan_tools_toolbar.setOrientation(QtCore.Qt.Orientation.Vertical)
        plan_tools_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        plan_tools_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        plan_tools_toolbar.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.MinimumExpanding,
        )
        workspace_view_toolbar = _PlanRibbonToolBar(self.window)
        workspace_view_toolbar.setObjectName("viewToolbar")
        workspace_view_toolbar.setWindowTitle(VIEW_TOOLBAR_LABEL)
        workspace_view_toolbar.setMovable(True)
        workspace_view_toolbar.setFloatable(True)
        workspace_view_toolbar.setOrientation(QtCore.Qt.Orientation.Vertical)
        workspace_view_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        workspace_view_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        workspace_view_toolbar.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.MinimumExpanding,
        )
        overlay_tools_toolbar = _PlanRibbonToolBar(self.window)
        overlay_tools_toolbar.setObjectName("overlayToolsToolbar")
        overlay_tools_toolbar.setWindowTitle(OVERLAY_TOOLS_TOOLBAR_LABEL)
        overlay_tools_toolbar.setMovable(True)
        overlay_tools_toolbar.setFloatable(True)
        overlay_tools_toolbar.setOrientation(QtCore.Qt.Orientation.Vertical)
        overlay_tools_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        overlay_tools_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        overlay_tools_toolbar.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.MinimumExpanding,
        )
        ann_action = QtGui.QAction(
            ANNOTATION_VIEW_WINDOW_ACTION_LABEL, viewer_container
        )
        IconManager.apply(ann_action, IconId.ANNOTATION_WINDOW)
        ann_action.setCheckable(True)
        ann_action.setToolTip(ANNOTATION_WINDOW_TITLE)
        ann_action.toggled.connect(
            partial(
                self.window.set_annotation_window_visible,
                navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
            )
        )
        view_window_action = QtGui.QAction(VIEW_LABEL, viewer_container)
        IconManager.apply(view_window_action, IconId.VIEW_WINDOW)
        view_window_action.setCheckable(True)
        view_window_action.setEnabled(False)
        view_window_action.setToolTip(VIEW_WINDOW_TITLE)
        view_window_action.toggled.connect(
            partial(
                self.window.set_view_window_visible,
                navigation_source=DetachedViewNavigationSource.WINDOW_TOGGLE,
            )
        )
        mesh_window_action = QtGui.QAction(
            EXPORT_SERVICE_TITLE_3D_VIEW, viewer_container
        )
        IconManager.apply(mesh_window_action, IconId.VIEW_3D)
        mesh_window_action.setCheckable(True)
        mesh_window_action.setToolTip(DETACH_3D_VIEW_TOOLTIP)
        mesh_window_action.toggled.connect(self.window.set_mesh_window_visible)
        ui_event_handler.set_mesh_window_action(mesh_window_action)
        backout_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_BACKOUT_MODE, viewer_container
        )
        IconManager.apply(backout_action, IconId.BACKOUT_MODE)
        _BACKOUT_DISABLED_TOOLTIP = (
            COMPONENT_BUILDER_TOOLTIP_SELECT_A_VISIBLE_AREA_TAKEOFF_TO
        )
        backout_action.setToolTip(_BACKOUT_DISABLED_TOOLTIP)
        backout_action.setCheckable(True)
        backout_action.setEnabled(False)
        plan_tools_toolbar.addAction(backout_action)
        move_overlay_action = QtGui.QAction(
            ACTION_MOVE_OVERLAY_IMAGE_LABEL, viewer_container
        )
        IconManager.apply(move_overlay_action, IconId.MOVE_OVERLAY_IMAGE)
        move_overlay_action.setToolTip(ACTION_MOVE_OVERLAY_IMAGE_TOOLTIP)
        move_overlay_action.setEnabled(False)
        move_overlay_action.triggered.connect(
            lambda _checked=False: plan_view.show_overlay_move_handle()
        )
        overlay_tools_toolbar.addAction(move_overlay_action)
        align_overlay_action = QtGui.QAction(
            ACTION_ALIGN_OVERLAY_IMAGE_LABEL, viewer_container
        )
        IconManager.apply(align_overlay_action, IconId.ALIGN_OVERLAY_IMAGE)
        align_overlay_action.setToolTip(ACTION_ALIGN_OVERLAY_IMAGE_TOOLTIP)
        align_overlay_action.setEnabled(False)
        align_overlay_action.triggered.connect(
            lambda _checked=False: plan_view.start_overlay_alignment()
        )
        overlay_tools_toolbar.addAction(align_overlay_action)
        reset_overlay_image_action = QtGui.QAction(
            ACTION_RESET_OVERLAY_IMAGE_LABEL, viewer_container
        )
        IconManager.apply(reset_overlay_image_action, IconId.RESET_OVERLAY_IMAGE)
        reset_overlay_image_action.setToolTip(ACTION_RESET_OVERLAY_IMAGE_TOOLTIP)
        reset_overlay_image_action.setEnabled(False)
        overlay_tools_toolbar.addAction(reset_overlay_image_action)
        workspace_main_toolbar = QtWidgets.QToolBar(self.window)
        workspace_main_toolbar.setWindowTitle(MAIN_TOOLBAR_LABEL)
        workspace_main_toolbar.setMovable(True)
        workspace_main_toolbar.setFloatable(True)
        workspace_main_toolbar.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        workspace_main_toolbar.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        new_project_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_PROJECT, self.window
        )
        IconManager.apply(new_project_action, IconId.NEW_PROJECT)
        new_project_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_PROJECT)
        new_folder_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_FOLDER, self.window)
        IconManager.apply(new_folder_action, IconId.NEW_FOLDER)
        new_folder_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_FOLDER)
        new_database_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_DATABASE, self.window
        )
        IconManager.apply(new_database_action, IconId.NEW_DATABASE)
        new_database_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_DATABASE)
        new_menu = QtWidgets.QMenu(workspace_main_toolbar)
        new_menu.addAction(new_project_action)
        new_menu.addSeparator()
        new_menu.addAction(new_folder_action)
        new_menu.addAction(new_database_action)
        new_button = QtWidgets.QToolButton()
        new_button.setText(COMPONENT_BUILDER_LABEL_NEW)
        IconManager.apply(new_button, IconId.NEW_PROJECT)
        new_button.setToolTip(COMPONENT_BUILDER_TOOLTIP_NEW_PROJECT)
        new_button.setMenu(new_menu)
        new_button.setPopupMode(
            QtWidgets.QToolButton.ToolButtonPopupMode.MenuButtonPopup
        )
        new_button.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))

        def _sync_new_button_enabled() -> None:
            new_button.setEnabled(
                new_project_action.isEnabled()
                or new_folder_action.isEnabled()
                or new_database_action.isEnabled()
            )

        new_project_action.changed.connect(_sync_new_button_enabled)
        new_folder_action.changed.connect(_sync_new_button_enabled)
        new_database_action.changed.connect(_sync_new_button_enabled)
        new_button.clicked.connect(
            lambda _checked=False: (
                new_project_action.trigger() if new_project_action.isEnabled() else None
            )
        )
        open_files_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_OPEN, self.window)
        IconManager.apply(open_files_action, IconId.OPEN_FILES)
        ShortcutManager.apply_to_action(open_files_action, ACTION_OPEN_FILES)
        open_files_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_OPEN)
        copy_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_COPY, self.window)
        IconManager.apply(copy_action, IconId.COPY)
        ShortcutManager.apply_to_action(copy_action, ACTION_COPY)
        copy_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_COPY)
        copy_action.setEnabled(False)
        cut_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_CUT, self.window)
        IconManager.apply(cut_action, IconId.CUT)
        ShortcutManager.apply_to_action(cut_action, ACTION_CUT)
        cut_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_CUT)
        cut_action.setEnabled(False)
        paste_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_PASTE, self.window)
        IconManager.apply(paste_action, IconId.PASTE)
        ShortcutManager.apply_to_action(paste_action, ACTION_PASTE)
        paste_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_PASTE)
        paste_action.setEnabled(False)
        duplicate_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_DUPLICATE, self.window
        )
        IconManager.apply(duplicate_action, IconId.DUPLICATE)
        ShortcutManager.apply_to_action(duplicate_action, ACTION_DUPLICATE)
        duplicate_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_DUPLICATE)
        duplicate_action.setEnabled(False)
        delete_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_DELETE, self.window)
        IconManager.apply(delete_action, IconId.DELETE)
        ShortcutManager.apply_to_action(delete_action, ACTION_DELETE)
        delete_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_DELETE)
        delete_action.setEnabled(False)
        undo_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_UNDO, self.window)
        IconManager.apply(undo_action, IconId.UNDO)
        ShortcutManager.apply_to_action(undo_action, ACTION_UNDO)
        undo_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_UNDO)
        undo_action.setEnabled(False)
        redo_action = QtGui.QAction(COMPONENT_BUILDER_ACTION_REDO, self.window)
        IconManager.apply(redo_action, IconId.REDO)
        ShortcutManager.apply_to_action(redo_action, ACTION_REDO)
        redo_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_REDO)
        redo_action.setEnabled(False)
        workspace_main_toolbar.addWidget(new_button)
        workspace_main_toolbar.addAction(open_files_action)
        workspace_main_toolbar.addAction(copy_action)
        workspace_main_toolbar.addAction(cut_action)
        workspace_main_toolbar.addAction(paste_action)
        workspace_main_toolbar.addAction(duplicate_action)
        workspace_main_toolbar.addAction(delete_action)
        workspace_main_toolbar.addAction(undo_action)
        workspace_main_toolbar.addAction(redo_action)
        cover_sheet_button = QtWidgets.QToolButton()
        cover_sheet_button.setText(COMPONENT_BUILDER_LABEL_COVER_SHEET)
        IconManager.apply(cover_sheet_button, IconId.COVER_SHEET)
        cover_sheet_button.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        cover_sheet_button.setToolTip(COMPONENT_BUILDER_TOOLTIP_SHOW_COVER_SHEET)
        cover_sheet_button.setEnabled(False)
        workspace_main_toolbar.addWidget(cover_sheet_button)
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.TopToolBarArea, workspace_main_toolbar
        )
        viewer_container_layout.addWidget(view_toolbar)
        viewer_container_layout.addWidget(main_toolbar)
        viewer_container_layout.addWidget(view_stack, 1)
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.RightToolBarArea, plan_tools_toolbar
        )
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.RightToolBarArea, overlay_tools_toolbar
        )
        self.window.addToolBar(
            QtCore.Qt.ToolBarArea.RightToolBarArea, workspace_view_toolbar
        )
        plan_tools_toolbar.setVisible(False)
        overlay_tools_toolbar.setVisible(False)
        workspace_view_toolbar.setVisible(False)
        conditions_sidebar = ConditionsSidebar(
            takeoff_tab, uom_label_fn=project_read_service.get_uom_label
        )
        bid_layers_sidebar = BidLayersSidebar(takeoff_tab)
        left_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical, takeoff_tab)
        left_splitter.addWidget(conditions_sidebar)
        left_splitter.addWidget(bid_layers_sidebar)
        left_splitter.setMinimumWidth(SIDEBAR_MIN_WIDTH)
        left_splitter.setStretchFactor(0, 1)
        left_splitter.setStretchFactor(1, 0)
        pan_sidebar = PanSidebar(takeoff_tab)
        pan_sidebar.setVisible(False)
        left_column_splitter = QtWidgets.QSplitter(
            QtCore.Qt.Orientation.Vertical, takeoff_tab
        )
        left_column_splitter.addWidget(pan_sidebar)
        left_column_splitter.addWidget(left_splitter)
        left_column_splitter.setMinimumWidth(SIDEBAR_MIN_WIDTH)
        left_column_splitter.setStretchFactor(0, 0)
        left_column_splitter.setStretchFactor(1, 1)
        left_column_splitter.setCollapsible(0, False)
        left_column_splitter.setCollapsible(1, True)
        takeoff_splitter = QtWidgets.QSplitter(
            QtCore.Qt.Orientation.Horizontal, takeoff_tab
        )
        takeoff_splitter.addWidget(left_column_splitter)
        takeoff_splitter.addWidget(viewer_container)
        takeoff_splitter.setStretchFactor(0, 0)
        takeoff_splitter.setStretchFactor(1, 1)

        def _sync_left_sidebar_visibility() -> None:
            left_splitter_shown = (
                not conditions_sidebar.isHidden() or not bid_layers_sidebar.isHidden()
            )
            left_splitter.setVisible(left_splitter_shown)
            left_column_splitter.setVisible(left_splitter_shown)

        layers_toggle_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_LAYERS_SIDEBAR, viewer_container
        )
        layers_toggle_action.setCheckable(True)
        layers_toggle_action.setChecked(not bid_layers_sidebar.isHidden())
        layers_toggle_action.setToolTip(
            COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_LAYERS_SIDEBAR
        )
        IconManager.apply(layers_toggle_action, IconId.LAYERS_SIDEBAR)
        conditions_toggle_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_CONDITIONS_SIDEBAR, viewer_container
        )
        conditions_toggle_action.setCheckable(True)
        conditions_toggle_action.setChecked(not conditions_sidebar.isHidden())
        conditions_toggle_action.setToolTip(
            COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_CONDITIONS_SIDEBAR
        )
        IconManager.apply(conditions_toggle_action, IconId.CONDITIONS_SIDEBAR)
        pan_toggle_action = QtGui.QAction(
            COMPONENT_BUILDER_ACTION_PAN_SIDEBAR, viewer_container
        )
        pan_toggle_action.setCheckable(True)
        pan_toggle_action.setChecked(not pan_sidebar.isHidden())
        pan_toggle_action.setToolTip(COMPONENT_BUILDER_TOOLTIP_HIDE_SHOW_PAN_SIDEBAR)
        IconManager.apply(pan_toggle_action, IconId.PAN_SIDEBAR)
        workspace_view_toolbar.addAction(pan_toggle_action)
        workspace_view_toolbar.widgetForAction(pan_toggle_action).setAccessibleName(
            COMPONENT_BUILDER_ACCESSIBLE_PAN_SIDEBAR
        )
        workspace_view_toolbar.addAction(conditions_toggle_action)
        workspace_view_toolbar.addAction(layers_toggle_action)
        workspace_view_toolbar.addAction(ann_action)
        workspace_view_toolbar.addAction(view_window_action)
        workspace_view_toolbar.addAction(mesh_window_action)
        takeoff_layout.addWidget(takeoff_splitter)
        _sync_left_sidebar_visibility()
        tab_widget.addTab(takeoff_tab, COMPONENT_BUILDER_TAB_TAKEOFF)
        tab_widget.setTabVisible(TAB_INDEX_TAKEOFF, False)
        summary_tab = QtWidgets.QWidget()
        summary_layout = QtWidgets.QVBoxLayout(summary_tab)
        summary_layout.setContentsMargins(*NO_MARGINS)
        summary_layout.setSpacing(NO_SPACING)
        condition_summary_tab = ConditionSummaryTab(
            summary_tab,
            uom_label_fn=project_read_service.get_uom_label,
            copy_allowed_fn=lambda: bool(
                ui_access_manager
                and ui_access_manager.is_allowed(Feature.COPY_CONDITION)
            ),
            delete_allowed_fn=lambda: bool(
                ui_access_manager
                and ui_access_manager.is_allowed(Feature.DELETE_CONDITION)
            ),
        )
        summary_layout.addWidget(condition_summary_tab)
        tab_widget.addTab(summary_tab, COMPONENT_BUILDER_TAB_SUMMARY)
        tab_widget.setTabVisible(TAB_INDEX_SUMMARY, False)
        central_layout.addWidget(tab_widget)
        status_panel = StatusPanel(central_widget)

        def _sync_plan_toolbar_heights() -> None:
            docked_toolbars = (
                plan_tools_toolbar,
                overlay_tools_toolbar,
                workspace_view_toolbar,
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
        plan_tools_toolbar.topLevelChanged.connect(_schedule_plan_toolbar_height_sync)
        overlay_tools_toolbar.topLevelChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        workspace_view_toolbar.topLevelChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        plan_tools_toolbar.visibilityChanged.connect(_schedule_plan_toolbar_height_sync)
        overlay_tools_toolbar.visibilityChanged.connect(
            _schedule_plan_toolbar_height_sync
        )
        workspace_view_toolbar.visibilityChanged.connect(
            _schedule_plan_toolbar_height_sync
        )

        def _on_area_placement_in_progress(in_progress: bool) -> None:
            left_splitter.setEnabled(not in_progress)
            main_toolbar.setEnabled(not in_progress)
            view_toolbar.setEnabled(not in_progress)
            tab_widget.tabBar().setEnabled(not in_progress)
            workspace_main_toolbar.setEnabled(not in_progress)
            plan_tools_toolbar.setEnabled(not in_progress)
            overlay_tools_toolbar.setEnabled(not in_progress)
            workspace_view_toolbar.setEnabled(not in_progress)
            self.window.menuBar().setEnabled(not in_progress)
            if in_progress:
                self.window.setCursor(QtCore.Qt.CursorShape.CrossCursor)
            else:
                self.window.unsetCursor()

        plan_view.area_placement_in_progress.connect(_on_area_placement_in_progress)
        workspace_main_toolbar.setObjectName("mainToolbar")
        _sync_plan_toolbar_heights()
        return ComponentBundle(
            central_widget=central_widget,
            tab_widget=tab_widget,
            takeoff_tab=takeoff_tab,
            summary_tab=summary_tab,
            project_view=project_view,
            takeoff_sidebar=page_combo,
            conditions_sidebar=conditions_sidebar,
            condition_summary_tab=condition_summary_tab,
            opengl_viewer=canvas,
            plan_view=plan_view,
            view_stack=view_stack,
            status_panel=status_panel,
            plan_tools_toolbar=plan_tools_toolbar,
            overlay_tools_toolbar=overlay_tools_toolbar,
            view_toolbar=workspace_view_toolbar,
            main_toolbar=workspace_main_toolbar,
            takeoff_toolbar_visibility=takeoff_toolbar_visibility,
            view_2d_action=btn_2d_action,
            view_3d_action=btn_3d_action,
            new_project_action=new_project_action,
            new_folder_action=new_folder_action,
            new_database_action=new_database_action,
            open_files_action=open_files_action,
            copy_action=copy_action,
            cut_action=cut_action,
            paste_action=paste_action,
            delete_action=delete_action,
            undo_action=undo_action,
            redo_action=redo_action,
            duplicate_action=duplicate_action,
            zoom_in_action=zoom_in_action,
            zoom_out_action=zoom_out_action,
            reset_view_action=fit_action,
            next_page_action=next_page_action,
            previous_page_action=previous_page_action,
            plan_tool_actions=plan_tool_actions,
            select_action=select_action,
            pan_action=pan_action,
            zoom_mode_action=zoom_mode_action,
            backout_action=backout_action,
            move_overlay_action=move_overlay_action,
            align_overlay_action=align_overlay_action,
            reset_overlay_image_action=reset_overlay_image_action,
            cover_sheet_button=cover_sheet_button,
            page_settings_bar=page_settings_bar,
            bid_layers_sidebar=bid_layers_sidebar,
            takeoff_splitter=takeoff_splitter,
            left_splitter=left_splitter,
            layers_toggle_action=layers_toggle_action,
            conditions_toggle_action=conditions_toggle_action,
            annotation_window_action=ann_action,
            view_window_action=view_window_action,
            place_action=place_action,
            mesh_window_action=mesh_window_action,
            pan_sidebar=pan_sidebar,
            left_column_splitter=left_column_splitter,
            pan_toggle_action=pan_toggle_action,
            plan_view_handler=_plan_view_handler,
            undo_service=_undo_svc,
        )

    def create_menu(
        self,
        config_service,
        ui_state_manager,
        handlers,
        ui_access_manager,
        project_data_service,
        export_service,
        project_read_service,
        project_write_service,
        infrastructure_provider,
        event_bus,
        file_loading_service,
        create_new_database_fn,
        deferred_persistence_manager,
        workspace_state_model,
        shared_actions=None,
    ) -> MenuController:
        menu_controller = MenuController(
            self.window,
            self.window.icon_provider,
            config_service,
            ui_state_manager,
            handlers,
            ui_access_manager,
            project_data_service=project_data_service,
            export_service=export_service,
            project_read_service=project_read_service,
            project_write_service=project_write_service,
            infrastructure_provider=infrastructure_provider,
            event_bus=event_bus,
            file_loading_service=file_loading_service,
            create_new_database_fn=create_new_database_fn,
            shared_actions=shared_actions,
            deferred_persistence_manager=deferred_persistence_manager,
            workspace_state_model=workspace_state_model,
        )
        menu_bar = menu_controller.create_menu()
        self.window.setMenuBar(menu_bar)
        return menu_controller
