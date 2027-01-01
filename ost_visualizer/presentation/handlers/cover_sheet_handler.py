import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from types import SimpleNamespace

from ...application.dtos.active_bid_locked_error import ActiveBidLockedError
from ...application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    ExpectedResourceVersion,
    MutationOutcomeStatus,
    MutationRejectionReason,
    QueuedMutationResult,
    ResourceRef,
)
from ...application.dtos.collaboration_resource_catalog import CollaborationResourceType
from ...application.utils.user_text import shared_user_sentence, user_error_message
from ...domain.entities.config import Config
from ...domain.entities.cover_sheet import resolve_bid_status_lock
from ...domain.entities.file_state import normalize_path
from ...shared.texts import (
    PROJECT_READ_SERVICE_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE_READ,
    PROJECT_READ_SERVICE_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE_READ,
    PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED,
)
from ..dialogs.cover_sheet.context import CoverSheetContext
from ..dialogs.cover_sheet.dialog import CoverSheetDialog, CoverSheetDialogSources
from ..errors import (
    sql_cover_sheet_requires_the_collaboration,
    sql_new_project_requires_the_collaboration,
)
from ..managers.ui_access_manager import Feature
from ..services.modal_edit_lease_session import (
    LeaseLossRecovery,
    ModalEditLeaseSession,
)
from ..texts import (
    COVER_SHEET_DIALOG_LABEL_BASE_MEASUREMENT,
    COVER_SHEET_DIALOG_LABEL_BID_DATE,
    COVER_SHEET_DIALOG_LABEL_ESTIMATOR,
    COVER_SHEET_DIALOG_LABEL_JOB_NO,
    COVER_SHEET_DIALOG_LABEL_JOB_STATUS,
    COVER_SHEET_DIALOG_LABEL_NO,
    COVER_SHEET_DIALOG_LABEL_NOTES,
    COVER_SHEET_DIALOG_LABEL_PAGE_SIZE,
    COVER_SHEET_DIALOG_LABEL_PROJECT_NAME,
    COVER_SHEET_DIALOG_LABEL_SCALE,
    COVER_SHEET_DIALOG_LABEL_SCALE_STYLE,
    COVER_SHEET_DIALOG_LABEL_TAKEOFF_IN_INCREMENTS_OF,
    COVER_SHEET_DIALOG_TAB_PLAN_ORGANIZER,
    COVER_SHEET_HANDLER_MESSAGE_DO_YOU_WANT_TO_ADD_A,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_ADD_PAGE,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_LOAD_COVER_SHEET_DATA,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_COVER_SHEET_DATA,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_JOB_STATUS,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_VERIFY_PAGE_CONTENTS,
    COVER_SHEET_HANDLER_MESSAGE_THE_BID_IS_LOCKED_BY_ITS_JOB_STATUS,
    COVER_SHEET_HANDLER_MESSAGE_THE_PAGES_COULD_NOT_BE_READ,
    COVER_SHEET_HANDLER_MESSAGE_THE_UPDATE_FAILED,
    COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
    COVER_SHEET_HANDLER_TITLE_BID_AREAS,
    COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
    COVER_SHEET_HANDLER_TITLE_EMPLOYEES,
    COVER_SHEET_HANDLER_TITLE_JOB_STATUSES,
    COVER_SHEET_HANDLER_TITLE_NEW_PROJECT,
    COVER_SHEET_HANDLER_TITLE_PAYROLL_CLASSES,
    LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED,
    PROJECT_WRITE_HANDLER_MESSAGE_THE_CHANGE_WAS_SAVED_BUT_THE,
    PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR,
)
from ..utils.lock_refusal import notify_values_may_be_stale
from ..utils.messagebox import (
    DB_LOCKED_HINT,
    confirm,
    queued_change_failure_message,
    show_error,
    show_warning,
)
from ..utils.ost_blocking import exec_with_ost_blocking

logger = logging.getLogger(__name__)

