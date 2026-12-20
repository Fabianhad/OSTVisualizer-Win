import logging
from dataclasses import dataclass

from PySide6 import QtWidgets

from ...application.dtos.active_bid_locked_error import ActiveBidLockedError
from ...application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    MutationOutcomeStatus,
    MutationRejectionReason,
    QueuedMutationResult,
    ResourceRef,
)
from ...application.dtos.collaboration_resource_catalog import CollaborationResourceType
from ...domain.entities.config import Config
from ..dialogs.cover_sheet.context import CoverSheetContext
from ..dialogs.cover_sheet.dialog import CoverSheetDialog, CoverSheetDialogSources
from ..errors import (
    sql_cover_sheet_requires_the_collaboration,
    sql_new_project_requires_the_collaboration,
)
from ..managers.ui_access_manager import Feature
from ..services.modal_edit_lease_session import ModalEditLeaseSession
from ..texts import (
    COVER_SHEET_HANDLER_MESSAGE_DO_YOU_WANT_TO_ADD_A,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_ADD_PAGE,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_LOAD_COVER_SHEET_DATA,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_COVER_SHEET_DATA,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_JOB_STATUS,
    COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_VERIFY_PAGE_CONTENTS,
    COVER_SHEET_HANDLER_MESSAGE_THE_UPDATE_FAILED,
    COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
    COVER_SHEET_HANDLER_TITLE_BID_AREAS,
    COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
    COVER_SHEET_HANDLER_TITLE_EMPLOYEES,
    COVER_SHEET_HANDLER_TITLE_JOB_STATUSES,
    COVER_SHEET_HANDLER_TITLE_NEW_PROJECT,
    COVER_SHEET_HANDLER_TITLE_PAYROLL_CLASSES,
)
from ..utils.lock_refusal import notify_values_may_be_stale
from ..utils.messagebox import (
    DB_LOCKED_HINT,
    confirm,
    queued_change_failure_message,
    show_error,
)
from ..utils.ost_blocking import exec_with_ost_blocking

logger = logging.getLogger(__name__)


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


