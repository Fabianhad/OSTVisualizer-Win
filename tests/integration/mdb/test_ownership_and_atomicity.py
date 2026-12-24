import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.domain.entities.area import BidAreaChangeset
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.infrastructure.database.master_data_identity import ItemInUseError
from ost_visualizer.infrastructure.database.sql_text import bracketed
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.helpers.mdb.operations import (
    _ParameterLimitedSqliteOps,
    _SqliteAnnotationOps,
    _SqliteConnectionWrapper,
    _SqliteDuplicateOps,
)
from tests.integration.ai_takeoff import access_app_support as support

_OTHER_PROGRAM = """
import sys
from pathlib import Path
import tests.helpers.mdb.schema_support as access
connection = access._connect_mdb(Path(sys.argv[1]))
print("ready", flush=True)
for statement in sys.stdin:
    connection.cursor().execute(statement)
    connection.commit()
    print("stored", flush=True)
connection.close()
"""
_INSERT_SQL = "INSERT INTO {table} VALUES (?, ?, NULL)"
_INSERT_LAYER_SQL = (
    "INSERT INTO [BidLayers] ([UID],[BidUID],[Name],[IsTemplate],[IsLocked],"
    "[Sequence]) VALUES (?,?,'Walls',0,0,?)"
)
_WARM_SQL = "SELECT * FROM {table}"
_USE_SQL = "SELECT TOP 1 [UID] FROM [BidConditions] WHERE {column} IN (55)"
_USE_ITEM_SQL = "UPDATE [BidConditions] SET {column}=55"
_WARM_TABLES = (
    "Bids",
    "BidTakeoffs",
    "BidConditions",
    "BidPages",
    "JobStatuses",
    "Settings",
)
_COUNT_SQL = "SELECT COUNT(*) FROM {table} WHERE [UID]=?"
_INSERT_2_SQL = "INSERT INTO {table} VALUES (?, ?)"
_SELECT_SQL = "SELECT UID FROM {table} ORDER BY UID"
_CONNECTION_FOR_SQL = "INSERT INTO {table} (UID, BidUID) VALUES (?, 1)"