_PAGE_CONTENT_COLLECTIONS = (
    "conditions_collection",
    "takeoffs_collection",
    "annotations_collection",
)
_UNREAD_FAMILY_MESSAGES = {
    "pages": COVER_SHEET_HANDLER_MESSAGE_THE_PAGES_COULD_NOT_BE_READ,
    "job_statuses": PROJECT_READ_SERVICE_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE_READ,
    "employees": PROJECT_READ_SERVICE_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE_READ,
}
_FIELD_LABELS = {
    "job_status_uid": COVER_SHEET_DIALOG_LABEL_JOB_STATUS,
    "job_name": COVER_SHEET_DIALOG_LABEL_PROJECT_NAME,
    "estimator_uid": COVER_SHEET_DIALOG_LABEL_ESTIMATOR,
    "bid_date": COVER_SHEET_DIALOG_LABEL_BID_DATE,
    "bid_no": COVER_SHEET_DIALOG_LABEL_NO,
    "job_id": COVER_SHEET_DIALOG_LABEL_JOB_NO,
    "notes": COVER_SHEET_DIALOG_LABEL_NOTES,
    "measure_base": COVER_SHEET_DIALOG_LABEL_BASE_MEASUREMENT,
    "takeoff_increments": COVER_SHEET_DIALOG_LABEL_TAKEOFF_IN_INCREMENTS_OF,
    "page_width": COVER_SHEET_DIALOG_LABEL_PAGE_SIZE,
    "page_height": COVER_SHEET_DIALOG_LABEL_PAGE_SIZE,
    "scale_style": COVER_SHEET_DIALOG_LABEL_SCALE_STYLE,
    "scale_factor1": COVER_SHEET_DIALOG_LABEL_SCALE,
    "scale_factor2": COVER_SHEET_DIALOG_LABEL_SCALE,
}


def _changes_only_the_job_status(updates: dict) -> bool:
    return set(updates) == {"job_status_uid"}


def _changed_field_names(updates: dict) -> str:
    labels = [label for key, label in _FIELD_LABELS.items() if key in updates]
    if not updates.keys() <= _FIELD_LABELS.keys():
        labels.append(COVER_SHEET_DIALOG_TAB_PLAN_ORGANIZER)
    return ", ".join(dict.fromkeys(label.removesuffix(":") for label in labels))


@dataclass(frozen=True)
class CoverSheetHandlerServices:
    project_data_service: object
    project_read_service: object
    project_write_service: object
    infrastructure_provider: object
    event_bus: object
    ui_state_manager: object
    ui_access_manager: object
    deferred_persistence_manager: object
    workspace_state_model: object
    config_service: object = None


class _RecoveringCoverSheetContext(CoverSheetContext):
    def __init__(
        self, save_for_dialog: Callable[[str, Callable[[], object]], object], **services
    ) -> None:
        super().__init__(**services)
        self._save_for_dialog = save_for_dialog

    def save_job_statuses(self, changes):
        save = partial(super().save_job_statuses, changes)
        return self._save_for_dialog(self.file_path, save)

    def save_employees(self, changes):
        save = partial(super().save_employees, changes)
        return self._save_for_dialog(self.file_path, save)

    def save_pay_classes(self, changes):
        save = partial(super().save_pay_classes, changes)
        return self._save_for_dialog(self.file_path, save)

    def save_bid_areas(self, changes):
        save = partial(super().save_bid_areas, changes)
        return self._save_for_dialog(self.file_path, save)


