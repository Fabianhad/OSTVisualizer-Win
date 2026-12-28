import logging
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import TypedDict, Unpack

from PySide6 import QtWidgets
from PySide6.QtCore import QByteArray, Qt

from ...application.condition_change_impact import (
    condition_changes_require_plan_refresh,
)
from ...application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ...application.dtos.collaboration_resource_catalog import (
    CollaborationResourceFamily,
    resource_families_affect_page,
)
from ...application.dtos.detached_view_navigation import (
    DetachedViewNavigationSource,
)
from ...application.dtos.page_view_dto import PageViewDto
from ...application.dtos.remote_projection_dtos import (
    ProjectionFailureCause,
    RemoteProjectionBarrier,
    RemoteProjectionToken,
)
from ...application.dtos.snap_preferences_dto import SnapPreferencesDto
from ...application.events.app_events import AppEvents
from ...application.interfaces.i_color_service import IColorService
from ...application.interfaces.i_coordinate_transformer_factory import (
    ICoordinateTransformerFactory,
)
from ...application.interfaces.i_infrastructure_service_provider import (
    IInfrastructureServiceProvider,
)
from ...application.interfaces.i_shutdown_aware import IShutdownAware
from ...application.interfaces.i_window_icon_provider import IWindowIconProvider
from ...domain.entities.annotation_view import AnnotationView
from ...domain.entities.file_state import normalize_path
from ...domain.entities.named_view import build_named_view_from_annotation
from ...domain.entities.workspace_state import DetachedWindowState
from ...domain.repositories.i_annotation_view_repository import (
    IAnnotationViewRepository,
)
from ...domain.services.project_data_service import ProjectDataService
from ...shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_STOPPED_BEFORE_THE_MUTATION,
    SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_STOPPED_BEFORE_THE_QUEUED,
)
from ..coordinators.remote_plan_update_pipeline import (
    PlanProjectionHooks,
    RemotePlanUpdatePipeline,
)
from ..errors import detached_view_manager_initialization_cleanup_failed
from ..services.annotation_write_coordinator import AnnotationWriteCoordinator
from ..services.undo_redo_service import (
    UndoRedoService,
    condition_history_changes,
    remote_content_history_changes,
)
from ..texts import (
    DETACHED_PAGE_VIEW_MANAGER_MESSAGE_THE_PAGE_SCALE_COULD_NOT_BE,
    DETACHED_PAGE_VIEW_MANAGER_TITLE_SET_SCALE,
)
from ..utils.keyword_options import reject_unknown_options
from ..utils.lock_refusal import local_refusal_result
from ..utils.messagebox import (
    show_warning,
)
from ..utils.qt_callback_bridge import QtVoidCallback
from ..utils.qt_lifecycle import delete_later_if_valid
from ..visualization.utils.source_signature import invalidate_source_files
from .ui_access_manager import (
    Feature,
    PlanSurfaceAccessContext,
    PlanSurfaceAccessState,
)

_INTERNAL_REFUSALS = frozenset(
    {
        SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_STOPPED_BEFORE_THE_MUTATION,
        SQL_COLLABORATION_COORDINATOR_MESSAGE_SQL_COLLABORATION_STOPPED_BEFORE_THE_QUEUED,
    }
)


def _collect_pages_from_bid(bid) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for folder in bid.folders.values():
        _collect_pages_from_folder(folder, result)
    result.extend((page.uid, page.name) for page in bid.pages_without_folder)
    return result


def _collect_pages_from_folder(folder, result: list[tuple[str, str]]) -> None:
    for subfolder in folder.subfolders.values():
        _collect_pages_from_folder(subfolder, result)
    result.extend((page.uid, page.name) for page in folder.pages)


@dataclass(frozen=True)
class _DetachedPlanIdentity:
    database_id: str
    bid_uid: str
    page_uid: str
    view_uid: str
    surface_id: str
    update_generation: int
    barrier: RemoteProjectionBarrier
    local_refresh_generation: int = 0


@dataclass(frozen=True)
class _DetachedPlanSnapshot:
    page: object
    takeoffs: tuple
    conditions: tuple
    annotations: tuple
    bid_ref: object
    ordered_pages: tuple
    target_named_view_uid: str | None
    page_area_selections: tuple
    hidden_layer_uids: frozenset[str]
    annotation_layer_uid: str | None
    display_mode: str
    grayscale_enabled: bool
    identity: _DetachedPlanIdentity | None = None


class DetachedPageViewManagerOptions(TypedDict, total=False):
    write_service: object
    annotation_write_service: object
    saved_window_state_provider: Callable[[], DetachedWindowState] | None
    parent_window: QtWidgets.QWidget | None
    logger: logging.Logger | None


