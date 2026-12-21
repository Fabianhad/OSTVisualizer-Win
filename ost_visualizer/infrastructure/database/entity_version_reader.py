from __future__ import annotations

from typing import TYPE_CHECKING

from ...application.dtos.collaboration_dtos import ConcurrencyToken, ResourceRef
from ...application.interfaces.i_entity_version_reader import IEntityVersionReader
from ...domain.entities.database_descriptor import DatabaseBackend
from ..sql.connection_manager import SqlConnectionManager
from ..sql.descriptor_connection import SqlDescriptorConnectionFactory
from ..sql.schema_definition import SQL_SCHEMA_V1

_RESOURCE_KEYS_PER_STATEMENT = 500
_VERSION_COLUMNS = (
    "SELECT [ResourceType], [ResourceId], [BidUID], [Token] "
    "FROM [ostv].[EntityVersions] WHERE "
)
_STATE_COLUMNS = (
    "SELECT [ResourceType], [ResourceId], [BidUID], [Token], [IsDeleted] "
    "FROM [ostv].[EntityVersions] WHERE "
)
_RESOURCE_KEY_PREDICATE = "([ResourceType]=? AND [ResourceId]=?)"

if TYPE_CHECKING:
    from ...application.interfaces.i_credential_store import ICredentialStore
    from ...application.interfaces.i_database_descriptor_registry import (
        IDatabaseDescriptorRegistry,
    )


class DatabaseEntityVersionReader(IEntityVersionReader):
    def __init__(
        self,
        descriptor_registry: IDatabaseDescriptorRegistry,
        credential_store: ICredentialStore,
        connection_manager: SqlConnectionManager | None = None,
    ) -> None:
        self._registry = descriptor_registry
        self._requests = SqlDescriptorConnectionFactory(
            descriptor_registry, credential_store
        )
        self._connections = connection_manager or SqlConnectionManager()

    def read_database_versions(
        self, database_id: str
    ) -> dict[ResourceRef, ConcurrencyToken]:
        return self._read_versions(database_id, None)

    def read_bid_versions(
        self, database_id: str, bid_uid: str
    ) -> dict[ResourceRef, ConcurrencyToken]:
        return self._read_versions(database_id, int(bid_uid))

    def read_resource_versions(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> dict[ResourceRef, ConcurrencyToken]:
        return _versions_from_rows(
            self._read_keyed_rows(database_id, resources, _VERSION_COLUMNS)
        )

    def read_resource_states(
        self, database_id: str, resources: tuple[ResourceRef, ...]
    ) -> tuple[dict[ResourceRef, ConcurrencyToken], frozenset[ResourceRef]]:
        rows = self._read_keyed_rows(database_id, resources, _STATE_COLUMNS)
        return _versions_from_rows(rows), frozenset(
            _resource_from_row(row) for row in rows if row[4]
        )

    def _read_keyed_rows(
        self, database_id: str, resources: tuple[ResourceRef, ...], columns: str
    ) -> list:
        keys = tuple(
            dict.fromkeys(
                (resource.resource_type, resource.resource_id) for resource in resources
            )
        )
        if not keys or not self._is_versioned(database_id):
            return []
        rows = []
        request = self._requests.request(database_id, read_only=True)
        with (
            self._connections.connection(request, autocommit=True) as lease,
            lease.cursor() as cursor,
        ):
            for start in range(0, len(keys), _RESOURCE_KEYS_PER_STATEMENT):
                chunk = keys[start : start + _RESOURCE_KEYS_PER_STATEMENT]
                cursor.execute(
                    columns + " OR ".join((_RESOURCE_KEY_PREDICATE,) * len(chunk)),
                    *(value for key in chunk for value in key),
                )
                rows.extend(cursor.fetchall())
        return rows

    def _is_versioned(self, database_id: str) -> bool:
        descriptor = self._registry.resolve(database_id)
        return (
            descriptor is not None
            and descriptor.backend == DatabaseBackend.SQL_SERVER
            and descriptor.schema_version == SQL_SCHEMA_V1.version
        )

    def _read_versions(
        self, database_id: str, bid_uid: int | None
    ) -> dict[ResourceRef, ConcurrencyToken]:
        if not self._is_versioned(database_id):
            return {}
        request = self._requests.request(database_id, read_only=True)
        with (
            self._connections.connection(request, autocommit=True) as lease,
            lease.cursor() as cursor,
        ):
            cursor.execute(
                _VERSION_COLUMNS + "(? IS NULL AND [BidUID] IS NULL) OR [BidUID]=?",
                bid_uid,
                bid_uid,
            )
            rows = cursor.fetchall()
        return _versions_from_rows(rows)


def _resource_from_row(row) -> ResourceRef:
    return ResourceRef(
        str(row[0]),
        str(row[1]),
        int(row[2]) if row[2] is not None else None,
    )


def _versions_from_rows(rows) -> dict[ResourceRef, ConcurrencyToken]:
    return {
        _resource_from_row(row): (ConcurrencyToken.from_database(row[3]))
        for row in rows
    }
