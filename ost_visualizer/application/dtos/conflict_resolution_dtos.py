from dataclasses import dataclass
from enum import StrEnum


class ConflictResolutionAction(StrEnum):
    RELOAD = "reload"
    DISCARD_DRAFT = "discard_draft"
    CANCEL_READ_ONLY = "cancel_read_only"


@dataclass(frozen=True)
class ConflictResolutionPlan:
    draft_id: str
    actions: tuple[ConflictResolutionAction, ...]
