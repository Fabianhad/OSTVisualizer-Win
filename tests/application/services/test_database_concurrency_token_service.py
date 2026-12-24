import threading
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from ost_visualizer.application.dtos.collaboration_dtos import (
    ConcurrencyToken,
    ExpectedResourceVersion,
    ResourceLock,
    ResourceRef,
)
from ost_visualizer.application.dtos.local_draft_dtos import (
    LocalDraftConflict,
    LocalDraftState,
)
from ost_visualizer.application.services import (
    database_concurrency_token_service as service_module,
)
from ost_visualizer.application.services.database_concurrency_token_service import (
    DatabaseConcurrencyTokenService,
)
from ost_visualizer.application.services.local_draft_registry import LocalDraftRegistry
from tests.helpers.lock_guard import guard_mapping, guard_set
from tests.helpers.sql.collaboration import _change

_BOTH_GUARD_EXITS = 2


class _VersionReader:
    """Database-scoped version snapshots; failures occur before returning a snapshot."""

    def __init__(self, databases):
        self.databases = {
            database: dict(versions) for database, versions in databases.items()
        }
        self.calls = []
        self.failure = None
        self.deleted = set()

    def _read(self, database_id, bid_uid):
        self.calls.append((database_id, bid_uid))
        if self.failure is not None:
            raise self.failure
        return {
            resource: token
            for resource, token in self.databases[database_id].items()
            if resource.bid_uid == bid_uid
        }

    def read_database_versions(self, database_id):
        return self._read(database_id, None)

    def read_bid_versions(self, database_id, bid_uid):
        return self._read(database_id, int(bid_uid))

    def read_resource_versions(self, database_id, resources):
        self.calls.append((database_id, tuple(resources)))
        if self.failure is not None:
            raise self.failure
        return {
            resource: token
            for resource, token in self.databases[database_id].items()
            if resource in resources
        }

    def read_resource_states(self, database_id, resources):
        versions = self.read_resource_versions(database_id, resources)
        return versions, frozenset(self.deleted)