class OwnershipAndAtomicityPersistenceTests(unittest.TestCase):
    def test_bid_owned_bulk_deletes_reject_cross_bid_batches(self):
        fixtures = (
            (
                "condition folders",
                (
                    "CREATE TABLE BidConditionFolders ("
                    "UID INTEGER, BidUID INTEGER, ParentUID INTEGER)"
                ),
                "BidConditionFolders",
            ),
            (
                "pages",
                "CREATE TABLE BidPages (UID INTEGER, BidUID INTEGER)",
                "BidPages",
            ),
            (
                "takeoffs",
                (
                    "CREATE TABLE BidTakeoffs ("
                    "UID INTEGER, BidUID INTEGER, ParentUID INTEGER)"
                ),
                "BidTakeoffs",
            ),
        )
        for operation, create_sql, table in fixtures:
            with self.subTest(operation=operation):
                conn = sqlite3.connect(":memory:")
                # Both owning bids exist, so only the mixed ownership of the
                # batch can explain a rejection.
                conn.execute("CREATE TABLE Bids (UID INTEGER)")
                conn.executemany("INSERT INTO Bids VALUES (?)", ((1,), (2,)))
                conn.execute(create_sql)
                if table in {"BidConditionFolders", "BidTakeoffs"}:
                    conn.executemany(
                        _INSERT_SQL.format(table=bracketed(table)),
                        ((7, 1), (8, 2)),
                    )
                else:
                    conn.executemany(
                        _INSERT_2_SQL.format(table=bracketed(table)), ((7, 1), (8, 2))
                    )
                operations = _SqliteDuplicateOps(conn)
                if table == "BidConditionFolders":
                    result = operations.delete_condition_folders(
                        "malformed.mdb", ["7", "8"]
                    )
                elif table == "BidPages":
                    result = operations.delete_pages("malformed.mdb", ["7", "8"])
                else:
                    result = operations.delete_takeoffs("malformed.mdb", ["7", "8"])
                self.assertFalse(result)
                self.assertEqual(
                    conn.execute(_SELECT_SQL.format(table=bracketed(table))).fetchall(),
                    [(7,), (8,)],
                )
                # Control: a batch confined to one bid is accepted.
                if table == "BidConditionFolders":
                    result = operations.delete_condition_folders("malformed.mdb", ["7"])
                elif table == "BidPages":
                    result = operations.delete_pages("malformed.mdb", ["7"])
                else:
                    result = operations.delete_takeoffs("malformed.mdb", ["7"])
                self.assertTrue(result)
                self.assertEqual(
                    conn.execute(_SELECT_SQL.format(table=bracketed(table))).fetchall(),
                    [(8,)],
                )

    def test_root_hierarchy_inserts_require_authoritative_bid_before_allocation(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditionFolders ("
            "UID INTEGER, BidUID INTEGER, ParentUID INTEGER, Name TEXT)"
        )
        conn.execute(
            "CREATE TABLE BidLayers ("
            "UID INTEGER, BidUID INTEGER, Name TEXT, Sequence INTEGER)"
        )
        operations = _SqliteDuplicateOps(conn)
        self.assertIsNone(
            operations.insert_condition_folder(
                "malformed.mdb", "99", "Ownerless folder", None
            )
        )
        with self.assertRaises(RuntimeError):
            operations.insert_layer("malformed.mdb", "99", "Ownerless layer", 0)
        self.assertEqual(
            conn.execute("SELECT UID FROM BidConditionFolders").fetchall(), []
        )
        self.assertEqual(conn.execute("SELECT UID FROM BidLayers").fetchall(), [])
        # Control: once the owning bid exists, the same inserts succeed.
        conn.execute("INSERT INTO Bids VALUES (99)")
        folder_uid = operations.insert_condition_folder(
            "malformed.mdb", "99", "Owned folder", None
        )
        self.assertIsNotNone(folder_uid)
        operations.insert_layer("malformed.mdb", "99", "Owned layer", 0)
        self.assertEqual(
            conn.execute("SELECT BidUID, Name FROM BidConditionFolders").fetchall(),
            [(99, "Owned folder")],
        )
        self.assertEqual(
            conn.execute("SELECT BidUID, Name FROM BidLayers").fetchall(),
            [(99, "Owned layer")],
        )

    def test_later_chunk_delete_failure_rolls_back_page_condition_and_folder_batches(
        self,
    ):
        class TransactionalOps(_SqliteDuplicateOps):
            @contextmanager
            def _connection(self, _db_path):
                wrapper = _SqliteConnectionWrapper(self._connection_ref)
                try:
                    yield wrapper
                except Exception:
                    self._connection_ref.rollback()
                    raise
                else:
                    self._connection_ref.commit()

        def connection_for(table, extra_columns=""):
            conn = sqlite3.connect(":memory:")
            conn.execute("CREATE TABLE Bids (UID INTEGER PRIMARY KEY)")
            conn.execute("INSERT INTO Bids VALUES (1)")
            conn.execute(
                f"CREATE TABLE [{table}] ("
                "UID INTEGER PRIMARY KEY, BidUID INTEGER"
                f"{extra_columns})"
            )
            conn.executemany(
                _CONNECTION_FOR_SQL.format(table=bracketed(table)),
                ((uid,) for uid in range(1, 52)),
            )
            conn.execute(
                f"CREATE TRIGGER fail_second_{table} BEFORE DELETE ON [{table}] "
                "WHEN OLD.UID=51 BEGIN SELECT RAISE(ABORT, 'later chunk'); END"
            )
            conn.commit()
            return conn

        page_conn = connection_for("BidPages", ", MasterPageUID INTEGER")
        page_conn.execute(
            "INSERT INTO BidPages (UID, BidUID, MasterPageUID) VALUES (100, 1, 1)"
        )
        page_conn.commit()
        with self.assertLogs("test", level="ERROR"):
            self.assertFalse(
                TransactionalOps(page_conn).delete_pages(
                    "large.mdb", [str(uid) for uid in range(1, 52)]
                )
            )
        self.assertEqual(
            page_conn.execute("SELECT COUNT(*) FROM BidPages").fetchone()[0], 52
        )
        self.assertEqual(
            page_conn.execute(
                "SELECT MasterPageUID FROM BidPages WHERE UID=100"
            ).fetchone()[0],
            1,
        )
        # Control: without the failing trigger the same batch commits, clears
        # the dependent master-page reference and keeps only the unrelated row.
        page_conn.execute("DROP TRIGGER fail_second_BidPages")
        self.assertTrue(
            TransactionalOps(page_conn).delete_pages(
                "large.mdb", [str(uid) for uid in range(1, 52)]
            )
        )
        self.assertEqual(
            page_conn.execute("SELECT UID, MasterPageUID FROM BidPages").fetchall(),
            [(100, None)],
        )
        condition_conn = connection_for("BidConditions")
        with self.assertLogs("test", level="ERROR"):
            self.assertFalse(
                TransactionalOps(condition_conn).delete_conditions(
                    "large.mdb", "1", [str(uid) for uid in range(1, 52)]
                )
            )
        self.assertEqual(
            condition_conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone()[0],
            51,
        )
        condition_conn.execute("DROP TRIGGER fail_second_BidConditions")
        self.assertTrue(
            TransactionalOps(condition_conn).delete_conditions(
                "large.mdb", "1", [str(uid) for uid in range(1, 52)]
            )
        )
        self.assertEqual(
            condition_conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone()[0],
            0,
        )
        folder_conn = connection_for("BidConditionFolders", ", ParentUID INTEGER")
        folder_conn.execute(
            "INSERT INTO BidConditionFolders (UID, BidUID, ParentUID) "
            "VALUES (100, 1, 1)"
        )
        folder_conn.commit()
        with self.assertLogs("test", level="ERROR"):
            self.assertFalse(
                TransactionalOps(folder_conn).delete_condition_folders(
                    "large.mdb", [str(uid) for uid in range(1, 52)]
                )
            )
        self.assertEqual(
            folder_conn.execute("SELECT COUNT(*) FROM BidConditionFolders").fetchone()[
                0
            ],
            52,
        )
        self.assertEqual(
            folder_conn.execute(
                "SELECT ParentUID FROM BidConditionFolders WHERE UID=100"
            ).fetchone()[0],
            1,
        )
        folder_conn.execute("DROP TRIGGER fail_second_BidConditionFolders")
        self.assertTrue(
            TransactionalOps(folder_conn).delete_condition_folders(
                "large.mdb", [str(uid) for uid in range(1, 52)]
            )
        )
        self.assertEqual(
            folder_conn.execute(
                "SELECT UID, ParentUID FROM BidConditionFolders"
            ).fetchall(),
            [(100, None)],
        )

    def test_large_condition_and_folder_deletes_stay_below_access_parameter_limit(
        self,
    ):
        row_count = 256
        uid_strings = [str(uid) for uid in range(1, row_count + 1)]
        condition_conn = sqlite3.connect(":memory:")
        condition_conn.execute("CREATE TABLE Bids (UID INTEGER)")
        condition_conn.execute("INSERT INTO Bids VALUES (1)")
        condition_conn.execute(
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER)"
        )
        condition_conn.executemany(
            "INSERT INTO BidConditions VALUES (?, 1)",
            ((uid,) for uid in range(1, row_count + 1)),
        )
        condition_statements = []
        condition_conn.set_trace_callback(condition_statements.append)
        self.assertTrue(
            _ParameterLimitedSqliteOps(condition_conn).delete_conditions(
                "large.mdb", "1", uid_strings
            )
        )
        self.assertEqual(
            sum(
                sql.lstrip().upper().startswith("DELETE FROM [BIDCONDITIONS]")
                for sql in condition_statements
            ),
            6,
        )
        self.assertEqual(
            condition_conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone()[0],
            0,
        )
        folder_conn = sqlite3.connect(":memory:")
        folder_conn.execute("CREATE TABLE Bids (UID INTEGER)")
        folder_conn.execute("INSERT INTO Bids VALUES (1)")
        folder_conn.execute(
            "CREATE TABLE BidConditionFolders ("
            "UID INTEGER, BidUID INTEGER, ParentUID INTEGER)"
        )
        folder_conn.executemany(
            "INSERT INTO BidConditionFolders VALUES (?, 1, NULL)",
            ((uid,) for uid in range(1, row_count + 1)),
        )
        folder_statements = []
        folder_conn.set_trace_callback(folder_statements.append)
        self.assertTrue(
            _ParameterLimitedSqliteOps(folder_conn).delete_condition_folders(
                "large.mdb", uid_strings
            )
        )
        folder_counts = {
            operation: sum(
                sql.lstrip().upper().startswith(operation) for sql in folder_statements
            )
            for operation in ("UPDATE", "DELETE")
        }
        self.assertEqual(folder_counts, {"UPDATE": 6, "DELETE": 6})
        self.assertEqual(
            folder_conn.execute("SELECT COUNT(*) FROM BidConditionFolders").fetchone()[
                0
            ],
            0,
        )

    def test_large_project_and_bid_batches_stay_below_access_parameter_limit(self):
        row_count = 256
        uid_strings = [str(uid) for uid in range(1, row_count + 1)]
        move_conn = sqlite3.connect(":memory:")
        move_conn.execute("CREATE TABLE BidProjects (UID INTEGER)")
        move_conn.executemany("INSERT INTO BidProjects VALUES (?)", ((900,), (901,)))
        move_conn.execute(
            "CREATE TABLE Bids ("
            "UID INTEGER, BidProjectUID INTEGER, OrigBidProjectUID INTEGER)"
        )
        move_conn.executemany(
            "INSERT INTO Bids VALUES (?, 900, NULL)",
            ((uid,) for uid in range(1, row_count + 1)),
        )
        move_statements = []
        move_conn.set_trace_callback(move_statements.append)
        move_ops = _ParameterLimitedSqliteOps(move_conn)
        self.assertTrue(
            move_ops.move_bids_to_project(
                "large.mdb", uid_strings, "901", orig_project_uid="900"
            )
        )
        self.assertEqual(
            move_conn.execute(
                "SELECT DISTINCT BidProjectUID, OrigBidProjectUID FROM Bids"
            ).fetchall(),
            [(901, 900)],
        )
        self.assertTrue(move_ops.orphan_bids("large.mdb", uid_strings))
        self.assertEqual(
            move_conn.execute(
                "SELECT COUNT(*), COUNT(BidProjectUID) FROM Bids"
            ).fetchall(),
            [(row_count, 0)],
        )
        self.assertEqual(
            sum(
                sql.lstrip().upper().startswith("UPDATE [BIDS]")
                for sql in move_statements
            ),
            12,
        )
        # Project UID 1 is the protected "Deleted Bids" system project, so the
        # deletable projects are numbered from 2.
        project_uids = range(2, row_count + 2)
        project_conn = sqlite3.connect(":memory:")
        project_conn.execute("CREATE TABLE BidProjects (UID INTEGER)")
        project_conn.executemany(
            "INSERT INTO BidProjects VALUES (?)",
            ((uid,) for uid in project_uids),
        )
        project_conn.execute(
            "CREATE TABLE Bids ("
            "UID INTEGER, BidProjectUID INTEGER, OrigBidProjectUID INTEGER)"
        )
        project_conn.executemany(
            "INSERT INTO Bids VALUES (?, ?, ?)",
            ((1000 + uid, uid, uid) for uid in project_uids),
        )
        project_statements = []
        project_conn.set_trace_callback(project_statements.append)
        self.assertTrue(
            _ParameterLimitedSqliteOps(project_conn).delete_projects(
                "large.mdb", [str(uid) for uid in project_uids]
            )
        )
        project_counts = {
            operation: sum(
                sql.lstrip().upper().startswith(operation) for sql in project_statements
            )
            for operation in ("UPDATE", "DELETE")
        }
        self.assertEqual(project_counts, {"UPDATE": 12, "DELETE": 6})
        # All projects are gone; their bids survive without project references.
        self.assertEqual(
            project_conn.execute("SELECT COUNT(*) FROM BidProjects").fetchone()[0], 0
        )
        self.assertEqual(
            project_conn.execute(
                "SELECT COUNT(*), COUNT(BidProjectUID), COUNT(OrigBidProjectUID) "
                "FROM Bids"
            ).fetchall(),
            [(row_count, 0, 0)],
        )
        bid_conn = sqlite3.connect(":memory:")
        bid_conn.execute("CREATE TABLE Bids (UID INTEGER)")
        bid_conn.executemany(
            "INSERT INTO Bids VALUES (?)",
            ((uid,) for uid in range(1, row_count + 1)),
        )
        bid_statements = []
        bid_conn.set_trace_callback(bid_statements.append)
        self.assertTrue(
            _ParameterLimitedSqliteOps(bid_conn).delete_bids("large.mdb", uid_strings)
        )
        self.assertEqual(
            sum(
                sql.lstrip().upper().startswith("DELETE FROM [BIDS]")
                for sql in bid_statements
            ),
            6,
        )
        self.assertEqual(bid_conn.execute("SELECT COUNT(*) FROM Bids").fetchone()[0], 0)

    def test_orphan_page_edit_and_delete_reject_before_mutation(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute("CREATE TABLE BidPages (UID INTEGER, BidUID INTEGER, Name TEXT)")
        conn.execute("INSERT INTO BidPages VALUES (7, 99, 'Orphan page')")
        ops = _SqliteDuplicateOps(conn)
        with self.assertLogs("test", level="ERROR") as edit_logs:
            self.assertFalse(ops.save_page_name("malformed.mdb", "7", "Changed"))
        self.assertIn("Bids has no row for UID 99", edit_logs.output[0])
        self.assertEqual(
            conn.execute("SELECT Name FROM BidPages WHERE UID=7").fetchone()[0],
            "Orphan page",
        )
        with self.assertLogs("test", level="ERROR") as delete_logs:
            self.assertFalse(ops.delete_pages("malformed.mdb", ["7"]))
        self.assertIn("Bids has no row for UID 99", delete_logs.output[0])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM BidPages").fetchone()[0], 1)
        # Control: with the owning bid present both operations go through.
        conn.execute("INSERT INTO Bids VALUES (99)")
        self.assertTrue(ops.save_page_name("malformed.mdb", "7", "Changed"))
        self.assertEqual(
            conn.execute("SELECT Name FROM BidPages WHERE UID=7").fetchone()[0],
            "Changed",
        )
        self.assertTrue(ops.delete_pages("malformed.mdb", ["7"]))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM BidPages").fetchone()[0], 0)

    def test_orphan_layer_and_folder_mutations_reject_before_write(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidLayers ("
            "UID INTEGER, BidUID INTEGER, Name TEXT, Show INTEGER)"
        )
        conn.execute("INSERT INTO BidLayers VALUES (7, 99, 'Orphan layer', 0)")
        conn.execute(
            "CREATE TABLE BidConditionFolders ("
            "UID INTEGER, BidUID INTEGER, Name TEXT, ParentUID INTEGER)"
        )
        conn.execute(
            "INSERT INTO BidConditionFolders VALUES (8, 99, 'Orphan folder', NULL)"
        )
        ops = _SqliteDuplicateOps(conn)
        with self.assertRaisesRegex(RuntimeError, "Bids has no row for UID 99"):
            ops.update_layer_name("malformed.mdb", "7", "Changed")
        with self.assertRaisesRegex(RuntimeError, "Bids has no row for UID 99"):
            ops.update_all_layers_show("malformed.mdb", "99", True)
        self.assertEqual(
            conn.execute("SELECT Name, Show FROM BidLayers WHERE UID=7").fetchone(),
            ("Orphan layer", 0),
        )
        with self.assertLogs("test", level="ERROR") as rename_logs:
            self.assertFalse(
                ops.rename_condition_folder("malformed.mdb", "8", "Changed")
            )
        self.assertIn("Bids has no row for UID 99", rename_logs.output[0])
        with self.assertLogs("test", level="ERROR") as delete_logs:
            self.assertFalse(ops.delete_condition_folders("malformed.mdb", ["8"]))
        self.assertIn("Bids has no row for UID 99", delete_logs.output[0])
        self.assertEqual(
            conn.execute("SELECT Name FROM BidConditionFolders WHERE UID=8").fetchone()[
                0
            ],
            "Orphan folder",
        )
        # Control: with the owning bid present the same mutations succeed.
        conn.execute("INSERT INTO Bids VALUES (99)")
        ops.update_layer_name("malformed.mdb", "7", "Changed")
        ops.update_all_layers_show("malformed.mdb", "99", True)
        self.assertEqual(
            conn.execute("SELECT Name, Show FROM BidLayers WHERE UID=7").fetchone(),
            ("Changed", -1),
        )
        self.assertTrue(ops.rename_condition_folder("malformed.mdb", "8", "Renamed"))
        self.assertEqual(
            conn.execute("SELECT Name FROM BidConditionFolders WHERE UID=8").fetchone()[
                0
            ],
            "Renamed",
        )
        self.assertTrue(ops.delete_condition_folders("malformed.mdb", ["8"]))
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditionFolders").fetchone()[0], 0
        )

    def test_orphan_takeoff_and_annotation_mutations_reject_before_write(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidTakeoffs ("
            "UID INTEGER, BidUID INTEGER, IsNegativeQuantity INTEGER)"
        )
        conn.execute("INSERT INTO BidTakeoffs VALUES (7, 99, 0)")
        conn.execute(
            "CREATE TABLE BidNamedViews (UID INTEGER, BidUID INTEGER, Name TEXT)"
        )
        conn.execute("INSERT INTO BidNamedViews VALUES (8, 99, 'Orphan view')")
        takeoff_ops = _SqliteDuplicateOps(conn)
        with self.assertLogs("test", level="ERROR") as takeoff_edit_logs:
            self.assertFalse(
                takeoff_ops.set_takeoffs_negative("malformed.mdb", ["7"], True)
            )
        self.assertIn("Bids has no row for UID 99", takeoff_edit_logs.output[0])
        with self.assertLogs("test", level="ERROR") as takeoff_delete_logs:
            self.assertFalse(takeoff_ops.delete_takeoffs("malformed.mdb", ["7"]))
        self.assertIn("Bids has no row for UID 99", takeoff_delete_logs.output[0])
        self.assertEqual(
            conn.execute(
                "SELECT IsNegativeQuantity FROM BidTakeoffs WHERE UID=7"
            ).fetchone()[0],
            0,
        )
        annotation_ops = _SqliteAnnotationOps(conn)
        with self.assertLogs("test", level="ERROR") as annotation_edit_logs:
            self.assertFalse(
                annotation_ops.save_annotation_text_properties(
                    "malformed.mdb", [("8", "namedview", {"Text": "Changed"})]
                )
            )
        self.assertIn("Bids has no row for UID 99", annotation_edit_logs.output[0])
        with self.assertLogs("test", level="ERROR") as annotation_delete_logs:
            self.assertFalse(
                annotation_ops.delete_annotations("malformed.mdb", [("8", "namedview")])
            )
        self.assertIn("Bids has no row for UID 99", annotation_delete_logs.output[0])
        self.assertEqual(
            conn.execute("SELECT Name FROM BidNamedViews WHERE UID=8").fetchone()[0],
            "Orphan view",
        )
        # Control: with the owning bid present the same mutations succeed.
        conn.execute("INSERT INTO Bids VALUES (99)")
        self.assertTrue(takeoff_ops.set_takeoffs_negative("malformed.mdb", ["7"], True))
        self.assertEqual(
            conn.execute(
                "SELECT IsNegativeQuantity FROM BidTakeoffs WHERE UID=7"
            ).fetchone()[0],
            1,
        )
        self.assertTrue(takeoff_ops.delete_takeoffs("malformed.mdb", ["7"]))
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidTakeoffs").fetchone()[0], 0
        )
        self.assertTrue(
            annotation_ops.delete_annotations("malformed.mdb", [("8", "namedview")])
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidNamedViews").fetchone()[0], 0
        )


@contextmanager
def _other_program(testcase, database: str):
    with subprocess.Popen(
        [sys.executable, "-c", _OTHER_PROGRAM, database],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=isolated_child_environment(testcase),
    ) as process:

        def store(statement):
            process.stdin.write(statement + "\n")
            process.stdin.flush()
            if process.stdout.readline().strip() != "stored":
                raise AssertionError(statement)

        if process.stdout.readline().strip() != "ready":
            raise AssertionError(database)
        yield store


class _SharedAccessDatabase(unittest.TestCase):
    @contextmanager
    def _database(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            database = Path(folder) / "shared.mdb"
            bid_uid, _pages, condition_uid = support.seed_access_bid(
                database, [("P1", 42, 30, 1, 48)]
            )
            connection = access._connect_mdb(database)
            cursor = connection.cursor()
            for statement, *values in (
                ("UPDATE [Bids] SET [JobName]='Pier'",),
                ("INSERT INTO [Employees] ([UID],[FirstName]) VALUES (50,'Pat')",),
                ("INSERT INTO [JobStatuses] ([UID],[Name]) VALUES (51,'Won')",),
                (
                    (
                        "INSERT INTO [BidAreas] ([UID],[BidUID],[Name],[ParentUID]) "
                        "VALUES (52,?,'North',0)"
                    ),
                    bid_uid,
                ),
                (_INSERT_LAYER_SQL, 53, bid_uid, 9),
                (_INSERT_LAYER_SQL, 54, bid_uid, 10),
                (
                    (
                        "INSERT INTO [BidTakeoffs] ([UID],[BidUID],[BidConditionUID]) "
                        "VALUES (60,?,?)"
                    ),
                    bid_uid,
                    condition_uid,
                ),
            ):
                cursor.execute(statement, *map(int, values))
            connection.commit()
            connection.close()
            connections = access.MdbConnectionManager()
            try:
                yield str(database), bid_uid, connections
            finally:
                connections.close()

    @staticmethod
    def _warm(connections, database):
        for autocommit in (True, False):
            with connections.connection(database, autocommit=autocommit) as lease:
                for table in _WARM_TABLES:
                    lease.cursor().execute(
                        _WARM_SQL.format(table=bracketed(table))
                    ).fetchall()

    def _stored(self, connections, database, table, uid):
        connections.close()
        with connections.connection(database) as lease:
            return (
                lease.cursor()
                .execute(_COUNT_SQL.format(table=bracketed(table)), uid)
                .fetchone()[0]
            )


class AccessDeleteAfterAnotherProgramTests(_SharedAccessDatabase):
    ITEMS = (
        ("Employees", 50, "[Bids] SET [EstimatorUID]=50", 'bid "Pier"'),
        ("Employees", 50, "[Bids] SET [PrManagerUID]=50", 'bid "Pier"'),
        ("JobStatuses", 51, "[Bids] SET [JobStatusUID]=51", 'bid "Pier"'),
        ("BidAreas", 52, "[BidTakeoffs] SET [BidAreaUID]=52", "takeoffs"),
        ("BidLayers", 53, "[BidConditions] SET [BidLayerUID]=53", "conditions"),
    )

    @staticmethod
    def _delete(writer, database, bid_uid, table, uid):
        deleted = {"new": [], "updated": [], "deleted_uids": [str(uid)]}
        if table == "Employees":
            return writer.save_employees(database, deleted)
        if table == "JobStatuses":
            return writer.save_job_statuses(database, deleted)
        if table == "BidAreas":
            return writer.save_bid_areas(
                database,
                bid_uid,
                BidAreaChangeset(new=[], updated=[], deleted_uids=[str(uid)]),
            )
        return writer.delete_layer(database, str(uid))

    @skips.requires_access
    @support.in_access_child
    def test_an_item_used_by_another_program_a_moment_ago_is_not_deleted(self):
        for table, uid, use, users in self.ITEMS:
            with (
                self.subTest(use=use),
                self._database() as (database, bid_uid, connections),
                _other_program(self, database) as store,
            ):
                writer = access.MdbWriter(connections)
                self._warm(connections, database)
                store("UPDATE " + use)
                with self.assertRaises(ItemInUseError) as refused:
                    self._delete(writer, database, bid_uid, table, uid)
                self.assertIn(f"because it is used by {users}", str(refused.exception))
                self.assertEqual(self._stored(connections, database, table, uid), 1)

    @skips.requires_access
    @support.in_access_child
    def test_a_later_delete_of_one_transaction_sees_the_other_program_too(self):
        with (
            self._database() as (database, _bid_uid, connections),
            _other_program(self, database) as store,
        ):
            writer = access.MdbWriter(connections)
            self._warm(connections, database)
            store("UPDATE [BidConditions] SET [BidLayerUID]=53")
            with (
                self.assertRaises(ItemInUseError),
                writer._connection(database),
            ):
                self.assertTrue(writer.delete_layer(database, "54"))
                writer.delete_layer(database, "53")
            for uid in (53, 54):
                self.assertEqual(
                    self._stored(connections, database, "BidLayers", uid), 1
                )

    @skips.requires_access
    @support.in_access_child
    def test_unused_items_are_deleted_while_another_program_has_the_file(self):
        with (
            self._database() as (database, bid_uid, connections),
            _other_program(self, database) as store,
        ):
            writer = access.MdbWriter(connections)
            store("UPDATE [Bids] SET [EstimatorUID]=50")
            self._warm(connections, database)
            store("UPDATE [Bids] SET [EstimatorUID]=NULL")
            for table, uid in (
                ("Employees", 50),
                ("JobStatuses", 51),
                ("BidAreas", 52),
                ("BidLayers", 53),
            ):
                with self.subTest(table=table):
                    self.assertIsNotNone(
                        self._delete(writer, database, bid_uid, table, uid)
                    )
                    self.assertEqual(self._stored(connections, database, table, uid), 0)

    @skips.requires_access
    @support.in_access_child
    def test_the_refusal_names_the_bid_as_the_other_program_stored_it(self):
        with (
            self._database() as (database, bid_uid, connections),
            _other_program(self, database) as store,
        ):
            writer = access.MdbWriter(connections)
            self._warm(connections, database)
            store("UPDATE [Bids] SET [EstimatorUID]=50, [JobName]='Dam'")
            with self.assertRaisesRegex(ItemInUseError, 'used by bid "Dam"'):
                self._delete(writer, database, bid_uid, "Employees", 50)

    @skips.requires_access
    @support.in_access_child
    def test_a_transaction_that_removes_the_last_use_can_delete_the_item(self):
        for table, uid, use, _users in self.ITEMS:
            with (
                self.subTest(use=use),
                self._database() as (database, bid_uid, connections),
            ):
                writer = access.MdbWriter(connections)
                with writer._connection(database) as lease:
                    lease.cursor().execute("UPDATE " + use)
                with writer._connection(database) as lease:
                    lease.cursor().execute("UPDATE " + use.rpartition("=")[0] + "=NULL")
                    self.assertIsNotNone(
                        self._delete(writer, database, bid_uid, table, uid)
                    )
                self.assertEqual(self._stored(connections, database, table, uid), 0)

    @skips.requires_access
    @support.in_access_child
    def test_a_condition_type_or_folder_used_a_moment_ago_is_not_deleted(self):
        for table, column, insert in (
            (
                "CdnTypes",
                "CdnTypeUID",
                "INSERT INTO [CdnTypes] ([UID],[Name]) VALUES (55,'T')",
            ),
            (
                "BidConditionFolders",
                "BidConditionFolderUID",
                (
                    "INSERT INTO [BidConditionFolders] ([UID],[BidUID],[Name]) "
                    "VALUES (55,1,'F')"
                ),
            ),
        ):
            with (
                self.subTest(table=table),
                self._database() as (database, _bid_uid, connections),
                _other_program(self, database) as store,
            ):
                store(insert)
                writer = access.MdbWriter(connections)
                with writer._connection(database) as lease:
                    lease.cursor().execute(
                        _USE_SQL.format(column=bracketed(column))
                    ).fetchall()
                store(_USE_ITEM_SQL.format(column=bracketed(column)))
                if table == "CdnTypes":
                    deleted = writer.save_condition_types(
                        database, {"deleted_uids": ["55"]}
                    )
                else:
                    deleted = writer.delete_condition_folders(database, ["55"])
                self.assertFalse(deleted)
                self.assertEqual(self._stored(connections, database, table, 55), 1)


class AccessSaveAfterAnotherProgramTests(_SharedAccessDatabase):
    def _rows(self, connections, database, statement, *values):
        connections.close()
        with connections.connection(database) as lease:
            return [
                tuple(row)
                for row in lease.cursor().execute(statement, *values).fetchall()
            ]

    @skips.requires_access
    @support.in_access_child
    def test_set_scale_converts_from_the_scale_another_program_stored(self):
        with (
            self._database() as (database, _bid_uid, connections),
            _other_program(self, database) as store,
        ):
            with connections.connection(database) as lease:
                cursor = lease.cursor()
                page_uid = cursor.execute("SELECT [UID] FROM [BidPages]").fetchone()[0]
                cursor.execute(
                    "UPDATE [BidTakeoffs] SET [BidPageUID]=?, [Position]=?",
                    page_uid,
                    b"100;100;200;200\n",
                )
            connections.close()
            writer = access.MdbWriter(connections)
            self._warm(connections, database)
            store("UPDATE [BidPages] SET [ScaleFactor2]=24")
            self.assertTrue(writer.save_page_scale(database, str(page_uid), 1, 96))
            self.assertEqual(
                self._rows(
                    connections, database, "SELECT [Position] FROM [BidTakeoffs]"
                ),
                [(b"400;400;800;800\n",)],
            )

    @skips.requires_access
    @support.in_access_child
    def test_a_new_bid_gets_the_number_after_the_one_another_program_used(self):
        with (
            self._database() as (database, _bid_uid, connections),
            _other_program(self, database) as store,
        ):
            writer = access.MdbWriter(connections)
            self._warm(connections, database)
            store("UPDATE [Settings] SET [NextBidNo]=8")
            created = writer.create_bid(database, None, {"job_name": "Dam"})
            self.assertEqual(
                self._rows(
                    connections,
                    database,
                    "SELECT [BidNo] FROM [Bids] WHERE [UID]=?",
                    int(created),
                ),
                [(8,)],
            )
            self.assertEqual(
                self._rows(connections, database, "SELECT [NextBidNo] FROM [Settings]"),
                [(9,)],
            )

    @skips.requires_access
    @support.in_access_child
    def test_a_new_condition_gets_the_number_after_the_highest_stored_one(self):
        with (
            self._database() as (database, bid_uid, connections),
            _other_program(self, database) as store,
        ):
            writer = access.MdbWriter(connections)
            self._warm(connections, database)
            store("UPDATE [BidConditions] SET [RefNo]=40")
            created = writer.insert_condition(
                database,
                bid_uid,
                CreateConditionSpec(
                    name="Slab", condition_type=Condition.TYPE_AREA, thickness=1.0
                ),
            )
            self.assertEqual(
                self._rows(
                    connections,
                    database,
                    "SELECT [RefNo] FROM [BidConditions] WHERE [UID]=?",
                    int(created),
                ),
                [(41,)],
            )

    @skips.requires_access
    @support.in_access_child
    def test_a_bid_another_program_locked_a_moment_ago_keeps_its_status(self):
        with (
            self._database() as (database, bid_uid, connections),
            _other_program(self, database) as store,
        ):
            for statement in (
                "UPDATE [JobStatuses] SET [Locked]=0 WHERE [UID]=51",
                "INSERT INTO [JobStatuses] ([UID],[Name],[Locked]) VALUES (55,'Lost',-1)",
                "UPDATE [Bids] SET [JobStatusUID]=51",
            ):
                store(statement)
            writer = access.MdbWriter(connections)
            self._warm(connections, database)
            store("UPDATE [JobStatuses] SET [Locked]=-1 WHERE [UID]=51")
            self.assertFalse(
                writer.save_cover_sheet(database, bid_uid, {"job_status_uid": "55"})
            )
            self.assertEqual(
                self._rows(connections, database, "SELECT [JobStatusUID] FROM [Bids]"),
                [(51,)],
            )
