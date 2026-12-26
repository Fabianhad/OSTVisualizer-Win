from __future__ import annotations

import re
from typing import Protocol

import pyodbc

from ..errors import this_database_cursor_does_not_accept

_READ_TABLE = re.compile(r"\s*SELECT\b.*?\bFROM\s+[(\s]*\[?(\w+)", re.DOTALL)


class ICursorOwner(Protocol):
    failed_read: tuple[pyodbc.Error, str] | None

    def _unregister_cursor(self, cursor: CursorLease) -> None: ...


class CursorLease:
    def __init__(self, owner: ICursorOwner, cursor: pyodbc.Cursor) -> None:
        self._owner = owner
        self._cursor = cursor
        self._closed = False
        self._statement = ""
        self._columns_table = ""

    def __enter__(self) -> CursorLease:
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.close()

    def _note_failed_read(self, error: pyodbc.Error) -> None:
        read = _READ_TABLE.match(self._statement)
        table = self._columns_table or (read[1] if read else "")
        if table:
            self._owner.failed_read = error, table

    def execute(self, sql: str, *args) -> CursorLease:
        self._statement = sql
        self._columns_table = ""
        try:
            self._cursor.execute(sql, *args)
        except pyodbc.Error as exc:
            self._note_failed_read(exc)
            raise
        return self

    def columns(self, table: str) -> CursorLease:
        self._columns_table = table
        try:
            self._cursor.columns(table=table)
        except pyodbc.Error as exc:
            self._note_failed_read(exc)
            raise
        return self

    def tables(self, *args, **kwargs) -> CursorLease:
        self._cursor.tables(*args, **kwargs)
        return self

    def fetchone(self):
        try:
            return self._cursor.fetchone()
        except pyodbc.Error as exc:
            self._note_failed_read(exc)
            raise

    def fetchall(self):
        try:
            return self._cursor.fetchall()
        except pyodbc.Error as exc:
            self._note_failed_read(exc)
            raise

    def nextset(self) -> bool:
        return bool(self._cursor.nextset())

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._cursor.close()
        finally:
            self._owner._unregister_cursor(self)

    @property
    def connection(self) -> ICursorOwner:
        return self._owner

    @property
    def description(self):
        return self._cursor.description

    @property
    def rowcount(self):
        return self._cursor.rowcount


class ConnectionWrapper:
    def __init__(self, connection, *, accepts_cursor_options: bool = True) -> None:
        self._conn = connection
        self._accepts_cursor_options = accepts_cursor_options
        self._open_cursors: list[CursorLease] = []
        self.rollback_failed = False
        self.failed_read: tuple[pyodbc.Error, str] | None = None

    def cursor(self, *args, **cursor_options) -> CursorLease:
        if not self._accepts_cursor_options and (args or cursor_options):
            raise this_database_cursor_does_not_accept()
        raw_cursor = (
            self._conn.cursor(*args, **cursor_options)
            if self._accepts_cursor_options
            else self._conn.cursor()
        )
        cursor = CursorLease(self, raw_cursor)
        self._open_cursors.append(cursor)
        return cursor

    def _unregister_cursor(self, cursor: CursorLease) -> None:
        if cursor in self._open_cursors:
            self._open_cursors.remove(cursor)

    def close_cursors(self) -> list[pyodbc.Error]:
        errors = []
        for cursor in list(self._open_cursors):
            try:
                cursor.close()
            except pyodbc.Error as exc:
                errors.append(exc)
        return errors

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        try:
            self._conn.rollback()
        except BaseException as exc:
            if isinstance(exc, pyodbc.Error) or not isinstance(exc, Exception):
                self.rollback_failed = True
            raise

    def getinfo(self, info_type: int):
        return self._conn.getinfo(info_type)
