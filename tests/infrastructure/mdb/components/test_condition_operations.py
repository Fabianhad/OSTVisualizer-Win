import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.collaboration_dtos import DatabaseMutationRequest
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.update_condition_dto import (
    ConditionNumberOverflowError,
    UpdateConditionDto,
)
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseWriteError,
)
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.application.use_cases.project.update_condition_use_case import (
    UpdateConditionUseCase,
)
from ost_visualizer.domain.services.uom_service import (
    CALC_COUNT,
    CALC_LINEAR_BOTH_SIDES,
    CALC_LINEAR_LENGTH,
    CALC_VOLUME,
    UOM_CUBIC_FEET,
    UOM_EACH,
    UOM_LINEAR_FEET,
    UOM_M,
    UOM_M2,
    UOM_M3,
    UOM_SQUARE_FEET,
)
from ost_visualizer.infrastructure.database.bid_owned_identity import (
    DuplicateBidOwnedUidError,
    MissingBidOwnedUidError,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.components.serialization import encode_text_blob
from ost_visualizer.infrastructure.mdb.connection_manager import MdbConnectionManager
from ost_visualizer.infrastructure.mdb.mdb_writer import MdbWriter
from ost_visualizer.shared.texts import (
    CONDITION_OPERATIONS_MESSAGE_CANNOT_RENUMBER_THE_CONDITIONS_NO_TEMPORARY,
)
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.helpers.mdb.operations import (
    _ParameterLimitedSqliteOps,
    _SqliteCursorWrapper,
    _SqliteRow,
)
from tests.helpers.mdb.real_write_contract import (
    ListParamConnection,
    ListParamCursor,
    RealContractOps,
    contract_db as _contract_db,
)
from tests.paths import REPO_ROOT

_INSERT_SQL = "INSERT INTO {table} (UID, BidUID, BidConditionUID) VALUES (?, 1, ?)"
_SELECT_SQL = "SELECT UID FROM {table}"
_COLS_SQL = "SELECT {names_sql} FROM BidConditions WHERE {where}"
_TEST_EVERY_UPDATABLE_FIELD_WRITES_ITS_OWN_COLUMN_SQL = (
    "SELECT {column} FROM BidConditions WHERE UID = 10"
)
_INSERT_2_SQL = (
    "INSERT INTO BidConditions VALUES (10, 1, 'Wall', {uom_linear_feet}, "
    "{calc_linear_length})"
)
_UIDS_SQL = "SELECT UID FROM {table} {where} ORDER BY UID"
_INSERT_3_SQL = "INSERT INTO {table} VALUES (1)"
_SELECT_2_SQL = "SELECT UID FROM {table} ORDER BY UID"
_ROWS_SQL = "SELECT * FROM {table} ORDER BY 1"
_INSERT_4_SQL = "INSERT INTO {table} VALUES (5, {value})"


def _database_opened() -> AssertionError:
    return AssertionError("the database was opened")


def _numeric_text_bound_as_a_parameter(parameter, query) -> AssertionError:
    return AssertionError(
        f"numeric text bound as a parameter: {parameter!r} in {query}"
    )


def _database_creation_failed() -> AssertionError:
    return AssertionError("database creation failed")


def _overflowing_shift(result) -> AssertionError:
    return AssertionError(f"overflowing shift: {result!r}")


def _overflowing_shift_changed_rows(refs) -> AssertionError:
    return AssertionError(f"overflowing shift changed rows: {refs}")


def _free_number_below_the_limit(result) -> AssertionError:
    return AssertionError(f"free number below the limit: {result!r}")


def _free_number_below_the_limit_2(refs) -> AssertionError:
    return AssertionError(f"free number below the limit: {refs}")


def _renumber_near_the_limit(renumbered, rows) -> AssertionError:
    return AssertionError(f"renumber near the limit: {renumbered} {rows}")


def _no_overflow_error(label) -> AssertionError:
    return AssertionError(f"{label}: no overflow error")


def _partial_schema_error(exc) -> AssertionError:
    return AssertionError(f"partial schema: {exc}")


def _partial_schema_changed_rows(rows) -> AssertionError:
    return AssertionError(f"partial schema changed rows: {rows}")


def _partial_schema_was_accepted() -> AssertionError:
    return AssertionError("the delete ran on a partial schema")


def _changed_rows(label, rows) -> AssertionError:
    return AssertionError(f"{label} changed rows: {rows}")


def _assertion_error_message(label, exc) -> AssertionError:
    return AssertionError(f"{label}: {exc}")


class ConditionOperationsPersistenceTests(unittest.TestCase):
    def test_delete_condition_removes_all_ancillary_condition_dependents(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("CREATE TABLE Bids (UID INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute(
            "CREATE TABLE BidConditions (UID INTEGER PRIMARY KEY, BidUID INTEGER)"
        )
        conn.execute(
            "CREATE TABLE BidLaborActivity ("
            "UID INTEGER PRIMARY KEY, BidUID INTEGER, BidConditionUID INTEGER "
            "REFERENCES BidConditions(UID))"
        )
        conn.execute(
            "CREATE TABLE BidPercents ("
            "UID INTEGER PRIMARY KEY, BidLaborActivityUID INTEGER "
            "REFERENCES BidLaborActivity(UID))"
        )
        conn.execute(
            "CREATE TABLE BidTypGroupViews ("
            "UID INTEGER PRIMARY KEY, BidUID INTEGER, BidConditionUID INTEGER "
            "REFERENCES BidConditions(UID))"
        )
        conn.execute(
            "CREATE TABLE AffectDPCTypGroupViews ("
            "UID INTEGER PRIMARY KEY, BidTypGroupViewUID INTEGER "
            "REFERENCES BidTypGroupViews(UID))"
        )
        conn.executemany(
            "INSERT INTO BidConditions (UID, BidUID) VALUES (?, 1)", ((10,), (11,))
        )
        for table, deleted_uid, surviving_uid in (
            ("BidTakeoffTotals", 100, 300),
            ("BidTypicalGroupTotals", 101, 301),
        ):
            conn.execute(
                f"CREATE TABLE {table} (UID INTEGER PRIMARY KEY, BidUID INTEGER, "
                "BidConditionUID INTEGER REFERENCES BidConditions(UID))"
            )
            conn.executemany(
                _INSERT_SQL.format(table=table),
                ((deleted_uid, 10), (surviving_uid, 11)),
            )
        conn.executemany(
            "INSERT INTO BidLaborActivity "
            "(UID, BidUID, BidConditionUID) VALUES (?, 1, ?)",
            ((20, 10), (21, 11)),
        )
        conn.executemany(
            "INSERT INTO BidPercents (UID, BidLaborActivityUID) VALUES (?, ?)",
            ((30, 20), (31, 21)),
        )
        conn.executemany(
            "INSERT INTO BidTypGroupViews "
            "(UID, BidUID, BidConditionUID) VALUES (?, 1, ?)",
            ((40, 10), (41, 11)),
        )
        conn.executemany(
            "INSERT INTO AffectDPCTypGroupViews "
            "(UID, BidTypGroupViewUID) VALUES (?, ?)",
            ((50, 40), (51, 41)),
        )
        self.assertTrue(RealContractOps(conn).delete_conditions("bid.mdb", "1", ["10"]))
        for table, surviving_uid in (
            ("BidPercents", 31),
            ("BidLaborActivity", 21),
            ("AffectDPCTypGroupViews", 51),
            ("BidTypGroupViews", 41),
            ("BidTakeoffTotals", 300),
            ("BidTypicalGroupTotals", 301),
            ("BidConditions", 11),
        ):
            with self.subTest(table=table):
                self.assertEqual(
                    conn.execute(_SELECT_SQL.format(table=table)).fetchall(),
                    [(surviving_uid,)],
                )

    def test_condition_delete_clears_surviving_takeoff_self_references(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute("CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER)")
        conn.execute(
            "CREATE TABLE BidTakeoffs ("
            "UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER, "
            "ParentUID INTEGER, TypGroupTakeoffUID INTEGER, "
            "TypPageTakeoffUID INTEGER, TypGroupMarkerUID INTEGER)"
        )
        conn.executemany("INSERT INTO BidConditions VALUES (?, 1)", ((10,), (11,)))
        conn.executemany(
            "INSERT INTO BidTakeoffs VALUES (?, 1, ?, ?, ?, ?, ?)",
            (
                (70, 10, None, None, None, None),
                (80, 11, 70, 70, 70, 70),
                (81, 11, 80, 80, 80, 80),
            ),
        )
        self.assertTrue(RealContractOps(conn).delete_conditions("bid.mdb", "1", ["10"]))
        self.assertEqual(
            conn.execute(
                "SELECT UID, ParentUID, TypGroupTakeoffUID, TypPageTakeoffUID, "
                "TypGroupMarkerUID FROM BidTakeoffs ORDER BY UID"
            ).fetchall(),
            [(80, None, None, None, None), (81, 80, 80, 80, 80)],
        )

    def test_condition_delete_removes_condition_user_companion_rows(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute("CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditionUser ("
            "UID INTEGER, BidUID INTEGER, ConditionUID INTEGER)"
        )
        conn.executemany("INSERT INTO BidConditions VALUES (?, 1)", ((10,), (11,)))
        conn.executemany(
            "INSERT INTO BidConditionUser VALUES (?, 1, ?)", ((20, 10), (21, 11))
        )
        self.assertTrue(RealContractOps(conn).delete_conditions("bid.mdb", "1", ["10"]))
        self.assertEqual(
            conn.execute("SELECT * FROM BidConditionUser").fetchall(), [(21, 1, 11)]
        )
        self.assertEqual(
            conn.execute("SELECT * FROM BidConditions").fetchall(), [(11, 1)]
        )

    def test_condition_delete_removes_annotations_linked_by_to_takeoff(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute("CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER)")
        conn.execute(
            "CREATE TABLE BidTakeoffs ("
            "UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)"
        )
        conn.execute(
            "CREATE TABLE BidDimensions ("
            "UID INTEGER, BidTakeoffFromUID INTEGER, BidTakeoffToUID INTEGER)"
        )
        conn.executemany("INSERT INTO BidConditions VALUES (?, 1)", ((10,), (11,)))
        conn.executemany(
            "INSERT INTO BidTakeoffs VALUES (?, 1, ?)", ((70, 10), (80, 11))
        )
        conn.executemany(
            "INSERT INTO BidDimensions VALUES (?, ?, ?)",
            ((90, 80, 70), (91, 70, 80), (92, 80, 80)),
        )
        self.assertTrue(RealContractOps(conn).delete_conditions("bid.mdb", "1", ["10"]))
        self.assertEqual(
            conn.execute("SELECT * FROM BidDimensions").fetchall(), [(92, 80, 80)]
        )
        self.assertEqual(
            conn.execute("SELECT UID FROM BidTakeoffs").fetchall(), [(80,)]
        )

    def test_condition_duplicate_reserves_dangling_ancillary_condition_uid(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, Name TEXT)"
        )
        conn.execute(
            "CREATE TABLE BidTakeoffTotals (UID INTEGER, BidConditionUID INTEGER)"
        )
        conn.execute(
            "INSERT INTO BidConditions VALUES (7, 1, 'source-guid', 1, 'Source')"
        )
        conn.execute("INSERT INTO BidTakeoffTotals VALUES (1, 8)")
        new_uids = RealContractOps(conn).duplicate_conditions("bid.mdb", "1", ["7"])
        self.assertEqual(new_uids, ["9"])
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) FROM BidTakeoffTotals AS totals "
                "INNER JOIN BidConditions AS conditions "
                "ON totals.BidConditionUID=conditions.UID"
            ).fetchone()[0],
            0,
        )

    def test_condition_duplicate_rejects_cross_bid_batch_before_insert(self):
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, Name TEXT)"
        )
        conn.executemany(
            "INSERT INTO BidConditions VALUES (?, ?, ?, 1, ?)",
            ((7, 1, "first-guid", "First"), (8, 2, "other-guid", "Other")),
        )
        with self.assertLogs("test", level="ERROR") as logs:
            result = RealContractOps(conn).duplicate_conditions(
                "malformed.mdb", "1", ["7", "8"]
            )
        self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
        self.assertIn("BidConditions.UID=8", logs.output[0])
        self.assertEqual(result, [])
        self.assertEqual(
            conn.execute(
                "SELECT UID, BidUID FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [(7, 1), (8, 2)],
        )

    def test_condition_delete_rejects_cross_bid_batch_before_cascade(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER)")
        conn.execute(
            "CREATE TABLE BidTakeoffs ("
            "UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)"
        )
        conn.executemany("INSERT INTO BidConditions VALUES (?, ?)", ((7, 1), (8, 2)))
        conn.execute("INSERT INTO BidTakeoffs VALUES (70, 1, 7)")
        with self.assertLogs("test", level="ERROR") as logs:
            result = RealContractOps(conn).delete_conditions(
                "malformed.mdb", "1", ["7", "8"]
            )
        self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
        self.assertIn("BidConditions.UID=8", logs.output[0])
        self.assertFalse(result)
        self.assertEqual(
            conn.execute("SELECT UID FROM BidConditions ORDER BY UID").fetchall(),
            [(7,), (8,)],
        )
        self.assertEqual(
            conn.execute("SELECT UID FROM BidTakeoffs").fetchall(), [(70,)]
        )

    def test_condition_cross_bid_duplicate_requires_destination_bid_before_insert(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, Name TEXT, "
            "BidLayerUID INTEGER, BidConditionFolderUID INTEGER)"
        )
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute(
            "INSERT INTO BidConditions VALUES (7, 1, 'source-guid', 1, "
            "'Source', NULL, NULL)"
        )
        with self.assertLogs("test", level="ERROR") as logs:
            result = RealContractOps(conn).duplicate_conditions_to_bid(
                "malformed.mdb", "1", "99", ["7"]
            )
        self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
        self.assertIn("Bids has no row for UID 99", logs.output[0])
        self.assertEqual(result, {})
        self.assertEqual(
            conn.execute("SELECT UID, BidUID FROM BidConditions").fetchall(),
            [(7, 1)],
        )

    def test_condition_cross_bid_duplicate_normalizes_uom_for_destination_system(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER, MeasureBase INTEGER)")
        conn.executemany("INSERT INTO Bids VALUES (?, ?)", ((1, 0), (2, 1), (3, 0)))
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, Name TEXT, "
            "Quantity1 INTEGER, UOM1 INTEGER, BidLayerUID INTEGER, "
            "BidConditionFolderUID INTEGER)"
        )
        conn.executemany(
            "INSERT INTO BidConditions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    7,
                    1,
                    "imperial-guid",
                    1,
                    "Imperial",
                    CALC_LINEAR_LENGTH,
                    UOM_LINEAR_FEET,
                    5,
                    6,
                ),
                (8, 2, "metric-guid", 3, "Metric", CALC_LINEAR_LENGTH, UOM_M, 5, 6),
                (
                    9,
                    3,
                    "same-guid",
                    1,
                    "Same",
                    CALC_LINEAR_LENGTH,
                    UOM_LINEAR_FEET,
                    5,
                    6,
                ),
            ),
        )
        ops = RealContractOps(conn)
        result = ops.duplicate_conditions_to_bid("mixed.mdb", "1", "2", ["7"])
        self.assertEqual(len(result), 1)
        duplicated_uid = int(result["7"])
        self.assertEqual(
            conn.execute(
                "SELECT BidUID, Quantity1, UOM1, RefNo, Name, BidLayerUID, "
                "BidConditionFolderUID FROM BidConditions WHERE UID=?",
                (duplicated_uid,),
            ).fetchone(),
            (2, CALC_LINEAR_LENGTH, UOM_M, 4, "Imperial", None, None),
        )
        guid = conn.execute(
            "SELECT GUID FROM BidConditions WHERE UID=?", (duplicated_uid,)
        ).fetchone()[0]
        self.assertNotEqual(guid, "imperial-guid")
        self.assertRegex(guid, r"^\{[0-9A-F-]{36}\}$")
        # Metric source into an imperial bid maps back to an imperial linear unit.
        result = ops.duplicate_conditions_to_bid("mixed.mdb", "2", "3", ["8"])
        self.assertEqual(
            conn.execute(
                "SELECT BidUID, UOM1, RefNo FROM BidConditions WHERE UID=?",
                (int(result["8"]),),
            ).fetchone(),
            (3, UOM_LINEAR_FEET, 2),
        )
        # Same measurement system keeps the stored unit.
        result = ops.duplicate_conditions_to_bid("mixed.mdb", "3", "1", ["9"])
        self.assertEqual(
            conn.execute(
                "SELECT BidUID, UOM1 FROM BidConditions WHERE UID=?",
                (int(result["9"]),),
            ).fetchone(),
            (1, UOM_LINEAR_FEET),
        )

    def test_condition_insert_rejects_cross_bid_relationship_before_insert(self):
        for layer_uid, folder_uid in (("8", "9"), ("7", "10"), ("8", None)):
            with self.subTest(layer_uid=layer_uid, folder_uid=folder_uid):
                conn = sqlite3.connect(":memory:")
                conn.execute("CREATE TABLE Bids (UID INTEGER)")
                conn.execute(
                    "CREATE TABLE BidConditions ("
                    "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, "
                    "Name TEXT, Type INTEGER, BidLayerUID INTEGER, "
                    "BidConditionFolderUID INTEGER)"
                )
                conn.execute("CREATE TABLE BidLayers (UID INTEGER, BidUID INTEGER)")
                conn.execute(
                    "CREATE TABLE BidConditionFolders (UID INTEGER, BidUID INTEGER)"
                )
                conn.executemany("INSERT INTO Bids VALUES (?)", ((1,), (2,)))
                conn.executemany(
                    "INSERT INTO BidLayers VALUES (?, ?)", ((7, 1), (8, 2))
                )
                conn.executemany(
                    "INSERT INTO BidConditionFolders VALUES (?, ?)", ((9, 1), (10, 2))
                )
                with self.assertLogs("test", level="ERROR") as logs:
                    result = RealContractOps(conn).insert_condition(
                        "malformed.mdb",
                        "1",
                        CreateConditionSpec(
                            name="Invalid",
                            condition_type=1,
                            layer_uid=layer_uid,
                            folder_uid=folder_uid,
                        ),
                    )
                self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
                self.assertIsNone(result)
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone()[0], 0
                )

    def test_condition_insert_persists_spec_with_next_identity_and_scoped_owners(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, Name TEXT, "
            "Type INTEGER, Backout INTEGER, BidLayerUID INTEGER, "
            "BidConditionFolderUID INTEGER, Notes BLOB, CdnTypeUID INTEGER, "
            "Width REAL)"
        )
        conn.execute("CREATE TABLE BidLayers (UID INTEGER, BidUID INTEGER)")
        conn.execute("CREATE TABLE BidConditionFolders (UID INTEGER, BidUID INTEGER)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute("INSERT INTO BidLayers VALUES (7, 1)")
        conn.execute("INSERT INTO BidConditionFolders VALUES (9, 1)")
        conn.executemany(
            "INSERT INTO BidConditions (UID, BidUID, RefNo) VALUES (?, ?, ?)",
            ((3, 1, 5), (4, 2, 40)),
        )
        new_uid = RealContractOps(conn).insert_condition(
            "bid.mdb",
            "1",
            CreateConditionSpec(
                name="Wall",
                condition_type=2,
                backout=True,
                layer_uid="7",
                folder_uid="9",
                notes="hello",
                width=3.5,
            ),
        )
        self.assertEqual(new_uid, "5")
        row = conn.execute(
            "SELECT UID, BidUID, RefNo, Name, Type, Backout, BidLayerUID, "
            "BidConditionFolderUID, Notes, CdnTypeUID, Width, GUID "
            "FROM BidConditions WHERE UID=5"
        ).fetchone()
        self.assertEqual(row[:11], (5, 1, 6, "Wall", 2, -1, 7, 9, b"hello", None, 3.5))
        self.assertRegex(row[11], r"^\{[0-9A-F-]{36}\}$")

    def test_condition_insert_defaults_root_layer_folder_and_empty_notes_to_null(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, Name TEXT, "
            "Type INTEGER, Backout INTEGER, BidLayerUID INTEGER, "
            "BidConditionFolderUID INTEGER, Notes BLOB)"
        )
        conn.execute("INSERT INTO Bids VALUES (1)")
        new_uid = RealContractOps(conn).insert_condition(
            "bid.mdb", "1", CreateConditionSpec(name="Plain", condition_type=1)
        )
        self.assertEqual(new_uid, "1")
        self.assertEqual(
            conn.execute(
                "SELECT RefNo, Backout, BidLayerUID, BidConditionFolderUID, Notes "
                "FROM BidConditions WHERE UID=1"
            ).fetchone(),
            (1, 0, None, None, None),
        )

    def test_condition_update_rejects_cross_bid_relationships_atomically(self):
        for layer_uid, folder_uid in (("8", "9"), ("7", "10"), ("8", "10")):
            with self.subTest(layer_uid=layer_uid, folder_uid=folder_uid):
                conn = sqlite3.connect(":memory:")
                conn.execute("CREATE TABLE Bids (UID INTEGER)")
                conn.execute(
                    "CREATE TABLE BidConditions ("
                    "UID INTEGER, BidUID INTEGER, Name TEXT, BidLayerUID INTEGER, "
                    "BidConditionFolderUID INTEGER)"
                )
                conn.execute("CREATE TABLE BidLayers (UID INTEGER, BidUID INTEGER)")
                conn.execute(
                    "CREATE TABLE BidConditionFolders (UID INTEGER, BidUID INTEGER)"
                )
                conn.executemany("INSERT INTO Bids VALUES (?)", ((1,), (2,)))
                conn.execute(
                    "INSERT INTO BidConditions VALUES (50, 1, 'Original', 7, 9)"
                )
                conn.executemany(
                    "INSERT INTO BidLayers VALUES (?, ?)", ((7, 1), (8, 2))
                )
                conn.executemany(
                    "INSERT INTO BidConditionFolders VALUES (?, ?)", ((9, 1), (10, 2))
                )
                updates = UpdateConditionDto()
                updates.set("name", "Unexpected mutation")
                updates.set("layer_uid", layer_uid)
                updates.set("folder_uid", folder_uid)
                with self.assertLogs("test", level="ERROR") as logs:
                    success = RealContractOps(conn).update_condition(
                        "malformed.mdb", "1", "50", updates
                    )
                self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
                self.assertFalse(success)
                self.assertEqual(
                    conn.execute(
                        "SELECT Name, BidLayerUID, BidConditionFolderUID "
                        "FROM BidConditions WHERE UID=50"
                    ).fetchone(),
                    ("Original", 7, 9),
                )

    def test_condition_update_persists_mapped_fields_and_clears_empty_relationships(
        self,
    ):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, Name TEXT, Type INTEGER, Backout INTEGER, "
            "BidLayerUID INTEGER, BidConditionFolderUID INTEGER, Notes BLOB, "
            "CdnTypeUID INTEGER, UOM1 INTEGER)"
        )
        conn.execute("CREATE TABLE BidLayers (UID INTEGER, BidUID INTEGER)")
        conn.execute("CREATE TABLE BidConditionFolders (UID INTEGER, BidUID INTEGER)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute("INSERT INTO BidLayers VALUES (8, 1)")
        conn.execute("INSERT INTO BidConditionFolders VALUES (10, 1)")
        conn.executemany(
            "INSERT INTO BidConditions VALUES (?, 1, 'Original', 1, 0, 7, 9, X'41', 4, 0)",
            ((50,), (51,)),
        )
        ops = RealContractOps(conn)
        updates = UpdateConditionDto()
        updates.set("name", "Renamed")
        updates.set("backout", True)
        updates.set("layer_uid", "8")
        updates.set("folder_uid", "10")
        updates.set("notes", "note")
        updates.set("uom1", 13)
        updates.set("not_a_condition_field", "ignored")
        self.assertTrue(ops.update_condition("bid.mdb", "1", "50", updates))
        self.assertEqual(
            conn.execute(
                "SELECT UID, Name, Backout, BidLayerUID, BidConditionFolderUID, "
                "Notes, CdnTypeUID, UOM1 FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [
                (50, "Renamed", -1, 8, 10, b"note", 4, 13),
                (51, "Original", 0, 7, 9, b"A", 4, 0),
            ],
        )
        clearing = UpdateConditionDto()
        clearing.set("layer_uid", None)
        clearing.set("folder_uid", "")
        clearing.set("notes", "")
        clearing.set("cdn_type_uid", None)
        clearing.set("backout", False)
        self.assertTrue(ops.update_condition("bid.mdb", "1", "50", clearing))
        self.assertEqual(
            conn.execute(
                "SELECT Backout, BidLayerUID, BidConditionFolderUID, Notes, CdnTypeUID "
                "FROM BidConditions WHERE UID=50"
            ).fetchone(),
            (0, None, None, None, None),
        )

    def test_condition_update_without_persistable_changes_is_a_noop_success(self):
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT)"
        )
        conn.execute("INSERT INTO BidConditions VALUES (50, 1, 'Original')")
        ops = RealContractOps(conn)
        unknown_only = UpdateConditionDto()
        unknown_only.set("not_a_condition_field", "ignored")
        self.assertTrue(
            ops.update_condition("bid.mdb", "1", "50", UpdateConditionDto())
        )
        self.assertTrue(ops.update_condition("bid.mdb", "1", "50", unknown_only))
        self.assertEqual(
            conn.execute("SELECT Name FROM BidConditions").fetchall(), [("Original",)]
        )

    def test_condition_update_ref_no_shifts_only_conflicting_peers(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, RefNo INTEGER)"
        )
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.executemany(
            "INSERT INTO BidConditions VALUES (?, ?, ?)",
            ((50, 1, 4), (51, 1, 1), (52, 1, 2), (53, 1, 3), (60, 2, 2)),
        )
        updates = UpdateConditionDto()
        updates.set("ref_no", "2")
        self.assertTrue(
            RealContractOps(conn).update_condition("bid.mdb", "1", "50", updates)
        )
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [(50, 2), (51, 1), (52, 3), (53, 4), (60, 2)],
        )

    def test_condition_delete_rejects_duplicate_physical_uid_before_cascade(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER)")
        conn.execute(
            "CREATE TABLE BidTakeoffs (UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)"
        )
        conn.executemany("INSERT INTO BidConditions VALUES (?, ?)", ((7, 1), (7, 1)))
        conn.execute("INSERT INTO BidTakeoffs VALUES (70, 1, 7)")
        with self.assertLogs("test", level="ERROR") as logs:
            self.assertFalse(
                RealContractOps(conn).delete_conditions("malformed.mdb", "1", ["7"])
            )
        self.assertIs(logs.records[0].exc_info[0], DuplicateBidOwnedUidError)
        self.assertIn("BidConditions contains duplicate UID 7", logs.output[0])
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone()[0], 2
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidTakeoffs").fetchone()[0], 1
        )

    def test_duplicate_conditions_batches_source_reads_and_identity_scans(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, Name TEXT)"
        )
        conn.executemany(
            "INSERT INTO BidConditions VALUES (?, 1, ?, ?, ?)",
            ((uid, f"source-{uid}", uid, f"Condition {uid}") for uid in range(1, 101)),
        )
        statements = []
        conn.set_trace_callback(statements.append)
        result = RealContractOps(conn).duplicate_conditions(
            "large.mdb", "1", [str(uid) for uid in range(1, 101)]
        )
        max_queries = [
            sql for sql in statements if sql.lstrip().upper().startswith("SELECT MAX")
        ]
        source_queries = [
            sql
            for sql in statements
            if "FROM [BIDCONDITIONS]" in sql.upper()
            and "[GUID]" in sql.upper()
            and "[NAME]" in sql.upper()
        ]
        self.assertEqual(result, [str(uid) for uid in range(101, 201)])
        self.assertEqual(len(max_queries), 2)
        self.assertLessEqual(len(source_queries), 2)
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo, Name FROM BidConditions WHERE UID > 100 "
                "ORDER BY UID"
            ).fetchall(),
            [(uid + 100, uid + 100, f"Condition {uid}") for uid in range(1, 101)],
        )

    def test_orphan_condition_edit_and_delete_reject_before_mutation(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions ("
            "UID INTEGER, BidUID INTEGER, Name TEXT, RefNo INTEGER)"
        )
        conn.execute("INSERT INTO BidConditions VALUES (7, 99, 'Orphan condition', 4)")
        ops = RealContractOps(conn)
        updates = UpdateConditionDto()
        updates.set("name", "Changed")
        with self.assertLogs("test", level="ERROR") as edit_logs:
            self.assertFalse(ops.update_condition("malformed.mdb", "99", "7", updates))
        self.assertIn("Bids has no row for UID 99", edit_logs.output[0])
        self.assertEqual(
            conn.execute("SELECT Name FROM BidConditions WHERE UID=7").fetchone()[0],
            "Orphan condition",
        )
        with self.assertLogs("test", level="ERROR") as renumber_logs:
            self.assertFalse(ops.renumber_conditions("malformed.mdb", "99", ["7"]))
        self.assertIn("Bids has no row for UID 99", renumber_logs.output[0])
        self.assertEqual(
            conn.execute("SELECT RefNo FROM BidConditions WHERE UID=7").fetchone()[0],
            4,
        )
        with self.assertLogs("test", level="ERROR") as delete_logs:
            self.assertFalse(ops.delete_conditions("malformed.mdb", "99", ["7"]))
        self.assertIn("Bids has no row for UID 99", delete_logs.output[0])
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone()[0], 1
        )

    def test_renumber_conditions_assigns_requested_order_and_leaves_other_conditions(
        self,
    ):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, RefNo INTEGER)"
        )
        conn.execute("INSERT INTO Bids VALUES (1)")
        conn.executemany(
            "INSERT INTO BidConditions VALUES (?, ?, ?)",
            ((7, 1, 1), (8, 1, 2), (9, 1, 3), (10, 1, 9), (70, 2, 2)),
        )
        self.assertTrue(
            RealContractOps(conn).renumber_conditions("bid.mdb", "1", ["9", "7", "8"])
        )
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [(7, 2), (8, 3), (9, 1), (10, 9), (70, 2)],
        )

    def test_renumber_conditions_rejects_foreign_bid_condition_without_changes(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Bids (UID INTEGER)")
        conn.execute(
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, RefNo INTEGER)"
        )
        conn.executemany("INSERT INTO Bids VALUES (?)", ((1,), (2,)))
        conn.executemany(
            "INSERT INTO BidConditions VALUES (?, ?, ?)", ((7, 1, 1), (8, 2, 2))
        )
        with self.assertLogs("test", level="ERROR") as logs:
            self.assertFalse(
                RealContractOps(conn).renumber_conditions("bid.mdb", "1", ["8", "7"])
            )
        self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [(7, 1), (8, 2)],
        )

    def test_condition_batch_operations_handle_empty_and_invalid_requests(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER)")
        conn.execute("INSERT INTO BidConditions VALUES (7, 1)")
        ops = RealContractOps(conn)
        self.assertEqual(ops.duplicate_conditions("bid.mdb", "1", []), [])
        self.assertEqual(ops.duplicate_conditions_to_bid("bid.mdb", "1", "2", []), {})
        self.assertEqual(
            ops.duplicate_conditions_to_bid("bid.mdb", "1", "2", ["", None]), {}
        )
        self.assertTrue(ops.delete_conditions("bid.mdb", "1", []))
        self.assertTrue(ops.renumber_conditions("bid.mdb", "1", []))
        with self.assertLogs("test", level="WARNING") as logs:
            self.assertFalse(ops.delete_conditions("bid.mdb", "1", ["7", "bad"]))
            self.assertFalse(ops.delete_conditions("bid.mdb", "bad", ["7"]))
            self.assertFalse(ops.renumber_conditions("bid.mdb", "1", ["bad"]))
        self.assertEqual(len(logs.records), 3)
        self.assertEqual(
            conn.execute("SELECT UID, BidUID FROM BidConditions").fetchall(), [(7, 1)]
        )


