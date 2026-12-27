from __future__ import annotations

import contextlib
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import pyodbc

from ...application.dtos.collaboration_dtos import (
    ChangeOperation,
    DamagedRow,
    DatabaseChange,
    DatabaseChangeBatch,
    HydratedDatabaseChangeBatch,
    ResourceRef,
    replaced_bid_content_families,
)
from ...application.dtos.collaboration_resource_catalog import (
    AREA_RESOURCE_TYPES,
    BID_CONTENT_FAMILY_BY_RESOURCE_TYPE,
    BID_CONTENT_RESOURCE_TYPES,
    COLLABORATION_RESOURCE_CATALOG,
    CONDITION_RESOURCE_TYPES,
    HIERARCHY_RESOURCE_TYPES,
    MASTER_DATA_RESOURCE_TYPES,
    CollaborationResourceFamily,
    CollaborationResourceType,
    coalesced_resource_type,
)
from ...application.interfaces.i_remote_change_reader import IRemoteChangeReader
from ...domain.entities.file_results import BidLoadResult
from ...domain.entities.page import build_pages_from_bid_data
from ...domain.entities.takeoff import (
    find_takeoff_parent_cycle_uids,
    find_takeoff_parent_page_mismatches,
)
from ...shared.texts import (
    REMOTE_CHANGE_READER_MESSAGE_A_SQL_HYDRATION_QUERY_EXCEEDS_THE,
    REMOTE_CHANGE_READER_MESSAGE_SQL_CHANGE_TRACKING_METADATA_IS_UNAVAILABLE,
    REMOTE_CHANGE_READER_MESSAGE_THE_INITIAL_SQL_CHECKPOINT_IS_AHEAD,
    REMOTE_CHANGE_READER_MESSAGE_THE_SQL_HYDRATION_REPLAY_HAS_NO,
    REMOTE_CHANGE_READER_MESSAGE_THE_SQL_HYDRATION_REPLAY_LEFT_UNUSED,
    REMOTE_CHANGE_READER_MESSAGE_THE_SQL_HYDRATION_REPLAY_QUERY_ORDER,
    REMOTE_CHANGE_READER_MESSAGE_THE_SQL_TAKEOFF_HYDRATION_BATCH_RETURNED,
)
from ..database.bid_owned_identity import DamagedBidRowError
from ..mdb.components.hierarchy_reader import DamagedRows
from .connection_manager import SqlConnectionManager, begin_snapshot_transaction
from .descriptor_connection import SqlDescriptorConnectionFactory
from .reader import SqlProjectReader

if TYPE_CHECKING:
    from ...application.interfaces.i_credential_store import ICredentialStore
    from ...application.interfaces.i_database_descriptor_registry import (
        IDatabaseDescriptorRegistry,
    )

_MAX_HYDRATION_BATCH_PARAMETERS = 2000
_MAX_HYDRATION_BATCH_QUERIES = 400


@dataclass(frozen=True)
class _HydrationNeeds:
    takeoff_bids: set
    condition_bids: set
    area_bids: set
    bid_data_bids: set
    needs_hierarchy: bool
    cover_sheet_bids: set
    delete_content_bids: set
    needs_default_layers: bool
    master_resource_types: set


@dataclass(frozen=True)
class _MasterDataHydration:
    job_statuses: tuple | None = None
    employees: tuple | None = None
    pay_classes: tuple | None = None
    used_job_status_uids: frozenset | None = None
    used_employee_uids: frozenset | None = None


