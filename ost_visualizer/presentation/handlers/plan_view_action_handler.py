import logging
import uuid
import weakref
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial, wraps
from typing import TYPE_CHECKING, TypedDict, TypeVar, Unpack

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.dtos.active_bid_locked_error import (
    ActiveBidLockedError,
    locked_bid_refusal_result,
)
from ...application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseLoss,
    MutationExecutionResult,
    MutationOutcomeStatus,
    PlanItemsPastePayload,
    QueuedMutationResult,
    ResourceRef,
    is_queued_takeoff_preview_uid,
    lock_holder_message,
    queued_takeoff_preview_uid,
)
from ...application.dtos.collaboration_resource_catalog import (
    annotation_resource_id,
    parse_annotation_resource_id,
)
from ...application.dtos.insert_annotation_spec_dto import InsertAnnotationSpec
from ...application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ...application.dtos.paste_ref_remap_dto import PasteRefRemap
from ...application.dtos.plan_items_paste import prepare_plan_items_paste_payload
from ...application.dtos.queue_submission_failure import (
    queue_submission_failure_result,
)
from ...application.events.app_events import AppEvents
from ...domain.entities.annotation import (
    ANNOTATION_TYPE_HOTLINK,
    ANNOTATION_TYPE_NAMED_VIEW,
    ANNOTATION_TYPE_TEXT,
    BidAnnotation,
    hex_color_to_int,
    int_color_to_hex,
)
from ...domain.entities.area import normalize_area_uid
from ...domain.entities.identity_refs import BidRef
from ...domain.entities.named_view import build_named_view_from_annotation
from ...domain.entities.takeoff import Takeoff
from ...domain.services.overlay_alignment import (
    initial_page_overlay_placement,
    overlay_is_at_initial_placement,
)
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
    PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT,
)
from ..dialogs.select_named_view_dialog import SelectNamedViewDialog
from ..errors import (
    committed_paste_is_missing_authoritative_uid,
    committed_takeoff_placement_completed_before_authoritative,
    property_history_takeoff_is_no_longer,
)
from ..managers.ui_access_manager import Feature
from ..services.annotation_history import (
    AnnotationHistoryDependencyError,
    capture_annotation_targets,
    capture_hotlink_view_dependencies,
    resolve_annotation_updates,
    resolve_hotlink_view_targets,
    retained_hotlink_view_targets,
)
from ..services.annotation_write_coordinator import AnnotationWriteCoordinator
from ..services.selection_clipboard_service import SelectionClipboardService
from ..services.undo_redo_service import (
    AnnotationHistoryTarget,
    HistoryStepRefusedError,
    HistoryTargetUnavailableError,
    LocalHistoryAction,
    TakeoffHistoryTarget,
)
from ..texts import (
    ACTION_ALIGN_OVERLAY_IMAGE_LABEL,
    ACTION_RESET_OVERLAY_IMAGE_LABEL,
    PLAN_VIEW_ACTION_HANDLER_LOG_SQL_TAKEOFF_PLACEMENT_RETURNED_IDENTITIES_FOR,
    PLAN_VIEW_ACTION_HANDLER_MESSAGE_ONE_TAKEOFF_WAS_NOT_PLACED,
    PLAN_VIEW_ACTION_HANDLER_MESSAGE_TAKEOFFS_WERE_NOT_PLACED,
    PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_ANNOTATIONS_COULD_NOT_BE_SAVED,
    PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_HOTLINK_WAS_NOT_PLACED,
    PLAN_VIEW_ACTION_HANDLER_TITLE_DATABASE_WRITE,
    PLAN_VIEW_ACTION_HANDLER_TITLE_DELETE_NAMED_VIEW,
    PLAN_VIEW_ACTION_HANDLER_TITLE_PASTE,
)
from ..utils.annotation_defaults import build_placed_annotation_spec
from ..utils.annotation_delete import (
    NAMED_VIEW_HOTLINK_DELETE_MESSAGE,
    plan_named_view_hotlink_delete,
    skipped_named_view_selection_keys,
)
from ..utils.annotation_paste import (
    annotation_paste_anchor,
    offset_paste_anchor,
    translate_annotation_position,
)
from ..utils.annotation_text_refusal import refuse_unstorable_annotation_text
from ..utils.font_catalog import resolve_font_definition
from ..utils.keyword_options import reject_unknown_options
from ..utils.lock_refusal import (
    EDIT_LEASE_REFUSED,
    is_bid_locked_refusal,
    local_refusal_result,
    log_lock_refusal,
    lost_edit_message,
    publish_lost_edit,
    refused_local_save_result,
)
from ..utils.messagebox import (
    confirm,
    queued_change_failure_message,
    show_warning,
)
from ..utils.named_view_validation import (
    named_view_name_exists,
    renames_named_view_to_blank,
    show_blank_named_view_name,
    show_duplicate_named_view_name,
)
from ..utils.plan_edit_preparation import PlanEditPreparation, run_every_step
from ..utils.plan_edit_saves import (
    PlanChangeRestore,
    PlanEditSave,
    PlanEditSaves,
    PlanItems,
    no_plan_items,
    plan_items,
    replay_completion,
    takeoff_label_kind,
    usable_page_scale,
)
from ..utils.qt_lifecycle import delete_later_if_valid
from ..utils.uncertain_save import recover_uncertain_save, save_or_reload

_BOLD_FONT_WEIGHT = 700
_LINE_POSITION_LENGTH = 4
_CURVED_POSITION_LENGTH = 6
_POINT_COORDINATE_COUNT = 2


if TYPE_CHECKING:
    from ..components.plan_view.view import TakeoffPlanView
T = TypeVar("T")
logger = logging.getLogger(__name__)
_LABEL_STYLE_COLUMNS = {
    f"{label}_font_{style}": f"{prefix}Font{style.title()}"
    for label, prefix in (("dimension", ""), ("name", "Name"))
    for style in ("name", "color", "size", "bold", "italic", "underline")
}
_SAME_BID_FAST_TAKEOFF_EXTRA_COLUMNS = frozenset(
    {
        "BidZoneUID",
        "BidTypAreaUID",
        "No",
        "Quantity",
        "Count",
        "GridOffsetX",
        "GridOffsetY",
        "GridRotation",
        "FontName",
        "FontColor",
        "FontSize",
        "FontBold",
        "FontItalic",
        "FontUnderline",
        "TypGroupTakeoffUID",
        "TypPageTakeoffUID",
        "TakeoffModified",
        "TypGroupUID",
        "TypGroupMarkerUID",
        "FlipX",
        "FlipY",
        "GUID",
        "NameFontName",
        "NameFontColor",
        "NameFontSize",
        "NameFontBold",
        "NameFontItalic",
        "NameFontUnderline",
    }
)

_BID_SCOPED_TAKEOFF_EXTRA_COLUMNS = frozenset(
    {
        "BidZoneUID",
        "BidTypAreaUID",
        "TypGroupTakeoffUID",
        "TypPageTakeoffUID",
        "TypGroupUID",
        "TypGroupMarkerUID",
    }
)


def _property_history_takeoff_no_longer_owns() -> HistoryTargetUnavailableError:
    return HistoryTargetUnavailableError(
        "The property history Takeoff no longer owns its Page."
    )


@dataclass(frozen=True)
class _PendingTakeoffPlacement:
    database_id: str
    bid_uid: str
    pending_uids: tuple[str, ...]
    specs: tuple[InsertTakeoffSpec, ...]
    page_identities: tuple[tuple[str, object], ...]
    page_scales: dict[str, PageScale]
    selection_revision: int
    tool_revision: int
    runtime_generation: int | None
    history_token: object = None
    deleted_pending_uids: frozenset[str] = frozenset()


class SqlPropertyCompletionOptions(TypedDict, total=False):
    old_updates: list
    takeoff_uids: set[str]
    annotation_identities: set[tuple[str, str]]
    page_uids: tuple[str, ...]
    dependency_resources: tuple[ResourceRef, ...]
    restore: PlanChangeRestore | None
    committed_updates: Callable | None
    preserve_selection: bool
    owner_is_current: Callable[[], bool] | None


def _reloads_after_a_failed_commit(
    restore: Callable[..., None] | None = None,
) -> Callable[[Callable], Callable]:
    def decorate(edit: Callable) -> Callable:
        @wraps(edit)
        def run(handler: "PlanViewActionHandler", *changes) -> None:
            handler.save_or_reload(
                handler._data_svc.get_current_bid_file_path(),
                lambda: edit(handler, *changes),
                restore=None
                if restore is None
                else partial(restore, handler, *changes),
            )

        return run

    return decorate


