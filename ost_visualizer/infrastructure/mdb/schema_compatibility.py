import contextvars
import logging
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar

import pyodbc

from ...application.dtos.unread_tables import unread_records_message
from ...shared.texts import (
    SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED_COLUMN,
    SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED_TABLE,
)

if TYPE_CHECKING:
    from ..database.connection_wrapper import ConnectionWrapper

_COLUMN_READ_ERRORS_RAISE = contextvars.ContextVar(
    "mdb_column_read_errors_raise", default=False
)
_READ_ERRORS_RAISE = contextvars.ContextVar("mdb_read_errors_raise", default=False)
_UNREAD_TABLES = contextvars.ContextVar("mdb_unread_tables", default=None)


@contextmanager
def column_read_errors_raised() -> Generator[None, None, None]:
    token = _COLUMN_READ_ERRORS_RAISE.set(True)
    try:
        yield
    finally:
        _COLUMN_READ_ERRORS_RAISE.reset(token)


@contextmanager
def read_errors_raised() -> Generator[None, None, None]:
    token = _READ_ERRORS_RAISE.set(True)
    try:
        with column_read_errors_raised():
            yield
    finally:
        _READ_ERRORS_RAISE.reset(token)


def are_read_errors_raised() -> bool:
    return _READ_ERRORS_RAISE.get()


@contextmanager
def unread_tables_noted() -> Generator[set[str], None, None]:
    unread: set[str] = set()
    token = _UNREAD_TABLES.set(unread)
    try:
        yield unread
    finally:
        _UNREAD_TABLES.reset(token)


def note_unread_table(table_name: str) -> None:
    unread = _UNREAD_TABLES.get()
    if unread is not None:
        unread.add(table_name)


class MdbReadError(pyodbc.Error):
    def __init__(self, error: pyodbc.Error, table: str) -> None:
        super().__init__(*error.args)
        self.table = table

    def __str__(self) -> str:
        return unread_records_message(self.table)


def naming_the_unread_table(
    error: Exception, connection: "ConnectionWrapper"
) -> Exception:
    if (
        not isinstance(error, pyodbc.Error)
        or connection.failed_read is None
        or connection.failed_read[0] is not error
    ):
        return error
    return MdbReadError(*connection.failed_read)


class UnsupportedMdbSchemaError(RuntimeError):
    """Raised when an MDB schema cannot satisfy the supported contract."""


@dataclass
class MdbCompatibilityReport:
    missing_optional_columns: set[str] = field(default_factory=set)
    missing_required_columns: set[str] = field(default_factory=set)
    detected_tables: set[str] = field(default_factory=set)
    detected_schema_notes: set[str] = field(default_factory=set)


class MdbSchemaInspector:
    _logged_optional_write_skips: ClassVar[set[str]] = set()

    def __init__(
        self,
        connection: "pyodbc.Connection",
        logger: logging.Logger | None = None,
        *,
        strict: bool = False,
    ) -> None:
        self.connection = connection
        self._strict = strict
        self.logger = logger or logging.getLogger(__name__)
        self.report = MdbCompatibilityReport()
        self._table_columns: dict[str, set[str]] = {}
        self._unread: dict[str, MdbReadError] = {}
        self._tables: set[str] | None = None

    def table_exists(self, table_name: str) -> bool:
        return bool(self.get_columns(table_name)) or table_name in self._get_tables()

    def column_exists(self, table_name: str, column_name: str) -> bool:
        return column_name in self.get_columns(table_name)

    def get_columns(self, table_name: str) -> set[str]:
        if table_name not in self._table_columns:
            with self.connection.cursor() as cursor:
                try:
                    rows = cursor.columns(table=table_name).fetchall()
                except pyodbc.Error as exc:
                    unread = MdbReadError(exc, table_name)
                    if self._strict or _COLUMN_READ_ERRORS_RAISE.get():
                        raise unread from exc
                    self._unread[table_name] = unread
                    note_unread_table(table_name)
                    rows = []
            self._table_columns[table_name] = {row.column_name for row in rows}
        return self._table_columns[table_name]

    def require_table(self, table_name: str) -> None:
        if self.table_exists(table_name):
            return
        message = SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED_TABLE.format(
            table_name=table_name
        )
        raise UnsupportedMdbSchemaError(message)

    def require_column(self, table_name: str, column_name: str) -> None:
        self.require_table(table_name)
        if self.column_exists(table_name, column_name):
            return
        if table_name in self._unread:
            raise self._unread[table_name]
        key = f"{table_name}.{column_name}"
        self.report.missing_required_columns.add(key)
        message = SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED_COLUMN.format(
            key=key
        )
        raise UnsupportedMdbSchemaError(message)

    def optional_column(
        self,
        table_name: str,
        column_name: str,
        default_sql: str,
        alias: str | None = None,
    ) -> str:
        alias_name = alias or column_name
        if self.column_exists(table_name, column_name):
            if alias_name == column_name:
                return f"[{column_name}]"
            return f"[{column_name}] AS [{alias_name}]"
        key = f"{table_name}.{column_name}"
        self.report.missing_optional_columns.add(key)
        return f"{default_sql} AS [{alias_name}]"

    def optional_table_missing(self, table_name: str) -> bool:
        if self.table_exists(table_name):
            return False
        self.report.detected_schema_notes.add(f"missing optional table {table_name}")
        return True

    def log_optional_write_skip(
        self, table_name: str, column_name: str, operation: str
    ) -> None:
        database_key = self._database_key()
        key = f"{database_key}:{table_name}.{column_name}:{operation}"
        if key in self._logged_optional_write_skips:
            return
        self._logged_optional_write_skips.add(key)
        self.logger.warning(
            "Skipping optional MDB write during %s because %s.%s is unavailable.",
            operation,
            table_name,
            column_name,
        )

    def order_by_existing(
        self,
        table_name: str,
        columns: tuple[str, ...],
        fallback: str,
    ) -> str:
        order_columns = [
            f"[{column}]"
            for column in columns
            if self.column_exists(table_name, column)
        ]
        return ", ".join(order_columns) if order_columns else fallback

    def _get_tables(self) -> set[str]:
        if self._tables is None:
            with self.connection.cursor() as cursor:
                try:
                    rows = cursor.tables(tableType="TABLE").fetchall()
                except pyodbc.Error as exc:
                    raise MdbReadError(exc, "") from exc
            self._tables = {row.table_name for row in rows}
            self.report.detected_tables.update(self._tables)
        return self._tables

    def _database_key(self) -> str:
        try:
            value = self.connection.getinfo(pyodbc.SQL_DATABASE_NAME)
        except (AttributeError, pyodbc.Error):
            return str(id(self.connection))
        return str(value) if value else str(id(self.connection))