def _hydration_needs(hydration_changes) -> _HydrationNeeds:
    takeoff_bids = {
        change.resource.bid_uid
        for change in hydration_changes
        if change.resource.bid_uid is not None
        and BID_CONTENT_FAMILY_BY_RESOURCE_TYPE.get(change.resource.resource_type)
        == CollaborationResourceFamily.TAKEOFFS.value
    }
    condition_bids = {
        change.resource.bid_uid
        for change in hydration_changes
        if change.resource.bid_uid is not None
        and change.resource.resource_type in CONDITION_RESOURCE_TYPES
    }.union(takeoff_bids)
    area_bids = {
        change.resource.bid_uid
        for change in hydration_changes
        if change.resource.bid_uid is not None
        and change.resource.resource_type in AREA_RESOURCE_TYPES
    }
    bid_data_bids = {
        change.resource.bid_uid
        for change in hydration_changes
        if change.resource.bid_uid is not None
        and change.resource.resource_type in BID_CONTENT_RESOURCE_TYPES
    }
    hierarchy_display_master_types = {
        CollaborationResourceType.JOB_STATUS.value,
        CollaborationResourceType.JOB_STATUSES_COLLECTION.value,
        CollaborationResourceType.EMPLOYEE.value,
        CollaborationResourceType.EMPLOYEES_COLLECTION.value,
    }
    needs_hierarchy = any(
        change.resource.resource_type in HIERARCHY_RESOURCE_TYPES
        or change.resource.resource_type in hierarchy_display_master_types
        for change in hydration_changes
    )
    cover_sheet_bids = {
        change.resource.bid_uid
        for change in hydration_changes
        if change.resource.bid_uid is not None
        and change.resource.resource_type == CollaborationResourceType.COVER_SHEET.value
    }
    delete_content_bids = set(cover_sheet_bids)
    delete_content_bids.update(
        change.resource.bid_uid
        for change in hydration_changes
        if change.resource.bid_uid is not None
        and change.resource.resource_type
        in {
            CollaborationResourceType.PAGE.value,
            CollaborationResourceType.PAGES_COLLECTION.value,
        }
    )
    needs_default_layers = any(
        change.resource.resource_type
        == CollaborationResourceType.DEFAULT_LAYERS_COLLECTION.value
        for change in hydration_changes
    )
    master_resource_types = {
        change.resource.resource_type
        for change in hydration_changes
        if change.resource.resource_type in MASTER_DATA_RESOURCE_TYPES
    }
    return _HydrationNeeds(
        takeoff_bids=takeoff_bids,
        condition_bids=condition_bids,
        area_bids=area_bids,
        bid_data_bids=bid_data_bids,
        needs_hierarchy=needs_hierarchy,
        cover_sheet_bids=cover_sheet_bids,
        delete_content_bids=delete_content_bids,
        needs_default_layers=needs_default_layers,
        master_resource_types=master_resource_types,
    )


@contextlib.contextmanager
def _damage_noted(damaged_rows_by_bid: dict[int, DamagedRow], bid_uid: int):
    try:
        yield
    except DamagedBidRowError as exc:
        damaged_rows_by_bid.setdefault(bid_uid, exc.row)


def _damaged_takeoff_uid(takeoffs, pages, conditions) -> str | None:
    parents = {takeoff.uid: takeoff.parent_uid for takeoff in takeoffs}
    for takeoff in takeoffs:
        if (
            takeoff.page_uid not in pages
            or takeoff.condition_uid == str(None)
            or (conditions is not None and takeoff.condition_uid not in conditions)
            or (takeoff.is_hole and takeoff.parent_uid not in parents)
        ):
            return takeoff.uid
    misplaced = find_takeoff_parent_cycle_uids(
        parents
    ) or find_takeoff_parent_page_mismatches(
        parents, {takeoff.uid: takeoff.page_uid for takeoff in takeoffs}
    )
    return min(misplaced, key=int, default=None)


def _note_damaged_takeoffs(
    damaged_rows_by_bid: dict[int, DamagedRow], bid_data_by_bid, conditions_by_bid
) -> None:
    for bid_uid, bid_data in bid_data_by_bid.items():
        uid = _damaged_takeoff_uid(
            bid_data.bid_takeoffs, bid_data.bid_pages, conditions_by_bid.get(bid_uid)
        )
        if uid is not None:
            damaged_rows_by_bid.setdefault(bid_uid, DamagedRow("BidTakeoffs", uid))


