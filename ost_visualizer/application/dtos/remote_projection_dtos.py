from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from ..errors import (
    projection_token_belongs_to_another_barrier,
    remote_projection_registration_is_already_sealed,
    remote_projection_surface_id_is_required,
    remote_projection_surface_is_already_registered,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class ProjectionFailureCause(StrEnum):
    EDIT_IN_PROGRESS = "edit-in-progress"
    SESSION_CHANGED = "session-changed"
    NAVIGATION_CHANGED = "navigation-changed"
    PAGE_MISSING = "page-missing"
    SURFACE_CLOSED = "surface-closed"
    SUPERSEDED = "superseded"
    PREPARATION_ERROR = "preparation-error"
    PROJECTION_ERROR = "projection-error"
    NOT_APPLIED = "not-applied"
    MALFORMED_PAYLOAD = "malformed-payload"
    UNSPECIFIED = "unspecified"


@dataclass(frozen=True)
class RemoteProjectionToken:
    surface_id: str
    _barrier: RemoteProjectionBarrier

    def complete(self, success: bool) -> None:
        self._barrier.complete(self, success)


class RemoteProjectionBarrier:
    def __init__(
        self,
        *,
        database_id: str,
        runtime_generation: int,
        is_runtime_current: Callable[[str, int], bool],
        on_complete: Callable[[bool], None],
        resource_uid_aliases_by_family: dict[str, tuple[str, ...]] | None = None,
    ) -> None:
        self.database_id = database_id
        self.runtime_generation = runtime_generation
        self.resource_uid_aliases_by_family = {
            str(family): tuple(dict.fromkeys(str(uid) for uid in uids if uid))
            for family, uids in (resource_uid_aliases_by_family or {}).items()
        }
        self._is_runtime_current = is_runtime_current
        self._on_complete = on_complete
        self._lock = threading.Lock()
        self._pending: dict[str, RemoteProjectionToken] = {}
        self._sealed = False
        self._failed = False
        self._completed = False
        self._failure_cause = ""

    @property
    def failure_cause(self) -> str:
        with self._lock:
            return self._failure_cause

    def note_failure(self, cause: str) -> None:
        with self._lock:
            if not self._failure_cause:
                self._failure_cause = str(cause)

    def is_current(self) -> bool:
        return self._is_runtime_current(self.database_id, self.runtime_generation)

    def register(self, surface_id: str) -> RemoteProjectionToken:
        if not surface_id:
            raise remote_projection_surface_id_is_required()
        with self._lock:
            if self._sealed:
                raise remote_projection_registration_is_already_sealed()
            if surface_id in self._pending:
                raise remote_projection_surface_is_already_registered(surface_id)
            token = RemoteProjectionToken(surface_id, self)
            self._pending[surface_id] = token
        return token

    def seal(self) -> None:
        callback: Callable[[bool], None] | None = None
        success = False
        with self._lock:
            if self._sealed:
                return
            self._sealed = True
            callback, success = self._completion_locked()
        if callback is not None:
            callback(success and self.is_current())

    def fail(self) -> None:
        with self._lock:
            if not self._completed:
                self._failed = True

    def complete(self, token: RemoteProjectionToken, success: bool) -> None:
        if token._barrier is not self:
            raise projection_token_belongs_to_another_barrier()
        callback: Callable[[bool], None] | None = None
        completed_successfully = False
        with self._lock:
            if self._completed or self._pending.get(token.surface_id) is not token:
                return
            del self._pending[token.surface_id]
            self._failed = self._failed or not success
            callback, completed_successfully = self._completion_locked()
        if callback is not None:
            callback(completed_successfully and self.is_current())

    def _completion_locked(self) -> tuple[Callable[[bool], None] | None, bool]:
        if self._completed or not self._sealed or self._pending:
            return None, False
        self._completed = True
        callback = self._on_complete
        self._on_complete = lambda _success: None
        success = not self._failed
        return callback, success
