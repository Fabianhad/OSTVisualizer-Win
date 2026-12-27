from pathlib import Path

from ..application.app_controller import AppControllerBuilder
from ..application.dtos.ai_takeoff_dtos import (
    AI_TAKEOFF_DIR_NAME,
    AI_TAKEOFF_SIDECAR_DIR_NAME,
)
from ..application.service_container import ServiceContainer
from ..application.services.ai_changeset_store import (
    AiChangesetProposals,
    AiChangesetStore,
)
from ..application.services.ai_takeoff_proposal_service import (
    AiTakeoffProposalService,
)
from ..application.services.ai_takeoff_read_service import AiTakeoffReadService
from ..application.services.ai_takeoff_sidecar_service import AiTakeoffSidecarService
from ..application.services.ai_takeoff_tokens import ProjectDataTokenReader
from ..application.services.conflict_resolution_service import ConflictResolutionService
from ..application.services.database_capability_service import DatabaseCapabilityService
from ..application.services.database_concurrency_token_service import (
    DatabaseConcurrencyTokenService,
)
from ..application.services.database_session_registry import DatabaseSessionRegistry
from ..application.services.local_draft_registry import LocalDraftRegistry
from ..application.services.pending_mutation_registry import PendingMutationRegistry
from ..application.services.remote_change_reconciliation_service import (
    RemoteChangeReconciliationService,
)
from ..application.services.sql_collaboration_coordinator import (
    SqlCollaborationCoordinator,
    SqlCollaborationServices,
)
from ..application.services.sql_workspace_state_service import SqlWorkspaceStateService
from ..application.services.waiting_sql_change_keeper import WaitingSqlChangeKeeper
from ..domain.aggregates.config_aggregate import ConfigAggregate
from ..domain.entities.ai_changeset import apply_block_for
from ..domain.entities.config import Config
from ..domain.repositories.i_config_repository import (
    DamagedSettingsNotCopiedError,
    IConfigRepository,
)
from ..infrastructure.app_paths import get_app_data_dir
from ..infrastructure.database.descriptor_registry import DatabaseDescriptorRegistry
from ..infrastructure.database.entity_version_reader import DatabaseEntityVersionReader
from ..infrastructure.events.event_bus import EventBus
from ..infrastructure.logging.logger_factory import LoggerFactory
from ..infrastructure.persistence.ai_takeoff_audit_log import AiTakeoffAuditLog
from ..infrastructure.persistence.repositories.json_ai_takeoff_sidecar_repository import (
    JsonAiTakeoffSidecarRepository,
)
from ..infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)
from ..infrastructure.persistence.repositories.json_pending_sql_operation_repository import (
    JsonPendingSqlOperationRepository,
)
from ..infrastructure.persistence.repositories.json_waiting_sql_change_journal import (
    JsonWaitingSqlChangeJournal,
)
from ..infrastructure.persistence.repositories.memory_annotation_view_repository import (
    MemoryAnnotationViewRepository,
)
from ..infrastructure.providers import (
    ApiClientProvider,
    InfrastructureServiceProvider,
    RepositoryProvider,
)
from ..infrastructure.sql.collaboration_store import SqlCollaborationStore
from ..infrastructure.sql.connection_manager import SqlConnectionManager
from ..infrastructure.sql.credential_store import WindowsCredentialStore
from ..infrastructure.sql.remote_change_reader import SqlRemoteChangeReader
from ..infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from ..infrastructure.sql.workspace_state_repository import SqlWorkspaceStateRepository
from ..presentation.managers.annotation_view_manager import QtAnnotationViewManager
from ..presentation.managers.main_hotlink_view_manager import QtMainHotlinkViewManager
from ..presentation.managers.view_window_manager import QtViewWindowManager
from ..presentation.services.ai_region_raster import raster_fill_region
from ..presentation.services.ai_takeoff_pdf_source import PageCachePdfSource
from ..presentation.services.qt_scene_notifier import QtSceneNotifier
from ..presentation.utils.qt_callback_bridge import OstSignaler, QtCallbackBridge
from ..presentation.utils.qt_message_notifier import QtMessageNotifier
from ..presentation.utils.qt_window_icon_provider import QtWindowIconProvider
from ..presentation.utils.scales import ALL_SCALES
from ..presentation.visualization.pdf.page_cache import PageCache


