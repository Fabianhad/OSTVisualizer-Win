import threading
import unittest

from ost_visualizer.application.dtos.collaboration_dtos import ResourceRef
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from tests.helpers.lock_guard import guard_mapping, guard_set


class DatabaseSessionRegistryCollaborationTests(unittest.TestCase):
    def test_session_registry_tracks_owned_lock_tokens_and_clears_them(self):
        registry = DatabaseSessionRegistry()
        resource = ResourceRef("condition", "42", 8)
        registry.register("database", "session")
        self.assertEqual(registry.get("database"), "session")
        self.assertEqual(registry.require("database"), "session")
        registry.register_lock("database", resource, "lock-token")
        self.assertEqual(registry.lock_tokens("database", (resource,)), ("lock-token",))
        registry.remove("database", "session")
        self.assertEqual(registry.lock_tokens("database", (resource,)), ())
        self.assertEqual(registry.get("database"), "")
        with self.assertRaisesRegex(RuntimeError, "no active collaboration session"):
            registry.require("database")

    def test_session_registry_uses_sql_lock_identity_without_bid_context(self):
        registry = DatabaseSessionRegistry()
        registered = ResourceRef("condition", "42")
        requested = ResourceRef("condition", "42", 8)
        registry.register("database", "session")
        registry.register_lock("database", registered, "lock-token")
        self.assertEqual(
            registry.lock_tokens("database", (requested,)),
            ("lock-token",),
        )
        registry.remove_lock("database", requested)
        self.assertEqual(registry.lock_tokens("database", (registered,)), ())

    def test_stale_removal_cannot_clear_reopened_session_or_another_database(self):
        registry = DatabaseSessionRegistry()
        resource = ResourceRef("condition", "42", 8)
        registry.register("first", "old-session")
        registry.register_lock("first", resource, "old-token")
        registry.register("second", "other-session")
        registry.register_lock("second", resource, "other-token")
        registry.remove("first", "old-session")
        registry.register("first", "new-session")
        registry.register_lock("first", resource, "new-token")
        registry.remove("first", "old-session")
        self.assertEqual(registry.require("first"), "new-session")
        self.assertEqual(registry.lock_tokens("first", (resource,)), ("new-token",))
        self.assertEqual(registry.require("second"), "other-session")
        self.assertEqual(registry.lock_tokens("second", (resource,)), ("other-token",))
        registry.remove("first")
        registry.remove("first")
        self.assertEqual(registry.get("first"), "")
        self.assertEqual(registry.lock_tokens("first", (resource,)), ())
        self.assertEqual(registry.lock_tokens("second", (resource,)), ("other-token",))

    def test_lock_tokens_deduplicate_in_request_order_and_keep_resource_types_distinct(
        self,
    ):
        registry = DatabaseSessionRegistry()
        first = ResourceRef("condition", "42", 8)
        second = ResourceRef("layer", "42", 8)
        missing = ResourceRef("condition", "43", 8)
        registry.register("database", "session")
        registry.register_lock("database", first, "condition-token")
        registry.register_lock("database", second, "layer-token")
        registry.register("database", "session")
        self.assertEqual(
            registry.lock_tokens("database", (second, first, missing, first)),
            ("layer-token", "condition-token"),
        )
        registry.remove_lock("database", missing)
        registry.remove_lock("database", second)
        self.assertEqual(
            registry.lock_tokens("database", (first, second)), ("condition-token",)
        )

    def test_only_lease_tokens_are_retained_and_every_release_forgets_them(self):
        registry = DatabaseSessionRegistry()
        lease = ResourceRef("takeoff", "7", 8)
        transient = ResourceRef("takeoff", "9", 8)
        registry.register("database", "session")
        registry.register_lock("database", lease, "lease-token", retained=True)
        registry.register_lock("database", transient, "transient-token")
        self.assertEqual(
            registry.lock_tokens("database", (lease, transient)),
            ("lease-token", "transient-token"),
        )
        self.assertEqual(
            registry.retained_lock_tokens("database", (lease, transient)),
            ("lease-token",),
        )
        # a transient lock registered over a lease drops the retained mark
        registry.register_lock("database", lease, "next-token")
        self.assertEqual(registry.retained_lock_tokens("database", (lease,)), ())
        registry.register_lock("database", lease, "lease-token", retained=True)
        registry.remove_lock("database", lease)
        self.assertEqual(registry.retained_lock_tokens("database", (lease,)), ())
        registry.register_lock("database", lease, "lease-token", retained=True)
        registry.remove("database", "session")
        self.assertEqual(registry.retained_lock_tokens("database", (lease,)), ())

    def test_retained_tokens_deduplicate_in_request_order(self):
        registry = DatabaseSessionRegistry()
        first = ResourceRef("takeoff", "7", 8)
        second = ResourceRef("takeoff", "9", 8)
        third = ResourceRef("takeoff", "11", 8)
        registry.register("database", "session")
        registry.register_lock("database", first, "shared-token", retained=True)
        registry.register_lock("database", second, "shared-token", retained=True)
        registry.register_lock("database", third, "own-token", retained=True)
        self.assertEqual(
            registry.retained_lock_tokens("database", (third, first, second, first)),
            ("own-token", "shared-token"),
        )

    def test_a_new_session_replaces_the_registered_one(self):
        registry = DatabaseSessionRegistry()
        registry.register("database", "old-session")
        registry.register("database", "new-session")
        self.assertEqual(registry.require("database"), "new-session")
        registry.remove("database", "old-session")
        self.assertEqual(registry.require("database"), "new-session")

    def test_invalid_registration_does_not_replace_existing_session(self):
        registry = DatabaseSessionRegistry()
        registry.register("database", "session")
        for database, session in (("", "new"), ("database", "")):
            with (
                self.subTest(database=database, session=session),
                self.assertRaisesRegex(ValueError, "IDs are required"),
            ):
                registry.register(database, session)
        self.assertEqual(registry.require("database"), "session")
        self.assertEqual(registry.get("missing"), "")


