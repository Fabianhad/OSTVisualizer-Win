from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from ...domain.entities.hierarchy_data import HierarchyData
from ...domain.entities.identity_refs import BidRef
from ...domain.entities.takeoff import (
    Takeoff,
    find_takeoff_parent_cycle_uids,
    find_takeoff_parent_page_mismatches,
)
from ...shared.texts import (
    REMOTE_CHANGE_RECONCILIATION_SERVICE_LABEL_A_ROW_WITHOUT_A_NUMBER,
    REMOTE_CHANGE_RECONCILIATION_SERVICE_LABEL_ROW_OF_THE_TABLE,
    REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_DAMAGED_IN_THE_DATABASE_AND_NOT,
    REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_THIS_BID_IS_NO_LONGER_UPDATED,
    REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION,
)
from ..condition_change_impact import condition_changes_require_plan_refresh
from ..dtos.collaboration_dtos import (
    ChangeOperation,
    DamagedBid,
    HydratedDatabaseChangeBatch,
    ReconciliationFailureKind,
    ReconciliationResult,
    replaced_bid_content_families,
)
from ..dtos.collaboration_resource_catalog import (
    AREA_RESOURCE_TYPES,
    BID_CONTENT_ENTITY_RESOURCE_TYPES,
    BID_CONTENT_FAMILY_BY_RESOURCE_TYPE,
    CONDITION_RESOURCE_TYPES,
    HIERARCHY_RESOURCE_TYPES,
    MASTER_DATA_RESOURCE_TYPES,
    SUPPORTED_REMOTE_RESOURCE_TYPES,
    CollaborationResourceFamily,
    CollaborationResourceType,
    parse_annotation_resource_id,
)
from ..events.app_events import AppEvents
from ..layer_change_impact import layer_rename_preserves_rendering

if TYPE_CHECKING:
    from ...domain.entities.bid import Bid
    from ...domain.services.project_data_service import ProjectDataService
    from ..dtos.collaboration_dtos import DamagedRow
    from ..dtos.remote_projection_dtos import RemoteProjectionBarrier
    from .conflict_resolution_service import ConflictResolutionService
    from .database_concurrency_token_service import DatabaseConcurrencyTokenService
    from .local_draft_registry import LocalDraftRegistry


def _master_data_complete(hydrated, database_resource_types) -> bool:
    required_master_data = {
        CollaborationResourceType.JOB_STATUS.value: hydrated.job_statuses,
        CollaborationResourceType.JOB_STATUSES_COLLECTION.value: hydrated.job_statuses,
        CollaborationResourceType.EMPLOYEE.value: hydrated.employees,
        CollaborationResourceType.EMPLOYEES_COLLECTION.value: hydrated.employees,
        CollaborationResourceType.PAY_CLASS.value: hydrated.pay_classes,
        CollaborationResourceType.PAY_CLASSES_COLLECTION.value: hydrated.pay_classes,
    }
    if any(
        required_master_data[resource_type] is None
        for resource_type in database_resource_types.intersection(required_master_data)
    ):
        return False
    if (
        database_resource_types.intersection(
            {
                CollaborationResourceType.JOB_STATUS.value,
                CollaborationResourceType.JOB_STATUSES_COLLECTION.value,
            }
        )
        and hydrated.used_job_status_uids is None
    ):
        return False
    return not (
        database_resource_types.intersection(
            {
                CollaborationResourceType.EMPLOYEE.value,
                CollaborationResourceType.EMPLOYEES_COLLECTION.value,
            }
        )
        and hydrated.used_employee_uids is None
    )


def _database_changes_complete(hydrated, database_changes) -> bool:
    database_resource_types = {
        change.resource.resource_type for change in database_changes
    }
    cover_sheet_bids = {
        change.resource.bid_uid
        for change in database_changes
        if change.resource.resource_type == CollaborationResourceType.COVER_SHEET.value
        and change.resource.bid_uid is not None
    }
    delete_content_bids = {
        change.resource.bid_uid
        for change in database_changes
        if change.resource.bid_uid is not None
        and (
            change.resource.resource_type == CollaborationResourceType.COVER_SHEET.value
            or change.resource.resource_type
            in {
                CollaborationResourceType.PAGE.value,
                CollaborationResourceType.PAGES_COLLECTION.value,
            }
        )
    }
    damaged_bids = hydrated.damaged_rows_by_bid.keys()
    if any(
        bid_uid not in hydrated.cover_sheet_by_bid
        for bid_uid in cover_sheet_bids - damaged_bids
    ):
        return False
    if any(
        bid_uid not in hydrated.page_delete_content_uids_by_bid
        for bid_uid in delete_content_bids - damaged_bids
    ):
        return False
    if (
        database_resource_types.intersection(HIERARCHY_RESOURCE_TYPES)
        and hydrated.settings_defaults is None
    ):
        return False
    if (
        CollaborationResourceType.DEFAULT_LAYERS_COLLECTION.value
        in database_resource_types
        and hydrated.default_layers is None
    ):
        return False
    return not (
        database_resource_types.intersection(MASTER_DATA_RESOURCE_TYPES)
        and not _master_data_complete(hydrated, database_resource_types)
    )


