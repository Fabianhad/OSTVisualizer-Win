from __future__ import annotations

import threading
import uuid
from dataclasses import replace
from typing import TYPE_CHECKING

from ...shared.texts import LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR
from ..dtos.collaboration_dtos import ChangeOperation
from ..dtos.collaboration_resource_catalog import (
    coalesced_resource_type,
    resource_definition,
)
from ..dtos.local_draft_dtos import LocalDraft, LocalDraftConflict, LocalDraftState
from ..errors import local_draft_is_no_longer_active, local_draft_must_affect

if TYPE_CHECKING:
    from ..dtos.collaboration_dtos import (
        ConcurrencyToken,
        DatabaseChange,
        ResourceLock,
        ResourceRef,
    )


_SELECTION_SURFACES = frozenset({"main-plan", "detached-plan"})
_EDITOR_DRAFT_SUFFIX = "_editor"


def _selection_takes_update(draft: LocalDraft, change: DatabaseChange) -> bool:
    return (
        not draft.writes_dependencies
        and draft.owning_surface in _SELECTION_SURFACES
        and change.operation == ChangeOperation.UPDATE
        and any(
            resource.lease_identity == change.resource.lease_identity
            for resource in draft.affected_resources
        )
    )


def _selection_ignores(draft: LocalDraft, change: DatabaseChange) -> bool:
    return (
        not draft.writes_dependencies
        and draft.owning_surface in _SELECTION_SURFACES
        and change.operation == ChangeOperation.UPDATE
        and resource_definition(change.resource.resource_type).collection
    )


def _with_base_token(draft: LocalDraft, change: DatabaseChange) -> LocalDraft:
    if change.resulting_version is None:
        return draft
    base_tokens = dict(draft.base_tokens)
    for resource in draft.affected_resources:
        if resource.lease_identity == change.resource.lease_identity:
            base_tokens[resource] = change.resulting_version
    return replace(
        draft,
        base_tokens=tuple(sorted(base_tokens.items(), key=lambda item: item[0])),
    )


def _change_covers(change: DatabaseChange, resources) -> bool:
    changed = change.resource
    if any(resource.lease_identity == changed.lease_identity for resource in resources):
        return True
    changed_type = coalesced_resource_type(changed.resource_type)
    if (
        resource_definition(changed.resource_type).bid_scoped
        and changed_type == changed.resource_type
        and any(
            coalesced_resource_type(resource.resource_type) == changed.resource_type
            and (changed.bid_uid is None or resource.bid_uid == changed.bid_uid)
            for resource in resources
        )
    ):
        return True
    return any(
        resource_definition(resource.resource_type).bid_scoped
        and coalesced_resource_type(resource.resource_type) == resource.resource_type
        and changed_type == resource.resource_type
        and (resource.bid_uid is None or resource.bid_uid == changed.bid_uid)
        for resource in resources
    )


def _draft_conflicts_with(draft: LocalDraft, change: DatabaseChange) -> bool:
    if _change_covers(change, draft.affected_resources):
        return True
    if draft.writes_dependencies:
        return _change_covers(change, draft.dependency_resources)
    return change.operation == ChangeOperation.DELETE and any(
        resource.lease_identity == change.resource.lease_identity
        for resource in draft.dependency_resources
    )


def new_draft(
    *,
    draft_type: str,
    database_id: str,
    bid_uid: int | None,
    page_uid: int | None,
    owning_surface: str,
    affected_resources: tuple[ResourceRef, ...],
    dependency_resources: tuple[ResourceRef, ...] = (),
    base_tokens: tuple[tuple[ResourceRef, ConcurrencyToken], ...] = (),
    operation_id: str = "",
    writes_dependencies: bool = True,
) -> LocalDraft:
    return LocalDraft(
        draft_id=str(uuid.uuid4()),
        draft_type=draft_type,
        database_id=database_id,
        bid_uid=bid_uid,
        page_uid=page_uid,
        owning_surface=owning_surface,
        affected_resources=tuple(sorted(set(affected_resources))),
        dependency_resources=tuple(sorted(set(dependency_resources))),
        base_tokens=tuple(base_tokens),
        state=LocalDraftState.PENDING,
        operation_id=operation_id or draft_type,
        runtime_generation=0,
        leases=(),
        writes_dependencies=writes_dependencies,
    )


