from contextlib import contextmanager

from ost_visualizer.application.interfaces.i_sql_database_creator import (
    SqlDatabaseRuntimeCredentials,
)
from ost_visualizer.domain.entities.database_descriptor import (
    SqlAuthenticationMode,
    SqlServerDatabaseLocation,
)
from ost_visualizer.infrastructure.sql.client_permissions import (
    SQL_CLIENT_DIRECT_WRITE_TABLES,
)
from ost_visualizer.infrastructure.sql.client_provisioning import (
    SqlAuthenticatedClient,
)
from ost_visualizer.infrastructure.sql.errors import (
    SqlErrorCode,
    SqlErrorDetails,
    SqlInfrastructureError,
)
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1

_GUID = "00000000-0000-0000-0000-000000000123"
_CREATOR = SqlServerDatabaseLocation(
    server="test-server",
    database="",
    authentication_mode=SqlAuthenticationMode.SQL_SERVER,
    username="setup-admin",
    encrypt=True,
    trust_server_certificate=False,
    connection_timeout_seconds=7,
    command_timeout_seconds=17,
)
_CLIENT = SqlAuthenticatedClient("client", b"client-sid", "test-server")
_RUNTIME = SqlDatabaseRuntimeCredentials(
    SqlAuthenticationMode.SQL_SERVER, "client", "runtime-test-secret"
)


def _snapshot():
    return [
        1,
        1,
        1,
        1,
        1,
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
        len(SQL_CLIENT_DIRECT_WRITE_TABLES),
        0,
        0,
        1,
        1,
        0,
        0,
        1,
    ]


class _Lease:
    def __init__(self, rows):
        self.rows = list(rows)
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, statement, *parameters):
        self.statements.append((statement, parameters))

    def fetchone(self):
        row = self.rows.pop(0)
        if isinstance(row, Exception):
            raise row
        return row

    def nextset(self):
        return False

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _Connections:
    def __init__(self, *rows_per_connection):
        self.leases = [_Lease(rows) for rows in rows_per_connection]
        self.requests = []

    @contextmanager
    def connection(self, request, *, autocommit):
        lease = self.leases[len(self.requests)]
        self.requests.append((request, autocommit))
        yield lease


def _error():
    return SqlInfrastructureError(
        SqlErrorDetails(SqlErrorCode.PERMISSION_DENIED, "Client permission denied.")
    )