# ---------------------------------------------------------------------------
# Strict identifier binding for the whole module: Access Long columns do not take
# numeric text, but sqlite's INTEGER affinity silently coerces it, so a dropped
# int() on a bound uid would otherwise be invisible.
# ---------------------------------------------------------------------------


class _StrictExecute:
    original = None
    allow_copied_text = False


def _strict_identifier_execute(self, query, *params):
    flat = (
        params[0]
        if len(params) == 1 and isinstance(params[0], (list, tuple))
        else params
    )
    if _StrictExecute.allow_copied_text and query.startswith(
        "INSERT INTO [BidConditions]"
    ):
        # The copy of a stored row hands unchanged column values to the insert.
        return _StrictExecute.original(self, query, *params)
    for parameter in flat:
        if isinstance(parameter, str) and parameter.strip().lstrip("-").isdigit():
            raise _numeric_text_bound_as_a_parameter(parameter, query[:80])
    return _StrictExecute.original(self, query, *params)


def setUpModule():
    _StrictExecute.original = _SqliteCursorWrapper.execute
    _SqliteCursorWrapper.execute = _strict_identifier_execute


def tearDownModule():
    _SqliteCursorWrapper.execute = _StrictExecute.original


_COLUMNS = (
    "UID INTEGER, BidUID INTEGER, GUID TEXT, RefNo INTEGER, IsTemplate INTEGER, Curve INTEGER, "
    "SnapToGrid INTEGER, ManualLength INTEGER, MatAmount INTEGER, LabAmount INTEGER, "
    "SubAmount INTEGER, FontName TEXT, FontSize INTEGER, FontBold INTEGER, FontItalic INTEGER, "
    "ShowTakeoff INTEGER, Backout INTEGER, Name TEXT, Type INTEGER, CdnTypeUID INTEGER, "
    "BidLayerUID INTEGER, Height REAL, Width REAL, Depth REAL, Thickness REAL, Rise REAL, "
    "Run REAL, DisplaySize REAL, Shape INTEGER, Pattern INTEGER, Spacing REAL, ColorFill INTEGER, "
    "UOM1 INTEGER, UOM2 INTEGER, UOM3 INTEGER, Quantity1 INTEGER, Quantity2 INTEGER, "
    "Quantity3 INTEGER, Notes BLOB, DropRun INTEGER, DropValue REAL, RoundQuantity INTEGER, "
    "RoundUp REAL, Trim INTEGER, IsCurvedSegment INTEGER, Grid INTEGER, GridSize1 REAL, "
    "GridSize2 REAL, Gap REAL, DisplayDimension INTEGER, DisplayName INTEGER, "
    "DisplayGridWhileDrawing INTEGER, BidConditionFolderUID INTEGER"
)
_ONE_CHUNK_AND_THE_BID = 51
_ALL_COLUMN_NAMES = [part.split()[0] for part in _COLUMNS.split(", ")]


