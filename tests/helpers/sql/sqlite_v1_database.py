"""A sqlite database with exactly the tables and columns of the SQL v1 model.

The shared MDB components run unchanged on SQL Server through
``SqlProjectWriter`` / ``SqlProjectReader`` with ``CurrentSqlWriteSchema``.
This harness lets those real classes, with their real schema helper, run
their data statements against generated rows: only the connection is
replaced, and the few T-SQL spellings the components emit are rewritten to
sqlite. Statements are recorded so a test can see what reached the database.
Limits: sqlite is not SQL Server. The collaboration bookkeeping
(``[ostv]`` tables, entity versions, the change log, lock consumption) is
T-SQL and is covered by the two-session model and the strict fakes instead.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager

from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.sql.reader import SqlProjectReader
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from ost_visualizer.infrastructure.sql.writer import SqlProjectWriter

V1_MODEL = SQL_SCHEMA_V1.core_schema

_TSQL_REWRITES = (
    (re.compile(r"\[dbo\]\."), ""),
    (re.compile(r"\s+WITH\s*\((?:UPDLOCK|HOLDLOCK|ROWLOCK|NOLOCK|,|\s)+\)"), ""),
    (re.compile(r"\bISNULL\("), "IFNULL("),
)
_OUTPUT_INSERTED = re.compile(
    r"\s+OUTPUT\s+((?:INSERTED\.\[\w+\](?:\s*,\s*)?)+)\s+(VALUES|SELECT)\b"
)
_TOP = re.compile(r"\bSELECT\s+TOP\s*\(?\s*(\d+)\s*\)?\s+")


def _sqlite_type(access_type: str) -> str:
    if access_type == "COUNTER":
        return "INTEGER PRIMARY KEY"
    if access_type in {"INTEGER", "SMALLINT", "YESNO"}:
        return "INTEGER"
    if access_type == "DOUBLE":
        return "REAL"
    if access_type == "IMAGE":
        return "BLOB"
    return "TEXT"


def create_v1_database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    for table in V1_MODEL.tables:
        columns = ", ".join(
            f"[{column.name}] {_sqlite_type(column.access_type)}"
            for column in table.columns
        )
        connection.execute(f"CREATE TABLE [{table.name}] ({columns})")
    connection.commit()
    return connection


def to_sqlite(sql: str) -> str:
    for pattern, replacement in _TSQL_REWRITES:
        sql = pattern.sub(replacement, sql)
    output = _OUTPUT_INSERTED.search(sql)
    if output is not None:
        returning = output.group(1).replace("INSERTED.", "")
        sql = (
            sql[: output.start()]
            + f" {output.group(2)}"
            + sql[output.end() :]
            + f" RETURNING {returning}"
        )
    top = _TOP.search(sql)
    if top is not None:
        sql = sql[: top.start()] + "SELECT " + sql[top.end() :]
        sql = f"{sql.rstrip().rstrip(';')} LIMIT {top.group(1)}"
    return sql


_INSERT_SQL = "INSERT INTO [{table}] ({columns}) VALUES ({marks})"
_INSERT_DEFAULTS_SQL = "INSERT INTO [{table}] DEFAULT VALUES"
_SELECT_ROWS_SQL = "SELECT * FROM [{table}]{where}"
_COUNT_ROWS_SQL = "SELECT COUNT(*) FROM [{table}]{where}"


class _Row:
    def __init__(self, columns, values) -> None:
        self._values = tuple(values)
        self._by_name = dict(zip(columns, self._values, strict=False))

    def __getitem__(self, index):
        return self._values[index]

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __eq__(self, other) -> bool:
        return tuple(self) == tuple(other)

    def __hash__(self) -> int:
        return hash(self._values)

    def __getattr__(self, name):
        try:
            return self._by_name[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


class _Cursor:
    def __init__(self, database: V1SqliteDatabase) -> None:
        self._database = database
        self._cursor: sqlite3.Cursor | None = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self) -> None:
        self._cursor = None

    def execute(self, sql, *params):
        if len(params) == 1 and isinstance(params[0], (list, tuple)):
            params = tuple(params[0])
        translated = to_sqlite(sql)
        self._database.statements.append(translated)
        self._cursor = self._database.connection.execute(translated, params)
        return self

    def _wrap(self, row):
        if row is None or self._cursor is None or self._cursor.description is None:
            return row
        return _Row([item[0] for item in self._cursor.description], row)

    def fetchone(self):
        return None if self._cursor is None else self._wrap(self._cursor.fetchone())

    def fetchall(self):
        if self._cursor is None:
            return []
        return [self._wrap(row) for row in self._cursor.fetchall()]

    def fetchmany(self, size=1):
        if self._cursor is None:
            return []
        return [self._wrap(row) for row in self._cursor.fetchmany(size)]

    def nextset(self):
        return False

    @property
    def rowcount(self):
        return -1 if self._cursor is None else self._cursor.rowcount

    @property
    def connection(self):
        return _Lease(self._database)

    @property
    def description(self):
        return None if self._cursor is None else self._cursor.description


class _Lease:
    def __init__(self, database: V1SqliteDatabase) -> None:
        self._database = database

    def cursor(self):
        return _Cursor(self._database)

    def execute(self, sql, *params):
        return self.cursor().execute(sql, *params)

    def commit(self) -> None:
        self._database.connection.commit()

    def rollback(self) -> None:
        self._database.connection.rollback()


class V1SqliteDatabase:
    """One generated v1 database shared by every writer and reader of a test."""

    def __init__(self) -> None:
        self.connection = create_v1_database()
        self.statements: list[str] = []

    @contextmanager
    def lease(self):
        lease = _Lease(self)
        try:
            yield lease
            lease.commit()
        except BaseException:
            lease.rollback()
            raise

    def insert(self, table: str, **values) -> int:
        if values:
            columns = ", ".join(f"[{name}]" for name in values)
            marks = ", ".join("?" for _name in values)
            sql = _INSERT_SQL.format(table=table, columns=columns, marks=marks)
        else:
            sql = _INSERT_DEFAULTS_SQL.format(table=table)
        cursor = self.connection.execute(sql, tuple(values.values()))
        self.connection.commit()
        return int(cursor.lastrowid)

    def rows(self, table: str, where: str = "", *params) -> list[tuple]:
        sql = _SELECT_ROWS_SQL.format(
            table=table, where=f" WHERE {where}" if where else ""
        )
        return self.connection.execute(sql, params).fetchall()

    def count(self, table: str, where: str = "", *params) -> int:
        sql = _COUNT_ROWS_SQL.format(
            table=table, where=f" WHERE {where}" if where else ""
        )
        return int(self.connection.execute(sql, params).fetchone()[0])

    def close(self) -> None:
        self.connection.close()


def _parents() -> dict[str, dict[str, str]]:
    parents: dict[str, dict[str, str]] = {}
    for key in V1_MODEL.foreign_keys:
        parents.setdefault(key.child_table, {})[key.child_column] = key.parent_table
    return parents


def bid_owned_tables() -> tuple[str, ...]:
    """Every v1 table whose rows belong to one bid, directly through
    ``BidUID`` or through a parent row that does, in insertion order."""
    parents = _parents()
    owned: dict[str, None] = {"Bids": None}
    changed = True
    while changed:
        changed = False
        for table in V1_MODEL.tables:
            if table.name in owned:
                continue
            columns = {column.name for column in table.columns}
            links = parents.get(table.name, {})
            if "BidUID" in columns or any(parent in owned for parent in links.values()):
                waiting = [
                    parent
                    for parent in links.values()
                    if parent != table.name
                    and parent not in owned
                    and _is_bid_owned(parent, parents)
                ]
                if not waiting:
                    owned[table.name] = None
                    changed = True
    return tuple(owned)


def _is_bid_owned(table: str, parents, seen=frozenset()) -> bool:
    columns = {column.name for column in V1_MODEL.table(table).columns}
    if table == "Bids" or "BidUID" in columns:
        return True
    return any(
        parent not in seen and _is_bid_owned(parent, parents, seen | {table})
        for parent in parents.get(table, {}).values()
    )


def seed_bid_tree(database: V1SqliteDatabase, bid_uid: int, shared: dict) -> dict:
    """Insert the bid and one generated row in every table it owns; foreign
    keys point at this bid's rows or at the shared global rows."""
    parents = _parents()
    rows: dict[str, int] = {}
    for table in bid_owned_tables():
        values = {}
        if table == "Bids":
            values = {"UID": bid_uid, "JobName": f"Bid {bid_uid}"}
        columns = {column.name for column in V1_MODEL.table(table).columns}
        if "BidUID" in columns:
            values["BidUID"] = bid_uid
        for column, parent in parents.get(table, {}).items():
            if parent in rows:
                values[column] = rows[parent]
            elif parent in shared:
                values[column] = shared[parent]
        rows[table] = database.insert(table, **values)
    return rows


def seed_global_rows(database: V1SqliteDatabase) -> dict:
    owned = set(bid_owned_tables())
    return {
        table.name: database.insert(table.name)
        for table in V1_MODEL.tables
        if table.name not in owned
    }


def sql_writer_on(database: V1SqliteDatabase):
    """The real SqlProjectWriter, its real schema helper, on the database."""

    class _Writer(SqlProjectWriter):
        @contextmanager
        def _connection(self, database_id):
            del database_id
            with database.lease() as lease:
                yield lease

    return _Writer(
        DatabaseDescriptorRegistry(),
        credential_store=None,
        session_registry=DatabaseSessionRegistry(),
    )


def sql_reader_on(database: V1SqliteDatabase):
    """The real SqlProjectReader, its real schema helper, on the database."""

    class _Reader(SqlProjectReader):
        @contextmanager
        def _connection(self, database_id):
            del database_id
            with database.lease() as lease:
                yield lease

    return _Reader(DatabaseDescriptorRegistry(), credential_store=None)