class DatabaseConcurrencyTokenServiceCollaborationTests(unittest.TestCase):
    def setUp(self):
        self.resource = ResourceRef("condition", "42", 8)
        self.initial = ConcurrencyToken((1).to_bytes(8, "big"))
        self.current = ConcurrencyToken((2).to_bytes(8, "big"))
        self.reader = _VersionReader({"database": {self.resource: self.initial}})
        self.drafts = LocalDraftRegistry()
        self.tokens = DatabaseConcurrencyTokenService(self.reader, self.drafts)

    def begin_draft(self, database="database"):
        draft = self.drafts.begin(
            draft_type="condition",
            database_id=database,
            bid_uid=8,
            page_uid=None,
            owning_surface="test",
            affected_resources=(self.resource,),
            base_tokens=self.tokens.tokens_for_resources(database, (self.resource,)),
        )
        self.drafts.activate(
            draft.draft_id,
            (ResourceLock(database, self.resource, "owned-token"),),
            runtime_generation=1,
        )
        return self.drafts.get(draft.draft_id)

    def test_the_versions_of_a_database_are_a_copy_of_its_own_ones(self):
        self.reader.databases["other"] = {self.resource: self.current}
        for database in ("database", "other"):
            self.tokens.load_database(database)
            self.tokens.load_bid(database, "8")
        versions = self.tokens.versions("database")
        self.assertEqual(versions, {self.resource: self.initial})
        versions.clear()
        self.assertEqual(
            self.tokens.versions("database"), {self.resource: self.initial}
        )
        self.assertEqual(self.tokens.versions("missing"), {})

    def test_the_server_state_names_the_requested_items_marked_deleted(self):
        """2026-12-21 (Phase G): the lock grant reads the requested items'
        versions and which of them are deleted in one keyed read, in request
        order; a deleted item outside the request is not reported."""
        deleted = ResourceRef("condition", "43", 8)
        elsewhere = ResourceRef("condition", "44", 8)
        self.reader.databases["database"][deleted] = self.current
        self.reader.deleted = {deleted, elsewhere}
        self.assertEqual(
            self.tokens.read_server_state("database", (deleted, self.resource)),
            (
                ((deleted, self.current), (self.resource, self.initial)),
                frozenset({deleted}),
            ),
        )
        self.assertEqual(self.reader.calls, [("database", (deleted, self.resource))])
        self.assertEqual(
            self.tokens.read_server_state("database", ()), ((), frozenset())
        )
        self.assertEqual(len(self.reader.calls), 1)

    def test_an_item_without_a_version_row_is_left_out_of_the_server_state(self):
        missing = ResourceRef("condition", "43", 8)
        self.assertEqual(
            self.tokens.read_server_state("database", (missing, self.resource)),
            (((self.resource, self.initial),), frozenset()),
        )

    def test_reloading_one_database_keeps_the_versions_of_another(self):
        self.reader.databases["other"] = {self.resource: self.initial}
        self.tokens.load_bid("database", "8")
        self.tokens.load_bid("other", "8")
        self.tokens.load_database("database")
        self.assertEqual(
            self.tokens.tokens_for_resources("other", (self.resource,)),
            ((self.resource, self.initial),),
        )
        self.assertEqual(
            self.tokens.expected_versions("other", (self.resource,)),
            (ExpectedResourceVersion(self.resource, self.initial),),
        )

    def test_loaded_bids_are_listed_in_order_for_their_database_only(self):
        self.reader.databases["other"] = {}
        self.assertEqual(self.tokens.loaded_bid_uids("database"), ())
        self.tokens.load_bid("database", "10")
        self.tokens.load_bid("database", "9")
        self.tokens.load_bid("database", "8")
        self.tokens.load_bid("other", "7")
        self.assertEqual(self.tokens.loaded_bid_uids("database"), (8, 9, 10))
        self.tokens.load_database("database")
        self.assertEqual(self.tokens.loaded_bid_uids("database"), ())
        self.assertEqual(self.tokens.loaded_bid_uids("other"), (7,))

    def test_server_tokens_are_read_for_the_requested_items_only(self):
        """2026-12-18: a lock grant compares the server's version of the
        locked items with the cached one, without reading the whole bid."""
        other = ResourceRef("condition", "43", 8)
        missing = ResourceRef("condition", "44", 8)
        self.reader.databases["database"][other] = self.initial
        self.tokens.load_bid("database", "8")
        self.reader.databases["database"][self.resource] = self.current
        self.reader.calls.clear()
        self.assertEqual(
            self.tokens.read_server_tokens("database", (self.resource, missing)),
            ((self.resource, self.current),),
        )
        self.assertEqual(self.reader.calls, [("database", (self.resource, missing))])
        self.assertEqual(
            self.tokens.tokens_for_resources("database", (self.resource, other)),
            ((self.resource, self.initial), (other, self.initial)),
        )
        self.assertEqual(self.tokens.read_server_tokens("database", ()), ())
        self.assertEqual(len(self.reader.calls), 1)
        self.reader.read_resource_versions = lambda _database, _resources: {
            self.resource: self.current,
            other: self.initial,
        }
        self.assertEqual(
            self.tokens.read_server_tokens("database", (self.resource,)),
            ((self.resource, self.current),),
        )

    def test_adopted_server_tokens_replace_only_those_cached_tokens(self):
        other = ResourceRef("condition", "43", 8)
        self.reader.databases["database"][other] = self.initial
        self.tokens.load_bid("database", "8")
        draft = self.begin_draft()
        self.tokens.adopt_server_tokens("database", ((self.resource, self.current),))
        self.assertEqual(
            self.tokens.tokens_for_resources("database", (self.resource, other)),
            ((self.resource, self.current), (other, self.initial)),
        )
        self.assertEqual(
            self.drafts.get(draft.draft_id).base_tokens,
            ((self.resource, self.initial),),
        )
        self.assertEqual(
            self.tokens.tokens_for_resources("other", (self.resource,)), ()
        )

    def test_remote_change_during_local_edit_returns_conflict(self):
        self.tokens.load_bid("database", "8")
        draft = self.begin_draft()
        changes = (_change("database", self.resource, 2),)
        self.tokens.apply_remote_changes("database", changes)
        conflicts = self.drafts.conflicts_for_changes("database", changes)
        self.assertEqual(
            conflicts,
            (LocalDraftConflict(draft.draft_id, self.resource, "condition", "test"),),
        )
        self.assertEqual(
            self.drafts.get(draft.draft_id).state, LocalDraftState.CONFLICTED
        )
        self.assertEqual(
            self.tokens.tokens_for_resources("database", (self.resource,)),
            ((self.resource, self.current),),
        )
        self.assertEqual(
            self.tokens.expected_versions("database", (self.resource,)),
            (ExpectedResourceVersion(self.resource, self.initial),),
        )

    def test_authoritative_reload_uses_current_token_after_drafts_are_cancelled(self):
        self.tokens.load_bid("database", "8")
        draft = self.begin_draft()
        self.reader.databases["database"][self.resource] = self.current
        self.tokens.load_bid("database", "8")
        self.assertEqual(
            self.tokens.tokens_for_resources("database", (self.resource,)),
            ((self.resource, self.current),),
        )
        self.assertEqual(
            self.tokens.expected_versions("database", (self.resource,)),
            (ExpectedResourceVersion(self.resource, self.initial),),
        )
        self.drafts.finish(draft.draft_id)
        self.assertIsNone(self.drafts.get(draft.draft_id))
        self.assertEqual(
            self.tokens.expected_versions("database", (self.resource,)),
            (ExpectedResourceVersion(self.resource, self.current),),
        )

    def test_new_session_reloads_bid_tokens_before_the_next_edit(self):
        self.tokens.load_bid("database", "8")
        self.reader.databases["database"][self.resource] = self.current
        self.tokens.load_database("database")
        self.assertEqual(
            self.tokens.tokens_for_resources("database", (self.resource,)), ()
        )
        self.tokens.ensure_resources_loaded("database", (self.resource,))
        self.assertEqual(
            self.reader.calls,
            [
                ("database", 8),
                ("database", None),
                ("database", 8),
            ],
        )
        self.assertEqual(
            self.tokens.expected_versions("database", (self.resource,)),
            (ExpectedResourceVersion(self.resource, self.current),),
        )

    def test_successful_local_save_advances_active_draft_base_token(self):
        self.reader.databases["other"] = {self.resource: self.initial}
        for database in ("database", "other"):
            self.tokens.load_bid(database, "8")
        draft = self.begin_draft()
        other_draft = self.begin_draft("other")
        versions = {self.resource: self.current}
        self.tokens.apply_result("database", versions)
        self.assertEqual(versions, {self.resource: self.current})
        self.assertEqual(
            self.drafts.get(draft.draft_id).base_tokens,
            ((self.resource, self.current),),
        )
        self.assertIs(self.drafts.get(other_draft.draft_id), other_draft)
        self.assertEqual(
            self.tokens.tokens_for_resources("database", (self.resource,)),
            ((self.resource, self.current),),
        )
        self.assertEqual(
            self.tokens.expected_versions("database", (self.resource,)),
            (ExpectedResourceVersion(self.resource, self.current),),
        )
        self.assertEqual(
            self.tokens.expected_versions("other", (self.resource,)),
            (ExpectedResourceVersion(self.resource, self.initial),),
        )

    def test_bid_reload_replaces_exact_snapshot_without_touching_sibling_scopes(self):
        sibling = ResourceRef("condition", "99", 9)
        global_resource = ResourceRef("database", "database")
        self.reader.databases["database"].update(
            {
                sibling: self.initial,
                global_resource: self.initial,
            }
        )
        self.reader.databases["other"] = {self.resource: self.initial}
        self.tokens.load_database("database")
        self.tokens.load_bid("database", "8")
        self.tokens.load_bid("database", "9")
        self.tokens.load_bid("other", "8")
        replacement = ResourceRef("condition", "43", 8)
        del self.reader.databases["database"][self.resource]
        self.reader.databases["database"][replacement] = self.current
        loaded = self.tokens.load_bid("database", "8")
        self.assertEqual(loaded, ((replacement, self.current),))
        self.assertEqual(
            self.tokens.tokens_for_resources(
                "database", (self.resource, replacement, sibling, global_resource)
            ),
            (
                (replacement, self.current),
                (sibling, self.initial),
                (global_resource, self.initial),
            ),
        )
        self.assertEqual(
            self.tokens.tokens_for_resources("other", (self.resource,)),
            ((self.resource, self.initial),),
        )
        self.assertEqual(
            self.tokens.expected_versions("database", (self.resource,)), ()
        )

    def test_failed_reads_preserve_tokens_and_loaded_marker_until_successful_retry(
        self,
    ):
        before = self.tokens.load_bid("database", "8")
        self.reader.databases["database"][self.resource] = self.current
        for scope in ("bid", "database"):
            with self.subTest(scope=scope):
                self.reader.failure = OSError("version read failed")
                with self.assertRaisesRegex(OSError, "version read failed"):
                    if scope == "bid":
                        self.tokens.load_bid("database", "8")
                    else:
                        self.tokens.load_database("database")
                self.assertTrue(
                    self.tokens.bid_versions_are_current("database", "8", before)
                )
                calls = list(self.reader.calls)
                self.tokens.ensure_resources_loaded("database", (self.resource,))
                self.assertEqual(self.reader.calls, calls)
                self.assertEqual(
                    self.tokens.tokens_for_resources("database", (self.resource,)),
                    before,
                )
        self.reader.failure = None
        self.assertEqual(
            self.tokens.load_bid("database", "8"), ((self.resource, self.current),)
        )
        self.assertFalse(self.tokens.bid_versions_are_current("database", "8", before))

    def test_ensure_and_clear_are_database_scoped_and_read_each_missing_bid_once(self):
        sibling = ResourceRef("condition", "99", 9)
        global_resource = ResourceRef("database", "database")
        self.reader.databases["database"][sibling] = self.initial
        self.reader.databases["other"] = {self.resource: self.current}
        requested = (sibling, self.resource, self.resource, global_resource)
        self.tokens.ensure_resources_loaded("database", ())
        self.tokens.ensure_resources_loaded("database", requested)
        self.tokens.ensure_resources_loaded("database", requested)
        self.tokens.ensure_resources_loaded("other", (self.resource,))
        self.assertEqual(
            self.reader.calls, [("database", 8), ("database", 9), ("other", 8)]
        )
        self.tokens.clear_database("database")
        self.tokens.clear_database("database")
        self.assertEqual(self.tokens.tokens_for_resources("database", requested), ())
        self.assertEqual(
            self.tokens.tokens_for_resources("other", (self.resource,)),
            ((self.resource, self.current),),
        )
        self.tokens.ensure_resources_loaded("other", (self.resource,))
        self.tokens.ensure_resources_loaded("database", requested)
        self.assertEqual(
            self.reader.calls,
            [
                ("database", 8),
                ("database", 9),
                ("other", 8),
                ("database", 8),
                ("database", 9),
            ],
        )

    def test_bid_snapshot_requires_loaded_owner_and_exact_resource_versions(self):
        self.assertFalse(self.tokens.bid_versions_are_current("database", "8", ()))
        snapshot = self.tokens.load_bid("database", "8")
        self.assertTrue(self.tokens.bid_versions_are_current("database", "8", snapshot))
        self.assertFalse(self.tokens.bid_versions_are_current("other", "8", snapshot))
        self.assertFalse(
            self.tokens.bid_versions_are_current("database", "9", snapshot)
        )
        self.assertFalse(self.tokens.bid_versions_are_current("database", "8", ()))
        change = _change("database", self.resource, 2)
        self.tokens.apply_remote_changes(
            "database", (replace(change, resulting_version=None),)
        )
        self.assertTrue(self.tokens.bid_versions_are_current("database", "8", snapshot))
        self.tokens.apply_remote_changes("database", (change,))
        self.assertFalse(
            self.tokens.bid_versions_are_current("database", "8", snapshot)
        )
        current = ((self.resource, self.current),)
        self.assertTrue(self.tokens.bid_versions_are_current("database", "8", current))
        self.reader.databases["database"].clear()
        self.assertEqual(self.tokens.load_bid("database", "8"), ())
        self.assertTrue(self.tokens.bid_versions_are_current("database", "8", ()))


