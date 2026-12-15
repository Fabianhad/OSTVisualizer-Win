from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

    from ..dtos.collaboration_dtos import (
        DatabaseChangePollResult,
        DatabaseSession,
        DurableOperationResult,
        HydratedDatabaseChangeBatch,
        PresenceMode,
        PresenceSnapshot,
        ResourceLock,
        ResourceRef,
    )


class ICollaborationStore(Protocol):
    def start_session(
        self,
        database_id: str,
        session_id: str,
        client_instance_id: str,
        display_name: str,
        machine_name: str,
        application_version: str,
        *,
        stop_requested: Callable[[], bool] | None = None,
    ) -> DatabaseSession | None: ...
    def heartbeat(
        self,
        database_id: str,
        session_id: str,
        acknowledged_version: int,
        bid_uid: int | None,
        page_uid: int | None,
        mode: PresenceMode,
    ) -> DatabaseSession: ...
    def close_session(self, database_id: str, session_id: str, reason: str) -> None: ...
    def list_presence(
        self, database_id: str, bid_uid: int, excluding_session_id: str
    ) -> tuple[PresenceSnapshot, ...]: ...
    def list_locks(
        self,
        database_id: str,
        excluding_session_id: str,
        bid_uid: int | None = None,
    ) -> tuple[ResourceLock, ...]: ...
    def acquire_locks(
        self,
        database_id: str,
        session_id: str,
        resources: tuple[ResourceRef, ...],
        operation_description: str,
    ) -> tuple[ResourceLock, ...]: ...
    def renew_lock(
        self, database_id: str, session_id: str, lock_token: str
    ) -> ResourceLock: ...
    def release_lock(
        self, database_id: str, session_id: str, lock_token: str
    ) -> bool: ...
    def poll_changes(
        self,
        database_id: str,
        after_version: int,
        limit: int,
        excluding_session_id: str,
    ) -> DatabaseChangePollResult: ...
    def query_operation(
        self, database_id: str, operation_id: str
    ) -> DurableOperationResult: ...
    def hydrate_operation(
        self, database_id: str, operation_id: str
    ) -> HydratedDatabaseChangeBatch: ...
