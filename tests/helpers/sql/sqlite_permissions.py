"""Logins, database users and their rights on SQLite tables.
The grant and provisioning batches are run statement by statement: their
conditions and the text they build are evaluated by SQLite, and the ALTER, GRANT,
DENY and CREATE USER statements that come out change the tables. The rights
functions answer from the same tables, so a test sees what a login may do in the
end. Only what those batches need is modelled: a right comes from db_datareader,
db_datawriter, db_owner or a grant, and a denied right is refused.
"""

from __future__ import annotations

import re

from ost_visualizer.domain.entities.database_descriptor import (
    SqlAuthenticationMode,
    SqlServerDatabaseLocation,
)
from ost_visualizer.infrastructure.sql.connection_manager import SqlConnectionRequest
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from tests.helpers.sql.sqlite_server import (
    DATABASE_GUID,
    SqliteServer,
    SqliteServerError,
)
from tests.helpers.sql.strict_sql_fakes import Reply, applock_rules, sql_server_error

BOSS_SID = b"boss-sid"
CLIENT_SID = b"client-sid"

_SELECT_SQL = "SELECT {}"
_ROLE_RIGHTS = {
    "db_datareader": {"SELECT"},
    "db_datawriter": {"INSERT", "UPDATE", "DELETE"},
    "db_owner": {"SELECT", "INSERT", "UPDATE", "DELETE"},
}
_CONTEXT = re.compile(
    r"EXEC sys\.sp_set_session_context @key='(\w+)', @value=\?", re.DOTALL
)
_ASSIGNMENT = re.compile(
    r"(?:DECLARE (@\w+) \w+(?:\(max\))?|SET (@\w+))(?:=(.*))?", re.DOTALL
)
_CONDITION = re.compile(
    r"IF (.*?) (RETURN|THROW 51000, '.*', 1|BEGIN .*|SET .*)", re.DOTALL
)
_NAME = r"\[((?:[^\]]|\]\])*)\]"
_CREATE_USER = re.compile(
    rf"CREATE USER {_NAME} FOR LOGIN {_NAME} WITH DEFAULT_SCHEMA=\[(\w+)\]"
)
_ALTER_USER = re.compile(rf"ALTER USER {_NAME} WITH DEFAULT_SCHEMA=\[(\w+)\]")
_ADD_MEMBER = re.compile(rf"ALTER ROLE \[(\w+)\] ADD MEMBER {_NAME}")
_RIGHT = re.compile(
    rf"(GRANT|DENY) ([A-Z, ]+) ON (?:SCHEMA::|OBJECT::)?([^ ]+) TO {_NAME}"
)


def _not_modelled(sql: str) -> SqliteServerError:
    return SqliteServerError(f"statement without a model: {sql[:200]}")


def _quoted(name: str | None) -> str | None:
    return None if name is None else "[" + name.replace("]", "]]") + "]"


def _unquoted(name: str) -> str:
    return name.replace("]]", "]")


