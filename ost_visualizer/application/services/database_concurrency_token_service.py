from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

from ..dtos.collaboration_dtos import (
    ConcurrencyToken,
    DatabaseChange,
    ExpectedResourceVersion,
    ResourceRef,
)

if TYPE_CHECKING:
    from ..interfaces.i_entity_version_reader import IEntityVersionReader
    from .local_draft_registry import LocalDraftRegistry

_OWN_SAVES_REMEMBERED = 10_000


class DatabaseConcurrencyTokenService:
    def __init__(
        self, reader: IEntityVersionReader, drafts: LocalDraftRegistry
    ) -> None:
        self._reader = reader
        self._drafts = drafts
        self._tokens: dict[tuple[str, ResourceRef], ConcurrencyToken] = {}
        self._loaded_bids: set[tuple[str, int]] = set()
        self._own_saves: dict[
            tuple[str, ResourceRef, ConcurrencyToken], ConcurrencyToken
        ] = {}
        self._unanswered_checks: dict[
            tuple[str, str], tuple[ExpectedResourceVersion, ...]
        ] = {}
        self._lock = threading.Lock()
        self._mutation_locks: WeakValueDictionary[str, threading.RLock] = (
            WeakValueDictionary()
        )
        self._mutation_locks_guard = threading.Lock()

    @contextmanager
    def mutation_scope(self, database_id: str):
        with self._mutation_locks_guard:
            mutation_lock = self._mutation_locks.get(database_id)
            if mutation_lock is None:
                mutation_lock = threading.RLock()
                self._mutation_locks[database_id] = mutation_lock
        with mutation_lock:
            yield

    def load_database(
        self, database_id: str, *, with_loaded_bids: bool = False
    ) -> None:
        with self.mutation_scope(database_id):
            bid_uids = self.loaded_bid_uids(database_id) if with_loaded_bids else ()
            loaded = dict(self._reader.read_database_versions(database_id))
            for bid_uid in bid_uids:
                loaded.update(self._reader.read_bid_versions(database_id, str(bid_uid)))
            with self._lock:
                stale = [key for key in self._tokens if key[0] == database_id]
                for key in stale:
                    del self._tokens[key]
                self._loaded_bids = {
                    key for key in self._loaded_bids if key[0] != database_id
                } | {(database_id, bid_uid) for bid_uid in bid_uids}
                for resource, token in loaded.items():
                    self._tokens[(database_id, resource)] = token

    def versions(self, database_id: str) -> dict[ResourceRef, ConcurrencyToken]:
        with self._lock:
            return {
                resource: token
                for (owner, resource), token in self._tokens.items()
                if owner == database_id
            }

    def loaded_bid_uids(self, database_id: str) -> tuple[int, ...]:
        with self._lock:
            return tuple(
                sorted(
                    bid_uid
                    for owner, bid_uid in self._loaded_bids
                    if owner == database_id
                )
            )

    def load_bid(
        self, database_id: str, bid_uid: str
    ) -> tuple[tuple[ResourceRef, ConcurrencyToken], ...]:

        with self.mutation_scope(database_id):
            loaded = self._reader.read_bid_versions(database_id, bid_uid)
            parsed_bid_uid = int(bid_uid)
            with self._lock:
                stale = [
                    key
                    for key in self._tokens
                    if key[0] == database_id and key[1].bid_uid == parsed_bid_uid
                ]
                for key in stale:
                    del self._tokens[key]
                for resource, token in loaded.items():
                    self._tokens[(database_id, resource)] = token
                self._loaded_bids.add((database_id, parsed_bid_uid))
                return tuple(loaded.items())

    def bid_versions_are_current(
        self,
        database_id: str,
        bid_uid: str,
        versions: tuple[tuple[ResourceRef, ConcurrencyToken], ...],
    ) -> bool:
        parsed_bid_uid = int(bid_uid)
        with self._lock:
            current = {
                resource: token
                for (owner, resource), token in self._tokens.items()
                if owner == database_id and resource.bid_uid == parsed_bid_uid
            }
            return (
                database_id,
                parsed_bid_uid,
            ) in self._loaded_bids and current == dict(versions)

    def ensure_resources_loaded(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> None:
        bid_uids = sorted(
            {int(resource.bid_uid) for resource in resources if resource.bid_uid}
        )
        with self._lock:
            missing = [
                bid_uid
                for bid_uid in bid_uids
                if (database_id, bid_uid) not in self._loaded_bids
            ]
        for bid_uid in missing:
            self.load_bid(database_id, str(bid_uid))

    def expected_versions(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[ExpectedResourceVersion, ...]:
        with self._lock:
            return tuple(
                ExpectedResourceVersion(
                    resource,
                    self._drafts.base_token(database_id, resource)
                    or self._tokens[(database_id, resource)],
                )
                for resource in resources
                if (database_id, resource) in self._tokens
            )

    def apply_result(
        self,
        database_id: str,
        resulting_versions: dict[ResourceRef, ConcurrencyToken],
    ) -> None:
        with self._lock:
            for resource, token in resulting_versions.items():
                self._tokens[(database_id, resource)] = token
        self._drafts.apply_local_versions(database_id, resulting_versions)

    def record_own_save(
        self,
        database_id: str,
        checked: tuple[ExpectedResourceVersion, ...],
        resulting_versions: dict[ResourceRef, ConcurrencyToken],
    ) -> None:
        with self._lock:
            for item in checked:
                saved = resulting_versions.get(item.resource)
                if saved is not None:
                    self._own_saves[(database_id, item.resource, item.expected)] = saved
            while len(self._own_saves) > _OWN_SAVES_REMEMBERED:
                del self._own_saves[next(iter(self._own_saves))]

    def keep_unanswered_checks(
        self,
        database_id: str,
        operation_id: str,
        checked: tuple[ExpectedResourceVersion, ...],
    ) -> None:
        with self._lock:
            self._unanswered_checks[(database_id, operation_id)] = checked

    def unanswered_checks(
        self, database_id: str, operation_id: str
    ) -> tuple[ExpectedResourceVersion, ...]:
        with self._lock:
            return self._unanswered_checks.get((database_id, operation_id), ())

    def forget_unanswered_checks(self, database_id: str, operation_id: str) -> None:
        with self._lock:
            self._unanswered_checks.pop((database_id, operation_id), None)

    def after_own_saves(
        self, database_id: str, versions: tuple[ExpectedResourceVersion, ...]
    ) -> tuple[ExpectedResourceVersion, ...]:
        followed = []
        with self._lock:
            for item in versions:
                token = item.expected
                passed = set()
                while token is not None and token not in passed:
                    passed.add(token)
                    latest = token
                    token = self._own_saves.get((database_id, item.resource, token))
                followed.append(ExpectedResourceVersion(item.resource, latest))
        return tuple(followed)

    def forget_own_saves(self, database_id: str) -> None:
        with self._lock:
            self._own_saves = {
                key: saved
                for key, saved in self._own_saves.items()
                if key[0] != database_id
            }

    def apply_remote_changes(
        self, database_id: str, changes: tuple[DatabaseChange, ...]
    ) -> None:
        with self.mutation_scope(database_id), self._lock:
            for change in changes:
                if change.resulting_version is not None:
                    key = (database_id, change.resource)
                    self._tokens[key] = change.resulting_version

    def read_server_tokens(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[tuple[ResourceRef, ConcurrencyToken], ...]:
        if not resources:
            return ()
        server = self._reader.read_resource_versions(database_id, resources)
        return tuple(
            (resource, server[resource]) for resource in resources if resource in server
        )

    def read_server_state(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[
        tuple[tuple[ResourceRef, ConcurrencyToken], ...], frozenset[ResourceRef]
    ]:
        if not resources:
            return (), frozenset()
        server, deleted = self._reader.read_resource_states(database_id, resources)
        return (
            tuple(
                (resource, server[resource])
                for resource in resources
                if resource in server
            ),
            frozenset(resource for resource in resources if resource in deleted),
        )

    def adopt_server_tokens(
        self,
        database_id: str,
        tokens: tuple[tuple[ResourceRef, ConcurrencyToken], ...],
    ) -> None:
        with self.mutation_scope(database_id), self._lock:
            for resource, token in tokens:
                self._tokens[(database_id, resource)] = token

    def tokens_for_resources(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[tuple[ResourceRef, ConcurrencyToken], ...]:
        with self._lock:
            return tuple(
                (resource, self._tokens[(database_id, resource)])
                for resource in resources
                if (database_id, resource) in self._tokens
            )

    def clear_database(self, database_id: str) -> None:
        self.forget_own_saves(database_id)
        with self.mutation_scope(database_id), self._lock:
            stale = [key for key in self._tokens if key[0] == database_id]
            for key in stale:
                del self._tokens[key]
            self._loaded_bids = {
                key for key in self._loaded_bids if key[0] != database_id
            }
            self._unanswered_checks = {
                key: checked
                for key, checked in self._unanswered_checks.items()
                if key[0] != database_id
            }
