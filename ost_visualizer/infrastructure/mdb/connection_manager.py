import logging
import os
import threading
from collections.abc import Generator
from contextlib import contextmanager

import pyodbc

from ...application.interfaces.i_database_maintenance import DatabaseMaintenanceError
from ...application.interfaces.i_mdb_connection_manager import (
    DatabaseConnectionUnavailableError,
)
from ...shared.texts import (
    CONNECTION_MANAGER_LOG_THE_MDB_CONNECTION_COULD_NOT_BE,
    CONNECTION_MANAGER_LOG_THE_MDB_READ_LEASE_ON_THE,
    CONNECTION_MANAGER_MESSAGE_CLOSE_ON_SCREEN_TAKEOFF_BEFORE_DATABASE,
    CONNECTION_MANAGER_MESSAGE_MICROSOFT_ACCESS_CANNOT_OPEN_ANOTHER_DATABASE,
    CONNECTION_MANAGER_MESSAGE_THE_DATABASE_HAS_ACTIVE_OPERATIONS_TRY,
    CONNECTION_MANAGER_MESSAGE_THE_DATABASE_IS_TEMPORARILY_CLOSED_FOR,
)
from ..database.connection_wrapper import ConnectionWrapper
from ..errors import (
    failed_to_close_mdb_connections,
    nested_mdb_connection_leases_must_use,
    shared_mdb_connection_failed_its_health,
    shared_mdb_connection_is_unusable_after,
)

logger = logging.getLogger(__name__)
ACCESS_CLIENT_TASK_EXHAUSTED_MESSAGE = (
    CONNECTION_MANAGER_MESSAGE_MICROSOFT_ACCESS_CANNOT_OPEN_ANOTHER_DATABASE
)


class WriteBlockedError(Exception):
    """Raised when an MDB write is attempted while writes are blocked."""


def _database_writes_are_blocked_while_ost() -> WriteBlockedError:
    return WriteBlockedError("Database writes are blocked while OST is active")


def _rollback_borrowed_write_lease(wrapper: ConnectionWrapper, interrupt) -> None:
    try:
        wrapper.rollback()
    except Exception:
        if interrupt is None:
            raise
        logger.error(
            CONNECTION_MANAGER_LOG_THE_MDB_READ_LEASE_ON_THE.format(
                error_type=type(interrupt).__name__
            ),
            exc_info=True,
        )


def _log_eviction_close_failure(close_error: Exception) -> None:
    logger.warning(
        CONNECTION_MANAGER_LOG_THE_MDB_CONNECTION_COULD_NOT_BE.format(
            error_type=type(close_error).__name__
        )
    )


class MdbConnectionManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._read_conns: dict[str, pyodbc.Connection] = {}
        self._write_conns: dict[str, pyodbc.Connection] = {}
        self._path_locks = {}
        self._active_leases: dict[str, tuple[bool, int]] = {}
        self._unhealthy_connection_ids: set[int] = set()
        self._deferred_eviction_ids: set[int] = set()
        self._writer_read_paths: set[str] = set()
        self._write_blocked = False
        self._maintenance_paths: set[str] = set()

    @contextmanager
    def maintenance(self, db_path: str):
        key = os.path.normcase(os.path.abspath(db_path))
        with self._lock:
            if self._write_blocked:
                raise WriteBlockedError(
                    CONNECTION_MANAGER_MESSAGE_CLOSE_ON_SCREEN_TAKEOFF_BEFORE_DATABASE
                )
            if key in self._maintenance_paths or any(
                os.path.normcase(path) == key for path in self._active_leases
            ):
                raise DatabaseMaintenanceError(
                    CONNECTION_MANAGER_MESSAGE_THE_DATABASE_HAS_ACTIVE_OPERATIONS_TRY
                )
            self._maintenance_paths.add(key)
            paths = {db_path} | {
                path
                for path in set(self._read_conns) | set(self._write_conns)
                if os.path.normcase(path) == key
            }
        try:
            for path in paths:
                self.close_database(path)
            yield
        finally:
            with self._lock:
                self._maintenance_paths.remove(key)

    def set_write_blocked(self, blocked: bool) -> None:
        with self._lock:
            self._write_blocked = blocked
        if blocked:
            self.close_write_connections()

    def is_write_blocked(self) -> bool:
        with self._lock:
            return self._write_blocked

    @contextmanager
    def connection(
        self, db_path: str, autocommit: bool = True
    ) -> Generator[ConnectionWrapper, None, None]:
        abs_path = os.path.normcase(os.path.abspath(db_path))
        path_lock = self._get_path_lock(abs_path)
        with path_lock:
            with self._lock:
                conn, pool, borrowed_write_connection = self._lease_connection(
                    abs_path, autocommit
                )
            wrapper = ConnectionWrapper(conn)
            cursor_cleanup_errors = []
            interrupt = None
            try:
                try:
                    yield wrapper
                except BaseException as caught:
                    if not isinstance(caught, Exception):
                        interrupt = caught
                    raise
                finally:
                    cursor_cleanup_errors = wrapper.close_cursors()
                    if borrowed_write_connection:
                        _rollback_borrowed_write_lease(wrapper, interrupt)
            except BaseException as operation_error:
                is_driver_error = isinstance(operation_error, pyodbc.Error)
                if isinstance(operation_error, Exception) and not is_driver_error:
                    raise
                should_replace = wrapper.rollback_failed or (
                    is_driver_error
                    and self._connection_requires_replacement(conn, operation_error)
                )
                if should_replace:
                    with self._lock:
                        self._condemn_failed_lease_connection(
                            abs_path, pool, conn, operation_error
                        )
                raise
            finally:
                with self._lock:
                    self._release_lease(abs_path, pool, conn, cursor_cleanup_errors)

    def _lease_connection(self, abs_path: str, autocommit: bool):
        if os.path.normcase(abs_path) in self._maintenance_paths:
            raise RuntimeError(
                CONNECTION_MANAGER_MESSAGE_THE_DATABASE_IS_TEMPORARILY_CLOSED_FOR
            )
        if not autocommit and self._write_blocked:
            raise _database_writes_are_blocked_while_ost()
        active_lease = self._active_leases.get(abs_path)
        if active_lease is not None and active_lease[0] != autocommit:
            raise nested_mdb_connection_leases_must_use()
        pool, conn, borrowed_write_connection = self._pooled_connection(
            abs_path, autocommit
        )
        if conn is not None and id(conn) in self._unhealthy_connection_ids:
            if active_lease is not None:
                raise shared_mdb_connection_is_unusable_after()
            pool = self._discard_pooled_connection(
                pool, abs_path, borrowed_write_connection
            )
            conn = None
            borrowed_write_connection = False
        if conn is not None:
            try:
                conn.cursor().close()
            except pyodbc.Error as probe_error:
                self._unhealthy_connection_ids.add(id(conn))
                if active_lease is not None:
                    self._deferred_eviction_ids.add(id(conn))
                    raise shared_mdb_connection_failed_its_health() from probe_error
                pool = self._discard_pooled_connection(
                    pool, abs_path, borrowed_write_connection
                )
                conn = None
                borrowed_write_connection = False
        if conn is None:
            conn = self._open_access_connection(abs_path, autocommit)
            pool[abs_path] = conn
        elif not autocommit and active_lease is None:
            conn = self._renewed_write_connection(abs_path)
        lease_depth = active_lease[1] + 1 if active_lease is not None else 1
        self._active_leases[abs_path] = (autocommit, lease_depth)
        return conn, pool, borrowed_write_connection

    def _renewed_write_connection(self, abs_path: str):
        fresh = self._open_access_connection(abs_path, autocommit=False)
        try:
            self._close_single(self._write_conns, abs_path)
        except BaseException:
            fresh.close()
            raise
        self._write_conns[abs_path] = fresh
        return fresh

    def _pooled_connection(self, abs_path: str, autocommit: bool):
        if autocommit and abs_path in self._writer_read_paths:
            conn = self._write_conns.get(abs_path)
            if conn is None:
                self._close_single(self._read_conns, abs_path)
                self._writer_read_paths.discard(abs_path)
                return self._read_conns, None, False
            return self._write_conns, conn, True
        pool = self._read_conns if autocommit else self._write_conns
        conn = pool.get(abs_path)
        if autocommit and conn is None:
            conn = self._write_conns.get(abs_path)
            if conn is not None:
                return self._write_conns, conn, True
        return pool, conn, False

    def _discard_pooled_connection(
        self, pool: dict, abs_path: str, borrowed_write_connection: bool
    ) -> dict:
        self._close_single(pool, abs_path)
        if borrowed_write_connection:
            self._close_single(self._read_conns, abs_path)
            self._writer_read_paths.discard(abs_path)
            return self._read_conns
        return pool

    def _open_access_connection(self, abs_path: str, autocommit: bool):
        conn_str = (
            f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={abs_path};"
        )
        try:
            return pyodbc.connect(conn_str, autocommit=autocommit)
        except pyodbc.OperationalError as exc:
            if self._is_client_task_exhaustion(exc):
                raise DatabaseConnectionUnavailableError(
                    ACCESS_CLIENT_TASK_EXHAUSTED_MESSAGE
                ) from exc
            raise

    def _condemn_failed_lease_connection(
        self, abs_path: str, pool: dict, conn, operation_error: BaseException
    ) -> None:
        _active_mode, active_depth = self._active_leases[abs_path]
        if active_depth > 1:
            if pool.get(abs_path) is conn:
                self._unhealthy_connection_ids.add(id(conn))
                self._deferred_eviction_ids.add(id(conn))
            return
        self._deferred_eviction_ids.discard(id(conn))
        if pool.get(abs_path) is conn:
            self._unhealthy_connection_ids.add(id(conn))
            try:
                self._close_single(pool, abs_path)
            except Exception as close_error:
                _log_eviction_close_failure(close_error)
                operation_error.add_note(
                    f"The invalid MDB connection could not be closed: {close_error}"
                )

    def _release_lease(
        self, abs_path: str, pool: dict, conn, cursor_cleanup_errors: list
    ) -> None:
        active_mode, depth = self._active_leases[abs_path]
        owned = pool.get(abs_path) is conn
        if (
            cursor_cleanup_errors
            and owned
            and id(conn) not in self._unhealthy_connection_ids
        ):
            self._unhealthy_connection_ids.add(id(conn))
            self._deferred_eviction_ids.add(id(conn))
        if depth > 1:
            self._active_leases[abs_path] = (active_mode, depth - 1)
            return
        self._active_leases.pop(abs_path)
        if id(conn) in self._deferred_eviction_ids:
            self._deferred_eviction_ids.discard(id(conn))
            if owned:
                try:
                    self._close_single(pool, abs_path)
                except Exception as close_error:
                    _log_eviction_close_failure(close_error)
                    if cursor_cleanup_errors:
                        cursor_cleanup_errors[0].add_note(
                            "The MDB connection with an unclosed "
                            f"cursor could not be closed: {close_error}"
                        )

    def use_committed_writer_for_reads(self, db_path: str) -> None:
        abs_path = os.path.normcase(os.path.abspath(db_path))
        path_lock = self._get_path_lock(abs_path)
        with path_lock, self._lock:
            if abs_path in self._active_leases:
                return
            self._writer_read_paths.add(abs_path)

    def close_write_connections(self) -> None:
        with self._lock:
            paths = list(self._write_conns)
        errors = []
        for abs_path in paths:
            try:
                self._close_path_connection(self._write_conns, abs_path)
            except pyodbc.Error as exc:
                errors.append(exc)
        self._raise_close_errors(errors)

    def close_database(self, db_path: str) -> None:
        abs_path = os.path.normcase(os.path.abspath(db_path))
        path_lock = self._get_path_lock(abs_path)
        with path_lock, self._lock:
            errors = []
            for pool in (self._read_conns, self._write_conns):
                try:
                    self._close_single(pool, abs_path)
                except pyodbc.Error as exc:
                    errors.append(exc)
            self._writer_read_paths.discard(abs_path)
            self._raise_close_errors(errors)

    def discard_database(self, db_path: str) -> None:
        try:
            self.close_database(db_path)
        except (pyodbc.Error, ExceptionGroup) as exc:
            _log_eviction_close_failure(exc)

    def close(self) -> None:
        with self._lock:
            paths = set(self._read_conns) | set(self._write_conns)
        errors = []
        for abs_path in paths:
            try:
                self.close_database(abs_path)
            except (pyodbc.Error, ExceptionGroup) as exc:
                errors.append(exc)
        self._raise_close_errors(errors)
        with self._lock:
            self._path_locks.clear()
            self._unhealthy_connection_ids.clear()
            self._writer_read_paths.clear()

    def _get_path_lock(self, abs_path: str):
        with self._lock:
            return self._path_locks.setdefault(abs_path, threading.RLock())

    def _close_path_connection(self, pool: dict, abs_path: str) -> None:
        path_lock = self._get_path_lock(abs_path)
        with path_lock, self._lock:
            self._close_single(pool, abs_path)

    def _close_single(self, pool: dict, abs_path: str) -> None:
        conn = pool.get(abs_path)
        if conn is not None:
            conn.close()
            if pool.get(abs_path) is conn:
                pool.pop(abs_path)
            self._unhealthy_connection_ids.discard(id(conn))

    @staticmethod
    def _raise_close_errors(errors: list[BaseException]) -> None:
        if not errors:
            return
        if len(errors) == 1:
            raise errors[0]
        raise failed_to_close_mdb_connections(errors)

    @staticmethod
    def _is_client_task_exhaustion(exc: pyodbc.OperationalError) -> bool:
        messages = [str(arg) for arg in exc.args]
        messages.append(str(exc))
        combined = " ".join(messages).casefold()
        return "08004" in combined and (
            "-1036" in combined or "too many client tasks" in combined
        )

    @staticmethod
    def _connection_requires_replacement(conn, exc: pyodbc.Error) -> bool:
        if any(str(arg).strip().upper().startswith("08") for arg in exc.args):
            return True
        try:
            cursor = conn.cursor()
            cursor.close()
        except pyodbc.Error:
            return True
        return False
