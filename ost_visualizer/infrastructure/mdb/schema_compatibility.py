import logging
from dataclasses import dataclass, field
from typing import ClassVar

import pyodbc

from ...shared.texts import (
    SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED,
    SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED_2,
)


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
    ) -> None:
        self.connection = connection
        self.logger = logger or logging.getLogger(__name__)
        self.report = MdbCompatibilityReport()
        self._table_columns: dict[str, set[str]] = {}
        self._tables: set[str] | None = None

    def table_exists(self, table_name: str) -> bool:
        return table_name in self._get_tables() or bool(self.get_columns(table_name))

    def column_exists(self, table_name: str, column_name: str) -> bool:
        return column_name in self.get_columns(table_name)

    def get_columns(self, table_name: str) -> set[str]:
        if table_name not in self._table_columns:
            with self.connection.cursor() as cursor:
                try:
                    rows = cursor.columns(table=table_name).fetchall()
                except pyodbc.Error:
                    rows = []
            self._table_columns[table_name] = {row.column_name for row in rows}
        return self._table_columns[table_name]

    def require_table(self, table_name: str) -> None:
        if self.table_exists(table_name):
            return
        message = (
            SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED.format(
                table_name=table_name
            )
        )
        raise UnsupportedMdbSchemaError(message)

    def require_column(self, table_name: str, column_name: str) -> None:
        self.require_table(table_name)
        if self.column_exists(table_name, column_name):
            return
        key = f"{table_name}.{column_name}"
        self.report.missing_required_columns.add(key)
        message = (
            SCHEMA_COMPATIBILITY_MESSAGE_THIS_OST_DATABASE_IS_MISSING_REQUIRED_2.format(
                key=key
            )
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
                except pyodbc.Error:
                    rows = []
            self._tables = {row.table_name for row in rows}
            self.report.detected_tables.update(self._tables)
        return self._tables

    def _database_key(self) -> str:
        try:
            value = self.connection.getinfo(pyodbc.SQL_DATABASE_NAME)
        except (AttributeError, pyodbc.Error):
            return str(id(self.connection))
        return str(value) if value else str(id(self.connection))
