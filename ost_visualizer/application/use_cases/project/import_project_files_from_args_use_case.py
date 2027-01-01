from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ....domain.entities.database_descriptor import DatabaseBackend
from ....domain.entities.file_state import normalize_path
from ....domain.entities.project_constants import is_deleted_bids_project_uid
from ....domain.entities.workspace_state import (
    WORKSPACE_NODE_KIND_BID,
    WORKSPACE_NODE_KIND_PROJECT,
)
from ....shared.texts import (
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED,
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_FILE_DOES_NOT_EXIST,
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_IMPORTED_BUT_THE_DATABASE_COULD_NOT,
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_IMPORTED_SUCCESSFULLY,
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_NO_ENABLED_DATABASE_IS_AVAILABLE_ENABLE,
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_PENDING_DATABASE_CHANGES_COULD_NOT_BE,
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_THE_FILE_COULD_NOT_BE_IMPORTED,
    IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_THE_FILE_COULD_NOT_BE_QUEUED,
    UNCERTAIN_SAVE_LOG_THE_COMMIT_OF_A_CHANGE_FAILED,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN,
)
from ...dtos.collaboration_dtos import MutationOutcomeStatus, QueuedMutationResult
from ...dtos.file_import_args import (
    PROJECT_IMPORT_EXTENSION_OST,
    ParsedProjectFileArg,
    ProjectFileArgs,
    RejectedProjectFileArg,
)
from ...interfaces.i_database_mutation_executor import DatabaseCommitError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


@dataclass(frozen=True)
class ProjectImportCurrentTarget:
    file_path: str | None = None
    project_uid: str | None = None


@dataclass(frozen=True)
class ProjectImportTarget:
    file_path: str
    project_uid: str | None = None
    import_as_orphaned_due_to_deleted_target: bool = False


@dataclass(frozen=True)
class ProjectFileImportResult:
    source_path: str
    success: bool
    message: str
    project_name: str | None = None
    outcome_status: MutationOutcomeStatus | None = None


@dataclass(frozen=True)
class ProjectFileImportBatchResult:
    results: list[ProjectFileImportResult] = field(default_factory=list)
    rejected: list[RejectedProjectFileArg] = field(default_factory=list)
    target_db_path: str | None = None
    selected_project_uid: str | None = None
    import_as_orphaned_due_to_deleted_target: bool = False
    refresh_pending: bool = False
    project_uids_before: frozenset[str] = field(default_factory=frozenset)

    @property
    def succeeded(self) -> int:
        return sum(1 for result in self.results if result.success)

    @property
    def may_have_changed_the_database(self) -> bool:
        return any(
            result.success
            or result.outcome_status == MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN
            for result in self.results
        )

    @property
    def failed(self) -> int:
        return sum(1 for result in self.results if not result.success) + len(
            self.rejected
        )


