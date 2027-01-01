import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...domain.services.project_data_service import ProjectDataService
from ...shared.texts import (
    BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_EDITING_IS,
    BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_ITS_RESOURCE,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_CHANGE,
)
from ..dtos.collaboration_dtos import (
    CollaborationMutationType,
    DatabaseMutationRequest,
    DatabaseMutationResult,
    ExpectedResourceVersion,
    MutationOutcomeStatus,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationConflictKind,
    appends_to_collection,
    canonical_mutation_request_hash,
    lock_holder_message,
    requests_placer_locks,
)
from ..dtos.collaboration_resource_catalog import (
    CollaborationResourceType,
    resource_definition,
)
from ..dtos.known_entry import KnownEntry
from ..events.app_events import AppEvents
from ..interfaces.i_database_mutation_executor import (
    DatabaseWriteError,
    IDatabaseMutationExecutor,
    IMutationRecorder,
)
from ..interfaces.i_database_session_registry import IDatabaseSessionRegistry
from ..interfaces.i_mdb_connection_manager import DatabaseConnectionUnavailableError
from ..utils.user_text import shared_user_text
from .database_capability_service import DatabaseCapabilityService
from .database_concurrency_token_service import DatabaseConcurrencyTokenService
from .synchronization_conflict_publisher import publish_synchronization_conflict

if TYPE_CHECKING:
    from .active_bid_write_guard import ActiveBidWriteGuard


@dataclass(frozen=True)
class WriteServiceDependencies:
    mutation_executor: IDatabaseMutationExecutor
    session_registry: IDatabaseSessionRegistry
    concurrency_tokens: DatabaseConcurrencyTokenService
    database_capability_service: DatabaseCapabilityService
    reload_database: Callable[[str], bool] | None = None
    event_bus: object = None
    logger: logging.Logger | None = None
    bid_write_guard: "ActiveBidWriteGuard | None" = None
    project_data_service: object = None


@dataclass(frozen=True)
class MutationGuards:
    block_bid_child_locks: bool = False
    block_bid_active_editors: bool = False
    captured_versions: tuple[ExpectedResourceVersion, ...] = ()
    checks_only_captured: bool = False
    required_existing: tuple[ResourceRef, ...] = ()
    own_resources: tuple[ResourceRef, ...] = ()


_NO_MUTATION_GUARDS = MutationGuards()


@dataclass(frozen=True)
class _AdmittedMutation:
    database_id: str
    resources: tuple[ResourceRef, ...]
    operation: Callable[[IMutationRecorder], object]
    operation_id: str
    mutation_type: str
    request_hash: str
    result_format_version: int
    bid_lock_exempt: bool
    guards: MutationGuards


class BaseWriteService:
    def __init__(
        self,
        reload_database: Callable[[str], bool],
        event_bus,
        logger: logging.Logger | None = None,
    ) -> None:
        self._reload_database = reload_database
        self._event_bus = event_bus
        self.logger = logger or logging.getLogger(__name__)

    def reload_and_notify(
        self,
        file_path: str,
        *,
        image_sources_unchanged: bool = False,
        mesh_scene_unchanged: bool = False,
        page_scale_uids: tuple[str, ...] = (),
        external_change: bool = False,
    ) -> bool:
        if not self.reload_database(file_path):
            return False
        self.notify_database_refreshed(
            file_path,
            image_sources_unchanged=image_sources_unchanged,
            mesh_scene_unchanged=mesh_scene_unchanged,
            page_scale_uids=page_scale_uids,
            external_change=external_change,
        )
        return True

    def reload_database(self, file_path: str) -> bool:
        try:
            return self._reload_database(file_path)
        except Exception as error:
            self.logger.warning("Failed to reload database: %s", type(error).__name__)
            return False

    def notify_database_refreshed(
        self,
        file_path: str,
        *,
        image_sources_unchanged: bool = False,
        mesh_scene_unchanged: bool = False,
        page_scale_uids: tuple[str, ...] = (),
        external_change: bool = False,
    ) -> None:
        # Waiting settings and Undo steps of a replaced bid must not reach the new one.
        options = {"external_change": True} if external_change else {}
        self._event_bus.publish(
            AppEvents.DATABASE_REFRESHED,
            file_path=file_path,
            image_sources_unchanged=image_sources_unchanged,
            mesh_scene_unchanged=mesh_scene_unchanged,
            page_scale_uids=page_scale_uids,
            **options,
        )


