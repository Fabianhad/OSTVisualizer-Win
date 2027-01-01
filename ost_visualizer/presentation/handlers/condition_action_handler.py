import logging
import weakref
from collections.abc import Callable
from dataclasses import dataclass, fields as dataclass_fields, replace
from functools import wraps
from types import SimpleNamespace

from PySide6.QtCore import QSignalBlocker
from shiboken6 import isValid

from ...application.dtos.active_bid_locked_error import ActiveBidLockedError
from ...application.dtos.collaboration_dtos import (
    ChangeOperation,
    EditLeaseResult,
    MutationOutcomeStatus,
    MutationRejectionReason,
    QueuedMutationResult,
    ResourceRef,
)
from ...application.dtos.condition_takeoff_reassignment import (
    ConditionTakeoffReassignment,
)
from ...application.dtos.create_condition_result import CreatedConditionProjection
from ...application.dtos.create_condition_spec_dto import CreateConditionSpec
from ...application.dtos.update_condition_dto import (
    UpdateConditionDto,
    UpdateConditionResultDto,
)
from ...application.events.app_events import AppEvents
from ...domain.entities.bid import Bid
from ...domain.entities.condition import Condition
from ...domain.entities.layer import (
    BidLayer,
    Layer,
    normalize_layer_name,
    with_saved_layer,
)
from ...domain.entities.pattern import TRANSPARENT as PAT_TRANSPARENT
from ...domain.services.dimension_format_service import mm_to_inches
from ...shared.texts import (
    BULK_WRITE_HELPERS_LABEL_CONDITIONS,
    CREATE_CONDITION_SPEC_DTO_LABEL_UNTITLED,
)
from ..dialogs.edit_condition_dialog import (
    TYPE_DEFAULTS,
    EditConditionDialog,
    EditConditionDialogDependencies,
    EditConditionDialogFlags,
)
from ..errors import (
    condition_type_usage_could_not_be_read,
    reassignment_requires_its_captured_plan_context,
)
from ..managers.ui_access_manager import Feature
from ..services.modal_edit_lease_session import ModalEditLeaseSession
from ..texts import (
    CONDITION_ACTION_HANDLER_LABEL_NEW_FOLDER_NUMBERED,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_CREATE_CONDITION,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_CREATE_THE_CONDITION_FOLDER,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_CONDITION_FOLDERS,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITION,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITION_FOLDER,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITIONS,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_THE_CONDITION,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_THE_CONDITIONS,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_RENAME_THE_CONDITION_FOLDER,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_RENUMBER_CONDITIONS,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_CONDITION,
    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_PENDING_VISUAL_STATE,
    CONDITION_ACTION_HANDLER_MESSAGE_RENUMBER_ALL_THE_CONDITIONS_USING_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_AUTHORITATIVE_CONDITION,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_EDIT_ACCESS,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_COMMITTED_CONDITION_RESULT_WAS_INCOMPLETE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_TYPE_WAS_CREATED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_CREATED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_DELETED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_DUPLICATED_BUT_THE_CONDITIONS,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_MOVED_BUT_THE_CONDITIONS,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_UPDATED_BUT_THE_CONDITIONS,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITIONS_WERE_DELETED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITIONS_WERE_RENUMBERED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_CREATED_BUT_THE_CONDITIONS,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_DELETED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_RENAMED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDERS_WERE_DELETED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_LAYER_WAS_CREATED_BUT_THE,
    CONDITION_ACTION_HANDLER_MESSAGE_THE_OPERATION_COULD_NOT_COMPLETE_RELOAD,
    CONDITION_ACTION_HANDLER_TITLE_CONDITION_TYPES,
    CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION,
    CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION_FOLDER,
    CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITION_FOLDERS,
    CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITIONS,
    CONDITION_ACTION_HANDLER_TITLE_DELETE_FOLDER,
    CONDITION_ACTION_HANDLER_TITLE_DELETE_LAYER,
    CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_AND_REASSIGN_TAKEOFF,
    CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_CONDITIONS,
    CONDITION_ACTION_HANDLER_TITLE_MOVE_CONDITION,
    CONDITION_ACTION_HANDLER_TITLE_MOVE_CONDITIONS,
    CONDITION_ACTION_HANDLER_TITLE_MOVE_LAYER,
    CONDITION_ACTION_HANDLER_TITLE_NEW_LAYER,
    CONDITION_ACTION_HANDLER_TITLE_PASTE_CONDITIONS,
    CONDITION_ACTION_HANDLER_TITLE_REFRESH_ERROR,
    CONDITION_ACTION_HANDLER_TITLE_RENAME_CONDITION,
    CONDITION_ACTION_HANDLER_TITLE_RENAME_CONDITION_FOLDER,
    CONDITION_ACTION_HANDLER_TITLE_RENAME_LAYER,
    CONDITION_ACTION_HANDLER_TITLE_RENUMBER_CONDITIONS,
    CONDITION_ACTION_HANDLER_TITLE_SAVE_CONDITION,
    CONDITION_ACTION_HANDLER_TITLE_UPDATE_CONDITIONS,
    COVER_SHEET_DIALOG_LABEL_NEW_FOLDER,
    EDIT_CONDITION_DIALOG_TITLE_EDIT_CONDITION_PROPERTIES,
    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
    LAYERS_DIALOG_TITLE_LAYERS,
    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ,
    UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING,
)
from ..utils.changed_name import shown_name, with_shown_names
from ..utils.lock_refusal import (
    notify_values_may_be_stale,
    publish_lost_edit,
    refused_local_save_result,
)
from ..utils.messagebox import (
    DB_LOCKED_HINT,
    confirm,
    confirm_delete_conditions,
    confirm_multi_delete,
    queued_change_failure_message,
    show_error,
    show_warning,
)
from ..utils.ost_blocking import exec_with_ost_blocking
from ..utils.plan_edit_preparation import PlanEditPreparation
from ..utils.qt_lifecycle import delete_later_if_valid
from ..utils.saved_entry_list import (
    SavedEntryList,
    created_condition_types,
    nothing_to_note,
)
from ..utils.uncertain_save import raise_uncertain_save, save_or_reload

logger = logging.getLogger(__name__)
_SKIPPED_DUPLICATE = SimpleNamespace(
    value=[], refresh_failed=False, write_success=False, user_message=""
)


def blocked_condition_type_delete_uids(
    write_service, file_path: str, condition_type_uids: list
) -> set[str]:
    result = write_service.validate_condition_types_delete(
        file_path, condition_type_uids
    )
    if result.failure_reason == "condition_type_usage_unavailable":
        raise condition_type_usage_could_not_be_read()
    return {str(uid) for uid in result.blocked_uids}


def _always_current() -> bool:
    return True


def _owned_values(owner):
    if isinstance(owner, Bid):
        return replace(
            owner,
            page_count=0,
            condition_count=0,
            folders={},
            pages_without_folder=[],
        )
    if isinstance(owner, Condition):
        return replace(owner, layer_visible=True)
    return owner


@dataclass
class _ConditionCreateState:
    bid_ref: object
    write_service: object
    sidebar: object
    bid_owner: object
    folder_uid: str
    folder_owners: dict | None
    folder_values: dict | None
    synthetic: Condition
    metric: bool
    default_layer_uid: str | None
    created_uid: str | None = None
    created_refresh_failed: bool = False
    created_owner_valid: bool = False
    created_condition_owner: Condition | None = None


@dataclass
class _ConditionEditState:
    bid_ref: object
    write_service: object
    sidebar: object
    bid_owner: object
    condition_owners: dict
    condition_values: dict
    lease_session: ModalEditLeaseSession | None
    dialog: EditConditionDialog | None = None


@dataclass(frozen=True)
class _ConditionEditRequest:
    bid_ref: object
    write_service: object
    sidebar: object
    bid_owner: object
    requested_uids: tuple[str, ...]
    ordered_uids: tuple[str, ...]
    bid_locked: bool
    uses_sql_queue: bool
    lease_session: ModalEditLeaseSession | None


@dataclass(frozen=True)
class _ConditionDuplicateRequest:
    bid_ref: object
    write_service: object
    condition_uids: list
    sidebar: object
    reassign_takeoffs: ConditionTakeoffReassignment | None
    context_is_current: Callable[[], bool] | None
    options: dict
    old_updates: list


@dataclass(frozen=True)
class _DuplicateReassignment:
    property_complete: Callable | None = None
    abort: Callable[[], None] | None = None
    selection_is_current: Callable[[], bool] = _always_current
    finish_is_current: Callable[[], bool] = _always_current


def _reloads_after_a_failed_commit(edit: Callable) -> Callable:
    @wraps(edit)
    def run(handler: "ConditionActionHandler", *args, **options) -> None:
        bid_ref = handler._ui_state.get_selected_bid_ref()
        handler._save_or_reload(bid_ref, lambda: edit(handler, *args, **options))

    return run


