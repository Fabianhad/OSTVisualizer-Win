"""Runs statements of the SQL layer on SQLite, so that a test sees which rows they
change and return instead of comparing their text.
The connection manager and the pyodbc protocol rules are the real ones of
``StrictSqlServer``; the tables come from the CREATE TABLE statements of the
canonical schema, with their NOT NULL, key and CHECK rules. Connections used one
after the other share the rows; what was not committed is rolled back.
Translated are string and type notation, ``DATEADD``, ``UPDATE``/``DELETE`` with
FROM, ``OUTPUT`` and ``TOP (n) WITH TIES``; ``SqliteCollaborationServer`` adds
``MERGE``, ``CHANGETABLE`` and the control flow of the edit-lock batch, whose
applock loop is modelled by ``ApplockTable`` with the lock mode the statement
names. A statement that the translation does not know raises ``SqliteServerError``.
SQLite is not SQL Server: locking between concurrent transactions, snapshot
isolation and whether the server accepts the text are not proved here.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta

from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from tests.helpers.sql.strict_sql_fakes import (
    Reply,
    StrictRawConnection,
    StrictSqlServer,
    count_parameter_markers,
    snapshot_transaction_rules,
)

DATABASE_GUID = "10000000-0000-0000-0000-000000000001"
FEED_EPOCH = "30000000-0000-0000-0000-000000000001"
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S.%f"
_COLLABORATION_TABLES = (
    "Sessions",
    "Presence",
    "Locks",
    "DatabaseMetadata",
    "ChangeFeedState",
    "ChangeLog",
    "ChangeTransactions",
)

_INSERT_SQL = "INSERT INTO {table} VALUES ({marks})"
_INSERT_CHANGE_SQL = "INSERT INTO ostv.ChangeLog ({names}) VALUES ({marks})"
_DELETE_JOINED_SQL = "DELETE FROM {1} WHERE rowid IN (SELECT {0}.rowid FROM {1} {2})"
_UPDATE_ALIASED_SQL = "UPDATE {table} AS {alias} SET {changes} {where}"
_UPDATE_TARGET_SQL = "UPDATE {} AS target SET {} WHERE target.[SessionId]=?"

_UNICODE_PREFIX = re.compile(r"\bN'")
_ALIASED_DELETE = re.compile(r"DELETE (\w+) FROM (\S+) (\1 .*)", re.DOTALL)
_ALIASED_UPDATE = re.compile(
    r"UPDATE (\w+) SET (.*?) FROM (\S+) \1 (?:JOIN (.*?) ON (.*?) )?WHERE (.*)",
    re.DOTALL,
)
_OUTPUT = re.compile(r"(UPDATE .*?) OUTPUT (.*?) ((?:FROM|WHERE) .*)", re.DOTALL)
_TOP = re.compile(r"SELECT TOP \((\d+)\)( WITH TIES)? ")
_MERGE = re.compile(
    r"MERGE (\S+) WITH \(HOLDLOCK\) AS target USING \(SELECT \? AS "
    r"\[SessionId\]\) AS source ON target\.\[SessionId\]=source\.\[SessionId\] "
    r"WHEN MATCHED THEN UPDATE SET (.*) WHEN NOT MATCHED THEN INSERT (.*)",
    re.DOTALL,
)
_CONDITION = re.compile(r"IF (NOT )?EXISTS \((.*)\) (SELECT -\d.*)", re.DOTALL)
_LOCK_BATCH = re.compile(
    r"SELECT -1 AS .*?; ELSE BEGIN (?P<cleanup>.*?); "
    r"(?P<session>IF NOT EXISTS .*?); ELSE (?P<other>IF EXISTS .*?); "
    r"ELSE BEGIN (?P<grant>.*); END END",
    re.DOTALL,
)
_JSON_COLUMN = re.compile(r"\[(\w+)\] \w+(?:\(\d+\))? '\$\.(\w+)'")


class SqliteServerError(AssertionError):
    pass


def _untranslated(sql: str) -> SqliteServerError:
    return SqliteServerError(f"untranslated statement: {sql[:200]}")


def _parameters_left(left) -> SqliteServerError:
    return SqliteServerError(f"parameters without a marker: {left!r}")


def _dateadd(unit: str, amount: int, moment: str) -> str:
    start = datetime.strptime(moment, _TIME_FORMAT)
    return (start + timedelta(**{f"{unit}s": int(amount)})).strftime(_TIME_FORMAT)


def _is_json(text: str) -> int:
    try:
        json.loads(text)
    except ValueError:
        return 0
    return 1


def _translated(sql: str) -> str:
    text = _UNICODE_PREFIX.sub("'", sql).replace("COUNT_BIG(", "COUNT(")
    text = re.sub(r"DATEADD\((second|day),", r"DATEADD('\1',", text)
    text = re.sub(r"CONVERT\(\w+(?:\(\d+\))?, ([^()]+)\)", r"\1", text)
    text = re.sub(r"\bCONVERT\(\w+(?:\(\d+\))?, ", "CONVERTED(", text)
    text = text.replace("@Requested ", "Requested ")
    text = re.sub(
        r"SELECT \* FROM \((VALUES .*?\))\) marker_values \([^)]*\)", r"\1", text
    )
    return text.replace(
        "CHANGETABLE(CHANGES [ostv].[ChangeTransactions], ?) ct",
        "(SELECT * FROM TrackedMarkers WHERE [SYS_CHANGE_VERSION]>?) ct",
    )


class _Connection(StrictRawConnection):
    def _finish(self, kind: str) -> None:
        super()._finish(kind)
        self.server.end_transaction(kind)

    def close(self):
        if not self.closed:
            self.server.end_transaction("rollback")
        super().close()


class SqliteServer(StrictSqlServer):
    """One database, "New" with the id 5, and a clock that only ``tick`` moves."""

    def __init__(self) -> None:
        super().__init__()
        self.now = datetime(2026, 1, 1, 12)
        self.database_ids = {"master": 1, "Other": 4, "New": 5}
        self.database = sqlite3.connect(":memory:", isolation_level=None)
        self.function("SYSUTCDATETIME", 0, lambda: self.now.strftime(_TIME_FORMAT))
        self.function("DATEADD", 3, _dateadd)
        self.function("CONVERTED", 1, lambda value: value)
        self.function("ORIGINAL_LOGIN", 0, lambda: "login")
        self.function("DB_ID", 0, lambda: 5)
        self.function("DB_ID", 1, self.database_ids.get)
        self.function("OBJECT_ID", 1, lambda name: name)
        self.database.create_function("ISJSON", 1, _is_json, deterministic=True)
        for schema in ("dbo", "ostv", "sys"):
            self.database.execute(f"ATTACH ':memory:' AS {schema}")
        self.table(
            "sys.database_recovery_status (database_id, database_guid)",
            (4, "another database"),
            (5, DATABASE_GUID),
        )

    def function(self, name: str, parameters: int, function) -> None:
        self.database.create_function(name, parameters, function)

    def table(self, definition: str, *rows: tuple) -> None:
        self.database.execute(f"CREATE TABLE {definition}")
        name, columns = definition.split(" ", 1)
        marks = ", ".join("?" * (columns.count(",") + 1))
        self.database.executemany(_INSERT_SQL.format(table=name, marks=marks), rows)

    def canonical_table(self, statement: str) -> None:
        """Runs one CREATE TABLE statement of the canonical schema."""
        lines = [
            line.rstrip(",")
            for line in _UNICODE_PREFIX.sub("'", statement).split("\n")[1:-1]
            if "FOREIGN KEY" not in line
        ]
        columns = ", ".join(lines)
        for server, sqlite in (
            ("rowversion NOT NULL", "rowversion"),
            ("int IDENTITY(1,1) NOT NULL", "int"),
            ("(max)", ""),
        ):
            columns = columns.replace(server, sqlite)
        self.database.execute(f"{statement.split(' (', 1)[0]} ({columns})")

    def tick(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def rows(self, sql: str, *params) -> list[tuple]:
        return self.database.execute(sql, params).fetchall()

    # -- connections ----------------------------------------------------
    def connect(self, connection_string, *, autocommit=False, timeout=0):
        super().connect(connection_string, autocommit=autocommit, timeout=timeout)
        connection = _Connection(self, len(self.connections), autocommit)
        self.connections[-1] = connection
        return connection

    def end_transaction(self, kind: str) -> None:
        if self.database.in_transaction:
            self.database.execute(kind.upper())

    # -- statements -----------------------------------------------------
    def dispatch(self, call) -> Reply:
        if any(matches(call.sql) for matches, _responder in self.rules):
            return super().dispatch(call)
        if not call.connection.autocommit and not self.database.in_transaction:
            self.database.execute("BEGIN")
        return self.answer(call, _translated(call.sql.strip()).rstrip(";"))

    def answer(self, call, sql: str) -> Reply:
        return self._run(sql, list(call.params))

    def _run(self, sql: str, params: list) -> Reply:
        """The statements of one batch; the last one answers."""
        declared = re.match(r"DECLARE (@\w+) bigint=(\S+); ", sql)
        if declared:
            sql = sql[declared.end() :].replace(declared[1], declared[2])
        reply = Reply()
        for statement in sql.split(";"):
            if not statement.strip():
                continue
            markers = count_parameter_markers(statement)
            reply = self._one(statement.strip(), params[:markers])
            params = params[markers:]
        if params:
            raise _parameters_left(params)
        return reply

    def _one(self, sql: str, params: list) -> Reply:
        delete = _ALIASED_DELETE.fullmatch(sql)
        if delete:
            sql = _DELETE_JOINED_SQL.format(*delete.groups())
        output = _OUTPUT.fullmatch(sql)
        returned = ""
        if output:
            sql = f"{output[1]} {output[3]}"
            returned = " RETURNING " + output[2].replace("INSERTED.", "")
        update = _ALIASED_UPDATE.fullmatch(sql)
        if update:
            alias, changes, table, joined, on, where = update.groups()
            sql = _UPDATE_ALIASED_SQL.format(
                table=table,
                alias=alias,
                changes=changes,
                where=(
                    f"FROM {joined} WHERE {on} AND {where}"
                    if joined
                    else f"WHERE {where}"
                ),
            )
        top = _TOP.match(sql)
        if top:
            sql = "SELECT " + sql[top.end() :]
        if "@" in sql or "CONVERT(" in sql or " TOP " in sql:
            raise _untranslated(sql)
        cursor = self.database.execute(sql + returned, params)
        if cursor.description is None:
            return Reply.dml(cursor.rowcount)
        rows = cursor.fetchall()
        if top and len(rows) > int(top[1]):
            last = rows[int(top[1]) - 1][0]
            rows = [
                row
                for index, row in enumerate(rows)
                if index < int(top[1]) or (top[2] and row[0] == last)
            ]
        return Reply.rows(*rows)


class SqliteCollaborationServer(SqliteServer):
    """The collaboration tables with one registered database."""

    def __init__(self) -> None:
        super().__init__()
        self.current_version = 0
        self.minimum_version = 0
        self.change_tracking_minimum = lambda: self.minimum_version
        snapshot_transaction_rules(self)
        self.function(
            "CHANGE_TRACKING_CURRENT_VERSION", 0, lambda: self.current_version
        )
        self.function("CHANGE_TRACKING_MIN_VALID_VERSION", 1, self._minimum_version_of)
        for statement in SQL_SCHEMA_V1.statements:
            if statement.startswith(
                tuple(f"CREATE TABLE [ostv].[{t}]" for t in _COLLABORATION_TABLES)
            ):
                self.canonical_table(statement)
        self.table(
            "temp.TrackedMarkers "
            "([TransactionId], [SYS_CHANGE_VERSION], [SYS_CHANGE_OPERATION])"
        )
        self.rows(
            "INSERT INTO ostv.DatabaseMetadata (DatabaseGuid, Product, "
            "SchemaVersion, CreatedBy, LastMigratedAt, LastMigratedBy) "
            "VALUES (?, 'OST Visualizer', 1, 'x', 'x', 'x')",
            DATABASE_GUID,
        )
        self.rows("INSERT INTO ostv.ChangeFeedState VALUES (1, ?)", FEED_EPOCH)

    def _minimum_version_of(self, table: str) -> int | None:
        return self.minimum_version if table == "ostv.ChangeTransactions" else None

    def commit_changes(self, version: int, operation_id: str, *changes: dict) -> None:
        """One committed transaction: its tracked marker and its change log rows."""
        self.current_version = max(self.current_version, version)
        self.database.execute(
            "INSERT INTO TrackedMarkers VALUES (?, ?, 'I')", (operation_id, version)
        )
        self.database.execute(
            "INSERT INTO ostv.ChangeTransactions (TransactionId, DatabaseGuid, "
            "OperationType, RequestHash, ResultFormatVersion, ResultPayload) "
            "VALUES (?, ?, 'plan', 'hash', 1, '{}')",
            (operation_id, DATABASE_GUID),
        )
        for change in changes:
            row = {
                "TransactionId": operation_id,
                "DatabaseGuid": DATABASE_GUID,
                "ResourceType": "takeoff",
                "Operation": "update",
                **change,
            }
            names = ", ".join(row)
            marks = ", ".join("?" * len(row))
            self.database.execute(
                _INSERT_CHANGE_SQL.format(names=names, marks=marks),
                tuple(row.values()),
            )

    def answer(self, call, sql: str) -> Reply:
        if "DECLARE @Requested TABLE" in call.sql:
            return self._acquire_locks(call, sql)
        if sql.startswith("MERGE"):
            return self._merge(sql, call.params)
        return super().answer(call, sql)

    def _merge(self, sql: str, params: tuple) -> Reply:
        merge = _MERGE.fullmatch(sql)
        if merge is None:
            raise _untranslated(sql)
        session_id, *values = params
        markers = count_parameter_markers(merge[2])
        updated = self._one(
            _UPDATE_TARGET_SQL.format(merge[1], merge[2]),
            [*values[:markers], session_id],
        )
        if updated.affected == 0:
            self._one(f"INSERT INTO {merge[1]} {merge[3]}", values[markers:])
        return Reply()

    def _acquire_locks(self, call, sql: str) -> Reply:
        mode = re.search(r"@LockMode='(\w+)'", sql)[1]
        requested = json.loads(call.params[0])
        for item in requested:
            resource = f"OSTV:{item['resource_type']}:{item['resource_id']}"
            if self.applocks.acquire(call.connection, resource, mode) < 0:
                return Reply.rows((-1, -1, None, None))
        columns = _JSON_COLUMN.findall(sql)
        names = ", ".join(f"[{name}]" for name, _key in columns)
        self.database.execute("DROP TABLE IF EXISTS temp.Requested")
        self.database.execute(f"CREATE TEMP TABLE Requested ({names})")
        self.database.executemany(
            _INSERT_SQL.format(table="Requested", marks=", ".join("?" * len(columns))),
            [[item[key] for _name, key in columns] for item in requested],
        )
        batch = _LOCK_BATCH.search(sql)
        if batch is None:
            raise _untranslated(sql)
        params = list(call.params[1:])
        self._run(batch["cleanup"], [])
        for part in (batch["session"], batch["other"]):
            negated, condition, answer = _CONDITION.fullmatch(part).groups()
            asked = count_parameter_markers(condition)
            answered = asked + count_parameter_markers(answer)
            found = bool(self._one(condition, params[:asked]).result_sets[0])
            if found != bool(negated):
                return self._one(answer, params[asked:answered])
            params = params[answered:]
        return self._run(batch["grant"], params)