class SqlRemoteChangeReader(IRemoteChangeReader):
    def __init__(
        self,
        descriptor_registry: IDatabaseDescriptorRegistry,
        credential_store: ICredentialStore,
        connection_manager: SqlConnectionManager | None = None,
    ) -> None:
        self._requests = SqlDescriptorConnectionFactory(
            descriptor_registry, credential_store
        )
        self._connections = connection_manager or SqlConnectionManager()
        self._reader = SqlProjectReader(
            descriptor_registry,
            credential_store,
            connection_manager=self._connections,
        )

    def initial_reconciliation(
        self, database_id: str, bid_uid: int | None, checkpoint: int
    ) -> HydratedDatabaseChangeBatch:
        resources = [ResourceRef(CollaborationResourceType.DATABASE.value, database_id)]
        resources.extend(
            ResourceRef(resource_type, "database")
            for resource_type in (
                CollaborationResourceType.DEFAULT_LAYERS_COLLECTION.value,
                CollaborationResourceType.JOB_STATUSES_COLLECTION.value,
                CollaborationResourceType.EMPLOYEES_COLLECTION.value,
                CollaborationResourceType.PAY_CLASSES_COLLECTION.value,
            )
        )
        if bid_uid is not None:
            resources.extend(
                ResourceRef(resource_type, str(bid_uid), bid_uid)
                for resource_type in (
                    CollaborationResourceType.CONDITIONS_COLLECTION.value,
                    CollaborationResourceType.AREAS_COLLECTION.value,
                    CollaborationResourceType.TAKEOFFS_COLLECTION.value,
                    CollaborationResourceType.ANNOTATIONS_COLLECTION.value,
                    CollaborationResourceType.PAGES_COLLECTION.value,
                    CollaborationResourceType.LAYERS_COLLECTION.value,
                )
            )
            resources.append(
                ResourceRef(
                    CollaborationResourceType.COVER_SHEET.value,
                    str(bid_uid),
                    bid_uid,
                )
            )
        request = self._requests.request(database_id, read_only=True)
        with self._connections.connection(request, autocommit=False) as connection:
            transaction_finished = False
            try:
                begin_snapshot_transaction(connection)
                with connection.cursor() as cursor:
                    cursor.execute("SELECT CHANGE_TRACKING_CURRENT_VERSION()")
                    version_row = cursor.fetchone()
                    if version_row is None or version_row[0] is None:
                        raise ValueError(
                            REMOTE_CHANGE_READER_MESSAGE_SQL_CHANGE_TRACKING_METADATA_IS_UNAVAILABLE
                        )
                    high_water_version = int(version_row[0])
                    if high_water_version < checkpoint:
                        raise ValueError(
                            REMOTE_CHANGE_READER_MESSAGE_THE_INITIAL_SQL_CHECKPOINT_IS_AHEAD
                        )
                batch = DatabaseChangeBatch(
                    database_id=database_id,
                    feed_epoch="",
                    minimum_valid_version=checkpoint,
                    high_water_version=high_water_version,
                    delivered_through_version=checkpoint,
                    changes=tuple(
                        DatabaseChange(
                            sequence=high_water_version,
                            commit_version=high_water_version,
                            transaction_id="initial-reconciliation",
                            source_session_id=None,
                            resource=resource,
                            operation=ChangeOperation.BULK_REFRESH,
                        )
                        for resource in resources
                    ),
                )
                hydrated = self.hydrate_connection(batch, connection)
                connection.commit()
                transaction_finished = True
            finally:
                if not transaction_finished:
                    _rollback(connection)
        return replace(hydrated, reread_bid_uid=bid_uid)

    def hydrate_connection(
        self, batch: DatabaseChangeBatch, connection
    ) -> HydratedDatabaseChangeBatch:
        hydration_changes = self._expand_global_bid_changes(batch, connection)
        needs = _hydration_needs(hydration_changes)
        if (
            not needs.condition_bids
            and not needs.area_bids
            and not needs.bid_data_bids
            and not needs.needs_hierarchy
            and not needs.needs_default_layers
            and not needs.master_resource_types
            and not needs.cover_sheet_bids
        ):
            return HydratedDatabaseChangeBatch(batch=batch)
        if self._is_takeoff_only_hydration(needs, hydration_changes):
            with contextlib.suppress(DamagedBidRowError):
                return self._hydrate_takeoff_only_batch(
                    batch,
                    connection,
                    tuple(sorted(needs.takeoff_bids)),
                )
        damaged_rows = DamagedRows()
        damaged = damaged_rows.by_bid
        hierarchy_file = None
        hierarchy_cdn_types = {}
        default_layers = None
        settings_defaults = None
        if needs.needs_hierarchy:
            hierarchy_file, hierarchy_cdn_types = self._reader.parse_file_connection(
                batch.database_id, connection, damaged_rows
            )
            settings_defaults = self._reader._parse_settings_defaults(connection)
        if needs.needs_default_layers:
            default_layers = tuple(
                self._reader._parse_default_layers(connection, damaged_rows.of_no_bid)
            )
        master_data = self._hydrate_master_data(connection, needs.master_resource_types)
        cover_sheet_by_bid = {}
        for bid_uid in sorted(needs.cover_sheet_bids):
            cover_sheet = None
            with _damage_noted(damaged, bid_uid):
                cover_sheet = self._reader._parse_cover_sheet_data(
                    connection, str(bid_uid)
                )
            if cover_sheet is not None:
                cover_sheet_by_bid[bid_uid] = cover_sheet
        page_delete_content_uids_by_bid = {}
        for bid_uid in sorted(needs.delete_content_bids):
            with _damage_noted(damaged, bid_uid):
                page_delete_content_uids_by_bid[bid_uid] = frozenset(
                    self._reader._parse_pages_with_delete_content(
                        connection, str(bid_uid)
                    )
                )
        conditions_by_bid, folders_by_bid, areas_by_bid = (
            self._hydrate_conditions_and_areas(
                connection, needs.condition_bids, needs.area_bids, damaged
            )
        )
        bid_data_by_bid = self._hydrate_bid_data(
            connection, hydration_changes, needs.bid_data_bids, damaged_rows
        )
        _note_damaged_takeoffs(damaged, bid_data_by_bid, conditions_by_bid)
        return HydratedDatabaseChangeBatch(
            batch=batch,
            conditions_by_bid=conditions_by_bid,
            condition_folders_by_bid=folders_by_bid,
            areas_by_bid=areas_by_bid,
            bid_data_by_bid=bid_data_by_bid,
            hierarchy_file=hierarchy_file,
            cdn_types=hierarchy_cdn_types,
            default_layers=default_layers,
            job_statuses=master_data.job_statuses,
            employees=master_data.employees,
            pay_classes=master_data.pay_classes,
            used_job_status_uids=master_data.used_job_status_uids,
            used_employee_uids=master_data.used_employee_uids,
            cover_sheet_by_bid=cover_sheet_by_bid,
            page_delete_content_uids_by_bid=page_delete_content_uids_by_bid,
            settings_defaults=settings_defaults,
            damaged_rows_by_bid=damaged,
            damaged_shared_rows=tuple(dict.fromkeys(damaged_rows.of_no_bid)),
        )

    @staticmethod
    def _expand_global_bid_changes(batch: DatabaseChangeBatch, connection):
        global_bid_types = {
            name
            for name, definition in COLLABORATION_RESOURCE_CATALOG.items()
            if definition.bid_scoped and coalesced_resource_type(name) == name
        }
        global_changes = tuple(
            change
            for change in batch.changes
            if change.resource.bid_uid is None
            and change.resource.resource_type in global_bid_types
        )
        if not global_changes:
            return batch.changes
        with connection.cursor() as cursor:
            cursor.execute("SELECT [UID] FROM [Bids] ORDER BY [UID]")
            bid_uids = tuple(int(row[0]) for row in cursor.fetchall())
        expanded_changes = []
        for change in batch.changes:
            if change not in global_changes:
                expanded_changes.append(change)
                continue
            expanded_changes.extend(
                replace(
                    change,
                    resource=replace(
                        change.resource, resource_id=str(bid_uid), bid_uid=bid_uid
                    ),
                )
                for bid_uid in bid_uids
            )
        return tuple(expanded_changes)

    def _is_takeoff_only_hydration(
        self, needs: _HydrationNeeds, hydration_changes
    ) -> bool:
        takeoff_bids = needs.takeoff_bids
        return (
            isinstance(self._reader, SqlProjectReader)
            and bool(takeoff_bids)
            and needs.condition_bids == takeoff_bids
            and needs.bid_data_bids == takeoff_bids
            and not needs.area_bids
            and not needs.needs_hierarchy
            and not needs.needs_default_layers
            and not needs.master_resource_types
            and not needs.cover_sheet_bids
            and all(
                change.resource.resource_type
                in {
                    CollaborationResourceType.TAKEOFF.value,
                    CollaborationResourceType.TAKEOFFS_COLLECTION.value,
                }
                for change in hydration_changes
            )
        )

    def _hydrate_master_data(
        self, connection, master_resource_types: set
    ) -> _MasterDataHydration:
        if not master_resource_types:
            return _MasterDataHydration()
        job_statuses = None
        used_job_status_uids = None
        employees = None
        used_employee_uids = None
        pay_classes = None
        if master_resource_types.intersection(
            {
                CollaborationResourceType.JOB_STATUS.value,
                CollaborationResourceType.JOB_STATUSES_COLLECTION.value,
            }
        ):
            job_statuses = tuple(self._reader._parse_job_statuses(connection))
            used_job_status_uids = frozenset(
                self._reader._parse_used_job_status_uids(connection)
            )
        needs_people = bool(
            master_resource_types.intersection(
                {
                    CollaborationResourceType.EMPLOYEE.value,
                    CollaborationResourceType.EMPLOYEES_COLLECTION.value,
                    CollaborationResourceType.PAY_CLASS.value,
                    CollaborationResourceType.PAY_CLASSES_COLLECTION.value,
                }
            )
        )
        if needs_people:
            parsed_employees, parsed_pay_classes = (
                self._reader._parse_employees_and_pay_classes(connection)
            )
            if master_resource_types.intersection(
                {
                    CollaborationResourceType.EMPLOYEE.value,
                    CollaborationResourceType.EMPLOYEES_COLLECTION.value,
                }
            ):
                employees = tuple(parsed_employees)
                used_employee_uids = frozenset(
                    self._reader._parse_used_employee_uids(connection)
                )
            if master_resource_types.intersection(
                {
                    CollaborationResourceType.PAY_CLASS.value,
                    CollaborationResourceType.PAY_CLASSES_COLLECTION.value,
                }
            ):
                pay_classes = tuple(parsed_pay_classes)
        return _MasterDataHydration(
            job_statuses=job_statuses,
            employees=employees,
            pay_classes=pay_classes,
            used_job_status_uids=used_job_status_uids,
            used_employee_uids=used_employee_uids,
        )

    def _hydrate_conditions_and_areas(
        self,
        connection,
        condition_bids: set,
        area_bids: set,
        damaged: dict[int, DamagedRow],
    ):
        conditions_by_bid = {}
        folders_by_bid = {}
        areas_by_bid = {}
        if not condition_bids and not area_bids:
            return conditions_by_bid, folders_by_bid, areas_by_bid
        schema = self._reader._schema(connection)
        cdn_types = self._reader._parse_cdn_types(connection) if condition_bids else {}
        for bid_uid in sorted(condition_bids):
            key = str(bid_uid)
            with _damage_noted(damaged, bid_uid):
                bid_layers = self._reader._parse_bid_layers_for_bid(connection, key)
                conditions_by_bid[bid_uid] = self._reader._parse_bid_conditions_for_bid(
                    connection,
                    key,
                    bid_layers,
                    cdn_types,
                    schema,
                )
                folders_by_bid[bid_uid] = (
                    self._reader._parse_bid_condition_folders_for_bid(
                        connection, key, schema
                    )
                )
        for bid_uid in sorted(area_bids):
            with _damage_noted(damaged, bid_uid):
                areas_by_bid[bid_uid] = tuple(
                    self._reader._parse_bid_areas_for_bid(
                        connection, str(bid_uid), schema
                    ).values()
                )
        return conditions_by_bid, folders_by_bid, areas_by_bid

    def _hydrate_bid_data(
        self,
        connection,
        hydration_changes,
        bid_data_bids: set,
        damaged_rows: DamagedRows,
    ):
        families_by_bid = {
            bid_uid: replaced_bid_content_families(
                change
                for change in hydration_changes
                if change.resource.bid_uid == bid_uid
            )
            for bid_uid in bid_data_bids
        }
        bid_data_by_bid = {}
        if not bid_data_bids:
            return bid_data_by_bid
        schema = self._reader._schema(connection)
        for bid_uid in sorted(bid_data_bids):
            with _damage_noted(damaged_rows.by_bid, bid_uid):
                bid_data_by_bid[bid_uid] = self._hydrate_bid_data_for_bid(
                    connection,
                    str(bid_uid),
                    families_by_bid[bid_uid],
                    schema,
                    damaged_rows.of_no_bid,
                )
        return bid_data_by_bid

    def _hydrate_bid_data_for_bid(
        self,
        connection,
        bid_key: str,
        families: set,
        schema,
        damaged_rows_of_no_bid: list[DamagedRow] | None = None,
    ) -> BidLoadResult:
        needs_page_graph = bool(
            families
            & {
                CollaborationResourceFamily.PAGES.value,
                CollaborationResourceFamily.TAKEOFFS.value,
            }
        )
        raw_layers = (
            self._reader._parse_bid_layers_for_bid(connection, bid_key)
            if families
            & {
                CollaborationResourceFamily.PAGES.value,
                CollaborationResourceFamily.ANNOTATIONS.value,
            }
            else {}
        )
        takeoffs, takeoff_extras = (
            self._reader._parse_bid_takeoffs_for_bid(connection, bid_key, schema)
            if needs_page_graph
            else ([], {})
        )
        pages = (
            self._reader._parse_bid_pages_for_bid(
                connection, bid_key, raw_layers, schema
            )
            if needs_page_graph
            else {}
        )
        annotations = (
            self._reader._parse_bid_annotations_for_bid(
                connection, bid_key, raw_layers, schema
            )
            if CollaborationResourceFamily.ANNOTATIONS.value in families
            else []
        )
        page_area_selections = (
            self._reader._parse_page_area_selections_for_bid(
                connection, bid_key, pages, schema
            )
            if CollaborationResourceFamily.PAGES.value in families
            else {}
        )
        layers = (
            self._reader._parse_bid_layers_for_sidebar(
                connection, bid_key, damaged_rows_of_no_bid
            )
            if CollaborationResourceFamily.LAYERS.value in families
            else []
        )
        return BidLoadResult(
            bid_takeoffs=takeoffs,
            bid_pages=pages,
            pages=build_pages_from_bid_data(pages, takeoffs),
            page_area_selections=page_area_selections,
            bid_annotations=annotations,
            bid_layers=layers,
            takeoff_extras=takeoff_extras,
        )

    def _hydrate_takeoff_only_batch(
        self,
        batch: DatabaseChangeBatch,
        connection,
        bid_uids: tuple[int, ...],
    ) -> HydratedDatabaseChangeBatch:
        schema = self._reader._schema(connection)
        recording = _QueryRecordingConnection(schema.get_columns("BidTakeoffs"))
        self._reader._parse_cdn_types(recording)
        for bid_uid in bid_uids:
            bid_key = str(bid_uid)
            layers = self._reader._parse_bid_layers_for_bid(recording, bid_key)
            self._reader._parse_bid_conditions_for_bid(
                recording,
                bid_key,
                layers,
                {},
                schema,
            )
            self._reader._parse_bid_condition_folders_for_bid(
                recording,
                bid_key,
                schema,
            )
        for bid_uid in bid_uids:
            bid_key = str(bid_uid)
            self._reader._parse_bid_takeoffs_for_bid(recording, bid_key, schema)
            self._reader._parse_bid_pages_for_bid(recording, bid_key, {}, schema)
        replay = _execute_recorded_queries(connection, recording.queries)
        cdn_types = self._reader._parse_cdn_types(replay)
        conditions_by_bid = {}
        folders_by_bid = {}
        bid_data_by_bid = {}
        for bid_uid in bid_uids:
            bid_key = str(bid_uid)
            layers = self._reader._parse_bid_layers_for_bid(replay, bid_key)
            conditions_by_bid[bid_uid] = self._reader._parse_bid_conditions_for_bid(
                replay,
                bid_key,
                layers,
                cdn_types,
                schema,
            )
            folders_by_bid[bid_uid] = self._reader._parse_bid_condition_folders_for_bid(
                replay,
                bid_key,
                schema,
            )
        for bid_uid in bid_uids:
            bid_key = str(bid_uid)
            takeoffs, takeoff_extras = self._reader._parse_bid_takeoffs_for_bid(
                replay,
                bid_key,
                schema,
            )
            pages = self._reader._parse_bid_pages_for_bid(
                replay,
                bid_key,
                {},
                schema,
            )
            bid_data_by_bid[bid_uid] = BidLoadResult(
                bid_takeoffs=takeoffs,
                bid_pages=pages,
                pages=build_pages_from_bid_data(pages, takeoffs),
                takeoff_extras=takeoff_extras,
            )
        replay.assert_consumed()
        damaged: dict[int, DamagedRow] = {}
        _note_damaged_takeoffs(damaged, bid_data_by_bid, conditions_by_bid)
        return HydratedDatabaseChangeBatch(
            batch=batch,
            conditions_by_bid=conditions_by_bid,
            condition_folders_by_bid=folders_by_bid,
            bid_data_by_bid=bid_data_by_bid,
            damaged_rows_by_bid=damaged,
        )