def _full_db(*extra):
    return _contract_db(
        "CREATE TABLE Bids (UID INTEGER, MeasureBase INTEGER)",
        "INSERT INTO Bids VALUES (1, 0)",
        "INSERT INTO Bids VALUES (2, 1)",
        "CREATE TABLE BidLayers (UID INTEGER, BidUID INTEGER)",
        "INSERT INTO BidLayers VALUES (30, 1)",
        "CREATE TABLE BidConditionFolders (UID INTEGER, BidUID INTEGER)",
        "INSERT INTO BidConditionFolders VALUES (40, 1)",
        f"CREATE TABLE BidConditions ({_COLUMNS})",
        *extra,
    )


_FULL_SPEC = {
    "name": "Wall",
    "condition_type": 3,
    "backout": True,
    "cdn_type_uid": "7",
    "layer_uid": "30",
    "height": 1.5,
    "width": 2.5,
    "depth": 3.5,
    "thickness": 4.5,
    "rise": 5.5,
    "run": 6.5,
    "display_size": 7.5,
    "shape": 2,
    "pattern": 3,
    "spacing": 8.5,
    "color_fill": 9,
    "uom1": 1,
    "uom2": 2,
    "uom3": 3,
    "calc_type1": 4,
    "calc_type2": 5,
    "calc_type3": 6,
    "notes": "memo",
    "drop_run": True,
    "drop_value": 9.5,
    "round_quantity": True,
    "round_up": 10.5,
    "trim": True,
    "is_curved_segment": True,
    "grid": True,
    "grid_size1": 11.5,
    "grid_size2": 12.5,
    "gap": 13.5,
    "display_dimension": True,
    "display_name": True,
    "display_grid_while_drawing": True,
    "folder_uid": "40",
}
_COLUMN_OF_FIELD = {
    "name": "Name",
    "condition_type": "Type",
    "backout": "Backout",
    "cdn_type_uid": "CdnTypeUID",
    "layer_uid": "BidLayerUID",
    "height": "Height",
    "width": "Width",
    "depth": "Depth",
    "thickness": "Thickness",
    "rise": "Rise",
    "run": "Run",
    "display_size": "DisplaySize",
    "shape": "Shape",
    "pattern": "Pattern",
    "spacing": "Spacing",
    "color_fill": "ColorFill",
    "uom1": "UOM1",
    "uom2": "UOM2",
    "uom3": "UOM3",
    "calc_type1": "Quantity1",
    "calc_type2": "Quantity2",
    "calc_type3": "Quantity3",
    "notes": "Notes",
    "drop_run": "DropRun",
    "drop_value": "DropValue",
    "round_quantity": "RoundQuantity",
    "round_up": "RoundUp",
    "trim": "Trim",
    "is_curved_segment": "IsCurvedSegment",
    "grid": "Grid",
    "grid_size1": "GridSize1",
    "grid_size2": "GridSize2",
    "gap": "Gap",
    "display_dimension": "DisplayDimension",
    "display_name": "DisplayName",
    "display_grid_while_drawing": "DisplayGridWhileDrawing",
    "folder_uid": "BidConditionFolderUID",
}


def _add_conditions(conn, *rows):
    conn.executemany(
        "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) "
        "VALUES (?, ?, ?, 'c', 0)",
        rows,
    )


def _refs(conn):
    return conn.execute("SELECT UID, RefNo FROM BidConditions ORDER BY UID").fetchall()


def _ref_no_update(ref_no):
    dto = UpdateConditionDto()
    dto.set("ref_no", ref_no)
    return dto


def _cols(conn, names, where="1=1"):
    return conn.execute(
        _COLS_SQL.format(names_sql=", ".join(names), where=where)
    ).fetchone()


class ConditionInsertContractTests(unittest.TestCase):
    def test_every_spec_field_lands_in_its_own_column_and_the_fixed_columns_take_their_defaults(
        self,
    ):
        conn = _full_db()
        ops = RealContractOps(conn)
        new_uid = ops.insert_condition("x.mdb", "1", CreateConditionSpec(**_FULL_SPEC))
        self.assertEqual(new_uid, "1")
        self.assertEqual(ops.skips, [])
        row = dict(
            zip(
                _ALL_COLUMN_NAMES,
                _cols(conn, _ALL_COLUMN_NAMES, "UID = 1"),
                strict=False,
            )
        )
        self.assertEqual(
            (
                row["UID"],
                row["BidUID"],
                row["RefNo"],
                row["IsTemplate"],
                row["Curve"],
                row["SnapToGrid"],
                row["ManualLength"],
                row["MatAmount"],
                row["LabAmount"],
                row["SubAmount"],
                row["FontName"],
                row["FontSize"],
                row["FontBold"],
                row["FontItalic"],
                row["ShowTakeoff"],
            ),
            (1, 1, 1, 0, 0, 0, 0, 0, 0, 0, "Arial", -16, 0, 0, -1),
        )
        self.assertRegex(
            row["GUID"], r"^\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}$"
        )
        self.assertEqual(row["Backout"], -1)
        self.assertEqual(row["Notes"], encode_text_blob("memo"))
        for field, column in _COLUMN_OF_FIELD.items():
            if column in ("Backout", "Notes"):
                continue
            expected = _FULL_SPEC[field]
            if field in ("cdn_type_uid", "layer_uid", "folder_uid") or isinstance(
                expected, bool
            ):
                expected = int(expected)
            with self.subTest(field=field):
                self.assertEqual(row[column], expected)

    def test_a_default_spec_writes_no_backout_and_no_notes_and_numbers_conditions_in_sequence(
        self,
    ):
        conn = _full_db()
        ops = RealContractOps(conn)
        self.assertEqual(ops.insert_condition("x.mdb", "1", CreateConditionSpec()), "1")
        self.assertEqual(ops.insert_condition("x.mdb", "1", CreateConditionSpec()), "2")
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo, Backout, Notes, CdnTypeUID, BidLayerUID, BidConditionFolderUID "
                "FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [(1, 1, 0, None, None, None, None), (2, 2, 0, None, None, None, None)],
        )

    def test_text_reference_numbers_are_counted_from_their_integer_value(self):
        conn = _contract_db(
            "CREATE TABLE Bids (UID INTEGER)",
            "INSERT INTO Bids VALUES (1)",
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, RefNo, Name TEXT, Type INTEGER)",
            "INSERT INTO BidConditions VALUES (5, 1, '5', 'old', 0)",
        )
        self.assertEqual(
            RealContractOps(conn).insert_condition("x.mdb", "1", CreateConditionSpec()),
            "6",
        )
        self.assertEqual(
            conn.execute("SELECT RefNo FROM BidConditions WHERE UID = 6").fetchall(),
            [(6,)],
        )

    def test_missing_optional_columns_are_reported_under_the_insert_label(self):
        conn = _contract_db(
            "CREATE TABLE Bids (UID INTEGER)",
            "INSERT INTO Bids VALUES (1)",
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT, Type INTEGER)",
        )
        ops = RealContractOps(conn)
        self.assertEqual(ops.insert_condition("x.mdb", "1", CreateConditionSpec()), "1")
        self.assertIn(("BidConditions", "Height", "insert_condition"), ops.skips)
        self.assertEqual({op for _t, _c, op in ops.skips}, {"insert_condition"})

    def test_a_layer_or_folder_is_not_looked_up_without_a_column_to_store_it(self):
        for spec in (
            CreateConditionSpec(layer_uid="30"),
            CreateConditionSpec(folder_uid="40"),
        ):
            with self.subTest(spec=spec):
                conn = _contract_db(
                    "CREATE TABLE Bids (UID INTEGER)",
                    "INSERT INTO Bids VALUES (1)",
                    "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT, Type INTEGER)",
                )
                self.assertEqual(
                    RealContractOps(conn).insert_condition("x.mdb", "1", spec), "1"
                )

    def test_a_layer_or_folder_of_another_bid_is_refused(self):
        conn = _full_db(
            "INSERT INTO BidLayers VALUES (31, 2)",
            "INSERT INTO BidConditionFolders VALUES (41, 2)",
        )
        for spec in (
            CreateConditionSpec(layer_uid="31"),
            CreateConditionSpec(folder_uid="41"),
        ):
            with self.assertLogs("test", "ERROR"):
                self.assertIsNone(
                    RealContractOps(conn).insert_condition("x.mdb", "1", spec)
                )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchall(), [(0,)]
        )


