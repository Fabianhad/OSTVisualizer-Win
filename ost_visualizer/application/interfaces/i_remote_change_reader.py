from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from ..dtos.collaboration_dtos import HydratedDatabaseChangeBatch


class IRemoteChangeReader(Protocol):
    def initial_reconciliation(
        self, database_id: str, bid_uid: int | None, checkpoint: int
    ) -> HydratedDatabaseChangeBatch: ...
