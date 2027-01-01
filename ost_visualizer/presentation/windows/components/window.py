import logging
import uuid
import weakref
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial, wraps
from typing import TypedDict, Unpack, cast

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ....application.dtos.active_bid_locked_error import (
    ActiveBidLockedError,
    locked_bid_refusal_result,
)
from ....application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseLoss,
    LockHolder,
    MutationOutcomeStatus,
    PlanItemsPastePayload,
    QueuedMutationResult,
    ResourceRef,
    SynchronizationState,
    lock_holder_message,
)
from ....application.dtos.collaboration_resource_catalog import annotation_resource_id
from ....application.dtos.detached_view_navigation import (
    NAMED_VIEW_FOCUS_SOURCES,
    USER_NAVIGATION_SOURCES,
    DetachedViewNavigationSource,
)
from ....application.dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ....application.dtos.page_view_dto import PageViewDto
from ....application.dtos.plan_view_renderers_dto import PlanViewRenderers
from ....application.dtos.queue_submission_failure import (
    queue_submission_failure_result,
)
from ....application.events.app_events import AppEvents
from ....application.interfaces.i_color_service import IColorService
from ....application.interfaces.i_window_icon_provider import IWindowIconProvider
from ....domain.entities.annotation import (
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_TEXT,
    int_color_to_hex,
)
from ....domain.entities.annotation_style import AnnotationStyle
from ....domain.entities.annotation_view import AnnotationView
from ....domain.entities.bid import Bid
from ....domain.entities.config import Config
from ....domain.entities.page import Page
from ....domain.services.page_scale_transform import PageScale
from ...actions.action_ids import ACTION_COPY, ACTION_PASTE
from ...adapters.hotlink_event_adapter import HotlinkEventAdapter
from ...components.page_combo import SinglePageComboBox
from ...components.plan_view.view import TakeoffPlanView
from ...components.resizable_combo import ResizableComboBox
from ...components.status_panel import UnsavedChangeLabel
from ...components.viewer_cursors import make_zoom_cursor
from ...config import (
    COMPACT_MARGINS,
    COMPACT_SPACING,
    DEFAULT_ICON_SIZE,
    INLINE_MARGINS,
    LOCK_REFUSAL_NOTICE_MS,
    NO_MARGINS,
    NO_SPACING,
    VIEWER_SCALE_COMBO_WIDTH,
)
from ...dialogs.select_named_view_dialog import SelectNamedViewDialog
from ...errors import (
    committed_paste_is_missing_authoritative_uid,
    editable_detached_views_require_an_annotation,
)
from ...managers.icon_manager import IconId, IconManager
from ...managers.ui_access_manager import PlanSurfaceAccessState
from ...modes.cursor import (
    CURSOR_MODE_ANNOTATION_PLACE,
    CURSOR_MODE_PAN,
    CURSOR_MODE_SELECT,
    CURSOR_MODE_ZOOM,
)
from ...services.annotation_history import AnnotationHistoryDependencyError
from ...services.selection_clipboard_service import SelectionClipboardService
from ...services.selection_commands import (
    DeleteAnnotationsCommand,
    InsertAnnotationsCommand,
    PasteAnnotationsCommand,
)
from ...services.takeoff_links import items_with_links
from ...services.undo_redo_service import (
    AnnotationHistoryTarget,
    HistoryStepRefusedError,
    HistoryTargetUnavailableError,
    LocalChangeRefusedError,
    LocalHistoryAction,
)
from ...texts import (
    ACTION_NEXT_PAGE_TOOLTIP,
    ACTION_PAN_TOOLTIP,
    ACTION_PREVIOUS_PAGE_TOOLTIP,
    ACTION_RESET_VIEW_TOOLTIP,
    ACTION_SELECT_TOOLTIP,
    ACTION_ZOOM_IN_TOOLTIP,
    ACTION_ZOOM_OUT_TOOLTIP,
    ACTION_ZOOM_TOOLTIP,
    COMPONENTS_WINDOW_MESSAGE_THE_NAMED_VIEW_COULD_NOT_BE,
    COMPONENTS_WINDOW_MESSAGE_THE_PAGE_COULD_NOT_BE_SHOWN,
    COMPONENTS_WINDOW_TITLE_DELETE_NAMED_VIEW,
    COMPONENTS_WINDOW_TITLE_NAMED_VIEW,
    COMPONENTS_WINDOW_TITLE_OPEN_PAGE,
    NAMED_VIEWS_TOOLTIP,
    PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_HOTLINK_WAS_NOT_PLACED,
    SCALE_LABEL,
    SCALE_TOOLTIP,
    VIEW_LABEL,
)
from ...utils.annotation_defaults import (
    build_placed_annotation_spec,
    get_annotation_style_for_tool,
    set_annotation_style_for_tool,
)
from ...utils.annotation_delete import (
    NAMED_VIEW_HOTLINK_DELETE_MESSAGE,
    plan_named_view_hotlink_delete,
    skipped_named_view_selection_keys,
)
from ...utils.annotation_paste import (
    annotation_paste_translation,
    offset_paste_anchor,
    translate_annotation_position,
)
from ...utils.annotation_style_controls import (
    apply_annotation_tool_icon_color,
    create_annotation_tool_split_button,
)
from ...utils.annotation_text_refusal import refuse_unstorable_annotation_text
from ...utils.keyword_options import reject_unknown_options
from ...utils.lock_refusal import (
    EDIT_LEASE_REFUSED,
    local_refusal_result,
    log_lock_refusal,
    lost_edit_message,
    publish_lost_edit,
    refused_local_save_result,
    report_lost_edit,
)
from ...utils.messagebox import (
    confirm,
    queued_change_failure_message,
    show_error,
)
from ...utils.named_view_focus import focus_plan_view_on_named_view
from ...utils.named_view_validation import (
    named_view_name_exists,
    renames_named_view_to_blank,
    show_blank_named_view_name,
    show_duplicate_named_view_name,
)
from ...utils.plan_edit_preparation import PlanEditPreparation, run_every_step
from ...utils.plan_edit_saves import (
    ClosedPlan,
    PlanEditSave,
    PlanEditSaves,
    PlanItems,
    no_plan_items,
    replay_completion,
    usable_page_scale,
)
from ...utils.plan_tool_registry import PlanToolSpec
from ...utils.qt_lifecycle import delete_later_if_valid
from ...utils.scales import ALL_SCALES, format_custom_scale
from ...utils.uncertain_save import recover_uncertain_save, save_or_reload

_SCALE_MATCH_TOLERANCE = 1e-9
_POINT_COORDINATE_COUNT = 2


NamedViewEntry = tuple[str, str, str, str]
_PAGE_LOAD_TIMEOUT_MS = 5000


def _reloads_after_a_failed_commit(
    restore: Callable[..., None] | None = None,
) -> Callable[[Callable], Callable]:
    def decorate(edit: Callable) -> Callable:
        @wraps(edit)
        def run(window: "DetachedPageViewWindow", *changes) -> None:
            window.save_or_reload(
                lambda: edit(window, *changes),
                None if restore is None else partial(restore, window, *changes),
            )

        return run

    return decorate


@dataclass(frozen=True)
class DetachedPageViewWindowConfig:
    window_title: str
    show_scale_combo: bool
    show_select_tool: bool
    default_cursor_mode: str
    allow_annotation_editing: bool
    dropdown_state_key: str
    annotation_tool_specs: tuple[PlanToolSpec, ...] = ()


class DetachedPageViewWindowOptions(TypedDict, total=False):
    bid: Bid | None
    pages_with_takeoffs: set[str] | None
    on_page_selected: Callable[[str], None] | None
    named_views: list[NamedViewEntry] | None
    on_named_view_selected: Callable[[str, str], None] | None
    on_scale_changed: Callable[[str, float, float], None] | None
    annotation_write_service: object
    project_write_service: object
    file_path: str | None
    undo_service: object
    initial_geometry: QtCore.QByteArray | None
    initial_is_maximized: bool
    initial_is_fullscreen: bool
    navigation_source: DetachedViewNavigationSource | None
    show_page_index: bool
    show_sheet_number: bool
    roping_selection_method: str
    disable_high_resolution_images: bool
    intelligent_paste_enabled: bool
    advanced_mouse_controls_enabled: bool
    default_auto_zoom_level: int
    use_full_window_crosshairs: bool
    crosshair_color: str
    crosshair_line_thickness: int
    mouse_unpressed_snap_angle: int
    mouse_pressed_snap_angle: int
    snap_to_grid_enabled: bool
    snap_to_grid_threshold_px: int
    snap_to_pdf_lines_enabled: bool
    snap_to_pdf_lines_threshold_px: int
    snap_to_takeoffs_enabled: bool
    snap_to_takeoffs_threshold_px: int
    snap_to_right_angle_enabled: bool
    snap_to_right_angle_threshold_px: int
    annotation_style_getter: Callable[[str], AnnotationStyle] | None
    annotation_style_setter: Callable[..., AnnotationStyle] | None
    linked_hotlink_resolver: Callable[[set[str]], list] | None
    annotation_write_coordinator: object
    parent: QtWidgets.QWidget | None


@dataclass(frozen=True)
class DetachedWindowPreferences:
    show_page_index: bool
    show_sheet_number: bool
    roping_selection_method: str
    inactive_object_color: str
    disable_high_resolution_images: bool
    intelligent_paste_enabled: bool
    advanced_mouse_controls_enabled: bool
    default_auto_zoom_level: int
    use_full_window_crosshairs: bool
    crosshair_color: str
    crosshair_line_thickness: int
    mouse_unpressed_snap_angle: int
    mouse_pressed_snap_angle: int
    snap_to_grid_enabled: bool
    snap_to_grid_threshold_px: int
    snap_to_pdf_lines_enabled: bool
    snap_to_pdf_lines_threshold_px: int
    snap_to_takeoffs_enabled: bool
    snap_to_takeoffs_threshold_px: int
    snap_to_right_angle_enabled: bool
    snap_to_right_angle_threshold_px: int