class ConditionUpdateContractTests(unittest.TestCase):
    def _seed(self):
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (10, 1, 1, 'Old', 0)"
        )
        return conn

    def test_every_updatable_field_writes_its_own_column(self):
        for field, column in _COLUMN_OF_FIELD.items():
            conn = self._seed()
            dto = UpdateConditionDto()
            value = _FULL_SPEC[field]
            dto.set(field, value)
            with self.subTest(field=field):
                self.assertIs(
                    RealContractOps(conn).update_condition("x.mdb", "1", "10", dto),
                    True,
                )
                stored = conn.execute(
                    _TEST_EVERY_UPDATABLE_FIELD_WRITES_ITS_OWN_COLUMN_SQL.format(
                        column=column
                    )
                ).fetchone()[0]
                if column == "Notes":
                    self.assertEqual(stored, encode_text_blob(value))
                elif field in ("cdn_type_uid", "layer_uid", "folder_uid"):
                    self.assertEqual(stored, int(value))
                elif isinstance(value, bool):
                    self.assertEqual(stored, -1 if column == "Backout" else int(value))
                else:
                    self.assertEqual(stored, value)

    def test_clearing_a_reference_or_the_notes_writes_null_and_backout_false_writes_zero(
        self,
    ):
        conn = self._seed()
        conn.execute(
            "UPDATE BidConditions SET CdnTypeUID = 7, BidLayerUID = 30, BidConditionFolderUID = 40, "
            "Notes = 'x', Backout = -1"
        )
        dto = UpdateConditionDto()
        for field, value in (
            ("cdn_type_uid", None),
            ("layer_uid", ""),
            ("folder_uid", None),
            ("notes", ""),
            ("backout", False),
        ):
            dto.set(field, value)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "10", dto), True
        )
        self.assertEqual(
            conn.execute(
                "SELECT CdnTypeUID, BidLayerUID, BidConditionFolderUID, Notes, Backout "
                "FROM BidConditions"
            ).fetchone(),
            (None, None, None, None, 0),
        )

    def test_an_unknown_field_does_not_stop_the_fields_after_it(self):
        conn = self._seed()
        dto = UpdateConditionDto()
        dto.set("not_a_field", 1)
        dto.set("name", "New")
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "10", dto), True
        )
        self.assertEqual(
            conn.execute("SELECT Name FROM BidConditions").fetchall(), [("New",)]
        )

    def test_a_missing_column_is_reported_under_the_update_label(self):
        conn = _contract_db(
            "CREATE TABLE Bids (UID INTEGER)",
            "INSERT INTO Bids VALUES (1)",
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT)",
            "INSERT INTO BidConditions VALUES (10, 1, 'Old')",
        )
        ops = RealContractOps(conn)
        dto = UpdateConditionDto()
        dto.set("name", "New")
        dto.set("height", 2.0)
        self.assertIs(ops.update_condition("x.mdb", "1", "10", dto), True)
        self.assertEqual(ops.skips, [("BidConditions", "Height", "update_condition")])

    def test_updating_a_condition_of_another_bid_or_into_another_bids_layer_is_refused(
        self,
    ):
        conn = self._seed()
        conn.execute("INSERT INTO BidLayers VALUES (31, 2)")
        conn.execute("INSERT INTO BidConditionFolders VALUES (41, 2)")
        for field, value in (("layer_uid", "31"), ("folder_uid", "41")):
            dto = UpdateConditionDto()
            dto.set(field, value)
            with (
                self.subTest(field=field),
                self.assertLogs("test", "ERROR"),
            ):
                self.assertIs(
                    RealContractOps(conn).update_condition("x.mdb", "1", "10", dto),
                    False,
                )
        dto = UpdateConditionDto()
        dto.set("name", "N")
        with self.assertLogs("test", "ERROR"):
            self.assertIs(
                RealContractOps(conn).update_condition("x.mdb", "2", "10", dto), False
            )

    def _numbered(self):
        conn = _full_db()
        for uid, ref in ((10, 1), (11, 2), (12, 3)):
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (?, 1, ?, 'c', 0)",
                (uid, ref),
            )
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (20, 2, 1, 'other bid', 0)"
        )
        return conn

    def test_keeping_the_same_number_or_taking_a_free_one_shifts_nothing(self):
        conn = self._numbered()
        dto = UpdateConditionDto()
        dto.set("ref_no", 3)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "12", dto), True
        )
        self.assertEqual(_refs(conn), [(10, 1), (11, 2), (12, 3), (20, 1)])
        dto.set("ref_no", 9)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "12", dto), True
        )
        self.assertEqual(_refs(conn), [(10, 1), (11, 2), (12, 9), (20, 1)])

    def test_the_numbers_of_another_bid_neither_shift_nor_refuse_an_update(self):
        for label, rows, ref_no, expected in (
            (
                "number used only in the other bid",
                ((10, 1, 1), (11, 1, 7), (20, 2, 5)),
                5,
                [(10, 5), (11, 7), (20, 5)],
            ),
            (
                "highest number only in the other bid",
                ((10, 1, 1), (11, 1, 2), (20, 2, 2147483647)),
                2,
                [(10, 2), (11, 3), (20, 2147483647)],
            ),
        ):
            with self.subTest(label):
                conn = _full_db()
                _add_conditions(conn, *rows)
                self.assertIs(
                    RealContractOps(conn).update_condition(
                        "x.mdb", "1", "10", _ref_no_update(ref_no)
                    ),
                    True,
                )
                self.assertEqual(_refs(conn), expected)

    def test_a_condition_without_a_reference_number_takes_one_like_any_other(self):
        conn = self._numbered()
        for uid in (13, 14):
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (?, 1, NULL, 'c', 0)",
                (uid,),
            )
        dto = UpdateConditionDto()
        dto.set("ref_no", 9)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "13", dto), True
        )
        self.assertEqual(
            _refs(conn),
            [(10, 1), (11, 2), (12, 3), (13, 9), (14, None), (20, 1)],
        )
        dto.set("ref_no", 2)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "14", dto), True
        )
        self.assertEqual(
            _refs(conn),
            [(10, 1), (11, 3), (12, 4), (13, 10), (14, 2), (20, 1)],
        )

    def test_a_renumber_whose_shift_would_pass_the_highest_number_changes_nothing(
        self,
    ):
        conn = self._numbered()
        conn.execute("UPDATE BidConditions SET RefNo = 2147483647 WHERE UID = 12")
        conn.execute("UPDATE BidConditions SET Name = 'kept' WHERE UID = 10")
        before = _refs(conn)
        dto = UpdateConditionDto()
        dto.set("ref_no", 2)
        dto.set("name", "renamed")
        with self.assertRaisesRegex(
            ConditionNumberOverflowError,
            r"^Condition number 2 cannot be used: the conditions numbered 2 and up "
            r"would move up by one, and one of them is already 2147483647, the "
            r"highest condition number\.$",
        ):
            RealContractOps(conn).update_condition("x.mdb", "1", "10", dto)
        self.assertEqual(_refs(conn), before)
        self.assertEqual(
            conn.execute("SELECT Name FROM BidConditions WHERE UID = 10").fetchone(),
            ("kept",),
        )
        dto = UpdateConditionDto()
        dto.set("ref_no", 2147483646)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "10", dto), True
        )
        self.assertEqual(
            _refs(conn),
            [(10, 2147483646), (11, 2), (12, 2147483647), (20, 1)],
        )
        dto.set("ref_no", 2147483647)
        with self.assertRaises(ConditionNumberOverflowError):
            RealContractOps(conn).update_condition("x.mdb", "1", "11", dto)
        self.assertEqual(
            _refs(conn),
            [(10, 2147483646), (11, 2), (12, 2147483647), (20, 1)],
        )
        dto.set("ref_no", 2)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "12", dto), True
        )
        self.assertEqual(
            _refs(conn),
            [(10, 2147483647), (11, 3), (12, 2), (20, 1)],
        )

    def test_the_edited_condition_is_not_shifted_past_the_highest_number_on_the_way(
        self,
    ):
        conn = _full_db()
        _add_conditions(conn, (10, 1, 2), (11, 1, 2147483647))
        conn.execute(
            "CREATE TRIGGER long_range BEFORE UPDATE OF RefNo ON BidConditions "
            "WHEN NEW.RefNo > 2147483647 "
            "BEGIN SELECT RAISE(ABORT, 'numeric overflow'); END"
        )
        self.assertIs(
            RealContractOps(conn).update_condition(
                "x.mdb", "1", "11", _ref_no_update(2)
            ),
            True,
        )
        self.assertEqual(_refs(conn), [(10, 3), (11, 2)])


class ConditionNumberAllocationLimitTests(unittest.TestCase):
    def _db(self, highest):
        conn = _full_db()
        for uid, bid, ref in ((10, 1, 1), (11, 1, highest), (20, 2, highest)):
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (?, ?, ?, 'c', 0)",
                (uid, bid, ref),
            )
        return conn

    @staticmethod
    def _rows(conn):
        return conn.execute(
            "SELECT UID, BidUID, RefNo FROM BidConditions ORDER BY UID"
        ).fetchall()

    def test_adding_past_the_highest_number_raises_and_writes_nothing(self):
        one = (
            "Cannot add 1 condition: the new condition numbers would reach "
            "2147483648, past 2147483647, the highest condition number."
        )
        two = (
            "Cannot add 2 conditions: the new condition numbers would reach "
            "2147483648, past 2147483647, the highest condition number."
        )
        cases = (
            (
                "duplicate",
                2147483647,
                one,
                lambda ops: ops.duplicate_conditions("x.mdb", "1", ["10"]),
            ),
            (
                "duplicate two",
                2147483646,
                two,
                lambda ops: ops.duplicate_conditions("x.mdb", "1", ["10", "11"]),
            ),
            (
                "copy to bid",
                2147483647,
                one,
                lambda ops: ops.duplicate_conditions_to_bid("x.mdb", "1", "2", ["10"]),
            ),
            (
                "new condition",
                2147483647,
                one,
                lambda ops: ops.insert_condition(
                    "x.mdb", "1", CreateConditionSpec(name="New")
                ),
            ),
        )
        for label, highest, message, call in cases:
            with self.subTest(path=label):
                conn = self._db(highest)
                before = self._rows(conn)
                with self.assertRaises(ConditionNumberOverflowError) as raised:
                    call(RealContractOps(conn))
                self.assertEqual(str(raised.exception), message)
                self.assertEqual(self._rows(conn), before)

    def test_the_last_free_number_can_still_be_used(self):
        conn = self._db(2147483646)
        self.assertEqual(
            len(RealContractOps(conn).duplicate_conditions("x.mdb", "1", ["10"])), 1
        )
        self.assertEqual(
            conn.execute(
                "SELECT MAX(RefNo) FROM BidConditions WHERE BidUID = 1"
            ).fetchone(),
            (2147483647,),
        )

    def test_renumbering_near_the_limit_uses_temporaries_below_every_number(self):
        conn = self._db(2147483647)
        conn.execute(
            "CREATE TRIGGER no_clash BEFORE UPDATE OF RefNo ON BidConditions WHEN "
            "(SELECT COUNT(*) FROM BidConditions WHERE BidUID = NEW.BidUID AND RefNo = NEW.RefNo "
            "AND UID <> NEW.UID) > 0 BEGIN SELECT RAISE(ABORT, 'ref clash'); END"
        )
        conn.execute("CREATE TABLE seen (RefNo INTEGER)")
        conn.execute(
            "CREATE TRIGGER record AFTER UPDATE OF RefNo ON BidConditions "
            "BEGIN INSERT INTO seen VALUES (NEW.RefNo); END"
        )
        self.assertIs(
            RealContractOps(conn).renumber_conditions("x.mdb", "1", ["11", "10"]), True
        )
        self.assertEqual(
            self._rows(conn), [(10, 1, 2), (11, 1, 1), (20, 2, 2147483647)]
        )
        self.assertEqual(
            [row[0] for row in conn.execute("SELECT RefNo FROM seen").fetchall()],
            [-2, -1, 1, 2],
        )

    def test_renumbering_below_a_negative_number_stays_below_it(self):
        conn = self._db(2147483647)
        conn.execute("UPDATE BidConditions SET RefNo = -5 WHERE UID = 10")
        conn.execute("CREATE TABLE seen (RefNo INTEGER)")
        conn.execute(
            "CREATE TRIGGER record AFTER UPDATE OF RefNo ON BidConditions "
            "BEGIN INSERT INTO seen VALUES (NEW.RefNo); END"
        )
        self.assertIs(
            RealContractOps(conn).renumber_conditions("x.mdb", "1", ["10", "11"]), True
        )
        self.assertEqual(
            [row[0] for row in conn.execute("SELECT RefNo FROM seen").fetchall()],
            [-7, -6, 1, 2],
        )

    def _seen_after_renumber(self, conn, order):
        conn.execute("CREATE TABLE seen (RefNo INTEGER)")
        conn.execute(
            "CREATE TRIGGER record AFTER UPDATE OF RefNo ON BidConditions "
            "BEGIN INSERT INTO seen VALUES (NEW.RefNo); END"
        )
        self.assertIs(
            RealContractOps(conn).renumber_conditions("x.mdb", "1", order), True
        )
        return [row[0] for row in conn.execute("SELECT RefNo FROM seen").fetchall()]

    def test_temporaries_stay_above_while_they_fit_exactly_under_the_limit(self):
        conn = self._db(2147483642)
        self.assertEqual(
            self._seen_after_renumber(conn, ["10", "11"]),
            [2147483646, 2147483647, 1, 2],
        )

    def test_temporaries_go_below_as_soon_as_one_would_pass_the_limit(self):
        conn = self._db(2147483643)
        self.assertEqual(self._seen_after_renumber(conn, ["10", "11"]), [-2, -1, 1, 2])

    def test_temporaries_below_may_start_exactly_at_the_lowest_access_number(self):
        conn = self._db(2147483647)
        conn.execute("UPDATE BidConditions SET RefNo = -2147483646 WHERE UID = 10")
        self.assertEqual(
            self._seen_after_renumber(conn, ["10", "11"]),
            [-2147483648, -2147483647, 1, 2],
        )

    def test_renumbering_with_no_room_at_either_end_changes_nothing(self):
        conn = self._db(2147483647)
        conn.execute("UPDATE BidConditions SET RefNo = -2147483647 WHERE UID = 10")
        before = self._rows(conn)
        with self.assertRaises(ConditionNumberOverflowError) as overflow:
            RealContractOps(conn).renumber_conditions("x.mdb", "1", ["10", "11"])
        self.assertEqual(
            str(overflow.exception),
            CONDITION_OPERATIONS_MESSAGE_CANNOT_RENUMBER_THE_CONDITIONS_NO_TEMPORARY,
        )
        self.assertEqual(self._rows(conn), before)


class ConditionRenumberContractTests(unittest.TestCase):
    def _db(self):
        conn = _full_db()
        for uid, ref in ((10, 1), (11, 2), (12, 3)):
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (?, 1, ?, 'c', 0)",
                (uid, ref),
            )
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (20, 2, 7, 'other', 0)"
        )
        return conn

    def test_the_temporary_numbers_start_above_every_existing_number(self):
        conn = self._db()
        conn.execute(
            "CREATE TRIGGER no_clash BEFORE UPDATE OF RefNo ON BidConditions WHEN NEW.BidUID = 1 AND "
            "(SELECT COUNT(*) FROM BidConditions WHERE BidUID = 1 AND RefNo = NEW.RefNo AND UID <> NEW.UID) > 0 "
            "BEGIN SELECT RAISE(ABORT, 'ref clash'); END"
        )
        self.assertIs(
            RealContractOps(conn).renumber_conditions("x.mdb", "1", ["12", "11", "10"]),
            True,
        )
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo FROM BidConditions WHERE BidUID = 1 ORDER BY UID"
            ).fetchall(),
            [(10, 3), (11, 2), (12, 1)],
        )

    def test_a_bid_without_conditions_still_renumbers_nothing_and_unusable_input_is_refused(
        self,
    ):
        conn = self._db()
        ops = RealContractOps(conn)
        self.assertIs(ops.renumber_conditions("x.mdb", "1", []), True)
        with self.assertLogs("test", "WARNING"):
            self.assertIs(ops.renumber_conditions("x.mdb", "1", ["x"]), False)
        with self.assertLogs("test", "ERROR"):
            self.assertIs(ops.renumber_conditions("x.mdb", "1", ["20"]), False)

    def test_an_unusable_uid_is_raised_when_the_policy_is_strict(self):
        with self.assertRaises(ValueError):
            _StrictRealOps(self._db()).renumber_conditions("x.mdb", "1", ["x"])

    def test_the_numbers_of_another_bid_do_not_limit_the_renumbering(self):
        conn = _full_db()
        _add_conditions(
            conn, (10, 1, 1), (11, 1, 2), (20, 2, -2147483647), (21, 2, 2147483647)
        )
        self.assertIs(
            RealContractOps(conn).renumber_conditions("x.mdb", "1", ["11", "10"]), True
        )
        self.assertEqual(
            _refs(conn), [(10, 2), (11, 1), (20, -2147483647), (21, 2147483647)]
        )

    def test_conditions_without_any_number_are_numbered(self):
        conn = _full_db()
        _add_conditions(conn, (10, 1, None), (11, 1, None))
        self.assertIs(
            RealContractOps(conn).renumber_conditions("x.mdb", "1", ["11", "10"]), True
        )
        self.assertEqual(_refs(conn), [(10, 2), (11, 1)])


