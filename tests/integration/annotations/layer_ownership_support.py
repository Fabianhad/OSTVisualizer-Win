from contextlib import contextmanager

from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.components.bid_data_reader import (
    BidDataReaderMixin,
)
from tests.helpers.mdb.operations import (
    _SqliteAnnotationOps,
    _SqliteConnectionWrapper,
    _SqliteDuplicateOps,
    _SqliteSchema,
)


class _AnnotationOps(BidDataReaderMixin, _SqliteAnnotationOps):
    @staticmethod
    def _record_caught_mutation_error(_exc):
        return True

    @staticmethod
    def _hydrates_bid_navigation_snapshots():
        return False


class _TransactionConnection(_SqliteConnectionWrapper):
    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()


class _Connections:
    def __init__(self, connection):
        self.connection_ref = connection
        self.committed_reads = []

    @contextmanager
    def connection(self, _path, *, autocommit):
        if autocommit:
            raise AssertionError
        yield _TransactionConnection(self.connection_ref)

    def use_committed_writer_for_reads(self, path):
        self.committed_reads.append(path)


class _RoutedAnnotationWriter(DatabaseProjectWriter):
    def _schema(self, _connection):
        return _SqliteSchema(self._conn_manager.connection_ref)

    _execute_insert_values = _SqliteDuplicateOps._execute_insert_values