class DetachedPageViewWindow(QtWidgets.QMainWindow):
    dropdown_size_changed = QtCore.Signal()
    area_placement_state_changed = QtCore.Signal(bool)
    inline_text_edit_state_changed = QtCore.Signal(bool)
    _PAGE_UID_ROLE = QtCore.Qt.ItemDataRole.UserRole
    _waiting_restores: tuple[Callable[[bool], None], ...] = ()

    def __init__(
        self,
        icon_provider: IWindowIconProvider,
        view: AnnotationView,
        event_bus,
        page_data: PageViewDto,
        color_service: IColorService,
        renderers: PlanViewRenderers,
        config: DetachedPageViewWindowConfig,
        **options: Unpack[DetachedPageViewWindowOptions],
    ):
        reject_unknown_options(
            "DetachedPageViewWindow.__init__", options, DetachedPageViewWindowOptions
        )
        super().__init__(options.get("parent"))
        self.logger = logging.getLogger(__name__)
        self.icon_provider = icon_provider
        self.view: AnnotationView | None = view
        self.event_bus = event_bus
        self.page_data: PageViewDto | None = page_data
        self._color_service = color_service
        self._renderers = renderers
        self._config = config
        self._pages_with_takeoffs: set[str] = set(
            options.get("pages_with_takeoffs") or ()
        )
        self._on_page_selected: Callable[[str], None] | None = options.get(
            "on_page_selected"
        )
        self._named_views: list[NamedViewEntry] = list(options.get("named_views") or [])
        self._on_named_view_selected: Callable[[str, str], None] | None = options.get(
            "on_named_view_selected"
        )
        self._on_scale_changed: Callable[[str, float, float], None] | None = (
            options.get("on_scale_changed")
        )
        self._ann_write_svc = options.get("annotation_write_service")
        self._project_write_svc = options.get("project_write_service")
        self._annotation_write_coordinator = options.get("annotation_write_coordinator")
        if (
            config.allow_annotation_editing
            and self._annotation_write_coordinator is None
        ):
            raise editable_detached_views_require_an_annotation()
        self._file_path: str | None = options.get("file_path")
        self._undo_svc = options.get("undo_service")
        self._init_runtime_state(config)
        self._navigation_source = options.get("navigation_source")
        self._show_page_index = bool(options.get("show_page_index", False))
        self._show_sheet_number = bool(options.get("show_sheet_number", False))
        self._roping_selection_method = options.get(
            "roping_selection_method", Config.DEFAULT_ROPING_SELECTION_METHOD
        )
        self._disable_high_resolution_images = bool(
            options.get("disable_high_resolution_images", False)
        )
        self._intelligent_paste_enabled = bool(
            options.get("intelligent_paste_enabled", True)
        )
        self._advanced_mouse_controls_enabled = bool(
            options.get("advanced_mouse_controls_enabled", True)
        )
        self._default_auto_zoom_level = int(options.get("default_auto_zoom_level", 0))
        self._use_full_window_crosshairs = bool(
            options.get("use_full_window_crosshairs", False)
        )
        self._crosshair_color = options.get("crosshair_color", "#00ff00")
        self._crosshair_line_thickness = int(options.get("crosshair_line_thickness", 1))
        self._mouse_unpressed_snap_angle = int(
            options.get("mouse_unpressed_snap_angle", 15)
        )
        self._mouse_pressed_snap_angle = int(options.get("mouse_pressed_snap_angle", 0))
        self._snap_to_grid_enabled = bool(options.get("snap_to_grid_enabled", True))
        self._snap_to_grid_threshold_px = int(
            options.get("snap_to_grid_threshold_px", Config.DEFAULT_SNAP_THRESHOLD_PX)
        )
        self._snap_to_pdf_lines_enabled = bool(
            options.get("snap_to_pdf_lines_enabled", True)
        )
        self._snap_to_pdf_lines_threshold_px = int(
            options.get(
                "snap_to_pdf_lines_threshold_px", Config.DEFAULT_SNAP_THRESHOLD_PX
            )
        )
        self._snap_to_takeoffs_enabled = bool(
            options.get("snap_to_takeoffs_enabled", True)
        )
        self._snap_to_takeoffs_threshold_px = int(
            options.get(
                "snap_to_takeoffs_threshold_px", Config.DEFAULT_SNAP_THRESHOLD_PX
            )
        )
        self._snap_to_right_angle_enabled = bool(
            options.get("snap_to_right_angle_enabled", False)
        )
        self._snap_to_right_angle_threshold_px = int(
            options.get(
                "snap_to_right_angle_threshold_px", Config.DEFAULT_SNAP_THRESHOLD_PX
            )
        )
        self._scale_combo: ResizableComboBox | None = None
        self._btn_select: QtWidgets.QToolButton | None = None
        self._annotation_tool_buttons: dict[str, QtWidgets.QToolButton] = {}
        self._annotation_style_getter = (
            options.get("annotation_style_getter") or get_annotation_style_for_tool
        )
        self._annotation_style_setter = (
            options.get("annotation_style_setter") or set_annotation_style_for_tool
        )
        self._linked_hotlink_resolver = options.get("linked_hotlink_resolver")
        self._configure_window_chrome(config)
        self._setup_ui()
        self._connect_plan_view_page_signals()
        if bid := options.get("bid"):
            self._populate_page_combo(bid)
        if self._named_views:
            self._populate_named_view_combo()
        self.set_initial_window_state(
            options.get("initial_geometry") or QtCore.QByteArray(),
            options.get("initial_is_maximized", False),
            options.get("initial_is_fullscreen", False),
        )
        self._create_show_timers()
        self.load_view(view, navigation_source=options.get("navigation_source"))
        self._subscribe_edit_lease_events()

    def _subscribe_edit_lease_events(self) -> None:
        self.event_bus.subscribe(AppEvents.EDIT_LEASE_LOST, self._on_edit_lease_lost)
        self.event_bus.subscribe(
            AppEvents.COLLABORATION_STATE_CHANGED,
            self._on_collaboration_state_changed,
        )

    def _init_runtime_state(self, config: DetachedPageViewWindowConfig) -> None:
        self._annotation_edit_saves = PlanEditSaves()
        self._annotation_restore_saves = PlanEditSaves()
        self._completed_sql_mutation_ids: set[str] = set()
        self._geometry_edit_lease_handle: EditLeaseHandle | None = None
        self._geometry_edit_lease_request_id = ""
        self._geometry_edit_lease_selection: set[str] = set()
        self._geometry_edit_lease_holds = 0
        self._geometry_edit_lease_reclaim: frozenset[str] = frozenset()
        self._geometry_edit_refusal: tuple[frozenset[str], str] | None = None
        self._geometry_edit_refused_resources: tuple[ResourceRef, ...] = ()
        self._lock_refusal_notice = ""
        self._unsaved_change_label: UnsavedChangeLabel | None = None
        self._lock_refusal_notice_timer = QtCore.QTimer(self)
        self._lock_refusal_notice_timer.setSingleShot(True)
        self._lock_refusal_notice_timer.setInterval(LOCK_REFUSAL_NOTICE_MS)
        self._lock_refusal_notice_timer.timeout.connect(self._clear_lock_refusal_notice)
        self._resource_edit_check: Callable[[ResourceRef], bool] | None = None
        self._lock_holder_lookup: Callable[[ResourceRef], LockHolder | None] | None = (
            None
        )
        self._annotation_clipboard_svc: SelectionClipboardService | None = (
            SelectionClipboardService() if config.allow_annotation_editing else None
        )
        self._annotation_clipboard_scale: PageScale | None = None
        self.plan_view: TakeoffPlanView | None = None
        self._access_state = PlanSurfaceAccessState()
        if self._undo_svc is not None:
            self._undo_svc.set_write_guard(self._editing_enabled)
            self._undo_svc.set_lost_edit_notice(self._show_lost_history_edit)
            self._undo_svc.set_dialog_parent(self)
        self._is_closing: bool = False
        self._show_timer: QtCore.QTimer | None = None
        self._initial_show_requested: bool = False
        self._initial_page_geometry_ready: bool = False
        self._named_view_resize_focus_timer: QtCore.QTimer | None = None
        self._pending_named_view_resize_focus: bool = False
        self._named_view_blank_canvas_active: bool = False
        self._page_view_states: dict[str, tuple[float, float, float]] = {}
        self._hotlink_adapter: HotlinkEventAdapter | None = None
        self._initial_geometry = QtCore.QByteArray()
        self._initial_show_maximized = False
        self._initial_show_fullscreen = False

    def _configure_window_chrome(self, config: DetachedPageViewWindowConfig) -> None:
        self.setWindowTitle(config.window_title)
        self.setWindowFlags(
            QtCore.Qt.WindowType.Window
            | QtCore.Qt.WindowType.WindowMinimizeButtonHint
            | QtCore.Qt.WindowType.WindowMaximizeButtonHint
            | QtCore.Qt.WindowType.WindowCloseButtonHint
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.icon_provider.set_window_icon(self)

    def _connect_plan_view_page_signals(self) -> None:
        self.plan_view.page_geometry_ready.connect(self._on_page_geometry_ready)
        self.plan_view.page_fully_loaded.connect(self._on_page_loaded)
        self.plan_view.page_view_state_changed.connect(self._on_page_view_state_changed)

    def _create_show_timers(self) -> None:
        self._show_timer = QtCore.QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.timeout.connect(self._on_show_timeout)
        self._named_view_resize_focus_timer = QtCore.QTimer(self)
        self._named_view_resize_focus_timer.setSingleShot(True)
        self._named_view_resize_focus_timer.timeout.connect(
            self._apply_named_view_focus_after_resize
        )

    def set_initial_window_state(
        self,
        geometry: QtCore.QByteArray,
        is_maximized: bool,
        is_fullscreen: bool = False,
    ) -> None:
        self._initial_geometry = QtCore.QByteArray(geometry)
        self._initial_show_maximized = bool(is_maximized)
        self._initial_show_fullscreen = bool(is_fullscreen)

    def _restore_initial_geometry(self) -> None:
        if not self._initial_geometry or self._initial_geometry.isEmpty():
            return
        self.restoreGeometry(self._initial_geometry)

    def show_when_page_ready(self) -> None:
        if self._is_closing or self.isVisible():
            return
        self._initial_show_requested = True
        if self._initial_page_geometry_ready:
            self._show_initial_window()
        elif self._show_timer is not None and not self._show_timer.isActive():
            self._show_timer.start(_PAGE_LOAD_TIMEOUT_MS)

    def _setup_ui(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        main_layout = QtWidgets.QVBoxLayout(central)
        main_layout.setContentsMargins(*NO_MARGINS)
        main_layout.setSpacing(NO_SPACING)
        nav_bar = QtWidgets.QWidget()
        nav_bar.setObjectName("detachedPageViewNavigationToolbar")
        nav_layout = QtWidgets.QHBoxLayout(nav_bar)
        nav_layout.setContentsMargins(*COMPACT_MARGINS)
        nav_layout.setSpacing(COMPACT_SPACING)
        annotation_bar = None
        annotation_layout = None
        if self._config.annotation_tool_specs:
            nav_layout.setContentsMargins(
                COMPACT_MARGINS[0], COMPACT_MARGINS[1], COMPACT_MARGINS[2], 0
            )
            annotation_bar = QtWidgets.QWidget()
            annotation_bar.setObjectName("detachedPageViewAnnotationToolbar")
            annotation_layout = QtWidgets.QHBoxLayout(annotation_bar)
            annotation_layout.setContentsMargins(*INLINE_MARGINS)
            annotation_layout.setSpacing(COMPACT_SPACING)
        self._build_page_navigation_controls(nav_layout)
        btn_size = QtCore.QSize(*DEFAULT_ICON_SIZE)
        self._build_cursor_tool_buttons(
            nav_bar, nav_layout, annotation_bar, annotation_layout, btn_size
        )
        self._build_zoom_buttons(nav_layout, btn_size)
        main_layout.addWidget(nav_bar)
        if annotation_bar is not None:
            main_layout.addWidget(annotation_bar)
        self._create_plan_view()
        main_layout.addWidget(self.plan_view, 1)
        self._connect_plan_view_signals()
        self._connect_navigation_controls()

    def _build_page_navigation_controls(self, nav_layout) -> None:
        self._btn_prev = QtWidgets.QPushButton()
        IconManager.apply(self._btn_prev, IconId.PREVIOUS_PAGE)
        self._btn_prev.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        self._btn_prev.setFixedWidth(28)
        self._btn_prev.setToolTip(ACTION_PREVIOUS_PAGE_TOOLTIP)
        self._btn_prev.clicked.connect(self._go_prev_page)
        self._page_combo = SinglePageComboBox()
        self._page_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._page_combo.setMinimumWidth(100)
        self._btn_next = QtWidgets.QPushButton()
        IconManager.apply(self._btn_next, IconId.NEXT_PAGE)
        self._btn_next.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        self._btn_next.setFixedWidth(28)
        self._btn_next.setToolTip(ACTION_NEXT_PAGE_TOOLTIP)
        self._btn_next.clicked.connect(self._go_next_page)
        self._named_view_combo = ResizableComboBox()
        self._named_view_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._named_view_combo.setMinimumWidth(100)
        self._named_view_combo.setToolTip(NAMED_VIEWS_TOOLTIP)
        nav_layout.addWidget(self._btn_prev)
        nav_layout.addWidget(self._page_combo, 1)
        nav_layout.addWidget(self._btn_next)
        nav_layout.addWidget(QtWidgets.QLabel(VIEW_LABEL))
        nav_layout.addWidget(self._named_view_combo, 1)
        if self._config.show_scale_combo:
            self._scale_combo = ResizableComboBox()
            self._scale_combo.setFixedWidth(VIEWER_SCALE_COMBO_WIDTH)
            self._scale_combo.setToolTip(SCALE_TOOLTIP)
            for sf1, sf2, label in ALL_SCALES:
                self._scale_combo.addItem(label, (sf1, sf2))
            self._scale_combo.setCurrentIndex(-1)
            nav_layout.addWidget(QtWidgets.QLabel(SCALE_LABEL))
            nav_layout.addWidget(self._scale_combo)

    def _build_cursor_tool_buttons(
        self, nav_bar, nav_layout, annotation_bar, annotation_layout, btn_size
    ) -> None:
        self._cursor_group = QtWidgets.QButtonGroup(nav_bar)
        self._cursor_group.setExclusive(True)
        if self._config.show_select_tool:
            self._btn_select = QtWidgets.QToolButton()
            IconManager.apply(self._btn_select, IconId.SELECT_TOOL)
            self._btn_select.setIconSize(btn_size)
            self._btn_select.setCheckable(True)
            self._btn_select.setToolTip(ACTION_SELECT_TOOLTIP)
            self._cursor_group.addButton(self._btn_select)
            nav_layout.addWidget(self._btn_select)
        for spec in self._config.annotation_tool_specs:
            button = QtWidgets.QToolButton()
            IconManager.apply(button, spec.icon_id)
            button.setIconSize(btn_size)
            button.setCheckable(True)
            button.setToolTip(spec.tooltip)
            button.setEnabled(self._annotation_placement_enabled())
            self._cursor_group.addButton(button)
            self._annotation_tool_buttons[spec.action_key] = button
            split_button, _ = create_annotation_tool_split_button(
                annotation_bar,
                button,
                lambda annotation_type=spec.annotation_type: (
                    self._annotation_style_getter(annotation_type)
                ),
                lambda annotation_type=spec.annotation_type, **style_updates: (
                    self._annotation_style_setter(
                        annotation_type,
                        **style_updates,
                    )
                ),
                icon_size=btn_size,
                annotation_type=spec.annotation_type,
            )
            annotation_layout.addWidget(split_button)

            def _activate_annotation_tool(
                checked: bool, annotation_type: str = spec.annotation_type
            ) -> None:
                if not checked:
                    return
                if not self._activate_annotation_tool(annotation_type):
                    self._set_default_cursor_mode()

            button.toggled.connect(_activate_annotation_tool)
        if self._config.annotation_tool_specs:
            apply_annotation_tool_icon_color(self._annotation_tool_buttons)
            annotation_layout.addStretch()
        self._btn_pan = QtWidgets.QToolButton()
        IconManager.apply(self._btn_pan, IconId.PAN_TOOL)
        self._btn_pan.setIconSize(btn_size)
        self._btn_pan.setCheckable(True)
        self._btn_pan.setToolTip(ACTION_PAN_TOOLTIP)
        self._cursor_group.addButton(self._btn_pan)
        nav_layout.addWidget(self._btn_pan)
        self._btn_zoom_mode = QtWidgets.QToolButton()
        IconManager.apply(self._btn_zoom_mode, IconId.ZOOM_TOOL)
        self._btn_zoom_mode.setIconSize(btn_size)
        self._btn_zoom_mode.setCheckable(True)
        self._btn_zoom_mode.setToolTip(ACTION_ZOOM_TOOLTIP)
        self._cursor_group.addButton(self._btn_zoom_mode)
        nav_layout.addWidget(self._btn_zoom_mode)

    def _build_zoom_buttons(self, nav_layout, btn_size) -> None:
        self._btn_fit = QtWidgets.QToolButton()
        IconManager.apply(self._btn_fit, IconId.RESET_VIEW)
        self._btn_fit.setIconSize(btn_size)
        self._btn_fit.setToolTip(ACTION_RESET_VIEW_TOOLTIP)
        self._btn_zoom_in = QtWidgets.QToolButton()
        IconManager.apply(self._btn_zoom_in, IconId.ZOOM_IN)
        self._btn_zoom_in.setIconSize(btn_size)
        self._btn_zoom_in.setToolTip(ACTION_ZOOM_IN_TOOLTIP)
        self._btn_zoom_out = QtWidgets.QToolButton()
        IconManager.apply(self._btn_zoom_out, IconId.ZOOM_OUT)
        self._btn_zoom_out.setIconSize(btn_size)
        self._btn_zoom_out.setToolTip(ACTION_ZOOM_OUT_TOOLTIP)
        nav_layout.addWidget(self._btn_fit)
        nav_layout.addWidget(self._btn_zoom_in)
        nav_layout.addWidget(self._btn_zoom_out)

    def _create_plan_view(self) -> None:
        self.plan_view = TakeoffPlanView(
            self._color_service,
            self._renderers.rendering_service,
            self._renderers.load_coordinator,
            self._renderers.takeoff_renderer,
            self._renderers.annotation_renderer,
            self._renderers.linear_geometry,
            self._renderers.prefetch_coordinator,
        )
        self.plan_view.set_owns_page_view_state(False)
        self.plan_view.set_selection_enabled(self._selection_enabled())
        self.plan_view.set_editing_enabled(self._editing_enabled())
        self.plan_view.set_annotation_only_selection(
            self._config.allow_annotation_editing
        )
        self.plan_view.set_text_annotation_inline_edit_enabled(
            self._text_editing_enabled()
        )
        self.plan_view.set_annotation_placement_allowed_fn(
            self._annotation_placement_enabled
        )
        self.plan_view.set_paste_allowed_fn(self._can_paste_annotations)
        self.plan_view.set_named_view_name_validator(self._validate_named_view_name)
        self.plan_view.set_plan_item_lock_message_provider(self._plan_item_lock_message)
        self.plan_view.set_roping_selection_method(self._roping_selection_method)
        self.plan_view.set_disable_high_resolution_images(
            self._disable_high_resolution_images
        )
        self.plan_view.set_intelligent_paste_enabled(self._intelligent_paste_enabled)
        self.plan_view.set_advanced_mouse_controls_enabled(
            self._advanced_mouse_controls_enabled
        )
        self.plan_view.set_default_auto_zoom_level(self._default_auto_zoom_level)
        self.plan_view.set_full_window_crosshairs(
            self._use_full_window_crosshairs,
            self._crosshair_color,
            self._crosshair_line_thickness,
        )
        self.plan_view.set_mouse_snap_angles(
            self._mouse_unpressed_snap_angle,
            self._mouse_pressed_snap_angle,
        )
        self._apply_plan_view_snap_preferences()

    def _connect_plan_view_signals(self) -> None:
        self._hotlink_adapter = HotlinkEventAdapter(self.event_bus)
        self._hotlink_adapter.set_plan_view(self.plan_view)
        self.plan_view.positions_flushed.connect(self._on_positions_flushed)
        self.plan_view.annotation_text_properties_flushed.connect(
            self._on_annotation_text_properties_flushed
        )
        self.plan_view.annotation_styles_flushed.connect(
            self._on_annotation_styles_flushed
        )
        self.plan_view.elements_deleted.connect(self._on_elements_deleted)
        self.plan_view.annotation_created.connect(self._on_annotation_created)
        self.plan_view.text_annotation_created.connect(self._on_text_annotation_created)
        self.plan_view.named_view_created.connect(self._on_named_view_created)
        self.plan_view.hotlink_placement_requested.connect(
            self._on_hotlink_placement_requested
        )
        self.plan_view.geometry_edit_lease_requested.connect(
            self._on_geometry_edit_lease_requested
        )
        self.plan_view.plan_item_selection_changed.connect(
            self._on_plan_item_selection_changed
        )
        if self._annotation_clipboard_svc is not None:
            self.plan_view.copy_requested.connect(self._on_copy_requested)
            self.plan_view.paste_requested.connect(self._on_paste_requested)
            self.plan_view.set_context_menu_command_handlers(
                self._trigger_context_menu_command,
                self._context_menu_action_state,
            )
        if self._undo_svc is not None:
            self.plan_view.undo_requested.connect(self._undo_svc.undo)
            self.plan_view.redo_requested.connect(self._undo_svc.redo)

    def _connect_navigation_controls(self) -> None:
        self._page_combo.page_activated.connect(self._on_page_activated)
        self._page_combo.popup_size_changed.connect(self.dropdown_size_changed)
        self._named_view_combo.popup_size_changed.connect(self.dropdown_size_changed)
        self._named_view_combo.currentIndexChanged.connect(
            self._on_named_view_combo_changed
        )
        if self._scale_combo is not None:
            self._scale_combo.activated.connect(self._on_scale_activated)
            self._scale_combo.popup_size_changed.connect(self.dropdown_size_changed)
        if self._btn_select is not None:
            self._btn_select.toggled.connect(
                lambda checked: (
                    self.plan_view.set_cursor_mode(CURSOR_MODE_SELECT)
                    if checked
                    else None
                )
            )
        self._btn_pan.toggled.connect(
            lambda checked: (
                self.plan_view.set_cursor_mode(CURSOR_MODE_PAN) if checked else None
            )
        )
        self._btn_fit.clicked.connect(self.plan_view.reset_view)
        self._btn_zoom_in.clicked.connect(self.plan_view.zoom_in)
        self._btn_zoom_out.clicked.connect(self.plan_view.zoom_out)
        self._btn_zoom_mode.toggled.connect(
            lambda checked: (
                self.plan_view.set_cursor_mode(CURSOR_MODE_ZOOM) if checked else None
            )
        )
        self.plan_view.cursor_mode_change_requested.connect(
            self._on_cursor_mode_change_requested
        )
        self.plan_view.area_placement_in_progress.connect(
            self._on_area_placement_in_progress
        )
        self.plan_view.text_annotation_edit_mode_changed.connect(
            self._on_inline_text_edit_changed
        )
        self.plan_view.set_zoom_cursor(make_zoom_cursor())
        self._set_default_cursor_mode()

    def _set_default_cursor_mode(self) -> None:
        button_map = {
            CURSOR_MODE_SELECT: self._btn_select,
            CURSOR_MODE_PAN: self._btn_pan,
            CURSOR_MODE_ZOOM: self._btn_zoom_mode,
        }
        button = button_map.get(self._config.default_cursor_mode) or self._btn_pan
        button.setChecked(True)

    def _on_cursor_mode_change_requested(self, mode: str) -> None:
        button_map = {
            CURSOR_MODE_SELECT: self._btn_select,
            CURSOR_MODE_PAN: self._btn_pan,
            CURSOR_MODE_ZOOM: self._btn_zoom_mode,
        }
        button = button_map.get(mode)
        if button is not None:
            if not button.isChecked():
                button.setChecked(True)
            return
        if mode != CURSOR_MODE_ANNOTATION_PLACE:
            return
        annotation_type = self.plan_view.annotation_place_type
        for spec in self._config.annotation_tool_specs:
            button = self._annotation_tool_buttons.get(spec.action_key)
            if button is not None and spec.annotation_type == annotation_type:
                if not button.isChecked():
                    button.setChecked(True)
                return
        for button in self._annotation_tool_buttons.values():
            if button.isChecked():
                return
        if self._annotation_tool_buttons:
            next(iter(self._annotation_tool_buttons.values())).setChecked(True)

    def _selection_enabled(self) -> bool:
        return self._config.allow_annotation_editing

    def _editing_enabled(self) -> bool:
        return (
            self._config.allow_annotation_editing
            and self._access_state.can_edit_annotations
        )

    def _text_editing_enabled(self) -> bool:
        return (
            self._config.allow_annotation_editing
            and self._access_state.can_edit_annotation_text
        )

    def _annotation_placement_enabled(self) -> bool:
        if not self._config.allow_annotation_editing:
            return False
        access_state = self._access_state
        if self.plan_view and self.plan_view.annotation_place_type:
            return access_state.can_continue_annotation_placement
        return access_state.can_place_annotations

    def _on_area_placement_in_progress(self, active: bool) -> None:
        self.area_placement_state_changed.emit(bool(active))

    def _on_inline_text_edit_changed(self, active: bool) -> None:
        self.inline_text_edit_state_changed.emit(bool(active))

    def _refresh_annotation_tool_access(self) -> None:
        enabled = self._annotation_placement_enabled()
        for button in self._annotation_tool_buttons.values():
            button.setEnabled(enabled)
        if not enabled and self.plan_view and self.plan_view.annotation_place_type:
            self._set_default_cursor_mode()

    def _activate_annotation_tool(self, annotation_type: str) -> bool:
        if not self._annotation_placement_enabled() or self.plan_view is None:
            return False
        return bool(self.plan_view.activate_annotation_placement(annotation_type))

    def _validate_named_view_name(
        self, name: str, exclude_uid: str | None = None
    ) -> bool:
        if named_view_name_exists(self._named_views, name, exclude_uid=exclude_uid):
            show_duplicate_named_view_name(self)
            return False
        return True

    def refresh_annotation_style(self, annotation_type: str | None = None) -> None:
        if not self._annotation_tool_buttons:
            return
        apply_annotation_tool_icon_color(self._annotation_tool_buttons, annotation_type)

    def _populate_page_combo(self, bid: Bid) -> None:
        self._page_combo.set_label_options(
            self._show_page_index, self._show_sheet_number
        )
        self._page_combo.load_bid(bid, pages_with_takeoffs=self._pages_with_takeoffs)

    def _current_page_has_takeoffs(self) -> bool:
        if not self.page_data:
            return False
        return any(takeoff and takeoff.page_uid for takeoff in self.page_data.takeoffs)

    def _populate_named_view_combo(self) -> None:
        self._named_view_combo.blockSignals(True)
        self._named_view_combo.clear()
        by_page: dict = {}
        for nv_uid, page_uid, page_name, view_name in self._named_views:
            by_page.setdefault(page_uid, (page_name, []))[1].append((nv_uid, view_name))
        for page_uid in self._page_combo.get_page_order():
            if page_uid not in by_page:
                continue
            _page_name, entries = by_page[page_uid]
            for nv_uid, view_name in entries:
                name = view_name or nv_uid
                self._named_view_combo.addItem(name, userData=(page_uid, nv_uid))
        self._named_view_combo.setCurrentIndex(-1)
        self._named_view_combo.blockSignals(False)

    def update_navigation(
        self,
        bid: Bid | None,
        named_views: list[NamedViewEntry] | None = None,
        pages_with_takeoffs: set[str] | None = None,
    ) -> None:
        if self._is_closing:
            return
        self._pages_with_takeoffs = set(pages_with_takeoffs or ())
        self._named_views = list(named_views or [])
        if bid is None:
            self._page_combo.clear()
        else:
            self._populate_page_combo(bid)
        self._populate_named_view_combo()
        page_uid = self.view.target_page_uid if self.view else ""
        self._update_combo_to_page(page_uid)
        self._page_combo.set_pages_with_takeoffs(self._pages_with_takeoffs)

    def set_page_has_takeoffs(self, page_uid: str, has_takeoffs: bool = True) -> None:
        if self._is_closing or not page_uid or self._page_combo is None:
            return
        if has_takeoffs:
            self._pages_with_takeoffs.add(page_uid)
        else:
            self._pages_with_takeoffs.discard(page_uid)
        self._page_combo.set_page_has_takeoffs(page_uid, has_takeoffs)

    def refresh_page_labels(self, pages: list[Page]) -> None:
        if self._is_closing:
            return
        self._page_combo.refresh_page_labels(pages)
        names = {page.uid: page.name for page in pages}
        self._named_views = [
            (uid, page_uid, names.get(page_uid, name), view_name)
            for uid, page_uid, name, view_name in self._named_views
        ]

    def _on_named_view_combo_changed(self, index: int) -> None:
        if self._is_closing or not self._on_named_view_selected or index < 0:
            return
        data = self._named_view_combo.itemData(index, self._PAGE_UID_ROLE)
        if not isinstance(data, tuple):
            return
        page_uid, nv_uid = data
        self._named_view_combo.blockSignals(True)
        self._named_view_combo.setCurrentIndex(-1)
        self._named_view_combo.blockSignals(False)
        self._on_named_view_selected(page_uid, nv_uid)

    def _on_page_activated(self, page_uid: str) -> None:
        if self._is_closing or not self._on_page_selected:
            return
        if self.view and page_uid != self.view.target_page_uid:
            self._on_page_selected(page_uid)

    def _go_prev_page(self) -> None:
        if not self.view or not self._on_page_selected:
            return
        order = self._page_combo.get_page_order()
        if self.view.target_page_uid not in order:
            return
        idx = order.index(self.view.target_page_uid)
        if idx > 0:
            self._on_page_selected(order[idx - 1])

    def _go_next_page(self) -> None:
        if not self.view or not self._on_page_selected:
            return
        order = self._page_combo.get_page_order()
        if self.view.target_page_uid not in order:
            return
        idx = order.index(self.view.target_page_uid)
        if idx < len(order) - 1:
            self._on_page_selected(order[idx + 1])

    def _update_combo_to_page(self, page_uid: str) -> None:
        self._page_combo.set_current_page_uid(page_uid)
        self._update_arrow_states(page_uid)

    def _update_arrow_states(self, page_uid: str) -> None:
        order = self._page_combo.get_page_order()
        if not order:
            self._btn_prev.setEnabled(False)
            self._btn_next.setEnabled(False)
            return
        if page_uid not in order:
            self._btn_prev.setEnabled(False)
            self._btn_next.setEnabled(False)
            return
        idx = order.index(page_uid)
        self._btn_prev.setEnabled(idx > 0)
        self._btn_next.setEnabled(idx < len(order) - 1)

    def load_view(
        self,
        view: AnnotationView,
        page_data: PageViewDto | None = None,
        *,
        navigation_source: DetachedViewNavigationSource,
    ) -> None:
        navigation_source = DetachedViewNavigationSource(navigation_source)
        self._reset_annotation_clipboard_if_context_changed(view)
        self._navigation_source = navigation_source
        self.view = view
        if page_data is not None:
            self.page_data = page_data
        self._refresh_annotation_tool_access()
        if self._should_use_named_view_blank_canvas():
            self._start_named_view_blank_canvas()
        else:
            self._reveal_named_view_blank_canvas()
        if not self._load_page_content():
            return
        self._update_combo_to_page(view.target_page_uid)
        self._sync_current_page_takeoff_indicator()
        self._page_combo.set_pages_with_takeoffs(self._pages_with_takeoffs)

    def update_page(self, page_data: PageViewDto) -> None:
        if self._is_closing:
            return
        self.page_data = page_data
        self._refresh_annotation_tool_access()
        self._navigation_source = DetachedViewNavigationSource.REFRESH
        self._sync_current_page_takeoff_indicator()
        self._page_combo.set_pages_with_takeoffs(self._pages_with_takeoffs)
        if self._should_use_named_view_blank_canvas():
            self._start_named_view_blank_canvas()
        else:
            self._reveal_named_view_blank_canvas()
        self._load_page_content()

    def update_page_scale(self, page_data: PageViewDto) -> None:
        if self._is_closing:
            return
        self.page_data = page_data
        page = page_data.page
        if (
            page is None
            or self.plan_view is None
            or self.plan_view.current_page_uid != page.uid
        ):
            self.update_page(page_data)
            return
        self._update_scale_combo(page.scale_factor1, page.scale_factor2)
        refreshed = self.plan_view.refresh_current_page_overlays(
            page=page,
            takeoffs=page_data.takeoffs,
            conditions=page_data.conditions,
            color_map=page_data.color_map,
            bid_ref=page_data.bid_ref,
            annotations=page_data.annotations,
            page_area_selections=page_data.page_area_selections,
            hidden_layer_uids=page_data.hidden_layer_uids,
            force_overlay_refresh=True,
        )
        if not refreshed:
            self.update_page(page_data)

    def update_page_area_selection(self, page_data: PageViewDto) -> None:
        if self._is_closing:
            return
        self.page_data = page_data
        page = page_data.page
        if (
            page is None
            or self.plan_view is None
            or self.plan_view.current_page_uid != page.uid
            or not self.plan_view.refresh_page_area_selection(
                page_data.page_area_selections
            )
        ):
            self.update_page(page_data)

    def current_area_selection_target(
        self,
    ) -> tuple[QtWidgets.QWidget, str | None] | None:
        plan_view = cast("TakeoffPlanView", self.plan_view)
        if (
            self._is_closing
            or not isValid(plan_view)
            or self.page_data is None
            or self.page_data.page is None
        ):
            return None
        page_uid = plan_view.current_page_uid
        if not page_uid or page_uid != self.page_data.page.uid:
            return None
        area_uid = self.page_data.page_area_selections.get(page_uid) or None
        return plan_view, area_uid

    def _update_scale_combo(self, sf1: float, sf2: float) -> None:
        if self._scale_combo is None:
            return
        self._scale_combo.blockSignals(True)
        if self._scale_combo.count() > len(ALL_SCALES):
            self._scale_combo.removeItem(len(ALL_SCALES))
        idx = -1
        for i in range(self._scale_combo.count()):
            data = self._scale_combo.itemData(i)
            if (
                data
                and abs(data[0] - sf1) < _SCALE_MATCH_TOLERANCE
                and abs(data[1] - sf2) < _SCALE_MATCH_TOLERANCE
            ):
                idx = i
                break
        if idx < 0:
            label = format_custom_scale(sf1, sf2)
            if label:
                idx = self._scale_combo.count()
                self._scale_combo.addItem(label, (sf1, sf2))
        self._scale_combo.setCurrentIndex(idx)
        self._scale_combo.blockSignals(False)

    def _on_scale_activated(self, index: int) -> None:
        if (
            self._scale_combo is None
            or not self._on_scale_changed
            or not self.page_data
            or not self.page_data.page
        ):
            return
        data = self._scale_combo.itemData(index)
        if data:
            sf1, sf2 = data
            self._on_scale_changed(self.page_data.page.uid, sf1, sf2)

    def _load_page_content(self) -> bool:
        page = self.page_data.page if self.page_data else None
        if not page:
            self._update_combo_to_page("")
            if self._scale_combo is not None:
                with QtCore.QSignalBlocker(self._scale_combo):
                    self._scale_combo.setCurrentIndex(-1)
            self.plan_view.clear()
            self._reveal_named_view_blank_canvas()
            return False
        self._update_scale_combo(page.scale_factor1, page.scale_factor2)
        self._capture_refresh_view_state(page)
        try:
            self.plan_view.load_page(
                page=page,
                takeoffs=self.page_data.takeoffs,
                conditions=self.page_data.conditions,
                color_map=self.page_data.color_map,
                bid_ref=self.page_data.bid_ref,
                annotations=self.page_data.annotations,
                page_area_selections=self.page_data.page_area_selections,
                hidden_layer_uids=self.page_data.hidden_layer_uids,
            )
        except Exception as exc:
            if self._navigation_source in USER_NAVIGATION_SOURCES:
                show_error(
                    self,
                    COMPONENTS_WINDOW_TITLE_OPEN_PAGE,
                    COMPONENTS_WINDOW_MESSAGE_THE_PAGE_COULD_NOT_BE_SHOWN,
                    exc,
                    context="Error loading page into plan_view",
                    logger=self.logger,
                )
            else:
                self.logger.exception("Error loading page into plan_view")
            self.plan_view.clear()
            self._reveal_named_view_blank_canvas()
            return False
        try:
            self.plan_view.prefetch_nearby_pages(
                page,
                self.page_data.ordered_pages,
                self.page_data.bid_ref,
            )
        except Exception:
            self.logger.exception("Error prefetching nearby pages")
        self._apply_named_view_focus_if_possible(require_stable_view=False)
        return True

    def _capture_refresh_view_state(self, page) -> None:
        if (
            self._navigation_source != DetachedViewNavigationSource.REFRESH
            or self.plan_view is None
        ):
            return
        state = None
        if (
            self.plan_view.current_page_uid == page.uid
            and self.plan_view.is_view_state_stable
        ):
            state = self.plan_view.get_view_state()
            self._remember_page_view_state(page.uid, *state)
        if state is None:
            state = self._page_view_states.get(str(page.uid))
        if state is None:
            return
        if state[0] <= 0:
            return
        self.plan_view.set_view_state_for_next_load(state)

    def _remember_page_view_state(
        self, page_uid: str, zoom_fac: float, current_x: float, current_y: float
    ) -> None:
        if not page_uid or zoom_fac <= 0:
            return
        self._page_view_states[str(page_uid)] = (
            float(zoom_fac),
            float(current_x),
            float(current_y),
        )

    def _on_page_view_state_changed(
        self, page_uid: str, zoom_fac: float, current_x: float, current_y: float
    ) -> None:
        self._remember_page_view_state(page_uid, zoom_fac, current_x, current_y)

    def _focus_on_named_view(self) -> None:
        if self._is_closing:
            return
        named_view = self.page_data.named_view if self.page_data else None
        if not named_view:
            return
        try:
            focus_plan_view_on_named_view(self.plan_view, named_view)
        except Exception as exc:
            if self._navigation_source in USER_NAVIGATION_SOURCES:
                show_error(
                    self,
                    COMPONENTS_WINDOW_TITLE_NAMED_VIEW,
                    COMPONENTS_WINDOW_MESSAGE_THE_NAMED_VIEW_COULD_NOT_BE,
                    exc,
                    context="Error focusing on named view",
                    logger=self.logger,
                )
            else:
                self.logger.exception("Error focusing on named view")

    def _should_use_named_view_blank_canvas(self) -> bool:
        if not (
            self.view
            and self.view.target_named_view_uid
            and self.page_data
            and self.page_data.named_view
            and self._navigation_source in NAMED_VIEW_FOCUS_SOURCES
        ):
            return False
        current_page_uid = self.plan_view.current_page_uid if self.plan_view else None
        target_page_uid = self.page_data.page.uid if self.page_data.page else None
        same_loaded_page = (
            current_page_uid == target_page_uid
            and self.plan_view is not None
            and self.plan_view.is_view_state_stable
        )
        return not same_loaded_page

    def _start_named_view_blank_canvas(self) -> None:
        if not self.plan_view or self._named_view_blank_canvas_active:
            return
        self._named_view_blank_canvas_active = True
        self.plan_view.set_page_visual_reveal_deferred(True)

    def _reveal_named_view_blank_canvas(self) -> None:
        if not self.plan_view or not self._named_view_blank_canvas_active:
            return
        self._named_view_blank_canvas_active = False
        self.plan_view.reveal_deferred_page_visual()

    def _apply_named_view_focus_if_possible(self, require_stable_view: bool) -> bool:
        if (
            self._is_closing
            or not self.view
            or not self.view.target_named_view_uid
            or not self.page_data
            or not self.page_data.named_view
            or self._navigation_source not in NAMED_VIEW_FOCUS_SOURCES
        ):
            self._reveal_named_view_blank_canvas()
            return False
        if require_stable_view:
            if not self.plan_view.is_view_state_stable:
                return False
        elif not self.isVisible() or not self.plan_view.sceneRect().isValid():
            return False
        self._focus_on_named_view()
        return True

    def _on_page_geometry_ready(self) -> None:
        if self._is_closing:
            return
        self._initial_page_geometry_ready = True
        if self._show_timer and self._show_timer.isActive():
            self._show_timer.stop()
        if self._initial_show_requested and not self.isVisible():
            self._show_initial_window()

    def _on_page_loaded(self) -> None:
        if self._is_closing:
            return
        if self._show_timer and self._show_timer.isActive():
            self._show_timer.stop()
        if self._apply_named_view_focus_if_possible(require_stable_view=True):
            self._schedule_named_view_focus_after_resize()

    def _on_show_timeout(self) -> None:
        if self._is_closing:
            return
        if self._initial_show_requested and not self.isVisible():
            self.logger.warning("Page loading timeout - showing window anyway")
            self._show_initial_window()
        if self._apply_named_view_focus_if_possible(require_stable_view=True):
            self._schedule_named_view_focus_after_resize()
            return
        if self.view and self.view.target_named_view_uid:
            QtCore.QTimer.singleShot(0, self._focus_named_view_timeout_fallback)

    def _focus_named_view_timeout_fallback(self) -> None:
        if not isValid(self) or self._is_closing:
            return
        self._focus_on_named_view()
        self._reveal_named_view_blank_canvas()

    def _schedule_named_view_focus_after_resize(self) -> None:
        if (
            self._is_closing
            or not self.view
            or not self.view.target_named_view_uid
            or self._named_view_resize_focus_timer is None
        ):
            return
        self._pending_named_view_resize_focus = True
        self._named_view_resize_focus_timer.start(120)

    def _apply_named_view_focus_after_resize(self) -> None:
        if self._is_closing or not self._pending_named_view_resize_focus:
            return
        if not self.plan_view or not self.plan_view.is_view_state_stable:
            self._schedule_named_view_focus_after_resize()
            return
        self._pending_named_view_resize_focus = False
        self._focus_on_named_view()
        self._reveal_named_view_blank_canvas()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._pending_named_view_resize_focus:
            self._schedule_named_view_focus_after_resize()

    def _show_initial_window(self) -> None:
        if self.isVisible():
            return
        self._initial_show_requested = False
        geometry = self._initial_geometry
        if geometry and not geometry.isEmpty():
            self._restore_initial_geometry()
        if self._initial_show_fullscreen:
            self.showFullScreen()
            return
        if self._initial_show_maximized:
            self.showMaximized()
            return
        self.show()

    def set_access_state(self, access_state: PlanSurfaceAccessState) -> None:
        self._access_state = access_state
        if self._waiting_restores:
            QtCore.QTimer.singleShot(0, self._run_waiting_restores)
        self._clear_geometry_edit_refusal_on_access_change()
        if not access_state.can_edit_plan_items:
            self._release_geometry_edit_lease()
        if self._scale_combo is not None:
            self._scale_combo.setEnabled(access_state.can_edit_page_settings)
        self._refresh_annotation_tool_access()
        if self.plan_view:
            self.plan_view.set_selection_enabled(self._selection_enabled())
            active_placement_valid = bool(
                self.plan_view.annotation_place_type
                and access_state.can_continue_annotation_placement
            )
            if not active_placement_valid and (
                not self.plan_view.is_text_annotation_inline_edit_active()
                or not access_state.can_edit_annotation_text
            ):
                self.plan_view.set_editing_enabled(self._editing_enabled())
            self.plan_view.set_text_annotation_inline_edit_enabled(
                self._text_editing_enabled()
            )

    def apply_config_preferences(
        self,
        *,
        preferences: DetachedWindowPreferences,
    ) -> None:
        self._show_page_index = bool(preferences.show_page_index)
        self._show_sheet_number = bool(preferences.show_sheet_number)
        self._roping_selection_method = preferences.roping_selection_method
        self._inactive_object_color = preferences.inactive_object_color
        self._disable_high_resolution_images = bool(
            preferences.disable_high_resolution_images
        )
        self._intelligent_paste_enabled = bool(preferences.intelligent_paste_enabled)
        self._advanced_mouse_controls_enabled = bool(
            preferences.advanced_mouse_controls_enabled
        )
        self._default_auto_zoom_level = int(preferences.default_auto_zoom_level)
        self._use_full_window_crosshairs = bool(preferences.use_full_window_crosshairs)
        self._crosshair_color = preferences.crosshair_color
        self._crosshair_line_thickness = int(preferences.crosshair_line_thickness)
        self._mouse_unpressed_snap_angle = int(preferences.mouse_unpressed_snap_angle)
        self._mouse_pressed_snap_angle = int(preferences.mouse_pressed_snap_angle)
        self._snap_to_grid_enabled = bool(preferences.snap_to_grid_enabled)
        self._snap_to_grid_threshold_px = int(preferences.snap_to_grid_threshold_px)
        self._snap_to_pdf_lines_enabled = bool(preferences.snap_to_pdf_lines_enabled)
        self._snap_to_pdf_lines_threshold_px = int(
            preferences.snap_to_pdf_lines_threshold_px
        )
        self._snap_to_takeoffs_enabled = bool(preferences.snap_to_takeoffs_enabled)
        self._snap_to_takeoffs_threshold_px = int(
            preferences.snap_to_takeoffs_threshold_px
        )
        self._snap_to_right_angle_enabled = bool(
            preferences.snap_to_right_angle_enabled
        )
        self._snap_to_right_angle_threshold_px = int(
            preferences.snap_to_right_angle_threshold_px
        )
        self._page_combo.set_label_options(
            self._show_page_index,
            self._show_sheet_number,
        )
        if self.plan_view is None:
            return
        self.plan_view.set_roping_selection_method(self._roping_selection_method)
        self.plan_view.set_inactive_object_color(self._inactive_object_color)
        self.plan_view.set_disable_high_resolution_images(
            self._disable_high_resolution_images
        )
        self.plan_view.set_intelligent_paste_enabled(self._intelligent_paste_enabled)
        self.plan_view.set_advanced_mouse_controls_enabled(
            self._advanced_mouse_controls_enabled
        )
        self.plan_view.set_default_auto_zoom_level(self._default_auto_zoom_level)
        self.plan_view.set_full_window_crosshairs(
            self._use_full_window_crosshairs,
            self._crosshair_color,
            self._crosshair_line_thickness,
        )
        self.plan_view.set_mouse_snap_angles(
            self._mouse_unpressed_snap_angle,
            self._mouse_pressed_snap_angle,
        )
        self._apply_plan_view_snap_preferences()

    def _apply_plan_view_snap_preferences(self) -> None:
        if self.plan_view is None:
            return
        self.plan_view.set_snap_preferences(
            snap_to_grid_enabled=self._snap_to_grid_enabled,
            snap_to_grid_threshold_px=self._snap_to_grid_threshold_px,
            snap_to_pdf_lines_enabled=self._snap_to_pdf_lines_enabled,
            snap_to_pdf_lines_threshold_px=self._snap_to_pdf_lines_threshold_px,
            snap_to_takeoffs_enabled=self._snap_to_takeoffs_enabled,
            snap_to_takeoffs_threshold_px=self._snap_to_takeoffs_threshold_px,
            snap_to_right_angle_enabled=self._snap_to_right_angle_enabled,
            snap_to_right_angle_threshold_px=(self._snap_to_right_angle_threshold_px),
        )

    def _sync_current_page_takeoff_indicator(self) -> None:
        page = self.page_data.page if self.page_data else None
        if page is None or not page.uid:
            return
        if self._current_page_has_takeoffs():
            self._pages_with_takeoffs.add(page.uid)
        else:
            self._pages_with_takeoffs.discard(page.uid)

    def get_dropdown_popup_sizes(self) -> dict[str, list[int]]:
        prefix = self._config.dropdown_state_key
        sizes = {
            f"{prefix}_page": self._page_combo.get_popup_size(),
            f"{prefix}_named_views": self._named_view_combo.get_popup_size(),
        }
        if self._scale_combo is not None:
            sizes[f"{prefix}_scale"] = self._scale_combo.get_popup_size()
        return sizes

    def set_dropdown_popup_sizes(self, sizes: dict[str, list[int]]) -> None:
        prefix = self._config.dropdown_state_key
        self._page_combo.set_popup_size(sizes.get(f"{prefix}_page", []))
        self._named_view_combo.set_popup_size(sizes.get(f"{prefix}_named_views", []))
        if self._scale_combo is not None:
            self._scale_combo.set_popup_size(sizes.get(f"{prefix}_scale", []))

    def _get_db_path(self) -> str | None:
        return self._file_path

    def _uses_sql_mutation_queue(self) -> bool:
        db_path = self._get_db_path()
        return bool(
            db_path
            and self._project_write_svc is not None
            and self._project_write_svc.uses_sql_collaboration_mutations(db_path)
        )

    def prepare_for_authoritative_refresh(self) -> None:
        self._release_geometry_edit_lease()
        if self.plan_view is not None:
            self.plan_view.prepare_for_authoritative_refresh()

    def _release_geometry_edit_lease(self) -> None:
        handle = self._geometry_edit_lease_handle
        self._geometry_edit_lease_handle = None
        self._geometry_edit_lease_request_id = ""
        self._geometry_edit_lease_selection = set()
        self._geometry_edit_lease_holds = 0
        try:
            self._project_released_geometry_edit_lease()
        finally:
            if handle is not None and self._project_write_svc is not None:
                self._project_write_svc.end_plan_edit_lease(handle)

    def _project_released_geometry_edit_lease(self) -> None:
        if self.plan_view is None:
            return
        if self._uses_sql_mutation_queue():
            self.plan_view.set_geometry_edit_lease_pending(set())
            return
        self.plan_view.disable_geometry_edit_leasing()

    def _edit_lease_uids(self) -> set[str]:
        if self.plan_view is None:
            return set()
        return {str(uid) for uid in self.plan_view.edit_lease_uids() if uid}

    def _on_edit_lease_lost(self, loss: EditLeaseLoss) -> None:
        handle = self._geometry_edit_lease_handle
        if (
            handle is None
            or loss.database_id != handle.database_id
            or loss.runtime_generation != handle.runtime_generation
            or loss.draft_id != handle.draft_id
        ):
            return
        leased = frozenset(self._geometry_edit_lease_selection)
        self._geometry_edit_lease_handle = None
        self._geometry_edit_lease_request_id = ""
        self._geometry_edit_lease_selection.clear()
        self._geometry_edit_lease_holds = 0
        self._project_released_geometry_edit_lease()
        self._geometry_edit_lease_reclaim = (
            leased if leased and self._edit_lease_uids() == leased else frozenset()
        )

    def _on_collaboration_state_changed(
        self,
        database_id: str = "",
        state: str = "",
        message: str = "",
    ) -> None:
        bid_ref = self.view.bid_ref if self.view else None
        if (
            bid_ref is None
            or database_id != bid_ref.file_path
            or state != SynchronizationState.HEALTHY.value
        ):
            return
        reclaim = self._geometry_edit_lease_reclaim
        self._geometry_edit_lease_reclaim = frozenset()
        if (
            reclaim
            and self._geometry_edit_lease_handle is None
            and not self._geometry_edit_lease_request_id
            and self._edit_lease_uids() == reclaim
        ):
            self._on_geometry_edit_lease_requested(sorted(reclaim))

    def _settle_geometry_edit_lease(self, handle: EditLeaseHandle | None) -> None:
        if handle is None or handle is not self._geometry_edit_lease_handle:
            return
        self._geometry_edit_lease_holds = max(0, self._geometry_edit_lease_holds - 1)
        if self._geometry_edit_lease_holds:
            return
        selection = self._edit_lease_uids()
        if (
            selection
            and selection == self._geometry_edit_lease_selection
            and (self._editing_enabled())
        ):
            self.plan_view.set_geometry_edit_lease_granted(selection)
            return
        self._release_geometry_edit_lease()
        if selection:
            self._on_geometry_edit_lease_requested(sorted(selection))

    def _settle_property_edit_lease(
        self, held_lease: tuple[EditLeaseHandle | None, bool]
    ) -> None:
        handle, request_cancelled = held_lease
        self._settle_geometry_edit_lease(handle)
        if request_cancelled and not self._is_closing:
            self._on_geometry_edit_lease_requested(sorted(self._edit_lease_uids()))

    def _hold_geometry_edit_lease_for_annotations(
        self, bid_ref
    ) -> tuple[EditLeaseHandle | None, bool]:
        handle = self._geometry_edit_lease_handle
        if handle is None or handle.database_id != bid_ref.file_path:
            request_cancelled = bool(self._geometry_edit_lease_request_id)
            self._release_geometry_edit_lease()
            return None, request_cancelled
        self._geometry_edit_lease_holds += 1
        return handle, False

    def _settling_lease_after(self, complete, held_lease):
        window_ref = weakref.ref(self)
        settled = False

        def settling_complete(result: QueuedMutationResult) -> None:
            nonlocal settled
            try:
                complete(result)
            finally:
                window = window_ref()
                if (
                    not settled
                    and window is not None
                    and not window._sql_result_remains_pending(result)
                ):
                    settled = True
                    window._settle_property_edit_lease(held_lease)

        return settling_complete

    def set_resource_edit_check(
        self, check: Callable[[ResourceRef], bool] | None
    ) -> None:
        self._resource_edit_check = check

    def set_lock_holder_lookup(
        self, lookup: Callable[[ResourceRef], LockHolder | None] | None
    ) -> None:
        self._lock_holder_lookup = lookup

    def _plan_item_lock_message(self, uid: str) -> str:
        lookup = self._lock_holder_lookup
        bid_ref = self.view.bid_ref if self.view else None
        if lookup is None or bid_ref is None or not str(bid_ref.bid_uid).isdecimal():
            return ""
        for resource in self._plan_item_lock_resources(bid_ref, str(uid)):
            holder = lookup(resource)
            if holder is not None:
                return lock_holder_message(holder)
        return ""

    def _plan_item_lock_resources(self, bid_ref, uid: str) -> tuple[ResourceRef, ...]:
        annotation_resources, _dependencies = self._annotation_edit_resources(
            bid_ref, {uid}
        )
        takeoff_uids: set[str] = set()
        if self.plan_view.get_takeoff(uid) is not None:
            takeoff_uids = {
                uid,
                *(
                    str(takeoff.uid)
                    for takeoff in self.page_data.takeoffs
                    if takeoff is not None and str(takeoff.parent_uid or "") == uid
                ),
            }
        bid_value = int(bid_ref.bid_uid)
        return tuple(
            sorted(
                {
                    *annotation_resources,
                    *(
                        ResourceRef("takeoff", takeoff_uid, bid_value)
                        for takeoff_uid in takeoff_uids
                    ),
                }
            )
        )

    def _show_geometry_edit_refusal(
        self,
        selection: set[str],
        resources: tuple[ResourceRef, ...],
        message: str,
    ) -> None:
        refusal = (frozenset(selection), message)
        if refusal == self._geometry_edit_refusal:
            return
        self._geometry_edit_refusal = refusal
        self._geometry_edit_refused_resources = resources
        self.plan_view.set_geometry_edit_refused(True)
        self._render_status_notice()

    def _show_geometry_write_refusal(
        self,
        result: QueuedMutationResult,
        resources: tuple[ResourceRef, ...],
    ) -> None:
        selection = set(self.plan_view.get_selected_uids())
        if result.lock_holder is None or not result.message or not selection:
            self._notify_lost_edit(result, resources)
            return
        self._show_geometry_edit_refusal(selection, resources, result.message)

    def _clear_geometry_edit_refusal(self) -> None:
        if self._geometry_edit_refusal is None:
            return
        self._geometry_edit_refusal = None
        self._geometry_edit_refused_resources = ()
        self.plan_view.set_geometry_edit_refused(False)
        self._render_status_notice()

    def _notify_lost_edit(
        self, result: QueuedMutationResult, resources: Iterable[object]
    ) -> None:
        report_lost_edit(result, resources, self._show_unsaved_change)

    def tell_lost_change(
        self, result: QueuedMutationResult, resources: Iterable[object]
    ) -> None:
        if not self._show_lost_history_edit(result, resources, ""):
            publish_lost_edit(self.event_bus, result, resources)

    def _show_lost_history_edit(
        self, result: QueuedMutationResult, resources: Iterable[object], wording: str
    ) -> bool:
        if self._is_closing:
            return False
        report_lost_edit(result, resources, self._show_unsaved_change, wording)
        return True

    def _tell_refused_local_save(self, db_path: str, changes: list) -> None:
        self._notify_lost_edit(
            refused_local_save_result(db_path), [change[:2] for change in changes]
        )

    def save_or_reload(
        self,
        save: Callable[[], object],
        restore: Callable[[], None] | None = None,
        uncertain: object | None = None,
    ) -> object | None:
        def recover() -> None:
            recover_uncertain_save(
                self._get_db_path(),
                data_service=self._annotation_write_coordinator._data_svc,
                undo_service=self._undo_svc,
                write_service=self._project_write_svc,
                show=self._tell_uncertain_save,
                restore=restore,
            )

        return save_or_reload(save, recover, uncertain)

    def _tell_uncertain_save(self, message: str) -> None:
        if self._is_closing:
            self.event_bus.publish(
                AppEvents.STATUS_NOTICE, message=message, unsaved_change=True
            )
            return
        self._show_unsaved_change(message)

    def _push_local_history(
        self,
        undo: Callable[[], bool],
        redo: Callable[[], bool],
        *,
        annotation_targets: tuple[AnnotationHistoryTarget, ...],
        stores_positions: bool = True,
    ) -> None:
        bid_ref = self.view.bid_ref
        page_uids = {
            target.page_uid for target in annotation_targets if stores_positions
        }

        def refusal() -> QueuedMutationResult:
            pages = map(self._page_entity_for_uid, sorted(page_uids))
            return local_refusal_result(self._project_write_svc, bid_ref, pages)

        self._undo_svc.push_local(
            LocalHistoryAction(
                lambda: self.save_or_reload(undo, uncertain=True), refusal
            ),
            LocalHistoryAction(
                lambda: self.save_or_reload(redo, uncertain=True), refusal
            ),
            annotation_targets=annotation_targets,
        )

    def _show_unsaved_change(self, message: str) -> None:
        if self._unsaved_change_label is None:
            self._unsaved_change_label = UnsavedChangeLabel()
            self.statusBar().addPermanentWidget(self._unsaved_change_label)
        self._unsaved_change_label.add_notice(message)

    def _told_after_close(
        self,
        complete: Callable[[QueuedMutationResult], None],
        resources: Iterable[object],
    ) -> Callable[[QueuedMutationResult], None]:
        window_ref = weakref.ref(self)
        event_bus = self.event_bus
        lost = False

        def tell_after_close(result: QueuedMutationResult) -> None:
            nonlocal lost
            window = window_ref()
            if not lost and lost_edit_message(result):
                lost = True
                if window is None or window._is_closing:
                    publish_lost_edit(event_bus, result, resources)
            complete(result)

        return tell_after_close

    def _report_lock_refusal(
        self, message: str, reason: str, resources: Iterable[object]
    ) -> None:
        log_lock_refusal(message, reason, resources)
        self._show_lock_refusal_notice(message)

    def _show_lock_refusal_notice(self, message: str) -> None:
        if (
            message == self._lock_refusal_notice
            and self._lock_refusal_notice_timer.isActive()
        ):
            return
        self._lock_refusal_notice = message
        self._lock_refusal_notice_timer.start()
        self._render_status_notice()

    def _clear_lock_refusal_notice(self) -> None:
        self._lock_refusal_notice_timer.stop()
        if not self._lock_refusal_notice:
            return
        self._lock_refusal_notice = ""
        self._render_status_notice()

    def _render_status_notice(self) -> None:
        refusal = self._geometry_edit_refusal
        message = self._lock_refusal_notice or (refusal[1] if refusal else "")
        if message:
            self.statusBar().showMessage(message)
        else:
            self.statusBar().clearMessage()

    def _clear_geometry_edit_refusal_on_access_change(self) -> None:
        check = self._resource_edit_check
        if (
            self._geometry_edit_refusal is not None
            and check is not None
            and all(
                check(resource) for resource in self._geometry_edit_refused_resources
            )
        ):
            self._clear_geometry_edit_refusal()

    def _on_plan_item_selection_changed(self, selected_uids: list) -> None:
        selection = {str(uid) for uid in selected_uids if uid}
        if selection != self._geometry_edit_lease_reclaim:
            self._geometry_edit_lease_reclaim = frozenset()
        refusal = self._geometry_edit_refusal
        if refusal is not None and selection != refusal[0]:
            self._clear_geometry_edit_refusal()
        if self._geometry_edit_lease_holds:
            return
        if (
            self._geometry_edit_lease_selection
            and selection != self._geometry_edit_lease_selection
        ):
            self._release_geometry_edit_lease()

    def _annotation_edit_resources(
        self, bid_ref, selected_uids: set[str]
    ) -> tuple[tuple[ResourceRef, ...], tuple[ResourceRef, ...]]:
        bid_value = int(bid_ref.bid_uid)
        annotations = [
            annotation
            for annotation in (
                self.plan_view.get_annotation(uid) for uid in sorted(selected_uids)
            )
            if annotation is not None
        ]
        resources = tuple(
            sorted(
                {
                    ResourceRef(
                        "annotation",
                        f"{annotation.annotation_type}/{annotation.uid}",
                        bid_value,
                    )
                    for annotation in annotations
                }
            )
        )
        dependencies = tuple(
            sorted(
                {
                    *(
                        ResourceRef("page", str(annotation.page_uid), bid_value)
                        for annotation in annotations
                        if annotation.page_uid
                    ),
                    *(
                        ResourceRef("layer", str(annotation.layer_uid), bid_value)
                        for annotation in annotations
                        if annotation.layer_uid
                    ),
                }
            )
        )
        return resources, dependencies

    def _refuse_takeoff_text_toolbar(self, selection: set[str]) -> None:
        takeoff_uids = {
            uid for uid in selection if self.plan_view.get_annotation(uid) is None
        }
        if takeoff_uids:
            self.plan_view.refuse_edit_lease(takeoff_uids)

    def _on_geometry_edit_lease_requested(self, selected_uids: list) -> None:
        selection = {str(uid) for uid in selected_uids if uid}
        if not self._uses_sql_mutation_queue():
            self._refuse_takeoff_text_toolbar(selection)
        if (
            self._geometry_edit_lease_holds
            and selection != self._geometry_edit_lease_selection
        ):
            return
        bid_ref = self.view.bid_ref if self.view else None
        if (
            not selection
            or bid_ref is None
            or not self._editing_enabled()
            or not self._uses_sql_mutation_queue()
        ):
            self._release_geometry_edit_lease()
            return
        resources, dependencies = self._annotation_edit_resources(
            bid_ref,
            selection,
        )
        if not resources:
            self._release_geometry_edit_lease()
            return
        handle = self._geometry_edit_lease_handle
        if (
            handle is not None
            and handle.resources == resources
            and handle.dependency_resources == dependencies
        ):
            self._geometry_edit_lease_selection = selection
            self.plan_view.set_geometry_edit_lease_granted(selection)
            return
        if (
            self._geometry_edit_lease_request_id
            and self._geometry_edit_lease_selection == selection
        ):
            return
        self._release_geometry_edit_lease()
        request_id = str(uuid.uuid4())
        self._geometry_edit_lease_request_id = request_id
        self._geometry_edit_lease_selection = selection
        self.plan_view.set_geometry_edit_lease_pending(selection)
        page_uids = tuple(
            resource.resource_id
            for resource in dependencies
            if resource.resource_type == "page"
        )
        page_identities = self._capture_page_identities(page_uids)
        window_ref = weakref.ref(self)
        write_service = self._project_write_svc

        def resolved(result) -> None:
            window = window_ref()
            if window is None or window._is_closing:
                if result.handle is not None:
                    write_service.end_plan_edit_lease(result.handle)
                return
            if window._geometry_edit_lease_request_id != request_id:
                if result.handle is not None:
                    window._project_write_svc.end_plan_edit_lease(result.handle)
                return
            window._geometry_edit_lease_request_id = ""
            current_selection = window._edit_lease_uids()
            if (
                not result.granted
                or current_selection != selection
                or not window._editing_enabled()
                or not window._annotation_context_is_current(
                    bid_ref,
                    page_uids,
                    page_identities,
                )
            ):
                if result.handle is not None:
                    window._project_write_svc.end_plan_edit_lease(result.handle)
                refused_by_holder = (
                    not result.granted
                    and bool(result.message)
                    and current_selection == selection
                )
                window._geometry_edit_lease_selection.clear()
                window.plan_view.set_geometry_edit_lease_pending(set())
                if refused_by_holder:
                    window.plan_view.refuse_edit_lease(current_selection)
                    window._report_lock_refusal(
                        result.message, EDIT_LEASE_REFUSED, resources
                    )
                return
            window._clear_geometry_edit_refusal()
            window._geometry_edit_lease_handle = result.handle
            window.plan_view.set_geometry_edit_lease_granted(selection)

        self._project_write_svc.request_plan_edit_lease(
            bid_ref.file_path,
            resources,
            dependencies,
            resolved,
            operation_id=request_id,
            owning_surface="detached-plan",
        )

    @staticmethod
    def _sql_result_remains_pending(result: QueuedMutationResult) -> bool:
        return result.outcome_status in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }

    def _sql_completion_was_applied(self, result: QueuedMutationResult) -> bool:
        return bool(
            result.outcome_status == MutationOutcomeStatus.COMMITTED
            and result.operation_id in self._completed_sql_mutation_ids
        )

    def _mark_sql_completion_applied(self, result: QueuedMutationResult) -> None:
        if result.outcome_status == MutationOutcomeStatus.COMMITTED:
            self._completed_sql_mutation_ids.add(result.operation_id)

    def _unwind_failed_submission(
        self,
        complete: Callable[[QueuedMutationResult], None],
        database_id: str,
        error: Exception,
        *,
        history_token=None,
    ) -> None:
        def finish_token() -> None:
            if self._undo_svc.is_forward_mutation_current(history_token):
                self._undo_svc.finish_forward_mutation(history_token)

        steps = [
            lambda: complete(
                replace(
                    queue_submission_failure_result(database_id, error),
                    message=queued_change_failure_message(error),
                )
            )
        ]
        if self._undo_svc is not None:
            steps.append(finish_token)
        run_every_step(self.logger, steps)

    def _settle_refused_edit(self, history_token, *steps: Callable[[], object]) -> None:
        def finish_token() -> None:
            if self._undo_svc is not None:
                self._undo_svc.finish_forward_mutation(history_token)

        run_every_step(self.logger, (*steps, finish_token))

    def _sql_edit_preparation(
        self, database_id: str, restore: Callable[[], None] | None = None
    ) -> PlanEditPreparation:
        return PlanEditPreparation(
            self.logger,
            lambda: self._notify_lost_edit(refused_local_save_result(database_id), ()),
            restore,
        )

    def _mark_annotation_items_pending(
        self,
        preparation: PlanEditPreparation,
        bid_ref,
        annotation_identities: set[tuple[str, str]],
    ) -> None:
        selected = set(self.plan_view.get_selected_uids())
        preparation.on_failure(lambda: self.plan_view.set_selected_uids(selected))
        preparation.on_failure(
            lambda: self._set_annotation_items_pending(
                bid_ref, annotation_identities, False
            )
        )
        self._set_annotation_items_pending(bid_ref, annotation_identities, True)

    def _set_annotation_items_pending(
        self,
        bid_ref,
        annotation_identities: set[tuple[str, str]],
        pending: bool,
    ) -> None:
        self._annotation_edit_saves.track(
            self._edit_context(bid_ref), annotation_identities, pending
        )
        self._show_annotation_saves()

    @staticmethod
    def _edit_context(bid_ref) -> tuple[str, str]:
        return (str(bid_ref.file_path), str(bid_ref.bid_uid))

    def _show_annotation_saves(self) -> None:
        if self.plan_view is None:
            return
        active_ref = self.view.bid_ref if self.view is not None else None
        active_context = (
            self._edit_context(active_ref) if active_ref is not None else ("", "")
        )
        saves = self._annotation_edit_saves
        self.plan_view.set_pending_mutation_uids(
            self._annotation_keys_for_identities(saves.pending(active_context))
        )

    def _begin_annotation_restore(
        self, preparation: PlanEditPreparation, bid_ref, kind: str, changes: list
    ) -> PlanEditSave:
        save = self._annotation_restore_saves.begin_changes(
            bid_ref, {kind: changes}, self._plan_items(bid_ref)
        )
        preparation.on_failure(self._keep_unanswered_edits_shown)
        preparation.on_failure(lambda: save.finish(False, no_plan_items))
        self._keep_unanswered_edits_shown()
        return save

    def _replay_completion(
        self, done, bid_ref, values_by_kind: dict[str, list]
    ) -> Callable[[QueuedMutationResult], None]:
        return replay_completion(
            done,
            self._annotation_restore_saves.begin_replay(
                bid_ref, values_by_kind, self._plan_items(bid_ref)
            ),
        )

    def _plan_items(self, bid_ref) -> PlanItems:
        if self.plan_view is None:
            return no_plan_items
        find = self._annotation_write_coordinator.plan_items
        plan_view = self.plan_view
        return lambda keys: find(bid_ref, plan_view, keys)

    def _closed_window_settlement(self, bid_ref) -> Callable[..., None]:
        find = self._annotation_write_coordinator.plan_items

        def settle(
            window: DetachedPageViewWindow | None,
            save: PlanEditSave,
            result: QueuedMutationResult,
            history_token,
        ) -> None:
            if window is not None and window._undo_svc is not None:
                window._undo_svc.finish_forward_mutation(history_token)
            if DetachedPageViewWindow._sql_result_remains_pending(result):
                return
            committed = result.outcome_status == MutationOutcomeStatus.COMMITTED
            save.answer(committed)
            save.finish(committed, lambda keys: find(bid_ref, ClosedPlan, keys))

        return settle

    def _keep_unanswered_edits_shown(self) -> None:
        if self.plan_view is None:
            return
        bid_ref = self.view.bid_ref if self.view is not None else None
        self.plan_view.set_newer_local_edit_uids(
            self._annotation_keys_for_identities(
                (str(uid), str(annotation_type))
                for _kind, uid, annotation_type in (
                    self._annotation_restore_saves.pending(bid_ref)
                )
            )
        )

    def _restorable_changes(
        self, bid_ref, page_context, kind: str, due: list[tuple], waited: bool
    ) -> list[tuple]:
        page_uids, page_identities = page_context
        if not self._editing_enabled() or not self._annotation_context_is_current(
            bid_ref, page_uids
        ):
            return []
        always = not waited and self._page_identities_are_current(
            page_uids, page_identities
        )
        return [
            change
            for change in due
            if always or self.plan_view.shows_plan_change(kind, change)
        ]

    def _restore_annotation_changes(
        self,
        bid_ref,
        page_context,
        property_kind: str,
        finish: Callable[[], dict[str, list[tuple]]],
        apply: Callable[[list], None],
    ) -> None:
        def put_back(waited: bool) -> None:
            for kind, changes in finish().items():
                due = self._restorable_changes(
                    bid_ref, page_context, kind, changes, waited
                )
                if due and kind == property_kind:
                    apply(due)
                elif due:
                    self.plan_view.restore_annotation_text_properties(due)

        def restore(waited: bool) -> None:
            run_every_step(
                self.logger,
                (lambda: put_back(waited), self._keep_unanswered_edits_shown),
            )

        self._restore_after_interaction(restore)

    def _restore_after_interaction(self, restore: Callable[[bool], None]) -> None:
        if not self._access_state.interaction_active:
            restore(False)
            return
        self._waiting_restores = (*self._waiting_restores, restore)

    def _run_waiting_restores(self) -> None:
        if self._is_closing or self._access_state.interaction_active:
            return
        waiting, self._waiting_restores = self._waiting_restores, ()
        run_every_step(self.logger, (partial(restore, True) for restore in waiting))

    def _annotation_keys_for_identities(self, identities) -> set[str]:
        if self.plan_view is None:
            return set()
        return set(self.plan_view.find_annotation_keys_by_uid_type(set(identities)))

    def _annotation_page_uids_for_keys(self, keys: set[str]) -> tuple[str, ...]:
        if self.plan_view is None:
            return ()
        return tuple(
            dict.fromkeys(
                str(annotation.page_uid)
                for annotation in (
                    self.plan_view.get_annotation(key) for key in sorted(keys)
                )
                if annotation is not None and annotation.page_uid
            )
        )

    def _page_entity_for_uid(self, page_uid: str):
        if self.page_data is None:
            return None
        pages = []
        if self.page_data.page is not None:
            pages.append(self.page_data.page)
        pages.extend(self.page_data.ordered_pages)
        return next(
            (page for page in pages if str(page.uid) == str(page_uid)),
            None,
        )

    def _capture_page_identities(
        self,
        page_uids: tuple[str, ...],
    ) -> tuple[tuple[str, object], ...]:
        identities = []
        for page_uid in dict.fromkeys(str(uid) for uid in page_uids):
            page = self._page_entity_for_uid(page_uid)
            if page is not None:
                identities.append((page_uid, page))
        return tuple(identities)

    def _page_identities_are_current(
        self,
        page_uids: tuple[str, ...],
        page_identities: tuple[tuple[str, object], ...],
    ) -> bool:
        expected_uids = tuple(dict.fromkeys(str(uid) for uid in page_uids))
        return bool(
            len(page_identities) == len(expected_uids)
            and all(
                self._page_entity_for_uid(page_uid) is page
                for page_uid, page in page_identities
            )
        )

    def _annotation_context_is_current(
        self,
        bid_ref,
        page_uids: tuple[str, ...],
        page_identities: tuple[tuple[str, object], ...] | None = None,
    ) -> bool:
        return bool(
            self.view is not None
            and self.view.bid_ref == bid_ref
            and self.plan_view is not None
            and (
                page_identities is None
                or self._page_identities_are_current(page_uids, page_identities)
            )
            and (
                not page_uids or str(self.plan_view.current_page_uid or "") in page_uids
            )
        )

    def _history_selection_owner(
        self, bid_ref, page_uids: tuple[str, ...]
    ) -> Callable[[], bool]:
        page_uids = tuple(dict.fromkeys(str(uid) for uid in page_uids))
        page_identities = self._capture_page_identities(page_uids)
        return lambda: self._annotation_context_is_current(
            bid_ref,
            page_uids,
            page_identities,
        )

    def _drawn_position(
        self, page_uid: str, position: list, annotation_type: str
    ) -> list:
        scales = self._annotation_write_coordinator.capture_page_scales((page_uid,))
        return self.plan_view.drawn_position_at_scale(
            page_uid, position, scales[str(page_uid)], annotation_type
        )

    def _drawn_specs_at_project_scale(
        self, specs: list[InsertAnnotationSpec]
    ) -> list[InsertAnnotationSpec]:
        return [
            replace(
                deepcopy(spec),
                position=self._drawn_position(
                    spec.page_uid, spec.position, spec.annotation_type
                ),
            )
            for spec in specs
        ]

    def _shown_item_at_project_scale(self, annotation):
        if not annotation.page_uid:
            return annotation
        position = self._drawn_position(
            annotation.page_uid, annotation.position, annotation.annotation_type
        )
        if position == list(annotation.position):
            return annotation
        return replace(annotation, position=position)

    def _item_page_scales(self, annotations: list) -> dict[str, PageScale]:
        return self._annotation_write_coordinator.capture_page_scales(
            {
                str(annotation.page_uid)
                for annotation in annotations
                if annotation.page_uid
            }
        )

    def _queue_sql_annotation_geometry(self, db_path: str, ann_changes: list) -> None:
        bid_ref = self.view.bid_ref if self.view else None
        if bid_ref is None:
            return
        with self._sql_edit_preparation(
            db_path, lambda: self.plan_view.restore_flushed_positions([], ann_changes)
        ) as preparation:
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            page_uid = self.plan_view.current_page_uid
            new_changes = [
                (
                    str(uid),
                    str(annotation_type),
                    self._drawn_position(page_uid, new_position, annotation_type),
                )
                for uid, annotation_type, _old_position, new_position in ann_changes
            ]
            identities = {
                (uid, annotation_type)
                for uid, annotation_type, _position in new_changes
            }
            keys = self._annotation_keys_for_identities(identities)
            page_uids = self._annotation_page_uids_for_keys(keys)
            page_identities = self._capture_page_identities(page_uids)
            captured_scales = self._annotation_write_coordinator.capture_page_scales(
                page_uids
            )
            resources, dependencies = self._annotation_edit_resources(bid_ref, keys)
            edit_lease_handle = self._claim_geometry_edit_lease(
                preparation, resources, dependencies
            )
            self._mark_annotation_items_pending(preparation, bid_ref, identities)
            save = self._begin_annotation_restore(
                preparation, bid_ref, "annotation_position", ann_changes
            )
            settle_closed = self._closed_window_settlement(bid_ref)
            selection_revision = self.plan_view.begin_deferred_selection()
        if preparation.failed:
            return
        window_ref = weakref.ref(self)

        def clear_marks(window) -> None:
            window._set_annotation_items_pending(bid_ref, identities, False)

        def restore_selection(window) -> None:
            if (
                window._annotation_context_is_current(
                    bid_ref, page_uids, page_identities
                )
                and window.plan_view.selection_revision == selection_revision
            ):
                window.plan_view.set_selected_uids(
                    window._annotation_keys_for_identities(identities)
                )

        def restore_changes(window, committed: bool) -> None:
            window._restore_annotation_changes(
                bid_ref,
                (page_uids, page_identities),
                "annotation_position",
                lambda: save.finish(committed, window._plan_items(bid_ref)),
                lambda due: window.plan_view.restore_flushed_positions([], due),
            )

        def complete(result: QueuedMutationResult) -> None:
            window = window_ref()
            if window is None or window._is_closing:
                settle_closed(window, save, result, history_token)
                return
            if window._sql_completion_was_applied(result):
                return
            if window._sql_result_remains_pending(result):
                return
            committed = result.outcome_status == MutationOutcomeStatus.COMMITTED
            old_changes = save.answer(committed)
            if not committed:
                window._settle_refused_edit(
                    history_token,
                    lambda: clear_marks(window),
                    lambda: restore_changes(window, False),
                    lambda: window._editing_enabled() and restore_selection(window),
                    lambda: window._show_geometry_write_refusal(result, resources),
                )
                return
            clear_marks(window)
            restore_changes(window, True)
            restore_selection(window)
            if (
                window._page_identities_are_current(page_uids, page_identities)
                and window._undo_svc is not None
                and window._undo_svc.is_forward_mutation_current(history_token)
            ):
                window._push_sql_annotation_geometry_history(
                    bid_ref,
                    old_changes.get("annotation_position", []),
                    new_changes,
                    page_uids,
                    captured_scales=captured_scales,
                )
                if window._undo_svc is not None:
                    window._undo_svc.bind_latest_history_to_forward_mutation(
                        history_token
                    )
            window._mark_sql_completion_applied(result)
            if window._undo_svc is not None:
                window._undo_svc.finish_forward_mutation(history_token)

        complete = self._settling_geometry_completion(
            self._told_after_close(complete, resources),
            window_ref,
            edit_lease_handle,
        )
        try:
            self._project_write_svc.queue_plan_geometry(
                db_path,
                bid_ref.bid_uid,
                complete,
                annotation_positions=new_changes,
                page_uids=page_uids,
                dependency_resources=dependencies,
                owning_surface="detached-plan",
                edit_lease_handle=edit_lease_handle,
            )
        except ActiveBidLockedError:
            self.logger.warning(
                "SQL annotation geometry blocked: the active bid is locked"
            )
            complete(locked_bid_refusal_result(db_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete, db_path, error, history_token=history_token
            )
            raise

    @staticmethod
    def _settling_geometry_completion(complete, window_ref, edit_lease_handle):
        settled = False

        def settle_after(result: QueuedMutationResult) -> None:
            nonlocal settled
            terminal = result.outcome_status not in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }
            try:
                complete(result)
            finally:
                window = window_ref()
                if terminal and not settled and window is not None:
                    settled = True
                    window._settle_geometry_edit_lease(edit_lease_handle)

        return settle_after

    def _claim_geometry_edit_lease(self, preparation, resources, dependencies):
        edit_lease_handle = self._geometry_edit_lease_handle
        if edit_lease_handle is not None and (
            edit_lease_handle.resources != resources
            or edit_lease_handle.dependency_resources != dependencies
        ):
            self._release_geometry_edit_lease()
            edit_lease_handle = None
        elif edit_lease_handle is not None:
            self._geometry_edit_lease_holds += 1
        preparation.on_failure(
            lambda: self._settle_geometry_edit_lease(edit_lease_handle)
        )
        return edit_lease_handle

    def _push_sql_annotation_geometry_history(
        self,
        bid_ref,
        old_changes: list,
        new_changes: list,
        page_uids: tuple[str, ...],
        *,
        captured_scales=None,
    ) -> None:
        if self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.capture_history(
            bid_ref, old_changes, self._undo_svc, captured_scales=captured_scales
        )

        def submit(done, updates: list) -> None:
            updates = history.positions(updates)
            call_done = self._replay_completion(
                done, bid_ref, {"annotation_position": updates}
            )
            self._project_write_svc.queue_plan_geometry(
                bid_ref.file_path,
                bid_ref.bid_uid,
                call_done,
                annotation_positions=updates,
                page_uids=page_uids,
                owning_surface="detached-plan",
            )

        self._undo_svc.push_for_bid(
            bid_ref,
            lambda done: submit(done, old_changes),
            lambda done: submit(done, new_changes),
            annotation_targets=tuple(history.targets.values()),
        )

    def _queue_sql_annotation_properties(
        self,
        db_path: str,
        property_kind: str,
        changes: list,
        restore: Callable[[list], None],
    ) -> None:
        bid_ref = self.view.bid_ref if self.view else None
        if bid_ref is None:
            return
        with self._sql_edit_preparation(
            db_path, lambda: restore(changes)
        ) as preparation:
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            new_updates = [
                (str(uid), str(annotation_type), dict(new_value))
                for uid, annotation_type, _old_value, new_value in changes
            ]
            identities = {
                (uid, annotation_type)
                for uid, annotation_type, _properties in new_updates
            }
            held_lease = self._hold_geometry_edit_lease_for_annotations(bid_ref)
            preparation.on_failure(lambda: self._settle_property_edit_lease(held_lease))
            keys = self._annotation_keys_for_identities(identities)
            page_uids = self._annotation_page_uids_for_keys(keys)
            page_identities = self._capture_page_identities(page_uids)
            self._mark_annotation_items_pending(preparation, bid_ref, identities)
            selection_revision = self.plan_view.begin_deferred_selection()
            save = self._begin_annotation_restore(
                preparation, bid_ref, property_kind, changes
            )
            settle_closed = self._closed_window_settlement(bid_ref)
        if preparation.failed:
            return
        window_ref = weakref.ref(self)

        def clear_marks(window) -> None:
            window._set_annotation_items_pending(bid_ref, identities, False)

        def restore_selection(window) -> None:
            if (
                window._annotation_context_is_current(
                    bid_ref, page_uids, page_identities
                )
                and window.plan_view.selection_revision == selection_revision
            ):
                window.plan_view.set_selected_uids(
                    window._annotation_keys_for_identities(identities)
                )

        def restore_changes(window, committed: bool) -> None:
            window._restore_annotation_changes(
                bid_ref,
                (page_uids, page_identities),
                property_kind,
                lambda: save.finish(committed, window._plan_items(bid_ref)),
                restore,
            )

        def complete(result: QueuedMutationResult) -> None:
            window = window_ref()
            if window is None or window._is_closing:
                settle_closed(window, save, result, history_token)
                return
            if window._sql_completion_was_applied(result):
                return
            if window._sql_result_remains_pending(result):
                return
            committed = result.outcome_status == MutationOutcomeStatus.COMMITTED
            old_updates = save.answer(committed).get(property_kind, [])
            if not committed:
                window._settle_refused_edit(
                    history_token,
                    lambda: clear_marks(window),
                    lambda: restore_changes(window, False),
                    lambda: window._notify_lost_edit(result, identities),
                    lambda: window._editing_enabled() and restore_selection(window),
                )
                return
            clear_marks(window)
            restore_changes(window, True)
            restore_selection(window)
            if (
                window._page_identities_are_current(page_uids, page_identities)
                and window._undo_svc is not None
                and window._undo_svc.is_forward_mutation_current(history_token)
            ):
                window._push_sql_annotation_property_history(
                    bid_ref,
                    property_kind,
                    old_updates,
                    new_updates,
                    page_uids,
                )
                if window._undo_svc is not None:
                    window._undo_svc.bind_latest_history_to_forward_mutation(
                        history_token
                    )
            window._mark_sql_completion_applied(result)
            if window._undo_svc is not None:
                window._undo_svc.finish_forward_mutation(history_token)

        complete = self._settling_lease_after(
            self._told_after_close(complete, identities), held_lease
        )
        try:
            self._project_write_svc.queue_plan_properties(
                db_path,
                bid_ref.bid_uid,
                property_kind,
                new_updates,
                complete,
                page_uids=page_uids,
                owning_surface="detached-plan",
            )
        except ActiveBidLockedError:
            self.logger.warning(
                "SQL annotation properties blocked: the active bid is locked"
            )
            complete(locked_bid_refusal_result(db_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete, db_path, error, history_token=history_token
            )
            raise

    def _push_sql_annotation_property_history(
        self,
        bid_ref,
        property_kind: str,
        old_updates: list,
        new_updates: list,
        page_uids: tuple[str, ...],
    ) -> None:
        if not old_updates or self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.capture_history(
            bid_ref, old_updates, self._undo_svc
        )

        def submit(done, updates: list) -> None:
            updates = history.updates(updates)
            call_done = self._replay_completion(done, bid_ref, {property_kind: updates})
            self._project_write_svc.queue_plan_properties(
                bid_ref.file_path,
                bid_ref.bid_uid,
                property_kind,
                updates,
                call_done,
                page_uids=page_uids,
                owning_surface="detached-plan",
            )

        self._undo_svc.push_for_bid(
            bid_ref,
            lambda done: submit(done, old_updates),
            lambda done: submit(done, new_updates),
            annotation_targets=tuple(history.targets.values()),
        )

    @staticmethod
    def _created_annotation_uid_map(
        result: QueuedMutationResult,
    ) -> dict[str, str]:
        authoritative = result.authoritative_result
        if authoritative is None:
            raise committed_paste_is_missing_authoritative_uid()
        maps = {name: dict(values) for name, values in authoritative.created_uid_maps}
        return maps.get("annotations", {})

    def _queue_sql_annotation_insert(
        self,
        bid_ref,
        specs: list[InsertAnnotationSpec],
        *,
        source_uids: list[str] | None = None,
        source_anchor=None,
        pasted_anchor=None,
        reactivate_annotation_type: str | None = None,
    ) -> None:
        if not specs or self._refuse_unstorable_text(specs):
            return
        with self._sql_edit_preparation(bid_ref.file_path) as preparation:
            specs = self._drawn_specs_at_project_scale(specs)
            self._annotation_write_coordinator.apply_default_annotation_layer(
                bid_ref, specs
            )
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            sources = tuple(
                source_uids
                or (
                    annotation_resource_id(
                        spec.annotation_type,
                        f"detached-{uuid.uuid4()}",
                    )
                    for spec in specs
                )
            )
            payload = PlanItemsPastePayload(
                source_bid_uid=str(bid_ref.bid_uid),
                destination_bid_uid=str(bid_ref.bid_uid),
                annotation_source_uids=sources,
                annotation_specs=tuple(specs),
            )
            page_uids = tuple(dict.fromkeys(str(spec.page_uid) for spec in specs))
            page_identities = self._capture_page_identities(page_uids)
            captured_scales = self._annotation_write_coordinator.capture_page_scales(
                page_uids
            )
            selection_revision = self.plan_view.begin_deferred_selection()
            tool_revision = self.plan_view.tool_revision
        if preparation.failed:
            return
        window_ref = weakref.ref(self)

        def complete(result: QueuedMutationResult) -> None:
            window = window_ref()
            if window is None:
                return
            if window._is_closing:
                if window._undo_svc is not None:
                    window._undo_svc.finish_forward_mutation(history_token)
                return
            if window._sql_completion_was_applied(result):
                return
            if window._sql_result_remains_pending(result):
                return
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                window._settle_refused_edit(
                    history_token, lambda: window._notify_lost_edit(result, page_uids)
                )
                return
            uid_map = window._created_annotation_uid_map(result)
            annotation_type_by_source = {
                source_uid: spec.annotation_type
                for source_uid, spec in zip(sources, specs, strict=False)
            }
            identities = {
                (uid, annotation_type_by_source[source_uid])
                for source_uid, uid in uid_map.items()
            }
            keys = window._annotation_keys_for_identities(identities)
            context_is_current = window._annotation_context_is_current(
                bid_ref,
                page_uids,
                page_identities,
            )
            selection_is_current = (
                window.plan_view.selection_revision == selection_revision
            )
            if keys and context_is_current and selection_is_current:
                window.plan_view.set_selected_uids(keys)
                if source_anchor:
                    window.plan_view.mark_intelligent_paste_drag_pending(
                        sorted(keys),
                        source_anchor,
                        pasted_anchor_ost=pasted_anchor,
                    )
            if (
                reactivate_annotation_type
                and context_is_current
                and selection_is_current
                and window.plan_view.tool_revision == tool_revision
            ):
                window.plan_view.activate_annotation_placement(
                    reactivate_annotation_type
                )
            if (
                window._page_identities_are_current(page_uids, page_identities)
                and window._undo_svc is not None
                and window._undo_svc.is_forward_mutation_current(history_token)
            ):
                window._push_sql_annotation_insert_history(
                    bid_ref,
                    payload,
                    uid_map,
                    captured_scales=captured_scales,
                )
                if window._undo_svc is not None:
                    window._undo_svc.bind_latest_history_to_forward_mutation(
                        history_token
                    )
            window._mark_sql_completion_applied(result)
            if window._undo_svc is not None:
                window._undo_svc.finish_forward_mutation(history_token)

        complete = self._told_after_close(complete, page_uids)
        try:
            self._project_write_svc.queue_plan_items_paste(
                bid_ref.file_path,
                payload,
                complete,
                owning_surface="detached-plan",
            )
        except ActiveBidLockedError:
            self.logger.warning(
                "SQL annotation insert blocked: the active bid is locked"
            )
            complete(locked_bid_refusal_result(bid_ref.file_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete, bid_ref.file_path, error, history_token=history_token
            )
            raise

    def _push_sql_annotation_insert_history(
        self,
        bid_ref,
        payload: PlanItemsPastePayload,
        uid_map: dict[str, str],
        *,
        captured_scales=None,
    ) -> None:
        if self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.history_from_specs(
            bid_ref,
            payload.annotation_specs,
            [uid_map[source] for source in payload.annotation_source_uids],
            self._undo_svc,
            captured_scales=captured_scales,
            source_uids=payload.annotation_source_uids,
        )
        self._push_sql_annotation_lifetime_history(
            bid_ref, payload, history, deleted=False
        )

    def _push_sql_annotation_lifetime_history(
        self, bid_ref, payload, history, *, deleted
    ):
        page_uids = tuple(
            dict.fromkeys(spec.page_uid for spec in payload.annotation_specs)
        )
        annotation_writes = self._annotation_write_coordinator

        def delete_submit(done):
            keys = history.target_keys()

            def completed(result):
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    history.suspend()
                done(result)

            self._project_write_svc.queue_plan_items_delete(
                bid_ref.file_path,
                bid_ref.bid_uid,
                [],
                keys,
                completed,
                page_uids=page_uids,
                owning_surface="detached-plan",
            )

        def restore_submit(done):
            def completed(result):
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    uid_map = self._created_annotation_uid_map(result)
                    history.rebind(
                        [uid_map[source] for source in payload.annotation_source_uids]
                    )
                    annotation_writes.tell_restore_changes(result.authoritative_result)
                done(result)

            self._project_write_svc.queue_plan_items_paste(
                bid_ref.file_path,
                replace(
                    payload,
                    annotation_specs=tuple(history.specs(payload.annotation_specs)),
                ),
                completed,
                owning_surface="detached-plan",
            )

        restore_submit = self._refuse_when_history_view_unavailable(restore_submit)
        self._undo_svc.push_for_bid(
            bid_ref,
            restore_submit if deleted else delete_submit,
            delete_submit if deleted else restore_submit,
            annotation_targets=history.history_targets(),
        )

    def _queue_sql_annotation_delete(
        self,
        bid_ref,
        saved_annotations: list,
        skipped_selection_keys: set[str],
        requested_annotation_identities: set[tuple[str, str]],
        *,
        page_scales: dict[str, PageScale] | None = None,
    ) -> None:
        with self._sql_edit_preparation(bid_ref.file_path) as preparation:
            saved_annotations = deepcopy(saved_annotations)
            settle_deleted = self._annotation_restore_saves.deleted_items_settlement(
                bid_ref, saved_annotations, self._plan_items(bid_ref)
            )
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            identities = [
                (str(annotation.uid), str(annotation.annotation_type))
                for annotation in saved_annotations
            ]
            skipped_annotation_identities = {
                identity
                for identity in requested_annotation_identities
                if self._annotation_keys_for_identities({identity}).intersection(
                    skipped_selection_keys
                )
            }
            pending_identities = set(identities)
            page_uids = tuple(
                dict.fromkeys(
                    str(annotation.page_uid)
                    for annotation in saved_annotations
                    if annotation.page_uid
                )
            )
            page_identities = self._capture_page_identities(page_uids)
            captured_scales = (
                self._annotation_write_coordinator.capture_page_scales(page_uids)
                if page_scales is None
                else page_scales
            )
            self._mark_annotation_items_pending(
                preparation, bid_ref, pending_identities
            )
            self.plan_view.set_selected_uids(set(skipped_selection_keys))
            selection_revision = self.plan_view.begin_deferred_selection()
        if preparation.failed:
            return
        history_service = self._undo_svc
        window_ref = weakref.ref(self)

        def clear_marks(window) -> None:
            window._set_annotation_items_pending(bid_ref, pending_identities, False)

        def restore_selection(window, selected) -> None:
            if (
                window._annotation_context_is_current(
                    bid_ref, page_uids, page_identities
                )
                and window.plan_view.selection_revision == selection_revision
            ):
                window.plan_view.set_selected_uids(
                    window._annotation_keys_for_identities(selected)
                )

        def complete(result: QueuedMutationResult) -> None:
            window = window_ref()
            if window is None or window._is_closing:
                if history_service is not None:
                    if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                        history_service.notify_annotation_deletion(
                            bid_ref,
                            {
                                (
                                    str(item.page_uid),
                                    item.annotation_type,
                                    str(item.uid),
                                )
                                for item in saved_annotations
                            },
                        )
                    history_service.finish_forward_mutation(history_token)
                return
            if window._sql_completion_was_applied(result):
                return
            if window._sql_result_remains_pending(result):
                return
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                window._settle_refused_edit(
                    history_token,
                    lambda: clear_marks(window),
                    lambda: window._notify_lost_edit(result, pending_identities),
                    lambda: restore_selection(window, requested_annotation_identities),
                )
                return
            clear_marks(window)
            restore_selection(window, skipped_annotation_identities)
            if (
                window._page_identities_are_current(page_uids, page_identities)
                and window._undo_svc is not None
                and window._undo_svc.is_forward_mutation_current(history_token)
            ):
                settle_deleted()
                window._push_sql_annotation_delete_history(
                    bid_ref,
                    saved_annotations,
                    captured_scales=captured_scales,
                )
                if window._undo_svc is not None:
                    window._undo_svc.bind_latest_history_to_forward_mutation(
                        history_token
                    )
            elif window._undo_svc is not None:
                window._undo_svc.notify_annotation_deletion(
                    bid_ref,
                    {
                        (str(item.page_uid), item.annotation_type, str(item.uid))
                        for item in saved_annotations
                    },
                )
            window._mark_sql_completion_applied(result)
            if window._undo_svc is not None:
                window._undo_svc.finish_forward_mutation(history_token)

        complete = self._told_after_close(complete, pending_identities)
        try:
            self._project_write_svc.queue_plan_items_delete(
                bid_ref.file_path,
                bid_ref.bid_uid,
                [],
                identities,
                complete,
                page_uids=page_uids,
                owning_surface="detached-plan",
            )
        except ActiveBidLockedError:
            self.logger.warning(
                "SQL annotation delete blocked: the active bid is locked"
            )
            complete(locked_bid_refusal_result(bid_ref.file_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete, bid_ref.file_path, error, history_token=history_token
            )
            raise

    def _push_sql_annotation_delete_history(
        self,
        bid_ref,
        saved_annotations: list,
        *,
        captured_scales=None,
    ) -> None:
        if self._undo_svc is None:
            return
        specs = tuple(
            self._annotation_write_coordinator.annotation_specs_from_saved(
                saved_annotations
            )
        )
        source_uids = tuple(
            annotation_resource_id(annotation.annotation_type, annotation.uid)
            for annotation in saved_annotations
        )
        payload = PlanItemsPastePayload(
            source_bid_uid=str(bid_ref.bid_uid),
            destination_bid_uid=str(bid_ref.bid_uid),
            annotation_source_uids=source_uids,
            annotation_specs=specs,
        )
        history = self._annotation_write_coordinator.history_from_saved(
            bid_ref, saved_annotations, self._undo_svc, captured_scales=captured_scales
        )
        history.suspend()
        self._push_sql_annotation_lifetime_history(
            bid_ref, payload, history, deleted=True
        )

    @_reloads_after_a_failed_commit(
        lambda window, _takeoffs, changes: window.plan_view.restore_flushed_positions(
            [], changes
        )
    )
    def _on_positions_flushed(self, _takeoff_changes: list, ann_changes: list) -> None:
        if not self._editing_enabled():
            if ann_changes:
                self.plan_view.restore_flushed_positions([], ann_changes)
            return
        if self._is_closing or self._ann_write_svc is None or not ann_changes:
            return
        db_path = self._get_db_path()
        if not db_path:
            return
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_geometry(db_path, ann_changes)
            return
        page_uid = self.plan_view.current_page_uid
        new_changes = [
            (uid, ann_type, self._drawn_position(page_uid, new_pos, ann_type))
            for uid, ann_type, _old, new_pos in ann_changes
        ]
        old_changes = [
            (uid, ann_type, self._drawn_position(page_uid, old, ann_type))
            for uid, ann_type, old, _new in ann_changes
            if old
        ]
        if not self._save_annotation_positions(db_path, new_changes):
            self.plan_view.restore_flushed_positions([], ann_changes)
            self._tell_refused_local_save(db_path, ann_changes)
            return
        if self._undo_svc is None:
            return
        if not old_changes:
            return
        history = self._annotation_write_coordinator.capture_history(
            self.view.bid_ref, old_changes, self._undo_svc
        )

        def _undo_move():
            return self._save_annotation_positions(
                db_path, history.positions(old_changes)
            )

        def _redo_move():
            return self._save_annotation_positions(
                db_path, history.positions(new_changes)
            )

        self._push_local_history(
            _undo_move, _redo_move, annotation_targets=tuple(history.targets.values())
        )

    def _refuses_annotation_text(self, changes: list) -> bool:
        if renames_named_view_to_blank(changes):
            show_blank_named_view_name(self)
            return True
        return refuse_unstorable_annotation_text(
            self,
            (
                (annotation_type, new_properties)
                for _uid, annotation_type, _old_properties, new_properties in changes
            ),
        )

    @_reloads_after_a_failed_commit(
        lambda window, changes: window.plan_view.restore_annotation_text_properties(
            changes
        )
    )
    def _on_annotation_text_properties_flushed(self, changes: list) -> None:
        if not self._text_editing_enabled():
            if changes:
                self.plan_view.restore_annotation_text_properties(changes)
            return
        if self._is_closing or self._ann_write_svc is None or not changes:
            return
        db_path = self._get_db_path()
        if not db_path:
            return
        if self._refuses_annotation_text(changes):
            self.plan_view.restore_annotation_text_properties(changes)
            return
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_properties(
                db_path,
                "annotation_text",
                changes,
                self.plan_view.restore_annotation_text_properties,
            )
            return
        new_updates = [
            (uid, ann_type, dict(new_props))
            for uid, ann_type, _old_props, new_props in changes
        ]
        success = self._save_annotation_text_properties(db_path, new_updates)
        if not success:
            self.plan_view.restore_annotation_text_properties(changes)
            self._tell_refused_local_save(db_path, changes)
            return
        if self._undo_svc is None:
            return
        old_updates = [
            (uid, ann_type, dict(old_props))
            for uid, ann_type, old_props, _new_props in changes
            if old_props
        ]
        if not old_updates:
            return
        history = self._annotation_write_coordinator.capture_history(
            self.view.bid_ref, old_updates, self._undo_svc
        )

        def _undo_text_properties():
            return self._save_annotation_text_properties(
                db_path, history.updates(old_updates)
            )

        def _redo_text_properties():
            return self._save_annotation_text_properties(
                db_path, history.updates(new_updates)
            )

        self._push_local_history(
            _undo_text_properties,
            _redo_text_properties,
            stores_positions=False,
            annotation_targets=tuple(history.targets.values()),
        )

    @_reloads_after_a_failed_commit(
        lambda window, changes: window.plan_view.restore_annotation_styles(changes)
    )
    def _on_annotation_styles_flushed(self, changes: list) -> None:
        if not self._editing_enabled():
            if changes:
                self.plan_view.restore_annotation_styles(changes)
            return
        if self._is_closing or self._ann_write_svc is None or not changes:
            return
        db_path = self._get_db_path()
        if not db_path:
            return
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_properties(
                db_path,
                "annotation_style",
                changes,
                self.plan_view.restore_annotation_styles,
            )

            return
        new_updates = [
            (uid, ann_type, dict(new_style))
            for uid, ann_type, _old_style, new_style in changes
        ]
        success = self._save_annotation_styles(db_path, new_updates)
        if not success:
            self.plan_view.restore_annotation_styles(changes)
            self._tell_refused_local_save(db_path, changes)
            return
        if self._undo_svc is None:
            return
        old_updates = [
            (uid, ann_type, dict(old_style))
            for uid, ann_type, old_style, _new_style in changes
            if old_style
        ]
        if not old_updates:
            return
        history = self._annotation_write_coordinator.capture_history(
            self.view.bid_ref, old_updates, self._undo_svc
        )

        def _undo_styles():
            return self._save_annotation_styles(db_path, history.updates(old_updates))

        def _redo_styles():
            return self._save_annotation_styles(db_path, history.updates(new_updates))

        self._push_local_history(
            _undo_styles,
            _redo_styles,
            stores_positions=False,
            annotation_targets=tuple(history.targets.values()),
        )

    def _save_annotation_positions(self, db_path: str, changes: list) -> bool:
        return self._annotation_write_coordinator.save_positions(db_path, changes)

    def _save_annotation_text_properties(self, db_path: str, updates: list) -> bool:
        return self._annotation_write_coordinator.save_text_properties(db_path, updates)

    def _save_annotation_styles(self, db_path: str, updates: list) -> bool:
        return self._annotation_write_coordinator.save_styles(db_path, updates)

    def _insert_annotations(
        self,
        bid_ref,
        specs: list[InsertAnnotationSpec],
        ref_remap=None,
    ) -> list[str]:
        return self._annotation_write_coordinator.insert_annotations(
            bid_ref, specs, ref_remap=ref_remap
        )

    def _refuse_unstorable_text(self, specs: list[InsertAnnotationSpec]) -> bool:
        return refuse_unstorable_annotation_text(
            self, ((spec.annotation_type, spec.properties or {}) for spec in specs)
        )

    def _insert_annotations_or_tell(
        self, bid_ref, specs: list[InsertAnnotationSpec]
    ) -> list[str]:
        if self._refuse_unstorable_text(specs):
            return []
        new_uids = self._insert_annotations(bid_ref, specs)
        if not new_uids:
            pages = map(self._page_entity_for_uid, {spec.page_uid for spec in specs})
            self._notify_lost_edit(
                local_refusal_result(self._project_write_svc, bid_ref, pages),
                [spec.annotation_type for spec in specs],
            )
        return new_uids

    def _insert_annotations_again(
        self, bid_ref, specs: list[InsertAnnotationSpec], ref_remap=None
    ) -> list[str]:
        new_uids = self._insert_annotations(bid_ref, specs, ref_remap)
        if not new_uids:
            raise LocalChangeRefusedError
        return new_uids

    def _delete_annotations(
        self, db_path: str, uids: list[str], specs: list[InsertAnnotationSpec]
    ) -> bool:
        return self._annotation_write_coordinator.delete_annotations(
            db_path, uids, specs
        )

    def _delete_saved_annotations(self, db_path: str, annotations: list) -> bool:
        return self._annotation_write_coordinator.delete_saved_annotations(
            db_path, annotations
        )

    def _insert_saved_annotations(self, bid_ref, annotations: list) -> list:
        return self._annotation_write_coordinator.insert_saved_annotations(
            bid_ref,
            items_with_links(annotations, lambda _uid: None),
            execute_paste=self._project_write_svc.execute_plan_items_paste_local,
        )

    def _reset_annotation_clipboard(self) -> None:
        if self._annotation_clipboard_svc is None:
            return
        self._annotation_clipboard_svc = SelectionClipboardService()
        if self.plan_view is not None:
            self.plan_view.clipboard_changed.emit()

    def _reset_annotation_clipboard_if_context_changed(
        self, view: AnnotationView
    ) -> None:
        if self._annotation_clipboard_svc is None:
            return
        bid_ref = view.bid_ref if view else None
        if bid_ref is None:
            self._reset_annotation_clipboard()
            return
        if not self._annotation_clipboard_svc.has_content():
            return
        if (
            not self._annotation_clipboard_svc.source_matches_database(
                bid_ref.file_path
            )
            or self._annotation_clipboard_svc.source_bid_uid != bid_ref.bid_uid
        ):
            self._reset_annotation_clipboard()

    def _copyable_annotations_for_uids(self, uids: list) -> list:
        if self.plan_view is None:
            return []
        annotations = []
        for uid in uids:
            annotation = self.plan_view.get_annotation(uid)
            if annotation and annotation.is_interactive and not annotation.is_namedview:
                annotations.append(annotation)
        return annotations

    def _selected_copyable_annotations(self) -> list:
        if self.plan_view is None:
            return []
        return self._copyable_annotations_for_uids(self.plan_view.get_selected_uids())

    def _can_copy_selected_annotations(self) -> bool:
        return self._selection_enabled() and bool(self._selected_copyable_annotations())

    def _can_paste_annotations(self) -> bool:
        if (
            not self._annotation_placement_enabled()
            or self._is_closing
            or self._ann_write_svc is None
            or self.plan_view is None
            or self.view is None
            or self.view.bid_ref is None
            or self._annotation_clipboard_svc is None
        ):
            return False
        bid_ref = self.view.bid_ref
        if (
            not self._annotation_clipboard_svc.source_matches_database(
                bid_ref.file_path
            )
            or self._annotation_clipboard_svc.source_bid_uid != bid_ref.bid_uid
        ):
            return False
        return bool(
            self.plan_view.current_page_uid
            and self._annotation_clipboard_svc.annotations
        )

    def _context_menu_action_state(self, action_key: str) -> dict:
        if action_key == ACTION_COPY:
            return {"enabled": self._can_copy_selected_annotations()}
        if action_key == ACTION_PASTE:
            return {"enabled": self._can_paste_annotations()}
        return {}

    def _trigger_context_menu_command(self, action_key: str) -> None:
        if action_key == ACTION_COPY and self.plan_view is not None:
            self._on_copy_requested(self.plan_view.get_selected_uids())
        elif action_key == ACTION_PASTE:
            self._on_paste_requested()

    def _on_copy_requested(self, uids: list) -> None:
        if (
            not self._selection_enabled()
            or self._annotation_clipboard_svc is None
            or self.view is None
            or self.view.bid_ref is None
        ):
            return
        annotations = self._copyable_annotations_for_uids(uids)
        if not annotations:
            return
        self._annotation_clipboard_svc.copy(
            [],
            annotations,
            source_bid_uid=self.view.bid_ref.bid_uid,
            source_file_path=self.view.bid_ref.file_path,
        )
        if self.plan_view is not None:
            page = self._page_entity_for_uid(self.plan_view.current_page_uid)
            self._annotation_clipboard_scale = (
                None
                if page is not None
                and not (
                    usable_page_scale(page) and self.plan_view.drawn_scale_fits(page)
                )
                else self.plan_view.drawn_scale(self.plan_view.current_page_uid)
            )
            self.plan_view.clipboard_changed.emit()

    def _known_page_scale(self, page_uid: str) -> PageScale | None:
        try:
            scales = self._annotation_write_coordinator.capture_page_scales((page_uid,))
        except HistoryTargetUnavailableError:
            return None
        return scales[page_uid]

    def _copied_scale(self, items: list) -> PageScale | None:
        pages = [self._page_entity_for_uid(item.page_uid) for item in items]
        usable = all(page is None or usable_page_scale(page) for page in pages)
        return self._annotation_clipboard_scale if usable else None

    @_reloads_after_a_failed_commit()
    def _on_paste_requested(self) -> None:
        if not self._can_paste_annotations():
            return
        bid_ref = self.view.bid_ref
        page_uid = self.plan_view.current_page_uid
        clipboard_annotations = self.plan_view.pasted_items_at_drawn_scale(
            self._annotation_clipboard_svc.annotations,
            self._copied_scale(self._annotation_clipboard_svc.annotations),
            self._known_page_scale,
        )
        paste_dx, paste_dy, source_anchor = annotation_paste_translation(
            self.plan_view, clipboard_annotations
        )
        specs = [
            InsertAnnotationSpec(
                page_uid=page_uid,
                annotation_type=annotation.annotation_type,
                position=translate_annotation_position(annotation, paste_dx, paste_dy),
                color=annotation.color,
                width=annotation.width,
                properties=dict(annotation.properties),
                layer_uid=annotation.layer_uid,
            )
            for annotation in clipboard_annotations
        ]
        clipboard_annotations, specs = (
            self._annotation_write_coordinator.filter_copyable_annotations(
                clipboard_annotations,
                specs,
            )
        )
        if not specs:
            return
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_insert(
                bid_ref,
                specs,
                source_uids=[
                    annotation_resource_id(
                        annotation.annotation_type,
                        annotation.uid,
                    )
                    for annotation in clipboard_annotations
                ],
                source_anchor=source_anchor,
                pasted_anchor=offset_paste_anchor(source_anchor, paste_dx, paste_dy),
            )
            return
        specs = self._drawn_specs_at_project_scale(specs)
        new_uids = self._insert_annotations_or_tell(bid_ref, specs)
        if not new_uids:
            return
        uid_type_set = {
            (uid, specs[i].annotation_type) for i, uid in enumerate(new_uids)
        }
        keys = self.plan_view.find_annotation_keys_by_uid_type(uid_type_set)
        if keys:
            self.plan_view.set_selected_uids(keys)
            if source_anchor:
                self.plan_view.mark_intelligent_paste_drag_pending(
                    sorted(keys),
                    source_anchor,
                    pasted_anchor_ost=offset_paste_anchor(
                        source_anchor, paste_dx, paste_dy
                    ),
                )
        if self._undo_svc is None or not new_uids or not specs:
            return
        history = self._annotation_write_coordinator.capture_history(
            bid_ref,
            [
                (uid, spec.annotation_type)
                for uid, spec in zip(new_uids, specs, strict=False)
            ],
            self._undo_svc,
            specs=specs,
        )
        cmd = PasteAnnotationsCommand(
            history=history,
            specs=specs,
            new_uids=list(new_uids),
            bid_ref=bid_ref,
            write_svc=self._ann_write_svc,
            plan_view=self.plan_view,
            insert_annotations_fn=self._insert_annotations_again,
            delete_annotations_fn=self._delete_annotations,
            selection_owner_is_current_fn=self._history_selection_owner(
                bid_ref,
                tuple(spec.page_uid for spec in specs),
            ),
        )
        self._push_local_history(
            self._refuse_when_history_view_unavailable(cmd.undo),
            self._refuse_when_history_view_unavailable(cmd.redo),
            annotation_targets=history.history_targets(),
        )

    @_reloads_after_a_failed_commit()
    def _on_annotation_created(
        self, annotation_type: str, position: list, page_uid: str
    ) -> None:
        if not self._annotation_placement_enabled():
            return
        if (
            self._is_closing
            or self._ann_write_svc is None
            or self.plan_view is None
            or not annotation_type
            or not page_uid
        ):
            return
        bid_ref = self.view.bid_ref if self.view else None
        if bid_ref is None:
            return
        spec = build_placed_annotation_spec(annotation_type, page_uid, list(position))
        if spec is None:
            return
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_insert(bid_ref, [spec])
            return
        (spec,) = self._drawn_specs_at_project_scale([spec])
        new_uids = self._insert_annotations_or_tell(bid_ref, [spec])
        if not new_uids:
            return
        uid_type_set = {(new_uids[0], spec.annotation_type)}
        keys = self.plan_view.find_annotation_keys_by_uid_type(uid_type_set)
        if keys:
            self.plan_view.set_selected_uids(keys)
        if self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.capture_history(
            bid_ref,
            [
                (uid, spec.annotation_type)
                for uid, spec in zip(new_uids, [spec], strict=False)
            ],
            self._undo_svc,
        )
        cmd = InsertAnnotationsCommand(
            history=history,
            uids=list(new_uids),
            bid_ref=bid_ref,
            specs=[spec],
            write_svc=self._ann_write_svc,
            plan_view=self.plan_view,
            insert_annotations_fn=self._insert_annotations_again,
            delete_annotations_fn=self._delete_annotations,
            selection_owner_is_current_fn=self._history_selection_owner(
                bid_ref,
                (str(spec.page_uid),),
            ),
        )
        self._push_local_history(
            cmd.undo, cmd.redo, annotation_targets=tuple(history.targets.values())
        )

    @_reloads_after_a_failed_commit()
    def _on_text_annotation_created(
        self, position: list, page_uid: str, properties: dict
    ) -> None:
        if not self._annotation_placement_enabled():
            return
        if (
            self._is_closing
            or self._ann_write_svc is None
            or self.plan_view is None
            or not page_uid
            or not str(properties.get("Text", "")).strip()
        ):
            return
        bid_ref = self.view.bid_ref if self.view else None
        if bid_ref is None:
            return
        spec = build_placed_annotation_spec(
            ANNOTATION_TYPE_TEXT,
            page_uid,
            list(position),
        )
        if spec is None:
            return
        spec.properties = dict(properties)
        font_color = spec.properties.get("FontColor")
        if isinstance(font_color, int):
            spec.color = int_color_to_hex(font_color)
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_insert(
                bid_ref,
                [spec],
                reactivate_annotation_type=ANNOTATION_TYPE_TEXT,
            )
            return
        (spec,) = self._drawn_specs_at_project_scale([spec])
        new_uids = self._insert_annotations_or_tell(bid_ref, [spec])
        if not new_uids:
            return
        uid_type_set = {(new_uids[0], spec.annotation_type)}
        keys = self.plan_view.find_annotation_keys_by_uid_type(uid_type_set)
        if keys:
            self.plan_view.set_selected_uids(keys)
        self.plan_view.activate_annotation_placement(ANNOTATION_TYPE_TEXT)
        if self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.capture_history(
            bid_ref,
            [
                (uid, spec.annotation_type)
                for uid, spec in zip(new_uids, [spec], strict=False)
            ],
            self._undo_svc,
        )
        cmd = InsertAnnotationsCommand(
            history=history,
            uids=list(new_uids),
            bid_ref=bid_ref,
            specs=[spec],
            write_svc=self._ann_write_svc,
            plan_view=self.plan_view,
            insert_annotations_fn=self._insert_annotations_again,
            delete_annotations_fn=self._delete_annotations,
            selection_owner_is_current_fn=self._history_selection_owner(
                bid_ref,
                (str(spec.page_uid),),
            ),
        )
        self._push_local_history(
            cmd.undo, cmd.redo, annotation_targets=tuple(history.targets.values())
        )

    @_reloads_after_a_failed_commit()
    def _on_named_view_created(
        self, position: list, page_uid: str, properties: dict
    ) -> None:
        if not self._annotation_placement_enabled():
            return
        if (
            self._is_closing
            or self._ann_write_svc is None
            or self.plan_view is None
            or not page_uid
        ):
            return
        name = str(properties.get("Text", "") or "").strip()
        if not name:
            return
        if not self._validate_named_view_name(name, None):
            return
        bid_ref = self.view.bid_ref if self.view else None
        if bid_ref is None:
            return
        spec = build_placed_annotation_spec(
            ANNOTATION_TYPE_NAMED_VIEW, page_uid, list(position)
        )
        if spec is None:
            return
        spec.properties = {"Text": name}
        color = properties.get("Color")
        if isinstance(color, str) and color:
            spec.color = color
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_insert(
                bid_ref,
                [spec],
                reactivate_annotation_type=ANNOTATION_TYPE_NAMED_VIEW,
            )
            return
        self._insert_named_view_locally(bid_ref, spec)

    def _insert_named_view_locally(self, bid_ref, spec) -> None:
        (spec,) = self._drawn_specs_at_project_scale([spec])
        new_uids = self._insert_annotations_or_tell(bid_ref, [spec])
        if not new_uids:
            return
        uid_type_set = {(new_uids[0], spec.annotation_type)}
        keys = self.plan_view.find_annotation_keys_by_uid_type(uid_type_set)
        if keys:
            self.plan_view.set_selected_uids(keys)
        self.plan_view.activate_annotation_placement(ANNOTATION_TYPE_NAMED_VIEW)
        if self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.capture_history(
            bid_ref,
            [
                (uid, spec.annotation_type)
                for uid, spec in zip(new_uids, [spec], strict=False)
            ],
            self._undo_svc,
        )
        cmd = InsertAnnotationsCommand(
            history=history,
            uids=list(new_uids),
            bid_ref=bid_ref,
            specs=[spec],
            write_svc=self._ann_write_svc,
            plan_view=self.plan_view,
            insert_annotations_fn=self._insert_annotations_again,
            delete_annotations_fn=self._delete_annotations,
            selection_owner_is_current_fn=self._history_selection_owner(
                bid_ref,
                (str(spec.page_uid),),
            ),
        )
        self._push_local_history(
            cmd.undo, cmd.redo, annotation_targets=tuple(history.targets.values())
        )

    @_reloads_after_a_failed_commit()
    def _on_hotlink_placement_requested(self, position: list, page_uid: str) -> None:
        if not self._annotation_placement_enabled():
            return
        if (
            self._is_closing
            or self._ann_write_svc is None
            or self.plan_view is None
            or not page_uid
            or len(position) < _POINT_COORDINATE_COUNT
        ):
            return
        bid_ref = self.view.bid_ref if self.view else None
        if bid_ref is None:
            return
        page_identities = self._capture_page_identities((str(page_uid),))
        clicked_scale = self.plan_view.drawn_scale(page_uid)
        self.plan_view.cancel_place_mode()
        dialog = SelectNamedViewDialog(self._named_views, parent=self)
        try:
            result_code = dialog.exec()
            if (
                not isValid(dialog)
                or not isValid(self.plan_view)
                or self._is_closing
                or not self._annotation_placement_enabled()
            ):
                return
            accepted = result_code == QtWidgets.QDialog.DialogCode.Accepted
            if not self._annotation_context_is_current(
                bid_ref, (str(page_uid),), page_identities
            ):
                if accepted:
                    self._tell_hotlink_dropped_by_reload(bid_ref, page_uid, dialog)
                return
            result = dialog.result_data() if accepted else None
        finally:
            delete_later_if_valid(dialog)
        self._place_hotlink_for_selection(
            bid_ref,
            page_uid,
            self.plan_view.redrawn_position(page_uid, position[:2], clicked_scale),
            result,
        )

    def _tell_hotlink_dropped_by_reload(self, bid_ref, page_uid: str, dialog) -> None:
        if (
            not self._annotation_context_is_current(bid_ref, (str(page_uid),))
            or self._page_entity_for_uid(str(page_uid)) is None
        ):
            return
        if dialog.result_data().named_view_uid:
            self._show_lock_refusal_notice(
                PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_HOTLINK_WAS_NOT_PLACED
            )

    def _place_hotlink_for_selection(
        self, bid_ref, page_uid: str, position: list, result
    ) -> None:
        if result is None:
            self.plan_view.activate_annotation_placement(ANNOTATION_TYPE_HOTLINK)
            return
        if result.create_new:
            self.plan_view.activate_annotation_placement(ANNOTATION_TYPE_NAMED_VIEW)
            return
        if not result.named_view_uid:
            return
        spec = build_placed_annotation_spec(
            ANNOTATION_TYPE_HOTLINK, page_uid, list(position[:2])
        )
        if spec is None:
            return
        spec.properties = {"BidPageViewUID": result.named_view_uid}
        if self._uses_sql_mutation_queue():
            self._queue_sql_annotation_insert(
                bid_ref,
                [spec],
                reactivate_annotation_type=ANNOTATION_TYPE_HOTLINK,
            )
            return
        (spec,) = self._drawn_specs_at_project_scale([spec])
        new_uids = self._insert_annotations_or_tell(bid_ref, [spec])
        if not new_uids:
            return
        uid_type_set = {(new_uids[0], spec.annotation_type)}
        keys = self.plan_view.find_annotation_keys_by_uid_type(uid_type_set)
        if keys:
            self.plan_view.set_selected_uids(keys)
        self.plan_view.activate_annotation_placement(ANNOTATION_TYPE_HOTLINK)
        if self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.capture_history(
            bid_ref,
            [
                (uid, spec.annotation_type)
                for uid, spec in zip(new_uids, [spec], strict=False)
            ],
            self._undo_svc,
            specs=[spec],
        )
        cmd = InsertAnnotationsCommand(
            history=history,
            uids=list(new_uids),
            bid_ref=bid_ref,
            specs=[spec],
            write_svc=self._ann_write_svc,
            plan_view=self.plan_view,
            insert_annotations_fn=self._insert_annotations_again,
            delete_annotations_fn=self._delete_annotations,
            selection_owner_is_current_fn=self._history_selection_owner(
                bid_ref,
                (str(spec.page_uid),),
            ),
        )
        self._push_local_history(
            self._refuse_when_history_view_unavailable(cmd.undo),
            self._refuse_when_history_view_unavailable(cmd.redo),
            annotation_targets=history.history_targets(),
        )

    @staticmethod
    def _refuse_when_history_view_unavailable(action):
        def run(*args):
            try:
                return action(*args)
            except AnnotationHistoryDependencyError as error:
                raise HistoryStepRefusedError(str(error)) from error

        return run

    @_reloads_after_a_failed_commit(
        lambda window, uids: window.plan_view.set_selected_uids(set(uids))
    )
    def _on_elements_deleted(self, uids: list) -> None:
        if not self._editing_enabled():
            return
        bid_ref = self.view.bid_ref if self.view else None
        if (
            self._is_closing
            or self._ann_write_svc is None
            or self.plan_view is None
            or not uids
            or bid_ref is None
        ):
            return
        db_path = self._get_db_path()
        if not db_path:
            return
        saved_annotations = []
        annotation_selection_keys = {}
        for uid in uids:
            ann = self.plan_view.get_annotation(uid)
            if ann and ann.is_interactive:
                saved_annotations.append(ann)
                annotation_selection_keys[(str(ann.uid), str(ann.annotation_type))] = (
                    uid
                )
        if not saved_annotations:
            return
        saved_annotations = [
            self._shown_item_at_project_scale(annotation)
            for annotation in saved_annotations
        ]
        uses_sql_queue = self._uses_sql_mutation_queue()
        page_scales: dict[str, PageScale] = {}
        if uses_sql_queue:
            page_scales.update(self._item_page_scales(saved_annotations))

        def find_hotlinks(named_view_uids: set[str]) -> list:
            if self._linked_hotlink_resolver is None:
                return []
            hotlinks = self._linked_hotlink_resolver(named_view_uids)
            if uses_sql_queue:
                page_scales.update(self._item_page_scales(hotlinks))
            return hotlinks

        skipped_namedview_uids: set[str] = set()
        if any(annotation.is_namedview for annotation in saved_annotations):
            delete_plan = plan_named_view_hotlink_delete(
                saved_annotations,
                find_hotlinks,
                lambda _annotation: confirm(
                    self,
                    COMPONENTS_WINDOW_TITLE_DELETE_NAMED_VIEW,
                    NAMED_VIEW_HOTLINK_DELETE_MESSAGE,
                ),
            )
            saved_annotations = delete_plan.annotations_to_delete
            skipped_namedview_uids = delete_plan.skipped_named_view_uids
            if not saved_annotations:
                self.plan_view.set_selected_uids(set(uids))
                return
        skipped_selection_keys = skipped_named_view_selection_keys(
            annotation_selection_keys, skipped_namedview_uids
        )
        if uses_sql_queue:
            self._queue_sql_annotation_delete(
                bid_ref,
                saved_annotations,
                skipped_selection_keys,
                set(annotation_selection_keys),
                page_scales=page_scales,
            )
            return
        if not self._delete_saved_annotations(db_path, saved_annotations):
            self.plan_view.set_selected_uids(set(uids))
            self._notify_lost_edit(
                local_refusal_result(self._project_write_svc, bid_ref), uids
            )
            return
        if skipped_selection_keys:
            self.plan_view.set_selected_uids(skipped_selection_keys)
        if self._undo_svc is None:
            return
        history = self._annotation_write_coordinator.history_from_saved(
            bid_ref, saved_annotations, self._undo_svc
        )
        history.suspend()
        cmd = DeleteAnnotationsCommand(
            history=history,
            saved_annotations=saved_annotations,
            bid_ref=bid_ref,
            plan_view=self.plan_view,
            insert_saved_annotations_fn=self._insert_saved_annotations,
            delete_saved_annotations_fn=self._delete_saved_annotations,
            selection_owner_is_current_fn=self._history_selection_owner(
                bid_ref,
                tuple(annotation.page_uid for annotation in saved_annotations),
            ),
        )
        self._push_local_history(
            self._refuse_when_history_view_unavailable(cmd.undo),
            self._refuse_when_history_view_unavailable(cmd.redo),
            annotation_targets=history.history_targets(),
        )

    def cleanup(self) -> None:
        if self._is_closing:
            self._unsubscribe_edit_lease_loss()
            return
        self._is_closing = True
        self._stop_cleanup_timers()
        self._cleanup_plan_view()
        if self._undo_svc is not None:
            self._cleanup_step("clear detached undo history", self._undo_svc.clear)
        self._undo_svc = None
        self._annotation_clipboard_svc = None
        self._ann_write_svc = None
        self._project_write_svc = None
        self._annotation_write_coordinator = None
        self._annotation_style_getter = None
        self._annotation_style_setter = None
        self._linked_hotlink_resolver = None
        self._file_path = None
        self._renderers = None
        self._color_service = None
        self._config = None
        self._pages_with_takeoffs.clear()
        self._on_page_selected = None
        self._on_named_view_selected = None
        self._on_scale_changed = None
        self._cleanup_navigation_widgets()
        self._unsubscribe_edit_lease_loss()
        self.view = None
        self.page_data = None
        self.icon_provider = None

    def _stop_cleanup_timers(self) -> None:
        show_timer = self._show_timer
        if show_timer is not None:
            self._cleanup_step("stop the show timer", show_timer.stop)
            self._cleanup_step("delete the show timer", show_timer.deleteLater)
        self._show_timer = None
        resize_focus_timer = self._named_view_resize_focus_timer
        if resize_focus_timer is not None:
            self._cleanup_step(
                "stop the named-view focus timer", resize_focus_timer.stop
            )
            self._cleanup_step(
                "delete the named-view focus timer", resize_focus_timer.deleteLater
            )
        self._named_view_resize_focus_timer = None
        self._pending_named_view_resize_focus = False
        self._cleanup_step(
            "reveal the named-view canvas", self._reveal_named_view_blank_canvas
        )
        if self._hotlink_adapter is not None:
            self._cleanup_step(
                "shut down the hotlink adapter", self._hotlink_adapter.shutdown
            )
            self._hotlink_adapter = None

    def _cleanup_plan_view(self) -> None:
        plan_view = self.plan_view
        if plan_view is not None:
            disconnect_steps = (
                (
                    "disconnect page geometry",
                    plan_view.page_geometry_ready,
                    self._on_page_geometry_ready,
                ),
                (
                    "disconnect page loading",
                    plan_view.page_fully_loaded,
                    self._on_page_loaded,
                ),
                (
                    "disconnect page view state",
                    plan_view.page_view_state_changed,
                    self._on_page_view_state_changed,
                ),
                (
                    "disconnect positions",
                    plan_view.positions_flushed,
                    self._on_positions_flushed,
                ),
                (
                    "disconnect annotation text properties",
                    plan_view.annotation_text_properties_flushed,
                    self._on_annotation_text_properties_flushed,
                ),
                (
                    "disconnect annotation styles",
                    plan_view.annotation_styles_flushed,
                    self._on_annotation_styles_flushed,
                ),
                (
                    "disconnect deletion",
                    plan_view.elements_deleted,
                    self._on_elements_deleted,
                ),
                (
                    "disconnect annotation creation",
                    plan_view.annotation_created,
                    self._on_annotation_created,
                ),
                (
                    "disconnect text annotation creation",
                    plan_view.text_annotation_created,
                    self._on_text_annotation_created,
                ),
                (
                    "disconnect named-view creation",
                    plan_view.named_view_created,
                    self._on_named_view_created,
                ),
                (
                    "disconnect hotlink placement",
                    plan_view.hotlink_placement_requested,
                    self._on_hotlink_placement_requested,
                ),
                (
                    "disconnect geometry lease requests",
                    plan_view.geometry_edit_lease_requested,
                    self._on_geometry_edit_lease_requested,
                ),
                (
                    "disconnect plan selection",
                    plan_view.plan_item_selection_changed,
                    self._on_plan_item_selection_changed,
                ),
                (
                    "disconnect cursor mode changes",
                    plan_view.cursor_mode_change_requested,
                    self._on_cursor_mode_change_requested,
                ),
                (
                    "disconnect area placement state",
                    plan_view.area_placement_in_progress,
                    self._on_area_placement_in_progress,
                ),
                (
                    "disconnect inline text edit state",
                    plan_view.text_annotation_edit_mode_changed,
                    self._on_inline_text_edit_changed,
                ),
            )
            for description, signal, callback in disconnect_steps:
                self._cleanup_step(
                    description,
                    lambda signal=signal, callback=callback: signal.disconnect(
                        callback
                    ),
                )
            if self._annotation_clipboard_svc is not None:
                self._cleanup_step(
                    "disconnect copy requests",
                    lambda: plan_view.copy_requested.disconnect(
                        self._on_copy_requested
                    ),
                )
                self._cleanup_step(
                    "disconnect paste requests",
                    lambda: plan_view.paste_requested.disconnect(
                        self._on_paste_requested
                    ),
                )
                self._cleanup_step(
                    "clear context-menu handlers",
                    lambda: plan_view.set_context_menu_command_handlers(None, None),
                )
            if self._undo_svc is not None:
                self._cleanup_step(
                    "disconnect undo requests",
                    lambda: plan_view.undo_requested.disconnect(self._undo_svc.undo),
                )
                self._cleanup_step(
                    "disconnect redo requests",
                    lambda: plan_view.redo_requested.disconnect(self._undo_svc.redo),
                )
            self._cleanup_step(
                "release the geometry edit lease", self._release_geometry_edit_lease
            )
            self._cleanup_step(
                "block plan-view signals", lambda: plan_view.blockSignals(True)
            )
            self._cleanup_step("clean up the plan view", plan_view.cleanup)
        self.plan_view = None

    def _cleanup_navigation_widgets(self) -> None:
        page_combo = self._page_combo
        if page_combo is not None:
            self._cleanup_step(
                "disconnect page activation",
                lambda: page_combo.page_activated.disconnect(self._on_page_activated),
            )
            self._cleanup_step("clean up the page combo", page_combo.cleanup)
        self._page_combo = None
        named_view_combo = self._named_view_combo
        if named_view_combo is not None:
            self._cleanup_step(
                "disconnect named-view selection",
                lambda: named_view_combo.currentIndexChanged.disconnect(
                    self._on_named_view_combo_changed
                ),
            )
            self._cleanup_step(
                "clean up the named-view combo", named_view_combo.cleanup_popup
            )
        self._named_view_combo = None
        scale_combo = self._scale_combo
        if scale_combo is not None:
            self._cleanup_step("clean up the scale combo", scale_combo.cleanup_popup)
        self._scale_combo = None
        self._btn_select = None
        self._annotation_tool_buttons = {}
        self._page_view_states.clear()
        self._named_views = []

    def _cleanup_step(self, description: str, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception:
            self.logger.exception(
                "Failed to %s during detached-window cleanup", description
            )

    def _unsubscribe_edit_lease_loss(self) -> None:
        event_bus = self.event_bus
        if event_bus is not None:
            try:
                event_bus.unsubscribe(
                    AppEvents.EDIT_LEASE_LOST,
                    self._on_edit_lease_lost,
                )
                event_bus.unsubscribe(
                    AppEvents.COLLABORATION_STATE_CHANGED,
                    self._on_collaboration_state_changed,
                )
            except Exception:
                self.logger.exception(
                    "Failed to unsubscribe edit lease loss during "
                    "detached-window cleanup"
                )
            else:
                self.event_bus = None

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self.cleanup()
        super().closeEvent(event)
