import logging
from collections.abc import Generator
from contextlib import contextmanager

import pyodbc

from ...domain.entities.cdn_type import CdnType
from ...domain.entities.condition import Condition
from ...domain.entities.hierarchy_data import HierarchyFileEntry
from ...domain.entities.page_info import BidPageInfo
from ...domain.entities.takeoff import Takeoff
from ..database.connection_wrapper import ConnectionWrapper
from ..database.master_data_identity import require_unique_master_data_uids
from ..database.schema_inspector_contract import IDatabaseSchemaInspector
from ..parsers.utils.parser import decode_value
from .components.annotation_reader import AnnotationReaderMixin
from .components.bid_data_reader import BidDataReaderMixin
from .components.hierarchy_reader import HierarchyReaderMixin
from .components.raw_bid_reader import RawBidReaderMixin
from .components.settings_reader import SettingsReaderMixin
from .connection_manager import MdbConnectionManager
from .schema_compatibility import (
    MdbSchemaInspector,
    are_read_errors_raised,
    column_read_errors_raised,
    naming_the_unread_table,
)

ParsedHierarchy = HierarchyFileEntry
BidPages = dict[str, BidPageInfo]
BidConditions = dict[str, Condition]
BidTakeoffs = list[Takeoff]
BidPageAreaSelections = dict[str, str | None]
CdnTypes = dict[str, CdnType]


class MdbReader(
    HierarchyReaderMixin,
    RawBidReaderMixin,
    BidDataReaderMixin,
    AnnotationReaderMixin,
    SettingsReaderMixin,
):
    def __init__(
        self,
        conn_manager: MdbConnectionManager | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.logger = logger or logging.getLogger(__name__)
        self._conn_manager = conn_manager or MdbConnectionManager()

    @contextmanager
    def _connection(self, file_path: str) -> Generator[ConnectionWrapper, None, None]:
        with self._conn_manager.connection(file_path, autocommit=True) as conn:
            try:
                yield conn
            except pyodbc.Error as error:
                exc = naming_the_unread_table(error, conn)
                if exc is error:
                    raise
                raise exc from error

    def close_connection(self, db_path: str | None = None) -> None:
        if db_path:
            self._conn_manager.close_database(db_path)
        else:
            self._conn_manager.close()

    def refresh_connection(self, db_path: str) -> None:
        self._conn_manager.close_database(db_path)

    @staticmethod
    def _record_caught_read_error(
        _exc: BaseException, _locator: str | None = None
    ) -> bool:
        return are_read_errors_raised()

    def _schema(self, connection) -> IDatabaseSchemaInspector:
        return MdbSchemaInspector(connection, self.logger)

    def _hydrates_bid_navigation_snapshots(self) -> bool:
        return False

    def parse_file(self, file_path: str) -> tuple[ParsedHierarchy, CdnTypes]:
        with self._connection(file_path) as connection:
            hierarchy = self._parse_hierarchy(connection, file_path)
            cdn_types = self._parse_cdn_types(connection)
            return hierarchy, cdn_types

    def _parse_cdn_types(self, connection) -> CdnTypes:
        cdn_types: CdnTypes = {}
        schema = self._schema(connection)
        if schema.optional_table_missing("CdnTypes"):
            return cdn_types
        schema.require_column("CdnTypes", "UID")
        schema.require_column("CdnTypes", "Name")
        with connection.cursor() as cursor:
            cursor.execute("SELECT [UID], [Name] FROM [CdnTypes]")
            rows = cursor.fetchall()
            require_unique_master_data_uids((row.UID for row in rows), "CdnTypes")
            for row in rows:
                uid = str(row.UID)
                name = decode_value(row.Name)
                cdn_types[uid] = CdnType(uid=uid, name=name)
            return cdn_types

    def get_cdn_types(self, file_path: str) -> CdnTypes:
        with self._connection(file_path) as connection, column_read_errors_raised():
            return self._parse_cdn_types(connection)