class LocalDraftRegistry:
    def __init__(self) -> None:
        self._drafts: dict[str, LocalDraft] = {}
        self._lock = threading.Lock()

    def begin(
        self,
        *,
        draft_type: str,
        database_id: str,
        bid_uid: int | None,
        page_uid: int | None,
        owning_surface: str,
        affected_resources: tuple[ResourceRef, ...],
        dependency_resources: tuple[ResourceRef, ...] = (),
        base_tokens: tuple[tuple[ResourceRef, ConcurrencyToken], ...] = (),
        operation_id: str = "",
        writes_dependencies: bool = True,
    ) -> LocalDraft:
        return self.add(
            new_draft(
                draft_type=draft_type,
                database_id=database_id,
                bid_uid=bid_uid,
                page_uid=page_uid,
                owning_surface=owning_surface,
                affected_resources=affected_resources,
                dependency_resources=dependency_resources,
                base_tokens=base_tokens,
                operation_id=operation_id,
                writes_dependencies=writes_dependencies,
            )
        )

    def add(
        self,
        draft: LocalDraft,
        *,
        shared_identities: frozenset[tuple[str, str]] = frozenset(),
    ) -> LocalDraft:
        if not draft.affected_resources:
            raise local_draft_must_affect()
        with self._lock:
            overlapping = self._overlapping_draft_locked(
                draft.database_id,
                tuple(
                    resource
                    for resource in draft.affected_resources
                    if resource.lease_identity not in shared_identities
                ),
            )
            if overlapping is not None:
                raise ValueError(
                    LOCAL_DRAFT_REGISTRY_MESSAGE_THIS_ITEM_IS_ALREADY_OPEN_FOR
                )
            self._drafts[draft.draft_id] = draft
        return draft

    def activate(
        self,
        draft_id: str,
        leases: tuple[ResourceLock, ...],
        *,
        runtime_generation: int,
    ) -> None:
        self._set_state(
            draft_id,
            LocalDraftState.ACTIVE,
            leases,
            runtime_generation=runtime_generation,
        )

    def finish(self, draft_id: str) -> None:
        with self._lock:
            self._drafts.pop(draft_id, None)

    def get(self, draft_id: str) -> LocalDraft | None:
        with self._lock:
            return self._drafts.get(draft_id)

    def has_unsaved_editor_drafts(self, database_id: str) -> bool:
        with self._lock:
            return any(
                draft.database_id == database_id
                and draft.draft_type.endswith(_EDITOR_DRAFT_SUFFIX)
                and draft.owning_surface not in _SELECTION_SURFACES
                for draft in self._drafts.values()
            )

    def base_token(
        self, database_id: str, resource: ResourceRef
    ) -> ConcurrencyToken | None:
        with self._lock:
            draft = self._overlapping_draft_locked(database_id, (resource,))
            if draft is None:
                return None
            return next(
                (
                    token
                    for stored_resource, token in draft.base_tokens
                    if stored_resource.lease_identity == resource.lease_identity
                ),
                None,
            )

    def apply_local_versions(
        self,
        database_id: str,
        versions: dict[ResourceRef, ConcurrencyToken],
    ) -> None:
        with self._lock:
            for draft_id, draft in tuple(self._drafts.items()):
                if draft.database_id != database_id:
                    continue
                base_tokens = dict(draft.base_tokens)
                changed = False
                for resource, token in versions.items():
                    matching_resource = next(
                        (
                            affected
                            for affected in draft.affected_resources
                            if affected.lease_identity == resource.lease_identity
                        ),
                        None,
                    )
                    if matching_resource is not None:
                        base_tokens[matching_resource] = token
                        changed = True
                if changed:
                    self._drafts[draft_id] = replace(
                        draft,
                        base_tokens=tuple(
                            sorted(base_tokens.items(), key=lambda item: item[0])
                        ),
                    )

    def set_base_tokens(
        self,
        draft_id: str,
        base_tokens: tuple[tuple[ResourceRef, ConcurrencyToken], ...],
    ) -> None:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise local_draft_is_no_longer_active()
            self._drafts[draft_id] = replace(
                draft,
                base_tokens=tuple(sorted(base_tokens, key=lambda item: item[0])),
            )

    def conflicts_for_changes(
        self, database_id: str, changes: tuple[DatabaseChange, ...]
    ) -> tuple[LocalDraftConflict, ...]:
        conflicts = []
        seen = set()
        with self._lock:
            for change in changes:
                for draft_id, draft in self._drafts.items():
                    if (
                        draft.database_id != database_id
                        or draft.state == LocalDraftState.PENDING
                        or draft_id in seen
                    ):
                        continue
                    if _selection_takes_update(draft, change):
                        self._drafts[draft_id] = _with_base_token(draft, change)
                        continue
                    if _selection_ignores(draft, change):
                        continue
                    if not _draft_conflicts_with(draft, change):
                        continue
                    seen.add(draft_id)
                    self._drafts[draft_id] = replace(
                        draft, state=LocalDraftState.CONFLICTED
                    )
                    conflicts.append(
                        LocalDraftConflict(
                            draft_id=draft_id,
                            changed_resource=change.resource,
                            draft_type=draft.draft_type,
                            owning_surface=draft.owning_surface,
                        )
                    )
        return tuple(conflicts)

    def _set_state(
        self,
        draft_id: str,
        state: LocalDraftState,
        leases: tuple[ResourceLock, ...],
        *,
        runtime_generation: int,
    ) -> None:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise local_draft_is_no_longer_active()
            self._drafts[draft_id] = replace(
                draft,
                state=state,
                leases=leases,
                runtime_generation=runtime_generation,
            )

    def _overlapping_draft_locked(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> LocalDraft | None:
        requested = frozenset(resource.lease_identity for resource in resources)
        return next(
            (
                draft
                for draft in self._drafts.values()
                if draft.database_id == database_id
                and requested.intersection(
                    resource.lease_identity for resource in draft.affected_resources
                )
            ),
            None,
        )
