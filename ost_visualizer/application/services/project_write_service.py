import json
import math
import threading
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING
from weakref import WeakSet

from ...domain.entities.annotation import (
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_NAMED_VIEW,
)
from ...domain.entities.area import is_unassigned_area_uid
from ...domain.entities.condition import Condition
from ...domain.entities.condition_folder import BidConditionFolder
from ...domain.entities.file_state import normalize_path
from ...domain.entities.identity_refs import BidRef
from ...domain.entities.overlay import overlay_units_per_sheet_inch
from ...domain.entities.page import NO_PAGE_UID, Page
from ...domain.services.elevation import parse_elevation
from ...domain.services.page_scale_transform import (
    PageScale,
    rescale_annotation_position_between_page_scales,
    rescale_position_between_page_scales,
)
from ...domain.services.takeoff_domain_service import (
    expand_takeoff_uids_with_descendants,
    takeoffs_can_reassign_to_condition,
)
from ...shared.texts import (
    PROJECT_WRITE_SERVICE_LOG_COULD_NOT_READ_THE_STORED_CONDITION,
    PROJECT_WRITE_SERVICE_LOG_LAYERS_WERE_LEFT_OUT_OF_A_VISIBILITY_CHANGE,
    PROJECT_WRITE_SERVICE_LOG_PAGE_WAS_RENAMED_IN_BUT_THE,
    PROJECT_WRITE_SERVICE_LOG_PAGES_WERE_LEFT_OUT_OF_A_PAGE_CHANGE,
    PROJECT_WRITE_SERVICE_MESSAGE_A_CONDITION_TYPE_IS_STILL_REFERENCED,
    PROJECT_WRITE_SERVICE_MESSAGE_A_PROPERTY_MUTATION_TAKEOFF_IS_NO,
    PROJECT_WRITE_SERVICE_MESSAGE_AN_AI_CONDITION_COULD_NOT_BE,
    PROJECT_WRITE_SERVICE_MESSAGE_DATABASE_RELOAD_FAILED_AFTER_SAVING_CONDITION,
    PROJECT_WRITE_SERVICE_MESSAGE_REASSIGNMENT_REQUIRES_EXACTLY_THE_ORIGINAL_CONDITION,
    PROJECT_WRITE_SERVICE_MESSAGE_RELOAD_THE_BID_BEFORE_DUPLICATING_AND_REASSIGNING,
    PROJECT_WRITE_SERVICE_MESSAGE_RELOAD_THE_BID_BEFORE_EDITING_TAKEOFF,
    PROJECT_WRITE_SERVICE_MESSAGE_SOME_LAYERS_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_SOME_PAGES_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_CONDITION_FOLDER_COULD_NOT_BE_CREATED,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_CONDITION_FOLDER_COULD_NOT_BE_REMOVED,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_CONDITIONS_COULD_NOT_BE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_TAKEOFF_INSERTION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_TAKEOFFS_COULD_NOT_BE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_ANNOTATION_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_ANNOTATION_POSITION_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_AREA_UPDATE_RETURNED_AN,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_AREA_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_CREATION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_DUPLICATION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_JOB_STATUS_UPDATE_WAS,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_MOVE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BULK_LAYER_VISIBILITY_UPDATE_WAS,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_DUPLICATE_RETURNED_AN_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_FOLDER_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_FOLDER_INSERTION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_FOLDER_RENAME_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_INSERTION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_REORDER_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_TYPE_UPDATE_RETURNED_AN,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_TYPE_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_UPDATE_COULD_NOT_BE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_COVER_SHEET_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_DELETION,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_PASTE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_CHANGE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PAGE_SETTING,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROJECT_UPDATE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROPERTY_UPDATE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DEFAULT_LAYER_CREATION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DEFAULT_LAYER_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DEFAULT_LAYER_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DELETION_COMMITTED_BUT_THE_LOCAL,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DUPLICATED_BID_ASSIGNMENT_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DUPLICATED_CONDITION_TARGET_UPDATE_WAS,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_GEOMETRY_UPDATE_COMMITTED_BUT_THE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_INSERTION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_RENAME_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_REORDER_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_WAS_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_MASTER_DATA_UPDATE_RETURNED_AN,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_MASTER_DATA_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PAGE_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PAGE_SETTING_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PAGE_WAS_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_COMMITTED_BUT_THE_LOCAL,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_CONTAINS_A_TAKEOFF_PARENT,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_DID_NOT_CREATE_EVERY,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_REQUIRES_ONE_UNIQUE_SOURCE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_ANNOTATION,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_AUTHORITATIVE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_NAMED,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_TAKEOFF,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PLAN_PROPERTY_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PREVIOUS_PAGE_SCALE_COULD_NOT,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PREVIOUS_TAKEOFF_POSITIONS_COULD_NOT,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_CREATION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_RENAME_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROPERTY_MUTATION_NO_LONGER_OWNS,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROPERTY_UPDATE_COMMITTED_BUT_THE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_SQL_MUTATION_RETURNED_AN_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_DELETION_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_INSERTION_RETURNED_AN_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_POSITION_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_ROTATION_UPDATE_WAS_INCOMPLETE,
    PROJECT_WRITE_SERVICE_MESSAGE_THESE_LAYERS_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_THESE_PAGES_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_NOT_SENT,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_QUEUED_SQL_MUTATION_WAS_CANCELLED,
    WRITER_MESSAGE_THIS_SQL_ITEM_CHANGED_IN_ANOTHER,
)
from ..dtos.active_bid_locked_error import (
    ActiveBidLockedError,
    locked_bid_refusal_result,
)
from ..dtos.ai_changeset_write_dtos import (
    AiChangesetCommit,
    AiChangesetUndoPlan,
    AiChangesetWritePlan,
    AiChangesetWriteResult,
    AiScaleUndoPlan,
)
from ..dtos.collaboration_dtos import (
    BID_LOCKED_MESSAGE,
    AuthoritativeMutationResult,
    ChangeOperation,
    CollaborationMutationType,
    ConcurrencyToken,
    DatabaseMutationRequest,
    DatabaseMutationResult,
    EditLeaseHandle,
    EditLeaseResult,
    ExpectedResourceVersion,
    MutationExecutionResult,
    MutationOutcomeStatus,
    MutationRejectionReason,
    PagePositionScale,
    PageSettingsPayload,
    PlanGeometryPayload,
    PlanItemsDeletePayload,
    PlanItemsPastePayload,
    PlanPropertyPayload,
    PlanTakeoffOwnership,
    ProjectImportPayload,
    ProjectWritePayload,
    QueuedMutationRequest,
    QueuedMutationResult,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationConflictKind,
    canonical_mutation_request_hash,
)
from ..dtos.collaboration_resource_catalog import (
    CollaborationResourceType,
    annotation_resource_id,
    parse_annotation_resource_id,
)
from ..dtos.condition_takeoff_reassignment import ConditionTakeoffReassignment
from ..dtos.create_condition_result import (
    CreateConditionResult,
    CreatedConditionProjection,
)
from ..dtos.create_condition_spec_dto import (
    CreateConditionSpec,
    InvalidConditionSpecError,
)
from ..dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ..dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ..dtos.left_out_notes_dto import LeftOutNotes
from ..dtos.page_write_errors import PAGE_DELETE_WOULD_LEAVE_NO_PAGE
from ..dtos.paste_ref_remap_dto import PasteRefRemap
from ..dtos.plan_items_paste import prepare_plan_items_paste_payload
from ..dtos.removed_takeoff_rows_dto import RemovedTakeoffRows
from ..dtos.update_condition_dto import (
    ConditionNumberOverflowError,
    UpdateConditionDto,
    UpdateConditionResultDto,
)
from ..dtos.waiting_sql_change_dtos import WaitingSqlChange, WaitingSqlChangeReplay
from ..dtos.write_reload_result import WriteReloadResult
from ..errors import (
    all_layers_visibility_update_requires,
    bulk_layer_visibility_update_requires_layer,
    client_local_page_setting,
    condition_type_usage_could_not_be_read,
    page_image_batch_requires_one_adjustment,
    project_import_result_missing,
    project_import_returned_no_result,
    projectwriteservice_requires_annotation_write_use_cases,
    projectwriteservice_requires_bid_write_guard,
    projectwriteservice_requires_concurrency_tokens,
    projectwriteservice_requires_mutation_executor,
    projectwriteservice_requires_project_data_service,
    projectwriteservice_requires_session_registry,
    projectwriteservice_requires_sql_collaboration_provider,
    property_mutation_requires_at_least_one,
    queued_bid_deletion_requires,
    queued_bid_duplication_requires,
    queued_bid_move_requires,
    queued_condition_deletion_requires_a_condition,
    queued_condition_duplicate_requires_a_condition,
    queued_condition_reorder_requires_conditions,
    queued_condition_type_update_requires_changes,
    queued_condition_update_requires_items,
    queued_default_layer_deletion_requires_layers,
    queued_folder_deletion_requires_a_folder,
    queued_layer_deletion_requires,
    queued_master_data_update_requires_changes,
    queued_page_deletion_requires,
    queued_project_deletion_requires,
    queued_takeoff_placement_requires,
    requested_condition_folder_is_still,
    sql_ai_changesets_must_use,
    sql_paste_must_use_the_collaboration,
    sql_plan_geometry_must_use,
    sql_plan_item_deletion_must_use,
    sql_plan_properties_must_use,
    unsupported_default_layer_update,
    unsupported_page_setting_mutation,
    unsupported_plan_property_mutation,
)
from ..events.app_events import AppEvents
from ..interfaces.i_database_mutation_executor import (
    DatabaseWriteError,
    IMutationRecorder,
    SaveNeedsReloadError,
)
from ..interfaces.i_mdb_connection_manager import (
    DatabaseConnectionUnavailableError,
    IMdbConnectionManager,
)
from ..layer_change_impact import layer_rename_preserves_rendering
from ..use_cases.project.create_bid_use_case import CreateBidUseCase
from ..use_cases.project.create_project_use_case import CreateProjectUseCase
from ..use_cases.project.delete_bids_use_case import DeleteBidsUseCase
from ..use_cases.project.delete_condition_folders_use_case import (
    DeleteConditionFoldersUseCase,
)
from ..use_cases.project.delete_conditions_use_case import DeleteConditionsUseCase
from ..use_cases.project.delete_layer_use_case import DeleteLayerUseCase
from ..use_cases.project.delete_pages_use_case import DeletePagesUseCase
from ..use_cases.project.delete_projects_use_case import DeleteProjectsUseCase
from ..use_cases.project.delete_takeoffs_use_case import DeleteTakeoffsUseCase
from ..use_cases.project.duplicate_bid_use_case import DuplicateBidUseCase
from ..use_cases.project.duplicate_conditions_use_case import DuplicateConditionsUseCase
from ..use_cases.project.insert_condition_folder_use_case import (
    InsertConditionFolderUseCase,
)
from ..use_cases.project.insert_condition_use_case import InsertConditionUseCase
from ..use_cases.project.insert_layer_use_case import InsertLayerUseCase
from ..use_cases.project.insert_takeoffs_use_case import InsertTakeoffsUseCase
from ..use_cases.project.move_bids_use_case import MoveBidsUseCase
from ..use_cases.project.rename_condition_folder_use_case import (
    RenameConditionFolderUseCase,
)
from ..use_cases.project.rename_project_use_case import RenameProjectUseCase
from ..use_cases.project.renumber_conditions_use_case import RenumberConditionsUseCase
from ..use_cases.project.save_bid_areas_use_case import SaveBidAreasUseCase
from ..use_cases.project.save_bid_selected_page_use_case import (
    SaveBidSelectedPageUseCase,
)
from ..use_cases.project.save_condition_types_use_case import SaveConditionTypesUseCase
from ..use_cases.project.save_cover_sheet_use_case import SaveCoverSheetUseCase
from ..use_cases.project.save_employees_use_case import SaveEmployeesUseCase
from ..use_cases.project.save_job_statuses_use_case import SaveJobStatusesUseCase
from ..use_cases.project.save_page_area_use_case import SavePageAreaUseCase
from ..use_cases.project.save_page_bitonal_use_case import SavePageBitonalUseCase
from ..use_cases.project.save_page_image_adjustments_use_case import (
    SavePageImageAdjustmentsUseCase,
)
from ..use_cases.project.save_page_invert_use_case import SavePageInvertUseCase
from ..use_cases.project.save_page_name_use_case import SavePageNameUseCase
from ..use_cases.project.save_page_overlay_image_use_case import (
    SavePageOverlayImageUseCase,
)
from ..use_cases.project.save_page_overlay_placement_use_case import (
    SavePageOverlayPlacementUseCase,
)
from ..use_cases.project.save_page_overlay_rect_use_case import (
    SavePageOverlayRectUseCase,
)
from ..use_cases.project.save_page_scale_use_case import SavePageScaleUseCase
from ..use_cases.project.save_page_show_mode_use_case import SavePageShowModeUseCase
from ..use_cases.project.save_page_view_state_use_case import SavePageViewStateUseCase
from ..use_cases.project.save_pay_classes_use_case import SavePayClassesUseCase
from ..use_cases.project.save_takeoff_positions_use_case import (
    SaveTakeoffPositionsUseCase,
)
from ..use_cases.project.save_takeoff_rotations_use_case import (
    SaveTakeoffRotationsUseCase,
)
from ..use_cases.project.save_takeoff_text_properties_use_case import (
    SaveTakeoffTextPropertiesUseCase,
)
from ..use_cases.project.save_takeoffs_area_use_case import SaveTakeoffsAreaUseCase
from ..use_cases.project.save_takeoffs_condition_use_case import (
    SaveTakeoffsConditionUseCase,
)
from ..use_cases.project.set_takeoff_curve_use_case import SetTakeoffCurveUseCase
from ..use_cases.project.set_takeoffs_negative_use_case import (
    SetTakeoffsNegativeUseCase,
)
from ..use_cases.project.swap_layer_sequence_use_case import SwapLayerSequenceUseCase
from ..use_cases.project.update_all_layers_show_use_case import (
    UpdateAllLayersShowUseCase,
)
from ..use_cases.project.update_bid_job_status_use_case import UpdateBidJobStatusUseCase
from ..use_cases.project.update_condition_use_case import UpdateConditionUseCase
from ..use_cases.project.update_layer_name_use_case import UpdateLayerNameUseCase
from ..use_cases.project.update_layer_show_use_case import UpdateLayerShowUseCase
from ..utils.user_text import shared_user_text
from .annotation_write_service import AnnotationWriteUseCases
from .base_write_service import (
    DatabaseMutationWriteService,
    MutationGuards,
    WriteServiceDependencies,
)
from .synchronization_conflict_publisher import publish_synchronization_conflict
from .waiting_sql_change_keeper import waiting_change_kinds

_MIN_UPDATE_TUPLE_LENGTH = 2
_ALL_LAYERS_SHOW_VALUE_COUNT = 2


if TYPE_CHECKING:
    from .sql_collaboration_coordinator import SqlCollaborationCoordinator


@dataclass
class BatchWriteResult:
    requested_uids: list[str] = field(default_factory=list)
    succeeded_uids: list[str] = field(default_factory=list)
    failed_uids: list[str] = field(default_factory=list)
    reload_success: bool = True

    @property
    def any_success(self) -> bool:
        return bool(self.succeeded_uids)

    @property
    def partial_success(self) -> bool:
        return bool(self.succeeded_uids and self.failed_uids)

    @property
    def success(self) -> bool:
        return (
            bool(self.requested_uids) and not self.failed_uids and self.reload_success
        )

    def __bool__(self) -> bool:
        return self.success


@dataclass(frozen=True)
class _QueuedWriteOptions:
    dependency_resources: tuple[ResourceRef, ...] = ()
    captured_versions: tuple[ExpectedResourceVersion, ...] = ()
    page_uid: str = ""
    owning_surface: str = "desktop"
    block_bid_child_locks: bool = False
    block_bid_active_editors: bool = False
    edit_lease_handle: EditLeaseHandle | None = None
    mutation_type: CollaborationMutationType = CollaborationMutationType.PROJECT_WRITE
    value_dependency_types: frozenset[str] | None = None
    bid_lock_exempt: bool = False


_DEFAULT_QUEUED_WRITE_OPTIONS = _QueuedWriteOptions()
_LOCKED_LAYERS_MESSAGES = (
    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_WAS_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_THESE_LAYERS_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_SOME_LAYERS_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
)
_LOCKED_PAGES_MESSAGES = (
    PROJECT_WRITE_SERVICE_MESSAGE_THE_PAGE_WAS_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_THESE_PAGES_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
    PROJECT_WRITE_SERVICE_MESSAGE_SOME_PAGES_WERE_NOT_CHANGED_BECAUSE_ANOTHER_USER,
)
_UNKNOWN_PAGE_SCALE = (-1.0, -1.0)
_PLACEMENT_VALUE_DEPENDENCIES = frozenset({"condition", "takeoff"})
_PLAN_ITEM_VALUE_DEPENDENCIES = frozenset({"takeoff"})
_CONDITION_VALUE_DEPENDENCIES = frozenset({"condition"})
_TAKEOFF_LINK_PROPERTIES = ("BidTakeoffFromUID", "BidTakeoffToUID")
_TAKEOFF_DELETE_VALUE_DEPENDENCIES = frozenset(
    {"takeoffs_collection", "annotations_collection"}
)


def _dependency_checks(
    resources: Iterable[ResourceRef],
    dependencies: Iterable[ResourceRef],
    value_types: frozenset[str] | None,
) -> tuple[tuple[ResourceRef, ...], tuple[ResourceRef, ...]]:
    checked = set(resources)
    existing = set()
    for dependency in dependencies:
        if value_types is None or dependency.resource_type in value_types:
            checked.add(dependency)
        elif not dependency.resource_type.endswith("_collection"):
            existing.add(dependency)
    return tuple(sorted(checked)), tuple(sorted(existing - checked))


def _scaled_pages(
    page_scales: tuple[PagePositionScale, ...], bid_value: int
) -> set[ResourceRef]:
    return {
        ResourceRef("page", page_uid, bid_value)
        for page_uid, *_scale in page_scales
        if page_uid
    }


def _property_value_targets(
    property_kind: str, updates: list, bid_value: int
) -> set[ResourceRef]:
    if property_kind != "takeoff_condition":
        return set()
    return {
        ResourceRef("condition", str(update[1]), bid_value)
        for update in updates
        if len(update) > 1 and update[1]
    }


@dataclass(frozen=True)
class _ReplayedWrite:
    operation_id: str
    expected_versions: tuple[ExpectedResourceVersion, ...] = ()
    page_scales: tuple[PagePositionScale, ...] = ()


def _kept_page_scales(payload: dict) -> tuple[PagePositionScale, ...]:
    return tuple(
        (str(page_uid), float(first), float(second), tuple(items))
        for page_uid, first, second, items in payload.get("page_scales", ())
    )


def _kept_positions_have_unknown_scale(
    replay: WaitingSqlChangeReplay, payload: dict
) -> bool:
    if replay.change.mutation_type == CollaborationMutationType.PAGE_SETTINGS.value:
        return (
            payload["setting_kind"] in _OVERLAY_POSITION_KINDS
            and not replay.expected_versions
        )
    return bool(
        payload.get("takeoff_positions")
        or payload.get("annotation_positions")
        or payload.get("property_kind") == "takeoff_curve"
    )


class _StoredScaleRefusedError(RuntimeError):
    """The page scale stored in the database cannot take the drawn positions."""


class _BatchMemberRefused(Exception):
    """A batch member was refused, so the whole batch transaction rolls back."""


_SCALE_SETTINGS = ("scale_factor1", "scale_factor2")
_OVERLAY_SETTINGS = (
    "overlay_image_path",
    "overlay_rect",
    "overlay_rotation",
    "overlay_resized",
    "deskew_rotation_overlay",
)
_SETTING_GROUPS = {
    "scale": _SCALE_SETTINGS,
    "show_mode": ("image_show_mode", "overlay_image_path"),
    "overlay_image": (*_OVERLAY_SETTINGS, "image_show_mode"),
    "overlay_rect": _OVERLAY_SETTINGS,
    "overlay_placement": _OVERLAY_SETTINGS,
    "invert": ("invert",),
    "bitonal": ("bitonal",),
    "image_adjustments": ("rotation", "flip_x", "flip_y", "invert", "bitonal"),
    "area": ("area_uid",),
    "name": ("name",),
}
_OVERLAY_POSITION_KINDS = frozenset({"overlay_rect", "overlay_placement"})
_LAYER_SETTING_KINDS = frozenset({"layer_show", "all_layers_show"})
_MAX_SETTING_COMPARISONS = 2
_SETTING_TOLERANCE = 1e-6


def _same_setting(first: object, second: object) -> bool:
    if isinstance(first, (tuple, list)) and isinstance(second, (tuple, list)):
        return len(first) == len(second) and all(
            _same_setting(*pair) for pair in zip(first, second, strict=True)
        )
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return math.isclose(
            first, second, rel_tol=_SETTING_TOLERANCE, abs_tol=_SETTING_TOLERANCE
        )
    return (first or "") == (second or "")


@dataclass(eq=False)
class SettingBase:
    """The stored value a waiting page or layer edit started from."""

    database_id: str
    resource: ResourceRef
    values: dict[str, object]
    version: ConcurrencyToken | None
    unconfirmed: dict[str, list[object]] = field(default_factory=dict)
    page_scale: PageScale | None = None

    def accepts(self, name: str, stored: object) -> bool:
        return any(
            _same_setting(value, stored)
            for value in (self.values[name], *self.unconfirmed.get(name, ()))
        )

    def matches(self, stored: Mapping[str, object] | None) -> bool:
        return stored is not None and all(
            self.accepts(name, stored[name]) for name in self.values
        )


class SettingBases:
    """The bases of the page and layer edits that are still unanswered."""

    def __init__(self) -> None:
        self._waiting: WeakSet[SettingBase] = WeakSet()
        self._not_shown: dict[tuple[str, ResourceRef], set[str]] = {}
        self._lock = threading.Lock()

    def capture(
        self,
        database_id: str,
        resource: ResourceRef,
        values: dict[str, object],
        version: ConcurrencyToken | None,
    ) -> SettingBase:
        with self._lock:
            if self._not_shown.get((database_id, resource)):
                version = None
            base = SettingBase(database_id, resource, dict(values), version)
            for earlier in self._of(database_id, resource):
                shared = base.values.keys() & earlier.values.keys()
                for name in shared:
                    base.values[name] = earlier.values[name]
                    base.unconfirmed[name] = list(earlier.unconfirmed.get(name, ()))
                if shared:
                    base.version = earlier.version
            self._waiting.add(base)
            return base

    def _of(self, database_id: str, resource: ResourceRef) -> list[SettingBase]:
        return [
            base
            for base in self._waiting
            if (base.database_id, base.resource) == (database_id, resource)
        ]

    def comparing(self, write: "_SettingWrite") -> None:
        with self._lock:
            for base in write.bases:
                self._not_shown.setdefault(
                    (base.database_id, base.resource), set()
                ).add(write.request.operation_id)

    def written(
        self,
        write: "_SettingWrite",
        attempt: "_SettingAttempt",
        mutation: DatabaseMutationResult,
    ) -> None:
        confirmed = mutation.outcome_status == MutationOutcomeStatus.COMMITTED
        database_id = write.request.database_id
        with self._lock:
            for resource in attempt.written:
                before = attempt.before[resource.resource_id]
                after = attempt.after[resource.resource_id]
                for base in self._of(database_id, resource):
                    for name in base.values:
                        if not base.accepts(name, before[name]):
                            continue
                        if confirmed:
                            base.values[name] = after[name]
                        else:
                            base.unconfirmed.setdefault(name, []).append(after[name])
                    if confirmed and base.version == attempt.versions.get(resource):
                        base.version = mutation.resulting_versions.get(resource)

    def answered(self, bases: tuple[SettingBase, ...], operation_id: str) -> None:
        with self._lock:
            for base in bases:
                self._waiting.discard(base)
                key = (base.database_id, base.resource)
                operations = self._not_shown.get(key, set())
                operations.discard(operation_id)
                if not operations:
                    self._not_shown.pop(key, None)


@dataclass(frozen=True)
class _SettingWrite:
    request: QueuedMutationRequest
    bases: tuple[SettingBase, ...]
    save: Callable[[IMutationRecorder, tuple[ResourceRef, ...]], object]
    authoritative_result: Callable[
        [tuple[ResourceRef, ...]], AuthoritativeMutationResult
    ]
    rejected_message: str
    leaves_out_changed: bool = False
    locked: dict[ResourceRef, SynchronizationConflict] = field(default_factory=dict)
    left_out: set[ResourceRef] = field(default_factory=set)


@dataclass
class _SettingAttempt:
    versions: dict[ResourceRef, ConcurrencyToken]
    compared: bool
    written: tuple[ResourceRef, ...] = ()
    before: dict[str, dict[str, object]] = field(default_factory=dict)
    after: dict[str, dict[str, object]] = field(default_factory=dict)


def _page_settings(page: Page, area_uid: str | None) -> dict[str, object]:
    return {
        "scale_factor1": page.scale_factor1,
        "scale_factor2": page.scale_factor2,
        "image_show_mode": page.image_show_mode,
        "overlay_image_path": page.overlay_image_path,
        "overlay_rect": page.overlay_rect,
        "overlay_rotation": page.overlay_rotation,
        "overlay_resized": page.overlay_resized,
        "deskew_rotation_overlay": page.deskew_rotation_overlay,
        "rotation": page.rotation,
        "flip_x": page.flip_x,
        "flip_y": page.flip_y,
        "invert": page.invert,
        "bitonal": page.bitonal,
        "area_uid": area_uid,
        "name": page.name,
    }


def _page_scale(page: Page | None) -> PageScale:
    if page is None:
        return _UNKNOWN_PAGE_SCALE
    first, second = float(page.scale_factor1), float(page.scale_factor2)
    if math.isfinite(first) and math.isfinite(second):
        return first, second
    return _UNKNOWN_PAGE_SCALE


@dataclass(frozen=True)
class _StoredPositionScales:
    """How positions drawn at one page scale convert to the stored page scale."""

    refusal: str
    changes: dict[str, tuple[PageScale, PageScale] | None]
    pages_by_item: dict[str, str]

    def _converted(self, page_uid: str, convert: Callable, position) -> list:
        change = self.changes.get(page_uid)
        if change is None:
            return list(position)
        converted = convert(position, *change)
        if not all(
            math.isfinite(value) for value in converted if isinstance(value, float)
        ):
            raise _StoredScaleRefusedError(self.refusal)
        return converted

    def _page_of(self, item: str) -> str:
        if not self.pages_by_item:
            return next(iter(self.changes), "")
        if item not in self.pages_by_item:
            raise _StoredScaleRefusedError(self.refusal)
        return self.pages_by_item[item]

    def takeoff(self, uid: str, position) -> list:
        return self.on_page(self._page_of(f"takeoff/{uid}"), position)

    def on_page(self, page_uid: str, position) -> list:
        return self._converted(
            str(page_uid), rescale_position_between_page_scales, position
        )

    def annotation(self, uid: str, annotation_type: str, position) -> list:
        return self.annotation_on_page(
            self._page_of(f"{annotation_type}/{uid}"), annotation_type, position
        )

    def annotation_on_page(self, page_uid: str, annotation_type: str, position) -> list:
        return self._converted(
            str(page_uid),
            partial(rescale_annotation_position_between_page_scales, annotation_type),
            position,
        )

    def takeoff_specs(self, specs: Iterable[InsertTakeoffSpec]) -> list:
        return [
            replace(spec, position=self.on_page(spec.page_uid, spec.position))
            for spec in specs
        ]

    def annotation_specs(self, specs: Iterable[InsertAnnotationSpec]) -> list:
        return [
            replace(
                spec,
                position=self.annotation_on_page(
                    spec.page_uid, spec.annotation_type, spec.position
                ),
            )
            for spec in specs
        ]

    def pasted(self, payload: PlanItemsPastePayload) -> PlanItemsPastePayload:
        return replace(
            payload,
            takeoff_specs=tuple(self.takeoff_specs(payload.takeoff_specs)),
            annotation_specs=tuple(self.annotation_specs(payload.annotation_specs)),
        )


def _setting_resource_type(setting_kind: str) -> str:
    return (
        CollaborationResourceType.LAYER.value
        if setting_kind in _LAYER_SETTING_KINDS
        else CollaborationResourceType.PAGE.value
    )


def _setting_conflict(
    database_id: str, resource: ResourceRef
) -> SynchronizationConflict:
    return SynchronizationConflict(
        database_id=database_id,
        resource=resource,
        reason=WRITER_MESSAGE_THIS_SQL_ITEM_CHANGED_IN_ANOTHER,
    )


class _SettingChangedElsewhere(Exception):
    """Another session changed the setting, so the write rolls back."""

    def __init__(self, resource: ResourceRef) -> None:
        super().__init__(resource)
        self.resource = resource


@dataclass
class DeleteValidationResult:
    requested_uids: list[str] = field(default_factory=list)
    blocked_uids: list[str] = field(default_factory=list)
    failure_reason: str | None = None


@dataclass(frozen=True)
class ProjectWriteUseCases:
    delete_bids: DeleteBidsUseCase
    delete_projects: DeleteProjectsUseCase
    create_project: CreateProjectUseCase
    rename_project: RenameProjectUseCase
    move_bids: MoveBidsUseCase
    duplicate_bid: DuplicateBidUseCase
    create_bid: CreateBidUseCase
    delete_conditions: DeleteConditionsUseCase
    duplicate_conditions: DuplicateConditionsUseCase
    update_condition: UpdateConditionUseCase
    renumber_conditions: RenumberConditionsUseCase
    insert_condition: InsertConditionUseCase
    insert_condition_folder: InsertConditionFolderUseCase
    rename_condition_folder: RenameConditionFolderUseCase
    delete_condition_folders: DeleteConditionFoldersUseCase
    save_takeoff_positions: SaveTakeoffPositionsUseCase
    save_takeoff_rotations: SaveTakeoffRotationsUseCase
    save_takeoff_text_properties: SaveTakeoffTextPropertiesUseCase
    save_takeoffs_area: SaveTakeoffsAreaUseCase
    save_takeoffs_condition: SaveTakeoffsConditionUseCase
    set_takeoffs_negative: SetTakeoffsNegativeUseCase
    set_takeoff_curve: SetTakeoffCurveUseCase
    insert_takeoffs: InsertTakeoffsUseCase
    delete_takeoffs: DeleteTakeoffsUseCase
    delete_pages: DeletePagesUseCase
    save_cover_sheet: SaveCoverSheetUseCase
    update_bid_job_status: UpdateBidJobStatusUseCase
    save_job_statuses: SaveJobStatusesUseCase
    save_bid_areas: SaveBidAreasUseCase
    save_page_name: SavePageNameUseCase
    save_page_scale: SavePageScaleUseCase
    save_page_show_mode: SavePageShowModeUseCase
    save_page_overlay_image: SavePageOverlayImageUseCase
    save_page_overlay_rect: SavePageOverlayRectUseCase
    save_page_overlay_placement: SavePageOverlayPlacementUseCase
    save_page_invert: SavePageInvertUseCase
    save_page_bitonal: SavePageBitonalUseCase
    save_page_image_adjustments: SavePageImageAdjustmentsUseCase
    save_page_area: SavePageAreaUseCase
    save_employees: SaveEmployeesUseCase
    save_pay_classes: SavePayClassesUseCase
    save_condition_types: SaveConditionTypesUseCase
    update_layer_show: UpdateLayerShowUseCase
    update_all_layers_show: UpdateAllLayersShowUseCase
    update_layer_name: UpdateLayerNameUseCase
    insert_layer: InsertLayerUseCase
    delete_layer: DeleteLayerUseCase
    swap_layer_sequence: SwapLayerSequenceUseCase
    save_bid_selected_page: SaveBidSelectedPageUseCase
    save_page_view_state: SavePageViewStateUseCase


