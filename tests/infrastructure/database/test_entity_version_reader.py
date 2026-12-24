import contextlib
import sqlite3
import unittest
from types import SimpleNamespace

from ost_visualizer.application.dtos.collaboration_dtos import (
    ConcurrencyToken,
    ResourceRef,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.database.entity_version_reader import (
    DatabaseEntityVersionReader,
)
from ost_visualizer.infrastructure.sql.connection_manager import SqlConnectionManager
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1


def _unversioned_sql_must_not_query_ostv() -> AssertionError:
    return AssertionError("unversioned SQL must not query ostv tables")


def _windows_authentication_must_not_read() -> AssertionError:
    return AssertionError("Windows authentication must not read a password")


class _NoConnectionManager:
    def connection(self, *_args, **_kwargs):
        raise _unversioned_sql_must_not_query_ostv()


class _VersionCursor:
    def __init__(self, rows, statements):
        self._rows = rows
        self._statements = statements

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        return False

    def execute(self, sql, *params):
        self._statements.append((sql, params))

    def fetchall(self):
        return list(self._rows)


class _VersionLease:
    def __init__(self, rows, statements):
        self._rows = rows
        self._statements = statements

    def cursor(self):
        return _VersionCursor(self._rows, self._statements)


class _RecordingConnectionManager:
    def __init__(self, rows):
        self._rows = rows
        self.requests = []
        self.statements = []

    @contextlib.contextmanager
    def connection(self, request, *, autocommit=False):
        self.requests.append((request, autocommit))
        yield _VersionLease(self._rows, self.statements)


class _CredentialStore:
    @staticmethod
    def read_password(_target):
        raise _windows_authentication_must_not_read()


class EntityVersionReaderCollaborationTests(unittest.TestCase):
    def test_unversioned_sql_does_not_read_collaboration_versions(self):
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="EXTERNAL"),
            schema_version=0,
        )
        descriptors.register(descriptor)
        reader = DatabaseEntityVersionReader(
            descriptors,
            object(),
            _NoConnectionManager(),
        )
        self.assertEqual(reader.read_database_versions(descriptor.database_id), {})
        self.assertEqual(reader.read_bid_versions(descriptor.database_id, "8"), {})

    def test_access_and_unregistered_databases_have_no_collaboration_versions(self):
        descriptors = DatabaseDescriptorRegistry()
        access = DatabaseDescriptor.for_access(r"C:\data\one.mdb", schema_version=1)
        descriptors.register(access)
        reader = DatabaseEntityVersionReader(
            descriptors, object(), _NoConnectionManager()
        )
        self.assertEqual(reader.read_database_versions(access.database_id), {})
        self.assertEqual(reader.read_bid_versions(access.database_id, "8"), {})
        self.assertEqual(reader.read_database_versions("not-registered"), {})
        self.assertEqual(reader.read_bid_versions("not-registered", "8"), {})
        resource = ResourceRef("condition", "42", 8)
        self.assertEqual(
            reader.read_resource_versions(access.database_id, (resource,)), {}
        )
        self.assertEqual(
            reader.read_resource_versions("not-registered", (resource,)), {}
        )

    def test_item_versions_are_read_by_key_in_bounded_statements(self):
        """2026-12-18: the lock grant reads only the locked items' versions,
        a few hundred keys per statement so a large selection stays under the
        SQL Server parameter limit; no items means no query."""
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="OSTV"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        token = (3).to_bytes(8, "big")
        manager = _RecordingConnectionManager([("takeoff", "5", 8, token)])
        reader = DatabaseEntityVersionReader(descriptors, _CredentialStore(), manager)
        database_id = descriptor.database_id
        self.assertEqual(reader.read_resource_versions(database_id, ()), {})
        self.assertEqual(manager.statements, [])
        resources = tuple(ResourceRef("takeoff", str(uid), 8) for uid in range(601))
        self.assertEqual(
            reader.read_resource_versions(database_id, resources),
            {ResourceRef("takeoff", "5", 8): ConcurrencyToken(token)},
        )
        self.assertEqual(
            [len(params) for _sql, params in manager.statements], [1000, 202]
        )
        self.assertEqual(manager.statements[0][1][:4], ("takeoff", "0", "takeoff", "1"))
        self.assertEqual(len(manager.requests), 1)
        request, autocommit = manager.requests[0]
        self.assertTrue(request.read_only)
        self.assertTrue(autocommit)

    def test_versioned_sql_reads_tokens_in_the_requested_scope(self):
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="OSTV"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        first = (1).to_bytes(8, "big")
        second = (2).to_bytes(8, "big")
        manager = _RecordingConnectionManager(
            [
                ("condition", 42, 8, first),
                ("condition", "7", None, bytearray(second)),
            ]
        )
        reader = DatabaseEntityVersionReader(descriptors, _CredentialStore(), manager)
        expected = {
            ResourceRef("condition", "42", 8): ConcurrencyToken(first),
            ResourceRef("condition", "7", None): ConcurrencyToken(second),
        }
        database_id = descriptor.database_id
        self.assertEqual(reader.read_bid_versions(database_id, "8"), expected)
        self.assertEqual(reader.read_database_versions(database_id), expected)
        self.assertEqual(
            [params for _sql, params in manager.statements], [(8, 8), (None, None)]
        )
        for sql, _params in manager.statements:
            self.assertIn("[ostv].[EntityVersions]", sql)
        self.assertEqual(len(manager.requests), 2)
        for request, autocommit in manager.requests:
            self.assertTrue(request.read_only)
            self.assertTrue(autocommit)
            self.assertEqual(request.location, descriptor.sql_location)

    def test_item_states_name_the_rows_marked_deleted(self):
        """2026-12-21 (Phase G): the lock grant reads the locked items'
        versions and their IsDeleted flag in one keyed read, evaluated here on
        SQLite with the ostv schema attached. A deleted row still has its
        version; an item without a row is neither."""
        stored = sqlite3.connect(":memory:")
        self.addCleanup(stored.close)
        stored.execute("ATTACH DATABASE ':memory:' AS ostv")
        stored.execute(
            "CREATE TABLE ostv.EntityVersions (ResourceType TEXT, ResourceId TEXT, "
            "BidUID INTEGER, Token BLOB, IsDeleted INTEGER NOT NULL DEFAULT 0)"
        )
        live, gone = (index.to_bytes(8, "big") for index in (5, 6))
        stored.executemany(
            "INSERT INTO ostv.EntityVersions VALUES (?, ?, ?, ?, ?)",
            [("takeoff", "5", 8, live, 0), ("annotation", "text/6", 8, gone, 1)],
        )
        statements = []

        class _SqliteCursor:
            def __init__(self):
                self._rows = []

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def execute(self, sql, *params):
                statements.append(sql)
                self._rows = stored.execute(sql, params).fetchall()

            def fetchall(self):
                return self._rows

        class _SqliteManager:
            @contextlib.contextmanager
            def connection(self, _request, *, autocommit=False):
                yield SimpleNamespace(cursor=_SqliteCursor)

        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="OSTV"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        reader = DatabaseEntityVersionReader(
            descriptors, _CredentialStore(), _SqliteManager()
        )
        kept = ResourceRef("takeoff", "5", 8)
        deleted = ResourceRef("annotation", "text/6", 8)
        absent = ResourceRef("takeoff", "7", 8)
        versions = {kept: ConcurrencyToken(live), deleted: ConcurrencyToken(gone)}
        self.assertEqual(
            reader.read_resource_states(
                descriptor.database_id, (kept, deleted, absent)
            ),
            (versions, frozenset({deleted})),
        )
        self.assertEqual(len(statements), 1)
        self.assertEqual(
            reader.read_resource_versions(
                descriptor.database_id, (kept, deleted, absent)
            ),
            versions,
        )
        self.assertEqual(
            reader.read_resource_states(descriptor.database_id, ()), ({}, frozenset())
        )
        self.assertEqual(
            reader.read_resource_states("not-registered", (kept,)), ({}, frozenset())
        )
        self.assertEqual(len(statements), 2)

    def test_every_statement_of_a_large_selection_adds_its_rows(self):
        stored = sqlite3.connect(":memory:")
        self.addCleanup(stored.close)
        stored.execute("ATTACH DATABASE ':memory:' AS ostv")
        stored.execute(
            "CREATE TABLE ostv.EntityVersions (ResourceType TEXT, ResourceId TEXT, "
            "BidUID INTEGER, Token BLOB, IsDeleted INTEGER NOT NULL DEFAULT 0)"
        )
        stored.executemany(
            "INSERT INTO ostv.EntityVersions VALUES ('takeoff', ?, 8, ?, ?)",
            [
                (str(uid), uid.to_bytes(8, "big"), int(uid in (0, 600)))
                for uid in range(601)
            ],
        )

        class _SqliteCursor:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def execute(self, sql, *params):
                self._rows = stored.execute(sql, params).fetchall()

            def fetchall(self):
                return self._rows

        class _SqliteManager:
            @contextlib.contextmanager
            def connection(self, _request, *, autocommit=False):
                yield SimpleNamespace(cursor=_SqliteCursor)

        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="OSTV"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        reader = DatabaseEntityVersionReader(
            descriptors, _CredentialStore(), _SqliteManager()
        )
        resources = tuple(ResourceRef("takeoff", str(uid), 8) for uid in range(601))
        versions, deleted = reader.read_resource_states(
            descriptor.database_id, resources
        )
        self.assertEqual(
            versions,
            {
                resource: ConcurrencyToken(uid.to_bytes(8, "big"))
                for uid, resource in enumerate(resources)
            },
        )
        self.assertEqual(deleted, {resources[0], resources[600]})

    def test_versioned_sql_rejects_a_malformed_version_token(self):
        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="OSTV"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        manager = _RecordingConnectionManager([("condition", "7", None, "not-bytes")])
        reader = DatabaseEntityVersionReader(descriptors, _CredentialStore(), manager)
        with self.assertRaisesRegex(ValueError, "invalid rowversion"):
            reader.read_database_versions(descriptor.database_id)

    def test_default_connection_manager_is_a_real_sql_connection_manager(self):
        reader = DatabaseEntityVersionReader(
            DatabaseDescriptorRegistry(), _CredentialStore()
        )
        self.assertIsInstance(reader._connections, SqlConnectionManager)
        explicit = _RecordingConnectionManager([])
        self.assertIs(
            DatabaseEntityVersionReader(
                DatabaseDescriptorRegistry(), _CredentialStore(), explicit
            )._connections,
            explicit,
        )

    def test_scope_predicate_text_selects_only_the_requested_scope(self):
        # The recording fake above returns the same rows whatever the WHERE
        # clause says. Here the production statement itself is evaluated (on
        # sqlite, with the ostv schema attached) so the predicate text matters:
        # a database-scope read returns only unscoped rows, a Bid-scope read
        # only that Bid's rows.
        stored = sqlite3.connect(":memory:")
        stored.execute("ATTACH DATABASE ':memory:' AS ostv")
        stored.execute(
            "CREATE TABLE ostv.EntityVersions (ResourceType TEXT, ResourceId TEXT, "
            "BidUID INTEGER, Token BLOB)"
        )
        tokens = [(index).to_bytes(8, "big") for index in range(1, 5)]
        stored.executemany(
            "INSERT INTO ostv.EntityVersions VALUES (?, ?, ?, ?)",
            [
                ("project", "1", None, tokens[0]),
                ("bid", "8", 8, tokens[1]),
                ("condition", "42", 8, tokens[2]),
                ("condition", "99", 9, tokens[3]),
            ],
        )

        class _SqliteCursor:
            def __init__(self):
                self._rows = []

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def execute(self, sql, *params):
                self._rows = stored.execute(sql, params).fetchall()

            def fetchall(self):
                return self._rows

        class _SqliteManager:
            @contextlib.contextmanager
            def connection(self, _request, *, autocommit=False):
                yield SimpleNamespace(cursor=_SqliteCursor)

        descriptors = DatabaseDescriptorRegistry()
        descriptor = DatabaseDescriptor.for_sql_server(
            SqlServerDatabaseLocation(server="localhost", database="OSTV"),
            schema_version=SQL_SCHEMA_V1.version,
        )
        descriptors.register(descriptor)
        reader = DatabaseEntityVersionReader(
            descriptors, _CredentialStore(), _SqliteManager()
        )
        self.assertEqual(
            reader.read_database_versions(descriptor.database_id),
            {ResourceRef("project", "1", None): ConcurrencyToken(tokens[0])},
        )
        self.assertEqual(
            reader.read_bid_versions(descriptor.database_id, "8"),
            {
                ResourceRef("bid", "8", 8): ConcurrencyToken(tokens[1]),
                ResourceRef("condition", "42", 8): ConcurrencyToken(tokens[2]),
            },
        )
        self.assertEqual(reader.read_bid_versions(descriptor.database_id, "77"), {})
        self.assertEqual(
            reader.read_resource_versions(
                descriptor.database_id,
                (
                    ResourceRef("condition", "42", 8),
                    ResourceRef("condition", "99", 9),
                    ResourceRef("condition", "1", 8),
                ),
            ),
            {
                ResourceRef("condition", "42", 8): ConcurrencyToken(tokens[2]),
                ResourceRef("condition", "99", 9): ConcurrencyToken(tokens[3]),
            },
        )
