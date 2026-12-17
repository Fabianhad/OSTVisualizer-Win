from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .collaboration_dtos import ConcurrencyToken, ResourceLock, ResourceRef


class LocalDraftState(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    CONFLICTED = "conflicted"


@dataclass(frozen=True)
class LocalDraft:
    draft_id: str
    draft_type: str
    database_id: str
    bid_uid: int | None
    page_uid: int | None
    owning_surface: str
    affected_resources: tuple[ResourceRef, ...]
    dependency_resources: tuple[ResourceRef, ...]
    base_tokens: tuple[tuple[ResourceRef, ConcurrencyToken], ...]
    state: LocalDraftState
    operation_id: str
    runtime_generation: int
    leases: tuple[ResourceLock, ...]
    writes_dependencies: bool = True


@dataclass(frozen=True)
class LocalDraftConflict:
    draft_id: str
    changed_resource: ResourceRef
    draft_type: str
    owning_surface: str
