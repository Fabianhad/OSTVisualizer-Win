from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from ..dtos.collaboration_dtos import PendingSqlOperationRecord


class IPendingSqlOperationRepository(Protocol):
    def list_all(self) -> tuple[PendingSqlOperationRecord, ...]: ...
    def save(self, record: PendingSqlOperationRecord) -> None: ...
    def remove(self, operation_id: str) -> None: ...