class ProjectWriteService(DatabaseMutationWriteService):
    def __init__(
        self,
        use_cases: ProjectWriteUseCases,
        annotation_use_cases: AnnotationWriteUseCases,
        dependencies: WriteServiceDependencies,
        sql_collaboration_provider: Callable[[], "SqlCollaborationCoordinator"],
        condition_family_reader: Callable[
            [str, str], tuple[dict[str, Condition], dict[str, BidConditionFolder]]
        ],
        *,
        connection_manager: IMdbConnectionManager | None = None,
        condition_type_uids_in_use_provider: Callable[[str], set] | None = None,
        stored_setting_readers: Mapping[
            str, Callable[[str, tuple[str, ...]], dict[str, dict[str, object]]]
        ]
        | None = None,
    ) -> None:
        if dependencies.bid_write_guard is None:
            raise projectwriteservice_requires_bid_write_guard()
        if dependencies.project_data_service is None:
            raise projectwriteservice_requires_project_data_service()
        if dependencies.mutation_executor is None:
            raise projectwriteservice_requires_mutation_executor()
        if dependencies.session_registry is None:
            raise projectwriteservice_requires_session_registry()
        if dependencies.concurrency_tokens is None:
            raise projectwriteservice_requires_concurrency_tokens()
        if sql_collaboration_provider is None:
            raise projectwriteservice_requires_sql_collaboration_provider()
        if any(
            collaborator is None
            for collaborator in (
                annotation_use_cases.delete_annotations,
                annotation_use_cases.insert_annotations,
                annotation_use_cases.save_annotation_positions,
                annotation_use_cases.save_annotation_text_properties,
                annotation_use_cases.save_annotation_styles,
            )
        ):
            raise projectwriteservice_requires_annotation_write_use_cases()
        super().__init__(
            reload_database=dependencies.reload_database,
            event_bus=dependencies.event_bus,
            mutation_executor=dependencies.mutation_executor,
            session_registry=dependencies.session_registry,
            concurrency_tokens=dependencies.concurrency_tokens,
            database_capability_service=dependencies.database_capability_service,
            project_data=dependencies.project_data_service,
            logger=dependencies.logger,
        )
        self._bid_write_guard = dependencies.bid_write_guard
        self._connection_manager = connection_manager
        self._condition_family_reader = condition_family_reader
        self._condition_type_uids_in_use_provider = condition_type_uids_in_use_provider
        self._stored_setting_readers = stored_setting_readers or {}
        self._setting_bases = SettingBases()
        self._sql_collaboration_provider = sql_collaboration_provider
        self._bind_use_cases(use_cases)
        self._delete_annotations = annotation_use_cases.delete_annotations
        self._insert_annotations = annotation_use_cases.insert_annotations
        self._save_annotation_positions = annotation_use_cases.save_annotation_positions
        self._save_annotation_text_properties = (
            annotation_use_cases.save_annotation_text_properties
        )
        self._save_annotation_styles = annotation_use_cases.save_annotation_styles

    def _bind_use_cases(self, use_cases: ProjectWriteUseCases) -> None:
        self._delete_bids = use_cases.delete_bids
        self._delete_projects = use_cases.delete_projects
        self._create_project = use_cases.create_project
        self._rename_project = use_cases.rename_project
        self._move_bids = use_cases.move_bids
        self._duplicate_bid = use_cases.duplicate_bid
        self._create_bid = use_cases.create_bid
        self._delete_conditions = use_cases.delete_conditions
        self._duplicate_conditions = use_cases.duplicate_conditions
        self._update_condition = use_cases.update_condition
        self._renumber_conditions = use_cases.renumber_conditions
        self._insert_condition = use_cases.insert_condition
        self._insert_condition_folder = use_cases.insert_condition_folder
        self._rename_condition_folder = use_cases.rename_condition_folder
        self._delete_condition_folders = use_cases.delete_condition_folders
        self._save_takeoff_positions = use_cases.save_takeoff_positions
        self._save_takeoff_rotations = use_cases.save_takeoff_rotations
        self._save_takeoff_text_properties = use_cases.save_takeoff_text_properties
        self._save_takeoffs_area = use_cases.save_takeoffs_area
        self._save_takeoffs_condition = use_cases.save_takeoffs_condition
        self._set_takeoffs_negative = use_cases.set_takeoffs_negative
        self._set_takeoff_curve = use_cases.set_takeoff_curve
        self._insert_takeoffs = use_cases.insert_takeoffs
        self._delete_takeoffs = use_cases.delete_takeoffs
        self._delete_pages = use_cases.delete_pages
        self._save_cover_sheet = use_cases.save_cover_sheet
        self._update_bid_job_status = use_cases.update_bid_job_status
        self._save_job_statuses = use_cases.save_job_statuses
        self._save_bid_areas = use_cases.save_bid_areas
        self._save_page_name = use_cases.save_page_name
        self._save_page_scale = use_cases.save_page_scale
        self._save_page_show_mode = use_cases.save_page_show_mode
        self._save_page_overlay_image = use_cases.save_page_overlay_image
        self._save_page_overlay_rect = use_cases.save_page_overlay_rect
        self._save_page_overlay_placement = use_cases.save_page_overlay_placement
        self._save_page_invert = use_cases.save_page_invert
        self._save_page_bitonal = use_cases.save_page_bitonal
        self._save_page_image_adjustments = use_cases.save_page_image_adjustments
        self._save_page_area = use_cases.save_page_area
        self._save_employees = use_cases.save_employees
        self._save_pay_classes = use_cases.save_pay_classes
        self._save_condition_types = use_cases.save_condition_types
        self._update_layer_show = use_cases.update_layer_show
        self._update_all_layers_show = use_cases.update_all_layers_show
        self._update_layer_name = use_cases.update_layer_name
        self._insert_layer = use_cases.insert_layer
        self._delete_layer = use_cases.delete_layer
        self._swap_layer_sequence = use_cases.swap_layer_sequence
        self._save_bid_selected_page = use_cases.save_bid_selected_page
        self._save_page_view_state = use_cases.save_page_view_state

    def _is_write_blocked(self) -> bool:
        return bool(
            self._connection_manager and self._connection_manager.is_write_blocked()
        )

    def _active_bid_uid_for(self, db_path: str) -> int | None:
        bid_ref = self._project_data.get_current_bid_ref()
        if bid_ref is None or normalize_path(db_path) != normalize_path(
            bid_ref.file_path
        ):
            return None
        return int(bid_ref.bid_uid)

    def _shown_page_scales(
        self,
        database_id: str,
        bid_uid: str | int | None,
        page_uids: Iterable[str],
    ) -> tuple[PagePositionScale, ...]:
        if not self._stored_setting_readers:
            return ()
        active_bid_uid = self._active_bid_uid_for(database_id)
        is_active = active_bid_uid is not None and str(active_bid_uid) == str(bid_uid)
        scales = []
        for page_uid in dict.fromkeys(str(uid) for uid in page_uids):
            page = self._project_data.get_page(page_uid) if is_active else None
            scale = _page_scale(page)
            scales.append((page_uid, *scale, ()))
        return tuple(scales)

    def _shown_item_scales(
        self,
        database_id: str,
        bid_uid: str | int | None,
        positions: tuple[Iterable[tuple], Iterable[tuple]],
        page_uids: Iterable[str] = (),
    ) -> tuple[PagePositionScale, ...]:
        takeoff_positions, annotation_positions = positions
        items = {f"takeoff/{uid}" for uid, _position in takeoff_positions}
        items.update(f"{kind}/{uid}" for uid, kind, _position in annotation_positions)
        if not items or not self._stored_setting_readers:
            return ()
        owners = {
            f"takeoff/{item.uid}": str(item.page_uid)
            for item in self._project_data.get_all_takeoffs()
        }
        owners.update(
            (f"{item.annotation_type}/{item.uid}", str(item.page_uid))
            for item in self._project_data.get_all_annotations()
        )
        given_pages = tuple(page_uids)
        only_page = str(given_pages[0]) if len(given_pages) == 1 else ""
        items_by_page: dict[str, list[str]] = {}
        for item in sorted(items):
            items_by_page.setdefault(owners.get(item, only_page), []).append(item)
        scales = self._shown_page_scales(database_id, bid_uid, items_by_page)
        if len(scales) == 1:
            return scales
        return tuple(
            (page_uid, first, second, tuple(items_by_page[page_uid]))
            for page_uid, first, second, _items in scales
        )

    def annotation_moves_at_stored_scale(
        self,
        database_id: str,
        bid_uid: str | int | None,
        positions: list[tuple[str, str, list[float]]],
    ) -> Callable[[], list[tuple[str, str, list[float]]]]:
        page_scales = self._shown_item_scales(database_id, bid_uid, ((), positions))

        def converted() -> list[tuple[str, str, list[float]]]:
            scales = self._stored_position_scales(
                database_id,
                page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE,
            )
            return [
                (uid, kind, scales.annotation(uid, kind, position))
                for uid, kind, position in positions
            ]

        return converted

    def annotation_specs_at_stored_scale(
        self,
        database_id: str,
        bid_uid: str | int | None,
        specs: list[InsertAnnotationSpec],
    ) -> Callable[[], list[InsertAnnotationSpec]]:
        page_scales = self._shown_page_scales(
            database_id, bid_uid, [spec.page_uid for spec in specs]
        )

        def converted() -> list[InsertAnnotationSpec]:
            scales = self._stored_position_scales(
                database_id,
                page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT,
            )
            return scales.annotation_specs(specs)

        return converted

    def _stored_position_scales(
        self,
        database_id: str,
        page_scales: tuple[PagePositionScale, ...],
        refusal: str,
    ) -> _StoredPositionScales:
        if not page_scales:
            return _StoredPositionScales(refusal, {}, {})
        page_uids = tuple(page_uid for page_uid, *_scale in page_scales)
        if not all(page_uids):
            raise _StoredScaleRefusedError(refusal)
        stored = self._stored_setting_readers[CollaborationResourceType.PAGE.value](
            database_id, page_uids
        )
        changes = {}
        pages_by_item = {}
        for page_uid, first, second, items in page_scales:
            pages_by_item.update(dict.fromkeys(items, page_uid))
            shown = (first, second)
            settings = stored.get(page_uid)
            if settings is None:
                raise _StoredScaleRefusedError(refusal)
            target = tuple(settings[name] for name in _SCALE_SETTINGS)
            if target == shown:
                changes[page_uid] = None
                continue
            if None in (
                overlay_units_per_sheet_inch(*shown),
                overlay_units_per_sheet_inch(*target),
            ):
                raise _StoredScaleRefusedError(refusal)
            changes[page_uid] = (shown, target)
        return _StoredPositionScales(refusal, changes, pages_by_item)

    def _stored_overlay_rect(
        self,
        database_id: str,
        page_scales: tuple[PagePositionScale, ...],
        page_uid: str,
        overlay_rect: Iterable[float],
    ) -> tuple[float, ...]:
        scales = self._stored_position_scales(
            database_id,
            page_scales,
            PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PAGE_SETTING,
        )
        return tuple(scales.on_page(page_uid, overlay_rect))

    def _execute_boolean_resource_mutation(
        self, db_path: str, resources: tuple[ResourceRef, ...], *change, **guards
    ) -> bool:
        return self._execute_resource_mutation(
            db_path, resources, *change, **guards
        ).write_success

    def _execute_resource_mutation(
        self,
        db_path: str,
        resources: tuple[ResourceRef, ...],
        change_operation: ChangeOperation,
        operation,
        changed_fields: tuple[str, ...] = (),
        *,
        block_bid_child_locks: bool = False,
        block_bid_active_editors: bool = False,
    ) -> WriteReloadResult:
        if not resources:
            return WriteReloadResult()

        def execute(recorder):
            success = bool(operation())
            if success:
                for resource in resources:
                    recorder.record(
                        resource,
                        change_operation,
                        changed_fields=changed_fields,
                    )
            return success

        result = self._execute_database_mutation(
            db_path,
            resources,
            execute,
            guards=MutationGuards(
                block_bid_child_locks=block_bid_child_locks,
                block_bid_active_editors=block_bid_active_editors,
            ),
        )
        return WriteReloadResult(
            write_success=bool(
                result.outcome_status == MutationOutcomeStatus.COMMITTED
                and result.value
            ),
            failure_reason=result.failure_reason,
        )

    def _execute_boolean_edit(
        self, db_path: str, resources: tuple[ResourceRef, ...], *change
    ) -> bool:
        try:
            return self._execute_boolean_resource_mutation(db_path, resources, *change)
        except DatabaseWriteError as error:
            self._log_refused_write(resources, error)
            return False
        except _StoredScaleRefusedError as error:
            self._log_refused_scale(resources, error)
            return False

    def _log_refused_scale(
        self, resources: tuple[ResourceRef, ...], error: _StoredScaleRefusedError
    ) -> None:
        self.logger.warning(
            "The stored page scale refused a change of %s: %s",
            ", ".join(f"{item.resource_type} {item.resource_id}" for item in resources),
            error,
        )

    def locked_bid_refusal(
        self, db_path: str, bid_uid: str | None = None
    ) -> QueuedMutationResult | None:
        if self._bid_write_guard.is_active_locked_bid_write_blocked(db_path, bid_uid):
            return locked_bid_refusal_result(db_path)
        return None

    def is_expected_deferred_write_blocked(
        self, db_path: str, bid_uid: str | None = None
    ) -> bool:
        if not self._database_capability_service.is_editable(db_path):
            return True
        if self._is_write_blocked():
            return True
        return self._bid_write_guard.is_active_locked_bid_write_blocked(
            db_path, bid_uid
        )

    def _reload_after_success(
        self,
        db_path: str,
        success: bool,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if not success:
            return False
        if not publish_database_refreshed_after_write:
            return True
        return self.reload_and_notify(db_path)

    def _reloaded_result(
        self,
        db_path: str,
        success: bool,
        publish_database_refreshed_after_write: bool = True,
        value: object = None,
        failure_reason: str | None = None,
    ) -> WriteReloadResult:
        try:
            reload_success = self._reload_after_success(
                db_path, success, publish_database_refreshed_after_write
            )
        except Exception:
            self.logger.exception("Failed to refresh %s after a saved change", db_path)
            reload_success = False
        return WriteReloadResult(
            value,
            write_success=success,
            reload_success=reload_success,
            failure_reason=failure_reason,
        )

    def delete_bids(
        self,
        db_path: str,
        bid_uids: list[str],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if not bid_uids:
            return True
        resources = tuple(ResourceRef("bid", str(uid), int(uid)) for uid in bid_uids)
        success = self._execute_boolean_resource_mutation(
            db_path,
            resources,
            ChangeOperation.DELETE,
            lambda: self._delete_bids.execute(db_path, bid_uids),
            block_bid_child_locks=True,
            block_bid_active_editors=True,
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def delete_projects(
        self, db_path: str, project_uids: list[str]
    ) -> WriteReloadResult:
        if not project_uids:
            return WriteReloadResult(write_success=True, reload_success=True)
        if self._bid_write_guard.blocks_active_locked_bid_project_delete(
            db_path, project_uids
        ):
            return WriteReloadResult()
        project_resources = tuple(
            ResourceRef("project", str(uid)) for uid in project_uids
        )
        bid_resources = tuple(
            ResourceRef("bid", uid, int(uid))
            for uid in self._project_data.get_project_bid_uids(db_path, project_uids)
        )
        collection = ResourceRef("projects_collection", "database")
        resources = project_resources + bid_resources + (collection,)

        def delete(recorder):
            success = self._delete_projects.execute(db_path, project_uids)
            if success:
                for resource in project_resources:
                    recorder.record(resource, ChangeOperation.DELETE)
                for resource in bid_resources:
                    recorder.record(
                        resource,
                        ChangeOperation.MOVE,
                        changed_fields=("project_uid",),
                    )
                recorder.record(collection, ChangeOperation.UPDATE)
            return success

        try:
            mutation = self._execute_database_mutation(
                db_path,
                resources,
                delete,
                guards=MutationGuards(
                    block_bid_child_locks=True,
                    block_bid_active_editors=True,
                ),
            )
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            self.logger.exception(
                "Failed to delete projects %s in %s", project_uids, db_path
            )
            return WriteReloadResult(failure_reason=str(exc))
        success = bool(
            mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            and mutation.value
        )
        return self._reloaded_result(db_path, success)

    def create_project(self, db_path: str, name: str) -> str | None:
        new_uid = self._write_new_project(db_path, name).value
        if new_uid is None or not self.reload_and_notify(db_path):
            return None
        return str(new_uid) if new_uid else None

    def create_project_result(self, db_path: str, name: str) -> WriteReloadResult:
        result = self._write_new_project(db_path, name)
        if not result.write_success:
            return result
        return self._reloaded_result(db_path, True, value=result.value)

    def _write_new_project(self, db_path: str, name: str) -> WriteReloadResult:
        collection = ResourceRef("projects_collection", "database")

        def create(recorder):
            new_uid = self._create_project.execute(db_path, name)
            if new_uid is not None:
                recorder.record(
                    ResourceRef("project", str(new_uid)),
                    ChangeOperation.CREATE,
                    changed_fields=("name",),
                )
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uid

        try:
            mutation = self._execute_database_mutation(db_path, (collection,), create)
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            self.logger.exception("Failed to create a project in %s", db_path)
            return WriteReloadResult(failure_reason=str(exc))
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or mutation.value is None
        ):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return WriteReloadResult(mutation.value, write_success=True)

    def rename_project(
        self, db_path: str, project_uid: str, new_name: str
    ) -> WriteReloadResult:
        try:
            write = self._execute_resource_mutation(
                db_path,
                (ResourceRef("project", project_uid),),
                ChangeOperation.UPDATE,
                lambda: self._rename_project.execute(db_path, project_uid, new_name),
                ("name",),
            )
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            self.logger.exception(
                "Failed to rename project %s in %s", project_uid, db_path
            )
            return WriteReloadResult(failure_reason=str(exc))
        return self._reloaded_result(
            db_path, write.write_success, failure_reason=write.failure_reason
        )

    def move_bids(
        self,
        db_path: str,
        bid_uids: list[str],
        target_project_uid: str | None,
        orig_project_uid: str | None = None,
        publish_database_refreshed_after_write: bool = True,
    ) -> WriteReloadResult:
        return self.move_bid_groups(
            db_path,
            [(bid_uids, target_project_uid, orig_project_uid)],
            publish_database_refreshed_after_write,
        )

    def move_bid_groups(
        self,
        db_path: str,
        groups: list[tuple[list[str], str | None, str | None]],
        publish_database_refreshed_after_write: bool = True,
    ) -> WriteReloadResult:
        bid_uids = [uid for uids, _target, _orig in groups for uid in uids]
        if not bid_uids:
            return WriteReloadResult(write_success=True, reload_success=True)
        if any(
            self._bid_write_guard.blocks_active_locked_bid_write(db_path, uid)
            for uid in bid_uids
        ):
            return WriteReloadResult()
        resources = tuple(
            ResourceRef("bid", str(uid), int(uid)) for uid in bid_uids
        ) + tuple(
            ResourceRef("project_bids", project_uid)
            for project_uid in sorted(
                {
                    project_uid or "orphan"
                    for _uids, target, orig in groups
                    for project_uid in (target, orig)
                }
            )
        )

        def move() -> bool:
            for uids, target, orig in groups:
                if not self._move_bids.execute(db_path, uids, target, orig):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_MOVE_WAS_INCOMPLETE
                    )
            return True

        try:
            write = self._execute_resource_mutation(
                db_path, resources, ChangeOperation.MOVE, move, ("project_uid",)
            )
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            self.logger.exception("Failed to move bids %s in %s", bid_uids, db_path)
            return WriteReloadResult(failure_reason=str(exc))
        return self._reloaded_result(
            db_path,
            write.write_success,
            publish_database_refreshed_after_write,
            failure_reason=write.failure_reason,
        )

    def duplicate_bid(
        self, db_path: str, bid_uid: str, reload: bool = True
    ) -> str | None:
        result = self.duplicate_bid_result(db_path, bid_uid, reload=reload)
        return str(result.value) if result.success and result.value else None

    def duplicate_bid_result(
        self,
        db_path: str,
        bid_uid: str,
        reload: bool = True,
        *,
        next_project_uid: str | None = None,
    ) -> WriteReloadResult:
        """Copy a bid; next_project_uid names the project a paste moves the copy to."""
        resources = (ResourceRef("bid", bid_uid, int(bid_uid)),)
        if next_project_uid is not None:
            resources += (ResourceRef("project_bids", next_project_uid),)
        left_out_notes = LeftOutNotes()

        def duplicate(recorder):
            new_uid = self._duplicate_bid.execute(db_path, bid_uid, left_out_notes)
            if new_uid is not None:
                recorder.record(
                    ResourceRef("bid", str(new_uid)),
                    ChangeOperation.CREATE,
                )
            return new_uid

        mutation = self._execute_database_mutation(
            db_path,
            resources,
            duplicate,
            guards=MutationGuards(block_bid_child_locks=True),
        )
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or mutation.value is None
        ):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        new_uid = mutation.value
        reload_success = self.reload_and_notify(db_path) if reload else True
        return WriteReloadResult(
            new_uid,
            write_success=True,
            reload_success=reload_success,
            notes_left_out=left_out_notes.count,
        )

    def create_bid(
        self, db_path: str, project_uid: str | None, updates: dict
    ) -> str | None:
        new_uid = self._write_new_bid(db_path, project_uid, updates).value
        if new_uid is None or not self.reload_and_notify(db_path):
            return None
        return str(new_uid) if new_uid else None

    def create_bid_result(
        self, db_path: str, project_uid: str | None, updates: dict
    ) -> WriteReloadResult:
        result = self._write_new_bid(db_path, project_uid, updates)
        if not result.write_success:
            return result
        return self._reloaded_result(db_path, True, value=result.value)

    def _write_new_bid(
        self, db_path: str, project_uid: str | None, updates: dict
    ) -> WriteReloadResult:
        collection = ResourceRef("project_bids", project_uid or "orphan")

        def create(recorder):
            new_uid = self._create_bid.execute(db_path, project_uid, updates)
            if new_uid is not None:
                recorder.record(
                    ResourceRef("bid", str(new_uid)),
                    ChangeOperation.CREATE,
                )
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uid

        try:
            mutation = self._execute_database_mutation(db_path, (collection,), create)
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            self.logger.exception("Failed to create a bid in %s", db_path)
            return WriteReloadResult(failure_reason=str(exc))
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or mutation.value is None
        ):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return WriteReloadResult(mutation.value, write_success=True)

    def delete_conditions_result(
        self, db_path: str, bid_uid: str, condition_uids: list[str]
    ) -> WriteReloadResult:
        if not condition_uids:
            return WriteReloadResult(write_success=True, reload_success=True)
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return WriteReloadResult()
        parsed_bid_uid = int(bid_uid) if bid_uid else None
        collection = ResourceRef(
            "conditions_collection", bid_uid or "unknown", parsed_bid_uid
        )

        def delete(recorder):
            success = self._delete_conditions.execute(db_path, bid_uid, condition_uids)
            if success:
                for condition_uid in condition_uids:
                    recorder.record(
                        ResourceRef("condition", str(condition_uid), parsed_bid_uid),
                        ChangeOperation.DELETE,
                    )
                recorder.record(collection, ChangeOperation.UPDATE)
            return success

        try:
            mutation = self._execute_database_mutation(db_path, (collection,), delete)
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            self.logger.exception(
                "Failed to delete conditions %s in %s", condition_uids, db_path
            )
            return WriteReloadResult(failure_reason=str(exc))
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or not mutation.value
        ):
            return WriteReloadResult()
        return WriteReloadResult(
            write_success=True,
            reload_success=self.reload_conditions_and_notify(
                db_path,
                bid_uid,
                condition_uids,
                [],
                [ChangeOperation.DELETE],
                invalidates_undo=True,
            ),
        )

    def create_condition_result(
        self, db_path: str, bid_uid: str, spec: CreateConditionSpec
    ) -> CreateConditionResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return CreateConditionResult(
                None, write_success=False, reload_success=False
            )
        bid_ref = BidRef(db_path, str(bid_uid))
        previous_bid = self._project_data.get_bid(bid_ref)
        parsed_bid_uid = int(bid_uid) if bid_uid else None
        collection = ResourceRef(
            "conditions_collection", bid_uid or "unknown", parsed_bid_uid
        )

        def create(recorder):
            new_uid = self._insert_condition.execute(db_path, bid_uid, spec)
            if new_uid is not None:
                recorder.record(
                    ResourceRef("condition", str(new_uid), int(bid_uid)),
                    ChangeOperation.CREATE,
                )
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uid

        try:
            mutation = self._execute_edit_mutation(db_path, (collection,), create)
        except (ConditionNumberOverflowError, InvalidConditionSpecError) as exc:
            return CreateConditionResult(
                None, write_success=False, reload_success=False, user_message=str(exc)
            )
        new_uid = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if new_uid is None:
            return CreateConditionResult(
                None, write_success=False, reload_success=False
            )
        owns_reload = (
            previous_bid is not None
            and self._project_data.get_bid(bid_ref) is previous_bid
        )
        projection = None

        def capture_projection() -> None:
            nonlocal projection
            if (
                previous_bid is None
                or not owns_reload
                or self._project_data.get_current_bid_ref() != bid_ref
            ):
                return
            bid = self._project_data.get_bid(bid_ref)
            condition = self._project_data.get_bid_conditions().get(str(new_uid))
            folder = (
                self._project_data.get_bid_condition_folders().get(spec.folder_uid)
                if spec.folder_uid
                else None
            )
            if bid is None or condition is None or (spec.folder_uid and folder is None):
                return
            projection = CreatedConditionProjection(
                previous_bid, bid, condition, folder
            )

        reload_success = self.reload_conditions_and_notify(
            db_path,
            bid_uid,
            [str(new_uid)],
            [],
            [ChangeOperation.CREATE],
            on_projected=capture_projection,
        )
        return CreateConditionResult(
            new_uid,
            write_success=True,
            reload_success=reload_success,
            projection=projection,
        )

    def create_condition_folder_result(
        self,
        db_path: str,
        bid_uid: str,
        name: str,
        parent_uid: str | None = None,
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        collection = ResourceRef("conditions_collection", bid_uid, int(bid_uid))

        def create_folder(recorder):
            new_uid = self._insert_condition_folder.execute(
                db_path, bid_uid, name, parent_uid
            )
            if new_uid is not None:
                recorder.record(
                    ResourceRef("condition_folder", str(new_uid), int(bid_uid)),
                    ChangeOperation.CREATE,
                )
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uid

        mutation = self._execute_edit_mutation(db_path, (collection,), create_folder)
        new_uid = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if new_uid is None:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return WriteReloadResult(
            new_uid,
            write_success=True,
            reload_success=self.reload_conditions_and_notify(
                db_path,
                bid_uid,
                [],
                [CollaborationResourceType.CONDITION_FOLDER.value],
                [],
            ),
        )

    def rename_condition_folder(self, db_path: str, folder_uid: str, name: str) -> bool:
        return self.rename_condition_folder_result(db_path, folder_uid, name).success

    def rename_condition_folder_result(
        self, db_path: str, folder_uid: str, name: str
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(False, write_success=False, reload_success=False)
        bid_ref = self._project_data.get_current_bid_ref()
        if bid_ref is None:
            return WriteReloadResult(False, write_success=False, reload_success=False)
        bid_uid = int(bid_ref.bid_uid)
        resource = ResourceRef("condition_folder", folder_uid, bid_uid)
        failure_reason = None

        def rename(recorder):
            nonlocal failure_reason
            success = self._rename_condition_folder.execute(db_path, folder_uid, name)
            if success:
                recorder.record(resource, ChangeOperation.UPDATE)
            else:
                failure_reason = "condition_folder_missing"
            return success

        mutation = self._execute_edit_mutation(db_path, (resource,), rename)
        success = bool(
            mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            and mutation.value
        )
        if not success:
            return WriteReloadResult(
                False,
                write_success=False,
                reload_success=False,
                failure_reason=failure_reason,
            )
        return WriteReloadResult(
            True,
            write_success=True,
            reload_success=self.reload_conditions_and_notify(
                db_path,
                bid_ref.bid_uid,
                [],
                [CollaborationResourceType.CONDITION_FOLDER.value],
                [],
            ),
        )

    def validate_condition_folder_delete(
        self, db_path: str, bid_uid: str, folder_uids: list[str]
    ) -> DeleteValidationResult:
        requested = [str(uid) for uid in (folder_uids or [])]
        in_use = set(self._condition_folder_uids_in_use(requested))
        stored = self._stored_condition_family(db_path, bid_uid)
        if stored is not None:
            in_use.update(
                self._condition_folder_uids_in_use(
                    requested, conditions=stored[0], folders=stored[1]
                )
            )
        blocked = [uid for uid in requested if uid in in_use]
        return DeleteValidationResult(
            requested_uids=requested,
            blocked_uids=blocked,
            failure_reason="condition_folder_in_use" if blocked else None,
        )

    def delete_condition_folders_result(
        self, db_path: str, bid_uid: str, folder_uids: list[str]
    ) -> WriteReloadResult:
        if not folder_uids:
            return WriteReloadResult([], write_success=True, reload_success=True)
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        validation = self.validate_condition_folder_delete(
            db_path, bid_uid, folder_uids
        )
        blocked = set(validation.blocked_uids)
        deletable_uids = [
            uid for uid in validation.requested_uids if uid not in blocked
        ]
        if not deletable_uids:
            return WriteReloadResult(
                None,
                write_success=False,
                reload_success=False,
                failure_reason=validation.failure_reason,
                blocked_uids=validation.blocked_uids,
            )
        parsed_bid_uid = int(bid_uid) if bid_uid else None
        collection = ResourceRef(
            "conditions_collection", bid_uid or "unknown", parsed_bid_uid
        )

        def delete_folders(recorder):
            success = self._delete_condition_folders.execute(db_path, deletable_uids)
            if success:
                for folder_uid in deletable_uids:
                    recorder.record(
                        ResourceRef("condition_folder", folder_uid, parsed_bid_uid),
                        ChangeOperation.DELETE,
                    )
                recorder.record(collection, ChangeOperation.UPDATE)
            return success

        mutation = self._execute_edit_mutation(db_path, (collection,), delete_folders)
        success = bool(
            mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            and mutation.value
        )
        reload_success = (
            self.reload_conditions_and_notify(
                db_path,
                bid_uid,
                [],
                [CollaborationResourceType.CONDITION_FOLDER.value],
                [],
            )
            if success
            else False
        )
        return WriteReloadResult(
            deletable_uids,
            write_success=success,
            reload_success=reload_success,
            failure_reason=validation.failure_reason,
            blocked_uids=validation.blocked_uids,
        )

    def delete_condition_folders(self, db_path: str, folder_uids: list[str]) -> bool:
        bid_ref = self._project_data.get_current_bid_ref()
        bid_uid = bid_ref.bid_uid if bid_ref else ""
        result = self.delete_condition_folders_result(db_path, bid_uid, folder_uids)
        return result.success

    def _stored_condition_family(self, db_path: str, bid_uid: str):
        if not bid_uid:
            return None
        try:
            return self._condition_family_reader(db_path, str(bid_uid))
        except Exception:
            self.logger.warning(
                PROJECT_WRITE_SERVICE_LOG_COULD_NOT_READ_THE_STORED_CONDITION.format(
                    bid_uid=bid_uid
                ),
                exc_info=True,
            )
            return None

    def _condition_folder_uids_in_use(
        self, folder_uids: list[str], conditions=None, folders=None
    ) -> list[str]:
        if folders is None:
            folders = self._project_data.get_bid_condition_folders()
        if conditions is None:
            conditions = self._project_data.get_bid_conditions()
        folder_keys = {str(uid) for uid in folders}
        selected = {str(uid) for uid in folder_uids}
        parent_by_uid = {
            str(uid): str(folder.parent_uid) if folder.parent_uid else None
            for uid, folder in folders.items()
        }
        blocked: set[str] = set()
        for condition in conditions.values():
            current = str(condition.folder_uid) if condition.folder_uid else None
            if current not in folder_keys:
                continue
            while current:
                if current in selected:
                    blocked.add(current)
                current = parent_by_uid.get(current)
        return [uid for uid in folder_uids if uid in blocked]

    def duplicate_conditions(
        self, db_path: str, bid_uid: str, condition_uids: list
    ) -> list:
        result = self.duplicate_conditions_result(db_path, bid_uid, condition_uids)
        return list(result.value or []) if result.success else []

    def duplicate_conditions_result(
        self,
        db_path: str,
        bid_uid: str,
        condition_uids: list,
        *,
        reassign_takeoffs: ConditionTakeoffReassignment | None = None,
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return WriteReloadResult([], write_success=False, reload_success=False)
        collection = ResourceRef("conditions_collection", bid_uid, int(bid_uid))
        source_uids = self._unique_nonempty_uids(condition_uids)
        takeoff_resources, dependencies = (
            self._condition_duplicate_reassignment_resources(
                bid_uid, source_uids, reassign_takeoffs
            )
        )
        try:
            takeoff_ownership = (
                self._capture_plan_takeoff_ownership(
                    db_path, bid_uid, reassign_takeoffs.takeoff_uids
                )
                if reassign_takeoffs is not None
                else ()
            )
            dependencies = (
                *dependencies,
                *(
                    ResourceRef("takeoff", item.uid, int(bid_uid))
                    for item in takeoff_ownership
                ),
            )
            mutation = self._execute_database_mutation(
                db_path,
                tuple(sorted({collection, *takeoff_resources, *dependencies})),
                lambda recorder: self._apply_condition_duplicate(
                    db_path,
                    bid_uid,
                    source_uids,
                    recorder,
                    reassign_takeoffs=reassign_takeoffs,
                    takeoff_ownership=takeoff_ownership,
                ),
            )
        except ConditionNumberOverflowError as exc:
            return WriteReloadResult([], failure_reason=str(exc), user_message=str(exc))
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            return WriteReloadResult([], failure_reason=str(exc))
        new_uids = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if not new_uids:
            return WriteReloadResult([], write_success=False, reload_success=False)
        return WriteReloadResult(
            list(new_uids),
            write_success=True,
            reload_success=self.reload_conditions_and_notify(
                db_path,
                bid_uid,
                [str(uid) for uid in new_uids],
                [],
                [ChangeOperation.CREATE],
            ),
        )

    def _condition_duplicate_reassignment_resources(
        self,
        bid_uid: str,
        source_uids: tuple[str, ...],
        assignment: ConditionTakeoffReassignment | None,
    ) -> tuple[tuple[ResourceRef, ...], tuple[ResourceRef, ...]]:
        if assignment is None:
            return (), ()
        if tuple(source_uids) != (assignment.condition_uid,):
            raise ValueError(
                PROJECT_WRITE_SERVICE_MESSAGE_REASSIGNMENT_REQUIRES_EXACTLY_THE_ORIGINAL_CONDITION
            )
        bid_value = int(bid_uid)
        return (
            tuple(
                ResourceRef("takeoff", uid, bid_value)
                for uid in assignment.takeoff_uids
            ),
            (
                ResourceRef("condition", assignment.condition_uid, bid_value),
                ResourceRef("page", assignment.page_uid, bid_value),
            ),
        )

    def _apply_condition_duplicate(
        self,
        database_id: str,
        bid_uid: str,
        source_uids: tuple[str, ...],
        recorder,
        *,
        target_changes: dict | None = None,
        reassign_takeoffs: ConditionTakeoffReassignment | None = None,
        takeoff_ownership: tuple[PlanTakeoffOwnership, ...] = (),
    ) -> tuple[str, ...]:
        takeoff_resources, _dependencies = (
            self._condition_duplicate_reassignment_resources(
                bid_uid, source_uids, reassign_takeoffs
            )
        )
        if reassign_takeoffs is not None:
            self._mutation_executor.verify_takeoff_reassignment(
                database_id, bid_uid, reassign_takeoffs
            )
        new_uids = tuple(
            str(uid)
            for uid in (
                self._duplicate_conditions.execute(database_id, bid_uid, source_uids)
                or ()
            )
        )
        if len(new_uids) != len(source_uids):
            raise RuntimeError(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_DUPLICATE_RETURNED_AN_INCOMPLETE
            )
        if target_changes:
            for new_uid in new_uids:
                updates = UpdateConditionDto()
                for field_name, value in target_changes.items():
                    updates.set(field_name, value)
                result = self._update_condition.execute(
                    database_id, bid_uid, new_uid, updates
                )
                if not result.success:
                    raise RuntimeError(
                        result.error
                        or PROJECT_WRITE_SERVICE_MESSAGE_THE_DUPLICATED_CONDITION_TARGET_UPDATE_WAS
                    )
        if reassign_takeoffs is not None:
            fields = self._apply_plan_property_payload(
                database_id,
                bid_uid,
                replace(
                    PlanPropertyPayload.from_updates(
                        "takeoff_condition",
                        [(uid, new_uids[0]) for uid in reassign_takeoffs.takeoff_uids],
                    ),
                    takeoff_ownership=takeoff_ownership,
                ),
                takeoff_resources,
            )
            for resource in takeoff_resources:
                recorder.record(resource, ChangeOperation.UPDATE, changed_fields=fields)
        for new_uid in new_uids:
            recorder.record(
                ResourceRef("condition", new_uid, int(bid_uid)), ChangeOperation.CREATE
            )
        if new_uids:
            recorder.record(
                ResourceRef("conditions_collection", bid_uid, int(bid_uid)),
                ChangeOperation.UPDATE,
            )
        return new_uids

    def duplicate_conditions_to_bid(
        self,
        db_path: str,
        source_bid_uid: str,
        destination_bid_uid: str,
        condition_uids: list,
        publish_database_refreshed_after_write: bool = True,
    ) -> dict:
        if self._bid_write_guard.blocks_active_locked_bid_write(
            db_path, destination_bid_uid
        ):
            return {}
        collection = ResourceRef(
            "conditions_collection", destination_bid_uid, int(destination_bid_uid)
        )

        def duplicate_to_bid(recorder):
            uid_map = self._duplicate_conditions.execute_to_bid(
                db_path, source_bid_uid, destination_bid_uid, condition_uids
            )
            for new_uid in uid_map.values():
                recorder.record(
                    ResourceRef("condition", str(new_uid), int(destination_bid_uid)),
                    ChangeOperation.CREATE,
                )
            if uid_map:
                recorder.record(collection, ChangeOperation.UPDATE)
            return uid_map

        mutation = self._execute_database_mutation(
            db_path, (collection,), duplicate_to_bid
        )
        uid_map = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else {}
        )
        if (
            uid_map
            and publish_database_refreshed_after_write
            and not self.reload_conditions_and_notify(
                db_path,
                destination_bid_uid,
                [str(uid) for uid in uid_map.values()],
                [],
                [ChangeOperation.CREATE],
            )
        ):
            return {}
        return uid_map

    def reload_conditions_and_notify(
        self,
        file_path: str,
        bid_uid: str,
        condition_uids: list[str],
        changed_fields: list[str],
        change_operations: list[ChangeOperation],
        *,
        invalidates_undo: bool = False,
        on_projected: Callable[[], None] | None = None,
    ) -> bool:
        operations = set(change_operations)
        family_only = bool(operations) and operations <= {
            ChangeOperation.UPDATE,
            ChangeOperation.REORDER,
        }
        family_only = family_only or (
            not operations
            and set(changed_fields)
            == {CollaborationResourceType.CONDITION_FOLDER.value}
        )
        bid_ref = BidRef(file_path, str(bid_uid))
        projected = False
        if family_only and self._project_data.get_current_bid_ref() == bid_ref:
            owner = self._project_data.get_bid(bid_ref)
            try:
                conditions, folders = self._condition_family_reader(
                    file_path, str(bid_uid)
                )
            except Exception:
                self.logger.warning(
                    "Condition-family refresh failed after save", exc_info=True
                )
                return False
            else:
                if (
                    owner is not None
                    and self._project_data.get_bid(bid_ref) is owner
                    and all(
                        str(takeoff.condition_uid) in conditions
                        for takeoff in self._project_data.get_all_takeoffs()
                    )
                ):
                    projected = self._project_data.replace_condition_family(
                        bid_ref, conditions, folders
                    )
            if not projected:
                if not self.reload_database(file_path):
                    return False
                if on_projected is not None:
                    on_projected()
                self._event_bus.publish(
                    AppEvents.DATABASE_REFRESHED,
                    file_path=file_path,
                    external_change=True,
                )
                return True
        if not projected and not self.reload_database(file_path):
            return False
        if on_projected is not None:
            on_projected()
        self._publish_conditions_changed(
            file_path,
            bid_uid,
            condition_uids,
            changed_fields,
            change_operations,
            invalidates_undo=invalidates_undo,
        )
        return True

    def _publish_conditions_changed(
        self,
        file_path: str,
        bid_uid: str,
        condition_uids: list[str],
        changed_fields: list[str],
        change_operations: list[ChangeOperation],
        *,
        invalidates_undo: bool = False,
    ) -> None:
        self._event_bus.publish(
            AppEvents.CONDITIONS_CHANGED,
            database_id=file_path,
            bid_uid=str(bid_uid),
            condition_uids=list(
                dict.fromkeys(str(uid) for uid in condition_uids if uid)
            ),
            changed_fields=sorted({str(field) for field in changed_fields if field}),
            change_operations=sorted(
                {
                    operation.value
                    for operation in change_operations
                    if isinstance(operation, ChangeOperation)
                }
            ),
            invalidates_undo=invalidates_undo,
            local_completion=True,
        )

    @staticmethod
    def _condition_elevation_signature(name: str) -> tuple[int, str]:
        parts = parse_elevation(str(name))
        return parts.type, parts.value.strip()

    def _condition_update_changed_fields(
        self,
        condition_uids: list[str],
        changes: dict,
    ) -> tuple[str, ...]:
        fields = {str(field) for field in changes}
        if "name" not in fields or {"z_value", "is_top"}.intersection(fields):
            return tuple(sorted(fields))
        conditions = self._project_data.get_bid_conditions()
        new_elevation = self._condition_elevation_signature(changes["name"])
        if any(
            condition_uid not in conditions
            or self._condition_elevation_signature(conditions[condition_uid].name)
            != new_elevation
            for condition_uid in condition_uids
        ):
            fields.update(("z_value", "is_top"))
        return tuple(sorted(fields))

    def update_condition(
        self,
        db_path: str,
        bid_uid: str,
        condition_uid: str,
        updates: UpdateConditionDto,
        publish_database_refreshed_after_write: bool = True,
    ) -> UpdateConditionResultDto:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return UpdateConditionResultDto(success=False, error=BID_LOCKED_MESSAGE)
        resource = ResourceRef("condition", condition_uid, int(bid_uid))
        changes = updates.get_changes()
        changed_fields = self._condition_update_changed_fields([condition_uid], changes)

        def update(recorder):
            result = self._update_condition.execute(
                db_path, bid_uid, condition_uid, updates
            )
            if result.success:
                recorder.record(
                    resource,
                    ChangeOperation.UPDATE,
                    changed_fields=changed_fields,
                )
            return result

        mutation = self._execute_edit_mutation(db_path, (resource,), update)
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or mutation.value is None
        ):
            error = (
                mutation.conflict.reason
                if mutation.conflict is not None
                else PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_UPDATE_COULD_NOT_BE
            )
            return UpdateConditionResultDto(
                success=False,
                error=error,
            )
        result = mutation.value
        if (
            result.success
            and publish_database_refreshed_after_write
            and not self.reload_conditions_and_notify(
                db_path,
                bid_uid,
                [condition_uid],
                list(changed_fields),
                [ChangeOperation.UPDATE],
            )
        ):
            result.success = False
            result.error = PROJECT_WRITE_SERVICE_MESSAGE_DATABASE_RELOAD_FAILED_AFTER_SAVING_CONDITION
        return result

    def renumber_conditions(
        self, db_path: str, bid_uid: str, ordered_condition_uids: list[str]
    ) -> bool:
        return self.renumber_conditions_result(
            db_path, bid_uid, ordered_condition_uids
        ).success

    def renumber_conditions_result(
        self, db_path: str, bid_uid: str, ordered_condition_uids: list[str]
    ) -> WriteReloadResult:
        if not ordered_condition_uids:
            return WriteReloadResult(True, write_success=True, reload_success=True)
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        collection = ResourceRef("conditions_collection", bid_uid, int(bid_uid))

        def reorder(recorder):
            success = self._renumber_conditions.execute(
                db_path, bid_uid, ordered_condition_uids
            )
            if success:
                recorder.record(collection, ChangeOperation.REORDER)
            return success

        try:
            mutation = self._execute_edit_mutation(db_path, (collection,), reorder)
        except ConditionNumberOverflowError as exc:
            return WriteReloadResult(
                None, failure_reason=str(exc), user_message=str(exc)
            )
        success = bool(
            mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            and mutation.value
        )
        if not success:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return WriteReloadResult(
            True,
            write_success=True,
            reload_success=self.reload_conditions_and_notify(
                db_path,
                bid_uid,
                ordered_condition_uids,
                ["ref_no"],
                [ChangeOperation.REORDER],
            ),
        )

    def set_takeoff_curve(
        self,
        db_path: str,
        takeoff_uid: str,
        position: list[float],
        curve: int,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resource = ResourceRef(
            "takeoff", takeoff_uid, self._active_bid_uid_for(db_path)
        )
        success = self._execute_boolean_edit(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._set_takeoff_curve.execute(
                db_path, takeoff_uid, position, curve
            ),
            ("position", "curve"),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def save_takeoff_positions(
        self,
        db_path: str,
        positions: list[tuple[str, list[float]]],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resources = tuple(
            ResourceRef("takeoff", str(uid), self._active_bid_uid_for(db_path))
            for uid, _position in positions
        )
        page_scales = self._shown_item_scales(
            db_path, self._active_bid_uid_for(db_path), (positions, ())
        )

        def save() -> bool:
            scales = self._stored_position_scales(
                db_path,
                page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE,
            )
            return self._save_takeoff_positions.execute(
                db_path,
                [(uid, scales.takeoff(uid, position)) for uid, position in positions],
            )

        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.UPDATE,
            save,
            ("position",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def save_takeoff_rotations(
        self,
        db_path: str,
        rotations: list[tuple[str, float]],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resources = tuple(
            ResourceRef("takeoff", str(uid), self._active_bid_uid_for(db_path))
            for uid, _rotation in rotations
        )
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.UPDATE,
            lambda: self._save_takeoff_rotations.execute(db_path, rotations),
            ("rotation",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def save_takeoff_text_properties(
        self,
        db_path: str,
        updates: list[tuple[str, dict]],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resources = tuple(
            ResourceRef("takeoff", str(uid), self._active_bid_uid_for(db_path))
            for uid, _properties in updates
        )
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.UPDATE,
            lambda: self._save_takeoff_text_properties.execute(db_path, updates),
            ("text_properties",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def save_takeoffs_area(
        self,
        db_path: str,
        takeoff_uids: list[str],
        area_uid: str,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        return self._save_takeoffs_assignment(
            self._save_takeoffs_area,
            db_path,
            takeoff_uids,
            area_uid,
            publish_database_refreshed_after_write,
        )

    def save_takeoffs_condition(
        self,
        db_path: str,
        takeoff_uids: list[str],
        condition_uid: str,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        if takeoff_uids and not self._can_reassign_takeoffs_condition(
            db_path, takeoff_uids, condition_uid
        ):
            return False
        resources = tuple(
            ResourceRef("takeoff", str(uid), self._active_bid_uid_for(db_path))
            for uid in takeoff_uids
        )
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.UPDATE,
            lambda: self._save_takeoffs_condition.execute(
                db_path, takeoff_uids, condition_uid
            ),
            ("condition",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def _can_reassign_takeoffs_condition(
        self,
        db_path: str,
        takeoff_uids: list[str],
        condition_uid: str,
    ) -> bool:
        bid_ref = self._project_data.get_current_bid_ref()
        if bid_ref is None or normalize_path(db_path) != normalize_path(
            bid_ref.file_path
        ):
            self.logger.warning(
                "Cannot reassign takeoffs outside the active bid: %s", db_path
            )
            return False
        takeoffs_by_uid = {
            str(takeoff.uid): takeoff
            for takeoff in self._project_data.get_all_takeoffs()
        }
        selected_takeoffs = []
        for uid in takeoff_uids:
            takeoff = takeoffs_by_uid.get(str(uid))
            if takeoff is None:
                self.logger.warning(
                    "Cannot reassign unknown takeoff %s in %s", uid, db_path
                )
                return False
            selected_takeoffs.append(takeoff)
        if not takeoffs_can_reassign_to_condition(
            selected_takeoffs,
            self._project_data.get_bid_conditions(),
            str(condition_uid),
        ):
            self.logger.warning(
                "Rejected incompatible takeoff condition reassignment to %s",
                condition_uid,
            )
            return False
        return True

    def _save_takeoffs_assignment(
        self,
        use_case,
        db_path: str,
        takeoff_uids: list[str],
        target_uid: str,
        publish_database_refreshed_after_write: bool,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resources = tuple(
            ResourceRef("takeoff", str(uid), self._active_bid_uid_for(db_path))
            for uid in takeoff_uids
        )
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.UPDATE,
            lambda: use_case.execute(db_path, takeoff_uids, target_uid),
            ("assignment",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def set_takeoffs_negative(
        self,
        db_path: str,
        takeoff_uids: list[str],
        is_negative: bool,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resources = tuple(
            ResourceRef("takeoff", str(uid), self._active_bid_uid_for(db_path))
            for uid in takeoff_uids
        )
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.UPDATE,
            lambda: self._set_takeoffs_negative.execute(
                db_path, takeoff_uids, is_negative
            ),
            ("negative",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def insert_takeoffs(
        self,
        db_path: str,
        bid_uid: str,
        takeoff_specs: list[InsertTakeoffSpec],
        publish_database_refreshed_after_write: bool = True,
        *,
        consistency_resources: tuple[ResourceRef, ...] = (),
    ) -> list[str]:
        result = self.insert_takeoffs_result(
            db_path,
            bid_uid,
            takeoff_specs,
            publish_database_refreshed_after_write,
            consistency_resources=consistency_resources,
        )
        return list(result.value or ()) if result.success else []

    def insert_takeoffs_result(
        self,
        db_path: str,
        bid_uid: str,
        takeoff_specs: list[InsertTakeoffSpec],
        publish_database_refreshed_after_write: bool = True,
        *,
        consistency_resources: tuple[ResourceRef, ...] = (),
    ) -> WriteReloadResult:
        if not takeoff_specs:
            return WriteReloadResult(
                [],
                write_success=True,
                reload_success=True,
            )
        try:
            mutation = self._insert_takeoffs_mutation(
                db_path,
                bid_uid,
                takeoff_specs,
                consistency_resources=consistency_resources,
            )
        except _StoredScaleRefusedError as error:
            self._log_refused_scale(
                (ResourceRef("takeoffs_collection", bid_uid, int(bid_uid)),), error
            )
            return WriteReloadResult([], failure_reason=str(error))
        if mutation.outcome_status != MutationOutcomeStatus.COMMITTED:
            return WriteReloadResult(
                [],
                write_success=False,
                reload_success=False,
                failure_reason=mutation.failure_reason,
            )
        new_uids = list(mutation.value or ())
        reload_success = (
            self.reload_and_notify(db_path)
            if new_uids and publish_database_refreshed_after_write
            else True
        )
        return WriteReloadResult(
            new_uids,
            write_success=True,
            reload_success=reload_success,
        )

    def _insert_takeoffs_mutation(
        self,
        db_path: str,
        bid_uid: str,
        takeoff_specs: list[InsertTakeoffSpec],
        *,
        consistency_resources: tuple[ResourceRef, ...] = (),
        publish_conflict_event: bool = True,
        operation_id: str = "",
        request_hash: str = "",
        page_scales: tuple[PagePositionScale, ...] | None = None,
    ) -> DatabaseMutationResult[list[str]]:
        operation_id = operation_id or str(uuid.uuid4())
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return DatabaseMutationResult(
                operation_id=operation_id,
                outcome_status=MutationOutcomeStatus.REJECTED,
                rejection_reason=MutationRejectionReason.BID_LOCKED,
            )
        collection = ResourceRef("takeoffs_collection", bid_uid, int(bid_uid))
        if page_scales is None:
            page_scales = self._shown_page_scales(
                db_path, bid_uid, (spec.page_uid for spec in takeoff_specs)
            )

        def insert(recorder):
            scales = self._stored_position_scales(
                db_path,
                page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT,
            )
            new_uids = self._insert_takeoffs.execute(
                db_path, bid_uid, scales.takeoff_specs(takeoff_specs)
            )
            normalized_uids = [str(uid) for uid in (new_uids or ()) if uid is not None]
            if (
                len(normalized_uids) != len(takeoff_specs)
                or any(not uid for uid in normalized_uids)
                or len(set(normalized_uids)) != len(normalized_uids)
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_INSERTION_RETURNED_AN_INCOMPLETE
                )
            for new_uid in new_uids:
                recorder.record(
                    ResourceRef("takeoff", str(new_uid), int(bid_uid)),
                    ChangeOperation.CREATE,
                )
            if new_uids:
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uids

        mutation_resources, existing = _dependency_checks(
            (collection,), consistency_resources, _PLACEMENT_VALUE_DEPENDENCIES
        )
        return self._execute_edit_mutation(
            db_path,
            mutation_resources,
            insert,
            operation_id=operation_id,
            mutation_type=CollaborationMutationType.TAKEOFF_PLACEMENT.value,
            request_hash=request_hash,
            publish_conflict_event=publish_conflict_event,
            guards=MutationGuards(
                required_existing=existing, own_resources=(collection,)
            ),
        )

    def uses_sql_collaboration_mutations(self, database_id: str) -> bool:
        return self._sql_collaboration_provider().uses_sql_collaboration(database_id)

    def cancel_queued_sql_mutation(self, database_id: str, operation_id: str) -> bool:
        return self._sql_collaboration_provider().cancel_queued_mutation(
            database_id, operation_id
        )

    def request_plan_edit_lease(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        dependency_resources: tuple[ResourceRef, ...],
        callback: Callable[[EditLeaseResult], None],
        *,
        operation_id: str,
        owning_surface: str,
    ) -> None:
        self._sql_collaboration_provider().request_local_edit(
            database_id,
            resources,
            callback,
            dependency_resources=dependency_resources,
            operation_id=operation_id,
            owning_surface=owning_surface,
        )

    def end_plan_edit_lease(self, handle: EditLeaseHandle) -> None:
        self._sql_collaboration_provider().end_edit_lease(handle)

    def queue_takeoff_placement(
        self,
        database_id: str,
        bid_uid: str,
        takeoff_specs: list[InsertTakeoffSpec],
        operation_id: str,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        if not takeoff_specs:
            raise queued_takeoff_placement_requires()
        takeoff_specs = deepcopy(takeoff_specs)
        bid_value = int(bid_uid)
        page_scales = self._shown_page_scales(
            database_id,
            bid_uid,
            (spec.page_uid for spec in takeoff_specs),
        )
        collection = ResourceRef("takeoffs_collection", bid_uid, bid_value)
        dependencies = tuple(
            sorted(
                {
                    ResourceRef("page", str(spec.page_uid), bid_value)
                    for spec in takeoff_specs
                }.union(
                    {
                        ResourceRef("condition", str(spec.condition_uid), bid_value)
                        for spec in takeoff_specs
                    }
                )
                .union(
                    {
                        ResourceRef("area", str(spec.area_uid), bid_value)
                        for spec in takeoff_specs
                        if not is_unassigned_area_uid(spec.area_uid)
                    }
                )
                .union(
                    {
                        ResourceRef("takeoff", str(spec.parent_uid), bid_value)
                        for spec in takeoff_specs
                        if spec.parent_uid not in (None, "", 0, "0")
                    }
                )
            )
        )

        def execute() -> MutationExecutionResult:
            mutation = self._insert_takeoffs_mutation(
                database_id,
                bid_uid,
                takeoff_specs,
                consistency_resources=dependencies,
                publish_conflict_event=False,
                operation_id=request.operation_id,
                request_hash=request.request_hash,
                page_scales=page_scales,
            )
            created_resource_ids = (
                tuple(mutation.value or ())
                if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                else ()
            )
            return MutationExecutionResult(
                outcome_status=mutation.outcome_status,
                created_resource_ids=created_resource_ids,
                authoritative_result=(
                    AuthoritativeMutationResult(
                        created_uid_maps=(
                            (
                                "takeoffs",
                                tuple(
                                    (
                                        str(index),
                                        str(uid),
                                    )
                                    for index, uid in enumerate(created_resource_ids)
                                ),
                            ),
                        ),
                        affected_page_uids=tuple(
                            dict.fromkeys(str(spec.page_uid) for spec in takeoff_specs)
                        ),
                        affected_condition_uids=tuple(
                            dict.fromkeys(
                                str(spec.condition_uid) for spec in takeoff_specs
                            )
                        ),
                        affected_families=("takeoffs",),
                    )
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else None
                ),
                message=(
                    mutation.conflict.reason
                    if mutation.conflict is not None
                    else (
                        ""
                        if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                        else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT
                    )
                ),
                conflict=mutation.conflict,
                commit_attempted=mutation.commit_attempted,
                consumed_lock_tokens=mutation.consumed_lock_tokens,
                created_locks=mutation.created_locks,
                rejection_reason=mutation.rejection_reason,
            )

        request = QueuedMutationRequest(
            database_id=database_id,
            operation_id=operation_id,
            mutation_type=CollaborationMutationType.TAKEOFF_PLACEMENT,
            owning_surface="main-plan",
            resources=(collection,),
            dependency_resources=dependencies,
            bid_uid=bid_value,
            page_uid=(str(takeoff_specs[0].page_uid) if takeoff_specs else ""),
            payload=tuple(takeoff_specs),
        )

        def validate_result(result: MutationExecutionResult) -> str:
            if len(result.created_resource_ids) == len(takeoff_specs):
                return ""
            return PROJECT_WRITE_SERVICE_MESSAGE_THE_SQL_MUTATION_RETURNED_AN_INCOMPLETE

        return self._sql_collaboration_provider().queue_request(
            request,
            execute,
            callback,
            result_validator=validate_result,
        )

    def queue_plan_items_delete(
        self,
        database_id: str,
        bid_uid: str,
        takeoff_uids: list[str],
        annotations: list[tuple[str, str]],
        callback: Callable[[QueuedMutationResult], None],
        *,
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        owning_surface: str = "main-plan",
        replay: _ReplayedWrite | None = None,
    ) -> int:
        return self._queue_plan_items_delete(
            database_id,
            bid_uid,
            takeoff_uids,
            annotations,
            callback,
            page_uids=page_uids,
            dependency_resources=dependency_resources,
            owning_surface=owning_surface,
            replay=replay,
        )

    def queue_cancelled_placement_cleanup_delete(
        self,
        database_id: str,
        bid_uid: str,
        takeoff_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
        *,
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
    ) -> int:
        return self._queue_plan_items_delete(
            database_id,
            bid_uid,
            takeoff_uids,
            [],
            callback,
            page_uids=page_uids,
            dependency_resources=dependency_resources,
            bid_lock_exempt=True,
        )

    def _annotations_linked_to(
        self, database_id: str, bid_uid: int, takeoff_uids: tuple[str, ...]
    ) -> set[ResourceRef]:
        if not takeoff_uids or self._active_bid_uid_for(database_id) != bid_uid:
            return set()
        deleted = {str(uid) for uid in takeoff_uids}
        return {
            ResourceRef("annotation", f"{item.annotation_type}/{item.uid}", bid_uid)
            for item in self._project_data.get_all_annotations()
            if any(
                str(item.properties.get(name)) in deleted
                for name in _TAKEOFF_LINK_PROPERTIES
            )
        }

    def _queue_plan_items_delete(
        self,
        database_id: str,
        bid_uid: str,
        takeoff_uids: list[str],
        annotations: list[tuple[str, str]],
        callback: Callable[[QueuedMutationResult], None],
        *,
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        owning_surface: str = "main-plan",
        bid_lock_exempt: bool = False,
        replay: _ReplayedWrite | None = None,
    ) -> int:
        if not bid_lock_exempt:
            self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        payload = PlanItemsDeletePayload(
            takeoff_uids=tuple(takeoff_uids),
            annotations=tuple(annotations),
        )
        resources = tuple(
            sorted(
                {
                    *(
                        ResourceRef("takeoff", uid, bid_value)
                        for uid in payload.takeoff_uids
                    ),
                    *(
                        ResourceRef(
                            "annotation",
                            f"{annotation_type}/{uid}",
                            bid_value,
                        )
                        for uid, annotation_type in payload.annotations
                    ),
                }
            )
        )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids if uid),
        }
        if payload.takeoff_uids:
            dependencies.add(
                ResourceRef("takeoffs_collection", str(bid_uid), bid_value)
            )
        if payload.takeoff_uids or payload.annotations:
            dependencies.add(
                ResourceRef("annotations_collection", str(bid_uid), bid_value)
            )
        linked = self._annotations_linked_to(
            database_id, bid_value, payload.takeoff_uids
        ).difference(resources)
        checked_resources, existing = _dependency_checks(
            resources,
            (item for item in dependencies if item.resource_type != "annotation"),
            (
                _TAKEOFF_DELETE_VALUE_DEPENDENCIES
                if payload.takeoff_uids
                else frozenset()
            ),
        )
        operation_id = replay.operation_id if replay else str(uuid.uuid4())
        request = QueuedMutationRequest(
            database_id=database_id,
            operation_id=operation_id,
            mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE,
            owning_surface=owning_surface,
            resources=resources,
            dependency_resources=tuple(sorted(dependencies | linked)),
            bid_uid=bid_value,
            page_uid=page_uids[0] if len(page_uids) == 1 else "",
            payload=payload,
        )

        def execute() -> MutationExecutionResult:
            def delete(recorder):
                self._mutation_executor.verify_plan_items_exist(
                    database_id,
                    str(bid_uid),
                    payload.takeoff_uids,
                    payload.annotations,
                )
                removed = self._delete_takeoffs.removed_rows(
                    database_id, list(payload.takeoff_uids)
                )
                if payload.annotations and not self._delete_annotations.execute(
                    database_id,
                    list(payload.annotations),
                ):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_ANNOTATION_DELETION_WAS_INCOMPLETE
                    )
                if payload.takeoff_uids and not self._delete_takeoffs.execute(
                    database_id,
                    list(payload.takeoff_uids),
                ):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_DELETION_WAS_INCOMPLETE
                    )
                for resource in resources:
                    recorder.record(resource, ChangeOperation.DELETE)
                for dependency in dependencies:
                    if dependency.resource_type.endswith("_collection"):
                        recorder.record(dependency, ChangeOperation.UPDATE)
                return removed.as_value()

            mutation = self._execute_database_mutation(
                database_id,
                checked_resources,
                delete,
                operation_id=request.operation_id,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                publish_conflict_event=False,
                bid_lock_exempt=bid_lock_exempt,
                guards=MutationGuards(
                    required_existing=existing,
                    captured_versions=replay.expected_versions if replay else (),
                ),
            )
            return MutationExecutionResult(
                outcome_status=mutation.outcome_status,
                authoritative_result=(
                    AuthoritativeMutationResult(
                        deleted_resources=resources,
                        removed_takeoff_rows=RemovedTakeoffRows.from_value(
                            mutation.value
                        ),
                        affected_page_uids=tuple(page_uids),
                        affected_families=tuple(
                            family
                            for family, present in (
                                ("takeoffs", bool(payload.takeoff_uids)),
                                ("annotations", bool(payload.annotations)),
                            )
                            if present
                        ),
                    )
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else None
                ),
                message=(
                    mutation.conflict.reason
                    if mutation.conflict is not None
                    else (
                        ""
                        if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                        else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_DELETION
                    )
                ),
                conflict=mutation.conflict,
                commit_attempted=mutation.commit_attempted,
                consumed_lock_tokens=mutation.consumed_lock_tokens,
                rejection_reason=mutation.rejection_reason,
            )

        return self._sql_collaboration_provider().queue_request(
            request,
            execute,
            callback,
        )

    @staticmethod
    def _active_bid_locked_rejection(message: str) -> MutationExecutionResult:
        return MutationExecutionResult(
            outcome_status=MutationOutcomeStatus.REJECTED,
            message=message,
        )

    def execute_plan_items_delete_local(
        self,
        database_id: str,
        bid_uid: str,
        takeoff_uids: list[str],
        annotations: list[tuple[str, str]],
        *,
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        publish_database_refreshed_after_write: bool = True,
    ) -> MutationExecutionResult:
        if self.uses_sql_collaboration_mutations(database_id):
            raise sql_plan_item_deletion_must_use()
        if self._bid_write_guard.blocks_active_locked_bid_write(
            database_id, str(bid_uid)
        ):
            return self._active_bid_locked_rejection(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_DELETION
            )
        bid_value = int(bid_uid)
        payload = PlanItemsDeletePayload(
            takeoff_uids=tuple(takeoff_uids),
            annotations=tuple(annotations),
        )
        resources = tuple(
            sorted(
                {
                    *(
                        ResourceRef("takeoff", uid, bid_value)
                        for uid in payload.takeoff_uids
                    ),
                    *(
                        ResourceRef(
                            "annotation",
                            f"{annotation_type}/{uid}",
                            bid_value,
                        )
                        for uid, annotation_type in payload.annotations
                    ),
                }
            )
        )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids if uid),
        }
        if payload.takeoff_uids:
            dependencies.add(
                ResourceRef("takeoffs_collection", str(bid_uid), bid_value)
            )
        if payload.takeoff_uids or payload.annotations:
            dependencies.add(
                ResourceRef("annotations_collection", str(bid_uid), bid_value)
            )
        checked_resources, existing = _dependency_checks(
            resources,
            dependencies,
            (
                _TAKEOFF_DELETE_VALUE_DEPENDENCIES
                if payload.takeoff_uids
                else frozenset()
            ),
        )

        def delete(recorder):
            removed = self._delete_takeoffs.removed_rows(
                database_id, list(payload.takeoff_uids)
            )
            if payload.annotations and not self._delete_annotations.execute(
                database_id,
                list(payload.annotations),
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_ANNOTATION_DELETION_WAS_INCOMPLETE
                )
            if payload.takeoff_uids and not self._delete_takeoffs.execute(
                database_id,
                list(payload.takeoff_uids),
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_DELETION_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.DELETE)
            for dependency in dependencies:
                if dependency.resource_type.endswith("_collection"):
                    recorder.record(dependency, ChangeOperation.UPDATE)
            return removed.as_value()

        try:
            mutation = self._execute_edit_mutation(
                database_id,
                checked_resources,
                delete,
                mutation_type=CollaborationMutationType.PLAN_ITEMS_DELETE.value,
                publish_conflict_event=False,
                guards=MutationGuards(required_existing=existing),
            )
        except (RuntimeError, ValueError) as exc:
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=str(exc),
            )
        authoritative = (
            AuthoritativeMutationResult(
                deleted_resources=resources,
                removed_takeoff_rows=RemovedTakeoffRows.from_value(mutation.value),
                affected_page_uids=tuple(page_uids),
                affected_families=tuple(
                    family
                    for family, present in (
                        ("takeoffs", bool(payload.takeoff_uids)),
                        ("annotations", bool(payload.annotations)),
                    )
                    if present
                ),
            )
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if (
            authoritative is not None
            and publish_database_refreshed_after_write
            and not self.reload_and_notify(database_id)
        ):
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                authoritative_result=authoritative,
                message=(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DELETION_COMMITTED_BUT_THE_LOCAL
                ),
                commit_attempted=True,
            )
        return MutationExecutionResult(
            outcome_status=mutation.outcome_status,
            authoritative_result=authoritative,
            message=(
                mutation.conflict.reason
                if mutation.conflict is not None
                else (
                    ""
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_DELETION
                )
            ),
            conflict=mutation.conflict,
            commit_attempted=mutation.commit_attempted,
            consumed_lock_tokens=mutation.consumed_lock_tokens,
            rejection_reason=mutation.rejection_reason,
        )

    def execute_plan_geometry_local(
        self,
        database_id: str,
        bid_uid: str,
        *,
        takeoff_positions: list[tuple[str, list[float]]] = (),
        takeoff_rotations: list[tuple[str, float]] = (),
        annotation_positions: list[tuple[str, str, list[float]]] = (),
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        publish_database_refreshed_after_write: bool = True,
    ) -> MutationExecutionResult:
        if self.uses_sql_collaboration_mutations(database_id):
            raise sql_plan_geometry_must_use()
        if self._bid_write_guard.blocks_active_locked_bid_write(
            database_id, str(bid_uid)
        ):
            return self._active_bid_locked_rejection(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE
            )
        bid_value = int(bid_uid)
        payload = PlanGeometryPayload(
            takeoff_positions=tuple(
                (str(uid), tuple(float(value) for value in position))
                for uid, position in takeoff_positions
            ),
            takeoff_rotations=tuple(
                (str(uid), float(rotation)) for uid, rotation in takeoff_rotations
            ),
            annotation_positions=tuple(
                (
                    str(uid),
                    str(annotation_type),
                    tuple(float(value) for value in position),
                )
                for uid, annotation_type, position in annotation_positions
            ),
            page_scales=self._shown_item_scales(
                database_id,
                bid_uid,
                (takeoff_positions, annotation_positions),
                page_uids,
            ),
        )
        resources = tuple(
            sorted(
                {
                    *(
                        ResourceRef("takeoff", uid, bid_value)
                        for uid, _position in payload.takeoff_positions
                    ),
                    *(
                        ResourceRef("takeoff", uid, bid_value)
                        for uid, _rotation in payload.takeoff_rotations
                    ),
                    *(
                        ResourceRef(
                            "annotation",
                            f"{annotation_type}/{uid}",
                            bid_value,
                        )
                        for uid, annotation_type, _position in (
                            payload.annotation_positions
                        )
                    ),
                }
            )
        )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids if uid),
        }

        def save(recorder):
            self._mutation_executor.verify_plan_items_exist(
                database_id,
                str(bid_uid),
                tuple(
                    dict.fromkeys(
                        [
                            *(uid for uid, _position in payload.takeoff_positions),
                            *(uid for uid, _rotation in payload.takeoff_rotations),
                        ]
                    )
                ),
                tuple(
                    (uid, annotation_type)
                    for uid, annotation_type, _position in (
                        payload.annotation_positions
                    )
                ),
            )
            scales = self._stored_position_scales(
                database_id,
                payload.page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE,
            )
            if payload.takeoff_positions and not self._save_takeoff_positions.execute(
                database_id,
                [
                    (uid, scales.takeoff(uid, position))
                    for uid, position in payload.takeoff_positions
                ],
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_POSITION_UPDATE_WAS_INCOMPLETE
                )
            if payload.takeoff_rotations and not self._save_takeoff_rotations.execute(
                database_id,
                list(payload.takeoff_rotations),
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_ROTATION_UPDATE_WAS_INCOMPLETE
                )
            if (
                payload.annotation_positions
                and not self._save_annotation_positions.execute(
                    database_id,
                    [
                        (
                            uid,
                            annotation_type,
                            scales.annotation(uid, annotation_type, position),
                        )
                        for uid, annotation_type, position in (
                            payload.annotation_positions
                        )
                    ],
                )
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_ANNOTATION_POSITION_UPDATE_WAS_INCOMPLETE
                )
            position_resources = {
                ResourceRef("takeoff", uid, bid_value)
                for uid, _position in payload.takeoff_positions
            }.union(
                ResourceRef(
                    "annotation",
                    f"{annotation_type}/{uid}",
                    bid_value,
                )
                for uid, annotation_type, _position in payload.annotation_positions
            )
            rotation_resources = {
                ResourceRef("takeoff", uid, bid_value)
                for uid, _rotation in payload.takeoff_rotations
            }
            for resource in sorted(position_resources.union(rotation_resources)):
                changed_fields = []
                if resource in position_resources:
                    changed_fields.append("position")
                if resource in rotation_resources:
                    changed_fields.append("rotation")
                recorder.record(
                    resource,
                    ChangeOperation.UPDATE,
                    changed_fields=tuple(changed_fields),
                )
            return True

        try:
            checked_resources, existing = _dependency_checks(
                resources, dependencies, _PLAN_ITEM_VALUE_DEPENDENCIES
            )
            mutation = self._execute_edit_mutation(
                database_id,
                checked_resources,
                save,
                mutation_type=CollaborationMutationType.PLAN_GEOMETRY.value,
                publish_conflict_event=False,
                guards=MutationGuards(required_existing=existing),
            )
        except (RuntimeError, ValueError) as exc:
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=str(exc),
            )
        authoritative = (
            AuthoritativeMutationResult(
                updated_resources=resources,
                affected_page_uids=tuple(page_uids),
                affected_families=tuple(
                    family
                    for family, present in (
                        (
                            "takeoffs",
                            bool(
                                payload.takeoff_positions or payload.takeoff_rotations
                            ),
                        ),
                        ("annotations", bool(payload.annotation_positions)),
                    )
                    if present
                ),
            )
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if (
            authoritative is not None
            and publish_database_refreshed_after_write
            and not self.reload_and_notify(database_id)
        ):
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                authoritative_result=authoritative,
                message=(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_GEOMETRY_UPDATE_COMMITTED_BUT_THE
                ),
                commit_attempted=True,
            )
        return MutationExecutionResult(
            outcome_status=mutation.outcome_status,
            authoritative_result=authoritative,
            message=(
                mutation.conflict.reason
                if mutation.conflict is not None
                else (
                    ""
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE
                )
            ),
            conflict=mutation.conflict,
            commit_attempted=mutation.commit_attempted,
            consumed_lock_tokens=mutation.consumed_lock_tokens,
            rejection_reason=mutation.rejection_reason,
        )

    def queue_plan_geometry(
        self,
        database_id: str,
        bid_uid: str,
        callback: Callable[[QueuedMutationResult], None],
        *,
        takeoff_positions: list[tuple[str, list[float]]] = (),
        takeoff_rotations: list[tuple[str, float]] = (),
        annotation_positions: list[tuple[str, str, list[float]]] = (),
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        owning_surface: str = "main-plan",
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        return self._queue_plan_geometry(
            database_id,
            bid_uid,
            callback,
            (takeoff_positions, takeoff_rotations, annotation_positions),
            page_uids=page_uids,
            dependency_resources=dependency_resources,
            owning_surface=owning_surface,
            edit_lease_handle=edit_lease_handle,
        )

    def _queue_plan_geometry(
        self,
        database_id: str,
        bid_uid: str,
        callback: Callable[[QueuedMutationResult], None],
        positions: tuple[list, list, list],
        *,
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        owning_surface: str = "main-plan",
        edit_lease_handle: EditLeaseHandle | None = None,
        replay: _ReplayedWrite | None = None,
    ) -> int:
        takeoff_positions, takeoff_rotations, annotation_positions = positions
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        payload = PlanGeometryPayload(
            takeoff_positions=tuple(
                (str(uid), tuple(float(value) for value in position))
                for uid, position in takeoff_positions
            ),
            takeoff_rotations=tuple(
                (str(uid), float(rotation)) for uid, rotation in takeoff_rotations
            ),
            annotation_positions=tuple(
                (
                    str(uid),
                    str(annotation_type),
                    tuple(float(value) for value in position),
                )
                for uid, annotation_type, position in annotation_positions
            ),
            page_scales=(
                replay.page_scales
                if replay
                else self._shown_item_scales(
                    database_id,
                    bid_uid,
                    (takeoff_positions, annotation_positions),
                    page_uids,
                )
            ),
        )
        resources = tuple(
            sorted(
                {
                    *(
                        ResourceRef("takeoff", uid, bid_value)
                        for uid, _position in payload.takeoff_positions
                    ),
                    *(
                        ResourceRef("takeoff", uid, bid_value)
                        for uid, _rotation in payload.takeoff_rotations
                    ),
                    *(
                        ResourceRef(
                            "annotation",
                            f"{annotation_type}/{uid}",
                            bid_value,
                        )
                        for uid, annotation_type, _position in (
                            payload.annotation_positions
                        )
                    ),
                }
            )
        )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids if uid),
            *_scaled_pages(payload.page_scales, bid_value),
        }
        request = QueuedMutationRequest(
            database_id=database_id,
            operation_id=replay.operation_id if replay else str(uuid.uuid4()),
            mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
            owning_surface=owning_surface,
            resources=resources,
            dependency_resources=tuple(sorted(dependencies)),
            bid_uid=bid_value,
            page_uid=page_uids[0] if len(page_uids) == 1 else "",
            payload=payload,
            edit_lease_handle=edit_lease_handle,
        )

        def execute() -> MutationExecutionResult:
            def save(recorder):
                self._mutation_executor.verify_plan_items_exist(
                    database_id,
                    str(bid_uid),
                    tuple(
                        dict.fromkeys(
                            [
                                *(uid for uid, _position in payload.takeoff_positions),
                                *(uid for uid, _rotation in payload.takeoff_rotations),
                            ]
                        )
                    ),
                    tuple(
                        (uid, annotation_type)
                        for uid, annotation_type, _position in (
                            payload.annotation_positions
                        )
                    ),
                )
                scales = self._stored_position_scales(
                    database_id,
                    payload.page_scales,
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE,
                )
                if (
                    payload.takeoff_positions
                    and not self._save_takeoff_positions.execute(
                        database_id,
                        [
                            (uid, scales.takeoff(uid, position))
                            for uid, position in payload.takeoff_positions
                        ],
                    )
                ):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_POSITION_UPDATE_WAS_INCOMPLETE
                    )
                if (
                    payload.takeoff_rotations
                    and not self._save_takeoff_rotations.execute(
                        database_id,
                        list(payload.takeoff_rotations),
                    )
                ):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_TAKEOFF_ROTATION_UPDATE_WAS_INCOMPLETE
                    )
                if (
                    payload.annotation_positions
                    and not self._save_annotation_positions.execute(
                        database_id,
                        [
                            (
                                uid,
                                annotation_type,
                                scales.annotation(uid, annotation_type, position),
                            )
                            for uid, annotation_type, position in (
                                payload.annotation_positions
                            )
                        ],
                    )
                ):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_ANNOTATION_POSITION_UPDATE_WAS_INCOMPLETE
                    )
                position_resources = {
                    ResourceRef("takeoff", uid, bid_value)
                    for uid, _position in payload.takeoff_positions
                }.union(
                    ResourceRef(
                        "annotation",
                        f"{annotation_type}/{uid}",
                        bid_value,
                    )
                    for uid, annotation_type, _position in (
                        payload.annotation_positions
                    )
                )
                rotation_resources = {
                    ResourceRef("takeoff", uid, bid_value)
                    for uid, _rotation in payload.takeoff_rotations
                }
                for resource in sorted(position_resources.union(rotation_resources)):
                    changed_fields = []
                    if resource in position_resources:
                        changed_fields.append("position")
                    if resource in rotation_resources:
                        changed_fields.append("rotation")
                    recorder.record(
                        resource,
                        ChangeOperation.UPDATE,
                        changed_fields=tuple(changed_fields),
                    )
                return True

            checked_resources, existing = _dependency_checks(
                resources, dependencies, _PLAN_ITEM_VALUE_DEPENDENCIES
            )
            mutation = self._execute_database_mutation(
                database_id,
                checked_resources,
                save,
                operation_id=request.operation_id,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                publish_conflict_event=False,
                guards=MutationGuards(
                    required_existing=existing,
                    captured_versions=replay.expected_versions if replay else (),
                ),
            )
            return MutationExecutionResult(
                outcome_status=mutation.outcome_status,
                authoritative_result=(
                    AuthoritativeMutationResult(
                        updated_resources=resources,
                        affected_page_uids=tuple(page_uids),
                        affected_families=tuple(
                            family
                            for family, present in (
                                (
                                    "takeoffs",
                                    bool(
                                        payload.takeoff_positions
                                        or payload.takeoff_rotations
                                    ),
                                ),
                                ("annotations", bool(payload.annotation_positions)),
                            )
                            if present
                        ),
                    )
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else None
                ),
                message=(
                    mutation.conflict.reason
                    if mutation.conflict is not None
                    else (
                        ""
                        if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                        else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_GEOMETRY_UPDATE
                    )
                ),
                conflict=mutation.conflict,
                commit_attempted=mutation.commit_attempted,
                consumed_lock_tokens=mutation.consumed_lock_tokens,
                rejection_reason=mutation.rejection_reason,
            )

        return self._sql_collaboration_provider().queue_request(
            request,
            execute,
            callback,
        )

    def _capture_plan_takeoff_ownership(
        self, database_id: str, bid_uid: str, takeoff_uids: tuple[str, ...]
    ) -> tuple[PlanTakeoffOwnership, ...]:
        bid_ref = self._project_data.get_current_bid_ref()
        if (
            bid_ref is None
            or normalize_path(bid_ref.file_path) != normalize_path(database_id)
            or bid_ref.bid_uid != str(bid_uid)
        ):
            raise ValueError(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_PROPERTY_MUTATION_NO_LONGER_OWNS
            )
        takeoffs = {
            str(item.uid): item for item in self._project_data.get_all_takeoffs()
        }
        selected = {str(uid) for uid in takeoff_uids}
        if not selected.issubset(takeoffs):
            raise ValueError(
                PROJECT_WRITE_SERVICE_MESSAGE_A_PROPERTY_MUTATION_TAKEOFF_IS_NO
            )
        selected = expand_takeoff_uids_with_descendants(takeoffs.values(), selected)
        return tuple(
            PlanTakeoffOwnership(
                uid,
                str(takeoffs[uid].page_uid),
                str(takeoffs[uid].condition_uid),
                str(takeoffs[uid].area_uid or "0"),
                str(takeoffs[uid].parent_uid or "0"),
            )
            for uid in sorted(selected)
        )

    def _plan_property_payload(
        self,
        database_id: str,
        bid_uid: str,
        property_kind: str,
        updates: list,
        page_uids: tuple[str, ...] = (),
        page_scales: tuple[PagePositionScale, ...] | None = None,
    ) -> PlanPropertyPayload:
        payload = PlanPropertyPayload.from_updates(property_kind, updates)
        if property_kind.startswith("annotation_"):
            return payload
        if property_kind == "takeoff_curve" and page_scales is None:
            page_scales = self._shown_item_scales(
                database_id,
                bid_uid,
                ([(uid, position) for uid, position, _curve in updates], ()),
                page_uids,
            )
        return replace(
            payload,
            takeoff_ownership=self._capture_plan_takeoff_ownership(
                database_id, bid_uid, tuple(str(update[0]) for update in updates)
            ),
            page_scales=page_scales or (),
        )

    def execute_plan_properties_local(
        self,
        database_id: str,
        bid_uid: str,
        property_kind: str,
        updates: list,
        *,
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        publish_database_refreshed_after_write: bool = True,
    ) -> MutationExecutionResult:
        if self.uses_sql_collaboration_mutations(database_id):
            raise sql_plan_properties_must_use()
        if self._bid_write_guard.blocks_active_locked_bid_write(
            database_id, str(bid_uid)
        ):
            return self._active_bid_locked_rejection(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROPERTY_UPDATE
            )
        bid_value = int(bid_uid)
        is_annotation = property_kind.startswith("annotation_")
        resources = tuple(
            sorted(
                {
                    (
                        ResourceRef(
                            "annotation",
                            f"{update[1]!s}/{update[0]!s}",
                            bid_value,
                        )
                        if is_annotation
                        else ResourceRef("takeoff", str(update[0]), bid_value)
                    )
                    for update in updates
                    if update and update[0]
                }
            )
        )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids if uid),
        }
        try:
            payload = self._plan_property_payload(
                database_id, bid_uid, property_kind, updates, page_uids
            )
            dependencies.update(
                ResourceRef("takeoff", item.uid, bid_value)
                for item in payload.takeoff_ownership
            )

            def save(recorder):
                changed_fields = self._apply_plan_property_payload(
                    database_id,
                    str(bid_uid),
                    payload,
                    resources,
                )
                for resource in resources:
                    recorder.record(
                        resource,
                        ChangeOperation.UPDATE,
                        changed_fields=changed_fields,
                    )
                return True

            checked_resources, existing = _dependency_checks(
                (
                    *resources,
                    *_property_value_targets(property_kind, updates, bid_value),
                ),
                dependencies,
                _PLAN_ITEM_VALUE_DEPENDENCIES,
            )
            mutation = self._execute_edit_mutation(
                database_id,
                checked_resources,
                save,
                mutation_type=(
                    CollaborationMutationType.ANNOTATION_UPDATE.value
                    if is_annotation
                    else CollaborationMutationType.TAKEOFF_PROPERTIES.value
                ),
                publish_conflict_event=False,
                guards=MutationGuards(required_existing=existing),
            )
        except (RuntimeError, ValueError) as exc:
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=str(exc),
            )
        authoritative = (
            AuthoritativeMutationResult(
                updated_resources=resources,
                affected_page_uids=tuple(page_uids),
                affected_families=("annotations" if is_annotation else "takeoffs",),
            )
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if (
            authoritative is not None
            and publish_database_refreshed_after_write
            and not self.reload_and_notify(database_id)
        ):
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                authoritative_result=authoritative,
                message=(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROPERTY_UPDATE_COMMITTED_BUT_THE
                ),
                commit_attempted=True,
            )
        return MutationExecutionResult(
            outcome_status=mutation.outcome_status,
            authoritative_result=authoritative,
            message=(
                mutation.conflict.reason
                if mutation.conflict is not None
                else (
                    ""
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROPERTY_UPDATE
                )
            ),
            conflict=mutation.conflict,
            commit_attempted=mutation.commit_attempted,
            consumed_lock_tokens=mutation.consumed_lock_tokens,
            rejection_reason=mutation.rejection_reason,
        )

    def _apply_plan_property_payload(
        self,
        database_id: str,
        bid_uid: str,
        payload: PlanPropertyPayload,
        resources: tuple[ResourceRef, ...],
    ) -> tuple[str, ...]:
        decoded = payload.decoded_updates()
        property_kind = payload.property_kind
        is_annotation = property_kind.startswith("annotation_")
        takeoff_uids = (
            tuple(str(update[0]) for update in decoded) if not is_annotation else ()
        )
        annotations = (
            tuple((str(update[0]), str(update[1])) for update in decoded)
            if is_annotation
            else ()
        )
        self._mutation_executor.verify_plan_items_exist(
            database_id,
            bid_uid,
            (
                tuple(item.uid for item in payload.takeoff_ownership)
                if payload.takeoff_ownership
                else takeoff_uids
            ),
            annotations,
            takeoff_ownership=payload.takeoff_ownership,
        )
        if property_kind == "takeoff_text":
            success = self._save_takeoff_text_properties.execute(
                database_id,
                [(str(uid), dict(properties)) for uid, properties in decoded],
            )
            changed_fields = ("text_properties",)
        elif property_kind in {"takeoff_area", "takeoff_condition"}:
            use_case = (
                self._save_takeoffs_area
                if property_kind == "takeoff_area"
                else self._save_takeoffs_condition
            )
            assignments: dict[str, list[str]] = {}
            for takeoff_uid, target_uid in decoded:
                assignments.setdefault(str(target_uid), []).append(str(takeoff_uid))
            success = all(
                use_case.execute(database_id, assigned_uids, target_uid)
                for target_uid, assigned_uids in assignments.items()
            )
            changed_fields = (
                "area" if property_kind == "takeoff_area" else "condition",
            )
        elif property_kind == "takeoff_negative":
            assignments: dict[bool, list[str]] = {}
            for takeoff_uid, value in decoded:
                assignments.setdefault(bool(value), []).append(str(takeoff_uid))
            success = all(
                self._set_takeoffs_negative.execute(
                    database_id,
                    assigned_uids,
                    value,
                )
                for value, assigned_uids in assignments.items()
            )
            changed_fields = ("negative",)
        elif property_kind == "takeoff_curve":
            scales = self._stored_position_scales(
                database_id,
                payload.page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROPERTY_UPDATE,
            )
            success = all(
                self._set_takeoff_curve.execute(
                    database_id,
                    str(uid),
                    scales.takeoff(uid, [float(value) for value in position]),
                    int(curve),
                )
                for uid, position, curve in decoded
            )
            changed_fields = ("position", "curve")
        elif property_kind == "annotation_text":
            success = self._save_annotation_text_properties.execute(
                database_id,
                [
                    (str(uid), str(annotation_type), dict(properties))
                    for uid, annotation_type, properties in decoded
                ],
            )
            changed_fields = ("text_properties",)
        elif property_kind == "annotation_style":
            success = self._save_annotation_styles.execute(
                database_id,
                [
                    (str(uid), str(annotation_type), dict(properties))
                    for uid, annotation_type, properties in decoded
                ],
            )
            changed_fields = ("style",)
        else:
            raise unsupported_plan_property_mutation()
        if not success:
            raise RuntimeError(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_PLAN_PROPERTY_UPDATE_WAS_INCOMPLETE
            )
        if not resources:
            raise property_mutation_requires_at_least_one()
        return changed_fields

    def queue_plan_properties(
        self,
        database_id: str,
        bid_uid: str,
        property_kind: str,
        updates: list,
        callback: Callable[[QueuedMutationResult], None],
        *,
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        owning_surface: str = "main-plan",
        replay: _ReplayedWrite | None = None,
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        payload = self._plan_property_payload(
            database_id,
            bid_uid,
            property_kind,
            updates,
            page_uids,
            replay.page_scales if replay else None,
        )
        is_annotation = property_kind.startswith("annotation_")
        if is_annotation:
            resources = tuple(
                sorted(
                    {
                        ResourceRef(
                            "annotation",
                            f"{update[1]!s}/{update[0]!s}",
                            bid_value,
                        )
                        for update in updates
                        if len(update) >= _MIN_UPDATE_TUPLE_LENGTH
                        and update[0]
                        and update[1]
                    }
                )
            )
        else:
            resources = tuple(
                sorted(
                    {
                        ResourceRef("takeoff", str(update[0]), bid_value)
                        for update in updates
                        if update and update[0]
                    }
                )
            )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids if uid),
        }
        dependencies.update(
            ResourceRef("takeoff", item.uid, bid_value)
            for item in payload.takeoff_ownership
        )
        captured_versions = ()
        if not is_annotation:
            guarded_resources = tuple(
                sorted(
                    resource
                    for resource in {*resources, *dependencies}
                    if not (
                        resource.resource_type == "area"
                        and is_unassigned_area_uid(resource.resource_id)
                    )
                )
            )
            captured_versions = self._concurrency_tokens.expected_versions(
                database_id, guarded_resources
            )
            if {item.resource for item in captured_versions} != set(guarded_resources):
                raise ValueError(
                    PROJECT_WRITE_SERVICE_MESSAGE_RELOAD_THE_BID_BEFORE_EDITING_TAKEOFF
                )
        dependencies.update(_scaled_pages(payload.page_scales, bid_value))
        mutation_type = (
            CollaborationMutationType.ANNOTATION_UPDATE
            if is_annotation
            else CollaborationMutationType.TAKEOFF_PROPERTIES
        )
        checked_resources, existing = _dependency_checks(
            (*resources, *_property_value_targets(property_kind, updates, bid_value)),
            dependencies,
            _PLAN_ITEM_VALUE_DEPENDENCIES,
        )
        request = QueuedMutationRequest(
            database_id=database_id,
            operation_id=replay.operation_id if replay else str(uuid.uuid4()),
            mutation_type=mutation_type,
            owning_surface=owning_surface,
            resources=resources,
            dependency_resources=tuple(sorted(dependencies)),
            bid_uid=bid_value,
            page_uid=page_uids[0] if len(page_uids) == 1 else "",
            payload=payload,
        )

        def execute() -> MutationExecutionResult:
            def save(recorder):
                changed_fields = self._apply_plan_property_payload(
                    database_id,
                    str(bid_uid),
                    payload,
                    resources,
                )
                for resource in resources:
                    recorder.record(
                        resource,
                        ChangeOperation.UPDATE,
                        changed_fields=changed_fields,
                    )
                return True

            mutation = self._execute_database_mutation(
                database_id,
                checked_resources,
                save,
                operation_id=request.operation_id,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                publish_conflict_event=False,
                guards=MutationGuards(
                    captured_versions=(
                        *captured_versions,
                        *(replay.expected_versions if replay else ()),
                    ),
                    required_existing=existing,
                ),
            )
            return MutationExecutionResult(
                outcome_status=mutation.outcome_status,
                authoritative_result=(
                    AuthoritativeMutationResult(
                        updated_resources=resources,
                        affected_page_uids=tuple(page_uids),
                        affected_families=(
                            "annotations" if is_annotation else "takeoffs",
                        ),
                    )
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else None
                ),
                message=(
                    mutation.conflict.reason
                    if mutation.conflict is not None
                    else (
                        ""
                        if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                        else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROPERTY_UPDATE
                    )
                ),
                conflict=mutation.conflict,
                commit_attempted=mutation.commit_attempted,
                consumed_lock_tokens=mutation.consumed_lock_tokens,
                rejection_reason=mutation.rejection_reason,
            )

        return self._sql_collaboration_provider().queue_request(
            request,
            execute,
            callback,
        )

    @staticmethod
    def _plan_paste_named_view_dependencies(
        payload: PlanItemsPastePayload,
        bid_uid: int,
    ) -> set[ResourceRef]:
        copied_named_view_uids = {
            parse_annotation_resource_id(source_uid)[1]
            for source_uid in payload.annotation_source_uids
            if parse_annotation_resource_id(source_uid)[0] == ANNOTATION_TYPE_NAMED_VIEW
        }
        return {
            ResourceRef(
                "annotation",
                annotation_resource_id(ANNOTATION_TYPE_NAMED_VIEW, str(target_uid)),
                bid_uid,
            )
            for spec in payload.annotation_specs
            if spec.annotation_type == ANNOTATION_TYPE_HOTLINK
            for target_uid in (spec.properties.get("BidPageViewUID"),)
            if target_uid not in (None, "", 0, "0")
            and str(target_uid) not in copied_named_view_uids
        }

    def _insert_pasted_takeoff_hierarchy(
        self, database_id, payload, takeoff_specs
    ) -> tuple[dict[str, str], int]:
        source_uids = payload.takeoff_source_uids
        if len(source_uids) != len(takeoff_specs) or len(set(source_uids)) != len(
            source_uids
        ):
            raise ValueError(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_REQUIRES_ONE_UNIQUE_SOURCE
            )
        source_set = set(source_uids)
        internal_parents = {
            index: str(spec.parent_uid)
            for index, spec in enumerate(takeoff_specs)
            if str(spec.parent_uid or "0") not in {"", "0", "None"}
            and str(spec.parent_uid) in source_set
            and source_uids[index] not in payload.takeoff_external_parent_sources
        }
        remaining = list(range(len(takeoff_specs)))
        resolved = set()
        batches = []
        while remaining:
            batch = [
                i
                for i in remaining
                if i not in internal_parents or internal_parents[i] in resolved
            ]
            if not batch:
                raise ValueError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_CONTAINS_A_TAKEOFF_PARENT
                )
            batches.append(batch)
            resolved.update(source_uids[i] for i in batch)
            remaining = [i for i in remaining if i not in batch]
        takeoff_map = {}
        for batch in batches:
            specs = [
                (
                    replace(
                        takeoff_specs[i], parent_uid=takeoff_map[internal_parents[i]]
                    )
                    if i in internal_parents
                    else takeoff_specs[i]
                )
                for i in batch
            ]
            uids = self._insert_takeoffs.execute(
                database_id, payload.destination_bid_uid, specs
            )
            if len(uids) != len(specs):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_TAKEOFF
                )
            takeoff_map.update(
                (source_uids[i], str(uid)) for i, uid in zip(batch, uids, strict=False)
            )
        if not payload.removed_takeoff_rows:
            return takeoff_map, 0
        return takeoff_map, self._insert_takeoffs.restore_removed_rows(
            database_id,
            payload.destination_bid_uid,
            payload.removed_takeoff_rows,
            takeoff_map,
            dict(payload.moved_takeoff_uids),
        )

    def _annotations_on_existing_layers(
        self, database_id, payload, specs
    ) -> tuple[Sequence[InsertAnnotationSpec], dict[str, str]]:
        if not any(spec.is_restored and spec.layer_uid for spec in specs):
            return specs, {}
        placed = self._insert_annotations.with_existing_layers(
            database_id, payload.destination_bid_uid, specs
        )
        return placed, {
            source_uid: spec.layer_uid
            for source_uid, stored, spec in zip(
                payload.annotation_source_uids, specs, placed, strict=True
            )
            if spec.layer_uid != stored.layer_uid
        }

    def queue_plan_items_paste(
        self,
        database_id: str,
        payload: PlanItemsPastePayload,
        callback: Callable[[QueuedMutationResult], None],
        *,
        dependency_resources: tuple[ResourceRef, ...] = (),
        owning_surface: str = "main-plan",
    ) -> int:
        self._require_unlocked_active_bid(database_id, str(payload.destination_bid_uid))
        payload = prepare_plan_items_paste_payload(payload)
        bid_value = int(payload.destination_bid_uid)
        families = tuple(
            family
            for family, present in (
                ("takeoffs", bool(payload.takeoff_specs)),
                ("annotations", bool(payload.annotation_specs)),
            )
            if present
        )
        resources = []
        if payload.takeoff_specs:
            resources.append(
                ResourceRef(
                    "takeoffs_collection", payload.destination_bid_uid, bid_value
                )
            )
        if payload.annotation_specs:
            resources.append(
                ResourceRef(
                    "annotations_collection", payload.destination_bid_uid, bid_value
                )
            )
        cross_bid = payload.source_bid_uid != payload.destination_bid_uid
        if cross_bid and payload.takeoff_specs:
            resources.append(
                ResourceRef(
                    "conditions_collection", payload.destination_bid_uid, bid_value
                )
            )
        page_uids = tuple(
            dict.fromkeys(
                str(spec.page_uid)
                for spec in (*payload.takeoff_specs, *payload.annotation_specs)
                if spec.page_uid
            )
        )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids),
            *(
                ResourceRef("condition", str(spec.condition_uid), bid_value)
                for spec in payload.takeoff_specs
                if not cross_bid
            ),
            *(
                ResourceRef("area", str(spec.area_uid), bid_value)
                for spec in payload.takeoff_specs
                if not is_unassigned_area_uid(spec.area_uid)
            ),
            *(
                ResourceRef("takeoff", str(spec.parent_uid), bid_value)
                for source_uid, spec in zip(
                    payload.takeoff_source_uids, payload.takeoff_specs, strict=False
                )
                if str(spec.parent_uid or "0") not in {"", "0", "None"}
                and (
                    source_uid in payload.takeoff_external_parent_sources
                    or str(spec.parent_uid) not in set(payload.takeoff_source_uids)
                )
            ),
            *(
                ResourceRef("layer", str(spec.layer_uid), bid_value)
                for spec in payload.annotation_specs
                if spec.layer_uid and not spec.is_restored
            ),
            *self._plan_paste_named_view_dependencies(payload, bid_value),
        }
        operation_id = str(uuid.uuid4())
        request = QueuedMutationRequest(
            database_id=database_id,
            operation_id=operation_id,
            mutation_type=CollaborationMutationType.PLAN_ITEMS_PASTE,
            owning_surface=owning_surface,
            resources=tuple(sorted(resources)),
            dependency_resources=tuple(sorted(dependencies)),
            bid_uid=bid_value,
            page_uid=page_uids[0] if len(page_uids) == 1 else "",
            payload=payload,
        )

        page_scales = self._shown_page_scales(database_id, bid_value, page_uids)

        def execute() -> MutationExecutionResult:
            def paste(recorder):
                pasted = self._stored_position_scales(
                    database_id,
                    page_scales,
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_PASTE,
                ).pasted(payload)
                condition_map = {}
                if cross_bid and payload.takeoff_specs:
                    source_condition_uids = list(
                        dict.fromkeys(
                            str(spec.condition_uid) for spec in payload.takeoff_specs
                        )
                    )
                    condition_map = self._duplicate_conditions.execute_to_bid(
                        database_id,
                        payload.source_bid_uid,
                        payload.destination_bid_uid,
                        source_condition_uids,
                    )
                    if set(condition_map) != set(source_condition_uids):
                        raise RuntimeError(
                            PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_DID_NOT_CREATE_EVERY
                        )
                takeoff_specs = tuple(
                    replace(
                        spec,
                        condition_uid=condition_map.get(
                            str(spec.condition_uid), str(spec.condition_uid)
                        ),
                    )
                    for spec in pasted.takeoff_specs
                )
                takeoff_map, percents_left_out = self._insert_pasted_takeoff_hierarchy(
                    database_id, payload, takeoff_specs
                )
                annotation_map = {}
                annotation_specs, annotation_layers = (
                    self._annotations_on_existing_layers(
                        database_id, payload, pasted.annotation_specs
                    )
                )
                if payload.annotation_specs:
                    ref_remap = PasteRefRemap(
                        takeoff_uids={**dict(payload.moved_takeoff_uids), **takeoff_map}
                    )
                    named_indexes = tuple(
                        index
                        for index, spec in enumerate(payload.annotation_specs)
                        if spec.annotation_type == ANNOTATION_TYPE_NAMED_VIEW
                    )
                    other_indexes = tuple(
                        index
                        for index in range(len(payload.annotation_specs))
                        if index not in named_indexes
                    )
                    named_uids = (
                        self._insert_annotations.execute(
                            database_id,
                            payload.destination_bid_uid,
                            [annotation_specs[index] for index in named_indexes],
                            ref_remap,
                        )
                        if named_indexes
                        else []
                    )
                    if len(named_uids) != len(named_indexes):
                        raise RuntimeError(
                            PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_NAMED
                        )
                    for index, uid in zip(named_indexes, named_uids, strict=False):
                        source_uid = payload.annotation_source_uids[index]
                        annotation_map[source_uid] = str(uid)
                        ref_remap.namedview_uids[
                            parse_annotation_resource_id(source_uid)[1]
                        ] = str(uid)
                    other_uids = (
                        self._insert_annotations.execute(
                            database_id,
                            payload.destination_bid_uid,
                            [annotation_specs[index] for index in other_indexes],
                            ref_remap,
                        )
                        if other_indexes
                        else []
                    )
                    if len(other_uids) != len(other_indexes):
                        raise RuntimeError(
                            PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_ANNOTATION
                        )
                    annotation_map.update(
                        {
                            payload.annotation_source_uids[index]: str(uid)
                            for index, uid in zip(
                                other_indexes, other_uids, strict=False
                            )
                        }
                    )
                for new_uid in condition_map.values():
                    recorder.record(
                        ResourceRef("condition", str(new_uid), bid_value),
                        ChangeOperation.CREATE,
                    )
                for new_uid in takeoff_map.values():
                    recorder.record(
                        ResourceRef("takeoff", str(new_uid), bid_value),
                        ChangeOperation.CREATE,
                    )
                annotation_type_by_source = {
                    source_uid: spec.annotation_type
                    for source_uid, spec in zip(
                        payload.annotation_source_uids,
                        payload.annotation_specs,
                        strict=False,
                    )
                }
                for source_uid, new_uid in annotation_map.items():
                    recorder.record(
                        ResourceRef(
                            "annotation",
                            f"{annotation_type_by_source[source_uid]}/{new_uid}",
                            bid_value,
                        ),
                        ChangeOperation.CREATE,
                    )
                for resource in resources:
                    recorder.record(resource, ChangeOperation.UPDATE)
                return {
                    "takeoff_uids": takeoff_map,
                    "annotation_uids": annotation_map,
                    "condition_uids": condition_map,
                    "percents_left_out": percents_left_out,
                    "annotation_layers": annotation_layers,
                }

            checked_resources, existing = _dependency_checks(
                resources, dependencies, _PLACEMENT_VALUE_DEPENDENCIES
            )
            mutation = self._execute_database_mutation(
                database_id,
                checked_resources,
                paste,
                operation_id=request.operation_id,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                publish_conflict_event=False,
                guards=MutationGuards(required_existing=existing),
            )
            value = (
                mutation.value
                if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                and mutation.value
                else {}
            )
            takeoff_map = value.get("takeoff_uids", {})
            annotation_map = value.get("annotation_uids", {})
            condition_map = value.get("condition_uids", {})
            created_ids = (*takeoff_map.values(), *annotation_map.values())
            return MutationExecutionResult(
                outcome_status=mutation.outcome_status,
                created_resource_ids=created_ids,
                authoritative_result=(
                    AuthoritativeMutationResult(
                        created_resource_ids=created_ids,
                        created_uid_maps=(
                            (
                                "takeoffs",
                                tuple(sorted(takeoff_map.items())),
                            ),
                            (
                                "annotations",
                                tuple(sorted(annotation_map.items())),
                            ),
                            (
                                "conditions",
                                tuple(sorted(condition_map.items())),
                            ),
                        ),
                        affected_page_uids=page_uids,
                        affected_condition_uids=tuple(condition_map.values()),
                        affected_families=families,
                        percents_left_out=value.get("percents_left_out", 0),
                        replaced_annotation_layers=tuple(
                            sorted(value.get("annotation_layers", {}).items())
                        ),
                    )
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else None
                ),
                message=(
                    mutation.conflict.reason
                    if mutation.conflict is not None
                    else (
                        ""
                        if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                        else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_PASTE
                    )
                ),
                conflict=mutation.conflict,
                commit_attempted=mutation.commit_attempted,
                consumed_lock_tokens=mutation.consumed_lock_tokens,
                created_locks=mutation.created_locks,
                rejection_reason=mutation.rejection_reason,
            )

        expected_count = len(payload.takeoff_specs) + len(payload.annotation_specs)

        def validate_result(result: MutationExecutionResult) -> str:
            if len(result.created_resource_ids) == expected_count:
                return ""
            return PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_AUTHORITATIVE

        return self._sql_collaboration_provider().queue_request(
            request,
            execute,
            callback,
            result_validator=validate_result,
        )

    def execute_plan_items_paste_local(
        self,
        database_id: str,
        payload: PlanItemsPastePayload,
        *,
        dependency_resources: tuple[ResourceRef, ...] = (),
        publish_database_refreshed_after_write: bool = True,
    ) -> MutationExecutionResult:
        if self.uses_sql_collaboration_mutations(database_id):
            raise sql_paste_must_use_the_collaboration()
        if self._bid_write_guard.blocks_active_locked_bid_write(
            database_id, str(payload.destination_bid_uid)
        ):
            return self._active_bid_locked_rejection(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_PASTE
            )
        payload = prepare_plan_items_paste_payload(payload)
        bid_value = int(payload.destination_bid_uid)
        families = tuple(
            family
            for family, present in (
                ("takeoffs", bool(payload.takeoff_specs)),
                ("annotations", bool(payload.annotation_specs)),
            )
            if present
        )
        resources = []
        if payload.takeoff_specs:
            resources.append(
                ResourceRef(
                    "takeoffs_collection", payload.destination_bid_uid, bid_value
                )
            )
        if payload.annotation_specs:
            resources.append(
                ResourceRef(
                    "annotations_collection", payload.destination_bid_uid, bid_value
                )
            )
        cross_bid = payload.source_bid_uid != payload.destination_bid_uid
        if cross_bid and payload.takeoff_specs:
            resources.append(
                ResourceRef(
                    "conditions_collection", payload.destination_bid_uid, bid_value
                )
            )
        page_uids = tuple(
            dict.fromkeys(
                str(spec.page_uid)
                for spec in (*payload.takeoff_specs, *payload.annotation_specs)
                if spec.page_uid
            )
        )
        dependencies = {
            *dependency_resources,
            *(ResourceRef("page", uid, bid_value) for uid in page_uids),
            *(
                ResourceRef("condition", str(spec.condition_uid), bid_value)
                for spec in payload.takeoff_specs
                if not cross_bid
            ),
            *(
                ResourceRef("area", str(spec.area_uid), bid_value)
                for spec in payload.takeoff_specs
                if not is_unassigned_area_uid(spec.area_uid)
            ),
            *(
                ResourceRef("layer", str(spec.layer_uid), bid_value)
                for spec in payload.annotation_specs
                if spec.layer_uid and not spec.is_restored
            ),
            *self._plan_paste_named_view_dependencies(payload, bid_value),
        }

        page_scales = self._shown_page_scales(database_id, bid_value, page_uids)

        def paste(recorder):
            pasted = self._stored_position_scales(
                database_id,
                page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_PASTE,
            ).pasted(payload)
            condition_map = {}
            if cross_bid and payload.takeoff_specs:
                source_condition_uids = list(
                    dict.fromkeys(
                        str(spec.condition_uid) for spec in payload.takeoff_specs
                    )
                )
                condition_map = self._duplicate_conditions.execute_to_bid(
                    database_id,
                    payload.source_bid_uid,
                    payload.destination_bid_uid,
                    source_condition_uids,
                )
                if set(condition_map) != set(source_condition_uids):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_DID_NOT_CREATE_EVERY
                    )
            takeoff_specs = tuple(
                replace(
                    spec,
                    condition_uid=condition_map.get(
                        str(spec.condition_uid), str(spec.condition_uid)
                    ),
                )
                for spec in pasted.takeoff_specs
            )
            takeoff_map, percents_left_out = self._insert_pasted_takeoff_hierarchy(
                database_id, payload, takeoff_specs
            )
            annotation_map = {}
            annotation_specs, annotation_layers = self._annotations_on_existing_layers(
                database_id, payload, pasted.annotation_specs
            )
            if payload.annotation_specs:
                ref_remap = PasteRefRemap(
                    takeoff_uids={**dict(payload.moved_takeoff_uids), **takeoff_map}
                )
                named_indexes = tuple(
                    index
                    for index, spec in enumerate(payload.annotation_specs)
                    if spec.annotation_type == ANNOTATION_TYPE_NAMED_VIEW
                )
                other_indexes = tuple(
                    index
                    for index in range(len(payload.annotation_specs))
                    if index not in named_indexes
                )
                named_uids = (
                    self._insert_annotations.execute(
                        database_id,
                        payload.destination_bid_uid,
                        [annotation_specs[index] for index in named_indexes],
                        ref_remap,
                    )
                    if named_indexes
                    else []
                )
                if len(named_uids) != len(named_indexes):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_NAMED
                    )
                for index, uid in zip(named_indexes, named_uids, strict=False):
                    source_uid = payload.annotation_source_uids[index]
                    annotation_map[source_uid] = str(uid)
                    ref_remap.namedview_uids[
                        parse_annotation_resource_id(source_uid)[1]
                    ] = str(uid)
                other_uids = (
                    self._insert_annotations.execute(
                        database_id,
                        payload.destination_bid_uid,
                        [annotation_specs[index] for index in other_indexes],
                        ref_remap,
                    )
                    if other_indexes
                    else []
                )
                if len(other_uids) != len(other_indexes):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_RETURNED_AN_INCOMPLETE_ANNOTATION
                    )
                annotation_map.update(
                    {
                        payload.annotation_source_uids[index]: str(uid)
                        for index, uid in zip(other_indexes, other_uids, strict=False)
                    }
                )
            for new_uid in condition_map.values():
                recorder.record(
                    ResourceRef("condition", str(new_uid), bid_value),
                    ChangeOperation.CREATE,
                )
            for new_uid in takeoff_map.values():
                recorder.record(
                    ResourceRef("takeoff", str(new_uid), bid_value),
                    ChangeOperation.CREATE,
                )
            annotation_type_by_source = {
                source_uid: spec.annotation_type
                for source_uid, spec in zip(
                    payload.annotation_source_uids,
                    payload.annotation_specs,
                    strict=False,
                )
            }
            for source_uid, new_uid in annotation_map.items():
                recorder.record(
                    ResourceRef(
                        "annotation",
                        f"{annotation_type_by_source[source_uid]}/{new_uid}",
                        bid_value,
                    ),
                    ChangeOperation.CREATE,
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.UPDATE)
            return {
                "takeoff_uids": takeoff_map,
                "annotation_uids": annotation_map,
                "condition_uids": condition_map,
                "percents_left_out": percents_left_out,
                "annotation_layers": annotation_layers,
            }

        try:
            checked_resources, existing = _dependency_checks(
                resources, dependencies, _PLACEMENT_VALUE_DEPENDENCIES
            )
            mutation = self._execute_edit_mutation(
                database_id,
                checked_resources,
                paste,
                mutation_type=CollaborationMutationType.PLAN_ITEMS_PASTE.value,
                publish_conflict_event=False,
                guards=MutationGuards(required_existing=existing),
            )
        except ConditionNumberOverflowError as exc:
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=str(exc),
                user_message=str(exc),
            )
        except (RuntimeError, ValueError) as exc:
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                message=str(exc),
            )
        value = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            and mutation.value
            else {}
        )
        takeoff_map = value.get("takeoff_uids", {})
        annotation_map = value.get("annotation_uids", {})
        condition_map = value.get("condition_uids", {})
        created_ids = (*takeoff_map.values(), *annotation_map.values())
        authoritative = (
            AuthoritativeMutationResult(
                created_resource_ids=created_ids,
                created_uid_maps=(
                    ("takeoffs", tuple(sorted(takeoff_map.items()))),
                    ("annotations", tuple(sorted(annotation_map.items()))),
                    ("conditions", tuple(sorted(condition_map.items()))),
                ),
                affected_page_uids=page_uids,
                affected_condition_uids=tuple(condition_map.values()),
                affected_families=families,
                percents_left_out=value.get("percents_left_out", 0),
                replaced_annotation_layers=tuple(
                    sorted(value.get("annotation_layers", {}).items())
                ),
            )
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if (
            authoritative is not None
            and publish_database_refreshed_after_write
            and not self.reload_and_notify(database_id)
        ):
            return MutationExecutionResult(
                outcome_status=MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                created_resource_ids=created_ids,
                authoritative_result=authoritative,
                message=(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PASTE_COMMITTED_BUT_THE_LOCAL
                ),
                commit_attempted=True,
            )
        return MutationExecutionResult(
            outcome_status=mutation.outcome_status,
            created_resource_ids=created_ids,
            authoritative_result=authoritative,
            message=(
                mutation.conflict.reason
                if mutation.conflict is not None
                else (
                    ""
                    if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                    else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_PASTE
                )
            ),
            conflict=mutation.conflict,
            commit_attempted=mutation.commit_attempted,
            consumed_lock_tokens=mutation.consumed_lock_tokens,
            rejection_reason=mutation.rejection_reason,
        )

    def execute_ai_changeset_local(
        self, database_id: str, bid_uid: str, plan: AiChangesetWritePlan
    ) -> AiChangesetCommit:
        if self.uses_sql_collaboration_mutations(database_id):
            raise sql_ai_changesets_must_use()
        resources, dependencies = self._ai_changeset_resources(bid_uid, plan)
        return self._execute_ai_mutation(
            database_id,
            bid_uid,
            resources,
            dependencies,
            self._ai_changeset_work(database_id, bid_uid, plan),
        )

    def queue_ai_changeset(
        self,
        database_id: str,
        bid_uid: str,
        plan: AiChangesetWritePlan,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        resources, dependencies = self._ai_changeset_resources(bid_uid, plan)
        payload = ProjectWritePayload.from_values(
            "apply_ai_changeset", {"plan": asdict(plan)}
        )
        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources,
            callback,
            self._ai_changeset_work(database_id, bid_uid, plan),
            _ai_changeset_authoritative_result,
            options=_QueuedWriteOptions(
                value_dependency_types=_CONDITION_VALUE_DEPENDENCIES,
                dependency_resources=dependencies,
                owning_surface="ai-takeoff",
            ),
        )

    def execute_ai_changeset_undo_local(
        self, database_id: str, bid_uid: str, plan: AiChangesetUndoPlan
    ) -> AiChangesetCommit:
        if self.uses_sql_collaboration_mutations(database_id):
            raise sql_ai_changesets_must_use()
        return self._execute_ai_mutation(
            database_id,
            bid_uid,
            self._ai_undo_resources(bid_uid, plan),
            (),
            self._ai_undo_work(database_id, bid_uid, plan),
        )

    def queue_ai_changeset_undo(
        self,
        database_id: str,
        bid_uid: str,
        plan: AiChangesetUndoPlan,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        payload = ProjectWritePayload.from_values(
            "undo_ai_changeset", {"plan": asdict(plan)}
        )
        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            self._ai_undo_resources(bid_uid, plan),
            callback,
            self._ai_undo_work(database_id, bid_uid, plan),
            lambda _value: AuthoritativeMutationResult(
                affected_condition_uids=tuple(plan.condition_uids),
                affected_families=("takeoffs", "conditions"),
            ),
            options=_QueuedWriteOptions(owning_surface="ai-takeoff"),
        )

    def execute_ai_scale_undo_local(
        self, database_id: str, bid_uid: str, plan: AiScaleUndoPlan
    ) -> AiChangesetCommit:
        if self.uses_sql_collaboration_mutations(database_id):
            raise sql_ai_changesets_must_use()
        bid_value = int(bid_uid)
        resources = (
            ResourceRef("page", plan.page_uid, bid_value),
            *(
                ResourceRef("takeoff", uid, bid_value)
                for uid, _position in plan.positions
            ),
        )

        def work(recorder):
            if not self._save_page_scale.execute(
                database_id, plan.page_uid, plan.scale_factor1, plan.scale_factor2
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PREVIOUS_PAGE_SCALE_COULD_NOT
                )
            if plan.positions and not self._save_takeoff_positions.execute(
                database_id, [(uid, list(position)) for uid, position in plan.positions]
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PREVIOUS_TAKEOFF_POSITIONS_COULD_NOT
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.UPDATE)
            return AiChangesetWriteResult(None, False, (), ())

        return self._execute_ai_mutation(
            database_id,
            bid_uid,
            tuple(sorted(set(resources))),
            (),
            work,
            page_scale_uids=(plan.page_uid,),
        )

    def _execute_ai_mutation(
        self,
        database_id: str,
        bid_uid: str,
        resources: tuple[ResourceRef, ...],
        dependencies: tuple[ResourceRef, ...],
        work,
        *,
        page_scale_uids: tuple[str, ...] = (),
    ) -> AiChangesetCommit:
        if self._bid_write_guard.blocks_active_locked_bid_write(
            database_id, str(bid_uid)
        ):
            return AiChangesetCommit(
                False,
                message=PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED,
                locked=True,
            )
        try:
            checked_resources, existing = _dependency_checks(
                resources, dependencies, _CONDITION_VALUE_DEPENDENCIES
            )
            mutation = self._execute_edit_mutation(
                database_id,
                checked_resources,
                work,
                publish_conflict_event=False,
                guards=MutationGuards(required_existing=existing),
            )
        except (RuntimeError, ValueError) as exc:
            self.logger.warning("AI changeset mutation failed", exc_info=True)
            return AiChangesetCommit(False, message=shared_user_text(exc) or "")
        if mutation.outcome_status != MutationOutcomeStatus.COMMITTED:
            locked = mutation.rejection_reason == MutationRejectionReason.BID_LOCKED
            message = (
                mutation.conflict.reason
                if mutation.conflict is not None
                else (
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED
                    if locked
                    else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_CHANGE
                )
            )
            return AiChangesetCommit(
                False,
                message=message,
                locked=locked,
                conflict=mutation.conflict is not None,
            )
        self.reload_and_notify(database_id, page_scale_uids=page_scale_uids)
        return AiChangesetCommit(True, mutation.value)

    @staticmethod
    def _ai_changeset_resources(
        bid_uid: str, plan: AiChangesetWritePlan
    ) -> tuple[tuple[ResourceRef, ...], tuple[ResourceRef, ...]]:
        bid_value = int(bid_uid)
        resources = [ResourceRef("takeoffs_collection", str(bid_uid), bid_value)]
        if plan.conditions:
            resources.append(
                ResourceRef("conditions_collection", str(bid_uid), bid_value)
            )
        dependencies = {
            *(
                ResourceRef("page", str(item.page_uid), bid_value)
                for item in plan.takeoffs
            ),
            *(
                ResourceRef("condition", str(uid), bid_value)
                for uid in plan.existing_condition_uids
            ),
        }
        if plan.existing_folder_uid:
            dependencies.add(
                ResourceRef(
                    "condition_folder", str(plan.existing_folder_uid), bid_value
                )
            )
        return tuple(resources), tuple(sorted(dependencies))

    def _ai_changeset_work(
        self, database_id: str, bid_uid: str, plan: AiChangesetWritePlan
    ):
        bid_value = int(bid_uid)
        page_scales = self._shown_page_scales(
            database_id, bid_uid, [item.page_uid for item in plan.takeoffs]
        )

        def work(recorder):
            scales = self._stored_position_scales(
                database_id,
                page_scales,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_TAKEOFF_INSERTION_WAS_INCOMPLETE,
            )
            folder_uid = plan.existing_folder_uid
            created_folder = False
            if plan.conditions and not folder_uid:
                new_folder = self._insert_condition_folder.execute(
                    database_id, bid_uid, plan.folder_name, None
                )
                if new_folder is None:
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_CONDITION_FOLDER_COULD_NOT_BE_CREATED
                    )
                folder_uid = str(new_folder)
                created_folder = True
                recorder.record(
                    ResourceRef("condition_folder", folder_uid, bid_value),
                    ChangeOperation.CREATE,
                )
            condition_uids = {}
            for key, spec in plan.conditions:
                new_uid = self._insert_condition.execute(
                    database_id, bid_uid, replace(spec, folder_uid=folder_uid)
                )
                if new_uid is None:
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_AN_AI_CONDITION_COULD_NOT_BE
                    )
                condition_uids[key] = str(new_uid)
                recorder.record(
                    ResourceRef("condition", str(new_uid), bid_value),
                    ChangeOperation.CREATE,
                )
            primary_specs = [
                InsertTakeoffSpec(
                    condition_uid=condition_uids.get(
                        item.condition_key, item.condition_key
                    ),
                    page_uid=str(item.page_uid),
                    area_uid=item.area_uid,
                    position=list(item.position),
                )
                for item in plan.takeoffs
            ]
            primary_uids = self._insert_ai_takeoffs(
                database_id, bid_uid, scales.takeoff_specs(primary_specs)
            )
            hole_specs = [
                InsertTakeoffSpec(
                    condition_uid=spec.condition_uid,
                    page_uid=spec.page_uid,
                    area_uid=spec.area_uid,
                    position=list(hole),
                    parent_uid=parent_uid,
                )
                for item, spec, parent_uid in zip(
                    plan.takeoffs, primary_specs, primary_uids, strict=False
                )
                for hole in item.holes
            ]
            hole_uids = (
                self._insert_ai_takeoffs(
                    database_id, bid_uid, scales.takeoff_specs(hole_specs)
                )
                if hole_specs
                else []
            )
            for new_uid in (*primary_uids, *hole_uids):
                recorder.record(
                    ResourceRef("takeoff", str(new_uid), bid_value),
                    ChangeOperation.CREATE,
                )
            recorder.record(
                ResourceRef("takeoffs_collection", str(bid_uid), bid_value),
                ChangeOperation.UPDATE,
            )
            if plan.conditions:
                recorder.record(
                    ResourceRef("conditions_collection", str(bid_uid), bid_value),
                    ChangeOperation.UPDATE,
                )
            return AiChangesetWriteResult(
                folder_uid=folder_uid,
                created_folder=created_folder,
                condition_uids=tuple(condition_uids.items()),
                takeoff_uids=tuple(str(uid) for uid in (*primary_uids, *hole_uids)),
            )

        return work

    def _insert_ai_takeoffs(
        self, database_id: str, bid_uid: str, specs: list[InsertTakeoffSpec]
    ) -> list[str]:
        if not specs:
            return []
        new_uids = [
            str(uid)
            for uid in (
                self._insert_takeoffs.execute(database_id, bid_uid, specs) or ()
            )
            if uid is not None
        ]
        if len(new_uids) != len(specs) or len(set(new_uids)) != len(new_uids):
            raise RuntimeError(
                PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_TAKEOFF_INSERTION_WAS_INCOMPLETE
            )
        return new_uids

    @staticmethod
    def _ai_undo_resources(
        bid_uid: str, plan: AiChangesetUndoPlan
    ) -> tuple[ResourceRef, ...]:
        bid_value = int(bid_uid)
        resources = {
            ResourceRef("takeoffs_collection", str(bid_uid), bid_value),
            *(ResourceRef("takeoff", str(uid), bid_value) for uid in plan.takeoff_uids),
            *(
                ResourceRef("condition", str(uid), bid_value)
                for uid in plan.condition_uids
            ),
        }
        if plan.condition_uids or plan.folder_uid:
            resources.add(ResourceRef("conditions_collection", str(bid_uid), bid_value))
        if plan.folder_uid:
            resources.add(
                ResourceRef("condition_folder", str(plan.folder_uid), bid_value)
            )
        return tuple(sorted(resources))

    def _ai_undo_work(self, database_id: str, bid_uid: str, plan: AiChangesetUndoPlan):
        bid_value = int(bid_uid)

        def work(recorder):
            if plan.takeoff_uids and not self._delete_takeoffs.execute(
                database_id, list(plan.takeoff_uids)
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_TAKEOFFS_COULD_NOT_BE
                )
            if plan.condition_uids and not self._delete_conditions.execute(
                database_id, bid_uid, list(plan.condition_uids)
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_CONDITIONS_COULD_NOT_BE
                )
            if plan.folder_uid and not self._delete_condition_folders.execute(
                database_id, [plan.folder_uid]
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_AI_CONDITION_FOLDER_COULD_NOT_BE_REMOVED
                )
            for uid in plan.takeoff_uids:
                recorder.record(
                    ResourceRef("takeoff", str(uid), bid_value), ChangeOperation.DELETE
                )
            for uid in plan.condition_uids:
                recorder.record(
                    ResourceRef("condition", str(uid), bid_value),
                    ChangeOperation.DELETE,
                )
            if plan.folder_uid:
                recorder.record(
                    ResourceRef("condition_folder", str(plan.folder_uid), bid_value),
                    ChangeOperation.DELETE,
                )
            recorder.record(
                ResourceRef("takeoffs_collection", str(bid_uid), bid_value),
                ChangeOperation.UPDATE,
            )
            if plan.condition_uids or plan.folder_uid:
                recorder.record(
                    ResourceRef("conditions_collection", str(bid_uid), bid_value),
                    ChangeOperation.UPDATE,
                )
            return AiChangesetWriteResult(None, False, (), ())

        return work

    def replay_waiting_changes(
        self, database_id: str, replays: tuple[WaitingSqlChangeReplay, ...]
    ) -> tuple[str, ...]:
        not_sent = []
        for replay in replays:
            change = replay.change
            try:
                queue = self._waiting_change_queue(database_id, replay)
                if queue is not None:
                    queue(self._waiting_replay_callback(change))
            except (ActiveBidLockedError, ValueError, TypeError, KeyError, IndexError):
                queue = None
            if queue is None:
                not_sent.append(change.operation_id)
        return tuple(not_sent)

    def _waiting_change_queue(
        self, database_id: str, replay: WaitingSqlChangeReplay
    ) -> Callable[[Callable[[QueuedMutationResult], None]], int] | None:
        change = replay.change
        payload = change.payload
        if not isinstance(payload, dict) or change.bid_uid is None:
            return None
        bid_uid = str(change.bid_uid)
        page_uids = (change.page_uid,) if change.page_uid else ()
        context = {
            "page_uids": page_uids,
            "dependency_resources": change.dependency_resources,
            "owning_surface": change.owning_surface,
        }
        page_scales = _kept_page_scales(payload)
        if (
            self._stored_setting_readers
            and not page_scales
            and _kept_positions_have_unknown_scale(replay, payload)
        ):
            return None
        sent_as = {
            "replay": _ReplayedWrite(
                operation_id=change.operation_id,
                page_scales=page_scales,
                expected_versions=tuple(
                    ExpectedResourceVersion(
                        resource, ConcurrencyToken(bytes.fromhex(base))
                    )
                    for resource, base in replay.expected_versions
                ),
            )
        }
        mutation_type = change.mutation_type
        if mutation_type == CollaborationMutationType.PLAN_GEOMETRY.value:
            return lambda callback: self._queue_plan_geometry(
                database_id,
                bid_uid,
                callback,
                (
                    [
                        (uid, list(position))
                        for uid, position in payload["takeoff_positions"]
                    ],
                    [(uid, rotation) for uid, rotation in payload["takeoff_rotations"]],
                    [
                        (uid, annotation_type, list(position))
                        for uid, annotation_type, position in payload[
                            "annotation_positions"
                        ]
                    ],
                ),
                **context,
                **sent_as,
            )
        if mutation_type == CollaborationMutationType.PLAN_ITEMS_DELETE.value:
            return lambda callback: self.queue_plan_items_delete(
                database_id,
                bid_uid,
                list(payload["takeoff_uids"]),
                [(uid, kind) for uid, kind in payload["annotations"]],
                callback,
                **context,
                **sent_as,
            )
        if mutation_type in {
            CollaborationMutationType.TAKEOFF_PROPERTIES.value,
            CollaborationMutationType.ANNOTATION_UPDATE.value,
        }:
            return lambda callback: self.queue_plan_properties(
                database_id,
                bid_uid,
                payload["property_kind"],
                json.loads(payload["updates_json"]),
                callback,
                **context,
                **sent_as,
            )
        if mutation_type == CollaborationMutationType.PAGE_SETTINGS.value:
            return lambda callback: self.queue_page_settings(
                database_id,
                bid_uid,
                payload["setting_kind"],
                json.loads(payload["updates_json"]),
                callback,
                owning_surface=change.owning_surface,
                **sent_as,
            )
        return None

    def _waiting_replay_callback(
        self, change: WaitingSqlChange
    ) -> Callable[[QueuedMutationResult], None]:
        def report(result: QueuedMutationResult) -> None:
            told_or_wanted = (
                result.outlasted_a_close
                or result.message
                == SQL_COLLABORATION_COORDINATOR_MESSAGE_THE_QUEUED_SQL_MUTATION_WAS_CANCELLED
            )
            if not told_or_wanted and result.outcome_status in {
                MutationOutcomeStatus.REJECTED,
                MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                MutationOutcomeStatus.CONFLICT,
                MutationOutcomeStatus.CANCELLED_BEFORE_START,
            }:
                message = SQL_COLLABORATION_COORDINATOR_MESSAGE_CHANGES_MADE_BEFORE_THE_RESTART_NOT_SENT.format(
                    kinds=waiting_change_kinds((change.mutation_type,))
                )
                if (
                    result.outcome_status
                    == MutationOutcomeStatus.CANCELLED_BEFORE_START
                ):
                    message = f"{message} {result.message}".rstrip()
                self._event_bus.publish(
                    AppEvents.STATUS_NOTICE,
                    message=message,
                    unsaved_change=(
                        result.conflict is None
                        or result.conflict.kind == SynchronizationConflictKind.LEASE
                    ),
                )

        return report

    def queue_page_settings(
        self,
        database_id: str,
        bid_uid: str,
        setting_kind: str,
        updates: list,
        callback: Callable[[QueuedMutationResult], None],
        *,
        owning_surface: str = "main-plan",
        edit_lease_handle: EditLeaseHandle | None = None,
        replay: _ReplayedWrite | None = None,
        bases: tuple[SettingBase, ...] = (),
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        if setting_kind == "layer_show":
            page_uids = ()
            resources = tuple(
                ResourceRef("layer", str(update[0]), bid_value)
                for update in updates
                if update and update[0]
            )
        else:
            page_uids = tuple(
                dict.fromkeys(
                    str(update[0]) for update in updates if update and update[0]
                )
            )
            resources = tuple(
                ResourceRef("page", page_uid, bid_value) for page_uid in page_uids
            )
        effective_owning_surface = (
            edit_lease_handle.owning_surface
            if edit_lease_handle is not None
            else owning_surface
        )
        if replay is None and not bases:
            bases = self.capture_setting_bases(
                database_id,
                bid_uid,
                setting_kind,
                tuple(resource.resource_id for resource in resources),
            )
        payload = replace(
            PageSettingsPayload.from_updates(setting_kind, updates),
            page_scales=(
                replay.page_scales
                if replay
                else tuple(
                    (base.resource.resource_id, *base.page_scale, ())
                    for base in bases
                    if base.page_scale
                )
            ),
        )
        request = QueuedMutationRequest(
            database_id=database_id,
            operation_id=replay.operation_id if replay else str(uuid.uuid4()),
            mutation_type=CollaborationMutationType.PAGE_SETTINGS,
            owning_surface=effective_owning_surface,
            resources=resources,
            bid_uid=bid_value,
            page_uid=page_uids[0] if len(page_uids) == 1 else "",
            payload=payload,
            edit_lease_handle=edit_lease_handle,
            compares_settings=bool(bases),
        )

        def save(recorder, kept=resources):
            kept_uids = {resource.resource_id for resource in kept}
            decoded = [
                update
                for update in payload.decoded_updates()
                if str(update[0]) in kept_uids
            ]
            if setting_kind == "scale":
                success = all(
                    self._save_page_scale.execute(
                        database_id,
                        str(page_uid),
                        float(sf1),
                        float(sf2),
                    )
                    for page_uid, sf1, sf2 in decoded
                )
            elif setting_kind == "show_mode":
                success = all(
                    self._save_page_show_mode.execute(
                        database_id,
                        str(page_uid),
                        int(show_mode),
                    )
                    for page_uid, show_mode in decoded
                )
            elif setting_kind == "overlay_image":
                success = all(
                    self._save_page_overlay_image.execute(
                        database_id,
                        str(page_uid),
                        str(path),
                    )
                    for page_uid, path in decoded
                )
            elif setting_kind == "overlay_rect":
                success = all(
                    self._save_page_overlay_rect.execute(
                        database_id,
                        str(page_uid),
                        self._stored_overlay_rect(
                            database_id,
                            payload.page_scales,
                            page_uid,
                            [float(value) for value in rect],
                        ),
                    )
                    for page_uid, rect in decoded
                )
            elif setting_kind == "overlay_placement":
                success = all(
                    self._save_page_overlay_placement.execute(
                        database_id,
                        str(page_uid),
                        self._stored_overlay_rect(
                            database_id,
                            payload.page_scales,
                            page_uid,
                            [float(value) for value in rect],
                        ),
                        float(rotation),
                        bool(resized),
                        float(deskew),
                    )
                    for page_uid, rect, rotation, resized, deskew in decoded
                )
            elif setting_kind == "invert":
                success = all(
                    self._save_page_invert.execute(
                        database_id,
                        str(page_uid),
                        bool(invert),
                    )
                    for page_uid, invert in decoded
                )
            elif setting_kind == "bitonal":
                success = all(
                    self._save_page_bitonal.execute(
                        database_id,
                        str(page_uid),
                        bool(bitonal),
                    )
                    for page_uid, bitonal in decoded
                )
            elif setting_kind == "image_adjustments":
                values = {
                    (
                        int(rotation),
                        bool(flip_x),
                        bool(flip_y),
                        bool(invert),
                        bool(bitonal),
                    )
                    for (
                        _page_uid,
                        rotation,
                        flip_x,
                        flip_y,
                        invert,
                        bitonal,
                    ) in decoded
                }
                if len(values) != 1:
                    raise page_image_batch_requires_one_adjustment()
                rotation, flip_x, flip_y, invert, bitonal = values.pop()
                success = self._save_page_image_adjustments.execute(
                    database_id,
                    [str(update[0]) for update in decoded],
                    rotation,
                    flip_x,
                    flip_y,
                    invert,
                    bitonal,
                )
            elif setting_kind == "area":
                success = all(
                    self._save_page_area.execute(
                        database_id,
                        str(page_uid),
                        str(area_uid),
                    )
                    for page_uid, area_uid in decoded
                )
            elif setting_kind == "name":
                success = all(
                    self._save_page_name.execute(
                        database_id,
                        str(page_uid),
                        str(name),
                    )
                    for page_uid, name in decoded
                )
            elif setting_kind == "layer_show":
                success = all(
                    self._update_layer_show.execute(
                        database_id,
                        str(layer_uid),
                        bool(show),
                        bid_uid=bid_uid,
                    )
                    for layer_uid, show in decoded
                )
            else:
                raise unsupported_page_setting_mutation()
            if not success:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PAGE_SETTING_UPDATE_WAS_INCOMPLETE
                )
            for resource in kept:
                recorder.record(
                    resource,
                    ChangeOperation.UPDATE,
                    changed_fields=(setting_kind,),
                )
            return True

        def authoritative(left_out=()):
            left_out_uids = {resource.resource_id for resource in left_out}
            return AuthoritativeMutationResult(
                updated_resources=tuple(
                    resource for resource in resources if resource not in left_out
                ),
                affected_page_uids=tuple(
                    page_uid for page_uid in page_uids if page_uid not in left_out_uids
                ),
                affected_families=(
                    "layers" if setting_kind == "layer_show" else "pages",
                ),
                left_out_resources=left_out,
            )

        if bases:
            return self._queue_setting_write(
                _SettingWrite(
                    request,
                    bases,
                    save,
                    authoritative,
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PAGE_SETTING,
                    leaves_out_changed=len(bases) > 1,
                ),
                callback,
            )

        def execute() -> MutationExecutionResult:
            mutation = self._execute_database_mutation(
                database_id,
                resources,
                save,
                operation_id=request.operation_id,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                publish_conflict_event=False,
                guards=MutationGuards(
                    captured_versions=replay.expected_versions if replay else ()
                ),
            )
            return self._setting_result(
                mutation,
                authoritative,
                PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PAGE_SETTING,
            )

        return self._sql_collaboration_provider().queue_request(
            request,
            execute,
            callback,
        )

    @staticmethod
    def _setting_result(
        mutation: DatabaseMutationResult,
        authoritative_result: Callable[[], AuthoritativeMutationResult],
        rejected_message: str,
    ) -> MutationExecutionResult:
        committed = mutation.outcome_status == MutationOutcomeStatus.COMMITTED
        message = "" if committed else rejected_message
        if mutation.conflict is not None:
            message = mutation.conflict.reason
        return MutationExecutionResult(
            outcome_status=mutation.outcome_status,
            authoritative_result=authoritative_result() if committed else None,
            message=message,
            conflict=mutation.conflict,
            commit_attempted=mutation.commit_attempted,
            consumed_lock_tokens=mutation.consumed_lock_tokens,
            rejection_reason=mutation.rejection_reason,
        )

    def capture_setting_bases(
        self,
        database_id: str,
        bid_uid: str | None,
        setting_kind: str,
        uids: tuple[str, ...],
    ) -> tuple[SettingBase, ...]:
        if (
            not self._stored_setting_readers
            or bid_uid is None
            or self._project_data.get_current_bid_ref()
            != BidRef(database_id, str(bid_uid))
            or not self.uses_sql_collaboration_mutations(database_id)
        ):
            return ()
        shown = self._shown_settings(setting_kind, uids)
        if len(shown) != len(set(uids)):
            return ()
        resource_type = _setting_resource_type(setting_kind)
        resources = tuple(
            ResourceRef(resource_type, uid, int(bid_uid)) for uid in shown
        )
        versions = (
            dict(self._concurrency_tokens.tokens_for_resources(database_id, resources))
            if self._database_capability_service.is_editable(database_id)
            else {}
        )
        bases = tuple(
            self._setting_bases.capture(
                database_id,
                resource,
                shown[resource.resource_id],
                versions.get(resource),
            )
            for resource in resources
        )
        if setting_kind in _OVERLAY_POSITION_KINDS:
            for base in bases:
                page = self._project_data.get_page(base.resource.resource_id)
                base.page_scale = _page_scale(page)
        return bases

    def _shown_settings(
        self, setting_kind: str, uids: tuple[str, ...]
    ) -> dict[str, dict[str, object]]:
        if setting_kind in _LAYER_SETTING_KINDS:
            return {
                str(layer.uid): {"show": bool(layer.show)}
                for layer in self._project_data.get_bid_layer_snapshot()
                if str(layer.uid) in uids
            }
        shown = {}
        areas = self._project_data.get_page_area_selections()
        for uid in uids:
            page = self._project_data.get_page(uid)
            if page is not None:
                settings = _page_settings(page, areas.get(uid))
                shown[uid] = {
                    name: settings[name] for name in _SETTING_GROUPS[setting_kind]
                }
        return shown

    def _queue_setting_write(
        self,
        write: _SettingWrite,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        def answer(result: QueuedMutationResult) -> None:
            if result.outcome_status not in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                self._setting_bases.answered(write.bases, write.request.operation_id)
            only_locked = result.conflict in write.locked.values()
            if only_locked:
                result = replace(result, message=self._report_locked_items(write))
            not_applied: Iterable[ResourceRef] = ()
            if (
                result.outcome_status == MutationOutcomeStatus.COMMITTED
                and result.authoritative_result is not None
            ):
                if write.left_out:
                    result = replace(
                        result,
                        authoritative_result=replace(
                            result.authoritative_result,
                            left_out_resources=tuple(sorted(write.left_out)),
                        ),
                    )
                not_applied = result.authoritative_result.left_out_resources
            elif result.conflict is not None:
                not_applied = sorted(write.left_out - {result.conflict.resource})
            callback(result)
            for resource in not_applied:
                if resource in write.locked:
                    continue
                publish_synchronization_conflict(
                    self._event_bus,
                    _setting_conflict(result.database_id, resource),
                    (resource,),
                )
            if (
                write.locked
                and not only_locked
                and result.outcome_status
                in {MutationOutcomeStatus.COMMITTED, MutationOutcomeStatus.CONFLICT}
            ):
                self._event_bus.publish(
                    AppEvents.LOCK_REFUSAL_NOTICE,
                    message=self._report_locked_items(write),
                    unsaved_change=True,
                )

        return self._sql_collaboration_provider().queue_request(
            write.request,
            lambda: self._send_settings(write),
            answer,
        )

    def _report_locked_items(self, write: _SettingWrite) -> str:
        request = write.request
        locked = {resource.resource_id for resource in write.locked}
        pages = request.mutation_type == CollaborationMutationType.PAGE_SETTINGS
        listed_uids = ", ".join(sorted(locked))
        self.logger.info(
            PROJECT_WRITE_SERVICE_LOG_PAGES_WERE_LEFT_OUT_OF_A_PAGE_CHANGE.format(
                page_uids=listed_uids
            )
            if pages
            else PROJECT_WRITE_SERVICE_LOG_LAYERS_WERE_LEFT_OUT_OF_A_VISIBILITY_CHANGE.format(
                layer_uids=listed_uids
            )
        )
        names = []
        if self._project_data.get_current_bid_ref() == BidRef(
            request.database_id, str(request.bid_uid)
        ):
            names = [
                item.name
                for item in (
                    self._project_data.get_all_pages()
                    if pages
                    else self._project_data.get_bid_layer_snapshot()
                )
                if str(item.uid) in locked and item.name
            ]
        one, several, unnamed = (
            _LOCKED_PAGES_MESSAGES if pages else _LOCKED_LAYERS_MESSAGES
        )
        if len(names) != len(locked):
            return unnamed
        if len(names) == 1:
            return one.format(name=names[0])
        return several.format(names=", ".join(names))

    def _send_settings(self, write: _SettingWrite) -> MutationExecutionResult:
        database_id = write.request.database_id
        resources = tuple(base.resource for base in write.bases)
        versions = {base.resource: base.version for base in write.bases}
        compared = None in versions.values()
        left_out: set[ResourceRef] = set()
        refusals: Counter[ResourceRef] = Counter()
        write.locked.clear()
        write.left_out.clear()
        while True:
            if compared:
                self._setting_bases.comparing(write)
                tokens, deleted = self._concurrency_tokens.read_server_state(
                    database_id, resources
                )
                versions = dict(tokens)
                left_out |= deleted.union(set(resources).difference(versions))
            waiting = tuple(
                base for base in write.bases if base.resource not in left_out
            )
            if not waiting or (left_out and not write.leaves_out_changed):
                changed = left_out.difference(write.locked)
                if changed:
                    return self._setting_dropped(write, changed)
                return self._setting_refused(write.locked[min(write.locked)])
            attempt = _SettingAttempt(
                {base.resource: versions[base.resource] for base in waiting}, compared
            )
            try:
                mutation = self._execute_setting_attempt(write, waiting, attempt)
            except _SettingChangedElsewhere as elsewhere:
                changed = {elsewhere.resource}
                if write.leaves_out_changed:
                    changed = set(resources).difference(write.locked)
                return self._setting_dropped(write, changed)
            conflict = mutation.conflict
            if (
                conflict is not None
                and conflict.kind == SynchronizationConflictKind.LEASE
                and write.leaves_out_changed
                and conflict.resource in attempt.versions
            ):
                write.locked[conflict.resource] = conflict
                left_out.add(conflict.resource)
                continue
            if (
                conflict is None
                or conflict.kind != SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY
                or conflict.expected is None
            ):
                break
            if compared:
                refusals[conflict.resource] += 1
                if refusals[conflict.resource] == _MAX_SETTING_COMPARISONS:
                    if not write.leaves_out_changed:
                        break
                    left_out.add(conflict.resource)
            compared = True
        if mutation.commit_attempted:
            self._setting_bases.written(write, attempt, mutation)
        else:
            write.locked.clear()
        if mutation.commit_attempted and attempt.written:
            write.left_out.update(set(resources).difference(attempt.written))
        return self._setting_result(
            mutation,
            lambda: write.authoritative_result(tuple(sorted(write.left_out))),
            write.rejected_message,
        )

    def _setting_dropped(
        self, write: _SettingWrite, changed: set[ResourceRef]
    ) -> MutationExecutionResult:
        if write.leaves_out_changed:
            write.left_out.update(changed)
        return self._setting_refused(
            _setting_conflict(write.request.database_id, min(changed))
        )

    @staticmethod
    def _setting_refused(conflict: SynchronizationConflict) -> MutationExecutionResult:
        return MutationExecutionResult(
            outcome_status=MutationOutcomeStatus.CONFLICT,
            message=conflict.reason,
            conflict=conflict,
        )

    def _execute_setting_attempt(
        self,
        write: _SettingWrite,
        waiting: tuple[SettingBase, ...],
        attempt: _SettingAttempt,
    ) -> DatabaseMutationResult:
        request = write.request
        read = self._stored_setting_readers[waiting[0].resource.resource_type]

        def stored(resources: Iterable[ResourceRef]) -> dict[str, dict[str, object]]:
            return read(
                request.database_id,
                tuple(resource.resource_id for resource in resources),
            )

        def save(recorder: IMutationRecorder) -> object:
            attempt.before = stored(base.resource for base in waiting)
            kept = tuple(
                base.resource
                for base in waiting
                if not attempt.compared
                or base.matches(attempt.before.get(base.resource.resource_id))
            )
            if not kept or (len(kept) < len(waiting) and not write.leaves_out_changed):
                raise _SettingChangedElsewhere(
                    next(base.resource for base in waiting if base.resource not in kept)
                )
            value = write.save(recorder, kept)
            attempt.after = stored(kept)
            attempt.written = kept
            return value

        dropped = {base.resource for base in write.bases}.difference(attempt.versions)
        return self._execute_database_mutation(
            request.database_id,
            tuple(item for item in request.resources if item not in dropped),
            save,
            operation_id=request.operation_id,
            mutation_type=request.mutation_type.value,
            request_hash=request.request_hash,
            publish_conflict_event=False,
            guards=MutationGuards(
                captured_versions=tuple(
                    ExpectedResourceVersion(resource, version)
                    for resource, version in attempt.versions.items()
                ),
                checks_only_captured=True,
            ),
        )

    def _queue_project_write(
        self,
        database_id: str,
        bid_uid: str | None,
        payload: object,
        resources: tuple[ResourceRef, ...],
        callback: Callable[[QueuedMutationResult], None],
        work,
        authoritative_result,
        *,
        options: "_QueuedWriteOptions" = _DEFAULT_QUEUED_WRITE_OPTIONS,
    ) -> int:
        bid_value = int(bid_uid) if bid_uid else None
        edit_lease_handle = options.edit_lease_handle
        effective_owning_surface = (
            edit_lease_handle.owning_surface
            if edit_lease_handle is not None
            else options.owning_surface
        )
        request = QueuedMutationRequest(
            database_id=database_id,
            operation_id=str(uuid.uuid4()),
            mutation_type=options.mutation_type,
            owning_surface=effective_owning_surface,
            resources=resources,
            dependency_resources=options.dependency_resources,
            bid_uid=bid_value,
            page_uid=options.page_uid,
            payload=payload,
            edit_lease_handle=edit_lease_handle,
        )
        checked_resources, existing = _dependency_checks(
            resources, options.dependency_resources, options.value_dependency_types
        )
        guards = MutationGuards(
            block_bid_child_locks=options.block_bid_child_locks,
            block_bid_active_editors=options.block_bid_active_editors,
            captured_versions=options.captured_versions,
            required_existing=existing,
        )

        def execute() -> MutationExecutionResult:
            mutation = self._execute_database_mutation(
                database_id,
                checked_resources,
                work,
                operation_id=request.operation_id,
                mutation_type=request.mutation_type.value,
                request_hash=request.request_hash,
                publish_conflict_event=False,
                bid_lock_exempt=options.bid_lock_exempt,
                guards=guards,
            )
            authoritative = (
                authoritative_result(mutation.value)
                if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                else None
            )
            return MutationExecutionResult(
                outcome_status=mutation.outcome_status,
                created_resource_ids=(
                    authoritative.created_resource_ids if authoritative else ()
                ),
                authoritative_result=authoritative,
                message=(
                    mutation.conflict.reason
                    if mutation.conflict is not None
                    else (
                        ""
                        if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
                        else PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROJECT_UPDATE
                    )
                ),
                conflict=mutation.conflict,
                commit_attempted=mutation.commit_attempted,
                consumed_lock_tokens=mutation.consumed_lock_tokens,
                rejection_reason=mutation.rejection_reason,
            )

        return self._sql_collaboration_provider().queue_request(
            request,
            execute,
            callback,
        )

    def queue_project_import(
        self,
        database_id: str,
        target_project_uid: str | None,
        payload: ProjectImportPayload,
        import_work,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        resources = (
            ResourceRef("project_bids", target_project_uid or "orphan"),
            ResourceRef("condition_types_collection", "database"),
            ResourceRef("job_statuses_collection", "database"),
            ResourceRef("employees_collection", "database"),
            ResourceRef("pay_classes_collection", "database"),
        )
        dependencies = (
            (ResourceRef("project", target_project_uid),) if target_project_uid else ()
        )

        def authoritative(value) -> AuthoritativeMutationResult:
            if not isinstance(value, dict):
                raise project_import_returned_no_result()
            mappings = []
            for result_name, projection_name in (
                ("project_uids", "projects"),
                ("bid_uids", "bids"),
                ("page_uids", "pages"),
                ("condition_uids", "conditions"),
                ("layer_uids", "layers"),
                ("area_uids", "areas"),
                ("takeoff_uids", "takeoffs"),
                ("annotation_uids", "annotations"),
            ):
                mapping = value.get(result_name)
                if not isinstance(mapping, dict):
                    raise project_import_result_missing(result_name)
                mappings.append(
                    (
                        projection_name,
                        tuple(
                            sorted(
                                (str(source), str(target))
                                for source, target in mapping.items()
                            )
                        ),
                    )
                )
            by_name = dict(mappings)
            created_ids = tuple(
                target
                for name, values in mappings
                if name != "projects"
                for _source, target in values
            )
            return AuthoritativeMutationResult(
                created_resource_ids=created_ids,
                created_uid_maps=tuple(mappings),
                updated_resources=resources,
                affected_page_uids=tuple(
                    target for _source, target in by_name["pages"]
                ),
                affected_condition_uids=tuple(
                    target for _source, target in by_name["conditions"]
                ),
                affected_families=(
                    "hierarchy",
                    "conditions",
                    "areas",
                    "pages",
                    "layers",
                    "takeoffs",
                    "annotations",
                    "cover_sheet",
                    "master_data",
                ),
            )

        return self._queue_project_write(
            database_id,
            None,
            payload,
            resources,
            callback,
            import_work,
            authoritative,
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=dependencies,
                owning_surface="project-import",
                mutation_type=CollaborationMutationType.PROJECT_IMPORT,
            ),
        )

    def queue_project_create(
        self,
        database_id: str,
        name: str,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        collection = ResourceRef("projects_collection", "database")
        payload = ProjectWritePayload.from_values("create_project", {"name": name})

        def create(recorder):
            new_uid = self._create_project.execute(database_id, name)
            if new_uid is None:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_CREATION_WAS_INCOMPLETE
                )
            resource = ResourceRef("project", str(new_uid))
            recorder.record(
                resource,
                ChangeOperation.CREATE,
                changed_fields=("name",),
            )
            recorder.record(collection, ChangeOperation.UPDATE)
            return str(new_uid)

        return self._queue_project_write(
            database_id,
            None,
            payload,
            (collection,),
            callback,
            create,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=(str(value),),
                created_uid_maps=(("projects", (("0", str(value)),)),),
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(owning_surface="project-tree"),
        )

    def queue_bid_create(
        self,
        database_id: str,
        project_uid: str | None,
        updates: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        updates = deepcopy(updates)
        collection = ResourceRef("project_bids", project_uid or "orphan")
        default_layers = ResourceRef("default_layers_collection", "database")
        master_dependencies = tuple(
            resource
            for resource in (
                (
                    ResourceRef("job_status", str(updates.get("job_status_uid")))
                    if updates.get("job_status_uid")
                    else None
                ),
                (
                    ResourceRef("employee", str(updates.get("estimator_uid")))
                    if updates.get("estimator_uid")
                    else None
                ),
            )
            if resource is not None
        )
        payload = ProjectWritePayload.from_values(
            "create_bid",
            {"project_uid": project_uid, "updates": dict(updates or {})},
        )

        def create(recorder):
            new_uid = self._create_bid.execute(database_id, project_uid, updates)
            if new_uid is None:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_CREATION_WAS_INCOMPLETE
                )
            bid_resource = ResourceRef("bid", str(new_uid), int(new_uid))
            recorder.record(bid_resource, ChangeOperation.CREATE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return str(new_uid)

        project_dependency = (
            (ResourceRef("project", str(project_uid)),) if project_uid else ()
        )
        return self._queue_project_write(
            database_id,
            None,
            payload,
            (collection,),
            callback,
            create,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=(str(value),),
                created_uid_maps=(("bids", (("0", str(value)),)),),
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset({"default_layers_collection"}),
                dependency_resources=(
                    default_layers,
                    *project_dependency,
                    *master_dependencies,
                ),
                owning_surface="new-project-dialog",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_project_rename(
        self,
        database_id: str,
        project_uid: str,
        name: str,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        resource = ResourceRef("project", str(project_uid))
        payload = ProjectWritePayload.from_values(
            "rename_project", {"project_uid": str(project_uid), "name": name}
        )

        def rename(recorder):
            if not self._rename_project.execute(database_id, project_uid, name):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_RENAME_WAS_INCOMPLETE
                )
            recorder.record(
                resource,
                ChangeOperation.UPDATE,
                changed_fields=("name",),
            )
            return True

        return self._queue_project_write(
            database_id,
            None,
            payload,
            (resource,),
            callback,
            rename,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=(resource,),
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(owning_surface="project-tree"),
        )

    def queue_bids_move(
        self,
        database_id: str,
        bid_uids: list[str],
        target_project_uid: str | None,
        callback: Callable[[QueuedMutationResult], None],
        *,
        original_project_uid: str | None = None,
    ) -> int:
        valid_uids = self._unique_nonempty_uids(bid_uids)
        if not valid_uids:
            raise queued_bid_move_requires()
        for bid_uid in valid_uids:
            self._require_unlocked_active_bid(database_id, bid_uid)
        resources = tuple(ResourceRef("bid", uid, int(uid)) for uid in valid_uids)
        collections = tuple(
            ResourceRef("project_bids", project_uid or "orphan")
            for project_uid in dict.fromkeys((original_project_uid, target_project_uid))
        )
        payload = ProjectWritePayload.from_values(
            "move_bids",
            {
                "bid_uids": valid_uids,
                "target_project_uid": target_project_uid,
                "original_project_uid": original_project_uid,
            },
        )

        def move(recorder):
            if not self._move_bids.execute(
                database_id,
                valid_uids,
                target_project_uid,
                original_project_uid,
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_MOVE_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(
                    resource,
                    ChangeOperation.MOVE,
                    changed_fields=("project_uid",),
                )
            for collection in collections:
                recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            valid_uids[0],
            payload,
            resources,
            callback,
            move,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=resources,
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=collections,
                owning_surface="project-tree",
            ),
        )

    def queue_bids_duplicate(
        self,
        database_id: str,
        bid_uids: list[str],
        target_project_uid: str | None,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        valid_uids = self._unique_nonempty_uids(bid_uids)
        if not valid_uids:
            raise queued_bid_duplication_requires()
        sources = tuple(ResourceRef("bid", uid, int(uid)) for uid in valid_uids)
        collection = ResourceRef("project_bids", target_project_uid or "orphan")
        payload = ProjectWritePayload.from_values(
            "duplicate_bids",
            {
                "bid_uids": valid_uids,
                "target_project_uid": target_project_uid,
            },
        )

        left_out_notes = LeftOutNotes()

        def duplicate(recorder):
            left_out_notes.count = 0
            new_uids = []
            for bid_uid in valid_uids:
                new_uid = self._duplicate_bid.execute(
                    database_id, bid_uid, left_out_notes
                )
                if new_uid is None:
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_DUPLICATION_WAS_INCOMPLETE
                    )
                new_uids.append(str(new_uid))
            if not self._move_bids.execute(
                database_id,
                new_uids,
                target_project_uid,
                None,
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DUPLICATED_BID_ASSIGNMENT_WAS_INCOMPLETE
                )
            for new_uid in new_uids:
                recorder.record(
                    ResourceRef("bid", new_uid, int(new_uid)),
                    ChangeOperation.CREATE,
                )
            recorder.record(collection, ChangeOperation.UPDATE)
            return {
                "copied_bid_uids": new_uids,
                "notes_left_out": left_out_notes.count,
            }

        return self._queue_project_write(
            database_id,
            valid_uids[0],
            payload,
            sources,
            callback,
            duplicate,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=tuple(value["copied_bid_uids"]),
                created_uid_maps=(
                    (
                        "bids",
                        tuple(
                            zip(
                                valid_uids,
                                value["copied_bid_uids"],
                                strict=False,
                            )
                        ),
                    ),
                ),
                affected_families=("hierarchy",),
                notes_left_out=value["notes_left_out"],
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=(collection,),
                owning_surface="project-tree",
                block_bid_child_locks=True,
            ),
        )

    def queue_bids_delete(
        self,
        database_id: str,
        bid_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        valid_uids = self._unique_nonempty_uids(bid_uids)
        if not valid_uids:
            raise queued_bid_deletion_requires()
        resources = tuple(ResourceRef("bid", uid, int(uid)) for uid in valid_uids)
        collection = ResourceRef("projects_collection", "database")
        payload = ProjectWritePayload.from_values(
            "delete_bids", {"bid_uids": valid_uids}
        )

        def delete(recorder):
            if not self._delete_bids.execute(database_id, valid_uids):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_DELETION_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.DELETE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            valid_uids[0],
            payload,
            resources,
            callback,
            delete,
            lambda _value: AuthoritativeMutationResult(
                deleted_resources=resources,
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=(collection,),
                owning_surface="project-tree",
                block_bid_child_locks=True,
                block_bid_active_editors=True,
            ),
        )

    def queue_projects_delete(
        self,
        database_id: str,
        project_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        valid_uids = self._unique_nonempty_uids(project_uids)
        if not valid_uids:
            raise queued_project_deletion_requires()
        if self._bid_write_guard.blocks_active_locked_bid_project_delete(
            database_id, valid_uids
        ):
            raise ActiveBidLockedError
        project_resources = tuple(ResourceRef("project", uid) for uid in valid_uids)
        bid_resources = tuple(
            ResourceRef("bid", uid, int(uid))
            for uid in self._project_data.get_project_bid_uids(database_id, valid_uids)
        )
        collection = ResourceRef("projects_collection", "database")
        resources = project_resources + bid_resources
        payload = ProjectWritePayload.from_values(
            "delete_projects", {"project_uids": valid_uids}
        )

        def delete(recorder):
            if not self._delete_projects.execute(database_id, valid_uids):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PROJECT_DELETION_WAS_INCOMPLETE
                )
            for resource in project_resources:
                recorder.record(resource, ChangeOperation.DELETE)
            for resource in bid_resources:
                recorder.record(
                    resource,
                    ChangeOperation.MOVE,
                    changed_fields=("project_uid",),
                )
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            None,
            payload,
            resources or (collection,),
            callback,
            delete,
            lambda _value: AuthoritativeMutationResult(
                deleted_resources=project_resources,
                updated_resources=bid_resources,
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=(collection,),
                owning_surface="project-tree",
                block_bid_child_locks=True,
                block_bid_active_editors=True,
            ),
        )

    def edit_versions(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[ExpectedResourceVersion, ...]:
        return self._concurrency_tokens.expected_versions(database_id, resources)

    def queue_bid_job_status_update(
        self,
        database_id: str,
        bid_uid: str,
        job_status_uid: str,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
        opened_versions: tuple[ExpectedResourceVersion, ...] = (),
    ) -> int:
        bid_value = int(bid_uid)
        resource = ResourceRef("bid", bid_uid, bid_value)
        payload = ProjectWritePayload.from_values(
            "update_bid_job_status",
            {"bid_uid": bid_uid, "job_status_uid": job_status_uid},
        )

        def update(recorder):
            if not self._update_bid_job_status.execute(
                database_id, bid_uid, job_status_uid
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_JOB_STATUS_UPDATE_WAS
                )
            recorder.record(
                resource,
                ChangeOperation.UPDATE,
                changed_fields=("job_status_uid",),
            )
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (resource,),
            callback,
            update,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=(resource,),
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(
                captured_versions=opened_versions,
                owning_surface="project-tree",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_bid_areas_save(
        self,
        database_id: str,
        bid_uid: str,
        changes,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        changes = replace(
            changes,
            new=[replace(area) for area in changes.new],
            updated=[replace(area) for area in changes.updated],
            deleted_uids=list(changes.deleted_uids),
        )
        bid_value = int(bid_uid)
        collection = ResourceRef("areas_collection", bid_uid, bid_value)
        updated_resources = tuple(
            ResourceRef("area", str(area.uid), bid_value) for area in changes.updated
        )
        deleted_resources = tuple(
            ResourceRef("area", str(area_uid), bid_value)
            for area_uid in changes.deleted_uids
        )
        resources = updated_resources + deleted_resources
        payload = ProjectWritePayload.from_values(
            "save_bid_areas",
            {
                "new": [asdict(area) for area in changes.new],
                "updated": [asdict(area) for area in changes.updated],
                "deleted_uids": [str(uid) for uid in changes.deleted_uids],
            },
        )

        def save(recorder):
            uid_map = self._save_bid_areas.execute(database_id, bid_uid, changes)
            if uid_map is None or uid_map is False:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_AREA_UPDATE_WAS_INCOMPLETE
                )
            missing = [area.uid for area in changes.new if area.uid not in uid_map]
            if missing:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_AREA_UPDATE_RETURNED_AN
                )
            created_resources = tuple(
                ResourceRef("area", str(uid_map[area.uid]), bid_value)
                for area in changes.new
            )
            for resource in created_resources:
                recorder.record(resource, ChangeOperation.CREATE)
            for resource in updated_resources:
                recorder.record(resource, ChangeOperation.UPDATE)
            for resource in deleted_resources:
                recorder.record(resource, ChangeOperation.DELETE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return {
                "uid_map": {str(key): str(value) for key, value in uid_map.items()},
                "created_resources": created_resources,
            }

        def completed(result: QueuedMutationResult) -> None:
            if result.outcome_status in (
                MutationOutcomeStatus.COMMITTED,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            ):
                self._publish_deleted_bid_areas(
                    database_id,
                    bid_uid,
                    tuple(resource.resource_id for resource in deleted_resources),
                )
            callback(result)

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources or (collection,),
            completed,
            save,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=tuple(
                    resource.resource_id for resource in value["created_resources"]
                ),
                created_uid_maps=(("areas", tuple(sorted(value["uid_map"].items()))),),
                updated_resources=updated_resources,
                deleted_resources=deleted_resources,
                affected_families=("areas",),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=(collection,),
                owning_surface="bid-areas-dialog",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_cover_sheet_save(
        self,
        database_id: str,
        bid_uid: str,
        updates: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
        opened_versions: tuple[ExpectedResourceVersion, ...] = (),
        opens_locked_bid: bool = False,
    ) -> int:
        opens_locked_bid = opens_locked_bid and "job_status_uid" in updates
        if not opens_locked_bid:
            self._require_unlocked_active_bid(database_id, bid_uid)
        updates = deepcopy(updates)
        bid_value = int(bid_uid)
        bid_resource = ResourceRef("bid", bid_uid, bid_value)
        page_collection = ResourceRef("pages_collection", bid_uid, bid_value)
        condition_collection = ResourceRef("conditions_collection", bid_uid, bid_value)
        takeoff_collection = ResourceRef("takeoffs_collection", bid_uid, bid_value)
        annotation_collection = ResourceRef(
            "annotations_collection", bid_uid, bid_value
        )
        cover_sheet_lock = ResourceRef("cover_sheet", bid_uid, bid_value)
        master_dependencies = tuple(
            resource
            for resource in (
                (
                    ResourceRef("job_status", str(updates.get("job_status_uid")))
                    if updates.get("job_status_uid")
                    else None
                ),
                (
                    ResourceRef("employee", str(updates.get("estimator_uid")))
                    if updates.get("estimator_uid")
                    else None
                ),
            )
            if resource is not None
        )
        payload = ProjectWritePayload.from_values(
            "save_cover_sheet", dict(updates or {})
        )
        page_uids = tuple(
            dict.fromkeys(
                str(uid)
                for uid in (
                    list(updates.get("deleted_page_uids") or ())
                    + [
                        page.get("uid")
                        for page in (updates.get("pages") or ())
                        if page.get("uid") is not None
                    ]
                )
                if uid
            )
        )

        def save(recorder):
            if not self._save_cover_sheet.execute(database_id, bid_uid, updates):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_COVER_SHEET_UPDATE_WAS_INCOMPLETE
                )
            recorder.record(cover_sheet_lock, ChangeOperation.UPDATE)
            recorder.record(bid_resource, ChangeOperation.UPDATE)
            recorder.record(page_collection, ChangeOperation.UPDATE)
            recorder.record(condition_collection, ChangeOperation.UPDATE)
            recorder.record(takeoff_collection, ChangeOperation.UPDATE)
            recorder.record(annotation_collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (cover_sheet_lock,),
            callback,
            save,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=(
                    cover_sheet_lock,
                    bid_resource,
                    page_collection,
                    condition_collection,
                    takeoff_collection,
                    annotation_collection,
                ),
                affected_page_uids=page_uids,
                affected_families=(
                    "hierarchy",
                    "pages",
                    "conditions",
                    "takeoffs",
                    "annotations",
                ),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=(
                    bid_resource,
                    page_collection,
                    condition_collection,
                    takeoff_collection,
                    annotation_collection,
                    *master_dependencies,
                ),
                captured_versions=opened_versions,
                owning_surface="cover-sheet-dialog",
                edit_lease_handle=edit_lease_handle,
                bid_lock_exempt=opens_locked_bid,
            ),
        )

    def queue_condition_types_save(
        self,
        database_id: str,
        changes: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        values = deepcopy(changes or {})
        new_items = list(values.get("new") or ())
        updated_items = list(values.get("updated") or ())
        deleted_uids = self._unique_nonempty_uids(values.get("deleted_uids") or [])
        if not new_items and not updated_items and not deleted_uids:
            raise queued_condition_type_update_requires_changes()
        collection = ResourceRef("condition_types_collection", "database")
        updated_resources = tuple(
            ResourceRef("condition_type", str(item["uid"])) for item in updated_items
        )
        deleted_resources = tuple(
            ResourceRef("condition_type", uid) for uid in deleted_uids
        )
        payload = ProjectWritePayload.from_values(
            "save_condition_types",
            {
                "new": new_items,
                "updated": updated_items,
                "deleted_uids": deleted_uids,
            },
        )

        def save(recorder):
            validation = self.validate_condition_types_delete(database_id, deleted_uids)
            if validation.failure_reason == "condition_type_usage_unavailable":
                raise condition_type_usage_could_not_be_read()
            if validation.blocked_uids:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_A_CONDITION_TYPE_IS_STILL_REFERENCED
                )
            uid_map = self._save_condition_types.execute(
                database_id,
                {
                    "new": new_items,
                    "updated": updated_items,
                    "deleted_uids": deleted_uids,
                },
            )
            if uid_map is None or uid_map is False:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_TYPE_UPDATE_WAS_INCOMPLETE
                )
            missing = [
                str(item["uid"])
                for item in new_items
                if str(item["uid"]) not in uid_map
            ]
            if missing:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_TYPE_UPDATE_RETURNED_AN
                )
            created_resources = tuple(
                ResourceRef("condition_type", str(uid_map[str(item["uid"])]))
                for item in new_items
            )
            for resource in created_resources:
                recorder.record(resource, ChangeOperation.CREATE)
            for resource in updated_resources:
                recorder.record(resource, ChangeOperation.UPDATE)
            for resource in deleted_resources:
                recorder.record(resource, ChangeOperation.DELETE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return {
                "uid_map": {str(key): str(value) for key, value in uid_map.items()},
                "created_resources": created_resources,
            }

        resources = updated_resources + deleted_resources
        return self._queue_project_write(
            database_id,
            None,
            payload,
            resources or (collection,),
            callback,
            save,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=tuple(
                    resource.resource_id for resource in value["created_resources"]
                ),
                created_uid_maps=(
                    ("condition_types", tuple(sorted(value["uid_map"].items()))),
                ),
                updated_resources=updated_resources,
                deleted_resources=deleted_resources,
                affected_families=("hierarchy",),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=(collection,),
                owning_surface="condition-types-dialog",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_default_layer_insert(
        self,
        database_id: str,
        name: str,
        after_sequence: int,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        collection = ResourceRef("default_layers_collection", "database")
        payload = ProjectWritePayload.from_values(
            "save_default_layers",
            {"operation": "insert", "name": name, "after_sequence": after_sequence},
        )

        def insert(recorder):
            new_uid = self._insert_layer.execute_default(
                database_id, name, after_sequence
            )
            if new_uid is None:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DEFAULT_LAYER_CREATION_WAS_INCOMPLETE
                )
            recorder.record(collection, ChangeOperation.UPDATE)
            return str(new_uid)

        return self._queue_project_write(
            database_id,
            None,
            payload,
            (collection,),
            callback,
            insert,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=(str(value),),
                created_uid_maps=(("default_layers", (("0", str(value)),)),),
                affected_families=("default_layers",),
            ),
            options=_QueuedWriteOptions(
                owning_surface="default-layers-dialog",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_default_layers_delete(
        self,
        database_id: str,
        layer_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        valid_uids = self._unique_nonempty_uids(layer_uids)
        if not valid_uids:
            raise queued_default_layer_deletion_requires_layers()
        collection = ResourceRef("default_layers_collection", "database")
        payload = ProjectWritePayload.from_values(
            "save_default_layers",
            {"operation": "delete", "layer_uids": valid_uids},
        )

        def delete(recorder):
            for layer_uid in valid_uids:
                if not self._delete_layer.execute_default(database_id, layer_uid):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_DEFAULT_LAYER_DELETION_WAS_INCOMPLETE
                    )
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            None,
            payload,
            (collection,),
            callback,
            delete,
            lambda _value: AuthoritativeMutationResult(
                deleted_resources=tuple(
                    ResourceRef("default_layers_collection", uid) for uid in valid_uids
                ),
                affected_families=("default_layers",),
            ),
            options=_QueuedWriteOptions(
                owning_surface="default-layers-dialog",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_default_layer_update(
        self,
        database_id: str,
        operation: str,
        values: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        if operation not in {"rename", "show", "show_all", "reorder"}:
            raise unsupported_default_layer_update()
        values = deepcopy(values)
        collection = ResourceRef("default_layers_collection", "database")
        payload = ProjectWritePayload.from_values(
            "save_default_layers", {"operation": operation, **values}
        )

        def update(recorder):
            if operation == "rename":
                success = self._update_layer_name.execute_default(
                    database_id, str(values["layer_uid"]), str(values["name"])
                )
            elif operation == "show":
                success = self._update_layer_show.execute_default(
                    database_id, str(values["layer_uid"]), bool(values["show"])
                )
            elif operation == "show_all":
                success = self._update_all_layers_show.execute_default(
                    database_id, bool(values["show"])
                )
            else:
                success = self._swap_layer_sequence.execute_default(
                    database_id,
                    str(values["layer_uid"]),
                    str(values["neighbor_uid"]),
                )
            if not success:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DEFAULT_LAYER_UPDATE_WAS_INCOMPLETE
                )
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            None,
            payload,
            (collection,),
            callback,
            update,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=(collection,),
                affected_families=("default_layers",),
            ),
            options=_QueuedWriteOptions(
                owning_surface="default-layers-dialog",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_job_statuses_save(
        self,
        database_id: str,
        changes: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        return self._queue_master_data_save(
            database_id,
            "job_statuses",
            "job_status",
            changes,
            self._save_job_statuses.execute,
            callback,
            edit_lease_handle=edit_lease_handle,
        )

    def queue_employees_save(
        self,
        database_id: str,
        changes: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        return self._queue_master_data_save(
            database_id,
            "employees",
            "employee",
            changes,
            self._save_employees.execute,
            callback,
            edit_lease_handle=edit_lease_handle,
        )

    def queue_pay_classes_save(
        self,
        database_id: str,
        changes: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        return self._queue_master_data_save(
            database_id,
            "pay_classes",
            "pay_class",
            changes,
            self._save_pay_classes.execute,
            callback,
            edit_lease_handle=edit_lease_handle,
        )

    def _queue_master_data_save(
        self,
        database_id: str,
        family: str,
        entity_type: str,
        changes: dict,
        save_use_case,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        values = deepcopy(changes or {})
        new_items = list(values.get("new") or ())
        updated_items = list(values.get("updated") or ())
        deleted_uids = self._unique_nonempty_uids(values.get("deleted_uids") or [])
        if not new_items and not updated_items and not deleted_uids:
            raise queued_master_data_update_requires_changes()

        def item_uid(item) -> str:
            if isinstance(item, dict):
                return str(item["uid"])
            return str(item.uid)

        serializable_new = [
            asdict(item) if not isinstance(item, dict) else dict(item)
            for item in new_items
        ]
        serializable_updated = [
            asdict(item) if not isinstance(item, dict) else dict(item)
            for item in updated_items
        ]
        collection_type = f"{family}_collection"
        collection = ResourceRef(collection_type, "database")
        hierarchy_collection = (
            ResourceRef("projects_collection", "database")
            if family in {"job_statuses", "employees"}
            else None
        )
        employee_collection = (
            ResourceRef("employees_collection", "database")
            if family == "pay_classes"
            else None
        )
        updated_resources = tuple(
            ResourceRef(entity_type, item_uid(item)) for item in updated_items
        )
        deleted_resources = tuple(ResourceRef(entity_type, uid) for uid in deleted_uids)
        payload = ProjectWritePayload.from_values(
            f"save_{family}",
            {
                "new": serializable_new,
                "updated": serializable_updated,
                "deleted_uids": deleted_uids,
            },
        )

        def save(recorder):
            uid_map = save_use_case(
                database_id,
                {
                    "new": new_items,
                    "updated": updated_items,
                    "deleted_uids": deleted_uids,
                },
            )
            if uid_map is None or uid_map is False:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_MASTER_DATA_UPDATE_WAS_INCOMPLETE
                )
            normalized_map = {
                str(key): str(value) for key, value in dict(uid_map).items()
            }
            missing = [
                item_uid(item)
                for item in new_items
                if item_uid(item) not in normalized_map
            ]
            if missing:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_MASTER_DATA_UPDATE_RETURNED_AN
                )
            created_resources = tuple(
                ResourceRef(entity_type, normalized_map[item_uid(item)])
                for item in new_items
            )
            for resource in created_resources:
                recorder.record(resource, ChangeOperation.CREATE)
            for resource in updated_resources:
                recorder.record(resource, ChangeOperation.UPDATE)
            for resource in deleted_resources:
                recorder.record(resource, ChangeOperation.DELETE)
            recorder.record(collection, ChangeOperation.UPDATE)
            if hierarchy_collection is not None:
                recorder.record(hierarchy_collection, ChangeOperation.UPDATE)
            if employee_collection is not None:
                recorder.record(employee_collection, ChangeOperation.UPDATE)
            return {
                "uid_map": normalized_map,
                "created_resources": created_resources,
            }

        resources = updated_resources + deleted_resources
        return self._queue_project_write(
            database_id,
            None,
            payload,
            resources or (collection,),
            callback,
            save,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=tuple(
                    resource.resource_id for resource in value["created_resources"]
                ),
                created_uid_maps=((family, tuple(sorted(value["uid_map"].items()))),),
                updated_resources=updated_resources,
                deleted_resources=deleted_resources,
                affected_families=tuple(
                    [family]
                    + (["hierarchy"] if hierarchy_collection else [])
                    + (["employees"] if employee_collection else [])
                ),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=tuple(
                    resource
                    for resource in (
                        collection,
                        hierarchy_collection,
                        employee_collection,
                    )
                    if resource is not None
                ),
                owning_surface=f"{family}-dialog",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_pages_delete(
        self,
        database_id: str,
        bid_uid: str,
        page_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
        *,
        owning_surface: str = "main-plan",
    ) -> int:
        valid_page_uids = self._unique_nonempty_uids(page_uids)
        if not valid_page_uids:
            raise queued_page_deletion_requires()
        self._require_unlocked_page_owners(database_id, bid_uid, valid_page_uids)
        bid_value = int(bid_uid)
        deleted_resources = {
            ResourceRef("page", page_uid, bid_value) for page_uid in valid_page_uids
        }
        for page_uid in valid_page_uids:
            deleted_resources.update(
                ResourceRef("takeoff", str(takeoff.uid), bid_value)
                for takeoff in self._project_data.get_page_takeoffs(page_uid)
            )
            deleted_resources.update(
                ResourceRef(
                    "annotation",
                    f"{annotation.annotation_type}/{annotation.uid}",
                    bid_value,
                )
                for annotation in self._project_data.get_page_annotations(page_uid)
            )
        resources = tuple(sorted(deleted_resources))
        dependency_resources = tuple(
            ResourceRef(resource_type, str(bid_uid), bid_value)
            for resource_type in (
                "pages_collection",
                "takeoffs_collection",
                "annotations_collection",
            )
        )
        payload = ProjectWritePayload.from_values(
            "delete_pages", {"page_uids": valid_page_uids}
        )

        def delete(recorder):
            if not self._delete_pages.execute(database_id, valid_page_uids):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_PAGE_DELETION_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.DELETE)
            for resource in dependency_resources:
                recorder.record(resource, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources,
            callback,
            delete,
            lambda _value: AuthoritativeMutationResult(
                deleted_resources=resources,
                affected_page_uids=tuple(valid_page_uids),
                affected_families=("pages", "takeoffs", "annotations"),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=dependency_resources,
                page_uid=valid_page_uids[0] if len(valid_page_uids) == 1 else "",
                owning_surface=owning_surface,
            ),
        )

    def queue_condition_create(
        self,
        database_id: str,
        bid_uid: str,
        spec: CreateConditionSpec,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        spec = deepcopy(spec)
        bid_value = int(bid_uid)
        collection = ResourceRef("conditions_collection", bid_uid, bid_value)
        payload = ProjectWritePayload.from_values(
            "create_condition", {"spec": asdict(spec)}
        )

        def create(recorder):
            new_uid = self._insert_condition.execute(database_id, bid_uid, spec)
            if new_uid is None:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_INSERTION_WAS_INCOMPLETE
                )
            resource = ResourceRef("condition", str(new_uid), bid_value)
            recorder.record(resource, ChangeOperation.CREATE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return str(new_uid)

        dependencies = []
        if spec.cdn_type_uid:
            dependencies.extend(
                (
                    ResourceRef("condition_type", str(spec.cdn_type_uid)),
                    ResourceRef("condition_types_collection", "database"),
                )
            )
        if spec.layer_uid:
            dependencies.append(ResourceRef("layer", str(spec.layer_uid), bid_value))
        if spec.folder_uid:
            dependencies.append(
                ResourceRef("condition_folder", str(spec.folder_uid), bid_value)
            )
        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (collection,),
            callback,
            create,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=(str(value),),
                created_uid_maps=(("conditions", (("0", str(value)),)),),
                affected_condition_uids=(str(value),),
                affected_families=("conditions",),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=tuple(dependencies),
                owning_surface="condition-sidebar",
            ),
        )

    def queue_conditions_delete(
        self,
        database_id: str,
        bid_uid: str,
        condition_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        valid_uids = self._unique_nonempty_uids(condition_uids)
        if not valid_uids:
            raise queued_condition_deletion_requires_a_condition()
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        resources = tuple(
            ResourceRef("condition", uid, bid_value) for uid in valid_uids
        )
        collection = ResourceRef("conditions_collection", bid_uid, bid_value)
        payload = ProjectWritePayload.from_values(
            "delete_conditions", {"condition_uids": valid_uids}
        )

        def delete(recorder):
            if not self._delete_conditions.execute(database_id, bid_uid, valid_uids):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_DELETION_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.DELETE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources,
            callback,
            delete,
            lambda _value: AuthoritativeMutationResult(
                deleted_resources=resources,
                affected_condition_uids=tuple(valid_uids),
                affected_families=("conditions",),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=(collection,), owning_surface="condition-sidebar"
            ),
        )

    def queue_conditions_duplicate(
        self,
        database_id: str,
        bid_uid: str,
        condition_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
        *,
        target_changes: dict | None = None,
        reassign_takeoffs: ConditionTakeoffReassignment | None = None,
    ) -> int:
        source_uids = self._unique_nonempty_uids(condition_uids)
        if not source_uids:
            raise queued_condition_duplicate_requires_a_condition()
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        collection = ResourceRef("conditions_collection", bid_uid, bid_value)
        changes = dict(target_changes or {})
        takeoff_resources, assignment_dependencies = (
            self._condition_duplicate_reassignment_resources(
                bid_uid, source_uids, reassign_takeoffs
            )
        )
        takeoff_ownership = (
            self._capture_plan_takeoff_ownership(
                database_id, bid_uid, reassign_takeoffs.takeoff_uids
            )
            if reassign_takeoffs is not None
            else ()
        )
        assignment_dependencies = (
            *assignment_dependencies,
            *(
                ResourceRef("takeoff", item.uid, bid_value)
                for item in takeoff_ownership
            ),
        )
        payload = ProjectWritePayload.from_values(
            "duplicate_conditions",
            {
                "condition_uids": source_uids,
                "target_changes": changes,
                "takeoff_ownership": [asdict(item) for item in takeoff_ownership],
                "reassign_takeoffs": (
                    asdict(reassign_takeoffs) if reassign_takeoffs else None
                ),
            },
        )
        dependencies = [ResourceRef("condition", uid, bid_value) for uid in source_uids]
        dependencies.extend(assignment_dependencies)
        folder_uid = changes.get("folder_uid")
        if folder_uid:
            dependencies.append(
                ResourceRef("condition_folder", str(folder_uid), bid_value)
            )
        cdn_type_uid = changes.get("cdn_type_uid")
        if cdn_type_uid:
            dependencies.append(ResourceRef("condition_type", str(cdn_type_uid)))
            dependencies.append(ResourceRef("condition_types_collection", "database"))
        captured_versions = ()
        if reassign_takeoffs is not None:
            guarded_resources = tuple(
                sorted({*takeoff_resources, *assignment_dependencies})
            )
            captured_versions = self._concurrency_tokens.expected_versions(
                database_id, guarded_resources
            )
            if {item.resource for item in captured_versions} != set(guarded_resources):
                raise ValueError(
                    PROJECT_WRITE_SERVICE_MESSAGE_RELOAD_THE_BID_BEFORE_DUPLICATING_AND_REASSIGNING
                )

        def duplicate(recorder):
            return self._apply_condition_duplicate(
                database_id,
                bid_uid,
                source_uids,
                recorder,
                target_changes=changes,
                reassign_takeoffs=reassign_takeoffs,
                takeoff_ownership=takeoff_ownership,
            )

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (collection, *takeoff_resources),
            callback,
            duplicate,
            lambda values: AuthoritativeMutationResult(
                created_resource_ids=tuple(values),
                created_uid_maps=(
                    (
                        "conditions",
                        tuple(zip(source_uids, tuple(values), strict=False)),
                    ),
                ),
                updated_resources=takeoff_resources,
                affected_page_uids=(
                    (reassign_takeoffs.page_uid,) if reassign_takeoffs else ()
                ),
                affected_condition_uids=(
                    tuple(dict.fromkeys((*source_uids, *values)))
                    if reassign_takeoffs
                    else tuple(values)
                ),
                affected_families=(
                    ("conditions", "takeoffs") if reassign_takeoffs else ("conditions",)
                ),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=_PLACEMENT_VALUE_DEPENDENCIES,
                dependency_resources=tuple(sorted(set(dependencies))),
                captured_versions=captured_versions,
                page_uid=reassign_takeoffs.page_uid if reassign_takeoffs else "",
                owning_surface="condition-sidebar",
            ),
        )

    def queue_conditions_update(
        self,
        database_id: str,
        bid_uid: str,
        condition_uids: list[str],
        changes: dict,
        callback: Callable[[QueuedMutationResult], None],
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> int:
        changes = deepcopy(changes)
        valid_uids = self._unique_nonempty_uids(condition_uids)
        if not valid_uids or not changes:
            raise queued_condition_update_requires_items()
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        resources = tuple(
            ResourceRef("condition", uid, bid_value) for uid in valid_uids
        )
        dependencies = []
        if changes.get("folder_uid"):
            dependencies.append(
                ResourceRef("condition_folder", str(changes["folder_uid"]), bid_value)
            )
        if changes.get("layer_uid"):
            dependencies.append(
                ResourceRef("layer", str(changes["layer_uid"]), bid_value)
            )
        if "cdn_type_uid" in changes:
            dependencies.append(ResourceRef("condition_types_collection", "database"))
            if changes.get("cdn_type_uid"):
                dependencies.append(
                    ResourceRef("condition_type", str(changes["cdn_type_uid"]))
                )
        changed_fields = self._condition_update_changed_fields(valid_uids, changes)
        payload = ProjectWritePayload.from_values(
            "update_conditions",
            {"condition_uids": valid_uids, "changes": changes},
        )

        def update(recorder):
            for condition_uid in valid_uids:
                updates = UpdateConditionDto()
                for field_name, value in changes.items():
                    updates.set(field_name, value)
                result = self._update_condition.execute(
                    database_id, bid_uid, condition_uid, updates
                )
                if not result.success:
                    raise RuntimeError(
                        result.error
                        or PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_UPDATE_WAS_INCOMPLETE
                    )
            for resource in resources:
                recorder.record(
                    resource,
                    ChangeOperation.UPDATE,
                    changed_fields=changed_fields,
                )
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources,
            callback,
            update,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=resources,
                affected_condition_uids=tuple(valid_uids),
                affected_families=("conditions",),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=tuple(dependencies),
                owning_surface="condition-sidebar",
                edit_lease_handle=edit_lease_handle,
            ),
        )

    def queue_conditions_renumber(
        self,
        database_id: str,
        bid_uid: str,
        ordered_condition_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        ordered_uids = self._unique_nonempty_uids(ordered_condition_uids)
        if not ordered_uids:
            raise queued_condition_reorder_requires_conditions()
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        collection = ResourceRef("conditions_collection", bid_uid, bid_value)
        resources = tuple(
            ResourceRef("condition", uid, bid_value) for uid in ordered_uids
        )
        payload = ProjectWritePayload.from_values(
            "renumber_conditions", {"condition_uids": ordered_uids}
        )

        def renumber(recorder):
            if not self._renumber_conditions.execute(
                database_id, bid_uid, ordered_uids
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_REORDER_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(
                    resource,
                    ChangeOperation.REORDER,
                    changed_fields=("ref_no",),
                )
            recorder.record(collection, ChangeOperation.REORDER)
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (collection,),
            callback,
            renumber,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=resources,
                affected_condition_uids=tuple(ordered_uids),
                affected_families=("conditions",),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=resources, owning_surface="condition-sidebar"
            ),
        )

    def _require_unlocked_active_bid(self, database_id: str, bid_uid: str) -> None:
        if self._bid_write_guard.blocks_active_locked_bid_write(database_id, bid_uid):
            raise ActiveBidLockedError

    def _require_unlocked_page_owners(
        self, database_id: str, bid_uid: str, page_uids: list[str]
    ) -> None:
        if self._bid_write_guard.active_locked_bid_ref_for(database_id) is None:
            return
        owners = {
            str(
                self._project_data.find_owning_bid_uid_for_page(database_id, page_uid)
                or bid_uid
            )
            for page_uid in page_uids
        }
        for owner in sorted(owners):
            self._require_unlocked_active_bid(database_id, owner)

    def queue_condition_folder_create(
        self,
        database_id: str,
        bid_uid: str,
        name: str,
        parent_uid: str | None,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        collection = ResourceRef("conditions_collection", bid_uid, bid_value)
        dependencies = (
            (ResourceRef("condition_folder", str(parent_uid), bid_value),)
            if parent_uid
            else ()
        )
        payload = ProjectWritePayload.from_values(
            "create_condition_folder",
            {"name": str(name), "parent_uid": parent_uid},
        )

        def create(recorder):
            new_uid = self._insert_condition_folder.execute(
                database_id, bid_uid, name, parent_uid
            )
            if new_uid is None:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_FOLDER_INSERTION_WAS_INCOMPLETE
                )
            resource = ResourceRef("condition_folder", str(new_uid), bid_value)
            recorder.record(resource, ChangeOperation.CREATE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return str(new_uid)

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (collection,),
            callback,
            create,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=(str(value),),
                created_uid_maps=(("condition_folders", (("0", str(value)),)),),
                affected_families=("conditions",),
            ),
            options=_QueuedWriteOptions(
                value_dependency_types=frozenset(),
                dependency_resources=dependencies,
                owning_surface="condition-sidebar",
            ),
        )

    def queue_condition_folder_rename(
        self,
        database_id: str,
        bid_uid: str,
        folder_uid: str,
        name: str,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        resource = ResourceRef("condition_folder", str(folder_uid), bid_value)
        payload = ProjectWritePayload.from_values(
            "rename_condition_folder",
            {"folder_uid": str(folder_uid), "name": str(name)},
        )

        def rename(recorder):
            if not self._rename_condition_folder.execute(database_id, folder_uid, name):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_FOLDER_RENAME_WAS_INCOMPLETE
                )
            recorder.record(resource, ChangeOperation.UPDATE, changed_fields=("name",))
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (resource,),
            callback,
            rename,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=(resource,),
                affected_families=("conditions",),
            ),
            options=_QueuedWriteOptions(owning_surface="condition-sidebar"),
        )

    def queue_condition_folders_delete(
        self,
        database_id: str,
        bid_uid: str,
        folder_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        valid_uids = self._unique_nonempty_uids(folder_uids)
        if not valid_uids:
            raise queued_folder_deletion_requires_a_folder()
        self._require_unlocked_active_bid(database_id, bid_uid)
        validation = self.validate_condition_folder_delete(
            database_id, bid_uid, valid_uids
        )
        if validation.blocked_uids:
            raise requested_condition_folder_is_still()
        bid_value = int(bid_uid)
        resources = tuple(
            ResourceRef("condition_folder", uid, bid_value) for uid in valid_uids
        )
        collection = ResourceRef("conditions_collection", bid_uid, bid_value)
        payload = ProjectWritePayload.from_values(
            "delete_condition_folders", {"folder_uids": valid_uids}
        )

        def delete(recorder):
            if not self._delete_condition_folders.execute(database_id, valid_uids):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_CONDITION_FOLDER_DELETION_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.DELETE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources,
            callback,
            delete,
            lambda _value: AuthoritativeMutationResult(
                deleted_resources=resources,
                affected_families=("conditions",),
            ),
            options=_QueuedWriteOptions(
                dependency_resources=(collection,), owning_surface="condition-sidebar"
            ),
        )

    def queue_layer_insert(
        self,
        database_id: str,
        bid_uid: str,
        name: str,
        after_sequence: int,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        collection = ResourceRef("layers_collection", bid_uid, bid_value)
        payload = ProjectWritePayload.from_values(
            "insert_layer",
            {"name": str(name), "after_sequence": int(after_sequence)},
        )

        def insert(recorder):
            new_uid = self._insert_layer.execute(
                database_id, bid_uid, name, after_sequence
            )
            if new_uid is None:
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_INSERTION_WAS_INCOMPLETE
                )
            recorder.record(
                ResourceRef("layer", str(new_uid), bid_value),
                ChangeOperation.CREATE,
            )
            recorder.record(collection, ChangeOperation.UPDATE)
            return str(new_uid)

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (collection,),
            callback,
            insert,
            lambda value: AuthoritativeMutationResult(
                created_resource_ids=(str(value),),
                created_uid_maps=(("layers", (("0", str(value)),)),),
                affected_families=("layers",),
            ),
        )

    def queue_layer_delete(
        self,
        database_id: str,
        bid_uid: str,
        layer_uid: str,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        return self.queue_layers_delete(
            database_id,
            bid_uid,
            [layer_uid],
            callback,
        )

    def queue_layers_delete(
        self,
        database_id: str,
        bid_uid: str,
        layer_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        valid_uids = self._unique_nonempty_uids(layer_uids)
        if not valid_uids:
            raise queued_layer_deletion_requires()
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        resources = tuple(ResourceRef("layer", uid, bid_value) for uid in valid_uids)
        collection = ResourceRef("layers_collection", bid_uid, bid_value)
        payload = ProjectWritePayload.from_values(
            "delete_layers", {"layer_uids": valid_uids}
        )

        def delete(recorder):
            for layer_uid in valid_uids:
                if not self._delete_layer.execute(database_id, layer_uid):
                    raise RuntimeError(
                        PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_DELETION_WAS_INCOMPLETE
                    )
            for resource in resources:
                recorder.record(resource, ChangeOperation.DELETE)
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources,
            callback,
            delete,
            lambda _value: AuthoritativeMutationResult(
                deleted_resources=resources,
                affected_families=("layers",),
            ),
            options=_QueuedWriteOptions(dependency_resources=(collection,)),
        )

    def queue_layer_reorder(
        self,
        database_id: str,
        bid_uid: str,
        layer_uid_a: str,
        layer_uid_b: str,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        collection = ResourceRef("layers_collection", bid_uid, bid_value)
        resources = tuple(
            ResourceRef("layer", str(uid), bid_value)
            for uid in (layer_uid_a, layer_uid_b)
        )
        payload = ProjectWritePayload.from_values(
            "swap_layers",
            {"layer_uid_a": str(layer_uid_a), "layer_uid_b": str(layer_uid_b)},
        )

        def reorder(recorder):
            if not self._swap_layer_sequence.execute(
                database_id, layer_uid_a, layer_uid_b, bid_uid=bid_uid
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_REORDER_WAS_INCOMPLETE
                )
            for resource in resources:
                recorder.record(resource, ChangeOperation.REORDER)
            recorder.record(collection, ChangeOperation.REORDER)
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            resources,
            callback,
            reorder,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=resources,
                affected_families=("layers",),
            ),
            options=_QueuedWriteOptions(dependency_resources=(collection,)),
        )

    def queue_all_layers_show(
        self,
        database_id: str,
        bid_uid: str,
        show: bool,
        layer_uids: list[str],
        callback: Callable[[QueuedMutationResult], None],
        *,
        owning_surface: str = "main-plan",
        bases: tuple[SettingBase, ...] = (),
    ) -> int:
        bid_value = int(bid_uid)
        collection = ResourceRef("layers_collection", bid_uid, bid_value)
        captured_layer_uids = tuple(dict.fromkeys(str(uid) for uid in layer_uids))
        if not captured_layer_uids:
            raise bulk_layer_visibility_update_requires_layer()
        self._require_unlocked_active_bid(database_id, bid_uid)
        payload = ProjectWritePayload.from_values(
            "update_all_layers_show",
            {"show": bool(show), "layer_uids": list(captured_layer_uids)},
        )

        bases = bases or self.capture_setting_bases(
            database_id, bid_uid, "all_layers_show", captured_layer_uids
        )

        def update(recorder, layers=()):
            if not self._update_all_layers_show.execute(
                database_id,
                bid_uid,
                bool(show),
                [layer.resource_id for layer in layers] or list(captured_layer_uids),
            ):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_BULK_LAYER_VISIBILITY_UPDATE_WAS
                )
            for resource in (*layers, collection):
                recorder.record(
                    resource,
                    ChangeOperation.UPDATE,
                    changed_fields=("show",),
                )
            return True

        if bases:
            return self._queue_setting_write(
                _SettingWrite(
                    QueuedMutationRequest(
                        database_id=database_id,
                        operation_id=str(uuid.uuid4()),
                        mutation_type=CollaborationMutationType.PROJECT_WRITE,
                        owning_surface=owning_surface,
                        resources=(collection,),
                        bid_uid=bid_value,
                        payload=payload,
                        compares_settings=True,
                    ),
                    bases,
                    update,
                    lambda left_out: AuthoritativeMutationResult(
                        updated_resources=(collection,),
                        affected_families=("layers",),
                        left_out_resources=left_out,
                    ),
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PROJECT_UPDATE,
                    leaves_out_changed=True,
                ),
                callback,
            )

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (collection,),
            callback,
            update,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=(collection,),
                affected_families=("layers",),
            ),
            options=_QueuedWriteOptions(owning_surface=owning_surface),
        )

    def queue_layer_rename(
        self,
        database_id: str,
        bid_uid: str,
        layer_uid: str,
        name: str,
        callback: Callable[[QueuedMutationResult], None],
    ) -> int:
        self._require_unlocked_active_bid(database_id, bid_uid)
        bid_value = int(bid_uid)
        resource = ResourceRef("layer", str(layer_uid), bid_value)
        payload = ProjectWritePayload.from_values(
            "rename_layer", {"layer_uid": str(layer_uid), "name": str(name)}
        )

        def rename(recorder):
            if not self._update_layer_name.execute(database_id, layer_uid, name):
                raise RuntimeError(
                    PROJECT_WRITE_SERVICE_MESSAGE_THE_LAYER_RENAME_WAS_INCOMPLETE
                )
            recorder.record(
                resource,
                ChangeOperation.UPDATE,
                changed_fields=("name",),
            )
            return True

        return self._queue_project_write(
            database_id,
            bid_uid,
            payload,
            (resource,),
            callback,
            rename,
            lambda _value: AuthoritativeMutationResult(
                updated_resources=(resource,),
                affected_families=("layers",),
            ),
        )

    def queue_page_setting_if_sql(
        self,
        database_id: str,
        page_uid: str,
        setting_kind: str,
        values: list,
        *,
        bid_uid: str | None = None,
        owning_surface: str = "main-plan",
        callback: Callable[[QueuedMutationResult], None] | None = None,
        bases: tuple[SettingBase, ...] = (),
    ) -> bool | None:
        if not self.uses_sql_collaboration_mutations(database_id):
            return None
        if setting_kind in {"bid_selected_page", "view_state"}:
            raise client_local_page_setting(setting_kind)
        if bid_uid is None:
            bid_uid = self._active_bid_uid_for(database_id)
        if bid_uid is None:
            return False
        if setting_kind == "all_layers_show" and str(bid_uid) != str(page_uid):
            return False

        def complete(result: QueuedMutationResult) -> None:
            if result.outcome_status not in {
                MutationOutcomeStatus.COMMITTED,
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                self.logger.warning(
                    "Queued page setting %s failed for %s: %s",
                    setting_kind,
                    page_uid,
                    result.outcome_status.value,
                )
            if callback is not None:
                callback(result)

        try:
            if setting_kind == "all_layers_show":
                if len(values) != _ALL_LAYERS_SHOW_VALUE_COUNT or not isinstance(
                    values[1], (list, tuple)
                ):
                    raise all_layers_visibility_update_requires()
                sequence = self.queue_all_layers_show(
                    database_id,
                    str(bid_uid),
                    bool(values[0]),
                    [str(uid) for uid in values[1]],
                    complete,
                    owning_surface=owning_surface,
                    bases=bases,
                )
            else:
                sequence = self.queue_page_settings(
                    database_id,
                    str(bid_uid),
                    setting_kind,
                    [[str(page_uid), *values]],
                    complete,
                    owning_surface=owning_surface,
                    bases=bases,
                )
        except ActiveBidLockedError:
            self.logger.warning(
                "Queued page setting %s for %s blocked: the active bid is locked",
                setting_kind,
                page_uid,
            )
            return False
        return sequence >= 0

    def delete_takeoffs(
        self,
        db_path: str,
        takeoff_uids: list[str],
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resources = tuple(
            ResourceRef("takeoff", str(uid), self._active_bid_uid_for(db_path))
            for uid in takeoff_uids
        )
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.DELETE,
            lambda: self._delete_takeoffs.execute(db_path, takeoff_uids),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def save_page_scale(
        self, db_path: str, page_uid: str, sf1: float, sf2: float
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        bid_uid = self._active_bid_uid_for(db_path)
        page = self._project_data.get_page(page_uid)
        resource = ResourceRef("page", page_uid, bid_uid)
        success = self._execute_boolean_edit(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_scale.execute(db_path, page_uid, sf1, sf2),
            ("scale",),
        )
        if not success:
            return False
        changed = self._project_data.apply_page_scales(
            BidRef(db_path, str(bid_uid)), (page,) if page is not None else (), sf1, sf2
        )
        if not changed:
            return self.reload_and_notify(
                db_path,
                image_sources_unchanged=True,
                page_scale_uids=(page_uid,),
            )
        self._event_bus.publish(
            AppEvents.PAGE_METADATA_CHANGED,
            database_id=db_path,
            bid_uid=str(bid_uid),
            page_uids=changed,
            changed_fields=("scale",),
        )
        return True

    def save_page_name(self, db_path: str, page_uid: str, name: str) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        bid_uid = self._active_bid_uid_for(db_path)
        page = self._project_data.get_page(page_uid)
        resource = ResourceRef("page", page_uid, bid_uid)
        success = self._execute_boolean_edit(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_name.execute(db_path, page_uid, name),
            ("name",),
        )
        if not success:
            return False
        if page is not None and self._project_data.apply_page_name(
            BidRef(db_path, str(bid_uid)), page, name
        ):
            self._event_bus.publish(
                AppEvents.PAGE_METADATA_CHANGED,
                database_id=db_path,
                bid_uid=str(bid_uid),
                page_uids=(page_uid,),
                changed_fields=("name",),
            )
            return True
        if not self.reload_and_notify(
            db_path, image_sources_unchanged=True, mesh_scene_unchanged=True
        ):
            self.logger.warning(
                PROJECT_WRITE_SERVICE_LOG_PAGE_WAS_RENAMED_IN_BUT_THE.format(
                    page_uid=page_uid, db_path=db_path
                )
            )
        return True

    def save_page_scales(
        self, db_path: str, page_uids: list[str], sf1: float, sf2: float
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        valid_page_uids = self._unique_nonempty_uids(page_uids)
        if not valid_page_uids:
            return False
        bid_uid = self._active_bid_uid_for(db_path)
        saved_page_uids = []
        pages = {uid: self._project_data.get_page(uid) for uid in valid_page_uids}

        def save_all(recorder):
            all_saved = True
            any_saved = False
            for page_uid in valid_page_uids:
                saved = self._save_page_scale.execute(db_path, page_uid, sf1, sf2)
                if saved:
                    any_saved = True
                    saved_page_uids.append(page_uid)
                    recorder.record(
                        ResourceRef("page", page_uid, bid_uid),
                        ChangeOperation.UPDATE,
                        changed_fields=("scale",),
                    )
                all_saved = saved and all_saved
            return any_saved, all_saved

        resources = tuple(ResourceRef("page", uid, bid_uid) for uid in valid_page_uids)
        mutation = self._execute_edit_mutation(db_path, resources, save_all)
        any_success, all_success = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            and mutation.value
            else (False, False)
        )
        if any_success:
            saved_pages = [pages[uid] for uid in saved_page_uids]
            changed = (
                self._project_data.apply_page_scales(
                    BidRef(db_path, str(bid_uid)), saved_pages, sf1, sf2
                )
                if all(page is not None for page in saved_pages)
                else ()
            )
            if changed:
                self._event_bus.publish(
                    AppEvents.PAGE_METADATA_CHANGED,
                    database_id=db_path,
                    bid_uid=str(bid_uid),
                    page_uids=changed,
                    changed_fields=("scale",),
                )
            elif not self.reload_and_notify(
                db_path,
                image_sources_unchanged=True,
                page_scale_uids=tuple(saved_page_uids),
            ):
                return False
        return all_success

    def save_page_show_mode(
        self,
        db_path: str,
        page_uid: str,
        show_mode: int,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resource = ResourceRef("page", page_uid, self._active_bid_uid_for(db_path))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_show_mode.execute(db_path, page_uid, show_mode),
            ("show_mode",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def save_page_overlay_image(
        self, db_path: str, page_uid: str, overlay_image_path: str
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        resource = ResourceRef("page", page_uid, self._active_bid_uid_for(db_path))
        success = self._execute_boolean_edit(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_overlay_image.execute(
                db_path, page_uid, overlay_image_path
            ),
            ("overlay_image",),
        )
        return self._reloaded_result(db_path, success)

    def save_page_overlay_rect_result(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
        publish_database_refreshed_after_write: bool = True,
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        resource = ResourceRef("page", page_uid, self._active_bid_uid_for(db_path))
        page_scales = self._shown_page_scales(db_path, resource.bid_uid, (page_uid,))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_overlay_rect.execute(
                db_path,
                page_uid,
                self._stored_overlay_rect(db_path, page_scales, page_uid, overlay_rect),
            ),
            ("overlay_rect",),
        )
        if not success:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        reload_success = True
        if publish_database_refreshed_after_write:
            reload_success = self.reload_and_notify(
                db_path, image_sources_unchanged=True
            )
        return WriteReloadResult(
            None,
            write_success=True,
            reload_success=reload_success,
        )

    def save_page_overlay_placement_result(
        self,
        db_path: str,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
        overlay_rotation: float,
        overlay_resized: bool,
        deskew_rotation: float,
        publish_database_refreshed_after_write: bool = True,
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        resource = ResourceRef("page", page_uid, self._active_bid_uid_for(db_path))
        page_scales = self._shown_page_scales(db_path, resource.bid_uid, (page_uid,))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_overlay_placement.execute(
                db_path,
                page_uid,
                self._stored_overlay_rect(db_path, page_scales, page_uid, overlay_rect),
                overlay_rotation,
                overlay_resized,
                deskew_rotation,
            ),
            ("overlay_placement",),
        )
        if not success:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        reload_success = True
        if publish_database_refreshed_after_write:
            reload_success = self.reload_and_notify(
                db_path, image_sources_unchanged=True
            )
        return WriteReloadResult(
            None,
            write_success=True,
            reload_success=reload_success,
        )

    def save_page_invert(self, db_path: str, page_uid: str, invert: bool) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resource = ResourceRef("page", page_uid, self._active_bid_uid_for(db_path))
        return self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_invert.execute(db_path, page_uid, invert),
            ("invert",),
        )

    def save_page_bitonal(self, db_path: str, page_uid: str, bitonal: bool) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resource = ResourceRef("page", page_uid, self._active_bid_uid_for(db_path))
        return self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_bitonal.execute(db_path, page_uid, bitonal),
            ("bitonal",),
        )

    def save_page_image_adjustments(
        self,
        db_path: str,
        page_uids: list[str],
        rotation: int,
        flip_x: bool,
        flip_y: bool,
        invert: bool,
        bitonal: bool,
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        valid_page_uids = self._unique_nonempty_uids(page_uids)
        if not valid_page_uids:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        resources = tuple(
            ResourceRef("page", uid, self._active_bid_uid_for(db_path))
            for uid in valid_page_uids
        )
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.UPDATE,
            lambda: self._save_page_image_adjustments.execute(
                db_path,
                valid_page_uids,
                rotation,
                flip_x,
                flip_y,
                invert,
                bitonal,
            ),
            ("image_adjustments",),
        )
        return self._reloaded_result(db_path, success)

    def save_page_area(
        self,
        db_path: str,
        page_uid: str,
        area_uid: str,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resource = ResourceRef("page", page_uid, self._active_bid_uid_for(db_path))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._save_page_area.execute(db_path, page_uid, area_uid),
            ("area",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def update_layer_show(
        self,
        db_path: str,
        layer_uid: str,
        show: bool,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resource = ResourceRef("layer", layer_uid, self._active_bid_uid_for(db_path))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._update_layer_show.execute(
                db_path, layer_uid, show, bid_uid=self._active_bid_uid_for(db_path)
            ),
            ("show",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def insert_layer(
        self, db_path: str, bid_uid: str, name: str, after_sequence: int
    ) -> str | None:
        result = self.insert_layer_result(db_path, bid_uid, name, after_sequence)
        return str(result.value) if result.success and result.value else None

    def insert_layer_result(
        self, db_path: str, bid_uid: str, name: str, after_sequence: int
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        collection = ResourceRef("layers_collection", bid_uid, int(bid_uid))

        def insert(recorder):
            new_uid = self._insert_layer.execute(db_path, bid_uid, name, after_sequence)
            if new_uid is not None:
                recorder.record(
                    ResourceRef("layer", str(new_uid), int(bid_uid)),
                    ChangeOperation.CREATE,
                )
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uid

        mutation = self._execute_database_mutation(db_path, (collection,), insert)
        new_uid = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if new_uid is None:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return WriteReloadResult(
            new_uid,
            write_success=True,
            reload_success=self.reload_and_notify(db_path),
        )

    def insert_default_layer_result(
        self, db_path: str, name: str, after_sequence: int
    ) -> WriteReloadResult:
        if self._is_write_blocked():
            return WriteReloadResult(None, write_success=False, reload_success=False)
        collection = ResourceRef("default_layers_collection", "database")

        def insert(recorder):
            new_uid = self._insert_layer.execute_default(db_path, name, after_sequence)
            if new_uid is not None:
                recorder.record(collection, ChangeOperation.UPDATE)
            return new_uid

        mutation = self._execute_database_mutation(db_path, (collection,), insert)
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or mutation.value is None
        ):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        new_uid = mutation.value
        return WriteReloadResult(
            new_uid,
            write_success=True,
            reload_success=self.reload_and_notify(db_path),
        )

    def delete_layer(
        self,
        db_path: str,
        layer_uid: str,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        resource = ResourceRef("layer", layer_uid, self._active_bid_uid_for(db_path))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.DELETE,
            lambda: self._delete_layer.execute(db_path, layer_uid),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def delete_layer_result(self, db_path: str, layer_uid: str) -> WriteReloadResult:
        if not self.delete_layer(
            db_path, layer_uid, publish_database_refreshed_after_write=False
        ):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return WriteReloadResult(
            None, write_success=True, reload_success=self.reload_and_notify(db_path)
        )

    def delete_layers(self, db_path: str, layer_uids: list[str]) -> BatchWriteResult:
        unique_uids = self._unique_nonempty_uids(layer_uids)
        result = BatchWriteResult(requested_uids=list(unique_uids))
        if not unique_uids:
            result.reload_success = False
            return result
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            result.failed_uids = list(unique_uids)
            return result
        bid_uid = self._active_bid_uid_for(db_path)

        def delete_all(recorder):
            for uid in unique_uids:
                if not self._delete_layer.execute(db_path, uid):
                    raise _BatchMemberRefused
                recorder.record(
                    ResourceRef("layer", uid, bid_uid),
                    ChangeOperation.DELETE,
                )
            return True

        return self._finish_batch_layer_delete(
            db_path,
            result,
            tuple(ResourceRef("layer", uid, bid_uid) for uid in unique_uids),
            delete_all,
        )

    def _finish_batch_layer_delete(
        self, db_path: str, result: BatchWriteResult, resources, delete_all
    ) -> BatchWriteResult:
        try:
            mutation = self._execute_database_mutation(db_path, resources, delete_all)
        except _BatchMemberRefused:
            mutation = None
        if (
            mutation is None
            or mutation.outcome_status != MutationOutcomeStatus.COMMITTED
        ):
            result.failed_uids = list(result.requested_uids)
            return result
        result.succeeded_uids = list(result.requested_uids)
        result.reload_success = self.reload_and_notify(db_path)
        return result

    def delete_default_layers(
        self, db_path: str, layer_uids: list[str]
    ) -> BatchWriteResult:
        unique_uids = self._unique_nonempty_uids(layer_uids)
        result = BatchWriteResult(requested_uids=list(unique_uids))
        if not unique_uids:
            result.reload_success = False
            return result
        if self._is_write_blocked():
            result.failed_uids = list(unique_uids)
            return result
        collection = ResourceRef("default_layers_collection", "database")

        def delete_all(recorder):
            for uid in unique_uids:
                if not self._delete_layer.execute_default(db_path, uid):
                    raise _BatchMemberRefused
            recorder.record(collection, ChangeOperation.UPDATE)
            return True

        return self._finish_batch_layer_delete(
            db_path, result, (collection,), delete_all
        )

    def update_all_layers_show(
        self,
        db_path: str,
        bid_uid: str,
        show: bool,
        layer_uids: list[str] | None = None,
        publish_database_refreshed_after_write: bool = True,
    ) -> bool:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return False
        collection = ResourceRef("layers_collection", bid_uid, int(bid_uid))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (collection,),
            ChangeOperation.UPDATE,
            lambda: self._update_all_layers_show.execute(
                db_path, bid_uid, show, layer_uids
            ),
            ("show",),
        )
        return self._reload_after_success(
            db_path, success, publish_database_refreshed_after_write
        )

    def update_all_default_layers_show(self, db_path: str, show: bool) -> bool:
        if self._is_write_blocked():
            return False
        success = self._execute_boolean_resource_mutation(
            db_path,
            (ResourceRef("default_layers_collection", "database"),),
            ChangeOperation.UPDATE,
            lambda: self._update_all_layers_show.execute_default(db_path, show),
            ("show",),
        )
        return self._reload_after_success(db_path, success)

    def swap_layer_sequence(
        self, db_path: str, layer_uid_a: str, layer_uid_b: str
    ) -> bool:
        return bool(self.swap_layer_sequence_result(db_path, layer_uid_a, layer_uid_b))

    def swap_layer_sequence_result(
        self, db_path: str, layer_uid_a: str, layer_uid_b: str
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        collection = ResourceRef(
            "layers_collection",
            str(self._active_bid_uid_for(db_path) or "database"),
            self._active_bid_uid_for(db_path),
        )
        success = self._execute_boolean_resource_mutation(
            db_path,
            (collection,),
            ChangeOperation.REORDER,
            lambda: self._swap_layer_sequence.execute(
                db_path,
                layer_uid_a,
                layer_uid_b,
                bid_uid=self._active_bid_uid_for(db_path),
            ),
        )
        if not success:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return WriteReloadResult(
            None, write_success=True, reload_success=self.reload_and_notify(db_path)
        )

    def swap_default_layer_sequence(
        self, db_path: str, layer_uid_a: str, layer_uid_b: str
    ) -> bool:
        if self._is_write_blocked():
            return False
        success = self._execute_boolean_resource_mutation(
            db_path,
            (ResourceRef("default_layers_collection", "database"),),
            ChangeOperation.REORDER,
            lambda: self._swap_layer_sequence.execute_default(
                db_path, layer_uid_a, layer_uid_b
            ),
        )
        return self._reload_after_success(db_path, success)

    def update_layer_name(self, db_path: str, layer_uid: str, name: str) -> bool:
        return bool(self.update_layer_name_result(db_path, layer_uid, name))

    def update_layer_name_result(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(None, write_success=False, reload_success=False)
        before = [
            replace(layer) for layer in self._project_data.get_bid_layer_snapshot()
        ]
        resource = ResourceRef("layer", layer_uid, self._active_bid_uid_for(db_path))
        success = self._execute_boolean_resource_mutation(
            db_path,
            (resource,),
            ChangeOperation.UPDATE,
            lambda: self._update_layer_name.execute(
                db_path, layer_uid, name, shown_name
            ),
            ("name",),
        )
        if not success:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        if not self.reload_database(db_path):
            return WriteReloadResult(None, write_success=True, reload_success=False)
        unchanged = layer_rename_preserves_rendering(
            before, self._project_data.get_bid_layer_snapshot()
        )
        self.notify_database_refreshed(
            db_path, image_sources_unchanged=unchanged, mesh_scene_unchanged=unchanged
        )
        return WriteReloadResult(None, write_success=True, reload_success=True)

    def update_default_layer_name(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> bool:
        if self._is_write_blocked():
            return False
        success = self._execute_boolean_resource_mutation(
            db_path,
            (ResourceRef("default_layers_collection", "database"),),
            ChangeOperation.UPDATE,
            lambda: self._update_layer_name.execute_default(
                db_path, layer_uid, name, shown_name
            ),
            ("name",),
        )
        return self._reload_after_success(db_path, success)

    def update_default_layer_show(
        self, db_path: str, layer_uid: str, show: bool
    ) -> bool:
        if self._is_write_blocked():
            return False
        success = self._execute_boolean_resource_mutation(
            db_path,
            (ResourceRef("default_layers_collection", "database"),),
            ChangeOperation.UPDATE,
            lambda: self._update_layer_show.execute_default(db_path, layer_uid, show),
            ("show",),
        )
        return self._reload_after_success(db_path, success)

    @staticmethod
    def _unique_nonempty_uids(uids: list[str]) -> list[str]:
        unique_uids = []
        seen = set()
        for uid in uids:
            if uid and uid not in seen:
                seen.add(uid)
                unique_uids.append(uid)
        return unique_uids

    def save_page_view_state(
        self,
        db_path: str,
        page_uid: str,
        zoom_fac: float,
        current_x: float,
        current_y: float,
    ) -> bool:
        if self._is_write_blocked():
            return False
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return False
        return self._save_view_state_of_bid(
            db_path,
            self._project_data.find_owning_bid_uid_for_page(db_path, page_uid),
            lambda: self._save_page_view_state.execute(
                db_path, page_uid, zoom_fac, current_x, current_y
            ),
        )

    def save_bid_selected_page(self, db_path: str, bid_uid: str, page_uid: str) -> bool:
        if self._is_write_blocked():
            return False
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return False
        return self._save_view_state_of_bid(
            db_path,
            bid_uid,
            lambda: self._save_bid_selected_page.execute(db_path, bid_uid, page_uid),
        )

    def _save_view_state_of_bid(
        self, db_path: str, bid_uid: str | None, save: Callable[[], bool]
    ) -> bool:
        if not bid_uid:
            return save()
        resources = (ResourceRef("bid", str(bid_uid), int(bid_uid)),)
        request = DatabaseMutationRequest(
            database_id=db_path,
            session_id=self._session_registry.get(db_path),
            operation_id=str(uuid.uuid4()),
            mutation_type=CollaborationMutationType.PROJECT_WRITE.value,
            request_hash=canonical_mutation_request_hash({"resources": resources}),
            resources=resources,
            known_entries=self._known_entries(db_path, resources),
            listed_in=self._project_data.find_listed_file(db_path),
        )
        try:
            result = self._mutation_executor.execute(request, lambda _recorder: save())
        except (
            DatabaseConnectionUnavailableError,
            DatabaseWriteError,
            SaveNeedsReloadError,
        ) as error:
            self.logger.warning(
                "The view of bid %s was not saved: %s", bid_uid, type(error).__name__
            )
            return False
        return result.outcome_status == MutationOutcomeStatus.COMMITTED and bool(
            result.value
        )

    def save_cover_sheet(self, db_path: str, bid_uid: str, updates: dict) -> bool:
        write = self._write_cover_sheet(db_path, bid_uid, updates)
        return self._reload_after_success(db_path, write.write_success)

    def save_cover_sheet_result(
        self,
        db_path: str,
        bid_uid: str,
        updates: dict,
        *,
        opens_locked_bid: bool = False,
    ) -> WriteReloadResult:
        write = self._write_cover_sheet(
            db_path, bid_uid, updates, opens_locked_bid=opens_locked_bid
        )
        return self._reloaded_result(
            db_path, write.write_success, failure_reason=write.failure_reason
        )

    def _write_cover_sheet(
        self,
        db_path: str,
        bid_uid: str,
        updates: dict,
        *,
        opens_locked_bid: bool = False,
    ) -> WriteReloadResult:
        opens_locked_bid = opens_locked_bid and "job_status_uid" in updates
        if (
            not opens_locked_bid
            and self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid)
        ):
            return WriteReloadResult()
        return self._execute_resource_mutation(
            db_path,
            (ResourceRef("cover_sheet", bid_uid, int(bid_uid)),),
            ChangeOperation.UPDATE,
            lambda: self._save_cover_sheet.execute(db_path, bid_uid, updates),
            tuple(sorted(str(key) for key in updates)),
        )

    def delete_pages(self, db_path: str, page_uids: list[str]) -> bool:
        return bool(self.delete_pages_result(db_path, page_uids))

    def delete_pages_result(
        self, db_path: str, page_uids: list[str]
    ) -> WriteReloadResult:
        valid_page_uids = self._unique_nonempty_uids(page_uids)
        if not valid_page_uids:
            return WriteReloadResult(None)
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path):
            return WriteReloadResult(None)
        bid_uid = self._active_bid_uid_for(db_path)
        loaded_page_uids = {
            str(page.uid)
            for page in self._project_data.get_all_pages()
            if page.uid != NO_PAGE_UID
        }
        if (
            bid_uid is not None
            and loaded_page_uids
            and loaded_page_uids <= set(valid_page_uids)
        ):
            return WriteReloadResult(
                None, failure_reason=PAGE_DELETE_WOULD_LEAVE_NO_PAGE
            )
        resources = tuple(ResourceRef("page", uid, bid_uid) for uid in valid_page_uids)
        success = self._execute_boolean_edit(
            db_path,
            resources,
            ChangeOperation.DELETE,
            lambda: self._delete_pages.execute(db_path, valid_page_uids),
        )
        return WriteReloadResult(
            valid_page_uids if success else None,
            write_success=success,
            reload_success=self._reload_after_success(db_path, success),
        )

    def update_bid_job_status(
        self, db_path: str, bid_uid: str, job_status_uid: str | None
    ) -> bool:
        write = self._write_bid_job_status(db_path, bid_uid, job_status_uid)
        return self._reload_after_success(db_path, write.write_success)

    def update_bid_job_status_result(
        self, db_path: str, bid_uid: str, job_status_uid: str | None
    ) -> WriteReloadResult:
        try:
            return self.save_bid_job_status_result(db_path, bid_uid, job_status_uid)
        except SaveNeedsReloadError:
            raise
        except Exception as exc:
            self.logger.exception(
                "Failed to update the job status of bid %s in %s", bid_uid, db_path
            )
            return WriteReloadResult(failure_reason=str(exc))

    def save_bid_job_status_result(
        self, db_path: str, bid_uid: str, job_status_uid: str | None
    ) -> WriteReloadResult:
        write = self._write_bid_job_status(db_path, bid_uid, job_status_uid)
        return self._reloaded_result(
            db_path, write.write_success, failure_reason=write.failure_reason
        )

    def _write_bid_job_status(
        self, db_path: str, bid_uid: str, job_status_uid: str | None
    ) -> WriteReloadResult:
        return self._execute_resource_mutation(
            db_path,
            (ResourceRef("bid", bid_uid, int(bid_uid)),),
            ChangeOperation.UPDATE,
            lambda: self._update_bid_job_status.execute(
                db_path, bid_uid, job_status_uid
            ),
            ("job_status",),
        )

    def save_job_statuses(self, db_path: str, changes: dict) -> WriteReloadResult:
        changes_to_write = changes or {}
        if not any(
            changes_to_write.get(key) for key in ("new", "updated", "deleted_uids")
        ):
            return WriteReloadResult({}, write_success=True, reload_success=True)
        collection = ResourceRef("job_statuses_collection", "database")

        def save(recorder):
            uid_map = self._save_job_statuses.execute(db_path, changes_to_write)
            if uid_map is not None:
                recorder.record(collection, ChangeOperation.UPDATE)
            return uid_map

        mutation = self._execute_database_mutation(db_path, (collection,), save)
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or mutation.value is None
        ):
            return WriteReloadResult()
        return self._reloaded_result(db_path, True, value=dict(mutation.value))

    def save_employees(self, db_path: str, changes: dict) -> bool:
        return bool(self.save_employees_result(db_path, changes))

    def save_employees_result(
        self,
        db_path: str,
        changes: dict,
        publish_database_refreshed_after_write: bool = True,
    ) -> WriteReloadResult:
        changes_to_write = changes or {}
        has_changes = any(
            changes_to_write.get(key) for key in ("new", "updated", "deleted_uids")
        )
        if not has_changes:
            return WriteReloadResult({}, write_success=True, reload_success=True)
        collection = ResourceRef("employees_collection", "database")

        def save(recorder):
            result = self._save_employees.execute(db_path, changes_to_write)
            if result is not None and result is not False and has_changes:
                recorder.record(collection, ChangeOperation.UPDATE)
            return result

        mutation = self._execute_database_mutation(db_path, (collection,), save)
        result = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if result is None or result is False:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        return self._reloaded_result(
            db_path,
            True,
            publish_database_refreshed_after_write,
            value=result if isinstance(result, dict) else {},
        )

    def save_pay_classes(self, db_path: str, changes: dict) -> WriteReloadResult:
        changes_to_write = changes or {}
        if not any(
            changes_to_write.get(key) for key in ("new", "updated", "deleted_uids")
        ):
            return WriteReloadResult({}, write_success=True, reload_success=True)
        collection = ResourceRef("pay_classes_collection", "database")

        def save(recorder):
            uid_map = self._save_pay_classes.execute(db_path, changes_to_write)
            if uid_map is not None:
                recorder.record(collection, ChangeOperation.UPDATE)
            return uid_map

        mutation = self._execute_database_mutation(db_path, (collection,), save)
        if (
            mutation.outcome_status != MutationOutcomeStatus.COMMITTED
            or mutation.value is None
        ):
            return WriteReloadResult()
        return self._reloaded_result(db_path, True, value=dict(mutation.value))

    def save_condition_types(self, db_path: str, changes: dict) -> dict | None:
        result = self.save_condition_types_result(db_path, changes)
        return result.value if result.success else None

    def validate_condition_types_delete(
        self, db_path: str, condition_type_uids: list[str]
    ) -> DeleteValidationResult:
        requested = [str(uid) for uid in (condition_type_uids or [])]
        if not requested:
            return DeleteValidationResult()
        used_uids = self._condition_type_uids_in_use(db_path)
        if used_uids is None:
            return DeleteValidationResult(
                requested_uids=requested,
                blocked_uids=requested,
                failure_reason="condition_type_usage_unavailable",
            )
        blocked = [uid for uid in requested if uid in used_uids]
        return DeleteValidationResult(
            requested_uids=requested,
            blocked_uids=blocked,
            failure_reason="condition_type_in_use" if blocked else None,
        )

    def delete_condition_types_result(
        self, db_path: str, condition_type_uids: list[str]
    ) -> WriteReloadResult:
        return self.save_condition_types_result(
            db_path,
            {"new": [], "updated": [], "deleted_uids": list(condition_type_uids or [])},
        )

    def save_condition_types_result(
        self,
        db_path: str,
        changes: dict,
        publish_database_refreshed_after_write: bool = True,
    ) -> WriteReloadResult:
        changes_to_write = dict(changes or {})
        deleted_uids = [
            str(uid) for uid in (changes_to_write.get("deleted_uids") or [])
        ]
        validation = self.validate_condition_types_delete(db_path, deleted_uids)
        blocked = set(validation.blocked_uids)
        changes_to_write["deleted_uids"] = [
            uid for uid in validation.requested_uids if uid not in blocked
        ]
        has_changes = any(
            changes_to_write.get(key) for key in ("new", "updated", "deleted_uids")
        )
        if not has_changes and validation.blocked_uids:
            return WriteReloadResult(
                None,
                write_success=False,
                reload_success=False,
                failure_reason=validation.failure_reason,
                blocked_uids=validation.blocked_uids,
            )
        if not has_changes:
            return WriteReloadResult({}, write_success=True, reload_success=True)
        collection = ResourceRef("condition_types_collection", "database")

        def save(recorder):
            result = self._save_condition_types.execute(db_path, changes_to_write)
            if result is not None and result is not False and has_changes:
                recorder.record(collection, ChangeOperation.UPDATE)
            return result

        mutation = self._execute_database_mutation(db_path, (collection,), save)
        result = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if result is None or result is False:
            return WriteReloadResult(
                None,
                write_success=False,
                reload_success=False,
                failure_reason=validation.failure_reason,
                blocked_uids=validation.blocked_uids,
            )
        reload_success = True
        if has_changes and publish_database_refreshed_after_write:
            reload_success = self.reload_database(db_path)
            active_bid_ref = self._project_data.get_current_bid_ref()
            if (
                reload_success
                and active_bid_ref is not None
                and normalize_path(active_bid_ref.file_path) == normalize_path(db_path)
            ):
                self._publish_conditions_changed(
                    db_path,
                    active_bid_ref.bid_uid,
                    [],
                    ["condition_type_catalog"],
                    [],
                )
        return WriteReloadResult(
            result,
            write_success=True,
            reload_success=reload_success,
            failure_reason=validation.failure_reason,
            blocked_uids=validation.blocked_uids,
        )

    def _condition_type_uids_in_use(self, db_path: str) -> set[str] | None:
        if self._condition_type_uids_in_use_provider is None:
            self.logger.warning(
                "Cannot validate condition type usage without a provider"
            )
            return None
        try:
            return {
                str(uid)
                for uid in self._condition_type_uids_in_use_provider(db_path)
                if uid is not None
            }
        except Exception:
            self.logger.warning(
                "Failed to validate condition type usage before delete",
                exc_info=True,
            )
            return None

    def save_bid_areas(self, db_path: str, bid_uid: str, changes) -> dict | None:
        result = self.save_bid_areas_result(db_path, bid_uid, changes)
        return result.value if result.success else None

    def _publish_deleted_bid_areas(self, database_id, bid_uid, deleted_uids) -> None:
        if deleted_uids:
            self._event_bus.publish(
                AppEvents.BID_AREAS_DELETED,
                database_id=database_id,
                bid_uid=str(bid_uid),
                area_uids=tuple(str(uid) for uid in deleted_uids),
            )

    def save_bid_areas_result(
        self,
        db_path: str,
        bid_uid: str,
        changes,
        publish_database_refreshed_after_write: bool = True,
    ) -> WriteReloadResult:
        if self._bid_write_guard.blocks_active_locked_bid_write(db_path, bid_uid):
            return WriteReloadResult(
                user_message=PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED
            )
        collection = ResourceRef("areas_collection", bid_uid, int(bid_uid))

        def save(recorder):
            result = self._save_bid_areas.execute(db_path, bid_uid, changes)
            if result is None or result is False:
                return result
            for area in changes.new:
                saved_uid = result.get(area.uid)
                if saved_uid is not None:
                    recorder.record(
                        ResourceRef("area", str(saved_uid), int(bid_uid)),
                        ChangeOperation.CREATE,
                    )
            for area in changes.updated:
                recorder.record(
                    ResourceRef("area", str(area.uid), int(bid_uid)),
                    ChangeOperation.UPDATE,
                )
            for area_uid in changes.deleted_uids:
                recorder.record(
                    ResourceRef("area", str(area_uid), int(bid_uid)),
                    ChangeOperation.DELETE,
                )
            if changes.new or changes.updated or changes.deleted_uids:
                recorder.record(collection, ChangeOperation.UPDATE)
            return result

        mutation = self._execute_database_mutation(db_path, (collection,), save)
        result = (
            mutation.value
            if mutation.outcome_status == MutationOutcomeStatus.COMMITTED
            else None
        )
        if result is None or result is False:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        self._publish_deleted_bid_areas(db_path, bid_uid, changes.deleted_uids)
        uid_map = result
        missing_new_uids = [area.uid for area in changes.new if area.uid not in uid_map]
        if missing_new_uids:
            return WriteReloadResult(None, write_success=False, reload_success=False)
        has_changes = bool(changes.new or changes.updated or changes.deleted_uids)
        reload_success = (
            self.reload_and_notify(db_path)
            if has_changes and publish_database_refreshed_after_write
            else True
        )
        return WriteReloadResult(
            uid_map,
            write_success=True,
            reload_success=reload_success,
        )


def _ai_changeset_authoritative_result(
    value: AiChangesetWriteResult,
) -> AuthoritativeMutationResult:
    folder_map = (("0", str(value.folder_uid)),) if value.created_folder else ()
    return AuthoritativeMutationResult(
        created_resource_ids=tuple(value.takeoff_uids),
        created_uid_maps=(
            ("condition_folders", folder_map),
            ("conditions", tuple(value.condition_uids)),
            (
                "takeoffs",
                tuple(
                    (str(index), uid) for index, uid in enumerate(value.takeoff_uids)
                ),
            ),
        ),
        affected_condition_uids=tuple(uid for _key, uid in value.condition_uids),
        affected_families=("takeoffs", "conditions"),
    )
