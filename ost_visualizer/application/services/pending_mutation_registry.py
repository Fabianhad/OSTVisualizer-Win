from __future__ import annotations

import threading
from dataclasses import replace

from ..dtos.collaboration_dtos import (
    PendingMutation,
    PendingMutationState,
    QueuedMutationRequest,
)
from ..errors import (
    invalid_pending_mutation_transition,
    pending_mutation_already_uses_this_operation,
    pending_mutation_is_no_longer_registered,
)

_ALLOWED_TRANSITIONS = {
    PendingMutationState.QUEUED: frozenset(
        {
            PendingMutationState.EXECUTING,
            PendingMutationState.RECOVERING,
        }
    ),
    PendingMutationState.EXECUTING: frozenset(
        {
            PendingMutationState.PROJECTING,
            PendingMutationState.RECOVERING,
            PendingMutationState.UNCERTAIN,
        }
    ),
    PendingMutationState.PROJECTING: frozenset(
        {
            PendingMutationState.RECOVERING,
            PendingMutationState.UNCERTAIN,
        }
    ),
    PendingMutationState.RECOVERING: frozenset(
        {
            PendingMutationState.PROJECTING,
            PendingMutationState.UNCERTAIN,
        }
    ),
    PendingMutationState.UNCERTAIN: frozenset(
        {
            PendingMutationState.RECOVERING,
            PendingMutationState.PROJECTING,
        }
    ),
}


class PendingMutationRegistry:
    def __init__(self) -> None:
        self._mutations: dict[str, PendingMutation] = {}
        self._lock = threading.Lock()

    def begin(
        self,
        request: QueuedMutationRequest,
        *,
        runtime_generation: int = 0,
    ) -> PendingMutation:
        pending = PendingMutation(
            request=request,
            runtime_generation=runtime_generation,
        )
        with self._lock:
            if request.operation_id in self._mutations:
                raise pending_mutation_already_uses_this_operation()
            self._mutations[request.operation_id] = pending
        return pending

    def transition(
        self,
        operation_id: str,
        state: PendingMutationState,
        *,
        runtime_generation: int | None = None,
        message: str | None = None,
    ) -> PendingMutation:
        with self._lock:
            pending = self._mutations.get(operation_id)
            if pending is None:
                raise pending_mutation_is_no_longer_registered()
            if (
                state != pending.state
                and state not in _ALLOWED_TRANSITIONS[pending.state]
            ):
                raise invalid_pending_mutation_transition(
                    pending.state.value, state.value
                )
            pending = replace(
                pending,
                state=state,
                runtime_generation=(
                    pending.runtime_generation
                    if runtime_generation is None
                    else runtime_generation
                ),
                message=pending.message if message is None else message,
            )
            self._mutations[operation_id] = pending
            return pending

    def finish(self, operation_id: str) -> PendingMutation | None:
        with self._lock:
            return self._mutations.pop(operation_id, None)

    def get(self, operation_id: str) -> PendingMutation | None:
        with self._lock:
            return self._mutations.get(operation_id)

    def for_database(self, database_id: str) -> tuple[PendingMutation, ...]:
        with self._lock:
            return tuple(
                pending
                for pending in self._mutations.values()
                if pending.request.database_id == database_id
            )
