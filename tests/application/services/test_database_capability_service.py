import unittest

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationStatus,
    LockHolder,
    ResourceRef,
    SynchronizationState,
)
from ost_visualizer.application.interfaces.i_database_catalog import (
    DatabaseCatalogError,
)
from ost_visualizer.application.services.database_capability_service import (
    DatabaseCapabilityService,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from tests.helpers.sql.collaboration import _PermissionProbe


def _access_does_not_require_a_sql() -> AssertionError:
    return AssertionError("Access does not require a SQL permission probe")


def _access_has_an_immediate_local_grant() -> AssertionError:
    return AssertionError("Access has an immediate local grant")


class DatabaseCapabilityServiceCollaborationTests(unittest.TestCase):
    def test_resource_lock_projection_is_targeted_and_bid_delete_sees_children(self):
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="TEST"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        capabilities = DatabaseCapabilityService(descriptors, _PermissionProbe())
        capabilities.mark_connected(descriptor.database_id)
        capabilities.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        locked = ResourceRef("condition", "42", 8)
        capabilities.update_collaboration_resources(
            descriptor.database_id, frozenset({locked})
        )
        self.assertFalse(capabilities.is_editable(descriptor.database_id, locked))
        self.assertTrue(
            capabilities.is_editable(
                descriptor.database_id, ResourceRef("condition", "43", 8)
            )
        )
        self.assertFalse(
            capabilities.is_editable(descriptor.database_id, ResourceRef("bid", "8", 8))
        )
        self.assertTrue(
            capabilities.is_editable(descriptor.database_id, ResourceRef("bid", "9", 9))
        )
        capabilities.update_collaboration_resources(descriptor.database_id, frozenset())
        self.assertTrue(capabilities.is_editable(descriptor.database_id, locked))
        capabilities.update_collaboration_resources(
            descriptor.database_id, frozenset({ResourceRef("bid", "8", 8)})
        )
        self.assertFalse(
            capabilities.is_editable(
                descriptor.database_id, ResourceRef("page", "12", 8)
            )
        )
        self.assertTrue(
            capabilities.is_editable(
                descriptor.database_id, ResourceRef("page", "13", 9)
            )
        )

    def test_capability_check_uses_one_collaboration_status_snapshot(self):
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="TEST"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        locked = ResourceRef("condition", "42", 8)

        class SnapshotChangingCapabilities(DatabaseCapabilityService):
            def __init__(self):
                super().__init__(descriptors, _PermissionProbe())
                self.status_reads = 0

            def collaboration_status(self, database_id):
                self.status_reads += 1
                if self.status_reads == 1:
                    return CollaborationStatus(
                        database_id=database_id,
                        state=SynchronizationState.HEALTHY,
                        locked_resources=frozenset({locked}),
                    )
                return CollaborationStatus(
                    database_id=database_id,
                    state=SynchronizationState.STOPPED,
                )

        capabilities = SnapshotChangingCapabilities()
        capabilities.mark_connected(descriptor.database_id)
        self.assertFalse(capabilities.is_editable(descriptor.database_id, locked))
        self.assertEqual(capabilities.status_reads, 1)

    def test_resource_conflict_is_targeted_and_cleared_by_reconciliation(self):
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="TEST"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        capabilities = DatabaseCapabilityService(descriptors, _PermissionProbe())
        capabilities.mark_connected(descriptor.database_id)
        capabilities.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        conflicted = ResourceRef("condition", "42", 8)
        capabilities.add_collaboration_conflict(descriptor.database_id, conflicted)
        self.assertFalse(capabilities.is_editable(descriptor.database_id, conflicted))
        self.assertTrue(
            capabilities.is_editable(
                descriptor.database_id, ResourceRef("condition", "43", 8)
            )
        )
        capabilities.clear_collaboration_conflicts(descriptor.database_id)
        self.assertTrue(capabilities.is_editable(descriptor.database_id, conflicted))

    def test_state_transitions_preserve_locks_while_conflict_clear_is_targeted(self):
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="TEST"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        capabilities = DatabaseCapabilityService(descriptors, _PermissionProbe())
        capabilities.mark_connected(descriptor.database_id)
        locked = ResourceRef("condition", "42", 8)
        conflicted = ResourceRef("condition", "43", 8)
        capabilities.update_collaboration_resources(
            descriptor.database_id, frozenset({locked})
        )
        capabilities.add_collaboration_conflict(descriptor.database_id, conflicted)
        capabilities.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY, "ready"
        )
        status = capabilities.collaboration_status(descriptor.database_id)
        self.assertEqual(status.locked_resources, frozenset({locked}))
        self.assertEqual(status.conflicted_resources, frozenset({conflicted}))
        capabilities.clear_collaboration_conflicts(descriptor.database_id)
        self.assertFalse(capabilities.is_editable(descriptor.database_id, locked))
        self.assertTrue(capabilities.is_editable(descriptor.database_id, conflicted))
        self.assertEqual(
            capabilities.collaboration_status(descriptor.database_id).message, "ready"
        )
        for state in (
            SynchronizationState.STOPPED,
            SynchronizationState.CONNECTING,
            SynchronizationState.CATCHING_UP,
            SynchronizationState.DISCONNECTED,
            SynchronizationState.CREDENTIAL_REQUIRED,
            SynchronizationState.READ_ONLY,
            SynchronizationState.CONFLICTED,
            SynchronizationState.RECONCILIATION_REQUIRED,
        ):
            with self.subTest(state=state):
                capabilities.set_collaboration_state(descriptor.database_id, state)
                self.assertFalse(capabilities.is_editable(descriptor.database_id))
        capabilities.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertTrue(capabilities.is_editable(descriptor.database_id, conflicted))


