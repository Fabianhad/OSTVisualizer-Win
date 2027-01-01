from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from ...shared.texts import (
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_ANNOTATION_CHANGE,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_DELETE,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_IMPORT,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_MOVE,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PAGE_SETTING,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PASTE,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PLACEMENT,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PROJECT_CHANGE,
    SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_TAKEOFF_CHANGE,
    WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_COULD_NOT,
    WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_COULD_NOT,
    WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_IS_IN_USE,
    WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_WAS,
)
from ..dtos.collaboration_dtos import (
    CollaborationMutationType,
    ConcurrencyToken,
    canonical_mutation_payload,
)
from ..dtos.waiting_sql_change_dtos import (
    WAITING_SQL_CHANGES_MAX_COUNT,
    WAITING_SQL_CHANGES_MAX_SECONDS,
    WaitingSqlChange,
    WaitingSqlChangeJournal,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Set

    from ..dtos.collaboration_dtos import QueuedMutationRequest, ResourceRef
    from ..interfaces.i_waiting_sql_change_journal import IWaitingSqlChangeJournal

logger = logging.getLogger(__name__)

WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES = 64 * 1024
_CHANGE_KINDS = {
    CollaborationMutationType.TAKEOFF_PLACEMENT.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PLACEMENT,
    CollaborationMutationType.PLAN_ITEMS_DELETE.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_DELETE,
    CollaborationMutationType.PLAN_GEOMETRY.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_MOVE,
    CollaborationMutationType.TAKEOFF_PROPERTIES.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_TAKEOFF_CHANGE,
    CollaborationMutationType.ANNOTATION_UPDATE.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_ANNOTATION_CHANGE,
    CollaborationMutationType.PLAN_ITEMS_PASTE.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PASTE,
    CollaborationMutationType.PAGE_SETTINGS.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PAGE_SETTING,
    CollaborationMutationType.PROJECT_WRITE.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PROJECT_CHANGE,
    CollaborationMutationType.PROJECT_IMPORT.value: SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_IMPORT,
}


def waiting_change_kinds(mutation_types: Iterable[str]) -> str:
    return ", ".join(
        dict.fromkeys(
            _CHANGE_KINDS.get(
                mutation_type,
                SQL_COLLABORATION_COORDINATOR_TEXT_CHANGE_KIND_PROJECT_CHANGE,
            )
            for mutation_type in mutation_types
        )
    )


def _kept_payload(payload: object) -> object:
    kept = canonical_mutation_payload(payload)
    size = len(json.dumps(kept, separators=(",", ":")))
    return kept if size <= WAITING_SQL_CHANGE_MAX_PAYLOAD_BYTES else None


def _is_another_guid(first: str, second: str) -> bool:
    return bool(first and second) and first.lower() != second.lower()


class WaitingSqlChangeKeeper:
    def __init__(
        self,
        journal: IWaitingSqlChangeJournal,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._journal = journal
        self._clock = clock
        self._lock = threading.Lock()
        self._changes: dict[str, dict[str, WaitingSqlChange]] = {}
        self._guids: dict[str, str] = {}
        self._unmoved_files: dict[str, str] = {}
        self._files_in_use: set[str] = set()
        self._queued_ids: set[str] = set()
        self._ids_without_content: set[str] = set()
        self._read_files: set[str] = set()
        self._read_before_restore: set[str] = set()
        self._forgotten_since_save: dict[str, set[str]] = {}
        self._ids_in_file: dict[str, set[str]] = {}
        self._ids_marked_forgotten: dict[str, set[str]] = {}

    def keep(
        self,
        database_guid: str,
        request: QueuedMutationRequest,
        base_versions: tuple[tuple[ResourceRef, ConcurrencyToken], ...],
    ) -> bool:
        return self.keep_all(database_guid, ((request, base_versions),))

    def keep_all(
        self,
        database_guid: str,
        requests: Iterable[
            tuple[
                QueuedMutationRequest,
                tuple[tuple[ResourceRef, ConcurrencyToken], ...],
            ]
        ],
    ) -> bool:
        added = set()
        kept_all = True
        with self._lock:
            for request, base_versions in requests:
                database_id = request.database_id
                changes = self._changes_to_keep_locked(database_id, database_guid)
                if request.operation_id not in changes:
                    if len(changes) >= WAITING_SQL_CHANGES_MAX_COUNT:
                        self._log_not_saved(1, f"limit {WAITING_SQL_CHANGES_MAX_COUNT}")
                        kept_all = False
                        continue
                    self._guids[database_id] = database_guid or self._guids.get(
                        database_id, ""
                    )
                    change = self._change_of(request, base_versions)
                    changes[request.operation_id] = change
                    if change.payload is None and request.payload is not None:
                        self._ids_without_content.add(request.operation_id)
                    added.add(database_id)
                self._queued_ids.add(request.operation_id)
            for database_id in added:
                self._save_locked(database_id)
        return kept_all

    def _changes_to_keep_locked(
        self, database_id: str, database_guid: str
    ) -> dict[str, WaitingSqlChange]:
        if database_id not in self._read_files:
            self._read_locked(database_id, database_guid)
            if not self._keeps_its_file_locked(database_id):
                self._read_before_restore.add(database_id)
        elif self._read_names_another_database_locked(database_id, database_guid):
            self._leave_another_database_locked(database_id, database_guid)
        return self._changes.setdefault(database_id, {})

    def _change_of(
        self,
        request: QueuedMutationRequest,
        base_versions: tuple[tuple[ResourceRef, ConcurrencyToken], ...],
    ) -> WaitingSqlChange:
        return WaitingSqlChange(
            operation_id=request.operation_id,
            mutation_type=request.mutation_type.value,
            owning_surface=request.owning_surface,
            bid_uid=request.bid_uid,
            page_uid=request.page_uid,
            resources=request.resources,
            dependency_resources=request.dependency_resources,
            payload=_kept_payload(request.payload),
            base_versions=tuple(
                (resource, token.value.hex()) for resource, token in base_versions
            ),
            saved_at=self._clock(),
        )

    def forget(
        self,
        operation_id: str,
        after_own_saves: Callable[[str, tuple], tuple] | None = None,
    ) -> None:
        with self._lock:
            self._queued_ids.discard(operation_id)
            self._ids_without_content.discard(operation_id)
            for database_id, changes in self._changes.items():
                if changes.pop(operation_id, None) is not None:
                    self._forgotten_since_save.setdefault(database_id, set()).add(
                        operation_id
                    )
                    if after_own_saves is not None:
                        self._follow_locked(database_id, after_own_saves)
                    self._save_locked(database_id)
                    return

    def save_again(self, database_id: str) -> None:
        with self._lock:
            if (
                database_id in self._forgotten_since_save
                and database_id not in self._unmoved_files
            ):
                self._save_locked(database_id, logs=False)

    def follow_own_saves(
        self, database_id: str, after_own_saves: Callable[[str, tuple], tuple]
    ) -> None:
        with self._lock:
            if self._follow_locked(database_id, after_own_saves):
                self._save_locked(database_id)

    def _follow_locked(
        self, database_id: str, after_own_saves: Callable[[str, tuple], tuple]
    ) -> bool:
        changes = self._changes.get(database_id, {})
        followed = {
            operation_id: replace(
                change,
                base_versions=tuple(
                    (item.resource, item.expected.value.hex())
                    for item in after_own_saves(database_id, change.expected_versions())
                ),
            )
            for operation_id, change in changes.items()
        }
        if followed == changes:
            return False
        changes.update(followed)
        return True

    def restore(
        self, database_id: str, database_guid: str
    ) -> tuple[tuple[WaitingSqlChange, ...], tuple[WaitingSqlChange, ...]]:
        with self._lock:
            return self._restore_locked(database_id, database_guid)

    def _restore_locked(
        self, database_id: str, database_guid: str
    ) -> tuple[tuple[WaitingSqlChange, ...], tuple[WaitingSqlChange, ...]]:
        if self._read_names_another_database_locked(database_id, database_guid):
            self._leave_another_database_locked(database_id, database_guid)
            return (), ()
        if database_id in self._read_before_restore:
            self._read_before_restore.discard(database_id)
        elif not self._read_locked(database_id, database_guid):
            return (), ()
        changes = self._changes.setdefault(database_id, {})
        older = tuple(
            change
            for change in changes.values()
            if change.operation_id not in self._queued_ids
        )
        now = self._clock()
        fresh = tuple(
            change
            for change in older
            if 0 <= now - change.saved_at <= WAITING_SQL_CHANGES_MAX_SECONDS
        )
        expired = tuple(change for change in older if change not in fresh)
        self._save_locked(database_id)
        return fresh, expired

    def file_in_use(self, database_id: str) -> bool:
        with self._lock:
            return database_id in self._files_in_use

    def all_in_file(self, database_id: str) -> bool:
        with self._lock:
            return self._in_file_locked(
                database_id, self._changes.get(database_id, {}).keys()
            )

    def are_in_file(self, database_id: str, operation_ids: Set[str]) -> bool:
        with self._lock:
            return self._in_file_locked(database_id, operation_ids)

    def _in_file_locked(self, database_id: str, operation_ids: Set[str]) -> bool:
        return operation_ids <= (
            self._ids_in_file.get(database_id, set()) - self._ids_without_content
        )

    def _keeps_its_file_locked(self, database_id: str) -> bool:
        return database_id in self._files_in_use or database_id in self._unmoved_files

    def _read_locked(self, database_id: str, database_guid: str) -> bool:
        self._read_files.add(database_id)
        try:
            journal = self._journal.load(database_id)
        except OSError:
            if database_id not in self._files_in_use:
                self._files_in_use.add(database_id)
                logger.warning(
                    WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_IS_IN_USE
                )
            return False
        except ValueError:
            self._files_in_use.discard(database_id)
            self._keep_aside_locked(database_id, "unreadable")
            return False
        self._files_in_use.discard(database_id)
        if journal is None:
            self._unmoved_files.pop(database_id, None)
            return False
        if journal.database_id != database_id or _is_another_guid(
            journal.database_guid, database_guid
        ):
            self._keep_aside_locked(database_id, "another database")
            return False
        self._unmoved_files.pop(database_id, None)
        self._ids_in_file[database_id] = {
            change.operation_id for change in journal.changes
        }
        forgotten = self._forgotten_since_save.get(database_id, set())
        self._changes[database_id] = {
            change.operation_id: change
            for change in journal.changes
            if change.operation_id not in forgotten
        } | self._changes.get(database_id, {})
        self._guids[database_id] = database_guid or journal.database_guid
        return True

    def _read_names_another_database_locked(
        self, database_id: str, database_guid: str
    ) -> bool:
        return database_id in self._read_before_restore and _is_another_guid(
            self._guids.get(database_id, ""), database_guid
        )

    def _leave_another_database_locked(
        self, database_id: str, database_guid: str
    ) -> None:
        self._read_before_restore.discard(database_id)
        self._changes[database_id] = {
            operation_id: change
            for operation_id, change in self._changes.get(database_id, {}).items()
            if operation_id in self._queued_ids
        }
        self._guids[database_id] = database_guid
        if self._keep_aside_locked(database_id, "another database"):
            self._save_locked(database_id)

    def _keep_aside_locked(self, database_id: str, reason: str) -> bool:
        try:
            name = self._journal.keep_aside(database_id)
        except OSError:
            self._unmoved_files[database_id] = reason
            logger.warning(
                WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_COULD_NOT.format(
                    reason=reason, count=len(self._changes.get(database_id, {}))
                )
            )
            return False
        self._unmoved_files.pop(database_id, None)
        logger.warning(
            WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_WAS.format(
                reason=reason, name=name or "-"
            )
        )
        return True

    def _save_locked(self, database_id: str, *, logs: bool = True) -> None:
        self._forgotten_since_save.setdefault(database_id, set())
        if self._save_changes_locked(database_id, logs=logs):
            del self._forgotten_since_save[database_id]
            self._ids_marked_forgotten.pop(database_id, None)
            self._ids_in_file[database_id] = set(self._changes.get(database_id, {}))
        else:
            self._mark_forgotten_locked(database_id)

    def _mark_forgotten_locked(self, database_id: str) -> None:
        forgotten = self._forgotten_since_save[database_id] & self._ids_in_file.get(
            database_id, set()
        )
        if forgotten == self._ids_marked_forgotten.get(database_id, set()):
            return
        with contextlib.suppress(OSError):
            self._journal.mark_forgotten(database_id, forgotten)
            self._ids_marked_forgotten[database_id] = forgotten

    def _save_changes_locked(self, database_id: str, *, logs: bool) -> bool:
        if database_id in self._files_in_use:
            self._read_locked(database_id, self._guids.get(database_id, ""))
            if logs and database_id in self._files_in_use:
                self._log_not_saved(
                    len(self._changes.get(database_id, {})), "file in use"
                )
            if self._keeps_its_file_locked(database_id):
                return False
            self._read_before_restore.add(database_id)
        unmoved = self._unmoved_files.get(database_id)
        if unmoved is not None and not self._keep_aside_locked(database_id, unmoved):
            return False
        changes = self._changes.get(database_id, {})
        try:
            self._journal.save(
                WaitingSqlChangeJournal(
                    database_id=database_id,
                    database_guid=self._guids.get(database_id, ""),
                    changes=tuple(changes.values()),
                )
            )
        except OSError as exc:
            if logs:
                self._log_not_saved(len(changes), type(exc).__name__)
            return False
        return True

    @staticmethod
    def _log_not_saved(count: int, error: str) -> None:
        logger.warning(
            WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_COULD_NOT.format(
                count=count, error=error
            )
        )