class CoverSheetHandler:
    _sheet_lease_session: ModalEditLeaseSession | None = None

    def __init__(
        self,
        window,
        icon_provider,
        services: CoverSheetHandlerServices,
    ) -> None:
        self.window = window
        self.icon_provider = icon_provider
        self.ui_state_manager = services.ui_state_manager
        self._ui_access_manager = services.ui_access_manager
        self._project_data = services.project_data_service
        self._read_service = services.project_read_service
        self._write_service = services.project_write_service
        self._infrastructure_provider = services.infrastructure_provider
        self._event_bus = services.event_bus
        self._deferred_persistence = services.deferred_persistence_manager
        self._workspace_state_model = services.workspace_state_model
        self._config_service = services.config_service
        self._ui_event_coordinator = None

    def set_ui_event_coordinator(self, coordinator) -> None:
        self._ui_event_coordinator = coordinator

    def _pdf_page_naming(self) -> str:
        if self._config_service is None:
            return Config.DEFAULT_PDF_PAGE_NAMING
        return self._config_service.get_config_snapshot().pdf_page_naming

    @staticmethod
    def _master_data_edit_resources(data) -> tuple[ResourceRef, ...]:
        return (
            ResourceRef(
                CollaborationResourceType.JOB_STATUSES_COLLECTION.value,
                "database",
            ),
            ResourceRef(
                CollaborationResourceType.EMPLOYEES_COLLECTION.value,
                "database",
            ),
            ResourceRef(
                CollaborationResourceType.PAY_CLASSES_COLLECTION.value,
                "database",
            ),
            *(ResourceRef("job_status", str(item.uid)) for item in data.job_statuses),
            *(ResourceRef("employee", str(item.uid)) for item in data.employees),
            *(ResourceRef("pay_class", str(item.uid)) for item in data.pay_classes),
        )

    def create_new_bid_lease_session(
        self, file_path: str, project_uid: str | None, data
    ) -> ModalEditLeaseSession:
        if self._ui_event_coordinator is None:
            raise sql_new_project_requires_the_collaboration()
        target = ResourceRef("project_bids", project_uid or "orphan")
        dependencies = (
            ResourceRef("default_layers_collection", "database"),
            *((ResourceRef("project", str(project_uid)),) if project_uid else ()),
        )
        self._sheet_lease_session = ModalEditLeaseSession(
            self._ui_event_coordinator,
            file_path,
            (target, *self._master_data_edit_resources(data)),
            "NewProjectCoverSheetDialog",
            event_bus=self._event_bus,
            dependency_resources=dependencies,
            loss_recovery=LeaseLossRecovery(
                notify_lost_fn=lambda dialog: dialog.report_edit_lock_lost(),
                resources_fn=lambda: (
                    target,
                    *self._current_master_data_edit_resources(file_path),
                ),
                target_is_current_fn=lambda: self._new_bid_target_is_loaded(
                    file_path, project_uid
                ),
            ),
        )
        return self._sheet_lease_session

    def _current_master_data_edit_resources(
        self, file_path: str
    ) -> tuple[ResourceRef, ...]:
        return self._master_data_edit_resources(
            SimpleNamespace(
                job_statuses=self._project_data.get_job_status_snapshot(file_path),
                employees=self._project_data.get_employee_snapshot(file_path),
                pay_classes=self._project_data.get_pay_class_snapshot(file_path),
            )
        )

    def _new_bid_target_is_loaded(
        self, file_path: str, project_uid: str | None
    ) -> bool:
        return any(
            normalize_path(entry.file_path) == normalize_path(file_path)
            and (project_uid is None or project_uid in entry.bid_projects)
            for entry in self._project_data.get_hierarchy().loaded_files
        )

    @staticmethod
    def _mutation_result_remains_pending(result: QueuedMutationResult) -> bool:
        return result.outcome_status in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }

    def open_cover_sheet(self) -> None:
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref or not self._ui_access_manager.is_allowed(Feature.COVER_SHEET):
            return
        bid_uid = bid_ref.bid_uid
        file_path = bid_ref.file_path
        uses_sql_queue = self._write_service.uses_sql_collaboration_mutations(file_path)
        values = self._read_cover_sheet_values(file_path, bid_uid, uses_sql_queue)
        if values is None:
            return
        data, bid_areas, pages_with_takeoffs, pages_requiring_delete_confirmation = (
            values
        )
        context = _RecoveringCoverSheetContext(
            self._save_for_dialog,
            project_read_service=self._read_service,
            project_write_service=self._write_service,
            bid_ref=bid_ref,
            deferred_persistence_manager=self._deferred_persistence,
        )
        locked_at_open = self._project_data.is_current_bid_locked()
        lease_session = None
        opened_versions = ()
        if uses_sql_queue:
            if self._ui_event_coordinator is None:
                raise sql_cover_sheet_requires_the_collaboration()
            bid_value = int(bid_uid)
            sheet_resources = (
                ResourceRef("cover_sheet", bid_uid, bid_value),
                ResourceRef("bid", bid_uid, bid_value),
            )

            def edit_resources(master_data, areas) -> tuple[ResourceRef, ...]:
                return (
                    *sheet_resources,
                    *master_data,
                    ResourceRef(
                        CollaborationResourceType.AREAS_COLLECTION.value,
                        bid_uid,
                        bid_value,
                    ),
                    *(ResourceRef("area", str(item.uid), bid_value) for item in areas),
                )

            dependencies = tuple(
                ResourceRef(resource_type, bid_uid, bid_value)
                for resource_type in ("pages_collection", *_PAGE_CONTENT_COLLECTIONS)
            )
            lease_session = ModalEditLeaseSession(
                self._ui_event_coordinator,
                file_path,
                edit_resources(self._master_data_edit_resources(data), bid_areas),
                "CoverSheetDialog",
                event_bus=self._event_bus,
                dependency_resources=dependencies,
                loss_recovery=LeaseLossRecovery(
                    notify_lost_fn=lambda dialog: dialog.report_edit_lock_lost(),
                    resources_fn=lambda: edit_resources(
                        self._current_master_data_edit_resources(file_path),
                        self._reload_bid_area_snapshot(),
                    ),
                    target_is_current_fn=lambda: (
                        self.ui_state_manager.get_selected_bid_ref() == bid_ref
                    ),
                ),
            )
            self._sheet_lease_session = lease_session
        dialog = None

        def versions_to_compare(updates: dict) -> tuple[ExpectedResourceVersion, ...]:
            return tuple(
                version
                for version in opened_versions
                if lease_session.was_lost
                and (
                    updates.get("deleted_page_uids")
                    or version.resource.resource_type not in _PAGE_CONTENT_COLLECTIONS
                )
            )

        def save_async(updates: dict, completed) -> bool:
            if locked_at_open and self._refuses_locked_bid_changes(
                data, updates, dialog
            ):
                return False
            return lease_session.submit_closing_mutation(
                lambda handle, lease_completed: (
                    self._save_locked_bid_status_async(
                        bid_ref,
                        data.job_status_uid,
                        updates,
                        lambda success: lease_completed(success, None),
                        edit_lease_handle=handle,
                        opened_versions=versions_to_compare(updates),
                    )
                    if locked_at_open and _changes_only_the_job_status(updates)
                    else self._save_cover_sheet_async(
                        bid_ref,
                        updates,
                        lambda success: lease_completed(success, None),
                        edit_lease_handle=handle,
                        opened_versions=versions_to_compare(updates),
                        opens_locked_bid=locked_at_open
                        and self._opens_locked_bid(data, updates),
                    )
                ),
                lambda success, _value: completed(success),
            )

        def save_before_close(updates: dict) -> bool:
            if locked_at_open and self._refuses_locked_bid_changes(
                data, updates, dialog
            ):
                return False
            if locked_at_open and _changes_only_the_job_status(updates):
                return self._save_locked_bid_status_change(
                    context, data.job_status_uid, updates, dialog
                )
            opening = locked_at_open and self._opens_locked_bid(data, updates)
            if self._project_data.is_current_bid_locked() and not opening:
                self._show_bid_locked(dialog)
                return False
            return self._save_or_report(
                file_path,
                lambda: context.save_cover_sheet(updates, opens_locked_bid=opening),
                COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
                COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_COVER_SHEET_DATA,
                dialog,
            )

        def build_dialog():
            nonlocal dialog
            dialog = CoverSheetDialog(
                self.icon_provider,
                self.window,
                data,
                sources=CoverSheetDialogSources(
                    event_bus=self._event_bus,
                    database_id=file_path,
                    employee_usage_fn=lambda: (
                        self._project_data if uses_sql_queue else self._read_service
                    ).get_master_data_uids_in_use(file_path, "employees"),
                    pay_class_usage_fn=lambda: (
                        self._project_data if uses_sql_queue else self._read_service
                    ).get_master_data_uids_in_use(file_path, "pay_classes"),
                    job_status_usage_fn=lambda: (
                        self._project_data if uses_sql_queue else self._read_service
                    ).get_master_data_uids_in_use(file_path, "job_statuses"),
                    save_job_statuses_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_data_async(
                                    file_path,
                                    COVER_SHEET_HANDLER_TITLE_JOB_STATUSES,
                                    self._write_service.queue_job_statuses_save,
                                    changes,
                                    lease_completed,
                                    "job_statuses",
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    reload_job_statuses_fn=(
                        lambda: self._project_data.get_job_status_snapshot(file_path)
                    )
                    if uses_sql_queue
                    else None,
                    save_employees_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_data_async(
                                    file_path,
                                    COVER_SHEET_HANDLER_TITLE_EMPLOYEES,
                                    self._write_service.queue_employees_save,
                                    changes,
                                    lease_completed,
                                    "employees",
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    save_pay_classes_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_master_data_async(
                                    file_path,
                                    COVER_SHEET_HANDLER_TITLE_PAYROLL_CLASSES,
                                    self._write_service.queue_pay_classes_save,
                                    changes,
                                    lease_completed,
                                    "pay_classes",
                                    edit_lease_handle=handle,
                                )
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    reload_employees_fn=(
                        lambda: (
                            self._project_data.get_employee_snapshot(file_path),
                            self._project_data.get_pay_class_snapshot(file_path),
                        )
                    )
                    if uses_sql_queue
                    else None,
                    save_bid_areas_async_fn=(
                        lambda changes, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: self._save_bid_areas_async(
                                bid_ref,
                                changes,
                                lease_completed,
                                edit_lease_handle=handle,
                            ),
                            completed,
                        )
                    )
                    if uses_sql_queue
                    else None,
                    reload_bid_areas_fn=self._reload_bid_area_snapshot
                    if uses_sql_queue
                    else None,
                    save_cover_sheet_fn=None if uses_sql_queue else save_before_close,
                    save_cover_sheet_async_fn=save_async if uses_sql_queue else None,
                    get_used_area_uids_fn=self._project_data.get_assigned_area_uids_with_stored_takeoff,
                    pdf_page_sizes_fn=self._infrastructure_provider.get_pdf_page_sizes,
                    pdf_page_naming_fn=self._pdf_page_naming,
                    pages_with_takeoffs=pages_with_takeoffs,
                    pages_requiring_delete_confirmation=pages_requiring_delete_confirmation,
                ),
                has_license=self._ui_access_manager.has_license(),
                context=context,
                workspace_state_model=self._workspace_state_model,
            )
            return dialog

        def execute_dialog() -> None:
            try:
                exec_with_ost_blocking(dialog, self._event_bus)
            finally:
                if lease_session is not None:
                    lease_session.close()
                dialog.deleteLater()

        if lease_session is None:
            build_dialog()
            execute_dialog()
            return

        def granted(result) -> None:
            nonlocal data, bid_areas, pages_with_takeoffs
            nonlocal pages_requiring_delete_confirmation, locked_at_open
            nonlocal opened_versions
            if not result.granted:
                lease_session.close()
                return
            fresh = self._read_cover_sheet_values(file_path, bid_uid, uses_sql_queue)
            if fresh is None:
                lease_session.close()
                return
            (
                data,
                bid_areas,
                pages_with_takeoffs,
                pages_requiring_delete_confirmation,
            ) = fresh
            locked_at_open = self._project_data.is_current_bid_locked()
            opened_versions = self._write_service.edit_versions(
                file_path, (*sheet_resources, *dependencies)
            )
            notify_values_may_be_stale(self._event_bus, result)
            lease_session.bind_dialog(build_dialog())
            execute_dialog()

        lease_session.request_initial(granted)

    def _read_cover_sheet_values(self, file_path, bid_uid, uses_sql_queue):
        data = (
            self._project_data.get_cover_sheet_snapshot(file_path, bid_uid)
            if uses_sql_queue
            else self._read_service.get_cover_sheet_data(file_path, bid_uid)
        )
        if data is None:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
                COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_LOAD_COVER_SHEET_DATA.format(
                    db_locked_hint=DB_LOCKED_HINT
                ),
            )
            return None
        if uses_sql_queue:
            data.job_statuses = self._project_data.get_job_status_snapshot(file_path)
            data.employees = self._project_data.get_employee_snapshot(file_path)
            data.pay_classes = self._project_data.get_pay_class_snapshot(file_path)
            data.used_job_status_uids = self._project_data.get_used_job_status_uids(
                file_path
            )
            bid_areas = self._project_data.get_bid_area_snapshot()
        else:
            unread = [
                message
                for family, message in _UNREAD_FAMILY_MESSAGES.items()
                if family in data.unread_families
            ]
            if unread:
                show_error(
                    self.window,
                    COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
                    "\n".join(unread),
                )
                return None
            bid_areas = []
        pages_with_takeoffs = (
            {
                page.uid
                for page in self._project_data.get_all_pages()
                if self._project_data.get_page_takeoffs(page.uid)
            }
            if uses_sql_queue
            else self._read_service.get_pages_with_takeoffs(file_path, bid_uid)
        )
        pages_requiring_delete_confirmation = (
            self._project_data.get_page_delete_content_snapshot(file_path, bid_uid)
            if uses_sql_queue
            else self._read_service.get_pages_with_delete_content(file_path, bid_uid)
        )
        if uses_sql_queue:
            pages_requiring_delete_confirmation.update(pages_with_takeoffs)
            pages_requiring_delete_confirmation.update(
                page.uid
                for page in self._project_data.get_all_pages()
                if self._project_data.get_page_annotations(page.uid)
            )
        if pages_requiring_delete_confirmation is None:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
                COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_VERIFY_PAGE_CONTENTS.format(
                    db_locked_hint=DB_LOCKED_HINT
                ),
            )
            return None
        return (
            data,
            bid_areas,
            pages_with_takeoffs,
            pages_requiring_delete_confirmation,
        )

    def _save_master_data_async(
        self,
        file_path,
        title,
        queue_fn,
        changes,
        completed,
        result_family,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        def finish(result: QueuedMutationResult) -> None:
            if self._mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                authoritative = result.authoritative_result
                maps = dict(authoritative.created_uid_maps) if authoritative else {}
                completed(True, dict(maps.get(result_family, ())))
                return
            self._present_mutation_error(file_path, title, result)
            completed(False, None)

        try:
            if edit_lease_handle is None:
                queue_fn(file_path, changes, finish)
            else:
                queue_fn(
                    file_path,
                    changes,
                    finish,
                    edit_lease_handle=edit_lease_handle,
                )
        except (RuntimeError, ValueError) as exc:
            show_error(self.window, title, queued_change_failure_message(exc), exc)
            return False
        return True

    def save_master_data_async(
        self,
        file_path,
        title,
        queue_fn,
        changes,
        completed,
        result_family,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        return self._save_master_data_async(
            file_path,
            title,
            queue_fn,
            changes,
            completed,
            result_family,
            edit_lease_handle=edit_lease_handle,
        )

    def create_bid_async(
        self,
        file_path,
        project_uid,
        updates,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        def finish(result: QueuedMutationResult) -> None:
            if self._mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                completed(True)
                return
            self._present_mutation_error(
                file_path, COVER_SHEET_HANDLER_TITLE_NEW_PROJECT, result
            )
            completed(False)

        try:
            self._write_service.queue_bid_create(
                file_path,
                project_uid,
                updates,
                finish,
                edit_lease_handle=edit_lease_handle,
            )
        except (RuntimeError, ValueError) as exc:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_NEW_PROJECT,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        return True

    def _save_bid_areas_async(
        self,
        bid_ref,
        changes,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
    ) -> bool:
        def finish(result: QueuedMutationResult) -> None:
            if self._mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                authoritative = result.authoritative_result
                maps = dict(authoritative.created_uid_maps) if authoritative else {}
                completed(True, dict(maps.get("areas", ())))
                return
            if result.rejection_reason == MutationRejectionReason.BID_LOCKED:
                self._show_bid_locked(self.window, COVER_SHEET_HANDLER_TITLE_BID_AREAS)
            else:
                self._present_mutation_error(
                    bid_ref.file_path, COVER_SHEET_HANDLER_TITLE_BID_AREAS, result
                )
            completed(False, None)

        try:
            if edit_lease_handle is None:
                self._write_service.queue_bid_areas_save(
                    bid_ref.file_path, bid_ref.bid_uid, changes, finish
                )
            else:
                self._write_service.queue_bid_areas_save(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    changes,
                    finish,
                    edit_lease_handle=edit_lease_handle,
                )
        except ActiveBidLockedError:
            logger.warning("Bid Areas blocked: the active bid is locked")
            self._show_bid_locked(self.window, COVER_SHEET_HANDLER_TITLE_BID_AREAS)
            return False
        except (RuntimeError, ValueError) as exc:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_BID_AREAS,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        return True

    def _opens_locked_bid(self, data, updates: dict) -> bool:
        return (
            self._project_data.is_current_bid_locked()
            and "job_status_uid" in updates
            and resolve_bid_status_lock(data.job_statuses, updates["job_status_uid"])
            is False
        )

    def _refuses_locked_bid_changes(self, data, updates: dict, parent) -> bool:
        if (
            _changes_only_the_job_status(updates)
            or not self._project_data.is_current_bid_locked()
            or self._opens_locked_bid(data, updates)
        ):
            return False
        show_warning(
            parent,
            COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
            COVER_SHEET_HANDLER_MESSAGE_THE_BID_IS_LOCKED_BY_ITS_JOB_STATUS.format(
                fields=_changed_field_names(updates)
            ),
        )
        return True

    def _save_cover_sheet_async(
        self,
        bid_ref,
        updates,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
        opened_versions: tuple[ExpectedResourceVersion, ...] = (),
        opens_locked_bid: bool = False,
    ) -> bool:
        def finish(result: QueuedMutationResult) -> None:
            if self._mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                completed(True)
                return
            if (
                edit_lease_handle is not None
                and result.rejection_reason == MutationRejectionReason.BID_LOCKED
            ):
                self._show_bid_locked(self.window)
            else:
                self._present_mutation_error(
                    bid_ref.file_path, COVER_SHEET_HANDLER_TITLE_COVER_SHEET, result
                )
            completed(False)

        captured = {"opened_versions": opened_versions} if opened_versions else {}
        if opens_locked_bid:
            captured["opens_locked_bid"] = True
        try:
            if edit_lease_handle is None:
                self._write_service.queue_cover_sheet_save(
                    bid_ref.file_path, bid_ref.bid_uid, updates, finish
                )
            else:
                self._write_service.queue_cover_sheet_save(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    updates,
                    finish,
                    edit_lease_handle=edit_lease_handle,
                    **captured,
                )
        except ActiveBidLockedError:
            logger.warning("Cover Sheet blocked: the active bid is locked")
            if edit_lease_handle is not None:
                self._show_bid_locked(self.window)
            elif self._ui_event_coordinator is not None:
                self._ui_event_coordinator.tell_bid_locked_before_the_save()
            return False
        except (RuntimeError, ValueError) as exc:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        return True

    def _reload_bid_area_snapshot(self):
        return self._project_data.get_bid_area_snapshot()

    def _save_locked_bid_status_async(
        self,
        bid_ref,
        current_status_uid,
        updates,
        completed,
        *,
        edit_lease_handle: EditLeaseHandle | None = None,
        opened_versions: tuple[ExpectedResourceVersion, ...] = (),
    ) -> bool:
        new_status_uid = str(updates["job_status_uid"] or "")
        if str(current_status_uid or "") == new_status_uid:
            completed(True)
            return True

        def finish(result: QueuedMutationResult) -> None:
            if self._mutation_result_remains_pending(result):
                return
            if result.outcome_status == MutationOutcomeStatus.COMMITTED:
                completed(True)
                return
            self._present_mutation_error(
                bid_ref.file_path, COVER_SHEET_HANDLER_TITLE_COVER_SHEET, result
            )
            completed(False)

        captured = {"opened_versions": opened_versions} if opened_versions else {}
        try:
            if edit_lease_handle is None:
                self._write_service.queue_bid_job_status_update(
                    bid_ref.file_path, bid_ref.bid_uid, new_status_uid, finish
                )
            else:
                self._write_service.queue_bid_job_status_update(
                    bid_ref.file_path,
                    bid_ref.bid_uid,
                    new_status_uid,
                    finish,
                    edit_lease_handle=edit_lease_handle,
                    **captured,
                )
        except (RuntimeError, ValueError) as exc:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
                queued_change_failure_message(exc),
                exc,
            )
            return False
        return True

    def _lock_was_lost_in_flight(self) -> bool:
        return (
            self._sheet_lease_session is not None
            and self._sheet_lease_session.lost_in_flight
        )

    def _show_bid_locked(
        self, parent, title: str = COVER_SHEET_HANDLER_TITLE_COVER_SHEET
    ) -> None:
        if self._lock_was_lost_in_flight():
            return
        show_warning(
            parent,
            title,
            LOCK_REFUSAL_MESSAGE_YOUR_CHANGE_WAS_NOT_SAVED.format(
                reason=PROJECT_WRITE_SERVICE_MESSAGE_THE_BID_IS_LOCKED
            ),
        )

    def _present_mutation_error(self, file_path, title, result) -> None:
        if self._lock_was_lost_in_flight():
            return
        if self._ui_event_coordinator is not None:
            self._ui_event_coordinator.present_queued_mutation_error(
                file_path, title, result
            )
            return
        if result.rejection_reason == MutationRejectionReason.BID_LOCKED:
            return
        show_error(
            self.window,
            title,
            result.message or COVER_SHEET_HANDLER_MESSAGE_THE_UPDATE_FAILED,
        )

    def add_blank_page_from_takeoff_tab(self) -> bool:
        if not self._ui_access_manager.is_allowed(Feature.COVER_SHEET):
            return False
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref or self._project_data.is_current_bid_locked():
            return False
        if not confirm(
            self.window,
            COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
            COVER_SHEET_HANDLER_MESSAGE_DO_YOU_WANT_TO_ADD_A,
        ):
            return False
        uses_sql_queue = self._write_service.uses_sql_collaboration_mutations(
            bid_ref.file_path
        )
        data = (
            self._project_data.get_cover_sheet_snapshot(
                bid_ref.file_path, bid_ref.bid_uid
            )
            if uses_sql_queue
            else self._read_service.get_cover_sheet_data(
                bid_ref.file_path, bid_ref.bid_uid
            )
        )
        if data is None:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
                COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_LOAD_COVER_SHEET_DATA.format(
                    db_locked_hint=DB_LOCKED_HINT
                ),
            )
            return False
        if "pages" in data.unread_families:
            show_error(
                self.window,
                COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
                COVER_SHEET_HANDLER_MESSAGE_THE_PAGES_COULD_NOT_BE_READ,
            )
            return False
        pages = list(self._iter_cover_sheet_pages(data))
        updates = {
            "pages": [
                {
                    "uid": None,
                    "folder_uid": None,
                    "sheet_no": self._next_sheet_no(pages),
                    "name": "",
                    "width": data.page_width,
                    "height": data.page_height,
                    "scale_factor1": data.scale_factor1,
                    "scale_factor2": data.scale_factor2,
                    "show_mode": 0,
                    "index": 1,
                    "multi_page_count": 0,
                    "image_path": "",
                    "overlay_path": "",
                }
            ],
        }
        context = CoverSheetContext(
            project_read_service=self._read_service,
            project_write_service=self._write_service,
            bid_ref=bid_ref,
            deferred_persistence_manager=self._deferred_persistence,
        )
        if uses_sql_queue:
            return self._save_cover_sheet_async(bid_ref, updates, lambda _success: None)
        return self._save_or_report(
            bid_ref.file_path,
            lambda: context.save_cover_sheet(updates),
            COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
            COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_ADD_PAGE,
            self.window,
        )

    def _save_for_dialog(self, file_path: str, save: Callable[[], object]) -> object:
        return self._ui_event_coordinator.save_for_dialog(file_path, save)

    def _save_or_report(
        self, file_path: str, save, title: str, failure_message: str, parent
    ) -> bool:
        message = failure_message.format(db_locked_hint=DB_LOCKED_HINT)
        try:
            result = self._ui_event_coordinator.save_or_reload(
                file_path,
                save,
                show=lambda uncertain: show_warning(parent, title, uncertain),
            )
        except Exception as exc:
            show_error(parent, title, user_error_message(exc, message), exc)
            return False
        if result is None:
            return True
        if result.refresh_failed:
            show_warning(
                parent,
                PROJECT_WRITE_HANDLER_TITLE_REFRESH_ERROR,
                PROJECT_WRITE_HANDLER_MESSAGE_THE_CHANGE_WAS_SAVED_BUT_THE,
            )
        elif not result:
            reason = shared_user_sentence(result.failure_reason or "")
            show_error(
                parent,
                title,
                failure_message.format(db_locked_hint=reason or DB_LOCKED_HINT),
            )
        return result.write_success

    def _iter_cover_sheet_pages(self, data):
        yield from data.pages_without_folder
        for folder in data.folders.values():
            yield from self._iter_folder_pages(folder)

    def _iter_folder_pages(self, folder):
        yield from folder.pages
        for child in folder.subfolders.values():
            yield from self._iter_folder_pages(child)

    def _next_sheet_no(self, pages) -> str:
        numbers = []
        for page in pages:
            text = str(page.sheet_no or "").strip()
            if text.isdigit():
                numbers.append(int(text))
        return f"{max(numbers) + 1:05d}" if numbers else "00001"

    def _save_locked_bid_status_change(
        self, context: CoverSheetContext, current_status_uid, updates: dict, parent
    ) -> bool:
        new_status_uid = updates["job_status_uid"]
        current = str(current_status_uid or "")
        new = str(new_status_uid or "")
        if current == new:
            return True
        return self._save_or_report(
            context.file_path,
            lambda: context.update_bid_job_status(new_status_uid),
            COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
            COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_JOB_STATUS,
            parent,
        )