def _listed_entry(resource: ResourceRef) -> tuple[str, str] | None:
    if resource_definition(resource.resource_type).bid_scoped:
        bid_uid = (
            resource.resource_id
            if resource.resource_type == CollaborationResourceType.BID.value
            else resource.bid_uid
        )
        if bid_uid is None:
            return None
        return CollaborationResourceType.BID.value, str(bid_uid)
    if (
        resource.resource_type
        in (
            CollaborationResourceType.PROJECT.value,
            CollaborationResourceType.PROJECT_BIDS.value,
        )
        and resource.resource_id != "orphan"
    ):
        return CollaborationResourceType.PROJECT.value, resource.resource_id
    return None


class DatabaseMutationWriteService(BaseWriteService):
    def __init__(
        self,
        reload_database: Callable[[str], bool],
        event_bus,
        mutation_executor: IDatabaseMutationExecutor,
        session_registry: IDatabaseSessionRegistry,
        concurrency_tokens: DatabaseConcurrencyTokenService,
        database_capability_service: DatabaseCapabilityService,
        project_data: ProjectDataService,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(reload_database, event_bus, logger)
        self._mutation_executor = mutation_executor
        self._session_registry = session_registry
        self._concurrency_tokens = concurrency_tokens
        self._database_capability_service = database_capability_service
        self._project_data = project_data

    def _execute_database_mutation(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        operation: Callable[[IMutationRecorder], object],
        *,
        operation_id: str = "",
        mutation_type: str = CollaborationMutationType.PROJECT_WRITE.value,
        request_hash: str = "",
        result_format_version: int = 1,
        publish_conflict_event: bool = True,
        bid_lock_exempt: bool = False,
        guards: MutationGuards = _NO_MUTATION_GUARDS,
    ) -> DatabaseMutationResult:
        operation_id = operation_id or str(uuid.uuid4())
        request_hash = request_hash or canonical_mutation_request_hash(
            {
                "mutation_type": mutation_type,
                "resources": resources,
                "result_format_version": result_format_version,
            }
        )
        with self._concurrency_tokens.mutation_scope(database_id):
            result = self._local_refusal(database_id, resources, operation_id)
            if result is None:
                result = self._execute_admitted_mutation(
                    _AdmittedMutation(
                        database_id=database_id,
                        resources=resources,
                        operation=operation,
                        operation_id=operation_id,
                        mutation_type=mutation_type,
                        request_hash=request_hash,
                        result_format_version=result_format_version,
                        bid_lock_exempt=bid_lock_exempt,
                        guards=guards,
                    )
                )
        if result.conflict is not None and publish_conflict_event:
            publish_synchronization_conflict(
                self._event_bus, result.conflict, guards.own_resources or resources
            )

        return result

    def _execute_edit_mutation(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        operation: Callable[[IMutationRecorder], object],
        **options,
    ) -> DatabaseMutationResult:
        try:
            return self._execute_database_mutation(
                database_id, resources, operation, **options
            )
        except DatabaseWriteError as error:
            self._log_refused_write(resources, error)
            return DatabaseMutationResult(
                operation_id=options.get("operation_id") or str(uuid.uuid4()),
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                failure_reason=shared_user_text(error)
                or PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_CHANGE,
            )

    def _log_refused_write(
        self, resources: tuple[ResourceRef, ...], error: DatabaseWriteError
    ) -> None:
        driver_error = error.__cause__
        self.logger.warning(
            "The driver refused a change of %s: %s",
            ", ".join(f"{item.resource_type} {item.resource_id}" for item in resources),
            shared_user_text(error)
            or (driver_error.args[0] if driver_error and driver_error.args else ""),
        )

    def _known_entries(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[KnownEntry, ...]:
        return tuple(
            KnownEntry(
                kind,
                uid,
                self._project_data.find_listed_name(
                    database_id,
                    uid,
                    is_project=kind == CollaborationResourceType.PROJECT.value,
                ),
            )
            for kind, uid in dict.fromkeys(filter(None, map(_listed_entry, resources)))
        )

    def _known_dependencies(
        self, database_id: str, dependencies: tuple[ResourceRef, ...]
    ) -> tuple[ResourceRef, ...]:
        if not dependencies:
            return ()
        self._concurrency_tokens.ensure_resources_loaded(database_id, dependencies)
        return tuple(
            item.resource
            for item in self._concurrency_tokens.expected_versions(
                database_id, dependencies
            )
        )

    def _local_refusal(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        operation_id: str,
    ) -> DatabaseMutationResult | None:
        if not self._database_capability_service.is_editable(database_id):
            self.logger.warning(
                BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_EDITING_IS
            )
            return DatabaseMutationResult(
                operation_id=operation_id,
                outcome_status=MutationOutcomeStatus.REJECTED,
            )
        for resource in resources:
            if not self._database_capability_service.is_editable(database_id, resource):
                self.logger.warning(
                    BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_ITS_RESOURCE
                )
                return self._held_resource_refusal(database_id, resource, operation_id)
        return None

    def _held_resource_refusal(
        self, database_id: str, resource: ResourceRef, operation_id: str
    ) -> DatabaseMutationResult:
        holder = self._database_capability_service.lock_holder(database_id, resource)
        if holder is None:
            return DatabaseMutationResult(
                operation_id=operation_id,
                outcome_status=MutationOutcomeStatus.REJECTED,
            )
        return DatabaseMutationResult(
            operation_id=operation_id,
            outcome_status=MutationOutcomeStatus.CONFLICT,
            conflict=SynchronizationConflict(
                database_id=database_id,
                resource=resource,
                reason=lock_holder_message(holder),
                kind=SynchronizationConflictKind.LEASE,
                lock_holder=holder,
            ),
        )

    def _execute_admitted_mutation(
        self, admitted: _AdmittedMutation
    ) -> DatabaseMutationResult:
        database_id = admitted.database_id
        resources = admitted.resources
        operation_id = admitted.operation_id
        guards = admitted.guards
        session_id = self._session_registry.get(database_id)
        self._concurrency_tokens.ensure_resources_loaded(database_id, resources)
        expected_versions = self._concurrency_tokens.expected_versions(
            database_id, resources
        )
        if guards.checks_only_captured:
            expected_versions = tuple(
                sorted(guards.captured_versions, key=lambda item: item.resource)
            )
        elif guards.captured_versions:
            versions = {item.resource: item for item in expected_versions}
            captured = tuple(
                item for item in guards.captured_versions if item.resource in resources
            )
            passed = tuple(
                item
                for item in captured
                if item.resource.resource_type
                == CollaborationResourceType.TAKEOFF.value
                and versions.get(item.resource, item) != item
            )
            versions.update({item.resource: item for item in captured})
            if passed:
                versions.update(
                    {
                        item.resource: item
                        for item in self._concurrency_tokens.after_own_saves(
                            database_id, passed
                        )
                    }
                )

            expected_versions = tuple(
                versions[resource] for resource in sorted(versions)
            )
        expected_versions = tuple(
            item
            for item in expected_versions
            if not appends_to_collection(admitted.mutation_type, item.resource)
        )
        request = DatabaseMutationRequest(
            database_id=database_id,
            session_id=session_id,
            operation_id=operation_id,
            mutation_type=admitted.mutation_type,
            request_hash=admitted.request_hash,
            result_format_version=admitted.result_format_version,
            resources=resources,
            expected_versions=expected_versions,
            required_lock_tokens=self._session_registry.lock_tokens(
                database_id, resources
            ),
            retained_lock_tokens=self._session_registry.retained_lock_tokens(
                database_id, resources
            ),
            block_bid_child_locks=guards.block_bid_child_locks,
            block_bid_active_editors=guards.block_bid_active_editors,
            bid_lock_exempt=admitted.bid_lock_exempt,
            required_existing=self._known_dependencies(
                database_id,
                tuple(sorted(set(guards.required_existing) - set(admitted.resources))),
            ),
            lock_created_items=requests_placer_locks(admitted.mutation_type),
            known_entries=self._known_entries(database_id, resources),
            listed_in=self._project_data.find_listed_file(database_id),
        )

        try:
            result = self._mutation_executor.execute(request, admitted.operation)
        except DatabaseConnectionUnavailableError as exc:
            self.logger.warning(
                "Database mutation could not open its connection: %s",
                exc,
            )
            result = DatabaseMutationResult(
                operation_id=operation_id,
                outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                failure_reason=str(exc),
            )
        if result.outcome_status == MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN:
            self._concurrency_tokens.keep_unanswered_checks(
                database_id, operation_id, expected_versions
            )
        if result.outcome_status == MutationOutcomeStatus.COMMITTED:
            if expected_versions and result.resulting_versions:
                self._concurrency_tokens.record_own_save(
                    database_id, expected_versions, result.resulting_versions
                )
            self._concurrency_tokens.apply_result(
                database_id, result.resulting_versions
            )
        return result