class _QueryRecordingCursor:
    def __init__(self, owner, takeoff_columns: frozenset[str]) -> None:
        self._owner = owner
        self._takeoff_columns = takeoff_columns
        self.description = ()

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        return False

    def execute(self, sql, *parameters):
        self._owner.queries.append((str(sql), tuple(parameters)))
        if "FROM [BidTakeoffs]" in str(sql):
            self.description = tuple(
                (column,) for column in sorted(self._takeoff_columns)
            )
        else:
            self.description = ()
        return self

    @staticmethod
    def fetchone():
        return None

    @staticmethod
    def fetchall():
        return ()


class _QueryRecordingConnection:
    def __init__(self, takeoff_columns: frozenset[str]) -> None:
        self._takeoff_columns = takeoff_columns
        self.queries: list[tuple[str, tuple[object, ...]]] = []

    def cursor(self):
        return _QueryRecordingCursor(self, self._takeoff_columns)


class _QueryReplayCursor:
    def __init__(self, owner) -> None:
        self._owner = owner
        self.description = ()
        self._rows = ()
        self._position = 0

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        return False

    def execute(self, sql, *parameters):
        expected_sql, expected_parameters, description, rows = self._owner.pop()
        if (
            _normalized_sql(sql) != _normalized_sql(expected_sql)
            or tuple(parameters) != expected_parameters
        ):
            raise RuntimeError(
                REMOTE_CHANGE_READER_MESSAGE_THE_SQL_HYDRATION_REPLAY_QUERY_ORDER
            )
        self.description = description
        self._rows = rows
        self._position = 0
        return self

    def fetchone(self):
        if self._position >= len(self._rows):
            return None
        row = self._rows[self._position]
        self._position += 1
        return row

    def fetchall(self):
        remaining = self._rows[self._position :]
        self._position = len(self._rows)
        return remaining