class ConditionDuplicateContractTests(unittest.TestCase):
    def _db(self):
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, GUID, RefNo, Name, Type, Notes, BidLayerUID, "
            "BidConditionFolderUID, CdnTypeUID, UOM1, UOM2, UOM3, Quantity1, Quantity2, Quantity3) "
            "VALUES (10, 1, '{OLD}', 1, 'Wall', 2, 'memo', 30, 40, 7, ?, ?, ?, ?, ?, ?)",
            (
                UOM_LINEAR_FEET,
                UOM_SQUARE_FEET,
                UOM_CUBIC_FEET,
                CALC_LINEAR_LENGTH,
                CALC_LINEAR_BOTH_SIDES,
                CALC_VOLUME,
            ),
        )
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, GUID, RefNo, Name, Type) VALUES (11, 1, '{TWO}', 2, 'Slab', 1)"
        )
        return conn

    def test_duplicates_get_fresh_identities_and_keep_every_other_value(self):
        conn = self._db()
        ops = RealContractOps(conn)
        self.assertEqual(
            ops.duplicate_conditions("x.mdb", "1", ["10", "11"]), ["12", "13"]
        )
        self.assertEqual(ops.skips, [])
        rows = conn.execute(
            "SELECT UID, GUID, RefNo, Name, Type, Notes, BidLayerUID, BidConditionFolderUID, CdnTypeUID "
            "FROM BidConditions WHERE UID > 11 ORDER BY UID"
        ).fetchall()
        self.assertEqual([r[0] for r in rows], [12, 13])
        self.assertEqual([r[2] for r in rows], [3, 4])
        self.assertEqual([r[3] for r in rows], ["Wall", "Slab"])
        self.assertEqual(rows[0][4:], (2, "memo", 30, 40, 7))
        for guid in (rows[0][1], rows[1][1]):
            self.assertRegex(guid, r"^\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}$")
        self.assertNotEqual(rows[0][1], rows[1][1])
        self.assertEqual(
            conn.execute(
                "SELECT GUID FROM BidConditions WHERE UID IN (10, 11)"
            ).fetchall(),
            [("{OLD}",), ("{TWO}",)],
        )

    def test_a_null_binary_value_is_copied_as_null(self):
        conn = self._db()
        self.assertEqual(
            RealContractOps(conn).duplicate_conditions("x.mdb", "1", ["11"]), ["12"]
        )
        self.assertEqual(
            conn.execute("SELECT Notes FROM BidConditions WHERE UID = 12").fetchall(),
            [(None,)],
        )

    def test_unknown_or_foreign_conditions_block_the_duplicate(self):
        conn = self._db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (20, 2, 1, 'f', 0)"
        )
        for uids in (["99"], ["20"]):
            with self.assertLogs("test", "ERROR"):
                self.assertEqual(
                    RealContractOps(conn).duplicate_conditions("x.mdb", "1", uids), []
                )
        self.assertEqual(
            RealContractOps(conn).duplicate_conditions("x.mdb", "1", []), []
        )

    def test_a_copy_that_fails_midway_reports_no_new_condition(self):
        for name, call, expected in (
            (
                "duplicate",
                lambda ops: ops.duplicate_conditions("x.mdb", "1", ["10", "11"]),
                [],
            ),
            (
                "duplicate_to_bid",
                lambda ops: ops.duplicate_conditions_to_bid(
                    "x.mdb", "1", "2", ["10", "11"]
                ),
                {},
            ),
        ):
            with self.subTest(operation=name):
                conn = self._db()
                conn.execute(
                    "CREATE TRIGGER second_fails BEFORE INSERT ON BidConditions "
                    "WHEN NEW.UID = 13 BEGIN SELECT RAISE(ABORT, 'disk full'); END"
                )
                conn.commit()
                with self.assertLogs("test", "ERROR"):
                    self.assertEqual(call(RealContractOps(conn)), expected)
                conn.rollback()
                self.assertEqual(_refs(conn), [(10, 1), (11, 2)])

    def test_a_long_list_is_read_in_chunks_and_every_condition_is_copied(self):
        conn = _contract_db(
            "CREATE TABLE Bids (UID INTEGER)",
            "INSERT INTO Bids VALUES (1)",
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, RefNo INTEGER, Name TEXT, Type INTEGER)",
        )
        _add_conditions(conn, *((uid, 1, uid) for uid in range(1, 121)))
        self.assertEqual(
            _ParameterLimitedSqliteOps(
                conn, _ONE_CHUNK_AND_THE_BID
            ).duplicate_conditions("x.mdb", "1", [str(uid) for uid in range(1, 121)]),
            [str(uid) for uid in range(121, 241)],
        )

    def test_a_table_without_guid_and_number_columns_is_duplicated_without_a_skipped_column(
        self,
    ):
        conn = _contract_db(
            "CREATE TABLE Bids (UID INTEGER)",
            "INSERT INTO Bids VALUES (1)",
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT)",
            "INSERT INTO BidConditions VALUES (10, 1, 'Wall')",
        )
        ops = RealContractOps(conn)
        self.assertEqual(ops.duplicate_conditions("x.mdb", "1", ["10"]), ["11"])
        self.assertEqual(ops.skips, [])

    def _two_bids(self, measure_base):
        conn = _full_db()
        conn.execute("UPDATE Bids SET MeasureBase = ? WHERE UID = 2", (measure_base,))
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, GUID, RefNo, Name, Type, BidLayerUID, BidConditionFolderUID, "
            "UOM1, UOM2, UOM3, Quantity1, Quantity2, Quantity3) "
            "VALUES (10, 1, '{OLD}', 4, 'Wall', 2, 30, 40, ?, ?, ?, ?, ?, ?)",
            (
                UOM_LINEAR_FEET,
                UOM_SQUARE_FEET,
                UOM_CUBIC_FEET,
                CALC_LINEAR_LENGTH,
                CALC_LINEAR_BOTH_SIDES,
                CALC_VOLUME,
            ),
        )
        return conn

    def test_copying_to_another_bid_follows_that_bids_measure_system_and_drops_its_owner_references(
        self,
    ):
        conn = self._two_bids(1)
        ops = RealContractOps(conn)
        self.assertEqual(
            ops.duplicate_conditions_to_bid("x.mdb", "1", "2", ["10"]), {"10": "11"}
        )
        self.assertEqual(
            conn.execute(
                "SELECT BidUID, RefNo, BidLayerUID, BidConditionFolderUID, UOM1, UOM2, UOM3, Name "
                "FROM BidConditions WHERE UID = 11"
            ).fetchone(),
            (2, 1, None, None, UOM_M, UOM_M2, UOM_M3, "Wall"),
        )
        self.assertEqual(
            conn.execute(
                "SELECT BidLayerUID, BidConditionFolderUID, UOM1 FROM BidConditions WHERE UID = 10"
            ).fetchone(),
            (30, 40, UOM_LINEAR_FEET),
        )

    def test_copying_to_an_imperial_bid_or_one_without_a_measure_column_keeps_imperial_units(
        self,
    ):
        conn = self._two_bids(0)
        RealContractOps(conn).duplicate_conditions_to_bid("x.mdb", "1", "2", ["10"])
        self.assertEqual(
            conn.execute("SELECT UOM1 FROM BidConditions WHERE UID = 11").fetchone(),
            (UOM_LINEAR_FEET,),
        )
        conn = _contract_db(
            "CREATE TABLE Bids (UID INTEGER)",
            "INSERT INTO Bids VALUES (1)",
            "INSERT INTO Bids VALUES (2)",
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT, UOM1 INTEGER, Quantity1 INTEGER)",
            _INSERT_2_SQL.format(
                uom_linear_feet=UOM_LINEAR_FEET, calc_linear_length=CALC_LINEAR_LENGTH
            ),
        )
        RealContractOps(conn).duplicate_conditions_to_bid("x.mdb", "1", "2", ["10"])
        self.assertEqual(
            conn.execute("SELECT UOM1 FROM BidConditions WHERE UID = 11").fetchone(),
            (UOM_LINEAR_FEET,),
        )

    def test_a_destination_bid_without_a_stored_measure_system_is_imperial(self):
        conn = self._two_bids(None)
        self.assertEqual(
            RealContractOps(conn).duplicate_conditions_to_bid(
                "x.mdb", "1", "2", ["10"]
            ),
            {"10": "11"},
        )
        self.assertEqual(
            conn.execute("SELECT UOM1 FROM BidConditions WHERE UID = 11").fetchone(),
            (UOM_LINEAR_FEET,),
        )

    def test_text_measure_values_and_codes_are_read_as_numbers(self):
        _StrictExecute.allow_copied_text = True
        self.addCleanup(setattr, _StrictExecute, "allow_copied_text", False)
        conn = _contract_db(
            "CREATE TABLE Bids (UID INTEGER, MeasureBase)",
            "INSERT INTO Bids VALUES (1, 0)",
            "INSERT INTO Bids VALUES (2, '1')",
            "CREATE TABLE BidConditions (UID INTEGER, BidUID INTEGER, Name TEXT, UOM1, UOM2, UOM3, "
            "Quantity1, Quantity2, Quantity3)",
            "INSERT INTO BidConditions VALUES (10, 1, 'Wall', ?, ?, ?, ?, ?, ?)".replace(
                "?", "'0'", 6
            ),
        )
        conn.execute(
            "UPDATE BidConditions SET UOM1 = ?, UOM2 = ?, UOM3 = ?, Quantity1 = ?, Quantity2 = ?, Quantity3 = ?",
            tuple(
                str(v)
                for v in (
                    UOM_LINEAR_FEET,
                    UOM_SQUARE_FEET,
                    UOM_CUBIC_FEET,
                    CALC_LINEAR_LENGTH,
                    CALC_LINEAR_BOTH_SIDES,
                    CALC_VOLUME,
                )
            ),
        )
        RealContractOps(conn).duplicate_conditions_to_bid("x.mdb", "1", "2", ["10"])
        self.assertEqual(
            conn.execute(
                "SELECT UOM1, UOM2, UOM3 FROM BidConditions WHERE UID = 11"
            ).fetchone(),
            (UOM_M, UOM_M2, UOM_M3),
        )

    def test_blank_and_foreign_requests_are_refused_or_empty(self):
        conn = self._two_bids(0)
        ops = RealContractOps(conn)
        self.assertEqual(ops.duplicate_conditions_to_bid("x.mdb", "1", "2", []), {})
        self.assertEqual(
            ops.duplicate_conditions_to_bid("x.mdb", "1", "2", ["", None, 0]), {}
        )
        with self.assertLogs("test", "ERROR"):
            self.assertEqual(
                ops.duplicate_conditions_to_bid("x.mdb", "1", "9", ["10"]), {}
            )
        with self.assertLogs("test", "ERROR"):
            self.assertEqual(
                ops.duplicate_conditions_to_bid("x.mdb", "2", "1", ["10"]), {}
            )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone(), (1,)
        )

    def test_requests_are_deduplicated_and_ordered_as_given(self):
        conn = self._two_bids(0)
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (11, 1, 5, 'Slab', 1)"
        )
        ops = RealContractOps(conn)
        self.assertEqual(
            ops.duplicate_conditions_to_bid("x.mdb", "1", "2", ["11", "10", "11"]),
            {"11": "12", "10": "13"},
        )
        self.assertEqual(
            conn.execute(
                "SELECT Name, RefNo FROM BidConditions WHERE BidUID = 2 ORDER BY UID"
            ).fetchall(),
            [("Slab", 1), ("Wall", 2)],
        )


