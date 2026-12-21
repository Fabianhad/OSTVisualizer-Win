from ..dtos.collaboration_dtos import (
    ConflictDependency,
    ResourceRef,
    SynchronizationConflict,
    SynchronizationConflictKind,
)
from ..events.app_events import AppEvents
from ..interfaces.i_event_bus import IEventBus


def conflict_dependency(
    conflict: SynchronizationConflict, own_resources: tuple[ResourceRef, ...]
) -> str:
    if not own_resources or conflict.resource in own_resources:
        return ""
    if conflict.expected is None and conflict.actual is None:
        return ConflictDependency.DELETED.value
    return ConflictDependency.CHANGED.value


def publish_synchronization_conflict(
    event_bus: IEventBus,
    conflict: SynchronizationConflict,
    own_resources: tuple[ResourceRef, ...] = (),
) -> None:
    if conflict.kind == SynchronizationConflictKind.LEASE:
        return
    dependency = conflict_dependency(conflict, own_resources)
    extra = {"dependency": dependency} if dependency else {}
    event_bus.publish(
        AppEvents.SYNCHRONIZATION_CONFLICT,
        database_id=conflict.database_id,
        resource_type=conflict.resource.resource_type,
        resource_id=conflict.resource.resource_id,
        bid_uid=str(conflict.resource.bid_uid or ""),
        message=conflict.reason,
        blocks_database=(conflict.kind == SynchronizationConflictKind.SESSION),
        **extra,
    )
