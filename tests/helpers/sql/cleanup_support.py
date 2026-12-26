import contextlib
import json
import os
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    DatabaseMutationRequest as _DatabaseMutationRequest,
)
from ost_visualizer.infrastructure.database.connection_wrapper import ConnectionWrapper
from ost_visualizer.infrastructure.sql.client_permissions import (
    SQL_CLIENT_DIRECT_WRITE_TABLES,
)
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from ost_visualizer.infrastructure.sql.schema_inspector import (
    SqlSchemaInventory,
)
from ost_visualizer.presentation.handlers.file_operation_handler import (
    FileOperationHandler,
)
from tests.helpers.workspace_state import with_workspace_state

FileOperationHandler = with_workspace_state(FileOperationHandler)


def _index_inventory_query() -> AssertionError:
    return AssertionError("index inventory query has no FROM sys.indexes")


def DatabaseMutationRequest(
    *,
    database_id,
    session_id,
    resources=(),
    required_lock_tokens=(),
):
    """Build an explicitly identified canonical request for writer tests."""
    return _DatabaseMutationRequest(
        database_id=database_id,
        session_id=session_id,
        operation_id=str(uuid.uuid4()),
        mutation_type=CollaborationMutationType.PROJECT_WRITE.value,
        request_hash="a" * 64,
        resources=resources,
        required_lock_tokens=required_lock_tokens,
    )


def _canonical_writer_permission_snapshot(
    *,
    roles=(1, 1, 1, 1, 1),
    metadata=None,
    collaboration=None,
    marker=(1, 1, 0, 0, 1),
):
    return (
        *roles,
        *(
            metadata
            or (
                SQL_SCHEMA_V1.version,
                SQL_SCHEMA_V1.checksum,
                "READ_WRITE",
                "ost_visualizer_only",
                "disabled",
                None,
                1,
                1,
                1,
                1,
            )
        ),
        *(collaboration or (len(SQL_CLIENT_DIRECT_WRITE_TABLES), 0, 0)),
        *marker,
    )


class _CredentialStore:
    def __init__(self):
        self.deleted = []

    def read_password(self, _target):
        return None

    def write_password(self, _target, _username, _password):
        pass

    def delete_password(self, target):
        self.deleted.append(target)


class _RawCursor:
    def __init__(self):
        self.close_count = 0
        self.timeout = 0

    def close(self):
        self.close_count += 1


class _RawConnection:
    def __init__(self):
        self.raw_cursor = _RawCursor()
        self.close_count = 0

    def cursor(self):
        return self.raw_cursor

    def close(self):
        self.close_count += 1


class _AccessTransactionConnection:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    @staticmethod
    def cursor():
        return _RawCursor()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _AccessTransactionConnections:
    def __init__(self):
        self.connection_value = _AccessTransactionConnection()
        self.lease_count = 0
        self.committed_writer_reads = []

    @contextlib.contextmanager
    def connection(self, _database_id, *, autocommit=False):
        self.lease_count += 1
        self.asserted_autocommit = autocommit
        yield ConnectionWrapper(self.connection_value)

    def use_committed_writer_for_reads(self, database_id):
        self.committed_writer_reads.append(database_id)


class _InspectionCursor:
    def __init__(self):
        self._last_sql = ""
        self._last_params = ()
        self.executed = []

    def execute(self, sql, *_params):
        self._last_sql = sql
        self.executed.append(sql)
        if "SELECT s.name, t.name, i.name" in sql and "FROM sys.indexes i" not in sql:
            raise _index_inventory_query()
        return self

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        self.close()

    def fetchone(self):
        if "ostv_permission_snapshot" in self._last_sql:
            return _canonical_writer_permission_snapshot()
        if "database_guid" in self._last_sql:
            return ("00000000-0000-0000-0000-000000000001",)
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class _InspectionLease:
    def __init__(self):
        self.cursor_value = _InspectionCursor()
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return self.cursor_value

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _InspectionManager:
    @contextlib.contextmanager
    def connection(self, _request, *, autocommit=False):
        self.autocommit = autocommit
        self.lease = _InspectionLease()
        yield self.lease


_CREATION_FETCHONE_RESPONSES = (
    ("snapshot_isolation_state", (1,)),
    ("retention_period", None),
    ("IS_ROLEMEMBER", (1, 1, 1, 1, 1)),
    ("COUNT(*) FROM sys.tables", (0,)),
    ("FROM sys.tables", (len(SQL_CLIENT_DIRECT_WRITE_TABLES), 0, 0)),
    ("VIEW CHANGE TRACKING", (1, 1, 0, 0, 1)),
    ("sp_getapplock", (0,)),
    ("FROM [ostv].[Sessions]", (1,)),
    ("database_guid", ("00000000-0000-0000-0000-000000000001",)),
)

