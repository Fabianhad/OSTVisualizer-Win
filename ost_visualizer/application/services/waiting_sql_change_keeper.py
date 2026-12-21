from __future__ import annotations

import json
import logging
import threading
import time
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
    WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_WAS,
)
from ..dtos.collaboration_dtos import (
    CollaborationMutationType,
    canonical_mutation_payload,
)
from ..dtos.waiting_sql_change_dtos import (
    WAITING_SQL_CHANGES_MAX_COUNT,
    WAITING_SQL_CHANGES_MAX_SECONDS,
    WaitingSqlChange,
    WaitingSqlChangeJournal,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from ..dtos.collaboration_dtos import (
        ConcurrencyToken,
        QueuedMutationRequest,
        ResourceRef,
    )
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

    def keep(
        self,
        database_guid: str,
        request: QueuedMutationRequest,
        base_versions: tuple[tuple[ResourceRef, ConcurrencyToken], ...],
    ) -> bool:
        database_id = request.database_id
        with self._lock:
            changes = self._changes.setdefault(database_id, {})
            if request.operation_id in changes:
                return True
            if len(changes) >= WAITING_SQL_CHANGES_MAX_COUNT:
                return False
            self._guids[database_id] = database_guid
            changes[request.operation_id] = WaitingSqlChange(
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
            self._save_locked(database_id)
        return True

    def forget(self, operation_id: str) -> None:
        with self._lock:
            for database_id, changes in self._changes.items():
                if changes.pop(operation_id, None) is not None:
                    self._save_locked(database_id)
                    return

    def restore(
        self, database_id: str, database_guid: str
    ) -> tuple[tuple[WaitingSqlChange, ...], tuple[WaitingSqlChange, ...]]:
        try:
            journal = self._journal.load(database_id)
        except (OSError, ValueError):
            self._keep_aside(database_id, "unreadable")
            return (), ()
        if journal is None:
            return (), ()
        if journal.database_id != database_id or (
            journal.database_guid
            and database_guid
            and journal.database_guid.lower() != database_guid.lower()
        ):
            self._keep_aside(database_id, "another database")
            return (), ()
        now = self._clock()
        fresh = tuple(
            change
            for change in journal.changes[:WAITING_SQL_CHANGES_MAX_COUNT]
            if 0 <= now - change.saved_at <= WAITING_SQL_CHANGES_MAX_SECONDS
        )
        expired = tuple(change for change in journal.changes if change not in fresh)
        with self._lock:
            changes = self._changes.setdefault(database_id, {})
            for change in fresh:
                changes.setdefault(change.operation_id, change)
            self._guids[database_id] = database_guid or journal.database_guid
            self._save_locked(database_id)
        return fresh, expired

    def _keep_aside(self, database_id: str, reason: str) -> None:
        try:
            name = self._journal.keep_aside(database_id)
        except OSError:
            name = ""
        logger.warning(
            WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_FILE_WAS.format(
                reason=reason, name=name or "-"
            )
        )

    def _save_locked(self, database_id: str) -> None:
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
            logger.warning(
                WAITING_SQL_CHANGE_KEEPER_LOG_THE_WAITING_SQL_CHANGES_COULD_NOT.format(
                    count=len(changes), error=type(exc).__name__
                )
            )