class PlanViewActionHandler:
    def __init__(
        self,
        plan_view: "TakeoffPlanView",
        *,
        ui_state_manager,
        project_data_svc,
        project_write_svc,
        annotation_write_svc,
        settings_bar,
        undo_svc,
        event_bus,
        deferred_persistence_manager,
        ui_access_manager,
    ):
        self._plan_view = plan_view
        self._ui_state = ui_state_manager
        self._data_svc = project_data_svc
        self._write_svc = project_write_svc
        self._settings_bar = settings_bar
        self._undo_svc = undo_svc
        self._event_bus = event_bus
        self._ui_access_manager = ui_access_manager
        self._deferred_persistence = deferred_persistence_manager
        self._clipboard_svc = SelectionClipboardService()
        self._clipboard_scale: PageScale | None = None
        self._annotation_writes = AnnotationWriteCoordinator(
            annotation_write_svc, project_data_svc, event_bus
        )
        self._pending_takeoff_placements: dict[str, _PendingTakeoffPlacement] = {}
        self._pending_plan_takeoff_uids_by_bid: dict[BidRef, set[str]] = {}
        self._pending_plan_annotations_by_bid: dict[BidRef, set[tuple[str, str]]] = {}
        self._plan_edit_saves = PlanEditSaves()
        self._plan_restore_saves = PlanEditSaves()
        self._overlay_restore_saves = PlanEditSaves()
        self._waiting_overlay_saves: dict[BidRef, dict[str, Callable[[], bool]]] = {}
        self._waiting_restores: list[tuple[BidRef, Callable[[bool], None]]] = []
        self._completed_sql_mutation_ids: set[str] = set()
        self._geometry_edit_lease_handle: EditLeaseHandle | None = None
        self._geometry_edit_lease_request_id = ""
        self._geometry_edit_lease_selection: set[str] = set()
        self._geometry_edit_lease_holds = 0
        self._geometry_edit_lease_reclaim: frozenset[str] = frozenset()
        self._geometry_edit_refusal: tuple[frozenset[str], str] | None = None
        self._geometry_edit_refused_resources: tuple[ResourceRef, ...] = ()

    def _is_allowed(self, feature: Feature) -> bool:
        return self._ui_access_manager.is_allowed(feature)

    def _uses_sql_mutation_queue(self, database_id: str) -> bool:
        return bool(self._write_svc.uses_sql_collaboration_mutations(database_id))

    def _sql_completion_was_applied(self, result: QueuedMutationResult) -> bool:
        return bool(
            result.outcome_status == MutationOutcomeStatus.COMMITTED
            and result.operation_id in self._completed_sql_mutation_ids
        )

    def _mark_sql_completion_applied(self, result: QueuedMutationResult) -> None:
        if result.outcome_status == MutationOutcomeStatus.COMMITTED:
            self._completed_sql_mutation_ids.add(result.operation_id)

    def _unwind_failed_submission(
        self,
        complete: Callable[[QueuedMutationResult], None],
        database_id: str,
        error: Exception,
        *,
        history_token=None,
    ) -> None:
        def finish_token() -> None:
            if self._undo_svc.is_forward_mutation_current(history_token):
                self._undo_svc.finish_forward_mutation(history_token)

        steps = [
            lambda: complete(
                replace(
                    queue_submission_failure_result(database_id, error),
                    message=queued_change_failure_message(error),
                )
            ),
            finish_token,
        ]
        run_every_step(logger, steps)

    def _settle_refused_edit(self, history_token, *steps: Callable[[], object]) -> None:
        run_every_step(
            logger,
            (*steps, lambda: self._undo_svc.finish_forward_mutation(history_token)),
        )

    def sql_edit_preparation(
        self,
        database_id: str,
        restore: Callable[[], None] | None = None,
        *,
        told_by_owner: bool = False,
    ) -> PlanEditPreparation:
        return PlanEditPreparation(
            logger,
            lambda: self._notify_lost_edit(
                refused_local_save_result(database_id), (), told_by_owner=told_by_owner
            ),
            restore,
        )

    def _mark_plan_items_pending(
        self,
        preparation: PlanEditPreparation,
        bid_ref: BidRef,
        plan_uids: set[str],
        takeoff_uids: set[str],
        annotation_identities: set[tuple[str, str]] = frozenset(),
    ) -> None:
        selected = set(self._plan_view.get_selected_uids())
        preparation.on_failure(lambda: self._plan_view.set_selected_uids(selected))
        preparation.on_failure(
            lambda: self._set_plan_items_pending(
                bid_ref, plan_uids, takeoff_uids, False, annotation_identities
            )
        )
        self._set_plan_items_pending(
            bid_ref, plan_uids, takeoff_uids, True, annotation_identities
        )

    def _defer_selection_of_pending_items(
        self, preparation: PlanEditPreparation, bid_ref: BidRef, *items: set
    ) -> int:
        self._mark_plan_items_pending(preparation, bid_ref, *items)
        return self._plan_view.begin_deferred_selection()

    def _set_plan_items_pending(
        self,
        bid_ref: BidRef,
        plan_uids: set[str],
        takeoff_uids: set[str],
        pending: bool,
        annotation_identities: set[tuple[str, str]] = frozenset(),
    ) -> None:
        pending_takeoffs = self._pending_plan_takeoff_uids_by_bid.setdefault(
            bid_ref, set()
        )
        pending_annotations = self._pending_plan_annotations_by_bid.setdefault(
            bid_ref, set()
        )
        pending_takeoff_uids = set(plan_uids).intersection(takeoff_uids)
        released = self._plan_edit_saves.track(
            bid_ref,
            (
                *(("takeoff", str(uid)) for uid in takeoff_uids),
                *(("annotation", *identity) for identity in annotation_identities),
            ),
            pending,
        )
        released_takeoffs = {item[1] for item in released if item[0] == "takeoff"}
        if pending:
            pending_takeoffs.update(pending_takeoff_uids)
            pending_annotations.update(annotation_identities)
        else:
            pending_takeoffs.difference_update(
                pending_takeoff_uids.intersection(released_takeoffs)
            )
            pending_annotations.difference_update(
                identity
                for identity in annotation_identities
                if ("annotation", *identity) in released
            )
        if not pending_takeoffs:
            self._pending_plan_takeoff_uids_by_bid.pop(bid_ref, None)
        if not pending_annotations:
            self._pending_plan_annotations_by_bid.pop(bid_ref, None)
        active_bid = self._ui_state.get_selected_bid_ref()
        if (
            active_bid == bid_ref
            and isValid(self._plan_view)
            and not self._plan_view._is_cleaning_up
        ):
            self._plan_view.set_pending_mutation_uids(
                self._current_plan_keys_for_identities(
                    pending_takeoffs, pending_annotations
                )
            )
        self._event_bus.publish(
            AppEvents.PENDING_PLAN_MUTATIONS_CHANGED,
            database_id=bid_ref.file_path,
            bid_uid=bid_ref.bid_uid,
            takeoff_uids=sorted(takeoff_uids if pending else released_takeoffs),
            pending=pending,
        )

    def _keep_unanswered_edits_shown(self, bid_ref: BidRef) -> None:
        if (
            self._ui_state.get_selected_bid_ref() != bid_ref
            or not isValid(self._plan_view)
            or self._plan_view._is_cleaning_up
        ):
            return
        takeoff_uids = set()
        annotation_identities = set()
        for kind, *identity in self._plan_restore_saves.pending(bid_ref):
            if kind.startswith("takeoff_"):
                takeoff_uids.add(str(identity[0]))
            else:
                annotation_identities.add((str(identity[0]), str(identity[1])))
        self._plan_view.set_newer_local_edit_uids(
            self._current_plan_keys_for_identities(takeoff_uids, annotation_identities)
        )

    def _restore_plan_selection_if_current(
        self,
        bid_ref,
        page_uids: tuple[str, ...],
        plan_uids: set[str],
        page_identities: tuple[tuple[str, object], ...] | None = None,
        *,
        selection_revision: int | None = None,
    ) -> None:
        if (
            selection_revision is not None
            and self._plan_view.selection_revision != selection_revision
        ):
            return
        if not plan_uids or not self._plan_context_is_current(
            bid_ref,
            page_uids,
            page_identities,
        ):
            return
        self._plan_view.set_selected_uids(set(plan_uids))

    def _current_plan_keys_for_identities(
        self,
        takeoff_uids: set[str],
        annotation_identities: set[tuple[str, str]],
    ) -> set[str]:
        return set(takeoff_uids).union(
            self._plan_view.find_annotation_keys_by_uid_type(annotation_identities)
        )

    def _plan_identities_for_keys(
        self, plan_uids: set[str]
    ) -> tuple[set[str], set[tuple[str, str]]]:
        takeoff_uids: set[str] = set()
        annotation_identities: set[tuple[str, str]] = set()
        for uid in plan_uids:
            if self._current_plan_takeoff(uid) is not None:
                takeoff_uids.add(uid)
                continue
            annotation = self._plan_view.get_annotation(uid)
            if annotation is not None:
                annotation_identities.add(
                    (str(annotation.uid), str(annotation.annotation_type))
                )
        return takeoff_uids, annotation_identities

    def _capture_page_identities(
        self,
        page_uids: tuple[str, ...],
    ) -> tuple[tuple[str, object], ...]:
        identities = []
        for page_uid in dict.fromkeys(str(uid) for uid in page_uids):
            page = self._data_svc.get_page(page_uid)
            if page is not None:
                identities.append((page_uid, page))
        return tuple(identities)

    def _page_identities_are_current(
        self,
        page_uids: tuple[str, ...],
        page_identities: tuple[tuple[str, object], ...],
    ) -> bool:
        expected_uids = tuple(dict.fromkeys(str(uid) for uid in page_uids))
        return bool(
            len(page_identities) == len(expected_uids)
            and all(
                self._data_svc.get_page(page_uid) is page
                for page_uid, page in page_identities
            )
        )

    def _plan_context_is_current(
        self,
        bid_ref,
        page_uids: tuple[str, ...],
        page_identities: tuple[tuple[str, object], ...] | None = None,
    ) -> bool:
        if not isValid(self._plan_view) or self._plan_view._is_cleaning_up:
            return False
        if self._ui_state.get_selected_bid_ref() != bid_ref:
            return False
        if page_identities is not None and not self._page_identities_are_current(
            page_uids,
            page_identities,
        ):
            return False
        current_page_uid = str(
            self._plan_view.current_page_uid or self._ui_state.active_page_uid or ""
        )
        return not page_uids or current_page_uid in page_uids

    def _history_selection_owner(
        self, bid_ref, page_uids: tuple[str, ...]
    ) -> Callable[[], bool]:
        page_uids = tuple(dict.fromkeys(str(uid) for uid in page_uids))
        page_identities = self._capture_page_identities(page_uids)
        return lambda: self._plan_context_is_current(
            bid_ref,
            page_uids,
            page_identities,
        )

    def connect_signals(self) -> None:
        pv = self._plan_view
        pv.set_overlay_rect_save_handler(self.save_current_page_overlay_rect)
        pv.set_overlay_placement_save_handler(self.save_current_page_overlay_placement)
        pv.assign_to_area_requested.connect(self.on_assign_to_area)
        pv.reassign_condition_requested.connect(self.on_reassign_condition)
        pv.set_negative_requested.connect(self.on_set_negative)
        pv.set_curved_requested.connect(self.on_set_curved)
        pv.positions_flushed.connect(self.on_positions_flushed)
        pv.annotation_text_properties_flushed.connect(
            self.on_annotation_text_properties_flushed
        )
        pv.annotation_styles_flushed.connect(self.on_annotation_styles_flushed)
        pv.condition_text_properties_flushed.connect(
            self.on_condition_text_properties_flushed
        )
        pv.rotations_flushed.connect(self.on_rotations_flushed)
        pv.group_rotation_flushed.connect(self.on_group_rotation_flushed)
        pv.takeoff_created.connect(self.on_takeoff_created)
        pv.annotation_created.connect(self.on_annotation_created)
        pv.text_annotation_created.connect(self.on_text_annotation_created)
        pv.named_view_created.connect(self.on_named_view_created)
        pv.hotlink_placement_requested.connect(self.on_hotlink_placement_requested)
        pv.set_named_view_name_validator(self._validate_named_view_name)
        pv.set_plan_item_lock_message_provider(self.plan_item_lock_message)
        pv.hole_created.connect(self.on_hole_created)
        pv.elements_deleted.connect(self.on_elements_deleted)
        self._undo_svc.set_before_transition(self.settle_overlay_saves)
        pv.undo_requested.connect(self._undo_svc.undo)
        pv.redo_requested.connect(self._undo_svc.redo)
        pv.copy_requested.connect(self.on_copy_requested)
        pv.paste_requested.connect(self.on_paste_requested)
        pv.paste_backouts_placed.connect(self.on_paste_backouts_placed)
        pv.geometry_edit_lease_requested.connect(self.on_geometry_edit_lease_requested)
        pv.plan_item_selection_changed.connect(self.on_plan_item_selection_changed)
        pv.overlay_placement_changed.connect(self.on_overlay_placement_changed)

    def _forget_geometry_edit_lease(self) -> EditLeaseHandle | None:
        handle = self._geometry_edit_lease_handle
        self._geometry_edit_lease_handle = None
        self._geometry_edit_lease_selection.clear()
        self._geometry_edit_lease_request_id = ""
        self._geometry_edit_lease_holds = 0
        return handle

    def _release_geometry_edit_lease(self) -> None:
        handle = self._forget_geometry_edit_lease()
        self._project_released_geometry_edit_lease()
        if handle is not None:
            self._write_svc.end_plan_edit_lease(handle)

    def _project_released_geometry_edit_lease(self) -> None:
        bid_ref = self._ui_state.get_selected_bid_ref()
        if bid_ref is not None and self._uses_sql_mutation_queue(bid_ref.file_path):
            self._plan_view.set_geometry_edit_lease_pending(set())
            return
        self._plan_view.disable_geometry_edit_leasing()

    def _edit_lease_uids(self) -> set[str]:
        return {str(uid) for uid in self._plan_view.edit_lease_uids() if uid}

    def _settle_geometry_edit_lease(self, handle: EditLeaseHandle | None) -> None:
        if handle is None or handle is not self._geometry_edit_lease_handle:
            return
        self._geometry_edit_lease_holds = max(0, self._geometry_edit_lease_holds - 1)
        if self._geometry_edit_lease_holds:
            return
        selection = self._edit_lease_uids()
        if selection == self._geometry_edit_lease_selection and self._is_allowed(
            Feature.EDIT_PLAN_ITEMS
        ):
            self._plan_view.set_geometry_edit_lease_granted(selection)
            return
        self.on_geometry_edit_lease_requested(sorted(selection))

    def _settle_property_edit_lease(
        self, held_lease: tuple[EditLeaseHandle | None, bool]
    ) -> None:
        handle, request_cancelled = held_lease
        self._settle_geometry_edit_lease(handle)
        if request_cancelled:
            self.on_geometry_edit_lease_requested(sorted(self._edit_lease_uids()))

    def on_edit_lease_lost(self, loss: EditLeaseLoss) -> None:
        handle = self._geometry_edit_lease_handle
        if (
            handle is None
            or loss.database_id != handle.database_id
            or loss.runtime_generation != handle.runtime_generation
            or loss.draft_id != handle.draft_id
        ):
            return
        leased = frozenset(self._geometry_edit_lease_selection)
        self._geometry_edit_lease_handle = None
        self._geometry_edit_lease_selection.clear()
        self._geometry_edit_lease_request_id = ""
        self._geometry_edit_lease_holds = 0
        self._project_released_geometry_edit_lease()
        selection = self._edit_lease_uids()
        self._geometry_edit_lease_reclaim = (
            leased if leased and selection == leased else frozenset()
        )

    def reclaim_geometry_edit_lease(self) -> None:
        reclaim = self._geometry_edit_lease_reclaim
        self._geometry_edit_lease_reclaim = frozenset()
        if (
            not reclaim
            or self._geometry_edit_lease_handle is not None
            or self._geometry_edit_lease_request_id
        ):
            return
        selection = self._edit_lease_uids()
        if selection == reclaim:
            self.on_geometry_edit_lease_requested(sorted(selection))

    def prepare_for_authoritative_refresh(self) -> None:
        self._release_geometry_edit_lease()
        self._plan_view.prepare_for_authoritative_refresh()

    def reconcile_geometry_edit_access(self, allowed: bool) -> None:
        if not allowed:
            self._release_geometry_edit_lease()
        if self._geometry_edit_refusal is not None and all(
            self._ui_access_manager.is_allowed(Feature.EDIT_PLAN_ITEMS, resource)
            for resource in self._geometry_edit_refused_resources
        ):
            self._clear_geometry_edit_refusal()

    def _show_geometry_edit_refusal(
        self,
        selection: set[str],
        resources: tuple[ResourceRef, ...],
        message: str,
    ) -> None:
        refusal = (frozenset(selection), message)
        if refusal == self._geometry_edit_refusal:
            return
        self._geometry_edit_refusal = refusal
        self._geometry_edit_refused_resources = resources
        self._plan_view.set_geometry_edit_refused(True)
        self._event_bus.publish(AppEvents.PLAN_EDIT_REFUSAL_CHANGED, message=message)

    def _show_geometry_write_refusal(
        self,
        result: QueuedMutationResult,
        resources: tuple[ResourceRef, ...],
    ) -> None:
        selection = set(self._plan_view.get_selected_uids())
        if result.lock_holder is None or not result.message or not selection:
            self._notify_lost_edit(result, resources)
            return
        self._show_geometry_edit_refusal(selection, resources, result.message)

    def _clear_geometry_edit_refusal(self) -> None:
        if self._geometry_edit_refusal is None:
            return
        self._geometry_edit_refusal = None
        self._geometry_edit_refused_resources = ()
        self._plan_view.set_geometry_edit_refused(False)
        self._event_bus.publish(AppEvents.PLAN_EDIT_REFUSAL_CHANGED, message="")

    def _notify_lost_edit(
        self,
        result: QueuedMutationResult,
        resources: Iterable[object],
        *,
        told_by_owner: bool = False,
    ) -> None:
        if not told_by_owner:
            publish_lost_edit(self._event_bus, result, resources)

    def _tell_refused_local_save(self, db_path: str, changes: list) -> None:
        self._notify_lost_edit(
            refused_local_save_result(db_path), [str(change[0]) for change in changes]
        )

    def _tell_refused_local_delete(self, bid_ref: BidRef, uids: Iterable[str]) -> None:
        self._notify_lost_edit(local_refusal_result(self._write_svc, bid_ref), uids)

    def save_or_reload(
        self,
        database_id: str,
        save: Callable[[], T],
        *,
        restore: Callable[[], None] | None = None,
        uncertain: T | None = None,
    ) -> T | None:
        return save_or_reload(
            save,
            lambda: self.recover_uncertain_save(database_id, restore=restore),
            uncertain,
        )

    def recover_uncertain_save(
        self,
        database_id: str,
        *,
        restore: Callable[[], None] | None = None,
        show: Callable[[str], None] | None = None,
    ) -> None:
        recover_uncertain_save(
            database_id,
            data_service=self._data_svc,
            undo_service=self._undo_svc,
            write_service=self._write_svc,
            show=show or self._tell_uncertain_save,
            restore=restore,
        )

    def _tell_uncertain_save(self, message: str) -> None:
        self._event_bus.publish(
            AppEvents.STATUS_NOTICE, message=message, unsaved_change=True
        )

    def _push_local_history(
        self,
        bid_ref: BidRef,
        undo: Callable[[], bool],
        redo: Callable[[], bool],
        *,
        stores_positions: bool = True,
        takeoff_targets: tuple[TakeoffHistoryTarget, ...] = (),
        annotation_targets: tuple[AnnotationHistoryTarget, ...] = (),
        dependencies: tuple[tuple[str, str], ...] = (),
    ) -> None:
        targets = (*takeoff_targets, *annotation_targets)
        page_uids = {target.page_uid for target in targets if stores_positions}

        def refusal() -> QueuedMutationResult:
            pages = map(self._data_svc.get_page, sorted(page_uids))
            return local_refusal_result(self._write_svc, bid_ref, pages)

        def settled(replay: Callable[[], bool]) -> Callable[[], bool]:
            return lambda: self.save_or_reload(
                bid_ref.file_path, replay, uncertain=True
            )

        self._undo_svc.push_local(
            LocalHistoryAction(settled(undo), refusal),
            LocalHistoryAction(settled(redo), refusal),
            takeoff_targets=takeoff_targets,
            annotation_targets=annotation_targets,
            dependencies=dependencies,
        )

    def _report_lock_refusal(
        self, message: str, reason: str, resources: Iterable[object]
    ) -> None:
        log_lock_refusal(message, reason, resources)
        self._event_bus.publish(AppEvents.LOCK_REFUSAL_NOTICE, message=message)

    def on_plan_item_selection_changed(self, selected_uids: list) -> None:
        selection = {str(uid) for uid in selected_uids if uid}
        if selection != self._geometry_edit_lease_reclaim:
            self._geometry_edit_lease_reclaim = frozenset()
        refusal = self._geometry_edit_refusal
        if refusal is not None and selection != refusal[0]:
            self._clear_geometry_edit_refusal()
        if self._geometry_edit_lease_holds:
            return
        if (
            self._geometry_edit_lease_selection
            and selection != self._geometry_edit_lease_selection
        ):
            self._release_geometry_edit_lease()

    def _geometry_resources_for_selection(
        self,
        bid_ref,
        selected_uids: set[str],
    ) -> tuple[tuple[ResourceRef, ...], tuple[ResourceRef, ...]]:
        bid_value = int(bid_ref.bid_uid)
        selected_takeoffs = {
            str(uid): self._command_takeoff(str(uid)) for uid in selected_uids
        }
        selected_takeoffs = {
            uid: takeoff
            for uid, takeoff in selected_takeoffs.items()
            if takeoff is not None
        }
        selected_parent_uids = set(selected_takeoffs)
        for takeoff in self._data_svc.get_all_takeoffs():
            if str(takeoff.parent_uid or "") in selected_parent_uids:
                selected_takeoffs.setdefault(str(takeoff.uid), takeoff)
        annotations = []
        for key in sorted(selected_uids):
            annotation = self._plan_view.get_annotation(key)
            if annotation is not None:
                annotations.append(annotation)
        resources = {
            *(
                ResourceRef("takeoff", str(takeoff.uid), bid_value)
                for takeoff in selected_takeoffs.values()
            ),
            *(
                ResourceRef(
                    "annotation",
                    f"{annotation.annotation_type}/{annotation.uid}",
                    bid_value,
                )
                for annotation in annotations
            ),
        }
        dependencies = {
            *(
                ResourceRef("page", str(item.page_uid), bid_value)
                for item in (*selected_takeoffs.values(), *annotations)
                if item.page_uid
            ),
            *(
                ResourceRef("condition", str(item.condition_uid), bid_value)
                for item in selected_takeoffs.values()
                if item.condition_uid
            ),
            *(
                ResourceRef("layer", str(item.layer_uid), bid_value)
                for item in annotations
                if item.layer_uid
            ),
        }
        return tuple(sorted(resources)), tuple(sorted(dependencies))

    def plan_item_lock_message(self, uid: str) -> str:
        bid_ref = self._ui_state.get_selected_bid_ref()
        if bid_ref is None or not str(bid_ref.bid_uid).isdecimal():
            return ""
        resources, _dependencies = self._geometry_resources_for_selection(
            bid_ref, {str(uid)}
        )
        for resource in resources:
            holder = self._ui_access_manager.lock_holder(resource)
            if holder is not None:
                return lock_holder_message(holder)
        return ""

    def on_geometry_edit_lease_requested(self, selected_uids: list) -> None:
        selection = {str(uid) for uid in selected_uids if uid}
        if (
            self._geometry_edit_lease_holds
            and selection != self._geometry_edit_lease_selection
        ):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if (
            not selection
            or bid_ref is None
            or not self._is_allowed(Feature.EDIT_PLAN_ITEMS)
            or not self._uses_sql_mutation_queue(bid_ref.file_path)
        ):
            self._release_geometry_edit_lease()
            return
        resources, dependencies = self._geometry_resources_for_selection(
            bid_ref,
            selection,
        )
        if not resources:
            self._release_geometry_edit_lease()
            return
        handle = self._geometry_edit_lease_handle
        if (
            handle is not None
            and handle.resources == resources
            and handle.dependency_resources == dependencies
        ):
            self._geometry_edit_lease_selection = selection
            self._plan_view.set_geometry_edit_lease_granted(selection)
            return
        if (
            self._geometry_edit_lease_request_id
            and self._geometry_edit_lease_selection == selection
        ):
            return
        replaced = self._forget_geometry_edit_lease()
        request_id = str(uuid.uuid4())
        self._geometry_edit_lease_request_id = request_id
        self._geometry_edit_lease_selection = selection
        self._plan_view.set_geometry_edit_lease_pending(selection)
        if replaced is not None:
            self._write_svc.end_plan_edit_lease(replaced)
        page_uids = tuple(
            resource.resource_id
            for resource in dependencies
            if resource.resource_type == "page"
        )
        page_identities = self._capture_page_identities(page_uids)
        handler_ref = weakref.ref(self)
        write_service = self._write_svc

        def resolved(result) -> None:
            handler = handler_ref()
            if handler is None:
                if result.handle is not None:
                    write_service.end_plan_edit_lease(result.handle)
                return
            if handler._geometry_edit_lease_request_id != request_id:
                if result.handle is not None:
                    handler._write_svc.end_plan_edit_lease(result.handle)
                return
            handler._geometry_edit_lease_request_id = ""
            current_selection = handler._edit_lease_uids()
            if (
                not result.granted
                or current_selection != selection
                or not handler._is_allowed(Feature.EDIT_PLAN_ITEMS)
                or not handler._plan_context_is_current(
                    bid_ref,
                    page_uids,
                    page_identities,
                )
            ):
                if result.handle is not None:
                    handler._write_svc.end_plan_edit_lease(result.handle)
                refused_by_holder = (
                    not result.granted
                    and bool(result.message)
                    and current_selection == selection
                )
                handler._geometry_edit_lease_selection.clear()
                handler._plan_view.set_geometry_edit_lease_pending(set())
                if refused_by_holder:
                    handler._plan_view.refuse_edit_lease(current_selection)
                    handler._report_lock_refusal(
                        result.message, EDIT_LEASE_REFUSED, resources
                    )
                return
            handler._clear_geometry_edit_refusal()
            handler._geometry_edit_lease_handle = result.handle
            handler._plan_view.set_geometry_edit_lease_granted(selection)

        self._write_svc.request_plan_edit_lease(
            bid_ref.file_path,
            resources,
            dependencies,
            resolved,
            operation_id=request_id,
            owning_surface="main-plan",
        )

    def save_current_page_overlay_rect(
        self, overlay_rect: tuple[float, float, float, float]
    ) -> bool:
        if not self._is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return False
        bid_ref = self._ui_state.get_selected_bid_ref()
        page_uid = self._ui_state.active_page_uid
        if not bid_ref or not page_uid:
            return False
        page = self._data_svc.get_page(page_uid)
        if page is None:
            return False
        rect = self._overlay_rect_at_project_scale(page_uid, overlay_rect)
        original_rect = page.overlay_rect
        page_identities = ((str(page_uid), page),)
        accepted = self._deferred_persistence.schedule_page_overlay_rect(
            bid_ref.file_path,
            page_uid,
            rect,
            bid_uid=bid_ref.bid_uid,
            restore_authoritative=lambda: self._project_overlay_rect_if_current(
                bid_ref,
                page_uid,
                original_rect,
                page_identities,
            ),
            project_value=lambda: self._project_overlay_rect_if_current(
                bid_ref,
                page_uid,
                rect,
                page_identities,
            ),
        )
        if accepted:
            page.overlay_rect = rect
        return accepted

    def _project_overlay_rect_if_current(
        self,
        bid_ref,
        page_uid: str,
        overlay_rect,
        page_identities: tuple[tuple[str, object], ...],
    ) -> None:
        if (
            self._ui_state.get_selected_bid_ref() != bid_ref
            or not self._page_identities_are_current((page_uid,), page_identities)
        ):
            return
        page = self._data_svc.get_page(page_uid)
        if page is None:
            return
        page.overlay_rect = overlay_rect
        if self._plan_context_is_current(bid_ref, (page_uid,), page_identities):
            self._plan_view.project_overlay_rect(
                page_uid, self._overlay_rect_at_drawn_scale(page_uid, overlay_rect)
            )
        self._publish_overlay_placement_changed(bid_ref, page_uid)

    def on_overlay_placement_changed(self, page_uid: str) -> None:
        bid_ref = self._ui_state.get_selected_bid_ref()
        if bid_ref is not None:
            self._publish_overlay_placement_changed(bid_ref, page_uid)

    def _publish_overlay_placement_changed(self, bid_ref, page_uid: str) -> None:
        self._event_bus.publish(
            AppEvents.PAGE_METADATA_CHANGED,
            database_id=bid_ref.file_path,
            bid_uid=str(bid_ref.bid_uid),
            page_uids=(page_uid,),
            changed_fields=("overlay_placement",),
        )

    def _overlay_rect_at_project_scale(self, page_uid: str, overlay_rect) -> tuple:
        return tuple(
            self._drawn_position(page_uid, [float(value) for value in overlay_rect])
        )

    def _overlay_rect_at_drawn_scale(self, page_uid: str, overlay_rect):
        if overlay_rect is None:
            return None
        return tuple(
            self._plan_view.redrawn_position(
                page_uid, list(overlay_rect), self._page_scale_for_page_uid(page_uid)
            )
        )

    def save_current_page_overlay_placement(
        self,
        overlay_rect: tuple[float, float, float, float],
        overlay_rotation: float,
        overlay_resized: bool,
        deskew_rotation: float | None = None,
        *,
        label: str = ACTION_ALIGN_OVERLAY_IMAGE_LABEL,
    ) -> bool:
        return self._save_overlay_placement(
            self._overlay_rect_at_project_scale(
                self._ui_state.active_page_uid, overlay_rect
            ),
            overlay_rotation,
            overlay_resized,
            deskew_rotation,
            label=label,
            told_by_owner=True,
        )

    def _save_overlay_placement(
        self,
        overlay_rect: tuple[float, ...],
        overlay_rotation: float,
        overlay_resized: bool,
        deskew_rotation: float | None,
        *,
        label: str,
        told_by_owner: bool = False,
    ) -> bool:
        if not self._is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return False
        bid_ref = self._ui_state.get_selected_bid_ref()
        page_uid = self._ui_state.active_page_uid
        page = self._data_svc.get_page(page_uid) if bid_ref and page_uid else None
        if page is None:
            return False
        before = self._overlay_placement_of(page)
        after = (
            tuple(float(value) for value in overlay_rect),
            float(overlay_rotation),
            bool(overlay_resized),
            before[3] if deskew_rotation is None else float(deskew_rotation),
        )
        scale = self._page_scale_for_page_uid(page_uid)
        with self.sql_edit_preparation(
            bid_ref.file_path, told_by_owner=told_by_owner
        ) as preparation:
            token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            save = self._overlay_restore_saves.begin_changes(
                bid_ref, {"overlay": [(str(page_uid), before, after)]}, no_plan_items
            )
        if preparation.failed:
            return False
        waiting = self._waiting_overlay_saves.setdefault(bid_ref, {})
        save_id = str(uuid.uuid4())
        waiting[save_id] = lambda: (
            token is None or self._undo_svc.is_forward_mutation_current(token)
        )

        def settled(committed: bool) -> None:
            still_a_step = waiting.pop(save_id)()
            ((_page_uid, stored),) = save.answer(committed)["overlay"]
            save.finish(committed, no_plan_items)
            can_be_restored = min(stored[0][2:]) > 0.0
            if committed and still_a_step and can_be_restored:
                self._undo_svc.push_for_bid(
                    bid_ref,
                    lambda done: self._replay_overlay_placement(
                        bid_ref, str(page_uid), stored, scale, done
                    ),
                    lambda done: self._replay_overlay_placement(
                        bid_ref, str(page_uid), after, scale, done
                    ),
                    label=label,
                    dependencies=(("page", str(page_uid)),),
                )
                self._undo_svc.bind_latest_history_to_forward_mutation(token)
            self._undo_svc.finish_forward_mutation(token)

        if self._schedule_overlay_placement(
            bid_ref,
            str(page_uid),
            after,
            before,
            on_settled=settled,
            told_by_owner=told_by_owner,
        ):
            return True
        self._undo_svc.finish_forward_mutation(token)
        token = None
        return False

    def settle_overlay_saves(self, bid_ref: BidRef) -> bool:
        waiting = self._waiting_overlay_saves.get(bid_ref, {})
        if waiting:
            self._deferred_persistence.flush_for_file(bid_ref.file_path)
        return not any(still_a_step() for still_a_step in waiting.values())

    def can_reset_current_page_overlay_image(self) -> bool:
        page = self._current_overlay_page()
        return page is not None and initial_page_overlay_placement(page) is not None

    def reset_current_page_overlay_image(self) -> bool:
        page = self._current_overlay_page()
        initial = initial_page_overlay_placement(page) if page is not None else None
        if initial is None or not self._is_allowed(Feature.EDIT_PAGE_SETTINGS):
            return False
        self._plan_view.cancel_overlay_move_mode()
        if overlay_is_at_initial_placement(page):
            return False
        if not self._save_overlay_placement(
            initial.rect,
            initial.rotation,
            initial.resized,
            initial.deskew,
            label=ACTION_RESET_OVERLAY_IMAGE_LABEL,
        ):
            return False
        page_uid = str(self._ui_state.active_page_uid)
        self._project_overlay_placement_if_current(
            self._ui_state.get_selected_bid_ref(),
            page_uid,
            self._overlay_placement_of(page),
            ((page_uid, page),),
        )
        return True

    def _current_overlay_page(self):
        page_uid = self._ui_state.active_page_uid
        if not self._ui_state.get_selected_bid_ref() or not page_uid:
            return None
        return self._data_svc.get_page(page_uid)

    @staticmethod
    def _overlay_placement_of(page) -> tuple:
        return (
            tuple(float(value) for value in page.overlay_rect),
            float(page.overlay_rotation),
            bool(page.overlay_resized),
            float(page.deskew_rotation_overlay or 0.0),
        )

    def _schedule_overlay_placement(
        self,
        bid_ref,
        page_uid: str,
        target: tuple,
        restore: tuple,
        *,
        on_settled: Callable[[bool], None],
        told_by_owner: bool = False,
    ) -> bool:
        page = self._data_svc.get_page(page_uid)
        if page is None:
            return False
        page_identities = ((page_uid, page),)
        with self.sql_edit_preparation(
            bid_ref.file_path, told_by_owner=told_by_owner
        ) as preparation:
            preparation.on_failure(lambda: on_settled(False))
            accepted = self._deferred_persistence.schedule_page_overlay_placement(
                bid_ref.file_path,
                page_uid,
                *target,
                bid_uid=bid_ref.bid_uid,
                restore_authoritative=lambda: (
                    self._project_overlay_placement_if_current(
                        bid_ref, page_uid, restore, page_identities
                    )
                ),
                project_value=lambda: self._project_overlay_placement_if_current(
                    bid_ref, page_uid, target, page_identities
                ),
                on_settled=on_settled,
            )
        if preparation.failed:
            return False
        if not accepted:
            on_settled(False)
            return False
        self._set_page_overlay_placement(page, target)
        return bool(
            self._deferred_persistence.flush_for_file(
                bid_ref.file_path,
                overlay_told_by_caller=page_uid if told_by_owner else None,
            )
        )

    @staticmethod
    def _set_page_overlay_placement(page, placement: tuple) -> None:
        (
            page.overlay_rect,
            page.overlay_rotation,
            page.overlay_resized,
            page.deskew_rotation_overlay,
        ) = placement

    def _project_overlay_placement_if_current(
        self,
        bid_ref,
        page_uid: str,
        placement: tuple,
        page_identities: tuple[tuple[str, object], ...],
    ) -> None:
        if (
            self._ui_state.get_selected_bid_ref() != bid_ref
            or not self._page_identities_are_current((page_uid,), page_identities)
        ):
            return
        page = self._data_svc.get_page(page_uid)
        if page is None:
            return
        self._set_page_overlay_placement(page, placement)
        if self._plan_context_is_current(bid_ref, (page_uid,), page_identities):
            self._plan_view.project_overlay_placement(
                page_uid,
                self._overlay_rect_at_drawn_scale(page_uid, placement[0]),
                placement[1],
                placement[3],
            )
        self._publish_overlay_placement_changed(bid_ref, page_uid)

    def _replay_overlay_placement(
        self,
        bid_ref,
        page_uid: str,
        placement: tuple,
        scale: PageScale,
        done: Callable[[QueuedMutationResult], None],
    ) -> None:
        page = self._data_svc.get_page(page_uid)
        if page is None:
            raise HistoryTargetUnavailableError(page_uid)
        page_identities = ((page_uid, page),)
        self._deferred_persistence.flush_for_file(bid_ref.file_path)
        rect = rescale_position_between_page_scales(
            placement[0], scale, self._replay_page_scale(page_uid)
        )
        placement = (tuple(rect), *placement[1:])

        def complete(result) -> None:
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                self._project_overlay_placement_if_current(
                    bid_ref, page_uid, placement, page_identities
                )
            done(result)

        rect, rotation, resized, deskew = placement
        queued = self._write_svc.queue_page_setting_if_sql(
            bid_ref.file_path,
            page_uid,
            "overlay_placement",
            [list(rect), rotation, resized, deskew],
            callback=complete,
        )
        if queued is None:
            result = self.save_or_reload(
                bid_ref.file_path,
                lambda: self._write_svc.save_page_overlay_placement_result(
                    bid_ref.file_path,
                    page_uid,
                    rect,
                    rotation,
                    resized,
                    deskew,
                    publish_database_refreshed_after_write=False,
                ),
            )
            if result is None:
                return
            committed = bool(result.write_success)
            complete(self._local_history_result(bid_ref, committed))
        elif not queued:
            done(self._local_history_result(bid_ref, False))

    def _local_history_result(self, bid_ref, committed: bool) -> QueuedMutationResult:
        if not committed:
            return local_refusal_result(self._write_svc, bid_ref)
        return QueuedMutationResult(
            database_id=bid_ref.file_path,
            runtime_generation=0,
            operation_id=str(uuid.uuid4()),
            outcome_status=MutationOutcomeStatus.COMMITTED,
            message="",
            commit_attempted=True,
        )

    def can_paste_to_current_bid(self) -> bool:
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            return False
        items, annotations = self._permitted_paste_content(bid_ref)
        return bool(items or annotations)

    def _permitted_paste_content(self, bid_ref) -> tuple[list, list]:
        if (
            not self._clipboard_svc.has_content()
            or not self._clipboard_svc.source_matches_database(bid_ref.file_path)
        ):
            return [], []
        items = (
            list(self._clipboard_svc.items)
            if self._is_allowed(Feature.ASSIGN_AREA)
            else []
        )
        annotations = (
            list(self._clipboard_svc.annotations)
            if self._is_allowed(Feature.PLACE_ANNOTATIONS)
            else []
        )
        if not items and self._clipboard_svc.source_bid_uid != bid_ref.bid_uid:
            annotations = []
        return items, annotations

    @_reloads_after_a_failed_commit(
        lambda handler, changes: handler._plan_view.restore_condition_text_properties(
            changes
        )
    )
    def on_condition_text_properties_flushed(self, changes: list) -> None:
        if not changes:
            return
        if not self._is_allowed(Feature.EDIT_CONDITION):
            self._plan_view.restore_condition_text_properties(changes)
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            self._plan_view.restore_condition_text_properties(changes)
            return
        new_updates = [
            (takeoff_uid, dict(new_props))
            for takeoff_uid, _label_kind, _old_props, new_props in changes
        ]
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            old_updates = [
                (takeoff_uid, dict(old_props))
                for takeoff_uid, _label_kind, old_props, _new_props in changes
            ]
            takeoff_uids = {str(uid) for uid, _properties in new_updates}
            page_uids = tuple(
                dict.fromkeys(
                    str(takeoff.page_uid)
                    for takeoff in (self._command_takeoff(uid) for uid in takeoff_uids)
                    if takeoff is not None and takeoff.page_uid
                )
            )
            self._queue_sql_plan_properties(
                bid_ref,
                "takeoff_text",
                new_updates,
                old_updates=old_updates,
                plan_uids=set(takeoff_uids),
                takeoff_uids=set(takeoff_uids),
                page_uids=page_uids,
                restore=PlanChangeRestore(
                    self._plan_view.restore_condition_text_properties, changes
                ),
            )
            return
        old_updates = [
            (takeoff_uid, dict(old_props))
            for takeoff_uid, _label_kind, old_props, _new_props in changes
            if old_props is not None
        ]
        if not self._execute_local_plan_properties(
            bid_ref,
            "takeoff_text",
            new_updates,
        ):
            self._plan_view.restore_condition_text_properties(changes)
            self._tell_refused_local_save(bid_ref.file_path, changes)
            return
        if old_updates:
            self._push_local_property_history(
                bid_ref, "takeoff_text", old_updates, new_updates, ()
            )

    def _takeoff_uids_only(self, uids: list) -> list:
        return [u for u in uids if self._command_takeoff(u)]

    def _current_plan_takeoff(self, uid: str):
        return self._plan_view.get_takeoff(uid) if self._plan_view else None

    def _command_takeoff(self, uid: str):
        if is_queued_takeoff_preview_uid(str(uid)):
            return None
        takeoff = self._current_plan_takeoff(uid)
        return takeoff or self._data_svc.get_takeoff(uid)

    def _publish_takeoffs_changed_for_pages(
        self,
        page_uids: list[str],
        takeoff_uids: list[str],
        condition_uids: list[str] | None = None,
    ) -> None:
        affected_condition_uids = condition_uids
        if affected_condition_uids is None:
            affected_condition_uids = self._data_svc.get_condition_uids_for_takeoffs(
                takeoff_uids
            )
        affected_page_uids = list(dict.fromkeys(str(uid) for uid in page_uids if uid))
        if not affected_page_uids:
            return
        payload = {
            "page_uid": affected_page_uids[0] if len(affected_page_uids) == 1 else "",
            "takeoff_uids": takeoff_uids,
            "condition_uids": list(affected_condition_uids),
        }
        if len(affected_page_uids) > 1:
            payload["page_uids"] = affected_page_uids
        self._event_bus.publish(AppEvents.TAKEOFFS_CHANGED, **payload)

    def _save_takeoff_positions_fast(
        self, db_path: str, positions: list[tuple]
    ) -> bool:
        if not positions:
            return True
        if not self._write_svc.save_takeoff_positions(
            db_path, positions, publish_database_refreshed_after_write=False
        ):
            return False
        page_uids = self._data_svc.update_takeoff_positions(positions)
        self._publish_takeoffs_changed_for_pages(
            page_uids, [uid for uid, _position in positions]
        )
        return True

    def _save_takeoff_rotations_fast(
        self, db_path: str, rotations: list[tuple]
    ) -> bool:
        if not rotations:
            return True
        if not self._write_svc.save_takeoff_rotations(
            db_path, rotations, publish_database_refreshed_after_write=False
        ):
            return False
        page_uids = self._data_svc.update_takeoff_rotations(rotations)
        self._publish_takeoffs_changed_for_pages(
            page_uids, [uid for uid, _rotation in rotations]
        )
        return True

    def _publish_saved_takeoff_position_rotation_changes(
        self, positions: list[tuple], rotations: list[tuple]
    ) -> None:
        page_uids = []
        if positions:
            page_uids.extend(self._data_svc.update_takeoff_positions(positions))
        if rotations:
            page_uids.extend(self._data_svc.update_takeoff_rotations(rotations))
        changed_uids = [uid for uid, _position in positions]
        changed_uids.extend(uid for uid, _rotation in rotations)
        self._publish_takeoffs_changed_for_pages(page_uids, changed_uids)

    def _save_annotation_positions_fast(
        self, db_path: str, positions: list[tuple]
    ) -> bool:
        return self._annotation_writes.save_positions(db_path, positions)

    def _save_annotation_text_properties_fast(
        self, db_path: str, updates: list[tuple]
    ) -> bool:
        return self._annotation_writes.save_text_properties(db_path, updates)

    def _save_annotation_styles_fast(self, db_path: str, updates: list[tuple]) -> bool:
        return self._annotation_writes.save_styles(db_path, updates)

    def _execute_local_plan_geometry(
        self,
        bid_ref,
        *,
        takeoff_positions: list[tuple] = (),
        takeoff_rotations: list[tuple] = (),
        annotation_positions: list[tuple] = (),
    ) -> bool:
        if takeoff_positions and not takeoff_rotations and not annotation_positions:
            return self._save_takeoff_positions_fast(
                bid_ref.file_path,
                takeoff_positions,
            )
        if takeoff_rotations and not takeoff_positions and not annotation_positions:
            return self._save_takeoff_rotations_fast(
                bid_ref.file_path,
                takeoff_rotations,
            )
        if annotation_positions and not takeoff_positions and not takeoff_rotations:
            return self._save_annotation_positions_fast(
                bid_ref.file_path,
                annotation_positions,
            )
        page_uids = tuple(
            dict.fromkeys(
                str(item.page_uid)
                for item in (
                    *(
                        self._command_takeoff(uid)
                        for uid, _position in takeoff_positions
                    ),
                    *(
                        self._command_takeoff(uid)
                        for uid, _rotation in takeoff_rotations
                    ),
                    *(
                        self._plan_view.get_annotation(key)
                        for key in self._plan_view.find_annotation_keys_by_uid_type(
                            {
                                (str(uid), str(annotation_type))
                                for uid, annotation_type, _position in (
                                    annotation_positions
                                )
                            }
                        )
                    ),
                )
                if item is not None and item.page_uid
            )
        )
        result = self._write_svc.execute_plan_geometry_local(
            bid_ref.file_path,
            bid_ref.bid_uid,
            takeoff_positions=takeoff_positions,
            takeoff_rotations=takeoff_rotations,
            annotation_positions=annotation_positions,
            page_uids=page_uids,
            publish_database_refreshed_after_write=False,
        )
        if result.outcome_status != MutationOutcomeStatus.COMMITTED:
            return False
        self._publish_saved_takeoff_position_rotation_changes(
            takeoff_positions,
            takeoff_rotations,
        )
        if annotation_positions:
            affected_pages = self._data_svc.update_annotation_positions(
                annotation_positions
            )
            self._annotation_writes.publish_annotations_changed_for_pages(
                affected_pages,
                [str(uid) for uid, _annotation_type, _position in annotation_positions],
                [
                    str(annotation_type)
                    for _uid, annotation_type, _position in annotation_positions
                ],
            )
        return True

    def _execute_local_plan_properties(
        self,
        bid_ref,
        property_kind: str,
        updates: list[tuple],
        *,
        dependency_resources: tuple[ResourceRef, ...] = (),
    ) -> bool:
        takeoff_uids = [str(update[0]) for update in updates]
        condition_uids = self._data_svc.get_condition_uids_for_takeoffs(takeoff_uids)
        page_uids = tuple(
            dict.fromkeys(
                str(takeoff.page_uid)
                for takeoff in map(self._command_takeoff, takeoff_uids)
                if takeoff is not None and takeoff.page_uid
            )
        )
        result = self._write_svc.execute_plan_properties_local(
            bid_ref.file_path,
            bid_ref.bid_uid,
            property_kind,
            updates,
            page_uids=page_uids,
            dependency_resources=dependency_resources,
            publish_database_refreshed_after_write=False,
        )
        if result.outcome_status != MutationOutcomeStatus.COMMITTED:
            return False
        affected_pages = self._apply_local_plan_property_updates(property_kind, updates)
        if property_kind == "takeoff_area":
            condition_uids = []
        elif property_kind == "takeoff_condition":
            condition_uids = self._unique_ordered(
                condition_uids
                + [str(target_uid) for _takeoff_uid, target_uid in updates]
            )
        self._publish_takeoffs_changed_for_pages(
            self._unique_ordered(affected_pages),
            takeoff_uids,
            condition_uids=condition_uids,
        )
        return True

    def _apply_local_plan_property_updates(
        self, property_kind: str, updates: list[tuple]
    ) -> list[str]:
        affected_pages: list[str] = []
        if property_kind == "takeoff_text":
            affected_pages.extend(
                self._data_svc.update_takeoff_text_properties(updates)
            )
        elif property_kind == "takeoff_area":
            assignments: dict[str, list[str]] = {}
            for takeoff_uid, target_uid in updates:
                assignments.setdefault(str(target_uid), []).append(str(takeoff_uid))
            for target_uid, assigned_uids in assignments.items():
                affected_pages.extend(
                    self._data_svc.update_takeoffs_area(assigned_uids, target_uid)
                )
        elif property_kind == "takeoff_condition":
            assignments = {}
            for takeoff_uid, target_uid in updates:
                assignments.setdefault(str(target_uid), []).append(str(takeoff_uid))
            for target_uid, assigned_uids in assignments.items():
                affected_pages.extend(
                    self._data_svc.update_takeoffs_condition(
                        assigned_uids,
                        target_uid,
                    )
                )
        elif property_kind == "takeoff_negative":
            assignments: dict[bool, list[str]] = {}
            for takeoff_uid, value in updates:
                assignments.setdefault(bool(value), []).append(str(takeoff_uid))
            for value, assigned_uids in assignments.items():
                affected_pages.extend(
                    self._data_svc.update_takeoffs_negative(assigned_uids, value)
                )
        elif property_kind == "takeoff_curve":
            for takeoff_uid, position, curve in updates:
                affected_pages.extend(
                    self._data_svc.update_takeoff_curve(
                        str(takeoff_uid),
                        list(position),
                        int(curve),
                    )
                )
        return affected_pages

    def _queue_sql_plan_geometry(
        self,
        bid_ref,
        *,
        takeoff_changes: list = (),
        annotation_changes: list = (),
        rotation_changes: list = (),
    ) -> None:
        with self.sql_edit_preparation(
            bid_ref.file_path,
            lambda: self._restore_geometry_preview(
                takeoff_changes, annotation_changes, rotation_changes
            ),
        ) as preparation:
            page_uid = self._plan_view.current_page_uid
            takeoff_new = [
                (str(uid), self._drawn_position(page_uid, new))
                for uid, _old, new in takeoff_changes
            ]
            annotation_new = [
                (
                    str(uid),
                    str(annotation_type),
                    self._drawn_position(page_uid, new, annotation_type),
                )
                for uid, annotation_type, _old, new in annotation_changes
            ]
            rotation_new = [
                (str(uid), float(new)) for uid, _old, new in rotation_changes
            ]
            takeoff_scales = self._capture_takeoff_scales(takeoff_new)
            annotation_scales = self._capture_annotation_scales(annotation_new)
            takeoff_uids = {uid for uid, _position in takeoff_new}.union(
                uid for uid, _rotation in rotation_new
            )
            annotation_identities = {
                (uid, annotation_type)
                for uid, annotation_type, _position in annotation_new
            }
            annotation_keys = set(
                self._plan_view.find_annotation_keys_by_uid_type(annotation_identities)
            )
            plan_uids = set(takeoff_uids).union(annotation_keys)
            page_uids = tuple(
                dict.fromkeys(
                    str(item.page_uid)
                    for item in (
                        *(self._command_takeoff(uid) for uid in sorted(takeoff_uids)),
                        *(
                            self._plan_view.get_annotation(key)
                            for key in sorted(annotation_keys)
                        ),
                    )
                    if item is not None and item.page_uid
                )
            )
            page_identities = self._capture_page_identities(page_uids)
            resources, dependencies = self._geometry_resources_for_selection(
                bid_ref,
                plan_uids,
            )
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            edit_lease_handle = self._claim_geometry_edit_lease(
                preparation, resources, dependencies
            )
            selection_revision = self._defer_selection_of_pending_items(
                preparation, bid_ref, plan_uids, takeoff_uids, annotation_identities
            )
            save = self._begin_restore(
                preparation,
                bid_ref,
                {
                    "takeoff_position": takeoff_changes,
                    "annotation_position": annotation_changes,
                    "takeoff_rotation": rotation_changes,
                },
            )
        if preparation.failed:
            return
        handler_ref = weakref.ref(self)

        def restore_due(handler, committed: bool) -> None:
            def restore(waited: bool) -> None:
                due = handler._restorable_changes(
                    bid_ref,
                    (page_uids, page_identities),
                    save.finish(committed, handler._plan_items(bid_ref)),
                    waited,
                )
                handler._restore_geometry_preview(
                    due.get("takeoff_position", []),
                    due.get("annotation_position", []),
                    due.get("takeoff_rotation", []),
                )

            handler._restore_after_interaction(bid_ref, restore)

        def clear_marks(handler) -> None:
            handler._set_plan_items_pending(
                bid_ref, plan_uids, takeoff_uids, False, annotation_identities
            )

        def restore_selection(handler) -> None:
            handler._restore_plan_selection_if_current(
                bid_ref,
                page_uids,
                handler._current_plan_keys_for_identities(
                    takeoff_uids, annotation_identities
                ),
                page_identities,
                selection_revision=selection_revision,
            )

        def complete(result: QueuedMutationResult) -> None:
            handler = handler_ref()
            if handler is None:
                return
            if handler._sql_completion_was_applied(result):
                return
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            committed = result.outcome_status == MutationOutcomeStatus.COMMITTED
            before = save.answer(committed)
            if not committed:
                handler._settle_refused_edit(
                    history_token,
                    lambda: clear_marks(handler),
                    lambda: restore_due(handler, False),
                    lambda: restore_selection(handler),
                    lambda: handler._show_geometry_write_refusal(result, resources),
                )
                return
            clear_marks(handler)
            restore_due(handler, True)
            restore_selection(handler)
            if handler._undo_svc.is_forward_mutation_current(
                history_token
            ) and handler._page_identities_are_current(page_uids, page_identities):
                handler._push_sql_geometry_history(
                    bid_ref,
                    before.get("takeoff_position", []),
                    takeoff_new,
                    before.get("annotation_position", []),
                    annotation_new,
                    before.get("takeoff_rotation", []),
                    rotation_new,
                    page_uids,
                    takeoff_scales=takeoff_scales,
                    annotation_scales=annotation_scales,
                )
                handler._undo_svc.bind_latest_history_to_forward_mutation(history_token)
            handler._mark_sql_completion_applied(result)
            handler._undo_svc.finish_forward_mutation(history_token)

        complete = self._settling_geometry_completion(
            complete, handler_ref, edit_lease_handle
        )
        try:
            self._write_svc.queue_plan_geometry(
                bid_ref.file_path,
                bid_ref.bid_uid,
                complete,
                takeoff_positions=takeoff_new,
                takeoff_rotations=rotation_new,
                annotation_positions=annotation_new,
                page_uids=page_uids,
                dependency_resources=dependencies,
                edit_lease_handle=edit_lease_handle,
            )
        except ActiveBidLockedError:
            logger.warning("SQL plan geometry blocked: the active bid is locked")
            complete(locked_bid_refusal_result(bid_ref.file_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete,
                bid_ref.file_path,
                error,
                history_token=history_token,
            )
            raise

    @staticmethod
    def _settling_geometry_completion(complete, handler_ref, edit_lease_handle):
        settled = False

        def settle_after(result: QueuedMutationResult) -> None:
            nonlocal settled
            terminal = result.outcome_status not in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }
            try:
                complete(result)
            finally:
                handler = handler_ref()
                if terminal and not settled and handler is not None:
                    settled = True
                    handler._settle_geometry_edit_lease(edit_lease_handle)

        return settle_after

    def _claim_geometry_edit_lease(self, preparation, resources, dependencies):
        edit_lease_handle = self._geometry_edit_lease_handle
        if edit_lease_handle is not None and (
            edit_lease_handle.resources != resources
            or edit_lease_handle.dependency_resources != dependencies
        ):
            self._release_geometry_edit_lease()
            edit_lease_handle = None
        elif edit_lease_handle is not None:
            self._geometry_edit_lease_holds += 1
        preparation.on_failure(
            lambda: self._settle_geometry_edit_lease(edit_lease_handle)
        )
        return edit_lease_handle

    def _restore_geometry_preview(
        self, takeoff_changes, annotation_changes, rotation_changes
    ) -> None:
        if takeoff_changes or annotation_changes:
            self._plan_view.restore_flushed_positions(
                takeoff_changes,
                annotation_changes,
            )
        if rotation_changes:
            self._plan_view.restore_flushed_rotations(rotation_changes)

    def _push_sql_geometry_history(
        self,
        bid_ref,
        takeoff_old: list,
        takeoff_new: list,
        annotation_old: list,
        annotation_new: list,
        rotation_old: list,
        rotation_new: list,
        page_uids: tuple[str, ...],
        *,
        takeoff_scales=None,
        annotation_scales=None,
    ) -> None:
        takeoff_targets = self._property_history_targets(
            bid_ref, "takeoff_geometry", takeoff_old + rotation_old
        )
        if takeoff_scales is None:
            takeoff_scales = self._capture_takeoff_scales(takeoff_old)
        annotation_targets = self._annotation_history_targets(bid_ref, annotation_old)
        if annotation_scales is None:
            annotation_scales = self._capture_annotation_scales(annotation_old)

        def submit(
            done,
            takeoff_positions: list,
            annotation_positions: list,
            takeoff_rotations: list,
        ) -> None:
            takeoff_positions = self._takeoff_history_positions(
                takeoff_positions, takeoff_targets, takeoff_scales
            )
            annotation_positions = self._annotation_history_positions(
                annotation_positions, annotation_targets, annotation_scales
            )
            takeoff_rotations = self._property_history_updates(
                takeoff_rotations, takeoff_targets
            )
            self._write_svc.queue_plan_geometry(
                bid_ref.file_path,
                bid_ref.bid_uid,
                self._replay_completion(
                    done,
                    bid_ref,
                    {
                        "takeoff_position": takeoff_positions,
                        "annotation_position": annotation_positions,
                        "takeoff_rotation": takeoff_rotations,
                    },
                ),
                takeoff_positions=takeoff_positions,
                annotation_positions=annotation_positions,
                takeoff_rotations=takeoff_rotations,
                page_uids=page_uids,
            )

        self._undo_svc.push_for_bid(
            bid_ref,
            lambda done: submit(
                done,
                takeoff_old,
                annotation_old,
                rotation_old,
            ),
            lambda done: submit(
                done,
                takeoff_new,
                annotation_new,
                rotation_new,
            ),
            takeoff_targets=tuple(takeoff_targets.values()),
            annotation_targets=tuple(annotation_targets.values()),
        )

    def _queue_sql_plan_properties(
        self,
        bid_ref,
        property_kind: str,
        new_updates: list,
        *,
        old_updates: list = (),
        plan_uids: set[str],
        takeoff_uids: set[str] = frozenset(),
        annotation_identities: set[tuple[str, str]] = frozenset(),
        page_uids: tuple[str, ...] = (),
        dependency_resources: tuple[ResourceRef, ...] = (),
        restore: PlanChangeRestore | None = None,
    ) -> None:
        with self.sql_edit_preparation(
            bid_ref.file_path,
            None if restore is None else lambda: restore.apply(restore.changes),
        ) as preparation:
            complete, _abort = self.prepare_sql_property_completion(
                bid_ref,
                property_kind,
                new_updates,
                old_updates=old_updates,
                plan_uids=plan_uids,
                takeoff_uids=takeoff_uids,
                annotation_identities=annotation_identities,
                page_uids=page_uids,
                dependency_resources=dependency_resources,
                restore=restore,
            )
        if preparation.failed:
            return
        try:
            self._write_svc.queue_plan_properties(
                bid_ref.file_path,
                bid_ref.bid_uid,
                property_kind,
                list(new_updates),
                complete,
                page_uids=page_uids,
                dependency_resources=dependency_resources,
            )
        except ActiveBidLockedError:
            logger.warning(
                "SQL plan property %s blocked: the active bid is locked", property_kind
            )
            complete(locked_bid_refusal_result(bid_ref.file_path))
        except Exception as error:
            self._unwind_failed_submission(complete, bid_ref.file_path, error)
            raise

    def prepare_sql_property_completion(
        self,
        bid_ref,
        property_kind: str,
        new_updates: list,
        *,
        plan_uids: set[str],
        **options: Unpack[SqlPropertyCompletionOptions],
    ):
        reject_unknown_options(
            "prepare_sql_property_completion", options, SqlPropertyCompletionOptions
        )
        old_updates = options.get("old_updates", ())
        takeoff_uids = options.get("takeoff_uids", frozenset())
        annotation_identities = options.get("annotation_identities", frozenset())
        page_uids = options.get("page_uids", ())
        dependency_resources = options.get("dependency_resources", ())
        committed_updates = options.get("committed_updates")
        preserve_selection = options.get("preserve_selection", False)
        owner_is_current = options.get("owner_is_current")
        with PlanEditPreparation(logger) as preparation:
            history_scales = self._property_history_scales(property_kind, old_updates)
            held_lease = self._hold_geometry_edit_lease_for_items(bid_ref)
            preparation.on_failure(lambda: self._settle_property_edit_lease(held_lease))
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            page_identities = self._capture_page_identities(page_uids)
            prior_selection = (
                self._plan_identities_for_keys(set(self._plan_view.get_selected_uids()))
                if preserve_selection
                else None
            )
            selection_revision = self._defer_selection_of_pending_items(
                preparation, bid_ref, plan_uids, takeoff_uids, annotation_identities
            )
            settle_restore = self._begin_property_restore(
                preparation,
                bid_ref,
                property_kind,
                options.get("restore"),
                (page_uids, page_identities),
                owner_is_current,
            )
        handler_ref = weakref.ref(self)
        terminal_delivered = False

        def current_selection(handler) -> set[str]:
            if prior_selection is not None:
                return handler._current_plan_keys_for_identities(*prior_selection)
            if annotation_identities:
                return handler._current_plan_keys_for_identities(
                    takeoff_uids, annotation_identities
                )
            return plan_uids

        def clear_marks(handler) -> None:
            handler._set_plan_items_pending(
                bid_ref, plan_uids, takeoff_uids, False, annotation_identities
            )

        def settle_refusal(handler, *tell: Callable[[], object]) -> None:
            steps = [
                lambda: clear_marks(handler),
                lambda: settle_restore(handler, False),
            ]
            if owner_is_current is None or owner_is_current():
                steps += [*tell, lambda: restore_selection(handler)]
            handler._settle_refused_edit(history_token, *steps)

        def restore_selection(handler) -> None:
            handler._restore_plan_selection_if_current(
                bid_ref,
                page_uids,
                current_selection(handler),
                page_identities,
                selection_revision=selection_revision,
            )

        def complete(result: QueuedMutationResult) -> None:
            nonlocal terminal_delivered
            handler = handler_ref()
            if handler is None or terminal_delivered:
                return
            if handler._sql_completion_was_applied(result):
                return
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            terminal_delivered = True
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                settle_refusal(
                    handler,
                    lambda: handler._notify_lost_edit(
                        result, plan_uids, told_by_owner=owner_is_current is not None
                    ),
                )
                return
            clear_marks(handler)
            history_old = settle_restore(handler, True) or list(old_updates)
            if owner_is_current is not None and not owner_is_current():
                handler._mark_sql_completion_applied(result)
                handler._undo_svc.finish_forward_mutation(history_token)
                return
            restore_selection(handler)
            if (
                history_old
                and handler._undo_svc.is_forward_mutation_current(history_token)
                and handler._page_identities_are_current(page_uids, page_identities)
            ):
                history_updates, history_dependencies = (
                    committed_updates(result)
                    if committed_updates is not None
                    else (list(new_updates), dependency_resources)
                )
                handler._push_sql_property_history(
                    bid_ref,
                    property_kind,
                    history_old,
                    history_updates,
                    page_uids,
                    history_dependencies,
                    history_scales,
                )
                handler._undo_svc.bind_latest_history_to_forward_mutation(history_token)
            handler._mark_sql_completion_applied(result)
            handler._undo_svc.finish_forward_mutation(history_token)

        def abort() -> None:
            nonlocal terminal_delivered
            if terminal_delivered:
                return
            terminal_delivered = True
            settle_refusal(self)

        return self._settling_lease_after(complete, abort, held_lease)

    def _begin_restore(
        self,
        preparation: PlanEditPreparation,
        bid_ref: BidRef,
        changes_by_kind: dict[str, list],
    ) -> PlanEditSave:
        save = self._plan_restore_saves.begin_changes(
            bid_ref, changes_by_kind, self._plan_items(bid_ref)
        )
        preparation.on_failure(lambda: self._keep_unanswered_edits_shown(bid_ref))
        preparation.on_failure(lambda: save.finish(False, no_plan_items))
        self._keep_unanswered_edits_shown(bid_ref)
        return save

    def _replay_completion(
        self, done, bid_ref: BidRef, values_by_kind: dict[str, list]
    ) -> Callable[[QueuedMutationResult], None]:
        return replay_completion(
            done,
            self._plan_restore_saves.begin_replay(
                bid_ref, values_by_kind, self._plan_items(bid_ref)
            ),
        )

    def _plan_items(self, bid_ref: BidRef) -> PlanItems:
        if self._data_svc.get_current_bid_ref() != bid_ref:
            return no_plan_items
        return lambda keys: plan_items(self._data_svc, self._plan_view, keys)

    def _begin_property_restore(
        self,
        preparation,
        bid_ref,
        property_kind,
        restore,
        page_context,
        owner_is_current,
    ):
        if restore is None:
            return lambda _handler, _committed: []
        save = self._begin_restore(
            preparation, bid_ref, {property_kind: restore.changes}
        )

        def settle(handler, committed: bool) -> list[tuple]:
            before = save.answer(committed).get(property_kind, [])

            def restore_due(waited: bool) -> None:
                due = handler._restorable_changes(
                    bid_ref,
                    page_context,
                    save.finish(committed, handler._plan_items(bid_ref)),
                    waited,
                )
                if owner_is_current is not None and not owner_is_current():
                    return
                for kind, changes in due.items():
                    if changes and kind == property_kind:
                        restore.apply(changes)
                    elif changes:
                        handler._plan_view.restore_annotation_text_properties(changes)

            handler._restore_after_interaction(bid_ref, restore_due)
            if property_kind == "takeoff_text":
                return [(uid, values) for uid, _label_kind, values in before]
            return before

        return settle

    def _restorable_changes(
        self, bid_ref, page_context, due: dict[str, list[tuple]], waited: bool
    ) -> dict[str, list[tuple]]:
        page_uids, page_identities = page_context
        if not self._is_allowed(
            Feature.EDIT_PLAN_ITEMS
        ) or not self._plan_context_is_current(bid_ref, page_uids):
            return {}
        always = not waited and self._page_identities_are_current(
            page_uids, page_identities
        )
        return {
            kind: [
                change
                for change in changes
                if always or self._plan_view.shows_plan_change(kind, change)
            ]
            for kind, changes in due.items()
        }

    def _restore_after_interaction(
        self, bid_ref: BidRef, restore: Callable[[bool], None]
    ) -> None:
        if (
            self._is_allowed(Feature.EDIT_PLAN_ITEMS)
            or not self._ui_access_manager.is_plan_interaction_active()
        ):
            self._run_restores([(bid_ref, restore)], False)
            return
        self._waiting_restores.append((bid_ref, restore))
        self._ui_access_manager.subscribe_access_state_changed(
            self._on_interaction_access_changed
        )

    def _on_interaction_access_changed(self) -> None:
        QtCore.QTimer.singleShot(0, self._run_waiting_restores)

    def _run_waiting_restores(self) -> None:
        if self._ui_access_manager.is_plan_interaction_active():
            return
        self._ui_access_manager.unsubscribe_access_state_changed(
            self._on_interaction_access_changed
        )
        waiting, self._waiting_restores = self._waiting_restores, []
        self._run_restores(waiting, True)

    def _run_restores(
        self, restores: list[tuple[BidRef, Callable[[bool], None]]], waited: bool
    ) -> None:
        run_every_step(
            logger,
            (
                step
                for bid_ref, restore in restores
                for step in (
                    partial(restore, waited),
                    partial(self._keep_unanswered_edits_shown, bid_ref),
                )
            ),
        )

    def _settling_lease_after(self, complete, abort, held_lease):
        handler_ref = weakref.ref(self)
        settled = False

        def settle() -> None:
            nonlocal settled
            handler = handler_ref()
            if settled or handler is None:
                return
            settled = True
            handler._settle_property_edit_lease(held_lease)

        def settling_complete(result: QueuedMutationResult) -> None:
            try:
                complete(result)
            finally:
                if result.outcome_status not in {
                    MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                    MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                }:
                    settle()

        def settling_abort() -> None:
            try:
                abort()
            finally:
                settle()

        return settling_complete, settling_abort

    def _hold_geometry_edit_lease_for_items(
        self, bid_ref
    ) -> tuple[EditLeaseHandle | None, bool]:
        handle = self._geometry_edit_lease_handle
        if handle is None or handle.database_id != bid_ref.file_path:
            request_cancelled = bool(self._geometry_edit_lease_request_id)
            self._release_geometry_edit_lease()
            return None, request_cancelled
        self._geometry_edit_lease_holds += 1
        return handle, False

    def _push_sql_property_history(
        self,
        bid_ref,
        property_kind: str,
        old_updates: list,
        new_updates: list,
        page_uids: tuple[str, ...],
        dependency_resources: tuple[ResourceRef, ...],
        scales: dict[str, PageScale] | None = None,
    ) -> None:
        if scales is None:
            scales = self._property_history_scales(property_kind, old_updates)
        targets = self._property_history_targets(bid_ref, property_kind, old_updates)
        annotation_targets = (
            self._annotation_history_targets(bid_ref, old_updates)
            if property_kind.startswith("annotation_")
            else {}
        )

        def submit(done, updates: list) -> None:
            updates = self._annotation_history_updates(
                self._property_updates_for_current_scales(updates, targets, scales),
                annotation_targets,
            )
            replayed = []
            if property_kind in ("annotation_text", "annotation_style"):
                replayed = updates
            elif property_kind == "takeoff_text":
                replayed = [
                    (uid, takeoff_label_kind(properties), properties)
                    for uid, properties in updates
                ]
            self._write_svc.queue_plan_properties(
                bid_ref.file_path,
                bid_ref.bid_uid,
                property_kind,
                updates,
                self._replay_completion(done, bid_ref, {property_kind: replayed}),
                page_uids=page_uids,
                dependency_resources=dependency_resources,
            )

        self._undo_svc.push_for_bid(
            bid_ref,
            lambda done: submit(done, old_updates),
            lambda done: submit(done, new_updates),
            takeoff_targets=tuple(targets.values()),
            annotation_targets=tuple(annotation_targets.values()),
            dependencies=self._property_history_dependencies(dependency_resources),
        )

    def _annotation_history_targets(self, bid_ref, updates):
        return capture_annotation_targets(self._data_svc, bid_ref, updates)

    def _annotation_history_updates(self, updates, targets):
        return resolve_annotation_updates(self._data_svc, updates, targets)

    def _annotation_history_keys(self, targets):
        by_identity = {
            (target.uid, target.annotation_type): target for target in targets.values()
        }
        return self._annotation_history_updates(list(by_identity), by_identity)

    def _annotation_history_positions(self, positions, targets, scales):
        return self._positions_for_current_annotation_scales(
            self._annotation_history_updates(positions, targets),
            {
                (target.uid, target.annotation_type): scales[key]
                for key, target in targets.items()
            },
        )

    @staticmethod
    def _annotation_restore_history_targets(bid_ref, payload, uid_map):
        return {
            source: AnnotationHistoryTarget(
                bid_ref, str(spec.page_uid), spec.annotation_type, uid_map[source]
            )
            for source, spec in zip(
                payload.annotation_source_uids, payload.annotation_specs, strict=False
            )
        }

    def _rebind_restored_annotation_history(self, bid_ref, targets, uid_map, suspended):
        self._undo_svc.rebind_restored_annotations(
            bid_ref,
            {target.identity: uid_map[source] for source, target in targets.items()},
            suspended,
        )

    def _property_history_targets(self, bid_ref, property_kind, updates):
        if property_kind.startswith("annotation_"):
            return {}
        targets = {}
        for uid, *_values in updates:
            takeoff = self._data_svc.get_takeoff(str(uid))
            if takeoff is None:
                raise property_history_takeoff_is_no_longer()
            targets[str(uid)] = TakeoffHistoryTarget(
                bid_ref, str(takeoff.page_uid), str(uid)
            )
        return targets

    def _property_history_updates(self, updates, targets):
        if not targets:
            return updates
        for target in targets.values():
            takeoff = self._data_svc.get_takeoff(target.uid)
            if (
                not target.available
                or takeoff is None
                or str(takeoff.page_uid) != target.page_uid
            ):
                raise _property_history_takeoff_no_longer_owns()
        return [(targets[str(uid)].uid, *values) for uid, *values in updates]

    def _history_parent_targets(
        self, bid_ref, source_uids, specs, *, external_parent_sources=()
    ):
        sources = tuple(source_uids)
        source_uids = set(sources)
        return self._property_history_targets(
            bid_ref,
            "takeoff_parent",
            [
                (str(spec.parent_uid),)
                for source_uid, spec in zip(sources, specs, strict=False)
                if str(spec.parent_uid or "0") not in {"", "0", "None"}
                and (
                    str(spec.parent_uid) not in source_uids
                    or source_uid in external_parent_sources
                )
            ],
        )

    def _hotlink_view_dependencies(self, bid_ref, items, named_view_uids=()):
        return capture_hotlink_view_dependencies(
            self._data_svc, bid_ref, items, named_view_uids
        )

    def _payload_hotlink_view_dependencies(self, bid_ref, payload):
        sources = (
            parse_annotation_resource_id(source)
            for source in payload.annotation_source_uids
        )
        return self._hotlink_view_dependencies(
            bid_ref,
            payload.annotation_specs,
            {uid for kind, uid in sources if kind == ANNOTATION_TYPE_NAMED_VIEW},
        )

    def _items_with_hotlink_views(self, items, dependencies):
        try:
            return resolve_hotlink_view_targets(self._data_svc, items, dependencies)
        except AnnotationHistoryDependencyError as error:
            raise HistoryStepRefusedError(str(error)) from error

    def _payload_with_hotlink_views(self, payload, dependencies):
        return replace(
            payload,
            annotation_specs=tuple(
                self._items_with_hotlink_views(payload.annotation_specs, dependencies)
            ),
        )

    def _specs_with_history_parents(self, specs, parents):
        self._property_history_updates([(uid,) for uid in parents], parents)
        return [
            (
                replace(spec, parent_uid=parents[str(spec.parent_uid)].uid)
                if str(spec.parent_uid) in parents
                else spec
            )
            for spec in specs
        ]

    def _paste_payload_with_history_parents(self, payload, parents):
        self._property_history_updates([(uid,) for uid in parents], parents)
        external = set(payload.takeoff_external_parent_sources)
        specs = []
        for source_uid, source_spec in zip(
            payload.takeoff_source_uids, payload.takeoff_specs, strict=False
        ):
            spec = source_spec
            parent_uid = str(spec.parent_uid)
            if parent_uid in parents and (
                parent_uid not in payload.takeoff_source_uids or source_uid in external
            ):
                spec = replace(spec, parent_uid=parents[parent_uid].uid)
                external.add(source_uid)
            specs.append(spec)
        return replace(
            payload,
            takeoff_specs=tuple(specs),
            takeoff_external_parent_sources=tuple(
                source_uid
                for source_uid in payload.takeoff_source_uids
                if source_uid in external
            ),
        )

    @staticmethod
    def _condition_history_dependencies(specs) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                {
                    ("condition", str(spec.condition_uid))
                    for spec in specs
                    if spec.condition_uid
                }
            )
        )

    @staticmethod
    def _property_history_dependencies(
        dependency_resources,
    ) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                {
                    (resource.resource_type, str(resource.resource_id))
                    for resource in dependency_resources
                    if resource.resource_type == "condition"
                }
            )
        )

    def _push_local_property_history(
        self, bid_ref, property_kind, old_updates, new_updates, dependencies
    ) -> None:
        targets = self._property_history_targets(bid_ref, property_kind, old_updates)
        scales = self._property_history_scales(property_kind, old_updates)

        def submit(updates):
            return self._execute_local_plan_properties(
                bid_ref,
                property_kind,
                self._property_updates_for_current_scales(updates, targets, scales),
                dependency_resources=dependencies,
            )

        self._push_local_history(
            bid_ref,
            lambda: submit(old_updates),
            lambda: submit(new_updates),
            stores_positions=bool(scales),
            takeoff_targets=tuple(targets.values()),
            dependencies=self._property_history_dependencies(dependencies),
        )

    def _page_scale_for_page_uid(self, page_uid: str) -> PageScale:
        page = self._data_svc.get_page(str(page_uid))
        if page is None:
            return (1.0, 1.0)
        return (
            float(page.scale_factor1 or 1.0),
            float(page.scale_factor2 or 1.0),
        )

    def _drawn_position(
        self, page_uid: str, position: list, annotation_type: str | None = None
    ) -> list:
        return self._plan_view.drawn_position_at_scale(
            page_uid,
            position,
            self._page_scale_for_page_uid(page_uid),
            annotation_type,
        )

    def _drawn_specs_at_project_scale(self, specs: Iterable) -> tuple:
        return tuple(
            replace(
                deepcopy(spec),
                position=self._drawn_position(
                    spec.page_uid,
                    spec.position,
                    (
                        spec.annotation_type
                        if isinstance(spec, InsertAnnotationSpec)
                        else None
                    ),
                ),
            )
            for spec in specs
        )

    def _shown_item_at_project_scale(self, item):
        position = self._drawn_position(
            item.page_uid,
            item.position,
            item.annotation_type if isinstance(item, BidAnnotation) else None,
        )
        if position == list(item.position):
            return item
        return replace(item, position=position)

    def _local_position_updates(
        self, takeoff_changes: list, ann_changes: list
    ) -> tuple[list, list, list, list]:
        page_uid = self._plan_view.current_page_uid
        return (
            [
                (uid, self._drawn_position(page_uid, old))
                for uid, old, _new in takeoff_changes
                if old
            ],
            [
                (uid, self._drawn_position(page_uid, new))
                for uid, _old, new in takeoff_changes
            ],
            [
                (uid, kind, self._drawn_position(page_uid, old, kind))
                for uid, kind, old, _new in ann_changes
                if old
            ],
            [
                (uid, kind, self._drawn_position(page_uid, new, kind))
                for uid, kind, _old, new in ann_changes
            ],
        )

    def _known_page_scale(self, page_uid: str) -> PageScale | None:
        if self._data_svc.get_page(page_uid) is None:
            return None
        return self._page_scale_for_page_uid(page_uid)

    def _copied_scale(self, items: list) -> PageScale | None:
        pages = {
            item.page_uid: self._data_svc.get_page(item.page_uid) for item in items
        }
        usable = all(usable_page_scale(page) for page in pages.values())
        return self._clipboard_scale if usable else None

    def _curve_updates_at_project_scale(self, updates: list) -> list:
        return [
            (
                uid,
                self._drawn_position(self._command_takeoff(uid).page_uid, position),
                curve,
            )
            for uid, position, curve in updates
        ]

    def _property_history_scales(self, property_kind, updates) -> dict[str, PageScale]:
        if property_kind != "takeoff_curve":
            return {}
        return self._capture_takeoff_scales(
            [(uid, position) for uid, position, _curve in updates]
        )

    def _property_updates_for_current_scales(self, updates, targets, scales):
        if not scales:
            return self._property_history_updates(updates, targets)
        positions = self._takeoff_history_positions(
            [(uid, position) for uid, position, _curve in updates], targets, scales
        )
        return [
            (uid, position, curve)
            for (uid, position), (_uid, _position, curve) in zip(
                positions, updates, strict=True
            )
        ]

    def _replay_page_scale(self, page_uid: str) -> PageScale:
        page = self._data_svc.get_page(str(page_uid))
        if page is None:
            raise HistoryTargetUnavailableError(str(page_uid))
        return (
            float(page.scale_factor1 or 1.0),
            float(page.scale_factor2 or 1.0),
        )

    def _replay_takeoff_scale(self, uid: str) -> PageScale:
        takeoff = self._command_takeoff(str(uid))
        if takeoff is None:
            raise HistoryTargetUnavailableError(str(uid))
        return self._replay_page_scale(takeoff.page_uid)

    def _replay_annotation_scale(self, uid: str, annotation_type: str) -> PageScale:
        target_key = (str(uid), str(annotation_type))
        for annotation in self._data_svc.get_all_annotations():
            if (str(annotation.uid), str(annotation.annotation_type)) == target_key:
                return self._replay_page_scale(annotation.page_uid)
        raise HistoryTargetUnavailableError(str(uid))

    def _takeoff_scale_for_uid(self, uid: str) -> PageScale:
        takeoff = self._command_takeoff(str(uid))
        if takeoff is None:
            return (1.0, 1.0)
        return self._page_scale_for_page_uid(takeoff.page_uid)

    def _annotation_scale_for_key(self, uid: str, annotation_type: str) -> PageScale:
        target_key = (str(uid), str(annotation_type))
        for annotation in self._data_svc.get_all_annotations():
            key = (str(annotation.uid), str(annotation.annotation_type))
            if key == target_key:
                return self._page_scale_for_page_uid(annotation.page_uid)
        return (1.0, 1.0)

    def _capture_takeoff_scales(self, positions: list[tuple]) -> dict[str, PageScale]:
        return {
            str(uid): self._takeoff_scale_for_uid(str(uid))
            for uid, _position in positions
        }

    def _capture_annotation_scales(
        self, positions: list[tuple]
    ) -> dict[tuple[str, str], PageScale]:
        return {
            (str(uid), str(annotation_type)): self._annotation_scale_for_key(
                str(uid), str(annotation_type)
            )
            for uid, annotation_type, _position in positions
        }

    def _capture_item_page_scales(self, items: list) -> dict[str, PageScale]:
        return {
            str(item.page_uid): self._page_scale_for_page_uid(item.page_uid)
            for item in items
        }

    def _capture_takeoff_spec_scales(
        self, specs: list[InsertTakeoffSpec]
    ) -> dict[str, PageScale]:
        return self._capture_item_page_scales(specs)

    def _capture_annotation_spec_scales(
        self, specs: list[InsertAnnotationSpec]
    ) -> dict[str, PageScale]:
        return self._capture_item_page_scales(specs)

    def _capture_saved_annotation_scales(
        self, annotations: list
    ) -> dict[str, PageScale]:
        return self._capture_item_page_scales(annotations)

    def _positions_for_current_takeoff_scales(
        self, positions: list[tuple], captured_scales: dict[str, PageScale]
    ) -> list[tuple]:
        scaled = []
        for uid, position in positions:
            uid_key = str(uid)
            scaled.append(
                (
                    uid,
                    rescale_position_between_page_scales(
                        position,
                        captured_scales.get(uid_key),
                        self._replay_takeoff_scale(uid_key),
                    ),
                )
            )
        return scaled

    def _takeoff_history_positions(self, positions, targets, scales):
        return self._positions_for_current_takeoff_scales(
            self._property_history_updates(positions, targets),
            {
                target.uid: scales[key]
                for key, target in targets.items()
                if key in scales
            },
        )

    def _positions_for_current_annotation_scales(
        self,
        positions: list[tuple],
        captured_scales: dict[tuple[str, str], PageScale],
    ) -> list[tuple]:
        scaled = []
        for uid, annotation_type, position in positions:
            key = (str(uid), str(annotation_type))
            scaled.append(
                (
                    uid,
                    annotation_type,
                    rescale_annotation_position_between_page_scales(
                        annotation_type,
                        position,
                        captured_scales.get(key),
                        self._replay_annotation_scale(*key),
                    ),
                )
            )
        return scaled

    def _takeoff_specs_for_current_scales(
        self,
        specs: list[InsertTakeoffSpec],
        captured_scales: dict[str, PageScale],
    ) -> list[InsertTakeoffSpec]:
        return [
            replace(
                spec,
                position=rescale_position_between_page_scales(
                    spec.position,
                    captured_scales.get(str(spec.page_uid)),
                    self._replay_page_scale(spec.page_uid),
                ),
            )
            for spec in specs
        ]

    def _annotation_specs_for_current_scales(
        self,
        specs: list[InsertAnnotationSpec],
        captured_scales: dict[str, PageScale],
    ) -> list[InsertAnnotationSpec]:
        return [
            replace(
                spec,
                position=rescale_annotation_position_between_page_scales(
                    spec.annotation_type,
                    spec.position,
                    captured_scales.get(str(spec.page_uid)),
                    self._replay_page_scale(spec.page_uid),
                ),
            )
            for spec in specs
        ]

    def _saved_annotations_for_current_scales(
        self,
        annotations: list,
        captured_scales: dict[str, PageScale],
    ) -> list:
        return [
            replace(
                annotation,
                position=rescale_annotation_position_between_page_scales(
                    annotation.annotation_type,
                    annotation.position,
                    captured_scales.get(str(annotation.page_uid)),
                    self._replay_page_scale(annotation.page_uid),
                ),
            )
            for annotation in annotations
        ]

    def _delete_takeoffs_fast(self, db_path: str, takeoff_uids: list[str]) -> bool:
        if not takeoff_uids:
            return True
        condition_uids = self._data_svc.get_condition_uids_for_takeoffs(takeoff_uids)
        if not self._write_svc.delete_takeoffs(
            db_path, takeoff_uids, publish_database_refreshed_after_write=False
        ):
            return False
        page_uids = self._data_svc.remove_takeoffs(takeoff_uids)
        self._publish_takeoffs_changed_for_pages(
            page_uids, list(takeoff_uids), condition_uids=condition_uids
        )
        return True

    def _insert_takeoffs_fast(
        self, bid_ref, specs: list[InsertTakeoffSpec]
    ) -> list[str]:
        new_uids = self._write_svc.insert_takeoffs(
            bid_ref.file_path,
            bid_ref.bid_uid,
            specs,
            publish_database_refreshed_after_write=False,
        )
        if not new_uids:
            return []
        self._add_inserted_takeoffs_to_model(new_uids, specs)
        page_uids = []
        for spec in specs:
            if spec.page_uid not in page_uids:
                page_uids.append(spec.page_uid)
        self._publish_takeoffs_changed_for_pages(page_uids, list(new_uids))
        return new_uids

    def _same_bid_takeoff_extras_allow_fast_refresh(self, extras: dict) -> bool:
        return set(extras).issubset(_SAME_BID_FAST_TAKEOFF_EXTRA_COLUMNS)

    def _takeoff_specs_allow_fast_refresh(self, specs: list[InsertTakeoffSpec]) -> bool:
        return all(
            self._same_bid_takeoff_extras_allow_fast_refresh(spec.raw_extras)
            for spec in specs
        )

    def _default_takeoff_label_extras(self) -> dict:
        config = self._ui_state.config_model.snapshot()
        area = resolve_font_definition(config.default_area_label_font)
        style = resolve_font_definition(config.default_style_label_font)
        return {
            "FontName": area.family,
            "FontColor": hex_color_to_int(config.default_area_label_color),
            "FontSize": area.point_size,
            "FontBold": area.weight == _BOLD_FONT_WEIGHT,
            "FontItalic": area.italic,
            "FontUnderline": area.underline,
            "NameFontName": style.family,
            "NameFontColor": hex_color_to_int(config.default_style_label_color),
            "NameFontSize": style.point_size,
            "NameFontBold": style.weight == _BOLD_FONT_WEIGHT,
            "NameFontItalic": style.italic,
            "NameFontUnderline": style.underline,
        }

    def _takeoffs_allow_fast_delete(
        self, takeoffs: list[Takeoff], saved_takeoff_extras: dict
    ) -> bool:
        deleting_uids = {str(takeoff.uid) for takeoff in takeoffs}
        for takeoff in takeoffs:
            parent_uid = str(takeoff.parent_uid or "0")
            if parent_uid not in ("0", "") and parent_uid in deleting_uids:
                return False
            extras = saved_takeoff_extras.get(takeoff.uid, {})
            if not self._same_bid_takeoff_extras_allow_fast_refresh(extras):
                return False
        return True

    @_reloads_after_a_failed_commit()
    def on_assign_to_area(self, uids: list) -> None:
        if not self._is_allowed(Feature.ASSIGN_AREA):
            return
        db_path = self._data_svc.get_current_bid_file_path()
        takeoff_uids = self._takeoff_uids_only(uids)
        if not db_path or not takeoff_uids:
            return
        area_uid = self._settings_bar.get_current_area_uid()
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            return
        takeoffs = [self._command_takeoff(uid) for uid in takeoff_uids]
        page_uids = tuple(
            dict.fromkeys(
                str(takeoff.page_uid)
                for takeoff in takeoffs
                if takeoff is not None and takeoff.page_uid
            )
        )
        old_updates = [
            (str(takeoff.uid), str(takeoff.area_uid or ""))
            for takeoff in takeoffs
            if takeoff is not None
        ]
        new_updates = [(uid, area_uid) for uid in takeoff_uids]
        dependencies = tuple(
            sorted(
                {
                    ResourceRef("area", str(value), int(bid_ref.bid_uid))
                    for value in {
                        area_uid,
                        *(
                            takeoff.area_uid
                            for takeoff in takeoffs
                            if takeoff is not None
                        ),
                    }
                    if value
                }
            )
        )
        if self._uses_sql_mutation_queue(db_path):
            self._queue_sql_plan_properties(
                bid_ref,
                "takeoff_area",
                new_updates,
                old_updates=old_updates,
                plan_uids=set(takeoff_uids),
                takeoff_uids=set(takeoff_uids),
                page_uids=page_uids,
                dependency_resources=dependencies,
            )
            return
        if not self._execute_local_plan_properties(
            bid_ref,
            "takeoff_area",
            new_updates,
            dependency_resources=dependencies,
        ):
            self._tell_refused_local_save(db_path, new_updates)
            return
        if old_updates:
            self._push_local_property_history(
                bid_ref, "takeoff_area", old_updates, new_updates, dependencies
            )

    @_reloads_after_a_failed_commit()
    def on_reassign_condition(self, uids: list, condition_uid: str) -> None:
        if not self._is_allowed(Feature.EDIT_PLAN_ITEMS):
            return
        db_path = self._data_svc.get_current_bid_file_path()
        takeoff_uids = []
        takeoffs = []
        for uid in dict.fromkeys(str(uid) for uid in uids):
            takeoff = self._command_takeoff(uid)
            if takeoff is None:
                continue
            takeoff_uids.append(uid)
            takeoffs.append(takeoff)
        all_takeoffs = self._data_svc.get_all_takeoffs()
        conditions = self._data_svc.get_bid_conditions()
        descendants = expand_takeoff_uids_with_descendants(
            (
                takeoff
                for takeoff in all_takeoffs
                if (condition := conditions.get(takeoff.condition_uid)) is not None
                and condition.is_area
            ),
            takeoff_uids,
        ) - set(takeoff_uids)
        for takeoff in all_takeoffs:
            if str(takeoff.uid) in descendants:
                takeoff_uids.append(str(takeoff.uid))
                takeoffs.append(takeoff)
        if (
            not db_path
            or not takeoff_uids
            or not takeoffs_can_reassign_to_condition(
                takeoffs, conditions, str(condition_uid)
            )
        ):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            return
        page_uids = tuple(
            dict.fromkeys(
                str(takeoff.page_uid) for takeoff in takeoffs if takeoff.page_uid
            )
        )
        old_updates = [
            (str(takeoff.uid), str(takeoff.condition_uid)) for takeoff in takeoffs
        ]
        new_updates = [(uid, str(condition_uid)) for uid in takeoff_uids]
        condition_dependencies = tuple(
            sorted(
                {
                    self._condition_resource(bid_ref, value)
                    for value in {
                        str(condition_uid),
                        *(str(takeoff.condition_uid) for takeoff in takeoffs),
                    }
                    if value
                }
            )
        )
        if self._uses_sql_mutation_queue(db_path):
            self._queue_sql_plan_properties(
                bid_ref,
                "takeoff_condition",
                new_updates,
                old_updates=old_updates,
                plan_uids=set(takeoff_uids),
                takeoff_uids=set(takeoff_uids),
                page_uids=page_uids,
                dependency_resources=condition_dependencies,
            )
            return
        if not self._execute_local_plan_properties(
            bid_ref,
            "takeoff_condition",
            new_updates,
            dependency_resources=condition_dependencies,
        ):
            self._tell_refused_local_save(db_path, new_updates)
            return
        self.record_local_condition_reassignment(bid_ref, old_updates, new_updates)

    def can_reassign_takeoffs(self, uids: set[str]) -> bool:
        return bool(
            self._is_allowed(Feature.EDIT_PLAN_ITEMS)
            and not uids.intersection(self._plan_view.get_pending_mutation_uids())
            and all(self._command_takeoff(uid) is not None for uid in uids)
        )

    def record_local_condition_reassignment(
        self, bid_ref, old_updates, new_updates
    ) -> None:
        dependencies = tuple(
            sorted(
                {
                    self._condition_resource(bid_ref, str(condition_uid))
                    for _uid, condition_uid in (*old_updates, *new_updates)
                }
            )
        )
        if old_updates:
            self._push_local_property_history(
                bid_ref, "takeoff_condition", old_updates, new_updates, dependencies
            )

    @_reloads_after_a_failed_commit()
    def on_set_negative(self, uids: list, is_negative: bool) -> None:
        if not self._is_allowed(Feature.EDIT_PLAN_ITEMS):
            return
        db_path = self._data_svc.get_current_bid_file_path()
        takeoff_uids = self._takeoff_uids_only(uids)
        if not db_path or not takeoff_uids:
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            return
        takeoffs = [self._command_takeoff(uid) for uid in takeoff_uids]
        page_uids = tuple(
            dict.fromkeys(
                str(takeoff.page_uid)
                for takeoff in takeoffs
                if takeoff is not None and takeoff.page_uid
            )
        )
        old_updates = [
            (str(takeoff.uid), bool(takeoff.is_negative))
            for takeoff in takeoffs
            if takeoff is not None
        ]
        new_updates = [(uid, bool(is_negative)) for uid in takeoff_uids]
        if self._uses_sql_mutation_queue(db_path):
            self._queue_sql_plan_properties(
                bid_ref,
                "takeoff_negative",
                new_updates,
                old_updates=old_updates,
                plan_uids=set(takeoff_uids),
                takeoff_uids=set(takeoff_uids),
                page_uids=page_uids,
            )
            return
        if not self._execute_local_plan_properties(
            bid_ref,
            "takeoff_negative",
            new_updates,
        ):
            self._tell_refused_local_save(db_path, new_updates)
            return
        if old_updates:
            self._push_local_property_history(
                bid_ref, "takeoff_negative", old_updates, new_updates, ()
            )

    @_reloads_after_a_failed_commit()
    def on_set_curved(self, uids: list, make_curved: bool) -> None:
        if not self._is_allowed(Feature.EDIT_PLAN_ITEMS):
            return
        db_path = self._data_svc.get_current_bid_file_path()
        takeoff_uids = self._takeoff_uids_only(uids)
        if not db_path or not takeoff_uids:
            return
        cs = self._plan_view.get_coordinate_system()
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            return
        new_updates = []
        old_updates = []
        page_uids = []
        for uid in takeoff_uids:
            takeoff = self._command_takeoff(uid)
            if not takeoff:
                continue
            pos = cs.parse_position(takeoff.position)
            if not pos or len(pos) < _LINE_POSITION_LENGTH:
                continue
            old_updates.append((str(uid), list(pos), int(takeoff.curve)))
            if make_curved:
                x1, y1, x2, y2 = pos[:4]
                cx = (x1 + x2) / 2.0
                cy = (y1 + y2) / 2.0
                next_position = [x1, y1, x2, y2, cx, cy, 0.0]
                next_curve = Takeoff.CURVE_ENABLED
            else:
                next_position = list(pos[:4])
                next_curve = Takeoff.CURVE_DISABLED
            new_updates.append((str(uid), next_position, next_curve))
            if takeoff.page_uid not in page_uids:
                page_uids.append(str(takeoff.page_uid))
        new_updates = self._curve_updates_at_project_scale(new_updates)
        old_updates = self._curve_updates_at_project_scale(old_updates)
        if self._uses_sql_mutation_queue(db_path):
            if new_updates:
                self._queue_sql_plan_properties(
                    bid_ref,
                    "takeoff_curve",
                    new_updates,
                    old_updates=old_updates,
                    plan_uids={str(update[0]) for update in new_updates},
                    takeoff_uids={str(update[0]) for update in new_updates},
                    page_uids=tuple(page_uids),
                )
            return
        if not new_updates:
            return
        if not self._execute_local_plan_properties(
            bid_ref,
            "takeoff_curve",
            new_updates,
        ):
            self._tell_refused_local_save(db_path, new_updates)
            return
        self._push_local_property_history(
            bid_ref, "takeoff_curve", old_updates, new_updates, ()
        )

    @_reloads_after_a_failed_commit(
        lambda handler, takeoff_changes, ann_changes: handler._restore_geometry_preview(
            takeoff_changes, ann_changes, []
        )
    )
    def on_positions_flushed(self, takeoff_changes: list, ann_changes: list) -> None:
        if (takeoff_changes or ann_changes) and not self._is_allowed(
            Feature.EDIT_PLAN_ITEMS
        ):
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            return
        db_path = self._data_svc.get_current_bid_file_path()
        if not db_path or (not takeoff_changes and not ann_changes):
            return
        if any(
            is_queued_takeoff_preview_uid(str(uid))
            for uid, _old, _new in takeoff_changes
        ):
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            return
        if self._uses_sql_mutation_queue(db_path):
            self._queue_sql_plan_geometry(
                bid_ref,
                takeoff_changes=takeoff_changes,
                annotation_changes=ann_changes,
            )
            return
        t_old, t_new, a_old, a_new = self._local_position_updates(
            takeoff_changes, ann_changes
        )
        takeoff_scales = self._capture_takeoff_scales(t_old or t_new)
        annotation_scales = self._capture_annotation_scales(a_old or a_new)
        if not self._execute_local_plan_geometry(
            bid_ref,
            takeoff_positions=t_new,
            annotation_positions=a_new,
        ):
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            self._tell_refused_local_save(db_path, [*takeoff_changes, *ann_changes])
            return
        if not (t_old or a_old):
            return
        annotation_targets = self._annotation_history_targets(bid_ref, a_old or a_new)
        takeoff_targets = self._property_history_targets(
            bid_ref, "takeoff_geometry", t_old
        )

        def _undo_move():
            return self._execute_local_plan_geometry(
                bid_ref,
                takeoff_positions=self._takeoff_history_positions(
                    t_old, takeoff_targets, takeoff_scales
                ),
                annotation_positions=self._annotation_history_positions(
                    a_old,
                    annotation_targets,
                    annotation_scales,
                ),
            )

        def _redo_move():
            return self._execute_local_plan_geometry(
                bid_ref,
                takeoff_positions=self._takeoff_history_positions(
                    t_new, takeoff_targets, takeoff_scales
                ),
                annotation_positions=self._annotation_history_positions(
                    a_new,
                    annotation_targets,
                    annotation_scales,
                ),
            )

        self._push_local_history(
            bid_ref,
            _undo_move,
            _redo_move,
            takeoff_targets=tuple(takeoff_targets.values()),
            annotation_targets=tuple(annotation_targets.values()),
        )

    @_reloads_after_a_failed_commit(
        lambda handler, changes: handler._plan_view.restore_annotation_text_properties(
            changes
        )
    )
    def on_annotation_text_properties_flushed(self, changes: list) -> None:
        if not self._is_allowed(Feature.EDIT_ANNOTATION_TEXT):
            if changes:
                self._plan_view.restore_annotation_text_properties(changes)
            return
        db_path = self._data_svc.get_current_bid_file_path()
        if not db_path or not changes:
            return
        if renames_named_view_to_blank(changes):
            self._plan_view.restore_annotation_text_properties(changes)
            show_blank_named_view_name(self._plan_view)
            return
        new_updates = [
            (uid, ann_type, dict(new_props))
            for uid, ann_type, _old_props, new_props in changes
        ]
        if refuse_unstorable_annotation_text(
            self._plan_view,
            (
                (annotation_type, properties)
                for _uid, annotation_type, properties in new_updates
            ),
        ):
            self._plan_view.restore_annotation_text_properties(changes)
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if bid_ref and self._uses_sql_mutation_queue(db_path):
            identities = {
                (str(uid), str(annotation_type))
                for uid, annotation_type, _properties in new_updates
            }
            plan_uids = set(
                self._plan_view.find_annotation_keys_by_uid_type(identities)
            )
            annotations = [
                self._plan_view.get_annotation(uid) for uid in sorted(plan_uids)
            ]
            page_uids = tuple(
                dict.fromkeys(
                    str(annotation.page_uid)
                    for annotation in annotations
                    if annotation is not None and annotation.page_uid
                )
            )
            self._queue_sql_plan_properties(
                bid_ref,
                "annotation_text",
                new_updates,
                old_updates=[
                    (uid, ann_type, dict(old_props))
                    for uid, ann_type, old_props, _new_props in changes
                    if old_props is not None
                ],
                plan_uids=plan_uids,
                annotation_identities=identities,
                page_uids=page_uids,
                restore=PlanChangeRestore(
                    self._plan_view.restore_annotation_text_properties, changes
                ),
            )
            return
        success = self._save_annotation_text_properties_fast(db_path, new_updates)
        if not success:
            self._plan_view.restore_annotation_text_properties(changes)
            self._tell_refused_local_save(db_path, changes)
            return
        old_updates = [
            (uid, ann_type, dict(old_props))
            for uid, ann_type, old_props, _new_props in changes
            if old_props
        ]
        if not old_updates:
            return

        def _undo_text_properties():
            return self._save_annotation_text_properties_fast(
                db_path, self._annotation_history_updates(old_updates, targets)
            )

        def _redo_text_properties():
            return self._save_annotation_text_properties_fast(
                db_path, self._annotation_history_updates(new_updates, targets)
            )

        targets = self._annotation_history_targets(bid_ref, old_updates)
        self._push_local_history(
            bid_ref,
            _undo_text_properties,
            _redo_text_properties,
            stores_positions=False,
            annotation_targets=tuple(targets.values()),
        )

    @_reloads_after_a_failed_commit(
        lambda handler, changes: handler._plan_view.restore_annotation_styles(changes)
    )
    def on_annotation_styles_flushed(self, changes: list) -> None:
        if not self._is_allowed(Feature.EDIT_PLAN_ITEMS):
            if changes:
                self._plan_view.restore_annotation_styles(changes)
            return
        db_path = self._data_svc.get_current_bid_file_path()
        if not db_path or not changes:
            return
        new_updates = [
            (uid, ann_type, dict(new_style))
            for uid, ann_type, _old_style, new_style in changes
        ]
        bid_ref = self._ui_state.get_selected_bid_ref()
        if bid_ref and self._uses_sql_mutation_queue(db_path):
            identities = {
                (str(uid), str(annotation_type))
                for uid, annotation_type, _properties in new_updates
            }
            plan_uids = set(
                self._plan_view.find_annotation_keys_by_uid_type(identities)
            )
            annotations = [
                self._plan_view.get_annotation(uid) for uid in sorted(plan_uids)
            ]
            page_uids = tuple(
                dict.fromkeys(
                    str(annotation.page_uid)
                    for annotation in annotations
                    if annotation is not None and annotation.page_uid
                )
            )
            self._queue_sql_plan_properties(
                bid_ref,
                "annotation_style",
                new_updates,
                old_updates=[
                    (uid, ann_type, dict(old_style))
                    for uid, ann_type, old_style, _new_style in changes
                    if old_style is not None
                ],
                plan_uids=plan_uids,
                annotation_identities=identities,
                page_uids=page_uids,
                restore=PlanChangeRestore(
                    self._plan_view.restore_annotation_styles, changes
                ),
            )
            return
        success = self._save_annotation_styles_fast(db_path, new_updates)
        if not success:
            self._plan_view.restore_annotation_styles(changes)
            self._tell_refused_local_save(db_path, changes)
            return
        old_updates = [
            (uid, ann_type, dict(old_style))
            for uid, ann_type, old_style, _new_style in changes
            if old_style
        ]
        if not old_updates:
            return

        def _undo_styles():
            return self._save_annotation_styles_fast(
                db_path, self._annotation_history_updates(old_updates, targets)
            )

        def _redo_styles():
            return self._save_annotation_styles_fast(
                db_path, self._annotation_history_updates(new_updates, targets)
            )

        targets = self._annotation_history_targets(bid_ref, old_updates)
        self._push_local_history(
            bid_ref,
            _undo_styles,
            _redo_styles,
            stores_positions=False,
            annotation_targets=tuple(targets.values()),
        )

    @_reloads_after_a_failed_commit(
        lambda handler, changes: handler._restore_geometry_preview([], [], changes)
    )
    def on_rotations_flushed(self, rotation_changes: list) -> None:
        if not self._is_allowed(Feature.EDIT_PLAN_ITEMS):
            if rotation_changes:
                self._plan_view.restore_flushed_rotations(rotation_changes)
            return
        db_path = self._data_svc.get_current_bid_file_path()
        if not db_path or not rotation_changes:
            return
        if any(
            is_queued_takeoff_preview_uid(str(uid))
            for uid, _old, _new in rotation_changes
        ):
            self._plan_view.restore_flushed_rotations(rotation_changes)
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if bid_ref and self._uses_sql_mutation_queue(db_path):
            self._queue_sql_plan_geometry(
                bid_ref,
                rotation_changes=rotation_changes,
            )
            return
        new_rotations = [(uid, new_rot) for uid, _old, new_rot in rotation_changes]
        if not self._save_takeoff_rotations_fast(db_path, new_rotations):
            self._plan_view.restore_flushed_rotations(rotation_changes)
            self._tell_refused_local_save(db_path, rotation_changes)
            return
        r_old = [(uid, old) for uid, old, _ in rotation_changes if old is not None]
        r_new = [(uid, new) for uid, _, new in rotation_changes]
        if not r_old:
            return
        takeoff_targets = self._property_history_targets(
            bid_ref, "takeoff_rotation", r_old
        )

        def _undo_rotate():
            return self._save_takeoff_rotations_fast(
                db_path, self._property_history_updates(r_old, takeoff_targets)
            )

        def _redo_rotate():
            return self._save_takeoff_rotations_fast(
                db_path, self._property_history_updates(r_new, takeoff_targets)
            )

        self._push_local_history(
            bid_ref,
            _undo_rotate,
            _redo_rotate,
            stores_positions=False,
            takeoff_targets=tuple(takeoff_targets.values()),
        )

    @_reloads_after_a_failed_commit(
        lambda handler, *changes: handler._restore_geometry_preview(*changes)
    )
    def on_group_rotation_flushed(
        self, takeoff_changes: list, ann_changes: list, rotation_changes: list
    ) -> None:
        if (
            takeoff_changes or ann_changes or rotation_changes
        ) and not self._is_allowed(Feature.EDIT_PLAN_ITEMS):
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            self._plan_view.restore_flushed_rotations(rotation_changes)
            return
        db_path = self._data_svc.get_current_bid_file_path()
        if not db_path:
            return
        if any(
            is_queued_takeoff_preview_uid(str(uid))
            for uid, _old, _new in takeoff_changes
        ) or any(
            is_queued_takeoff_preview_uid(str(uid))
            for uid, _old, _new in rotation_changes
        ):
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            self._plan_view.restore_flushed_rotations(rotation_changes)
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            self._plan_view.restore_flushed_rotations(rotation_changes)
            return
        if self._uses_sql_mutation_queue(db_path):
            self._queue_sql_plan_geometry(
                bid_ref,
                takeoff_changes=takeoff_changes,
                annotation_changes=ann_changes,
                rotation_changes=rotation_changes,
            )
            return
        t_old, t_new, a_old, a_new = self._local_position_updates(
            takeoff_changes, ann_changes
        )
        r_new = [(uid, new) for uid, _, new in rotation_changes]
        r_old = [(uid, old) for uid, old, _ in rotation_changes if old is not None]
        takeoff_scales = self._capture_takeoff_scales(t_old or t_new)
        annotation_scales = self._capture_annotation_scales(a_old or a_new)
        if not self._execute_local_plan_geometry(
            bid_ref,
            takeoff_positions=t_new,
            takeoff_rotations=r_new,
            annotation_positions=a_new,
        ):
            self._plan_view.restore_flushed_positions(takeoff_changes, ann_changes)
            self._plan_view.restore_flushed_rotations(rotation_changes)
            self._tell_refused_local_save(
                db_path, [*takeoff_changes, *ann_changes, *rotation_changes]
            )
            return
        annotation_targets = self._annotation_history_targets(bid_ref, a_old or a_new)
        takeoff_targets = self._property_history_targets(
            bid_ref, "takeoff_geometry", t_old + r_old
        )

        def _undo_group():
            return self._execute_local_plan_geometry(
                bid_ref,
                takeoff_positions=self._takeoff_history_positions(
                    t_old, takeoff_targets, takeoff_scales
                ),
                takeoff_rotations=self._property_history_updates(
                    r_old, takeoff_targets
                ),
                annotation_positions=self._annotation_history_positions(
                    a_old, annotation_targets, annotation_scales
                ),
            )

        def _redo_group():
            return self._execute_local_plan_geometry(
                bid_ref,
                takeoff_positions=self._takeoff_history_positions(
                    t_new, takeoff_targets, takeoff_scales
                ),
                takeoff_rotations=self._property_history_updates(
                    r_new, takeoff_targets
                ),
                annotation_positions=self._annotation_history_positions(
                    a_new, annotation_targets, annotation_scales
                ),
            )

        if t_old or a_old or r_old:
            self._push_local_history(
                bid_ref,
                _undo_group,
                _redo_group,
                takeoff_targets=tuple(takeoff_targets.values()),
                annotation_targets=tuple(annotation_targets.values()),
            )

    @_reloads_after_a_failed_commit()
    def on_takeoff_created(
        self, condition_uid: str, position: list, page_uid: str
    ) -> None:
        if not self._is_allowed(Feature.PLACE_PLAN_ITEMS):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref or not condition_uid or not page_uid:
            return
        if not self._is_condition_placeable(condition_uid):
            return
        area_uid = self._settings_bar.get_current_area_uid()
        place_uids = self._ui_state.place_condition_uids
        target_uids = self._target_place_condition_uids(condition_uid, place_uids)
        label_extras = self._default_takeoff_label_extras()
        if len(target_uids) > 1:
            specs = [
                InsertTakeoffSpec(
                    condition_uid=cuid,
                    page_uid=page_uid,
                    area_uid=area_uid,
                    position=position,
                    raw_extras=dict(label_extras),
                )
                for cuid in target_uids
            ]
        else:
            condition = self._data_svc.get_bid_conditions().get(condition_uid)
            curve = Takeoff.CURVE_DISABLED
            if (
                condition is not None
                and condition.is_linear
                and condition.is_curved_segment
                and len(position) >= _CURVED_POSITION_LENGTH
            ):
                curve = Takeoff.CURVE_ENABLED
            specs = [
                InsertTakeoffSpec(
                    condition_uid=condition_uid,
                    page_uid=page_uid,
                    area_uid=area_uid,
                    position=position,
                    curve=curve,
                    raw_extras=label_extras,
                )
            ]
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            self._queue_takeoff_placement(bid_ref, specs)
            return
        self._insert_takeoffs_with_undo(bid_ref, specs, fast_refresh=True)

    def _queue_takeoff_placement(self, bid_ref, specs: list[InsertTakeoffSpec]) -> None:
        with self.sql_edit_preparation(bid_ref.file_path) as preparation:
            specs = list(self._drawn_specs_at_project_scale(specs))
            operation_id = str(uuid.uuid4())
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            pending_uids = tuple(
                queued_takeoff_preview_uid(operation_id, index)
                for index in range(len(specs))
            )
            preview = (
                self._takeoff_spec_page_uids(specs),
                list(pending_uids),
                [str(spec.condition_uid) for spec in specs],
            )
            self._pending_takeoff_placements[operation_id] = _PendingTakeoffPlacement(
                database_id=bid_ref.file_path,
                bid_uid=bid_ref.bid_uid,
                pending_uids=pending_uids,
                specs=tuple(specs),
                page_identities=self._capture_page_identities(tuple(preview[0])),
                page_scales=self._capture_takeoff_spec_scales(specs),
                selection_revision=self._plan_view.begin_deferred_selection(),
                tool_revision=self._plan_view.tool_revision,
                runtime_generation=None,
                history_token=history_token,
            )
            preparation.on_failure(
                lambda: self._publish_takeoffs_changed_for_pages(*preview)
            )
            preparation.on_failure(lambda: self._data_svc.remove_takeoffs(pending_uids))
            preparation.on_failure(
                lambda: self._pending_takeoff_placements.pop(operation_id, None)
            )
            self._add_inserted_takeoffs_to_model(
                list(pending_uids), specs, transient=True
            )
            self._mark_plan_items_pending(
                preparation, bid_ref, set(pending_uids), set(pending_uids)
            )
            self._publish_takeoffs_changed_for_pages(*preview)
        if preparation.failed:
            return
        handler_reference = weakref.ref(self)

        def complete(result: QueuedMutationResult) -> None:
            handler = handler_reference()
            if handler is not None:
                handler._complete_queued_takeoff_placement(result)

        try:
            runtime_generation = self._write_svc.queue_takeoff_placement(
                bid_ref.file_path,
                bid_ref.bid_uid,
                specs,
                operation_id,
                complete,
            )
        except Exception:
            preparation.release()
            raise
        if operation_id in self._pending_takeoff_placements:
            self._pending_takeoff_placements[operation_id] = replace(
                self._pending_takeoff_placements[operation_id],
                runtime_generation=runtime_generation,
            )

    def _deselect_rejected_placement(self, pending_uids) -> None:
        selected = set(self._plan_view.get_selected_uids())
        stale = selected & set(pending_uids)
        if stale:
            self._plan_view.set_selected_uids(selected - stale)

    def _notify_rejected_placement(
        self, result: QueuedMutationResult, pending: _PendingTakeoffPlacement
    ) -> None:
        reason = (
            result.message
            or (result.conflict.reason if result.conflict is not None else "")
            or PROJECT_WRITE_SERVICE_MESSAGE_THE_DATABASE_REJECTED_THE_PLACEMENT
        )
        logger.info(
            "SQL takeoff placement failed (%s, %d takeoffs): %s",
            result.outcome_status.value,
            len(pending.specs),
            reason,
        )
        takeoff_count = len(set(pending.pending_uids) - pending.deleted_pending_uids)
        if not takeoff_count:
            return
        if takeoff_count == 1:
            message = PLAN_VIEW_ACTION_HANDLER_MESSAGE_ONE_TAKEOFF_WAS_NOT_PLACED
        else:
            message = PLAN_VIEW_ACTION_HANDLER_MESSAGE_TAKEOFFS_WERE_NOT_PLACED.format(
                takeoff_count=takeoff_count
            )
        self._event_bus.publish(
            AppEvents.STATUS_NOTICE,
            message=message,
            unsaved_change=bool(lost_edit_message(result)),
        )

    def _complete_queued_takeoff_placement(self, result: QueuedMutationResult) -> None:
        if self._sql_completion_was_applied(result):
            return
        pending = self._pending_takeoff_placements.get(result.operation_id)
        if pending is None:
            return
        if result.outcome_status in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }:
            return
        completion_matches = result.database_id == pending.database_id and (
            pending.runtime_generation is None
            or result.runtime_generation == pending.runtime_generation
        )
        if not completion_matches:
            return
        self._pending_takeoff_placements.pop(result.operation_id, None)
        committed = result.outcome_status == MutationOutcomeStatus.COMMITTED

        def clear_preview() -> None:
            self._set_plan_items_pending(
                BidRef(pending.database_id, pending.bid_uid),
                set(pending.pending_uids),
                set(pending.pending_uids),
                False,
            )

        self._data_svc.remove_takeoffs(pending.pending_uids)
        run_every_step(logger, (clear_preview,))
        page_uids = self._takeoff_spec_page_uids(list(pending.specs))
        condition_uids = [str(spec.condition_uid) for spec in pending.specs]
        bid_ref = self._ui_state.get_selected_bid_ref()
        originating_model_is_current = bool(
            bid_ref is not None
            and bid_ref.file_path == pending.database_id
            and bid_ref.bid_uid == pending.bid_uid
            and self._page_identities_are_current(
                tuple(page_uids), pending.page_identities
            )
        )
        if not committed:
            self._finish_uncommitted_takeoff_placement(
                result,
                pending,
                page_uids,
                condition_uids,
                originating_model_is_current=originating_model_is_current,
            )
            return
        new_uids = list(result.created_resource_ids)
        if len(new_uids) != len(pending.specs):
            if originating_model_is_current:
                self._publish_takeoffs_changed_for_pages(
                    page_uids,
                    list(pending.pending_uids),
                    condition_uids,
                )
            logger.error(
                PLAN_VIEW_ACTION_HANDLER_LOG_SQL_TAKEOFF_PLACEMENT_RETURNED_IDENTITIES_FOR.format(
                    new_uid_count=len(new_uids), spec_count=len(pending.specs)
                )
            )
            self._undo_svc.finish_forward_mutation(pending.history_token)
            return
        deleted_created_uids = [
            uid
            for uid, pending_uid in zip(new_uids, pending.pending_uids, strict=False)
            if pending_uid in pending.deleted_pending_uids
        ]
        deleted_specs = [
            spec
            for spec, pending_uid in zip(
                pending.specs, pending.pending_uids, strict=False
            )
            if pending_uid in pending.deleted_pending_uids
        ]
        if deleted_created_uids:
            try:
                self._queue_cancelled_takeoff_placement_delete(
                    pending,
                    deleted_created_uids,
                    deleted_specs,
                )
            except Exception:
                self._undo_svc.finish_forward_mutation(pending.history_token)
                raise
        retained = [
            (uid, spec)
            for uid, spec, pending_uid in zip(
                new_uids,
                pending.specs,
                pending.pending_uids,
                strict=False,
            )
            if pending_uid not in pending.deleted_pending_uids
        ]
        bid_ref = self._ui_state.get_selected_bid_ref()
        if (
            bid_ref is None
            or bid_ref.file_path != pending.database_id
            or bid_ref.bid_uid != pending.bid_uid
        ):
            self._mark_sql_completion_applied(result)
            self._undo_svc.finish_forward_mutation(pending.history_token)
            return
        if not self._page_identities_are_current(
            tuple(page_uids),
            pending.page_identities,
        ):
            self._mark_sql_completion_applied(result)
            self._undo_svc.finish_forward_mutation(pending.history_token)
            return
        missing_uids = [
            uid for uid in new_uids if self._data_svc.get_takeoff(uid) is None
        ]
        if missing_uids:
            self._undo_svc.finish_forward_mutation(pending.history_token)
            raise committed_takeoff_placement_completed_before_authoritative()
        current_page_uid = str(
            self._plan_view.current_page_uid or self._ui_state.active_page_uid or ""
        )
        selected_uids = {
            uid for uid, spec in retained if str(spec.page_uid) == current_page_uid
        }
        if (
            selected_uids
            and self._plan_context_is_current(
                bid_ref, tuple(page_uids), pending.page_identities
            )
            and self._plan_view.selection_revision == pending.selection_revision
            and self._plan_view.tool_revision == pending.tool_revision
        ):
            self._plan_view.set_selected_uids(selected_uids)
        if retained and self._undo_svc.is_forward_mutation_current(
            pending.history_token
        ):
            self._push_sql_takeoff_placement_history(
                bid_ref,
                [spec for _uid, spec in retained],
                [uid for uid, _spec in retained],
                captured_scales=pending.page_scales,
            )
            self._undo_svc.bind_latest_history_to_forward_mutation(
                pending.history_token
            )
        self._mark_sql_completion_applied(result)
        self._undo_svc.finish_forward_mutation(pending.history_token)

    def _finish_uncommitted_takeoff_placement(
        self,
        result: QueuedMutationResult,
        pending,
        page_uids,
        condition_uids: list[str],
        *,
        originating_model_is_current: bool,
    ) -> None:
        if (
            result.outcome_status == MutationOutcomeStatus.CANCELLED_BEFORE_START
            and pending.deleted_pending_uids == frozenset(pending.pending_uids)
        ):
            self._undo_svc.finish_forward_mutation(pending.history_token)
            return
        steps = []
        if originating_model_is_current:
            steps.append(
                lambda: self._publish_takeoffs_changed_for_pages(
                    page_uids, list(pending.pending_uids), condition_uids
                )
            )
        self._settle_refused_edit(
            pending.history_token,
            *steps,
            lambda: self._deselect_rejected_placement(pending.pending_uids),
            lambda: self._tell_refused_placement(result, pending),
        )

    def _tell_refused_placement(
        self, result: QueuedMutationResult, pending: _PendingTakeoffPlacement
    ) -> None:
        if not is_bid_locked_refusal(result):
            self._notify_rejected_placement(result, pending)
        elif set(pending.pending_uids) - pending.deleted_pending_uids:
            self._notify_lost_edit(result, pending.pending_uids)

    def _request_pending_takeoff_deletions(self, uids: list) -> list:
        requested = {str(uid) for uid in uids}
        consumed: set[str] = set()
        for operation_id, pending in tuple(self._pending_takeoff_placements.items()):
            matched = requested.intersection(pending.pending_uids)
            if not matched:
                continue
            consumed.update(matched)
            newly_deleted = matched.difference(pending.deleted_pending_uids)
            if not newly_deleted:
                continue
            deleted = pending.deleted_pending_uids.union(newly_deleted)
            self._pending_takeoff_placements[operation_id] = replace(
                pending,
                deleted_pending_uids=frozenset(deleted),
            )
            self._data_svc.remove_takeoffs(newly_deleted)
            self._set_plan_items_pending(
                BidRef(pending.database_id, pending.bid_uid),
                set(newly_deleted),
                set(newly_deleted),
                False,
            )
            matched_specs = [
                spec
                for pending_uid, spec in zip(
                    pending.pending_uids, pending.specs, strict=False
                )
                if pending_uid in newly_deleted
            ]
            self._publish_takeoffs_changed_for_pages(
                self._takeoff_spec_page_uids(matched_specs),
                sorted(newly_deleted),
                [str(spec.condition_uid) for spec in matched_specs],
            )
            if deleted == set(pending.pending_uids):
                self._write_svc.cancel_queued_sql_mutation(
                    pending.database_id,
                    operation_id,
                )
        return [uid for uid in uids if str(uid) not in consumed]

    def _queue_cancelled_takeoff_placement_delete(
        self,
        pending: _PendingTakeoffPlacement,
        takeoff_uids: list[str],
        specs: list[InsertTakeoffSpec],
    ) -> None:
        with self.sql_edit_preparation(pending.database_id) as preparation:
            takeoff_uid_set = set(takeoff_uids)
            page_uids = tuple(self._takeoff_spec_page_uids(specs))
            dependencies = tuple(
                sorted(
                    {
                        ResourceRef(
                            "condition",
                            str(spec.condition_uid),
                            int(pending.bid_uid),
                        )
                        for spec in specs
                    }
                )
            )
            current_bid = self._ui_state.get_selected_bid_ref()
            project_pending_state = bool(
                current_bid is not None
                and current_bid.file_path == pending.database_id
                and current_bid.bid_uid == pending.bid_uid
            )
            if project_pending_state:
                self._mark_plan_items_pending(
                    preparation,
                    BidRef(pending.database_id, pending.bid_uid),
                    takeoff_uid_set,
                    takeoff_uid_set,
                )
        if preparation.failed:
            return
        handler_ref = weakref.ref(self)

        def complete(result: QueuedMutationResult) -> None:
            handler = handler_ref()
            if handler is None or handler._sql_completion_was_applied(result):
                return
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                clear_marks(handler)
                handler._mark_sql_completion_applied(result)
                return
            run_every_step(
                logger,
                (
                    lambda: clear_marks(handler),
                    lambda: handler._notify_lost_edit(result, takeoff_uids),
                    lambda: restore_selection(handler),
                ),
            )

        def clear_marks(handler) -> None:
            if project_pending_state:
                handler._set_plan_items_pending(
                    BidRef(pending.database_id, pending.bid_uid),
                    takeoff_uid_set,
                    takeoff_uid_set,
                    False,
                )

        def restore_selection(handler) -> None:
            current_bid = handler._ui_state.get_selected_bid_ref()
            if (
                current_bid is not None
                and current_bid.file_path == pending.database_id
                and current_bid.bid_uid == pending.bid_uid
                and handler._plan_view.tool_revision == pending.tool_revision
            ):
                handler._restore_plan_selection_if_current(
                    current_bid,
                    page_uids,
                    takeoff_uid_set,
                    pending.page_identities,
                    selection_revision=pending.selection_revision,
                )

        try:
            self._write_svc.queue_cancelled_placement_cleanup_delete(
                pending.database_id,
                pending.bid_uid,
                takeoff_uids,
                complete,
                page_uids=page_uids,
                dependency_resources=dependencies,
            )
        except Exception as error:
            self._unwind_failed_submission(complete, pending.database_id, error)
            raise

    def _push_sql_takeoff_placement_history(
        self,
        bid_ref,
        specs: list[InsertTakeoffSpec],
        created_uids: list[str],
        *,
        captured_scales: dict[str, PageScale] | None = None,
    ) -> None:
        if captured_scales is None:
            captured_scales = self._capture_takeoff_spec_scales(specs)
        targets = tuple(
            TakeoffHistoryTarget(bid_ref, str(spec.page_uid), uid)
            for uid, spec in zip(created_uids, specs, strict=False)
        )
        parents = self._history_parent_targets(bid_ref, created_uids, specs)
        suspended_targets = ()
        page_uids = tuple(self._takeoff_spec_page_uids(specs))

        def undo_submit(done) -> None:
            def deleted(result):
                nonlocal suspended_targets
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    suspended_targets = self._undo_svc.suspend_deleted_takeoffs(
                        bid_ref, targets
                    )
                done(result)

            self._write_svc.queue_plan_items_delete(
                bid_ref.file_path,
                bid_ref.bid_uid,
                [target.uid for target in targets],
                [],
                deleted,
                page_uids=page_uids,
            )

        def redo_submit(done) -> None:
            operation_id = str(uuid.uuid4())

            def completed(result: QueuedMutationResult) -> None:
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    self._undo_svc.rebind_restored_takeoffs(
                        bid_ref,
                        {
                            (target.page_uid, target.uid): uid
                            for target, uid in zip(
                                targets, result.created_resource_ids, strict=False
                            )
                        },
                        suspended_targets,
                    )
                done(result)

            self._write_svc.queue_takeoff_placement(
                bid_ref.file_path,
                bid_ref.bid_uid,
                self._specs_with_history_parents(
                    self._takeoff_specs_for_current_scales(specs, captured_scales),
                    parents,
                ),
                operation_id,
                completed,
            )

        self._undo_svc.push_for_bid(
            bid_ref,
            undo_submit,
            redo_submit,
            takeoff_targets=(*targets, *parents.values()),
            dependencies=self._condition_history_dependencies(specs),
        )

    def hide_pending_takeoff_placement_previews(self) -> None:
        self._remove_pending_takeoff_placement_previews(
            tuple(self._pending_takeoff_placements.values())
        )

    def invalidate_pending_takeoff_placements(self) -> None:
        pending = tuple(self._pending_takeoff_placements.values())
        self._pending_takeoff_placements.clear()
        for placement in pending:
            self._undo_svc.finish_forward_mutation(placement.history_token)
        self._remove_pending_takeoff_placement_previews(pending)

    def _remove_pending_takeoff_placement_previews(
        self, pending: tuple[_PendingTakeoffPlacement, ...]
    ) -> None:
        current_bid = self._ui_state.get_selected_bid_ref()
        current_pending = tuple(
            placement
            for placement in pending
            if current_bid is None
            or (
                placement.database_id == current_bid.file_path
                and placement.bid_uid == current_bid.bid_uid
            )
        )
        removed_uids = [
            uid
            for placement in current_pending
            for uid in placement.pending_uids
            if (
                self._data_svc.get_takeoff(uid) is not None
                or uid
                in self._pending_plan_takeoff_uids_by_bid.get(
                    BidRef(placement.database_id, placement.bid_uid), set()
                )
            )
        ]
        if not removed_uids:
            return
        self._data_svc.remove_takeoffs(removed_uids)
        for bid_ref in {
            BidRef(item.database_id, item.bid_uid) for item in current_pending
        }:
            owned_uids = {
                uid
                for item in current_pending
                if BidRef(item.database_id, item.bid_uid) == bid_ref
                for uid in item.pending_uids
                if uid in removed_uids
            }
            self._set_plan_items_pending(bid_ref, owned_uids, owned_uids, False)
        page_uids = self._takeoff_spec_page_uids(
            [spec for placement in current_pending for spec in placement.specs]
        )
        condition_uids = list(
            dict.fromkeys(
                str(spec.condition_uid)
                for placement in current_pending
                for spec in placement.specs
            )
        )
        if current_bid is not None:
            self._publish_takeoffs_changed_for_pages(
                page_uids, removed_uids, condition_uids
            )

    @staticmethod
    def _takeoff_spec_page_uids(specs: list[InsertTakeoffSpec]) -> list[str]:
        return list(dict.fromkeys(str(spec.page_uid) for spec in specs))

    @_reloads_after_a_failed_commit()
    def on_annotation_created(
        self, annotation_type: str, position: list, page_uid: str
    ) -> None:
        if not self._is_allowed(Feature.PLACE_ANNOTATIONS):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref or not annotation_type or not page_uid:
            return
        spec = build_placed_annotation_spec(annotation_type, page_uid, list(position))
        if spec is None:
            return
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            self._queue_sql_annotation_insert(bid_ref, [spec])
            return
        self._insert_annotations_with_undo(bid_ref, [spec])

    @_reloads_after_a_failed_commit()
    def on_text_annotation_created(
        self, position: list, page_uid: str, properties: dict
    ) -> None:
        if not self._is_allowed(Feature.PLACE_ANNOTATIONS):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref or not page_uid or not str(properties.get("Text", "")).strip():
            return
        spec = build_placed_annotation_spec(
            ANNOTATION_TYPE_TEXT, page_uid, list(position)
        )
        if spec is None:
            return
        spec.properties = dict(properties)
        font_color = spec.properties.get("FontColor")
        if isinstance(font_color, int):
            spec.color = int_color_to_hex(font_color)
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            self._queue_sql_annotation_insert(
                bid_ref,
                [spec],
                lambda: self._plan_view.activate_annotation_placement(
                    ANNOTATION_TYPE_TEXT
                ),
            )
            return
        new_uids = self._insert_annotations_with_undo(bid_ref, [spec])
        if new_uids:
            self._plan_view.activate_annotation_placement(ANNOTATION_TYPE_TEXT)

    @_reloads_after_a_failed_commit()
    def on_named_view_created(
        self, position: list, page_uid: str, properties: dict
    ) -> None:
        if not self._is_allowed(Feature.PLACE_ANNOTATIONS):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        name = str(properties.get("Text", "") or "").strip()
        if not bid_ref or not page_uid or not name:
            return
        if not self._validate_named_view_name(name, None):
            return
        spec = build_placed_annotation_spec(
            ANNOTATION_TYPE_NAMED_VIEW, page_uid, list(position)
        )
        if spec is None:
            return
        spec.properties = {"Text": name}
        color = properties.get("Color")
        if isinstance(color, str) and color:
            spec.color = color
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            self._queue_sql_annotation_insert(
                bid_ref,
                [spec],
                lambda: self._plan_view.activate_annotation_placement(
                    ANNOTATION_TYPE_NAMED_VIEW
                ),
            )
            return
        new_uids = self._insert_annotations_with_undo(bid_ref, [spec])
        if new_uids:
            self._plan_view.activate_annotation_placement(ANNOTATION_TYPE_NAMED_VIEW)

    @_reloads_after_a_failed_commit()
    def on_hotlink_placement_requested(self, position: list, page_uid: str) -> None:
        bid_ref = self._ui_state.get_selected_bid_ref()
        if (
            not self._is_allowed(Feature.PLACE_ANNOTATIONS)
            or not bid_ref
            or not page_uid
            or len(position) < _POINT_COORDINATE_COUNT
        ):
            return
        page_identities = self._capture_page_identities((str(page_uid),))
        clicked_scale = self._plan_view.drawn_scale(page_uid)
        self._plan_view.cancel_place_mode()
        dialog = SelectNamedViewDialog(
            self._collect_named_view_choices(),
            parent=self._plan_view,
        )
        try:
            result_code = dialog.exec()
            if (
                not isValid(dialog)
                or not isValid(self._plan_view)
                or not self._is_allowed(Feature.PLACE_ANNOTATIONS)
            ):
                return
            accepted = result_code == QtWidgets.QDialog.DialogCode.Accepted
            if not self._plan_context_is_current(
                bid_ref, (str(page_uid),), page_identities
            ):
                if accepted:
                    self._tell_hotlink_dropped_by_reload(bid_ref, page_uid, dialog)
                return
            result = dialog.result_data() if accepted else None
        finally:
            delete_later_if_valid(dialog)
        if result is None:
            self._plan_view.activate_annotation_placement(ANNOTATION_TYPE_HOTLINK)
            return
        if result.create_new:
            self._plan_view.activate_annotation_placement(ANNOTATION_TYPE_NAMED_VIEW)
            return
        if not result.named_view_uid:
            return
        spec = build_placed_annotation_spec(
            ANNOTATION_TYPE_HOTLINK,
            page_uid,
            self._plan_view.redrawn_position(page_uid, position[:2], clicked_scale),
        )
        if spec is None:
            return
        spec.properties = {"BidPageViewUID": result.named_view_uid}
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            self._queue_sql_annotation_insert(
                bid_ref,
                [spec],
                lambda: self._plan_view.activate_annotation_placement(
                    ANNOTATION_TYPE_HOTLINK
                ),
            )
            return
        new_uids = self._insert_annotations_with_undo(bid_ref, [spec])
        if new_uids:
            self._plan_view.activate_annotation_placement(ANNOTATION_TYPE_HOTLINK)

    def _tell_hotlink_dropped_by_reload(self, bid_ref, page_uid: str, dialog) -> None:
        if (
            not self._plan_context_is_current(bid_ref, (str(page_uid),))
            or self._data_svc.get_page(str(page_uid)) is None
        ):
            return
        if dialog.result_data().named_view_uid:
            self._event_bus.publish(
                AppEvents.STATUS_NOTICE,
                message=PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_HOTLINK_WAS_NOT_PLACED,
            )

    def _validate_named_view_name(
        self, name: str, exclude_uid: str | None = None
    ) -> bool:
        if named_view_name_exists(
            self._collect_named_view_choices(),
            name,
            exclude_uid=exclude_uid,
        ):
            show_duplicate_named_view_name(self._plan_view)
            return False
        return True

    def _collect_named_view_choices(self) -> list[tuple[str, str, str, str]]:
        choices: list[tuple[str, str, str, str]] = []
        for annotation in self._data_svc.get_all_annotations():
            named_view = build_named_view_from_annotation(annotation)
            if named_view is None:
                continue
            page_name = self._data_svc.get_page_name(named_view.bid_page_uid)
            choices.append(
                (
                    named_view.uid,
                    named_view.bid_page_uid,
                    page_name,
                    named_view.name or named_view.uid,
                )
            )
        return choices

    @_reloads_after_a_failed_commit()
    def on_hole_created(
        self, condition_uid: str, position: list, page_uid: str, parent_uid: str
    ) -> None:
        if not self._is_allowed(Feature.PLACE_PLAN_ITEMS):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref or not condition_uid or not page_uid or not parent_uid:
            return
        if not self._is_condition_placeable(condition_uid):
            return
        area_uid = self._settings_bar.get_current_area_uid()
        spec = InsertTakeoffSpec(
            condition_uid=condition_uid,
            page_uid=page_uid,
            area_uid=area_uid,
            position=position,
            parent_uid=parent_uid,
            raw_extras=self._default_takeoff_label_extras(),
        )
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            self._queue_takeoff_placement(bid_ref, [spec])
            return
        self._insert_takeoffs_with_undo(bid_ref, [spec], fast_refresh=True)

    def _queue_sql_annotation_insert(
        self,
        bid_ref,
        specs: list[InsertAnnotationSpec],
        after_success=None,
    ) -> None:
        if refuse_unstorable_annotation_text(
            self._plan_view,
            ((spec.annotation_type, spec.properties or {}) for spec in specs),
        ):
            return
        with self.sql_edit_preparation(bid_ref.file_path) as preparation:
            specs = list(self._drawn_specs_at_project_scale(specs))
            self._annotation_writes.apply_default_annotation_layer(bid_ref, specs)
            annotation_scales = self._capture_annotation_spec_scales(specs)
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            source_uids = tuple(
                annotation_resource_id(spec.annotation_type, str(uuid.uuid4()))
                for spec in specs
            )
            payload = PlanItemsPastePayload(
                source_bid_uid=str(bid_ref.bid_uid),
                destination_bid_uid=str(bid_ref.bid_uid),
                annotation_source_uids=source_uids,
                annotation_specs=tuple(specs),
            )
            dependencies = {
                *(
                    self._layer_resource(bid_ref, spec.layer_uid)
                    for spec in specs
                    if spec.layer_uid
                ),
                *(
                    ResourceRef(
                        "annotation",
                        f"namedview/{spec.properties.get('BidPageViewUID')!s}",
                        int(bid_ref.bid_uid),
                    )
                    for spec in specs
                    if spec.properties.get("BidPageViewUID")
                ),
            }
            originating_page_uids = tuple(
                dict.fromkeys(str(spec.page_uid) for spec in specs if spec.page_uid)
            )
            page_identities = self._capture_page_identities(originating_page_uids)
            selection_revision = self._plan_view.begin_deferred_selection()
            tool_revision = self._plan_view.tool_revision
        if preparation.failed:
            return
        handler_ref = weakref.ref(self)

        def complete(result: QueuedMutationResult) -> None:
            handler = handler_ref()
            if handler is None:
                return
            if handler._sql_completion_was_applied(result):
                return
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                handler._settle_refused_edit(
                    history_token,
                    lambda: handler._notify_lost_edit(result, originating_page_uids),
                )
                return
            _takeoff_map, annotation_map = handler._created_uid_maps(result)
            uid_type_set = {
                (annotation_map[source_uid], spec.annotation_type)
                for source_uid, spec in zip(source_uids, specs, strict=False)
                if source_uid in annotation_map
            }
            keys = handler._plan_view.find_annotation_keys_by_uid_type(uid_type_set)
            originating_page_is_current = handler._plan_context_is_current(
                bid_ref,
                originating_page_uids,
                page_identities,
            )
            selection_is_current = (
                handler._plan_view.selection_revision == selection_revision
            )
            if originating_page_is_current and selection_is_current and keys:
                handler._plan_view.set_selected_uids(keys)
            if handler._undo_svc.is_forward_mutation_current(
                history_token
            ) and handler._page_identities_are_current(
                originating_page_uids, page_identities
            ):
                handler._push_sql_paste_history(
                    bid_ref,
                    payload,
                    {},
                    annotation_map,
                    takeoff_scales={},
                    annotation_scales=annotation_scales,
                )
                handler._undo_svc.bind_latest_history_to_forward_mutation(history_token)
            if (
                after_success is not None
                and originating_page_is_current
                and selection_is_current
                and handler._plan_view.tool_revision == tool_revision
                and handler._is_allowed(Feature.PLACE_ANNOTATIONS)
            ):
                after_success()
            handler._mark_sql_completion_applied(result)
            handler._undo_svc.finish_forward_mutation(history_token)

        try:
            self._write_svc.queue_plan_items_paste(
                bid_ref.file_path,
                payload,
                complete,
                dependency_resources=tuple(sorted(dependencies)),
            )
        except ActiveBidLockedError:
            logger.warning("SQL annotation insert blocked: the active bid is locked")
            complete(locked_bid_refusal_result(bid_ref.file_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete, bid_ref.file_path, error, history_token=history_token
            )
            raise

    def _insert_annotations_with_undo(
        self, bid_ref, specs: list[InsertAnnotationSpec]
    ) -> list[str]:
        specs = list(self._drawn_specs_at_project_scale(specs))
        new_uids = self._insert_annotations_fast(bid_ref, specs)
        if not new_uids:
            return []
        current_specs = specs[: len(new_uids)]
        uid_type_set = {
            (uid, current_specs[i].annotation_type) for i, uid in enumerate(new_uids)
        }
        keys = self._plan_view.find_annotation_keys_by_uid_type(uid_type_set)
        if keys:
            self._plan_view.set_selected_uids(keys)
        targets = self._annotation_history_targets(
            bid_ref,
            [
                (uid, spec.annotation_type)
                for uid, spec in zip(new_uids, current_specs, strict=False)
            ],
        )
        suspended = ()
        hotlink_views = self._hotlink_view_dependencies(bid_ref, current_specs)
        current_specs_scales = self._capture_annotation_spec_scales(current_specs)
        selection_owner_is_current = self._history_selection_owner(
            bid_ref,
            tuple(spec.page_uid for spec in current_specs),
        )

        def _undo_insert():
            nonlocal suspended
            success = self._delete_annotations_fast(
                bid_ref.file_path,
                [uid for uid, _kind in self._annotation_history_keys(targets)],
                current_specs,
            )
            if success:
                suspended = self._undo_svc.suspend_deleted_annotations(
                    bid_ref, tuple(targets.values())
                )
                if selection_owner_is_current():
                    self._plan_view.clear_selection()
            return success

        def _redo_insert():
            redone_specs = self._annotation_specs_for_current_scales(
                current_specs, current_specs_scales
            )
            redone_specs = self._items_with_hotlink_views(redone_specs, hotlink_views)
            redone_uids = self._annotation_writes.insert_annotations(
                bid_ref, redone_specs
            )
            if len(redone_uids) != len(current_specs):
                return False
            self._undo_svc.rebind_restored_annotations(
                bid_ref,
                {
                    target.identity: uid
                    for target, uid in zip(targets.values(), redone_uids, strict=False)
                },
                suspended,
            )
            if redone_uids and selection_owner_is_current():
                uid_type_set = {
                    (uid, current_specs[i].annotation_type)
                    for i, uid in enumerate(redone_uids)
                }
                keys = self._plan_view.find_annotation_keys_by_uid_type(uid_type_set)
                self._plan_view.set_selected_uids(keys)
            return True

        self._push_local_history(
            bid_ref,
            _undo_insert,
            _redo_insert,
            annotation_targets=(
                *targets.values(),
                *retained_hotlink_view_targets(hotlink_views),
            ),
        )
        return list(new_uids)

    def _insert_annotations_fast(
        self,
        bid_ref,
        specs: list[InsertAnnotationSpec],
        ref_remap: PasteRefRemap | None = None,
    ) -> list[str]:
        if refuse_unstorable_annotation_text(
            self._plan_view,
            ((spec.annotation_type, spec.properties or {}) for spec in specs),
        ):
            return []
        new_uids = self._annotation_writes.insert_annotations(
            bid_ref, specs, ref_remap=ref_remap
        )
        if specs and not new_uids:
            first_targets = [
                (spec.page_uid, spec.annotation_type, spec.layer_uid)
                for spec in specs[:10]
            ]
            show_warning(
                self._plan_view,
                PLAN_VIEW_ACTION_HANDLER_TITLE_DATABASE_WRITE,
                PLAN_VIEW_ACTION_HANDLER_MESSAGE_THE_ANNOTATIONS_COULD_NOT_BE_SAVED,
                context=(
                    f"Annotation insertion failed: database={bid_ref.file_path} "
                    f"bid={bid_ref.bid_uid} count={len(specs)} "
                    f"first_targets={first_targets}"
                ),
            )
        return new_uids

    def _delete_annotations_fast(
        self, db_path: str, uids: list[str], specs: list[InsertAnnotationSpec]
    ) -> bool:
        return self._annotation_writes.delete_annotations(db_path, uids, specs)

    def _delete_saved_annotations_fast(
        self, db_path: str, saved_annotations: list
    ) -> bool:
        return self._annotation_writes.delete_saved_annotations(
            db_path, saved_annotations
        )

    def _insert_saved_annotations_fast(self, bid_ref, saved_annotations: list) -> list:
        return self._annotation_writes.insert_saved_annotations(
            bid_ref,
            saved_annotations,
            execute_paste=self._write_svc.execute_plan_items_paste_local,
        )

    @staticmethod
    def _unique_ordered(values) -> list[str]:
        result: list[str] = []
        seen = set()
        for value in values:
            if value and value not in seen:
                result.append(value)
                seen.add(value)
        return result

    @_reloads_after_a_failed_commit()
    def on_paste_backouts_placed(self, placements: list, source_bid_uid) -> None:
        if not self._is_allowed(Feature.PLACE_PLAN_ITEMS):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref or not placements:
            return
        uses_sql_queue = self._uses_sql_mutation_queue(bid_ref.file_path)
        area_uid = self._settings_bar.get_current_area_uid()
        specs = [
            InsertTakeoffSpec(
                condition_uid=str(p["condition_uid"]),
                page_uid=p["page_uid"],
                area_uid=area_uid,
                position=p["position"],
                parent_uid=p["parent_uid"],
                curve=p.get("curve", -1),
                rotation=p["rotation"],
                is_negative=p["is_negative"],
                raw_extras=dict(p["extras"]),
                source_bid_uid=source_bid_uid,
            )
            for p in placements
        ]
        source_bid_key = str(source_bid_uid or bid_ref.bid_uid)
        payload = PlanItemsPastePayload(
            source_bid_uid=source_bid_key,
            destination_bid_uid=str(bid_ref.bid_uid),
            takeoff_source_uids=tuple(
                str(p.get("source_uid") or uuid.uuid4()) for p in placements
            ),
            takeoff_specs=self._drawn_specs_at_project_scale(specs),
            takeoff_external_parent_sources=tuple(
                str(p["source_uid"])
                for p in placements
                if p.get("source_uid") and not p.get("parent_is_internal", False)
            ),
        )
        dependencies = tuple(
            sorted(
                {
                    ResourceRef(
                        "condition",
                        str(spec.condition_uid),
                        int(source_bid_key),
                    )
                    for spec in specs
                    if source_bid_key != str(bid_ref.bid_uid)
                }
            )
        )
        if not uses_sql_queue:
            self._execute_mdb_plan_items_paste_payload(bid_ref, payload, dependencies)
            return
        self._queue_sql_plan_items_paste_payload(
            bid_ref,
            str(placements[0]["page_uid"]),
            payload,
            dependencies,
        )
        return

    def _insert_takeoffs_with_undo(
        self, bid_ref, specs: list[InsertTakeoffSpec], fast_refresh: bool = False
    ) -> bool:
        specs = list(self._drawn_specs_at_project_scale(specs))
        use_fast_refresh = fast_refresh and self._takeoff_specs_allow_fast_refresh(
            specs
        )
        result = self._write_svc.insert_takeoffs_result(
            bid_ref.file_path,
            bid_ref.bid_uid,
            specs,
            publish_database_refreshed_after_write=not use_fast_refresh,
        )
        if result.failure_reason:
            show_warning(
                self._plan_view,
                PLAN_VIEW_ACTION_HANDLER_TITLE_DATABASE_WRITE,
                result.failure_reason,
            )
            return False
        new_uids = list(result.value or ()) if result.success else []
        if not new_uids:
            return False
        if use_fast_refresh:
            self._add_inserted_takeoffs_to_model(new_uids, specs)
            self._publish_takeoffs_changed_for_pages(
                self._takeoff_spec_page_uids(specs), new_uids
            )
        self._plan_view.set_selected_uids(set(new_uids))
        selection_owner_is_current = self._history_selection_owner(
            bid_ref,
            tuple(spec.page_uid for spec in specs),
        )
        self._push_takeoff_insert_history(
            bid_ref,
            new_uids,
            specs,
            selection_owner_is_current,
            fast_refresh=use_fast_refresh,
        )
        return True

    def _push_takeoff_insert_history(
        self,
        bid_ref,
        new_uids: list[str],
        specs: list[InsertTakeoffSpec],
        selection_owner_is_current: Callable[[], bool],
        *,
        fast_refresh: bool = True,
    ) -> None:
        current_specs = specs[: len(new_uids)]
        targets = tuple(
            TakeoffHistoryTarget(bid_ref, str(spec.page_uid), uid)
            for uid, spec in zip(new_uids, current_specs, strict=False)
        )
        parents = self._history_parent_targets(bid_ref, new_uids, current_specs)
        suspended_targets = ()
        current_specs_scales = self._capture_takeoff_spec_scales(current_specs)

        def _undo_insert():
            nonlocal suspended_targets
            uids = [target.uid for target in targets]
            success = (
                self._delete_takeoffs_fast(bid_ref.file_path, uids)
                if fast_refresh
                else self._write_svc.delete_takeoffs(bid_ref.file_path, uids)
            )
            if success:
                suspended_targets = self._undo_svc.suspend_deleted_takeoffs(
                    bid_ref, targets
                )
            if success and selection_owner_is_current():
                self._plan_view.clear_selection()
            return success

        def _redo_insert():
            redone_specs = self._takeoff_specs_for_current_scales(
                current_specs, current_specs_scales
            )
            redone_specs = self._specs_with_history_parents(redone_specs, parents)
            redone_uids = (
                self._insert_takeoffs_fast(bid_ref, redone_specs)
                if fast_refresh
                else self._write_svc.insert_takeoffs(
                    bid_ref.file_path, bid_ref.bid_uid, redone_specs
                )
            )
            if len(redone_uids) != len(current_specs):
                return False
            self._undo_svc.rebind_restored_takeoffs(
                bid_ref,
                {
                    (target.page_uid, target.uid): uid
                    for target, uid in zip(targets, redone_uids, strict=False)
                },
                suspended_targets,
            )
            if redone_uids and selection_owner_is_current():
                self._plan_view.set_selected_uids(set(redone_uids))
            return True

        self._push_local_history(
            bid_ref,
            _undo_insert,
            _redo_insert,
            takeoff_targets=(*targets, *parents.values()),
            dependencies=self._condition_history_dependencies(current_specs),
        )

    def _add_inserted_takeoffs_to_model(
        self,
        new_uids: list[str],
        specs: list[InsertTakeoffSpec],
        *,
        transient: bool = False,
    ) -> None:
        takeoffs = []
        for uid, spec in zip(new_uids, specs, strict=False):
            takeoff = Takeoff(
                uid=str(uid),
                condition_uid=str(spec.condition_uid),
                page_uid=str(spec.page_uid),
                area_uid=normalize_area_uid(spec.area_uid),
                position=list(spec.position),
                rotation=spec.rotation,
                curve=spec.curve,
                parent_uid=str(spec.parent_uid or "0"),
                is_negative=spec.is_negative,
            )
            self._apply_takeoff_raw_extras(takeoff, spec.raw_extras)
            takeoffs.append(takeoff)
        if transient:
            self._data_svc.add_transient_takeoffs(takeoffs)
        else:
            self._data_svc.add_takeoffs(
                takeoffs,
                {
                    str(uid): self._stored_takeoff_extras(spec)
                    for uid, spec in zip(new_uids, specs, strict=False)
                },
            )

    def _stored_takeoff_extras(self, spec: InsertTakeoffSpec) -> dict:
        bid_ref = self._data_svc.get_current_bid_ref()
        if (
            spec.source_bid_uid is None
            or bid_ref is None
            or str(spec.source_bid_uid) == str(bid_ref.bid_uid)
        ):
            return dict(spec.raw_extras)
        return {
            column: None if column in _BID_SCOPED_TAKEOFF_EXTRA_COLUMNS else value
            for column, value in spec.raw_extras.items()
        }

    @staticmethod
    def _int_extra_or_none(extras: dict, key: str, *, abs_value: bool = False):
        value = extras.get(key)
        if value in (None, ""):
            return None
        value = int(value)
        return abs(value) if abs_value else value

    @staticmethod
    def _str_extra_or_none(extras: dict, key: str):
        value = extras.get(key)
        return str(value) if value else None

    def _extras_with_label_style(self, takeoff: Takeoff, extras: dict) -> dict:
        stored = Takeoff(takeoff.uid, takeoff.condition_uid)
        self._apply_takeoff_raw_extras(stored, extras)
        shown, known = vars(takeoff), vars(stored)
        changed = {
            column: shown[name]
            for name, column in _LABEL_STYLE_COLUMNS.items()
            if shown[name] != known[name]
        }
        return {**extras, **changed}

    def _apply_takeoff_raw_extras(self, takeoff: Takeoff, extras: dict) -> None:
        if not extras:
            return
        takeoff.dimension_font_name = self._str_extra_or_none(extras, "FontName")
        takeoff.dimension_font_color = self._int_extra_or_none(extras, "FontColor")
        takeoff.dimension_font_size = self._int_extra_or_none(
            extras, "FontSize", abs_value=True
        )
        takeoff.dimension_font_bold = bool(extras.get("FontBold", False))
        takeoff.dimension_font_italic = bool(extras.get("FontItalic", False))
        takeoff.dimension_font_underline = bool(extras.get("FontUnderline", False))
        takeoff.name_font_name = self._str_extra_or_none(extras, "NameFontName")
        takeoff.name_font_color = self._int_extra_or_none(extras, "NameFontColor")
        takeoff.name_font_size = self._int_extra_or_none(
            extras, "NameFontSize", abs_value=True
        )
        takeoff.name_font_bold = bool(extras.get("NameFontBold", False))
        takeoff.name_font_italic = bool(extras.get("NameFontItalic", False))
        takeoff.name_font_underline = bool(extras.get("NameFontUnderline", False))

    @_reloads_after_a_failed_commit(
        lambda handler, uids: handler._plan_view.set_selected_uids(set(uids))
    )
    def on_elements_deleted(self, uids: list) -> None:
        if not self._is_allowed(Feature.EDIT_PLAN_ITEMS):
            return
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref or not uids:
            return
        uids = self._request_pending_takeoff_deletions(uids)
        if not uids:
            return
        db_path = bid_ref.file_path
        saved_takeoffs = []
        saved_annotations = []
        annotation_selection_keys = {}
        for uid in uids:
            t = self._command_takeoff(uid)
            if t:
                saved_takeoffs.append(
                    self._shown_item_at_project_scale(t)
                    if t is self._current_plan_takeoff(uid)
                    else t
                )
                continue
            a = self._plan_view.get_annotation(uid)
            if a and a.is_interactive:
                saved_annotations.append(self._shown_item_at_project_scale(a))
                annotation_selection_keys[(str(a.uid), str(a.annotation_type))] = uid
        takeoff_uids = {t.uid for t in saved_takeoffs}
        all_takeoffs = self._data_svc.get_all_takeoffs()
        descendant_uids = expand_takeoff_uids_with_descendants(
            all_takeoffs, takeoff_uids
        )
        saved_takeoffs.extend(
            item
            for item in all_takeoffs
            if item.uid in descendant_uids and item.uid not in takeoff_uids
        )
        takeoff_uids = descendant_uids
        page_scales = self._capture_item_page_scales(
            [*saved_takeoffs, *saved_annotations]
        )

        def find_hotlinks(named_view_uids: set[str]) -> list:
            hotlinks = self._data_svc.find_hotlinks_targeting(named_view_uids)
            page_scales.update(self._capture_item_page_scales(hotlinks))
            return hotlinks

        skipped_namedview_uids: set[str] = set()
        if any(a.is_namedview for a in saved_annotations):
            delete_plan = plan_named_view_hotlink_delete(
                saved_annotations,
                find_hotlinks,
                lambda _annotation: confirm(
                    self._plan_view,
                    PLAN_VIEW_ACTION_HANDLER_TITLE_DELETE_NAMED_VIEW,
                    NAMED_VIEW_HOTLINK_DELETE_MESSAGE,
                ),
            )
            saved_annotations = delete_plan.annotations_to_delete
            skipped_namedview_uids = delete_plan.skipped_named_view_uids
        skipped_selection_keys = skipped_named_view_selection_keys(
            annotation_selection_keys, skipped_namedview_uids
        )
        if not saved_takeoffs and not saved_annotations:
            self._select_skipped_named_views(skipped_selection_keys)
            return
        takeoff_uids = list(takeoff_uids)
        simple_takeoff_delete = bool(saved_takeoffs) and not saved_annotations
        saved_takeoff_extras = {
            t.uid: self._extras_with_label_style(
                t, self._data_svc.get_takeoff_extras(t.uid)
            )
            for t in saved_takeoffs
        }
        if self._uses_sql_mutation_queue(db_path) and (
            saved_takeoffs or saved_annotations
        ):
            self._queue_sql_plan_items_delete(
                bid_ref,
                set(uids),
                saved_takeoffs,
                saved_annotations,
                saved_takeoff_extras,
                skipped_selection_keys,
                set(annotation_selection_keys),
                page_scales=page_scales,
            )
            return
        if simple_takeoff_delete:
            simple_takeoff_delete = self._takeoffs_allow_fast_delete(
                saved_takeoffs, saved_takeoff_extras
            )
        if simple_takeoff_delete:
            self._delete_takeoffs_fast_with_history(
                bid_ref,
                uids,
                saved_takeoffs,
                saved_takeoff_extras,
                takeoff_uids,
                skipped_selection_keys,
            )
            return
        if saved_annotations and not takeoff_uids:
            self._delete_annotations_fast_with_history(
                bid_ref, uids, saved_annotations, skipped_selection_keys
            )
            return
        self._delete_plan_items_local(
            bid_ref,
            uids,
            saved_takeoffs,
            saved_annotations,
            saved_takeoff_extras,
            takeoff_uids,
            skipped_selection_keys,
        )

    def _delete_takeoffs_fast_with_history(
        self,
        bid_ref,
        uids: list,
        saved_takeoffs: list,
        saved_takeoff_extras: dict,
        takeoff_uids: list,
        skipped_selection_keys,
    ) -> None:
        db_path = bid_ref.file_path
        specs = [
            InsertTakeoffSpec(
                condition_uid=t.condition_uid,
                page_uid=t.page_uid,
                area_uid=t.area_uid,
                position=list(t.position),
                parent_uid=t.parent_uid,
                curve=t.curve,
                rotation=t.rotation,
                is_negative=t.is_negative,
                raw_extras=dict(saved_takeoff_extras.get(t.uid, {})),
            )
            for t in saved_takeoffs
        ]
        specs_scales = self._capture_takeoff_spec_scales(specs)
        if not self._delete_takeoffs_fast(db_path, takeoff_uids):
            self._plan_view.set_selected_uids(set(uids))
            self._tell_refused_local_delete(bid_ref, uids)
            return
        targets = tuple(
            TakeoffHistoryTarget(bid_ref, str(item.page_uid), str(item.uid))
            for item in saved_takeoffs
        )
        parents = self._history_parent_targets(bid_ref, takeoff_uids, specs)
        suspended_targets = self._undo_svc.suspend_deleted_takeoffs(bid_ref, targets)
        selection_owner_is_current = self._history_selection_owner(
            bid_ref,
            tuple(spec.page_uid for spec in specs),
        )

        def _undo_delete():
            restore_specs = self._takeoff_specs_for_current_scales(specs, specs_scales)
            restore_specs = self._specs_with_history_parents(restore_specs, parents)
            new_uids = self._insert_takeoffs_fast(bid_ref, restore_specs)
            if len(new_uids) != len(specs):
                return False
            self._undo_svc.rebind_restored_takeoffs(
                bid_ref,
                {
                    (target.page_uid, target.uid): uid
                    for target, uid in zip(targets, new_uids, strict=False)
                },
                suspended_targets,
            )
            if new_uids and selection_owner_is_current():
                self._plan_view.set_selected_uids(set(new_uids))
            return True

        def _redo_delete():
            nonlocal suspended_targets
            success = self._delete_takeoffs_fast(
                db_path, [target.uid for target in targets]
            )
            if success:
                suspended_targets = self._undo_svc.suspend_deleted_takeoffs(
                    bid_ref, targets
                )
            if success and selection_owner_is_current():
                self._plan_view.clear_selection()
            return success

        self._push_local_history(
            bid_ref,
            _undo_delete,
            _redo_delete,
            takeoff_targets=(*targets, *parents.values()),
            dependencies=self._condition_history_dependencies(specs),
        )
        self._select_skipped_named_views(skipped_selection_keys)

    def _delete_annotations_fast_with_history(
        self, bid_ref, uids: list, saved_annotations: list, skipped_selection_keys
    ) -> None:
        db_path = bid_ref.file_path
        current_annotations = list(saved_annotations)
        targets = tuple(
            AnnotationHistoryTarget(
                bid_ref, item.page_uid, item.annotation_type, item.uid
            )
            for item in current_annotations
        )
        current_annotation_scales = self._capture_saved_annotation_scales(
            current_annotations
        )
        if not self._delete_saved_annotations_fast(db_path, current_annotations):
            self._plan_view.set_selected_uids(set(uids))
            self._tell_refused_local_delete(bid_ref, uids)
            return
        suspended = self._undo_svc.suspend_deleted_annotations(bid_ref, targets)
        hotlink_views = self._hotlink_view_dependencies(
            bid_ref,
            current_annotations,
            {item.uid for item in current_annotations if item.is_namedview},
        )
        selection_owner_is_current = self._history_selection_owner(
            bid_ref,
            tuple(annotation.page_uid for annotation in current_annotations),
        )

        def _undo_annotation_delete():
            nonlocal current_annotations, current_annotation_scales
            restore_annotations = self._saved_annotations_for_current_scales(
                current_annotations, current_annotation_scales
            )
            restore_annotations = self._items_with_hotlink_views(
                restore_annotations, hotlink_views
            )
            restored = self._insert_saved_annotations_fast(bid_ref, restore_annotations)
            if len(restored) != len(restore_annotations):
                return False
            self._undo_svc.rebind_restored_annotations(
                bid_ref,
                {
                    target.identity: item.uid
                    for target, item in zip(targets, restored, strict=False)
                },
                suspended,
            )
            current_annotations = restored
            current_annotation_scales = self._capture_saved_annotation_scales(
                current_annotations
            )
            if selection_owner_is_current():
                uid_type_set = {
                    (annotation.uid, annotation.annotation_type)
                    for annotation in current_annotations
                }
                keys = self._plan_view.find_annotation_keys_by_uid_type(uid_type_set)
                self._plan_view.set_selected_uids(keys)
            return True

        def _redo_annotation_delete():
            nonlocal suspended
            success = self._delete_saved_annotations_fast(db_path, current_annotations)
            if success:
                suspended = self._undo_svc.suspend_deleted_annotations(bid_ref, targets)
                if selection_owner_is_current():
                    self._plan_view.clear_selection()
            return success

        self._push_local_history(
            bid_ref,
            _undo_annotation_delete,
            _redo_annotation_delete,
            annotation_targets=(
                *targets,
                *retained_hotlink_view_targets(hotlink_views),
            ),
        )
        self._select_skipped_named_views(skipped_selection_keys)

    def _delete_plan_items_local(
        self,
        bid_ref,
        uids: list,
        saved_takeoffs: list,
        saved_annotations: list,
        saved_takeoff_extras: dict,
        takeoff_uids: list,
        skipped_selection_keys,
    ) -> None:
        db_path = bid_ref.file_path
        deleted_annotations = [
            (str(item.uid), str(item.annotation_type)) for item in saved_annotations
        ]
        page_uids = tuple(
            dict.fromkeys(
                str(item.page_uid)
                for item in (*saved_takeoffs, *saved_annotations)
                if item.page_uid
            )
        )
        dependencies = tuple(
            sorted(
                {
                    *(
                        self._condition_resource(bid_ref, item.condition_uid)
                        for item in saved_takeoffs
                    ),
                    *(
                        self._layer_resource(bid_ref, item.layer_uid)
                        for item in saved_annotations
                        if item.layer_uid
                    ),
                }
            )
        )
        result = self._write_svc.execute_plan_items_delete_local(
            db_path,
            bid_ref.bid_uid,
            takeoff_uids,
            deleted_annotations,
            page_uids=page_uids,
            dependency_resources=dependencies,
            publish_database_refreshed_after_write=False,
        )
        if result.outcome_status != MutationOutcomeStatus.COMMITTED:
            if (
                result.outcome_status
                != MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED
            ):
                self._plan_view.set_selected_uids(set(uids))
                self._tell_refused_local_delete(bid_ref, uids)
            return
        self._project_mdb_plan_items_deleted(
            takeoff_uids,
            deleted_annotations,
            page_uids=page_uids,
            condition_uids=tuple(
                dict.fromkeys(str(item.condition_uid) for item in saved_takeoffs)
            ),
        )
        self._push_mdb_delete_history(
            bid_ref,
            saved_takeoffs,
            saved_annotations,
            saved_takeoff_extras,
            takeoff_uids,
            deleted_annotations,
            dependencies,
        )
        self._select_skipped_named_views(skipped_selection_keys)

    def _queue_sql_plan_items_delete(
        self,
        bid_ref,
        requested_selection_uids: set[str],
        saved_takeoffs: list,
        saved_annotations: list,
        saved_takeoff_extras: dict,
        skipped_selection_keys: set[str],
        requested_annotation_identities: set[tuple[str, str]],
        *,
        page_scales: dict[str, PageScale] | None = None,
    ) -> None:
        with self.sql_edit_preparation(bid_ref.file_path) as preparation:
            saved_takeoffs = deepcopy(saved_takeoffs)
            saved_annotations = deepcopy(saved_annotations)
            saved_takeoff_extras = deepcopy(saved_takeoff_extras)
            takeoff_scales = annotation_scales = (
                self._capture_item_page_scales([*saved_takeoffs, *saved_annotations])
                if page_scales is None
                else page_scales
            )
            settle_deleted = self._plan_restore_saves.deleted_items_settlement(
                bid_ref,
                [*saved_takeoffs, *saved_annotations],
                self._plan_items(bid_ref),
            )
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            takeoff_uids = [str(item.uid) for item in saved_takeoffs]
            annotations = [
                (str(item.uid), str(item.annotation_type)) for item in saved_annotations
            ]
            pending_annotation_identities = set(annotations)
            page_uids = tuple(
                dict.fromkeys(
                    str(item.page_uid)
                    for item in (*saved_takeoffs, *saved_annotations)
                    if item.page_uid
                )
            )
            page_identities = self._capture_page_identities(page_uids)
            dependencies = {
                *(
                    self._condition_resource(bid_ref, item.condition_uid)
                    for item in saved_takeoffs
                ),
                *(
                    self._layer_resource(bid_ref, item.layer_uid)
                    for item in saved_annotations
                    if item.layer_uid
                ),
            }
            plan_uids = set(requested_selection_uids).difference(skipped_selection_keys)
            takeoff_uid_set = set(takeoff_uids)
            requested_takeoff_uids = set(requested_selection_uids).intersection(
                takeoff_uid_set
            )
            skipped_annotation_identities = {
                identity
                for identity in requested_annotation_identities
                if set(
                    self._plan_view.find_annotation_keys_by_uid_type({identity})
                ).intersection(skipped_selection_keys)
            }
            self._mark_plan_items_pending(
                preparation,
                bid_ref,
                plan_uids,
                takeoff_uid_set,
                pending_annotation_identities,
            )
            self._plan_view.set_selected_uids(set(skipped_selection_keys))
            selection_revision = self._plan_view.begin_deferred_selection()
        if preparation.failed:
            return
        handler_ref = weakref.ref(self)

        def clear_marks(handler) -> None:
            handler._set_plan_items_pending(
                bid_ref,
                plan_uids,
                takeoff_uid_set,
                False,
                pending_annotation_identities,
            )

        def restore_requested_selection(handler) -> None:
            handler._restore_plan_selection_if_current(
                bid_ref,
                page_uids,
                requested_takeoff_uids.union(
                    handler._plan_view.find_annotation_keys_by_uid_type(
                        requested_annotation_identities
                    )
                ),
                page_identities,
                selection_revision=selection_revision,
            )

        def complete(result: QueuedMutationResult) -> None:
            handler = handler_ref()
            if handler is None:
                return
            if handler._sql_completion_was_applied(result):
                return
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                handler._settle_refused_edit(
                    history_token,
                    lambda: clear_marks(handler),
                    lambda: handler._notify_lost_edit(result, plan_uids),
                    lambda: restore_requested_selection(handler),
                )
                return
            clear_marks(handler)
            current_skipped_annotations = set(
                handler._plan_view.find_annotation_keys_by_uid_type(
                    skipped_annotation_identities
                )
            )
            handler._restore_plan_selection_if_current(
                bid_ref,
                page_uids,
                current_skipped_annotations,
                page_identities,
                selection_revision=selection_revision,
            )
            if handler._undo_svc.is_forward_mutation_current(
                history_token
            ) and handler._page_identities_are_current(page_uids, page_identities):
                settle_deleted()
                handler._push_sql_delete_history(
                    bid_ref,
                    saved_takeoffs,
                    saved_annotations,
                    {
                        item.uid: handler._extras_with_label_style(
                            item, saved_takeoff_extras.get(item.uid, {})
                        )
                        for item in saved_takeoffs
                    },
                    takeoff_uids,
                    annotations,
                    takeoff_scales=takeoff_scales,
                    annotation_scales=annotation_scales,
                )
                handler._undo_svc.bind_latest_history_to_forward_mutation(history_token)
            else:
                handler._undo_svc.notify_annotation_deletion(
                    bid_ref,
                    {
                        (str(item.page_uid), item.annotation_type, str(item.uid))
                        for item in saved_annotations
                    },
                )
            handler._mark_sql_completion_applied(result)
            handler._undo_svc.finish_forward_mutation(history_token)

        try:
            self._write_svc.queue_plan_items_delete(
                bid_ref.file_path,
                bid_ref.bid_uid,
                takeoff_uids,
                annotations,
                complete,
                page_uids=page_uids,
                dependency_resources=tuple(sorted(dependencies)),
            )
        except ActiveBidLockedError:
            logger.warning("SQL plan item delete blocked: the active bid is locked")
            complete(locked_bid_refusal_result(bid_ref.file_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete, bid_ref.file_path, error, history_token=history_token
            )
            raise

    @staticmethod
    def _condition_resource(bid_ref, condition_uid):
        return ResourceRef("condition", str(condition_uid), int(bid_ref.bid_uid))

    @staticmethod
    def _layer_resource(bid_ref, layer_uid):
        return ResourceRef("layer", str(layer_uid), int(bid_ref.bid_uid))

    def _delete_restore_payload(
        self,
        bid_ref,
        saved_takeoffs: list,
        saved_annotations: list,
        saved_takeoff_extras: dict,
    ) -> PlanItemsPastePayload:
        return PlanItemsPastePayload(
            source_bid_uid=str(bid_ref.bid_uid),
            destination_bid_uid=str(bid_ref.bid_uid),
            takeoff_source_uids=tuple(str(item.uid) for item in saved_takeoffs),
            takeoff_specs=tuple(
                InsertTakeoffSpec(
                    condition_uid=item.condition_uid,
                    page_uid=item.page_uid,
                    area_uid=item.area_uid,
                    position=list(item.position),
                    parent_uid=item.parent_uid,
                    curve=item.curve,
                    rotation=item.rotation,
                    is_negative=item.is_negative,
                    raw_extras=dict(saved_takeoff_extras.get(item.uid, {})),
                )
                for item in saved_takeoffs
            ),
            annotation_source_uids=tuple(
                annotation_resource_id(item.annotation_type, item.uid)
                for item in saved_annotations
            ),
            annotation_specs=tuple(
                self._annotation_writes.annotation_specs_from_saved(saved_annotations)
            ),
        )

    def _push_mdb_delete_history(
        self,
        bid_ref,
        saved_takeoffs: list,
        saved_annotations: list,
        saved_takeoff_extras: dict,
        deleted_takeoff_uids: list[str],
        deleted_annotations: list[tuple[str, str]],
        dependency_resources: tuple[ResourceRef, ...],
    ) -> None:
        payload = self._delete_restore_payload(
            bid_ref,
            saved_takeoffs,
            saved_annotations,
            saved_takeoff_extras,
        )
        page_uids = tuple(
            dict.fromkeys(
                spec.page_uid
                for spec in (*payload.takeoff_specs, *payload.annotation_specs)
            )
        )
        targets = self._takeoff_restore_history_targets(
            bid_ref, payload, {uid: uid for uid in deleted_takeoff_uids}
        )
        parents = self._history_parent_targets(
            bid_ref,
            payload.takeoff_source_uids,
            payload.takeoff_specs,
            external_parent_sources=payload.takeoff_external_parent_sources,
        )
        annotation_targets = self._annotation_restore_history_targets(
            bid_ref,
            payload,
            {
                annotation_resource_id(kind, uid): uid
                for uid, kind in deleted_annotations
            },
        )
        hotlink_views = self._payload_hotlink_view_dependencies(bid_ref, payload)
        current = {
            "suspended_annotations": self._undo_svc.suspend_deleted_annotations(
                bid_ref, tuple(annotation_targets.values())
            ),
            "suspended_targets": self._undo_svc.suspend_deleted_takeoffs(
                bid_ref, tuple(targets.values())
            ),
        }
        takeoff_scales = self._capture_takeoff_spec_scales(list(payload.takeoff_specs))
        annotation_scales = self._capture_annotation_spec_scales(
            list(payload.annotation_specs)
        )
        selection_owner_is_current = self._history_selection_owner(
            bid_ref,
            page_uids,
        )

        def undo() -> bool:
            restore_payload = self._paste_payload_for_current_scales(
                payload,
                takeoff_scales,
                annotation_scales,
            )
            restore_payload = self._paste_payload_with_history_parents(
                restore_payload, parents
            )
            restore_payload = self._payload_with_hotlink_views(
                restore_payload, hotlink_views
            )
            result = self._write_svc.execute_plan_items_paste_local(
                bid_ref.file_path,
                restore_payload,
                dependency_resources=dependency_resources,
                publish_database_refreshed_after_write=False,
            )
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                return False
            takeoff_map, annotation_map = self._created_uid_maps(result)
            if not self._project_mdb_plan_items_paste(
                bid_ref,
                restore_payload,
                result,
            ):
                return False
            self._rebind_restored_takeoff_history(
                bid_ref, targets, takeoff_map, current["suspended_targets"]
            )
            self._rebind_restored_annotation_history(
                bid_ref,
                annotation_targets,
                annotation_map,
                current["suspended_annotations"],
            )
            if selection_owner_is_current():
                self._plan_view.set_selected_uids(
                    self._selection_keys_for_paste_maps(
                        payload,
                        takeoff_map,
                        annotation_map,
                    )
                )
            return True

        def redo() -> bool:
            annotation_keys = self._annotation_history_keys(annotation_targets)
            result = self._write_svc.execute_plan_items_delete_local(
                bid_ref.file_path,
                bid_ref.bid_uid,
                [target.uid for target in targets.values()],
                annotation_keys,
                page_uids=page_uids,
                dependency_resources=dependency_resources,
                publish_database_refreshed_after_write=False,
            )
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                return False
            current["suspended_targets"] = self._undo_svc.suspend_deleted_takeoffs(
                bid_ref, tuple(targets.values())
            )
            current["suspended_annotations"] = (
                self._undo_svc.suspend_deleted_annotations(
                    bid_ref, tuple(annotation_targets.values())
                )
            )
            self._project_mdb_plan_items_deleted(
                [target.uid for target in targets.values()],
                annotation_keys,
                page_uids=page_uids,
                condition_uids=tuple(
                    dict.fromkeys(spec.condition_uid for spec in payload.takeoff_specs)
                ),
            )
            if selection_owner_is_current():
                self._plan_view.clear_selection()
            return True

        self._push_local_history(
            bid_ref,
            undo,
            redo,
            takeoff_targets=(*targets.values(), *parents.values()),
            annotation_targets=(
                *annotation_targets.values(),
                *retained_hotlink_view_targets(hotlink_views),
            ),
            dependencies=self._condition_history_dependencies(payload.takeoff_specs),
        )

    @staticmethod
    def _takeoff_restore_history_targets(bid_ref, payload, uid_map):
        return {
            source_uid: TakeoffHistoryTarget(
                bid_ref, str(spec.page_uid), uid_map[source_uid]
            )
            for source_uid, spec in zip(
                payload.takeoff_source_uids, payload.takeoff_specs, strict=False
            )
        }

    def _rebind_restored_takeoff_history(
        self, bid_ref, targets_by_source, restored_map, suspended_targets
    ) -> None:
        self._undo_svc.rebind_restored_takeoffs(
            bid_ref,
            {
                (target.page_uid, target.uid): restored_map[source_uid]
                for source_uid, target in targets_by_source.items()
            },
            suspended_targets,
        )

    def _push_sql_delete_history(
        self,
        bid_ref,
        saved_takeoffs: list,
        saved_annotations: list,
        saved_takeoff_extras: dict,
        deleted_takeoff_uids: list[str],
        deleted_annotations: list[tuple[str, str]],
        *,
        takeoff_scales=None,
        annotation_scales=None,
    ) -> None:
        paste_payload = self._delete_restore_payload(
            bid_ref,
            saved_takeoffs,
            saved_annotations,
            saved_takeoff_extras,
        )
        if takeoff_scales is None:
            takeoff_scales = self._capture_item_page_scales(saved_takeoffs)
        if annotation_scales is None:
            annotation_scales = self._capture_item_page_scales(saved_annotations)
        targets = self._takeoff_restore_history_targets(
            bid_ref,
            paste_payload,
            {uid: uid for uid in deleted_takeoff_uids},
        )
        parents = self._history_parent_targets(
            bid_ref, paste_payload.takeoff_source_uids, paste_payload.takeoff_specs
        )
        annotation_targets = self._annotation_restore_history_targets(
            bid_ref,
            paste_payload,
            {
                annotation_resource_id(kind, uid): uid
                for uid, kind in deleted_annotations
            },
        )
        hotlink_views = self._payload_hotlink_view_dependencies(bid_ref, paste_payload)
        current = {
            "suspended_annotations": self._undo_svc.suspend_deleted_annotations(
                bid_ref, tuple(annotation_targets.values())
            ),
            "suspended_targets": self._undo_svc.suspend_deleted_takeoffs(
                bid_ref, tuple(targets.values())
            ),
        }

        def undo_submit(done) -> None:
            def completed(result: QueuedMutationResult) -> None:
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    takeoff_map, annotation_map = self._created_uid_maps(result)
                    self._rebind_restored_takeoff_history(
                        bid_ref, targets, takeoff_map, current["suspended_targets"]
                    )
                    self._rebind_restored_annotation_history(
                        bid_ref,
                        annotation_targets,
                        annotation_map,
                        current["suspended_annotations"],
                    )
                done(result)

            self._write_svc.queue_plan_items_paste(
                bid_ref.file_path,
                self._payload_with_hotlink_views(
                    self._paste_payload_with_history_parents(
                        self._paste_payload_for_current_scales(
                            paste_payload, takeoff_scales, annotation_scales
                        ),
                        parents,
                    ),
                    hotlink_views,
                ),
                completed,
            )

        def redo_submit(done) -> None:
            def deleted(result: QueuedMutationResult) -> None:
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    current["suspended_annotations"] = (
                        self._undo_svc.suspend_deleted_annotations(
                            bid_ref, tuple(annotation_targets.values())
                        )
                    )
                    current["suspended_targets"] = (
                        self._undo_svc.suspend_deleted_takeoffs(
                            bid_ref, tuple(targets.values())
                        )
                    )
                done(result)

            pages = tuple(
                dict.fromkeys(
                    spec.page_uid
                    for spec in (
                        *paste_payload.takeoff_specs,
                        *paste_payload.annotation_specs,
                    )
                )
            )
            self._write_svc.queue_plan_items_delete(
                bid_ref.file_path,
                bid_ref.bid_uid,
                [target.uid for target in targets.values()],
                self._annotation_history_keys(annotation_targets),
                deleted,
                page_uids=pages,
            )

        self._undo_svc.push_for_bid(
            bid_ref,
            undo_submit,
            redo_submit,
            takeoff_targets=(*targets.values(), *parents.values()),
            annotation_targets=(
                *annotation_targets.values(),
                *retained_hotlink_view_targets(hotlink_views),
            ),
            dependencies=self._condition_history_dependencies(
                paste_payload.takeoff_specs
            ),
        )

    @staticmethod
    def _created_uid_maps(
        result: QueuedMutationResult,
    ) -> tuple[dict[str, str], dict[str, str]]:
        authoritative = result.authoritative_result
        if authoritative is None:
            raise committed_paste_is_missing_authoritative_uid()
        maps = {name: dict(values) for name, values in authoritative.created_uid_maps}
        return maps.get("takeoffs", {}), maps.get("annotations", {})

    def _select_skipped_named_views(self, skipped_selection_keys: set[str]) -> None:
        if skipped_selection_keys:
            self._plan_view.set_selected_uids(skipped_selection_keys)

    def on_copy_requested(self, uids: list) -> None:
        if not self._is_allowed(Feature.SELECT_PLAN_ITEMS):
            return
        takeoffs = []
        annotations = []
        for uid in uids:
            t = self._current_plan_takeoff(uid)
            if t:
                takeoffs.append(t)
                continue
            a = self._plan_view.get_annotation(uid)
            if a and a.is_interactive and not a.is_namedview:
                annotations.append(a)
        copied_uids = {takeoff.uid for takeoff in takeoffs}
        descendants = (
            expand_takeoff_uids_with_descendants(
                self._data_svc.get_all_takeoffs(), copied_uids
            )
            - copied_uids
        )
        for uid in sorted(descendants):
            takeoff = self._current_plan_takeoff(uid)
            if takeoff is not None:
                takeoffs.append(takeoff)
        if takeoffs or annotations:
            bid_ref = self._ui_state.get_selected_bid_ref()
            takeoff_extras = {
                t.uid: self._data_svc.get_takeoff_extras(t.uid) for t in takeoffs
            }
            self._clipboard_svc.copy(
                takeoffs,
                annotations,
                source_bid_uid=bid_ref.bid_uid if bid_ref else None,
                source_file_path=bid_ref.file_path if bid_ref else None,
                takeoff_extras=takeoff_extras,
                conditions=self._data_svc.get_bid_conditions(),
            )
            page = self._data_svc.get_page(self._plan_view.current_page_uid)
            self._clipboard_scale = (
                self._plan_view.drawn_scale(page.uid)
                if usable_page_scale(page) and self._plan_view.drawn_scale_fits(page)
                else None
            )
            self._plan_view.clipboard_changed.emit()

    @_reloads_after_a_failed_commit()
    def on_paste_requested(self) -> None:
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            return
        page_uid = self._plan_view.current_page_uid or ""
        if not page_uid:
            return
        area_uid = self._settings_bar.get_current_area_uid()
        source_bid_uid = self._clipboard_svc.source_bid_uid
        all_items, clipboard_anns = self._permitted_paste_content(bid_ref)
        if not all_items and not clipboard_anns:
            return
        all_items, clipboard_anns = (
            self._plan_view.pasted_items_at_drawn_scale(
                items, self._copied_scale(items), self._known_page_scale
            )
            for items in (all_items, clipboard_anns)
        )
        regulars = [t for t in all_items if not t.is_hole]
        holes = [t for t in all_items if t.is_hole]
        if holes and not regulars and not self._is_allowed(Feature.PLACE_PLAN_ITEMS):
            return
        if holes and not regulars and not clipboard_anns:
            extras_by_uid = {
                h.uid: dict(self._clipboard_svc.get_extras(h.uid)) for h in holes
            }
            self._plan_view.begin_paste_backout(
                holes,
                extras_by_uid,
                source_bid_uid,
                conditions=(
                    self._data_svc.get_bid_conditions()
                    if source_bid_uid == bid_ref.bid_uid
                    else self._clipboard_svc.conditions
                ),
            )
            holes = []
        if self._uses_sql_mutation_queue(bid_ref.file_path):
            self._queue_sql_plan_items_paste(
                bid_ref,
                page_uid,
                area_uid,
                regulars,
                holes,
                clipboard_anns,
            )
            return
        self._execute_mdb_plan_items_paste(
            bid_ref,
            page_uid,
            area_uid,
            regulars,
            holes,
            clipboard_anns,
        )
        return

    def _execute_mdb_plan_items_paste(
        self,
        bid_ref,
        page_uid: str,
        area_uid: str | None,
        regulars: list,
        holes: list,
        annotations: list,
    ) -> None:
        prepared = self._prepare_plan_items_paste(
            bid_ref,
            page_uid,
            area_uid,
            regulars,
            holes,
            annotations,
        )
        if prepared is None:
            return
        payload, dependencies, source_anchor, pasted_anchor = prepared
        self._execute_mdb_plan_items_paste_payload(
            bid_ref, payload, dependencies, source_anchor, pasted_anchor
        )

    def _execute_mdb_plan_items_paste_payload(
        self, bid_ref, payload, dependencies, source_anchor=None, pasted_anchor=None
    ):
        result = self._write_svc.execute_plan_items_paste_local(
            bid_ref.file_path,
            payload,
            dependency_resources=dependencies,
            publish_database_refreshed_after_write=False,
        )
        if result.outcome_status != MutationOutcomeStatus.COMMITTED:
            if result.user_message:
                show_warning(
                    self._plan_view,
                    PLAN_VIEW_ACTION_HANDLER_TITLE_PASTE,
                    result.user_message,
                )
            else:
                self._tell_refused_local_save(bid_ref.file_path, [])
            return
        if not self._project_mdb_plan_items_paste(bid_ref, payload, result):
            return
        takeoff_map, annotation_map = self._created_uid_maps(result)
        selected = self._selection_keys_for_paste_maps(
            payload,
            takeoff_map,
            annotation_map,
        )
        self._plan_view.set_selected_uids(selected)
        if source_anchor and selected:
            ordered_selection = list(takeoff_map.values())
            ordered_selection.extend(sorted(selected.difference(ordered_selection)))
            self._plan_view.mark_intelligent_paste_drag_pending(
                ordered_selection,
                source_anchor,
                pasted_anchor_ost=pasted_anchor,
            )
        self._push_mdb_paste_history(
            bid_ref,
            self._committed_paste_history_payload(payload, result),
            tuple(
                resource
                for resource in dependencies
                if resource.bid_uid == int(bid_ref.bid_uid)
            ),
            takeoff_map,
            annotation_map,
        )

    @staticmethod
    def _committed_paste_history_payload(payload, result):
        payload = prepare_plan_items_paste_payload(payload)
        maps = dict(result.authoritative_result.created_uid_maps)
        conditions = dict(maps.get("conditions", ()))
        return replace(
            payload,
            source_bid_uid=payload.destination_bid_uid,
            takeoff_specs=tuple(
                replace(
                    spec,
                    condition_uid=conditions.get(
                        str(spec.condition_uid), str(spec.condition_uid)
                    ),
                )
                for spec in payload.takeoff_specs
            ),
        )

    def _push_mdb_paste_history(
        self,
        bid_ref,
        payload: PlanItemsPastePayload,
        dependency_resources: tuple[ResourceRef, ...],
        takeoff_map: dict[str, str],
        annotation_map: dict[str, str],
    ) -> None:
        page_uids = tuple(
            dict.fromkeys(
                spec.page_uid
                for spec in (*payload.takeoff_specs, *payload.annotation_specs)
            )
        )
        targets = self._takeoff_restore_history_targets(bid_ref, payload, takeoff_map)
        parents = self._history_parent_targets(
            bid_ref,
            payload.takeoff_source_uids,
            payload.takeoff_specs,
            external_parent_sources=payload.takeoff_external_parent_sources,
        )
        annotation_targets = self._annotation_restore_history_targets(
            bid_ref, payload, annotation_map
        )
        hotlink_views = self._payload_hotlink_view_dependencies(bid_ref, payload)
        current = {
            "suspended_targets": (),
            "suspended_annotations": (),
        }
        takeoff_scales = self._capture_takeoff_spec_scales(list(payload.takeoff_specs))
        annotation_scales = self._capture_annotation_spec_scales(
            list(payload.annotation_specs)
        )
        selection_owner_is_current = self._history_selection_owner(
            bid_ref,
            page_uids,
        )

        def undo() -> bool:
            annotation_keys = self._annotation_history_keys(annotation_targets)
            result = self._write_svc.execute_plan_items_delete_local(
                bid_ref.file_path,
                bid_ref.bid_uid,
                [target.uid for target in targets.values()],
                annotation_keys,
                page_uids=page_uids,
                publish_database_refreshed_after_write=False,
            )
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                return False
            current["suspended_targets"] = self._undo_svc.suspend_deleted_takeoffs(
                bid_ref, tuple(targets.values())
            )
            current["suspended_annotations"] = (
                self._undo_svc.suspend_deleted_annotations(
                    bid_ref, tuple(annotation_targets.values())
                )
            )
            self._project_mdb_plan_items_deleted(
                [target.uid for target in targets.values()],
                annotation_keys,
                page_uids=page_uids,
                condition_uids=tuple(
                    dict.fromkeys(spec.condition_uid for spec in payload.takeoff_specs)
                ),
            )
            if selection_owner_is_current():
                self._plan_view.clear_selection()
            return True

        def redo() -> bool:
            redo_payload = self._paste_payload_for_current_scales(
                payload,
                takeoff_scales,
                annotation_scales,
            )
            redo_payload = self._paste_payload_with_history_parents(
                redo_payload, parents
            )
            redo_payload = self._payload_with_hotlink_views(redo_payload, hotlink_views)
            result = self._write_svc.execute_plan_items_paste_local(
                bid_ref.file_path,
                redo_payload,
                dependency_resources=dependency_resources,
                publish_database_refreshed_after_write=False,
            )
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                return False
            if not self._project_mdb_plan_items_paste(
                bid_ref,
                redo_payload,
                result,
            ):
                return False
            next_takeoffs, next_annotations = self._created_uid_maps(result)
            self._rebind_restored_takeoff_history(
                bid_ref,
                targets,
                next_takeoffs,
                current["suspended_targets"],
            )
            self._rebind_restored_annotation_history(
                bid_ref,
                annotation_targets,
                next_annotations,
                current["suspended_annotations"],
            )
            if selection_owner_is_current():
                self._plan_view.set_selected_uids(
                    self._selection_keys_for_paste_maps(
                        payload,
                        next_takeoffs,
                        next_annotations,
                    )
                )
            return True

        self._push_local_history(
            bid_ref,
            undo,
            redo,
            takeoff_targets=(*targets.values(), *parents.values()),
            annotation_targets=(
                *annotation_targets.values(),
                *retained_hotlink_view_targets(hotlink_views),
            ),
            dependencies=self._condition_history_dependencies(payload.takeoff_specs),
        )

    def _project_mdb_plan_items_paste(
        self,
        bid_ref,
        payload: PlanItemsPastePayload,
        result: MutationExecutionResult,
    ) -> bool:
        takeoff_map, annotation_map = self._created_uid_maps(result)
        authoritative = result.authoritative_result
        maps = (
            {name: dict(values) for name, values in authoritative.created_uid_maps}
            if authoritative is not None
            else {}
        )
        condition_map = maps.get("conditions", {})
        targeted = not condition_map and all(
            self._same_bid_takeoff_extras_allow_fast_refresh(dict(spec.raw_extras))
            for spec in payload.takeoff_specs
        )
        if not targeted:
            return self._write_svc.reload_and_notify(bid_ref.file_path)
        if payload.takeoff_specs:
            takeoff_uids = [
                takeoff_map[source_uid] for source_uid in payload.takeoff_source_uids
            ]
            self._add_inserted_takeoffs_to_model(
                takeoff_uids,
                [
                    (
                        replace(spec, parent_uid=takeoff_map[str(spec.parent_uid)])
                        if str(spec.parent_uid) in takeoff_map
                        and source_uid not in payload.takeoff_external_parent_sources
                        else spec
                    )
                    for source_uid, spec in zip(
                        payload.takeoff_source_uids, payload.takeoff_specs, strict=False
                    )
                ],
            )
            self._publish_takeoffs_changed_for_pages(
                self._takeoff_spec_page_uids(list(payload.takeoff_specs)),
                takeoff_uids,
                condition_uids=tuple(
                    dict.fromkeys(spec.condition_uid for spec in payload.takeoff_specs)
                ),
            )
        if payload.annotation_specs:
            annotation_uids = [
                annotation_map[source_uid]
                for source_uid in payload.annotation_source_uids
            ]
            ref_remap = PasteRefRemap(
                takeoff_uids=dict(takeoff_map),
                namedview_uids={
                    parse_annotation_resource_id(source_uid)[1]: annotation_map[
                        source_uid
                    ]
                    for source_uid, spec in zip(
                        payload.annotation_source_uids,
                        payload.annotation_specs,
                        strict=False,
                    )
                    if spec.annotation_type == ANNOTATION_TYPE_NAMED_VIEW
                },
            )
            self._annotation_writes.project_inserted_annotations(
                annotation_uids,
                list(payload.annotation_specs),
                ref_remap=ref_remap,
            )
        return True

    def _project_mdb_plan_items_deleted(
        self,
        takeoff_uids: list[str],
        annotations: list[tuple[str, str]],
        *,
        page_uids: tuple[str, ...],
        condition_uids: tuple[str, ...],
    ) -> None:
        if takeoff_uids:
            removed_pages = self._data_svc.remove_takeoffs(takeoff_uids)
            self._publish_takeoffs_changed_for_pages(
                self._unique_ordered((*removed_pages, *page_uids)),
                takeoff_uids,
                condition_uids=condition_uids,
            )
        if annotations:
            self._annotation_writes.project_deleted_annotations(
                annotations,
                page_uids=list(page_uids),
            )

    def _paste_payload_for_current_scales(
        self,
        payload: PlanItemsPastePayload,
        takeoff_scales: dict[str, PageScale],
        annotation_scales: dict[str, PageScale],
    ) -> PlanItemsPastePayload:
        return replace(
            payload,
            takeoff_specs=tuple(
                self._takeoff_specs_for_current_scales(
                    list(payload.takeoff_specs),
                    takeoff_scales,
                )
            ),
            annotation_specs=tuple(
                self._annotation_specs_for_current_scales(
                    list(payload.annotation_specs),
                    annotation_scales,
                )
            ),
        )

    def _queue_sql_plan_items_paste(
        self,
        bid_ref,
        page_uid: str,
        area_uid: str | None,
        regulars: list,
        holes: list,
        annotations: list,
    ) -> None:
        prepared = self._prepare_plan_items_paste(
            bid_ref,
            page_uid,
            area_uid,
            regulars,
            holes,
            annotations,
        )
        if prepared is None:
            return
        payload, dependencies, source_anchor, pasted_anchor = prepared
        self._queue_sql_plan_items_paste_payload(
            bid_ref,
            page_uid,
            payload,
            dependencies,
            source_anchor=source_anchor,
            pasted_anchor=pasted_anchor,
        )

    def _queue_sql_plan_items_paste_payload(
        self,
        bid_ref,
        page_uid: str,
        payload: PlanItemsPastePayload,
        dependencies: tuple[ResourceRef, ...],
        *,
        source_anchor=None,
        pasted_anchor=None,
    ) -> None:
        with self.sql_edit_preparation(bid_ref.file_path) as preparation:
            takeoff_scales = self._capture_item_page_scales(list(payload.takeoff_specs))
            annotation_scales = self._capture_item_page_scales(
                list(payload.annotation_specs)
            )
            page_identities = self._capture_page_identities((page_uid,))
            history_token = preparation.begin_forward_mutation(self._undo_svc, bid_ref)
            previous_selection = set(self._plan_view.get_selected_uids())
            previous_takeoff_selection, previous_annotation_selection = (
                self._plan_identities_for_keys(previous_selection)
            )
            preparation.on_failure(
                lambda: self._plan_view.set_selected_uids(previous_selection)
            )
            self._plan_view.clear_selection()
            selection_revision = self._plan_view.begin_deferred_selection()
        if preparation.failed:
            return
        handler_ref = weakref.ref(self)

        def restore_selection(handler) -> None:
            if (
                handler._plan_context_is_current(bid_ref, (page_uid,), page_identities)
                and handler._plan_view.selection_revision == selection_revision
            ):
                handler._plan_view.set_selected_uids(
                    handler._current_plan_keys_for_identities(
                        previous_takeoff_selection, previous_annotation_selection
                    )
                )

        def complete(result: QueuedMutationResult) -> None:
            handler = handler_ref()
            if handler is None:
                return
            if handler._sql_completion_was_applied(result):
                return
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            if result.outcome_status != MutationOutcomeStatus.COMMITTED:
                handler._settle_refused_edit(
                    history_token,
                    lambda: handler._notify_lost_edit(result, (page_uid,)),
                    lambda: restore_selection(handler),
                )
                return
            takeoff_map, annotation_map = handler._created_uid_maps(result)
            selected = handler._selection_keys_for_paste_maps(
                payload,
                takeoff_map,
                annotation_map,
            )
            active_bid = handler._ui_state.get_selected_bid_ref()
            if (
                active_bid == bid_ref
                and handler._plan_context_is_current(
                    bid_ref, (page_uid,), page_identities
                )
                and handler._plan_view.selection_revision == selection_revision
            ):
                handler._plan_view.set_selected_uids(selected)
                if source_anchor and selected:
                    ordered_selection = list(takeoff_map.values())
                    ordered_selection.extend(
                        sorted(selected.difference(ordered_selection))
                    )
                    handler._plan_view.mark_intelligent_paste_drag_pending(
                        ordered_selection,
                        source_anchor,
                        pasted_anchor_ost=pasted_anchor,
                    )
            if handler._undo_svc.is_forward_mutation_current(
                history_token
            ) and handler._page_identities_are_current((page_uid,), page_identities):
                handler._push_sql_paste_history(
                    bid_ref,
                    handler._committed_paste_history_payload(payload, result),
                    takeoff_map,
                    annotation_map,
                    takeoff_scales=takeoff_scales,
                    annotation_scales=annotation_scales,
                )
                handler._undo_svc.bind_latest_history_to_forward_mutation(history_token)
            handler._mark_sql_completion_applied(result)
            handler._undo_svc.finish_forward_mutation(history_token)

        try:
            self._write_svc.queue_plan_items_paste(
                bid_ref.file_path,
                payload,
                complete,
                dependency_resources=dependencies,
            )
        except ActiveBidLockedError:
            logger.warning("SQL plan item paste blocked: the active bid is locked")
            complete(locked_bid_refusal_result(bid_ref.file_path))
        except Exception as error:
            self._unwind_failed_submission(
                complete, bid_ref.file_path, error, history_token=history_token
            )
            raise

    def _prepare_plan_items_paste(
        self,
        bid_ref,
        page_uid: str,
        area_uid: str | None,
        regulars: list,
        holes: list,
        annotations: list,
    ):
        source_bid_uid = str(self._clipboard_svc.source_bid_uid or bid_ref.bid_uid)
        source_takeoffs = regulars + holes
        paste_dx, paste_dy, source_anchor = self._paste_translation(
            regulars,
            annotations,
        )
        takeoff_specs = tuple(
            InsertTakeoffSpec(
                condition_uid=str(item.condition_uid),
                page_uid=page_uid,
                area_uid=area_uid,
                position=self._translate_position(item.position, paste_dx, paste_dy),
                parent_uid=item.parent_uid,
                curve=item.curve,
                rotation=item.rotation,
                is_negative=item.is_negative,
                raw_extras=dict(self._clipboard_svc.get_extras(item.uid)),
                source_bid_uid=source_bid_uid,
            )
            for item in source_takeoffs
        )
        source_uids = {str(item.uid) for item in source_takeoffs}
        external_indexes = [
            index
            for index, item in enumerate(source_takeoffs)
            if item.is_hole and str(item.parent_uid) not in source_uids
        ]
        if external_indexes:
            conditions = (
                self._data_svc.get_bid_conditions()
                if source_bid_uid == str(bid_ref.bid_uid)
                else self._clipboard_svc.conditions
            )
            parents, valid = self._plan_view.resolve_pasted_child_parents(
                [source_takeoffs[index] for index in external_indexes],
                [takeoff_specs[index].position for index in external_indexes],
                conditions,
            )
            if not valid:
                return None
            replacement_parents = dict(
                zip(external_indexes, (uid for uid, _valid in parents), strict=False)
            )
            takeoff_specs = tuple(
                (
                    replace(spec, parent_uid=replacement_parents[index])
                    if index in replacement_parents
                    else spec
                )
                for index, spec in enumerate(takeoff_specs)
            )
        annotation_specs = [
            InsertAnnotationSpec(
                page_uid=page_uid,
                annotation_type=item.annotation_type,
                position=translate_annotation_position(item, paste_dx, paste_dy),
                color=item.color,
                width=item.width,
                properties=dict(item.properties),
                layer_uid=item.layer_uid,
            )
            for item in annotations
        ]
        annotations, annotation_specs = (
            self._annotation_writes.filter_copyable_annotations(
                annotations,
                annotation_specs,
            )
        )
        if not source_takeoffs and not annotations:
            return None
        self._annotation_writes.apply_default_annotation_layer(
            bid_ref, annotation_specs
        )
        payload = PlanItemsPastePayload(
            source_bid_uid=source_bid_uid,
            destination_bid_uid=str(bid_ref.bid_uid),
            takeoff_source_uids=tuple(str(item.uid) for item in source_takeoffs),
            takeoff_specs=self._drawn_specs_at_project_scale(takeoff_specs),
            takeoff_external_parent_sources=tuple(
                str(source_takeoffs[index].uid) for index in external_indexes
            ),
            annotation_source_uids=tuple(
                annotation_resource_id(item.annotation_type, item.uid)
                for item in annotations
            ),
            annotation_specs=self._drawn_specs_at_project_scale(annotation_specs),
        )
        dependencies = tuple(
            sorted(
                {
                    *(
                        ResourceRef(
                            "condition",
                            str(spec.condition_uid),
                            int(source_bid_uid),
                        )
                        for spec in takeoff_specs
                        if source_bid_uid != str(bid_ref.bid_uid)
                    ),
                    *(
                        ResourceRef("layer", str(spec.layer_uid), int(bid_ref.bid_uid))
                        for spec in annotation_specs
                        if spec.layer_uid
                    ),
                }
            )
        )
        return (
            payload,
            dependencies,
            source_anchor,
            offset_paste_anchor(source_anchor, paste_dx, paste_dy),
        )

    def _selection_keys_for_paste_maps(
        self,
        payload: PlanItemsPastePayload,
        takeoff_map: dict[str, str],
        annotation_map: dict[str, str],
    ) -> set[str]:
        selected = set(takeoff_map.values())
        annotation_type_by_source = {
            source_uid: spec.annotation_type
            for source_uid, spec in zip(
                payload.annotation_source_uids,
                payload.annotation_specs,
                strict=False,
            )
        }
        selected.update(
            self._plan_view.find_annotation_keys_by_uid_type(
                {
                    (uid, annotation_type_by_source[source_uid])
                    for source_uid, uid in annotation_map.items()
                }
            )
        )
        return selected

    def _push_sql_paste_history(
        self,
        bid_ref,
        payload: PlanItemsPastePayload,
        takeoff_map: dict[str, str],
        annotation_map: dict[str, str],
        *,
        takeoff_scales=None,
        annotation_scales=None,
    ) -> None:
        targets = self._takeoff_restore_history_targets(bid_ref, payload, takeoff_map)
        parents = self._history_parent_targets(
            bid_ref,
            payload.takeoff_source_uids,
            payload.takeoff_specs,
            external_parent_sources=payload.takeoff_external_parent_sources,
        )
        annotation_targets = self._annotation_restore_history_targets(
            bid_ref, payload, annotation_map
        )
        hotlink_views = self._payload_hotlink_view_dependencies(bid_ref, payload)
        current = {
            "suspended_targets": (),
            "suspended_annotations": (),
        }
        page_uids = tuple(
            dict.fromkeys(
                spec.page_uid
                for spec in (*payload.takeoff_specs, *payload.annotation_specs)
            )
        )
        if takeoff_scales is None:
            takeoff_scales = self._capture_takeoff_spec_scales(
                list(payload.takeoff_specs)
            )
        if annotation_scales is None:
            annotation_scales = self._capture_annotation_spec_scales(
                list(payload.annotation_specs)
            )

        def undo_submit(done) -> None:
            def deleted(result: QueuedMutationResult) -> None:
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    current["suspended_annotations"] = (
                        self._undo_svc.suspend_deleted_annotations(
                            bid_ref, tuple(annotation_targets.values())
                        )
                    )
                    current["suspended_targets"] = (
                        self._undo_svc.suspend_deleted_takeoffs(
                            bid_ref, tuple(targets.values())
                        )
                    )
                done(result)

            self._write_svc.queue_plan_items_delete(
                bid_ref.file_path,
                bid_ref.bid_uid,
                [target.uid for target in targets.values()],
                self._annotation_history_keys(annotation_targets),
                deleted,
                page_uids=page_uids,
            )

        def redo_submit(done) -> None:
            def completed(result: QueuedMutationResult) -> None:
                if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                    next_takeoffs, next_annotations = self._created_uid_maps(result)
                    self._rebind_restored_takeoff_history(
                        bid_ref,
                        targets,
                        next_takeoffs,
                        current["suspended_targets"],
                    )
                    self._rebind_restored_annotation_history(
                        bid_ref,
                        annotation_targets,
                        next_annotations,
                        current["suspended_annotations"],
                    )
                done(result)

            redo_payload = self._paste_payload_for_current_scales(
                payload, takeoff_scales, annotation_scales
            )
            redo_payload = self._paste_payload_with_history_parents(
                redo_payload, parents
            )
            redo_payload = self._payload_with_hotlink_views(redo_payload, hotlink_views)
            self._write_svc.queue_plan_items_paste(
                bid_ref.file_path,
                redo_payload,
                completed,
            )

        self._undo_svc.push_for_bid(
            bid_ref,
            undo_submit,
            redo_submit,
            takeoff_targets=(*targets.values(), *parents.values()),
            annotation_targets=(
                *annotation_targets.values(),
                *retained_hotlink_view_targets(hotlink_views),
            ),
            dependencies=self._condition_history_dependencies(payload.takeoff_specs),
        )

    def _paste_translation(
        self, regulars: list, annotations: list
    ) -> tuple[float, float, tuple | None]:
        step = (
            self._plan_view.snap_increments
            if self._plan_view.snap_increments > 0
            else 1.0
        )
        if not self._plan_view.intelligent_paste_enabled:
            return step, step, None
        source_anchor = self._paste_source_anchor(regulars, annotations)
        if source_anchor is None:
            return step, step, None
        mouse_anchor = self._plan_view.current_mouse_ost_position()
        if mouse_anchor is None:
            return 0.0, 0.0, source_anchor
        return (
            mouse_anchor[0] - source_anchor[0],
            mouse_anchor[1] - source_anchor[1],
            source_anchor,
        )

    def _paste_source_anchor(self, regulars: list, annotations: list) -> tuple | None:
        for takeoff in regulars:
            if len(takeoff.position) >= _POINT_COORDINATE_COUNT:
                return float(takeoff.position[0]), float(takeoff.position[1])
        for annotation in annotations:
            anchor = annotation_paste_anchor(annotation)
            if anchor is not None:
                return anchor
        return None

    def _translate_position(self, position: list, dx: float, dy: float) -> list:
        translated = list(position)
        for i in range(0, len(translated) - 1, 2):
            translated[i] += dx
            translated[i + 1] += dy
        return translated

    def _is_condition_placeable(self, condition_uid: str) -> bool:
        condition = self._data_svc.get_bid_conditions().get(condition_uid)
        return bool(condition and condition.layer_visible)

    def _target_place_condition_uids(self, active_uid: str, place_uids: list) -> list:
        conditions = self._data_svc.get_bid_conditions()
        active = conditions.get(active_uid)
        if not active or not active.layer_visible:
            return [active_uid]
        target_uids = []
        seen = set()
        for uid in [*list(place_uids or []), active_uid]:
            if not uid or uid in seen:
                continue
            seen.add(uid)
            condition = conditions.get(uid)
            if (
                condition
                and condition.layer_visible
                and condition.condition_type == active.condition_type
            ):
                target_uids.append(uid)
        return target_uids or [active_uid]
