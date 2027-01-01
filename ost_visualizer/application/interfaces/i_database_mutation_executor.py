from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from ..dtos.collaboration_dtos import (
        ChangeOperation,
        DatabaseMutationRequest,
        DatabaseMutationResult,
        PlanTakeoffOwnership,
        ResourceRef,
    )
    from ..dtos.condition_takeoff_reassignment import ConditionTakeoffReassignment

T = TypeVar("T")


class DatabaseWriteError(Exception):
    """Raised when the driver refused a write, which was rolled back."""


class SaveNeedsReloadError(Exception):
    """Raised when a save ended so that the data has to be read again."""


class DatabaseCommitError(SaveNeedsReloadError):
    """Raised when the commit itself failed, so the write may be stored."""


class ReplacedEntryError(SaveNeedsReloadError):
    """Raised when a project or bid is not the one in the list; nothing is stored."""


class IMutationRecorder(Protocol):
    def record(
        self,
        resource: ResourceRef,
        operation: ChangeOperation,
        *,
        changed_fields: tuple[str, ...] = (),
        payload: str = "",
    ) -> None: ...


class IDatabaseMutationExecutor(Protocol):
    def verify_takeoff_reassignment(
        self,
        database_id: str,
        bid_uid: str,
        assignment: ConditionTakeoffReassignment,
    ) -> None: ...
    def execute(
        self,
        request: DatabaseMutationRequest,
        operation: Callable[[IMutationRecorder], T],
    ) -> DatabaseMutationResult[T]: ...
    def verify_plan_items_exist(
        self,
        database_id: str,
        bid_uid: str,
        takeoff_uids: Sequence[str],
        annotations: Sequence[tuple[str, str]],
        *,
        takeoff_ownership: Sequence[PlanTakeoffOwnership] = (),
    ) -> None: ...