def read_startup_theme_choice(
    repository: IConfigRepository | None = None,
) -> str:
    try:
        theme = (repository or JsonConfigRepository()).load().theme
    except DamagedSettingsNotCopiedError as exc:
        theme = exc.readable.theme
    except (OSError, TypeError, ValueError):
        return Config.THEME_SYSTEM
    if theme in ConfigAggregate.VALID_THEMES:
        return theme
    return Config.THEME_SYSTEM


def configure_application(log_dir: Path | None = None) -> ServiceContainer:
    container = ServiceContainer()
    if log_dir is None:
        log_dir = get_app_data_dir()
    LoggerFactory.configure(log_dir)
    logger = LoggerFactory.get_logger("ost_visualizer")
    container.register_instance("logger", logger)
    descriptor_registry = DatabaseDescriptorRegistry()
    credential_store = WindowsCredentialStore()
    session_registry = DatabaseSessionRegistry()
    local_drafts = LocalDraftRegistry()
    pending_mutations = PendingMutationRegistry()
    conflict_resolution = ConflictResolutionService()
    sql_connections = SqlConnectionManager()
    sql_workspace_repository = SqlWorkspaceStateRepository(
        descriptor_registry,
        credential_store,
        sql_connections,
        logger=logger.getChild("SqlWorkspaceStateRepository"),
    )
    sql_workspace_service = SqlWorkspaceStateService(
        descriptor_registry,
        sql_workspace_repository,
        logger=logger.getChild("SqlWorkspaceStateService"),
    )
    container.register_instance("sql_workspace_state_service", sql_workspace_service)
    concurrency_tokens = DatabaseConcurrencyTokenService(
        DatabaseEntityVersionReader(
            descriptor_registry, credential_store, sql_connections
        ),
        local_drafts,
    )
    container.register_instance("database_session_registry", session_registry)
    container.register_instance("database_concurrency_tokens", concurrency_tokens)
    container.register_instance("local_draft_registry", local_drafts)
    container.register_instance("pending_mutation_registry", pending_mutations)
    icon_provider = QtWindowIconProvider()
    message_notifier = QtMessageNotifier(icon_provider=icon_provider)
    infrastructure_provider = InfrastructureServiceProvider(
        logger,
        callback_bridge_factory=QtCallbackBridge,
        icon_provider=icon_provider,
        message_notifier=message_notifier,
        descriptor_registry=descriptor_registry,
        credential_store=credential_store,
        database_session_registry=session_registry,
    )
    database_capability_service = DatabaseCapabilityService(
        descriptor_registry,
        infrastructure_provider.get_database_permission_probe(),
    )
    container.register_instance(
        "database_capability_service", database_capability_service
    )
    repository_provider = RepositoryProvider(
        logger,
        descriptor_registry=descriptor_registry,
        project_reader_factory=infrastructure_provider.get_mdb_reader,
    )
    api_client_provider = ApiClientProvider(logger)

    def event_bus_factory():
        return EventBus()

    def view_manager_factory(
        *,
        project_data_service,
        parent_window,
        view_kind="annotation",
        **manager_options,
    ):
        coord_factory = infrastructure_provider.get_coordinate_transformer_factory()
        color_service = infrastructure_provider.get_color_service()
        resolved_view_kind = str(view_kind).lower()
        if resolved_view_kind == "main":
            return QtMainHotlinkViewManager(parent_window)
        manager_cls = (
            QtAnnotationViewManager
            if resolved_view_kind == "annotation"
            else QtViewWindowManager
        )
        return manager_cls(
            project_data=project_data_service,
            coord_factory=coord_factory,
            color_service=color_service,
            infrastructure_provider=infrastructure_provider,
            parent_window=parent_window,
            **manager_options,
        )

    def repository_factory():
        return MemoryAnnotationViewRepository()

    scene_notifier = QtSceneNotifier()
    ost_signaler = OstSignaler()
    AppControllerBuilder(
        container=container,
        logger=logger,
        repository_provider=repository_provider,
        infrastructure_provider=infrastructure_provider,
        api_client_provider=api_client_provider,
        view_manager_factory=view_manager_factory,
        repository_factory=repository_factory,
        event_bus_factory=event_bus_factory,
        scene_notifier=scene_notifier,
        ost_signaler=ost_signaler,
    ).build()
    event_bus = container.get("event_bus")
    reconciliation = RemoteChangeReconciliationService(
        container.get("project_data_service"),
        event_bus,
        concurrency_tokens,
        local_drafts,
        conflict_resolution,
    )
    container.get("load_bid_use_case").set_damaged_row_namer(
        reconciliation.name_damaged_shared_rows
    )
    remote_change_reader = SqlRemoteChangeReader(
        descriptor_registry, credential_store, sql_connections
    )
    collaboration = SqlCollaborationCoordinator(
        services=SqlCollaborationServices(
            descriptor_registry=descriptor_registry,
            store=SqlCollaborationStore(
                descriptor_registry,
                credential_store,
                remote_change_reader,
                sql_connections,
            ),
            remote_reader=remote_change_reader,
            dispatcher=QtCallbackBridge(),
            reconciliation=reconciliation,
            capability_service=database_capability_service,
            session_registry=session_registry,
            concurrency_tokens=concurrency_tokens,
            local_drafts=local_drafts,
        ),
        event_bus=event_bus,
        supported_schema_version=SQL_SCHEMA_V1.version,
        pending_mutations=pending_mutations,
        operation_journal=JsonPendingSqlOperationRepository(logger=logger),
        waiting_changes=WaitingSqlChangeKeeper(
            JsonWaitingSqlChangeJournal(logger=logger)
        ),
    )
    collaboration.set_waiting_change_replayer(
        lambda database_id, replays: container.get(
            "project_write_service"
        ).replay_waiting_changes(database_id, replays)
    )
    container.register_instance("sql_collaboration_coordinator", collaboration)
    container.register_singleton(
        "ai_takeoff_pdf_source", lambda: PageCachePdfSource(PageCache())
    )
    container.register_singleton(
        "ai_takeoff_sidecar_repository",
        lambda: JsonAiTakeoffSidecarRepository(
            get_app_data_dir() / AI_TAKEOFF_DIR_NAME / AI_TAKEOFF_SIDECAR_DIR_NAME
        ),
    )
    container.register_singleton(
        "ai_takeoff_read_service",
        lambda: AiTakeoffReadService(
            container.get("project_data_service"),
            container.get("ai_takeoff_pdf_source"),
            container.get("ai_takeoff_sidecar_repository"),
            descriptor_registry.resolve,
        ),
    )
    container.register_singleton(
        "ai_takeoff_sidecar_service",
        lambda: AiTakeoffSidecarService(
            container.get("project_data_service"),
            container.get("ai_takeoff_sidecar_repository"),
            descriptor_registry.resolve,
        ),
    )
    container.register_singleton(
        "ai_takeoff_token_reader",
        lambda: ProjectDataTokenReader(container.get("project_data_service")),
    )
    container.register_singleton(
        "ai_changeset_store",
        lambda: AiChangesetStore(
            token_reader=container.get("ai_takeoff_token_reader").read_or_refuse
        ),
    )
    container.register_singleton(
        "ai_changeset_proposals",
        lambda: AiChangesetProposals(container.get("ai_changeset_store")),
    )
    container.register_singleton(
        "ai_takeoff_apply_gate",
        lambda: (
            lambda database_id: apply_block_for(
                descriptor_registry.resolve, database_id
            )
        ),
    )
    container.register_singleton(
        "ai_takeoff_proposal_service",
        lambda: AiTakeoffProposalService(
            read_service=container.get("ai_takeoff_read_service"),
            proposals=container.get("ai_changeset_proposals"),
            presets=ALL_SCALES,
            raster_fill=raster_fill_region,
            level_uids=lambda: _sidecar_level_uids(
                container.get("ai_takeoff_sidecar_service")
            ),
            apply_blocked=container.get("ai_takeoff_apply_gate"),
            look_at_drawing=container.get("ai_takeoff_token_reader").look_at_drawing,
        ),
    )
    container.register_singleton(
        "ai_takeoff_audit_log",
        lambda: AiTakeoffAuditLog(get_app_data_dir() / AI_TAKEOFF_DIR_NAME / "audit"),
    )
    return container


def _sidecar_level_uids(sidecar_service) -> set:
    context = sidecar_service.context()
    if context.sidecar is None or context.status != "ok":
        return set()
    return {level.uid for level in context.sidecar.levels}
