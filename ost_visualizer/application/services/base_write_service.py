import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...shared.texts import (
    BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_EDITING_IS,
    BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_ITS_RESOURCE,
)
from ..dtos.collaboration_dtos import (
    CollaborationMutationType,
    DatabaseMutationRequest,
    DatabaseMutationResult,
    ExpectedResourceVersion,
    MutationOutcomeStatus,
    ResourceRef,
    canonical_mutation_request_hash,
)
from ..events.app_events import AppEvents
from ..interfaces.i_database_mutation_executor import (
    IDatabaseMutationExecutor,
    IMutationRecorder,
)
from ..interfaces.i_database_session_registry import IDatabaseSessionRegistry
from ..interfaces.i_mdb_connection_manager import DatabaseConnectionUnavailableError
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


_NO_MUTATION_GUARDS = MutationGuards()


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
    ) -> bool:
        if not self.reload_database(file_path):
            return False
        self.notify_database_refreshed(
            file_path,
            image_sources_unchanged=image_sources_unchanged,
            mesh_scene_unchanged=mesh_scene_unchanged,
            page_scale_uids=page_scale_uids,
        )
        return True

    def reload_database(self, file_path: str) -> bool:
        try:
            return self._reload_database(file_path)
        except Exception:
            self.logger.warning("Failed to reload database", exc_info=True)
            return False

    def notify_database_refreshed(
        self,
        file_path: str,
        *,
        image_sources_unchanged: bool = False,
        mesh_scene_unchanged: bool = False,
        page_scale_uids: tuple[str, ...] = (),
    ) -> None:
        self._event_bus.publish(
            AppEvents.DATABASE_REFRESHED,
            file_path=file_path,
            image_sources_unchanged=image_sources_unchanged,
            mesh_scene_unchanged=mesh_scene_unchanged,
            page_scale_uids=page_scale_uids,
        )


class DatabaseMutationWriteService(BaseWriteService):
    def __init__(
        self,
        reload_database: Callable[[str], bool],
        event_bus,
        mutation_executor: IDatabaseMutationExecutor,
        session_registry: IDatabaseSessionRegistry,
        concurrency_tokens: DatabaseConcurrencyTokenService,
        database_capability_service: DatabaseCapabilityService,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(reload_database, event_bus, logger)
        self._mutation_executor = mutation_executor
        self._session_registry = session_registry
        self._concurrency_tokens = concurrency_tokens
        self._database_capability_service = database_capability_service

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
            if not self._database_capability_service.is_editable(database_id):
                self.logger.warning(
                    BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_EDITING_IS
                )
                return DatabaseMutationResult(
                    operation_id=operation_id,
                    outcome_status=MutationOutcomeStatus.REJECTED,
                )
            for resource in resources:
                if not self._database_capability_service.is_editable(
                    database_id, resource
                ):
                    self.logger.warning(
                        BASE_WRITE_SERVICE_LOG_DATABASE_MUTATION_REJECTED_BECAUSE_ITS_RESOURCE
                    )
                    return DatabaseMutationResult(
                        operation_id=operation_id,
                        outcome_status=MutationOutcomeStatus.REJECTED,
                    )
            session_id = self._session_registry.get(database_id)
            self._concurrency_tokens.ensure_resources_loaded(database_id, resources)
            expected_versions = self._concurrency_tokens.expected_versions(
                database_id, resources
            )
            if guards.captured_versions:
                versions = {item.resource: item for item in expected_versions}
                versions.update(
                    {item.resource: item for item in guards.captured_versions}
                )
                expected_versions = tuple(
                    versions[resource] for resource in sorted(versions)
                )
            request = DatabaseMutationRequest(
                database_id=database_id,
                session_id=session_id,
                operation_id=operation_id,
                mutation_type=mutation_type,
                request_hash=request_hash,
                result_format_version=result_format_version,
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
                bid_lock_exempt=bid_lock_exempt,
            )
            try:
                result = self._mutation_executor.execute(request, operation)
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
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                self._concurrency_tokens.apply_result(
                    database_id, result.resulting_versions
                )
        if result.conflict is not None and publish_conflict_event:
            publish_synchronization_conflict(self._event_bus, result.conflict)
        return result