class _QueryReplayConnection:
    def __init__(self, results) -> None:
        self._results = list(results)

    def cursor(self):
        return _QueryReplayCursor(self)

    def pop(self):
        if not self._results:
            raise RuntimeError(
                REMOTE_CHANGE_READER_MESSAGE_THE_SQL_HYDRATION_REPLAY_HAS_NO
            )
        return self._results.pop(0)

    def assert_consumed(self) -> None:
        if self._results:
            raise RuntimeError(
                REMOTE_CHANGE_READER_MESSAGE_THE_SQL_HYDRATION_REPLAY_LEFT_UNUSED
            )


def _execute_recorded_queries(connection, queries):
    if not queries:
        return _QueryReplayConnection(())
    results = []
    for batch in _recorded_query_batches(queries):
        results.extend(_execute_recorded_query_batch(connection, batch))
    return _QueryReplayConnection(results)


def _recorded_query_batches(queries):
    batch = []
    parameter_count = 0
    for query in queries:
        query_parameter_count = len(query[1])
        if query_parameter_count > _MAX_HYDRATION_BATCH_PARAMETERS:
            raise ValueError(
                REMOTE_CHANGE_READER_MESSAGE_A_SQL_HYDRATION_QUERY_EXCEEDS_THE
            )
        if batch and (
            len(batch) >= _MAX_HYDRATION_BATCH_QUERIES
            or parameter_count + query_parameter_count > _MAX_HYDRATION_BATCH_PARAMETERS
        ):
            yield tuple(batch)
            batch = []
            parameter_count = 0
        batch.append(query)
        parameter_count += query_parameter_count
    if batch:
        yield tuple(batch)


def _execute_recorded_query_batch(connection, queries):
    sql = "; ".join(query.rstrip().rstrip(";") for query, _parameters in queries)
    parameters = tuple(
        parameter
        for _query, query_parameters in queries
        for parameter in query_parameters
    )
    results = []
    with connection.cursor() as cursor:
        cursor.execute(sql, *parameters)
        for index, (query, query_parameters) in enumerate(queries):
            results.append(
                (
                    query,
                    query_parameters,
                    tuple(cursor.description or ()),
                    tuple(cursor.fetchall()),
                )
            )
            if index + 1 < len(queries) and not cursor.nextset():
                raise RuntimeError(
                    REMOTE_CHANGE_READER_MESSAGE_THE_SQL_TAKEOFF_HYDRATION_BATCH_RETURNED
                )
    return results


def _normalized_sql(sql) -> str:
    return " ".join(str(sql).split())


def _rollback(connection) -> None:
    with contextlib.suppress(pyodbc.Error):
        connection.rollback()
