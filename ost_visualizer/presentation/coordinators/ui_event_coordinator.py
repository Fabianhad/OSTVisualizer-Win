import contextlib
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import NamedTuple

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ...application.condition_change_impact import (
    condition_changes_require_mesh_refresh,
    condition_changes_require_plan_refresh,
    tower_crane_specs,
)
from ...application.dtos.active_bid_locked_error import ActiveBidLockedError
from ...application.dtos.collaboration_dtos import (
    ChangeOperation,
    CollaborationStatus,
    ConflictDependency,
    EditLeaseHandle,
    EditLeaseLoss,
    EditLeaseResult,
    MutationOutcomeStatus,
    MutationRejectionReason,
    QueuedMutationResult,
    ResourceRef,
    SynchronizationConflictKind,
    SynchronizationState,
)
from ...application.dtos.collaboration_resource_catalog import (
    CollaborationResourceFamily,
    CollaborationResourceType,
    parse_annotation_resource_id,
    resource_families_affect_page,
)
from ...application.dtos.condition_takeoff_reassignment import (
    ConditionTakeoffReassignment,
)
from ...application.dtos.conflict_resolution_dtos import ConflictResolutionAction
from ...application.dtos.mesh_geometry_dto import (
    MeshGeometry,
    MeshSceneIdentity,
    normalize_scene_page_uids,
)
from ...application.dtos.name_changed_error import NameChangedError
from ...application.dtos.page_write_errors import (
    PAGE_DELETE_WOULD_LEAVE_NO_PAGE,
    PageScaleRangeError,
)
from ...application.dtos.remote_projection_dtos import (
    RemoteProjectionBarrier,
    RemoteProjectionToken,
)
from ...application.dtos.write_reload_result import WriteReloadResult
from ...application.events.app_events import AppEvents
from ...application.interfaces.i_database_catalog import DatabaseCatalogError
from ...application.utils.user_text import user_error_message
from ...domain.dtos.tower_crane_placement_dto import TowerCranePlacement
from ...domain.entities.bid import Bid
from ...domain.entities.condition import Condition
from ...domain.entities.cover_sheet import resolve_bid_status_lock
from ...domain.entities.file_state import normalize_path
from ...domain.entities.identity_refs import BidRef
from ...domain.entities.layer import (
    BidLayer,
    is_shared_template_layer,
    with_saved_layer,
)
from ...domain.entities.loaded_file import LoadedFile
from ...domain.entities.named_view import NamedView, build_named_view_from_annotation
from ...domain.entities.page import Page
from ...domain.entities.project_factory import build_loaded_files
from ...domain.entities.tower_crane_spec import TowerCraneSpec
from ...domain.services.file_error_reasons import describe_failure
from ...domain.services.page_image_plane_transform import resolve_page_floor_elevations
from ...shared.texts import (
    PAGE_LABEL_PAGE,
    PROJECT_OPERATIONS_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING,
    PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_BID_COULD_NOT_BE_OPENED,
    PROJECT_READ_SERVICE_LOG_JOB_STATUS_OF_A_BID_IN,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CURRENT_VERSION_OF_THIS_SQL,
    WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER,
)
from ..components.mesh_view import SceneFrameState
from ..config import TAB_INDEX_PROJECTS, TAB_INDEX_SUMMARY, TAB_INDEX_TAKEOFF
from ..dialogs.adjust_images_dialog import AdjustImagesDialog, ImageAdjustmentSettings
from ..dialogs.areas_dialog import BidAreasDialog, BidAreasSaveCallbacks
from ..dialogs.condition_types_dialog import (
    ConditionTypesDialog,
    ConditionTypesDialogCallbacks,
)
from ..dialogs.employees_dialog import EmployeesDialog, EmployeesDialogSources
from ..dialogs.job_statuses_dialog import JobStatusesDialog, JobStatusesDialogCallbacks
from ..dialogs.layers_dialog import (
    LayersDialog,
    LayersDialogCallbacks,
    LayersDialogMode,
)
from ..dialogs.payroll_class_dialog import (
    PayrollClassDialogSources,
    PayrollClassListDialog,
)
from ..dialogs.rename_page_dialog import PageRenameTarget, RenamePageDialog
from ..dialogs.set_scale_dialog import ScaleSettings, SetScaleDialog
from ..dialogs.synchronization_conflict_dialog import SynchronizationConflictDialog
from ..errors import (
    ui_event_coordinator_cleanup_failed,
    unsupported_deferred_page_image_flag,
)
from ..handlers.condition_action_handler import (
    ConditionActionHandler,
    blocked_condition_type_delete_uids,
)
from ..managers.app_config_presentation_manager import AppConfigPresentationManager
from ..managers.ui_access_manager import (
    MAIN_PLAN_SURFACE_ID,
    Feature,
    PlanSurfaceAccessContext,
)
from ..modes.cursor import (
    CURSOR_MODE_ANNOTATION_PLACE,
    CURSOR_MODE_PLACE,
    CURSOR_MODE_SELECT,
)
from ..services.modal_edit_lease_session import ModalEditLeaseSession
from ..services.undo_redo_service import (
    condition_history_changes,
    remote_content_history_changes,
)
from ..texts import (
    CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ,
    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
    LAYERS_DIALOG_TITLE_DELETE_LAYER,
    LAYERS_DIALOG_TITLE_MOVE_LAYER,
    LAYERS_DIALOG_TITLE_RENAME_LAYER,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED,
    UI_EVENT_COORDINATOR_LABEL_A_CONDITION,
    UI_EVENT_COORDINATOR_LABEL_A_CONDITION_FOLDER,
    UI_EVENT_COORDINATOR_LABEL_A_CONDITION_TYPE,
    UI_EVENT_COORDINATOR_LABEL_A_JOB_STATUS,
    UI_EVENT_COORDINATOR_LABEL_A_LAYER,
    UI_EVENT_COORDINATOR_LABEL_A_PAGE,
    UI_EVENT_COORDINATOR_LABEL_A_PAYROLL_CLASS,
    UI_EVENT_COORDINATOR_LABEL_A_PROJECT,
    UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF,
    UI_EVENT_COORDINATOR_LABEL_AN_ANNOTATION,
    UI_EVENT_COORDINATOR_LABEL_AN_AREA,
    UI_EVENT_COORDINATOR_LABEL_AN_EMPLOYEE,
    UI_EVENT_COORDINATOR_LABEL_THE_BID,
    UI_EVENT_COORDINATOR_LABEL_THE_COVER_SHEET,
    UI_EVENT_COORDINATOR_LABEL_THE_DEFAULT_LAYERS,
    UI_EVENT_COORDINATOR_LABEL_THE_LAYER,
    UI_EVENT_COORDINATOR_LABEL_THE_LAYER_ORDER,
    UI_EVENT_COORDINATOR_LABEL_THE_PAGE,
    UI_EVENT_COORDINATOR_LABEL_THIS_ITEM,
    UI_EVENT_COORDINATOR_LOG_DISCARDING_STALE_MESH_REPLAY_FOR_ACTIVE,
    UI_EVENT_COORDINATOR_LOG_RESETTING_STALE_PLACEMENT_STATE_AFTER_PAGE,
    UI_EVENT_COORDINATOR_LOG_STALE_SQL_WRITE_WAS_DROPPED,
    UI_EVENT_COORDINATOR_LOG_THE_3D_VIEW_CAME_OUT,
    UI_EVENT_COORDINATOR_MESSAGE_A_PAGE_OR_LAYER_CHANGE_COULD_NOT_BE,
    UI_EVENT_COORDINATOR_MESSAGE_CANNOT_DELETE_THE_LAST_PAGE_IN,
    UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_LAYER,
    UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_LAYERS,
    UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_PAGE,
    UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_VERIFY_PAGE_CONTENTS,
    UI_EVENT_COORDINATOR_MESSAGE_LOADING_BID_PAGES,
    UI_EVENT_COORDINATOR_MESSAGE_THE_AREAS_COULD_NOT_BE_READ,
    UI_EVENT_COORDINATOR_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_COMMITTED_UPDATE_REQUIRES_AUTHORITATIVE_SQL,
    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPE_WAS_CREATED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ,
    UI_EVENT_COORDINATOR_MESSAGE_THE_DEFAULT_LAYER_WAS_CREATED_BUT,
    UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_LEASE_COULD_NOT_BE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_WAS_CANCELLED_BECAUSE_ITS,
    UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_WAS_CANCELLED_WHILE_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT,
    UI_EVENT_COORDINATOR_MESSAGE_THE_JOB_STATUS_CHANGES_WERE_SAVED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_COULD_NOT_BE_MOVED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_COULD_NOT_BE_RENAMED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_USAGE_COULD_NOT_BE_CHECKED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_CREATED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_DELETED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYERS_WERE_DELETED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING,
    UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_CHANGE_WAS_SAVED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_SCALE_COULD_NOT_BE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_WAS_DELETED_BUT_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_PAYROLL_CLASS_CHANGES_WERE_SAVED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_SELECTED_PAGE_CHANGED_WHILE_THE,
    UI_EVENT_COORDINATOR_MESSAGE_THIS_BID_HAS_NO_LAYERS_OF_ITS,
    UI_EVENT_COORDINATOR_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION,
    UI_EVENT_COORDINATOR_MESSAGE_THIS_LAYER_IS_A_LOCKED_TEMPLATE,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED_VERSION_NOT_CONFIRMED,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_APPLIED_BECAUSE_DELETED,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_APPLIED_BECAUSE_IT_USES,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_AN_EARLIER,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_EARLIER_COULD_NOT_BE,
    UI_EVENT_COORDINATOR_TITLE_ADJUST_IMAGES,
    UI_EVENT_COORDINATOR_TITLE_BID_AREAS,
    UI_EVENT_COORDINATOR_TITLE_CONDITION_TYPES,
    UI_EVENT_COORDINATOR_TITLE_DEFAULT_LAYERS,
    UI_EVENT_COORDINATOR_TITLE_DELETE_DEFAULT_LAYER,
    UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER,
    UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE,
    UI_EVENT_COORDINATOR_TITLE_EMPLOYEES,
    UI_EVENT_COORDINATOR_TITLE_JOB_STATUSES,
    UI_EVENT_COORDINATOR_TITLE_LAYER_CREATION,
    UI_EVENT_COORDINATOR_TITLE_LAYER_UPDATE,
    UI_EVENT_COORDINATOR_TITLE_LAYER_VISIBILITY,
    UI_EVENT_COORDINATOR_TITLE_MOVE_LAYER,
    UI_EVENT_COORDINATOR_TITLE_NEW_DEFAULT_LAYER,
    UI_EVENT_COORDINATOR_TITLE_OPEN_BID,
    UI_EVENT_COORDINATOR_TITLE_OPEN_SQL_BID,
    UI_EVENT_COORDINATOR_TITLE_OVERLAY_SELECTION_CANCELLED,
    UI_EVENT_COORDINATOR_TITLE_PAYROLL_CLASSES,
    UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
    UI_EVENT_COORDINATOR_TITLE_REMOVE_OVERLAY_IMAGE,
    UI_EVENT_COORDINATOR_TITLE_RENAME_LAYER,
    UI_EVENT_COORDINATOR_TITLE_RENAME_PAGE,
    UI_EVENT_COORDINATOR_TITLE_REPLACE_OVERLAY_IMAGE,
    UI_EVENT_COORDINATOR_TITLE_SET_SCALE,
    UI_EVENT_COORDINATOR_TITLE_SQL_SYNCHRONIZATION,
)
from ..utils.changed_name import (
    shown_name,
    tell_changed_name,
    with_shown_names,
)
from ..utils.dialog import save_result_refresh_failed
from ..utils.image_show_mode import SHOW_BOTH, SHOW_ORIGINAL, SHOW_OVERLAY
from ..utils.lock_refusal import (
    EDIT_LEASE_REFUSED,
    cancellation_reason,
    local_refusal_result,
    lock_holder_refusal_message,
    locked_bid_save_message,
    locked_bid_save_result,
    log_lock_refusal,
    notify_values_may_be_stale,
    report_lost_edit,
    unsaved_change_message,
)
from ..utils.messagebox import (
    DB_LOCKED_HINT,
    confirm_delete_page_with_contents,
    log_user_notice,
    queued_change_failure_message,
    show_error,
    show_warning,
)
from ..utils.named_view_focus import focus_plan_view_on_named_view
from ..utils.ost_blocking import exec_with_ost_blocking
from ..utils.overlay_context_menu import (
    resolve_overlay_visibility_mode,
    select_overlay_image_path,
)
from ..utils.qt_callback_bridge import QtVoidCallback
from ..utils.qt_lifecycle import delete_later_if_valid
from ..utils.saved_entry_list import (
    SavedEntryList,
    created_condition_types,
    nothing_to_note,
)
from ..utils.uncertain_save import raise_uncertain_save, save_or_reload
from ..utils.view_context_menu import build_selected_takeoff_context_state
from ..visualization.assets.tower_crane_models import tower_crane_catalog
from ..visualization.utils.source_signature import invalidate_source_files
from ..windows.mesh_view_window import MeshViewWindow
from .navigation_state_machine import NavigationStateMachine, NavState
from .placement_coordinator import PlacementCoordinator
from .sidebar_coordinator import SidebarCoordinator
from .toolbar_state_coordinator import ToolbarStateCoordinator
from .viewer_sync_coordinator import ViewerSyncCoordinator

logger = logging.getLogger(__name__)
_BID_PAGES_LOADING_STATUS = UI_EVENT_COORDINATOR_MESSAGE_LOADING_BID_PAGES


def _image_adjustment_values(source) -> dict[str, object]:
    return {
        "rotation": source.rotation,
        "flip_x": source.flip_x,
        "flip_y": source.flip_y,
        "invert": source.invert,
        "bitonal": source.bitonal,
    }


_NAMED_STALE_ITEM_LABELS = {
    CollaborationResourceType.PAGE.value: UI_EVENT_COORDINATOR_LABEL_THE_PAGE,
    CollaborationResourceType.LAYER.value: UI_EVENT_COORDINATOR_LABEL_THE_LAYER,
}
_STALE_ITEM_LABELS = {
    CollaborationResourceType.TAKEOFF.value: UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF,
    CollaborationResourceType.ANNOTATION.value: UI_EVENT_COORDINATOR_LABEL_AN_ANNOTATION,
    CollaborationResourceType.CONDITION.value: UI_EVENT_COORDINATOR_LABEL_A_CONDITION,
    CollaborationResourceType.CONDITION_FOLDER.value: (
        UI_EVENT_COORDINATOR_LABEL_A_CONDITION_FOLDER
    ),
    CollaborationResourceType.PAGE.value: UI_EVENT_COORDINATOR_LABEL_A_PAGE,
    CollaborationResourceType.LAYER.value: UI_EVENT_COORDINATOR_LABEL_A_LAYER,
    CollaborationResourceType.LAYERS_COLLECTION.value: (
        UI_EVENT_COORDINATOR_LABEL_THE_LAYER_ORDER
    ),
    CollaborationResourceType.DEFAULT_LAYERS_COLLECTION.value: (
        UI_EVENT_COORDINATOR_LABEL_THE_DEFAULT_LAYERS
    ),
    CollaborationResourceType.AREA.value: UI_EVENT_COORDINATOR_LABEL_AN_AREA,
    CollaborationResourceType.COVER_SHEET.value: (
        UI_EVENT_COORDINATOR_LABEL_THE_COVER_SHEET
    ),
    CollaborationResourceType.BID.value: UI_EVENT_COORDINATOR_LABEL_THE_BID,
    CollaborationResourceType.PROJECT.value: UI_EVENT_COORDINATOR_LABEL_A_PROJECT,
    CollaborationResourceType.JOB_STATUS.value: UI_EVENT_COORDINATOR_LABEL_A_JOB_STATUS,
    CollaborationResourceType.EMPLOYEE.value: UI_EVENT_COORDINATOR_LABEL_AN_EMPLOYEE,
    CollaborationResourceType.PAY_CLASS.value: (
        UI_EVENT_COORDINATOR_LABEL_A_PAYROLL_CLASS
    ),
    CollaborationResourceType.CONDITION_TYPE.value: (
        UI_EVENT_COORDINATOR_LABEL_A_CONDITION_TYPE
    ),
}


_STALE_NOTICES = {
    ConflictDependency.CHANGED.value: (
        UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_APPLIED_BECAUSE_IT_USES
    ),
    ConflictDependency.DELETED.value: (
        UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_APPLIED_BECAUSE_DELETED
    ),
}


_HELD_SAVE_STATES = frozenset(
    {
        SynchronizationState.CONNECTING.value,
        SynchronizationState.DISCONNECTED.value,
        SynchronizationState.CONFLICTED.value,
        SynchronizationState.RECONCILIATION_REQUIRED.value,
    }
)


def _lost_to_the_connection(result: QueuedMutationResult) -> bool:
    return (
        result.connection_lost
        or bool(cancellation_reason(result))
        or (
            result.outcome_status == MutationOutcomeStatus.REJECTED
            and result.rejection_reason is None
            and result.message
            == SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR
        )
    )


def _show_notice(
    panel, message: str, *, unsaved_change: bool, repeated: bool = False
) -> None:
    if panel and unsaved_change:
        panel.show_unsaved_change_notice(message, repeated=repeated)
    elif panel:
        panel.show_lock_refusal_notice(message)


def _is_stale_write(result: QueuedMutationResult) -> bool:
    conflict = result.conflict
    return (
        conflict is not None
        and conflict.kind == SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY
    )


MeshRenderBuffers = tuple[
    list[list[float]],
    list[list[float]],
    list[list[int]],
    list[dict[str, float | str]],
    list[str],
    list[str],
]


class _TakeoffPageChoice(NamedTuple):
    page_uids: list[str]
    active_uid: str | None
    is_fallback: bool = False


@dataclass(frozen=True)
class _SuspendedLayerTool:
    layer_uid: str
    mode: str
    bid_ref: BidRef
    bid_owner: Bid
    tool_revision: int
    annotation_type: str | None = None
    condition_uid: str | None = None
    condition_identities: tuple[tuple[str, Condition], ...] = ()


@dataclass(frozen=True)
class _MeshScenePublication:
    vertices: list[list[float]]
    normals: list[list[float]]
    indices: list[list[int]]
    colors: list[dict[str, float | str]]
    scene_identity: MeshSceneIdentity
    page_floor_elevations: Mapping[str, float]
    condition_uids: list[str]
    takeoff_uids: list[str]
    tower_cranes: tuple[TowerCranePlacement, ...] = ()

    def apply_to(self, surface) -> None:
        surface.apply_mesh_data(
            self.vertices,
            self.normals,
            self.indices,
            self.colors,
            scene_identity=self.scene_identity,
            page_floor_elevations=self.page_floor_elevations,
            condition_uids=self.condition_uids,
            takeoff_uids=self.takeoff_uids,
            tower_cranes=self.tower_cranes,
        )


@dataclass(frozen=True)
class _RemoteBidContentFlags:
    defer_plan_projection: bool = False
    local_completion: bool = False
    image_sources_unchanged: bool = False
    mesh_scene_unchanged: bool = False
    page_texture_only: bool = False
    condition_family_projected: bool = False
    area_family_projected: bool = False


@dataclass(frozen=True)
class _RemoteBidContentChange:
    database_id: str
    bid_uid: str
    selected: BidRef | None
    changed_families: set[str]
    changed_uids: dict[str, list[str]]
    affected_pages: dict[str, list[str]]
    annotations_changed: bool
    layers_changed: bool
    pages_changed: bool
    takeoffs_changed: bool
    layer_conditions_refresh: bool
    aggregates_projected: bool
    flags: _RemoteBidContentFlags


@dataclass(frozen=True)
class _RemotePlanProjectionOptions:
    affected_page_uids_by_family: dict[str, tuple[str, ...]] | None = None
    mesh_scene_unchanged: bool = False
    page_texture_only: bool = False


def _mesh_geometries_to_render_buffers(
    geometries: list[MeshGeometry],
) -> MeshRenderBuffers:
    return (
        [geometry.vertices for geometry in geometries],
        [geometry.normals for geometry in geometries],
        [geometry.indices for geometry in geometries],
        [
            {"color": geometry.color, "opacity": geometry.opacity}
            for geometry in geometries
        ],
        [geometry.condition_uid for geometry in geometries],
        [geometry.takeoff_uid for geometry in geometries],
    )


@dataclass(frozen=True)
class UIEventCoordinatorServices:
    project_data_service: object
    project_operations_service: object
    visualization_service: object
    color_service: object
    icon_provider: object
    project_write_service: object
    project_read_service: object
    deferred_persistence_manager: object
    sql_collaboration_coordinator: object
    plan_update_callback_bridge: object
    workspace_state_model: object