_BID_ROW_RESOURCE_TYPES = (
    CONDITION_RESOURCE_TYPES
    | AREA_RESOURCE_TYPES
    | frozenset(BID_CONTENT_FAMILY_BY_RESOURCE_TYPE)
)


def _without_the_rows_of_bid(
    hydrated: HydratedDatabaseChangeBatch, bid_uid: int
) -> HydratedDatabaseChangeBatch:
    def of_other_bids(rows_by_bid: dict) -> dict:
        return {uid: rows for uid, rows in rows_by_bid.items() if uid != bid_uid}

    return replace(
        hydrated,
        batch=replace(
            hydrated.batch,
            changes=tuple(
                change
                for change in hydrated.batch.changes
                if change.resource.resource_type not in _BID_ROW_RESOURCE_TYPES
                or change.resource.bid_uid not in {None, bid_uid}
            ),
        ),
        conditions_by_bid=of_other_bids(hydrated.conditions_by_bid),
        condition_folders_by_bid=of_other_bids(hydrated.condition_folders_by_bid),
        areas_by_bid=of_other_bids(hydrated.areas_by_bid),
        bid_data_by_bid=of_other_bids(hydrated.bid_data_by_bid),
    )


def _row_name(row: DamagedRow) -> str:
    label = (
        REMOTE_CHANGE_RECONCILIATION_SERVICE_LABEL_ROW_OF_THE_TABLE
        if row.uid
        else REMOTE_CHANGE_RECONCILIATION_SERVICE_LABEL_A_ROW_WITHOUT_A_NUMBER
    )
    return label.format(uid=row.uid, table=row.table)


def _damage_message(row: DamagedRow) -> str:
    return REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_THIS_BID_IS_NO_LONGER_UPDATED.format(
        row=_row_name(row)
    )


def _tables_read_whole(hydrated: HydratedDatabaseChangeBatch) -> set[str]:
    tables: set[str] = set()
    if hydrated.hierarchy_file is not None:
        tables |= {"BidProjects", "Bids"}
    if hydrated.default_layers is not None:
        tables.add("BidLayers")
    return tables


_CONDITION_TYPE_RESOURCE_TYPES = frozenset(
    {
        CollaborationResourceType.CONDITION_TYPE.value,
        CollaborationResourceType.CONDITION_TYPES_COLLECTION.value,
    }
)


def _condition_types_only(changes) -> bool:
    hierarchy_change_types = {
        change.resource.resource_type
        for change in changes
        if change.resource.resource_type in HIERARCHY_RESOURCE_TYPES
    }
    return bool(hierarchy_change_types) and (
        hierarchy_change_types.issubset(_CONDITION_TYPE_RESOURCE_TYPES)
    )


@dataclass(frozen=True)
class _HierarchyChangeKind:
    condition_types_only: bool
    condition_family_changed: bool


@dataclass
class _ActiveBidProjection:
    bid_uid: int
    active_changes: tuple
    conditions: dict | None
    folders: dict | None
    areas: list | None
    layer_name_only: bool
    previous_layers: list
    families: set[str] = field(default_factory=set)
    affected_page_uids_by_family: dict[str, tuple[str, ...]] = field(
        default_factory=dict
    )

    @property
    def condition_family_projected(self) -> bool:
        return self.conditions is not None and self.folders is not None


@dataclass(frozen=True)
class _RenderingImpact:
    layer_rendering_unchanged: bool
    page_texture_only: bool
    mesh_scene_unchanged: bool


@dataclass(frozen=True)
class _ConditionChangeSummary:
    condition_changes: tuple
    changed_fields: list[str]
    change_operations: list[str]
    unclassified_collection: bool
    projection_changed: bool

    @classmethod
    def of(cls, active_changes, *, catalog_changed: bool) -> _ConditionChangeSummary:
        condition_changes = tuple(
            change
            for change in active_changes
            if change.resource.resource_type
            == CollaborationResourceType.CONDITION.value
        )
        condition_collection_changes = tuple(
            change
            for change in active_changes
            if change.resource.resource_type
            == CollaborationResourceType.CONDITIONS_COLLECTION.value
        )
        condition_folder_changes = tuple(
            change
            for change in active_changes
            if change.resource.resource_type
            == CollaborationResourceType.CONDITION_FOLDER.value
        )
        changed_fields = sorted(
            {field for change in condition_changes for field in change.changed_fields}
        )
        if catalog_changed:
            changed_fields.append("condition_type_catalog")
            changed_fields.sort()
        change_operations = sorted(
            {change.operation.value for change in condition_changes}
        )
        unclassified_collection = bool(
            condition_collection_changes
            and not condition_changes
            and not condition_folder_changes
        )
        return cls(
            condition_changes=condition_changes,
            changed_fields=changed_fields,
            change_operations=change_operations,
            unclassified_collection=unclassified_collection,
            projection_changed=bool(condition_changes or unclassified_collection),
        )

    @property
    def plan_refresh_required(self) -> bool:
        return self.projection_changed and condition_changes_require_plan_refresh(
            self.changed_fields,
            self.change_operations,
        )


