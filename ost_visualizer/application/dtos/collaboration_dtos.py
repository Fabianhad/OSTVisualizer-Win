from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from decimal import Decimal
from enum import Enum, StrEnum
from functools import total_ordering
from typing import TYPE_CHECKING, Any, Generic, NoReturn, TypeVar

from ...domain.services.ost_text_values import format_ost_datetime, format_ost_decimal
from ...shared.texts import (
    COLLABORATION_DTOS_MESSAGE_A_GRANTED_EDIT_LEASE_REQUIRES_ITS,
    COLLABORATION_DTOS_MESSAGE_OBSERVED_AND_HYDRATED_SQL_CHANGE_BATCHES,
    COLLABORATION_DTOS_MESSAGE_THE_ACTIVE_BID_IS_LOCKED,
    COLLABORATION_STORE_MESSAGE_ITEMS_ARE_BEING_EDITED_FIRST_BY,
    COLLABORATION_STORE_MESSAGE_ITEMS_ARE_BEING_EDITED_FIRST_BY_ON,
    COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON,
    WRITER_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY,
    WRITER_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ANOTHER_USER,
)
from ..errors import (
    database_mutation_operation_ids,
    database_mutation_result_ids,
    database_mutation_types_must_be_canonical,
    durable_operation_ids_must_be_uuids,
    durable_operation_result_has_a_noncanonical,
    durable_operation_result_has_an_invalid,
    durable_operation_result_is_incomplete,
    existing_parent_binding_requires_a_parent,
    existing_parent_bindings_must_name_unique,
    geometry_mutation_identities_cannot_be_empty,
    geometry_mutation_requires_at_least_one,
    invalid_rowversion_from_database,
    mutation_request_hashes_must_be_lowercase,
    only_a_committed_outcome_may_carry,
    only_a_conflict_outcome_may_carry,
    only_a_failed_before_commit_outcome,
    only_a_rejected_outcome_may_carry,
    only_mutation_payload_format_version_1,
    only_mutation_result_format_version_1,
    page_setting_updates,
    page_setting_updates_must_be_valid,
    paste_annotation_source_identities,
    paste_annotation_sources_and_specifications,
    paste_annotation_sources_must_use_type,
    paste_takeoff_source_identities,
    paste_takeoff_sources_and_specifications,
    pending_sql_operation_hashes,
    pending_sql_operation_ids,
    pending_sql_operation_record_is_incomplete,
    plan_item_deletion_requires,
    plan_item_paste_requires,
    plan_property_updates,
    plan_property_updates_must_be_valid,
    project_import_file_metadata,
    project_import_requires_a_source_path,
    project_import_source_must_be_ost,
    project_write_values_must_be_valid,
    project_write_values_not_an_object,
    queued_mutation_operation_ids,
    queued_mutation_requires_a_database_id,
    queued_mutation_requires_an_owning_surface,
    queued_mutation_requires_at_least_one,
    queued_mutation_result_ids,
    queued_mutation_s_edit_lease,
    rejection_reason_not_an_enum_member,
    resource_id_must_contain_1,
    resource_type_must_contain_1,
    sql_server_rowversion_tokens_must_contain,
    successful_reconciliation_cannot_carry_a_failure,
    unsupported_collaboration_mutation_payload_value,
    unsupported_mutation_rejection_reason,
    unsupported_page_setting_mutation,
    unsupported_plan_property_mutation,
    unsupported_queued_project_write,
)
from .collaboration_resource_catalog import (
    BID_CONTENT_FAMILY_BY_RESOURCE_TYPE,
    CollaborationResourceFamily,
    CollaborationResourceType,
    parse_annotation_resource_id,
    resource_definition,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from ...domain.entities.area import BidArea
    from ...domain.entities.cdn_type import CdnType
    from ...domain.entities.condition import Condition
    from ...domain.entities.condition_folder import BidConditionFolder
    from ...domain.entities.cover_sheet import CoverSheetData, JobStatus
    from ...domain.entities.employee import Employee, PayClass
    from ...domain.entities.file_results import BidLoadResult
    from ...domain.entities.hierarchy_data import HierarchyFileEntry
    from ...domain.entities.layer import BidLayer
    from .insert_annotation_spec_dto import InsertAnnotationSpec
    from .insert_takeoff_spec_dto import InsertTakeoffSpec
    from .known_entry import KnownEntry
    from .removed_takeoff_rows_dto import RemovedTakeoffRows

_MAX_RESOURCE_TYPE_LENGTH = 64
_MAX_RESOURCE_ID_LENGTH = 128
_ROWVERSION_BYTE_LENGTH = 8
_SHA256_HEX_LENGTH = 64


BID_LOCKED_MESSAGE = COLLABORATION_DTOS_MESSAGE_THE_ACTIVE_BID_IS_LOCKED
COLLABORATION_STALE_SECONDS = 45
COLLABORATION_LOCK_SECONDS = 45
APPEND_LOCK_WAIT_SECONDS = 3.0
APPEND_LOCK_RETRY_SECONDS = 0.25
LEASE_CATCH_UP_SECONDS = 2.0
STALE_WRITE_CATCH_UP_SECONDS = 5.0
KEPT_WRITES_MAX_SECONDS = 600.0


def _reject_foreign_mutation_type(member: Enum) -> NoReturn:
    raise ValueError(member)


class PresenceMode(StrEnum):
    VIEWING = "viewing"
    EDITING = "editing"


class ChangeOperation(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    MOVE = "move"
    REORDER = "reorder"
    BULK_REFRESH = "bulk_refresh"


class CollaborationMutationType(StrEnum):
    TAKEOFF_PLACEMENT = "takeoff_placement"
    PLAN_ITEMS_DELETE = "plan_items_delete"
    PLAN_GEOMETRY = "plan_geometry"
    TAKEOFF_PROPERTIES = "takeoff_properties"
    ANNOTATION_UPDATE = "annotation_update"
    PLAN_ITEMS_PASTE = "plan_items_paste"
    PAGE_SETTINGS = "page_settings"
    PROJECT_WRITE = "project_write"
    PROJECT_IMPORT = "project_import"


_APPENDED_COLLECTIONS = {
    CollaborationMutationType.TAKEOFF_PLACEMENT: frozenset(
        {CollaborationResourceType.TAKEOFFS_COLLECTION.value}
    ),
    CollaborationMutationType.PLAN_ITEMS_PASTE: frozenset(
        {
            CollaborationResourceType.TAKEOFFS_COLLECTION.value,
            CollaborationResourceType.ANNOTATIONS_COLLECTION.value,
        }
    ),
}


def appends_to_collection(mutation_type: str, resource: ResourceRef) -> bool:
    appended = _APPENDED_COLLECTIONS.get(mutation_type, frozenset())
    return resource.resource_type in appended


PLACER_LOCKED_RESOURCE_TYPES = frozenset(
    {
        CollaborationResourceType.TAKEOFF.value,
        CollaborationResourceType.ANNOTATION.value,
    }
)
_PLACER_LOCK_MUTATION_TYPES = frozenset(
    {
        CollaborationMutationType.TAKEOFF_PLACEMENT.value,
        CollaborationMutationType.PLAN_ITEMS_PASTE.value,
    }
)


def requests_placer_locks(mutation_type: str) -> bool:
    return mutation_type in _PLACER_LOCK_MUTATION_TYPES


class MutationOutcomeStatus(StrEnum):
    COMMITTED = "committed"
    REJECTED = "rejected"
    CONFLICT = "conflict"
    FAILED_BEFORE_COMMIT = "failed_before_commit"
    COMMITTED_PROJECTION_FAILED = "committed_projection_failed"
    COMMIT_STATUS_UNKNOWN = "commit_status_unknown"
    CANCELLED_BEFORE_START = "cancelled_before_start"


class MutationRejectionReason(StrEnum):
    BID_LOCKED = "bid_locked"


class ConflictDependency(StrEnum):
    CHANGED = "changed"
    DELETED = "deleted"


def rejection_reason_message(reason: MutationRejectionReason) -> str:
    if reason == MutationRejectionReason.BID_LOCKED:
        return BID_LOCKED_MESSAGE
    raise unsupported_mutation_rejection_reason(reason)


class PendingMutationState(StrEnum):
    QUEUED = "queued"
    EXECUTING = "executing"
    PROJECTING = "projecting"
    RECOVERING = "recovering"
    UNCERTAIN = "uncertain"


class ChangeSourceKind(StrEnum):
    OST_VISUALIZER = "ost_visualizer"
    EXTERNAL = "external"


class SynchronizationState(StrEnum):
    STOPPED = "stopped"
    CONNECTING = "connecting"
    CATCHING_UP = "catching_up"
    HEALTHY = "healthy"
    DISCONNECTED = "disconnected"
    CREDENTIAL_REQUIRED = "credential_required"
    READ_ONLY = "read_only"
    CONFLICTED = "conflicted"
    RECONCILIATION_REQUIRED = "reconciliation_required"


class ReconciliationFailureKind(StrEnum):
    MALFORMED_PAYLOAD = "malformed_payload"


@dataclass(frozen=True, kw_only=True)
class ReconciliationResult:
    applied: bool
    failure_kind: ReconciliationFailureKind | None = None

    def __post_init__(self) -> None:
        if self.applied and self.failure_kind is not None:
            raise successful_reconciliation_cannot_carry_a_failure()


class SynchronizationConflictKind(StrEnum):
    OPTIMISTIC_CONCURRENCY = "optimistic_concurrency"
    LEASE = "lease"
    SESSION = "session"


def session_identities_equal(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    try:
        return uuid.UUID(str(left)) == uuid.UUID(str(right))
    except ValueError:
        return False


class CollaborationShutdownState(StrEnum):
    RUNNING = "running"
    STOP_REQUESTED = "stop_requested"
    DRAINING = "draining"
    CLOSED = "closed"
    CLEANUP_FAILED = "cleanup_failed"


@total_ordering
@dataclass(frozen=True)
class ResourceRef:
    resource_type: str
    resource_id: str
    bid_uid: int | None = None

    def __post_init__(self) -> None:
        if (
            not self.resource_type
            or len(self.resource_type) > _MAX_RESOURCE_TYPE_LENGTH
        ):
            raise resource_type_must_contain_1()
        if not self.resource_id or len(self.resource_id) > _MAX_RESOURCE_ID_LENGTH:
            raise resource_id_must_contain_1()
        resource_definition(self.resource_type)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, ResourceRef):
            return NotImplemented
        return (
            self.resource_type,
            self.resource_id,
            self.bid_uid is not None,
            self.bid_uid or 0,
        ) < (
            other.resource_type,
            other.resource_id,
            other.bid_uid is not None,
            other.bid_uid or 0,
        )

    @property
    def lease_identity(self) -> tuple[str, str]:
        return self.resource_type, self.resource_id


def resource_lock_sort_key(resource: ResourceRef) -> tuple[int, str, str, bool, int]:
    return (
        0 if resource.resource_type == CollaborationResourceType.BID.value else 1,
        resource.resource_type,
        resource.resource_id,
        resource.bid_uid is not None,
        resource.bid_uid or 0,
    )


def ordered_lock_resources(resources: Iterable[ResourceRef]) -> tuple[ResourceRef, ...]:
    return tuple(sorted(set(resources), key=resource_lock_sort_key))


@dataclass(frozen=True)
class ConcurrencyToken:
    value: bytes

    def __post_init__(self) -> None:
        if len(self.value) != _ROWVERSION_BYTE_LENGTH:
            raise sql_server_rowversion_tokens_must_contain()

    @classmethod
    def from_database(cls, value: object) -> ConcurrencyToken:
        if not isinstance(value, (bytes, bytearray, memoryview)):
            raise invalid_rowversion_from_database()
        return cls(bytes(value))

    def __str__(self) -> str:
        return self.value.hex()


@dataclass(frozen=True)
class ExpectedResourceVersion:
    resource: ResourceRef
    expected: ConcurrencyToken


@dataclass(frozen=True)
class DatabaseSession:
    database_id: str
    session_id: str
    last_acknowledged_version: int = 0


@dataclass(frozen=True)
class PresenceSnapshot:
    database_id: str
    session_id: str
    display_name: str
    application_version: str
    bid_uid: int | None
    page_uid: int | None
    mode: PresenceMode


@dataclass(frozen=True)
class ResourceLock:
    database_id: str
    resource: ResourceRef
    lock_token: str
    holder: LockHolder | None = None


@dataclass(frozen=True)
class LockHolder:
    user: str
    computer: str
    item_count: int = 1


def lock_holder_message(holder: LockHolder | None) -> str:
    if holder is None or not holder.user:
        return WRITER_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ANOTHER_USER
    if holder.item_count > 1:
        if holder.computer:
            return (
                COLLABORATION_STORE_MESSAGE_ITEMS_ARE_BEING_EDITED_FIRST_BY_ON.format(
                    item_count=holder.item_count,
                    owner=holder.user,
                    computer=holder.computer,
                )
            )
        return COLLABORATION_STORE_MESSAGE_ITEMS_ARE_BEING_EDITED_FIRST_BY.format(
            item_count=holder.item_count, owner=holder.user
        )
    if holder.computer:
        return COLLABORATION_STORE_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY_ON.format(
            owner=holder.user, computer=holder.computer
        )
    return WRITER_MESSAGE_THIS_ITEM_IS_BEING_EDITED_BY.format(owner=holder.user)


@dataclass(frozen=True)
class EditLeaseRequest:
    database_id: str
    draft_id: str
    operation_id: str
    owning_surface: str
    resources: tuple[ResourceRef, ...]
    dependency_resources: tuple[ResourceRef, ...] = ()


@dataclass(frozen=True)
class EditLeaseHandle:
    database_id: str
    draft_id: str
    runtime_generation: int
    operation_id: str
    owning_surface: str
    resources: tuple[ResourceRef, ...]
    dependency_resources: tuple[ResourceRef, ...] = ()
    locks: tuple[ResourceLock, ...] = ()


@dataclass(frozen=True)
class EditLeaseLoss:
    database_id: str
    draft_id: str
    runtime_generation: int
    operation_id: str
    owning_surface: str
    resources: tuple[ResourceRef, ...]
    reason: str


@dataclass(frozen=True)
class EditLeaseResult:
    granted: bool
    message: str = ""
    handle: EditLeaseHandle | None = None
    values_may_be_stale: bool = False

    def __post_init__(self) -> None:
        if self.granted != (self.handle is not None):
            raise ValueError(
                COLLABORATION_DTOS_MESSAGE_A_GRANTED_EDIT_LEASE_REQUIRES_ITS
            )


PagePositionScale = tuple[str, float, float, tuple[str, ...]]
_OMITTED_WHEN_EMPTY = "omitted_when_empty"


def _page_scales_field() -> Any:
    return field(default=(), repr=False, metadata={_OMITTED_WHEN_EMPTY: True})


def _ost_text_value(value: Any) -> str:
    if isinstance(value, dt.date):
        return format_ost_datetime(value)
    if isinstance(value, Decimal):
        return format_ost_decimal(value)
    raise unsupported_collaboration_mutation_payload_value(type(value).__name__)


def _canonical_mutation_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return {"bytes": value.hex()}
    if isinstance(value, (dt.date, Decimal)):
        return _ost_text_value(value)
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        values = asdict(value)
        for item in fields(value):
            if item.metadata.get(_OMITTED_WHEN_EMPTY) and not values[item.name]:
                del values[item.name]
        return _canonical_mutation_value(values)
    if isinstance(value, dict):
        return {
            str(key): _canonical_mutation_value(item)
            for key, item in sorted(value.items(), key=lambda entry: str(entry[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_canonical_mutation_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized = [_canonical_mutation_value(item) for item in value]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ),
        )
    raise unsupported_collaboration_mutation_payload_value(type(value).__name__)


def canonical_mutation_payload(payload: object) -> object:
    return _canonical_mutation_value(payload)


def canonical_mutation_request_hash(payload: object) -> str:
    encoded = json.dumps(
        _canonical_mutation_value(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _require_rejection_reason_only_when_rejected(
    reason: MutationRejectionReason | None,
    outcome_status: MutationOutcomeStatus,
) -> None:
    if reason is None:
        return
    if not isinstance(reason, MutationRejectionReason):
        raise rejection_reason_not_an_enum_member()
    if outcome_status != MutationOutcomeStatus.REJECTED:
        raise only_a_rejected_outcome_may_carry()


@dataclass(frozen=True, kw_only=True)
class AuthoritativeMutationResult:
    created_resource_ids: tuple[str, ...] = ()
    created_uid_maps: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()
    updated_resources: tuple[ResourceRef, ...] = ()
    deleted_resources: tuple[ResourceRef, ...] = ()
    affected_page_uids: tuple[str, ...] = ()
    affected_condition_uids: tuple[str, ...] = ()
    affected_families: tuple[str, ...] = ()
    left_out_resources: tuple[ResourceRef, ...] = ()
    removed_takeoff_rows: RemovedTakeoffRows | None = None
    percents_left_out: int = 0
    replaced_annotation_layers: tuple[tuple[str, str], ...] = ()
    notes_left_out: int = 0


@dataclass(frozen=True, kw_only=True)
class PlanItemsDeletePayload:
    takeoff_uids: tuple[str, ...] = ()
    annotations: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        takeoff_uids = tuple(
            dict.fromkeys(str(uid) for uid in self.takeoff_uids if uid)
        )
        annotations = tuple(
            dict.fromkeys(
                (str(uid), str(annotation_type))
                for uid, annotation_type in self.annotations
                if uid and annotation_type
            )
        )
        if not takeoff_uids and not annotations:
            raise plan_item_deletion_requires()
        object.__setattr__(self, "takeoff_uids", takeoff_uids)
        object.__setattr__(self, "annotations", annotations)


@dataclass(frozen=True, kw_only=True)
class PlanItemsPastePayload:
    source_bid_uid: str
    destination_bid_uid: str
    takeoff_source_uids: tuple[str, ...] = ()
    takeoff_specs: tuple[InsertTakeoffSpec, ...] = ()
    annotation_source_uids: tuple[str, ...] = ()
    annotation_specs: tuple[InsertAnnotationSpec, ...] = ()
    takeoff_external_parent_sources: tuple[str, ...] = ()
    removed_takeoff_rows: RemovedTakeoffRows | None = None
    moved_takeoff_uids: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if len(self.takeoff_source_uids) != len(self.takeoff_specs):
            raise paste_takeoff_sources_and_specifications()
        if len(self.annotation_source_uids) != len(self.annotation_specs):
            raise paste_annotation_sources_and_specifications()
        if not self.takeoff_specs and not self.annotation_specs:
            raise plan_item_paste_requires()
        if len(set(self.takeoff_source_uids)) != len(self.takeoff_source_uids):
            raise paste_takeoff_source_identities()
        external_sources = set(self.takeoff_external_parent_sources)
        if len(external_sources) != len(
            self.takeoff_external_parent_sources
        ) or not external_sources.issubset(self.takeoff_source_uids):
            raise existing_parent_bindings_must_name_unique()
        for source_uid, spec in zip(
            self.takeoff_source_uids, self.takeoff_specs, strict=False
        ):
            if source_uid in external_sources and str(spec.parent_uid or "0") in {
                "",
                "0",
                "None",
            }:
                raise existing_parent_binding_requires_a_parent()
        if len(set(self.annotation_source_uids)) != len(self.annotation_source_uids):
            raise paste_annotation_source_identities()
        for source_uid, spec in zip(
            self.annotation_source_uids,
            self.annotation_specs,
            strict=False,
        ):
            source_type, _source_uid = parse_annotation_resource_id(source_uid)
            if source_type != spec.annotation_type:
                raise paste_annotation_sources_must_use_type()


@dataclass(frozen=True, kw_only=True)
class PlanGeometryPayload:
    takeoff_positions: tuple[tuple[str, tuple[float, ...]], ...] = ()
    takeoff_rotations: tuple[tuple[str, float], ...] = ()
    annotation_positions: tuple[tuple[str, str, tuple[float, ...]], ...] = ()
    page_scales: tuple[PagePositionScale, ...] = _page_scales_field()

    def __post_init__(self) -> None:
        if not (
            self.takeoff_positions
            or self.takeoff_rotations
            or self.annotation_positions
        ):
            raise geometry_mutation_requires_at_least_one()
        identities = [uid for uid, _position in self.takeoff_positions]
        identities.extend(uid for uid, _rotation in self.takeoff_rotations)
        if any(not uid for uid in identities):
            raise geometry_mutation_identities_cannot_be_empty()


@dataclass(frozen=True)
class PlanTakeoffOwnership:
    uid: str
    page_uid: str
    condition_uid: str
    area_uid: str
    parent_uid: str


@dataclass(frozen=True, kw_only=True)
class PlanPropertyPayload:
    property_kind: str
    updates_json: str
    takeoff_ownership: tuple[PlanTakeoffOwnership, ...] = ()
    page_scales: tuple[PagePositionScale, ...] = _page_scales_field()

    def __post_init__(self) -> None:
        if self.property_kind not in {
            "takeoff_text",
            "takeoff_area",
            "takeoff_condition",
            "takeoff_negative",
            "takeoff_curve",
            "annotation_text",
            "annotation_style",
        }:
            raise unsupported_plan_property_mutation()
        try:
            updates = json.loads(self.updates_json)
        except (TypeError, ValueError) as exc:
            raise plan_property_updates_must_be_valid() from exc
        if not isinstance(updates, list) or not updates:
            raise plan_property_updates()

    @classmethod
    def from_updates(cls, property_kind: str, updates: list) -> PlanPropertyPayload:
        return cls(
            property_kind=property_kind,
            updates_json=json.dumps(
                updates,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
                default=_ost_text_value,
            ),
        )

    def decoded_updates(self) -> list:
        return json.loads(self.updates_json)


@dataclass(frozen=True, kw_only=True)
class PageSettingsPayload:
    setting_kind: str
    updates_json: str
    page_scales: tuple[PagePositionScale, ...] = _page_scales_field()

    def __post_init__(self) -> None:
        if self.setting_kind not in {
            "scale",
            "show_mode",
            "overlay_image",
            "overlay_rect",
            "overlay_placement",
            "invert",
            "bitonal",
            "image_adjustments",
            "area",
            "name",
            "layer_show",
        }:
            raise unsupported_page_setting_mutation()
        try:
            updates = json.loads(self.updates_json)
        except (TypeError, ValueError) as exc:
            raise page_setting_updates_must_be_valid() from exc
        if not isinstance(updates, list) or not updates:
            raise page_setting_updates()

    @classmethod
    def from_updates(cls, setting_kind: str, updates: list) -> PageSettingsPayload:
        return cls(
            setting_kind=setting_kind,
            updates_json=json.dumps(
                updates,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
                default=_ost_text_value,
            ),
        )

    def decoded_updates(self) -> list:
        return json.loads(self.updates_json)


@dataclass(frozen=True, kw_only=True)
class ProjectWritePayload:
    write_kind: str
    values_json: str

    def __post_init__(self) -> None:
        if self.write_kind not in {
            "apply_ai_changeset",
            "undo_ai_changeset",
            "create_condition",
            "create_condition_folder",
            "create_bid",
            "create_project",
            "delete_bids",
            "delete_condition_folders",
            "delete_conditions",
            "delete_pages",
            "delete_projects",
            "duplicate_bids",
            "duplicate_conditions",
            "insert_layer",
            "delete_layer",
            "delete_layers",
            "rename_condition_folder",
            "rename_project",
            "renumber_conditions",
            "swap_layers",
            "update_conditions",
            "update_bid_job_status",
            "update_all_layers_show",
            "move_bids",
            "rename_layer",
            "save_bid_areas",
            "save_condition_types",
            "save_cover_sheet",
            "save_default_layers",
            "save_employees",
            "save_job_statuses",
            "save_pay_classes",
        }:
            raise unsupported_queued_project_write()
        try:
            values = json.loads(self.values_json)
        except (TypeError, ValueError) as exc:
            raise project_write_values_must_be_valid() from exc
        if not isinstance(values, dict):
            raise project_write_values_not_an_object()

    @classmethod
    def from_values(cls, write_kind: str, values: dict) -> ProjectWritePayload:
        return cls(
            write_kind=write_kind,
            values_json=json.dumps(
                values,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
                default=_ost_text_value,
            ),
        )


@dataclass(frozen=True, kw_only=True)
class ProjectImportPayload:
    source_path: str
    source_kind: str
    source_size: int
    source_modified_ns: int
    target_project_uid: str = ""

    def __post_init__(self) -> None:
        if not self.source_path:
            raise project_import_requires_a_source_path()
        if self.source_kind not in {"ost", "osp"}:
            raise project_import_source_must_be_ost()
        if self.source_size < 0 or self.source_modified_ns < 0:
            raise project_import_file_metadata()


@dataclass(frozen=True, kw_only=True)
class QueuedMutationRequest:
    database_id: str
    operation_id: str
    mutation_type: CollaborationMutationType
    owning_surface: str
    resources: tuple[ResourceRef, ...]
    dependency_resources: tuple[ResourceRef, ...] = ()
    bid_uid: int | None = None
    page_uid: str = ""
    payload: object = None
    payload_format_version: int = 1
    lifecycle_critical: bool = True
    request_hash: str = field(init=False)
    edit_lease_handle: EditLeaseHandle | None = None
    compares_settings: bool = False

    def __post_init__(self) -> None:
        try:
            operation_id = str(uuid.UUID(str(self.operation_id)))
        except ValueError as exc:
            raise queued_mutation_operation_ids() from exc
        if not self.database_id:
            raise queued_mutation_requires_a_database_id()
        if not self.owning_surface:
            raise queued_mutation_requires_an_owning_surface()
        if not self.resources:
            raise queued_mutation_requires_at_least_one()
        if self.edit_lease_handle is not None:
            handle = self.edit_lease_handle
            if (
                handle.database_id != self.database_id
                or handle.owning_surface != self.owning_surface
                or not set(self.resources).issubset(handle.resources)
            ):
                raise queued_mutation_s_edit_lease()
        if self.payload_format_version != 1:
            raise only_mutation_payload_format_version_1()
        request_hash = canonical_mutation_request_hash(
            {
                "mutation_type": self.mutation_type.value,
                "payload_format_version": self.payload_format_version,
                "payload": self.payload,
            }
        )
        object.__setattr__(self, "operation_id", operation_id)
        object.__setattr__(self, "resources", tuple(sorted(set(self.resources))))
        object.__setattr__(
            self,
            "dependency_resources",
            tuple(sorted(set(self.dependency_resources))),
        )
        object.__setattr__(self, "request_hash", request_hash)


@dataclass(frozen=True, kw_only=True)
class PendingMutation:
    request: QueuedMutationRequest
    state: PendingMutationState = PendingMutationState.QUEUED
    runtime_generation: int = 0
    message: str = ""


@dataclass(frozen=True, kw_only=True)
class PendingSqlOperationRecord:
    database_id: str
    operation_id: str
    mutation_type: CollaborationMutationType
    request_hash: str
    owning_surface: str
    resources: tuple[ResourceRef, ...]
    dependency_resources: tuple[ResourceRef, ...] = ()
    bid_uid: int | None = None
    page_uid: str = ""
    state: PendingMutationState = PendingMutationState.QUEUED

    def __post_init__(self) -> None:
        try:
            operation_id = str(uuid.UUID(str(self.operation_id)))
        except ValueError as exc:
            raise pending_sql_operation_ids() from exc
        if not self.database_id or not self.owning_surface or not self.resources:
            raise pending_sql_operation_record_is_incomplete()
        if len(self.request_hash) != _SHA256_HEX_LENGTH or any(
            character not in "0123456789abcdef" for character in self.request_hash
        ):
            raise pending_sql_operation_hashes()
        object.__setattr__(self, "operation_id", operation_id)
        object.__setattr__(self, "resources", tuple(sorted(set(self.resources))))
        object.__setattr__(
            self,
            "dependency_resources",
            tuple(sorted(set(self.dependency_resources))),
        )

    @classmethod
    def from_request(
        cls,
        request: QueuedMutationRequest,
        state: PendingMutationState = PendingMutationState.QUEUED,
    ) -> PendingSqlOperationRecord:
        return cls(
            database_id=request.database_id,
            operation_id=request.operation_id,
            mutation_type=request.mutation_type,
            request_hash=request.request_hash,
            owning_surface=request.owning_surface,
            resources=request.resources,
            dependency_resources=request.dependency_resources,
            bid_uid=request.bid_uid,
            page_uid=request.page_uid,
            state=state,
        )


@dataclass(frozen=True, kw_only=True)
class MutationExecutionResult:
    outcome_status: MutationOutcomeStatus
    created_resource_ids: tuple[str, ...] = ()
    authoritative_result: AuthoritativeMutationResult | None = None
    message: str = ""
    conflict: SynchronizationConflict | None = None
    commit_attempted: bool = False
    consumed_lock_tokens: tuple[str, ...] = ()
    created_locks: tuple[ResourceLock, ...] = ()
    rejection_reason: MutationRejectionReason | None = None
    user_message: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if (
            self.conflict is not None
            and self.outcome_status != MutationOutcomeStatus.CONFLICT
        ):
            raise only_a_conflict_outcome_may_carry()
        _require_rejection_reason_only_when_rejected(
            self.rejection_reason, self.outcome_status
        )
        if (
            self.outcome_status == MutationOutcomeStatus.COMMITTED
            and not self.commit_attempted
        ):
            object.__setattr__(self, "commit_attempted", True)


@dataclass(frozen=True, kw_only=True)
class QueuedMutationResult:
    database_id: str
    runtime_generation: int
    operation_id: str
    outcome_status: MutationOutcomeStatus
    created_resource_ids: tuple[str, ...] = ()
    authoritative_result: AuthoritativeMutationResult | None = None
    message: str = ""
    conflict: SynchronizationConflict | None = None
    commit_attempted: bool = False
    rejection_reason: MutationRejectionReason | None = None
    lock_holder: LockHolder | None = None
    connection_lost: bool = False
    sign_in_required: bool = False
    outlasted_a_close: bool = False
    bid_damaged: bool = False

    def __post_init__(self) -> None:
        try:
            operation_id = str(uuid.UUID(str(self.operation_id)))
        except ValueError as exc:
            raise queued_mutation_result_ids() from exc

        if (
            self.conflict is not None
            and self.outcome_status != MutationOutcomeStatus.CONFLICT
        ):
            raise only_a_conflict_outcome_may_carry()
        _require_rejection_reason_only_when_rejected(
            self.rejection_reason, self.outcome_status
        )
        if (
            self.outcome_status == MutationOutcomeStatus.COMMITTED
            and not self.commit_attempted
        ):
            object.__setattr__(self, "commit_attempted", True)
        object.__setattr__(self, "operation_id", operation_id)


_QUEUED_TAKEOFF_PREVIEW_UID_PREFIX = "pending:takeoff-placement:"


def queued_takeoff_preview_uid(operation_id: str, index: int) -> str:
    return f"{_QUEUED_TAKEOFF_PREVIEW_UID_PREFIX}{operation_id}:{index}"


def is_queued_takeoff_preview_uid(uid: str) -> bool:
    return uid.startswith(_QUEUED_TAKEOFF_PREVIEW_UID_PREFIX)


@dataclass(frozen=True)
class DatabaseChange:
    sequence: int
    commit_version: int
    transaction_id: str
    source_session_id: str | None
    resource: ResourceRef
    operation: ChangeOperation
    resulting_version: ConcurrencyToken | None = None
    changed_fields: tuple[str, ...] = ()
    payload: str = ""
    source_kind: ChangeSourceKind = ChangeSourceKind.OST_VISUALIZER


def replaced_bid_content_families(changes: Iterable[DatabaseChange]) -> set[str]:
    families = set()
    for change in changes:
        family = BID_CONTENT_FAMILY_BY_RESOURCE_TYPE.get(change.resource.resource_type)
        if family is None:
            continue
        families.add(family)
        if family == CollaborationResourceFamily.PAGES.value and (
            not change.changed_fields or "scale" in change.changed_fields
        ):
            families.add(CollaborationResourceFamily.ANNOTATIONS.value)
    return families


@dataclass(frozen=True)
class DatabaseChangeBatch:
    database_id: str
    feed_epoch: str
    minimum_valid_version: int
    high_water_version: int
    delivered_through_version: int
    changes: tuple[DatabaseChange, ...] = ()


@dataclass(frozen=True)
class DamagedRow:
    table: str
    uid: str


@dataclass(frozen=True)
class DamagedBid:
    bid_uid: int
    row: DamagedRow
    message: str


@dataclass(frozen=True)
class HydratedDatabaseChangeBatch:
    batch: DatabaseChangeBatch
    conditions_by_bid: dict[int, dict[str, Condition]] = field(default_factory=dict)
    condition_folders_by_bid: dict[int, dict[str, BidConditionFolder]] = field(
        default_factory=dict
    )
    areas_by_bid: dict[int, tuple[BidArea, ...]] = field(default_factory=dict)
    bid_data_by_bid: dict[int, BidLoadResult] = field(default_factory=dict)
    hierarchy_file: HierarchyFileEntry | None = None
    cdn_types: dict[str, CdnType] = field(default_factory=dict)
    default_layers: tuple[BidLayer, ...] | None = None
    job_statuses: tuple[JobStatus, ...] | None = None
    employees: tuple[Employee, ...] | None = None
    pay_classes: tuple[PayClass, ...] | None = None
    used_job_status_uids: frozenset[str] | None = None
    used_employee_uids: frozenset[str] | None = None
    cover_sheet_by_bid: dict[int, CoverSheetData] = field(default_factory=dict)
    page_delete_content_uids_by_bid: dict[int, frozenset[str]] = field(
        default_factory=dict
    )
    settings_defaults: dict | None = None
    damaged_rows_by_bid: dict[int, DamagedRow] = field(default_factory=dict)
    damaged_shared_rows: tuple[DamagedRow, ...] = ()
    reread_bid_uid: int | None = None


@dataclass(frozen=True)
class DatabaseChangePollResult:
    observed_batch: DatabaseChangeBatch
    remote_batch: HydratedDatabaseChangeBatch

    def __post_init__(self) -> None:
        observed = self.observed_batch
        remote = self.remote_batch.batch
        if (
            observed.database_id,
            observed.feed_epoch,
            observed.minimum_valid_version,
            observed.high_water_version,
            observed.delivered_through_version,
        ) != (
            remote.database_id,
            remote.feed_epoch,
            remote.minimum_valid_version,
            remote.high_water_version,
            remote.delivered_through_version,
        ):
            raise ValueError(
                COLLABORATION_DTOS_MESSAGE_OBSERVED_AND_HYDRATED_SQL_CHANGE_BATCHES
            )


@dataclass(frozen=True)
class SynchronizationConflict:
    database_id: str
    resource: ResourceRef
    reason: str
    expected: ConcurrencyToken | None = None
    actual: ConcurrencyToken | None = None
    kind: SynchronizationConflictKind = (
        SynchronizationConflictKind.OPTIMISTIC_CONCURRENCY
    )
    lock_holder: LockHolder | None = None


@dataclass(frozen=True)
class DatabaseMutationRequest:
    database_id: str
    session_id: str
    operation_id: str
    mutation_type: str
    request_hash: str
    result_format_version: int = 1
    resources: tuple[ResourceRef, ...] = ()
    expected_versions: tuple[ExpectedResourceVersion, ...] = ()
    required_lock_tokens: tuple[str, ...] = ()
    block_bid_child_locks: bool = False
    block_bid_active_editors: bool = False
    bid_lock_exempt: bool = False
    retained_lock_tokens: tuple[str, ...] = ()
    required_existing: tuple[ResourceRef, ...] = ()
    lock_created_items: bool = False
    known_entries: tuple[KnownEntry, ...] = ()
    listed_in: HierarchyFileEntry | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        try:
            operation_id = str(uuid.UUID(str(self.operation_id)))
        except ValueError as exc:
            raise database_mutation_operation_ids() from exc

        requested_type = self.mutation_type
        if isinstance(requested_type, CollaborationMutationType):
            requested_type = requested_type.value
        try:
            if isinstance(requested_type, Enum):
                _reject_foreign_mutation_type(requested_type)
            mutation_type = CollaborationMutationType(str(requested_type)).value
        except ValueError as exc:
            raise database_mutation_types_must_be_canonical() from exc
        request_hash = self.request_hash
        if len(request_hash) != _SHA256_HEX_LENGTH or any(
            character not in "0123456789abcdef" for character in request_hash
        ):
            raise mutation_request_hashes_must_be_lowercase()
        if self.result_format_version != 1:
            raise only_mutation_result_format_version_1()
        object.__setattr__(self, "operation_id", operation_id)
        object.__setattr__(self, "mutation_type", mutation_type)


T = TypeVar("T")


@dataclass(frozen=True)
class DatabaseMutationResult(Generic[T]):
    operation_id: str
    outcome_status: MutationOutcomeStatus
    value: T | None = None
    resulting_versions: dict[ResourceRef, ConcurrencyToken] = field(
        default_factory=dict
    )
    conflict: SynchronizationConflict | None = None
    failure_reason: str | None = None
    commit_attempted: bool = False
    consumed_lock_tokens: tuple[str, ...] = ()
    created_locks: tuple[ResourceLock, ...] = ()
    rejection_reason: MutationRejectionReason | None = None

    def __post_init__(self) -> None:
        try:
            operation_id = str(uuid.UUID(str(self.operation_id)))
        except ValueError as exc:
            raise database_mutation_result_ids() from exc
        _require_rejection_reason_only_when_rejected(
            self.rejection_reason, self.outcome_status
        )
        if (
            self.conflict is not None
            and self.outcome_status != MutationOutcomeStatus.CONFLICT
        ):
            raise only_a_conflict_outcome_may_carry()
        if (
            self.failure_reason is not None
            and self.outcome_status != MutationOutcomeStatus.FAILED_BEFORE_COMMIT
        ):
            raise only_a_failed_before_commit_outcome()
        if (
            self.value is not None
            and self.outcome_status != MutationOutcomeStatus.COMMITTED
        ):
            raise only_a_committed_outcome_may_carry()
        if (
            self.outcome_status == MutationOutcomeStatus.COMMITTED
            and not self.commit_attempted
        ):
            object.__setattr__(self, "commit_attempted", True)
        object.__setattr__(self, "operation_id", operation_id)


@dataclass(frozen=True, kw_only=True)
class DurableOperationResult:
    database_id: str
    operation_id: str
    found: bool
    mutation_type: str = ""
    request_hash: str = ""
    result_format_version: int = 0
    result_payload: str = ""

    def __post_init__(self) -> None:
        try:
            normalized_operation_id = str(uuid.UUID(str(self.operation_id)))
        except ValueError as exc:
            raise durable_operation_ids_must_be_uuids() from exc
        object.__setattr__(self, "operation_id", normalized_operation_id)
        if self.found:
            try:
                CollaborationMutationType(self.mutation_type)
            except ValueError as exc:
                raise durable_operation_result_has_a_noncanonical() from exc
            if len(self.request_hash) != _SHA256_HEX_LENGTH or any(
                character not in "0123456789abcdef" for character in self.request_hash
            ):
                raise durable_operation_result_has_an_invalid()
            if self.result_format_version != 1 or not self.result_payload:
                raise durable_operation_result_is_incomplete()


@dataclass(frozen=True)
class CollaborationStatus:
    database_id: str
    state: SynchronizationState
    message: str = ""
    locked_resources: frozenset[ResourceRef] = frozenset()
    conflicted_resources: frozenset[ResourceRef] = frozenset()
    lock_holders: Mapping[ResourceRef, LockHolder] = field(default_factory=dict)


@dataclass(frozen=True)
class CollaborationMetrics:
    database_id: str
    poll_count: int = 0
    poll_duration_seconds: float = 0.0
    transaction_count: int = 0
    change_row_count: int = 0
    reconciliation_count: int = 0
    reconciliation_duration_seconds: float = 0.0
    retention_gap_count: int = 0
    reconnect_count: int = 0


@dataclass(frozen=True)
class CollaborationPollingPolicy:
    selected_database_seconds: float = 1.0
    active_edit_seconds: float = 0.5
    inactive_database_seconds: float = 5.0
    heartbeat_seconds: float = 10.0
    jitter_ratio: float = 0.1
    maximum_batch_size: int = 500
    reconnect_backoff_seconds: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0, 30.0)