class CoverSheetHandler:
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
        resources = (
            ResourceRef("project_bids", project_uid or "orphan"),
            *self._master_data_edit_resources(data),
        )
        dependencies = (
            ResourceRef("default_layers_collection", "database"),
            *((ResourceRef("project", str(project_uid)),) if project_uid else ()),
        )
        return ModalEditLeaseSession(
            self._ui_event_coordinator,
            file_path,
            resources,
            "NewProjectCoverSheetDialog",
            event_bus=self._event_bus,
            dependency_resources=dependencies,
        )

    @staticmethod
    def _mutation_result_remains_pending(result: QueuedMutationResult) -> bool:
        return result.outcome_status in {
            MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
        }

    def open_cover_sheet(self) -> None:
        if not self._ui_access_manager.is_allowed(Feature.COVER_SHEET):
            return
        bid_ref = self.ui_state_manager.get_selected_bid_ref()
        if not bid_ref:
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
        context = CoverSheetContext(
            project_read_service=self._read_service,
            project_write_service=self._write_service,
            bid_ref=bid_ref,
            deferred_persistence_manager=self._deferred_persistence,
        )
        locked_at_open = self._project_data.is_current_bid_locked()
        lease_session = None
        if uses_sql_queue:
            if self._ui_event_coordinator is None:
                raise sql_cover_sheet_requires_the_collaboration()
            bid_value = int(bid_uid)
            resources = (
                ResourceRef("cover_sheet", bid_uid, bid_value),
                ResourceRef("bid", bid_uid, bid_value),
                *self._master_data_edit_resources(data),
                ResourceRef(
                    CollaborationResourceType.AREAS_COLLECTION.value,
                    bid_uid,
                    bid_value,
                ),
                *(ResourceRef("area", str(item.uid), bid_value) for item in bid_areas),
            )
            dependencies = tuple(
                ResourceRef(resource_type, bid_uid, bid_value)
                for resource_type in (
                    "pages_collection",
                    "conditions_collection",
                    "takeoffs_collection",
                    "annotations_collection",
                )
            )
            lease_session = ModalEditLeaseSession(
                self._ui_event_coordinator,
                file_path,
                resources,
                "CoverSheetDialog",
                event_bus=self._event_bus,
                dependency_resources=dependencies,
            )
        dialog = None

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
                    save_cover_sheet_async_fn=(
                        lambda updates, completed: lease_session.submit_mutation(
                            lambda handle, lease_completed: (
                                self._save_locked_bid_status_async(
                                    bid_ref,
                                    data.job_status_uid,
                                    updates,
                                    lambda success: lease_completed(success, None),
                                    edit_lease_handle=handle,
                                )
                                if locked_at_open
                                else self._save_cover_sheet_async(
                                    bid_ref,
                                    updates,
                                    lambda success: lease_completed(success, None),
                                    edit_lease_handle=handle,
                                )
                            ),
                            lambda success, _value: completed(success),
                        )
                    )
                    if uses_sql_queue
                    else None,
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
                result = exec_with_ost_blocking(dialog, self._event_bus)
                if result == QtWidgets.QDialog.DialogCode.Accepted:
                    if uses_sql_queue:
                        return
                    updates = dialog.get_updates()
                    if locked_at_open:
                        self._save_locked_bid_status_change(
                            context, data.job_status_uid, updates
                        )
                        return
                    if not context.save_cover_sheet(updates):
                        show_error(
                            self.window,
                            COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
                            COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_COVER_SHEET_DATA.format(
                                db_locked_hint=DB_LOCKED_HINT
                            ),
                        )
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

    def _save_cover_sheet_async(
        self,
        bid_ref,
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
                bid_ref.file_path, COVER_SHEET_HANDLER_TITLE_COVER_SHEET, result
            )
            completed(False)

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
                )
        except ActiveBidLockedError:
            logger.warning("Cover Sheet blocked: the active bid is locked")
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
    ) -> bool:
        new_status_uid = str(updates.get("job_status_uid") or "")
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

    def _present_mutation_error(self, file_path, title, result) -> None:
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
        pages = list(self._iter_cover_sheet_pages(data))
        updates = {
            "job_status_uid": data.job_status_uid,
            "job_name": data.job_name,
            "estimator_uid": data.estimator_uid,
            "notes": data.notes,
            "bid_date": data.bid_date,
            "bid_no": data.bid_no,
            "job_id": data.job_id,
            "measure_base": data.measure_base,
            "takeoff_increments": data.takeoff_increments,
            "scale_style": data.scale_style,
            "scale_factor1": data.scale_factor1,
            "scale_factor2": data.scale_factor2,
            "page_width": data.page_width,
            "page_height": data.page_height,
            "pages": [
                {
                    "uid": None,
                    "folder_uid": None,
                    "sequence": len(pages) + 1,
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
        if context.save_cover_sheet(updates):
            return True
        show_error(
            self.window,
            COVER_SHEET_HANDLER_TITLE_ADD_PAGE,
            COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_ADD_PAGE.format(
                db_locked_hint=DB_LOCKED_HINT
            ),
        )
        return False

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
        self, context: CoverSheetContext, current_status_uid, updates: dict
    ) -> bool:
        new_status_uid = updates.get("job_status_uid")
        current = str(current_status_uid or "")
        new = str(new_status_uid or "")
        if current == new:
            return False
        if context.update_bid_job_status(new_status_uid):
            return True
        show_error(
            self.window,
            COVER_SHEET_HANDLER_TITLE_COVER_SHEET,
            COVER_SHEET_HANDLER_MESSAGE_FAILED_TO_SAVE_JOB_STATUS.format(
                db_locked_hint=DB_LOCKED_HINT
            ),
        )
        return False