class ConditionActionHandler:
    def __init__(
        self,
        coordinator,
        project_write_service,
        project_read_service,
        project_data,
        ui_state_manager,
        workspace_state_model,
    ):
        self._coordinator = coordinator
        self._write_service = project_write_service
        self._read_service = project_read_service
        self._project_data = project_data
        self._ui_state = ui_state_manager
        self._workspace_state_model = workspace_state_model
        self._pending_sql_operations: set[tuple[str, ...]] = set()

    def _get_bid_ref_and_write_service(self):
        bid_ref = self._ui_state.get_selected_bid_ref()
        if not bid_ref:
            return None, None
        return bid_ref, self._write_service

    def _flush_deferred_for_bid(self, bid_ref) -> bool:
        return self._coordinator.flush_deferred_for_file(bid_ref.file_path)

    def _save_or_reload(
        self,
        bid_ref,
        save: Callable[[], object],
        show: Callable[[str], None] | None = None,
    ) -> object | None:
        return save_or_reload(
            save,
            lambda: self._coordinator.recover_uncertain_save(bid_ref.file_path, show),
        )

    def _save_for_dialog(self, bid_ref, save: Callable[[], object]) -> object:
        return self._save_or_reload(bid_ref, save, raise_uncertain_save)

    def _save_condition_for_dialog(self, bid_ref, save: Callable[[], object]) -> object:
        uncertain = []
        result = self._save_or_reload(bid_ref, save, uncertain.append)
        if result is None:
            return UpdateConditionResultDto(success=False, error=uncertain[0])
        return result

    def _is_metric(self) -> bool:
        bid = self._project_data.get_current_bid()
        return bool(bid and bid.measure_base == 1)

    @staticmethod
    def _type_default_inches(type_defaults: dict, key: str, metric: bool) -> float:
        if metric:
            return mm_to_inches(type_defaults.get(f"{key}_metric", 100.0))
        return type_defaults.get(key, 4.0)

    def _uses_sql_queue(self, bid_ref) -> bool:
        return self._write_service.uses_sql_collaboration_mutations(bid_ref.file_path)

    def _submit_sql_condition_operation(
        self,
        bid_ref,
        operation_key: tuple[str, ...],
        title: str,
        submit,
        on_committed=None,
        on_failed=None,
        on_blocked=None,
    ) -> bool:
        key = (
            str(bid_ref.file_path),
            str(bid_ref.bid_uid),
            *(str(value) for value in operation_key),
        )
        if key in self._pending_sql_operations:
            return False
        self._pending_sql_operations.add(key)
        handler_ref = weakref.ref(self)
        terminal_delivered = False

        def complete(result: QueuedMutationResult) -> None:
            nonlocal terminal_delivered
            handler = handler_ref()
            if handler is None or terminal_delivered:
                return
            if result.outcome_status in {
                MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
            }:
                return
            terminal_delivered = True
            handler._pending_sql_operations.discard(key)
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                if on_committed is not None:
                    on_committed(result)
                return
            handler._coordinator.present_queued_mutation_error(
                bid_ref.file_path,
                title,
                result,
            )
            if on_failed is not None:
                on_failed(result)
            if (
                result.rejection_reason == MutationRejectionReason.BID_LOCKED
                and on_blocked is not None
            ):
                on_blocked()

        try:
            submit(complete)
        except ActiveBidLockedError:
            terminal_delivered = True
            self._pending_sql_operations.discard(key)
            logger.warning("%s blocked: the active bid is locked", title)
            self._coordinator.tell_bid_locked_before_the_save()
            if on_blocked is not None:
                on_blocked()
            return False
        except (RuntimeError, ValueError) as exc:
            terminal_delivered = True
            self._pending_sql_operations.discard(key)
            show_warning(
                self._coordinator.conditions_sidebar.window(),
                title,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        except Exception:
            terminal_delivered = True
            self._pending_sql_operations.discard(key)
            raise
        return True

    def _is_current_bid(self, bid_ref) -> bool:
        return self._ui_state.get_selected_bid_ref() == bid_ref

    def _capture_bid_owner(self, bid_ref):
        return self._project_data.get_bid(bid_ref)

    def _bid_owner_is_current(self, bid_ref, bid_owner) -> bool:
        return bool(
            bid_owner is not None
            and self._is_current_bid(bid_ref)
            and self._project_data.get_bid(bid_ref) is bid_owner
        )

    def _capture_resource_owners(
        self,
        resources: dict[str, object],
        resource_uids,
    ) -> dict[str, object]:
        owners = {
            str(uid): resources.get(str(uid)) for uid in resource_uids if str(uid)
        }
        if any(owner is None for owner in owners.values()):
            return {}
        return owners

    def _resource_owners_are_current(
        self,
        bid_ref,
        owners: dict[str, object],
        current: dict[str, object],
    ) -> bool:
        if not self._is_current_bid(bid_ref):
            return False
        return bool(owners) and all(
            current.get(uid) is owner for uid, owner in owners.items()
        )

    def _bid_interaction_still_allowed(
        self,
        bid_ref,
        bid_owner,
        feature: Feature,
    ) -> bool:
        return self._bid_owner_is_current(
            bid_ref,
            bid_owner,
        ) and self._coordinator.ui_access_manager.is_allowed(feature)

    def _action_still_allowed(self, bid_ref, feature: Feature) -> bool:
        return self._is_current_bid(
            bid_ref
        ) and self._coordinator.ui_access_manager.is_allowed(feature)

    def _confirmed_action_allowed_or_lock_told(self, bid_ref, feature: Feature) -> bool:
        if self._action_still_allowed(bid_ref, feature):
            return True
        if (
            self._is_current_bid(bid_ref)
            and self._coordinator.ui_access_manager.is_bid_locked()
            and self._uses_sql_queue(bid_ref)
        ):
            self._coordinator.tell_bid_locked_before_the_save()
        return False

    def _loaded_bid_layers(self):
        if self._project_data.are_bid_layers_unread():
            return None
        return self._project_data.get_bid_layer_snapshot()

    def _layer_dialog_callbacks(self, bid_ref, write_service) -> dict:
        uses_sql_queue = self._uses_sql_queue(bid_ref)

        shown_layers = SavedEntryList(
            self._loaded_bid_layers
            if uses_sql_queue
            else lambda: self._read_service.read_bid_layers_to_edit(
                bid_ref.file_path, bid_ref.bid_uid
            ),
            lambda: self._warn_list_unread(
                LAYERS_DIALOG_TITLE_LAYERS,
                LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
            ),
        )

        def insert_layer(name, after_sequence):
            layer_uid = self._insert_layer_from_dialog(
                bid_ref, write_service, name, after_sequence, shown_layers.note_told
            )
            if layer_uid:
                saved = BidLayer(
                    uid=layer_uid,
                    bid_uid=bid_ref.bid_uid,
                    name=name,
                    show=True,
                    sequence=after_sequence + 1,
                )
                shown_layers.keep(with_saved_layer(shown_layers.entries, saved))
            return layer_uid

        def update_layer_visibility_deferred(layer_uid, show):
            return self._coordinator.update_layer_visibility_deferred(layer_uid, show)

        def update_all_layers_visibility_deferred(show):
            return self._coordinator.update_all_layers_visibility_deferred(show)

        callbacks = {
            "layer_reload_fn": shown_layers.read,
            "layer_list_closed_fn": shown_layers.note_closed,
            "stored_layer_name_fn": self._project_data.get_stored_layer_name,
            "layer_used_uids_fn": (
                self._project_data.get_layer_uids_in_use
                if uses_sql_queue
                else lambda: self._read_service.get_layer_uids_in_use(
                    bid_ref.file_path, bid_ref.bid_uid
                )
            ),
            "layer_insert_fn": insert_layer,
            "layer_delete_many_fn": lambda layer_uids: self._save_for_dialog(
                bid_ref,
                lambda: write_service.delete_layers(bid_ref.file_path, layer_uids),
            ),
            "layer_update_show_fn": update_layer_visibility_deferred,
            "layer_update_all_show_fn": update_all_layers_visibility_deferred,
            "layer_update_name_fn": lambda layer_uid, name: self._save_for_dialog(
                bid_ref,
                lambda: write_service.update_layer_name_result(
                    bid_ref.file_path,
                    layer_uid,
                    name,
                    shown_name(shown_layers.entries, layer_uid),
                ),
            ),
            "layer_move_fn": lambda layer_uid, neighbor_uid: self._save_for_dialog(
                bid_ref,
                lambda: write_service.swap_layer_sequence_result(
                    bid_ref.file_path, layer_uid, neighbor_uid
                ),
            ),
        }
        if uses_sql_queue:
            callbacks.update(
                {
                    "layer_insert_async_fn": lambda name, after_sequence, completed: (
                        self._submit_sql_layer_operation(
                            bid_ref,
                            ("insert_layer", str(name)),
                            CONDITION_ACTION_HANDLER_TITLE_NEW_LAYER,
                            lambda callback: write_service.queue_layer_insert(
                                bid_ref.file_path,
                                bid_ref.bid_uid,
                                name,
                                after_sequence,
                                callback,
                            ),
                            completed,
                            lambda result: (
                                result.authoritative_result.created_resource_ids[0]
                                if result.authoritative_result
                                and len(
                                    result.authoritative_result.created_resource_ids
                                )
                                == 1
                                else None
                            ),
                        )
                    ),
                    "layer_delete_many_async_fn": lambda layer_uids, completed: (
                        self._submit_sql_layer_operation(
                            bid_ref,
                            ("delete_layers", *layer_uids),
                            CONDITION_ACTION_HANDLER_TITLE_DELETE_LAYER,
                            lambda callback: write_service.queue_layers_delete(
                                bid_ref.file_path,
                                bid_ref.bid_uid,
                                layer_uids,
                                callback,
                            ),
                            completed,
                        )
                    ),
                    "layer_update_name_async_fn": lambda layer_uid, name, completed: (
                        self._submit_sql_layer_operation(
                            bid_ref,
                            ("rename_layer", str(layer_uid)),
                            CONDITION_ACTION_HANDLER_TITLE_RENAME_LAYER,
                            lambda callback: write_service.queue_layer_rename(
                                bid_ref.file_path,
                                bid_ref.bid_uid,
                                layer_uid,
                                name,
                                callback,
                            ),
                            completed,
                        )
                    ),
                    "layer_move_async_fn": lambda layer_uid, neighbor_uid, completed: (
                        self._submit_sql_layer_operation(
                            bid_ref,
                            ("move_layer", str(layer_uid)),
                            CONDITION_ACTION_HANDLER_TITLE_MOVE_LAYER,
                            lambda callback: write_service.queue_layer_reorder(
                                bid_ref.file_path,
                                bid_ref.bid_uid,
                                layer_uid,
                                neighbor_uid,
                                callback,
                            ),
                            completed,
                        )
                    ),
                }
            )
        return callbacks

    def _submit_sql_layer_operation(
        self,
        bid_ref,
        operation_key: tuple[str, ...],
        title: str,
        submit,
        completed,
        value_from_result=lambda _result: None,
    ) -> bool:
        return self._submit_sql_condition_operation(
            bid_ref,
            operation_key,
            title,
            submit,
            lambda result: completed(True, value_from_result(result)),
            lambda _result: completed(False, None),
        )

    def _insert_layer_from_dialog(
        self,
        bid_ref,
        write_service,
        name: str,
        after_sequence: int,
        note_told: Callable[[], None],
    ) -> str | None:
        result = self._save_for_dialog(
            bid_ref,
            lambda: write_service.insert_layer_result(
                bid_ref.file_path, bid_ref.bid_uid, name, after_sequence
            ),
        )
        if not result.write_success or not result.value:
            return None
        if result.refresh_failed:
            note_told()
            self._warn_list_unread(
                CONDITION_ACTION_HANDLER_TITLE_REFRESH_ERROR,
                CONDITION_ACTION_HANDLER_MESSAGE_THE_LAYER_WAS_CREATED_BUT_THE,
            )
            self._coordinator.show_saved_layer(
                bid_ref, str(result.value), name, after_sequence
            )
        return str(result.value)

    def _warn_list_unread(self, title: str, message: str) -> None:
        sidebar = self._coordinator.conditions_sidebar
        show_warning(sidebar.window() if sidebar else None, title, message)

    def _save_condition_types_from_dialog(
        self,
        bid_ref,
        write_service,
        changes,
        note_told: Callable[[], None] = nothing_to_note,
    ):
        if not self._flush_deferred_for_bid(bid_ref):
            return None
        result = self._save_for_dialog(
            bid_ref,
            lambda: write_service.save_condition_types_result(
                bid_ref.file_path, changes
            ),
        )
        if not result.write_success:
            return None
        if result.refresh_failed:
            message = (
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED
            )
            if changes.get("new"):
                message = CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_TYPE_WAS_CREATED_BUT_THE
                note_told()
            self._warn_condition_type_refresh_failed(message)
        return result.value

    def _save_condition_types_async_from_dialog(
        self,
        bid_ref,
        write_service,
        changes,
        completed,
    ) -> bool:
        def committed(result: QueuedMutationResult) -> None:
            authoritative = result.authoritative_result
            maps = dict(authoritative.created_uid_maps) if authoritative else {}
            completed(True, dict(maps.get("condition_types", ())))

        return self._submit_sql_condition_operation(
            bid_ref,
            ("condition_types",),
            CONDITION_ACTION_HANDLER_TITLE_CONDITION_TYPES,
            lambda callback: write_service.queue_condition_types_save(
                bid_ref.file_path,
                changes,
                callback,
            ),
            committed,
            lambda _result: completed(False, None),
        )

    def _warn_condition_type_refresh_failed(
        self,
        message: str = CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_TYPE_CHANGES_WERE_SAVED,
    ) -> None:
        parent = (
            self._coordinator.conditions_sidebar.window()
            if self._coordinator.conditions_sidebar
            else None
        )
        show_warning(
            parent,
            CONDITION_ACTION_HANDLER_TITLE_REFRESH_ERROR,
            message,
        )

    def _blocked_condition_type_delete_uids_from_dialog(
        self, bid_ref, write_service, condition_type_uids: list
    ):
        return blocked_condition_type_delete_uids(
            write_service, bid_ref.file_path, condition_type_uids
        )

    def _delete_condition_types_from_dialog(
        self, bid_ref, write_service, condition_type_uids: list
    ):
        if not self._flush_deferred_for_bid(bid_ref):
            return None
        result = self._save_for_dialog(
            bid_ref,
            lambda: write_service.delete_condition_types_result(
                bid_ref.file_path, condition_type_uids
            ),
        )
        if result.refresh_failed:
            self._warn_condition_type_refresh_failed()
        return result

    def _read_dialog_lists(self, bid_ref, uses_sql_queue: bool, title: str):
        if uses_sql_queue:
            cdn_types = self._project_data.get_cdn_types()
            layers = self._loaded_bid_layers()
        else:
            cdn_types = self._read_service.read_cdn_types(bid_ref.file_path)
            layers = self._read_service.read_bid_layers_to_edit(
                bid_ref.file_path, bid_ref.bid_uid
            )
        unread = [
            message
            for values, message in (
                (layers, LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ),
                (
                    cdn_types,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ,
                ),
            )
            if values is None
        ]
        if unread:
            show_warning(
                self._coordinator.conditions_sidebar.window(), title, "\n".join(unread)
            )
            return None
        return cdn_types, layers

    def _condition_type_dialog_callbacks(
        self, bid_ref, write_service, uses_sql_queue: bool, condition_types=()
    ) -> dict:
        def read_condition_types():
            values = (
                self._project_data.get_cdn_types()
                if uses_sql_queue
                else self._read_service.read_cdn_types(bid_ref.file_path)
            )
            return None if values is None else list(values.values())

        shown_types = SavedEntryList(
            read_condition_types,
            lambda: self._warn_list_unread(
                CONDITION_ACTION_HANDLER_TITLE_CONDITION_TYPES,
                UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ,
            ),
            condition_types,
        )

        def save_condition_types(changes):
            created_uids = self._save_condition_types_from_dialog(
                bid_ref,
                write_service,
                with_shown_names(changes, shown_types.entries),
                shown_types.note_told,
            )
            created = created_condition_types(changes, created_uids or {})
            if created:
                shown_types.keep([*shown_types.entries, *created])
            return created_uids

        blocked_condition_type_delete_uids = (
            (lambda _uids: set())
            if uses_sql_queue
            else lambda uids: self._blocked_condition_type_delete_uids_from_dialog(
                bid_ref, write_service, uids
            )
        )

        def delete_condition_types(uids):
            return self._delete_condition_types_from_dialog(
                bid_ref, write_service, uids
            )

        return {
            "condition_type_save_fn": save_condition_types,
            "condition_type_save_async_fn": (
                (
                    lambda changes, completed: (
                        self._save_condition_types_async_from_dialog(
                            bid_ref,
                            write_service,
                            changes,
                            completed,
                        )
                    )
                )
                if uses_sql_queue
                else None
            ),
            "condition_type_reload_fn": shown_types.read,
            "condition_type_list_closed_fn": shown_types.note_closed,
            "condition_type_blocked_delete_uids_fn": blocked_condition_type_delete_uids,
            "condition_type_delete_fn": delete_condition_types,
        }

    def _callbacks_that_follow_a_creation(
        self,
        callbacks: dict,
        is_current: Callable[[], bool],
        follow_reload: Callable[[], None],
    ) -> dict:
        save_condition_types = callbacks["condition_type_save_fn"]
        insert_layer = callbacks["layer_insert_fn"]

        def create(save, *values):
            was_current = is_current()
            try:
                return save(*values)
            finally:
                if was_current:
                    follow_reload()

        return {
            **callbacks,
            "condition_type_save_fn": lambda changes: (
                create(save_condition_types, changes)
                if changes["new"]
                else save_condition_types(changes)
            ),
            "layer_insert_fn": lambda *values: create(insert_layer, *values),
        }

    def _follow_unchanged_reload(
        self,
        state: _ConditionCreateState | _ConditionEditState,
        owners: dict | None,
        values: dict | None,
        current: dict,
    ) -> None:
        bid = self._project_data.get_bid(state.bid_ref)
        if _owned_values(bid) != _owned_values(state.bid_owner):
            return
        owners = owners or {}
        if any(
            uid not in current
            or _owned_values(current[uid]) != _owned_values(values[uid])
            for uid in owners
        ):
            return
        state.bid_owner = bid
        for uid in owners:
            owners[uid] = current[uid]
            values[uid] = replace(current[uid])

    def on_create_requested(self, folder_uid: str = "") -> None:
        if not self._coordinator.ui_access_manager.is_allowed(Feature.EDIT_CONDITION):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        bid_owner = self._capture_bid_owner(bid_ref)
        if bid_owner is None:
            return
        sidebar = self._coordinator.conditions_sidebar
        if not sidebar:
            return
        folder_owners = (
            self._capture_resource_owners(
                self._project_data.get_bid_condition_folders(), (folder_uid,)
            )
            if folder_uid
            else None
        )
        if folder_owners == {}:
            return
        folder_values = (
            {uid: replace(folder) for uid, folder in folder_owners.items()}
            if folder_owners is not None
            else None
        )
        uses_sql_queue = self._uses_sql_queue(bid_ref)
        lists = self._read_dialog_lists(
            bid_ref, uses_sql_queue, CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION
        )
        if lists is None:
            return
        cdn_types, all_layers = lists
        condition_type_callbacks = self._condition_type_dialog_callbacks(
            bid_ref, write_service, uses_sql_queue, cdn_types.values()
        )
        layers = {
            bl.uid: Layer(uid=bl.uid, name=bl.name, visible=bl.show)
            for bl in all_layers
        }
        default_layer_uid = None
        for bl in all_layers:
            if normalize_layer_name(bl.name) == "default" and str(
                bl.bid_uid or ""
            ) == str(bid_ref.bid_uid):
                default_layer_uid = bl.uid
                break
        metric = self._is_metric()
        state = _ConditionCreateState(
            bid_ref=bid_ref,
            write_service=write_service,
            sidebar=sidebar,
            bid_owner=bid_owner,
            folder_uid=folder_uid,
            folder_owners=folder_owners,
            folder_values=folder_values,
            synthetic=self._new_condition_template(default_layer_uid, metric),
            metric=metric,
            default_layer_uid=default_layer_uid,
        )

        callbacks = self._callbacks_that_follow_a_creation(
            {
                **condition_type_callbacks,
                **self._layer_dialog_callbacks(bid_ref, write_service),
            },
            lambda: self._create_owner_is_current(state),
            lambda: self._follow_unchanged_reload(
                state,
                state.folder_owners,
                state.folder_values,
                self._project_data.get_bid_condition_folders(),
            ),
        )

        def save_new_condition(_cond_uid, dto):
            return self._save_new_condition(state, dto)

        def save_new_condition_async(_cond_uid, dto, completed) -> bool:
            return self._save_new_condition_async(state, dto, completed)

        dialog = EditConditionDialog(
            icon_provider=self._coordinator.main_window.icon_provider,
            parent=sidebar.window(),
            condition=state.synthetic,
            condition_uids=["__new__"],
            conditions_map={"__new__": state.synthetic},
            dependencies=EditConditionDialogDependencies(
                cdn_types=cdn_types,
                layers=layers,
                has_takeoffs_fn=lambda _: False,
                save_fn=save_new_condition,
                save_async_fn=(
                    save_new_condition_async if self._uses_sql_queue(bid_ref) else None
                ),
                **callbacks,
                read_service=self._read_service,
            ),
            flags=EditConditionDialogFlags(
                read_only=False, metric=metric, new_condition=True
            ),
            workspace_state_model=self._workspace_state_model,
        )
        dialog._dirty = True
        dialog.set_apply_allowed(False)
        try:
            exec_with_ost_blocking(dialog, self._coordinator.event_bus)
        finally:
            delete_later_if_valid(dialog)
        self._finish_condition_create(state)

    def _new_condition_template(self, default_layer_uid, metric: bool) -> Condition:
        linear_defaults = TYPE_DEFAULTS[Condition.TYPE_LINEAR]
        next_ref_no = (
            max(
                (
                    c.ref_no or 0
                    for c in self._project_data.get_bid_conditions().values()
                ),
                default=0,
            )
            + 1
        )
        return Condition(
            uid="__new__",
            name="",
            condition_type=Condition.TYPE_LINEAR,
            ref_no=next_ref_no,
            thickness=self._type_default_inches(linear_defaults, "thickness", metric),
            pattern=PAT_TRANSPARENT,
            display_size=100.0,
            width=mm_to_inches(300.0) if metric else 12.0,
            height=0.0,
            depth=0.0,
            rise=0.0,
            run=0.0,
            spacing=self._type_default_inches(linear_defaults, "spacing", metric),
            color_fill=13353215,
            shape=-1,
            layer_uid=default_layer_uid,
            uom1=2,
            uom2=-1,
            uom3=-1,
            calc_type1=1,
            calc_type2=0,
            calc_type3=0,
            round_up=0.0,
            drop_run=False,
            drop_value=0.0,
            round_quantity=False,
            grid=False,
            grid_size1=0.0,
            grid_size2=0.0,
            gap=0.0,
            trim=False,
            is_curved_segment=False,
            display_dimension=False,
            display_name=False,
            display_grid_while_drawing=False,
        )

    def _create_owner_is_current(self, state: _ConditionCreateState) -> bool:
        return self._bid_owner_is_current(state.bid_ref, state.bid_owner) and (
            not state.folder_uid
            or self._resource_owners_are_current(
                state.bid_ref,
                state.folder_owners,
                self._project_data.get_bid_condition_folders(),
            )
        )

    def _advance_create_owner_after_save(
        self,
        state: _ConditionCreateState,
        projection: CreatedConditionProjection | None = None,
    ) -> bool:
        if projection is not None:
            if (
                projection.previous_bid is not state.bid_owner
                or not self._bid_owner_is_current(state.bid_ref, projection.bid)
                or self._project_data.get_bid_conditions().get(projection.condition.uid)
                is not projection.condition
                or (
                    state.folder_uid
                    and self._project_data.get_bid_condition_folders().get(
                        state.folder_uid
                    )
                    is not projection.folder
                )
            ):
                return False
            state.bid_owner = projection.bid
        if not self._bid_owner_is_current(state.bid_ref, state.bid_owner):
            return False
        folder_owners = state.folder_owners
        folder_values = state.folder_values
        if folder_owners is None or folder_values is None:
            return True
        current = self._project_data.get_bid_condition_folders()
        if any(
            current.get(uid) is None or current.get(uid) != folder_values[uid]
            for uid in folder_owners
        ):
            return False
        for uid in folder_owners:
            folder_owners[uid] = current[uid]
            folder_values[uid] = replace(current[uid])
        return True

    def _build_create_condition_spec(
        self, state: _ConditionCreateState, dto
    ) -> CreateConditionSpec:
        metric = state.metric
        changes = dto.get_changes()
        cond_type = changes.get("condition_type", state.synthetic.condition_type)
        td = TYPE_DEFAULTS.get(cond_type, {})
        spec = CreateConditionSpec(
            name=CREATE_CONDITION_SPEC_DTO_LABEL_UNTITLED,
            condition_type=cond_type,
            thickness=self._type_default_inches(td, "thickness", metric),
            pattern=PAT_TRANSPARENT,
            spacing=self._type_default_inches(td, "spacing", metric),
            width=state.synthetic.width,
            color_fill=state.synthetic.color_fill,
            shape=td.get("shape", -1),
            layer_uid=state.default_layer_uid,
            uom1=td.get("uom1_metric" if metric else "uom1", 0),
            calc_type1=td.get("calc_type1", 0),
            display_grid_while_drawing=td.get("display_grid_while_drawing", False),
            backout=td.get("backout", False),
            display_dimension=False,
        )
        spec_field_names = {f.name for f in dataclass_fields(CreateConditionSpec)}
        spec_updates = {
            key: val for key, val in changes.items() if key in spec_field_names
        }
        if spec_updates:
            spec = replace(spec, **spec_updates)
        spec.folder_uid = state.folder_uid or None
        return spec

    def _save_new_condition(self, state: _ConditionCreateState, dto):
        bid_ref = state.bid_ref
        if not self._action_still_allowed(
            bid_ref, Feature.EDIT_CONDITION
        ) or not self._create_owner_is_current(state):
            return UpdateConditionResultDto(
                success=False,
                error=CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_EDIT_ACCESS,
            )
        if not self._flush_deferred_for_bid(bid_ref):
            return UpdateConditionResultDto(
                success=False,
                error=CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_PENDING_VISUAL_STATE,
            )
        spec = self._build_create_condition_spec(state, dto)
        with QSignalBlocker(state.sidebar):
            result = self._save_condition_for_dialog(
                bid_ref,
                lambda: state.write_service.create_condition_result(
                    bid_ref.file_path, bid_ref.bid_uid, spec
                ),
            )
        if isinstance(result, UpdateConditionResultDto):
            return result
        if result.write_success and result.value:
            state.created_owner_valid = self._advance_create_owner_after_save(
                state, result.projection
            )
            state.created_uid = str(result.value)
            state.created_refresh_failed = result.refresh_failed
            if state.created_owner_valid and not result.refresh_failed:
                state.created_condition_owner = (
                    self._project_data.get_bid_conditions().get(state.created_uid)
                )
            return UpdateConditionResultDto(success=True)
        return UpdateConditionResultDto(
            success=False,
            error=result.user_message
            or CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_CREATE_CONDITION,
        )

    def _save_new_condition_async(
        self, state: _ConditionCreateState, dto, completed
    ) -> bool:
        bid_ref = state.bid_ref
        if not self._action_still_allowed(
            bid_ref, Feature.EDIT_CONDITION
        ) or not self._create_owner_is_current(state):
            completed(
                UpdateConditionResultDto(
                    success=False,
                    error=CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_EDIT_ACCESS,
                )
            )
            return False
        if not self._flush_deferred_for_bid(bid_ref):
            completed(
                UpdateConditionResultDto(
                    success=False,
                    error=CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_PENDING_VISUAL_STATE,
                )
            )
            return False
        spec = self._build_create_condition_spec(state, dto)

        def committed(result: QueuedMutationResult) -> None:
            authoritative = result.authoritative_result
            new_uids = list(authoritative.created_resource_ids if authoritative else ())
            if len(new_uids) != 1:
                completed(
                    UpdateConditionResultDto(
                        success=False,
                        error=CONDITION_ACTION_HANDLER_MESSAGE_THE_COMMITTED_CONDITION_RESULT_WAS_INCOMPLETE,
                    )
                )
                return
            state.created_owner_valid = self._advance_create_owner_after_save(state)
            state.created_uid = str(new_uids[0])
            if state.created_owner_valid:
                state.created_condition_owner = (
                    self._project_data.get_bid_conditions().get(state.created_uid)
                )
            completed(UpdateConditionResultDto(success=True))

        def failed(result: QueuedMutationResult) -> None:
            completed(
                UpdateConditionResultDto(
                    success=False,
                    error=result.message
                    or CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_CREATE_CONDITION,
                    error_presented=True,
                )
            )

        return self._submit_sql_condition_operation(
            bid_ref,
            ("create_condition",),
            CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION,
            lambda callback: state.write_service.queue_condition_create(
                bid_ref.file_path,
                bid_ref.bid_uid,
                spec,
                callback,
            ),
            committed,
            failed,
        )

    def _finish_condition_create(self, state: _ConditionCreateState) -> None:
        sidebar = state.sidebar
        if not isValid(sidebar) or not self._create_owner_is_current(state):
            return
        if state.created_refresh_failed:
            show_warning(
                sidebar.window(),
                CONDITION_ACTION_HANDLER_TITLE_REFRESH_ERROR,
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_CREATED_BUT_THE,
            )
            return
        if (
            state.created_uid
            and state.created_owner_valid
            and state.created_condition_owner is not None
            and self._project_data.get_bid_conditions().get(state.created_uid)
            is state.created_condition_owner
        ):
            self._coordinator.highlight_sidebar({state.created_uid})

    @_reloads_after_a_failed_commit
    def on_duplicate_requested(
        self,
        condition_uids: list,
        *,
        reassign_takeoffs: ConditionTakeoffReassignment | None = None,
        context_is_current: Callable[[], bool] | None = None,
    ) -> None:
        if not condition_uids:
            return
        if not self._coordinator.ui_access_manager.is_allowed(
            Feature.DUPLICATE_CONDITION
        ):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        sidebar = self._coordinator.conditions_sidebar
        if reassign_takeoffs is not None:
            if context_is_current is None:
                raise reassignment_requires_its_captured_plan_context()
            if not context_is_current():
                return
        request = _ConditionDuplicateRequest(
            bid_ref=bid_ref,
            write_service=write_service,
            condition_uids=condition_uids,
            sidebar=sidebar,
            reassign_takeoffs=reassign_takeoffs,
            context_is_current=context_is_current,
            options=(
                {"reassign_takeoffs": reassign_takeoffs} if reassign_takeoffs else {}
            ),
            old_updates=(
                [
                    (uid, reassign_takeoffs.condition_uid)
                    for uid in reassign_takeoffs.takeoff_uids
                ]
                if reassign_takeoffs
                else []
            ),
        )
        if self._uses_sql_queue(bid_ref):
            self._duplicate_conditions_sql(request)
            return
        self._duplicate_conditions_local(request)

    def _duplicate_conditions_sql(self, request: _ConditionDuplicateRequest) -> None:
        bid_ref = request.bid_ref
        write_service = request.write_service
        condition_uids = request.condition_uids
        reassign_takeoffs = request.reassign_takeoffs
        context_is_current = request.context_is_current
        options = request.options
        if not self._flush_deferred_for_bid(bid_ref):
            return
        bid_owner = self._capture_bid_owner(bid_ref)
        if bid_owner is None:
            return
        if context_is_current is not None and not context_is_current():
            return
        reassignment = _DuplicateReassignment()
        if reassign_takeoffs is not None:
            plan_handler = self._coordinator._plan_view_handler
            with plan_handler.sql_edit_preparation(bid_ref.file_path) as preparation:
                reassignment = self._prepare_duplicate_reassignment(
                    request, bid_owner, preparation
                )
            if preparation.failed:
                return
        property_complete = reassignment.property_complete
        abort = reassignment.abort

        def committed(result: QueuedMutationResult) -> None:
            selection_owned = reassignment.selection_is_current()
            if property_complete is not None:
                property_complete(result)
            authoritative = result.authoritative_result
            new_uids = list(authoritative.created_resource_ids if authoritative else ())
            if (
                new_uids
                and selection_owned
                and reassignment.finish_is_current()
                and self._bid_interaction_still_allowed(
                    bid_ref,
                    bid_owner,
                    Feature.DUPLICATE_CONDITION,
                )
            ):
                self._finish_condition_duplicate(new_uids, request.sidebar)

        try:
            submitted = self._submit_sql_condition_operation(
                bid_ref,
                (
                    (
                        "duplicate_reassign",
                        reassign_takeoffs.page_uid,
                        *condition_uids,
                    )
                    if reassign_takeoffs
                    else ("duplicate", *condition_uids)
                ),
                CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_CONDITIONS,
                lambda callback: write_service.queue_conditions_duplicate(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    condition_uids,
                    callback,
                    **options,
                ),
                committed,
                on_failed=property_complete,
            )
        except Exception:
            if abort is not None:
                try:
                    abort()
                except Exception:
                    logger.exception(
                        "Failed to release plan state after a queue submission error"
                    )
            raise
        if not submitted and abort is not None:
            abort()

    def _prepare_duplicate_reassignment(
        self,
        request: _ConditionDuplicateRequest,
        bid_owner,
        preparation: PlanEditPreparation,
    ) -> _DuplicateReassignment:
        bid_ref = request.bid_ref
        reassign_takeoffs = request.reassign_takeoffs
        plan = self._coordinator.plan_view
        owner = plan._context_menu_owner()
        tool_revision = plan.tool_revision

        def committed_updates(result):
            new_uid = result.authoritative_result.created_resource_ids[0]
            return (
                [(uid, new_uid) for uid in reassign_takeoffs.takeoff_uids],
                tuple(
                    ResourceRef("condition", uid, int(bid_ref.bid_uid))
                    for uid in (reassign_takeoffs.condition_uid, new_uid)
                ),
            )

        property_complete, abort = (
            self._coordinator._plan_view_handler.prepare_sql_property_completion(
                bid_ref,
                "takeoff_condition",
                [],
                old_updates=request.old_updates,
                plan_uids=set(reassign_takeoffs.takeoff_uids),
                takeoff_uids=set(reassign_takeoffs.takeoff_uids),
                page_uids=(reassign_takeoffs.page_uid,),
                committed_updates=committed_updates,
                preserve_selection=True,
                owner_is_current=lambda: (
                    not self._coordinator._is_cleaning_up
                    and isValid(plan)
                    and self._coordinator.plan_view is plan
                    and self._bid_owner_is_current(bid_ref, bid_owner)
                ),
            )
        )
        preparation.on_failure(abort)
        selection_revision = plan.selection_revision

        def selection_is_current():
            return isValid(plan) and plan.selection_revision == selection_revision

        def finish_is_current():
            return (
                not self._coordinator._is_cleaning_up
                and isValid(plan)
                and self._coordinator.plan_view is plan
                and self._ui_state.active_page_uid == reassign_takeoffs.page_uid
                and plan._context_menu_owner_is_current(owner)
                and self._project_data.get_page(reassign_takeoffs.page_uid) is owner[1]
                and plan.tool_revision == tool_revision
                and self._coordinator._is_takeoff_2d_view_active()
                and self._coordinator.ui_access_manager.is_allowed(
                    Feature.EDIT_PLAN_ITEMS
                )
            )

        return _DuplicateReassignment(
            property_complete=property_complete,
            abort=abort,
            selection_is_current=selection_is_current,
            finish_is_current=finish_is_current,
        )

    def _duplicate_conditions_local(self, request: _ConditionDuplicateRequest) -> None:
        bid_ref = request.bid_ref
        condition_uids = request.condition_uids
        sidebar = request.sidebar
        reassign_takeoffs = request.reassign_takeoffs
        local_plan = (
            self._coordinator.plan_view if reassign_takeoffs is not None else None
        )
        result = self._duplicate_conditions_result(
            bid_ref,
            request.write_service,
            condition_uids,
            sidebar,
            context_is_current=request.context_is_current,
            **request.options,
        )
        new_uids = list(result.value or [])
        if not new_uids:
            self._report_local_duplicate_failure(request, result)
            return
        if result.refresh_failed:
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_DUPLICATED_BUT_THE_CONDITIONS
            )
            return
        if (
            reassign_takeoffs is not None
            and self._ui_state.get_selected_bid_ref() == bid_ref
        ):
            self._coordinator._plan_view_handler.record_local_condition_reassignment(
                bid_ref,
                request.old_updates,
                [(uid, new_uids[0]) for uid in reassign_takeoffs.takeoff_uids],
            )
        if reassign_takeoffs is not None and (
            self._coordinator._is_cleaning_up
            or not isValid(local_plan)
            or self._coordinator.plan_view is not local_plan
            or self._ui_state.get_selected_bid_ref() != bid_ref
            or self._ui_state.active_page_uid != reassign_takeoffs.page_uid
            or local_plan.current_page_uid != reassign_takeoffs.page_uid
            or self._project_data.get_page(reassign_takeoffs.page_uid)
            is not local_plan._context_menu_owner()[1]
            or not self._coordinator._is_takeoff_2d_view_active()
            or not self._coordinator.ui_access_manager.is_allowed(
                Feature.EDIT_PLAN_ITEMS
            )
            or not self._coordinator.ui_access_manager.is_allowed(
                Feature.DUPLICATE_CONDITION
            )
        ):
            return
        self._finish_condition_duplicate(new_uids, sidebar)

    def _report_local_duplicate_failure(
        self, request: _ConditionDuplicateRequest, result
    ) -> None:
        condition_uids = request.condition_uids
        sidebar = request.sidebar
        logger.warning("Failed to duplicate conditions %s", condition_uids)
        if request.reassign_takeoffs is not None:
            show_warning(
                sidebar.window() if sidebar and isValid(sidebar) else None,
                CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_AND_REASSIGN_TAKEOFF,
                result.user_message
                or CONDITION_ACTION_HANDLER_MESSAGE_THE_OPERATION_COULD_NOT_COMPLETE_RELOAD,
            )
        elif result.user_message:
            show_warning(
                sidebar.window() if sidebar and isValid(sidebar) else None,
                CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_CONDITIONS,
                result.user_message,
            )
        elif result is not _SKIPPED_DUPLICATE:
            self._report_duplicate_failure(sidebar, condition_uids)

    @_reloads_after_a_failed_commit
    def on_paste_requested(self, condition_uids: list, target: object) -> None:
        if not condition_uids or not isinstance(target, dict):
            return
        target_kind = target.get("kind")
        if target_kind not in ("root", "folder", "cdn_type"):
            return
        is_cut = bool(target.get("cut"))
        clipboard_revision = int(target["clipboard_revision"]) if is_cut else -1
        required_feature = (
            Feature.EDIT_CONDITION_STRUCTURE if is_cut else Feature.DUPLICATE_CONDITION
        )
        if not self._coordinator.ui_access_manager.is_allowed(required_feature):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        sidebar = self._coordinator.conditions_sidebar
        if self._uses_sql_queue(bid_ref):
            self._paste_conditions_sql(
                bid_ref,
                write_service,
                condition_uids,
                sidebar,
                target=target,
                clipboard_revision=clipboard_revision,
            )
            return
        if is_cut:
            self._move_conditions_to_target(
                bid_ref,
                write_service,
                condition_uids,
                target,
                sidebar,
                clipboard_revision,
            )
            return
        self._paste_duplicate_conditions_local(
            bid_ref, write_service, condition_uids, target, sidebar
        )

    def _paste_conditions_sql(
        self,
        bid_ref,
        write_service,
        condition_uids: list,
        sidebar,
        *,
        target: dict,
        clipboard_revision: int,
    ) -> None:
        target_kind = target.get("kind")
        is_cut = bool(target.get("cut"))
        if not self._flush_deferred_for_bid(bid_ref):
            return
        bid_owner = self._capture_bid_owner(bid_ref)
        if bid_owner is None:
            return
        target_changes = {"folder_uid": target.get("folder_uid") or None}
        if target_kind == "cdn_type":
            target_changes["cdn_type_uid"] = target.get("cdn_type_uid") or None
        if is_cut:

            def committed_cut(_result: QueuedMutationResult) -> None:
                if sidebar and self._bid_owner_is_current(bid_ref, bid_owner):
                    sidebar.complete_cut_paste(
                        condition_uids,
                        clipboard_revision,
                    )
                    self._coordinator.highlight_sidebar(set(condition_uids))

            self._submit_sql_condition_operation(
                bid_ref,
                ("move", *condition_uids),
                CONDITION_ACTION_HANDLER_TITLE_MOVE_CONDITIONS,
                lambda callback: write_service.queue_conditions_update(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    condition_uids,
                    target_changes,
                    callback,
                ),
                committed_cut,
            )
            return

        def committed(result: QueuedMutationResult) -> None:
            authoritative = result.authoritative_result
            new_uids = list(authoritative.created_resource_ids if authoritative else ())
            if new_uids and self._bid_interaction_still_allowed(
                bid_ref,
                bid_owner,
                Feature.DUPLICATE_CONDITION,
            ):
                self._finish_condition_duplicate(new_uids, sidebar)

        self._submit_sql_condition_operation(
            bid_ref,
            ("paste", *condition_uids),
            CONDITION_ACTION_HANDLER_TITLE_PASTE_CONDITIONS,
            lambda callback: write_service.queue_conditions_duplicate(
                bid_ref.file_path,
                bid_ref.bid_uid,
                condition_uids,
                callback,
                target_changes=target_changes,
            ),
            committed,
        )

    def _paste_duplicate_conditions_local(
        self, bid_ref, write_service, condition_uids: list, target: dict, sidebar
    ) -> None:
        target_kind = target.get("kind")
        result = self._duplicate_conditions_result(
            bid_ref, write_service, condition_uids, sidebar
        )
        new_uids = list(result.value or [])
        if not new_uids:
            logger.warning("Failed to paste duplicate conditions %s", condition_uids)
            if result.user_message:
                show_warning(
                    sidebar.window() if sidebar and isValid(sidebar) else None,
                    CONDITION_ACTION_HANDLER_TITLE_PASTE_CONDITIONS,
                    result.user_message,
                )
            elif result is not _SKIPPED_DUPLICATE:
                self._tell_lost_condition_change(bid_ref, condition_uids)
            return
        if result.refresh_failed:
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_DUPLICATED_BUT_THE_CONDITIONS
            )
            return
        applied_uids = []
        for condition_uid in new_uids:
            dto = UpdateConditionDto()
            dto.set("folder_uid", target.get("folder_uid") or None)
            if target_kind == "cdn_type":
                dto.set("cdn_type_uid", target.get("cdn_type_uid") or None)
            result = write_service.update_condition(
                bid_ref.file_path,
                bid_ref.bid_uid,
                condition_uid,
                dto,
                publish_database_refreshed_after_write=False,
            )
            if not result.success:
                logger.warning(
                    "Failed to apply paste target to condition %s: %s",
                    condition_uid,
                    result.error,
                )
            else:
                applied_uids.append(condition_uid)
        if len(applied_uids) < len(new_uids):
            self._tell_lost_condition_change(bid_ref, new_uids)
        if applied_uids:
            write_service.reload_conditions_and_notify(
                bid_ref.file_path,
                bid_ref.bid_uid,
                new_uids,
                ["folder_uid", "cdn_type_uid"],
                [ChangeOperation.UPDATE],
            )
        self._finish_condition_duplicate(new_uids, sidebar)

    def _move_conditions_to_target(
        self,
        bid_ref,
        write_service,
        condition_uids: list,
        target: dict,
        sidebar,
        clipboard_revision: int,
    ) -> None:
        if not self._flush_deferred_for_bid(bid_ref):
            return
        moved_uids = []
        target_kind = target.get("kind")
        for condition_uid in condition_uids:
            dto = UpdateConditionDto()
            dto.set("folder_uid", target.get("folder_uid") or None)
            if target_kind == "cdn_type":
                dto.set("cdn_type_uid", target.get("cdn_type_uid") or None)
            result = write_service.update_condition(
                bid_ref.file_path,
                bid_ref.bid_uid,
                condition_uid,
                dto,
                publish_database_refreshed_after_write=False,
            )
            if result.success:
                moved_uids.append(condition_uid)
                continue
            logger.warning(
                "Failed to move condition %s to paste target: %s",
                condition_uid,
                result.error,
            )
        if len(moved_uids) < len(condition_uids):
            self._tell_lost_condition_change(bid_ref, condition_uids)
        if not moved_uids:
            return
        changed_fields = ["folder_uid"]
        if target_kind == "cdn_type":
            changed_fields.append("cdn_type_uid")
        if not write_service.reload_conditions_and_notify(
            bid_ref.file_path,
            bid_ref.bid_uid,
            moved_uids,
            changed_fields,
            [ChangeOperation.UPDATE],
        ):
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_MOVED_BUT_THE_CONDITIONS
            )
            return
        if sidebar:
            sidebar.complete_cut_paste(moved_uids, clipboard_revision)
            self._coordinator.highlight_sidebar(set(moved_uids))

    def _duplicate_conditions_result(
        self,
        bid_ref,
        write_service,
        condition_uids: list,
        sidebar,
        *,
        context_is_current=None,
        **options,
    ):
        if not self._flush_deferred_for_bid(bid_ref):
            return _SKIPPED_DUPLICATE
        if context_is_current is not None and not context_is_current():
            return _SKIPPED_DUPLICATE
        if sidebar:
            with QSignalBlocker(sidebar):
                return write_service.duplicate_conditions_result(
                    bid_ref.file_path, bid_ref.bid_uid, condition_uids, **options
                )
        return write_service.duplicate_conditions_result(
            bid_ref.file_path, bid_ref.bid_uid, condition_uids, **options
        )

    def _report_duplicate_failure(self, sidebar, condition_uids: list) -> None:
        if self._project_data.is_current_bid_locked():
            return
        template = (
            CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_THE_CONDITION
            if len(condition_uids) == 1
            else CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_THE_CONDITIONS
        )
        show_error(
            sidebar.window() if sidebar and isValid(sidebar) else None,
            CONDITION_ACTION_HANDLER_TITLE_DUPLICATE_CONDITIONS,
            template.format(db_locked_hint=DB_LOCKED_HINT),
            context=f"Failed to duplicate conditions {condition_uids}",
            logger=logger,
        )

    def _warn_condition_refresh_failed(self, message: str) -> None:
        parent = (
            self._coordinator.conditions_sidebar.window()
            if self._coordinator.conditions_sidebar
            else None
        )
        show_warning(
            parent,
            CONDITION_ACTION_HANDLER_TITLE_REFRESH_ERROR,
            message,
        )

    def _report_write_failure(self, title: str, message: str, context: str) -> None:
        if self._project_data.is_current_bid_locked():
            logger.warning("%s: the active bid is locked", context)
            return
        sidebar = self._coordinator.conditions_sidebar
        show_error(
            sidebar.window() if sidebar else None,
            title,
            message,
            context=context,
            logger=logger,
        )

    def _tell_lost_condition_change(self, bid_ref, condition_uids: list) -> None:
        if self._project_data.is_current_bid_locked():
            return
        publish_lost_edit(
            self._coordinator.event_bus,
            refused_local_save_result(bid_ref.file_path),
            condition_uids,
        )

    def _free_folder_name(self, parent_uid) -> str:
        parent = str(parent_uid) if parent_uid else None
        taken = {
            str(folder.name or "").strip().lower()
            for folder in self._project_data.get_bid_condition_folders().values()
            if (str(folder.parent_uid) if folder.parent_uid else None) == parent
        }
        name = COVER_SHEET_DIALOG_LABEL_NEW_FOLDER
        number = 2
        while name.strip().lower() in taken:
            name = CONDITION_ACTION_HANDLER_LABEL_NEW_FOLDER_NUMBERED.format(
                number=number
            )
            number += 1
        return name

    def _finish_condition_duplicate(self, new_uids: list, sidebar) -> None:
        if self._coordinator._is_takeoff_2d_view_active():
            self._coordinator.placement.enter(new_uids[-1], new_uids)
        if sidebar:
            self._coordinator.highlight_sidebar(set(new_uids), reveal=False)

    @_reloads_after_a_failed_commit
    def on_delete_requested(self, condition_uids: list) -> None:
        if not condition_uids:
            return
        if not self._coordinator.ui_access_manager.is_allowed(Feature.DELETE_CONDITION):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        sidebar = self._coordinator.conditions_sidebar
        if not sidebar:
            return
        condition_owners = self._capture_resource_owners(
            self._project_data.get_bid_conditions(), condition_uids
        )
        if condition_owners == {}:
            return
        names = [(uid, sidebar.get_condition_name(uid)) for uid in condition_uids]
        confirmed_uids = confirm_delete_conditions(sidebar.window(), names)
        if not confirmed_uids:
            return
        if not self._confirmed_action_allowed_or_lock_told(
            bid_ref, Feature.DELETE_CONDITION
        ) or not self._resource_owners_are_current(
            bid_ref,
            condition_owners,
            self._project_data.get_bid_conditions(),
        ):
            return
        self._delete_confirmed_conditions(
            bid_ref, write_service, sidebar, confirmed_uids
        )

    def _delete_confirmed_conditions(
        self, bid_ref, write_service, sidebar, confirmed_uids: list
    ) -> None:
        replacement_uid = sidebar.condition_selection_after_delete(confirmed_uids)
        if not self._flush_deferred_for_bid(bid_ref):
            return
        if self._uses_sql_queue(bid_ref):
            bid_owner = self._capture_bid_owner(bid_ref)
            if bid_owner is None:
                return
            self._submit_sql_condition_operation(
                bid_ref,
                ("delete", *confirmed_uids),
                CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITIONS,
                lambda callback: write_service.queue_conditions_delete(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    confirmed_uids,
                    callback,
                ),
                lambda _result: self._finish_queued_condition_delete(
                    bid_ref,
                    bid_owner,
                    confirmed_uids,
                    replacement_uid,
                ),
            )
            return
        result = write_service.delete_conditions_result(
            bid_ref.file_path, bid_ref.bid_uid, confirmed_uids
        )
        single = len(confirmed_uids) == 1
        if not result.write_success:
            template = (
                CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITION
                if single
                else CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITIONS
            )
            self._report_write_failure(
                CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITIONS,
                template.format(db_locked_hint=DB_LOCKED_HINT),
                f"Failed to delete conditions {confirmed_uids}",
            )
            return
        if result.refresh_failed:
            if self._coordinator.placement.uses_any_condition(confirmed_uids):
                self._coordinator.placement.force_exit()
                self._coordinator.ensure_select_mode()
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_DELETED_BUT_THE
                if single
                else CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITIONS_WERE_DELETED_BUT_THE
            )
            return
        self._finish_condition_delete(confirmed_uids, replacement_uid)

    def _finish_queued_condition_delete(
        self,
        bid_ref,
        bid_owner,
        condition_uids: list[str],
        replacement_uid: str | None,
    ) -> None:
        if self._bid_owner_is_current(bid_ref, bid_owner):
            self._finish_condition_delete(condition_uids, replacement_uid)

    def _finish_condition_delete(
        self, condition_uids: list[str], replacement_uid: str | None
    ) -> None:
        placement = self._coordinator.placement
        if placement.is_active and not placement.uses_any_condition(condition_uids):
            return
        placement.force_exit()
        self._coordinator.ensure_select_mode()
        self._coordinator.highlight_sidebar(
            {replacement_uid} if replacement_uid else set(), reveal=False
        )

    def can_renumber_conditions(self) -> bool:
        return bool(
            self._ui_state.get_selected_bid_ref()
            and self._coordinator.ui_access_manager.is_allowed(Feature.EDIT_CONDITION)
            and self._project_data.get_bid_conditions()
        )

    @_reloads_after_a_failed_commit
    def on_renumber_requested(self) -> None:
        if not self.can_renumber_conditions():
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        sidebar = self._coordinator.conditions_sidebar
        if not bid_ref or not write_service or not sidebar:
            return
        ordered_uids = sidebar.collect_ordered_condition_uids()
        if not ordered_uids:
            return
        condition_owners = self._capture_resource_owners(
            self._project_data.get_bid_conditions(), ordered_uids
        )
        if condition_owners == {}:
            return
        if not confirm(
            sidebar.window(),
            CONDITION_ACTION_HANDLER_TITLE_RENUMBER_CONDITIONS,
            CONDITION_ACTION_HANDLER_MESSAGE_RENUMBER_ALL_THE_CONDITIONS_USING_THE,
        ):
            return
        if not self._confirmed_action_allowed_or_lock_told(
            bid_ref, Feature.EDIT_CONDITION
        ) or not self._resource_owners_are_current(
            bid_ref,
            condition_owners,
            self._project_data.get_bid_conditions(),
        ):
            return
        self._renumber_confirmed_conditions(
            bid_ref, write_service, sidebar, ordered_uids
        )

    def _renumber_confirmed_conditions(
        self, bid_ref, write_service, sidebar, ordered_uids: list
    ) -> None:
        if not self._flush_deferred_for_bid(bid_ref):
            return
        if self._uses_sql_queue(bid_ref):
            self._submit_sql_condition_operation(
                bid_ref,
                ("renumber", *ordered_uids),
                CONDITION_ACTION_HANDLER_TITLE_RENUMBER_CONDITIONS,
                lambda callback: write_service.queue_conditions_renumber(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    ordered_uids,
                    callback,
                ),
            )
            return
        result = write_service.renumber_conditions_result(
            bid_ref.file_path, bid_ref.bid_uid, ordered_uids
        )
        if result.success:
            return
        if result.refresh_failed:
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITIONS_WERE_RENUMBERED_BUT_THE
            )
            return
        show_warning(
            sidebar.window(),
            CONDITION_ACTION_HANDLER_TITLE_RENUMBER_CONDITIONS,
            result.user_message
            or CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_RENUMBER_CONDITIONS.format(
                db_locked_hint=DB_LOCKED_HINT
            ),
        )

    @_reloads_after_a_failed_commit
    def on_create_folder_requested(self, parent_uid: str) -> None:
        if not self._coordinator.ui_access_manager.is_allowed(
            Feature.EDIT_CONDITION_STRUCTURE
        ):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        sidebar = self._coordinator.conditions_sidebar
        if not sidebar:
            return
        parent = parent_uid or None
        if not self._flush_deferred_for_bid(bid_ref):
            return
        folder_name = self._free_folder_name(parent)
        if self._uses_sql_queue(bid_ref):
            bid_owner = self._capture_bid_owner(bid_ref)
            if bid_owner is None:
                return
            self._submit_sql_condition_operation(
                bid_ref,
                ("create_folder", str(parent or "root")),
                CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION_FOLDER,
                lambda callback: write_service.queue_condition_folder_create(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    folder_name,
                    parent,
                    callback,
                ),
                lambda result: (
                    self._finish_queued_folder_create(result, sidebar)
                    if self._bid_interaction_still_allowed(
                        bid_ref,
                        bid_owner,
                        Feature.EDIT_CONDITION_STRUCTURE,
                    )
                    else None
                ),
            )
            return
        result = write_service.create_condition_folder_result(
            bid_ref.file_path, bid_ref.bid_uid, folder_name, parent
        )
        if not result.write_success or not result.value:
            self._report_write_failure(
                CONDITION_ACTION_HANDLER_TITLE_CREATE_CONDITION_FOLDER,
                CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_CREATE_THE_CONDITION_FOLDER.format(
                    db_locked_hint=DB_LOCKED_HINT
                ),
                f"Failed to create condition folder under parent {parent}",
            )
            return
        if result.refresh_failed:
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_CREATED_BUT_THE_CONDITIONS
            )
            return
        sidebar.set_pending_folder_edit(str(result.value))

    @staticmethod
    def _finish_queued_folder_create(result: QueuedMutationResult, sidebar) -> None:
        authoritative = result.authoritative_result
        created = authoritative.created_resource_ids if authoritative else ()
        if created:
            sidebar.set_pending_folder_edit(str(created[0]))

    @_reloads_after_a_failed_commit
    def on_folder_renamed(self, folder_uid: str, new_name: str) -> None:
        if not self._coordinator.ui_access_manager.is_allowed(
            Feature.EDIT_CONDITION_STRUCTURE
        ):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        if not self._flush_deferred_for_bid(bid_ref):
            return
        if self._uses_sql_queue(bid_ref):
            self._submit_sql_condition_operation(
                bid_ref,
                ("rename_folder", str(folder_uid)),
                CONDITION_ACTION_HANDLER_TITLE_RENAME_CONDITION_FOLDER,
                lambda callback: write_service.queue_condition_folder_rename(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    folder_uid,
                    new_name,
                    callback,
                ),
                on_blocked=self._coordinator.refresh_conditions_ui,
            )
            return
        result = write_service.rename_condition_folder_result(
            bid_ref.file_path, folder_uid, new_name
        )
        if not result.write_success:
            if result.failure_reason == "condition_folder_missing":
                self._coordinator.event_bus.publish(
                    AppEvents.STATUS_NOTICE,
                    message=UI_EVENT_COORDINATOR_MESSAGE_THE_NAME_YOU_WERE_TYPING,
                    unsaved_change=True,
                    repeated=True,
                )
            else:
                self._report_write_failure(
                    CONDITION_ACTION_HANDLER_TITLE_RENAME_CONDITION_FOLDER,
                    CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_RENAME_THE_CONDITION_FOLDER.format(
                        db_locked_hint=DB_LOCKED_HINT
                    ),
                    f"Failed to rename condition folder {folder_uid}",
                )
            self._coordinator.refresh_conditions_ui()
        elif result.refresh_failed:
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_RENAMED_BUT_THE
            )

    @_reloads_after_a_failed_commit
    def on_condition_renamed(self, condition_uid: str, new_name: str) -> None:
        if not self._coordinator.ui_access_manager.is_allowed(Feature.EDIT_CONDITION):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        sidebar = self._coordinator.conditions_sidebar
        if sidebar:
            sidebar.set_pending_condition_selection(condition_uid)
        dto = UpdateConditionDto()
        dto.set("name", new_name)
        if not self._flush_deferred_for_bid(bid_ref):
            return
        if self._uses_sql_queue(bid_ref):
            bid_owner = self._capture_bid_owner(bid_ref)
            if bid_owner is None:
                return
            self._submit_sql_condition_operation(
                bid_ref,
                ("rename_condition", str(condition_uid)),
                CONDITION_ACTION_HANDLER_TITLE_RENAME_CONDITION,
                lambda callback: write_service.queue_conditions_update(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    [condition_uid],
                    {"name": new_name},
                    callback,
                ),
                lambda _result: (
                    self._coordinator.highlight_sidebar({condition_uid})
                    if self._bid_owner_is_current(bid_ref, bid_owner)
                    else None
                ),
                on_blocked=lambda: self._revert_blocked_condition_rename(
                    condition_uid, sidebar
                ),
            )
            return
        result = write_service.update_condition(
            bid_ref.file_path,
            bid_ref.bid_uid,
            condition_uid,
            dto,
        )
        if not result.success:
            logger.warning(
                "Failed to rename condition %s: %s", condition_uid, result.error
            )
            self._coordinator.refresh_conditions_ui()
            if sidebar:
                self._coordinator.highlight_sidebar({condition_uid})
            self._tell_lost_condition_change(bid_ref, [condition_uid])

    def _revert_blocked_condition_rename(self, condition_uid: str, sidebar) -> None:
        self._coordinator.refresh_conditions_ui()
        if sidebar:
            self._coordinator.highlight_sidebar({condition_uid})

    @_reloads_after_a_failed_commit
    def on_folder_delete_requested(self, folder_uids: list) -> None:
        if not folder_uids:
            return
        if not self._coordinator.ui_access_manager.is_allowed(
            Feature.EDIT_CONDITION_STRUCTURE
        ):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        if not self._flush_deferred_for_bid(bid_ref):
            return
        folder_owners = self._capture_resource_owners(
            self._project_data.get_bid_condition_folders(), folder_uids
        )
        if folder_owners == {}:
            return
        validation = write_service.validate_condition_folder_delete(
            bid_ref.file_path, bid_ref.bid_uid, folder_uids
        )
        folder_names = {
            str(uid): folder.name
            for uid, folder in self._project_data.get_bid_condition_folders().items()
        }
        items = [
            (folder_names.get(str(uid), str(uid)), str(uid)) for uid in folder_uids
        ]
        to_delete = confirm_multi_delete(
            self._coordinator.conditions_sidebar.window(),
            CONDITION_ACTION_HANDLER_TITLE_DELETE_FOLDER,
            items,
            set(validation.blocked_uids),
            used_by=BULK_WRITE_HELPERS_LABEL_CONDITIONS,
        )
        if not to_delete:
            return
        if not self._confirmed_action_allowed_or_lock_told(
            bid_ref, Feature.EDIT_CONDITION_STRUCTURE
        ) or not self._resource_owners_are_current(
            bid_ref,
            folder_owners,
            self._project_data.get_bid_condition_folders(),
        ):
            return
        delete_uids = [uid for _, uid in to_delete]
        if self._uses_sql_queue(bid_ref):
            self._submit_sql_condition_operation(
                bid_ref,
                ("delete_folders", *delete_uids),
                CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITION_FOLDERS,
                lambda callback: write_service.queue_condition_folders_delete(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    delete_uids,
                    callback,
                ),
            )
            return
        result = write_service.delete_condition_folders_result(
            bid_ref.file_path, bid_ref.bid_uid, delete_uids
        )
        single = len(delete_uids) == 1
        if not result.write_success:
            message = (
                CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_THE_CONDITION_FOLDER.format(
                    db_locked_hint=DB_LOCKED_HINT
                )
                if single
                else CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_DELETE_CONDITION_FOLDERS.format(
                    folder_count=len(delete_uids), db_locked_hint=DB_LOCKED_HINT
                )
            )
            self._report_write_failure(
                CONDITION_ACTION_HANDLER_TITLE_DELETE_CONDITION_FOLDERS,
                message,
                f"Failed to delete condition folders {delete_uids}",
            )
        elif result.refresh_failed:
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDER_WAS_DELETED_BUT_THE
                if single
                else CONDITION_ACTION_HANDLER_MESSAGE_THE_FOLDERS_WERE_DELETED_BUT_THE
            )

    @_reloads_after_a_failed_commit
    def on_move_condition_to_folder(self, condition_uid: str, folder_uid: str) -> None:
        if not self._coordinator.ui_access_manager.is_allowed(
            Feature.EDIT_CONDITION_STRUCTURE
        ):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        dto = UpdateConditionDto()
        dto.set("folder_uid", folder_uid or None)
        if not self._flush_deferred_for_bid(bid_ref):
            return
        if self._uses_sql_queue(bid_ref):
            bid_owner = self._capture_bid_owner(bid_ref)
            if bid_owner is None:
                return
            self._submit_sql_condition_operation(
                bid_ref,
                ("move_condition", str(condition_uid)),
                CONDITION_ACTION_HANDLER_TITLE_MOVE_CONDITION,
                lambda callback: write_service.queue_conditions_update(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    [condition_uid],
                    {"folder_uid": folder_uid or None},
                    callback,
                ),
                lambda _result: (
                    self._coordinator.highlight_sidebar({condition_uid})
                    if self._bid_owner_is_current(bid_ref, bid_owner)
                    else None
                ),
            )
            return
        result = write_service.update_condition(
            bid_ref.file_path, bid_ref.bid_uid, condition_uid, dto
        )
        if not result.success:
            logger.warning(
                "Failed to move condition %s to folder %s", condition_uid, folder_uid
            )
            self._tell_lost_condition_change(bid_ref, [condition_uid])

    @_reloads_after_a_failed_commit
    def on_condition_layer_change_requested(
        self, condition_uids: list, layer_uid: str
    ) -> None:
        self._update_conditions_field(condition_uids, "layer_uid", layer_uid or None)

    @_reloads_after_a_failed_commit
    def on_condition_type_change_requested(
        self, condition_uids: list, cdn_type_uid: str
    ) -> None:
        self._update_conditions_field(
            condition_uids, "cdn_type_uid", cdn_type_uid or None
        )

    def _update_conditions_field(
        self, condition_uids: list, field_name: str, value
    ) -> None:
        if not condition_uids:
            return
        if not self._coordinator.ui_access_manager.is_allowed(Feature.EDIT_CONDITION):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        sidebar = self._coordinator.conditions_sidebar
        changed_uids = []
        if not self._flush_deferred_for_bid(bid_ref):
            return
        if self._uses_sql_queue(bid_ref):
            bid_owner = self._capture_bid_owner(bid_ref)
            if bid_owner is None:
                return
            self._submit_sql_condition_operation(
                bid_ref,
                ("bulk_update", field_name, *condition_uids),
                CONDITION_ACTION_HANDLER_TITLE_UPDATE_CONDITIONS,
                lambda callback: write_service.queue_conditions_update(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    condition_uids,
                    {field_name: value},
                    callback,
                ),
                lambda _result: (
                    self._coordinator.highlight_sidebar(set(condition_uids))
                    if sidebar and self._bid_owner_is_current(bid_ref, bid_owner)
                    else None
                ),
            )
            return
        for condition_uid in condition_uids:
            dto = UpdateConditionDto()
            dto.set(field_name, value)
            result = write_service.update_condition(
                bid_ref.file_path,
                bid_ref.bid_uid,
                condition_uid,
                dto,
                publish_database_refreshed_after_write=False,
            )
            if result.success:
                changed_uids.append(condition_uid)
                continue
            logger.warning(
                "Failed to update condition %s %s: %s",
                condition_uid,
                field_name,
                result.error,
            )
        if len(changed_uids) < len(condition_uids):
            self._tell_lost_condition_change(bid_ref, condition_uids)
        if not changed_uids:
            return
        if not write_service.reload_conditions_and_notify(
            bid_ref.file_path,
            bid_ref.bid_uid,
            changed_uids,
            [field_name],
            [ChangeOperation.UPDATE],
        ):
            self._warn_condition_refresh_failed(
                CONDITION_ACTION_HANDLER_MESSAGE_THE_CONDITION_WAS_UPDATED_BUT_THE_CONDITIONS
            )
            return
        if sidebar:
            self._coordinator.highlight_sidebar(set(changed_uids))

    def on_edit_requested(self, condition_uids: list) -> None:
        if not condition_uids:
            return
        bid_locked = self._project_data.is_current_bid_locked()
        can_edit = self._coordinator.ui_access_manager.is_allowed(
            Feature.EDIT_CONDITION
        )
        if not can_edit and not (
            bid_locked and self._coordinator.ui_access_manager.has_license()
        ):
            return
        bid_ref, write_service = self._get_bid_ref_and_write_service()
        if not bid_ref or not write_service:
            return
        bid_owner = self._capture_bid_owner(bid_ref)
        if bid_owner is None:
            return
        sidebar = self._coordinator.conditions_sidebar
        if not sidebar:
            return
        requested_uids = [
            str(uid)
            for uid in condition_uids
            if str(uid) in self._project_data.get_bid_conditions()
        ]
        if not requested_uids:
            return
        ordered_uids = sidebar.collect_ordered_condition_uids()
        if not ordered_uids or any(
            str(uid) not in self._project_data.get_bid_conditions()
            for uid in ordered_uids
        ):
            return
        bid_uid = int(bid_ref.bid_uid) if str(bid_ref.bid_uid).isdecimal() else None
        edit_resources = tuple(
            ResourceRef("condition", uid, bid_uid) for uid in ordered_uids
        )
        uses_sql_queue = self._uses_sql_queue(bid_ref)
        lease_session = (
            ModalEditLeaseSession(
                self._coordinator,
                bid_ref.file_path,
                edit_resources,
                "edit-condition-dialog",
                event_bus=self._coordinator.event_bus,
                owning_surface="condition-sidebar",
            )
            if uses_sql_queue
            else None
        )
        request = _ConditionEditRequest(
            bid_ref=bid_ref,
            write_service=write_service,
            sidebar=sidebar,
            bid_owner=bid_owner,
            requested_uids=tuple(requested_uids),
            ordered_uids=tuple(ordered_uids),
            bid_locked=bid_locked,
            uses_sql_queue=uses_sql_queue,
            lease_session=lease_session,
        )

        def resolved(result: EditLeaseResult) -> None:
            dialog = None
            try:
                if result.granted and self._bid_owner_is_current(bid_ref, bid_owner):
                    notify_values_may_be_stale(self._coordinator.event_bus, result)
                    dialog = self._build_condition_edit_dialog(request)
                if dialog is not None and isValid(dialog):
                    exec_with_ost_blocking(dialog, self._coordinator.event_bus)

            finally:
                if lease_session is not None:
                    lease_session.close()
                if dialog is not None:
                    delete_later_if_valid(dialog)

        if lease_session is not None:
            lease_session.request_initial(resolved)
        else:
            self._coordinator.request_collaboration_edit(
                bid_ref.file_path,
                edit_resources,
                resolved,
                operation_id="edit-condition-dialog",
                owning_surface="condition-sidebar",
            )

    def _build_condition_edit_dialog(self, request: _ConditionEditRequest):
        if not isValid(request.sidebar):
            return None
        bid_ref = request.bid_ref
        conditions = self._project_data.get_bid_conditions()

        selected_conds = [
            conditions[uid] for uid in request.requested_uids if uid in conditions
        ]
        if not selected_conds:
            return None
        condition_owners = self._capture_resource_owners(
            conditions, request.ordered_uids
        )
        if condition_owners == {}:
            return None
        condition_values = {
            uid: replace(condition) for uid, condition in condition_owners.items()
        }
        lease_session = request.lease_session
        state = _ConditionEditState(
            bid_ref=bid_ref,
            write_service=request.write_service,
            sidebar=request.sidebar,
            bid_owner=request.bid_owner,
            condition_owners=condition_owners,
            condition_values=condition_values,
            lease_session=lease_session,
        )
        uses_sql_queue = request.uses_sql_queue
        lists = self._read_dialog_lists(
            bid_ref,
            uses_sql_queue,
            EDIT_CONDITION_DIALOG_TITLE_EDIT_CONDITION_PROPERTIES,
        )
        if lists is None:
            return None
        cdn_types, all_bid_layers = lists
        condition_type_callbacks = self._condition_type_dialog_callbacks(
            bid_ref, request.write_service, uses_sql_queue, cdn_types.values()
        )
        layers = {
            bl.uid: Layer(uid=bl.uid, name=bl.name, visible=bl.show)
            for bl in all_bid_layers
        }
        all_takeoffs = self._project_data.get_all_takeoffs()
        cond_uids_with_takeoffs = {t.condition_uid for t in all_takeoffs}

        def has_takeoffs(cond_uid: str) -> bool:
            return cond_uid in cond_uids_with_takeoffs

        callbacks = self._callbacks_that_follow_a_creation(
            {
                **condition_type_callbacks,
                **self._layer_dialog_callbacks(bid_ref, request.write_service),
            },
            lambda: self._edit_dialog_owner_is_current(state),
            lambda: self._follow_unchanged_reload(
                state,
                state.condition_owners,
                state.condition_values,
                self._project_data.get_bid_conditions(),
            ),
        )

        def save_condition(cond_uid, dto):
            return self._save_edited_condition(state, cond_uid, dto)

        def save_condition_async(cond_uid, dto, completed) -> bool:
            return self._save_edited_condition_async(state, cond_uid, dto, completed)

        dialog = EditConditionDialog(
            icon_provider=self._coordinator.main_window.icon_provider,
            parent=request.sidebar.window(),
            condition=selected_conds[0],
            condition_uids=list(request.ordered_uids),
            conditions_map=conditions,
            dependencies=EditConditionDialogDependencies(
                cdn_types=cdn_types,
                layers=layers,
                has_takeoffs_fn=has_takeoffs,
                save_fn=save_condition,
                save_async_fn=save_condition_async if uses_sql_queue else None,
                **callbacks,
                read_service=self._read_service,
            ),
            flags=EditConditionDialogFlags(
                read_only=request.bid_locked, metric=self._is_metric()
            ),
            workspace_state_model=self._workspace_state_model,
        )
        state.dialog = dialog

        def _on_navigated(uid):
            if not self._edit_dialog_owner_is_current(state):
                dialog.reject()
                return
            self._coordinator.highlight_sidebar({uid})
            if (
                self._coordinator.placement.is_active
                and self._coordinator._is_takeoff_2d_view_active()
            ):
                self._coordinator.placement.enter(uid, [uid])

        dialog.condition_navigated.connect(_on_navigated)
        if lease_session is not None:
            lease_session.bind_dialog(dialog)
            dialog.destroyed.connect(lease_session.close)
        return dialog

    def _edit_dialog_owner_is_current(self, state: _ConditionEditState) -> bool:
        return bool(
            self._bid_owner_is_current(state.bid_ref, state.bid_owner)
            and self._resource_owners_are_current(
                state.bid_ref,
                state.condition_owners,
                self._project_data.get_bid_conditions(),
            )
        )

    def _advance_edit_owners_after_save(
        self, state: _ConditionEditState, condition_uid: str
    ) -> bool:
        if not self._bid_owner_is_current(state.bid_ref, state.bid_owner):
            return False
        condition_owners = state.condition_owners
        condition_values = state.condition_values
        current = self._project_data.get_bid_conditions()
        condition_uid = str(condition_uid)
        if current.get(condition_uid) is None or any(
            current.get(uid) is None
            or (
                uid != condition_uid
                and _owned_values(current[uid]) != _owned_values(condition_values[uid])
            )
            for uid in condition_owners
        ):
            return False
        for uid in condition_owners:
            condition_owners[uid] = current[uid]
            condition_values[uid] = replace(current[uid])
        return True

    def _save_edited_condition(self, state: _ConditionEditState, cond_uid, dto):
        bid_ref = state.bid_ref
        if not self._action_still_allowed(
            bid_ref, Feature.EDIT_CONDITION
        ) or not self._edit_dialog_owner_is_current(state):
            return UpdateConditionResultDto(
                success=False,
                error=CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_EDIT_ACCESS,
            )
        if not self._flush_deferred_for_bid(bid_ref):
            return UpdateConditionResultDto(
                success=False,
                error=CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_PENDING_VISUAL_STATE,
            )
        with QSignalBlocker(state.sidebar):
            result = self._save_condition_for_dialog(
                bid_ref,
                lambda: state.write_service.update_condition(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    cond_uid,
                    dto,
                ),
            )
            if result.success and self._advance_edit_owners_after_save(state, cond_uid):
                state.dialog.refresh_condition_data(
                    self._project_data.get_bid_conditions()
                )
            elif result.success:
                result = UpdateConditionResultDto(
                    success=False,
                    error=(
                        CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_AUTHORITATIVE_CONDITION
                    ),
                )
        if result.success:
            self._coordinator.highlight_sidebar({cond_uid})
        return result

    def _save_edited_condition_async(
        self, state: _ConditionEditState, cond_uid, dto, completed
    ) -> bool:
        bid_ref = state.bid_ref
        write_service = state.write_service
        if not self._action_still_allowed(
            bid_ref, Feature.EDIT_CONDITION
        ) or not self._edit_dialog_owner_is_current(state):
            completed(
                UpdateConditionResultDto(
                    success=False,
                    error=CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_EDIT_ACCESS,
                )
            )
            return False
        if not self._flush_deferred_for_bid(bid_ref):
            completed(
                UpdateConditionResultDto(
                    success=False,
                    error=CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_PENDING_VISUAL_STATE,
                )
            )
            return False
        owners_reconciled = False

        def submit(active_lease, lease_completed) -> bool:
            def committed(_result) -> None:
                nonlocal owners_reconciled
                owners_reconciled = self._advance_edit_owners_after_save(
                    state, cond_uid
                )
                lease_completed(True)

            return self._submit_sql_condition_operation(
                bid_ref,
                ("edit_condition", str(cond_uid)),
                CONDITION_ACTION_HANDLER_TITLE_SAVE_CONDITION,
                lambda callback: write_service.queue_conditions_update(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    [cond_uid],
                    dto.get_changes(),
                    callback,
                    edit_lease_handle=active_lease,
                ),
                committed,
                lambda result: lease_completed(
                    False,
                    result.message
                    or CONDITION_ACTION_HANDLER_MESSAGE_FAILED_TO_SAVE_CONDITION,
                ),
            )

        def mutation_completed(success: bool, error=None) -> None:
            ownership_rejected = False
            if success:
                success = owners_reconciled and self._edit_dialog_owner_is_current(
                    state
                )
                ownership_rejected = not success
                if success:
                    state.dialog.refresh_condition_data(
                        self._project_data.get_bid_conditions()
                    )
                    self._coordinator.highlight_sidebar({cond_uid})
                else:
                    error = CONDITION_ACTION_HANDLER_MESSAGE_THE_ACTIVE_BID_OR_AUTHORITATIVE_CONDITION
            completed(
                UpdateConditionResultDto(
                    success=success,
                    error=str(error or "") if not success else "",
                    error_presented=not success and not ownership_rejected,
                )
            )

        return state.lease_session.submit_mutation(submit, mutation_completed)