class ConditionDeleteCascadeContractTests(unittest.TestCase):
    _CHILD_DDL = (
        (
            "CREATE TABLE BidTakeoffs (UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER, ParentUID INTEGER, "
            "TypGroupTakeoffUID INTEGER, TypPageTakeoffUID INTEGER, TypGroupMarkerUID INTEGER)"
        ),
        "CREATE TABLE BidDimensions (UID INTEGER, BidTakeoffFromUID INTEGER, BidTakeoffToUID INTEGER)",
        "CREATE TABLE BidALines (UID INTEGER, BidTakeoffFromUID INTEGER, BidTakeoffToUID INTEGER)",
        "CREATE TABLE BidArrows (UID INTEGER, BidTakeoffFromUID INTEGER, BidTakeoffToUID INTEGER)",
        "CREATE TABLE BidPercents (UID INTEGER, BidTakeoffUID INTEGER, BidLaborActivityUID INTEGER)",
        "CREATE TABLE BidLaborActivity (UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)",
        "CREATE TABLE BidTypGroupViews (UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)",
        "CREATE TABLE AffectDPCTypGroupViews (UID INTEGER, BidTypGroupViewUID INTEGER)",
        "CREATE TABLE BidTakeoffTotals (UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)",
        "CREATE TABLE BidTypicalGroupTotals (UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)",
        "CREATE TABLE BidConditionUser (UID INTEGER, ConditionUID INTEGER)",
        "CREATE TABLE ConditionSetStyles (UID INTEGER, ConditionStyleUID INTEGER)",
    )

    def _db(self):
        conn = _full_db(*self._CHILD_DDL)
        for uid, bid in ((10, 1), (11, 1), (20, 2)):
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (?, ?, 1, 'c', 0)",
                (uid, bid),
            )
        conn.executescript(
            """
            INSERT INTO BidTakeoffs VALUES (100, 1, 10, NULL, NULL, NULL, NULL);
            INSERT INTO BidTakeoffs VALUES (101, 1, 11, 100, 100, 100, 100);
            INSERT INTO BidTakeoffs VALUES (102, 1, 11, 101, NULL, NULL, NULL);
            INSERT INTO BidTakeoffs VALUES (300, 2, 10, NULL, NULL, NULL, NULL);
            INSERT INTO BidDimensions VALUES (1, 100, 102);
            INSERT INTO BidDimensions VALUES (2, 102, 100);
            INSERT INTO BidDimensions VALUES (3, 101, 102);
            INSERT INTO BidALines VALUES (1, 100, 102);
            INSERT INTO BidALines VALUES (2, 102, 100);
            INSERT INTO BidALines VALUES (3, 101, 102);
            INSERT INTO BidArrows VALUES (1, 100, 102);
            INSERT INTO BidArrows VALUES (2, 102, 100);
            INSERT INTO BidArrows VALUES (3, 101, 102);
            INSERT INTO BidLaborActivity VALUES (1, 1, 10);
            INSERT INTO BidLaborActivity VALUES (2, 1, 11);
            INSERT INTO BidLaborActivity VALUES (3, 2, 10);
            INSERT INTO BidPercents VALUES (1, 100, NULL);
            INSERT INTO BidPercents VALUES (2, 102, 1);
            INSERT INTO BidPercents VALUES (3, 102, 2);
            INSERT INTO BidTypGroupViews VALUES (1, 1, 10);
            INSERT INTO BidTypGroupViews VALUES (2, 2, 10);
            INSERT INTO BidTypGroupViews VALUES (3, 1, 11);
            INSERT INTO AffectDPCTypGroupViews VALUES (1, 1);
            INSERT INTO AffectDPCTypGroupViews VALUES (2, 2);
            INSERT INTO AffectDPCTypGroupViews VALUES (3, 3);
            INSERT INTO BidTakeoffTotals VALUES (1, 1, 10);
            INSERT INTO BidTakeoffTotals VALUES (2, 2, 10);
            INSERT INTO BidTakeoffTotals VALUES (3, 1, 11);
            INSERT INTO BidTypicalGroupTotals VALUES (1, 1, 10);
            INSERT INTO BidTypicalGroupTotals VALUES (2, 2, 10);
            INSERT INTO BidTypicalGroupTotals VALUES (3, 1, 11);
            INSERT INTO BidConditionUser VALUES (1, 10);
            INSERT INTO BidConditionUser VALUES (2, 11);
            INSERT INTO ConditionSetStyles VALUES (1, 10);
            INSERT INTO ConditionSetStyles VALUES (2, 11);
            """
        )
        return conn

    def _uids(self, conn, table, where=""):
        return [r[0] for r in conn.execute(_UIDS_SQL.format(table=table, where=where))]

    def test_deleting_a_condition_removes_every_dependent_of_that_condition_in_that_bid_only(
        self,
    ):
        conn = self._db()
        self.assertIs(
            RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]), True
        )
        self.assertEqual(self._uids(conn, "BidConditions"), [11, 20])
        self.assertEqual(self._uids(conn, "BidTakeoffs"), [101, 102, 300])
        for table in ("BidDimensions", "BidALines", "BidArrows"):
            with self.subTest(table=table):
                self.assertEqual(self._uids(conn, table), [3])
        self.assertEqual(self._uids(conn, "BidPercents"), [3])
        self.assertEqual(self._uids(conn, "BidLaborActivity"), [2, 3])
        self.assertEqual(self._uids(conn, "BidTypGroupViews"), [2, 3])
        self.assertEqual(self._uids(conn, "AffectDPCTypGroupViews"), [2, 3])
        for table in ("BidTakeoffTotals", "BidTypicalGroupTotals"):
            with self.subTest(table=table):
                self.assertEqual(self._uids(conn, table), [2, 3])
        self.assertEqual(self._uids(conn, "BidConditionUser"), [2])
        self.assertEqual(self._uids(conn, "ConditionSetStyles"), [2])
        self.assertEqual(
            conn.execute(
                "SELECT ParentUID, TypGroupTakeoffUID, TypPageTakeoffUID, TypGroupMarkerUID "
                "FROM BidTakeoffs WHERE UID = 101"
            ).fetchone(),
            (None, None, None, None),
        )
        self.assertEqual(
            conn.execute(
                "SELECT ParentUID FROM BidTakeoffs WHERE UID = 102"
            ).fetchone(),
            (101,),
        )

    def test_takeoffs_and_labor_of_another_bid_keep_every_row_that_refers_to_them(
        self,
    ):
        conn = self._db()
        conn.executescript(
            """
            INSERT INTO BidTakeoffs VALUES (103, 1, 11, 300, 300, 300, 300);
            INSERT INTO BidTakeoffs VALUES (301, 2, 20, 100, 100, 100, 100);
            INSERT INTO BidDimensions VALUES (4, 300, 300);
            INSERT INTO BidALines VALUES (4, 300, 300);
            INSERT INTO BidArrows VALUES (4, 300, 300);
            INSERT INTO BidPercents VALUES (4, 300, NULL);
            INSERT INTO BidPercents VALUES (5, NULL, 3);
            """
        )
        self.assertIs(
            RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]), True
        )
        self.assertEqual(
            conn.execute(
                "SELECT * FROM BidTakeoffs WHERE UID IN (103, 301) ORDER BY UID"
            ).fetchall(),
            [(103, 1, 11, 300, 300, 300, 300), (301, 2, 20, 100, 100, 100, 100)],
        )
        for table, expected in (
            ("BidDimensions", [3, 4]),
            ("BidALines", [3, 4]),
            ("BidArrows", [3, 4]),
            ("BidPercents", [3, 4, 5]),
        ):
            with self.subTest(table=table):
                self.assertEqual(self._uids(conn, table), expected)

    def test_a_long_list_is_deleted_in_chunks_with_every_reference_to_its_takeoffs(
        self,
    ):
        conn = _full_db(self._CHILD_DDL[0])
        _add_conditions(conn, *((uid, 1, uid) for uid in range(1, 122)))
        conn.executemany(
            "INSERT INTO BidTakeoffs (UID, BidUID, BidConditionUID, ParentUID) "
            "VALUES (?, 1, ?, ?)",
            (
                *((1000 + uid, uid, None) for uid in range(1, 121)),
                (2000, 121, 1001),
                (2001, 121, 1060),
                (2002, 121, 1120),
                (2003, 121, 2000),
            ),
        )
        self.assertIs(
            _ParameterLimitedSqliteOps(conn, _ONE_CHUNK_AND_THE_BID).delete_conditions(
                "x.mdb", "1", [str(uid) for uid in range(1, 121)]
            ),
            True,
        )
        self.assertEqual(
            conn.execute(
                "SELECT UID, ParentUID FROM BidTakeoffs ORDER BY UID"
            ).fetchall(),
            [(2000, None), (2001, None), (2002, None), (2003, 2000)],
        )
        self.assertEqual(self._uids(conn, "BidConditions"), [121])

    def test_dependent_tables_that_cannot_be_matched_are_left_alone(self):
        for table in (
            "BidTakeoffs",
            "BidDimensions",
            "BidALines",
            "BidArrows",
            "BidPercents",
            "BidLaborActivity",
            "BidTypGroupViews",
            "AffectDPCTypGroupViews",
            "BidTakeoffTotals",
            "BidTypicalGroupTotals",
            "BidConditionUser",
            "ConditionSetStyles",
        ):
            with self.subTest(table=table):
                conn = _full_db(
                    f"CREATE TABLE {table} (UID INTEGER)",
                    _INSERT_3_SQL.format(table=table),
                )
                conn.execute(
                    "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (10, 1, 1, 'c', 0)"
                )
                ops = RealContractOps(conn)
                if table == "BidTakeoffs":
                    with self.assertLogs("test", "ERROR"):
                        self.assertIs(
                            ops.delete_conditions("x.mdb", "1", ["10"]), False
                        )
                else:
                    self.assertIs(ops.delete_conditions("x.mdb", "1", ["10"]), True)
                    self.assertEqual(self._uids(conn, table), [1])

    def _delete_first_condition(self, *extra):
        conn = _full_db(*extra)
        _add_conditions(conn, (10, 1, 1), (11, 1, 2))
        self.assertIs(
            RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]), True
        )
        self.assertEqual(self._uids(conn, "BidConditions"), [11])
        return conn

    def _rows(self, conn, table):
        return conn.execute(_ROWS_SQL.format(table=table)).fetchall()

    def test_percents_stay_when_one_column_of_the_labor_link_is_missing(self):
        percents = "UID INTEGER, BidLaborActivityUID INTEGER"
        for missing, percent_columns, labor_columns, add_labor, labor_left in (
            (
                "BidPercents.BidLaborActivityUID",
                "UID INTEGER, BidTakeoffUID INTEGER",
                "UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER",
                "INSERT INTO BidLaborActivity VALUES (5, 1, 10)",
                [],
            ),
            (
                "BidLaborActivity.UID",
                percents,
                "BidUID INTEGER, BidConditionUID INTEGER",
                "INSERT INTO BidLaborActivity VALUES (1, 10)",
                [],
            ),
            (
                "BidLaborActivity.BidConditionUID",
                percents,
                "UID INTEGER, BidUID INTEGER",
                "INSERT INTO BidLaborActivity VALUES (5, 1)",
                [(5, 1)],
            ),
        ):
            with self.subTest(missing=missing):
                conn = self._delete_first_condition(
                    self._CHILD_DDL[0],
                    f"CREATE TABLE BidPercents ({percent_columns})",
                    f"CREATE TABLE BidLaborActivity ({labor_columns})",
                    "INSERT INTO BidPercents VALUES (5, 5)",
                    add_labor,
                )
                self.assertEqual(self._rows(conn, "BidPercents"), [(5, 5)])
                self.assertEqual(self._rows(conn, "BidLaborActivity"), labor_left)

    def test_affected_views_stay_when_one_column_of_the_view_link_is_missing(self):
        affected = "UID INTEGER, BidTypGroupViewUID INTEGER"
        for (
            missing,
            affected_columns,
            add_affected,
            affected_row,
            view_columns,
            add_view,
            left,
        ) in (
            (
                "AffectDPCTypGroupViews.BidTypGroupViewUID",
                "UID INTEGER",
                "INSERT INTO AffectDPCTypGroupViews VALUES (5)",
                (5,),
                "UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER",
                "INSERT INTO BidTypGroupViews VALUES (5, 1, 10)",
                [],
            ),
            (
                "BidTypGroupViews.UID",
                affected,
                "INSERT INTO AffectDPCTypGroupViews VALUES (5, 5)",
                (5, 5),
                "BidUID INTEGER, BidConditionUID INTEGER",
                "INSERT INTO BidTypGroupViews VALUES (1, 10)",
                [],
            ),
            (
                "BidTypGroupViews.BidConditionUID",
                affected,
                "INSERT INTO AffectDPCTypGroupViews VALUES (5, 5)",
                (5, 5),
                "UID INTEGER, BidUID INTEGER",
                "INSERT INTO BidTypGroupViews VALUES (5, 1)",
                [(5, 1)],
            ),
            (
                "BidTypGroupViews.BidUID",
                affected,
                "INSERT INTO AffectDPCTypGroupViews VALUES (5, 5)",
                (5, 5),
                "UID INTEGER, BidConditionUID INTEGER",
                "INSERT INTO BidTypGroupViews VALUES (5, 10)",
                [(5, 10)],
            ),
        ):
            with self.subTest(missing=missing):
                conn = self._delete_first_condition(
                    f"CREATE TABLE AffectDPCTypGroupViews ({affected_columns})",
                    f"CREATE TABLE BidTypGroupViews ({view_columns})",
                    add_affected,
                    add_view,
                )
                self.assertEqual(
                    self._rows(conn, "AffectDPCTypGroupViews"), [affected_row]
                )
                self.assertEqual(self._rows(conn, "BidTypGroupViews"), left)

    def test_totals_stay_when_the_condition_or_the_bid_column_is_missing(self):
        for table in ("BidTakeoffTotals", "BidTypicalGroupTotals"):
            for column, value in (("BidUID", 1), ("BidConditionUID", 10)):
                with self.subTest(table=table, only=column):
                    conn = self._delete_first_condition(
                        f"CREATE TABLE {table} (UID INTEGER, {column} INTEGER)",
                        _INSERT_4_SQL.format(table=table, value=value),
                    )
                    self.assertEqual(self._rows(conn, table), [(5, value)])

    def test_dependents_after_a_missing_table_or_column_are_still_cleaned(self):
        conn = self._delete_first_condition(
            "CREATE TABLE BidTakeoffs (UID INTEGER, BidUID INTEGER, "
            "BidConditionUID INTEGER, TypGroupMarkerUID INTEGER)",
            "CREATE TABLE BidArrows (UID INTEGER, BidTakeoffToUID INTEGER)",
            "CREATE TABLE BidTypicalGroupTotals "
            "(UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)",
            "INSERT INTO BidTakeoffs VALUES (100, 1, 10, NULL), (101, 1, 11, 100)",
            "INSERT INTO BidArrows VALUES (1, 100), (2, 101)",
            "INSERT INTO BidTypicalGroupTotals VALUES (1, 1, 10), (2, 1, 11)",
        )
        self.assertEqual(self._rows(conn, "BidTakeoffs"), [(101, 1, 11, None)])
        self.assertEqual(self._rows(conn, "BidArrows"), [(2, 101)])
        self.assertEqual(self._rows(conn, "BidTypicalGroupTotals"), [(2, 1, 11)])

    def test_a_schema_with_only_the_condition_table_deletes_the_condition(self):
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (10, 1, 1, 'c', 0)"
        )
        self.assertIs(
            RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]), True
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone(), (0,)
        )

    def test_the_delete_order_respects_enforced_foreign_keys(self):
        conn = _contract_db(
            "PRAGMA foreign_keys = ON",
            "CREATE TABLE Bids (UID INTEGER PRIMARY KEY)",
            "INSERT INTO Bids VALUES (1)",
            "CREATE TABLE BidConditions (UID INTEGER PRIMARY KEY, BidUID INTEGER)",
            "INSERT INTO BidConditions VALUES (10, 1), (11, 1)",
            "CREATE TABLE BidTakeoffs (UID INTEGER PRIMARY KEY, BidUID INTEGER, "
            "BidConditionUID INTEGER REFERENCES BidConditions (UID))",
            "INSERT INTO BidTakeoffs VALUES (100, 1, 10), (101, 1, 11)",
            "CREATE TABLE BidPercents (UID INTEGER, "
            "BidTakeoffUID INTEGER REFERENCES BidTakeoffs (UID))",
            "INSERT INTO BidPercents VALUES (1, 100), (2, 101)",
            "CREATE TABLE BidDimensions (UID INTEGER, "
            "BidTakeoffFromUID INTEGER REFERENCES BidTakeoffs (UID))",
            "INSERT INTO BidDimensions VALUES (1, 100), (2, 101)",
        )
        self.assertIs(
            RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]), True
        )
        for table, expected in (
            ("BidConditions", [11]),
            ("BidTakeoffs", [101]),
            ("BidPercents", [2]),
            ("BidDimensions", [2]),
        ):
            with self.subTest(table=table):
                self.assertEqual(self._uids(conn, table), expected)

    def test_a_partial_labor_or_takeoff_schema_refuses_the_delete_and_changes_nothing(
        self,
    ):
        for missing, changes, error in (
            (
                "BidLaborActivity.BidUID",
                ("ALTER TABLE BidLaborActivity DROP COLUMN BidUID",),
                "no such column: BidUID",
            ),
            (
                "BidTakeoffs, still referenced by BidPercents",
                (
                    "DROP TABLE BidDimensions",
                    "DROP TABLE BidALines",
                    "DROP TABLE BidArrows",
                    "DROP TABLE BidTakeoffs",
                ),
                "no such table: BidTakeoffs",
            ),
        ):
            with self.subTest(missing=missing):
                conn = self._db()
                for statement in changes:
                    conn.execute(statement)
                conn.commit()
                before = list(conn.iterdump())
                with self.assertLogs("test", "ERROR") as logs:
                    self.assertIs(
                        RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]),
                        False,
                    )
                self.assertEqual(str(logs.records[0].exc_info[1]), error)
                conn.rollback()
                self.assertEqual(list(conn.iterdump()), before)

    def test_a_failing_condition_set_cleanup_stops_the_whole_delete(self):
        class RaisingPolicy(RealContractOps):
            def _record_caught_mutation_error(self, exc):
                return True

        for policy in (RealContractOps, RaisingPolicy):
            with self.subTest(policy=policy.__name__):
                conn = self._db()
                conn.execute(
                    "CREATE TRIGGER boom BEFORE DELETE ON ConditionSetStyles "
                    "BEGIN SELECT RAISE(ABORT, 'locked'); END"
                )
                conn.commit()
                before = list(conn.iterdump())
                ops = policy(conn)
                if policy is RealContractOps:
                    with self.assertLogs("test", "WARNING") as logs:
                        self.assertIs(
                            ops.delete_conditions("x.mdb", "1", ["10"]), False
                        )
                    self.assertEqual(
                        [str(record.exc_info[1]) for record in logs.records],
                        ["locked"],
                    )
                else:
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "^locked$"):
                        ops.delete_conditions("x.mdb", "1", ["10"])
                self.assertEqual(self._uids(conn, "BidConditions"), [10, 11, 20])
                conn.rollback()
                self.assertEqual(list(conn.iterdump()), before)

    def test_unusable_requests_are_refused_by_name_when_the_policy_is_strict(self):
        class Strict(RealContractOps):
            def _record_caught_mutation_error(self, exc):
                return True

        conn = self._db()
        self.assertIs(RealContractOps(conn).delete_conditions("x.mdb", "1", []), True)
        for bid, uids in (("1", ["x"]), ("x", ["10"])):
            with (
                self.subTest(bid=bid, uids=uids),
                self.assertLogs("test", "WARNING"),
            ):
                self.assertIs(
                    RealContractOps(conn).delete_conditions("x.mdb", bid, uids),
                    False,
                )
        with self.assertRaisesRegex(ValueError, "^Invalid BidConditions UID: 'x'$"):
            Strict(conn).delete_conditions("x.mdb", "1", ["x"])
        with self.assertLogs("test", "ERROR"):
            self.assertIs(
                RealContractOps(conn).delete_conditions("x.mdb", "1", ["20"]), False
            )
        self.assertEqual(self._uids(conn, "BidConditions"), [10, 11, 20])


