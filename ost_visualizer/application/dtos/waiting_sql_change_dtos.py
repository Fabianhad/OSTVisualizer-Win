from __future__ import annotations

from dataclasses import dataclass

from .collaboration_dtos import KEPT_WRITES_MAX_SECONDS, ResourceRef

WAITING_SQL_CHANGES_MAX_COUNT = 64
WAITING_SQL_CHANGES_MAX_SECONDS = KEPT_WRITES_MAX_SECONDS


@dataclass(frozen=True, kw_only=True)
class WaitingSqlChange:
    operation_id: str
    mutation_type: str
    owning_surface: str
    bid_uid: int | None
    page_uid: str
    resources: tuple[ResourceRef, ...]
    dependency_resources: tuple[ResourceRef, ...]
    payload: object
    base_versions: tuple[tuple[ResourceRef, str], ...]
    saved_at: float


@dataclass(frozen=True, kw_only=True)
class WaitingSqlChangeJournal:
    database_id: str
    database_guid: str
    changes: tuple[WaitingSqlChange, ...]


@dataclass(frozen=True, kw_only=True)
class WaitingSqlChangeReplay:
    change: WaitingSqlChange
    expected_versions: tuple[tuple[ResourceRef, str], ...]