class RemoteChangeReconciliationService:
    def __init__(
        self,
        project_data: ProjectDataService,
        event_bus,
        concurrency_tokens: DatabaseConcurrencyTokenService,
        drafts: LocalDraftRegistry,
        conflict_resolution: ConflictResolutionService,
    ) -> None:
        self._project_data = project_data
        self._event_bus = event_bus
        self._concurrency_tokens = concurrency_tokens
        self._drafts = drafts
        self._conflict_resolution = conflict_resolution
        self._damaged_bid: tuple[str, Bid | None, DamagedBid] | None = None
        self._named_shared_rows: dict[str, set[DamagedRow]] = {}

    def capture_navigation_owner(self, database_id: str) -> Bid | None:
        active_ref = self._project_data.get_current_bid_ref()
        if active_ref is None or active_ref.file_path != database_id:
            return None
        return self._project_data.get_bid(active_ref)

    def navigation_owner_is_current(self, database_id: str, owner: Bid | None) -> bool:
        return self.capture_navigation_owner(database_id) is owner

    def damaged_bid(self, database_id: str) -> DamagedBid | None:
        if self._damaged_bid is None:
            return None
        damaged_database_id, owner, damaged = self._damaged_bid
        if damaged_database_id != database_id or not self.navigation_owner_is_current(
            database_id, owner
        ):
            return None
        return damaged

    def _hold_the_damaged_bid(
        self, hydrated: HydratedDatabaseChangeBatch, bid_uid: int
    ) -> HydratedDatabaseChangeBatch:
        database_id = hydrated.batch.database_id
        known = self.damaged_bid(database_id)
        row = hydrated.damaged_rows_by_bid.get(bid_uid)
        reread = hydrated.reread_bid_uid == bid_uid
        if row is None and (known is None or reread):
            self._damaged_bid = None
            return hydrated
        if known is None or (reread and known.row != row):
            message = _damage_message(row)
            self._damaged_bid = (
                database_id,
                self.capture_navigation_owner(database_id),
                DamagedBid(bid_uid=bid_uid, row=row, message=message),
            )
            self._event_bus.publish(AppEvents.STATUS_NOTICE, message=message)
        return _without_the_rows_of_bid(hydrated, bid_uid)

    def _name_damaged_shared_rows(self, hydrated: HydratedDatabaseChangeBatch) -> None:
        database_id = hydrated.batch.database_id
        found = hydrated.damaged_shared_rows
        read = _tables_read_whole(hydrated)
        self._named_shared_rows[database_id] = {
            row
            for row in self._named_shared_rows.get(database_id, set())
            if row.table not in read or row in found
        }
        self.name_damaged_shared_rows(database_id, found)

    def name_damaged_shared_rows(
        self, database_id: str, found: tuple[DamagedRow, ...]
    ) -> None:
        named = self._named_shared_rows.setdefault(database_id, set())
        new = [row for row in found if row not in named]
        named.update(new)
        if new:
            self._event_bus.publish(
                AppEvents.STATUS_NOTICE,
                message=REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_DAMAGED_IN_THE_DATABASE_AND_NOT.format(
                    rows=", ".join(_row_name(row) for row in new)
                ),
            )

    def forget_damaged_shared_rows(self, database_id: str) -> None:
        self._named_shared_rows.pop(database_id, None)

    def _keep_pages_of_damaged_bids(
        self, hydrated: HydratedDatabaseChangeBatch
    ) -> None:
        database_id = hydrated.batch.database_id
        held = self.damaged_bid(database_id)
        held_uids = set() if held is None else {held.bid_uid}
        damaged_uids = held_uids | hydrated.damaged_rows_by_bid.keys()
        if hydrated.hierarchy_file is None or not damaged_uids:
            return
        shown = self._project_data.get_hierarchy()
        read = HierarchyData([hydrated.hierarchy_file])
        for bid_uid in damaged_uids:
            bid_ref = BidRef(database_id, str(bid_uid))
            before = shown.find_bid_info(bid_ref)
            bid = read.find_bid_info(bid_ref)
            if before is None or bid is None:
                continue
            unread = bid.page_count and not (bid.folders or bid.pages_without_folder)
            if unread or bid_uid in held_uids:
                bid.folders = before.folders
                bid.pages_without_folder = before.pages_without_folder

    def apply(
        self,
        hydrated: HydratedDatabaseChangeBatch,
        projection_barrier: RemoteProjectionBarrier | None = None,
        *,
        local_completion: bool = False,
    ) -> ReconciliationResult:
        batch = hydrated.batch
        conflicts = (
            ()
            if local_completion
            else self._drafts.conflicts_for_changes(batch.database_id, batch.changes)
        )
        if conflicts:
            self._publish_draft_conflicts(batch.database_id, conflicts)
            return ReconciliationResult(applied=False)
        if any(
            change.resource.resource_type not in SUPPORTED_REMOTE_RESOURCE_TYPES
            for change in batch.changes
        ):
            return ReconciliationResult(
                applied=False,
                failure_kind=ReconciliationFailureKind.MALFORMED_PAYLOAD,
            )
        active_ref = self._project_data.get_current_bid_ref()
        if active_ref is not None and active_ref.file_path == batch.database_id:
            hydrated = self._hold_the_damaged_bid(hydrated, int(active_ref.bid_uid))
            batch = hydrated.batch
        condition_types_only = _condition_types_only(batch.changes)
        condition_family_changed = any(
            change.resource.resource_type in CONDITION_RESOURCE_TYPES
            for change in batch.changes
        )
        if not self._is_complete_for_active_bid(hydrated, active_ref):
            return ReconciliationResult(
                applied=False,
                failure_kind=ReconciliationFailureKind.MALFORMED_PAYLOAD,
            )
        self._replace_database_snapshots(hydrated)
        self._name_damaged_shared_rows(hydrated)
        self._keep_pages_of_damaged_bids(hydrated)
        if active_ref is None or active_ref.file_path != batch.database_id:
            return self._apply_without_active_bid(
                hydrated, projection_barrier, condition_types_only
            )
        projection = self._replace_active_bid_content(
            hydrated, projection_barrier, int(active_ref.bid_uid)
        )
        if projection is None:
            return ReconciliationResult(applied=False)
        self._finish_active_bid_projection(
            hydrated,
            projection_barrier,
            projection,
            _HierarchyChangeKind(
                condition_types_only=condition_types_only,
                condition_family_changed=condition_family_changed,
            ),
            local_completion=local_completion,
        )
        return ReconciliationResult(applied=True)

    def _publish_draft_conflicts(self, database_id: str, conflicts) -> None:
        for conflict in conflicts:
            resource = conflict.changed_resource
            plan = self._conflict_resolution.plan(conflict)
            self._event_bus.publish(
                AppEvents.SYNCHRONIZATION_CONFLICT,
                database_id=database_id,
                resource_type=resource.resource_type,
                resource_id=resource.resource_id,
                bid_uid=str(resource.bid_uid or ""),
                message=(
                    REMOTE_CHANGE_RECONCILIATION_SERVICE_MESSAGE_THIS_ITEM_CHANGED_IN_ANOTHER_SESSION
                ),
                blocks_database=False,
                draft_id=plan.draft_id,
                allowed_actions=[action.value for action in plan.actions],
            )

    def _apply_without_active_bid(
        self,
        hydrated: HydratedDatabaseChangeBatch,
        projection_barrier: RemoteProjectionBarrier | None,
        condition_types_only: bool,
    ) -> ReconciliationResult:
        batch = hydrated.batch
        if hydrated.hierarchy_file is not None:
            self._project_data.replace_database_hierarchy(
                hydrated.hierarchy_file,
                hydrated.cdn_types,
            )
        self._replace_database_settings(hydrated)
        self._concurrency_tokens.apply_remote_changes(batch.database_id, batch.changes)
        if hydrated.hierarchy_file is not None and not condition_types_only:
            self._event_bus.publish(
                AppEvents.REMOTE_HIERARCHY_CHANGED,
                database_id=batch.database_id,
                defer_plan_projection=projection_barrier is not None,
            )
        self._publish_database_settings_changed(hydrated)
        return ReconciliationResult(applied=True)

    def _replace_active_bid_content(
        self,
        hydrated: HydratedDatabaseChangeBatch,
        projection_barrier: RemoteProjectionBarrier | None,
        bid_uid: int,
    ) -> _ActiveBidProjection | None:
        batch = hydrated.batch
        active_changes = tuple(
            change
            for change in batch.changes
            if change.resource.bid_uid in {None, bid_uid}
        )
        conditions = hydrated.conditions_by_bid.get(bid_uid)
        folders = hydrated.condition_folders_by_bid.get(bid_uid)
        if (
            conditions is not None
            and folders is not None
            and not self._project_data.replace_condition_family(
                BidRef(batch.database_id, str(bid_uid)), conditions, folders
            )
        ):
            return None
        areas = hydrated.areas_by_bid.get(bid_uid)
        if areas is not None and not self._project_data.replace_bid_areas(
            BidRef(batch.database_id, str(bid_uid)), areas
        ):
            return None
        layer_name_only = bool(active_changes) and all(
            change.resource.resource_type == CollaborationResourceType.LAYER.value
            and change.operation == ChangeOperation.UPDATE
            and set(change.changed_fields) == {"name"}
            for change in active_changes
        )
        previous_layers = (
            [replace(layer) for layer in self._project_data.get_bid_layer_snapshot()]
            if layer_name_only
            else []
        )
        projection = _ActiveBidProjection(
            bid_uid=bid_uid,
            active_changes=active_changes,
            conditions=conditions,
            folders=folders,
            areas=areas,
            layer_name_only=layer_name_only,
            previous_layers=previous_layers,
        )
        bid_data = hydrated.bid_data_by_bid.get(bid_uid)
        if bid_data is not None and not self._replace_bid_families(
            batch.database_id, projection_barrier, bid_data, projection
        ):
            return None
        return projection

    def _replace_bid_families(
        self,
        database_id: str,
        projection_barrier: RemoteProjectionBarrier | None,
        bid_data,
        projection: _ActiveBidProjection,
    ) -> bool:
        active_changes = projection.active_changes
        families = {
            BID_CONTENT_FAMILY_BY_RESOURCE_TYPE[change.resource.resource_type]
            for change in active_changes
            if change.resource.resource_type in BID_CONTENT_FAMILY_BY_RESOURCE_TYPE
        }
        projection.families = families
        if CollaborationResourceFamily.ANNOTATIONS.value in families:
            annotation_page_uids = self._resolve_annotation_page_ownership(
                active_changes,
                self._project_data.get_all_annotations(),
                bid_data.bid_annotations,
            )
            if annotation_page_uids is not None:
                projection.affected_page_uids_by_family[
                    CollaborationResourceFamily.ANNOTATIONS.value
                ] = annotation_page_uids
        if CollaborationResourceFamily.TAKEOFFS.value in families:
            projection.affected_page_uids_by_family[
                CollaborationResourceFamily.TAKEOFFS.value
            ] = self._resolve_takeoff_page_ownership(
                active_changes,
                self._project_data.get_all_takeoffs(),
                bid_data.bid_takeoffs,
            )
        if projection_barrier is not None and "takeoffs" in families:
            transient_takeoff_uids = (
                projection_barrier.resource_uid_aliases_by_family.get("takeoffs", ())
            )
            if transient_takeoff_uids:
                self._project_data.remove_transient_takeoffs(transient_takeoff_uids)
        return not (
            families
            and not self._project_data.replace_remote_bid_families(
                BidRef(database_id, str(projection.bid_uid)),
                bid_data,
                replaced_bid_content_families(active_changes),
            )
        )

    def _finish_active_bid_projection(
        self,
        hydrated: HydratedDatabaseChangeBatch,
        projection_barrier: RemoteProjectionBarrier | None,
        projection: _ActiveBidProjection,
        hierarchy_change: _HierarchyChangeKind,
        *,
        local_completion: bool,
    ) -> None:
        batch = hydrated.batch
        if hydrated.hierarchy_file is not None:
            self._project_data.replace_database_hierarchy(
                hydrated.hierarchy_file,
                hydrated.cdn_types,
            )
        self._replace_database_settings(hydrated)
        self._concurrency_tokens.apply_remote_changes(batch.database_id, batch.changes)
        if hydrated.hierarchy_file is not None:
            self._publish_active_hierarchy_change(
                batch.database_id,
                projection_barrier,
                projection,
                hierarchy_change,
                local_completion=local_completion,
            )
        self._publish_database_settings_changed(hydrated)
        condition_summary = _ConditionChangeSummary.of(
            projection.active_changes,
            catalog_changed=(
                hierarchy_change.condition_types_only
                and hierarchy_change.condition_family_changed
            ),
        )
        if projection.condition_family_projected:
            self._publish_conditions_changed(
                batch.database_id,
                projection_barrier,
                projection,
                condition_summary,
                local_completion=local_completion,
            )
        if projection.areas is not None:
            self._event_bus.publish(
                AppEvents.REMOTE_AREAS_CHANGED,
                takeoff_family_pending=CollaborationResourceFamily.TAKEOFFS.value
                in projection.families,
                summary_refresh_required=(
                    not projection.condition_family_projected
                    and CollaborationResourceFamily.TAKEOFFS.value
                    not in projection.families
                ),
                database_id=batch.database_id,
                bid_uid=str(projection.bid_uid),
                area_uids=sorted(str(area.uid) for area in projection.areas),
                defer_plan_projection=projection_barrier is not None,
                local_completion=local_completion,
            )
        rendering = self._rendering_impact(projection)
        resource_uids_by_family: dict[str, list[str]] = {}
        if projection.families:
            resource_uids_by_family = self._publish_bid_content_changed(
                batch.database_id,
                projection_barrier,
                projection,
                rendering,
                local_completion=local_completion,
            )
        if projection_barrier is not None and (
            condition_summary.plan_refresh_required
            or projection.areas is not None
            or bool(projection.families)
        ):
            self._request_plan_projection(
                batch.database_id,
                projection_barrier,
                projection,
                condition_summary,
                (rendering, resource_uids_by_family),
            )

    def _publish_active_hierarchy_change(
        self,
        database_id: str,
        projection_barrier: RemoteProjectionBarrier | None,
        projection: _ActiveBidProjection,
        hierarchy_change: _HierarchyChangeKind,
        *,
        local_completion: bool,
    ) -> None:
        if (
            hierarchy_change.condition_types_only
            and not hierarchy_change.condition_family_changed
        ):
            self._event_bus.publish(
                AppEvents.CONDITIONS_CHANGED,
                database_id=database_id,
                bid_uid=str(projection.bid_uid),
                condition_uids=[],
                changed_fields=["condition_type_catalog"],
                change_operations=[],
                defer_plan_projection=False,
                invalidates_undo=False,
                local_completion=local_completion,
            )
        elif not hierarchy_change.condition_types_only:
            self._event_bus.publish(
                AppEvents.REMOTE_HIERARCHY_CHANGED,
                database_id=database_id,
                defer_plan_projection=projection_barrier is not None,
                condition_family_projected=projection.condition_family_projected,
                local_completion=local_completion,
            )

    def _publish_conditions_changed(
        self,
        database_id: str,
        projection_barrier: RemoteProjectionBarrier | None,
        projection: _ActiveBidProjection,
        condition_summary: _ConditionChangeSummary,
        *,
        local_completion: bool,
    ) -> None:
        self._event_bus.publish(
            AppEvents.CONDITIONS_CHANGED,
            database_id=database_id,
            bid_uid=str(projection.bid_uid),
            condition_uids=sorted(
                {
                    change.resource.resource_id
                    for change in condition_summary.condition_changes
                }
            ),
            changed_fields=(
                condition_summary.changed_fields
                if condition_summary.projection_changed
                else [CollaborationResourceType.CONDITION_FOLDER.value]
            ),
            change_operations=condition_summary.change_operations,
            defer_plan_projection=projection_barrier is not None,
            invalidates_undo=(
                not local_completion
                or ChangeOperation.DELETE.value in condition_summary.change_operations
            ),
            local_completion=local_completion,
        )

    def _rendering_impact(self, projection: _ActiveBidProjection) -> _RenderingImpact:
        active_changes = projection.active_changes
        layer_rendering_unchanged = (
            projection.layer_name_only
            and layer_rename_preserves_rendering(
                projection.previous_layers,
                self._project_data.get_bid_layer_snapshot(),
            )
        )
        page_texture_only = bool(active_changes) and all(
            change.resource.resource_type == CollaborationResourceType.PAGE.value
            and change.operation == ChangeOperation.UPDATE
            and bool(change.changed_fields)
            and set(change.changed_fields).issubset({"show_mode", "invert", "bitonal"})
            for change in active_changes
        )
        mesh_scene_unchanged = layer_rendering_unchanged or (
            bool(active_changes)
            and all(
                change.resource.resource_type == CollaborationResourceType.PAGE.value
                and change.operation == ChangeOperation.UPDATE
                and set(change.changed_fields) == {"name"}
                for change in active_changes
            )
        )
        return _RenderingImpact(
            layer_rendering_unchanged=layer_rendering_unchanged,
            page_texture_only=page_texture_only,
            mesh_scene_unchanged=mesh_scene_unchanged,
        )

    def _publish_bid_content_changed(
        self,
        database_id: str,
        projection_barrier: RemoteProjectionBarrier | None,
        projection: _ActiveBidProjection,
        rendering: _RenderingImpact,
        *,
        local_completion: bool,
    ) -> dict[str, list[str]]:
        active_changes = projection.active_changes
        image_sources_unchanged = rendering.layer_rendering_unchanged or (
            bool(active_changes)
            and all(
                change.resource.resource_type == CollaborationResourceType.PAGE.value
                and change.operation == ChangeOperation.UPDATE
                and bool(change.changed_fields)
                and set(change.changed_fields).issubset(
                    {
                        "scale",
                        "name",
                        "overlay_rect",
                        "overlay_placement",
                        "invert",
                        "bitonal",
                        "show_mode",
                    }
                )
                for change in active_changes
            )
        )
        resource_uids_by_family = {
            family: sorted(
                {
                    change.resource.resource_id
                    for change in active_changes
                    if BID_CONTENT_FAMILY_BY_RESOURCE_TYPE.get(
                        change.resource.resource_type
                    )
                    == family
                    and change.resource.resource_type
                    in BID_CONTENT_ENTITY_RESOURCE_TYPES
                }
                | set(
                    ()
                    if projection_barrier is None
                    else projection_barrier.resource_uid_aliases_by_family.get(
                        family, ()
                    )
                )
            )
            for family in projection.families
        }
        self._event_bus.publish(
            AppEvents.REMOTE_BID_CONTENT_CHANGED,
            area_family_projected=projection.areas is not None,
            condition_family_projected=projection.condition_family_projected,
            database_id=database_id,
            bid_uid=str(projection.bid_uid),
            families=sorted(projection.families),
            resource_uids_by_family=resource_uids_by_family,
            affected_page_uids_by_family=projection.affected_page_uids_by_family,
            defer_plan_projection=projection_barrier is not None,
            local_completion=local_completion,
            image_sources_unchanged=image_sources_unchanged,
            mesh_scene_unchanged=rendering.mesh_scene_unchanged,
            page_texture_only=rendering.page_texture_only,
        )
        return resource_uids_by_family

    def _request_plan_projection(
        self,
        database_id: str,
        projection_barrier: RemoteProjectionBarrier,
        projection: _ActiveBidProjection,
        condition_summary: _ConditionChangeSummary,
        content: tuple[_RenderingImpact, dict[str, list[str]]],
    ) -> None:
        rendering, resource_uids_by_family = content
        projected_families = tuple(sorted(projection.families))
        projected_condition_uids = tuple(
            sorted(
                {
                    change.resource.resource_id
                    for change in condition_summary.condition_changes
                }
            )
        )
        if condition_summary.unclassified_collection:
            projected_condition_uids = tuple(sorted(projection.conditions or ()))
        self._event_bus.publish(
            AppEvents.REMOTE_PLAN_PROJECTION_REQUESTED,
            mesh_scene_unchanged=rendering.mesh_scene_unchanged,
            page_texture_only=rendering.page_texture_only,
            database_id=database_id,
            bid_uid=str(projection.bid_uid),
            runtime_generation=projection_barrier.runtime_generation,
            families=projected_families,
            condition_uids=projected_condition_uids,
            condition_changed_fields=(
                tuple(condition_summary.changed_fields)
                if condition_summary.projection_changed
                else None
            ),
            condition_change_operations=tuple(condition_summary.change_operations),
            areas_changed=projection.areas is not None,
            resource_uids_by_family={
                family: tuple(resource_uids_by_family[family])
                for family in projected_families
            },
            barrier=projection_barrier,
            affected_page_uids_by_family=projection.affected_page_uids_by_family,
        )

    @staticmethod
    def _resolve_takeoff_page_ownership(
        active_changes, previous_takeoffs, authoritative_takeoffs
    ) -> tuple[str, ...]:
        takeoffs = (*previous_takeoffs, *authoritative_takeoffs)
        changed_uids = {
            str(change.resource.resource_id)
            for change in active_changes
            if change.resource.resource_type == CollaborationResourceType.TAKEOFF.value
        }
        collection_changed = any(
            change.resource.resource_type
            == CollaborationResourceType.TAKEOFFS_COLLECTION.value
            for change in active_changes
        )
        known_uids = {str(takeoff.uid) for takeoff in takeoffs}
        if collection_changed or not changed_uids.issubset(known_uids):
            changed_uids = known_uids
        return tuple(
            sorted(
                {
                    str(takeoff.page_uid)
                    for takeoff in takeoffs
                    if str(takeoff.uid) in changed_uids and takeoff.page_uid
                }
            )
        )

    @staticmethod
    def _resolve_annotation_page_ownership(
        active_changes,
        previous_annotations,
        authoritative_annotations,
    ) -> tuple[str, ...] | None:
        annotation_changes = tuple(
            change
            for change in active_changes
            if change.resource.resource_type
            == CollaborationResourceType.ANNOTATION.value
        )
        if not annotation_changes or any(
            change.resource.resource_type
            == CollaborationResourceType.ANNOTATIONS_COLLECTION.value
            for change in active_changes
        ):
            return None
        previous_by_identity = {
            (str(annotation.annotation_type), str(annotation.uid)): annotation
            for annotation in previous_annotations
        }
        authoritative_by_identity = {
            (str(annotation.annotation_type), str(annotation.uid)): annotation
            for annotation in authoritative_annotations
        }
        affected_page_uids: set[str] = set()
        for change in annotation_changes:
            try:
                identity = parse_annotation_resource_id(change.resource.resource_id)
            except ValueError:
                return None
            matching_annotations = tuple(
                annotation
                for annotation in (
                    previous_by_identity.get(identity),
                    authoritative_by_identity.get(identity),
                )
                if annotation is not None
            )
            if not matching_annotations:
                return None
            affected_page_uids.update(
                str(annotation.page_uid)
                for annotation in matching_annotations
                if annotation.page_uid
            )
        return tuple(sorted(affected_page_uids))

    def _replace_database_settings(self, hydrated) -> None:
        if all(
            value is None
            for value in (
                hydrated.default_layers,
                hydrated.job_statuses,
                hydrated.employees,
                hydrated.pay_classes,
                hydrated.used_job_status_uids,
                hydrated.used_employee_uids,
            )
        ):
            return
        self._project_data.replace_database_settings(
            hydrated.batch.database_id,
            default_layers=hydrated.default_layers,
            job_statuses=hydrated.job_statuses,
            employees=hydrated.employees,
            pay_classes=hydrated.pay_classes,
            used_job_status_uids=hydrated.used_job_status_uids,
            used_employee_uids=hydrated.used_employee_uids,
        )

    def _replace_database_snapshots(self, hydrated) -> None:
        database_id = hydrated.batch.database_id
        for bid_uid, cover_sheet in hydrated.cover_sheet_by_bid.items():
            self._project_data.replace_cover_sheet_data(
                database_id, str(bid_uid), cover_sheet
            )
        for bid_uid, page_uids in hydrated.page_delete_content_uids_by_bid.items():
            self._project_data.replace_page_delete_content_uids(
                database_id, str(bid_uid), page_uids
            )
        if hydrated.settings_defaults is not None:
            self._project_data.replace_settings_defaults(
                database_id, hydrated.settings_defaults
            )

    def _publish_database_settings_changed(self, hydrated) -> None:
        families = []
        if hydrated.default_layers is not None:
            families.append("default_layers")
        if hydrated.job_statuses is not None:
            families.append("job_statuses")
        if hydrated.employees is not None:
            families.append("employees")
        if hydrated.pay_classes is not None:
            families.append("pay_classes")
        if families:
            self._event_bus.publish(
                AppEvents.REMOTE_MASTER_DATA_CHANGED,
                database_id=hydrated.batch.database_id,
                families=families,
            )

    def _is_complete_for_active_bid(self, hydrated, active_ref) -> bool:
        database_changes = tuple(hydrated.batch.changes)
        if not _database_changes_complete(hydrated, database_changes):
            return False
        if active_ref is None or active_ref.file_path != hydrated.batch.database_id:
            return True
        bid_uid = int(active_ref.bid_uid)
        active_changes = tuple(
            change
            for change in hydrated.batch.changes
            if change.resource.bid_uid in {None, bid_uid}
        )
        resource_types = {change.resource.resource_type for change in active_changes}
        if resource_types.intersection(CONDITION_RESOURCE_TYPES) and (
            bid_uid not in hydrated.conditions_by_bid
            or bid_uid not in hydrated.condition_folders_by_bid
        ):
            return False
        if (
            resource_types.intersection(AREA_RESOURCE_TYPES)
            and bid_uid not in hydrated.areas_by_bid
        ):
            return False
        if resource_types.intersection(BID_CONTENT_FAMILY_BY_RESOURCE_TYPE):
            return self._bid_content_complete(hydrated, bid_uid)
        return True

    def _bid_content_complete(self, hydrated, bid_uid) -> bool:
        if bid_uid not in hydrated.bid_data_by_bid:
            return False
        bid_data = hydrated.bid_data_by_bid[bid_uid]
        if any(not isinstance(takeoff, Takeoff) for takeoff in bid_data.bid_takeoffs):
            return False
        takeoff_uids = [takeoff.uid for takeoff in bid_data.bid_takeoffs]
        if any(
            not takeoff.has_valid_contract() for takeoff in bid_data.bid_takeoffs
        ) or len(set(takeoff_uids)) != len(takeoff_uids):
            return False
        known_takeoffs = set(takeoff_uids)
        known_pages = set(bid_data.pages)
        available_conditions = hydrated.conditions_by_bid.get(bid_uid)
        if available_conditions is None:
            available_conditions = self._project_data.get_bid_conditions()
        known_conditions = set(available_conditions)
        parent_uid_by_takeoff_uid = {}
        for takeoff in bid_data.bid_takeoffs:
            if takeoff.page_uid not in known_pages:
                return False
            if takeoff.condition_uid not in known_conditions:
                return False
            if takeoff.is_hole and takeoff.parent_uid not in known_takeoffs:
                return False
            parent_uid_by_takeoff_uid[takeoff.uid] = takeoff.parent_uid
        if find_takeoff_parent_cycle_uids(parent_uid_by_takeoff_uid):
            return False
        return not find_takeoff_parent_page_mismatches(
            parent_uid_by_takeoff_uid,
            {t.uid: t.page_uid for t in bid_data.bid_takeoffs},
        )