class ImportProjectFilesFromArgsUseCase:
    def __init__(
        self,
        import_service,
        project_data_service,
        file_state_model,
        workspace_state_model,
        logger: logging.Logger | None = None,
    ) -> None:
        self._import_service = import_service
        self._project_data = project_data_service
        self._file_state_model = file_state_model
        self._workspace_state_model = workspace_state_model
        self._logger = logger or logging.getLogger(__name__)

    def execute(
        self,
        args: ProjectFileArgs,
        flush_for_file: Callable[[str], bool],
        current_target: ProjectImportCurrentTarget | None = None,
        refresh_after_import: bool = True,
    ) -> ProjectFileImportBatchResult:
        target = self.resolve_target(current_target)
        if target is None:
            return self.build_no_target_result(args)
        if not flush_for_file(target.file_path):
            return self.build_flush_failure_result(args, target)
        return self.execute_imports(
            args, target, refresh_after_import=refresh_after_import
        )

    def build_no_target_result(
        self, args: ProjectFileArgs
    ) -> ProjectFileImportBatchResult:
        message = IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_NO_ENABLED_DATABASE_IS_AVAILABLE_ENABLE
        return ProjectFileImportBatchResult(
            results=[
                ProjectFileImportResult(
                    source_path=item.path,
                    success=False,
                    message=message,
                )
                for item in args.files
            ],
            rejected=list(args.rejected),
        )

    def build_flush_failure_result(
        self, args: ProjectFileArgs, target: ProjectImportTarget
    ) -> ProjectFileImportBatchResult:
        message = IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_PENDING_DATABASE_CHANGES_COULD_NOT_BE
        return ProjectFileImportBatchResult(
            results=[
                ProjectFileImportResult(
                    source_path=item.path,
                    success=False,
                    message=message,
                )
                for item in args.files
            ],
            rejected=list(args.rejected),
            target_db_path=target.file_path,
            selected_project_uid=target.project_uid,
            import_as_orphaned_due_to_deleted_target=(
                target.import_as_orphaned_due_to_deleted_target
            ),
        )

    def execute_imports(
        self,
        args: ProjectFileArgs,
        target: ProjectImportTarget,
        refresh_after_import: bool = True,
    ) -> ProjectFileImportBatchResult:
        before_uids = self._project_uids_for_file(target.file_path)
        results = [self._import_file(item, target) for item in args.files]
        selected_project_uid = target.project_uid
        batch = ProjectFileImportBatchResult(
            results=results,
            rejected=list(args.rejected),
            target_db_path=target.file_path,
            selected_project_uid=selected_project_uid,
            import_as_orphaned_due_to_deleted_target=(
                target.import_as_orphaned_due_to_deleted_target
            ),
            project_uids_before=frozenset(before_uids),
        )
        batch = replace(batch, refresh_pending=batch.may_have_changed_the_database)
        if refresh_after_import and batch.refresh_pending:
            return self.refresh_import_result(batch)
        return batch

    def uses_async_import(self, target: ProjectImportTarget) -> bool:
        return self._import_service.uses_sql_collaboration_import(target.file_path)

    def queue_imports(
        self,
        args: ProjectFileArgs,
        target: ProjectImportTarget,
        callback: Callable[[ProjectFileImportBatchResult], None],
    ) -> None:
        results: list[ProjectFileImportResult | None] = [None] * len(args.files)
        remaining = len(args.files)
        if not remaining:
            callback(
                ProjectFileImportBatchResult(
                    rejected=list(args.rejected),
                    target_db_path=target.file_path,
                    selected_project_uid=target.project_uid,
                )
            )
            return

        def complete(index: int, result: ProjectFileImportResult) -> None:
            nonlocal remaining
            if results[index] is not None:
                return
            results[index] = result
            remaining -= 1
            if remaining:
                return
            callback(
                ProjectFileImportBatchResult(
                    results=[item for item in results if item is not None],
                    rejected=list(args.rejected),
                    target_db_path=target.file_path,
                    selected_project_uid=target.project_uid,
                    import_as_orphaned_due_to_deleted_target=(
                        target.import_as_orphaned_due_to_deleted_target
                    ),
                )
            )

        for index, item in enumerate(args.files):
            source = Path(item.path)
            if not source.is_file():
                complete(
                    index,
                    ProjectFileImportResult(
                        source_path=item.path,
                        success=False,
                        message=IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_FILE_DOES_NOT_EXIST,
                        outcome_status=MutationOutcomeStatus.REJECTED,
                    ),
                )
                continue

            def on_result(
                queued: QueuedMutationResult,
                *,
                result_index: int = index,
                source_path: str = item.path,
            ) -> None:
                if queued.outcome_status in {
                    MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
                    MutationOutcomeStatus.COMMITTED_PROJECTION_FAILED,
                }:
                    return
                committed = queued.outcome_status == MutationOutcomeStatus.COMMITTED
                if queued.outcome_status == MutationOutcomeStatus.COMMITTED:
                    message = IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_IMPORTED_SUCCESSFULLY
                else:
                    message = (
                        queued.message
                        or IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_THE_FILE_COULD_NOT_BE_IMPORTED
                    )
                complete(
                    result_index,
                    ProjectFileImportResult(
                        source_path=source_path,
                        success=committed,
                        message=message,
                        project_name=(Path(source_path).stem if committed else None),
                        outcome_status=queued.outcome_status,
                    ),
                )

            try:
                self._import_service.queue_project_import(
                    item.path,
                    item.extension.lstrip("."),
                    target.file_path,
                    target.project_uid,
                    on_result,
                )
            except Exception as error:
                self._log_failure(
                    "Project file import could not be queued for %s: %s",
                    item.path,
                    error,
                )
                complete(
                    index,
                    ProjectFileImportResult(
                        source_path=item.path,
                        success=False,
                        message=IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_THE_FILE_COULD_NOT_BE_QUEUED,
                        outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                    ),
                )

    def refresh_import_result(
        self, result: ProjectFileImportBatchResult
    ) -> ProjectFileImportBatchResult:
        if not result.refresh_pending:
            return result
        if not result.target_db_path:
            return replace(result, refresh_pending=False)
        success_count = result.succeeded
        selected_project_uid = result.selected_project_uid
        if result.may_have_changed_the_database and (
            not self._import_service.reload_and_notify(result.target_db_path)
        ):
            return replace(
                result,
                results=self._mark_refresh_failed(result.results),
                refresh_pending=False,
            )
        if success_count:
            if not result.import_as_orphaned_due_to_deleted_target:
                selected_project_uid = (
                    selected_project_uid
                    or self._detect_new_project_uid(
                        result.target_db_path, result.project_uids_before
                    )
                )
            if success_count == 1:
                results = self._with_single_success_project_name(
                    result.results, result.target_db_path, selected_project_uid
                )
            else:
                results = result.results
        else:
            results = result.results
        return replace(
            result,
            results=results,
            selected_project_uid=selected_project_uid,
            refresh_pending=False,
        )

    def _import_file(
        self, item: ParsedProjectFileArg, target: ProjectImportTarget
    ) -> ProjectFileImportResult:
        if not Path(item.path).is_file():
            return ProjectFileImportResult(
                source_path=item.path,
                success=False,
                message=IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_FILE_DOES_NOT_EXIST,
            )
        try:
            if item.extension == PROJECT_IMPORT_EXTENSION_OST:
                import_result = self._import_service.import_ost(
                    item.path,
                    target.file_path,
                    target.project_uid,
                    refresh=False,
                )
            else:
                import_result = self._import_service.import_osp(
                    item.path,
                    target.file_path,
                    target.project_uid,
                    refresh=False,
                )
        except DatabaseCommitError as error:
            self._logger.warning(
                UNCERTAIN_SAVE_LOG_THE_COMMIT_OF_A_CHANGE_FAILED.format(error=error)
            )
            return ProjectFileImportResult(
                source_path=item.path,
                success=False,
                message=UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
                outcome_status=MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN,
            )
        except Exception as error:
            self._log_failure("Project file import failed for %s: %s", item.path, error)
            return ProjectFileImportResult(
                source_path=item.path,
                success=False,
                message=IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED,
            )
        if not import_result:
            return ProjectFileImportResult(
                source_path=item.path,
                success=False,
                message=(
                    import_result.message
                    or IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED
                ),
            )
        return ProjectFileImportResult(
            source_path=item.path,
            success=True,
            message=IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_IMPORTED_SUCCESSFULLY,
            project_name=Path(item.path).stem,
        )

    def _log_failure(self, message: str, path: str, error: Exception) -> None:
        self._logger.error(message, path, type(error).__name__)

    def _mark_refresh_failed(
        self, results: list[ProjectFileImportResult]
    ) -> list[ProjectFileImportResult]:
        return [self._with_refresh_failed(result) for result in results]

    @staticmethod
    def _with_refresh_failed(
        result: ProjectFileImportResult,
    ) -> ProjectFileImportResult:
        if result.success:
            return replace(
                result,
                success=False,
                message=IMPORT_PROJECT_FILES_FROM_ARGS_USE_CASE_MESSAGE_IMPORTED_BUT_THE_DATABASE_COULD_NOT,
            )
        if result.outcome_status == MutationOutcomeStatus.COMMIT_STATUS_UNKNOWN:
            return replace(
                result,
                message=UNCERTAIN_SAVE_MESSAGE_THE_DATA_COULD_NOT_BE_READ_AGAIN.format(
                    message=result.message
                ),
            )
        return result

    def _with_single_success_project_name(
        self,
        results: list[ProjectFileImportResult],
        file_path: str,
        project_uid: str | None,
    ) -> list[ProjectFileImportResult]:
        project_name = self._project_name(file_path, project_uid)
        updated: list[ProjectFileImportResult] = []
        for result in results:
            if result.success and project_name:
                updated.append(replace(result, project_name=project_name))
            else:
                updated.append(result)
        return updated

    def resolve_target(
        self, current_target: ProjectImportCurrentTarget | None
    ) -> ProjectImportTarget | None:
        enabled_paths = self._enabled_existing_paths()
        if not enabled_paths:
            return None
        if current_target and current_target.file_path:
            target = self._target_if_enabled(
                current_target.file_path,
                enabled_paths,
                current_target.project_uid,
            )
            if target:
                return target
        workspace_target = self._workspace_target(enabled_paths)
        if workspace_target:
            return workspace_target
        first_path = next(iter(enabled_paths.values()))
        return ProjectImportTarget(file_path=first_path)

    def _enabled_existing_paths(self) -> dict[str, str]:
        paths: dict[str, str] = {}
        for entry in self._file_state_model.file_entries:
            if not entry.is_checked:
                continue
            locator = entry.runtime_locator
            if entry.backend == DatabaseBackend.SQL_SERVER or Path(locator).is_file():
                paths[normalize_path(locator)] = locator
        return paths

    def _target_if_enabled(
        self,
        file_path: str,
        enabled_paths: dict[str, str],
        project_uid: str | None = None,
    ) -> ProjectImportTarget | None:
        resolved = enabled_paths.get(normalize_path(file_path))
        if not resolved:
            return None
        if is_deleted_bids_project_uid(project_uid):
            return ProjectImportTarget(
                file_path=resolved,
                project_uid=None,
                import_as_orphaned_due_to_deleted_target=True,
            )
        return ProjectImportTarget(file_path=resolved, project_uid=project_uid)

    def _workspace_target(
        self, enabled_paths: dict[str, str]
    ) -> ProjectImportTarget | None:
        selected = self._workspace_state_model.state.project_workspace.selected_node
        if selected is None:
            return None
        project_uid = (
            selected.project_uid
            if selected.kind == WORKSPACE_NODE_KIND_PROJECT
            else None
        )
        if selected.kind == WORKSPACE_NODE_KIND_BID and selected.bid_uid:
            project_uid = self._project_uid_for_bid(
                selected.file_path, selected.bid_uid
            )
        return self._target_if_enabled(selected.file_path, enabled_paths, project_uid)

    def _project_uid_for_bid(self, file_path: str, bid_uid: str) -> str | None:
        target_norm = normalize_path(file_path)
        hierarchy = self._project_data.get_hierarchy()
        for file_entry in hierarchy.loaded_files:
            if normalize_path(file_entry.file_path) != target_norm:
                continue
            for project_uid, project_info in file_entry.bid_projects.items():
                if any(bid.uid == bid_uid for bid in project_info.bids):
                    return project_uid
        return None

    def _project_uids_for_file(self, file_path: str) -> set[str]:
        target_norm = normalize_path(file_path)
        hierarchy = self._project_data.get_hierarchy()
        for file_entry in hierarchy.loaded_files:
            if normalize_path(file_entry.file_path) == target_norm:
                return set(file_entry.bid_projects.keys())
        return set()

    def _detect_new_project_uid(
        self, file_path: str, before_uids: Iterable[str]
    ) -> str | None:
        before = {str(uid) for uid in before_uids}
        after = self._project_uids_for_file(file_path)
        new_uids = sorted(after - before)
        if len(new_uids) == 1:
            return new_uids[0]
        return None

    def _project_name(self, file_path: str, project_uid: str | None) -> str | None:
        if not project_uid:
            return None
        target_norm = normalize_path(file_path)
        hierarchy = self._project_data.get_hierarchy()
        for file_entry in hierarchy.loaded_files:
            if normalize_path(file_entry.file_path) != target_norm:
                continue
            project = file_entry.bid_projects.get(project_uid)
            if project is not None:
                return project.name
        return None
