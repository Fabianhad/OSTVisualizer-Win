from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from ...shared.texts import (
    DATABASE_SESSION_REGISTRY_MESSAGE_DATABASE_AND_SESSION_IDS_ARE_REQUIRED,
    DATABASE_SESSION_REGISTRY_MESSAGE_THIS_SQL_DATABASE_HAS_NO_ACTIVE,
)

if TYPE_CHECKING:
    from ..dtos.collaboration_dtos import ResourceRef


class DatabaseSessionRegistry:
    def __init__(self) -> None:
        self._sessions: dict[str, str] = {}
        self._lock_tokens: dict[tuple[str, tuple[str, str]], str] = {}
        self._retained: set[tuple[str, tuple[str, str]]] = set()
        self._lock = threading.Lock()

    def register(self, database_id: str, session_id: str) -> None:
        if not database_id or not session_id:
            raise ValueError(
                DATABASE_SESSION_REGISTRY_MESSAGE_DATABASE_AND_SESSION_IDS_ARE_REQUIRED
            )
        with self._lock:
            self._sessions[database_id] = session_id

    def remove(self, database_id: str, session_id: str = "") -> None:
        with self._lock:
            current = self._sessions.get(database_id)
            if current is not None and (not session_id or current == session_id):
                del self._sessions[database_id]
                stale = [key for key in self._lock_tokens if key[0] == database_id]
                for key in stale:
                    del self._lock_tokens[key]
                    self._retained.discard(key)

    def require(self, database_id: str) -> str:
        session_id = self.get(database_id)
        if not session_id:
            raise RuntimeError(
                DATABASE_SESSION_REGISTRY_MESSAGE_THIS_SQL_DATABASE_HAS_NO_ACTIVE
            )
        return session_id

    def get(self, database_id: str) -> str:
        with self._lock:
            return self._sessions.get(database_id, "")

    def register_lock(
        self,
        database_id: str,
        resource: ResourceRef,
        lock_token: str,
        *,
        retained: bool = False,
    ) -> None:
        key = (database_id, resource.lease_identity)
        with self._lock:
            self._lock_tokens[key] = lock_token
            if retained:
                self._retained.add(key)
            else:
                self._retained.discard(key)

    def remove_lock(self, database_id: str, resource: ResourceRef) -> None:
        key = (database_id, resource.lease_identity)
        with self._lock:
            self._lock_tokens.pop(key, None)
            self._retained.discard(key)

    def retained_lock_tokens(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[str, ...]:
        with self._lock:
            tokens = (
                self._lock_tokens.get((database_id, resource.lease_identity))
                for resource in resources
                if (database_id, resource.lease_identity) in self._retained
            )
            return tuple(dict.fromkeys(token for token in tokens if token is not None))

    def lock_tokens(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[str, ...]:
        with self._lock:
            tokens = (
                self._lock_tokens.get((database_id, resource.lease_identity))
                for resource in resources
            )
            return tuple(dict.fromkeys(token for token in tokens if token is not None))
