import tempfile
import unittest
from pathlib import Path

from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from tests.helpers.sql.sqlite_v1_database import (
    V1_MODEL,
    V1SqliteDatabase,
    bid_owned_tables,
    seed_bid_tree,
    seed_global_rows,
    sql_reader_on,
    sql_writer_on,
)

_BID_COLUMN_TABLES = tuple(
    table
    for table in bid_owned_tables()
    if "BidUID" in {column.name for column in V1_MODEL.table(table).columns}
)
_NOTE_TABLES = (
    "BidAnnotationClouds",
    "BidAnnotationOvals",
    "BidAnnotationPolygons",
    "BidAnnotationRects",
    "BidAnnoInk",
    "BidALines",
    "BidDimensions",
    "BidArrows",
    "BidTexts",
    "BidHighlights",
    "BidCallOuts",
    "BidHotLinks",
    "BidNamedViews",
)
_POSITION_SQL = "UPDATE [{table}] SET [Position]='1.0;2.0;30.0;40.0;50.0;60.0;'"
_COPY_WITHOUT_BID_SQL = (
    "INSERT INTO [{table}] ([BidUID], {columns}) "
    "SELECT NULL, {columns} FROM [{table}] WHERE [BidUID]=1"
)
_SET_PARENT_SQL = "UPDATE [{table}] SET [{column}]=? WHERE [BidUID] IS NULL"
_UNOWNED_PARENT_SQL = "(SELECT MAX([UID]) FROM [{table}] WHERE [BidUID] IS NULL)"
_ADD_CHILD_SQL = (
    "INSERT INTO [{table}] ({columns}) SELECT {values} FROM [{table}] LIMIT 1"
)
_MISSING_UID = 999999
_PARENT_COLUMNS = {
    table: {
        key.child_column: key.parent_table
        for key in V1_MODEL.foreign_keys
        if key.child_table == table and key.parent_table in _BID_COLUMN_TABLES
    }
    for table in bid_owned_tables()
}
_READS = {
    "bid": lambda reader: reader.get_bid_data("db", "1"),
    "raw rows": lambda reader: reader.get_raw_bid_data("db", "1"),
    "conditions": lambda reader: reader.get_condition_family("db", "1"),
    "areas": lambda reader: reader.get_area_family("db", "1"),
    "cover sheet": lambda reader: reader.get_cover_sheet_data("db", "1"),
    "layers": lambda reader: reader.get_bid_layers_for_sidebar("db", "1"),
    "layers in use": lambda reader: sorted(reader.get_layer_uids_in_use("db", "1")),
    "pages with takeoffs": lambda reader: reader.get_pages_with_takeoffs("db", "1"),
}


class SqlRowsWithoutABidTests(unittest.TestCase):
    def setUp(self):
        self.plain = self._database()
        self.mixed = self._database()
        for table in _BID_COLUMN_TABLES:
            columns = ", ".join(
                f"[{column.name}]"
                for column in V1_MODEL.table(table).columns
                if column.name not in {"UID", "BidUID"}
            )
            self.mixed.connection.execute(
                _COPY_WITHOUT_BID_SQL.format(table=table, columns=columns)
            )
        self.mixed.connection.commit()

    def _database(self):
        database = V1SqliteDatabase()
        self.addCleanup(database.close)
        shared = seed_global_rows(database)
        for uid in (1, 2):
            seed_bid_tree(database, uid, shared)
        for table in _NOTE_TABLES:
            database.connection.execute(_POSITION_SQL.format(table=table))
        database.connection.commit()
        return database

    def _both(self, action):
        return action(self.mixed), action(self.plain)

    def test_no_read_shows_a_row_that_belongs_to_no_bid(self):
        notes = sql_reader_on(self.plain).get_bid_data("db", "1")[6]
        self.assertGreaterEqual(len(notes), len(_NOTE_TABLES))
        for name, read in _READS.items():
            with self.subTest(read=name):
                mixed, plain = self._both(
                    lambda database, read=read: repr(read(sql_reader_on(database)))
                )
                self.assertEqual(mixed, plain)

    def test_the_project_list_does_not_count_a_row_that_belongs_to_no_bid(self):
        def project_list(database):
            with database.lease() as connection:
                return repr(sql_reader_on(database)._parse_hierarchy(connection, "db"))

        mixed, plain = self._both(project_list)
        self.assertEqual(mixed, plain)

    def test_unowned_rows_with_missing_parents_or_children_of_their_own_change_nothing(
        self,
    ):
        connection = self.mixed.connection
        connection.execute("PRAGMA foreign_keys=OFF")
        for table, parents in _PARENT_COLUMNS.items():
            if table in _BID_COLUMN_TABLES:
                for column in parents:
                    connection.execute(
                        _SET_PARENT_SQL.format(table=table, column=column),
                        (_MISSING_UID,),
                    )
                continue
            if parents:
                names = [
                    column.name
                    for column in V1_MODEL.table(table).columns
                    if column.name != "UID"
                ]
                values = [
                    _UNOWNED_PARENT_SQL.format(table=parents[name])
                    if name in parents
                    else f"[{name}]"
                    for name in names
                ]
                listed = ", ".join(f"[{name}]" for name in names)
                connection.execute(
                    _ADD_CHILD_SQL.format(
                        table=table, columns=listed, values=", ".join(values)
                    )
                )
        connection.commit()
        for name, read in _READS.items():
            with self.subTest(read=name):
                mixed, plain = self._both(
                    lambda database, read=read: repr(read(sql_reader_on(database)))
                )
                self.assertEqual(mixed, plain)
        before = {table: self.mixed.count(table) for table in bid_owned_tables()}
        plain = {table: self.plain.count(table) for table in bid_owned_tables()}
        for database in (self.mixed, self.plain):
            self.assertEqual(sql_writer_on(database).duplicate_bid("db", "1"), "3")
        self.assertEqual(
            {table: self.mixed.count(table) - n for table, n in before.items()},
            {table: self.plain.count(table) - n for table, n in plain.items()},
        )

    def test_an_export_leaves_out_rows_that_belong_to_no_bid_without_a_word(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bid.ost"

            def export(database):
                result = OstExporter(uom_service).export(
                    sql_reader_on(database).get_raw_bid_data("db", "1"), str(path)
                )
                self.assertTrue(result.success, result.error_message)
                return path.read_text(encoding="utf-8"), result.warnings

            mixed, plain = self._both(export)
        self.assertEqual(mixed, plain)

    def test_duplicate_bid_skips_rows_that_belong_to_no_bid_and_keeps_them(self):
        def unowned(database):
            return {
                table: database.rows(table, "[BidUID] IS NULL")
                for table in _BID_COLUMN_TABLES
            }

        def added(database):
            before = {table: database.count(table) for table in bid_owned_tables()}
            self.assertEqual(sql_writer_on(database).duplicate_bid("db", "1"), "3")
            return {
                table: database.count(table) - count for table, count in before.items()
            }

        stored = unowned(self.mixed)
        mixed, plain = self._both(added)
        self.assertEqual(mixed, plain)
        self.assertEqual(unowned(self.mixed), stored)


if __name__ == "__main__":
    unittest.main()