class DatabaseCapabilityServiceDatabaseDescriptorTests(unittest.TestCase):
    def test_capability_service_denies_sql_permission_even_when_collaboration_is_healthy(
        self,
    ):
        class _ReadOnlyPermissionProbe:
            def can_edit(self, _database_id):
                return False

        registry = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="Canonical"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        registry.register(descriptor)
        service = DatabaseCapabilityService(registry, _ReadOnlyPermissionProbe())
        self.assertFalse(service.mark_connected(descriptor.database_id))
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertFalse(service.is_editable(descriptor.database_id))

    def test_capability_service_refreshes_immediately_after_reconnect_and_disconnect(
        self,
    ):
        class _PermissionProbe:
            editable = False

            def can_edit(self, _database_id):
                return self.editable

        registry = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="Canonical"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        registry.register(descriptor)
        probe = _PermissionProbe()
        service = DatabaseCapabilityService(registry, probe)
        service.mark_connected(descriptor.database_id)
        self.assertFalse(service.is_editable(descriptor.database_id))
        probe.editable = True
        service.mark_connected(descriptor.database_id)
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertTrue(service.is_editable(descriptor.database_id))
        service.mark_disconnected(descriptor.database_id)
        self.assertFalse(service.is_editable(descriptor.database_id))
        self.assertEqual(
            service.collaboration_status(descriptor.database_id).state,
            SynchronizationState.STOPPED,
        )
        service.mark_connected(descriptor.database_id)
        self.assertFalse(service.is_editable(descriptor.database_id))
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertTrue(service.is_editable(descriptor.database_id))

    def test_failed_permission_refresh_revokes_only_that_database(self):
        class Probe:
            failure = None

            def can_edit(self, database_id):
                if database_id == first.database_id and self.failure is not None:
                    raise self.failure
                return True

        registry = DatabaseDescriptorRegistry()
        first = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation("server", "first"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        second = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation("server", "second"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        registry.register_all((first, second))
        probe = Probe()
        service = DatabaseCapabilityService(registry, probe)
        for descriptor in (first, second):
            self.assertTrue(service.mark_connected(descriptor.database_id))
            service.set_collaboration_state(
                descriptor.database_id, SynchronizationState.HEALTHY
            )
            self.assertTrue(service.is_editable(descriptor.database_id))
        for failure in (OSError("offline"), DatabaseCatalogError("denied")):
            with self.subTest(failure=type(failure)):
                probe.failure = failure
                self.assertFalse(service.mark_connected(first.database_id))
                self.assertFalse(service.is_editable(first.database_id))
                self.assertTrue(service.is_editable(second.database_id))
                probe.failure = None
                self.assertTrue(service.mark_connected(first.database_id))
                self.assertTrue(service.is_editable(first.database_id))

    def test_capability_service_denies_unknown_locator_and_allows_registered_access(
        self,
    ):
        class _PermissionProbe:
            def can_edit(self, _database_id):
                raise _access_does_not_require_a_sql()

        registry = DatabaseDescriptorRegistry()
        service = DatabaseCapabilityService(registry, _PermissionProbe())
        self.assertFalse(service.is_editable("unknown-database-id"))
        descriptor = DatabaseDescriptor.for_access(r"C:\data\sample.mdb")
        registry.register(descriptor)
        self.assertTrue(service.is_editable(descriptor.access_path))


class DatabaseCapabilityBoundarySecondPassTests(unittest.TestCase):
    """Strict boundary contracts: exact booleans, resource typing and revocation."""

    @staticmethod
    def _sql_service(editable=True):
        class Probe:
            def __init__(self):
                self.editable = editable
                self.requests = []

            def can_edit(self, database_id):
                self.requests.append(database_id)
                return self.editable

        registry = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="Boundary"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        registry.register(descriptor)
        probe = Probe()
        service = DatabaseCapabilityService(registry, probe)
        return service, registry, descriptor, probe

    def test_a_second_conflict_keeps_the_first_item_blocked(self):
        service, _registry, descriptor, _probe = self._sql_service()
        database_id = descriptor.database_id
        service.mark_connected(database_id)
        service.set_collaboration_state(database_id, SynchronizationState.HEALTHY)
        items = (ResourceRef("condition", "42", 8), ResourceRef("condition", "43", 8))
        for item in items:
            self.assertTrue(service.is_editable(database_id, item))
        for item in items:
            service.add_collaboration_conflict(database_id, item)
        for item in items:
            self.assertFalse(service.is_editable(database_id, item))

    def test_unknown_locator_is_denied_with_an_exact_false(self):
        service, _registry, _descriptor, _probe = self._sql_service()
        self.assertIs(service.is_editable("unknown"), False)
        self.assertIs(
            service.is_editable("unknown", ResourceRef("condition", "1", 8)), False
        )

    def test_connecting_unknown_database_reports_false_and_revokes_prior_grant(self):
        service, registry, descriptor, _probe = self._sql_service()
        self.assertIs(service.mark_connected(descriptor.database_id), True)
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertIs(service.is_editable(descriptor.database_id), True)
        registry.unregister(descriptor.database_id)
        self.assertIs(service.mark_connected(descriptor.database_id), False)
        registry.register(descriptor)
        # The descriptor is back and collaboration is healthy: only the revoked
        # permission grant can still deny editing.
        self.assertIs(service.is_editable(descriptor.database_id), False)

    def test_access_database_is_connected_without_probe_and_has_no_collaboration_state(
        self,
    ):
        registry = DatabaseDescriptorRegistry()
        access = DatabaseDescriptor.for_access(r"C:\data\local.mdb")
        registry.register(access)

        class ForbiddenProbe:
            def can_edit(self, _database_id):
                raise _access_has_an_immediate_local_grant()

        service = DatabaseCapabilityService(registry, ForbiddenProbe())
        self.assertIs(service.mark_connected(access.database_id), True)
        for state in (SynchronizationState.HEALTHY, SynchronizationState.CONFLICTED):
            service.set_collaboration_state(access.database_id, state, "ignored")
            status = service.collaboration_status(access.database_id)
            self.assertEqual(status.state, SynchronizationState.STOPPED)
            self.assertEqual(status.message, "")
            self.assertIs(service.is_editable(access.database_id), True)
            self.assertIs(
                service.is_editable(
                    access.database_id, ResourceRef("condition", "1", 8)
                ),
                True,
            )
        service.set_collaboration_state(
            "never-registered", SynchronizationState.HEALTHY
        )
        self.assertEqual(
            service.collaboration_status("never-registered").state,
            SynchronizationState.STOPPED,
        )

    def test_disconnect_revokes_permission_independently_of_collaboration_state(self):
        service, _registry, descriptor, probe = self._sql_service()
        service.mark_connected(descriptor.database_id)
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertIs(service.is_editable(descriptor.database_id), True)
        service.mark_disconnected(descriptor.database_id)
        # A late HEALTHY report without a fresh permission probe must not grant.
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertIs(service.is_editable(descriptor.database_id), False)
        self.assertEqual(probe.requests, [descriptor.database_id])

    def test_unhealthy_database_denies_even_unlocked_resources(self):
        service, _registry, descriptor, _probe = self._sql_service()
        service.mark_connected(descriptor.database_id)
        resource = ResourceRef("condition", "42", 8)
        for state in (
            SynchronizationState.STOPPED,
            SynchronizationState.CONNECTING,
            SynchronizationState.CATCHING_UP,
            SynchronizationState.DISCONNECTED,
            SynchronizationState.READ_ONLY,
            SynchronizationState.CONFLICTED,
        ):
            with self.subTest(state=state):
                service.set_collaboration_state(descriptor.database_id, state)
                self.assertIs(
                    service.is_editable(descriptor.database_id, resource), False
                )
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        self.assertIs(service.is_editable(descriptor.database_id, resource), True)

    def test_collaboration_message_defaults_to_empty_and_is_replaced_by_the_next_state(
        self,
    ):
        service, _registry, descriptor, _probe = self._sql_service()
        database_id = descriptor.database_id
        service.set_collaboration_state(
            database_id, SynchronizationState.DISCONNECTED, "offline"
        )
        self.assertEqual(service.collaboration_status(database_id).message, "offline")
        service.set_collaboration_state(database_id, SynchronizationState.HEALTHY)
        status = service.collaboration_status(database_id)
        self.assertEqual(
            (status.state, status.message), (SynchronizationState.HEALTHY, "")
        )

    def test_database_level_check_ignores_resource_locks(self):
        service, _registry, descriptor, _probe = self._sql_service()
        service.mark_connected(descriptor.database_id)
        service.set_collaboration_state(
            descriptor.database_id, SynchronizationState.HEALTHY
        )
        service.update_collaboration_resources(
            descriptor.database_id,
            frozenset({ResourceRef("condition", "42", 8)}),
            frozenset({ResourceRef("page", "9", 8)}),
        )
        self.assertIs(service.is_editable(descriptor.database_id), True)

    def test_a_locked_resource_reports_the_holder_the_poll_saw(self):
        service, _registry, descriptor, _probe = self._sql_service()
        database_id = descriptor.database_id
        service.mark_connected(database_id)
        service.set_collaboration_state(database_id, SynchronizationState.HEALTHY)
        takeoff = ResourceRef("takeoff", "10", 8)
        bid = ResourceRef("bid", "9", 9)
        conflicted = ResourceRef("page", "3", 8)
        ana = LockHolder("Ana", "PC-7")
        bob = LockHolder("Bob", "PC-9")
        service.update_collaboration_resources(
            database_id,
            frozenset({takeoff, bid}),
            frozenset({conflicted}),
            lock_holders={takeoff: ana, bid: bob},
        )
        self.assertEqual(service.lock_holder(database_id, takeoff), ana)
        self.assertEqual(
            service.lock_holder(database_id, ResourceRef("page", "4", 9)), bob
        )
        self.assertIsNone(service.lock_holder(database_id, conflicted))
        self.assertIsNone(
            service.lock_holder(database_id, ResourceRef("takeoff", "11", 8))
        )
        service.add_collaboration_conflict(database_id, ResourceRef("page", "5", 8))
        self.assertEqual(service.lock_holder(database_id, takeoff), ana)
        service.clear_collaboration_conflicts(database_id)
        self.assertEqual(service.lock_holder(database_id, takeoff), ana)
        service.set_collaboration_state(database_id, SynchronizationState.HEALTHY)
        self.assertEqual(service.lock_holder(database_id, takeoff), ana)
        service.update_collaboration_resources(database_id, frozenset({takeoff}))
        self.assertIsNone(service.lock_holder(database_id, takeoff))
        self.assertFalse(service.is_editable(database_id, takeoff))

    def test_an_access_or_unknown_database_has_no_lock_holder(self):
        registry = DatabaseDescriptorRegistry()
        access = DatabaseDescriptor.for_access(r"C:\data\holder.mdb")
        registry.register(access)
        service = DatabaseCapabilityService(registry, _PermissionProbe())
        resource = ResourceRef("takeoff", "10", 8)
        service.update_collaboration_resources(
            access.database_id,
            frozenset({resource}),
            lock_holders={resource: LockHolder("bob", "PC-2")},
        )
        self.assertIsNone(service.lock_holder(access.database_id, resource))
        self.assertIsNone(service.lock_holder("missing", resource))

    def test_resource_blocking_requires_matching_type_and_bid_scope(self):
        service, _registry, descriptor, _probe = self._sql_service()
        database_id = descriptor.database_id
        service.mark_connected(database_id)
        service.set_collaboration_state(database_id, SynchronizationState.HEALTHY)
        # Same identity text under another type is a different resource.
        service.update_collaboration_resources(
            database_id, frozenset({ResourceRef("condition", "42", 8)})
        )
        self.assertIs(
            service.is_editable(database_id, ResourceRef("page", "42", 8)), True
        )
        self.assertIs(
            service.is_editable(database_id, ResourceRef("condition", "42", 8)), False
        )
        # A non-Bid resource whose id equals a Bid uid in another Bid is not blocked
        # by a lock on that other resource, only by a Bid lock.
        service.update_collaboration_resources(
            database_id, frozenset({ResourceRef("condition", "8", 3)})
        )
        self.assertIs(
            service.is_editable(database_id, ResourceRef("page", "12", 8)), True
        )
        service.update_collaboration_resources(
            database_id, frozenset({ResourceRef("bid", "8", 8)})
        )
        self.assertIs(
            service.is_editable(database_id, ResourceRef("page", "12", 8)), False
        )
        self.assertIs(
            service.is_editable(database_id, ResourceRef("page", "12", 9)), True
        )
        # Unscoped resources are never blocked by a Bid lock or Bid-scoped identity.
        service.update_collaboration_resources(
            database_id, frozenset({ResourceRef("projects_collection", "database")})
        )
        self.assertIs(service.is_editable(database_id, ResourceRef("bid", "9")), True)
        self.assertIs(
            service.is_editable(
                database_id, ResourceRef("projects_collection", "database")
            ),
            False,
        )
        service.update_collaboration_resources(
            database_id, frozenset({ResourceRef("bid", "None")})
        )
        self.assertIs(
            service.is_editable(
                database_id, ResourceRef("job_statuses_collection", "database")
            ),
            True,
        )