_WRITER_FETCHONE_RESPONSES = (
    ("DECLARE @MutationResources TABLE", None),
    ("DECLARE @LockResult int", (0, None, None, None, None, 1)),
    ("ostv_permission_snapshot", _canonical_writer_permission_snapshot),
    ("IS_ROLEMEMBER", (1, 1, 1, 1, 1)),
    (
        "SchemaMigrations",
        (
            SQL_SCHEMA_V1.version,
            SQL_SCHEMA_V1.checksum,
            "READ_WRITE",
            "ost_visualizer_only",
            "disabled",
            None,
            1,
            1,
            1,
            1,
        ),
    ),
    ("FROM sys.tables", (len(SQL_CLIENT_DIRECT_WRITE_TABLES), 0, 0)),
    ("VIEW CHANGE TRACKING", (1, 1, 0, 0, 1)),
    ("sp_getapplock", (0,)),
    ("FROM [ostv].[Sessions]", (1,)),
    ("SELECT TOP (1) [DatabaseGuid]", ("00000000-0000-0000-0000-000000000001",)),
    ("SELECT MAX([RefNo])", (None,)),
    ("OUTPUT INSERTED.[Token]", (b"\x00\x00\x00\x00\x00\x00\x00\x01",)),
)


def _first_marker_response(sql, responses, default):
    for marker, response in responses:
        if marker in sql:
            return response() if callable(response) else response
    return default


class _CreationCursor:
    def __init__(self):
        self._last_sql = ""
        self.executed = []
        self.schema_record = None

    def execute(self, sql, *params):
        self._last_sql = sql
        self._last_params = params
        self.executed.append(sql)
        if "INSERT INTO [ostv].[SchemaMigrations]" in sql:
            self.schema_record = (params[0], params[2])
        return self

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        self.close()

    def fetchone(self):
        if (
            "[ostv].[DatabaseMetadata]" in self._last_sql
            and "[ostv].[SchemaMigrations]" in self._last_sql
        ):
            return (
                *self.schema_record,
                "READ_WRITE",
                "ost_visualizer_only",
                "disabled",
                None,
                1,
                1,
                1,
                1,
            )
        return _first_marker_response(
            self._last_sql, _CREATION_FETCHONE_RESPONSES, (0,)
        )

    def nextset(self):
        return False

    def close(self):
        pass


class _CreationLease:
    def __init__(self):
        self.cursor_value = _CreationCursor()
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return self.cursor_value

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _CreationManager:
    def __init__(self):
        self.lease = _CreationLease()

    @contextlib.contextmanager
    def connection(self, _request, *, autocommit=False):
        self.autocommit = autocommit
        yield self.lease


class _WriterCursor(_CreationCursor):
    def __init__(self, connection):
        super().__init__()
        self.connection = connection
        self.close_count = 0

    def fetchone(self):
        return _first_marker_response(self._last_sql, _WRITER_FETCHONE_RESPONSES, None)

    def fetchall(self):
        if self._last_sql.startswith("SELECT [UID], [BidUID] FROM ["):
            return [(param, 1) for param in self._last_params]
        if self._last_sql.startswith("SELECT [UID] FROM ["):
            return [(param,) for param in self._last_params]
        if "DECLARE @RequestedLocks TABLE" in self._last_sql:
            requested = json.loads(self._last_params[0])
            return [(row["ordinal"], 0) for row in requested]
        if "DECLARE @Changes TABLE" in self._last_sql:
            changes = json.loads(self._last_params[0])
            return [
                (row["ordinal"], int(row["ordinal"] + 1).to_bytes(8, "big"))
                for row in changes
            ]
        if "DECLARE @ExpectedVersions TABLE" in self._last_sql:
            expected = json.loads(self._last_params[0])
            return [
                (row["ordinal"], b"\x00\x00\x00\x00\x00\x00\x00\x01")
                for row in expected
            ]
        return []

    def close(self):
        self.close_count += 1


class _WriterLease:
    def __init__(self):
        self.cursors = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        cursor = _WriterCursor(self)
        self.cursors.append(cursor)
        return cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _WriterManager:
    def __init__(self):
        self.lease = _WriterLease()

    @contextlib.contextmanager
    def connection(self, _request, *, autocommit=False):
        self.autocommit = autocommit
        yield self.lease


def _empty_inventory():
    return SqlSchemaInventory(
        database_guid="00000000-0000-0000-0000-000000000001",
        schema_version=0,
        schema_checksum="",
        tables=frozenset(),
        columns=(),
        foreign_keys=(),
        indexes=(),
        views=(),
        triggers=(),
        procedures=(),
        functions=(),
    )
