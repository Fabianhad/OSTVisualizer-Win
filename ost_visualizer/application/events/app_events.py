from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..dtos.collaboration_dtos import EditLeaseLoss, QueuedMutationResult
from ..dtos.mesh_geometry_dto import MeshGeometry, MeshSceneIdentity
from ..dtos.remote_projection_dtos import RemoteProjectionBarrier


@dataclass
class FileOpenedEvent:
    file_path: str = ""


@dataclass
class DatabaseRefreshedEvent:
    file_path: str = ""
    external_change: bool = False
    image_sources_unchanged: bool = False
    mesh_scene_unchanged: bool = False
    page_scale_uids: tuple[str, ...] = ()


@dataclass
class PageMetadataChangedEvent:
    database_id: str = ""
    bid_uid: str = ""
    page_uids: tuple[str, ...] = ()
    changed_fields: tuple[str, ...] = ()


@dataclass
class DatabaseCapabilitiesChangedEvent:
    file_path: str = ""


@dataclass
class ConditionsChangedEvent:
    database_id: str = ""
    bid_uid: str = ""
    condition_uids: list = field(default_factory=list)
    changed_fields: list = field(default_factory=list)
    change_operations: list = field(default_factory=list)
    defer_plan_projection: bool = False
    invalidates_undo: bool = False
    local_completion: bool = False


@dataclass
class BidAreasDeletedEvent:
    database_id: str = ""
    bid_uid: str = ""
    area_uids: tuple[str, ...] = ()


@dataclass
class RemoteAreasChangedEvent:
    database_id: str = ""
    bid_uid: str = ""
    area_uids: list = field(default_factory=list)
    defer_plan_projection: bool = False
    local_completion: bool = False
    takeoff_family_pending: bool = False
    summary_refresh_required: bool = True
    page_controls_projected: bool = False


@dataclass
class RemoteBidContentChangedEvent:
    database_id: str = ""
    bid_uid: str = ""
    families: list = field(default_factory=list)
    resource_uids_by_family: dict = field(default_factory=dict)
    affected_page_uids_by_family: dict = field(default_factory=dict)
    defer_plan_projection: bool = False
    local_completion: bool = False
    image_sources_unchanged: bool = False
    mesh_scene_unchanged: bool = False
    page_texture_only: bool = False
    condition_family_projected: bool = False
    area_family_projected: bool = False


@dataclass
class RemoteHierarchyChangedEvent:
    database_id: str = ""
    defer_plan_projection: bool = False
    condition_family_projected: bool = False
    local_completion: bool = False


@dataclass
class RemoteMasterDataChangedEvent:
    database_id: str = ""
    families: list[str] = field(default_factory=list)


@dataclass
class RemotePlanProjectionRequestedEvent:
    database_id: str
    bid_uid: str
    runtime_generation: int
    families: tuple[str, ...]
    condition_uids: tuple[str, ...]
    condition_changed_fields: tuple[str, ...] | None
    condition_change_operations: tuple[str, ...]
    areas_changed: bool
    resource_uids_by_family: dict[str, tuple[str, ...]]
    barrier: RemoteProjectionBarrier
    affected_page_uids_by_family: dict[str, tuple[str, ...]] = field(
        default_factory=dict
    )
    mesh_scene_unchanged: bool = False
    page_texture_only: bool = False


@dataclass
class CollaborationStateChangedEvent:
    database_id: str = ""
    state: str = ""
    message: str = ""


@dataclass
class CollaborationMutationStateChangedEvent:
    database_id: str = ""
    operation_id: str = ""
    mutation_type: str = ""
    state: str = ""
    message: str = ""
    pending_count: int = 0


@dataclass
class BidLockedRejectionEvent:
    database_id: str = ""
    operation_id: str = ""


@dataclass
class PresenceChangedEvent:
    database_id: str = ""
    bid_uid: str = ""
    users: list = field(default_factory=list)


@dataclass
class SynchronizationConflictEvent:
    database_id: str = ""
    resource_type: str = ""
    resource_id: str = ""
    bid_uid: str = ""
    message: str = ""
    blocks_database: bool = True
    draft_id: str = ""
    allowed_actions: list[str] = field(default_factory=list)
    dependency: str = ""


@dataclass
class FullReconciliationRequiredEvent:
    database_id: str = ""
    reason: str = ""


@dataclass
class KeptWritesExpiredEvent:
    database_id: str = ""


@dataclass
class SlowSaveStateChangedEvent:
    running: bool = False


@dataclass
class SlowSaveFailedEvent:
    result: QueuedMutationResult


@dataclass
class EditLeaseLostEvent:
    loss: EditLeaseLoss


@dataclass
class TakeoffsChangedEvent:
    page_uid: str = ""
    page_uids: list = field(default_factory=list)
    takeoff_uids: list = field(default_factory=list)
    condition_uids: list = field(default_factory=list)


