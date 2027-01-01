import logging
import sqlite3
import unittest

from tests.helpers.mdb.operations import _SqliteDuplicateOps
from tests.helpers.sql.sqlite_v1_database import (
    V1_MODEL,
    V1SqliteDatabase,
    bid_owned_tables,
    seed_bid_tree,
    seed_global_rows,
    sql_reader_on,
    sql_writer_on,
)

_TABLES_WITHOUT_BID_UID = (
    "BidPageSettings",
    "BidPercents",
    "BidTimeCards",
    "BidTypAreaCounts",
    "Bids",
    "Employees",
)


class SqlV1BidPathTests(unittest.TestCase):
    def setUp(self):
        self.database = V1SqliteDatabase()
        self.addCleanup(self.database.close)
        self.shared = seed_global_rows(self.database)
        self.trees = {
            uid: seed_bid_tree(self.database, uid, self.shared) for uid in (1, 2)
        }
        self.writer = sql_writer_on(self.database)
        self.reader = sql_reader_on(self.database)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def snapshot(self):
        return {table.name: self.database.rows(table.name) for table in V1_MODEL.tables}

    def test_the_model_has_the_six_tables_without_bid_uid(self):
        for table in _TABLES_WITHOUT_BID_UID:
            with self.subTest(table=table):
                columns = {column.name for column in V1_MODEL.table(table).columns}
                self.assertNotIn("BidUID", columns)

    def test_delete_bid_removes_every_row_of_the_bid_and_nothing_else(self):
        before = self.snapshot()
        self.assertTrue(self.writer.delete_bids("db", ["1"]))
        for table in bid_owned_tables():
            with self.subTest(table=table):
                self.assertEqual(
                    self.database.count(table, "UID=?", self.trees[1][table]), 0
                )
                self.assertEqual(
                    self.database.count(table, "UID=?", self.trees[2][table]), 1
                )
        owned = set(bid_owned_tables())
        for table in V1_MODEL.tables:
            if table.name not in owned:
                with self.subTest(global_table=table.name):
                    self.assertEqual(self.database.rows(table.name), before[table.name])
        self.assertEqual(
            {
                row[0]
                for row in self.database.connection.execute("SELECT UID FROM Bids")
            },
            {2},
        )

    def test_a_failing_delete_rolls_back_every_row(self):
        before = self.snapshot()
        self.database.connection.execute(
            "CREATE TRIGGER refuse BEFORE DELETE ON Bids BEGIN "
            "SELECT RAISE(ABORT, 'refused'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.writer.delete_bids("db", ["1"])
        self.assertEqual(self.snapshot(), before)

    def test_duplicate_bid_copies_the_bid_and_leaves_the_source(self):
        before = self.snapshot()
        new_uid = self.writer.duplicate_bid("db", "1")
        self.assertIsNotNone(new_uid)
        self.assertNotIn(int(new_uid), (1, 2))
        for table in bid_owned_tables():
            with self.subTest(table=table):
                for uid in (1, 2):
                    self.assertIn(
                        self.database.rows(table, "UID=?", self.trees[uid][table])[0],
                        before[table],
                    )
        twin = V1SqliteDatabase()
        self.addCleanup(twin.close)
        twin_shared = seed_global_rows(twin)
        for uid in (1, 2):
            seed_bid_tree(twin, uid, twin_shared)
        self.assertEqual(
            _SqliteDuplicateOps(twin.connection).duplicate_bid("db", "1"), new_uid
        )
        added = {
            table: self.database.count(table) - len(before[table])
            for table in bid_owned_tables()
        }
        self.assertEqual(
            added,
            {
                table: twin.count(table) - len(before[table])
                for table in bid_owned_tables()
            },
            "the SQL path copies exactly what the Access path copies",
        )
        self.assertEqual(added["Bids"], 1)
        self.assertEqual(added["BidPageSettings"], 1)
        self.assertEqual(added["BidTypAreaCounts"], 1)
        self.assertEqual(
            self.database.count("BidConditions", "BidUID=?", int(new_uid)), 1
        )
        self.assertEqual(
            self.database.count(
                "BidTakeoffs",
                "BidConditionUID IN (SELECT UID FROM BidConditions WHERE BidUID=?)",
                int(new_uid),
            ),
            1,
        )

    def test_duplicate_bid_stores_condition_folders_in_a_ring_at_the_top_level(self):
        folder = self.trees[1]["BidConditionFolders"]
        self.database.connection.execute(
            "UPDATE BidConditionFolders SET ParentUID=UID WHERE UID=?", (folder,)
        )
        before = self.database.rows("BidConditionFolders", "BidUID=?", 1)
        new_uid = self.writer.duplicate_bid("db", "1")
        self.assertEqual(
            self.database.connection.execute(
                "SELECT ParentUID FROM BidConditionFolders WHERE BidUID=?", (new_uid,)
            ).fetchall(),
            [(None,)],
        )
        self.assertEqual(
            self.database.rows("BidConditionFolders", "BidUID=?", 1), before
        )

    def test_reading_the_bid_answers_on_a_v1_database(self):
        raw = self.reader.get_raw_bid_data("db", "1")
        self.assertIsNotNone(raw)
        conditions, *_rest = self.reader.get_bid_data("db", "1")
        self.assertEqual(set(conditions), {str(self.trees[1]["BidConditions"])})
        self.assertEqual(
            self.reader.get_pages_with_takeoffs("db", "1"),
            {str(self.trees[1]["BidPages"])},
        )


if __name__ == "__main__":
    unittest.main()