class DetachedPageViewManager(IShutdownAware):
    def __init__(
        self,
        event_bus,
        icon_provider: IWindowIconProvider,
        repository: IAnnotationViewRepository,
        project_data: ProjectDataService,
        config_model,
        coord_factory: ICoordinateTransformerFactory,
        color_service: IColorService,
        infrastructure_provider: IInfrastructureServiceProvider,
        ui_access_manager,
        *,
        window_factory: Callable[..., QtWidgets.QMainWindow],
        **options: Unpack[DetachedPageViewManagerOptions],
    ):
        reject_unknown_options(
            "DetachedPageViewManager.__init__", options, DetachedPageViewManagerOptions
        )
        parent_window = options.get("parent_window")
        self.event_bus = event_bus
        self.icon_provider = icon_provider
        self.repository = repository
        self.project_data = project_data
        self.config_model = config_model
        self._coord_factory = coord_factory
        self.parent_window = parent_window
        self.logger = options.get("logger") or logging.getLogger(__name__)
        self._color_service = color_service
        self._infrastructure_provider = infrastructure_provider
        self._window_factory = window_factory
        self._write_service = options.get("write_service")
        self._annotation_write_service = options.get("annotation_write_service")
        self._saved_window_state_provider = options.get("saved_window_state_provider")
        self._ui_access_manager = ui_access_manager
        self._access_listener_registered = False
        self._window: QtWidgets.QMainWindow | None = None
        self._window_undo_service: UndoRedoService | None = None
        self._opening = False
        self._lifecycle_generation = 0
        self._visibility_changed_callback = None
        self._refresh_signaler = QtVoidCallback(self._refresh_window, parent_window)
        self._remote_update_generation = 0
        self._local_refresh_generation = 0
        self._remote_surface_id = f"detached-plan:{id(self)}"
        self._remote_plan_pipeline = RemotePlanUpdatePipeline(
            callback_bridge=infrastructure_provider.get_thread_callback_bridge(),
            prepare=self._prepare_page_data,
            apply=self._apply_remote_page_data,
            is_current=self._is_remote_page_data_current,
            coalesce=lambda _previous, current: current,
            can_coalesce=self._can_coalesce_remote_page_data,
            hooks=PlanProjectionHooks(
                blocked=self._remote_projection_blocked,
                shown=self._remote_projection_shown,
                settled=self._remote_projection_settled,
                marker=self._window_overlay_marker,
                quiet=self._window_is_quiet,
                apply_latest=self._apply_latest_remote_page_data,
                note_failure=self._note_remote_projection_failure,
            ),
        )
        subscriptions = (
            (AppEvents.DATABASE_REFRESHED, self._on_database_refreshed),
            (AppEvents.PAGE_METADATA_CHANGED, self._on_page_metadata_changed),
            (AppEvents.FILE_UNLOADED, self._on_file_unloaded),
            (AppEvents.TAKEOFFS_CHANGED, self._on_takeoffs_changed),
            (AppEvents.LAYER_VISIBILITY_CHANGED, self._on_layer_visibility_changed),
            (AppEvents.ANNOTATIONS_CHANGED, self._on_annotations_changed),
            (
                AppEvents.ANNOTATION_LIFETIMES_DELETED,
                self._on_annotation_lifetimes_deleted,
            ),
            (
                AppEvents.REMOTE_BID_CONTENT_CHANGED,
                self._on_remote_bid_content_changed,
            ),
            (AppEvents.CONDITIONS_CHANGED, self._on_conditions_changed),
            (AppEvents.REMOTE_AREAS_CHANGED, self._on_remote_areas_changed),
            (AppEvents.BID_AREAS_DELETED, self._on_bid_areas_deleted),
            (AppEvents.REMOTE_HIERARCHY_CHANGED, self._on_remote_hierarchy_changed),
            (
                AppEvents.REMOTE_PLAN_PROJECTION_REQUESTED,
                self._on_remote_plan_projection_requested,
            ),
        )
        subscribed = []
        try:
            for event_type, callback in subscriptions:
                self.event_bus.subscribe(event_type, callback)
                subscribed.append((event_type, callback))
        except Exception as initialization_error:
            cleanup_errors = []
            for event_type, callback in reversed(subscribed):
                try:
                    self.event_bus.unsubscribe(event_type, callback)
                except Exception as cleanup_error:
                    cleanup_errors.append(cleanup_error)
            try:
                self._remote_plan_pipeline.cleanup()
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
            self._remote_plan_pipeline = None
            try:
                self._refresh_signaler.cleanup()
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
            try:
                delete_later_if_valid(self._refresh_signaler)
            except Exception as cleanup_error:
                cleanup_errors.append(cleanup_error)
            self._refresh_signaler = None
            if cleanup_errors:
                raise detached_view_manager_initialization_cleanup_failed(
                    [initialization_error, *cleanup_errors]
                ) from initialization_error
            raise

    def shutdown(self) -> None:
        def cleanup_step(description: str, action: Callable[[], None]) -> None:
            try:
                action()
            except Exception:
                self.logger.exception(
                    "Failed to %s during detached-view manager shutdown", description
                )

        self._lifecycle_generation += 1
        self._opening = False
        self._release_access_tracking(suppress_errors=True)
        event_bus = self.event_bus
        if event_bus is not None:
            subscriptions = (
                (AppEvents.DATABASE_REFRESHED, self._on_database_refreshed),
                (AppEvents.PAGE_METADATA_CHANGED, self._on_page_metadata_changed),
                (AppEvents.FILE_UNLOADED, self._on_file_unloaded),
                (AppEvents.TAKEOFFS_CHANGED, self._on_takeoffs_changed),
                (AppEvents.LAYER_VISIBILITY_CHANGED, self._on_layer_visibility_changed),
                (AppEvents.ANNOTATIONS_CHANGED, self._on_annotations_changed),
                (
                    AppEvents.ANNOTATION_LIFETIMES_DELETED,
                    self._on_annotation_lifetimes_deleted,
                ),
                (
                    AppEvents.REMOTE_BID_CONTENT_CHANGED,
                    self._on_remote_bid_content_changed,
                ),
                (
                    AppEvents.CONDITIONS_CHANGED,
                    self._on_conditions_changed,
                ),
                (AppEvents.REMOTE_AREAS_CHANGED, self._on_remote_areas_changed),
                (AppEvents.BID_AREAS_DELETED, self._on_bid_areas_deleted),
                (AppEvents.REMOTE_HIERARCHY_CHANGED, self._on_remote_hierarchy_changed),
                (
                    AppEvents.REMOTE_PLAN_PROJECTION_REQUESTED,
                    self._on_remote_plan_projection_requested,
                ),
            )
            for event_name, callback in subscriptions:
                cleanup_step(
                    f"unsubscribe {event_name}",
                    lambda event_name=event_name, callback=callback: (
                        event_bus.unsubscribe(event_name, callback)
                    ),
                )
        self._remote_update_generation += 1
        if self._remote_plan_pipeline is not None:
            cleanup_step(
                "clean up the remote plan pipeline", self._remote_plan_pipeline.cleanup
            )
            self._remote_plan_pipeline = None
        if self._refresh_signaler is not None:
            cleanup_step(
                "clean up the refresh signaler", self._refresh_signaler.cleanup
            )
            cleanup_step(
                "delete the refresh signaler", self._refresh_signaler.deleteLater
            )
            self._refresh_signaler = None
        if self._window is not None:
            window = self._window
            cleanup_step("close the detached window", window.close)
            if self._window is window:
                self._window = None
                self._window_undo_service = None
                self._opening = False
                cleanup_step(
                    "publish detached visibility", self._notify_visibility_changed
                )
        self._visibility_changed_callback = None
        self._ui_access_manager = None
        self.event_bus = None
        self.icon_provider = None
        self.repository = None
        self.project_data = None
        self.config_model = None
        self._coord_factory = None
        self.parent_window = None
        self._color_service = None
        self._infrastructure_provider = None
        self._window_factory = None
        self._write_service = None
        self._annotation_write_service = None
        self._saved_window_state_provider = None

    def _on_window_destroyed(self, window_identity: int) -> None:
        if self._window is None or id(self._window) != window_identity:
            return
        self._release_access_tracking(suppress_errors=True)
        self._window = None
        self._window_undo_service = None
        self._opening = False
        self._notify_visibility_changed()

    def _on_takeoffs_changed(
        self,
        page_uid: str = "",
        page_uids: list | None = None,
        takeoff_uids: list | None = None,
        condition_uids: list | None = None,
    ) -> None:
        del takeoff_uids, condition_uids
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if (
            view is None
            or view.bid_ref is None
            or view.bid_ref != self.project_data.get_current_bid_ref()
        ):
            return
        affected_page_uids = list(
            dict.fromkeys(str(uid) for uid in (page_uids or ()) if uid)
        )
        if not affected_page_uids and page_uid:
            affected_page_uids = [str(page_uid)]
        if not affected_page_uids:
            return
        for affected_page_uid in affected_page_uids:
            self._window.set_page_has_takeoffs(
                affected_page_uid,
                self.project_data.has_takeoffs_for_pages([affected_page_uid]),
            )
        if view.target_page_uid not in affected_page_uids:
            return
        self._apply_window_page(view, self._get_page_data(view))

    def _on_file_unloaded(
        self, file_path: str = "", active_context_removed: bool = True
    ) -> None:
        del active_context_removed
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if view is None or view.bid_ref is None:
            return
        if file_path and normalize_path(view.bid_ref.file_path) != normalize_path(
            file_path
        ):
            return
        self._window.prepare_for_authoritative_refresh()
        if self._window_undo_service is not None:
            self._window_undo_service.clear()
        self._refresh_window()

    def _on_database_refreshed(
        self,
        file_path: str = "",
        external_change: bool = False,
        image_sources_unchanged: bool = False,
        mesh_scene_unchanged: bool = False,
        page_scale_uids: tuple[str, ...] = (),
    ) -> None:
        del mesh_scene_unchanged, page_scale_uids
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if not view:
            return
        bid_ref = view.bid_ref
        if (
            bid_ref
            and file_path
            and normalize_path(bid_ref.file_path) != normalize_path(file_path)
        ):
            return
        if not image_sources_unchanged:
            self._invalidate_view_image_sources(view)
        if external_change:
            self._window.prepare_for_authoritative_refresh()
            if self._window_undo_service is not None:
                self._window_undo_service.clear()
        self._refresh_signaler.request()

    def _on_page_metadata_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        page_uids: tuple[str, ...] = (),
        changed_fields: tuple[str, ...] = (),
    ) -> None:
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if (
            view is None
            or view.bid_ref is None
            or normalize_path(view.bid_ref.file_path) != normalize_path(database_id)
            or view.bid_ref.bid_uid != bid_uid
            or view.bid_ref != self.project_data.get_current_bid_ref()
        ):
            return
        if "name" in changed_fields:
            self._window.refresh_page_labels(
                [
                    page
                    for uid in page_uids
                    if (page := self.project_data.get_page(uid)) is not None
                ]
            )
        if set(changed_fields) == {"name"}:
            return
        if str(view.target_page_uid) not in {str(uid) for uid in page_uids}:
            return
        self._window.update_page_scale(self._get_page_data(view))

    def _on_layer_visibility_changed(
        self,
        file_path: str = "",
        bid_uid: str = "",
        layer_uid: str = "",
        show: bool = True,
        image_layer: bool = False,
        all_layers: bool = False,
    ) -> None:
        del layer_uid, show, image_layer, all_layers
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if not view:
            return
        bid_ref = view.bid_ref
        if bid_ref and (
            normalize_path(bid_ref.file_path) != normalize_path(file_path)
            or bid_ref.bid_uid != bid_uid
        ):
            return
        self._refresh_signaler.request()

    def _on_annotation_lifetimes_deleted(self, **event_data) -> None:
        if self._window_undo_service is not None:
            self._window_undo_service.invalidate_deleted_annotation_lifetimes(
                **event_data
            )

    def _on_annotations_changed(
        self,
        page_uid: str = "",
        page_uids: list | None = None,
        annotation_uids: list | None = None,
        annotation_types: list | None = None,
    ) -> None:
        del annotation_uids, annotation_types
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if not view:
            return
        affected_page_uids = set(page_uids or ([page_uid] if page_uid else []))
        if affected_page_uids and view.target_page_uid not in affected_page_uids:
            return
        self._reconcile_target_named_view(view)
        self._refresh_signaler.request()

    def _on_remote_bid_content_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        families: list[str] | None = None,
        affected_page_uids_by_family: dict[str, tuple[str, ...]] | None = None,
        defer_plan_projection: bool = False,
        local_completion: bool = False,
        image_sources_unchanged: bool = False,
        resource_uids_by_family: dict[str, tuple[str, ...]] | None = None,
        **_event_data,
    ) -> None:
        view = self.repository.get_active_view()
        if (
            view is None
            or view.bid_ref is None
            or view.bid_ref.file_path != database_id
            or view.bid_ref.bid_uid != bid_uid
        ):
            return
        changed_families = set(families or ())
        projected_families = {
            CollaborationResourceFamily.ANNOTATIONS.value,
            CollaborationResourceFamily.LAYERS.value,
            CollaborationResourceFamily.PAGES.value,
            CollaborationResourceFamily.TAKEOFFS.value,
        }.intersection(changed_families)
        affects_target_page = not changed_families or resource_families_affect_page(
            projected_families,
            affected_page_uids_by_family or {},
            view.target_page_uid,
        )
        if not local_completion and affects_target_page:
            self._prepare_window_for_authoritative_change_if_blocked()
        if (
            self._window_undo_service is not None
            and families
            and not local_completion
            and affects_target_page
        ):
            resources, unknown_types = remote_content_history_changes(
                changed_families, resource_uids_by_family
            )
            self._window_undo_service.invalidate_remote_changes(
                view.bid_ref, resources, unknown_types
            )
        annotations_changed = (
            CollaborationResourceFamily.ANNOTATIONS.value in changed_families
        )
        pages_changed = CollaborationResourceFamily.PAGES.value in changed_families
        takeoffs_changed = (
            CollaborationResourceFamily.TAKEOFFS.value in changed_families
        )
        if annotations_changed:
            self._reconcile_target_named_view(view)
        if (
            (annotations_changed and (defer_plan_projection or not affects_target_page))
            or (pages_changed and not affects_target_page)
            or (takeoffs_changed and not affects_target_page)
        ):
            self._update_window_navigation(view)
        if not defer_plan_projection and affects_target_page:
            if not image_sources_unchanged and (
                not changed_families
                or CollaborationResourceFamily.PAGES.value in changed_families
            ):
                self._invalidate_view_image_sources(view)
            self._refresh_signaler.request()

    def _invalidate_view_image_sources(self, view: AnnotationView) -> None:
        if view.bid_ref != self.project_data.get_current_bid_ref():
            return
        page = self.project_data.get_page(view.target_page_uid)
        if page is not None:
            invalidate_source_files((page.image_path, page.overlay_image_path))

    def _on_conditions_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        changed_fields: list[str] | None = None,
        change_operations: list[str] | None = None,
        defer_plan_projection: bool = False,
        invalidates_undo: bool = False,
        condition_uids: list[str] | None = None,
        **_event_data,
    ) -> None:
        view = self.repository.get_active_view()
        if (
            view is None
            or view.bid_ref is None
            or normalize_path(view.bid_ref.file_path) != normalize_path(database_id)
            or view.bid_ref.bid_uid != bid_uid
        ):
            return
        plan_refresh_required = condition_changes_require_plan_refresh(
            changed_fields or (), change_operations or ()
        )
        if invalidates_undo and plan_refresh_required:
            self._prepare_window_for_authoritative_change_if_blocked()
        if self._window_undo_service is not None and invalidates_undo:
            resources, unknown_types = condition_history_changes(
                condition_uids or (), change_operations or ()
            )
            self._window_undo_service.invalidate_remote_changes(
                view.bid_ref, resources, unknown_types
            )

        if not defer_plan_projection and plan_refresh_required:
            self._refresh_signaler.request()

    def _on_bid_areas_deleted(self, database_id: str, bid_uid: str, area_uids) -> None:
        view = self.repository.get_active_view()
        if (
            area_uids
            and view is not None
            and view.bid_ref is not None
            and normalize_path(view.bid_ref.file_path) == normalize_path(database_id)
            and view.bid_ref.bid_uid == bid_uid
            and self._window_undo_service is not None
        ):
            self._window_undo_service.clear()

    def _on_remote_areas_changed(
        self,
        database_id: str = "",
        bid_uid: str = "",
        defer_plan_projection: bool = False,
        local_completion: bool = False,
        **_event_data,
    ) -> None:
        view = self.repository.get_active_view()
        if (
            not local_completion
            and view is not None
            and view.bid_ref is not None
            and normalize_path(view.bid_ref.file_path) == normalize_path(database_id)
            and view.bid_ref.bid_uid == bid_uid
        ):
            self._prepare_window_for_authoritative_change_if_blocked()
        self._on_conditions_changed(
            database_id,
            bid_uid,
            defer_plan_projection=defer_plan_projection,
            invalidates_undo=not local_completion,
        )

    def _prepare_window_for_authoritative_change_if_blocked(self) -> bool:
        window = self._projection_window()
        if (
            window is None
            or not window.plan_view.has_active_remote_projection_blocker()
        ):
            return False
        window.prepare_for_authoritative_refresh()
        return True

    def _projection_window(self):
        window = self._window
        if window is None or window.plan_view is None:
            return None
        return window

    def _on_remote_hierarchy_changed(
        self,
        database_id: str = "",
        defer_plan_projection: bool = False,
        **_event_data,
    ) -> None:
        view = self.repository.get_active_view()
        if (
            view is None
            or view.bid_ref is None
            or view.bid_ref.file_path != database_id
        ):
            return
        if (
            self._window_undo_service is not None
            and self._get_bid_for_view(view) is None
        ):
            self._window_undo_service.clear()
        if not defer_plan_projection:
            self._refresh_signaler.request()

    def _on_remote_plan_projection_requested(
        self,
        *,
        database_id: str,
        bid_uid: str,
        runtime_generation: int,
        families: tuple[str, ...],
        condition_changed_fields: tuple[str, ...] | None,
        condition_change_operations: tuple[str, ...],
        areas_changed: bool,
        barrier: RemoteProjectionBarrier,
        affected_page_uids_by_family: dict[str, tuple[str, ...]] | None = None,
        **_event_data,
    ) -> None:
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
        if not (
            areas_changed
            or condition_plan_refresh
            or bool(plan_families.intersection(families))
        ):
            return
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        changed_plan_families = plan_families.intersection(families)
        family_plan_refresh = resource_families_affect_page(
            changed_plan_families,
            affected_page_uids_by_family or {},
            view.target_page_uid if view is not None else "",
        )
        if not (areas_changed or condition_plan_refresh or family_plan_refresh):
            return
        if (
            view is None
            or view.bid_ref is None
            or view.bid_ref.file_path != database_id
            or view.bid_ref.bid_uid != bid_uid
            or barrier.database_id != database_id
            or barrier.runtime_generation != runtime_generation
        ):
            return
        if self.project_data.get_page(view.target_page_uid) is None:
            if not self._retarget_missing_active_page(view):
                return
            if not view.target_page_uid:
                self._update_window_navigation(view)
                self._apply_window_page(view, self._get_page_data(view))
                return
        self._remote_update_generation += 1
        identity = _DetachedPlanIdentity(
            database_id=database_id,
            bid_uid=bid_uid,
            page_uid=view.target_page_uid,
            view_uid=view.uid,
            surface_id=self._remote_surface_id,
            update_generation=self._remote_update_generation,
            barrier=barrier,
            local_refresh_generation=self._local_refresh_generation,
        )
        snapshot = self._capture_page_data(view, identity)
        if snapshot is None:
            return
        token = barrier.register(self._remote_surface_id)
        self._remote_plan_pipeline.submit(
            snapshot,
            lambda success: self._complete_remote_projection(token, success),
        )

    @staticmethod
    def _complete_remote_projection(
        token: RemoteProjectionToken, success: bool
    ) -> None:
        token.complete(success)

    def _get_bid_for_view(self, view: AnnotationView):
        bid_ref = view.bid_ref if view else None
        if not bid_ref:
            return None
        return self.project_data.get_bid(bid_ref)

    def _reconcile_target_named_view(self, view: AnnotationView) -> bool:
        target_uid = view.target_named_view_uid
        if not target_uid:
            return False
        for annotation in self.project_data.get_page_annotations(view.target_page_uid):
            named_view = build_named_view_from_annotation(annotation)
            if named_view is not None and named_view.uid == target_uid:
                return False
        view.update_view_target(
            page_uid=view.target_page_uid,
            named_view_uid=None,
        )
        self.repository.update_view(view)
        return True

    def _update_window_navigation(self, view: AnnotationView) -> None:
        if self._window is None:
            return
        bid = self._get_bid_for_view(view)
        named_views = self._collect_named_views(bid) if bid else []
        self._window.update_navigation(
            bid,
            named_views=named_views,
            pages_with_takeoffs=self._collect_pages_with_takeoffs(view.bid_ref),
        )

    def set_visibility_changed_callback(self, callback) -> None:
        self._visibility_changed_callback = callback

    def _notify_visibility_changed(self) -> None:
        if self._visibility_changed_callback:
            self._visibility_changed_callback(self.is_view_open())

    def _get_access_state(
        self,
        view: AnnotationView,
        page_data: PageViewDto,
    ) -> PlanSurfaceAccessState:
        annotation_layer_visible = bool(
            page_data and page_data.is_layer_visible(page_data.annotation_layer_uid)
        )
        context = PlanSurfaceAccessContext(
            surface_id=self._remote_surface_id,
            database_id=str(view.bid_ref.file_path or ""),
            bid_ref=view.bid_ref,
            page_uid=str(view.target_page_uid or ""),
            annotation_layer_visible=annotation_layer_visible,
        )
        return self._ui_access_manager.get_plan_surface_access(context)

    def _resource_edit_allowed(self, resource) -> bool:
        manager = self._ui_access_manager
        return manager is not None and manager.is_allowed(
            Feature.EDIT_PLAN_ITEMS, resource
        )

    def _resource_lock_holder(self, resource):
        manager = self._ui_access_manager
        return manager.lock_holder(resource) if manager is not None else None

    def _refresh_access_state(self) -> None:
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        self._window.set_access_state(
            self._get_access_state(view, self._window.page_data)
        )

    def _register_access_listener(self) -> None:
        if self._access_listener_registered or self._ui_access_manager is None:
            return
        self._ui_access_manager.subscribe_access_state_changed(
            self._refresh_access_state
        )
        self._access_listener_registered = True

    def _unregister_access_listener(self) -> None:
        if not self._access_listener_registered:
            return
        manager = self._ui_access_manager
        self._access_listener_registered = False
        if manager is not None:
            manager.unsubscribe_access_state_changed(self._refresh_access_state)

    def _clear_surface_interaction(self) -> None:
        if self._ui_access_manager is not None:
            self._ui_access_manager.clear_plan_surface_interaction(
                self._remote_surface_id
            )

    def _release_access_tracking(self, *, suppress_errors: bool = False) -> None:
        errors = []
        try:
            self._unregister_access_listener()
        except Exception as exc:
            self.logger.exception("Failed to unregister detached-view access listener")
            errors.append(exc)
        try:
            self._clear_surface_interaction()
        except Exception as exc:
            self.logger.exception("Failed to clear detached-view interaction state")
            errors.append(exc)
        if errors and not suppress_errors:
            raise errors[0]

    def _on_window_area_placement_changed(self, active: bool) -> None:
        if self._ui_access_manager is None or not self.is_view_open():
            return
        self._ui_access_manager.set_area_placement_active(
            bool(active), surface_id=self._remote_surface_id
        )

    def _on_window_inline_text_edit_changed(self, active: bool) -> None:
        if self._ui_access_manager is None or not self.is_view_open():
            return
        self._ui_access_manager.set_text_annotation_edit_active(
            bool(active), surface_id=self._remote_surface_id
        )

    def _refresh_window(self) -> None:
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if not view:
            return
        page_data = self._get_page_data(view)
        if page_data.page is None and self._retarget_missing_active_page(view):
            page_data = self._get_page_data(view)
        self._update_window_navigation(view)
        self._apply_window_page(view, page_data)

    def refresh_active_view(self) -> None:
        self._refresh_window()

    def refresh_page_area_selection(self, page_uid: str) -> None:
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if (
            view is None
            or view.bid_ref != self.project_data.get_current_bid_ref()
            or str(view.target_page_uid) != str(page_uid)
        ):
            return
        self._window.update_page_area_selection(self._get_page_data(view))

    def _apply_window_page(self, view: AnnotationView, page_data: PageViewDto) -> None:
        self._window.set_access_state(self._get_access_state(view, page_data))
        self._window.update_page(page_data)

    def _retarget_missing_active_page(self, view: AnnotationView) -> bool:
        bid_ref = view.bid_ref
        if bid_ref and self.project_data.get_current_bid_ref() != bid_ref:
            return False
        bid = self._get_bid_for_view(view)
        if bid is None:
            return False
        page_uids = [uid for uid, _name in _collect_pages_from_bid(bid)]
        target_page_uid = str(view.target_page_uid or "")
        if target_page_uid in page_uids:
            return False
        replacement_uid = page_uids[0] if page_uids else ""
        if target_page_uid == replacement_uid and view.target_named_view_uid is None:
            return False
        view.update_view_target(page_uid=replacement_uid, named_view_uid=None)
        self.repository.update_view(view)
        return True

    def get_active_view(self) -> AnnotationView | None:
        return self.repository.get_active_view()

    def open_view(
        self,
        bid_ref,
        target_page_uid: str,
        target_named_view_uid: str | None = None,
        initial_geometry: QByteArray | None = None,
        initial_is_maximized: bool = False,
        initial_is_fullscreen: bool = False,
        *,
        navigation_source: DetachedViewNavigationSource,
    ) -> str:
        navigation_source = DetachedViewNavigationSource(navigation_source)
        if self._opening:
            existing_view = self.repository.get_active_view()
            if (
                existing_view is not None
                and existing_view.bid_ref == bid_ref
                and existing_view.target_page_uid == target_page_uid
                and existing_view.target_named_view_uid == target_named_view_uid
            ):
                return existing_view.uid
        if self.is_view_open():
            existing_view = self.repository.get_active_view()
            if existing_view:
                existing_view.bid_uid = bid_ref.bid_uid
                existing_view.file_path = bid_ref.file_path
                existing_view.update_view_target(
                    page_uid=target_page_uid, named_view_uid=target_named_view_uid
                )
                self.repository.update_view(existing_view)
                self._update_window_navigation(existing_view)
                page_data = self._get_page_data(existing_view)
                self._window.set_access_state(
                    self._get_access_state(existing_view, page_data)
                )
                self._window.load_view(
                    existing_view,
                    page_data,
                    navigation_source=navigation_source,
                )
                self.bring_to_front()
                self._notify_visibility_changed()
                return existing_view.uid
        lifecycle_generation = self._lifecycle_generation + 1
        self._lifecycle_generation = lifecycle_generation
        self._opening = True
        try:
            view = self.repository.create_view(
                bid_ref=bid_ref,
                target_page_uid=target_page_uid,
                target_named_view_uid=target_named_view_uid,
            )
            initial_geometry, initial_is_maximized, initial_is_fullscreen = (
                self._resolve_initial_window_state(
                    initial_geometry,
                    initial_is_maximized,
                    initial_is_fullscreen,
                )
            )
            committed = self._create_window(
                view,
                lifecycle_generation,
                initial_geometry,
                initial_is_maximized,
                initial_is_fullscreen,
                navigation_source=navigation_source,
            )
        except Exception:
            if self._lifecycle_generation == lifecycle_generation:
                self._opening = False
            raise
        if not committed or self._lifecycle_generation != lifecycle_generation:
            return ""
        self._opening = False
        self._notify_visibility_changed()
        return view.uid

    def _resolve_initial_window_state(
        self,
        initial_geometry: QByteArray | None,
        initial_is_maximized: bool,
        initial_is_fullscreen: bool,
    ) -> tuple[QByteArray | None, bool, bool]:
        if (
            initial_geometry is not None
            or initial_is_maximized
            or initial_is_fullscreen
            or self._saved_window_state_provider is None
        ):
            return initial_geometry, initial_is_maximized, initial_is_fullscreen
        state = self._saved_window_state_provider()
        return (
            self._decode_window_geometry(state.geometry_b64),
            state.is_maximized,
            state.is_fullscreen,
        )

    @staticmethod
    def _decode_window_geometry(value: str | None) -> QByteArray | None:
        if value is None:
            return None
        if not isinstance(value, str):
            return QByteArray()
        if not value.isascii():
            return QByteArray()
        return QByteArray.fromBase64(value.encode("ascii"))

    def close_view(self) -> None:
        self._lifecycle_generation += 1
        self._opening = False
        self._remote_update_generation += 1
        self._release_access_tracking(suppress_errors=True)
        if self._window is not None:
            window = self._window
            window.close()
            if self._window is window:
                self._window = None
                self._window_undo_service = None
                self._notify_visibility_changed()

    def navigate_to_view(self, page_uid: str, named_view_uid: str) -> None:
        if not self.is_view_open():
            return
        view = self.repository.get_active_view()
        if not view:
            return
        self._window.prepare_for_authoritative_refresh()
        current_bid_ref = self.project_data.get_current_bid_ref()
        if current_bid_ref:
            view.bid_uid = current_bid_ref.bid_uid
            view.file_path = current_bid_ref.file_path
        view.update_view_target(page_uid=page_uid, named_view_uid=named_view_uid)
        self.repository.update_view(view)
        page_data = self._get_page_data(view)
        self._window.set_access_state(self._get_access_state(view, page_data))
        self._window.load_view(
            view, page_data, navigation_source=DetachedViewNavigationSource.HOTLINK
        )

    def bring_to_front(self) -> None:
        if not self._window:
            return
        if self._window.windowState() & Qt.WindowState.WindowMinimized:
            if self._window.isMaximized():
                self._window.showMaximized()
            else:
                self._window.showNormal()
        self._window.raise_()
        self._window.activateWindow()

    def is_view_open(self) -> bool:
        return self._window is not None

    def has_active_view_lifecycle(self) -> bool:
        return self._opening or self._window is not None

    def get_window(self):
        return self._window

    def _on_window_page_selected(self, page_uid: str) -> None:
        view = self.repository.get_active_view()
        if not view or not self._window:
            return
        self._window.prepare_for_authoritative_refresh()
        view.update_view_target(page_uid=page_uid, named_view_uid=None)
        self.repository.update_view(view)
        page_data = self._get_page_data(view)
        self._window.set_access_state(self._get_access_state(view, page_data))
        self._window.load_view(
            view, page_data, navigation_source=DetachedViewNavigationSource.PAGE_COMBO
        )

    def _on_window_scale_changed(self, page_uid: str, sf1: float, sf2: float) -> None:
        view = self.repository.get_active_view()
        if (
            not self._write_service
            or not self._ui_access_manager
            or not self._window
            or view is None
            or not self._get_access_state(
                view, self._window.page_data
            ).can_edit_page_settings
            or str(view.target_page_uid or "") != str(page_uid or "")
        ):
            return
        db_path = view.file_path
        if not db_path:
            return
        window = self._window
        resources = (("page", str(page_uid)),)

        def complete(result: QueuedMutationResult) -> None:
            if result.outcome_status in {
                MutationOutcomeStatus.COMMITTED,
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            if result.message in _INTERNAL_REFUSALS:
                result = replace(result, message="")
            window.tell_lost_change(result, resources)
            current_view = self.repository.get_active_view()
            if (
                self._window is not None
                and current_view is not None
                and current_view.file_path == db_path
                and str(current_view.target_page_uid or "") == str(page_uid)
            ):
                self._refresh_window()

        try:
            saved = self._write_service.queue_page_setting_if_sql(
                db_path,
                page_uid,
                "scale",
                [sf1, sf2],
                owning_surface="detached-plan",
                callback=complete,
            )
            if saved is None:
                saved = window.save_or_reload(
                    lambda: self._write_service.save_page_scale(
                        db_path, page_uid, sf1, sf2
                    )
                )
                if saved is None:
                    self._refresh_window()
                elif not saved:
                    window.tell_lost_change(
                        local_refusal_result(
                            self._write_service, view.bid_ref, (window.page_data.page,)
                        ),
                        resources,
                    )
            elif saved is False:
                refusal = self._write_service.locked_bid_refusal(db_path)
                if refusal is not None:
                    window.tell_lost_change(refusal, resources)
            if saved is False:
                self._refresh_window()
        except Exception as exc:
            show_warning(
                self._window,
                DETACHED_PAGE_VIEW_MANAGER_TITLE_SET_SCALE,
                DETACHED_PAGE_VIEW_MANAGER_MESSAGE_THE_PAGE_SCALE_COULD_NOT_BE,
                exc,
                context="Failed to save page scale from detached view",
                logger=self.logger,
            )
            self._refresh_window()

    def _on_window_named_view_selected(
        self, page_uid: str, named_view_uid: str
    ) -> None:
        view = self.repository.get_active_view()
        if not view or not self._window:
            return
        self._window.prepare_for_authoritative_refresh()
        view.update_view_target(page_uid=page_uid, named_view_uid=named_view_uid)
        self.repository.update_view(view)
        page_data = self._get_page_data(view)
        self._window.set_access_state(self._get_access_state(view, page_data))
        self._window.load_view(
            view,
            page_data,
            navigation_source=DetachedViewNavigationSource.NAMED_VIEW_COMBO,
        )

    def _collect_named_views(self, bid) -> list[tuple[str, str, str, str]]:
        result: list[tuple[str, str, str, str]] = []
        page_entries = _collect_pages_from_bid(bid)
        for page_uid, page_name in page_entries:
            for ann in self.project_data.get_page_annotations(page_uid):
                nv = build_named_view_from_annotation(ann)
                if nv:
                    result.append((nv.uid, page_uid, page_name, nv.name or nv.uid))
        return result

    def _collect_pages_with_takeoffs(self, bid_ref) -> set[str]:
        current_bid_ref = self.project_data.get_current_bid_ref()
        if bid_ref and current_bid_ref != bid_ref:
            return set()
        return {
            takeoff.page_uid
            for takeoff in self.project_data.get_all_takeoffs()
            if takeoff and takeoff.page_uid
        }

    def _create_window(
        self,
        view: AnnotationView,
        lifecycle_generation: int,
        initial_geometry: QByteArray | None = None,
        initial_is_maximized: bool = False,
        initial_is_fullscreen: bool = False,
        *,
        navigation_source: DetachedViewNavigationSource,
    ) -> bool:
        page_data = self._get_page_data(view)
        coord_system = self._coord_factory.create()
        color_service = self._color_service
        bid_ref = view.bid_ref
        bid = self._get_bid_for_view(view)
        file_path = (
            bid_ref.file_path
            if bid_ref
            else self.project_data.get_current_bid_file_path()
        )
        named_views = self._collect_named_views(bid) if bid else []
        renderers = self._infrastructure_provider.create_plan_view_renderers(
            coord_system, color_service
        )
        undo_svc = UndoRedoService(event_bus=self.event_bus)
        if bid_ref:
            undo_svc.set_active_bid(bid_ref)
        annotation_write_coordinator = AnnotationWriteCoordinator(
            self._annotation_write_service,
            self.project_data,
            self.event_bus,
        )
        snap_preferences = SnapPreferencesDto.from_config(self.config_model)
        window = self._window_factory(
            icon_provider=self.icon_provider,
            view=view,
            event_bus=self.event_bus,
            page_data=page_data,
            color_service=color_service,
            renderers=renderers,
            bid=bid,
            pages_with_takeoffs=self._collect_pages_with_takeoffs(bid_ref),
            on_page_selected=self._on_window_page_selected,
            named_views=named_views,
            on_named_view_selected=self._on_window_named_view_selected,
            on_scale_changed=self._on_window_scale_changed,
            annotation_write_service=self._annotation_write_service,
            annotation_write_coordinator=annotation_write_coordinator,
            project_write_service=self._write_service,
            file_path=file_path,
            undo_service=undo_svc,
            initial_geometry=initial_geometry,
            initial_is_maximized=initial_is_maximized,
            initial_is_fullscreen=initial_is_fullscreen,
            navigation_source=navigation_source,
            show_page_index=self.config_model.display_page_index_with_sheet_name,
            show_sheet_number=self.config_model.display_sheet_number_with_sheet_name,
            roping_selection_method=self.config_model.roping_selection_method,
            disable_high_resolution_images=(
                self.config_model.disable_high_resolution_images
            ),
            intelligent_paste_enabled=self.config_model.enable_intelligent_paste,
            advanced_mouse_controls_enabled=(
                self.config_model.enable_advanced_mouse_controls
            ),
            default_auto_zoom_level=self.config_model.default_auto_zoom_level,
            use_full_window_crosshairs=self.config_model.use_full_window_crosshairs,
            crosshair_color=self.config_model.crosshair_color,
            crosshair_line_thickness=self.config_model.crosshair_line_thickness,
            mouse_unpressed_snap_angle=self.config_model.mouse_unpressed_snap_angle,
            mouse_pressed_snap_angle=self.config_model.mouse_pressed_snap_angle,
            annotation_style_getter=(
                self.parent_window.get_annotation_style_for_tool
                if self.parent_window is not None
                else None
            ),
            annotation_style_setter=(
                self.parent_window.set_annotation_style_for_tool
                if self.parent_window is not None
                else None
            ),
            linked_hotlink_resolver=self.project_data.find_hotlinks_targeting,
            **snap_preferences.to_options(),
            parent=self.parent_window,
        )
        if lifecycle_generation != self._lifecycle_generation:
            window.close()
            return False
        try:
            window.set_resource_edit_check(self._resource_edit_allowed)
            window.set_lock_holder_lookup(self._resource_lock_holder)
            window.set_access_state(self._get_access_state(view, page_data))
            window.area_placement_state_changed.connect(
                self._on_window_area_placement_changed
            )
            window.inline_text_edit_state_changed.connect(
                self._on_window_inline_text_edit_changed
            )
            window_identity = id(window)
            window.destroyed.connect(
                lambda _object: self._on_window_destroyed(window_identity)
            )
            self._window = window
            self._window_undo_service = undo_svc
            self._register_access_listener()
            window.show_when_page_ready()
        except Exception:
            self._release_access_tracking(suppress_errors=True)
            if self._window is window:
                self._window = None
                self._window_undo_service = None
            try:
                window.close()
            except Exception:
                self.logger.exception(
                    "Failed to close partially initialized detached view"
                )
            raise
        return True

    def _get_page_data(self, view: AnnotationView) -> PageViewDto:
        self._remote_update_generation += 1
        self._local_refresh_generation += 1
        snapshot = self._capture_page_data(view)
        if snapshot is None:
            return PageViewDto(page=None, bid_ref=view.bid_ref)
        return self._prepare_page_data(snapshot)

    def _capture_page_data(
        self,
        view: AnnotationView,
        identity: _DetachedPlanIdentity | None = None,
    ) -> _DetachedPlanSnapshot | None:
        page_uid = view.target_page_uid
        bid_ref = view.bid_ref
        current_bid_ref = self.project_data.get_current_bid_ref()
        if bid_ref and current_bid_ref != bid_ref:
            return None
        page = self.project_data.get_page(page_uid)
        if not page:
            return None
        page_takeoffs = self.project_data.get_page_takeoffs(page_uid)
        page_annotations = self.project_data.get_page_annotations(page_uid)
        conditions = self.project_data.get_bid_conditions()
        ordered_pages = self.project_data.get_all_pages()
        page_area_selections = self.project_data.get_page_area_selections()
        if identity is not None:
            page = deepcopy(page)
            page_takeoffs = deepcopy(page_takeoffs)
            page_annotations = deepcopy(page_annotations)
            conditions = deepcopy(conditions)
            ordered_pages = deepcopy(ordered_pages)
            page_area_selections = deepcopy(page_area_selections)
        return _DetachedPlanSnapshot(
            page=page,
            takeoffs=tuple(page_takeoffs),
            conditions=tuple(conditions.items()),
            annotations=tuple(page_annotations),
            bid_ref=bid_ref,
            ordered_pages=tuple(ordered_pages),
            target_named_view_uid=view.target_named_view_uid,
            page_area_selections=tuple(page_area_selections.items()),
            hidden_layer_uids=frozenset(self.project_data.get_hidden_layer_uids()),
            annotation_layer_uid=self.project_data.get_annotation_layer_uid(),
            display_mode=self.config_model.display_mode_2d,
            grayscale_enabled=self.config_model.grayscale_enabled,
            identity=identity,
        )

    def _prepare_page_data(self, snapshot: _DetachedPlanSnapshot) -> PageViewDto:
        named_view = None
        if snapshot.target_named_view_uid:
            for ann in snapshot.annotations:
                nv = build_named_view_from_annotation(ann)
                if nv and nv.uid == snapshot.target_named_view_uid:
                    named_view = nv
                    break
        conditions = dict(snapshot.conditions)
        _, color_map = self._color_service.get_color_mapping(
            conditions,
            snapshot.takeoffs,
            snapshot.display_mode,
            snapshot.grayscale_enabled,
        )
        return PageViewDto(
            page=snapshot.page,
            takeoffs=list(snapshot.takeoffs),
            conditions=conditions,
            color_map=color_map,
            bid_ref=snapshot.bid_ref,
            annotations=list(snapshot.annotations),
            ordered_pages=list(snapshot.ordered_pages),
            named_view=named_view,
            page_area_selections=dict(snapshot.page_area_selections),
            hidden_layer_uids=set(snapshot.hidden_layer_uids),
            annotation_layer_uid=snapshot.annotation_layer_uid,
        )

    def _is_remote_page_data_current(self, snapshot: _DetachedPlanSnapshot) -> bool:
        identity = snapshot.identity
        if identity is None or self._projection_window() is None:
            return False
        view = self.repository.get_active_view()
        return (
            identity.update_generation == self._remote_update_generation
            and identity.surface_id == self._remote_surface_id
            and identity.barrier.is_current()
            and view is not None
            and view.uid == identity.view_uid
            and view.bid_ref is not None
            and view.bid_ref.file_path == identity.database_id
            and view.bid_ref.bid_uid == identity.bid_uid
            and view.target_page_uid == identity.page_uid
        )

    def _remote_projection_settled(
        self, snapshot: _DetachedPlanSnapshot
    ) -> bool | None:
        identity = snapshot.identity
        if identity is None:
            return None
        if not identity.barrier.is_current():
            identity.barrier.note_failure(ProjectionFailureCause.SESSION_CHANGED)
            return False
        view = self.repository.get_active_view()
        if (
            self._projection_window() is None
            or view is None
            or view.uid != identity.view_uid
            or view.bid_ref is None
            or view.bid_ref.file_path != identity.database_id
            or view.bid_ref.bid_uid != identity.bid_uid
            or view.target_page_uid != identity.page_uid
            or identity.local_refresh_generation != self._local_refresh_generation
        ):
            return True
        return None

    def _remote_projection_blocked(self) -> bool:
        window = self._projection_window()
        return bool(
            window is not None
            and window.plan_view.has_active_remote_projection_blocker()
        )

    def _remote_projection_shown(self, page_data: PageViewDto) -> bool:
        window = self._projection_window()
        if window is None or page_data.page is None:
            return False
        return bool(
            window.plan_view.shows_overlay_state(
                page_data.page,
                list(page_data.takeoffs),
                dict(page_data.conditions),
                page_data.color_map,
                bid_ref=page_data.bid_ref,
                annotations=list(page_data.annotations),
                page_area_selections=page_data.page_area_selections,
                hidden_layer_uids=set(page_data.hidden_layer_uids),
            )
        )

    def _window_overlay_marker(self) -> object:
        window = self._projection_window()
        if window is None:
            return None
        return window.plan_view.overlay_state_marker()

    def _window_is_quiet(self) -> bool:
        window = self._projection_window()
        return window is None or not window.plan_view.has_pending_mutations()

    def _apply_latest_remote_page_data(self, snapshot: _DetachedPlanSnapshot) -> bool:
        view = self.repository.get_active_view()
        latest = (
            self._capture_page_data(view, snapshot.identity)
            if view is not None
            else None
        )
        if latest is None:
            snapshot.identity.barrier.note_failure(ProjectionFailureCause.PAGE_MISSING)
            return False
        return self._apply_remote_page_data(self._prepare_page_data(latest))

    @staticmethod
    def _note_remote_projection_failure(
        snapshot: _DetachedPlanSnapshot, cause: str
    ) -> None:
        if snapshot.identity is not None:
            snapshot.identity.barrier.note_failure(cause)

    @staticmethod
    def _can_coalesce_remote_page_data(
        previous: _DetachedPlanSnapshot, current: _DetachedPlanSnapshot
    ) -> bool:
        previous_identity = previous.identity
        current_identity = current.identity
        if previous_identity is None or current_identity is None:
            return False
        return (
            previous_identity.database_id,
            previous_identity.bid_uid,
            previous_identity.page_uid,
            previous_identity.view_uid,
            previous_identity.surface_id,
            previous_identity.barrier.database_id,
            previous_identity.barrier.runtime_generation,
        ) == (
            current_identity.database_id,
            current_identity.bid_uid,
            current_identity.page_uid,
            current_identity.view_uid,
            current_identity.surface_id,
            current_identity.barrier.database_id,
            current_identity.barrier.runtime_generation,
        )

    def _apply_remote_page_data(self, page_data: PageViewDto) -> bool:
        if self._projection_window() is None:
            return False
        view = self.repository.get_active_view()
        if view is None:
            return False
        self._update_window_navigation(view)
        self._window.set_access_state(self._get_access_state(view, page_data))
        self._window.update_page(page_data)
        return True