class DatabaseConcurrencyTokenScopeTests(unittest.TestCase):
    def setUp(self):
        self.resource = ResourceRef("condition", "42", 8)
        self.initial = ConcurrencyToken((1).to_bytes(8, "big"))
        self.current = ConcurrencyToken((2).to_bytes(8, "big"))
        self.reader = _VersionReader({"database": {self.resource: self.initial}})
        self.drafts = LocalDraftRegistry()
        self.tokens = DatabaseConcurrencyTokenService(self.reader, self.drafts)

    def test_bid_snapshot_check_ignores_other_databases_and_other_bids(self):
        sibling = ResourceRef("condition", "99", 9)
        self.reader.databases["database"][sibling] = self.initial
        self.reader.databases["other"] = {self.resource: self.current}
        snapshot = self.tokens.load_bid("database", "8")
        self.tokens.load_bid("database", "9")
        self.tokens.load_bid("other", "8")
        self.assertEqual(snapshot, ((self.resource, self.initial),))
        self.assertTrue(self.tokens.bid_versions_are_current("database", "8", snapshot))
        self.assertTrue(
            self.tokens.bid_versions_are_current(
                "database", "9", ((sibling, self.initial),)
            )
        )
        self.assertTrue(
            self.tokens.bid_versions_are_current(
                "other", "8", ((self.resource, self.current),)
            )
        )
        self.assertFalse(
            self.tokens.bid_versions_are_current(
                "database", "8", ((self.resource, self.current),)
            )
        )

    def test_scoped_operations_hold_the_database_scope_around_their_reads(self):
        trace = []

        @contextmanager
        def scope(database_id):
            trace.append(("enter", database_id))
            try:
                yield
            finally:
                trace.append(("exit", database_id))

        self.tokens.mutation_scope = scope
        original_read = self.reader._read

        def traced_read(database_id, bid_uid):
            trace.append(("read", database_id, bid_uid))
            return original_read(database_id, bid_uid)

        self.reader._read = traced_read
        self.tokens.load_database("database")
        self.tokens.load_bid("database", "8")
        self.assertEqual(
            trace,
            [
                ("enter", "database"),
                ("read", "database", None),
                ("exit", "database"),
                ("enter", "database"),
                ("read", "database", 8),
                ("exit", "database"),
            ],
        )
        del trace[:]
        self.tokens.apply_remote_changes(
            "database", (_change("database", self.resource, 2),)
        )
        self.assertEqual(trace, [("enter", "database"), ("exit", "database")])
        del trace[:]
        self.tokens.adopt_server_tokens("database", ((self.resource, self.current),))
        self.assertEqual(trace, [("enter", "database"), ("exit", "database")])
        del trace[:]
        self.tokens.clear_database("database")
        self.assertEqual(trace, [("enter", "database"), ("exit", "database")])

    def test_database_scope_excludes_other_threads_for_the_same_database_only(self):
        entered = threading.Event()
        release = threading.Event()

        def holder():
            with self.tokens.mutation_scope("database"):
                entered.set()
                release.wait(10.0)

        thread = threading.Thread(target=holder)
        thread.start()
        self.addCleanup(thread.join, 10.0)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(10.0))
        lock = self.tokens._mutation_locks.get("database")
        self.assertIsNotNone(lock)
        free = lock.acquire(blocking=False)
        if free:
            lock.release()
        self.assertFalse(free)
        second_passed_guard = threading.Event()
        real_guard = self.tokens._mutation_locks_guard
        guard_exits = []

        class CountingGuard:
            def __enter__(self):
                real_guard.acquire()

            def __exit__(self, *exc_info):
                real_guard.release()
                guard_exits.append(1)
                if len(guard_exits) >= _BOTH_GUARD_EXITS:
                    second_passed_guard.set()

        self.tokens._mutation_locks_guard = CountingGuard()
        guard_exits.append(1)
        second_entered = threading.Event()

        def second_same_database():
            with self.tokens.mutation_scope("database"):
                second_entered.set()

        second = threading.Thread(target=second_same_database, daemon=True)
        second.start()
        self.addCleanup(second.join, 10.0)
        self.assertTrue(second_passed_guard.wait(10.0))
        self.assertIs(self.tokens._mutation_locks.get("database"), lock)
        self.assertEqual(len(guard_exits), 2)
        other_entered = threading.Event()

        def other_database():
            with self.tokens.mutation_scope("other"):
                other_entered.set()

        other = threading.Thread(target=other_database)
        other.start()
        other.join(10.0)
        self.assertFalse(other.is_alive())
        self.assertTrue(other_entered.is_set())
        release.set()
        thread.join(10.0)
        self.assertFalse(thread.is_alive())
        second.join(10.0)
        self.assertTrue(second_entered.is_set())
        with self.tokens.mutation_scope("database"):
            pass

    def test_database_scope_is_reentrant_for_nested_loads_on_one_thread(self):
        loaded = []

        def nested():
            with self.tokens.mutation_scope("database"):
                with self.tokens.mutation_scope("database"):
                    loaded.append(self.tokens.load_bid("database", "8"))
                self.tokens.ensure_resources_loaded("database", (self.resource,))

        worker = threading.Thread(target=nested, daemon=True)
        worker.start()
        worker.join(10.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(loaded, [((self.resource, self.initial),)])
        self.assertEqual(self.reader.calls, [("database", 8)])

    def test_every_state_access_happens_under_the_state_lock(self):
        tokens = self.tokens

        def guard():
            tokens._loaded_bids = guard_set(tokens._lock, tokens._loaded_bids)

        tokens._tokens = guard_mapping(tokens._lock, tokens._tokens)
        guard()
        self.reader.databases["other"] = {self.resource: self.initial}
        tokens.load_database("database")
        guard()
        snapshot = tokens.load_bid("database", "8")
        tokens.bid_versions_are_current("database", "8", snapshot)
        tokens.ensure_resources_loaded("database", (self.resource,))
        tokens.ensure_resources_loaded("other", (self.resource,))
        tokens.expected_versions("database", (self.resource,))
        tokens.tokens_for_resources("database", (self.resource,))
        tokens.apply_result("database", {self.resource: self.current})
        tokens.apply_remote_changes(
            "database", (_change("database", self.resource, 3),)
        )
        tokens.adopt_server_tokens("database", ((self.resource, self.current),))
        tokens._own_saves = guard_mapping(tokens._lock, tokens._own_saves)
        expected = (ExpectedResourceVersion(self.resource, self.initial),)
        tokens.record_own_save("database", expected, {self.resource: self.current})
        tokens.after_own_saves("database", expected)
        tokens.forget_own_saves("other")
        self.assertEqual(tokens.loaded_bid_uids("database"), (8,))
        with self.assertRaisesRegex(AssertionError, "without the lock"):
            tokens._tokens.get(("other", self.resource))
        with self.assertRaisesRegex(AssertionError, "without the lock"):
            _ = ("other", 8) in tokens._loaded_bids
        tokens.clear_database("database")
        self.assertEqual(tokens.tokens_for_resources("database", (self.resource,)), ())
        self.assertEqual(
            tokens.tokens_for_resources("other", (self.resource,)),
            ((self.resource, self.initial),),
        )


def _version(number):
    return ConcurrencyToken(number.to_bytes(8, "big"))


class OwnSavesTests(unittest.TestCase):
    def setUp(self):
        self.tokens = DatabaseConcurrencyTokenService(None, LocalDraftRegistry())
        self.first = ResourceRef("takeoff", "1", 8)
        self.second = ResourceRef("takeoff", "2", 8)

    def save(self, resource, before, after, database_id="database"):
        self.tokens.record_own_save(
            database_id,
            (ExpectedResourceVersion(resource, _version(before)),),
            {resource: _version(after)},
        )

    def followed(self, resource, version, database_id="database"):
        (item,) = self.tokens.after_own_saves(
            database_id, (ExpectedResourceVersion(resource, _version(version)),)
        )
        self.assertEqual(item.resource, resource)
        return int.from_bytes(item.expected.value, "big")

    def test_a_version_moves_along_own_saves_only(self):
        self.save(self.first, 1, 2)
        self.save(self.first, 2, 5)
        self.save(self.first, 7, 8)
        self.assertEqual(
            [self.followed(self.first, version) for version in (1, 2, 5, 6, 7)],
            [5, 5, 5, 6, 8],
        )
        self.assertEqual(self.followed(self.second, 1), 1)
        self.assertEqual(self.followed(self.first, 1, "other"), 1)

    def test_an_item_the_save_did_not_check_is_not_an_own_step(self):
        self.tokens.record_own_save(
            "database",
            (ExpectedResourceVersion(self.first, _version(1)),),
            {self.second: _version(2)},
        )
        self.assertEqual(self.followed(self.first, 1), 1)
        self.assertEqual(self.followed(self.second, 1), 1)

    def test_versions_that_repeat_after_a_restore_do_not_loop(self):
        self.save(self.first, 1, 2)
        self.save(self.first, 2, 1)
        self.assertIn(self.followed(self.first, 1), (1, 2))

    def test_own_saves_are_forgotten_with_their_database(self):
        for forget in (self.tokens.forget_own_saves, self.tokens.clear_database):
            with self.subTest(forget=forget.__name__):
                self.save(self.first, 1, 2)
                self.save(self.first, 1, 2, "other")
                forget("database")
                self.assertEqual(self.followed(self.first, 1), 1)
                self.assertEqual(self.followed(self.first, 1, "other"), 2)

    def test_the_oldest_saves_are_forgotten_beyond_the_limit(self):
        with patch.object(service_module, "_OWN_SAVES_REMEMBERED", 2):
            for version in (1, 3, 5):
                self.save(self.first, version, version + 1)
        self.assertEqual(
            [self.followed(self.first, version) for version in (1, 3, 5)], [1, 4, 6]
        )
