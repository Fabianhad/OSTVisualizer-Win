import functools
import logging
import weakref
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from PySide6 import QtWidgets
from shiboken6 import isValid

from ...application.dtos.active_bid_locked_error import ActiveBidLockedError
from ...application.dtos.collaboration_dtos import (
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ...application.dtos.write_reload_result import WriteReloadResult
from ...application.interfaces.i_database_mutation_executor import (
    ReplacedEntryError,
    SaveNeedsReloadError,
)
from ...application.utils.user_text import (
    shared_user_sentence,
    shared_user_text,
    user_error_message,
)
from ...domain.entities.file_state import normalize_path
from ...domain.entities.identity_refs import BidRef
from ...shared.texts import KNOWN_ENTRIES_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED
from ..components.progress_dialog import ProgressDialog, ProgressReporter
from ..errors import (
    projectwritehandler_is_not_fully_initialized,
    queued_project_creation_is_only_available,
)
from ..texts import (
    PROGRESS_DIALOG_LABEL_DUPLICATING,
    PROGRESS_DIALOG_LABEL_PASTING,
    PROJECT_WRITE_HANDLER_LABEL_BID_DATA,
    PROJECT_WRITE_HANDLER_LABEL_BID_OF,
    PROJECT_WRITE_HANDLER_LABEL_PROJECT_ASSIGNMENT,
    PROJECT_WRITE_HANDLER_LABEL_PROJECT_DATA,
    PROJECT_WRITE_HANDLER_LABEL_SELECTED_BID,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_COPIED_MOVE_THOSE_COPIES,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_COPIED_REOPEN_THE_DATABASE,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_DELETED_REOPEN_THE_DATABASE,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_DELETED_THE_OTHER_BIDS_WERE_NOT,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_MOVED_REOPEN_THE_DATABASE,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_MOVED_THE_OTHER_BIDS_WERE_NOT,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_PASTED_PASTE_ONLY_THE_MISSING_BIDS,
    PROJECT_WRITE_HANDLER_MESSAGE_BIDS_PASTED_REOPEN_THE_DATABASE,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_CHANGE_JOB_STATUS,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DELETE_BIDS,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DELETE_PROJECTS,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_BID,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_MOVE_BIDS,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_MOVE_BIDS_TO_DELETED,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_PASTE_BID,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_RENAME_PROJECT,
    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_RESTORE_BIDS,
    PROJECT_WRITE_HANDLER_MESSAGE_MOVE_BIDS_TO_DELETED_BIDS_YOU,
    PROJECT_WRITE_HANDLER_MESSAGE_MOVE_THIS_BID_TO_DELETED_BIDS,
    PROJECT_WRITE_HANDLER_MESSAGE_NOTES_WERE_LEFT_OUT_OF_THE_COPY,
    PROJECT_WRITE_HANDLER_MESSAGE_ONE_NOTE_WAS_LEFT_OUT_OF_THE_COPY,
    PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_BIDS_AND_ALL_THEIR,
    PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_EMPTY_PROJECTS_THIS_CANNOT,
    PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_THIS_BID_AND_ALL,
    PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_THIS_EMPTY_PROJECT_THIS,
    PROJECT_WRITE_HANDLER_MESSAGE_SOME_SELECTED_PROJECTS_STILL_HAVE_BIDS,
    PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_DELETED_BUT_THE,
    PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_DUPLICATED_BUT_THE,
    PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_MOVED_TO_DELETED,
    PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_PASTED_BUT_THE,
    PROJECT_WRITE_HANDLER_MESSAGE_THE_CHANGE_WAS_SAVED_BUT_THE,
    PROJECT_WRITE_HANDLER_NAME_BIDS,
    PROJECT_WRITE_HANDLER_TITLE_CANNOT_DELETE_PROJECT,
    PROJECT_WRITE_HANDLER_TITLE_DELETE_BIDS,
    PROJECT_WRITE_HANDLER_TITLE_DELETE_ERROR,
    PROJECT_WRITE_HANDLER_TITLE_DELETE_PROJECTS,
    PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_BID,
    PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_ERROR,
    PROJECT_WRITE_HANDLER_TITLE_JOB_STATUS,
    PROJECT_WRITE_HANDLER_TITLE_MOVE_BIDS,
    PROJECT_WRITE_HANDLER_TITLE_MOVE_ERROR,
    PROJECT_WRITE_HANDLER_TITLE_MOVE_TO_DELETED_BIDS,
    PROJECT_WRITE_HANDLER_TITLE_NEW_PROJECT,
    PROJECT_WRITE_HANDLER_TITLE_PASTE_BIDS,
    PROJECT_WRITE_HANDLER_TITLE_PASTE_ERROR,
    PROJECT_WRITE_HANDLER_TITLE_PASTE_PARTIALLY_COMPLETED,
    PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR,
    PROJECT_WRITE_HANDLER_TITLE_RENAME_ERROR,
    PROJECT_WRITE_HANDLER_TITLE_RENAME_PROJECT,
    PROJECT_WRITE_HANDLER_TITLE_RESTORE_BIDS,
    PROJECT_WRITE_HANDLER_TITLE_RESTORE_ERROR,
)
from ..utils.messagebox import (
    DB_LOCKED_HINT,
    confirm,
    queued_change_failure_message,
    show_error,
    show_info,
    show_warning,
)
from ..utils.qt_lifecycle import delete_later_if_valid
from ..utils.uncertain_save import save_or_reload

T = TypeVar("T")

_DELETED_BIDS_PROJECT_UID = "1"
logger = logging.getLogger(__name__)


@dataclass
class _PasteBidsResult:
    success: bool
    reload_success: bool
    pasted_count: int = 0
    unassigned_count: int = 0
    error: Exception | None = None
    failure_reason: str | None = None
    notes_left_out: int = 0


def _reason_or_lock_hint(failure_reason: str | None) -> str:
    return shared_user_sentence(failure_reason or "") or DB_LOCKED_HINT


def _for_the_names_of_the_click(command: Callable[..., T]) -> Callable[..., T]:
    @functools.wraps(command)
    def run(self, *args, **kwargs) -> T:
        self._told_as_replaced.clear()
        with self.project_data.listed_names_held():
            return command(self, *args, **kwargs)

    return run


class ProjectWriteHandler:
    def __init__(
        self,
        window,
        project_data_service,
        project_write_service,
        ui_state_manager,
        deferred_persistence_manager,
    ) -> None:
        self.window = window
        self.ui_state_manager = ui_state_manager
        self.project_data = project_data_service
        self._write_service = project_write_service
        self._deferred_persistence = deferred_persistence_manager
        self._duplicate_action = None
        self._duplicate_in_progress = False
        self._ui_event_coordinator = None
        self._pending_sql_operations: set[tuple[str, ...]] = set()
        self._told_as_replaced: set[str] = set()

    def set_ui_event_coordinator(self, coordinator) -> None:
        self._ui_event_coordinator = coordinator

    def _uses_sql_queue(self, database_id: str) -> bool:
        return self._write_service.uses_sql_collaboration_mutations(database_id)

    def _submit_sql_hierarchy_operation(
        self,
        database_id: str,
        operation_key: tuple[str, ...],
        title: str,
        submit,
        on_committed=None,
        on_failed=None,
    ) -> bool:
        if self._ui_event_coordinator is None:
            raise projectwritehandler_is_not_fully_initialized()
        key = (str(database_id), *(str(value) for value in operation_key))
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
            handler._ui_event_coordinator.refresh_hierarchy_projection()
            handler._ui_event_coordinator.present_queued_mutation_error(
                database_id,
                title,
                result,
            )
            if on_failed is not None:
                on_failed(result)

        try:
            submit(complete)
        except ActiveBidLockedError:
            self._pending_sql_operations.discard(key)
            if on_failed is not None:
                on_failed(None)
            logger.warning("%s blocked: the active bid is locked", title)
            self._ui_event_coordinator.tell_bid_locked_before_the_save()
            return False
        except (RuntimeError, ValueError) as exc:
            self._pending_sql_operations.discard(key)
            if on_failed is not None:
                on_failed(None)
            show_warning(self.window, title, queued_change_failure_message(exc), exc)
            return False
        except Exception:
            self._pending_sql_operations.discard(key)
            raise
        return True

    def _save_or_reload(
        self,
        file_path: str,
        save: Callable[[], object],
        tell_replaced: Callable[[str], None] | None = None,
    ) -> object | None:
        options = {}

        def save_or_note_the_refusal() -> object:
            try:
                return save()
            except ReplacedEntryError:
                if tell_replaced is not None:
                    options["show"] = tell_replaced
                elif file_path in self._told_as_replaced:
                    options["show"] = lambda _message: None
                raise

        return save_or_reload(
            save_or_note_the_refusal,
            lambda: self._ui_event_coordinator.recover_uncertain_save(
                file_path, **options
            ),
        )

    def set_duplicate_action(self, action) -> None:
        self._duplicate_action = action

    def _flush_deferred_for_file(self, file_path: str | None) -> bool:
        if not file_path:
            return True
        refused_before = self._deferred_persistence.replaced_refusals()
        flushed = bool(self._deferred_persistence.flush_for_file(file_path))
        if self._deferred_persistence.replaced_refusals() != refused_before:
            self._told_as_replaced.add(file_path)
        return flushed

    def _discard_deleting_bid_selected_page_writes(
        self, file_path: str, bid_uids: list[str]
    ) -> None:
        self._deferred_persistence.cancel_bid_selected_pages(file_path, bid_uids)

    def _discard_project_delete_selected_page_writes(self, file_path: str) -> None:
        self._deferred_persistence.cancel_bid_selected_pages_for_file(file_path)

    def duplicate_selected(self) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
            return
        self.duplicate_bid(bid_ref)

    @_for_the_names_of_the_click
    def duplicate_bid(self, bid_ref: BidRef) -> None:
        if self._duplicate_in_progress:
            return
        bid_name = self._duplicate_bid_name(bid_ref)
        if not self._flush_deferred_for_file(bid_ref.file_path):
            return
        if self._uses_sql_queue(bid_ref.file_path):
            self._set_duplicate_busy(True)
            try:
                target_project_uid = self.project_data.find_project_uid_for_bid(bid_ref)
                submitted = self._submit_sql_hierarchy_operation(
                    bid_ref.file_path,
                    ("duplicate_bid", bid_ref.bid_uid),
                    PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_BID,
                    lambda callback: self._write_service.queue_bids_duplicate(
                        bid_ref.file_path,
                        [bid_ref.bid_uid],
                        target_project_uid,
                        callback,
                    ),
                    self._finish_sql_duplicate,
                    lambda _result: self._set_duplicate_busy(False),
                )
            except Exception:
                self._set_duplicate_busy(False)
                raise
            if not submitted:
                self._set_duplicate_busy(False)
            return
        reporter = ProgressReporter()
        self._set_duplicate_busy(True)
        try:
            outcome = self._save_or_reload(
                bid_ref.file_path,
                lambda: self._run_progress_dialog(
                    bid_name,
                    lambda: self._duplicate_bid_with_reload(bid_ref, reporter),
                    label_text=PROGRESS_DIALOG_LABEL_DUPLICATING,
                    reporter=reporter,
                ),
            )
        finally:
            self._set_duplicate_busy(False)
        if outcome is None or not isValid(self.window):
            return
        _rc, result, worker_error = outcome
        if worker_error is not None:
            show_error(
                self.window,
                PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_ERROR,
                PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_BID.format(
                    db_locked_hint=user_error_message(worker_error, DB_LOCKED_HINT)
                ),
                worker_error,
                context=f"Bid duplication worker raised: {worker_error}",
            )
            return
        if result is not None and result.write_success and result.value:
            if result.reload_success:
                self._write_service.notify_database_refreshed(bid_ref.file_path)
            else:
                show_warning(
                    self.window,
                    PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR,
                    PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_DUPLICATED_BUT_THE,
                    context=f"Bid duplicated but database reload failed: {bid_ref}",
                )
            self._tell_notes_left_out(
                PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_BID, result.notes_left_out
            )
            return
        if result is None or not result.write_success or not result.value:
            show_error(
                self.window,
                PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_ERROR,
                PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DUPLICATE_BID.format(
                    db_locked_hint=DB_LOCKED_HINT
                ),
            )

    def _duplicate_bid_with_reload(
        self, bid_ref: BidRef, reporter: ProgressReporter
    ) -> WriteReloadResult:
        reporter.report(PROJECT_WRITE_HANDLER_LABEL_BID_DATA)
        result = self._write_service.duplicate_bid_result(
            bid_ref.file_path, bid_ref.bid_uid, reload=False
        )
        if not result.write_success or not result.value:
            return result
        reporter.report(PROJECT_WRITE_HANDLER_LABEL_PROJECT_DATA)
        reload_success = self._write_service.reload_database(bid_ref.file_path)
        return WriteReloadResult(
            value=str(result.value),
            write_success=True,
            reload_success=reload_success,
            notes_left_out=result.notes_left_out,
        )

    def _finish_sql_duplicate(self, result: QueuedMutationResult) -> None:
        self._set_duplicate_busy(False)
        self._tell_notes_left_out_of_sql_copy(
            PROJECT_WRITE_HANDLER_TITLE_DUPLICATE_BID, result
        )

    def _tell_notes_left_out_of_sql_copy(
        self, title: str, result: QueuedMutationResult
    ) -> None:
        if result.authoritative_result is not None:
            self._tell_notes_left_out(title, result.authoritative_result.notes_left_out)

    def _tell_notes_left_out(self, title: str, note_count: int) -> None:
        if not note_count:
            return
        message = (
            PROJECT_WRITE_HANDLER_MESSAGE_ONE_NOTE_WAS_LEFT_OUT_OF_THE_COPY
            if note_count == 1
            else PROJECT_WRITE_HANDLER_MESSAGE_NOTES_WERE_LEFT_OUT_OF_THE_COPY.format(
                note_count=note_count
            )
        )
        show_info(self.window, title, message)

    def _duplicate_bid_name(self, bid_ref: BidRef) -> str:
        bid_info = self.project_data.get_hierarchy().find_bid_info(bid_ref)
        return (
            bid_info.name
            if bid_info and bid_info.name
            else PROJECT_WRITE_HANDLER_LABEL_SELECTED_BID
        )

    def _set_duplicate_busy(self, busy: bool) -> None:
        self._duplicate_in_progress = busy
        if busy and self._duplicate_action:
            self._duplicate_action.setEnabled(False)
        elif not busy and self._ui_event_coordinator is not None:
            self._ui_event_coordinator.refresh_toolbar()

    def delete_selected(self, selection_after_delete: dict | None = None) -> None:
        bid_refs = self.ui_state_manager.get_selected_bid_refs()
        project_uids = self.ui_state_manager.selected_project_uids
        if bid_refs:
            self._delete_bids(bid_refs, selection_after_delete)
            return
        if project_uids:
            file_path = self.ui_state_manager.selected_project_file_path
            self._delete_projects(project_uids, file_path)

    @_for_the_names_of_the_click
    def rename_project(
        self, project_uid: str, new_name: str, file_path: str | None
    ) -> bool:
        resolved_path = file_path or self.project_data.get_current_file_path()
        if not resolved_path or not new_name.strip():
            return False
        if not self._flush_deferred_for_file(resolved_path):
            return False
        if self._uses_sql_queue(resolved_path):
            return self._submit_sql_hierarchy_operation(
                resolved_path,
                ("rename_project", str(project_uid)),
                PROJECT_WRITE_HANDLER_TITLE_RENAME_PROJECT,
                lambda callback: self._write_service.queue_project_rename(
                    resolved_path,
                    project_uid,
                    new_name.strip(),
                    callback,
                ),
            )
        result = self._save_or_reload(
            resolved_path,
            lambda: self._write_service.rename_project(
                resolved_path, project_uid, new_name.strip()
            ),
        )
        if result is None:
            return True
        if result.refresh_failed:
            self._warn_saved_without_refresh()
            return True
        if not result:
            show_error(
                self.window,
                PROJECT_WRITE_HANDLER_TITLE_RENAME_ERROR,
                PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_RENAME_PROJECT.format(
                    db_locked_hint=_reason_or_lock_hint(result.failure_reason)
                ),
            )
            return False
        return True

    def create_project(
        self,
        file_path: str,
        name: str,
        on_created: Callable[[str], None],
    ) -> bool:
        if not self._uses_sql_queue(file_path):
            raise queued_project_creation_is_only_available()

        def committed(result: QueuedMutationResult) -> None:
            authoritative = result.authoritative_result
            created = (
                authoritative.created_resource_ids if authoritative is not None else ()
            )
            if len(created) == 1:
                on_created(str(created[0]))

        return self._submit_sql_hierarchy_operation(
            file_path,
            ("create_project", name),
            PROJECT_WRITE_HANDLER_TITLE_NEW_PROJECT,
            lambda callback: self._write_service.queue_project_create(
                file_path,
                name,
                callback,
            ),
            committed,
        )

    @_for_the_names_of_the_click
    def update_bid_job_status(self, bid_ref: BidRef, job_status_uid: str) -> None:
        if not bid_ref or not bid_ref.file_path or not bid_ref.bid_uid:
            return
        if not self._flush_deferred_for_file(bid_ref.file_path):
            return
        if self._uses_sql_queue(bid_ref.file_path):
            self._submit_sql_hierarchy_operation(
                bid_ref.file_path,
                ("bid_job_status", bid_ref.bid_uid),
                PROJECT_WRITE_HANDLER_TITLE_JOB_STATUS,
                lambda callback: self._write_service.queue_bid_job_status_update(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    job_status_uid,
                    callback,
                ),
            )
            return
        result = self._save_or_reload(
            bid_ref.file_path,
            lambda: self._write_service.update_bid_job_status_result(
                bid_ref.file_path, bid_ref.bid_uid, job_status_uid
            ),
        )
        if result is None:
            return
        if result.refresh_failed:
            self._warn_saved_without_refresh()
        elif not result:
            show_error(
                self.window,
                PROJECT_WRITE_HANDLER_TITLE_JOB_STATUS,
                PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_CHANGE_JOB_STATUS.format(
                    db_locked_hint=_reason_or_lock_hint(result.failure_reason)
                ),
            )

    @_for_the_names_of_the_click
    def move_bids(self, bid_refs: list[BidRef], target_project_uid: str | None) -> bool:
        if not bid_refs:
            return True
        groups_by_file = {}
        for file_path, uids in self._group_bids_by_file(bid_refs).items():
            if not self._uses_sql_queue(file_path):
                groups_by_file[file_path] = [(uids, target_project_uid, None)]
                continue
            if not self._flush_deferred_for_file(file_path):
                return False
            if not self._submit_sql_hierarchy_operation(
                file_path,
                ("move_bids", *uids),
                PROJECT_WRITE_HANDLER_TITLE_MOVE_BIDS,
                lambda callback, fp=file_path, values=uids: (
                    self._write_service.queue_bids_move(
                        fp,
                        values,
                        target_project_uid,
                        callback,
                    )
                ),
            ):
                return False
        return self._move_bids_local(
            groups_by_file,
            PROJECT_WRITE_HANDLER_TITLE_MOVE_ERROR,
            PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_MOVE_BIDS,
        )

    def _move_bids_local(
        self,
        groups_by_file: dict[str, list[tuple[list[str], str | None, str | None]]],
        title: str,
        failure_message: str,
    ) -> bool:
        moved_count = 0
        refresh_failed = False
        for file_path, groups in groups_by_file.items():
            flushed = self._flush_deferred_for_file(file_path)
            if not flushed and not moved_count:
                return False
            result = (
                self._save_or_reload(
                    file_path,
                    lambda fp=file_path, moved=groups: (
                        self._write_service.move_bid_groups(fp, moved)
                    ),
                    self._tell_the_rest_was_not_moved(
                        title, moved_count, groups_by_file, refresh_failed
                    ),
                )
                if flushed
                else WriteReloadResult()
            )
            if result is None:
                return False
            if not result.write_success:
                self._show_move_failure(
                    title,
                    failure_message,
                    moved_count,
                    groups_by_file,
                    refresh_failed,
                    result.failure_reason,
                )
                return False
            moved_count += self._grouped_bid_count(groups)
            refresh_failed = refresh_failed or result.refresh_failed
        if refresh_failed:
            self._warn_saved_without_refresh()
        return True

    @staticmethod
    def _grouped_bid_count(
        groups: list[tuple[list[str], str | None, str | None]],
    ) -> int:
        return sum(len(uids) for uids, _target, _orig in groups)

    def _show_move_failure(
        self,
        title: str,
        failure_message: str,
        moved_count: int,
        groups_by_file: dict[str, list[tuple[list[str], str | None, str | None]]],
        refresh_failed: bool,
        failure_reason: str | None,
    ) -> None:
        reason = shared_user_sentence(failure_reason or "")
        if not moved_count:
            message = failure_message
        elif refresh_failed:
            message = PROJECT_WRITE_HANDLER_MESSAGE_BIDS_MOVED_REOPEN_THE_DATABASE
        else:
            message = PROJECT_WRITE_HANDLER_MESSAGE_BIDS_MOVED_THE_OTHER_BIDS_WERE_NOT
        text = message.format(
            stored_count=moved_count,
            bid_count=sum(
                self._grouped_bid_count(groups) for groups in groups_by_file.values()
            ),
            db_locked_hint=reason or DB_LOCKED_HINT,
        )
        if refresh_failed and reason:
            text = f"{text}\n\n{reason}"
        show_error(self.window, title, text)

    def _tell_the_rest_was_not_moved(
        self,
        title: str,
        moved_count: int,
        groups_by_file: dict[str, list[tuple[list[str], str | None, str | None]]],
        refresh_failed: bool,
    ) -> Callable[[str], None] | None:
        if not moved_count:
            return None
        return lambda reason: self._show_move_failure(
            title, "", moved_count, groups_by_file, refresh_failed, reason
        )

    def _tell_the_rest_was_not_deleted(
        self,
        deleted_count: int,
        uids_by_file: dict[str, list[str]],
        refresh_failed: bool,
    ) -> Callable[[str], None] | None:
        if not deleted_count:
            return None
        return lambda reason: show_error(
            self.window,
            PROJECT_WRITE_HANDLER_TITLE_DELETE_ERROR,
            self._purge_failure_text(
                deleted_count, uids_by_file, refresh_failed, reason
            ),
        )

    def _warn_saved_without_refresh(self) -> None:
        show_warning(
            self.window,
            PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR,
            PROJECT_WRITE_HANDLER_MESSAGE_THE_CHANGE_WAS_SAVED_BUT_THE,
        )

    @_for_the_names_of_the_click
    def paste_bids(
        self,
        bid_refs: list[BidRef],
        target_project_uid: str | None,
        is_cut: bool = False,
        on_cut_committed: Callable[[], None] | None = None,
    ) -> bool:
        if not bid_refs:
            return True
        grouped_refs = self._group_bids_by_file(bid_refs)
        if len(grouped_refs) != 1:
            return False
        file_path, bid_uids = next(iter(grouped_refs.items()))
        bid_refs = [BidRef(file_path, bid_uid) for bid_uid in bid_uids]
        source_projects = (
            {}
            if is_cut
            else {
                ref.bid_uid: self.project_data.find_project_uid_for_bid(ref)
                for ref in bid_refs
            }
        )
        if not self._flush_deferred_for_file(file_path):
            return False
        if self._uses_sql_queue(file_path):
            return self._paste_bids_sql(
                file_path, bid_refs, target_project_uid, is_cut, on_cut_committed
            )
        return self._paste_bids_local(
            file_path,
            bid_refs,
            target_project_uid,
            is_cut,
            on_cut_committed,
            source_projects,
        )

    def _paste_bids_sql(
        self,
        file_path: str,
        bid_refs: list[BidRef],
        target_project_uid: str | None,
        is_cut: bool,
        on_cut_committed: Callable[[], None] | None,
    ) -> bool:
        bid_uids = [ref.bid_uid for ref in bid_refs]
        if is_cut:
            return self._submit_sql_hierarchy_operation(
                file_path,
                ("paste_move_bids", *bid_uids),
                PROJECT_WRITE_HANDLER_TITLE_MOVE_BIDS,
                lambda callback: self._write_service.queue_bids_move(
                    file_path,
                    bid_uids,
                    target_project_uid,
                    callback,
                ),
                (
                    (lambda _result: on_cut_committed())
                    if on_cut_committed is not None
                    else None
                ),
            )
        return self._submit_sql_hierarchy_operation(
            file_path,
            ("paste_duplicate_bids", *bid_uids),
            PROJECT_WRITE_HANDLER_TITLE_PASTE_BIDS,
            lambda callback: self._write_service.queue_bids_duplicate(
                file_path,
                bid_uids,
                target_project_uid,
                callback,
            ),
            lambda result: self._tell_notes_left_out_of_sql_copy(
                PROJECT_WRITE_HANDLER_TITLE_PASTE_BIDS, result
            ),
        )

    def _paste_bids_local(
        self,
        file_path: str,
        bid_refs: list[BidRef],
        target_project_uid: str | None,
        is_cut: bool,
        on_cut_committed: Callable[[], None] | None,
        source_projects: dict[str, str | None],
    ) -> bool:
        label = self._paste_bid_label(bid_refs)
        reporter = ProgressReporter()
        outcome = self._save_or_reload(
            file_path,
            lambda: self._run_progress_dialog(
                label,
                lambda: self._paste_bids_with_reload(
                    bid_refs,
                    target_project_uid,
                    is_cut,
                    source_projects,
                    reporter,
                ),
                label_text=PROGRESS_DIALOG_LABEL_PASTING,
                reporter=reporter,
            ),
        )
        if outcome is None or not isValid(self.window):
            return False
        _rc, result, worker_error = outcome
        if worker_error is not None:
            logger.error(
                "Bid paste worker raised: %s",
                worker_error,
                exc_info=(
                    type(worker_error),
                    worker_error,
                    worker_error.__traceback__,
                ),
            )
        paste_result = result if isinstance(result, _PasteBidsResult) else None
        if paste_result is None or not paste_result.pasted_count:
            error = worker_error if paste_result is None else paste_result.error
            message = PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_PASTE_BID.format(
                db_locked_hint=_reason_or_lock_hint(
                    None if paste_result is None else paste_result.failure_reason
                )
            )
            show_error(
                self.window,
                PROJECT_WRITE_HANDLER_TITLE_PASTE_ERROR,
                message if error is None else user_error_message(error, message),
            )
            return False
        try:
            if paste_result.reload_success:
                self._write_service.notify_database_refreshed(file_path)
        finally:
            if paste_result.success and is_cut and on_cut_committed is not None:
                on_cut_committed()
            self._warn_about_saved_paste(paste_result, len(bid_refs))
            self._tell_notes_left_out(
                PROJECT_WRITE_HANDLER_TITLE_PASTE_BIDS, paste_result.notes_left_out
            )
        return True

    def _warn_about_saved_paste(
        self, paste_result: _PasteBidsResult, bid_count: int
    ) -> None:
        if paste_result.success:
            if not paste_result.reload_success:
                show_warning(
                    self.window,
                    PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR,
                    PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_PASTED_BUT_THE,
                    context="Bid paste completed but database reload failed",
                )
            return
        logger.error("Bid paste partially completed before failing")
        if paste_result.unassigned_count:
            message = (
                PROJECT_WRITE_HANDLER_MESSAGE_BIDS_COPIED_MOVE_THOSE_COPIES
                if paste_result.reload_success
                else PROJECT_WRITE_HANDLER_MESSAGE_BIDS_COPIED_REOPEN_THE_DATABASE
            )
        else:
            message = (
                PROJECT_WRITE_HANDLER_MESSAGE_BIDS_PASTED_PASTE_ONLY_THE_MISSING_BIDS
                if paste_result.reload_success
                else PROJECT_WRITE_HANDLER_MESSAGE_BIDS_PASTED_REOPEN_THE_DATABASE
            )
        message = message.format(
            pasted_count=paste_result.pasted_count,
            bid_count=bid_count,
            unassigned_count=paste_result.unassigned_count,
        )
        reasons = (
            None
            if paste_result.error is None
            else shared_user_text(paste_result.error),
            shared_user_sentence(paste_result.failure_reason or ""),
        )
        show_warning(
            self.window,
            PROJECT_WRITE_HANDLER_TITLE_PASTE_PARTIALLY_COMPLETED,
            "\n\n".join(dict.fromkeys((message, *filter(None, reasons)))),
        )

    def _paste_bids_with_reload(
        self,
        bid_refs: list[BidRef],
        target_project_uid: str | None,
        is_cut: bool,
        source_projects: dict[str, str | None],
        reporter: ProgressReporter,
    ) -> _PasteBidsResult:
        file_path = bid_refs[0].file_path
        total = len(bid_refs)
        pasted_count = 0
        unassigned_count = 0
        error = None
        failure_reason = None
        notes_left_out = 0
        if is_cut:
            reporter.report(PROJECT_WRITE_HANDLER_LABEL_BID_DATA)
            bid_uids = [ref.bid_uid for ref in bid_refs]
            moved = self._write_service.move_bids(
                file_path,
                bid_uids,
                target_project_uid,
                publish_database_refreshed_after_write=False,
            )
            if moved:
                pasted_count = total
            else:
                failure_reason = moved.failure_reason
        else:
            moved_uids: list[str] = []
            created_uids: set[str] = set()
            for index, ref in enumerate(bid_refs, start=1):
                reporter.report(
                    PROJECT_WRITE_HANDLER_LABEL_BID_OF.format(index=index, total=total)
                )
                if ref.bid_uid in created_uids:
                    error = ReplacedEntryError(
                        KNOWN_ENTRIES_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED
                    )
                    break
                try:
                    duplicated = self._write_service.duplicate_bid_result(
                        ref.file_path,
                        ref.bid_uid,
                        reload=False,
                        next_project_uid=target_project_uid,
                    )
                except ReplacedEntryError as exc:
                    if not pasted_count:
                        raise
                    error = exc
                    break
                except SaveNeedsReloadError:
                    raise
                except Exception as exc:
                    logger.exception(
                        "Failed to paste bid %s in %s", ref.bid_uid, ref.file_path
                    )
                    error = exc
                    break
                if not duplicated.write_success or not duplicated.value:
                    break
                pasted_count += 1
                created_uids.add(str(duplicated.value))
                self.project_data.hold_own_copy(file_path, str(duplicated.value))
                notes_left_out += duplicated.notes_left_out
                if source_projects.get(ref.bid_uid) != target_project_uid:
                    moved_uids.append(str(duplicated.value))
            if moved_uids:
                reporter.report(PROJECT_WRITE_HANDLER_LABEL_PROJECT_ASSIGNMENT)
                try:
                    moved = self._write_service.move_bids(
                        file_path,
                        moved_uids,
                        target_project_uid,
                        publish_database_refreshed_after_write=False,
                    )
                except ReplacedEntryError as exc:
                    error, moved = exc, WriteReloadResult()
                if not moved:
                    unassigned_count = len(moved_uids)
                    failure_reason = moved.failure_reason
        if not pasted_count:
            return _PasteBidsResult(
                False, False, error=error, failure_reason=failure_reason
            )
        reporter.report(PROJECT_WRITE_HANDLER_LABEL_PROJECT_DATA)
        reload_success = self._write_service.reload_database(file_path)
        return _PasteBidsResult(
            pasted_count == total and not unassigned_count,
            reload_success,
            pasted_count,
            unassigned_count,
            error,
            failure_reason,
            notes_left_out,
        )

    def _paste_bid_label(self, bid_refs: list[BidRef]) -> str:
        if len(bid_refs) != 1:
            return PROJECT_WRITE_HANDLER_NAME_BIDS.format(bid_count=len(bid_refs))
        return self._duplicate_bid_name(bid_refs[0])

    def _run_progress_dialog(
        self,
        label: str,
        task_fn: Callable[[], object],
        label_text: str,
        reporter: ProgressReporter,
    ) -> tuple[QtWidgets.QDialog.DialogCode, object, Exception | None]:
        dialog = ProgressDialog(
            label,
            task_fn,
            parent=self.window,
            reporter=reporter,
            label_text=label_text,
        )
        try:
            rc = dialog.exec()
            if not isValid(dialog):
                return rc, None, None
            if isinstance(dialog.error, SaveNeedsReloadError) and isValid(self.window):
                raise dialog.error
            return rc, dialog.result, dialog.error
        finally:
            try:
                dialog.cleanup()
            finally:
                delete_later_if_valid(dialog)

    @_for_the_names_of_the_click
    def restore_bids(self, bid_refs: list[BidRef]) -> None:
        groups: dict[tuple, list[str]] = defaultdict(list)
        for ref in bid_refs:
            orig = self._get_bid_orig_project_uid(ref)
            groups[(ref.file_path, orig)].append(ref.bid_uid)
        groups_by_file = defaultdict(list)
        for (file_path, orig_project_uid), uids in groups.items():
            if not self._uses_sql_queue(file_path):
                groups_by_file[file_path].append((uids, orig_project_uid, None))
                continue
            if not self._flush_deferred_for_file(file_path):
                return
            self._submit_sql_hierarchy_operation(
                file_path,
                ("restore_bids", *uids),
                PROJECT_WRITE_HANDLER_TITLE_RESTORE_BIDS,
                lambda callback, fp=file_path, values=uids, target=orig_project_uid: (
                    self._write_service.queue_bids_move(
                        fp,
                        values,
                        target,
                        callback,
                        original_project_uid=_DELETED_BIDS_PROJECT_UID,
                    )
                ),
            )
        self._move_bids_local(
            groups_by_file,
            PROJECT_WRITE_HANDLER_TITLE_RESTORE_ERROR,
            PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_RESTORE_BIDS,
        )

    def _get_bid_orig_project_uid(self, bid_ref: BidRef) -> str | None:
        bid_info = self.project_data.get_hierarchy().find_bid_info(bid_ref)
        return bid_info.orig_bid_project_uid if bid_info else None

    def delete_bids(
        self, bid_refs: list[BidRef], selection_after_delete: dict | None = None
    ) -> None:
        self._delete_bids(bid_refs, selection_after_delete)

    def delete_projects(self, file_path: str, project_uids: list[str]) -> None:
        self._delete_projects(project_uids, file_path)

    def _group_bids_by_file(self, bid_refs: list[BidRef]) -> dict[str, list[str]]:
        grouped: dict[str, tuple[str, list[str]]] = {}
        for ref in bid_refs:
            key = normalize_path(ref.file_path)
            if key not in grouped:
                grouped[key] = (ref.file_path, [])
            grouped[key][1].append(ref.bid_uid)
        return dict(grouped.values())

    @_for_the_names_of_the_click
    def _delete_bids(
        self, bid_refs: list[BidRef], selection_after_delete: dict | None = None
    ) -> None:
        in_trash: list[BidRef] = []
        active: list[BidRef] = []
        active_orig: dict[str, list[BidRef]] = defaultdict(list)
        for ref in bid_refs:
            current_project_uid = self.project_data.find_project_uid_for_bid(ref)
            if current_project_uid == _DELETED_BIDS_PROJECT_UID:
                in_trash.append(ref)
            else:
                active.append(ref)
                active_orig[current_project_uid or ""].append(ref)
        if in_trash and not self._purge_trashed_bids(in_trash, selection_after_delete):
            return
        if active:
            self._trash_active_bids(active, active_orig, selection_after_delete)

    def _purge_trashed_bids(
        self, in_trash: list[BidRef], selection_after_delete: dict | None
    ) -> bool:
        n = len(in_trash)
        msg = (
            PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_THIS_BID_AND_ALL
            if n == 1
            else PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_BIDS_AND_ALL_THEIR.format(
                bid_count=n
            )
        )
        if not confirm(self.window, PROJECT_WRITE_HANDLER_TITLE_DELETE_BIDS, msg):
            return False
        uids_by_file = {}
        for file_path, uids in self._group_bids_by_file(in_trash).items():
            if not self._uses_sql_queue(file_path):
                uids_by_file[file_path] = uids
                continue
            self._discard_deleting_bid_selected_page_writes(file_path, uids)
            if not self._flush_deferred_for_file(file_path):
                return False
            selected_bid = self.ui_state_manager.get_selected_bid_ref()
            selection_owner = (
                selected_bid if self._holds_selected_bid(file_path, uids) else None
            )
            selection_bid_owner = (
                self.project_data.get_bid(selected_bid)
                if selection_owner is not None
                else None
            )
            self._submit_sql_hierarchy_operation(
                file_path,
                ("delete_bids", *uids),
                PROJECT_WRITE_HANDLER_TITLE_DELETE_BIDS,
                lambda callback, fp=file_path, values=uids: (
                    self._write_service.queue_bids_delete(
                        fp,
                        values,
                        callback,
                    )
                ),
                lambda _result, fp=file_path, owner=selection_owner, bid_owner=selection_bid_owner: (
                    self._finish_sql_bid_removal(
                        fp,
                        selection_after_delete,
                        owner,
                        bid_owner,
                    )
                ),
            )
        return self._purge_bids_local(uids_by_file, selection_after_delete)

    def _purge_bids_local(
        self, uids_by_file: dict[str, list[str]], selection_after_delete: dict | None
    ) -> bool:
        deleted_count = 0
        refresh_failed = False
        for file_path, uids in uids_by_file.items():
            self._discard_deleting_bid_selected_page_writes(file_path, uids)
            flushed = self._flush_deferred_for_file(file_path)
            if not flushed and not deleted_count:
                return False
            clears_active_bid = self._holds_selected_bid(file_path, uids)
            try:
                deleted = flushed and self._save_or_reload(
                    file_path,
                    lambda fp=file_path, deleting=uids: self._write_service.delete_bids(
                        fp,
                        deleting,
                        publish_database_refreshed_after_write=False,
                    ),
                    self._tell_the_rest_was_not_deleted(
                        deleted_count, uids_by_file, refresh_failed
                    ),
                )
            except Exception as exc:
                show_error(
                    self.window,
                    PROJECT_WRITE_HANDLER_TITLE_DELETE_ERROR,
                    self._purge_failure_text(
                        deleted_count,
                        uids_by_file,
                        refresh_failed,
                        user_error_message(exc, ""),
                    ),
                    exc,
                    context=f"Failed to delete bids {uids} in {file_path}",
                )
                return False
            if deleted is None:
                return False
            if not deleted:
                show_error(
                    self.window,
                    PROJECT_WRITE_HANDLER_TITLE_DELETE_ERROR,
                    self._purge_failure_text(
                        deleted_count, uids_by_file, refresh_failed
                    ),
                )
                return False
            deleted_count += len(uids)
            if not self._refresh_after_bid_removal(
                file_path, clears_active_bid, selection_after_delete
            ):
                refresh_failed = True
        if refresh_failed:
            self._warn_bids_removed_without_refresh(
                deleted_count, PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_DELETED_BUT_THE
            )
        return not refresh_failed

    @staticmethod
    def _purge_failure_text(
        deleted_count: int,
        uids_by_file: dict[str, list[str]],
        refresh_failed: bool,
        reason: str = "",
    ) -> str:
        bid_count = sum(len(uids) for uids in uids_by_file.values())
        if refresh_failed:
            message = (
                PROJECT_WRITE_HANDLER_MESSAGE_BIDS_DELETED_REOPEN_THE_DATABASE.format(
                    stored_count=deleted_count, bid_count=bid_count
                )
            )
            return f"{message}\n\n{reason}" if reason else message
        message = (
            PROJECT_WRITE_HANDLER_MESSAGE_BIDS_DELETED_THE_OTHER_BIDS_WERE_NOT
            if deleted_count
            else PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DELETE_BIDS
        )
        return message.format(
            stored_count=deleted_count,
            bid_count=bid_count,
            db_locked_hint=reason or DB_LOCKED_HINT,
        )

    def _holds_selected_bid(self, file_path: str, uids: list[str]) -> bool:
        selected_bid = self.ui_state_manager.get_selected_bid_ref()
        return bool(
            selected_bid
            and selected_bid.file_path == file_path
            and selected_bid.bid_uid in uids
        )

    def _refresh_after_bid_removal(
        self,
        file_path: str,
        clears_active_bid: bool,
        selection_after_delete: dict | None,
    ) -> bool:
        if clears_active_bid:
            self.ui_state_manager.set_bid_selection(None)
            self.project_data.clear_bid()
        if not self._write_service.reload_database(file_path):
            return False
        if clears_active_bid or selection_after_delete:
            self._apply_delete_selection_state(file_path, selection_after_delete)
        try:
            self._write_service.notify_database_refreshed(file_path)
        except Exception:
            logger.exception("Failed to refresh %s after bids were removed", file_path)
            return False
        return True

    def _warn_bids_removed_without_refresh(
        self, removed_count: int, one_bid_message: str
    ) -> None:
        if removed_count > 1:
            self._warn_saved_without_refresh()
            return
        show_warning(
            self.window, PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR, one_bid_message
        )

    def _trash_active_bids(
        self,
        active: list[BidRef],
        active_orig: dict[str, list[BidRef]],
        selection_after_delete: dict | None,
    ) -> None:
        n = len(active)
        msg = (
            PROJECT_WRITE_HANDLER_MESSAGE_MOVE_THIS_BID_TO_DELETED_BIDS
            if n == 1
            else (
                PROJECT_WRITE_HANDLER_MESSAGE_MOVE_BIDS_TO_DELETED_BIDS_YOU.format(
                    bid_count=n
                )
            )
        )
        if not confirm(
            self.window, PROJECT_WRITE_HANDLER_TITLE_MOVE_TO_DELETED_BIDS, msg
        ):
            return
        groups_by_file = defaultdict(list)
        for orig_project_uid, refs in active_orig.items():
            for file_path, uids in self._group_bids_by_file(refs).items():
                if not self._uses_sql_queue(file_path):
                    groups_by_file[file_path].append(
                        (uids, _DELETED_BIDS_PROJECT_UID, orig_project_uid or None)
                    )
                    continue
                self._discard_deleting_bid_selected_page_writes(file_path, uids)
                if not self._flush_deferred_for_file(file_path):
                    return
                selected_bid = self.ui_state_manager.get_selected_bid_ref()
                selection_owner = (
                    selected_bid if self._holds_selected_bid(file_path, uids) else None
                )
                selection_bid_owner = (
                    self.project_data.get_bid(selected_bid)
                    if selection_owner is not None
                    else None
                )
                self._submit_sql_hierarchy_operation(
                    file_path,
                    ("trash_bids", *uids),
                    PROJECT_WRITE_HANDLER_TITLE_MOVE_BIDS,
                    lambda callback, fp=file_path, values=uids, orig=(orig_project_uid or None): (
                        self._write_service.queue_bids_move(
                            fp,
                            values,
                            _DELETED_BIDS_PROJECT_UID,
                            callback,
                            original_project_uid=orig,
                        )
                    ),
                    lambda _result, fp=file_path, owner=selection_owner, bid_owner=selection_bid_owner: (
                        self._finish_sql_bid_removal(
                            fp,
                            selection_after_delete,
                            owner,
                            bid_owner,
                        )
                    ),
                )
        self._trash_bids_local(groups_by_file, selection_after_delete)

    def _trash_bids_local(
        self,
        groups_by_file: dict[str, list[tuple[list[str], str | None, str | None]]],
        selection_after_delete: dict | None,
    ) -> None:
        moved_count = 0
        refresh_failed = False
        for file_path, groups in groups_by_file.items():
            uids = [uid for uids, _target, _orig in groups for uid in uids]
            self._discard_deleting_bid_selected_page_writes(file_path, uids)
            flushed = self._flush_deferred_for_file(file_path)
            if not flushed and not moved_count:
                return
            clears_active_bid = self._holds_selected_bid(file_path, uids)
            moved = (
                self._save_or_reload(
                    file_path,
                    lambda fp=file_path, moving=groups: (
                        self._write_service.move_bid_groups(
                            fp, moving, publish_database_refreshed_after_write=False
                        )
                    ),
                    self._tell_the_rest_was_not_moved(
                        PROJECT_WRITE_HANDLER_TITLE_MOVE_ERROR,
                        moved_count,
                        groups_by_file,
                        refresh_failed,
                    ),
                )
                if flushed
                else WriteReloadResult()
            )
            if moved is None:
                return
            if not moved:
                self._show_move_failure(
                    PROJECT_WRITE_HANDLER_TITLE_MOVE_ERROR,
                    PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_MOVE_BIDS_TO_DELETED,
                    moved_count,
                    groups_by_file,
                    refresh_failed,
                    moved.failure_reason,
                )
                return
            moved_count += len(uids)
            if not self._refresh_after_bid_removal(
                file_path, clears_active_bid, selection_after_delete
            ):
                refresh_failed = True
        if refresh_failed:
            self._warn_bids_removed_without_refresh(
                moved_count, PROJECT_WRITE_HANDLER_MESSAGE_THE_BID_WAS_MOVED_TO_DELETED
            )

    def _finish_sql_bid_removal(
        self,
        file_path: str,
        selection_after_delete: dict | None,
        selection_owner: BidRef | None,
        selection_bid_owner,
    ) -> None:
        if (
            selection_owner is None
            or self.ui_state_manager.get_selected_bid_ref() != selection_owner
        ):
            return
        current_bid_owner = self.project_data.get_bid(selection_owner)
        if (
            current_bid_owner is not None
            and current_bid_owner is not selection_bid_owner
        ):
            return
        self.ui_state_manager.set_bid_selection(None)
        if self.project_data.get_current_file_path() == file_path:
            self.project_data.clear_bid()
        self._apply_delete_selection_state(file_path, selection_after_delete)

    def _finish_sql_project_removal(
        self,
        file_path: str,
        project_uids: tuple[str, ...],
        project_owners: tuple[tuple[str, object], ...],
    ) -> None:
        if (
            self.ui_state_manager.get_selected_bid_ref() is not None
            or not self._same_file(
                file_path, self.ui_state_manager.selected_project_file_path
            )
            or set(self.ui_state_manager.selected_project_uids) != set(project_uids)
        ):
            return
        for project_uid, project_owner in project_owners:
            current_owner = self._hierarchy_project(file_path, project_uid)
            if current_owner is not None and current_owner is not project_owner:
                return
        self._apply_delete_selection_state(file_path, None)

    def _hierarchy_project(self, file_path: str, project_uid: str):
        target = normalize_path(file_path)
        for entry in self.project_data.get_hierarchy().loaded_files:
            if normalize_path(entry.file_path) == target:
                return entry.bid_projects.get(project_uid)
        return None

    def _apply_delete_selection_state(
        self, file_path: str, selection_state: dict | None
    ) -> None:
        state = self._valid_delete_selection_state(file_path, selection_state)
        if state and state["kind"] == "bid":
            self.ui_state_manager.set_bid_selection(
                BidRef(file_path=state["file_path"], bid_uid=state["bid_uid"])
            )
            return
        self.ui_state_manager.set_bid_selection(None)
        if state and state["kind"] == "project":
            self.ui_state_manager.set_file_path(state["file_path"])
            self.ui_state_manager.set_project_uid(state["project_uid"])
            return
        selected_file_path = state["file_path"] if state else file_path
        self.ui_state_manager.set_project_uid(None)
        self.ui_state_manager.set_database_selected(True, selected_file_path)

    def _valid_delete_selection_state(
        self, file_path: str, selection_state: dict | None
    ) -> dict | None:
        if not isinstance(selection_state, dict):
            return self._database_selection_state(file_path)
        kind = str(selection_state.get("kind") or "")
        state_file_path = str(selection_state.get("file_path") or "")
        if not self._same_file(file_path, state_file_path):
            return self._database_selection_state(file_path)
        if kind == "bid":
            bid_uid = str(selection_state.get("bid_uid") or "")
            ref = BidRef(file_path=state_file_path, bid_uid=bid_uid)
            if bid_uid and self.project_data.get_hierarchy().find_bid_info(ref):
                return {
                    "kind": "bid",
                    "file_path": state_file_path,
                    "bid_uid": bid_uid,
                    "project_uid": None,
                }
        if kind == "project":
            project_uid = str(selection_state.get("project_uid") or "")
            if project_uid and self.project_data.project_exists(
                project_uid, state_file_path
            ):
                return {
                    "kind": "project",
                    "file_path": state_file_path,
                    "bid_uid": None,
                    "project_uid": project_uid,
                }
        if kind == "database" and self._database_file_exists(state_file_path):
            return {
                "kind": "database",
                "file_path": state_file_path,
                "bid_uid": None,
                "project_uid": None,
            }
        return self._database_selection_state(file_path)

    def _database_selection_state(self, file_path: str) -> dict | None:
        if not self._database_file_exists(file_path):
            return None
        return {
            "kind": "database",
            "file_path": file_path,
            "bid_uid": None,
            "project_uid": None,
        }

    def _database_file_exists(self, file_path: str) -> bool:
        target = normalize_path(file_path)
        return any(
            normalize_path(entry.file_path) == target
            for entry in self.project_data.get_hierarchy().loaded_files
        )

    @staticmethod
    def _same_file(left: str, right: str) -> bool:
        return bool(left and right and normalize_path(left) == normalize_path(right))

    @_for_the_names_of_the_click
    def _delete_projects(self, project_uids: list[str], file_path: str | None) -> None:
        if not file_path:
            return
        deletable: list[str] = []
        for uid in project_uids:
            if uid == _DELETED_BIDS_PROJECT_UID:
                continue
            if self.project_data.project_has_bids(uid, file_path):
                continue
            deletable.append(uid)
        if len(deletable) != len(
            [u for u in project_uids if u != _DELETED_BIDS_PROJECT_UID]
        ):
            show_warning(
                self.window,
                PROJECT_WRITE_HANDLER_TITLE_CANNOT_DELETE_PROJECT,
                PROJECT_WRITE_HANDLER_MESSAGE_SOME_SELECTED_PROJECTS_STILL_HAVE_BIDS,
            )
        if not deletable:
            return
        n = len(deletable)
        msg = (
            PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_THIS_EMPTY_PROJECT_THIS
            if n == 1
            else PROJECT_WRITE_HANDLER_MESSAGE_PERMANENTLY_DELETE_EMPTY_PROJECTS_THIS_CANNOT.format(
                project_count=n
            )
        )
        if not confirm(self.window, PROJECT_WRITE_HANDLER_TITLE_DELETE_PROJECTS, msg):
            return
        self._discard_project_delete_selected_page_writes(file_path)
        if not self._flush_deferred_for_file(file_path):
            return
        if self._uses_sql_queue(file_path):
            selected_project_uids = tuple(deletable)
            project_owners = tuple(
                (uid, self._hierarchy_project(file_path, uid)) for uid in deletable
            )
            self._submit_sql_hierarchy_operation(
                file_path,
                ("delete_projects", *deletable),
                PROJECT_WRITE_HANDLER_TITLE_DELETE_PROJECTS,
                lambda callback: self._write_service.queue_projects_delete(
                    file_path,
                    deletable,
                    callback,
                ),
                lambda _result: self._finish_sql_project_removal(
                    file_path,
                    selected_project_uids,
                    project_owners,
                ),
            )
            return
        result = self._save_or_reload(
            file_path,
            lambda: self._write_service.delete_projects(file_path, deletable),
        )
        if result is None:
            return
        if result.refresh_failed:
            self._warn_saved_without_refresh()
        elif not result:
            show_error(
                self.window,
                PROJECT_WRITE_HANDLER_TITLE_DELETE_ERROR,
                PROJECT_WRITE_HANDLER_MESSAGE_FAILED_TO_DELETE_PROJECTS.format(
                    db_locked_hint=_reason_or_lock_hint(result.failure_reason)
                ),
            )