# ---------------------------------------------------------------------------
# Second-pass additions (AB): strict-policy guard messages, driver-typed reads,
# duplicate reference numbers, multi-condition cascade and numeric edge cases.
# ---------------------------------------------------------------------------
class _StrictRealOps(RealContractOps):
    """The strict error policy re-raises what the tolerant one logs."""

    def _record_caught_mutation_error(self, exc):
        return True


class _UnopenedOps(RealContractOps):
    def _connection(self, _db_path):
        raise _database_opened()


class _TextRowsCursor(ListParamCursor):
    """Hands chosen integer columns back as zero-padded text, like a driver that
    reports Access Long columns as strings; every other statement is untouched."""

    rules = (
        (
            r"^SELECT .* FROM \[BidConditions\] WHERE \[BidUID\] = \? AND",
            ("UID", "UOM1", "UOM2", "UOM3", "Quantity1", "Quantity2", "Quantity3"),
        ),
        (r"FROM \[BidTakeoffs\] WHERE \[BidConditionUID\]", None),
        (r"^SELECT \[RefNo\] FROM \[BidConditions\] WHERE \[UID\]", None),
        (r"^SELECT MAX\(\[RefNo\]\)", None),
    )

    def execute(self, query, *params):
        self._text_columns = False
        for pattern, columns in self.rules:
            if re.search(pattern, query):
                self._text_columns = True
                self._only = columns
                break
        return super().execute(query, *params)

    def _texted(self, row):
        if row is None or not self._text_columns:
            return row
        values = [
            (
                f"{value:04d}"
                if isinstance(value, int) and (self._only is None or name in self._only)
                else value
            )
            for name, value in zip(row._columns, row._values, strict=False)
        ]
        return _SqliteRow(row._columns, values)

    def fetchone(self):
        return self._texted(super().fetchone())

    def fetchall(self):
        return [self._texted(row) for row in super().fetchall()]


class _TextRowsConnection(ListParamConnection):
    def cursor(self):
        return _TextRowsCursor(self._connection)


class _TextRowsOps(RealContractOps):
    def _connection(self, _db_path):
        return _TextRowsConnection(self._connection_ref)


class _BlobTypedCursor(ListParamCursor):
    """Reports bytearray type codes for the Notes column, like pyodbc over Access."""

    @property
    def description(self):
        base = super().description
        if base is None:
            return None
        return tuple(
            (column[0], bytearray if column[0] == "Notes" else str, *column[2:])
            for column in base
        )


class _BlobTypedConnection(ListParamConnection):
    def cursor(self):
        return _BlobTypedCursor(self._connection)


class _BlobTypedOps(RealContractOps):
    def _connection(self, _db_path):
        return _BlobTypedConnection(self._connection_ref)


def _conditions_db(columns, *extra):
    return _contract_db(
        "CREATE TABLE Bids (UID INTEGER, MeasureBase INTEGER)",
        "INSERT INTO Bids VALUES (1, 0)",
        "INSERT INTO Bids VALUES (2, 1)",
        f"CREATE TABLE BidConditions ({columns})",
        *extra,
    )


class ConditionGuardMessageTests(unittest.TestCase):
    """Each public operation checks its own required columns first; the strict policy
    shows which check fired because the guard names the column (a raw sqlite error
    would mean the operation ran past a missing column)."""

    def _strict_message(self, call, columns, *extra):
        conn = _conditions_db(columns, *extra)
        with self.assertRaises(Exception) as caught:
            call(_StrictRealOps(conn))
        self.assertNotIsInstance(caught.exception, sqlite3.Error)
        return str(caught.exception)

    def test_each_operation_names_the_identity_column_it_cannot_find(self):
        calls = {
            "insert": lambda ops: ops.insert_condition(
                "x.mdb", "1", CreateConditionSpec()
            ),
            "duplicate": lambda ops: ops.duplicate_conditions("x.mdb", "1", ["10"]),
            "duplicate_to_bid": lambda ops: ops.duplicate_conditions_to_bid(
                "x.mdb", "1", "2", ["10"]
            ),
            "delete": lambda ops: ops.delete_conditions("x.mdb", "1", ["10"]),
            "renumber": lambda ops: ops.renumber_conditions("x.mdb", "1", ["10"]),
        }
        for name, call in calls.items():
            for dropped, columns in (
                ("UID", "BidUID INTEGER, Name TEXT, Type INTEGER, RefNo INTEGER"),
                ("BidUID", "UID INTEGER, Name TEXT, Type INTEGER, RefNo INTEGER"),
            ):
                with self.subTest(operation=name, dropped=dropped):
                    self.assertEqual(
                        self._strict_message(call, columns),
                        f"Missing BidConditions.{dropped}",
                    )

    def test_a_new_condition_needs_its_name_and_type_columns(self):
        for dropped, columns in (
            ("Name", "UID INTEGER, BidUID INTEGER, Type INTEGER"),
            ("Type", "UID INTEGER, BidUID INTEGER, Name TEXT"),
        ):
            with self.subTest(dropped=dropped):
                self.assertEqual(
                    self._strict_message(
                        lambda ops: ops.insert_condition(
                            "x.mdb", "1", CreateConditionSpec()
                        ),
                        columns,
                    ),
                    f"Missing BidConditions.{dropped}",
                )

    def test_the_reference_number_column_is_required_for_renumbering_and_for_ref_updates(
        self,
    ):
        columns = "UID INTEGER, BidUID INTEGER"
        seed = ("INSERT INTO BidConditions VALUES (10, 1)",)
        update = UpdateConditionDto()
        update.set("ref_no", 2)
        self.assertEqual(
            self._strict_message(
                lambda ops: ops.renumber_conditions("x.mdb", "1", ["10"]),
                columns,
                *seed,
            ),
            "Missing BidConditions.RefNo",
        )
        self.assertEqual(
            self._strict_message(
                lambda ops: ops.update_condition("x.mdb", "1", "10", update),
                columns,
                *seed,
            ),
            "Missing BidConditions.RefNo",
        )

    def test_takeoffs_that_cannot_be_matched_to_conditions_stop_the_delete_by_name(
        self,
    ):
        message = self._strict_message(
            lambda ops: ops.delete_conditions("x.mdb", "1", ["10"]),
            "UID INTEGER, BidUID INTEGER",
            "INSERT INTO BidConditions VALUES (10, 1)",
            "CREATE TABLE BidTakeoffs (UID INTEGER)",
        )
        self.assertEqual(message, "Missing BidTakeoffs.BidConditionUID")