class UIEventCoordinator:
    _last_mesh_scene: _MeshScenePublication | None = None
    _stale_write_recoveries: frozenset[str] = frozenset()
    _tower_crane_tagged: tuple[BidRef, Mapping[str, TowerCraneSpec]] | None = None
    _tower_crane_warnings_logged: set | None = None

    def __init__(
        self,
        main_window,
        ui_state_manager,
        ui_access_manager,
        event_bus,
        services: UIEventCoordinatorServices,
    ):
        self.main_window = main_window
        self.ui_state_manager = ui_state_manager
        self.ui_access_manager = ui_access_manager
        self.event_bus = event_bus
        self.project_data = services.project_data_service
        self.project_operations = services.project_operations_service
        self.visualization_service = services.visualization_service
        self._color_service = services.color_service
        self._icon_provider = services.icon_provider
        self._project_write_service = services.project_write_service
        self._project_read_service = services.project_read_service
        self._deferred_persistence = services.deferred_persistence_manager
        self._sql_collaboration = services.sql_collaboration_coordinator
        self._workspace_state_model = services.workspace_state_model
        self._plan_texture_provider = None
        self.conditions_sidebar = None
        self.condition_summary_tab = None
        self.takeoff_sidebar = None
        self.opengl_viewer = None
        self.plan_view = None
        self._nav = NavigationStateMachine()
        self._sidebar = SidebarCoordinator(
            services.project_read_service, ui_state_manager, self.project_data
        )
        self._viewer = ViewerSyncCoordinator(
            ui_state_manager,
            ui_access_manager,
            services.color_service,
            self.project_data,
            services.plan_update_callback_bridge,
        )
        self._toolbar = ToolbarStateCoordinator(
            ui_state_manager, ui_access_manager, self.project_data
        )
        self._bid_clipboard = None
        self._app_config_presentation = AppConfigPresentationManager()
        self._placement = PlacementCoordinator(
            ui_state_manager=ui_state_manager,
            ui_access_manager=ui_access_manager,
            color_service=services.color_service,
            project_data=self.project_data,
        )
        self._placement.set_nav(self._nav)
        ui_access_manager.set_placement_coordinator(self._placement)
        self._condition_handler = ConditionActionHandler(
            coordinator=self,
            project_write_service=services.project_write_service,
            project_read_service=services.project_read_service,
            project_data=self.project_data,
            ui_state_manager=ui_state_manager,
            workspace_state_model=services.workspace_state_model,
        )
        self._init_runtime_state()
        self._plan_view_signaler = QtVoidCallback(parent=main_window)
        self._plan_view_signaler.set_callback(self._update_plan_view_for_active)
        self._menu_state_signaler = QtVoidCallback(parent=main_window)
        self._menu_state_signaler.set_callback(self._update_menu_state)
        self._setup_event_subscriptions()

    def _init_runtime_state(self) -> None:
        self._view_stack = None
        self._status_panel = None
        self._tab_widget = None
        self._bid_data_cache: dict[BidRef, Bid] = {}
        self._subscriptions = []
        self._settings_bar = None
        self._undo_service = None
        self._suspended_layer_tool: _SuspendedLayerTool | None = None
        self._mesh_window: MeshViewWindow | None = None
        self._mesh_window_action: QtGui.QAction | None = None
        self._last_mesh_scene: _MeshScenePublication | None = None
        self._tower_crane_tagged = None
        self._tower_crane_warnings_logged = set()
        self._pending_3d_takeoff_uids_by_bid: dict[BidRef, set[str]] = {}
        self._mesh_scene_dirty: bool = False
        self._dirty_mesh_page_uids: set[str] = set()
        self._pending_dirty_mesh_refresh: bool = False
        self._plan_view_handler = None
        self._takeoff_workspace_bid_ref: BidRef | None = None
        self._unread_panels_told: tuple[BidRef | None, frozenset[str]] = (
            None,
            frozenset(),
        )
        self._is_cleaning_up: bool = False
        self._pending_takeoff_page_uids: list[str] | None = None
        self._pending_takeoff_active_page_uid: str | None = None
        self._pending_takeoff_selected_area_uid: str = ""
        self._pending_takeoff_place_condition_uid: str | None = None
        self._pending_takeoff_place_condition_uids: list[str] = []
        self._page_delete_stage_token: object | None = None
        self._selected_takeoff_uids: tuple[str, ...] = ()
        self._selection_projected_condition_uids: set[str] = set()
        self._pending_hotlink_page_uid: str | None = None
        self._pending_hotlink_named_view: NamedView | None = None
        self._bid_lock_reverify_scheduled: set[str] = set()
        self._bid_lock_watch: set[str] = set()

    def set_copy_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_copy_action(action)
        self._toolbar.refresh()

    def set_cut_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_cut_action(action)
        self._toolbar.refresh()

    def set_paste_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_paste_action(action)
        self._toolbar.refresh()

    def set_bid_clipboard(self, clipboard) -> None:
        self._bid_clipboard = clipboard
        self._toolbar.set_bid_clipboard(clipboard)
        self._toolbar.refresh()

    def refresh_toolbar(self) -> None:
        if self._is_cleaning_up or self._toolbar is None:
            return
        self._toolbar.refresh()
        self._refresh_mesh_window_access()

    def _refresh_mesh_window_access(self) -> None:
        if self._mesh_window is None:
            return
        self._mesh_window.set_pick_enabled(
            self.ui_access_manager.is_allowed(Feature.SELECT_PLAN_ITEMS)
        )
        self._mesh_window.set_editing_enabled(
            self.ui_access_manager.is_allowed(Feature.EDIT_PLAN_ITEMS)
        )

    def set_delete_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_delete_action(action)
        self._toolbar.refresh()

    def set_undo_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_undo_action(action)
        self._toolbar.refresh()

    def set_redo_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_redo_action(action)
        self._toolbar.refresh()

    def set_duplicate_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_duplicate_action(action)
        self._toolbar.refresh()

    def set_select_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_select_action(action)
        self._toolbar.refresh()

    def set_select_all_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_select_all_action(action)
        self._toolbar.refresh()

    def set_backout_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_backout_action(action)
        action.toggled.connect(self._on_backout_toggled)
        self._toolbar.refresh_backout_action()

    def set_annotation_tool_actions(self, actions: list[QtGui.QAction]) -> None:
        self._toolbar.set_annotation_tool_actions(actions)
        self._toolbar.refresh()

    def set_move_overlay_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_move_overlay_action(action)
        self._toolbar.refresh()

    def set_overlay_alignment_actions(
        self, align_action: QtGui.QAction, reset_action: QtGui.QAction
    ) -> None:
        self._toolbar.set_overlay_alignment_actions(align_action, reset_action)
        self._toolbar.refresh()

    def set_overlay_image_file_actions(
        self, add_action: QtGui.QAction, remove_action: QtGui.QAction
    ) -> None:
        self._toolbar.set_overlay_image_file_actions(add_action, remove_action)
        self._toolbar.refresh()

    def refresh_backout_action(self) -> None:
        self._toolbar.refresh_backout_action()

    def set_cover_sheet_button(self, btn: QtWidgets.QToolButton) -> None:
        self._toolbar.set_cover_sheet_button(btn)
        self._toolbar.refresh()

    def set_place_action(self, action: QtGui.QAction) -> None:
        self._toolbar.set_place_action(action)
        self._toolbar.refresh()

    def set_settings_bar(self, bar) -> None:
        self._settings_bar = bar
        self._toolbar.set_settings_bar(bar)
        if bar:
            bar.scale_change_requested.connect(self._on_page_scale_changed)
            bar.custom_scale_requested.connect(self.open_set_scale_dialog)
            bar.area_change_requested.connect(self._on_page_area_changed)

    def update_conditions_quantities(self) -> None:
        self._sidebar.update_conditions_quantities()

    def _load_condition_summary(self) -> None:
        if not self._sidebar:
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if bid_ref and self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        ):
            self._sidebar.load_condition_summary_from_memory()
            return
        self._sidebar.load_condition_summary()

    def set_conditions_sidebar(self, sidebar) -> None:
        self.conditions_sidebar = sidebar
        self._sidebar.conditions_sidebar = sidebar
        self._toolbar.set_conditions_sidebar(sidebar)
        if sidebar:
            sidebar.set_select_objects_command_factory(
                self.prepare_condition_object_selection
            )
            sidebar.set_duplicate_reassign_command_factory(
                self.prepare_condition_duplicate_reassignment
            )
            sidebar.condition_selected.connect(self._on_condition_selected)
            sidebar.create_requested.connect(
                self._condition_handler.on_create_requested
            )
            sidebar.duplicate_requested.connect(
                self._condition_handler.on_duplicate_requested
            )
            sidebar.paste_requested.connect(self._condition_handler.on_paste_requested)
            sidebar.delete_requested.connect(
                self._condition_handler.on_delete_requested
            )
            sidebar.edit_requested.connect(self._condition_handler.on_edit_requested)
            sidebar.condition_renamed.connect(
                self._condition_handler.on_condition_renamed
            )
            sidebar.create_folder_requested.connect(
                self._condition_handler.on_create_folder_requested
            )
            sidebar.folder_renamed.connect(self._condition_handler.on_folder_renamed)
            sidebar.typed_name_lost.connect(self._tell_typed_name_lost)
            sidebar.typed_name_dropped.connect(self._tell_typed_name_dropped)
            sidebar.read_again_requested.connect(self._read_condition_folders_again)
            sidebar.folder_delete_requested.connect(
                self._condition_handler.on_folder_delete_requested
            )
            sidebar.condition_folder_move_requested.connect(
                self._condition_handler.on_move_condition_to_folder
            )
            sidebar.condition_layer_change_requested.connect(
                self._condition_handler.on_condition_layer_change_requested
            )
            sidebar.condition_type_change_requested.connect(
                self._condition_handler.on_condition_type_change_requested
            )
            self._toolbar.refresh()

    def _prepare_condition_takeoff_target(
        self, condition: Condition, *, require_edit: bool = False
    ) -> Callable[[], set[str]] | None:
        plan = self.plan_view
        if self._is_cleaning_up or plan is None or not isValid(plan):
            return None
        owner = plan._context_menu_owner()
        bid_ref, page, _selection = owner
        if bid_ref is None or page is None:
            return None
        bid = self.project_data.get_bid(bid_ref)
        selection_revision = plan.selection_revision

        def matching_uids() -> set[str]:
            if (
                self._is_cleaning_up
                or not self._is_takeoff_2d_view_active()
                or self.plan_view is not plan
                or not isValid(plan)
                or not plan._context_menu_owner_is_current(owner)
                or plan.selection_revision != selection_revision
                or self.ui_state_manager.get_selected_bid_ref() != bid_ref
                or self.ui_state_manager.active_page_uid != page.uid
                or bid is None
                or self.project_data.get_bid(bid_ref) is not bid
                or self.project_data.get_page(page.uid) is not page
                or self.project_data.get_condition(condition.uid) is not condition
            ):
                return set()
            access = self.ui_access_manager.get_plan_surface_access(
                PlanSurfaceAccessContext(
                    surface_id=MAIN_PLAN_SURFACE_ID,
                    database_id=bid_ref.file_path,
                    bid_ref=bid_ref,
                    page_uid=page.uid,
                    annotation_layer_visible=self.project_data.is_annotation_layer_visible(),
                )
            )
            if not access.can_select_plan_items or (
                require_edit
                and (
                    not access.can_edit_plan_items
                    or not self.ui_access_manager.is_allowed(
                        Feature.DUPLICATE_CONDITION
                    )
                    or not self.ui_access_manager.is_allowed(Feature.EDIT_PLAN_ITEMS)
                )
            ):
                return set()
            takeoffs = [
                takeoff
                for takeoff in self.project_data.get_page_takeoffs(page.uid)
                if takeoff.condition_uid == condition.uid
            ]
            uids = {
                takeoff.uid
                for takeoff in takeoffs
                if (displayed_takeoff := plan.get_takeoff(takeoff.uid)) is not None
                and displayed_takeoff.page_uid == page.uid
                and displayed_takeoff.condition_uid == takeoff.condition_uid
            }
            if require_edit and len(uids) != len(takeoffs):
                return set()
            return uids

        return matching_uids if matching_uids() else None

    def prepare_condition_object_selection(
        self, condition: Condition
    ) -> Callable[[], None] | None:
        matching_uids = self._prepare_condition_takeoff_target(condition)
        if matching_uids is None:
            return None
        plan = self.plan_view
        tool_revision = plan.tool_revision

        def select_objects() -> None:
            if not matching_uids() or plan.tool_revision != tool_revision:
                return
            plan.set_cursor_mode(CURSOR_MODE_SELECT)
            uids = matching_uids()
            if uids:
                plan.select_takeoff_uids(uids)

        return select_objects

    def prepare_condition_duplicate_reassignment(
        self, condition: Condition
    ) -> Callable[[], None] | None:
        matching_uids = self._prepare_condition_takeoff_target(
            condition, require_edit=True
        )
        if matching_uids is None or self._plan_view_handler is None:
            return None
        plan = self.plan_view
        page = plan._context_menu_owner()[1]
        tool_revision = plan.tool_revision

        def current_uids() -> set[str]:
            if plan.tool_revision != tool_revision:
                return set()
            uids = matching_uids()
            if not uids or not self._plan_view_handler.can_reassign_takeoffs(uids):
                return set()
            return uids

        if not current_uids():
            return None

        def duplicate_and_reassign() -> None:
            uids = current_uids()
            if not uids:
                return
            assignment = ConditionTakeoffReassignment(
                condition.uid, page.uid, tuple(sorted(uids))
            )
            self._condition_handler.on_duplicate_requested(
                [condition.uid],
                reassign_takeoffs=assignment,
                context_is_current=lambda: current_uids() == uids,
            )

        return duplicate_and_reassign

    def set_condition_summary_tab(self, summary_tab) -> None:
        self.condition_summary_tab = summary_tab
        self._toolbar.set_condition_summary_tab(summary_tab)
        self._sidebar.condition_summary_tab = summary_tab
        if summary_tab:
            summary_tab.delete_requested.connect(
                self._condition_handler.on_delete_requested
            )
            summary_tab.summary_action_state_changed.connect(self._toolbar.refresh)
            summary_tab.set_grouping_rebuild_callback(
                self._sidebar.set_condition_summary_grouping
            )
        self._toolbar.refresh()

    def set_bid_layers_sidebar(self, sidebar) -> None:
        self._sidebar.bid_layers_sidebar = sidebar
        self._toolbar.set_bid_layers_sidebar(sidebar)
        if sidebar:
            sidebar.set_toggle_callback(self._on_layer_visibility_toggled)
            sidebar.layer_added.connect(self._on_layer_added)
            sidebar.layer_deleted.connect(self._on_layer_deleted)
            sidebar.layers_deleted.connect(self._on_layers_deleted)
            sidebar.layer_usage_refresh_requested.connect(
                lambda: self._refresh_layer_usage_for_delete(sidebar)
            )
            sidebar.layers_show_all.connect(self._on_layers_show_all)
            sidebar.layer_moved.connect(self._on_layer_moved)
            sidebar.layer_renamed.connect(self._on_layer_renamed)
            sidebar.typed_name_lost.connect(self._tell_typed_name_lost)
            sidebar.typed_name_dropped.connect(self._tell_typed_name_dropped)
            sidebar.read_again_requested.connect(self._read_layers_panel_again)

    def _refresh_layer_usage_for_delete(self, sidebar) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if (
            bid_ref is None
            or self._project_write_service.uses_sql_collaboration_mutations(
                bid_ref.file_path
            )
        ):
            sidebar.set_used_layer_uids(self.project_data.get_layer_uids_in_use())
            return
        try:
            used_uids = self._project_read_service.get_layer_uids_in_use(
                bid_ref.file_path, bid_ref.bid_uid
            )
        except Exception as exc:
            sidebar.set_used_layer_uids(None)
            show_error(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER,
                UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_USAGE_COULD_NOT_BE_CHECKED,
                exc,
                context="Failed to read layer usage before a layer delete",
            )
            return
        sidebar.set_used_layer_uids(used_uids)

    def set_undo_service(self, undo_service) -> None:
        self._undo_service = undo_service
        self._toolbar.set_undo_service(undo_service)
        if undo_service:
            undo_service.set_change_callback(self._toolbar.refresh)
        self._toolbar.refresh()

    def set_takeoff_sidebar(self, sidebar) -> None:
        self.takeoff_sidebar = sidebar
        self._sidebar.takeoff_sidebar = sidebar

    def set_view_stack(self, view_stack) -> None:
        self._view_stack = view_stack
        self._sidebar.set_view_stack(view_stack)
        self._toolbar.set_view_stack(view_stack)
        view_stack.currentChanged.connect(self._on_view_stack_changed)
        self._toolbar.refresh_backout_action()

    def _on_view_stack_changed(self, index: int) -> None:
        if (
            self._is_cleaning_up
            or self._toolbar is None
            or self._sidebar is None
            or self.ui_state_manager is None
        ):
            return
        if index != 1:
            if self._placement is None:
                return
            self._placement.force_exit()
            self.ui_state_manager.clear_place_condition()
            self._toolbar.set_select_checked()
        self._sidebar.update_conditions_quantities()
        if index == 1 and self.plan_view:
            self.plan_view.reset_ctrl_held()
        if index == 0:
            self._show_current_mesh_scene()
        self._sync_page_info_status()
        self._toolbar.refresh()

    def _show_current_mesh_scene(self) -> None:
        self._flush_dirty_mesh_refresh_if_needed()
        if (
            not self._mesh_scene_dirty
            and not self._pending_dirty_mesh_refresh
            and self.opengl_viewer
        ):
            self._replay_mesh_if_current(self.opengl_viewer)

    def _on_scene_frame_missing(self, state: SceneFrameState) -> None:
        if self._is_cleaning_up or not self._is_embedded_3d_active():
            return
        if self.visualization_service.get_pending_mesh_scene_identity() is not None:
            self.opengl_viewer.check_scene_frame_later()
            return
        logger.warning(
            UI_EVENT_COORDINATOR_LOG_THE_3D_VIEW_CAME_OUT.format(
                widget=state.widget_size,
                viewport=state.viewport,
                near=state.near,
                far=state.far,
                bounds_min=state.bounds_min,
                bounds_max=state.bounds_max,
                meshes=state.mesh_count,
                instances=state.instance_count,
                scene=state.scene_generation,
                dirty=self._mesh_scene_dirty,
                refreshing=self._pending_dirty_mesh_refresh,
                suspended=state.suspended,
                refresh_pending=state.refresh_pending,
                plan_visible=state.plan_visible,
                plan_upload_pending=state.plan_upload_pending,
                camera_finite=state.camera_finite,
            )
        )
        self._request_or_defer_mesh_refresh(self.project_data.get_selected_page_uids())

    def set_opengl_viewer(self, viewer) -> None:
        self.opengl_viewer = viewer
        self._toolbar.opengl_viewer = viewer
        self._project_pending_3d_mutations(
            viewer,
            self.ui_state_manager.get_selected_bid_ref(),
        )
        if self._plan_texture_provider:
            viewer.set_plan_texture_provider(self._plan_texture_provider)
        viewer.mesh_clicked.connect(self._on_3d_mesh_clicked)
        viewer.scene_frame_missing.connect(self._on_scene_frame_missing)
        viewer.overlay_display_mode_requested.connect(
            self._on_overlay_display_mode_requested
        )
        self._connect_native_view_option_requests(viewer)
        viewer.set_negative_check_fn(self._check_takeoffs_all_negative)
        viewer.set_curved_check_fn(self._check_takeoffs_curved_state)
        viewer.set_selected_context_state_fn(self._selected_takeoff_context_state)
        viewer.set_context_menu_conditions_fn(self.project_data.get_bid_conditions)
        self._sync_overlay_display_mode(self.ui_state_manager.active_page_uid)
        self._viewer.update_license_plan_state()
        if self.ui_access_manager.is_allowed(Feature.VIEW_3D):
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )
        self._sync_embedded_renderer_exposure()

    def set_plan_texture_provider(self, provider) -> None:
        self._plan_texture_provider = provider
        for view in self._native_3d_views():
            view.set_plan_texture_provider(provider)

    def set_page_size_provider(self, provider) -> None:
        self.visualization_service.set_page_size_provider(provider)

    def _native_3d_views(self) -> tuple:
        return tuple(
            view for view in (self.opengl_viewer, self._mesh_window) if view is not None
        )

    def _update_native_page_textures(self) -> None:
        for view in self._native_3d_views():
            view.update_plan_texture()

    def set_plan_view_handler(self, handler) -> None:
        self._plan_view_handler = handler
        self._toolbar.set_plan_view_handler(handler)

    def set_mesh_window_action(self, action: QtGui.QAction) -> None:
        self._mesh_window_action = action
        self._sync_mesh_window_action(self._mesh_window is not None)

    def get_mesh_window(self) -> MeshViewWindow | None:
        return self._mesh_window

    def _connect_native_view_option_requests(self, view) -> None:
        view.edges_visibility_requested.connect(
            self._on_native_edges_visibility_requested
        )
        view.tower_crane_visibility_requested.connect(
            self._on_native_tower_crane_visibility_requested
        )

    def _on_native_edges_visibility_requested(self, visible: bool) -> None:
        self.main_window.update_app_option("show_edges", bool(visible))

    def _on_native_tower_crane_visibility_requested(self, visible: bool) -> None:
        self.main_window.update_app_option("show_tower_crane", bool(visible))

    def set_mesh_window_visible(
        self,
        visible: bool,
        *,
        initial_geometry: QtCore.QByteArray | None = None,
        initial_is_maximized: bool = True,
    ) -> None:
        if visible:
            if self._mesh_window is not None:
                self._sync_mesh_window_action(True)
                return
            window = MeshViewWindow(
                icon_provider=self._icon_provider,
                color_service=self._color_service,
                negative_check_fn=self._check_takeoffs_all_negative,
                curved_check_fn=self._check_takeoffs_curved_state,
                selected_context_state_fn=self._selected_takeoff_context_state,
                context_menu_conditions_fn=self.project_data.get_bid_conditions,
            )
            window.mesh_clicked.connect(self._on_mesh_window_clicked)
            self._connect_native_view_option_requests(window)
            if initial_geometry is not None:
                window.set_initial_window_state(initial_geometry, initial_is_maximized)
            if self._plan_view_handler:
                window.elements_deleted.connect(
                    self._plan_view_handler.on_elements_deleted
                )
                window.assign_to_area_requested.connect(
                    self._plan_view_handler.on_assign_to_area
                )
                window.reassign_condition_requested.connect(
                    self._plan_view_handler.on_reassign_condition
                )
                window.set_negative_requested.connect(
                    self._plan_view_handler.on_set_negative
                )
                window.set_curved_requested.connect(
                    self._plan_view_handler.on_set_curved
                )
                window.overlay_display_mode_requested.connect(
                    self._on_overlay_display_mode_requested
                )
                window.undo_requested.connect(self._plan_view_handler._undo_svc.undo)
                window.redo_requested.connect(self._plan_view_handler._undo_svc.redo)
            menu_controller = self.main_window.menu_controller
            if menu_controller:
                window.set_context_menu_command_handlers(
                    menu_controller.trigger_menu_action,
                    menu_controller.get_menu_action_state,
                )
            window_identity = id(window)
            window.destroyed.connect(
                lambda _object: self._on_mesh_window_destroyed(window_identity)
            )
            self._mesh_window = window
            self._project_pending_3d_mutations(
                window,
                self.ui_state_manager.get_selected_bid_ref(),
            )
            self._refresh_mesh_window_access()
            if self._plan_texture_provider:
                window.set_plan_texture_provider(self._plan_texture_provider)
            self._sync_overlay_display_mode(self.ui_state_manager.active_page_uid)
            self._sync_mesh_window_action(True)
            window.show_initial_window()
            replayed_current_scene = self._replay_mesh_if_current(window)
            if not self._mesh_scene_dirty and replayed_current_scene:
                return
            bid_ref = self.ui_state_manager.get_selected_bid_ref()
            page_uids = normalize_scene_page_uids(
                self.project_data.get_selected_page_uids()
            )
            pending_identity = (
                self.visualization_service.get_pending_mesh_scene_identity()
            )
            if (
                bid_ref is not None
                and pending_identity is not None
                and pending_identity.bid_ref == bid_ref
                and pending_identity.page_uids == page_uids
            ):
                window.prepare_scene_refresh(bid_ref, page_uids)
                return
            if self._mesh_scene_dirty:
                self._pending_dirty_mesh_refresh = False
                self._flush_dirty_mesh_refresh_if_needed()
                return
            self._request_or_defer_mesh_refresh(list(page_uids))
            return
        if self._mesh_window is None:
            self._sync_mesh_window_action(False)
            return
        window = self._mesh_window
        self._mesh_window = None
        self._sync_mesh_window_action(False)
        window.close()

    def _replay_mesh_if_current(self, surface) -> bool:
        publication = self._last_mesh_scene
        if publication is None:
            return False
        active_bid_ref = self.ui_state_manager.get_selected_bid_ref()
        active_pages = normalize_scene_page_uids(
            self.project_data.get_selected_page_uids()
        )
        scene_identity = publication.scene_identity
        if (
            not isinstance(scene_identity, MeshSceneIdentity)
            or scene_identity.bid_ref != active_bid_ref
            or scene_identity.page_uids != active_pages
        ):
            logger.warning(
                UI_EVENT_COORDINATOR_LOG_DISCARDING_STALE_MESH_REPLAY_FOR_ACTIVE.format(
                    scene_identity=scene_identity,
                    active_bid_ref=active_bid_ref,
                    active_pages=active_pages,
                )
            )
            self._clear_mesh_replay_buffer()
            return False
        pending_identity = self.visualization_service.get_pending_mesh_scene_identity()
        if (
            pending_identity is not None
            and pending_identity.bid_ref == scene_identity.bid_ref
            and pending_identity.page_uids == scene_identity.page_uids
            and pending_identity.generation > scene_identity.generation
        ):
            return False
        if not surface.present_displayed_scene(scene_identity):
            surface.prepare_scene_refresh(active_bid_ref, active_pages)
            publication.apply_to(surface)
        self._project_pending_3d_mutations(surface, active_bid_ref)
        return True

    def _project_pending_3d_mutations(self, surface, bid_ref: BidRef | None) -> None:
        takeoff_uids = (
            self._pending_3d_takeoff_uids_by_bid.get(bid_ref, set())
            if bid_ref is not None
            else set()
        )
        surface.set_pending_mutation_uids(takeoff_uids)

    def _clear_mesh_replay_buffer(self) -> None:
        self._last_mesh_scene = None

    def _invalidate_mesh_scene_request(self) -> None:
        self.visualization_service.cancel_mesh_view_refresh()
        self._clear_mesh_replay_buffer()
        self._clear_mesh_dirty_state()

    def _clear_mesh_views_for_scene_update(self) -> None:
        self._invalidate_mesh_scene_request()
        for view in self._native_3d_views():
            view.clear_scene()

    def _begin_mesh_views_for_bid_load(self, bid_ref: BidRef) -> None:
        self._invalidate_mesh_scene_request()
        for view in self._native_3d_views():
            view.begin_scene_load(bid_ref)
            self._project_pending_3d_mutations(view, bid_ref)

    def _discard_mesh_camera_states(
        self,
        *,
        bid_ref: BidRef | None = None,
        file_path: str | None = None,
    ) -> None:
        for view in self._native_3d_views():
            view.discard_saved_camera_states(
                bid_ref=bid_ref,
                file_path=file_path,
            )

    def _is_embedded_3d_active(self) -> bool:
        return bool(
            self._tab_widget
            and self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF
            and self._view_stack
            and self._view_stack.currentIndex() == 0
        )

    def _is_detached_mesh_visible(self) -> bool:
        return bool(self._mesh_window and self._mesh_window.isVisible())

    def _needs_live_3d_mesh_refresh(self) -> bool:
        return self._is_embedded_3d_active() or self._is_detached_mesh_visible()

    def _clear_mesh_dirty_state(self) -> None:
        self._mesh_scene_dirty = False
        self._dirty_mesh_page_uids.clear()
        self._pending_dirty_mesh_refresh = False

    def _mark_mesh_scene_dirty(self, page_uids: list[str]) -> None:
        valid_uids = [str(uid) for uid in page_uids if uid]
        if not valid_uids:
            return
        self._mesh_scene_dirty = True
        self._dirty_mesh_page_uids.update(valid_uids)

    def _current_tower_crane_specs(self) -> dict[str, TowerCraneSpec]:
        conditions = self.project_data.get_bid_conditions()
        if not isinstance(conditions, Mapping):
            return {}
        self._log_tower_crane_warnings(conditions)
        return tower_crane_specs(conditions, tower_crane_catalog())

    def _log_tower_crane_warnings(self, conditions: Mapping) -> None:
        logged = self._tower_crane_warnings_logged
        if logged is None:
            logged = self._tower_crane_warnings_logged = set()
        for uid, condition in conditions.items():
            if not isinstance(condition, Condition):
                continue
            key = (str(uid), condition.notes)
            if key in logged:
                continue
            catalog = tower_crane_catalog()
            warnings = condition.tower_crane_warnings(catalog)
            notes = condition.tower_crane_notes(catalog)
            if not warnings and not notes:
                continue
            logged.add(key)
            for message in warnings:
                logger.warning(
                    'Condition "%s" notes: %s', condition.name or uid, message
                )
            for message in notes:
                logger.info('Condition "%s" notes: %s', condition.name or uid, message)

    def _tower_crane_tag_changed(self, changed_fields, condition_uids=()) -> bool:
        if "notes" not in set(changed_fields or ()):
            return False
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        current = self._current_tower_crane_specs()
        known = self._tower_crane_tagged
        if known is None or known[0] != bid_ref:
            self._tower_crane_tagged = (bid_ref, current)
            return True
        before = known[1]
        changed = frozenset(str(uid) for uid in condition_uids or () if uid)
        if not changed:
            self._tower_crane_tagged = (bid_ref, current)
            return before != current
        flipped = any(before.get(uid) != current.get(uid) for uid in changed)
        tagged_after = {uid: spec for uid, spec in before.items() if uid not in changed}
        tagged_after.update(
            (uid, spec) for uid, spec in current.items() if uid in changed
        )
        self._tower_crane_tagged = (bid_ref, tagged_after)
        return flipped

    def _request_or_defer_mesh_refresh(
        self,
        page_uids: list[str],
        *,
        dirty_page_uids: list[str] | None = None,
    ) -> None:
        if not self.ui_access_manager.is_allowed(Feature.VIEW_3D):
            self._clear_mesh_views_for_scene_update()
            return
        pages = list(normalize_scene_page_uids(page_uids))
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if bid_ref is None:
            self._clear_mesh_views_for_scene_update()
            return
        affected_pages = pages
        if dirty_page_uids is not None and pages:
            selected_page_uids = set(pages)
            affected_pages = [
                page_uid
                for page_uid in normalize_scene_page_uids(dirty_page_uids)
                if page_uid in selected_page_uids
            ]
            if not affected_pages:
                return
        cached_identity = (
            self._last_mesh_scene.scene_identity
            if self._last_mesh_scene is not None
            else None
        )
        if not (
            isinstance(cached_identity, MeshSceneIdentity)
            and cached_identity.bid_ref == bid_ref
            and cached_identity.page_uids == tuple(pages)
        ):
            self._clear_mesh_replay_buffer()
        for view in self._native_3d_views():
            view.prepare_scene_refresh(bid_ref, pages)
        if not pages:
            self._clear_mesh_dirty_state()
            self.visualization_service.refresh_mesh_view([])
            return
        if self._needs_live_3d_mesh_refresh():
            self._pending_dirty_mesh_refresh = self._mesh_scene_dirty
            self.visualization_service.refresh_mesh_view(pages)
            return
        self._pending_dirty_mesh_refresh = False
        self._mark_mesh_scene_dirty(affected_pages)

    def _flush_dirty_mesh_refresh_if_needed(self) -> None:
        if (
            not self._mesh_scene_dirty
            or self._pending_dirty_mesh_refresh
            or not self.ui_access_manager.is_allowed(Feature.VIEW_3D)
        ):
            return
        selected_pages = self.project_data.get_selected_page_uids()
        if not selected_pages:
            self._request_or_defer_mesh_refresh([])
            return
        self._pending_dirty_mesh_refresh = True
        self._request_or_defer_mesh_refresh(selected_pages)

    def _on_mesh_window_clicked(self, takeoff_uids: list) -> None:
        if not self.ui_access_manager.is_allowed(Feature.SELECT_PLAN_ITEMS):
            return
        self._sync_selection(self._SOURCE_3D_WINDOW, takeoff_uids)

    def _on_mesh_window_destroyed(self, window_identity: int) -> None:
        if self._mesh_window is None or id(self._mesh_window) != window_identity:
            return
        self._mesh_window = None
        self._sync_mesh_window_action(False)

    def _sync_mesh_window_action(self, visible: bool) -> None:
        if self._mesh_window_action is None:
            return
        self._mesh_window_action.blockSignals(True)
        self._mesh_window_action.setChecked(visible)
        self._mesh_window_action.blockSignals(False)

    def set_plan_view(self, view) -> None:
        self.plan_view = view
        self._viewer.plan_view = view
        self._toolbar.set_plan_view(view)
        view.takeoff_selection_changed.connect(self._on_takeoff_selection_changed)
        view.page_selection_reset.connect(self._on_plan_page_selection_reset)
        view.takeoff_selection_command_applied.connect(
            self._on_takeoff_selection_command_applied
        )
        view.backout_mode_changed.connect(self._on_backout_mode_changed)
        view.clipboard_changed.connect(self._toolbar.refresh)
        view.text_annotation_edit_mode_changed.connect(
            self._on_text_annotation_edit_mode_changed
        )
        view.page_fully_loaded.connect(self._on_plan_view_page_fully_loaded)
        view.page_view_state_changed.connect(self._on_plan_view_state_changed)
        self._placement.set_plan_view(view)

    def set_status_panel(self, panel) -> None:
        self._status_panel = panel
        panel.reload_requested.connect(self._on_status_reload_requested)
        self._deferred_persistence.save_failed.connect(self._on_delayed_save_failed)
        self._deferred_persistence.save_uncertain.connect(
            self._on_delayed_save_uncertain
        )

    def _on_delayed_save_uncertain(self, database_id: str) -> None:
        if not self._is_cleaning_up:
            self.recover_uncertain_save(database_id)

    def _on_delayed_save_failed(self, result: QueuedMutationResult | None) -> None:
        if self._is_cleaning_up:
            return
        if result is not None:
            if result.rejection_reason == MutationRejectionReason.BID_LOCKED:
                self._show_unsaved_change(locked_bid_save_message())
                return
            if _is_stale_write(result) or result.outlasted_a_close:
                return
            if self._queued_behind_stale_write(result.database_id, result):
                self._show_unsaved_change(
                    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_AN_EARLIER
                )
                return
            holder_message = lock_holder_refusal_message(result)
            if holder_message or _lost_to_the_connection(result):
                self._show_unsaved_change(
                    holder_message or unsaved_change_message(result)
                )
                return
            if result.message:
                self._show_unsaved_change(unsaved_change_message(result))
                return
        self._show_unsaved_change(
            UI_EVENT_COORDINATOR_MESSAGE_A_PAGE_OR_LAYER_CHANGE_COULD_NOT_BE
        )

    def tell_bid_locked_before_the_save(self) -> None:
        self._on_status_notice(
            locked_bid_save_message(), unsaved_change=True, repeated=True
        )

    def _page_edit_allowed_or_lock_told(self, bid_ref: BidRef | None = None) -> bool:
        if self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return True
        self._tell_change_stopped_by_bid_lock(bid_ref)
        return False

    def _tell_change_stopped_by_bid_lock(self, bid_ref: BidRef | None = None) -> bool:
        if not self.ui_access_manager.is_bid_locked():
            return False
        selected = self.ui_state_manager.get_selected_bid_ref()
        if (
            selected
            and bid_ref in (None, selected)
            and self._project_write_service.uses_sql_collaboration_mutations(
                selected.file_path
            )
        ):
            self.tell_bid_locked_before_the_save()
            return True
        return False

    def _tell_typed_name_lost(self) -> None:
        if not self._tell_change_stopped_by_bid_lock():
            self._tell_typed_name_dropped()

    def _tell_typed_name_dropped(self) -> None:
        self._on_status_notice(
            UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING,
            unsaved_change=True,
            repeated=True,
        )

    def _tell_if_refused_by_bid_lock(self, result: QueuedMutationResult) -> bool:
        if result.rejection_reason != MutationRejectionReason.BID_LOCKED:
            return False
        if not self._is_cleaning_up:
            self._show_unsaved_change(locked_bid_save_message())
        return True

    def _tell_if_not_queued_by_bid_lock(self, file_path: str) -> None:
        if self._project_write_service.locked_bid_refusal(file_path) is not None:
            self.tell_bid_locked_before_the_save()

    def _tell_refused_access_save(
        self,
        bid_ref: BidRef | None,
        resource: tuple[str, str],
        page: Page | None = None,
    ) -> None:
        if bid_ref is None:
            return
        report_lost_edit(
            local_refusal_result(self._project_write_service, bid_ref, (page,)),
            (resource,),
            self._show_unsaved_change,
        )

    def _tell_if_page_change_failed(
        self, result: WriteReloadResult, page_uid: str
    ) -> None:
        if result.refresh_failed:
            self._warn_page_not_refreshed()
        elif not result.write_success:
            self._tell_refused_access_save(
                self.ui_state_manager.get_selected_bid_ref(), ("page", page_uid)
            )

    def _warn_page_not_refreshed(self) -> None:
        show_warning(
            self.main_window,
            UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
            UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_CHANGE_WAS_SAVED_BUT_THE,
        )

    def _show_unsaved_change(self, message: str) -> None:
        if self._status_panel:
            self._status_panel.show_unsaved_change_notice(message)

    def _on_status_reload_requested(self) -> None:
        database_id = self.ui_state_manager.selected_file_path or ""
        if database_id:
            self._reload_sql_database(database_id)

    def _reload_sql_database(self, database_id: str) -> bool:
        self._deferred_persistence.hold_file(database_id)
        return self._sql_collaboration.request_reload(database_id)

    def _hold_delayed_saves(self, database_id: str) -> None:
        self._deferred_persistence.hold_file(database_id)
        self._show_waiting_saves(database_id)

    def _release_delayed_saves(self, database_id: str) -> None:
        self._deferred_persistence.release_file(database_id)
        self._show_waiting_saves(database_id)

    def _on_kept_writes_expired(self, database_id: str = "") -> None:
        self._deferred_persistence.give_up_held_saves(database_id)
        self._show_waiting_saves(database_id)

    def _on_slow_save_state_changed(self, running: bool = False) -> None:
        if self._status_panel:
            self._status_panel.set_slow_save_running(running)

    def _on_slow_save_failed(self, result: QueuedMutationResult) -> None:
        if (
            self._is_cleaning_up
            or result.rejection_reason == MutationRejectionReason.BID_LOCKED
            or _is_stale_write(result)
        ):
            return
        if self._queued_behind_stale_write(result.database_id, result):
            self._show_unsaved_change(
                UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_AN_EARLIER
            )
            return
        self._show_unsaved_change(
            lock_holder_refusal_message(result) or unsaved_change_message(result)
        )

    def _show_waiting_saves(self, database_id: str) -> None:
        if self._status_panel and database_id == (
            self.ui_state_manager.selected_file_path or ""
        ):
            self._status_panel.set_waiting_saves(
                self._deferred_persistence.held_count(database_id)
            )

    def set_tab_widget(self, tab_widget) -> None:
        self._tab_widget = tab_widget
        self._toolbar.set_tab_widget(tab_widget)
        tab_widget.currentChanged.connect(self._on_tab_changed)
        self._sync_embedded_renderer_exposure()

    def _sync_embedded_renderer_exposure(self) -> None:
        if not self.opengl_viewer or not self._tab_widget:
            return
        self.opengl_viewer.setVisible(
            self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF
        )

    def _set_takeoff_tab_visible(self, visible: bool) -> None:
        if not self._tab_widget:
            return
        self._tab_widget.setTabVisible(TAB_INDEX_TAKEOFF, visible)
        has_summary_tab = self._tab_widget.count() > TAB_INDEX_SUMMARY
        if has_summary_tab:
            self._tab_widget.setTabVisible(TAB_INDEX_SUMMARY, visible)
        if not visible and self._tab_widget.currentIndex() in (
            (TAB_INDEX_TAKEOFF, TAB_INDEX_SUMMARY)
            if has_summary_tab
            else (TAB_INDEX_TAKEOFF,)
        ):
            self._tab_widget.setCurrentIndex(TAB_INDEX_PROJECTS)

    def _clear_staged_takeoff_restore(self) -> None:
        self._pending_takeoff_page_uids = None
        self._pending_takeoff_active_page_uid = None
        self._pending_takeoff_selected_area_uid = ""
        self._pending_takeoff_place_condition_uid = None
        self._pending_takeoff_place_condition_uids = []

    def _reset_takeoff_workspace_state(self, clear_sidebars: bool = True) -> None:
        self._takeoff_workspace_bid_ref = None
        self._unpicked_fallback_page_uid = None
        self._clear_staged_takeoff_restore()
        self._clear_pending_hotlink_named_view_focus()
        if clear_sidebars:
            self._selected_takeoff_uids = ()
            self._selection_projected_condition_uids = set()
            self._sidebar.clear_sidebars()
            if self._settings_bar:
                self._settings_bar.clear_bid()

    def _stage_takeoff_restore(
        self,
        page_uids: list[str] | None = None,
        active_page_uid: str | None = None,
        selected_area_uid: str = "",
        place_condition_uid: str | None = None,
        place_condition_uids: list[str] | None = None,
    ) -> None:
        self._page_delete_stage_token = None
        if page_uids is None:
            self._pending_takeoff_page_uids = None
            self._pending_takeoff_active_page_uid = None
        else:
            valid_page_uids = [
                uid for uid in page_uids if uid and self.project_data.get_page(uid)
            ]
            valid_active_uid = (
                active_page_uid
                if active_page_uid and self.project_data.get_page(active_page_uid)
                else None
            )
            if not valid_page_uids and not valid_active_uid:
                self._pending_takeoff_page_uids = None
                self._pending_takeoff_active_page_uid = None
            else:
                self._pending_takeoff_page_uids = valid_page_uids
                self._pending_takeoff_active_page_uid = (
                    valid_active_uid or valid_page_uids[0]
                )
        self._pending_takeoff_selected_area_uid = selected_area_uid or ""
        self._pending_takeoff_place_condition_uid = place_condition_uid
        self._pending_takeoff_place_condition_uids = list(place_condition_uids or [])

    def _resolve_takeoff_selection(self) -> tuple[list[str], str | None]:
        choice = self._resolve_takeoff_page_choice()
        return choice.page_uids, choice.active_uid

    def _resolve_takeoff_page_choice(self) -> _TakeoffPageChoice:
        if self._pending_takeoff_page_uids is not None:
            page_uids = [
                uid
                for uid in self._pending_takeoff_page_uids
                if uid and self.project_data.get_page(uid)
            ]
            active_uid = self._pending_takeoff_active_page_uid
            if active_uid and not self.project_data.get_page(active_uid):
                active_uid = None
            if not active_uid:
                active_uid = page_uids[0] if page_uids else None
            return _TakeoffPageChoice(page_uids, active_uid)
        selected_uids = [
            uid
            for uid in self.ui_state_manager.selected_page_uids
            if uid and self.project_data.get_page(uid)
        ]
        active_uid = self.ui_state_manager.active_page_uid
        if active_uid and not self.project_data.get_page(active_uid):
            active_uid = None
        if selected_uids:
            if not active_uid:
                active_uid = selected_uids[0]
            return _TakeoffPageChoice(selected_uids, active_uid)
        if active_uid:
            return _TakeoffPageChoice([], active_uid)
        target_page = self.project_data.get_last_selected_page_uid()
        if target_page and self.project_data.get_page(target_page):
            return _TakeoffPageChoice([target_page], target_page)
        first_page = self.takeoff_sidebar.get_first_page_uid()
        if first_page and self.project_data.get_page(first_page):
            return _TakeoffPageChoice([first_page], first_page, is_fallback=True)
        return _TakeoffPageChoice([], None)

    def _resolve_authoritative_page_selection(
        self,
        page_uids: list[str],
        active_page_uid: str | None,
    ) -> tuple[list[str], str | None]:
        valid_pages = [
            uid for uid in page_uids if uid and self.project_data.get_page(uid)
        ]
        active_page = (
            active_page_uid
            if active_page_uid and self.project_data.get_page(active_page_uid)
            else None
        )
        if active_page:
            return valid_pages, active_page
        if valid_pages:
            return valid_pages, valid_pages[0]
        ordered_pages = sorted(
            self.project_data.get_all_pages(),
            key=lambda page: page.sequence,
        )
        if not ordered_pages:
            return [], None
        return [ordered_pages[0].uid], ordered_pages[0].uid

    def _activate_takeoff_workspace(self) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref or not self.takeoff_sidebar:
            return
        needs_hydration = self._takeoff_workspace_bid_ref != bid_ref
        if needs_hydration:
            self.takeoff_sidebar.reset_expansion_memory()
            if self._settings_bar:
                self._read_areas_into_bar(
                    bid_ref,
                    areas_with_takeoff=(self.project_data.get_area_uids_with_takeoff()),
                    selected_uid=self._pending_takeoff_selected_area_uid or None,
                )
            if self._project_write_service.uses_sql_collaboration_mutations(
                bid_ref.file_path
            ):
                self._sidebar.load_takeoff_sidebar_from_memory(
                    bid_ref, self._bid_data_cache
                )
                self._sidebar.load_bid_layers_sidebar_from_memory()
                self._sidebar.refresh_conditions_from_memory()
            else:
                self._load_takeoff_sidebar(bid_ref)
                self._sidebar.load_bid_layers_sidebar()
                self._sidebar.load_conditions_sidebar()
                self._sidebar.update_conditions_quantities()
            self._load_condition_summary()
            highlighted = self._validate_condition_uids(
                self.ui_state_manager.highlighted_condition_uids
            )
            self._restore_sidebar_highlight(highlighted, reveal=False)
            self._takeoff_workspace_bid_ref = bid_ref
        should_restore_selection = (
            needs_hydration
            or self._pending_takeoff_page_uids is not None
            or not self.ui_state_manager.selected_page_uids
            or not self.ui_state_manager.active_page_uid
        )
        if should_restore_selection:
            choice = self._resolve_takeoff_page_choice()
            page_uids, active_uid = choice.page_uids, choice.active_uid
            self._unpicked_fallback_page_uid = (
                active_uid if choice.is_fallback else None
            )
            active_page_changed = False
            if page_uids or self._pending_takeoff_page_uids is not None:
                active_page_changed = self.takeoff_sidebar.restore_selection(
                    page_uids, active_uid
                )
            if not active_page_changed:
                self.handle_active_page_changed(active_uid)
        else:
            self._sidebar.update_conditions_quantities()
            self._sync_page_info_status()
        if (
            self._pending_takeoff_place_condition_uid
            and self._pending_takeoff_place_condition_uid
            in self.project_data.get_bid_conditions()
        ):
            if self._is_condition_placeable(self._pending_takeoff_place_condition_uid):
                if self._is_takeoff_2d_view_active():
                    self._placement.enter(
                        self._pending_takeoff_place_condition_uid,
                        self._pending_takeoff_place_condition_uids,
                    )
                else:
                    self._reset_to_select_mode()
            else:
                self._reset_to_select_mode()
        self._clear_staged_takeoff_restore()
        self.main_window.notify_takeoff_workspace_activated()
        self._sync_embedded_renderer_exposure()
        if needs_hydration:
            self._tell_unread_panels(bid_ref)

    def _read_areas_into_bar(self, bid_ref: BidRef, **projection) -> None:
        were_unread = self._settings_bar.is_unread
        self._settings_bar.load_bid_areas(bid_ref, **projection)
        if self._settings_bar.is_unread != were_unread:
            self.ui_access_manager.refresh()

    def _tell_unread_panels(self, bid_ref: BidRef) -> None:
        unread = [
            message
            for panel, message in (
                (
                    self._sidebar.bid_layers_sidebar,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
                ),
                (
                    self._sidebar.conditions_sidebar,
                    CONDITIONS_SIDEBAR_MESSAGE_THE_CONDITION_FOLDERS_COULD_NOT_BE_READ,
                ),
                (
                    self._settings_bar,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_AREAS_COULD_NOT_BE_READ,
                ),
            )
            if panel is not None and panel.is_unread
        ]
        told_bid_ref, told = self._unread_panels_told
        self._unread_panels_told = (bid_ref, frozenset(unread))
        if unread and not (told_bid_ref == bid_ref and told.issuperset(unread)):
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_OPEN_BID,
                "\n".join(unread),
            )

    def _read_layers_panel_again(self) -> None:
        if self._is_cleaning_up:
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if (
            bid_ref is not None
            and self._project_write_service.uses_sql_collaboration_mutations(
                bid_ref.file_path
            )
        ):
            if not self.project_operations.navigation_load_in_progress():
                self.handle_bid_selection(bid_ref, force=True, keep_view=True)
            return
        self._sidebar.load_bid_layers_sidebar()
        if self._sidebar.bid_layers_sidebar.is_unread:
            return
        self._sidebar.refresh_conditions_from_memory()
        self._update_native_page_textures()
        self._update_plan_view_for_active()
        self._request_or_defer_mesh_refresh(self.project_data.get_selected_page_uids())

    def _read_condition_folders_again(self) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if self._is_cleaning_up or bid_ref is None:
            return
        self._project_write_service.reload_conditions_and_notify(
            bid_ref.file_path,
            bid_ref.bid_uid,
            [],
            [CollaborationResourceType.CONDITION_FOLDER.value],
            [],
        )

    def _on_tab_changed(self, index: int) -> None:
        if self.opengl_viewer:
            self.opengl_viewer.setVisible(False)
        if index == TAB_INDEX_TAKEOFF:
            self._activate_takeoff_workspace()
            if self._is_embedded_3d_active():
                self._show_current_mesh_scene()
            self._update_export_menu_state()
            self._sync_page_info_status()
            return
        if index == TAB_INDEX_SUMMARY:
            self._load_condition_summary()
            self._update_export_menu_state()
            self._sync_page_info_status()
            return
        self._sync_page_info_status()
        self._update_export_menu_state()

    def navigate_to_takeoff_page(self, page_uid: str, named_view_uid: str = "") -> None:
        if not page_uid or not self.project_data.get_page(page_uid):
            self._clear_pending_hotlink_named_view_focus()
            return
        self._stage_hotlink_named_view_focus(page_uid, named_view_uid)
        self._stage_takeoff_restore([page_uid], page_uid)
        self._set_takeoff_tab_visible(True)
        if self._tab_widget and self._tab_widget.currentIndex() != TAB_INDEX_TAKEOFF:
            self._tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        else:
            self._activate_takeoff_workspace()

    def apply_pending_hotlink_view_focus(self) -> None:
        self._apply_pending_hotlink_named_view_focus(require_stable=True)

    def _stage_hotlink_named_view_focus(
        self, page_uid: str, named_view_uid: str
    ) -> None:
        named_view = self._resolve_hotlink_named_view(page_uid, named_view_uid)
        if named_view is None:
            self._clear_pending_hotlink_named_view_focus()
            return
        self._pending_hotlink_page_uid = page_uid
        self._pending_hotlink_named_view = named_view
        if self._should_defer_hotlink_page_visual(page_uid):
            self.plan_view.set_page_visual_reveal_deferred(True)

    def _resolve_hotlink_named_view(
        self, page_uid: str, named_view_uid: str
    ) -> NamedView | None:
        if not named_view_uid:
            return None
        for annotation in self.project_data.get_page_annotations(page_uid):
            named_view = build_named_view_from_annotation(annotation)
            if named_view and named_view.uid == named_view_uid:
                return named_view
        return None

    def _should_defer_hotlink_page_visual(self, page_uid: str) -> bool:
        if not self.plan_view:
            return False
        same_loaded_page = (
            self.plan_view.current_page_uid == page_uid
            and self.plan_view.is_view_state_stable
        )
        return not same_loaded_page

    def _clear_pending_hotlink_named_view_focus(self) -> None:
        self._pending_hotlink_page_uid = None
        self._pending_hotlink_named_view = None
        if self.plan_view:
            self.plan_view.reveal_deferred_page_visual()

    def _on_plan_view_page_fully_loaded(self) -> None:
        self._apply_pending_hotlink_named_view_focus(require_stable=True)
        self._toolbar.refresh()

    def _on_plan_view_state_changed(
        self, page_uid: str, zoom_fac: float, current_x: float, current_y: float
    ) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref or not page_uid or zoom_fac <= 0:
            return
        page = self.project_data.get_page(page_uid)
        if page:
            page.zoom_fac = zoom_fac
            page.current_x = current_x
            page.current_y = current_y
        can_persist = self.ui_access_manager.is_allowed(
            Feature.EDIT_PAGE_SETTINGS
        ) or self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )
        if not can_persist:
            return
        self._deferred_persistence.schedule_page_view_state(
            bid_ref.file_path,
            bid_ref.bid_uid,
            page_uid,
            zoom_fac,
            current_x,
            current_y,
        )

    def _apply_pending_hotlink_named_view_focus(self, require_stable: bool) -> bool:
        named_view = self._pending_hotlink_named_view
        page_uid = self._pending_hotlink_page_uid
        if not named_view or not page_uid or not self.plan_view:
            return False
        current_page_uid = self.plan_view.current_page_uid
        if current_page_uid != page_uid:
            if current_page_uid:
                self._clear_pending_hotlink_named_view_focus()
            return False
        authoritative_named_view = self._resolve_hotlink_named_view(
            page_uid, named_view.uid
        )
        if authoritative_named_view is None:
            self._clear_pending_hotlink_named_view_focus()
            return False
        named_view = authoritative_named_view
        self._pending_hotlink_named_view = named_view
        if require_stable and not self.plan_view.is_view_state_stable:
            return False
        if not self.plan_view.isVisible():
            return False
        focus_plan_view_on_named_view(self.plan_view, named_view)
        self._pending_hotlink_page_uid = None
        self._pending_hotlink_named_view = None
        self.plan_view.reveal_deferred_page_visual()
        return True

    def _apply_sidebar_highlight(self, uids: set, reveal: bool = True) -> bool:
        if self._nav.is_refreshing:
            return False
        self.ui_state_manager.set_highlighted_conditions(uids)
        if self.conditions_sidebar:
            self.conditions_sidebar.highlight_conditions(uids, reveal=reveal)
        return True

    def highlight_sidebar(self, uids: set, reveal: bool = True) -> None:
        self._selection_projected_condition_uids = set()
        if self._apply_sidebar_highlight(uids, reveal=reveal):
            self._toolbar.refresh()

    def _restore_sidebar_highlight(self, uids: set, reveal: bool = False) -> None:
        takeoff_owned = self._selection_projected_condition_uids == set(uids)
        if self._apply_sidebar_highlight(uids, reveal=reveal):
            self._toolbar.refresh()
        if not takeoff_owned:
            self._selection_projected_condition_uids = set()

    def _is_takeoff_2d_view_active(self) -> bool:
        return self._toolbar.is_takeoff_2d_view_active()

    def _set_plan_select_mode(self) -> None:
        if self.plan_view:
            self.plan_view.reset_ctrl_held()
            self.plan_view.set_cursor_mode(CURSOR_MODE_SELECT)
        self._toolbar.set_select_checked()

    def _active_layer_tool_snapshot(
        self, layer_uid: str | None
    ) -> _SuspendedLayerTool | None:
        if not self.plan_view:
            return None
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if bid_ref is None:
            return None
        bid_owner = self.project_data.get_bid(bid_ref)
        if bid_owner is None:
            return None
        layer_key = str(layer_uid) if layer_uid is not None else None
        if self.plan_view.cursor_mode == CURSOR_MODE_ANNOTATION_PLACE:
            annotation_layer_uid = self.project_data.get_annotation_layer_uid()
            if annotation_layer_uid:
                annotation_layer_key = str(annotation_layer_uid)
                if layer_key is None or layer_key == annotation_layer_key:
                    annotation_type = self.plan_view.annotation_place_type
                    if annotation_type:
                        return _SuspendedLayerTool(
                            annotation_layer_key,
                            CURSOR_MODE_ANNOTATION_PLACE,
                            bid_ref,
                            bid_owner,
                            self.plan_view.tool_revision,
                            annotation_type=annotation_type,
                        )
        condition_uid = (
            self.plan_view.place_condition_uid
            if self.plan_view.cursor_mode == CURSOR_MODE_PLACE
            else None
        )
        if condition_uid:
            conditions = self.project_data.get_bid_conditions()
            condition_uids = tuple(
                dict.fromkeys(
                    str(uid)
                    for uid in self.ui_state_manager.place_condition_uids
                    if uid
                )
            )
            if condition_uid not in condition_uids:
                return None
            condition_identities = tuple(
                (uid, conditions[uid]) for uid in condition_uids if uid in conditions
            )
            if len(condition_identities) != len(condition_uids):
                return None
            matching_layers = {
                str(condition.layer_uid)
                for _uid, condition in condition_identities
                if condition.layer_uid
            }
            if matching_layers and (layer_key is None or layer_key in matching_layers):
                condition = conditions[condition_uid]
                condition_layer_key = str(condition.layer_uid or layer_key or "")
                return _SuspendedLayerTool(
                    layer_key or condition_layer_key,
                    CURSOR_MODE_PLACE,
                    bid_ref,
                    bid_owner,
                    self.plan_view.tool_revision,
                    condition_uid=condition_uid,
                    condition_identities=condition_identities,
                )
        return None

    def _suspend_active_layer_tool(self, layer_uid: str | None = None) -> None:
        suspended = self._active_layer_tool_snapshot(layer_uid)
        if suspended is None:
            return
        self._set_plan_select_mode()
        self._suspended_layer_tool = replace(
            suspended,
            tool_revision=self.plan_view.tool_revision,
        )

    def _restore_suspended_layer_tool(self, layer_uid: str | None = None) -> None:
        suspended = self._suspended_layer_tool
        if suspended is None or not self.plan_view:
            return
        layer_key = str(layer_uid) if layer_uid is not None else None
        if layer_key is not None and suspended.layer_uid != layer_key:
            return
        if self.plan_view.cursor_mode != CURSOR_MODE_SELECT:
            self._suspended_layer_tool = None
            return
        if self.plan_view.tool_revision != suspended.tool_revision:
            self._suspended_layer_tool = None
            return
        if (
            self.ui_state_manager.get_selected_bid_ref() != suspended.bid_ref
            or self.project_data.get_bid(suspended.bid_ref) is not suspended.bid_owner
        ):
            self._suspended_layer_tool = None
            return
        if suspended.mode == CURSOR_MODE_ANNOTATION_PLACE and suspended.annotation_type:
            if self.ui_access_manager.is_allowed(Feature.PLACE_ANNOTATIONS):
                self.plan_view.activate_annotation_placement(suspended.annotation_type)
        elif suspended.mode == CURSOR_MODE_PLACE and suspended.condition_uid:
            conditions = self.project_data.get_bid_conditions()
            condition = conditions.get(suspended.condition_uid)
            captured_identities = suspended.condition_identities
            captured_type = condition.condition_type if condition is not None else None
            if (
                captured_identities
                and all(
                    conditions.get(uid) is owner
                    and owner.layer_visible
                    and owner.condition_type == captured_type
                    for uid, owner in captured_identities
                )
                and condition.layer_visible
                and self._is_takeoff_2d_view_active()
                and self.ui_access_manager.is_allowed(Feature.PLACE_PLAN_ITEMS)
            ):
                self._placement.enter(
                    suspended.condition_uid,
                    [uid for uid, _owner in captured_identities],
                )
        self._suspended_layer_tool = None

    def _canonical_takeoff_selection(
        self, uids: list
    ) -> tuple[tuple[str, ...], set[str]]:
        condition_uid_by_takeoff = {
            takeoff.uid: takeoff.condition_uid
            for takeoff in self.project_data.get_all_takeoffs()
        }
        selected = tuple(
            sorted({uid for uid in uids if uid in condition_uid_by_takeoff})
        )
        condition_uids = {condition_uid_by_takeoff[uid] for uid in selected}
        return selected, condition_uids

    def _project_takeoff_selection_conditions(
        self,
        condition_uids: set[str],
        *,
        selection_changed: bool,
        selection_command_applied: bool = False,
        release_projection: bool = True,
    ) -> bool:
        current = set(self.ui_state_manager.highlighted_condition_uids)
        previously_projected = set(self._selection_projected_condition_uids)
        if condition_uids:
            sidebar_projection = (
                set(self.conditions_sidebar.get_selected_condition_uids())
                if self.conditions_sidebar
                else set(condition_uids)
            )
            projection_complete = (
                current == condition_uids and sidebar_projection == condition_uids
            )
            if projection_complete:
                if previously_projected:
                    self._selection_projected_condition_uids = set(condition_uids)
                return False
            takeoff_owns_highlight = bool(previously_projected)
            if takeoff_owns_highlight or selection_changed or selection_command_applied:
                self._selection_projected_condition_uids = set(condition_uids)
                takeoff_owns_highlight = True
            if not takeoff_owns_highlight:
                return False
            return self._apply_sidebar_highlight(condition_uids)
        placement_owns_highlight = bool(
            self._placement.is_active
            and self._placement.condition_uid
            and self._placement.condition_uid in previously_projected
        )
        selection_owns_highlight = bool(
            previously_projected and current.issubset(previously_projected)
        )
        if not selection_owns_highlight or placement_owns_highlight:
            return False
        if not release_projection:
            self._selection_projected_condition_uids = set()
            return False
        if not current:
            self._selection_projected_condition_uids = set()
            return False
        projection_changed = self._apply_sidebar_highlight(set())
        if projection_changed:
            self._selection_projected_condition_uids = set()
        return projection_changed

    _unpicked_fallback_page_uid: str | None = None
    _SOURCE_2D = "2d"
    _SOURCE_3D = "3d_embedded"
    _SOURCE_3D_WINDOW = "3d_window"
    _SOURCE_MODEL = "model"

    def _sync_selection(
        self,
        source: str,
        takeoff_uids: list,
        *,
        selection_command_applied: bool = False,
        release_projection: bool = True,
    ) -> None:
        if self._placement is None or self._nav is None:
            return
        selected_uids, cond_uids = self._canonical_takeoff_selection(takeoff_uids)
        previous_selection = self._selected_takeoff_uids
        selection_changed = selected_uids != previous_selection
        self._selected_takeoff_uids = selected_uids
        projection_changed = self._project_takeoff_selection_conditions(
            cond_uids,
            selection_changed=selection_changed,
            selection_command_applied=selection_command_applied,
            release_projection=release_projection,
        )
        if not selection_changed:
            if (
                (projection_changed or source == self._SOURCE_2D)
                and self._tab_widget
                and self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF
            ):
                self._toolbar.refresh()
            return
        if selected_uids:
            mirrored_uids = list(selected_uids)
            if source != self._SOURCE_2D and self.plan_view:
                self.plan_view.set_selected_uids(set(selected_uids), emit=False)
            if source != self._SOURCE_3D and self.opengl_viewer:
                self.opengl_viewer.set_selected_takeoffs(mirrored_uids)
            if source != self._SOURCE_3D_WINDOW and self._mesh_window:
                self._mesh_window.set_selected_takeoffs(mirrored_uids)
        else:
            if source != self._SOURCE_2D and self.plan_view:
                self.plan_view.clear_selection(emit=False)
            if source != self._SOURCE_3D and self.opengl_viewer:
                self.opengl_viewer.set_selected_takeoffs([])
            if source != self._SOURCE_3D_WINDOW and self._mesh_window:
                self._mesh_window.set_selected_takeoffs([])
        if self._tab_widget and self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF:
            self._toolbar.refresh()

    def _on_3d_mesh_clicked(self, takeoff_uids: list) -> None:
        if not self.ui_access_manager.is_allowed(Feature.SELECT_PLAN_ITEMS):
            return
        self._sync_selection(self._SOURCE_3D, takeoff_uids)

    def _on_takeoff_selection_changed(self, uids: list) -> None:
        if self._placement is None or self._nav is None:
            return
        self._sync_selection(self._SOURCE_2D, uids)
        self._restore_project_tree_bid_selection_if_needed()

    def _on_plan_page_selection_reset(self) -> None:
        if self._placement is None or self._nav is None:
            return
        self._sync_selection(self._SOURCE_2D, [], release_projection=False)
        self._restore_project_tree_bid_selection_if_needed()

    def _on_takeoff_selection_command_applied(self, uids: list) -> None:
        if self._placement is None or self._nav is None:
            return
        self._sync_selection(
            self._SOURCE_2D,
            uids,
            selection_command_applied=True,
        )
        self._restore_project_tree_bid_selection_if_needed()

    def _on_backout_mode_changed(self, _active: bool) -> None:
        self._toolbar.refresh_backout_action()

    def _on_backout_toggled(self, checked: bool) -> None:
        if not self.plan_view:
            self._toolbar.refresh_backout_action()
            return
        if checked:
            parent_uid = self._toolbar.current_backout_candidate_uid()
            if not parent_uid:
                self._toolbar.refresh_backout_action()
                return
            if not self.plan_view.enter_backout_mode(parent_uid):
                self._toolbar.refresh_backout_action()
                return
            takeoff = self.plan_view.get_takeoff(parent_uid)
            condition_uid = takeoff.condition_uid if takeoff else None
            if not condition_uid or not self._placement.enter(
                condition_uid, [condition_uid]
            ):
                self.plan_view.cancel_backout_mode()
                self._toolbar.refresh_backout_action()
                return
            self._toolbar.refresh_backout_action()
            return
        self.plan_view.cancel_backout_mode()
        self._toolbar.refresh_backout_action()

    def _on_text_annotation_edit_mode_changed(self, active: bool) -> None:
        self.ui_access_manager.set_text_annotation_edit_active(
            active, surface_id=MAIN_PLAN_SURFACE_ID
        )
        self._update_menu_state()

    def _setup_event_subscriptions(self) -> None:
        self._subscribe(AppEvents.FILE_OPENED, self._on_file_opened)
        self._subscribe(
            AppEvents.DATABASE_REFRESHED, self._invalidate_refreshed_image_sources
        )
        self._subscribe(AppEvents.DATABASE_REFRESHED, self._on_database_refreshed)
        self._subscribe(AppEvents.PAGE_METADATA_CHANGED, self._on_page_metadata_changed)
        self._subscribe(
            AppEvents.DATABASE_CAPABILITIES_CHANGED,
            self._on_database_capabilities_changed,
        )
        self._subscribe(AppEvents.TAKEOFFS_CHANGED, self._on_takeoffs_changed)
        self._subscribe(AppEvents.ANNOTATIONS_CHANGED, self._on_annotations_changed)
        self._subscribe(
            AppEvents.ANNOTATION_LIFETIMES_DELETED,
            self._on_annotation_lifetimes_deleted,
        )
        self._subscribe(
            AppEvents.PENDING_PLAN_MUTATIONS_CHANGED,
            self._on_pending_plan_mutations_changed,
        )
        self._subscribe(
            AppEvents.PLAN_EDIT_REFUSAL_CHANGED,
            self._on_plan_edit_refusal_changed,
        )
        self._subscribe(AppEvents.LOCK_REFUSAL_NOTICE, self._on_lock_refusal_notice)
        self._subscribe(AppEvents.STATUS_NOTICE, self._on_status_notice)
        self._subscribe(
            AppEvents.CONDITIONS_CHANGED,
            self._on_conditions_changed,
        )
        self._subscribe(AppEvents.REMOTE_AREAS_CHANGED, self._on_remote_areas_changed)
        self._subscribe(AppEvents.BID_AREAS_DELETED, self._on_bid_areas_deleted)
        self._subscribe(
            AppEvents.REMOTE_BID_CONTENT_CHANGED,
            self._invalidate_refreshed_image_sources,
        )
        self._subscribe(
            AppEvents.REMOTE_BID_CONTENT_CHANGED,
            self._on_remote_bid_content_changed,
        )
        self._subscribe(
            AppEvents.REMOTE_HIERARCHY_CHANGED,
            self._on_remote_hierarchy_changed,
        )
        self._subscribe(
            AppEvents.REMOTE_PLAN_PROJECTION_REQUESTED,
            self._on_remote_plan_projection_requested,
        )
        self._subscribe(
            AppEvents.COLLABORATION_STATE_CHANGED,
            self._on_collaboration_state_changed,
        )
        self._subscribe(
            AppEvents.KEPT_WRITES_EXPIRED,
            self._on_kept_writes_expired,
        )
        self._subscribe(
            AppEvents.SLOW_SAVE_STATE_CHANGED,
            self._on_slow_save_state_changed,
        )
        self._subscribe(AppEvents.SLOW_SAVE_FAILED, self._on_slow_save_failed)
        self._subscribe(
            AppEvents.COLLABORATION_MUTATION_STATE_CHANGED,
            self._on_collaboration_mutation_state_changed,
        )
        self._subscribe(AppEvents.PRESENCE_CHANGED, self._on_presence_changed)
        self._subscribe(
            AppEvents.BID_LOCKED_REJECTION,
            self._on_bid_locked_rejection,
        )
        self._subscribe(
            AppEvents.REMOTE_MASTER_DATA_CHANGED,
            self._on_remote_master_data_changed,
        )
        self._subscribe(
            AppEvents.FULL_RECONCILIATION_REQUIRED,
            self._on_full_reconciliation_required,
        )
        self._subscribe(
            AppEvents.SYNCHRONIZATION_CONFLICT,
            self._on_synchronization_conflict,
        )
        self._subscribe(AppEvents.EDIT_LEASE_LOST, self._on_edit_lease_lost)
        self._subscribe(AppEvents.FILE_UNLOADED, self._on_file_unloaded)
        self._subscribe(AppEvents.FILE_SELECTED, self._on_file_selected)
        self._subscribe(AppEvents.APP_CONFIG_UPDATED, self._on_app_config_updated)
        self._subscribe(
            AppEvents.LICENSE_STATUS_CHANGED, self._on_license_status_changed
        )
        self._subscribe(AppEvents.NATIVE_SCENE_UPDATED, self._on_native_scene_updated)
        self._subscribe(AppEvents.OST_STATUS_CHANGED, self._on_ost_status_changed)

    def _subscribe(self, event_name: str, callback) -> None:
        self.event_bus.subscribe(event_name, callback)
        self._subscriptions.append((event_name, callback))

    def _update_export_menu_state(self) -> None:
        self._update_menu_state()
        self._toolbar.refresh()

    def _update_menu_state(self) -> None:
        self.main_window.menu_controller.update_menu_states()

    def refresh_conditions_ui(self) -> None:
        self._sidebar.refresh_conditions_from_memory()
        self._viewer.update_plan_view_for_active()

    def request_collaboration_edit(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        callback: Callable[[EditLeaseResult], None],
        *,
        dependency_resources: tuple[ResourceRef, ...] = (),
        operation_id: str = "",
        owning_surface: str = "desktop",
    ) -> None:
        def resolved(result: EditLeaseResult) -> None:
            if self._is_cleaning_up:
                if result.handle is not None:
                    self._sql_collaboration.end_edit_lease(result.handle)
                callback(
                    EditLeaseResult(
                        False,
                        UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_WAS_CANCELLED_WHILE_THE,
                    )
                )
                return
            if not self._collaboration_edit_context_is_current(
                database_id, resources, owning_surface
            ):
                if result.handle is not None:
                    self._sql_collaboration.end_edit_lease(result.handle)
                callback(
                    EditLeaseResult(
                        False,
                        UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_WAS_CANCELLED_BECAUSE_ITS,
                    )
                )
                return
            if not result.granted:
                self._report_lock_refusal(
                    result.message
                    or UI_EVENT_COORDINATOR_MESSAGE_THE_EDIT_LEASE_COULD_NOT_BE,
                    EDIT_LEASE_REFUSED,
                    resources,
                )
            callback(result)

        self._sql_collaboration.request_local_edit(
            database_id,
            resources,
            resolved,
            dependency_resources=dependency_resources,
            operation_id=operation_id,
            owning_surface=owning_surface,
        )

    def _collaboration_edit_context_is_current(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        owning_surface: str,
    ) -> bool:
        if (
            owning_surface == "condition-sidebar"
            and self._tab_widget.currentIndex() != TAB_INDEX_TAKEOFF
        ):
            return False
        if normalize_path(
            self.ui_state_manager.selected_file_path or ""
        ) != normalize_path(database_id):
            return False
        bid_uids = {
            str(resource.bid_uid)
            for resource in resources
            if resource.bid_uid is not None
        }
        if not bid_uids:
            return True
        selected_bid = self.ui_state_manager.get_selected_bid_ref()
        return bool(
            len(bid_uids) == 1
            and selected_bid is not None
            and normalize_path(selected_bid.file_path) == normalize_path(database_id)
            and str(selected_bid.bid_uid) in bid_uids
        )

    def end_collaboration_edit(self, handle: EditLeaseHandle) -> None:
        self._sql_collaboration.end_edit_lease(handle)

    def _exec_with_collaboration_lease(
        self,
        build_dialog: Callable[[], QtWidgets.QDialog | None],
        database_id: str,
        resources: tuple[ResourceRef, ...],
        after_close: Callable[[QtWidgets.QDialog, bool], None] | None = None,
        lease_session: ModalEditLeaseSession | None = None,
        *,
        operation_id: str,
    ) -> None:
        database_owner = next(
            (
                entry
                for entry in self.project_data.get_hierarchy().loaded_files
                if normalize_path(entry.file_path) == normalize_path(database_id)
            ),
            None,
        )
        validate_database_owner = database_owner is not None

        def database_owner_is_current() -> bool:
            if not validate_database_owner:
                return True
            return any(
                entry is database_owner
                for entry in self.project_data.get_hierarchy().loaded_files
                if normalize_path(entry.file_path) == normalize_path(database_id)
            )

        terminal_delivered = False
        handled_lease = None

        def resolved(result: EditLeaseResult) -> None:
            nonlocal terminal_delivered, handled_lease
            if terminal_delivered:
                if result.handle is not None and result.handle != handled_lease:
                    self.end_collaboration_edit(result.handle)
                return
            terminal_delivered = True
            handled_lease = result.handle
            executed = False
            dialog = None
            try:
                if result.granted:
                    if lease_session is not None:
                        lease_session.accept_initial_lease(result)
                    if database_owner_is_current():
                        notify_values_may_be_stale(self.event_bus, result)
                        dialog = build_dialog()
                    if dialog is not None and isValid(dialog):
                        if lease_session is not None:
                            lease_session.bind_dialog(dialog)
                        exec_with_ost_blocking(dialog, self.event_bus)
                        executed = isValid(dialog)
            finally:
                if lease_session is not None:
                    lease_session.close()
                elif result.handle is not None:
                    self.end_collaboration_edit(result.handle)
                if dialog is not None:
                    try:
                        if after_close is not None:
                            after_close(dialog, executed)
                    finally:
                        try:
                            dialog.cleanup()
                        finally:
                            delete_later_if_valid(dialog)

        self.request_collaboration_edit(
            database_id,
            resources,
            resolved,
            operation_id=operation_id,
            owning_surface="main-window-dialog",
        )

    def can_renumber_conditions(self) -> bool:
        return self._condition_handler.can_renumber_conditions()

    def renumber_conditions(self) -> None:
        self._condition_handler.on_renumber_requested()

    def open_areas_dialog(self) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )

        def read_areas():
            return (
                self.project_data.get_bid_area_snapshot()
                if uses_sql_queue
                else self._project_read_service.get_bid_areas_to_edit(
                    bid_ref.file_path, bid_ref.bid_uid
                )
            )

        areas = read_areas()
        if areas is None:
            return
        area_bid_uid = (
            int(bid_ref.bid_uid) if str(bid_ref.bid_uid).isdecimal() else None
        )
        area_resource = ResourceRef(
            CollaborationResourceType.AREAS_COLLECTION.value,
            bid_ref.bid_uid,
            area_bid_uid,
        )
        area_resources = (
            area_resource,
            *(ResourceRef("area", str(area.uid), area_bid_uid) for area in areas),
        )
        lease_session = (
            ModalEditLeaseSession(
                self,
                bid_ref.file_path,
                area_resources,
                "BidAreasDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def save_fn(changes):
            return self._save_bid_areas_from_dialog(bid_ref, changes)

        def build_dialog():
            areas = read_areas()
            if areas is None:
                return None
            return BidAreasDialog(
                self._icon_provider,
                parent=self.main_window,
                bid_areas=areas,
                save_callbacks=BidAreasSaveCallbacks(
                    save_fn=save_fn,
                    save_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: self._save_bid_areas_async(
                                bid_ref,
                                changes,
                                lease_completed,
                                edit_lease_handle=handle,
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                ),
                used_uids_fn=self.project_data.get_area_uids_with_takeoff,
                has_license=True,
                bid_ref=bid_ref,
                workspace_state_model=self._workspace_state_model,
            )

        def after_close(dialog, executed: bool) -> None:
            if (
                executed
                and dialog.has_saved_changes()
                and not uses_sql_queue
                and not self._project_write_service.reload_and_notify(bid_ref.file_path)
            ):
                show_warning(
                    self.main_window,
                    UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED,
                )

        self._exec_with_collaboration_lease(
            build_dialog,
            bid_ref.file_path,
            area_resources,
            after_close,
            lease_session,
            operation_id="BidAreasDialog",
        )

    def _save_bid_areas_from_dialog(self, bid_ref, changes):
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return locked_bid_save_result(self.ui_access_manager)
        result = self.save_for_dialog(
            bid_ref.file_path,
            lambda: self._project_write_service.save_bid_areas_result(
                bid_ref.file_path,
                bid_ref.bid_uid,
                changes,
                publish_database_refreshed_after_write=False,
            ),
        )
        if not result.write_success:
            return result
        if result.refresh_failed:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                UI_EVENT_COORDINATOR_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED,
            )
        return result

    def _save_bid_areas_async(
        self,
        bid_ref,
        changes,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        if not self._page_edit_allowed_or_lock_told(bid_ref):
            completed(False, None)
            return False

        def finish(result: QueuedMutationResult) -> None:
            if result.outcome_status in (
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            ):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                authoritative = result.authoritative_result
                maps = dict(authoritative.created_uid_maps) if authoritative else {}
                completed(True, dict(maps.get("areas", ())))
                return
            if result.rejection_reason == MutationRejectionReason.BID_LOCKED:
                self._show_bid_areas_locked()
            else:
                self.present_queued_mutation_error(
                    bid_ref.file_path,
                    UI_EVENT_COORDINATOR_TITLE_BID_AREAS,
                    result,
                )
            completed(False, None)

        try:
            if edit_lease_handle is None:
                self._project_write_service.queue_bid_areas_save(
                    bid_ref.file_path, bid_ref.bid_uid, changes, finish
                )
            else:
                self._project_write_service.queue_bid_areas_save(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    changes,
                    finish,
                    edit_lease_handle=edit_lease_handle,
                )
        except ActiveBidLockedError:
            logger.warning("Bid Areas blocked: the active bid is locked")
            self._show_bid_areas_locked()
            return False
        except (RuntimeError, ValueError) as exc:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_BID_AREAS,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        return True

    def _show_bid_areas_locked(self) -> None:
        show_warning(
            self.main_window,
            UI_EVENT_COORDINATOR_TITLE_BID_AREAS,
            locked_bid_save_message(),
        )

    def save_bid_areas_async(self, bid_ref, changes, completed) -> bool:
        return self._save_bid_areas_async(bid_ref, changes, completed)

    def open_employees_dialog(self) -> None:
        file_path = self._editable_master_data_file_path()
        if not file_path:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            file_path
        )

        def read_values():
            if uses_sql_queue:
                return (
                    self.project_data.get_employee_snapshot(file_path),
                    self.project_data.get_pay_class_snapshot(file_path),
                )
            return self._project_read_service.get_employees_and_pay_classes(file_path)

        values = read_values()
        if values is None:
            return
        employees, pay_classes = values
        told = []
        resources = (
            ResourceRef(
                CollaborationResourceType.EMPLOYEES_COLLECTION.value, "database"
            ),
            ResourceRef(
                CollaborationResourceType.PAY_CLASSES_COLLECTION.value, "database"
            ),
            *(ResourceRef("employee", str(item.uid)) for item in employees),
            *(ResourceRef("pay_class", str(item.uid)) for item in pay_classes),
        )
        lease_session = (
            ModalEditLeaseSession(
                self,
                file_path,
                resources,
                "EmployeesDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def build_dialog():
            values = read_values()
            if values is None:
                return None
            employees, pay_classes = values
            return EmployeesDialog(
                self._icon_provider,
                parent=self.main_window,
                employees=employees,
                sources=EmployeesDialogSources(
                    event_bus=self.event_bus,
                    database_id=file_path,
                    reload_employees_fn=read_values,
                    used_uids_fn=lambda: (
                        self.project_data
                        if uses_sql_queue
                        else self._project_read_service
                    ).get_master_data_uids_in_use(file_path, "employees"),
                    pay_class_usage_fn=lambda: (
                        self.project_data
                        if uses_sql_queue
                        else self._project_read_service
                    ).get_master_data_uids_in_use(file_path, "pay_classes"),
                    save_fn=lambda changes: self._save_master_employees_result(
                        file_path, changes, told
                    ),
                    save_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_data_async(
                                    file_path,
                                    UI_EVENT_COORDINATOR_TITLE_EMPLOYEES,
                                    self._project_write_service.queue_employees_save,
                                    changes,
                                    lease_completed,
                                    "employees",
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    pay_classes_save_fn=lambda changes: self._save_master_pay_classes(
                        file_path, changes, told
                    ),
                    pay_classes_save_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_data_async(
                                    file_path,
                                    UI_EVENT_COORDINATOR_TITLE_PAYROLL_CLASSES,
                                    self._project_write_service.queue_pay_classes_save,
                                    changes,
                                    lease_completed,
                                    "pay_classes",
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                ),
                pay_classes=pay_classes,
                menu_mode=True,
                workspace_state_model=self._workspace_state_model,
            )

        self._exec_with_collaboration_lease(
            build_dialog,
            file_path,
            resources,
            lease_session=lease_session,
            operation_id="EmployeesDialog",
        )

    def open_job_statuses_dialog(self) -> None:
        file_path = self._editable_master_data_file_path()
        if not file_path:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            file_path
        )

        def read_job_statuses():
            if uses_sql_queue:
                return self.project_data.get_job_status_snapshot(file_path)
            return self._project_read_service.get_job_statuses(file_path)

        job_statuses = read_job_statuses()
        if job_statuses is None:
            return
        told = []
        resources = (
            ResourceRef(
                CollaborationResourceType.JOB_STATUSES_COLLECTION.value,
                "database",
            ),
            *(ResourceRef("job_status", str(item.uid)) for item in job_statuses),
        )
        lease_session = (
            ModalEditLeaseSession(
                self,
                file_path,
                resources,
                "JobStatusesDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def build_dialog():
            job_statuses = read_job_statuses()
            if job_statuses is None:
                return None
            return JobStatusesDialog(
                self._icon_provider,
                parent=self.main_window,
                job_statuses=job_statuses,
                callbacks=JobStatusesDialogCallbacks(
                    event_bus=self.event_bus,
                    database_id=file_path,
                    reload_fn=read_job_statuses,
                    used_uids_fn=lambda: (
                        self.project_data
                        if uses_sql_queue
                        else self._project_read_service
                    ).get_master_data_uids_in_use(file_path, "job_statuses"),
                    save_fn=lambda changes: self._save_master_job_statuses(
                        file_path, changes, told
                    ),
                    save_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_data_async(
                                    file_path,
                                    UI_EVENT_COORDINATOR_TITLE_JOB_STATUSES,
                                    self._project_write_service.queue_job_statuses_save,
                                    changes,
                                    lease_completed,
                                    "job_statuses",
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                ),
                menu_mode=True,
                workspace_state_model=self._workspace_state_model,
            )

        self._exec_with_collaboration_lease(
            build_dialog,
            file_path,
            resources,
            lease_session=lease_session,
            operation_id="JobStatusesDialog",
        )

    def open_condition_types_dialog(self) -> None:
        file_path = self._editable_master_data_file_path()
        if not file_path:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            file_path
        )
        resources = (
            ResourceRef(
                CollaborationResourceType.CONDITION_TYPES_COLLECTION.value,
                "database",
            ),
        )

        def read_condition_types():
            values = (
                self.project_data.get_cdn_types()
                if uses_sql_queue
                else self._project_read_service.read_cdn_types(file_path)
            )
            return None if values is None else list(values.values())

        def tell_unread():
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_CONDITION_TYPES,
                UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ,
            )

        condition_types = read_condition_types()
        if condition_types is None:
            tell_unread()
            return
        resources = (
            *resources,
            *(ResourceRef("condition_type", str(item.uid)) for item in condition_types),
        )
        lease_session = (
            ModalEditLeaseSession(
                self,
                file_path,
                resources,
                "ConditionTypesDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def build_dialog():
            condition_types = read_condition_types()
            if condition_types is None:
                tell_unread()
                return None
            shown_types = SavedEntryList(
                read_condition_types, tell_unread, condition_types
            )

            def reload_condition_types():
                if shown_types.read() is None:
                    tell_unread()
                return shown_types.entries

            def save_condition_types(changes):
                created_uids = self._save_master_condition_types(
                    file_path,
                    with_shown_names(changes, shown_types.entries),
                    shown_types.note_told,
                )
                created = created_condition_types(changes, created_uids or {})
                if created:
                    shown_types.keep([*shown_types.entries, *created])
                return created_uids

            return ConditionTypesDialog(
                self._icon_provider,
                parent=self.main_window,
                condition_types=condition_types,
                callbacks=ConditionTypesDialogCallbacks(
                    save_fn=save_condition_types,
                    save_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_condition_types_async(
                                    file_path,
                                    changes,
                                    lease_completed,
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    blocked_delete_uids_fn=(lambda _uids: set())
                    if uses_sql_queue
                    else lambda uids: blocked_condition_type_delete_uids(
                        self._project_write_service, file_path, uids
                    ),
                    delete_fn=lambda uids: self._delete_master_condition_types(
                        file_path, uids
                    ),
                    reload_fn=reload_condition_types,
                ),
                has_license=True,
                menu_mode=True,
                workspace_state_model=self._workspace_state_model,
            )

        self._exec_with_collaboration_lease(
            build_dialog,
            file_path,
            resources,
            lease_session=lease_session,
            operation_id="ConditionTypesDialog",
        )

    def open_payroll_classes_dialog(self) -> None:
        file_path = self._editable_master_data_file_path()
        if not file_path:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            file_path
        )

        def read_pay_classes():
            if uses_sql_queue:
                return self.project_data.get_pay_class_snapshot(file_path)
            values = self._project_read_service.get_employees_and_pay_classes(file_path)
            return None if values is None else values[1]

        pay_classes = read_pay_classes()
        if pay_classes is None:
            return
        told = []
        resources = (
            ResourceRef(
                CollaborationResourceType.PAY_CLASSES_COLLECTION.value,
                "database",
            ),
            *(ResourceRef("pay_class", str(item.uid)) for item in pay_classes),
        )
        lease_session = (
            ModalEditLeaseSession(
                self,
                file_path,
                resources,
                "PayrollClassListDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def build_dialog():
            pay_classes = read_pay_classes()
            if pay_classes is None:
                return None
            return PayrollClassListDialog(
                self._icon_provider,
                parent=self.main_window,
                pay_classes=pay_classes,
                sources=PayrollClassDialogSources(
                    event_bus=self.event_bus,
                    database_id=file_path,
                    reload_pay_classes_fn=read_pay_classes,
                    used_uids_fn=lambda: (
                        self.project_data
                        if uses_sql_queue
                        else self._project_read_service
                    ).get_master_data_uids_in_use(file_path, "pay_classes"),
                    save_fn=lambda changes: self._save_master_pay_classes(
                        file_path, changes, told
                    ),
                    save_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_data_async(
                                    file_path,
                                    UI_EVENT_COORDINATOR_TITLE_PAYROLL_CLASSES,
                                    self._project_write_service.queue_pay_classes_save,
                                    changes,
                                    lease_completed,
                                    "pay_classes",
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                ),
                menu_mode=True,
                workspace_state_model=self._workspace_state_model,
            )

        self._exec_with_collaboration_lease(
            build_dialog,
            file_path,
            resources,
            lease_session=lease_session,
            operation_id="PayrollClassListDialog",
        )

    def open_default_layers_dialog(self) -> None:
        file_path = self._editable_master_data_file_path()
        if not file_path:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            file_path
        )
        reload_layers = (
            (lambda: self.project_data.get_default_layer_snapshot(file_path))
            if uses_sql_queue
            else (lambda: self._project_read_service.get_default_layers(file_path))
        )
        resources = (
            ResourceRef(
                CollaborationResourceType.DEFAULT_LAYERS_COLLECTION.value,
                "database",
            ),
        )
        lease_session = (
            ModalEditLeaseSession(
                self,
                file_path,
                resources,
                "LayersDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def build_dialog():
            layers = reload_layers()
            if layers is None:
                show_warning(
                    self.main_window,
                    UI_EVENT_COORDINATOR_TITLE_DEFAULT_LAYERS,
                    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
                )
                return None
            shown_layers = SavedEntryList(
                reload_layers,
                lambda: show_warning(
                    self.main_window,
                    UI_EVENT_COORDINATOR_TITLE_DEFAULT_LAYERS,
                    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
                ),
                layers,
            )

            def insert_layer(name, after_sequence):
                layer_uid = self._insert_default_layer_from_dialog(
                    file_path, name, after_sequence, shown_layers.note_told
                )
                if layer_uid:
                    saved = BidLayer(
                        uid=layer_uid,
                        bid_uid="",
                        name=name,
                        show=True,
                        sequence=after_sequence + 1,
                        is_template=True,
                        is_locked=True,
                    )
                    shown_layers.keep(with_saved_layer(shown_layers.entries, saved))
                return layer_uid

            return LayersDialog(
                self._icon_provider,
                parent=self.main_window,
                layers=layers,
                callbacks=LayersDialogCallbacks(
                    reload_fn=shown_layers.read,
                    insert_fn=insert_layer,
                    delete_many_fn=lambda layer_uids: (
                        self._delete_default_layers_from_dialog(file_path, layer_uids)
                    ),
                    update_show_fn=lambda layer_uid, show: (
                        self._update_default_layer_show_from_dialog(
                            file_path, layer_uid, show
                        )
                    ),
                    update_all_show_fn=lambda show: (
                        self._update_all_default_layers_show_from_dialog(
                            file_path, show
                        )
                    ),
                    update_name_fn=lambda layer_uid, name: (
                        self._update_default_layer_name_from_dialog(
                            file_path,
                            layer_uid,
                            name,
                            shown_name(shown_layers.entries, layer_uid),
                        )
                    ),
                    move_fn=lambda layer_uid, neighbor_uid: (
                        self._move_default_layer_from_dialog(
                            file_path, layer_uid, neighbor_uid
                        )
                    ),
                    insert_async_fn=(
                        lambda name, sequence, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_default_layer_async(
                                    file_path,
                                    UI_EVENT_COORDINATOR_TITLE_NEW_DEFAULT_LAYER,
                                    lambda callback: (
                                        self._project_write_service.queue_default_layer_insert(
                                            file_path,
                                            name,
                                            sequence,
                                            callback,
                                            edit_lease_handle=handle,
                                        )
                                    ),
                                    lease_completed,
                                    "default_layers",
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    delete_many_async_fn=(
                        lambda uids, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_default_layer_async(
                                    file_path,
                                    UI_EVENT_COORDINATOR_TITLE_DELETE_DEFAULT_LAYER,
                                    lambda callback: (
                                        self._project_write_service.queue_default_layers_delete(
                                            file_path,
                                            uids,
                                            callback,
                                            edit_lease_handle=handle,
                                        )
                                    ),
                                    lease_completed,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    update_name_async_fn=(
                        lambda uid, name, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_default_layer_update_async(
                                    file_path,
                                    "rename",
                                    {"layer_uid": uid, "name": name},
                                    lease_completed,
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    move_async_fn=(
                        lambda uid, neighbor, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_default_layer_update_async(
                                    file_path,
                                    "reorder",
                                    {"layer_uid": uid, "neighbor_uid": neighbor},
                                    lease_completed,
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    update_show_async_fn=(
                        lambda uid, show, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_default_layer_update_async(
                                    file_path,
                                    "show",
                                    {"layer_uid": uid, "show": show},
                                    lease_completed,
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    update_all_show_async_fn=(
                        lambda show, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_default_layer_update_async(
                                    file_path,
                                    "show_all",
                                    {"show": show},
                                    lease_completed,
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                ),
                has_license=True,
                mode=LayersDialogMode.DEFAULT_LAYERS,
                workspace_state_model=self._workspace_state_model,
            )

        self._exec_with_collaboration_lease(
            build_dialog,
            file_path,
            resources,
            lease_session=lease_session,
            operation_id="LayersDialog",
        )

    def _save_master_data_async(
        self,
        file_path: str,
        title: str,
        queue_fn,
        changes,
        completed,
        result_family: str,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            completed(False, None)
            return False

        def finish(result: QueuedMutationResult) -> None:
            if self._modal_mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                authoritative = result.authoritative_result
                maps = dict(authoritative.created_uid_maps) if authoritative else {}
                completed(True, dict(maps.get(result_family, ())))
                return
            self.present_queued_mutation_error(file_path, title, result)
            completed(False, None)

        try:
            if edit_lease_handle is None:
                queue_fn(file_path, changes, finish)
            else:
                queue_fn(
                    file_path,
                    changes,
                    finish,
                    edit_lease_handle=edit_lease_handle,
                )
        except (RuntimeError, ValueError) as exc:
            show_warning(
                self.main_window, title, queued_change_failure_message(exc), exc
            )
            return False
        return True

    def _save_default_layer_async(
        self,
        file_path: str,
        title: str,
        submit,
        completed,
        result_family: str = "",
    ) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            completed(False, None)
            return False

        def finish(result: QueuedMutationResult) -> None:
            if self._modal_mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                value = None
                if result_family and result.authoritative_result is not None:
                    mapping = dict(result.authoritative_result.created_uid_maps).get(
                        result_family, ()
                    )
                    value = dict(mapping).get("0")
                completed(True, value)
                return
            self.present_queued_mutation_error(file_path, title, result)
            completed(False, None)

        try:
            submit(finish)
        except (RuntimeError, ValueError) as exc:
            show_warning(
                self.main_window, title, queued_change_failure_message(exc), exc
            )
            return False
        return True

    def _save_default_layer_update_async(
        self,
        file_path: str,
        operation: str,
        values: dict,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        return self._save_default_layer_async(
            file_path,
            UI_EVENT_COORDINATOR_TITLE_DEFAULT_LAYERS,
            lambda callback: (
                self._project_write_service.queue_default_layer_update(
                    file_path, operation, values, callback
                )
                if edit_lease_handle is None
                else self._project_write_service.queue_default_layer_update(
                    file_path,
                    operation,
                    values,
                    callback,
                    edit_lease_handle=edit_lease_handle,
                )
            ),
            completed,
        )

    def _warn_not_refreshed_once(self, message: str, told: list[str]) -> None:
        if message in told:
            return
        told.append(message)
        show_warning(
            self.main_window, UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR, message
        )

    def _save_master_employees_result(self, file_path: str, changes, told: list[str]):
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return False
        result = self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.save_employees_result(
                file_path, changes
            ),
        )
        if result.refresh_failed:
            self._warn_not_refreshed_once(
                UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT, told
            )
        return result

    def _save_master_job_statuses(self, file_path: str, changes, told: list[str]):
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return False
        result = self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.save_job_statuses(file_path, changes),
        )
        if save_result_refresh_failed(result):
            self._warn_not_refreshed_once(
                UI_EVENT_COORDINATOR_MESSAGE_THE_JOB_STATUS_CHANGES_WERE_SAVED, told
            )
        return result

    def _save_master_pay_classes(self, file_path: str, changes, told: list[str]):
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return False
        result = self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.save_pay_classes(file_path, changes),
        )
        if save_result_refresh_failed(result):
            self._warn_not_refreshed_once(
                UI_EVENT_COORDINATOR_MESSAGE_THE_PAYROLL_CLASS_CHANGES_WERE_SAVED, told
            )
        return result

    def _save_master_condition_types(
        self, file_path: str, changes, note_told: Callable[[], None] = nothing_to_note
    ) -> dict | None:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return None
        result = self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.save_condition_types_result(
                file_path, changes
            ),
        )
        if not result.write_success:
            return None
        if result.refresh_failed:
            message = UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED
            if changes.get("new"):
                message = (
                    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPE_WAS_CREATED_BUT_THE
                )
                note_told()
            show_warning(
                self.main_window, UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR, message
            )
        return result.value

    def _save_master_condition_types_async(
        self,
        file_path: str,
        changes,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            completed(False, None)
            return False

        def finish(result: QueuedMutationResult) -> None:
            if self._modal_mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                authoritative = result.authoritative_result
                maps = dict(authoritative.created_uid_maps) if authoritative else {}
                completed(True, dict(maps.get("condition_types", ())))
                return
            self.present_queued_mutation_error(
                file_path,
                UI_EVENT_COORDINATOR_TITLE_CONDITION_TYPES,
                result,
            )
            completed(False, None)

        try:
            if edit_lease_handle is None:
                self._project_write_service.queue_condition_types_save(
                    file_path, changes, finish
                )
            else:
                self._project_write_service.queue_condition_types_save(
                    file_path,
                    changes,
                    finish,
                    edit_lease_handle=edit_lease_handle,
                )
        except (RuntimeError, ValueError) as exc:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_CONDITION_TYPES,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        return True

    @staticmethod
    def _modal_mutation_result_remains_pending(
        result: QueuedMutationResult,
    ) -> bool:
        return result.outcome_status in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }

    def _delete_master_condition_types(self, file_path: str, uids: list):
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return None
        result = self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.delete_condition_types_result(
                file_path, uids
            ),
        )
        if result.refresh_failed:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED,
            )
        return result

    def _insert_default_layer_from_dialog(
        self,
        file_path: str,
        name: str,
        after_sequence: int,
        note_told: Callable[[], None] = nothing_to_note,
    ) -> str | None:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return None
        result = self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.insert_default_layer_result(
                file_path, name, after_sequence
            ),
        )
        if not result.write_success or result.value is None:
            return None
        if result.refresh_failed:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                UI_EVENT_COORDINATOR_MESSAGE_THE_DEFAULT_LAYER_WAS_CREATED_BUT,
            )
            note_told()
        return str(result.value)

    def _delete_default_layers_from_dialog(self, file_path: str, layer_uids: list):
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return None
        return self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.delete_default_layers(
                file_path, layer_uids
            ),
        )

    def _update_default_layer_show_from_dialog(
        self, file_path: str, layer_uid: str, show: bool
    ) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return False
        return self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.update_default_layer_show(
                file_path, layer_uid, show
            ),
        )

    def _update_all_default_layers_show_from_dialog(
        self, file_path: str, show: bool
    ) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return False
        return self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.update_all_default_layers_show(
                file_path, show
            ),
        )

    def _update_default_layer_name_from_dialog(
        self, file_path: str, layer_uid: str, name: str, shown: str | None = None
    ) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return False
        return self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.update_default_layer_name(
                file_path, layer_uid, name, shown
            ),
        )

    def _move_default_layer_from_dialog(
        self, file_path: str, layer_uid: str, neighbor_uid: str
    ) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return False
        return self.save_for_dialog(
            file_path,
            lambda: self._project_write_service.swap_default_layer_sequence(
                file_path, layer_uid, neighbor_uid
            ),
        )

    def _resolve_master_data_file_path(self) -> str | None:
        return self.main_window.get_selected_database_context_file_path()

    def _editable_master_data_file_path(self) -> str | None:
        file_path = self._resolve_master_data_file_path()
        if not file_path:
            return None
        if not self.ui_access_manager.is_allowed(Feature.EDIT_MASTER_DATA):
            return None
        self.project_data.set_current_file(file_path)
        return file_path

    @property
    def placement(self) -> PlacementCoordinator:
        return self._placement

    def _is_condition_placeable(self, condition_uid: str) -> bool:
        condition = self.project_data.get_bid_conditions().get(condition_uid)
        return bool(condition and condition.layer_visible)

    def _reset_to_select_mode(self) -> None:
        self._placement.force_exit()
        self._set_plan_select_mode()
        self._toolbar.refresh()

    def _reconcile_active_placement(
        self, *, accept_reconstructed_conditions: bool = False
    ) -> bool:
        reconciled = (
            self._placement.reconcile_authoritative_conditions(
                accept_reconstructed_conditions=True
            )
            if accept_reconstructed_conditions
            else self._placement.reconcile_authoritative_conditions()
        )
        if reconciled:
            return True
        self._set_plan_select_mode()
        self._toolbar.refresh()
        return False

    def _drop_names_typed_for_the_replaced_bid(self) -> None:
        # The new bid can have a condition or layer of the same number.
        for sidebar in (
            self._sidebar.conditions_sidebar,
            self._sidebar.bid_layers_sidebar,
        ):
            if sidebar is not None:
                sidebar.clear()

    def _forget_replaced_bid_once_no_window_is_open(self) -> None:
        if self._is_cleaning_up:
            return
        window = QtWidgets.QApplication.activeModalWidget()
        if isinstance(window, QtWidgets.QDialog):
            # An open window still shows the replaced bid and can save it.
            window.finished.connect(
                self._forget_replaced_bid_once_no_window_is_open,
                QtCore.Qt.ConnectionType.QueuedConnection,
            )
            return
        self.project_data.forget_replaced_bid()
        if self._undo_service:
            self._undo_service.drop_steps_of_replaced_bids()

    def _prepare_for_modal_mutation_error(self, database_id: str) -> None:
        if database_id != self.project_data.get_current_file_path():
            return
        self._reset_to_select_mode()
        self._prepare_plan_for_authoritative_refresh()
        if self._plan_view_handler is None and self.plan_view is not None:
            self.plan_view.prepare_for_authoritative_refresh()

    def _prepare_plan_for_authoritative_refresh(self) -> None:
        if self._plan_view_handler is not None:
            self._plan_view_handler.prepare_for_authoritative_refresh()

    def _remote_bid_change_invalidates_plan_interaction(
        self,
        changed_families: set[str],
        affected_page_uids_by_family: Mapping[str, tuple[str, ...]],
    ) -> bool:
        if (
            self.plan_view is None
            or not self.plan_view.has_active_remote_projection_blocker()
        ):
            return False
        projected_families = {
            CollaborationResourceFamily.ANNOTATIONS.value,
            CollaborationResourceFamily.LAYERS.value,
            CollaborationResourceFamily.PAGES.value,
            CollaborationResourceFamily.TAKEOFFS.value,
        }
        changed_projected_families = projected_families.intersection(changed_families)
        return resource_families_affect_page(
            changed_projected_families,
            affected_page_uids_by_family,
            self.ui_state_manager.active_page_uid,
        )

    def present_queued_mutation_error(
        self,
        database_id: str,
        title: str,
        result: QueuedMutationResult,
        *,
        critical: bool = False,
    ) -> None:
        if self._is_cleaning_up:
            return
        if result.outcome_status == MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED:
            return
        if self._tell_if_refused_by_bid_lock(result):
            return
        if (
            _is_stale_write(result)
            or result.outlasted_a_close
            or self._tell_if_session_lost(result)
        ):
            return
        holder_message = lock_holder_refusal_message(result)
        if holder_message:
            log_lock_refusal(holder_message, result.outcome_status.value, (title,))
            self._show_unsaved_change(holder_message)
            return
        if self._queued_behind_stale_write(database_id, result):
            logger.info(
                "Write queued behind a stale SQL write was not applied: %s",
                result.message,
            )
            self._show_unsaved_change(
                UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_BECAUSE_AN_EARLIER
            )
            return
        if _lost_to_the_connection(result):
            logger.info(
                "SQL write %s was not saved: %s",
                result.operation_id,
                result.message,
            )
            self._show_unsaved_change(unsaved_change_message(result))
            return
        self._prepare_for_modal_mutation_error(database_id)
        if result.outcome_status == MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN:
            log_user_notice(
                logging.WARNING,
                UI_EVENT_COORDINATOR_TITLE_SQL_SYNCHRONIZATION,
                result.message
                or UI_EVENT_COORDINATOR_MESSAGE_THE_COMMITTED_UPDATE_REQUIRES_AUTHORITATIVE_SQL,
            )
            return
        message = (
            result.message
            or UI_EVENT_COORDINATOR_MESSAGE_THE_OPERATION_COULD_NOT_BE_COMPLETED
        )
        if critical:
            show_error(self.main_window, title, message)
        else:
            show_warning(self.main_window, title, message)

    def ensure_select_mode(self) -> None:
        selected_takeoff_condition_uid = (
            self.plan_view.selected_takeoff_condition_uid() if self.plan_view else None
        )
        if (
            self.plan_view
            and not self._placement.is_active
            and not self.plan_view.is_rotate_mode_active
            and not self.ui_state_manager.highlighted_condition_uids
            and not selected_takeoff_condition_uid
        ):
            self._set_plan_select_mode()

    def _on_ost_status_changed(self, active: bool = False) -> None:
        self.ensure_select_mode()
        if self.condition_summary_tab:
            self.condition_summary_tab.refresh_view()
        self._menu_state_signaler.request()

    def cleanup(self) -> None:
        if self._is_cleaning_up:
            errors = self._cleanup_event_subscriptions()
            if not self._subscriptions:
                self.event_bus = None
            self._raise_cleanup_errors(errors)
            return
        self._is_cleaning_up = True
        errors = []

        def cleanup_step(action: Callable[[], None]) -> None:
            try:
                action()
            except Exception as exc:
                errors.append(exc)

        self._cleanup_active_work(cleanup_step)
        errors.extend(self._cleanup_event_subscriptions())
        self._cleanup_components(cleanup_step)
        self._release_cleanup_references()
        if not self._subscriptions:
            self.event_bus = None
        self._raise_cleanup_errors(errors)

    def _cleanup_active_work(
        self, cleanup_step: Callable[[Callable[[], None]], None]
    ) -> None:
        cleanup_step(self.project_operations.cancel_navigation_load)
        if self._status_panel:
            cleanup_step(lambda: self._status_panel.set_page_info(""))
        cleanup_step(lambda: self._sync_collaboration_status("", reset_mutation=True))
        cleanup_step(self._invalidate_mesh_scene_request)
        if self._plan_view_handler is not None:
            cleanup_step(self._plan_view_handler.prepare_for_authoritative_refresh)
            cleanup_step(self._plan_view_handler.invalidate_pending_takeoff_placements)
        if self._view_stack:
            with contextlib.suppress(TypeError, RuntimeError):
                self._view_stack.currentChanged.disconnect(self._on_view_stack_changed)
        if self._tab_widget:
            with contextlib.suppress(TypeError, RuntimeError):
                self._tab_widget.currentChanged.disconnect(self._on_tab_changed)
        if self._undo_service:
            cleanup_step(lambda: self._undo_service.set_change_callback(None))

    def _cleanup_components(
        self, cleanup_step: Callable[[Callable[[], None]], None]
    ) -> None:
        for signaler in (
            self._plan_view_signaler,
            self._menu_state_signaler,
        ):
            if signaler:
                cleanup_step(signaler.cleanup)
        if self._bid_data_cache:
            cleanup_step(self._bid_data_cache.clear)
        self._bid_data_cache = None
        self._pending_3d_takeoff_uids_by_bid.clear()
        if self._mesh_window is not None:
            cleanup_step(self._mesh_window.close)
            self._mesh_window = None
        self._mesh_window_action = None
        if self._placement:
            cleanup_step(self._placement.cleanup)
        self._placement = None
        if self.opengl_viewer:
            cleanup_step(self.opengl_viewer.cleanup)
        if self.takeoff_sidebar:
            cleanup_step(self.takeoff_sidebar.cleanup)
        if self.plan_view:
            cleanup_step(self.plan_view.cleanup)
        if self._sidebar:
            cleanup_step(self._sidebar.cleanup)
        if self._viewer:
            cleanup_step(self._viewer.cleanup)
        if self._toolbar:
            cleanup_step(self._toolbar.cleanup)

    def _release_cleanup_references(self) -> None:
        self._plan_view_signaler = None
        self._menu_state_signaler = None
        self._nav = None
        self._sidebar = None
        self._viewer = None
        self._toolbar = None
        self._bid_clipboard = None
        self._undo_service = None
        self.main_window = None
        self.ui_state_manager = None
        self.ui_access_manager = None
        self.project_data = None
        self.project_operations = None
        self.visualization_service = None
        self._color_service = None
        self._icon_provider = None
        self._project_write_service = None
        self._project_read_service = None
        self.takeoff_sidebar = None
        self.conditions_sidebar = None
        self.condition_summary_tab = None
        self.opengl_viewer = None
        self.plan_view = None
        self._condition_handler = None
        self._deferred_persistence = None
        self._status_panel = None

    def _cleanup_event_subscriptions(self) -> list[Exception]:
        event_bus = self.event_bus
        if event_bus is None:
            self._subscriptions.clear()
            return []
        errors = []
        failed_subscriptions = []
        for event_name, callback in self._subscriptions:
            try:
                event_bus.unsubscribe(event_name, callback)
            except Exception as exc:
                errors.append(exc)
                failed_subscriptions.append((event_name, callback))
        self._subscriptions = failed_subscriptions
        return errors

    @staticmethod
    def _raise_cleanup_errors(errors: list[Exception]) -> None:
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ui_event_coordinator_cleanup_failed(errors)

    def capture_current_page_state_for_shutdown(self) -> None:
        self._save_current_page_view_state()

    def _on_file_opened(self, file_path: str = "") -> None:
        self._prepare_plan_for_authoritative_refresh()
        self._save_current_page_view_state()
        self._placement.force_exit()
        self.ui_state_manager.reset_selections()
        self._reset_takeoff_workspace_state()
        self._sync_undo_bid()
        self.main_window.project_view.set_selected_node_state(None)
        self._nav.transition_to(NavState.FILE_LOADED_NO_BID)
        self.ui_access_manager.refresh()
        self._viewer.clear_plan_view()
        self._clear_mesh_views_for_scene_update()
        self._set_takeoff_tab_visible(False)
        self._rebuild_ui_after_file_load()
        self._update_export_menu_state()
        self.main_window.set_database_window_title(file_path)

    def _invalidate_refreshed_image_sources(
        self,
        file_path: str = "",
        database_id: str = "",
        bid_uid: str = "",
        families: list[str] | None = None,
        resource_uids_by_family: dict[str, list[str]] | None = None,
        image_sources_unchanged: bool = False,
        **_event_data,
    ) -> None:
        if image_sources_unchanged:
            return
        selected = self.ui_state_manager.get_selected_bid_ref()
        owner_path = database_id or file_path
        if selected is None or (owner_path and selected.file_path != owner_path):
            return
        if bid_uid and selected.bid_uid != bid_uid:
            return
        if families and CollaborationResourceFamily.PAGES.value not in families:
            return
        page_uids = (resource_uids_by_family or {}).get(
            CollaborationResourceFamily.PAGES.value
        )
        pages = (
            [self.project_data.get_page(uid) for uid in page_uids]
            if page_uids
            else self.project_data.get_all_pages()
        )
        invalidate_source_files(
            path
            for page in pages
            if page is not None
            for path in (page.image_path, page.overlay_image_path)
        )

    def _on_database_refreshed(
        self,
        file_path: str = "",
        external_change: bool = False,
        image_sources_unchanged: bool = False,
        mesh_scene_unchanged: bool = False,
        page_scale_uids: tuple[str, ...] = (),
    ) -> None:
        del image_sources_unchanged
        page_scale_refresh = bool(page_scale_uids) and not external_change
        if file_path:
            if external_change:
                if self._sql_collaboration.uses_sql_collaboration(file_path):
                    self._deferred_persistence.keep_settings_after_reload(file_path)
                else:
                    self._deferred_persistence.cancel_for_file(file_path)
                if file_path == self.project_data.get_current_file_path():
                    if self._undo_service:
                        self._undo_service.clear()
                    if self.project_data.is_open_bid_replaced():
                        self._drop_names_typed_for_the_replaced_bid()
                    self._forget_replaced_bid_once_no_window_is_open()
                    self._prepare_for_modal_mutation_error(file_path)
                    if self._selected_takeoff_uids:
                        self._sync_selection(self._SOURCE_MODEL, [])
            elif not self._flush_deferred_for_file(file_path):
                return
        selected_bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if (
            file_path
            and selected_bid_ref is not None
            and normalize_path(file_path) != normalize_path(selected_bid_ref.file_path)
        ):
            self._do_file_refresh()
            self._restore_project_tree_bid_selection_if_needed()
            self._update_export_menu_state()
            return
        if not self._nav.start_refresh(
            self.ui_state_manager,
            self._placement,
            selected_area_uid=self.ui_state_manager.selected_area_uid,
        ):
            return
        selected_bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if selected_bid_ref is not None and not mesh_scene_unchanged:
            selected_pages = list(self.ui_state_manager.selected_page_uids)
            self._clear_mesh_views_for_scene_update()
            self._mark_mesh_scene_dirty(selected_pages)
        try:
            if page_scale_refresh:
                self._do_file_refresh(rebuild_project_tree=False)
            else:
                self._do_file_refresh()
        finally:
            if page_scale_refresh:
                self._finish_refresh(accept_reconstructed_placement_conditions=True)
            else:
                self._finish_refresh()
            self._flush_dirty_mesh_refresh_if_needed()

    def _on_database_capabilities_changed(self, file_path: str = "") -> None:
        if not file_path or file_path == self.ui_state_manager.selected_file_path:
            self.ui_access_manager.refresh()
            selected_file_path = self.ui_state_manager.selected_file_path
            if selected_file_path and not self.ui_access_manager.is_database_editable():
                if self._sql_collaboration.uses_sql_collaboration(selected_file_path):
                    self._deferred_persistence.hold_file(selected_file_path)
                else:
                    self._deferred_persistence.cancel_for_file(selected_file_path)
            self._update_menu_state()
            self._refresh_mesh_window_access()

    def _on_page_metadata_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        page_uids: tuple[str, ...] = (),
        changed_fields: tuple[str, ...] = (),
    ) -> None:
        selected = self.ui_state_manager.get_selected_bid_ref()
        if selected != BidRef(database_id, bid_uid):
            return
        affected = {str(uid) for uid in page_uids if uid}
        fields = set(changed_fields)
        if "name" in fields:
            self.takeoff_sidebar.refresh_page_labels(
                [
                    page
                    for uid in page_uids
                    if (page := self.project_data.get_page(uid)) is not None
                ]
            )
            self._sync_page_info_status()
        if affected and self._is_summary_tab_active():
            self._sidebar.load_condition_summary_from_memory()
        if fields == {"name"}:
            return
        active_page_uid = self.ui_state_manager.active_page_uid
        if active_page_uid in affected:
            self._update_settings_bar(active_page_uid)
            self._viewer.update_plan_view(
                active_page_uid,
                force_overlay_refresh=True,
            )
            self._apply_pending_hotlink_named_view_focus(require_stable=True)
        selected_affected = [
            uid for uid in self.project_data.get_selected_page_uids() if uid in affected
        ]
        if active_page_uid in affected or selected_affected:
            self._sidebar.update_conditions_quantities()
        if selected_affected:
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )

    def _is_summary_tab_active(self) -> bool:
        return bool(
            self._tab_widget
            and self._tab_widget.count() > TAB_INDEX_SUMMARY
            and self._tab_widget.currentIndex() == TAB_INDEX_SUMMARY
        )

    def _on_takeoffs_changed(
        self,
        page_uid: str = "",
        page_uids: list[str] | None = None,
        *,
        takeoff_uids: list | None = None,
        condition_uids: list | None = None,
        update_shell: bool = True,
        update_plan: bool = True,
        update_mesh: bool = True,
        refresh_aggregates: bool = True,
        refresh_area_usage: bool = True,
        refresh_page_usage: bool = True,
    ) -> None:
        affected_page_uids = list(
            dict.fromkeys(str(uid) for uid in (page_uids or ()) if uid)
        )
        if not affected_page_uids and page_uid:
            affected_page_uids = [str(page_uid)]
        active_page_uid = self.ui_state_manager.active_page_uid
        if affected_page_uids:
            self._refresh_takeoff_dependent_page_controls(
                page_uids=affected_page_uids,
                refresh_area_usage=refresh_area_usage,
                refresh_page_usage=refresh_page_usage,
            )
        active_page_affected = not affected_page_uids or (
            active_page_uid in affected_page_uids
        )
        if update_plan and active_page_uid and active_page_affected:
            self._update_plan_view(
                active_page_uid,
                condition_uids=condition_uids,
                takeoff_uids=takeoff_uids,
                refresh_quantities=refresh_aggregates,
            )
        elif update_plan and not active_page_uid:
            self._update_plan_view_for_active(
                condition_uids=condition_uids,
                takeoff_uids=takeoff_uids,
                refresh_quantities=refresh_aggregates,
            )
        elif refresh_aggregates:
            self._sidebar.update_conditions_quantities(condition_uids=condition_uids)
        if update_mesh:
            selected_page_uids = self.project_data.get_selected_page_uids()
            self._request_or_defer_mesh_refresh(
                selected_page_uids,
                dirty_page_uids=affected_page_uids or None,
            )
        if refresh_aggregates and self._is_summary_tab_active():
            self._load_condition_summary()
        if update_shell:
            self._update_export_menu_state()
            self._restore_project_tree_bid_selection_if_needed()

    def _on_plan_edit_refusal_changed(self, message: str = "") -> None:
        if self._status_panel:
            self._status_panel.set_plan_edit_notice(message)

    def _on_lock_refusal_notice(
        self, message: str = "", *, unsaved_change: bool = False
    ) -> None:
        _show_notice(self._status_panel, message, unsaved_change=unsaved_change)

    def _on_status_notice(
        self,
        message: str = "",
        *,
        unsaved_change: bool = False,
        repeated: bool = False,
        still_true: Callable[[], bool] | None = None,
    ) -> None:
        if still_true is not None:
            if self._status_panel:
                self._status_panel.show_notice_when_free(message, still_true)
            return
        _show_notice(
            self._status_panel,
            message,
            unsaved_change=unsaved_change,
            repeated=repeated,
        )

    def _report_lock_refusal(
        self, message: str, reason: str, resources: Iterable[object]
    ) -> None:
        log_lock_refusal(message, reason, resources)
        self._on_lock_refusal_notice(message)

    def _on_pending_plan_mutations_changed(
        self,
        database_id: str,
        takeoff_uids: list[str] | None = None,
        pending: bool = True,
        *,
        bid_uid: str,
    ) -> None:
        bid_ref = BidRef(database_id, bid_uid)
        changed = {str(uid) for uid in (takeoff_uids or ()) if uid}
        current = set(self._pending_3d_takeoff_uids_by_bid.get(bid_ref, set()))
        next_uids = current.union(changed) if pending else current.difference(changed)
        if next_uids:
            self._pending_3d_takeoff_uids_by_bid[bid_ref] = next_uids
        else:
            self._pending_3d_takeoff_uids_by_bid.pop(bid_ref, None)
        selected = self.ui_state_manager.get_selected_bid_ref()
        if selected != bid_ref:
            return
        for view in self._native_3d_views():
            view.set_pending_mutation_uids(next_uids)

    def _on_remote_bid_content_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        families: list[str] | None = None,
        resource_uids_by_family: dict[str, list[str]] | None = None,
        affected_page_uids_by_family: dict[str, list[str]] | None = None,
        **flags: bool,
    ) -> None:
        projection_flags = _RemoteBidContentFlags(**flags)
        selected = self.ui_state_manager.get_selected_bid_ref()
        if selected != BidRef(database_id, bid_uid):
            return
        changed_families = set(families or [])
        changed_uids = resource_uids_by_family or {}
        affected_pages = affected_page_uids_by_family or {}
        annotations_changed = (
            CollaborationResourceFamily.ANNOTATIONS.value in changed_families
        )
        layers_changed = CollaborationResourceFamily.LAYERS.value in changed_families
        pages_changed = CollaborationResourceFamily.PAGES.value in changed_families
        takeoffs_changed = (
            CollaborationResourceFamily.TAKEOFFS.value in changed_families
        )
        layer_conditions_refresh = bool(
            layers_changed and self._sidebar.bid_layers_sidebar
        )
        aggregates_projected = (
            projection_flags.condition_family_projected or layer_conditions_refresh
        )
        change = _RemoteBidContentChange(
            database_id=database_id,
            bid_uid=bid_uid,
            selected=selected,
            changed_families=changed_families,
            changed_uids=changed_uids,
            affected_pages=affected_pages,
            annotations_changed=annotations_changed,
            layers_changed=layers_changed,
            pages_changed=pages_changed,
            takeoffs_changed=takeoffs_changed,
            layer_conditions_refresh=layer_conditions_refresh,
            aggregates_projected=aggregates_projected,
            flags=projection_flags,
        )
        self._invalidate_remote_bid_visuals(change)
        self._project_remote_takeoff_changes(change)
        self._project_remote_annotation_changes(change)
        self._project_remote_page_changes(change)
        self._project_remote_layer_changes(change)
        self._update_export_menu_state()
        self._restore_project_tree_bid_selection_if_needed()

    def _invalidate_remote_bid_visuals(self, change: _RemoteBidContentChange) -> None:
        database_id = change.database_id
        bid_uid = change.bid_uid
        changed_families = change.changed_families
        changed_uids = change.changed_uids
        affected_pages = change.affected_pages
        layers_changed = change.layers_changed
        pages_changed = change.pages_changed
        local_completion = change.flags.local_completion
        if (
            not local_completion
            and self._remote_bid_change_invalidates_plan_interaction(
                changed_families,
                affected_pages,
            )
        ):
            self._prepare_plan_for_authoritative_refresh()
        if layers_changed and local_completion:
            self._deferred_persistence.reproject_newer_layer_visual_revisions(
                database_id,
                changed_uids.get(CollaborationResourceFamily.LAYERS.value) or None,
            )
        if pages_changed and local_completion:
            self._deferred_persistence.reproject_newer_page_visual_revisions(
                database_id,
                changed_uids.get(CollaborationResourceFamily.PAGES.value) or None,
                bid_uid,
            )
        if layers_changed and not local_completion:
            self._deferred_persistence.invalidate_layer_visual_revisions(
                database_id,
                changed_uids.get(CollaborationResourceFamily.LAYERS.value) or None,
            )
        if pages_changed and not local_completion:
            self._deferred_persistence.invalidate_page_visual_revisions(
                database_id,
                changed_uids.get(CollaborationResourceFamily.PAGES.value) or None,
                bid_uid,
            )
        if self._undo_service and changed_families and not local_completion:
            resources, unknown_types = remote_content_history_changes(
                changed_families, changed_uids
            )
            self._undo_service.invalidate_remote_changes(
                BidRef(database_id, bid_uid), resources, unknown_types
            )
        if pages_changed and not local_completion:
            changed_page_uids = changed_uids.get(
                CollaborationResourceFamily.PAGES.value
            )
            self._deferred_persistence.cancel_pages(
                database_id,
                bid_uid,
                list(changed_page_uids) if changed_page_uids else None,
            )

    def _project_remote_takeoff_changes(self, change: _RemoteBidContentChange) -> None:
        changed_uids = change.changed_uids
        affected_pages = change.affected_pages
        pages_changed = change.pages_changed
        takeoffs_changed = change.takeoffs_changed
        aggregates_projected = change.aggregates_projected
        defer_plan_projection = change.flags.defer_plan_projection
        area_family_projected = change.flags.area_family_projected
        if takeoffs_changed:
            if self._selected_takeoff_uids:
                self._sync_selection(
                    self._SOURCE_MODEL, list(self._selected_takeoff_uids)
                )
            self._on_takeoffs_changed(
                page_uid=self.ui_state_manager.active_page_uid,
                page_uids=affected_pages.get(
                    CollaborationResourceFamily.TAKEOFFS.value
                ),
                takeoff_uids=(
                    changed_uids.get(CollaborationResourceFamily.TAKEOFFS.value) or None
                ),
                update_shell=False,
                refresh_aggregates=not aggregates_projected and not pages_changed,
                refresh_area_usage=not area_family_projected,
                refresh_page_usage=not pages_changed,
                update_plan=not defer_plan_projection and not pages_changed,
                update_mesh=not defer_plan_projection and not pages_changed,
            )

    def _project_remote_annotation_changes(
        self, change: _RemoteBidContentChange
    ) -> None:
        changed_uids = change.changed_uids
        affected_pages = change.affected_pages
        annotations_changed = change.annotations_changed
        layers_changed = change.layers_changed
        pages_changed = change.pages_changed
        defer_plan_projection = change.flags.defer_plan_projection
        if annotations_changed and resource_families_affect_page(
            (CollaborationResourceFamily.ANNOTATIONS.value,),
            affected_pages,
            self.ui_state_manager.active_page_uid,
        ):
            annotation_identities = tuple(
                parse_annotation_resource_id(resource_id)
                for resource_id in (
                    changed_uids.get(CollaborationResourceFamily.ANNOTATIONS.value)
                    or ()
                )
            )
            self._on_annotations_changed(
                page_uid=self.ui_state_manager.active_page_uid,
                annotation_uids=(
                    [uid for _annotation_type, uid in annotation_identities]
                    if annotation_identities
                    else None
                ),
                annotation_types=(
                    [annotation_type for annotation_type, _uid in annotation_identities]
                    if annotation_identities
                    else None
                ),
                update_shell=False,
                update_plan=(
                    not defer_plan_projection
                    and not layers_changed
                    and not pages_changed
                ),
            )

    def _project_remote_page_changes(self, change: _RemoteBidContentChange) -> None:
        selected = change.selected
        pages_changed = change.pages_changed
        takeoffs_changed = change.takeoffs_changed
        aggregates_projected = change.aggregates_projected
        layer_conditions_refresh = change.layer_conditions_refresh
        defer_plan_projection = change.flags.defer_plan_projection
        page_texture_only = change.flags.page_texture_only
        mesh_scene_unchanged = change.flags.mesh_scene_unchanged
        condition_family_projected = change.flags.condition_family_projected
        area_family_projected = change.flags.area_family_projected
        if pages_changed:
            previous_active_page = self.ui_state_manager.active_page_uid
            previous_selected_pages = list(self.ui_state_manager.selected_page_uids)
            if self._pending_takeoff_page_uids is not None:
                valid_pages, active_page = self._resolve_takeoff_selection()
                self._clear_staged_takeoff_restore()
            else:
                valid_pages, active_page = self._resolve_authoritative_page_selection(
                    self.ui_state_manager.selected_page_uids,
                    self.ui_state_manager.active_page_uid,
                )
            self.ui_state_manager.set_page_selection(valid_pages)
            self.ui_state_manager.active_page_uid = active_page
            self.project_data.select_pages(valid_pages)
            page_selection_changed = (
                active_page != previous_active_page
                or valid_pages != previous_selected_pages
            )
            refresh_page_aggregates = page_selection_changed or (
                takeoffs_changed and not aggregates_projected
            )
            self.main_window.project_view.update_bid_content_counts(
                selected,
                page_count=len(self.project_data.get_all_pages()),
            )
            if active_page != previous_active_page:
                self._sync_navigation_for_active_page(selected, active_page)
            self._sidebar.load_takeoff_sidebar_from_memory(
                selected, self._bid_data_cache
            )
            self.takeoff_sidebar.restore_selection(valid_pages, active_page)
            if active_page:
                self._update_settings_bar(active_page)
                self._sync_overlay_display_mode(active_page)
                if not defer_plan_projection:
                    self._update_plan_view(active_page)
                elif refresh_page_aggregates:
                    self._sidebar.update_conditions_quantities()
            else:
                if self._settings_bar:
                    self._settings_bar.clear_page()
                self._viewer.clear_plan_view()
                if refresh_page_aggregates:
                    self._sidebar.update_conditions_quantities()
            if not defer_plan_projection:
                if page_texture_only:
                    self._update_native_page_textures()
                elif not mesh_scene_unchanged:
                    self._request_or_defer_mesh_refresh(valid_pages)
            if (
                self._is_summary_tab_active()
                and not condition_family_projected
                and not area_family_projected
                and not layer_conditions_refresh
            ):
                self._load_condition_summary()
            self._sync_page_info_status()

    def _project_remote_layer_changes(self, change: _RemoteBidContentChange) -> None:
        changed_families = change.changed_families
        layers_changed = change.layers_changed
        pages_changed = change.pages_changed
        aggregates_projected = change.aggregates_projected
        defer_plan_projection = change.flags.defer_plan_projection
        mesh_scene_unchanged = change.flags.mesh_scene_unchanged
        condition_family_projected = change.flags.condition_family_projected
        if layers_changed and self._sidebar.bid_layers_sidebar:
            self._sidebar.bid_layers_sidebar.load_layers(
                self.project_data.get_bid_layer_snapshot(),
                used_uids=self.project_data.get_layer_uids_in_use(),
            )
            if not condition_family_projected:
                self._sidebar.refresh_conditions_from_memory()
        if layers_changed:
            self._reconcile_active_placement()
        if layers_changed and not pages_changed and not defer_plan_projection:
            self._update_plan_view_for_active(
                refresh_quantities=not (
                    aggregates_projected
                    or CollaborationResourceFamily.TAKEOFFS.value in changed_families
                )
            )
        if (
            layers_changed
            and not mesh_scene_unchanged
            and CollaborationResourceFamily.TAKEOFFS.value not in changed_families
            and not pages_changed
            and not defer_plan_projection
        ):
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )

    def _on_annotation_lifetimes_deleted(self, **event_data) -> None:
        if self._undo_service is not None:
            self._undo_service.invalidate_deleted_annotation_lifetimes(**event_data)

    def _on_annotations_changed(
        self,
        page_uid: str = "",
        page_uids: list[str] | None = None,
        annotation_uids: list[str] | None = None,
        annotation_types: list[str] | None = None,
        update_shell: bool = True,
        update_plan: bool = True,
    ) -> None:
        affected_page_uids = list(
            dict.fromkeys(str(uid) for uid in (page_uids or ()) if uid)
        )
        if not affected_page_uids and page_uid:
            affected_page_uids = [str(page_uid)]
        active_page_uid = self.ui_state_manager.active_page_uid
        if update_plan and (
            not affected_page_uids or active_page_uid in affected_page_uids
        ):
            self._update_plan_view_annotations(
                active_page_uid,
                annotation_uids=annotation_uids,
                annotation_types=annotation_types,
            )
        if update_shell:
            self._update_export_menu_state()
            self._restore_project_tree_bid_selection_if_needed()

    def _on_conditions_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        condition_uids: list[str] | None = None,
        changed_fields: list[str] | None = None,
        change_operations: list[str] | None = None,
        defer_plan_projection: bool = False,
        invalidates_undo: bool = False,
        local_completion: bool = False,
    ) -> None:
        selected = self.ui_state_manager.get_selected_bid_ref()
        if selected != BidRef(database_id, bid_uid):
            return
        operations = set(change_operations or ())
        plan_refresh_required = condition_changes_require_plan_refresh(
            changed_fields or (), operations
        )
        if (
            invalidates_undo
            and plan_refresh_required
            and self.plan_view is not None
            and self.plan_view.has_active_remote_projection_blocker()
        ):
            self._prepare_plan_for_authoritative_refresh()
        changed_field_set = set(changed_fields or ())
        accepts_reconstructed_conditions = (
            bool(operations)
            and operations
            <= {
                ChangeOperation.UPDATE.value,
                ChangeOperation.REORDER.value,
                ChangeOperation.DELETE.value,
            }
        ) or (
            not operations
            and changed_field_set == {CollaborationResourceType.CONDITION_FOLDER.value}
        )
        if accepts_reconstructed_conditions:
            self._reconcile_active_placement(accept_reconstructed_conditions=True)
        else:
            self._reconcile_active_placement()
        if self._undo_service and invalidates_undo:
            resources, unknown_types = condition_history_changes(
                condition_uids or (), operations
            )
            self._undo_service.invalidate_remote_changes(
                selected, resources, unknown_types
            )
        valid_highlights = self._validate_condition_uids(
            self.ui_state_manager.highlighted_condition_uids
        )
        self.ui_state_manager.set_highlighted_conditions(valid_highlights)
        self._sidebar.refresh_conditions_from_memory()
        self.main_window.project_view.update_bid_content_counts(
            selected,
            condition_count=len(self.project_data.get_bid_conditions()),
        )
        self._restore_sidebar_highlight(valid_highlights, reveal=False)
        if not defer_plan_projection and plan_refresh_required:
            self._update_plan_view_for_active(
                condition_uids=condition_uids, refresh_quantities=False
            )
        if not defer_plan_projection and (
            condition_changes_require_mesh_refresh(changed_fields or (), operations)
            or self._tower_crane_tag_changed(changed_fields, condition_uids)
        ):
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )
        self._update_export_menu_state()

    def _on_bid_areas_deleted(self, database_id: str, bid_uid: str, area_uids) -> None:
        if (
            area_uids
            and self._undo_service is not None
            and self.ui_state_manager.get_selected_bid_ref()
            == BidRef(database_id, bid_uid)
        ):
            self._undo_service.clear()

    def _on_remote_areas_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        area_uids: list[str] | None = None,
        defer_plan_projection: bool = False,
        local_completion: bool = False,
        takeoff_family_pending: bool = False,
        summary_refresh_required: bool = True,
        page_controls_projected: bool = False,
    ) -> None:
        del area_uids
        selected = self.ui_state_manager.get_selected_bid_ref()
        if selected != BidRef(database_id, bid_uid):
            return
        if (
            not local_completion
            and self.plan_view is not None
            and self.plan_view.has_active_remote_projection_blocker()
        ):
            self._prepare_plan_for_authoritative_refresh()
        if self._undo_service and not local_completion:
            self._undo_service.invalidate_remote_changes(
                selected, unknown_types=("area",)
            )
        if self._settings_bar and not page_controls_projected:
            areas_unread = self.project_data.are_bid_areas_unread()
            selected_area_uid = (
                self.project_data.get_page_area_selections().get(
                    self.ui_state_manager.active_page_uid
                )
                if areas_unread
                else self._settings_bar.get_selected_area_uid()
            )
            bid_areas = self.project_data.get_area_uids_with_takeoff()
            self._read_areas_into_bar(
                selected,
                areas=(
                    None if areas_unread else self.project_data.get_bid_area_snapshot()
                ),
                areas_with_takeoff=bid_areas,
                selected_uid=selected_area_uid,
            )
            self.ui_state_manager.selected_area_uid = (
                self._settings_bar.get_selected_area_uid() or ""
            )
            self._refresh_takeoff_dependent_page_controls(
                self.ui_state_manager.active_page_uid,
                bid_areas=bid_areas,
                refresh_page_usage=not takeoff_family_pending,
            )
        if not defer_plan_projection:
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )
        if summary_refresh_required and self._is_summary_tab_active():
            self._sidebar.load_condition_summary_from_memory()

    def _on_collaboration_state_changed(
        self,
        database_id: str = "",
        state: str = "",
        message: str = "",
    ) -> None:
        selected = self.ui_state_manager.selected_file_path or ""
        if (
            database_id == selected
            and state
            not in {
                SynchronizationState.HEALTHY.value,
                SynchronizationState.CATCHING_UP.value,
            }
            and self._plan_view_handler is not None
        ):
            self._plan_view_handler.hide_pending_takeoff_placement_previews()
        if database_id and state not in {
            SynchronizationState.HEALTHY.value,
            SynchronizationState.CATCHING_UP.value,
        }:
            if state in _HELD_SAVE_STATES:
                self._hold_delayed_saves(database_id)
            else:
                self._deferred_persistence.give_up_saves(database_id)
                self._deferred_persistence.cancel_for_file(database_id)
            if database_id == selected:
                self._placement.force_exit()
        if state == SynchronizationState.HEALTHY.value:
            self._stale_write_recoveries = self._stale_write_recoveries - {database_id}
            self._release_delayed_saves(database_id)
        if self._status_panel and database_id == selected:
            self._status_panel.set_collaboration_state(state, message)
        if (
            database_id == selected
            and state == SynchronizationState.HEALTHY.value
            and self._plan_view_handler is not None
        ):
            self._plan_view_handler.reclaim_geometry_edit_lease()

    def _on_collaboration_mutation_state_changed(
        self,
        database_id: str = "",
        operation_id: str = "",
        mutation_type: str = "",
        state: str = "",
        message: str = "",
        pending_count: int = 0,
    ) -> None:
        del operation_id, mutation_type
        selected = self.ui_state_manager.selected_file_path or ""
        if self._status_panel and database_id == selected:
            collaboration_status = self._sql_collaboration.status(database_id)
            self._status_panel.set_collaboration_state(
                collaboration_status.state.value,
                collaboration_status.message,
            )
            self._status_panel.set_collaboration_mutation_state(
                state,
                pending_count,
                message,
            )

    def _on_edit_lease_lost(
        self,
        loss: EditLeaseLoss,
    ) -> None:
        if self._plan_view_handler is not None:
            self._plan_view_handler.on_edit_lease_lost(loss)

    def _on_presence_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        users: list | None = None,
    ) -> None:
        if not self._status_panel:
            return
        selected = self.ui_state_manager.get_selected_bid_ref()
        if selected == BidRef(database_id, bid_uid):
            self._status_panel.set_collaboration_presence(users or [])

    def _sync_collaboration_status(
        self,
        database_id: str,
        *,
        reset_mutation: bool,
    ) -> CollaborationStatus | None:
        if not self._status_panel:
            return None
        self._status_panel.set_collaboration_presence([])
        if reset_mutation:
            self._status_panel.set_collaboration_mutation_state("", 0)
        if not database_id:
            self._status_panel.set_collaboration_state("stopped")
            return None
        collaboration_status = self._sql_collaboration.status(database_id)
        self._status_panel.set_collaboration_state(
            collaboration_status.state.value,
            collaboration_status.message,
        )
        return collaboration_status

    def _on_full_reconciliation_required(
        self, database_id: str = "", reason: str = ""
    ) -> None:
        del reason
        self._deferred_persistence.hold_file(database_id)

        self._sql_collaboration.resume_controlled_recovery(database_id)

    def _on_remote_hierarchy_changed(
        self,
        database_id: str = "",
        defer_plan_projection: bool = False,
        condition_family_projected: bool = False,
        local_completion: bool = False,
    ) -> None:
        del defer_plan_projection
        active_bid = self.project_data.get_current_bid_ref()
        selected_bid = self.ui_state_manager.get_selected_bid_ref()
        selected_database_id = self.ui_state_manager.selected_file_path
        selected_node_before = self.main_window.project_view.get_selected_node_state()
        self._do_file_refresh()
        active_bid_is_loaded = (
            active_bid is not None
            and active_bid.file_path == database_id
            and self.project_data.get_bid(active_bid) is not None
        )
        if active_bid_is_loaded:
            self._resolve_bid_lock_state(active_bid)
        if (
            not condition_family_projected
            and self.project_data.get_current_file_path()
            and normalize_path(self.project_data.get_current_file_path())
            == normalize_path(database_id)
        ):
            self._sidebar.refresh_conditions_from_memory()
        if active_bid is None:
            if selected_database_id and normalize_path(
                selected_database_id
            ) != normalize_path(database_id):
                return
            restored_bid = selected_bid
            selected_node = self.main_window.project_view.get_selected_node_state()
            if (
                restored_bid is None
                and selected_node
                and selected_node.get("kind") == "bid"
                and normalize_path(selected_node.get("file_path") or "")
                == normalize_path(database_id)
                and selected_node.get("bid_uid")
            ):
                restored_bid = BidRef(
                    database_id,
                    str(selected_node["bid_uid"]),
                )
            if (
                restored_bid is not None
                and normalize_path(restored_bid.file_path)
                == normalize_path(database_id)
                and self.project_data.get_bid(restored_bid) is not None
            ):
                self.handle_bid_selection(restored_bid, force=True)
                return
            if selected_node != selected_node_before:
                self.main_window.project_view.notify_current_selection()
                return
            if (
                not self.ui_state_manager.selected_file_path
                and self.project_data.get_current_file_path() == database_id
            ):
                self.main_window.project_view.restore_file_selection(database_id)
                self.main_window.project_view.notify_current_selection()
            return
        if active_bid.file_path != database_id:
            return
        if active_bid_is_loaded:
            self.ui_access_manager.refresh()
            self._update_menu_state()
            self.main_window.project_view.restore_bid_selection(active_bid)
            self.main_window.refresh_window_title()
            return
        self._on_file_selected(database_id, is_database_root=True)
        self.main_window.project_view.restore_file_selection(database_id)
        if not local_completion and self._status_panel:
            self._status_panel.set_page_info(
                WRITER_MESSAGE_THIS_BID_WAS_DELETED_BY_ANOTHER_USER
            )

    def _on_remote_plan_projection_requested(
        self,
        database_id: str,
        bid_uid: str,
        *,
        runtime_generation: int,
        families: tuple[str, ...],
        condition_uids: tuple[str, ...],
        condition_changed_fields: tuple[str, ...] | None,
        condition_change_operations: tuple[str, ...],
        areas_changed: bool,
        resource_uids_by_family: dict[str, tuple[str, ...]],
        barrier: RemoteProjectionBarrier,
        **projection_options,
    ) -> None:
        options = _RemotePlanProjectionOptions(**projection_options)
        affected_page_uids_by_family = options.affected_page_uids_by_family
        mesh_scene_unchanged = options.mesh_scene_unchanged
        page_texture_only = options.page_texture_only
        selected_bid_ref = self.ui_state_manager.get_selected_bid_ref()
        requested_bid_ref = BidRef(database_id, bid_uid)
        mesh_families = {
            CollaborationResourceFamily.LAYERS.value,
            CollaborationResourceFamily.PAGES.value,
            CollaborationResourceFamily.TAKEOFFS.value,
        }
        condition_mesh_refresh = condition_changed_fields is not None and (
            condition_changes_require_mesh_refresh(
                condition_changed_fields, condition_change_operations
            )
            or (
                selected_bid_ref == requested_bid_ref
                and self._tower_crane_tag_changed(
                    condition_changed_fields, condition_uids
                )
            )
        )
        if (
            page_texture_only
            and not self._is_cleaning_up
            and selected_bid_ref == requested_bid_ref
        ):
            self._update_native_page_textures()
        if (
            not page_texture_only
            and not self._is_cleaning_up
            and not mesh_scene_unchanged
            and selected_bid_ref == requested_bid_ref
            and (
                areas_changed
                or condition_mesh_refresh
                or bool(mesh_families.intersection(families))
            )
        ):
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )
        plan_families = {
            CollaborationResourceFamily.ANNOTATIONS.value,
            CollaborationResourceFamily.LAYERS.value,
            CollaborationResourceFamily.PAGES.value,
            CollaborationResourceFamily.TAKEOFFS.value,
        }
        condition_plan_refresh = (
            condition_changed_fields is not None
            and condition_changes_require_plan_refresh(
                condition_changed_fields, condition_change_operations
            )
        )
        changed_plan_families = plan_families.intersection(families)
        family_plan_refresh = resource_families_affect_page(
            changed_plan_families,
            affected_page_uids_by_family or {},
            self.ui_state_manager.active_page_uid,
        )
        plan_projection_required = (
            areas_changed or condition_plan_refresh or family_plan_refresh
        )
        if (
            self._is_cleaning_up
            or selected_bid_ref != requested_bid_ref
            or not self.ui_state_manager.active_page_uid
            or self.plan_view is None
            or not plan_projection_required
        ):
            return
        token = barrier.register("main-plan")
        try:
            accepted = self._viewer.request_remote_plan_update(
                database_id=database_id,
                runtime_generation=runtime_generation,
                bid_uid=bid_uid,
                resource_uids_by_family=resource_uids_by_family,
                barrier=barrier,
                completion=lambda success: self._complete_remote_plan_projection(
                    token,
                    success,
                ),
            )
        except Exception:
            token.complete(False)
            raise
        if not accepted:
            token.complete(False)

    def _complete_remote_plan_projection(
        self,
        token: RemoteProjectionToken,
        success: bool,
    ) -> None:
        if success and not self._is_cleaning_up:
            self._apply_pending_hotlink_named_view_focus(require_stable=True)
            self._update_export_menu_state()
        token.complete(success)

    def _on_synchronization_conflict(
        self,
        database_id: str = "",
        resource_type: str = "",
        resource_id: str = "",
        bid_uid: str = "",
        message: str = "",
        blocks_database: bool = True,
        draft_id: str = "",
        allowed_actions: list[str] | None = None,
        dependency: str = "",
    ) -> None:
        if blocks_database:
            self._sql_collaboration.enter_conflict(database_id, message)
            self._tell_lost_session(message)
            return
        resource = ResourceRef(
            resource_type,
            resource_id,
            int(bid_uid) if bid_uid else None,
        )
        if not (draft_id or allowed_actions):
            self._report_dropped_stale_write(database_id, resource, message, dependency)
            return
        self._stale_write_recoveries = self._stale_write_recoveries | {database_id}
        self._sql_collaboration.enter_resource_conflict(database_id, resource, message)
        actions = tuple(
            ConflictResolutionAction(action) for action in (allowed_actions or ())
        )
        if not actions:
            actions = (
                ConflictResolutionAction.RELOAD,
                ConflictResolutionAction.CANCEL_READ_ONLY,
            )
        self._prepare_for_modal_mutation_error(database_id)
        dialog = SynchronizationConflictDialog(
            self._icon_provider,
            message
            or UI_EVENT_COORDINATOR_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION,
            actions,
            self.main_window,
        )
        try:
            exec_with_ost_blocking(dialog, self.event_bus)
            if not isValid(self.main_window) or not isValid(dialog):
                return
            action = dialog.selected_action()
        finally:
            delete_later_if_valid(dialog)
        if action in {
            ConflictResolutionAction.RELOAD,
            ConflictResolutionAction.DISCARD_DRAFT,
        }:
            if draft_id:
                self._sql_collaboration.discard_local_draft(database_id, draft_id)
            self._reload_sql_database(database_id)

    def _tell_if_session_lost(self, result: QueuedMutationResult) -> bool:
        conflict = result.conflict
        if conflict is None or conflict.kind != SynchronizationConflictKind.SESSION:
            return False
        self._tell_lost_session(conflict.reason)
        return True

    def _tell_lost_session(self, reason: str) -> None:
        self._on_status_notice(
            LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED.format(
                reason=reason
                or UI_EVENT_COORDINATOR_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION
            ),
            unsaved_change=True,
            repeated=True,
        )

    def _queued_behind_stale_write(
        self, database_id: str, result: QueuedMutationResult
    ) -> bool:
        if database_id not in self._stale_write_recoveries:
            return False
        if result.outcome_status == MutationOutcomeStatus.CANCELLED_BEFORE_START:
            return True
        return (
            result.outcome_status == MutationOutcomeStatus.REJECTED
            and result.message
            == SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_IS_NOT_READY_FOR
        )

    def _stale_item_label(self, database_id: str, resource: ResourceRef) -> str:
        label = _STALE_ITEM_LABELS.get(
            resource.resource_type, UI_EVENT_COORDINATOR_LABEL_THIS_ITEM
        )
        named_label = _NAMED_STALE_ITEM_LABELS.get(resource.resource_type)
        if named_label is None or self.project_data.get_current_bid_ref() != BidRef(
            database_id, str(resource.bid_uid)
        ):
            return label
        items = (
            self.project_data.get_all_pages()
            if resource.resource_type == CollaborationResourceType.PAGE.value
            else self.project_data.get_bid_layer_snapshot()
        )
        name = next(
            (item.name for item in items if str(item.uid) == resource.resource_id), ""
        )
        return named_label.format(name=name) if name else label

    def _report_dropped_stale_write(
        self,
        database_id: str,
        resource: ResourceRef,
        message: str,
        dependency: str = "",
    ) -> None:
        logger.info(
            UI_EVENT_COORDINATOR_LOG_STALE_SQL_WRITE_WAS_DROPPED,
            resource.resource_type,
            resource.resource_id,
            message,
        )
        notice = _STALE_NOTICES.get(
            dependency,
            UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED_VERSION_NOT_CONFIRMED
            if message
            == SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_CURRENT_VERSION_OF_THIS_SQL
            else UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED,
        )
        if self._status_panel:
            self._status_panel.show_dropped_change_notice(
                notice.format(item=self._stale_item_label(database_id, resource))
            )

    def _restore_project_tree_bid_selection_if_needed(self) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        selected_node = self.main_window.project_view.get_selected_node_state()
        if (
            selected_node
            and selected_node.get("kind") == "bid"
            and selected_node.get("bid_uid") == bid_ref.bid_uid
            and normalize_path(selected_node.get("file_path") or "")
            == normalize_path(bid_ref.file_path)
        ):
            return
        self.main_window.project_view.restore_bid_selection(bid_ref)

    def _refresh_takeoff_dependent_page_controls(
        self,
        page_uid: str = "",
        *,
        page_uids=None,
        bid_areas=None,
        refresh_area_usage=True,
        refresh_page_usage=True,
    ) -> None:
        affected_pages = list(
            dict.fromkeys(page_uids if page_uids is not None else [page_uid])
        )
        if refresh_page_usage and self.takeoff_sidebar:
            for uid in affected_pages:
                self.takeoff_sidebar.set_page_has_takeoffs(
                    uid, self.project_data.has_takeoffs_for_pages([uid])
                )
        if not refresh_area_usage or not self._settings_bar:
            return
        if bid_areas is None:
            bid_areas = self.project_data.get_area_uids_with_takeoff()
        active_page_uid = self.ui_state_manager.active_page_uid
        if active_page_uid in affected_pages:
            page_areas = self.project_data.get_area_uids_with_takeoff_for_page(
                active_page_uid
            )
            self._settings_bar.update_area_usage(bid_areas, page_areas)
        else:
            self._settings_bar.update_area_usage(bid_areas)

    def _do_file_refresh(self, *, rebuild_project_tree: bool = True) -> None:
        hierarchy = self.project_data.get_hierarchy()
        loaded_files = build_loaded_files(hierarchy)
        self._cache_bid_data(loaded_files)
        if self._undo_service:
            self._undo_service.drop_steps_of_replaced_bids()
        if rebuild_project_tree:
            self.main_window.project_view.build_complete_structure(loaded_files)

    def refresh_hierarchy_projection(self) -> None:
        if not self._is_cleaning_up:
            self._do_file_refresh()

    def _finish_refresh(
        self, *, accept_reconstructed_placement_conditions: bool = False
    ) -> None:
        snap = self._nav.refresh_snapshot
        if not snap:
            self._nav.finish_refresh(NavState.FILE_LOADED_NO_BID)
            self.main_window.refresh_window_title()
            return
        has_file = bool(self.project_data.get_current_file_path())
        if snap.bid_ref:
            if not self._finish_bid_refresh(
                snap, has_file, accept_reconstructed_placement_conditions
            ):
                return
        elif snap.project_uid:
            self._finish_project_refresh(snap, has_file)
        elif snap.database_selected and snap.selected_file_path:
            self._reset_takeoff_workspace_state()
            self.main_window.project_view.restore_file_selection(
                snap.selected_file_path
            )
            self._set_takeoff_tab_visible(False)
            self._nav.finish_refresh(
                NavState.FILE_LOADED_NO_BID if has_file else NavState.NO_FILE
            )
        else:
            self._reset_takeoff_workspace_state()
            self._set_takeoff_tab_visible(False)
            self._nav.finish_refresh(
                NavState.FILE_LOADED_NO_BID if has_file else NavState.NO_FILE
            )
        self.ui_access_manager.refresh()
        self._update_export_menu_state()
        self._sync_page_info_status()
        self.main_window.refresh_window_title()

    def _finish_bid_refresh(
        self, snap, has_file: bool, accept_reconstructed_placement_conditions: bool
    ) -> bool:
        if not self.project_data.get_bid(snap.bid_ref):
            self._finish_missing_bid_refresh(snap, has_file)
            return False
        self.main_window.project_view.restore_bid_selection(snap.bid_ref)
        if self.project_data.get_current_bid_ref() != snap.bid_ref:
            self._nav.finish_refresh(
                NavState.FILE_LOADED_NO_BID if has_file else NavState.NO_FILE
            )
            self.handle_bid_selection(snap.bid_ref, force=True)
            return False
        self._resolve_bid_lock_state(snap.bid_ref)
        self._reset_takeoff_workspace_state(clear_sidebars=False)
        valid_highlighted = self._validate_condition_uids(
            snap.highlighted_condition_uids
        )
        self.ui_state_manager.set_highlighted_conditions(valid_highlighted)
        valid_pages, active_page = self._resolve_authoritative_page_selection(
            snap.page_uids,
            snap.active_page_uid,
        )
        if active_page != snap.active_page_uid:
            self._viewer.clear_plan_view()
        self.ui_state_manager.set_page_selection(valid_pages)
        self.ui_state_manager.active_page_uid = active_page
        self.project_data.select_pages(valid_pages)
        can_restore_placement = self._restore_refresh_placement(
            snap, accept_reconstructed_placement_conditions
        )
        self._stage_takeoff_restore(
            page_uids=valid_pages,
            active_page_uid=active_page,
            selected_area_uid=snap.selected_area_uid,
            place_condition_uid=(
                snap.place_condition_uid if can_restore_placement else None
            ),
            place_condition_uids=(
                snap.place_condition_uids if can_restore_placement else []
            ),
        )
        base_target = self._nav.compute_state_for(
            has_file=has_file,
            bid_ref=snap.bid_ref,
            active_page_uid=active_page,
        )
        self._nav.finish_refresh(base_target)
        self._restore_refresh_tab(active_page)
        return True

    def _finish_missing_bid_refresh(self, snap, has_file: bool) -> None:
        self._reset_takeoff_workspace_state()
        self.ui_state_manager.set_bid_selection(None)
        self._sync_undo_bid()
        self.project_data.deselect_pages()
        self._viewer.clear_plan_view()
        self._clear_mesh_views_for_scene_update()
        self._discard_mesh_camera_states(bid_ref=snap.bid_ref)
        self.main_window.project_view.restore_file_selection(
            snap.selected_file_path or snap.bid_ref.file_path
        )
        self._set_takeoff_tab_visible(False)
        self._nav.finish_refresh(
            NavState.FILE_LOADED_NO_BID if has_file else NavState.NO_FILE
        )
        self.ui_access_manager.refresh()
        self._update_export_menu_state()
        self.main_window.set_database_window_title(
            snap.selected_file_path or snap.bid_ref.file_path
        )

    def _restore_refresh_placement(
        self, snap, accept_reconstructed_placement_conditions: bool
    ) -> bool:
        placement_is_current = True
        if snap.place_condition_uid:
            placement_is_current = bool(
                self._placement.is_active
                and self._reconcile_active_placement(
                    accept_reconstructed_conditions=(
                        accept_reconstructed_placement_conditions
                    )
                )
            )
        can_restore_placement = bool(
            snap.place_condition_uid
            and placement_is_current
            and self._placement.is_active
            and snap.place_condition_uid in self.project_data.get_bid_conditions()
            and self._is_condition_placeable(snap.place_condition_uid)
        )
        if (
            snap.place_condition_uid
            and placement_is_current
            and not can_restore_placement
        ):
            self._reset_to_select_mode()
        return can_restore_placement

    def _restore_refresh_tab(self, active_page: str | None) -> None:
        if self._tab_widget and self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF:
            self._activate_takeoff_workspace()
        elif self._tab_widget and self._tab_widget.currentIndex() == TAB_INDEX_SUMMARY:
            if active_page:
                self._update_settings_bar(active_page)
            elif self._settings_bar:
                self._settings_bar.clear_page()
            self._load_condition_summary()

    def _finish_project_refresh(self, snap, has_file: bool) -> None:
        self._reset_takeoff_workspace_state()
        restored_project_file_path = (
            self.project_data.get_hierarchy().find_file_path_for_project(
                snap.project_uid,
                snap.selected_file_path,
            )
        )
        if restored_project_file_path:
            self.main_window.project_view.restore_project_selection(
                snap.project_uid,
                snap.selected_file_path or restored_project_file_path,
            )
        else:
            selected_file_path = (
                snap.selected_file_path or self.project_data.get_current_file_path()
            )
            self.ui_state_manager.reset_selections()
            self.ui_state_manager.set_database_selected(
                bool(selected_file_path), selected_file_path
            )
            if selected_file_path:
                self.main_window.project_view.restore_file_selection(selected_file_path)
        self._set_takeoff_tab_visible(False)
        self._nav.finish_refresh(
            NavState.FILE_LOADED_NO_BID if has_file else NavState.NO_FILE
        )

    def _validate_condition_uids(self, uids: set) -> set:
        if not uids:
            return set()
        conditions = self.project_data.get_bid_conditions()
        return {uid for uid in uids if uid in conditions}

    def _on_file_unloaded(
        self, file_path: str = "", active_context_removed: bool = True
    ) -> None:
        self.project_operations.cancel_navigation_load(file_path)
        removed_path = file_path or ""
        for pending_bid in tuple(self._pending_3d_takeoff_uids_by_bid):
            if normalize_path(pending_bid.file_path) == normalize_path(removed_path):
                self._pending_3d_takeoff_uids_by_bid.pop(pending_bid, None)
        if self._bid_clipboard is not None:
            self._bid_clipboard.clear_for_file(removed_path)
        selected_path = self.ui_state_manager.selected_file_path
        if removed_path and selected_path:
            active_context_removed = active_context_removed or (
                normalize_path(removed_path) == normalize_path(selected_path)
            )
        if not active_context_removed:
            self._discard_mesh_camera_states(file_path=removed_path)
            self._refresh_project_tree_after_file_unload()
            self.ui_access_manager.refresh()
            self._update_menu_state()
            return
        self._prepare_plan_for_authoritative_refresh()
        self._placement.force_exit()
        self.ui_state_manager.reset_selections()
        self.ui_state_manager.set_database_selected(False)
        self._reset_takeoff_workspace_state()
        self._sync_undo_bid()
        self.ui_access_manager.refresh()
        self.project_data.clear_page_selection()
        self._viewer.clear_plan_view()
        self._clear_mesh_views_for_scene_update()
        for view in self._native_3d_views():
            self._project_pending_3d_mutations(view, None)
        self._discard_mesh_camera_states(file_path=removed_path)
        self._set_takeoff_tab_visible(False)
        self._refresh_project_tree_after_file_unload()
        self._update_export_menu_state()
        self._sync_page_info_status()
        self._sync_collaboration_status("", reset_mutation=True)
        self.main_window.refresh_window_title()

    def _refresh_project_tree_after_file_unload(self) -> None:
        has_files = bool(self.project_data.get_current_file_path())
        if has_files:
            hierarchy = self.project_data.get_hierarchy()
            loaded_files = build_loaded_files(hierarchy)
            self._cache_bid_data(loaded_files)
            self.main_window.project_view.build_complete_structure(loaded_files)
            self._nav.transition_to(NavState.FILE_LOADED_NO_BID)
        else:
            self.main_window.project_view.reset()
            self._sync_monitoring_state()
            self._nav.transition_to(NavState.NO_FILE)

    def _on_file_selected(
        self,
        file_path: str | None = None,
        project_uid: str | None = None,
        is_database_root: bool = False,
    ) -> None:
        self.project_operations.cancel_navigation_load()
        previous_bid_ref = self.ui_state_manager.get_selected_bid_ref()
        self._save_current_page_view_state()
        if previous_bid_ref is not None and not self._flush_deferred_for_file(
            previous_bid_ref.file_path
        ):
            self._restore_project_tree_bid_selection_if_needed()
            self._sync_page_info_status()
            return
        self._prepare_plan_for_authoritative_refresh()
        self._placement.force_exit()
        self.ui_state_manager.reset_selections()
        self.ui_state_manager.set_database_selected(is_database_root, file_path)
        self.ui_state_manager.set_project_uid(project_uid)
        self.main_window.refresh_window_title()
        self.project_data.clear_bid()
        self._reset_takeoff_workspace_state()
        self._sync_undo_bid()
        self._nav.transition_to(NavState.FILE_LOADED_NO_BID)
        self.ui_access_manager.refresh()
        self.project_data.deselect_pages()
        self._set_takeoff_tab_visible(False)
        self._viewer.clear_plan_view()
        self._clear_mesh_views_for_scene_update()
        self._update_export_menu_state()
        self._sync_page_info_status()
        collaboration_status = self._sync_collaboration_status(
            file_path or "",
            reset_mutation=True,
        )
        if collaboration_status is not None and (
            collaboration_status.state == SynchronizationState.RECONCILIATION_REQUIRED
        ):
            self._on_full_reconciliation_required(
                file_path,
                collaboration_status.message,
            )

    def _on_app_config_updated(self, setting: str = "", value=None) -> None:
        _ = setting
        self.ui_state_manager.sync_from_config()
        needs_condition_display_refresh = (
            self._app_config_presentation.apply_updated_options(
                self.main_window,
                self.main_window._config_model,
                value,
            )
        )
        self.main_window.menu_controller.update_menu_states()
        if needs_condition_display_refresh:
            self._refresh_condition_display_after_app_config_change()

    def _refresh_condition_display_after_app_config_change(self) -> None:
        prev_highlighted = set(self.ui_state_manager.highlighted_condition_uids)
        self._sidebar.refresh_conditions_from_memory()
        if prev_highlighted and self.conditions_sidebar:
            self.conditions_sidebar.highlight_conditions(prev_highlighted)
        if self.ui_access_manager.is_allowed(Feature.VIEW_3D):
            selected_pages = self.project_data.get_selected_page_uids()
            self._request_or_defer_mesh_refresh(selected_pages)
        if self.ui_access_manager.is_allowed(Feature.VIEW_2D):
            self._update_plan_view_for_active()
            self.main_window.refresh_detached_plan_views()

    def _on_license_status_changed(self, has_license: bool) -> None:
        del has_license
        self._viewer.update_license_plan_state()
        if self.ui_access_manager.is_allowed(Feature.VIEW_3D):
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )
        else:
            self._clear_mesh_views_for_scene_update()
        self.ensure_select_mode()

    def _on_native_scene_updated(
        self,
        geometries: list[MeshGeometry],
        scene_identity: MeshSceneIdentity,
        scene_failed: bool,
    ) -> None:
        if self._is_cleaning_up:
            return
        if self._nav.is_refreshing:
            self._pending_dirty_mesh_refresh = False
            self._mark_mesh_scene_dirty(list(scene_identity.page_uids))
            return
        if not self.ui_access_manager.is_allowed(Feature.VIEW_3D):
            self._clear_mesh_views_for_scene_update()
            return
        if scene_identity.generation <= 0:
            logger.warning("Discarding native scene without a complete identity")
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        selected_pages = normalize_scene_page_uids(
            self.project_data.get_selected_page_uids()
        )
        if (
            scene_identity.bid_ref != bid_ref
            or scene_identity.page_uids != selected_pages
        ):
            return
        cached_identity = (
            self._last_mesh_scene.scene_identity
            if self._last_mesh_scene is not None
            else None
        )
        if (
            isinstance(cached_identity, MeshSceneIdentity)
            and cached_identity.bid_ref == scene_identity.bid_ref
            and cached_identity.page_uids == scene_identity.page_uids
            and cached_identity.generation >= scene_identity.generation
        ):
            return
        if scene_failed:
            cached_scene_matches = bool(
                isinstance(cached_identity, MeshSceneIdentity)
                and cached_identity.bid_ref == scene_identity.bid_ref
                and cached_identity.page_uids == scene_identity.page_uids
            )
            if not cached_scene_matches:
                self._clear_mesh_replay_buffer()
            self._pending_dirty_mesh_refresh = False
            self._mark_mesh_scene_dirty(list(scene_identity.page_uids))
            for surface, is_live in (
                (self.opengl_viewer, self._is_embedded_3d_active()),
                (self._mesh_window, self._is_detached_mesh_visible()),
            ):
                if surface is not None and is_live:
                    if cached_scene_matches:
                        self._replay_mesh_if_current(surface)
                    surface.apply_scene_failure(scene_identity)
            return
        (
            vertices,
            normals,
            indices,
            colors,
            condition_uids,
            takeoff_uids,
        ) = _mesh_geometries_to_render_buffers(geometries)
        page_floor_elevations = MappingProxyType(
            resolve_page_floor_elevations(
                (geometry.page_uid, geometry.vertices[2::3]) for geometry in geometries
            )
        )
        publication = _MeshScenePublication(
            vertices=vertices,
            normals=normals,
            indices=indices,
            colors=colors,
            scene_identity=scene_identity,
            page_floor_elevations=page_floor_elevations,
            condition_uids=condition_uids,
            takeoff_uids=takeoff_uids,
            tower_cranes=tuple(
                geometry.tower_crane
                for geometry in geometries
                if geometry.tower_crane is not None
            ),
        )
        self._last_mesh_scene = publication
        self._tower_crane_tagged = (bid_ref, self._current_tower_crane_specs())
        if self._pending_dirty_mesh_refresh:
            self._clear_mesh_dirty_state()
        live_embedded = self._is_embedded_3d_active()
        live_detached = self._is_detached_mesh_visible()
        live_surfaces = tuple(
            surface
            for surface, is_live in (
                (self.opengl_viewer, live_embedded),
                (self._mesh_window, live_detached),
            )
            if surface is not None and is_live
        )
        for surface in live_surfaces:
            publication.apply_to(surface)
            self._project_pending_3d_mutations(surface, bid_ref)
        if selected_pages and live_surfaces:
            self._plan_view_signaler.request()

    def handle_bid_selection(
        self,
        bid_ref: BidRef | None,
        force: bool = False,
        *,
        keep_view: bool = False,
    ) -> None:
        prev_bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if (
            bid_ref
            and prev_bid_ref
            and bid_ref == prev_bid_ref
            and not force
            and not self.project_operations.navigation_load_in_progress()
        ):
            return
        self._save_current_page_view_state()
        if (
            prev_bid_ref is not None
            and bid_ref != prev_bid_ref
            and not self._flush_deferred_for_file(prev_bid_ref.file_path)
        ):
            self._restore_project_tree_bid_selection_if_needed()
            self._sync_page_info_status()
            return
        if not bid_ref:
            self.project_operations.cancel_navigation_load()
            if prev_bid_ref:
                self._sql_collaboration.update_presence(
                    prev_bid_ref.file_path, None, None
                )
            if self._plan_view_handler is not None:
                self._plan_view_handler.hide_pending_takeoff_placement_previews()
            self._prepare_plan_for_authoritative_refresh()
            self._placement.force_exit()
            self.ui_state_manager.set_bid_selection(None)
            self.ui_state_manager.set_database_selected(False)
            self.ui_state_manager.set_file_path(None)
            self.project_data.clear_bid()
            self._reset_takeoff_workspace_state()
            self._sync_undo_bid()
            self._nav.transition_to(
                self._nav.compute_state_for(
                    has_file=bool(self.project_data.get_current_file_path()),
                    bid_ref=None,
                    active_page_uid=None,
                )
            )
            self.ui_access_manager.refresh()
            self.project_data.deselect_pages()
            self._viewer.clear_plan_view()
            self._clear_mesh_views_for_scene_update()
            self._set_takeoff_tab_visible(False)
            self._update_export_menu_state()
            self._sync_page_info_status()
            self._sync_collaboration_status("", reset_mutation=True)
            self.main_window.refresh_window_title()
            return
        prev_current_file_path = self.project_data.get_current_file_path()
        has_loaded_file = bool(
            prev_current_file_path or self.project_data.get_bid(bid_ref)
        )
        if not self._nav.begin_bid_load(has_loaded_file):
            self._sync_page_info_status()
            return
        if (
            not force
            and bid_ref == prev_bid_ref
            and self.project_data.are_bid_layers_unread()
        ):
            keep_view = True
        kept_pages = self.project_data.get_all_pages() if keep_view else None
        try:
            self.project_operations.request_load_bid(
                bid_ref,
                lambda success, message: self._complete_bid_navigation_load(
                    bid_ref,
                    prev_bid_ref,
                    prev_current_file_path,
                    success,
                    message,
                    kept_pages,
                ),
            )
            self._sync_page_info_status()
        except DatabaseCatalogError as exc:
            logger.warning("Failed to start the selected SQL bid load", exc_info=True)
            self._complete_bid_navigation_load(
                bid_ref,
                prev_bid_ref,
                prev_current_file_path,
                False,
                str(exc),
            )
        except Exception as exc:
            logger.exception("Failed to start the selected bid load")
            self._complete_bid_navigation_load(
                bid_ref,
                prev_bid_ref,
                prev_current_file_path,
                False,
                describe_failure(
                    exc,
                    PROJECT_OPERATIONS_SERVICE_MESSAGE_THE_BID_COULD_NOT_BE_OPENED,
                    PROJECT_OPERATIONS_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_OPENING,
                ),
            )

    def _complete_bid_navigation_load(
        self,
        bid_ref: BidRef,
        prev_bid_ref: BidRef | None,
        prev_current_file_path: str | None,
        load_success: bool,
        load_error: str,
        kept_pages: list[Page] | None = None,
    ) -> None:
        if self._is_cleaning_up:
            return
        if not load_success:
            if prev_current_file_path:
                self.project_data.set_current_file(prev_current_file_path)
            elif prev_bid_ref:
                self.project_data.set_current_file(prev_bid_ref.file_path)
            self.ui_access_manager.refresh()
            self._update_menu_state()
            self._restore_project_tree_bid_selection_if_needed()
            if load_error:
                show_warning(
                    self.main_window,
                    UI_EVENT_COORDINATOR_TITLE_OPEN_SQL_BID,
                    load_error,
                )
            self._sync_page_info_status()
            return
        if prev_bid_ref and bid_ref.file_path != prev_bid_ref.file_path:
            self._sql_collaboration.update_presence(prev_bid_ref.file_path, None, None)
        kept_takeoff_uids = (
            [] if kept_pages is None else list(self._selected_takeoff_uids)
        )
        self._prepare_plan_for_authoritative_refresh()
        if self._plan_view_handler is not None:
            self._plan_view_handler.hide_pending_takeoff_placement_previews()
        self._placement.force_exit()
        self.ensure_select_mode()
        if kept_pages is not None:
            self._show_bid_read_again(bid_ref, kept_pages, kept_takeoff_uids)
            return
        self.ui_state_manager.set_bid_selection(bid_ref)
        self._reset_takeoff_workspace_state()
        self._sync_collaboration_status(
            bid_ref.file_path,
            reset_mutation=bool(
                prev_bid_ref and prev_bid_ref.file_path != bid_ref.file_path
            ),
        )
        self._sql_collaboration.update_presence(
            bid_ref.file_path, bid_ref.bid_uid, None
        )
        self._sync_undo_bid()
        self.project_data.deselect_pages()
        self.ui_state_manager.set_page_selection([])
        self._viewer.clear_plan_view()
        self._begin_mesh_views_for_bid_load(bid_ref)
        self._resolve_bid_lock_state(bid_ref)
        self._nav.transition_to(NavState.BID_ACTIVE_NO_PAGES)
        self.ui_access_manager.refresh()
        self._update_export_menu_state()
        self.main_window.refresh_window_title()
        self._set_takeoff_tab_visible(True)
        if self._tab_widget and self._tab_widget.currentIndex() == TAB_INDEX_TAKEOFF:
            self._activate_takeoff_workspace()
        self._sync_page_info_status()

    def _show_bid_read_again(
        self, bid_ref: BidRef, kept_pages: list[Page], kept_takeoff_uids: list[str]
    ) -> None:
        for kept in kept_pages:
            page = self.project_data.get_page(kept.uid)
            if page is not None and kept.zoom_fac > 0:
                page.zoom_fac = kept.zoom_fac
                page.current_x = kept.current_x
                page.current_y = kept.current_y
        self._nav.start_refresh(
            self.ui_state_manager,
            self._placement,
            selected_area_uid=self.ui_state_manager.selected_area_uid,
        )
        self._begin_mesh_views_for_bid_load(bid_ref)
        self._mark_mesh_scene_dirty(self.ui_state_manager.selected_page_uids)
        self._finish_refresh()
        self._sync_selection(self._SOURCE_MODEL, kept_takeoff_uids)
        self._flush_dirty_mesh_refresh_if_needed()
        self.main_window.refresh_detached_plan_views()

    def handle_page_selection(self, page_uids: list[str]) -> None:
        if self._nav.is_refreshing:
            return
        if not self.ui_state_manager.get_selected_bid_ref():
            if self.ui_state_manager.selected_page_uids:
                self._update_page_selection([])
            return
        self._update_page_selection(page_uids)

    def handle_active_page_changed(self, active_uid: str | None) -> None:
        if self._nav.is_refreshing:
            return
        self._prepare_plan_for_authoritative_refresh()
        if active_uid != self._unpicked_fallback_page_uid:
            self._unpicked_fallback_page_uid = None
        self._save_current_page_view_state(selected_page_override=active_uid)
        self.ui_state_manager.active_page_uid = active_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        self._sync_navigation_for_active_page(bid_ref, active_uid)
        if bid_ref:
            self._sql_collaboration.update_presence(
                bid_ref.file_path, bid_ref.bid_uid, active_uid
            )
        if active_uid:
            self._update_settings_bar(active_uid)
            self._sync_overlay_display_mode(active_uid)
            self._update_native_page_textures()
        elif self._settings_bar:
            self._settings_bar.clear_page()
        if active_uid and self.ui_access_manager.is_allowed(Feature.VIEW_2D):
            self._update_plan_view(active_uid)
        else:
            self._viewer.clear_plan_view()
            self._sidebar.update_conditions_quantities()
        if (
            self._placement.is_active
            and self.plan_view is not None
            and self.plan_view.cursor_mode != CURSOR_MODE_PLACE
        ):
            logger.warning(
                UI_EVENT_COORDINATOR_LOG_RESETTING_STALE_PLACEMENT_STATE_AFTER_PAGE.format(
                    cursor_mode=self.plan_view.cursor_mode
                )
            )
            self._placement.force_exit()
        self._sync_page_info_status()
        self._update_export_menu_state()

    def _sync_navigation_for_active_page(
        self, bid_ref: BidRef | None, active_page_uid: str | None
    ) -> None:
        if not bid_ref:
            return
        if not active_page_uid:
            if self._placement.is_active:
                self._placement.force_exit()
            if self._nav.current_state != NavState.BID_ACTIVE_NO_PAGES:
                self._nav.transition_to(NavState.BID_ACTIVE_NO_PAGES)
            return
        if self._nav.current_state == NavState.PLACE_MODE:
            return
        if self._nav.current_state == NavState.FILE_LOADED_NO_BID:
            self._nav.transition_to(NavState.BID_ACTIVE_NO_PAGES)
        if self._nav.current_state != NavState.BID_ACTIVE_PAGES_SELECTED:
            self._nav.transition_to(NavState.BID_ACTIVE_PAGES_SELECTED)

    def _sync_page_info_status(self) -> None:
        if not self._status_panel:
            return
        if self.project_operations.navigation_load_in_progress():
            self._status_panel.set_page_info(_BID_PAGES_LOADING_STATUS)
            return
        if not self._tab_widget or self._tab_widget.currentIndex() not in (
            TAB_INDEX_TAKEOFF,
            TAB_INDEX_SUMMARY,
        ):
            self._status_panel.set_page_info("")
            return
        selected = self.ui_state_manager.selected_page_uids
        if not selected:
            self._status_panel.set_page_info("")
            return
        on_3d = self._view_stack is not None and self._view_stack.currentIndex() == 0
        if on_3d:
            names = []
            for uid in selected:
                page = self.project_data.get_page(uid)
                names.append(page.name if page else uid)
            self._status_panel.set_page_info(", ".join(names))
            return
        uid = self.ui_state_manager.active_page_uid or selected[0]
        page = self.project_data.get_page(uid)
        name = page.name if page else uid
        self._status_panel.set_page_info(name)

    def sync_after_startup_load(self) -> None:
        hierarchy = self.project_data.get_hierarchy()
        loaded_files = build_loaded_files(hierarchy)
        self._cache_bid_data(loaded_files)
        self.main_window.project_view.build_complete_structure(loaded_files)
        self._nav.transition_to(NavState.FILE_LOADED_NO_BID)
        self.main_window.project_view.notify_current_selection()

    def _rebuild_ui_after_file_load(self) -> None:
        hierarchy = self.project_data.get_hierarchy()
        loaded_files = build_loaded_files(hierarchy)
        self._cache_bid_data(loaded_files)
        self.main_window.project_view.build_complete_structure(loaded_files)

    def _update_settings_bar(self, page_uid: str) -> None:
        if not self._settings_bar:
            return
        if not page_uid:
            self._settings_bar.clear_page()
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            self._settings_bar.clear_page()
            return
        selected_area = self.project_data.get_page_area_selections().get(page_uid)
        areas_for_page = self.project_data.get_area_uids_with_takeoff_for_page(page_uid)
        self._settings_bar.load_page(
            page_uid,
            page.scale_factor1,
            page.scale_factor2,
            selected_area,
            areas_with_takeoff=areas_for_page,
        )
        self.ui_state_manager.selected_area_uid = (
            self._settings_bar.get_selected_area_uid() or ""
        )

    def _update_page_selection(self, page_uids: list[str]) -> None:
        previous = list(self.ui_state_manager.selected_page_uids)
        selected = self.project_data.select_pages(page_uids)
        self.ui_state_manager.set_page_selection(selected)
        selection_changed = normalize_scene_page_uids(
            selected
        ) != normalize_scene_page_uids(previous)
        if self.ui_access_manager.is_allowed(Feature.VIEW_3D):
            if selection_changed:
                self._request_or_defer_mesh_refresh(selected)
            elif self._mesh_scene_dirty:
                self._flush_dirty_mesh_refresh_if_needed()
        self._sidebar.update_conditions_quantities()
        self._update_export_menu_state()
        self._sync_page_info_status()

    def _cache_bid_data(self, loaded_files: list[LoadedFile]) -> None:
        if self._bid_data_cache:
            self._bid_data_cache.clear()
        cache: dict[BidRef, Bid] = {}
        for loaded_file in loaded_files:
            file_path = loaded_file.file_path
            for project in loaded_file.projects:
                for bid in project.bids:
                    ref = BidRef(file_path=file_path, bid_uid=bid.uid)
                    cache[ref] = bid
            for bid in loaded_file.orphan_bids:
                ref = BidRef(file_path=file_path, bid_uid=bid.uid)
                cache[ref] = bid
        self._bid_data_cache = cache
        self._sync_monitoring_state()

    def _sync_undo_bid(self) -> None:
        if not self._undo_service:
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        self._undo_service.set_active_bid(bid_ref)

    def _sync_monitoring_state(self) -> None:
        self.visualization_service.start_database_monitoring()

    def _save_current_page_view_state(
        self, selected_page_override: str | None = None
    ) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        active_page_uid = self.ui_state_manager.active_page_uid
        page_uid = self.plan_view.current_page_uid if self.plan_view else None
        can_persist = self.ui_access_manager.is_allowed(
            Feature.EDIT_PAGE_SETTINGS
        ) or self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )
        if page_uid and self.plan_view.is_view_state_stable:
            zoom_fac, cx, cy = self.plan_view.get_view_state()
            if zoom_fac > 0:
                page = self.project_data.get_page(page_uid)
                if page:
                    page.zoom_fac = zoom_fac
                    page.current_x = cx
                    page.current_y = cy
                if can_persist:
                    self._deferred_persistence.schedule_page_view_state(
                        bid_ref.file_path,
                        bid_ref.bid_uid,
                        page_uid,
                        zoom_fac,
                        cx,
                        cy,
                    )
        if not can_persist:
            return
        page_to_save = selected_page_override or page_uid or active_page_uid
        if not page_to_save or page_to_save == self._unpicked_fallback_page_uid:
            return
        if not self.project_data.get_page(page_to_save):
            self._deferred_persistence.cancel_bid_selected_pages(
                bid_ref.file_path, [bid_ref.bid_uid]
            )
            return
        self._deferred_persistence.schedule_bid_selected_page(
            bid_ref.file_path, bid_ref.bid_uid, page_to_save
        )

    def _flush_deferred_for_file(self, file_path: str | None) -> bool:
        if not file_path:
            return True
        return bool(self._deferred_persistence.flush_for_file(file_path))

    def save_or_reload(
        self,
        file_path: str,
        save: Callable[[], object],
        *,
        show: Callable[[str], None] | None = None,
        uncertain: object | None = None,
    ) -> object | None:
        return save_or_reload(
            save, lambda: self.recover_uncertain_save(file_path, show), uncertain
        )

    def recover_uncertain_save(
        self, file_path: str, show: Callable[[str], None] | None = None
    ) -> None:
        self._plan_view_handler.recover_uncertain_save(file_path, show=show)

    def save_for_dialog(self, file_path: str, save: Callable[[], object]) -> object:
        return self.save_or_reload(file_path, save, show=raise_uncertain_save)

    def _save_page_dialog(
        self, file_path: str, title: str, save: Callable[[], object]
    ) -> object:
        return self.save_or_reload(
            file_path,
            save,
            show=lambda message: show_warning(self.main_window, title, message),
            uncertain=True,
        )

    def _flush_or_tell_lost_change(self, file_path: str) -> bool:
        if self._flush_deferred_for_file(file_path):
            return True
        self._show_unsaved_change(
            UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED_EARLIER_COULD_NOT_BE
        )
        return False

    def flush_deferred_for_file(self, file_path: str | None) -> bool:
        return self._flush_deferred_for_file(file_path)

    def _sync_overlay_display_mode(self, page_uid: str | None) -> None:
        if not page_uid:
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            return
        mode = page.image_show_mode
        if self.plan_view and self.plan_view.current_page_uid == page_uid:
            self.plan_view.set_overlay_display_mode(mode)
        for view in self._native_3d_views():
            view.set_overlay_display_mode(mode)

    def _load_takeoff_sidebar(self, bid_ref: BidRef) -> None:
        self._sidebar.load_takeoff_sidebar(bid_ref, self._bid_data_cache)

    def _update_plan_view_for_active(
        self, condition_uids=None, takeoff_uids=None, refresh_quantities=True
    ) -> None:
        self._viewer.update_plan_view_for_active(changed_takeoff_uids=takeoff_uids)
        self._apply_pending_hotlink_named_view_focus(require_stable=True)
        if not refresh_quantities:
            return
        if condition_uids is None:
            self._sidebar.update_conditions_quantities()
        else:
            self._sidebar.update_conditions_quantities(condition_uids=condition_uids)

    def _update_plan_view(
        self,
        page_uid: str | None,
        condition_uids=None,
        takeoff_uids=None,
        refresh_quantities=True,
    ) -> None:
        self._viewer.update_plan_view(page_uid, changed_takeoff_uids=takeoff_uids)
        self._apply_pending_hotlink_named_view_focus(require_stable=True)
        if not refresh_quantities:
            return
        if condition_uids is None:
            self._sidebar.update_conditions_quantities()
        else:
            self._sidebar.update_conditions_quantities(condition_uids=condition_uids)

    def _update_plan_view_annotations(
        self,
        page_uid: str | None,
        annotation_uids: list[str] | None = None,
        annotation_types: list[str] | None = None,
    ) -> None:
        active_page_uid = self.ui_state_manager.active_page_uid
        if page_uid and page_uid != active_page_uid:
            return
        self._viewer.update_plan_view(
            page_uid or active_page_uid,
            changed_annotation_uids=annotation_uids,
            changed_annotation_types=annotation_types,
        )
        self._apply_pending_hotlink_named_view_focus(require_stable=True)

    def _on_condition_selected(self, condition_uid: str) -> None:
        self._selection_projected_condition_uids = set()
        if not condition_uid:
            self.ui_state_manager.set_highlighted_conditions(set())
            selected_takeoff_condition_uid = (
                self.plan_view.selected_takeoff_condition_uid()
                if self.plan_view
                else None
            )
            if not selected_takeoff_condition_uid:
                self._placement.force_exit()
                self.ensure_select_mode()
            self._toolbar.refresh()
            return
        selected = (
            self.conditions_sidebar.get_selected_condition_uids()
            if self.conditions_sidebar
            else [condition_uid]
        )
        self.ui_state_manager.set_highlighted_conditions(set(selected))
        if not self._is_takeoff_2d_view_active() or not self._is_condition_placeable(
            condition_uid
        ):
            self._reset_to_select_mode()
            return
        self._placement.enter(condition_uid, selected)
        self._toolbar.refresh()

    def _check_takeoffs_all_negative(self, takeoff_uids: list) -> bool:
        if not takeoff_uids:
            return False
        for uid in takeoff_uids:
            t = self.project_data.get_takeoff(uid)
            if t is None or not t.is_negative:
                return False
        return True

    def _check_takeoffs_curved_state(self, takeoff_uids: list) -> tuple:
        if not takeoff_uids:
            return False, False
        conditions = self.project_data.get_bid_conditions()
        all_linear = True
        all_curved = True
        for uid in takeoff_uids:
            t = self.project_data.get_takeoff(uid)
            if t is None:
                return False, False
            c = conditions.get(t.condition_uid)
            if c is None or not c.is_linear:
                all_linear = False
                break
            if t.curve < 0:
                all_curved = False
        return all_linear, all_curved

    def _selected_takeoff_context_state(self, takeoff_uids: list):
        return build_selected_takeoff_context_state(
            takeoff_uids,
            self.project_data.get_takeoff,
            self.project_data.get_bid_conditions(),
        )

    def _resolve_bid_lock_state(self, bid_ref: BidRef) -> None:
        bid = self.project_data.get_bid(bid_ref)
        bid_status_uid = bid.status_uid if bid else None
        if self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        ):
            is_locked = resolve_bid_status_lock(
                self.project_data.get_job_status_snapshot(bid_ref.file_path),
                bid_status_uid,
            )
            if is_locked is None:
                logger.warning(
                    PROJECT_READ_SERVICE_LOG_JOB_STATUS_OF_A_BID_IN.format(
                        bid_status_uid=bid_status_uid, file_path=bid_ref.file_path
                    )
                )
                is_locked = True
        else:
            is_locked = self._project_read_service.is_bid_locked(
                bid_ref.file_path, bid_status_uid
            )
        self.project_data.set_current_bid_locked(is_locked)

    def _on_bid_locked_rejection(
        self, database_id: str = "", operation_id: str = ""
    ) -> None:
        if self._is_cleaning_up:
            return
        logger.warning(
            "Queued write refused by the SQL writer: the active bid is locked "
            "(operation %s)",
            operation_id,
        )
        self._bid_lock_watch.add(database_id)
        if database_id in self._bid_lock_reverify_scheduled:
            return
        self._bid_lock_reverify_scheduled.add(database_id)
        QtCore.QTimer.singleShot(
            0, lambda: self._reverify_bid_lock_state(database_id, scheduled=True)
        )

    def _on_remote_master_data_changed(
        self, database_id: str = "", families: list[str] | None = None
    ) -> None:
        if database_id in self._bid_lock_watch and "job_statuses" in (families or ()):
            self._reverify_bid_lock_state(database_id)

    def _reverify_bid_lock_state(
        self, database_id: str, *, scheduled: bool = False
    ) -> None:
        if scheduled:
            self._bid_lock_reverify_scheduled.discard(database_id)
        if self._is_cleaning_up:
            return
        active_bid = self.project_data.get_current_bid_ref()
        if (
            active_bid is None
            or normalize_path(active_bid.file_path) != normalize_path(database_id)
            or self.project_data.get_bid(active_bid) is None
        ):
            return
        self._resolve_bid_lock_state(active_bid)
        self.ui_access_manager.refresh()
        self._update_menu_state()
        if self.project_data.is_current_bid_locked():
            self._bid_lock_watch.discard(database_id)

    def _on_page_scale_changed(
        self, file_path: str, page_uid: str, sf1: float, sf2: float
    ) -> None:
        if not self._flush_or_tell_lost_change(file_path):
            self._update_settings_bar(page_uid)
            return
        write_svc = self._project_write_service

        def complete(result: QueuedMutationResult) -> None:
            if result.outcome_status in {
                MutationOutcomeStatus.COMMITTED,
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            self._on_queued_page_change_complete(
                result, UI_EVENT_COORDINATOR_TITLE_SET_SCALE
            )
            bid_ref = self.ui_state_manager.get_selected_bid_ref()
            if (
                bid_ref is not None
                and bid_ref.file_path == file_path
                and self.ui_state_manager.active_page_uid == page_uid
            ):
                self._update_settings_bar(page_uid)

        queued = write_svc.queue_page_setting_if_sql(
            file_path,
            page_uid,
            "scale",
            [sf1, sf2],
            callback=complete,
        )
        if queued is not None:
            if not queued:
                self._tell_if_not_queued_by_bid_lock(file_path)
                self._update_settings_bar(page_uid)
            return
        success = False
        try:
            success = self.save_or_reload(
                file_path,
                lambda: bool(write_svc.save_page_scale(file_path, page_uid, sf1, sf2)),
            )
            if success is None:
                self._update_settings_bar(page_uid)
                return
        except Exception as exc:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_SET_SCALE,
                UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_SCALE_COULD_NOT_BE,
                exc,
                context="Failed to save page scale",
            )
        else:
            if not success:
                self._tell_refused_access_save(
                    self.ui_state_manager.get_selected_bid_ref(),
                    ("page", page_uid),
                    self.project_data.get_page(page_uid),
                )
        if not success:
            self._update_settings_bar(page_uid)

    def rotate_selected_takeoffs_left(self) -> None:
        if self._can_transform_selected_takeoffs():
            self.plan_view.rotate_selected_takeoffs(-90.0)

    def rotate_selected_takeoffs_right(self) -> None:
        if self._can_transform_selected_takeoffs():
            self.plan_view.rotate_selected_takeoffs(90.0)

    def flip_selected_takeoffs_horizontal(self) -> None:
        if self._can_transform_selected_takeoffs():
            self.plan_view.flip_selected_takeoffs(horizontal=True)

    def flip_selected_takeoffs_vertical(self) -> None:
        if self._can_transform_selected_takeoffs():
            self.plan_view.flip_selected_takeoffs(horizontal=False)

    def _can_transform_selected_takeoffs(self) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PLAN_ITEMS):
            return False
        return bool(self.plan_view and self.plan_view.has_selected_takeoffs)

    def rotate_image_left(self) -> None:
        self._adjust_current_page_image(rotation_delta=-90)

    def rotate_image_right(self) -> None:
        self._adjust_current_page_image(rotation_delta=90)

    def flip_image_horizontal(self) -> None:
        self._adjust_current_page_image(toggle_flip_x=True)

    def flip_image_vertical(self) -> None:
        self._adjust_current_page_image(toggle_flip_y=True)

    def _adjust_current_page_image(
        self,
        rotation_delta: int = 0,
        toggle_flip_x: bool = False,
        toggle_flip_y: bool = False,
    ) -> None:
        page_uid = self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not page_uid or not bid_ref:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            return
        rotation = (int(page.rotation or 0) + rotation_delta) % 360
        if rotation not in (0, 90, 180, 270):
            rotation = 0
        flip_x = (not page.flip_x) if toggle_flip_x else page.flip_x
        flip_y = (not page.flip_y) if toggle_flip_y else page.flip_y
        self._save_current_page_view_state(selected_page_override=page_uid)
        if not self._flush_or_tell_lost_change(bid_ref.file_path):
            return
        queued = self._project_write_service.queue_page_setting_if_sql(
            bid_ref.file_path,
            page_uid,
            "image_adjustments",
            [rotation, flip_x, flip_y, page.invert, page.bitonal],
            callback=lambda result: self._on_queued_page_change_complete(
                result, UI_EVENT_COORDINATOR_TITLE_ADJUST_IMAGES
            ),
        )
        if queued is None:
            result = self.save_or_reload(
                bid_ref.file_path,
                lambda: self._project_write_service.save_page_image_adjustments(
                    bid_ref.file_path,
                    [page_uid],
                    rotation,
                    flip_x,
                    flip_y,
                    page.invert,
                    page.bitonal,
                ),
            )
            if result is not None:
                self._tell_if_page_change_failed(result, page_uid)
        elif not queued:
            self._tell_if_not_queued_by_bid_lock(bid_ref.file_path)

    def open_adjust_images_dialog(self) -> None:
        page_uid = self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not page_uid or not bid_ref:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )
        resources = self._page_dialog_resources(bid_ref, page_uid)
        lease_session = (
            ModalEditLeaseSession(
                self,
                bid_ref.file_path,
                resources,
                "AdjustImagesDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def save(settings: ImageAdjustmentSettings) -> bool:
            nonlocal page
            try:
                success = self._save_image_adjustments(
                    bid_ref, page_uid, page, settings
                )
            except Exception:
                logger.exception(
                    "Image adjustment save raised (database=%s, bid=%s, page=%s)",
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    page_uid,
                )
                return False
            if not success:
                logger.warning(
                    "Image adjustment save failed (database=%s, bid=%s, page=%s, "
                    "context_current=%s)",
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    page_uid,
                    self._page_dialog_context_is_current(bid_ref, page_uid, page),
                )
                return False
            current_page = self.project_data.get_page(page_uid)
            if current_page is not None and self._page_dialog_context_is_current(
                bid_ref, page_uid, current_page
            ):
                page = current_page
            return True

        shown: dict[str, object] = {}

        def unchanged_fields_from_page(
            settings: ImageAdjustmentSettings,
        ) -> ImageAdjustmentSettings:
            return self._image_adjustments_to_save(page_uid, shown, settings)

        def save_and_remember(settings: ImageAdjustmentSettings) -> bool:
            saved = save(unchanged_fields_from_page(settings))
            if saved:
                shown.update(_image_adjustment_values(settings))
            return saved

        def finish_async_save(
            settings: ImageAdjustmentSettings,
            success: bool,
            completed: Callable[[bool], None],
        ) -> None:
            if success:
                shown.update(_image_adjustment_values(settings))
            completed(success)

        def build_dialog():
            nonlocal page
            current = self.project_data.get_page(page_uid)
            if current is None:
                return None
            page = current
            shown.clear()
            shown.update(_image_adjustment_values(page))
            return AdjustImagesDialog(
                self._icon_provider,
                self.main_window,
                page.rotation,
                page.flip_x,
                page.flip_y,
                page.invert,
                page.bitonal,
                save_fn=save_and_remember,
                save_async_fn=(
                    (
                        lambda settings, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_image_adjustments_async(
                                    bid_ref,
                                    page_uid,
                                    unchanged_fields_from_page(settings),
                                    lambda success: lease_completed(success, None),
                                    edit_lease_handle=handle,
                                )
                            ),
                            lambda success, _value: finish_async_save(
                                settings, success, completed
                            ),
                        )
                    )
                    if uses_sql_queue
                    else None
                ),
            )

        self._exec_page_dialog(
            build_dialog,
            bid_ref.file_path,
            resources,
            lease_session,
            "AdjustImagesDialog",
        )

    def _exec_page_dialog(
        self,
        build_dialog: Callable[[], QtWidgets.QDialog | None],
        database_id: str,
        resources: tuple[ResourceRef, ...],
        lease_session: ModalEditLeaseSession | None,
        operation_id: str,
    ) -> None:
        if lease_session is None:
            dialog = build_dialog()
            if dialog is None:
                return
            try:
                exec_with_ost_blocking(dialog, self.event_bus)
            finally:
                delete_later_if_valid(dialog)
            return
        self._exec_with_collaboration_lease(
            build_dialog,
            database_id,
            resources,
            lease_session=lease_session,
            operation_id=operation_id,
        )

    def _image_adjustments_to_save(
        self,
        page_uid: str,
        shown: dict[str, object],
        settings: ImageAdjustmentSettings,
    ) -> ImageAdjustmentSettings:
        current = self.project_data.get_page(page_uid)
        if settings.apply_to_all_pages or current is None or not shown:
            return settings
        kept = _image_adjustment_values(current)
        return replace(
            settings,
            **{
                field: kept[field]
                for field, value in _image_adjustment_values(settings).items()
                if value == shown[field]
            },
        )

    def _page_dialog_resources(
        self, bid_ref: BidRef, current_page_uid: str
    ) -> tuple[ResourceRef, ...]:
        bid_value = int(bid_ref.bid_uid)
        page_uids = [target.uid for target in self._rename_page_targets()]
        if current_page_uid not in page_uids:
            page_uids.append(current_page_uid)
        return tuple(ResourceRef("page", uid, bid_value) for uid in page_uids)

    def _page_setting_uids(self, page_uid: str, apply_to_all_pages: bool) -> list[str]:
        if not apply_to_all_pages:
            return [page_uid]
        if not self.takeoff_sidebar:
            return []
        return [
            uid
            for uid in self.takeoff_sidebar.get_page_order()
            if uid and self.project_data.get_page(uid)
        ]

    def _page_dialog_context_is_current(
        self, bid_ref: BidRef, page_uid: str, page: Page
    ) -> bool:
        return bool(
            self.ui_state_manager.get_selected_bid_ref() == bid_ref
            and self.ui_state_manager.active_page_uid == page_uid
            and self.project_data.get_page(page_uid) is page
            and self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS)
        )

    def _save_image_adjustments(
        self,
        bid_ref: BidRef,
        page_uid: str,
        page: Page,
        settings: ImageAdjustmentSettings,
    ) -> bool:
        if not self._page_dialog_context_is_current(bid_ref, page_uid, page):
            return False
        page_uids = self._page_setting_uids(page_uid, settings.apply_to_all_pages)
        if not page_uids:
            return False
        if not self._flush_deferred_for_file(bid_ref.file_path):
            return False
        if self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        ):
            updates = [
                [
                    uid,
                    settings.rotation,
                    settings.flip_x,
                    settings.flip_y,
                    settings.invert,
                    settings.bitonal,
                ]
                for uid in page_uids
            ]
            try:
                return (
                    self._project_write_service.queue_page_settings(
                        bid_ref.file_path,
                        bid_ref.bid_uid,
                        "image_adjustments",
                        updates,
                        lambda _result: None,
                    )
                    >= 0
                )
            except ActiveBidLockedError:
                logger.warning("Image adjustments blocked: the active bid is locked")
                return False
        result = self._save_page_dialog(
            bid_ref.file_path,
            UI_EVENT_COORDINATOR_TITLE_ADJUST_IMAGES,
            lambda: self._project_write_service.save_page_image_adjustments(
                bid_ref.file_path,
                page_uids,
                settings.rotation,
                settings.flip_x,
                settings.flip_y,
                settings.invert,
                settings.bitonal,
            ),
        )
        if result is True:
            return True
        if result.refresh_failed:
            self._warn_page_not_refreshed()
        return result.write_success

    def _save_image_adjustments_async(
        self,
        bid_ref: BidRef,
        page_uid: str,
        settings: ImageAdjustmentSettings,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle,
    ) -> bool:
        page_uids = self._page_setting_uids(page_uid, settings.apply_to_all_pages)
        updates = [
            [
                uid,
                settings.rotation,
                settings.flip_x,
                settings.flip_y,
                settings.invert,
                settings.bitonal,
            ]
            for uid in page_uids
        ]
        return self._save_page_settings_async(
            bid_ref,
            "image_adjustments",
            updates,
            UI_EVENT_COORDINATOR_TITLE_ADJUST_IMAGES,
            completed,
            edit_lease_handle,
        )

    def open_set_scale_dialog(
        self, file_path: str | None = None, page_uid: str | None = None
    ) -> None:
        page_uid = page_uid or self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        file_path = file_path or (bid_ref.file_path if bid_ref else None)
        if not page_uid or not file_path or not bid_ref:
            return
        if file_path != bid_ref.file_path:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            file_path
        )
        resources = self._page_dialog_resources(bid_ref, page_uid) if bid_ref else ()
        lease_session = (
            ModalEditLeaseSession(
                self,
                file_path,
                resources,
                "SetScaleDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue and bid_ref is not None
            else None
        )

        def save(settings: ScaleSettings) -> bool:
            nonlocal page
            try:
                success = self._save_scale_settings(bid_ref, page_uid, page, settings)
            except PageScaleRangeError:
                raise
            except Exception:
                logger.exception(
                    "Page scale save raised (database=%s, bid=%s, page=%s)",
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    page_uid,
                )
                return False
            if not success:
                logger.warning(
                    "Page scale save failed (database=%s, bid=%s, page=%s, "
                    "context_current=%s, page_present=%s, page_current=%s, "
                    "selection_current=%s, edit_allowed=%s)",
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    page_uid,
                    self._page_dialog_context_is_current(bid_ref, page_uid, page),
                    self.project_data.get_page(page_uid) is not None,
                    self.project_data.get_page(page_uid) is page,
                    self.ui_state_manager.get_selected_bid_ref() == bid_ref
                    and self.ui_state_manager.active_page_uid == page_uid,
                    self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS),
                )
                return False
            current_page = self.project_data.get_page(page_uid)
            if current_page is not None and self._page_dialog_context_is_current(
                bid_ref, page_uid, current_page
            ):
                page = current_page
            return True

        def build_dialog():
            nonlocal page
            current = self.project_data.get_page(page_uid)
            if current is None:
                return None
            page = current
            return SetScaleDialog(
                self._icon_provider,
                self.main_window,
                page.scale_factor1,
                page.scale_factor2,
                save_fn=save,
                save_async_fn=(
                    (
                        lambda settings, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_scale_settings_async(
                                    bid_ref,
                                    page_uid,
                                    settings,
                                    lambda success: lease_completed(success, None),
                                    edit_lease_handle=handle,
                                )
                            ),
                            lambda success, _value: completed(success),
                        )
                    )
                    if lease_session is not None
                    else None
                ),
            )

        self._exec_page_dialog(
            build_dialog, file_path, resources, lease_session, "SetScaleDialog"
        )

    def _save_scale_settings(
        self,
        bid_ref: BidRef,
        page_uid: str,
        page: Page,
        settings: ScaleSettings,
    ) -> bool:
        if not self._page_dialog_context_is_current(bid_ref, page_uid, page):
            return False
        page_uids = self._page_setting_uids(page_uid, settings.apply_to_all_pages)
        if not page_uids:
            return False
        if not self._flush_deferred_for_file(bid_ref.file_path):
            return False
        if self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        ):
            try:
                return (
                    self._project_write_service.queue_page_settings(
                        bid_ref.file_path,
                        bid_ref.bid_uid,
                        "scale",
                        [
                            [uid, settings.scale_factor1, settings.scale_factor2]
                            for uid in page_uids
                        ],
                        lambda _result: None,
                    )
                    >= 0
                )
            except ActiveBidLockedError:
                logger.warning("Page scale blocked: the active bid is locked")
                return False
        if len(page_uids) == 1:
            return self._save_page_dialog(
                bid_ref.file_path,
                UI_EVENT_COORDINATOR_TITLE_SET_SCALE,
                lambda: self._project_write_service.save_page_scale(
                    bid_ref.file_path,
                    page_uids[0],
                    settings.scale_factor1,
                    settings.scale_factor2,
                ),
            )
        return self._save_page_dialog(
            bid_ref.file_path,
            UI_EVENT_COORDINATOR_TITLE_SET_SCALE,
            lambda: self._project_write_service.save_page_scales(
                bid_ref.file_path,
                page_uids,
                settings.scale_factor1,
                settings.scale_factor2,
            ),
        )

    def _save_scale_settings_async(
        self,
        bid_ref: BidRef,
        page_uid: str,
        settings: ScaleSettings,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle,
    ) -> bool:
        page_uids = self._page_setting_uids(page_uid, settings.apply_to_all_pages)
        updates = [
            [uid, settings.scale_factor1, settings.scale_factor2] for uid in page_uids
        ]
        return self._save_page_settings_async(
            bid_ref,
            "scale",
            updates,
            UI_EVENT_COORDINATOR_TITLE_SET_SCALE,
            completed,
            edit_lease_handle,
        )

    def _save_page_settings_async(
        self,
        bid_ref: BidRef,
        setting_kind: str,
        updates: list,
        title: str,
        completed,
        edit_lease_handle: EditLeaseHandle,
    ) -> bool:
        if not updates or not self._page_edit_allowed_or_lock_told(bid_ref):
            completed(False)
            return False
        if not self._flush_deferred_for_file(bid_ref.file_path):
            completed(False)
            return False

        def finish(result: QueuedMutationResult) -> None:
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                completed(True)
                return
            self.present_queued_mutation_error(bid_ref.file_path, title, result)
            completed(False)

        try:
            self._project_write_service.queue_page_settings(
                bid_ref.file_path,
                bid_ref.bid_uid,
                setting_kind,
                updates,
                finish,
                edit_lease_handle=edit_lease_handle,
            )
        except ActiveBidLockedError:
            logger.warning("%s blocked: the active bid is locked", title)
            self.tell_bid_locked_before_the_save()
            return False
        except (RuntimeError, ValueError) as exc:
            show_warning(
                self.main_window, title, queued_change_failure_message(exc), exc
            )
            return False
        return True

    def open_rename_page_dialog(self) -> None:
        page_uid = self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not page_uid or not bid_ref:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        pages = self._rename_page_targets()
        if not pages:
            return
        if not any(page.uid == page_uid for page in pages):
            return
        if self.project_data.get_page(page_uid) is None:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )
        bid_value = int(bid_ref.bid_uid) if uses_sql_queue else None
        resources = tuple(ResourceRef("page", page.uid, bid_value) for page in pages)
        lease_session = (
            ModalEditLeaseSession(
                self,
                bid_ref.file_path,
                resources,
                "RenamePageDialog",
                event_bus=self.event_bus,
            )
            if uses_sql_queue
            else None
        )

        def build_dialog():
            targets = self._rename_page_targets()
            active_page = self.project_data.get_page(page_uid)
            if active_page is None or not any(
                target.uid == page_uid for target in targets
            ):
                return None
            page_owners = {
                target.uid: self.project_data.get_page(target.uid) for target in targets
            }
            return RenamePageDialog(
                self._icon_provider,
                self.main_window,
                targets,
                page_uid,
                save_fn=lambda target_page_uid, new_name: self._save_page_name(
                    bid_ref,
                    page_uid,
                    active_page,
                    page_owners,
                    target_page_uid,
                    new_name,
                ),
                save_async_fn=(
                    (
                        lambda target_page_uid, new_name, completed: (
                            lease_session.submit_mutation(
                                lambda handle, lease_completed: (
                                    self._save_page_name_async(
                                        bid_ref,
                                        target_page_uid,
                                        new_name,
                                        lambda success: lease_completed(success, None),
                                        edit_lease_handle=handle,
                                    )
                                ),
                                lambda success, _value: completed(success),
                            )
                        )
                    )
                    if uses_sql_queue
                    else None
                ),
            )

        self._exec_page_dialog(
            build_dialog,
            bid_ref.file_path,
            resources,
            lease_session,
            "RenamePageDialog",
        )

    def _rename_page_targets(self) -> list[PageRenameTarget]:
        if not self.takeoff_sidebar:
            return []
        targets: list[PageRenameTarget] = []
        for page_uid in self.takeoff_sidebar.get_page_order():
            page = self.project_data.get_page(page_uid) if page_uid else None
            if page:
                targets.append(PageRenameTarget(uid=page.uid, name=page.name))
        return targets

    def _save_page_name(
        self,
        bid_ref: BidRef,
        active_page_uid: str,
        active_page: Page,
        page_owners: dict[str, Page | None],
        page_uid: str,
        new_name: str,
    ) -> bool:
        if not self._page_dialog_context_is_current(
            bid_ref, active_page_uid, active_page
        ):
            return False
        target_page = page_owners.get(page_uid)
        if (
            target_page is None
            or self.project_data.get_page(page_uid) is not target_page
        ):
            return False
        if not self._flush_deferred_for_file(bid_ref.file_path):
            return False
        queued = self._project_write_service.queue_page_setting_if_sql(
            bid_ref.file_path,
            page_uid,
            "name",
            [new_name],
        )
        if queued is not None:
            return queued
        return self._save_page_dialog(
            bid_ref.file_path,
            UI_EVENT_COORDINATOR_TITLE_RENAME_PAGE,
            lambda: self._project_write_service.save_page_name(
                bid_ref.file_path, page_uid, new_name
            ),
        )

    def _save_page_name_async(
        self,
        bid_ref: BidRef,
        page_uid: str,
        new_name: str,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle,
    ) -> bool:
        if not self._page_edit_allowed_or_lock_told(bid_ref):
            completed(False)
            return False
        if not self._flush_deferred_for_file(bid_ref.file_path):
            completed(False)
            return False

        def finish(result: QueuedMutationResult) -> None:
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                completed(True)
                return
            self.present_queued_mutation_error(
                bid_ref.file_path, UI_EVENT_COORDINATOR_TITLE_RENAME_PAGE, result
            )
            completed(False)

        try:
            self._project_write_service.queue_page_settings(
                bid_ref.file_path,
                bid_ref.bid_uid,
                "name",
                [[page_uid, new_name]],
                finish,
                edit_lease_handle=edit_lease_handle,
            )
        except ActiveBidLockedError:
            logger.warning("Rename Page blocked: the active bid is locked")
            self.tell_bid_locked_before_the_save()
            return False
        except (RuntimeError, ValueError) as exc:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_RENAME_PAGE,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        return True

    def can_delete_current_page(self) -> bool:
        if not self.main_window.is_takeoff_tab_active():
            return False
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return False
        if not self.ui_state_manager.get_selected_bid_ref():
            return False
        page_uid = self.ui_state_manager.active_page_uid
        if not page_uid or not self.project_data.get_page(page_uid):
            return False
        if not self.takeoff_sidebar:
            return False
        return len(self.takeoff_sidebar.get_page_order()) > 1

    def delete_current_page(self) -> None:
        if not self.can_delete_current_page():
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        page_uid = self.ui_state_manager.active_page_uid
        page = self.project_data.get_page(page_uid) if page_uid else None
        if not bid_ref or not page_uid or not page:
            return
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )
        pages_with_content = (
            self.project_data.get_page_delete_content_snapshot(
                bid_ref.file_path, bid_ref.bid_uid
            )
            if uses_sql_queue
            else self._project_read_service.get_pages_with_delete_content(
                bid_ref.file_path, bid_ref.bid_uid
            )
        )
        if pages_with_content is None:
            show_error(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE,
                UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_VERIFY_PAGE_CONTENTS.format(
                    db_locked_hint=DB_LOCKED_HINT
                ),
            )
            return
        loaded_page_has_content = bool(
            self.project_data.get_page_takeoffs(page_uid)
            or self.project_data.get_page_annotations(page_uid)
        )
        if str(page_uid) in pages_with_content or loaded_page_has_content:
            if not confirm_delete_page_with_contents(
                self.main_window, self._page_delete_display_name(page)
            ):
                return
            if not self._page_edit_allowed_or_lock_told(bid_ref):
                return
            if not (
                self.can_delete_current_page()
                and self.ui_state_manager.get_selected_bid_ref() == bid_ref
                and self.ui_state_manager.active_page_uid == page_uid
                and self.project_data.get_page(page_uid) is page
            ):
                return
        self._execute_page_delete(bid_ref, page_uid, uses_sql_queue)

    def _execute_page_delete(
        self, bid_ref: BidRef, page_uid: str, uses_sql_queue: bool
    ) -> None:
        if not self._stage_selection_after_page_delete(page_uid):
            return
        if not self._flush_or_tell_lost_change(bid_ref.file_path):
            self._clear_staged_takeoff_restore()
            return
        if uses_sql_queue:
            self._queue_sql_page_delete(bid_ref, page_uid)
            return
        result = self.save_or_reload(
            bid_ref.file_path,
            lambda: self._project_write_service.delete_pages_result(
                bid_ref.file_path, [page_uid]
            ),
        )
        if result is None:
            self._clear_staged_takeoff_restore()
            return
        if result.success:
            return
        self._clear_staged_takeoff_restore()
        if result.refresh_failed:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE,
                UI_EVENT_COORDINATOR_MESSAGE_THE_PAGE_WAS_DELETED_BUT_THE,
            )
        elif result.failure_reason == PAGE_DELETE_WOULD_LEAVE_NO_PAGE:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE,
                UI_EVENT_COORDINATOR_MESSAGE_CANNOT_DELETE_THE_LAST_PAGE_IN,
            )
        else:
            show_error(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE,
                UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_PAGE.format(
                    db_locked_hint=DB_LOCKED_HINT
                ),
            )

    def _queue_sql_page_delete(self, bid_ref: BidRef, page_uid: str) -> None:
        stage_token = self._page_delete_stage_token = object()
        failure_handled = []

        def on_complete(result: QueuedMutationResult) -> None:
            if not failure_handled and self._on_queued_page_delete_complete(
                bid_ref.file_path, result, stage_token
            ):
                failure_handled.append(True)

        try:
            self._project_write_service.queue_pages_delete(
                bid_ref.file_path, bid_ref.bid_uid, [page_uid], on_complete
            )
        except ActiveBidLockedError:
            logger.warning("Delete Page blocked: the active bid is locked")
            self.tell_bid_locked_before_the_save()
            self._page_delete_stage_token = None
            self._clear_staged_takeoff_restore()

    def _on_queued_page_delete_complete(
        self, database_id: str, result: QueuedMutationResult, stage_token: object
    ) -> bool:
        if result.outcome_status in (
            MutationOutcomeStatus.COMMITTED,
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        ):
            return False
        if self._page_delete_stage_token is stage_token:
            self._clear_staged_takeoff_restore()
        self.present_queued_mutation_error(
            database_id,
            UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE,
            result,
            critical=True,
        )
        return True

    def _stage_selection_after_page_delete(self, page_uid: str) -> bool:
        if not self.takeoff_sidebar:
            return False
        page_order = [uid for uid in self.takeoff_sidebar.get_page_order() if uid]
        if page_uid not in page_order:
            return False
        remaining = [uid for uid in page_order if uid != page_uid]
        if not remaining:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_DELETE_PAGE,
                UI_EVENT_COORDINATOR_MESSAGE_CANNOT_DELETE_THE_LAST_PAGE_IN,
            )
            return False
        deleted_index = page_order.index(page_uid)
        next_index = min(deleted_index, len(remaining) - 1)
        next_uid = remaining[next_index]
        self._stage_takeoff_restore(page_uids=[next_uid], active_page_uid=next_uid)
        return True

    @staticmethod
    def _page_delete_display_name(page) -> str:
        if page.name:
            return page.name
        if page.image_path:
            return page.image_path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
        return PAGE_LABEL_PAGE.format(uid=page.uid)

    def select_overlay_image(self) -> None:
        page_uid = self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not page_uid or not bid_ref:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            return
        path = select_overlay_image_path(
            self.main_window, page.overlay_image_path or ""
        )
        if not path:
            return
        if self._is_cleaning_up or not isValid(self.main_window):
            return
        if not self._page_edit_allowed_or_lock_told(bid_ref):
            return
        if (
            self.ui_state_manager.get_selected_bid_ref() != bid_ref
            or self.ui_state_manager.active_page_uid != page_uid
            or self.project_data.get_page(page_uid) is not page
        ):
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_OVERLAY_SELECTION_CANCELLED,
                UI_EVENT_COORDINATOR_MESSAGE_THE_SELECTED_PAGE_CHANGED_WHILE_THE,
            )
            return
        self._save_page_overlay_image(bid_ref.file_path, page_uid, path)

    def remove_overlay_image(self) -> None:
        page_uid = self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not page_uid or not bid_ref:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        page = self.project_data.get_page(page_uid)
        if not page or not page.overlay_image_path:
            return
        self._save_page_overlay_image(bid_ref.file_path, page_uid, "")

    def show_overlay_image(self, checked: bool) -> None:
        self._set_overlay_visibility("overlay", checked)

    def show_original_image(self, checked: bool) -> None:
        self._set_overlay_visibility("original", checked)

    def _set_overlay_visibility(self, target: str, checked: bool) -> None:
        page_uid = self.ui_state_manager.active_page_uid
        if not page_uid:
            self._update_export_menu_state()
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            self._update_export_menu_state()
            return
        has_original = bool(page.image_path)
        has_overlay = bool(page.overlay_image_path)
        source_unavailable = (target == "original" and not has_original) or (
            target == "overlay" and not has_overlay
        )
        hides_only_source = (
            target == "original" and not checked and not has_overlay
        ) or (target == "overlay" and not checked and not has_original)
        if source_unavailable or hides_only_source:
            self._update_export_menu_state()
            return
        show_mode = resolve_overlay_visibility_mode(
            page.image_show_mode, target, checked
        )
        if show_mode == page.image_show_mode:
            return
        self._on_overlay_display_mode_requested(show_mode)

    def _save_page_overlay_image(
        self, file_path: str, page_uid: str, overlay_image_path: str
    ) -> None:
        self._save_current_page_view_state(selected_page_override=page_uid)
        if not self._flush_or_tell_lost_change(file_path):
            return
        title = (
            UI_EVENT_COORDINATOR_TITLE_REPLACE_OVERLAY_IMAGE
            if overlay_image_path
            else UI_EVENT_COORDINATOR_TITLE_REMOVE_OVERLAY_IMAGE
        )
        queued = self._project_write_service.queue_page_setting_if_sql(
            file_path,
            page_uid,
            "overlay_image",
            [overlay_image_path],
            callback=lambda result: self._on_queued_page_change_complete(result, title),
        )
        if queued is None:
            result = self.save_or_reload(
                file_path,
                lambda: self._project_write_service.save_page_overlay_image(
                    file_path, page_uid, overlay_image_path
                ),
            )
            if result is not None:
                self._tell_if_page_change_failed(result, page_uid)
        elif not queued:
            self._tell_if_not_queued_by_bid_lock(file_path)

    def _on_queued_page_change_complete(
        self, result: QueuedMutationResult, title: str
    ) -> None:
        if result.outcome_status == MutationOutcomeStatus.COMMITTED or (
            result.conflict is not None
            and result.conflict.kind != SynchronizationConflictKind.LEASE
        ):
            return
        self.present_queued_mutation_error(result.database_id, title, result)

    def _on_page_area_changed(
        self, file_path: str, page_uid: str, area_uid: str
    ) -> None:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if bid_ref is None or bid_ref.file_path != file_path:
            return
        page_owner = self.project_data.get_page(page_uid)
        if page_owner is None:
            return
        page_area_selections = self.project_data.get_page_area_selections()
        previous_area_uid = page_area_selections.get(page_uid)
        scheduled = self._deferred_persistence.schedule_page_area_selection(
            file_path,
            page_uid,
            area_uid or "",
            bid_uid=bid_ref.bid_uid,
            restore_authoritative=lambda: self._project_page_area_if_current(
                bid_ref,
                page_uid,
                previous_area_uid or "",
                page_owner,
            ),
            project_value=lambda: self._project_page_area_if_current(
                bid_ref,
                page_uid,
                area_uid,
                page_owner,
            ),
        )
        if scheduled:
            self._project_page_area_if_current(bid_ref, page_uid, area_uid, page_owner)

    def _project_page_area_if_current(
        self,
        bid_ref: BidRef,
        page_uid: str,
        area_uid: str,
        page_owner: Page | None = None,
    ) -> None:
        if not self._page_setting_owner_is_current(bid_ref, page_uid, page_owner):
            return
        page_area_selections = self.project_data.get_page_area_selections()
        page_area_selections[page_uid] = area_uid or None
        if self.ui_state_manager.active_page_uid == page_uid:
            self.ui_state_manager.selected_area_uid = area_uid or ""
            self._update_settings_bar(page_uid)
            if not self._viewer.update_page_area_selection(page_uid):
                self._viewer.update_plan_view(page_uid)
            self.main_window.refresh_detached_plan_area_selection(page_uid)
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )
            self._apply_pending_hotlink_named_view_focus(require_stable=True)
            return
        self.main_window.refresh_detached_plan_area_selection(page_uid)
        self._request_or_defer_mesh_refresh(self.project_data.get_selected_page_uids())

    def _on_overlay_display_mode_requested(self, show_mode: int) -> None:
        if show_mode not in (SHOW_ORIGINAL, SHOW_OVERLAY, SHOW_BOTH):
            return
        page_uid = self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not page_uid or not bid_ref:
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return
        page = self.project_data.get_page(page_uid)
        if page is None:
            return
        previous_show_mode = page.image_show_mode
        self._save_current_page_view_state(selected_page_override=page_uid)
        scheduled = self._deferred_persistence.schedule_page_show_mode(
            bid_ref.file_path,
            page_uid,
            show_mode,
            bid_uid=bid_ref.bid_uid,
            restore_authoritative=lambda: self._project_page_show_mode_if_current(
                bid_ref,
                page_uid,
                previous_show_mode,
                page,
            ),
            project_value=lambda: self._project_page_show_mode_if_current(
                bid_ref,
                page_uid,
                show_mode,
                page,
            ),
        )
        if scheduled:
            self._project_page_show_mode_if_current(bid_ref, page_uid, show_mode, page)

    def _project_page_show_mode_if_current(
        self,
        bid_ref: BidRef,
        page_uid: str,
        show_mode: int,
        page_owner: Page | None = None,
    ) -> None:
        if not self._page_setting_owner_is_current(bid_ref, page_uid, page_owner):
            return
        page = self.project_data.get_page(page_uid)
        if page is None:
            return
        page.image_show_mode = show_mode
        if self.ui_state_manager.active_page_uid == page_uid:
            self._sync_overlay_display_mode(page_uid)
            self._update_native_page_textures()
            if self.plan_view and self.ui_access_manager.is_allowed(Feature.VIEW_2D):
                self._update_plan_view(page_uid)
            self.main_window.refresh_detached_plan_views()
            self._update_export_menu_state()
            return
        self._update_native_page_textures()
        self.main_window.refresh_detached_plan_views()

    def _page_setting_owner_is_current(
        self,
        bid_ref: BidRef,
        page_uid: str,
        page_owner: Page | None = None,
    ) -> bool:
        if (
            self._is_cleaning_up
            or self.ui_state_manager is None
            or self.project_data is None
        ):
            return False
        current_page = self.project_data.get_page(page_uid)
        return bool(
            self.ui_state_manager.get_selected_bid_ref() == bid_ref
            and current_page is not None
            and (page_owner is None or current_page is page_owner)
        )

    def toggle_page_invert(self, invert: bool) -> None:
        self._toggle_page_image_flag(
            "invert",
            self._set_page_invert,
            bool(invert),
        )

    def toggle_page_bitonal(self, bitonal: bool) -> None:
        self._toggle_page_image_flag(
            "bitonal",
            self._set_page_bitonal,
            bool(bitonal),
        )

    @staticmethod
    def _set_page_invert(page, value: bool) -> None:
        page.invert = value

    @staticmethod
    def _set_page_bitonal(page, value: bool) -> None:
        page.bitonal = value

    def _toggle_page_image_flag(self, flag_name: str, write_fn, value: bool) -> None:
        page_uid = self.ui_state_manager.active_page_uid
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not page_uid or not bid_ref:
            self._update_export_menu_state()
            return
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            self._update_export_menu_state()
            return
        page = self.project_data.get_page(page_uid)
        if not page:
            self._update_export_menu_state()
            return
        self._save_current_page_view_state(selected_page_override=page_uid)
        if flag_name == "invert":
            previous_value = bool(page.invert)
        elif flag_name == "bitonal":
            previous_value = bool(page.bitonal)
        else:
            raise unsupported_deferred_page_image_flag()
        callbacks = {
            "restore_authoritative": lambda: self._project_page_image_flag_if_current(
                bid_ref,
                page_uid,
                flag_name,
                write_fn,
                previous_value,
                page,
            ),
            "project_value": lambda: self._project_page_image_flag_if_current(
                bid_ref,
                page_uid,
                flag_name,
                write_fn,
                value,
                page,
            ),
        }
        scheduled = False
        if flag_name == "invert":
            scheduled = self._deferred_persistence.schedule_page_invert(
                bid_ref.file_path,
                page_uid,
                value,
                bid_uid=bid_ref.bid_uid,
                **callbacks,
            )
        elif flag_name == "bitonal":
            scheduled = self._deferred_persistence.schedule_page_bitonal(
                bid_ref.file_path,
                page_uid,
                value,
                bid_uid=bid_ref.bid_uid,
                **callbacks,
            )
        if scheduled:
            self._project_page_image_flag_if_current(
                bid_ref,
                page_uid,
                flag_name,
                write_fn,
                value,
                page,
            )

    def _project_page_image_flag_if_current(
        self,
        bid_ref: BidRef,
        page_uid: str,
        flag_name: str,
        write_fn,
        value: bool,
        page_owner: Page | None = None,
    ) -> None:
        if not self._page_setting_owner_is_current(bid_ref, page_uid, page_owner):
            return
        page = self.project_data.get_page(page_uid)
        if page is None:
            return
        write_fn(page, value)
        if self.ui_state_manager.active_page_uid == page_uid:
            self._update_native_page_textures()
            if self.plan_view and self.ui_access_manager.is_allowed(Feature.VIEW_2D):
                self._update_plan_view(page_uid)
            self.main_window.refresh_detached_plan_views()
            self._update_export_menu_state()
            return
        self._update_native_page_textures()
        self.main_window.refresh_detached_plan_views()

    def _on_layer_visibility_toggled(self, layer_uid: str, show: bool) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        result = self.update_layer_visibility_deferred(layer_uid, show)
        if isinstance(result, WriteReloadResult) and result.user_message:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_LAYER_VISIBILITY,
                result.user_message,
            )

    def _layer_has_condition_rows(self, layer_uid: str) -> bool:
        layer_key = str(layer_uid)
        return any(
            str(condition.layer_uid or "") == layer_key
            for condition in self.project_data.get_bid_conditions().values()
        )

    def update_layer_visibility_deferred(self, layer_uid: str, show: bool) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return False
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return False
        bid_owner = self.project_data.get_bid(bid_ref)
        if bid_owner is None:
            return False
        layer = next(
            (
                layer
                for layer in self.project_data.get_bid_layer_snapshot()
                if str(layer.uid) == str(layer_uid)
            ),
            None,
        )
        if layer is None:
            return False
        previous_show = bool(layer.show)
        if is_shared_template_layer(layer, bid_ref.bid_uid):
            sidebar = self._sidebar.bid_layers_sidebar
            if sidebar:
                sidebar.set_layer_visible(layer_uid, previous_show)
            return WriteReloadResult(
                None,
                write_success=False,
                reload_success=False,
                user_message=UI_EVENT_COORDINATOR_MESSAGE_THIS_LAYER_IS_A_LOCKED_TEMPLATE,
            )
        scheduled = self._deferred_persistence.schedule_layer_show(
            bid_ref.file_path,
            layer_uid,
            show,
            bid_uid=bid_ref.bid_uid,
            restore_authoritative=lambda: self._project_layer_visibility_if_current(
                bid_ref,
                bid_owner,
                layer_uid,
                previous_show,
            ),
            project_value=lambda: self._project_layer_visibility_if_current(
                bid_ref,
                bid_owner,
                layer_uid,
                show,
            ),
        )
        if not scheduled:
            sidebar = self._sidebar.bid_layers_sidebar
            if sidebar:
                sidebar.set_layer_visible(layer_uid, previous_show)
            return False
        return self._project_layer_visibility_if_current(
            bid_ref, bid_owner, layer_uid, show
        )

    def _project_layer_visibility_if_current(
        self,
        bid_ref: BidRef,
        bid_owner: Bid | None,
        layer_uid: str,
        show: bool,
    ) -> bool:
        if (
            self._is_cleaning_up
            or bid_owner is None
            or self.ui_state_manager.get_selected_bid_ref() != bid_ref
            or self.project_data.get_bid(bid_ref) is not bid_owner
        ):
            return False
        layer = next(
            (
                layer
                for layer in self.project_data.get_bid_layer_snapshot()
                if str(layer.uid) == str(layer_uid)
            ),
            None,
        )
        if layer is None:
            return False
        sidebar = self._sidebar.bid_layers_sidebar
        if isinstance(sidebar, QtCore.QObject) and not isValid(sidebar):
            sidebar = None
        sidebar_visibility = None
        if sidebar:
            sidebar_visibility = sidebar.get_layer_visibility(layer_uid)
        if bool(layer.show) == bool(show) and (
            sidebar is None or sidebar_visibility == bool(show)
        ):
            return True
        image_layer = self.project_data.is_image_layer_uid(layer_uid)
        shown_uids = self.project_data.get_layer_uids_shown_as(layer_uid)
        condition_layer = any(map(self._layer_has_condition_rows, shown_uids))
        if not show and not image_layer:
            for shown_uid in shown_uids:
                self._suspend_active_layer_tool(shown_uid)
        changed_page_uids = self.project_data.update_layer_visibility(layer_uid, show)
        if image_layer:
            self._update_native_page_textures()
        self.event_bus.publish(
            AppEvents.LAYER_VISIBILITY_CHANGED,
            file_path=bid_ref.file_path,
            bid_uid=bid_ref.bid_uid,
            layer_uid=layer_uid,
            show=show,
            image_layer=image_layer,
            all_layers=False,
        )
        if sidebar:
            sidebar.set_layer_visible(layer_uid, show)
        if condition_layer:
            for shown_uid in shown_uids:
                self._refresh_conditions_sidebar_layer_visibility_from_memory(shown_uid)
        self._apply_layer_visibility_to_current_plan_view(
            layer_uid,
            show,
            changed_page_uids=changed_page_uids,
        )
        if condition_layer:
            self._request_or_defer_mesh_refresh(
                self.project_data.get_selected_page_uids()
            )
        self._update_export_menu_state()
        if show and not image_layer:
            for shown_uid in shown_uids:
                self._restore_suspended_layer_tool(shown_uid)
        return True

    def _apply_layer_visibility_to_current_plan_view(
        self,
        layer_uid: str,
        show: bool,
        *,
        changed_page_uids: list[str] | None = None,
        all_layers: bool = False,
    ) -> None:
        active_page_uid = self.ui_state_manager.active_page_uid
        if not active_page_uid or not self.plan_view:
            return
        if self.plan_view.current_page_uid != active_page_uid:
            self._update_plan_view(active_page_uid)
            return
        changed_page_uid_set = {str(uid) for uid in (changed_page_uids or [])}
        page_layer_changed = active_page_uid in changed_page_uid_set
        if page_layer_changed:
            page = self.project_data.get_page(active_page_uid)
            if page and self.plan_view.apply_page_image_layer_visibility(page):
                if not all_layers:
                    return
            else:
                self._update_plan_view(active_page_uid)
                return
        conditions = self.project_data.get_bid_conditions()
        if all_layers and self.plan_view.apply_all_layer_visibility(
            show,
            conditions,
            annotations_without_a_layer=self.project_data.is_annotation_layer_visible(),
        ):
            return
        if not all_layers and all(
            self.plan_view.apply_layer_visibility(shown_uid, show, conditions)
            for shown_uid in self.project_data.get_layer_uids_shown_as(layer_uid)
        ):
            return
        self._update_plan_view(active_page_uid)

    def _on_layer_added(self, name: str, after_sequence: int) -> None:
        if not self._page_edit_allowed_or_lock_told():
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        sidebar = self._sidebar.bid_layers_sidebar
        if not sidebar:
            return
        if not self._flush_or_tell_lost_change(bid_ref.file_path):
            return
        if self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        ):
            bid_owner = self.project_data.get_bid(bid_ref)
            if bid_owner is None:
                return
            try:
                self._project_write_service.queue_layer_insert(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    name,
                    after_sequence,
                    lambda result: self._on_queued_layer_insert_complete(
                        sidebar,
                        bid_ref,
                        bid_owner,
                        result,
                        name,
                        after_sequence,
                    ),
                )
            except ActiveBidLockedError:
                self._refuse_locked_layer_write(
                    UI_EVENT_COORDINATOR_TITLE_LAYER_CREATION
                )
            return
        try:
            result = self.save_or_reload(
                bid_ref.file_path,
                lambda: self._project_write_service.insert_layer_result(
                    bid_ref.file_path, bid_ref.bid_uid, name, after_sequence
                ),
            )
            if result is None or not result.write_success or not result.value:
                self._sidebar.load_bid_layers_sidebar()
                if result is not None:
                    self._tell_refused_access_save(
                        bid_ref, ("layers_collection", bid_ref.bid_uid)
                    )
                return
            if result.refresh_failed:
                self.show_saved_layer(bid_ref, str(result.value), name, after_sequence)
                show_warning(
                    self.main_window,
                    UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_CREATED_BUT_THE,
                )
            sidebar.set_pending_selection(str(result.value))
        except Exception:
            logger.warning("Failed to insert layer", exc_info=True)
            self._sidebar.load_bid_layers_sidebar()
            self._tell_refused_access_save(
                bid_ref, ("layers_collection", bid_ref.bid_uid)
            )

    def show_saved_layer(
        self, bid_ref: BidRef, layer_uid: str, name: str, after_sequence: int
    ) -> None:
        if self.ui_state_manager.get_selected_bid_ref() != bid_ref:
            return
        self.project_data.add_saved_layer(bid_ref, layer_uid, name, after_sequence)
        self._sidebar.load_bid_layers_sidebar_from_memory()

    def _on_queued_layer_insert_complete(
        self,
        sidebar,
        bid_ref: BidRef,
        bid_owner,
        result: QueuedMutationResult,
        name: str,
        after_sequence: int,
    ) -> None:
        current_owner = self.project_data.get_bid(bid_ref)
        owns_current_sidebar = bool(
            self.ui_state_manager.get_selected_bid_ref() == bid_ref
            and current_owner is bid_owner
            and self._sidebar.bid_layers_sidebar is sidebar
        )
        if (
            result.outcome_status == MutationOutcomeStatus.COMMITTED
            and result.created_resource_ids
        ):
            if owns_current_sidebar:
                sidebar.set_pending_selection(result.created_resource_ids[0])
            return
        told = self._tell_if_refused_by_bid_lock(result)
        if not told:
            logger.warning("Queued SQL layer insertion failed: %s", result.message)
        if not self._is_cleaning_up and owns_current_sidebar:
            if (
                result.outcome_status
                == MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED
                and result.created_resource_ids
            ):
                layer_uid = result.created_resource_ids[0]
                self.show_saved_layer(bid_ref, layer_uid, name, after_sequence)
                sidebar.set_pending_selection(layer_uid)
            else:
                self._sidebar.load_bid_layers_sidebar_from_memory()
            if not told:
                self.present_queued_mutation_error(
                    result.database_id,
                    UI_EVENT_COORDINATOR_TITLE_LAYER_CREATION,
                    result,
                )

    def _on_layer_deleted(self, layer_uid: str) -> None:
        if not self._page_edit_allowed_or_lock_told():
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        write_svc = self._project_write_service
        if not self._flush_or_tell_lost_change(bid_ref.file_path):
            return
        if write_svc.uses_sql_collaboration_mutations(bid_ref.file_path):
            try:
                write_svc.queue_layer_delete(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    layer_uid,
                    self._on_queued_layer_delete_complete,
                )
            except ActiveBidLockedError:
                self._refuse_locked_layer_write(LAYERS_DIALOG_TITLE_DELETE_LAYER)
            return
        result = WriteReloadResult(None, write_success=False, reload_success=False)
        message = UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_LAYER.format(
            db_locked_hint=DB_LOCKED_HINT
        )
        try:
            result = self.save_or_reload(
                bid_ref.file_path,
                lambda: write_svc.delete_layer_result(bid_ref.file_path, layer_uid),
            )
            if result is None:
                self._sidebar.load_bid_layers_sidebar()
                return
        except Exception as exc:
            logger.warning("Failed to delete layer", exc_info=True)
            message = user_error_message(exc, message)
        if result.refresh_failed:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_DELETED_BUT_THE,
            )
            return
        if not result.write_success:
            self._sidebar.load_bid_layers_sidebar()
            show_error(
                self.main_window, UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER, message
            )

    def _on_layers_deleted(self, layer_uids: list) -> None:
        if not self._page_edit_allowed_or_lock_told():
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        write_svc = self._project_write_service
        if not self._flush_or_tell_lost_change(bid_ref.file_path):
            return
        sidebar = self._sidebar.bid_layers_sidebar
        next_uid = sidebar.uid_after_removal(layer_uids) if sidebar else None
        if write_svc.uses_sql_collaboration_mutations(bid_ref.file_path):
            try:
                write_svc.queue_layers_delete(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    list(layer_uids),
                    lambda result: self._on_queued_layers_delete_complete(
                        result, next_uid
                    ),
                )
            except ActiveBidLockedError:
                self._refuse_locked_layer_write(UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER)
            return
        failure = None
        try:
            result = self.save_or_reload(
                bid_ref.file_path,
                lambda: write_svc.delete_layers(bid_ref.file_path, list(layer_uids)),
            )
            if result is None:
                self._sidebar.load_bid_layers_sidebar()
                return
        except Exception as exc:
            failure = exc
            result = None
        if result is not None and result.any_success:
            if not result.reload_success:
                show_warning(
                    self.main_window,
                    UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYERS_WERE_DELETED_BUT_THE,
                )
                return
            self._select_layer_after_delete(next_uid)
            return
        self._sidebar.load_bid_layers_sidebar()
        message = UI_EVENT_COORDINATOR_MESSAGE_FAILED_TO_DELETE_LAYERS.format(
            layer_count=len(layer_uids), db_locked_hint=DB_LOCKED_HINT
        )
        show_error(
            self.main_window,
            UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER,
            message if failure is None else user_error_message(failure, message),
            failure,
        )

    def _on_queued_layers_delete_complete(
        self, result: QueuedMutationResult, next_uid: str | None
    ) -> None:
        if result.outcome_status == MutationOutcomeStatus.COMMITTED:
            self._select_layer_after_delete(next_uid)
            return
        self._finish_queued_layer_write(result, UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER)

    def _select_layer_after_delete(self, next_uid: str | None) -> None:
        sidebar = self._sidebar.bid_layers_sidebar
        if sidebar is not None and next_uid:
            sidebar.set_pending_selection(next_uid)

    def _on_layers_show_all(self, show: bool) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        result = self.update_all_layers_visibility_deferred(show)
        if isinstance(result, WriteReloadResult) and result.user_message:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_LAYER_VISIBILITY,
                result.user_message,
            )

    def update_all_layers_visibility_deferred(self, show: bool) -> bool:
        if not self.ui_access_manager.is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return False
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return False
        bid_owner = self.project_data.get_bid(bid_ref)
        if bid_owner is None:
            return False
        uses_sql_queue = self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )
        sidebar = self._sidebar.bid_layers_sidebar
        if sidebar and sidebar.is_unread and not uses_sql_queue:
            self._read_layers_panel_again()
        if sidebar:
            layers = None if sidebar.is_unread else sidebar.get_layers()
        elif uses_sql_queue:
            layers = (
                None
                if self.project_data.are_bid_layers_unread()
                else self.project_data.get_bid_layer_snapshot()
            )
        else:
            layers = self._project_read_service.read_bid_layers(
                bid_ref.file_path, bid_ref.bid_uid
            )
        if layers is None:
            return WriteReloadResult(
                None,
                write_success=False,
                reload_success=False,
                user_message=LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
            )
        previous_visibility = {
            str(layer.uid): bool(layer.show)
            for layer in layers
            if not is_shared_template_layer(layer, bid_ref.bid_uid)
        }
        if not previous_visibility:
            return WriteReloadResult(
                None,
                write_success=False,
                reload_success=False,
                user_message=UI_EVENT_COORDINATOR_MESSAGE_THIS_BID_HAS_NO_LAYERS_OF_ITS,
            )
        changed_layer_uids = [
            layer_uid
            for layer_uid, visible in previous_visibility.items()
            if visible != bool(show)
        ]
        if not changed_layer_uids:
            if not self._deferred_persistence.has_all_layers_show_revision(
                bid_ref.file_path,
                bid_ref.bid_uid,
                list(previous_visibility),
            ):
                return True
            changed_layer_uids = list(previous_visibility)
        scheduled = self._deferred_persistence.schedule_all_layers_show(
            bid_ref.file_path,
            bid_ref.bid_uid,
            show,
            changed_layer_uids,
            restore_authoritative=lambda: self._project_layer_visibility_map_if_current(
                bid_ref,
                bid_owner,
                {
                    layer_uid: previous_visibility[layer_uid]
                    for layer_uid in changed_layer_uids
                },
            ),
            project_value=lambda uids=changed_layer_uids: (
                self._project_layer_visibility_map_if_current(
                    bid_ref,
                    bid_owner,
                    dict.fromkeys(uids, show),
                )
            ),
        )
        if not scheduled:
            return False
        if self._sidebar.bid_layers_sidebar:
            self._sidebar.bid_layers_sidebar.set_layer_visibilities(
                dict.fromkeys(previous_visibility, show)
            )
        if not show:
            self._suspend_active_layer_tool()
        self.project_data.set_bid_layer_visibility(layers)
        changed_page_uids = self.project_data.update_all_layer_visibility(show)
        self._update_native_page_textures()
        self.event_bus.publish(
            AppEvents.LAYER_VISIBILITY_CHANGED,
            file_path=bid_ref.file_path,
            bid_uid=bid_ref.bid_uid,
            show=show,
            all_layers=True,
        )
        self._refresh_conditions_sidebar_layer_visibility_from_memory(
            update_summary=False
        )
        self._apply_layer_visibility_to_current_plan_view(
            "",
            show,
            changed_page_uids=changed_page_uids,
            all_layers=True,
        )
        self._request_or_defer_mesh_refresh(self.project_data.get_selected_page_uids())
        self._load_condition_summary()
        self._update_export_menu_state()
        if show:
            self._restore_suspended_layer_tool()
        return True

    def _project_layer_visibility_map_if_current(
        self,
        bid_ref: BidRef,
        bid_owner: Bid | None,
        visibility_by_uid: dict[str, bool],
    ) -> bool:
        if (
            self._is_cleaning_up
            or bid_owner is None
            or self.ui_state_manager.get_selected_bid_ref() != bid_ref
            or self.project_data.get_bid(bid_ref) is not bid_owner
        ):
            return False
        requested = {
            str(layer_uid): bool(show) for layer_uid, show in visibility_by_uid.items()
        }
        layers = self.project_data.get_bid_layer_snapshot()
        current = {str(layer.uid): bool(layer.show) for layer in layers}
        if not requested or not set(requested).issubset(current):
            return False
        sidebar = self._sidebar.bid_layers_sidebar
        if isinstance(sidebar, QtCore.QObject) and not isValid(sidebar):
            sidebar = None
        sidebar_current = (
            {str(layer.uid): bool(layer.show) for layer in sidebar.get_layers()}
            if sidebar
            else current
        )
        if all(
            current[layer_uid] == show and sidebar_current.get(layer_uid) == show
            for layer_uid, show in requested.items()
        ):
            return True
        if any(not show for show in requested.values()):
            self._suspend_active_layer_tool()
        for layer_uid, show in requested.items():
            self.project_data.update_layer_visibility(layer_uid, show)
        self.project_data.set_bid_layer_visibility(
            self.project_data.get_bid_layer_snapshot()
        )
        self._update_native_page_textures()
        self.event_bus.publish(
            AppEvents.LAYER_VISIBILITY_CHANGED,
            file_path=bid_ref.file_path,
            bid_uid=bid_ref.bid_uid,
            show=all(requested.values()),
            all_layers=True,
        )
        if sidebar:
            sidebar.set_layer_visibilities(requested)
        self._refresh_conditions_sidebar_layer_visibility_from_memory(
            update_summary=False
        )
        if self.ui_state_manager.active_page_uid:
            self._update_plan_view(self.ui_state_manager.active_page_uid)
        self._request_or_defer_mesh_refresh(self.project_data.get_selected_page_uids())
        self._load_condition_summary()
        self._update_export_menu_state()
        if any(requested.values()):
            self._restore_suspended_layer_tool()
        return True

    def _refresh_conditions_sidebar_layer_visibility_from_memory(
        self,
        layer_uid: str | None = None,
        *,
        update_summary: bool = True,
    ) -> None:
        conditions = self.project_data.get_bid_conditions()
        grayscale = self.ui_state_manager.state.grayscale_enabled
        if self.conditions_sidebar:
            self.conditions_sidebar.apply_layer_visibility_state(
                conditions,
                grayscale,
                layer_uid,
            )
        if not update_summary:
            return
        if self.condition_summary_tab:
            self.condition_summary_tab.apply_layer_visibility_state(
                conditions,
                grayscale,
                layer_uid,
            )

    def _on_layer_moved(self, layer_uid: str, direction: int) -> None:
        if not self._page_edit_allowed_or_lock_told():
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        sidebar = self._sidebar.bid_layers_sidebar
        if not sidebar:
            return
        neighbor_uid = sidebar.get_neighbor_uid(direction)
        if not neighbor_uid:
            return
        if not self._flush_or_tell_lost_change(bid_ref.file_path):
            return
        if self._project_write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        ):
            try:
                self._project_write_service.queue_layer_reorder(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    layer_uid,
                    neighbor_uid,
                    self._on_queued_layer_write_complete,
                )
            except ActiveBidLockedError:
                self._refuse_locked_layer_write(
                    LAYERS_DIALOG_TITLE_MOVE_LAYER, reload_sidebar=False
                )
            return
        try:
            result = self.save_or_reload(
                bid_ref.file_path,
                lambda: self._project_write_service.swap_layer_sequence_result(
                    bid_ref.file_path, layer_uid, neighbor_uid
                ),
            )
            if result is None:
                self._sidebar.load_bid_layers_sidebar()
                return
        except Exception as exc:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_MOVE_LAYER,
                UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_COULD_NOT_BE_MOVED,
                exc,
                context="Failed to move layer",
            )
            return
        if result.refresh_failed:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_MOVED_BUT_THE,
            )
        elif not result.write_success:
            self._tell_refused_access_save(bid_ref, ("layer", layer_uid))

    def _on_layer_renamed(
        self, layer_uid: str, new_name: str, shown: str | None = None
    ) -> None:
        if not self._page_edit_allowed_or_lock_told():
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        write_svc = self._project_write_service
        uses_sql_queue = write_svc.uses_sql_collaboration_mutations(bid_ref.file_path)
        success = False
        if not self._flush_or_tell_lost_change(bid_ref.file_path):
            if uses_sql_queue:
                self._sidebar.load_bid_layers_sidebar_from_memory()
            else:
                self._sidebar.load_bid_layers_sidebar()
            return
        if uses_sql_queue:
            try:
                write_svc.queue_layer_rename(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    layer_uid,
                    new_name,
                    self._on_queued_layer_write_complete,
                )
            except ActiveBidLockedError:
                self._refuse_locked_layer_write(LAYERS_DIALOG_TITLE_RENAME_LAYER)
            return
        try:
            result = self.save_or_reload(
                bid_ref.file_path,
                lambda: write_svc.update_layer_name_result(
                    bid_ref.file_path, layer_uid, new_name, shown
                ),
            )
            if result is None:
                self._sidebar.load_bid_layers_sidebar()
                return
            success = bool(result)
            if result.refresh_failed:
                self._sidebar.bid_layers_sidebar.set_layer_name(layer_uid, new_name)
                show_warning(
                    self.main_window,
                    UI_EVENT_COORDINATOR_TITLE_REFRESH_ERROR,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_WAS_RENAMED_BUT_THE,
                )
                return
            if not success:
                self._tell_refused_access_save(bid_ref, ("layer", layer_uid))
        except NameChangedError as error:
            write_svc.reload_and_notify(bid_ref.file_path)
            tell_changed_name(
                self.main_window, UI_EVENT_COORDINATOR_TITLE_RENAME_LAYER, error
            )
        except Exception as exc:
            show_warning(
                self.main_window,
                UI_EVENT_COORDINATOR_TITLE_RENAME_LAYER,
                UI_EVENT_COORDINATOR_MESSAGE_THE_LAYER_COULD_NOT_BE_RENAMED,
                exc,
                context="Failed to rename layer",
            )
        if not success:
            self._sidebar.load_bid_layers_sidebar()

    def _refuse_locked_layer_write(
        self, title: str, *, reload_sidebar: bool = True
    ) -> None:
        logger.warning("%s blocked: the active bid is locked", title)
        if self._is_cleaning_up:
            return
        self.tell_bid_locked_before_the_save()
        if reload_sidebar:
            self._sidebar.load_bid_layers_sidebar_from_memory()

    def _on_queued_layer_write_complete(self, result: QueuedMutationResult) -> None:
        self._finish_queued_layer_write(result, UI_EVENT_COORDINATOR_TITLE_LAYER_UPDATE)

    def _on_queued_layer_delete_complete(self, result: QueuedMutationResult) -> None:
        self._finish_queued_layer_write(result, UI_EVENT_COORDINATOR_TITLE_DELETE_LAYER)

    def _finish_queued_layer_write(
        self, result: QueuedMutationResult, title: str
    ) -> None:
        if result.outcome_status == MutationOutcomeStatus.COMMITTED:
            return
        told = self._tell_if_refused_by_bid_lock(result)
        if not told:
            logger.warning("Queued SQL %s failed: %s", title.lower(), result.message)
        if not self._is_cleaning_up:
            self._sidebar.load_bid_layers_sidebar_from_memory()
            if not told:
                self.present_queued_mutation_error(result.database_id, title, result)
