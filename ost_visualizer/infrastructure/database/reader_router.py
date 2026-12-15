from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import TYPE_CHECKING

from ...domain.entities.database_descriptor import DatabaseBackend
from ...shared.texts import (
    READER_ROUTER_MESSAGE_DATABASE_READER_ERROR_HANDLING_REQUIRES_AN,
    READER_ROUTER_MESSAGE_DATABASE_READER_OPERATION_HAS_NO_ACTIVE,
    READER_ROUTER_MESSAGE_THE_SQL_SERVER_DATABASE_DESCRIPTOR_IS,
)
from ..mdb.mdb_reader import MdbReader
from ..sql.reader import SqlProjectReader
from .descriptor_registry import resolve_database_backend

if TYPE_CHECKING:
    import logging

    from ...application.interfaces.i_credential_store import ICredentialStore
    from ...application.interfaces.i_database_descriptor_registry import (
        IDatabaseDescriptorRegistry,
    )
    from ..mdb.connection_manager import MdbConnectionManager
    from .schema_inspector_contract import IDatabaseSchemaInspector


class DatabaseProjectReader(SqlProjectReader):
    def __init__(
        self,
        access_connections: MdbConnectionManager,
        descriptor_registry: IDatabaseDescriptorRegistry,
        credential_store: ICredentialStore,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(
            descriptor_registry,
            credential_store,
            logger=logger,
        )
        self._access_connections = access_connections
        self._descriptor_registry = descriptor_registry
        self._active_backend = contextvars.ContextVar(
            "database_reader_backend", default=None
        )

    def _backend(self, locator: str) -> DatabaseBackend:
        active = self._active_backend.get()
        if active is not None:
            return active
        return resolve_database_backend(self._descriptor_registry, locator)

    def _is_sql(self, locator: str) -> bool:
        return self._backend(locator) == DatabaseBackend.SQL_SERVER

    def _current_backend(self) -> DatabaseBackend:
        backend = self._active_backend.get()
        if backend is None:
            raise RuntimeError(
                READER_ROUTER_MESSAGE_DATABASE_READER_OPERATION_HAS_NO_ACTIVE
            )
        return backend

    def _schema(self, connection) -> IDatabaseSchemaInspector:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectReader._schema(self, connection)
        return MdbReader._schema(self, connection)

    def _hydrates_bid_navigation_snapshots(self) -> bool:
        return self._current_backend() == DatabaseBackend.SQL_SERVER

    def _record_caught_read_error(
        self, exc: BaseException, locator: str | None = None
    ) -> bool:
        backend = self._active_backend.get()
        if backend is None:
            if locator is None:
                raise RuntimeError(
                    READER_ROUTER_MESSAGE_DATABASE_READER_ERROR_HANDLING_REQUIRES_AN
                )
            backend = resolve_database_backend(self._descriptor_registry, locator)
        if backend == DatabaseBackend.SQL_SERVER:
            return SqlProjectReader._record_caught_read_error(exc, locator)
        return MdbReader._record_caught_read_error(exc, locator)

    @contextmanager
    def _connection(self, locator: str):
        token = None
        backend = self._active_backend.get()
        if backend is None:
            backend = resolve_database_backend(self._descriptor_registry, locator)
            token = self._active_backend.set(backend)
        try:
            if backend == DatabaseBackend.SQL_SERVER:
                with SqlProjectReader._connection(self, locator) as connection:
                    yield connection
                return
            with self._access_connections.connection(
                locator, autocommit=True
            ) as connection:
                yield connection
        finally:
            if token is not None:
                self._active_backend.reset(token)

    def parse_file(self, locator: str):
        descriptor = self._descriptor_registry.resolve(locator)
        backend = (
            descriptor.backend
            if descriptor is not None
            else resolve_database_backend(self._descriptor_registry, locator)
        )
        if backend == DatabaseBackend.SQL_SERVER and descriptor is None:
            raise LookupError(
                READER_ROUTER_MESSAGE_THE_SQL_SERVER_DATABASE_DESCRIPTOR_IS
            )
        token = self._active_backend.set(backend)
        try:
            if backend == DatabaseBackend.SQL_SERVER:
                hierarchy, cdn_types = SqlProjectReader.parse_file(self, locator)
            else:
                hierarchy, cdn_types = MdbReader.parse_file(self, locator)
        finally:
            self._active_backend.reset(token)
        return hierarchy, cdn_types

    def close_connection(self, locator: str | None = None) -> None:
        if locator is None:
            self._access_connections.close()
        elif not self._is_sql(locator):
            self._access_connections.close_database(locator)

    def refresh_connection(self, locator: str) -> None:
        if not self._is_sql(locator):
            self._access_connections.close_database(locator)