class ConditionEdgeContractTests(unittest.TestCase):
    def _allow_copied_text(self):
        _StrictExecute.allow_copied_text = True
        self.addCleanup(setattr, _StrictExecute, "allow_copied_text", False)

    def test_a_request_with_nothing_to_do_never_opens_the_database(self):
        ops = _UnopenedOps(_full_db())
        for name, call, expected in (
            ("duplicate", lambda: ops.duplicate_conditions("x.mdb", "1", []), []),
            (
                "duplicate_to_bid",
                lambda: ops.duplicate_conditions_to_bid("x.mdb", "1", "2", []),
                {},
            ),
            (
                "duplicate_to_bid with blank uids",
                lambda: ops.duplicate_conditions_to_bid("x.mdb", "1", "2", ["", None]),
                {},
            ),
            ("delete", lambda: ops.delete_conditions("x.mdb", "1", []), True),
            ("renumber", lambda: ops.renumber_conditions("x.mdb", "1", []), True),
            (
                "update",
                lambda: ops.update_condition("x.mdb", "1", "10", UpdateConditionDto()),
                True,
            ),
        ):
            with (
                self.subTest(operation=name),
                self.assertNoLogs("test", level="WARNING"),
            ):
                self.assertEqual(call(), expected)

    def test_a_write_the_database_refuses_is_logged_and_leaves_nothing_behind(self):
        update = _ref_no_update(2)
        for name, call, expected in (
            (
                "insert",
                lambda ops: ops.insert_condition("x.mdb", "1", CreateConditionSpec()),
                None,
            ),
            (
                "update",
                lambda ops: ops.update_condition("x.mdb", "1", "10", update),
                False,
            ),
            (
                "renumber",
                lambda ops: ops.renumber_conditions("x.mdb", "1", ["11", "10"]),
                False,
            ),
        ):
            with self.subTest(operation=name):
                conn = _full_db()
                _add_conditions(conn, (10, 1, 1), (11, 1, 2))
                conn.execute(
                    "CREATE TRIGGER insert_fails BEFORE INSERT ON BidConditions "
                    "BEGIN SELECT RAISE(ABORT, 'disk full'); END"
                )
                conn.execute(
                    "CREATE TRIGGER second_update_fails BEFORE UPDATE ON BidConditions "
                    "WHEN NEW.UID = 10 BEGIN SELECT RAISE(ABORT, 'disk full'); END"
                )
                conn.commit()
                with self.assertLogs("test", "ERROR") as logs:
                    self.assertIs(call(RealContractOps(conn)), expected)
                self.assertIn("disk full", str(logs.records[0].exc_info[1]))
                conn.rollback()
                self.assertEqual(_refs(conn), [(10, 1), (11, 2)])

    def test_an_insert_for_a_bid_that_does_not_exist_is_refused_with_the_owner_named(
        self,
    ):
        conn = _full_db()
        with self.assertLogs("test", "ERROR") as logs:
            self.assertIsNone(
                RealContractOps(conn).insert_condition(
                    "x.mdb", "99", CreateConditionSpec()
                )
            )
        self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
        self.assertIn("Bids has no row for UID 99", str(logs.records[0].exc_info[1]))
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone(), (0,)
        )

    def test_a_condition_of_another_bid_is_refused_as_an_ownership_error_by_the_cross_bid_copy(
        self,
    ):
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (20, 2, 1, 'f', 0)"
        )
        with self.assertLogs("test", "ERROR") as logs:
            self.assertEqual(
                RealContractOps(conn).duplicate_conditions_to_bid(
                    "x.mdb", "1", "2", ["20"]
                ),
                {},
            )
        self.assertIs(logs.records[0].exc_info[0], MissingBidOwnedUidError)
        self.assertEqual(
            str(logs.records[0].exc_info[1]),
            "BidConditions.UID=20 does not belong to Bids.UID=1.",
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone(), (1,)
        )

    def test_missing_codes_copy_as_each_and_a_count_quantity_forces_each_units(self):
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type, UOM1, "
            "Quantity1, UOM2, Quantity2, UOM3, Quantity3) "
            "VALUES (10, 1, 1, 'Wall', 1, NULL, NULL, ?, ?, ?, NULL)",
            (UOM_LINEAR_FEET, CALC_COUNT, UOM_SQUARE_FEET),
        )
        ops = RealContractOps(conn)
        self.assertEqual(
            ops.duplicate_conditions_to_bid("x.mdb", "1", "2", ["10"]), {"10": "11"}
        )
        self.assertEqual(
            conn.execute(
                "SELECT UOM1, UOM2, UOM3 FROM BidConditions WHERE UID = 11"
            ).fetchone(),
            (UOM_EACH, UOM_EACH, UOM_M2),
        )

    def test_driver_text_for_codes_and_units_is_read_as_numbers_when_no_calculation_applies(
        self,
    ):
        self._allow_copied_text()
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type, UOM1, "
            "Quantity1, UOM2, Quantity2, UOM3, Quantity3) "
            "VALUES (10, 1, 1, 'Wall', 1, ?, 0, ?, 0, ?, 0)",
            (UOM_LINEAR_FEET, UOM_SQUARE_FEET, UOM_CUBIC_FEET),
        )
        result = _TextRowsOps(conn).duplicate_conditions_to_bid(
            "x.mdb", "1", "2", ["10"]
        )
        self.assertEqual(result, {"10": "11"})
        self.assertEqual(
            conn.execute(
                "SELECT UOM1, UOM2, UOM3, typeof(UOM1) FROM BidConditions WHERE UID = 11"
            ).fetchone(),
            (UOM_M, UOM_M2, UOM_M3, "integer"),
        )

    def test_a_driver_that_returns_uids_as_text_still_maps_the_copy_to_its_source_uid(
        self,
    ):
        self._allow_copied_text()
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (10, 1, 1, 'Wall', 1)"
        )
        self.assertEqual(
            _TextRowsOps(conn).duplicate_conditions_to_bid("x.mdb", "1", "2", ["10"]),
            {"10": "11"},
        )

    def test_a_binary_column_reported_by_the_driver_is_stored_as_bytes_and_null_stays_null(
        self,
    ):
        for call in (
            lambda ops: ops.duplicate_conditions("x.mdb", "1", ["10", "11"]),
            lambda ops: list(
                ops.duplicate_conditions_to_bid(
                    "x.mdb", "1", "2", ["10", "11"]
                ).values()
            ),
        ):
            conn = _full_db()
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type, Notes) VALUES (10, 1, 1, 'A', 1, 'memo')"
            )
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type, Notes) VALUES (11, 1, 2, 'B', 1, NULL)"
            )
            with self.subTest(call=call):
                new_uids = call(_BlobTypedOps(conn))
                self.assertEqual(len(new_uids), 2)
                self.assertEqual(
                    conn.execute(
                        "SELECT typeof(Notes), Notes FROM BidConditions WHERE UID > 11 ORDER BY UID"
                    ).fetchall(),
                    [("blob", b"memo"), ("null", None)],
                )

    def test_the_source_rows_are_read_with_a_bracketed_column_list(self):
        conn = _full_db()
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (10, 1, 1, 'A', 1)"
        )
        statements = []
        conn.set_trace_callback(statements.append)
        RealContractOps(conn).duplicate_conditions("x.mdb", "1", ["10"])
        loads = [
            sql
            for sql in statements
            if "[GUID]" in sql and sql.lstrip().startswith("SELECT")
        ]
        self.assertEqual(len(loads), 1)
        self.assertRegex(
            loads[0],
            r"^SELECT (\[\w+\], )+\[\w+\] FROM \[BidConditions\] WHERE \[BidUID\] = 1 AND \[UID\]=10$",
        )

    def _duplicate_numbers(self):
        conn = _full_db()
        for uid, ref in ((12, 3), (13, 3), (14, 4)):
            conn.execute(
                "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (?, 1, ?, 'c', 0)",
                (uid, ref),
            )
        return conn

    def test_keeping_a_number_that_another_condition_also_holds_shifts_nothing(self):
        conn = self._duplicate_numbers()
        dto = UpdateConditionDto()
        dto.set("ref_no", 3)
        self.assertIs(
            RealContractOps(conn).update_condition("x.mdb", "1", "12", dto), True
        )
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [(12, 3), (13, 3), (14, 4)],
        )

    def test_driver_text_for_reference_numbers_does_not_change_which_updates_shift_peers(
        self,
    ):
        conn = self._duplicate_numbers()
        dto = UpdateConditionDto()
        dto.set("ref_no", 3)
        self.assertIs(
            _TextRowsOps(conn).update_condition("x.mdb", "1", "12", dto), True
        )
        self.assertEqual(
            conn.execute(
                "SELECT UID, RefNo FROM BidConditions ORDER BY UID"
            ).fetchall(),
            [(12, 3), (13, 3), (14, 4)],
        )

    def test_renumbering_stays_clear_of_numbers_held_by_conditions_that_are_not_listed(
        self,
    ):
        for ops_class in (RealContractOps, _TextRowsOps):
            with self.subTest(ops=ops_class.__name__):
                conn = _full_db()
                for uid, ref in ((10, 1), (11, 2), (12, 5)):
                    conn.execute(
                        "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (?, 1, ?, 'c', 0)",
                        (uid, ref),
                    )
                conn.execute(
                    "CREATE TRIGGER no_clash BEFORE UPDATE OF RefNo ON BidConditions WHEN "
                    "(SELECT COUNT(*) FROM BidConditions WHERE BidUID = NEW.BidUID AND RefNo = NEW.RefNo "
                    "AND UID <> NEW.UID) > 0 BEGIN SELECT RAISE(ABORT, 'ref clash'); END"
                )
                self.assertIs(
                    ops_class(conn).renumber_conditions("x.mdb", "1", ["11", "10"]),
                    True,
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT UID, RefNo FROM BidConditions ORDER BY UID"
                    ).fetchall(),
                    [(10, 2), (11, 1), (12, 5)],
                )

    def test_a_list_of_conditions_is_deleted_together_with_their_dependents(self):
        conn = ConditionDeleteCascadeContractTests()._db()
        self.assertIs(
            RealContractOps(conn).delete_conditions("x.mdb", "1", ["10", "11"]), True
        )
        for table, expected in (
            ("BidConditions", [20]),
            ("BidTakeoffs", [300]),
            ("BidLaborActivity", [3]),
            ("BidTypGroupViews", [2]),
            ("BidTakeoffTotals", [2]),
            ("BidConditionUser", []),
            ("ConditionSetStyles", []),
        ):
            with self.subTest(table=table):
                self.assertEqual(
                    [row[0] for row in conn.execute(_SELECT_2_SQL.format(table=table))],
                    expected,
                )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidDimensions").fetchone(), (0,)
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidPercents").fetchone(), (0,)
        )

    def test_driver_text_for_takeoff_uids_does_not_change_the_takeoff_cleanup(self):
        conn = ConditionDeleteCascadeContractTests()._db()
        self.assertIs(_TextRowsOps(conn).delete_conditions("x.mdb", "1", ["10"]), True)
        self.assertEqual(
            conn.execute(
                "SELECT ParentUID, TypGroupTakeoffUID, TypPageTakeoffUID, TypGroupMarkerUID "
                "FROM BidTakeoffs WHERE UID = 101"
            ).fetchone(),
            (None, None, None, None),
        )

    def test_unmatched_dependent_tables_are_skipped_without_any_warning(self):
        for table in (
            "ConditionSetStyles",
            "BidConditionUser",
            "BidLaborActivity",
            "BidTypGroupViews",
        ):
            with self.subTest(table=table):
                conn = _full_db(
                    f"CREATE TABLE {table} (UID INTEGER)",
                    _INSERT_3_SQL.format(table=table),
                )
                conn.execute(
                    "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (10, 1, 1, 'c', 0)"
                )
                with self.assertNoLogs("test", level="WARNING"):
                    self.assertIs(
                        RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]),
                        True,
                    )

    def test_a_takeoff_uid_that_exists_twice_stops_the_condition_delete_before_anything_is_removed(
        self,
    ):
        conn = _full_db(
            "CREATE TABLE BidTakeoffs (UID INTEGER, BidUID INTEGER, BidConditionUID INTEGER)",
            "INSERT INTO BidTakeoffs VALUES (70, 1, 10)",
            "INSERT INTO BidTakeoffs VALUES (70, 1, 10)",
        )
        conn.execute(
            "INSERT INTO BidConditions (UID, BidUID, RefNo, Name, Type) VALUES (10, 1, 1, 'c', 0)"
        )
        with self.assertLogs("test", "ERROR") as logs:
            self.assertIs(
                RealContractOps(conn).delete_conditions("x.mdb", "1", ["10"]), False
            )
        self.assertIs(logs.records[0].exc_info[0], DuplicateBidOwnedUidError)
        self.assertIn(
            "BidTakeoffs contains duplicate UID 70", str(logs.records[0].exc_info[1])
        )
        with self.assertRaises(DuplicateBidOwnedUidError):
            _StrictRealOps(conn).delete_conditions("x.mdb", "1", ["10"])
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidConditions").fetchone(), (1,)
        )
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM BidTakeoffs").fetchone(), (2,)
        )


class ConditionNumberLimitRealAccessTests(unittest.TestCase):
    @staticmethod
    def _refs(db_path):

        connection = access._connect_mdb(db_path)
        try:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT [UID], [RefNo], [Name] FROM [BidConditions] ORDER BY [UID]"
            )
            return [tuple(row) for row in cursor.fetchall()]
        finally:
            connection.close()

    @classmethod
    def _limits_through_real_access(cls):

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            db_path = Path(folder) / "numbers.mdb"
            if not access.DatabaseCreator().create_database(db_path, "Numbers"):
                raise _database_creation_failed()
            connection = access._connect_mdb(db_path)
            try:
                cursor = connection.cursor()
                cursor.execute("INSERT INTO [Bids] ([UID], [JobName]) VALUES (11, 'B')")
                for uid, ref_no in ((1, 1), (2, 2), (3, 2147483647)):
                    cursor.execute(
                        "INSERT INTO [BidConditions] ([UID], [BidUID], [RefNo], "
                        "[Name]) VALUES (?, 11, ?, 'kept')",
                        uid,
                        ref_no,
                    )
                connection.commit()
            finally:
                connection.close()

            def save(uid, ref_no):
                manager = MdbConnectionManager()
                try:
                    updates = UpdateConditionDto()
                    updates.set("ref_no", ref_no)
                    updates.set("name", "renamed")
                    return UpdateConditionUseCase(MdbWriter(manager)).execute(
                        str(db_path), "11", str(uid), updates
                    )
                finally:
                    manager.close()

            start = [(1, 1, "kept"), (2, 2, "kept"), (3, 2147483647, "kept")]
            result = save(1, 2)
            expected_error = (
                "Condition number 2 cannot be used: the conditions numbered 2 and "
                "up would move up by one, and one of them is already 2147483647, "
                "the highest condition number."
            )
            if (result.success, result.error) != (False, expected_error):
                raise _overflowing_shift(result)
            if cls._refs(db_path) != start:
                raise _overflowing_shift_changed_rows(cls._refs(db_path))
            result = save(2, 2147483646)
            if not result.success:
                raise _free_number_below_the_limit(result)
            expected = [
                (1, 1, "kept"),
                (2, 2147483646, "renamed"),
                (3, 2147483647, "kept"),
            ]
            if cls._refs(db_path) != expected:
                raise _free_number_below_the_limit_2(cls._refs(db_path))

    @classmethod
    def _allocation_limit_through_real_access(cls):

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            db_path = Path(folder) / "allocation.mdb"
            if not access.DatabaseCreator().create_database(db_path, "Allocation"):
                raise _database_creation_failed()
            connection = access._connect_mdb(db_path)
            try:
                cursor = connection.cursor()
                for bid_uid in (11, 12):
                    cursor.execute(
                        "INSERT INTO [Bids] ([UID], [JobName]) VALUES (?, 'B')", bid_uid
                    )
                for uid, bid_uid, ref_no in (
                    (1, 11, 1),
                    (2, 11, 2147483647),
                    (3, 12, 2147483647),
                ):
                    cursor.execute(
                        "INSERT INTO [BidConditions] ([UID], [BidUID], [RefNo], "
                        "[Name]) VALUES (?, ?, ?, 'kept')",
                        uid,
                        bid_uid,
                        ref_no,
                    )
                connection.commit()
            finally:
                connection.close()

            def rows():
                connection = access._connect_mdb(db_path)
                try:
                    cursor = connection.cursor()
                    cursor.execute(
                        "SELECT [UID], [BidUID], [RefNo] FROM [BidConditions] "
                        "ORDER BY [UID]"
                    )
                    return [tuple(row) for row in cursor.fetchall()]
                finally:
                    connection.close()

            message = (
                "Cannot add 1 condition: the new condition numbers would reach "
                "2147483648, past 2147483647, the highest condition number."
            )
            start = rows()
            for label, call in (
                (
                    "duplicate",
                    lambda w: w.duplicate_conditions(str(db_path), "11", ["1"]),
                ),
                (
                    "copy to bid",
                    lambda w: w.duplicate_conditions_to_bid(
                        str(db_path), "11", "12", ["1"]
                    ),
                ),
                (
                    "new condition",
                    lambda w: w.insert_condition(
                        str(db_path), "11", CreateConditionSpec(name="New")
                    ),
                ),
            ):
                manager = MdbConnectionManager()
                try:
                    call(MdbWriter(manager))
                except ConditionNumberOverflowError as exc:
                    if str(exc) != message:
                        raise _assertion_error_message(label, exc) from exc
                else:
                    raise _no_overflow_error(label)
                finally:
                    manager.close()
                if rows() != start:
                    raise _changed_rows(label, rows())
            manager = MdbConnectionManager()
            try:
                renumbered = MdbWriter(manager).renumber_conditions(
                    str(db_path), "11", ["2", "1"]
                )
            finally:
                manager.close()
            if not renumbered or rows() != [
                (1, 11, 2),
                (2, 11, 1),
                (3, 12, 2147483647),
            ]:
                raise _renumber_near_the_limit(renumbered, rows())

    @classmethod
    def _partial_labor_schema_through_real_access(cls):

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            db_path = Path(folder) / "partial.mdb"
            if not access.DatabaseCreator().create_database(db_path, "Partial"):
                raise _database_creation_failed()
            connection = access._connect_mdb(db_path)
            try:
                cursor = connection.cursor()
                for statement in (
                    "DROP TABLE [BidLaborActivity]",
                    (
                        "CREATE TABLE [BidLaborActivity] "
                        "([UID] INTEGER, [BidConditionUID] INTEGER)"
                    ),
                    "INSERT INTO [Bids] ([UID], [JobName]) VALUES (11, 'B')",
                    (
                        "INSERT INTO [BidConditions] ([UID], [BidUID], [RefNo], [Name]) "
                        "VALUES (1, 11, 1, 'kept')"
                    ),
                    (
                        "INSERT INTO [BidTakeoffs] ([UID], [BidUID], [BidConditionUID]) "
                        "VALUES (100, 11, 1)"
                    ),
                    "INSERT INTO [BidPercents] ([UID], [BidTakeoffUID]) VALUES (7, 100)",
                    "INSERT INTO [BidLaborActivity] VALUES (5, 1)",
                ):
                    cursor.execute(statement)
                connection.commit()
            finally:
                connection.close()

            def content():
                connection = access._connect_mdb(db_path)
                try:
                    cursor = connection.cursor()
                    found = {}
                    for table in (
                        "BidConditions",
                        "BidTakeoffs",
                        "BidPercents",
                        "BidLaborActivity",
                    ):
                        rows = cursor.execute(_ROWS_SQL.format(table=table)).fetchall()
                        found[table] = (
                            [column[0] for column in cursor.description],
                            [tuple(row) for row in rows],
                        )
                    return found
                finally:
                    connection.close()

            start = content()
            manager = MdbConnectionManager()
            writer = DatabaseProjectWriter(
                manager,
                DatabaseDescriptorRegistry(),
                object(),
                DatabaseSessionRegistry(),
            )
            request = DatabaseMutationRequest(
                database_id=str(db_path),
                session_id="",
                operation_id=str(uuid.uuid4()),
                mutation_type="project_write",
                request_hash="0" * 64,
            )
            try:
                writer.execute(
                    request,
                    lambda _recorder: writer.delete_conditions(
                        str(db_path), "11", ["1"]
                    ),
                )
            except DatabaseWriteError as exc:
                if "Too few parameters" not in str(exc):
                    raise _partial_schema_error(exc) from exc
            else:
                raise _partial_schema_was_accepted()
            finally:
                manager.close()
            if content() != start:
                raise _partial_schema_changed_rows(content())

    def test_a_partial_labor_schema_refuses_the_delete_on_real_access(self):
        self._run_scenario("_partial_labor_schema_through_real_access")

    def test_adding_conditions_at_the_limit_on_real_access(self):
        self._run_scenario("_allocation_limit_through_real_access")

    def test_the_condition_number_limit_on_real_access(self):
        self._run_scenario("_limits_through_real_access")

    @skips.requires_access
    def _run_scenario(self, scenario):

        code = (
            "from tests.infrastructure.mdb.components.test_condition_operations import "
            "ConditionNumberLimitRealAccessTests as Tests; "
            f"Tests.{scenario}()"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            env=isolated_child_environment(self),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