@dataclass
class AnnotationLifetimesDeletedEvent:
    database_id: str
    bid_uid: str
    identities: tuple[tuple[str, str, str], ...]
    history_owner: str


@dataclass
class AnnotationsChangedEvent:
    page_uid: str = ""
    page_uids: list = field(default_factory=list)
    annotation_uids: list = field(default_factory=list)
    annotation_types: list = field(default_factory=list)


@dataclass
class PlanEditRefusalChangedEvent:
    message: str = ""


@dataclass
class LockRefusalNoticeEvent:
    message: str = ""
    unsaved_change: bool = False


@dataclass
class StatusNoticeEvent:
    message: str = ""
    unsaved_change: bool = False
    repeated: bool = False
    still_true: Callable[[], bool] | None = None


@dataclass
class PendingPlanMutationsChangedEvent:
    database_id: str
    bid_uid: str
    takeoff_uids: list = field(default_factory=list)
    pending: bool = True


@dataclass
class FileUnloadedEvent:
    file_path: str = ""
    active_context_removed: bool = True


@dataclass
class FileSelectedEvent:
    file_path: str | None = None
    project_uid: str | None = None
    is_database_root: bool = False


@dataclass
class AppConfigUpdatedEvent:
    setting: str
    value: Any


@dataclass
class NativeSceneUpdatedEvent:
    geometries: list[MeshGeometry]
    scene_identity: MeshSceneIdentity
    scene_failed: bool


@dataclass
class LayerVisibilityChangedEvent:
    file_path: str = ""
    bid_uid: str = ""
    layer_uid: str = ""
    show: bool = True
    image_layer: bool = False
    all_layers: bool = False


@dataclass
class LicenseStatusChangedEvent:
    has_license: bool


@dataclass
class LicenseExpiredEvent:
    message: str | None = None


@dataclass
class HotlinkClickedEvent:
    hotlink_uid: str
    bid_page_uid: str
    target_view_uid: str | None = None
    position_x: float = 0.0
    position_y: float = 0.0


@dataclass
class OstStatusChangedEvent:
    active: bool = False


class AppEvents:
    FILE_OPENED = FileOpenedEvent
    DATABASE_REFRESHED = DatabaseRefreshedEvent
    PAGE_METADATA_CHANGED = PageMetadataChangedEvent
    DATABASE_CAPABILITIES_CHANGED = DatabaseCapabilitiesChangedEvent
    CONDITIONS_CHANGED = ConditionsChangedEvent
    REMOTE_AREAS_CHANGED = RemoteAreasChangedEvent
    BID_AREAS_DELETED = BidAreasDeletedEvent
    REMOTE_BID_CONTENT_CHANGED = RemoteBidContentChangedEvent
    REMOTE_HIERARCHY_CHANGED = RemoteHierarchyChangedEvent
    REMOTE_MASTER_DATA_CHANGED = RemoteMasterDataChangedEvent
    REMOTE_PLAN_PROJECTION_REQUESTED = RemotePlanProjectionRequestedEvent
    COLLABORATION_STATE_CHANGED = CollaborationStateChangedEvent
    COLLABORATION_MUTATION_STATE_CHANGED = CollaborationMutationStateChangedEvent
    BID_LOCKED_REJECTION = BidLockedRejectionEvent
    PRESENCE_CHANGED = PresenceChangedEvent
    SYNCHRONIZATION_CONFLICT = SynchronizationConflictEvent
    FULL_RECONCILIATION_REQUIRED = FullReconciliationRequiredEvent
    KEPT_WRITES_EXPIRED = KeptWritesExpiredEvent
    SLOW_SAVE_STATE_CHANGED = SlowSaveStateChangedEvent
    SLOW_SAVE_FAILED = SlowSaveFailedEvent
    EDIT_LEASE_LOST = EditLeaseLostEvent
    TAKEOFFS_CHANGED = TakeoffsChangedEvent
    ANNOTATIONS_CHANGED = AnnotationsChangedEvent
    ANNOTATION_LIFETIMES_DELETED = AnnotationLifetimesDeletedEvent
    PENDING_PLAN_MUTATIONS_CHANGED = PendingPlanMutationsChangedEvent
    PLAN_EDIT_REFUSAL_CHANGED = PlanEditRefusalChangedEvent
    LOCK_REFUSAL_NOTICE = LockRefusalNoticeEvent
    STATUS_NOTICE = StatusNoticeEvent
    FILE_UNLOADED = FileUnloadedEvent
    FILE_SELECTED = FileSelectedEvent
    APP_CONFIG_UPDATED = AppConfigUpdatedEvent
    NATIVE_SCENE_UPDATED = NativeSceneUpdatedEvent
    LAYER_VISIBILITY_CHANGED = LayerVisibilityChangedEvent
    LICENSE_STATUS_CHANGED = LicenseStatusChangedEvent
    LICENSE_EXPIRED = LicenseExpiredEvent
    HOTLINK_CLICKED = HotlinkClickedEvent
    OST_STATUS_CHANGED = OstStatusChangedEvent