class SqlitePermissionServer(SqliteServer):
    """The canonical database with its creator "boss" and the login "client".
    The login of a connection is the UID of its connection string."""

    def __init__(self) -> None:
        super().__init__()
        self.login = ""
        self.session_context: dict[str, str] = {}
        self.updateability = "READ_WRITE"
        self.last_refusal = ""
        applock_rules(self)
        self.function("NEWID", 0, lambda: "new-id")
        self.function("QUOTENAME", 1, _quoted)
        self.function("ORIGINAL_LOGIN", 0, lambda: self.login)
        self.function("SUSER_SID", 0, lambda: self._sid(self.login))
        self.function("SUSER_SID", 1, self._sid)
        self.function("USER_NAME", 0, self._user)
        self.function("DB_NAME", 0, lambda: "New")
        self.function("SERVERPROPERTY", 1, {"ServerName": "test-server"}.get)
        self.function(
            "DATABASEPROPERTYEX",
            2,
            lambda database, name: (
                self.updateability
                if (database, name) == ("New", "Updateability")
                else None
            ),
        )
        self.function("DATABASE_PRINCIPAL_ID", 1, self._principal_id)
        self.function("IS_ROLEMEMBER", 1, lambda role: self._member(role, self._user()))
        self.function("IS_ROLEMEMBER", 2, self._member)
        self.function("HAS_PERMS_BY_NAME", 3, self._has_right)
        self._create_tables()

    def _create_tables(self) -> None:
        self.table(
            "sys.server_principals (name, sid, type)",
            ("boss", BOSS_SID, "S"),
            ("client", CLIENT_SID, "S"),
        )
        self.table(
            "sys.database_principals (name, sid, default_schema_name)",
            ("dbo", BOSS_SID, "dbo"),
        )
        self.table("sys.role_members (role, member)")
        self.table("sys.object_rights (kind, permission, target, member)")
        self.table("sys.server_role_members (role, login)")
        self.table("sys.extra_permissions (scope, permission_name, login)")
        self.rows(
            "CREATE VIEW sys.login_token AS SELECT role AS name, "
            "'SERVER ROLE' AS type FROM server_role_members "
            "WHERE login=ORIGINAL_LOGIN() UNION ALL SELECT 'public', 'SERVER ROLE' "
            "UNION ALL SELECT ORIGINAL_LOGIN(), 'SQL LOGIN'"
        )
        self.table("sys.schemas (schema_id, name)", (1, "dbo"), (2, "ostv"))
        self.table(
            "sys.tables (schema_id, name)",
            (1, "BidTakeoffs"),
            (1, "Locks"),
            *((2, table.name) for table in SQL_SCHEMA_V1.tables),
        )
        self.table(
            "sys.databases (database_id, snapshot_isolation_state)", (4, 0), (5, 1)
        )
        self.table(
            "sys.change_tracking_databases (database_id, retention_period, "
            "retention_period_units_desc, is_auto_cleanup_on)",
            (5, 7, "DAYS", 1),
        )
        self.table(
            "sys.change_tracking_tables (object_id)", ("ostv.ChangeTransactions",)
        )
        for statement in SQL_SCHEMA_V1.statements:
            if re.match(
                r"CREATE TABLE \[ostv\]\.\[(DatabaseMetadata|SchemaMigrations|"
                r"ExternalAdapterState)\]",
                statement,
            ):
                self.canonical_table(statement)
        self.rows(
            "INSERT INTO ostv.DatabaseMetadata (DatabaseGuid, Product, "
            "SchemaVersion, CreatedBy, LastMigratedAt, LastMigratedBy) "
            "VALUES (?, 'OST Visualizer', ?, 'x', 'x', 'x')",
            DATABASE_GUID,
            SQL_SCHEMA_V1.version,
        )
        for version, checksum in (
            (SQL_SCHEMA_V1.version, SQL_SCHEMA_V1.checksum),
            (SQL_SCHEMA_V1.version + 1, "0" * 64),
        ):
            self.rows(
                "INSERT INTO ostv.SchemaMigrations "
                "(Version, Name, Checksum, AppliedBy, ApplicationVersion) "
                "VALUES (?, 'x', ?, 'x', 'x')",
                version,
                checksum,
            )
        self.rows("INSERT INTO ostv.ExternalAdapterState (SingletonId) VALUES (1)")

    def request(self, login: str) -> SqlConnectionRequest:
        return SqlConnectionRequest(
            SqlServerDatabaseLocation(
                server="localhost",
                database="New",
                authentication_mode=SqlAuthenticationMode.SQL_SERVER,
                username=login,
                database_guid=DATABASE_GUID,
            ),
            "pw",
        )

    def add_user(self, name: str, sid: bytes) -> None:
        self.rows(
            "INSERT INTO sys.database_principals VALUES (?, ?, 'other')", name, sid
        )

    def principals(self) -> tuple[list[tuple], ...]:
        """Users, role members and granted or denied rights, all of them."""
        return (
            self.rows("SELECT * FROM sys.database_principals"),
            self.rows("SELECT * FROM sys.role_members"),
            self.rows("SELECT * FROM sys.object_rights"),
        )

    # -- who and what ---------------------------------------------------
    def _one_value(self, sql: str, *params):
        row = self.database.execute(sql, params).fetchone()
        return row[0] if row else None

    def _sid(self, login: str) -> bytes | None:
        return self._one_value(
            "SELECT sid FROM sys.server_principals WHERE name=?", login
        )

    def _user(self) -> str | None:
        return self._one_value(
            "SELECT name FROM sys.database_principals WHERE sid=?",
            self._sid(self.login),
        )

    def _principal_id(self, name: str) -> int | None:
        if name in {"guest", "INFORMATION_SCHEMA", "sys"}:
            return 2
        return self._one_value(
            "SELECT rowid FROM sys.database_principals WHERE name=?", name
        )

    def _member(self, role: str, member: str) -> int:
        return self._one_value(
            "SELECT COUNT(*) FROM sys.role_members WHERE role=? AND member=?",
            role,
            member,
        )

    def rights(self, member: str, target: str) -> set[str]:
        """What a user may do with a schema or an ``ostv.[table]``."""
        held = self.rows(
            "SELECT kind, permission FROM sys.object_rights "
            "WHERE member=? AND target=?",
            member,
            target,
        )
        granted = {permission for kind, permission in held if kind == "GRANT"}
        if "[" in target:
            for role, permissions in _ROLE_RIGHTS.items():
                if self._member(role, member):
                    granted |= permissions
        return granted - {permission for kind, permission in held if kind == "DENY"}

    def _has_right(self, name: str, kind: str, permission: str) -> int | None:
        if kind == "DATABASE":
            return self._one_value(
                "SELECT COUNT(*) FROM sys.extra_permissions "
                "WHERE scope=? AND permission_name=? AND login=?",
                name,
                permission,
                self.login,
            )
        if kind == "OBJECT" and not self._one_value(
            "SELECT COUNT(*) FROM sys.tables WHERE schema_id=2 "
            "AND 'ostv.' || QUOTENAME(name)=?",
            name,
        ):
            return None
        return int(permission in self.rights(self._user(), name))

    # -- statements -----------------------------------------------------
    def answer(self, call, sql: str) -> Reply:
        connected = self.connect_calls[call.connection.number - 1]
        self.login = re.search(r"UID=\{(\w+)\}", connected["connection_string"])[1]
        sql = sql.replace(" + ", " || ")
        sql = re.sub(
            r"sys\.fn_my_permissions\(NULL, ('\w+')\)",
            r"(SELECT * FROM sys.extra_permissions "
            r"WHERE scope=\1 AND login=ORIGINAL_LOGIN())",
            sql,
        )
        return self._batch([part.strip() for part in sql.split(";")], list(call.params))

    def _value(self, expression: str, variables: dict):
        return self.database.execute(
            _SELECT_SQL.format(expression), variables
        ).fetchone()[0]

    def _batch(self, statements: list[str], params: list) -> Reply:
        variables: dict[str, object] = {}
        skipping = False
        for statement in statements:
            if statement == "END" or skipping:
                skipping = skipping and statement != "END"
                continue
            sql = statement
            condition = _CONDITION.fullmatch(sql)
            if condition:
                if not self._value(condition[1], variables):
                    skipping = condition[2].startswith("BEGIN")
                    continue
                sql = condition[2].removeprefix("BEGIN ")
            if sql == "RETURN":
                return Reply()
            if sql.startswith("THROW"):
                state = "42000"
                self.last_refusal = sql.split("'")[1]
                raise sql_server_error(state, self.last_refusal, 51000)
            context = _CONTEXT.fullmatch(sql)
            assignment = _ASSIGNMENT.fullmatch(sql)
            if context:
                self.session_context[context[1]] = params.pop(0)
            elif sql.startswith("EXEC sys.sp_executesql @"):
                self._apply(variables[sql.split("@")[1]])
            elif assignment and sql != "SET NOCOUNT ON":
                name = (assignment[1] or assignment[2])[1:]
                value = assignment[3]
                if value and "?" in value:
                    variables["given"] = params.pop(0)
                    value = value.replace("?", "@given")
                variables[name] = self._value(value, variables) if value else None
            elif "SELECT" in sql:
                cursor = self.database.execute(sql, variables if "@" in sql else params)
                return Reply.rows(*cursor.fetchall())
            elif sql != "SET NOCOUNT ON":
                raise _not_modelled(sql)
        return Reply()

    def _apply(self, sql: str) -> None:
        created = _CREATE_USER.fullmatch(sql)
        altered = _ALTER_USER.fullmatch(sql)
        added = _ADD_MEMBER.fullmatch(sql)
        right = _RIGHT.fullmatch(sql)
        if created:
            self.rows(
                "INSERT INTO sys.database_principals VALUES (?, ?, ?)",
                _unquoted(created[1]),
                self._sid(_unquoted(created[2])),
                created[3],
            )
        elif altered:
            self.rows(
                "UPDATE sys.database_principals SET default_schema_name=? WHERE name=?",
                altered[2],
                _unquoted(altered[1]),
            )
        elif added:
            self.rows(
                "INSERT INTO sys.role_members VALUES (?, ?)",
                added[1],
                _unquoted(added[2]),
            )
        elif right:
            self.set_right(
                right[1],
                right[2].split(", "),
                right[3].replace("[ostv].", "ostv.")
                if "." in right[3]
                else right[3].strip("[]"),
                _unquoted(right[4]),
            )
        else:
            raise _not_modelled(sql)

    def set_right(self, kind: str, permissions, target: str, member: str) -> None:
        for permission in permissions:
            self.rows(
                "DELETE FROM sys.object_rights "
                "WHERE permission=? AND target=? AND member=?",
                permission,
                target,
                member,
            )
            self.rows(
                "INSERT INTO sys.object_rights VALUES (?, ?, ?, ?)",
                kind,
                permission,
                target,
                member,
            )