class DatabaseSessionRegistryConcurrencyTests(unittest.TestCase):
    def test_every_operation_touches_both_tables_only_while_locked(self):
        registry = DatabaseSessionRegistry()
        registry._sessions = guard_mapping(registry._lock, registry._sessions)
        registry._lock_tokens = guard_mapping(registry._lock, registry._lock_tokens)
        registry._retained = guard_set(registry._lock, registry._retained)
        resource = ResourceRef("condition", "42", 8)
        registry.register("database", "session")
        registry.register_lock("database", resource, "token", retained=True)
        self.assertEqual(
            registry.retained_lock_tokens("database", (resource,)), ("token",)
        )
        self.assertEqual(registry.get("database"), "session")
        self.assertEqual(registry.require("database"), "session")
        self.assertEqual(registry.lock_tokens("database", (resource,)), ("token",))
        registry.remove_lock("database", resource)
        registry.register_lock("database", resource, "token")
        registry.remove("database", "other-session")
        self.assertEqual(registry.lock_tokens("database", (resource,)), ("token",))
        registry.remove("database", "session")
        self.assertEqual(registry.get("database"), "")
        self.assertEqual(registry.lock_tokens("database", (resource,)), ())
        with self.assertRaisesRegex(AssertionError, "without the lock"):
            registry._sessions.get("database")
        with self.assertRaisesRegex(AssertionError, "without the lock"):
            registry._lock_tokens.get(("database", resource.lease_identity))
        with self.assertRaisesRegex(AssertionError, "without the lock"):
            _ = ("database", resource.lease_identity) in registry._retained

    def test_racing_registrations_leave_one_session_and_every_lock_token(self):
        registry = DatabaseSessionRegistry()
        racers = 8
        start = threading.Barrier(racers)
        resources = [ResourceRef("takeoff", str(index), 8) for index in range(racers)]

        def race(index):
            start.wait(10.0)
            registry.register("database", f"session-{index}")
            registry.register_lock("database", resources[index], f"token-{index}")

        threads = [
            threading.Thread(target=race, args=(index,)) for index in range(racers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10.0)
            self.assertFalse(thread.is_alive())
        self.assertIn(
            registry.require("database"),
            {f"session-{index}" for index in range(racers)},
        )
        self.assertEqual(
            registry.lock_tokens("database", tuple(resources)),
            tuple(f"token-{index}" for index in range(racers)),
        )
