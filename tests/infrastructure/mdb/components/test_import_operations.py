import copy
import datetime as dt
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pyodbc

from ost_visualizer.domain.dtos.raw_bid_data_dto import RawBidData
from ost_visualizer.domain.services import (
    ost_text_values as ost_text_values_module,
)
from ost_visualizer.infrastructure.database.master_data_identity import (
    AmbiguousMasterDataIdentityError,
)
from ost_visualizer.infrastructure.database.settings_cardinality import (
    BidNumberAllocationUnavailableError,
    GlobalSettingsCardinalityError,
)
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.mdb.components import (
    import_operations as import_operations_module,
)
from ost_visualizer.infrastructure.mdb.raw_bid_integrity import RawBidRelationship
from ost_visualizer.infrastructure.mdb.schema_contract import (
    PAGE_SECTIONS,
    RAW_BID_TABLES,
)
from tests.helpers.mdb.import_export_support import (
    _create_import_schema as _import_export_support__create_import_schema,
    _SqliteConnection as _import_export_support__SqliteConnection,
    _SqliteCursor as _import_export_support__SqliteCursor,
    _SqliteMdbWriter as _import_export_support__SqliteMdbWriter,
    _SqliteSchema as _import_export_support__SqliteSchema,
)

_SELECT_SQL = "SELECT [UID] FROM {table} ORDER BY [UID]"
_SELECT_2_SQL = "SELECT {column} FROM {table}"
_SELECT_3_SQL = "SELECT COUNT(*) FROM {table}"
_INSERT_SQL = "INSERT INTO {table} VALUES (777)"
_INSERT_2_SQL = "INSERT INTO {table} (UID, {column}) VALUES (15, '')"
_SELECT_4_SQL = "SELECT UID FROM {table} ORDER BY UID"


def _transform_exploded() -> ValueError:
    return ValueError("transform exploded")


class ImportOperationsRelationshipTests(unittest.TestCase):
    def test_access_import_uid_floor_includes_dangling_target_references(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES (1)")
        connection.execute("CREATE TABLE BidNotes (UID INTEGER, BidUID INTEGER)")
        connection.execute("INSERT INTO BidNotes VALUES (10, 2)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        max_uid = writer._get_max_uid(
            _import_export_support__SqliteConnection(connection)
        )
        self.assertEqual(max_uid, 2)

    def test_access_import_uid_floor_uses_highest_uid_across_import_tables(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("CREATE TABLE BidAreas (UID INTEGER)")
        connection.execute("CREATE TABLE CdnTypes (UID INTEGER)")
        connection.execute("CREATE TABLE BidTakeoffs (UID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES (4)")
        connection.executemany("INSERT INTO BidAreas VALUES (?)", ((9,), (50,)))
        connection.execute("INSERT INTO CdnTypes VALUES (17)")
        connection.execute("INSERT INTO BidTakeoffs VALUES (31)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        self.assertEqual(
            writer._get_max_uid(_import_export_support__SqliteConnection(connection)),
            50,
        )
        empty = sqlite3.connect(":memory:")
        self.assertEqual(
            _import_export_support__SqliteMdbWriter(empty)._get_max_uid(
                _import_export_support__SqliteConnection(empty)
            ),
            0,
        )

    def test_bid_number_assignment_initializes_missing_global_settings_once(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection, next_bid_numbers=())
        writer = _import_export_support__SqliteMdbWriter(connection)
        first = RawBidData(bid_row={})
        second = RawBidData(bid_row={})
        writer._assign_next_bid_no(
            _import_export_support__SqliteConnection(connection), first
        )
        writer._assign_next_bid_no(
            _import_export_support__SqliteConnection(connection), second
        )
        self.assertEqual(first.bid_row["BidNo"], "1")
        self.assertEqual(second.bid_row["BidNo"], "2")
        self.assertEqual(
            connection.execute("SELECT NextBidNo FROM Settings").fetchall(),
            [(3,)],
        )

    def test_bid_number_assignment_rejects_multiple_global_settings_rows(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(
            connection, next_bid_numbers=(7, 12)
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        remapped = RawBidData(bid_row={})
        with self.assertRaisesRegex(
            GlobalSettingsCardinalityError,
            "Settings has multiple rows; expected at most one",
        ):
            writer._assign_next_bid_no(
                _import_export_support__SqliteConnection(connection), remapped
            )
        self.assertNotIn("BidNo", remapped.bid_row)
        self.assertEqual(
            connection.execute(
                "SELECT NextBidNo FROM Settings ORDER BY NextBidNo"
            ).fetchall(),
            [(7,), (12,)],
        )

    def test_bid_number_assignment_normalizes_zero_to_the_documented_default(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection, next_bid_numbers=(0,))
        writer = _import_export_support__SqliteMdbWriter(connection)
        remapped = RawBidData(bid_row={})
        writer._assign_next_bid_no(
            _import_export_support__SqliteConnection(connection), remapped
        )
        self.assertEqual(remapped.bid_row["BidNo"], "1")
        self.assertEqual(
            connection.execute("SELECT NextBidNo FROM Settings").fetchall(),
            [(2,)],
        )

    def test_bid_number_assignment_rejects_nonnumeric_malformed_value(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(
            connection, next_bid_numbers=("not-a-number",)
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        remapped = RawBidData(bid_row={})
        with self.assertRaises(ValueError):
            writer._assign_next_bid_no(
                _import_export_support__SqliteConnection(connection), remapped
            )
        self.assertNotIn("BidNo", remapped.bid_row)
        self.assertEqual(
            connection.execute("SELECT NextBidNo FROM Settings").fetchall(),
            [("not-a-number",)],
        )

    def test_bid_number_assignment_does_not_swallow_sequence_write_failure(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute(
            "CREATE TRIGGER fail_settings_update BEFORE UPDATE ON Settings "
            "BEGIN SELECT RAISE(FAIL, 'sequence write failed'); END"
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        with self.assertRaisesRegex(pyodbc.Error, "sequence write failed"):
            writer._assign_next_bid_no(
                _import_export_support__SqliteConnection(connection),
                RawBidData(bid_row={}),
            )

    def test_bid_number_assignment_rejects_missing_settings_table(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE Settings")
        writer = _import_export_support__SqliteMdbWriter(connection)
        with self.assertRaisesRegex(
            BidNumberAllocationUnavailableError,
            "Settings table is unavailable",
        ):
            writer._assign_next_bid_no(
                _import_export_support__SqliteConnection(connection),
                RawBidData(bid_row={}),
            )

    def test_bid_number_assignment_rejects_missing_next_bid_number_column(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE Settings")
        connection.execute("CREATE TABLE Settings (Name TEXT)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        with self.assertRaisesRegex(
            BidNumberAllocationUnavailableError,
            "Settings.NextBidNo is unavailable",
        ):
            writer._assign_next_bid_no(
                _import_export_support__SqliteConnection(connection),
                RawBidData(bid_row={}),
            )

    def test_access_import_rejects_ambiguous_job_status_name(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.executemany(
            "INSERT INTO JobStatuses (UID, Name, Locked, Sequence) "
            "VALUES (?, 'Open', ?, ?)",
            ((10, 0, 1), (11, 1, 2)),
        )
        connection.commit()
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "JobStatuses": [
                    {"UID": "90", "Name": "Open", "Locked": "0", "Sequence": "1"}
                ]
            },
        )
        with self.assertRaisesRegex(
            RuntimeError,
            r"^Imported master-data identity is ambiguous for "
            r"JobStatuses[.]Name: matching UIDs 10, 11[.]$",
        ):
            writer._resolve_job_statuses(
                _import_export_support__SqliteConnection(connection),
                raw_data,
                max_uid=100,
            )
        self.assertEqual(
            connection.execute("SELECT UID FROM JobStatuses ORDER BY UID").fetchall(),
            [(10,), (11,)],
        )

    def test_access_import_rejects_duplicate_target_master_uid(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE CdnTypes")
        connection.execute(
            "CREATE TABLE CdnTypes (UID INTEGER, Name TEXT, ExpandState INTEGER)"
        )
        connection.executemany(
            "INSERT INTO CdnTypes (UID, Name) VALUES (7, ?)",
            (("Concrete",), ("Conflicting",)),
        )
        raw_data = RawBidData(
            global_tables={"CdnTypes": [{"UID": "90", "Name": "Concrete"}]}
        )
        with self.assertRaisesRegex(
            RuntimeError,
            "CdnTypes contains duplicate UID 7",
        ):
            _import_export_support__SqliteMdbWriter(connection)._resolve_cdn_types(
                _import_export_support__SqliteConnection(connection),
                raw_data,
                max_uid=100,
            )

    def test_access_import_rejects_ambiguous_pay_class_name(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.executemany(
            "INSERT INTO PayClasses (UID, Name) VALUES (?, 'Regular')",
            ((20,), (21,)),
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={"PayClasses": [{"UID": "91", "Name": "Regular"}]},
        )
        with self.assertRaisesRegex(
            RuntimeError,
            r"^Imported master-data identity is ambiguous for "
            r"PayClasses[.]Name: matching UIDs 20, 21[.]$",
        ):
            writer._resolve_pay_classes(
                _import_export_support__SqliteConnection(connection), raw_data
            )
        self.assertEqual(
            connection.execute("SELECT UID FROM PayClasses ORDER BY UID").fetchall(),
            [(20,), (21,)],
        )

    def test_access_import_rejects_ambiguous_access_level_description(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE AccessLevels")
        connection.execute(
            "CREATE TABLE AccessLevels "
            "(UID INTEGER PRIMARY KEY, Description TEXT, Privileges INTEGER)"
        )
        connection.executemany(
            "INSERT INTO AccessLevels (UID, Description) VALUES (?, 'Full')",
            ((15,), (16,)),
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={"AccessLevels": [{"UID": "96", "Description": "Full"}]},
        )
        with self.assertRaisesRegex(
            RuntimeError,
            r"^Imported master-data identity is ambiguous for "
            r"AccessLevels[.]Description: matching UIDs 15, 16[.]$",
        ):
            writer._resolve_access_levels(
                _import_export_support__SqliteConnection(connection), raw_data
            )

    def test_access_import_rejects_duplicate_incoming_pay_class_name(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "PayClasses": [
                    {"UID": "91", "Name": "Regular"},
                    {"UID": "92", "Name": "Regular"},
                ]
            },
        )
        with self.assertRaisesRegex(
            RuntimeError,
            r"^Imported master-data identity is ambiguous for "
            r"PayClasses[.]Name: matching UIDs 91, 92[.]$",
        ):
            writer._resolve_pay_classes(
                _import_export_support__SqliteConnection(connection), raw_data
            )
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM PayClasses").fetchone()[0], 0
        )

    def test_access_import_rejects_ambiguous_employee_business_key(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.executemany(
            "INSERT INTO Employees "
            "(UID, EmployeeNo, FirstName, LastName) VALUES (?, 'E100', ?, ?)",
            ((30, "Alice", "One"), (31, "Alex", "Two")),
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "Employees": [
                    {
                        "UID": "92",
                        "EmployeeNo": "e100",
                        "FirstName": "Imported",
                        "LastName": "Employee",
                    }
                ]
            },
        )
        with self.assertRaisesRegex(
            RuntimeError,
            r"^Imported master-data identity is ambiguous for "
            r"Employees business key: matching UIDs 30, 31[.]$",
        ):
            writer._resolve_employees(
                _import_export_support__SqliteConnection(connection), raw_data, {}, {}
            )
        self.assertEqual(
            connection.execute("SELECT UID FROM Employees ORDER BY UID").fetchall(),
            [(30,), (31,)],
        )

    def test_access_import_master_inserts_preserve_dangling_reference_uids(self):
        fixtures = (
            (
                "AccessLevels",
                (
                    "CREATE TABLE AccessLevels (UID INTEGER, Description TEXT)",
                    "CREATE TABLE Employees (UID INTEGER, AccessLevelUID INTEGER)",
                ),
                (
                    "INSERT INTO AccessLevels VALUES (1, 'Existing')",
                    "INSERT INTO Employees VALUES (10, 2)",
                ),
                RawBidData(
                    bid_row={"UID": "1"},
                    global_tables={
                        "AccessLevels": [{"UID": "90", "Description": "New"}]
                    },
                ),
                lambda writer, connection, raw: writer._resolve_access_levels(
                    connection, raw
                ),
                {"90": "3"},
            ),
            (
                "PayClasses",
                (
                    "CREATE TABLE PayClasses (UID INTEGER, Name TEXT)",
                    "CREATE TABLE Employees (UID INTEGER, PayClassUID INTEGER)",
                ),
                (
                    "INSERT INTO PayClasses VALUES (1, 'Existing')",
                    "INSERT INTO Employees VALUES (10, 2)",
                ),
                RawBidData(
                    bid_row={"UID": "1"},
                    global_tables={"PayClasses": [{"UID": "90", "Name": "New"}]},
                ),
                lambda writer, connection, raw: writer._resolve_pay_classes(
                    connection, raw
                ),
                {"90": "3"},
            ),
            (
                "Employees",
                (
                    (
                        "CREATE TABLE Employees ("
                        "UID INTEGER, EmployeeNo TEXT, FirstName TEXT, LastName TEXT)"
                    ),
                    "CREATE TABLE Bids (UID INTEGER, EstimatorUID INTEGER)",
                ),
                (
                    "INSERT INTO Employees VALUES (1, 'E1', 'Ava', 'Lee')",
                    "INSERT INTO Bids VALUES (10, 2)",
                ),
                RawBidData(
                    bid_row={"UID": "1"},
                    global_tables={
                        "Employees": [
                            {
                                "UID": "90",
                                "EmployeeNo": "E2",
                                "FirstName": "Mia",
                                "LastName": "Ray",
                            }
                        ]
                    },
                ),
                lambda writer, connection, raw: writer._resolve_employees(
                    connection, raw, {}, {}
                ),
                {"90": "3"},
            ),
        )
        for table, ddl, inserts, raw_data, resolve, expected in fixtures:
            with self.subTest(table=table):
                connection = sqlite3.connect(":memory:")
                for statement in ddl:
                    connection.execute(statement)
                for statement in inserts:
                    connection.execute(statement)
                writer = _import_export_support__SqliteMdbWriter(connection)
                result = resolve(
                    writer,
                    _import_export_support__SqliteConnection(connection),
                    raw_data,
                )
                self.assertEqual(result, expected)
                self.assertEqual(
                    connection.execute(
                        _SELECT_SQL.format(table=bracketed(table))
                    ).fetchall(),
                    [(1,), (3,)],
                )

    def test_access_import_uses_condition_type_name_contract(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute(
            "INSERT INTO CdnTypes (UID, Name, ExpandState) VALUES (40, ' Concrete ', 0)"
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "CdnTypes": [{"UID": "93", "Name": "concrete", "ExpandState": "0"}]
            },
        )
        uid_map, max_uid = writer._resolve_cdn_types(
            _import_export_support__SqliteConnection(connection), raw_data, max_uid=100
        )
        self.assertEqual(uid_map, {"93": "40"})
        self.assertEqual(max_uid, 100)
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM CdnTypes").fetchone()[0], 1
        )

    def test_access_import_rejects_ambiguous_condition_type_name_contract(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.executemany(
            "INSERT INTO CdnTypes (UID, Name, ExpandState) VALUES (?, ?, 0)",
            ((40, "Concrete"), (41, " concrete ")),
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "CdnTypes": [{"UID": "93", "Name": "CONCRETE", "ExpandState": "0"}]
            },
        )
        with self.assertRaisesRegex(
            RuntimeError,
            r"^Imported master-data identity is ambiguous for "
            r"CdnTypes[.]Name: matching UIDs 40, 41[.]$",
        ):
            writer._resolve_cdn_types(
                _import_export_support__SqliteConnection(connection),
                raw_data,
                max_uid=100,
            )
        self.assertEqual(
            connection.execute("SELECT UID FROM CdnTypes ORDER BY UID").fetchall(),
            [(40,), (41,)],
        )

    def test_access_import_inserts_new_master_rows_above_the_uid_floor(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute(
            "INSERT INTO CdnTypes (UID, Name, ExpandState) VALUES (40, 'Existing', 0)"
        )
        connection.execute(
            "INSERT INTO JobStatuses (UID, Name, Locked, Sequence) "
            "VALUES (50, 'Open', 0, 1)"
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _import_export_support__SqliteConnection(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "CdnTypes": [
                    {"UID": "93", "Name": "Existing", "ExpandState": "0"},
                    {"UID": "94", "Name": "Footings", "ExpandState": "-1"},
                    {"UID": "95", "Name": "Slabs", "ExpandState": ""},
                ],
                "JobStatuses": [
                    {"UID": "7", "Name": "Open", "Locked": "0", "Sequence": "1"},
                    {"UID": "8", "Name": "Won", "Locked": "1", "Sequence": "2"},
                ],
            },
        )
        cdn_map, max_uid = writer._resolve_cdn_types(wrapped, raw_data, max_uid=100)
        self.assertEqual(cdn_map, {"93": "40", "94": "101", "95": "102"})
        self.assertEqual(max_uid, 102)
        status_map, max_uid = writer._resolve_job_statuses(wrapped, raw_data, max_uid)
        self.assertEqual(status_map, {"7": "50", "8": "103"})
        self.assertEqual(max_uid, 103)
        self.assertEqual(
            connection.execute(
                "SELECT UID, Name, ExpandState FROM CdnTypes ORDER BY UID"
            ).fetchall(),
            [(40, "Existing", 0), (101, "Footings", -1), (102, "Slabs", None)],
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, Name, Locked, Sequence FROM JobStatuses ORDER BY UID"
            ).fetchall(),
            [(50, "Open", 0, 1), (103, "Won", 1, 2)],
        )
        # Re-resolving the same payload reuses the rows inserted above.
        again, max_uid = writer._resolve_cdn_types(wrapped, raw_data, max_uid=103)
        self.assertEqual(again, {"93": "40", "94": "101", "95": "102"})
        self.assertEqual(max_uid, 103)

    def test_access_import_empty_or_missing_master_tables_return_empty_maps(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE PayClasses")
        connection.execute("DROP TABLE AccessLevels")
        connection.execute("DROP TABLE Employees")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _import_export_support__SqliteConnection(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "PayClasses": [{"UID": "1", "Name": "Regular"}],
                "AccessLevels": [{"UID": "2", "Description": "Full"}],
                "Employees": [{"UID": "3", "EmployeeNo": "E1"}],
            },
        )
        self.assertEqual(writer._resolve_pay_classes(wrapped, raw_data), {})
        self.assertEqual(writer._resolve_access_levels(wrapped, raw_data), {})
        self.assertEqual(writer._resolve_employees(wrapped, raw_data, {}, {}), {})
        empty = RawBidData(bid_row={"UID": "1"})
        self.assertEqual(writer._resolve_cdn_types(wrapped, empty, 7), ({}, 7))
        self.assertEqual(writer._resolve_job_statuses(wrapped, empty, 7), ({}, 7))

    def test_access_import_employees_reuse_business_key_and_remap_references(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE Employees")
        connection.execute(
            "CREATE TABLE Employees (UID INTEGER, EmployeeNo TEXT, FirstName TEXT, "
            "LastName TEXT, EMail TEXT, PayClassUID INTEGER, AccessLevelUID INTEGER)"
        )
        connection.execute(
            "INSERT INTO Employees VALUES (4, 'E1', 'Ava', 'Lee', NULL, NULL, NULL)"
        )
        connection.execute(
            "INSERT INTO Employees VALUES (8, NULL, 'Bo', 'Kay', NULL, NULL, NULL)"
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "Employees": [
                    {"UID": "90", "EmployeeNo": " e1 ", "FirstName": "Renamed"},
                    {
                        "UID": "91",
                        "EmployeeNo": "",
                        "FirstName": "Mia",
                        "LastName": "Ray",
                        "EMail": "mia@example.test",
                        "PayClassUID": "70",
                        "AccessLevelUID": "80",
                    },
                    {
                        "UID": "92",
                        "EmployeeNo": "E3",
                        "FirstName": "Zed",
                        "PayClassUID": "71",
                        "AccessLevelUID": "81",
                    },
                    {"UID": "93", "EmployeeNo": "", "FirstName": "", "LastName": ""},
                    {"UID": "94", "FirstName": " BO ", "LastName": "kay"},
                ]
            },
        )
        employee_map = writer._resolve_employees(
            _import_export_support__SqliteConnection(connection),
            raw_data,
            {"70": "12"},
            {"81": "13"},
        )
        self.assertEqual(
            employee_map, {"90": "4", "91": "9", "92": "10", "93": "11", "94": "8"}
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, EmployeeNo, FirstName, LastName, EMail, PayClassUID, "
                "AccessLevelUID FROM Employees ORDER BY UID"
            ).fetchall(),
            [
                (4, "E1", "Ava", "Lee", None, None, None),
                (8, None, "Bo", "Kay", None, None, None),
                (9, "", "Mia", "Ray", "mia@example.test", 12, None),
                (10, "E3", "Zed", None, None, None, 13),
                (11, "", "", "", None, None, None),
            ],
        )

    def test_access_import_pay_classes_and_access_levels_reuse_names_and_insert_rest(
        self,
    ):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE AccessLevels")
        connection.execute(
            "CREATE TABLE AccessLevels "
            "(UID INTEGER, Description TEXT, Privileges INTEGER)"
        )
        connection.execute("INSERT INTO PayClasses VALUES (20, 'Regular')")
        connection.execute("INSERT INTO AccessLevels VALUES (15, 'Full', 7)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _import_export_support__SqliteConnection(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "PayClasses": [
                    {"UID": "91", "Name": "Regular"},
                    {"UID": "92", "Name": "Overtime"},
                    {"UID": "93", "Name": ""},
                    {"UID": "94", "Name": ""},
                ],
                "AccessLevels": [
                    {"UID": "96", "Description": "Full", "Privileges": "1"},
                    {"UID": "97", "Description": "Read", "Privileges": "2"},
                    {"UID": "98", "Description": "", "Privileges": "3"},
                ],
            },
        )
        self.assertEqual(
            writer._resolve_pay_classes(wrapped, raw_data),
            {"91": "20", "92": "21", "93": "22", "94": "23"},
        )
        self.assertEqual(
            writer._resolve_access_levels(wrapped, raw_data),
            {"96": "15", "97": "16", "98": "17"},
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, Name FROM PayClasses ORDER BY UID"
            ).fetchall(),
            [(20, "Regular"), (21, "Overtime"), (22, ""), (23, "")],
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, Description, Privileges FROM AccessLevels ORDER BY UID"
            ).fetchall(),
            [(15, "Full", 7), (16, "Read", 2), (17, "", 3)],
        )

    def test_access_import_value_conversion_follows_access_column_types(self):
        writer = _import_export_support__SqliteMdbWriter(sqlite3.connect(":memory:"))
        convert = writer._convert_access_value
        for value in (None, "NULL"):
            for type_name in ("yesno", "datetime", "longbinary", "integer", "text"):
                with self.subTest(value=value, type_name=type_name):
                    self.assertIsNone(convert(value, type_name))
        for value, expected in (
            ("True", -1),
            ("true", -1),
            ("-1", -1),
            ("1", -1),
            ("0", 0),
            ("False", 0),
            ("", 0),
        ):
            with self.subTest(yesno=value):
                self.assertEqual(convert(value, "yesno"), expected)
        self.assertEqual(
            convert("2024 3 9 14 5 7", "datetime"),
            dt.datetime(2024, 3, 9, 14, 5, 7),
        )
        for bad_date in (
            "",
            "2024-03-09",
            "2024 3 9",
            "2024 13 9 1 1 1",
            "a b c d e f",
        ):
            with self.subTest(bad_date=bad_date):
                self.assertIsNone(convert(bad_date, "datetime"))
        self.assertEqual(
            convert("note", "longbinary", table="BidNotes", column="Notes"), b"note"
        )
        self.assertEqual(convert("caf\u00e9", "memo"), "caf\u00e9".encode("utf-8"))
        self.assertEqual(
            convert("caf\u00e9", "longbinary", table="BidTexts", column="Name"),
            "caf\u00e9".encode("latin-1"),
        )
        self.assertEqual(
            convert("caf\u00e9", "longbinary", table="BidTexts", column="Other"),
            "caf\u00e9".encode("utf-8"),
        )
        self.assertIsNone(convert("", "longbinary"))
        self.assertIsNone(convert("", "memo"))
        for type_name, value, expected in (
            ("integer", "7", 7),
            ("integer", "0", 0),
            ("integer", "-3", -3),
            ("double", "1.5", 1.5),
            ("double", "4", 4),
            ("integer", "", None),
            ("integer", "abc", None),
            ("counter", "12", 12),
            ("varchar", "007", "007"),
            ("", "plain", "plain"),
        ):
            with self.subTest(type_name=type_name, value=value):
                self.assertEqual(convert(value, type_name), expected)
                self.assertIs(type(convert(value, type_name)), type(expected))

    def test_access_import_raw_row_insert_filters_columns_and_omits_blank_autonumber(
        self,
    ):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE Sample (UID COUNTER, Name TEXT, Count INTEGER, Flag YESNO)"
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _import_export_support__SqliteConnection(connection)
        table_info = writer._get_table_info(wrapped, "Sample")
        self.assertEqual(
            table_info,
            (
                {"UID", "Name", "Count", "Flag"},
                {"UID": "counter", "Name": "text", "Count": "integer", "Flag": "yesno"},
            ),
        )
        for blank_uid in ("", "0", "NULL", None):
            writer._insert_raw_row(
                wrapped,
                "Sample",
                {"UID": blank_uid, "Name": f"blank-{blank_uid}", "Unknown": "x"},
                table_info,
            )
        writer._insert_raw_row(
            wrapped,
            "Sample",
            {"UID": "5", "Name": "explicit", "Count": "9", "Flag": "True"},
            table_info,
        )
        writer._insert_raw_row(wrapped, "Sample", {"Unknown": "only"}, table_info)
        self.assertEqual(
            connection.execute("SELECT UID, Name, Count, Flag FROM Sample").fetchall(),
            [
                (None, "blank-", None, None),
                (None, "blank-0", None, None),
                (None, "blank-NULL", None, None),
                (None, "blank-None", None, None),
                (5, "explicit", 9, -1),
            ],
        )

    def test_an_out_of_range_datetime_stores_null_and_the_row_is_still_written(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Sample (UID INTEGER, Stamp DATETIME)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _import_export_support__SqliteConnection(connection)
        table_info = writer._get_table_info(wrapped, "Sample")
        writer._insert_raw_row(
            wrapped,
            "Sample",
            {"UID": "1", "Stamp": "99999999999999999999 1 1 0 0 0"},
            table_info,
        )
        writer._insert_raw_row(
            wrapped, "Sample", {"UID": "2", "Stamp": "NULL"}, table_info
        )
        self.assertEqual(
            connection.execute("SELECT UID, Stamp FROM Sample ORDER BY UID").fetchall(),
            [(1, None), (2, None)],
        )

    def test_access_import_writes_bid_tables_in_dependency_order_before_page_tables(
        self,
    ):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("CREATE TABLE BidTakeoffs (UID INTEGER, BidPageUID INTEGER)")
        statements = []
        connection.set_trace_callback(statements.append)
        writer = _import_export_support__SqliteMdbWriter(connection)
        remapped = RawBidData(
            bid_row={"UID": "5", "JobName": "Imported"},
            bid_tables={
                "BidPages": [
                    {"UID": "20", "BidUID": "5", "Name": "P", "Sequence": "1"}
                ],
                "BidAreas": [{"UID": "30", "BidUID": "5", "Name": "A"}],
            },
            page_tables={"BidTakeoffs": [{"UID": "40", "BidPageUID": "20"}]},
        )
        writer._write_to_db(
            _import_export_support__SqliteConnection(connection), remapped
        )
        inserted = [
            sql.split("[")[1].split("]")[0]
            for sql in statements
            if sql.startswith("INSERT INTO")
        ]
        self.assertEqual(inserted, ["Bids", "BidAreas", "BidPages", "BidTakeoffs"])

    def test_access_import_rolls_back_every_write_when_a_bid_row_fails(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection, next_bid_numbers=(7,))
        connection.commit()
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "5", "JobName": "Imported"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "New", "ExpandState": "0"}]
            },
        )

        def transform(_raw, _max_uid, _cdn, _status, _employee, _pay):
            return RawBidData(
                bid_row={"UID": "5", "JobName": "Imported"},
                bid_tables={
                    "BidAreas": [
                        {"UID": "30", "BidUID": "5", "Name": "A"},
                        {"UID": "30", "BidUID": "5", "Name": "Duplicate primary key"},
                    ]
                },
            )

        with self.assertLogs("test", level="ERROR") as logs:
            outcome = writer.import_ost_data("target.mdb", raw_data, transform)
        self.assertIs(outcome, False)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    "Failed inserting into [BidAreas], row_uid=30, "
                    "columns=['BidUID', 'Name', 'UID'], "
                    "error=Error"
                ),
                "Failed to write imported OST data to target.mdb: Error",
            ],
        )
        for table, column, expected in (
            ("Bids", "UID", []),
            ("BidAreas", "UID", []),
            ("CdnTypes", "UID", []),
            ("Settings", "NextBidNo", [(7,)]),
        ):
            with self.subTest(table=table):
                self.assertEqual(
                    connection.execute(
                        _SELECT_2_SQL.format(column=column, table=table)
                    ).fetchall(),
                    expected,
                )

    def test_access_import_passes_resolved_maps_to_transform_and_assigns_project(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection, next_bid_numbers=(7,))
        connection.execute(
            "INSERT INTO CdnTypes (UID, Name, ExpandState) VALUES (40, 'Concrete', 0)"
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1", "JobName": "Imported"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "concrete", "ExpandState": "0"}],
                "JobStatuses": [
                    {"UID": "3", "Name": "Won", "Locked": "0", "Sequence": "1"}
                ],
                "PayClasses": [{"UID": "4", "Name": "Regular"}],
            },
        )
        captured = []

        def transform(raw, max_uid, cdn, status, employee, pay):
            captured.append((raw, max_uid, cdn, status, employee, pay))
            return RawBidData(
                bid_row={"UID": "50", "JobName": "Imported", "BidProjectUID": "99"}
            )

        for target, expected_row in (
            (None, (50, None, "Imported", 7)),
            ("12", (50, 12, "Imported", 8)),
        ):
            with self.subTest(target_project_uid=target):
                connection.execute("DELETE FROM Bids")
                self.assertTrue(
                    writer.import_ost_data("target.mdb", raw_data, transform, target)
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT UID, BidProjectUID, JobName, BidNo FROM Bids"
                    ).fetchall(),
                    [expected_row],
                )
        self.assertEqual(len(captured), 2)
        for raw, max_uid, cdn, status, employee, pay in captured:
            self.assertIs(raw, raw_data)
            self.assertEqual(max_uid, 41)
            self.assertEqual(cdn, {"9": "40"})
            self.assertEqual(status, {"3": "41"})
            self.assertEqual(employee, {})
            self.assertEqual(pay, {"4": "1"})
        self.assertEqual(
            connection.execute("SELECT UID, Name FROM JobStatuses").fetchall(),
            [(41, "Won")],
        )


class _RecordingCursor(_import_export_support__SqliteCursor):
    def __init__(self, connection, owner):
        super().__init__(connection)
        self._owner = owner
        self.closed = False

    def execute(self, query, *params):
        self._owner.statements.append(query)
        return super().execute(query, *params)

    def close(self):
        self.closed = True


class _RecordingConnection(_import_export_support__SqliteConnection):
    def __init__(self, connection):
        super().__init__(connection)
        self.cursors = []
        self.statements = []

    def cursor(self):
        cursor = _RecordingCursor(self._connection, self)
        self.cursors.append(cursor)
        return cursor

    def assert_every_cursor_closed(self, testcase):
        testcase.assertGreater(len(self.cursors), 0)
        testcase.assertEqual([c for c in self.cursors if not c.closed], [])


class _ColumnsCursor:
    def __init__(self, rows=(), error=None):
        self._rows = list(rows)
        self._error = error
        self.closed = False
        self.requested = []

    def columns(self, table):
        self.requested.append(table)
        if self._error is not None:
            raise self._error
        return SimpleNamespace(fetchall=lambda: self._rows)

    def close(self):
        self.closed = True


class _ColumnsConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


def _ambiguity(label, uids):
    return (
        f"Imported master-data identity is ambiguous for {label}: matching UIDs {uids}."
    )


class ImportOperationsFailureAndRollbackTests(unittest.TestCase):
    def _writer(self, **schema_options):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection, **schema_options)
        connection.commit()
        return connection, _import_export_support__SqliteMdbWriter(connection)

    @staticmethod
    def _transform_to(remapped):
        def transform(_raw, _max_uid, _cdn, _status, _employee, _pay):
            return remapped

        return transform

    def _assert_rolled_back(self, connection, next_bid_numbers):
        for table in ("Bids", "BidAreas", "BidPages", "CdnTypes", "JobStatuses"):
            with self.subTest(table=table):
                self.assertEqual(
                    connection.execute(_SELECT_3_SQL.format(table=table)).fetchone()[0],
                    0,
                )
        self.assertEqual(
            connection.execute("SELECT NextBidNo FROM Settings").fetchall(),
            [(value,) for value in next_bid_numbers],
        )

    def test_a_page_table_failure_rolls_back_every_earlier_table_and_is_logged(self):
        connection, writer = self._writer(next_bid_numbers=(7,))
        connection.execute(
            "CREATE TABLE BidTakeoffs (UID INTEGER PRIMARY KEY, BidPageUID INTEGER)"
        )
        connection.commit()
        raw_data = RawBidData(
            bid_row={"UID": "5"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "New", "ExpandState": "0"}],
                "JobStatuses": [
                    {"UID": "3", "Name": "Won", "Locked": "0", "Sequence": "1"}
                ],
            },
        )
        remapped = RawBidData(
            bid_row={"UID": "5", "JobName": "Imported"},
            bid_tables={
                "BidAreas": [{"UID": "30", "BidUID": "5", "Name": "Area"}],
                "BidPages": [{"UID": "20", "BidUID": "5", "Name": "Sheet"}],
            },
            page_tables={
                "BidTakeoffs": [
                    {"UID": "40", "BidPageUID": "20"},
                    {"UID": "40", "BidPageUID": "20"},
                ]
            },
        )
        with self.assertLogs("test", level="ERROR") as logs:
            outcome = writer.import_ost_data(
                "target.mdb", raw_data, self._transform_to(remapped)
            )
        self.assertIs(outcome, False)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    "Failed inserting into [BidTakeoffs], row_uid=40, "
                    "columns=['BidPageUID', 'UID'], "
                    "error=Error"
                ),
                "Failed to write imported OST data to target.mdb: Error",
            ],
        )
        self.assertIsNone(logs.records[1].exc_info)
        self._assert_rolled_back(connection, (7,))
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM BidTakeoffs").fetchone()[0], 0
        )

    def test_every_pre_write_stage_failure_rolls_back_the_earlier_stages(self):
        def ambiguous_job_status(connection):
            connection.executemany(
                "INSERT INTO JobStatuses (UID, Name, Locked, Sequence) "
                "VALUES (?, 'Open', 0, 1)",
                ((10,), (11,)),
            )

        def exploding_transform(*_arguments):
            raise _transform_exploded()

        good_bid = RawBidData(bid_row={"UID": "5", "JobName": "Imported"})
        cases = (
            (
                "job statuses ambiguous after condition types were inserted",
                ambiguous_job_status,
                self._transform_to(good_bid),
                (7,),
                AmbiguousMasterDataIdentityError,
                2,
            ),
            (
                "transform raised after master data was inserted",
                lambda _connection: None,
                exploding_transform,
                (7,),
                ValueError,
                0,
            ),
            (
                "bid number allocation rejected multiple settings rows",
                lambda _connection: None,
                self._transform_to(good_bid),
                (7, 12),
                GlobalSettingsCardinalityError,
                0,
            ),
        )
        for label, prepare, transform, settings, error_type, statuses in cases:
            with self.subTest(stage=label):
                connection, writer = self._writer(next_bid_numbers=settings)
                prepare(connection)
                connection.commit()
                raw_data = RawBidData(
                    bid_row={"UID": "5"},
                    global_tables={
                        "CdnTypes": [{"UID": "9", "Name": "New", "ExpandState": "0"}],
                        "JobStatuses": [
                            {"UID": "3", "Name": "Open", "Locked": "0", "Sequence": "1"}
                        ],
                    },
                )
                with self.assertLogs("test", level="ERROR") as logs:
                    outcome = writer.import_ost_data("target.mdb", raw_data, transform)
                self.assertIs(outcome, False)
                self.assertEqual(
                    logs.records[-1].getMessage(),
                    "Failed to write imported OST data to target.mdb: "
                    f"{error_type.__name__}",
                )
                self.assertIsNone(logs.records[-1].exc_info)
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM CdnTypes").fetchone()[0],
                    0,
                    "the CdnTypes insert must be rolled back",
                )
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM JobStatuses").fetchone()[
                        0
                    ],
                    statuses,
                    "only the pre-existing JobStatuses rows may remain",
                )
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM Bids").fetchone()[0], 0
                )
                self.assertEqual(
                    connection.execute("SELECT NextBidNo FROM Settings").fetchall(),
                    [(value,) for value in settings],
                )

    def test_missing_settings_table_rolls_back_master_data_and_bid_writes(self):
        connection, writer = self._writer(next_bid_numbers=(7,))
        connection.execute("DROP TABLE Settings")
        connection.commit()
        raw_data = RawBidData(
            bid_row={"UID": "5"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "New", "ExpandState": "0"}]
            },
        )
        remapped = RawBidData(bid_row={"UID": "5", "JobName": "Imported"})
        with self.assertLogs("test", level="ERROR") as logs:
            outcome = writer.import_ost_data(
                "target.mdb", raw_data, self._transform_to(remapped)
            )
        self.assertIs(outcome, False)
        self.assertEqual(
            logs.records[-1].getMessage(),
            "Failed to write imported OST data to target.mdb: "
            "BidNumberAllocationUnavailableError",
        )
        self.assertIsNone(logs.records[-1].exc_info)
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM CdnTypes").fetchone()[0], 0
        )
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM Bids").fetchone()[0], 0
        )

    def test_a_non_numeric_uid_in_the_target_stops_the_import_before_any_write(self):
        connection, writer = self._writer(next_bid_numbers=(7,))
        connection.execute("DROP TABLE BidAreas")
        connection.execute("CREATE TABLE BidAreas (UID INTEGER, Name TEXT)")
        connection.execute("INSERT INTO BidAreas (UID, Name) VALUES ('abc', 'corrupt')")
        connection.commit()
        raw_data = RawBidData(
            bid_row={"UID": "5"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "New", "ExpandState": "0"}]
            },
        )
        remapped = RawBidData(bid_row={"UID": "5", "JobName": "Imported"})
        with self.assertLogs("test", level="ERROR") as logs:
            outcome = writer.import_ost_data(
                "target.mdb", raw_data, self._transform_to(remapped)
            )
        self.assertIs(outcome, False)
        self.assertEqual(
            logs.records[-1].getMessage(),
            "Failed to write imported OST data to target.mdb: ValueError",
        )
        self.assertIsNone(logs.records[-1].exc_info)
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM CdnTypes").fetchone()[0], 0
        )
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM Bids").fetchone()[0], 0
        )
        self.assertEqual(
            connection.execute("SELECT NextBidNo FROM Settings").fetchall(), [(7,)]
        )

    def test_a_successful_import_returns_true_exactly_and_logs_nothing(self):
        _connection, writer = self._writer(next_bid_numbers=(7,))
        remapped = RawBidData(bid_row={"UID": "5", "JobName": "Imported"})
        with self.assertNoLogs("test", level="WARNING"):
            outcome = writer.import_ost_data(
                "target.mdb",
                RawBidData(bid_row={"UID": "1"}),
                self._transform_to(remapped),
            )
        self.assertIs(outcome, True)

    def test_write_failures_name_the_table_row_and_sorted_columns(self):
        connection, writer = self._writer()
        remapped = RawBidData(
            bid_row={"UID": "5"},
            bid_tables={
                "BidAreas": [
                    {"UID": "30", "Name": "A", "BidUID": "5"},
                    {"Sequence": "1", "UID": "30", "Name": "B"},
                ]
            },
        )
        with (
            self.assertLogs("test", level="ERROR") as logs,
            self.assertRaises(pyodbc.Error),
        ):
            writer._write_to_db(
                _import_export_support__SqliteConnection(connection), remapped
            )
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    "Failed inserting into [BidAreas], row_uid=30, "
                    "columns=['Name', 'Sequence', 'UID'], "
                    "error=Error"
                )
            ],
        )

    def test_write_failures_without_a_row_uid_log_an_empty_uid(self):
        connection, writer = self._writer()
        connection.execute("CREATE TABLE BidTakeoffs (UID INTEGER, Name TEXT NOT NULL)")
        remapped = RawBidData(
            bid_row={"UID": "5"}, page_tables={"BidTakeoffs": [{"Name": None}]}
        )
        with (
            self.assertLogs("test", level="ERROR") as logs,
            self.assertRaises(pyodbc.Error),
        ):
            writer._write_to_db(
                _import_export_support__SqliteConnection(connection), remapped
            )
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    "Failed inserting into [BidTakeoffs], row_uid=, columns=['Name'], "
                    "error=Error"
                )
            ],
        )

    def test_write_order_is_the_documented_dependency_order_for_every_table(self):
        bid_order = [
            "BidPlanRooms",
            "BidAreas",
            "BidTypAreas",
            "BidConditionFolders",
            "BidPageFolders",
            "BidEmployees",
            "BidLayers",
            "BidTypAreaCounts",
            "BidConditions",
            "UserMasterConditions",
            "BidConditionUser",
            "BidZones",
            "OCRProps",
            "BidPages",
            "BidSettings",
            "BidTypGroupViews",
            "BidNamedViews",
            "BidHotLinks",
        ]
        page_order = [
            "BidTakeoffs",
            "BidHighlights",
            "BidTexts",
            "BidDimensions",
            "BidArrows",
            "BidALines",
            "BidCallOuts",
            "BidAnnotationRects",
            "BidAnnotationOvals",
            "BidAnnotationPolygons",
            "BidAnnotationClouds",
            "BidAnnoInk",
            "BidLegends",
            "BidPageSettings",
            "BidAreaTranslations",
            "BidMarkedPages",
            "BidComments",
        ]
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        for table in (*bid_order, *page_order):
            connection.execute(f"CREATE TABLE [{table}] (UID INTEGER)")
        statements = []
        connection.set_trace_callback(statements.append)
        writer = _import_export_support__SqliteMdbWriter(connection)
        # Supplied in reverse so that only the production order can produce the
        # expected sequence; the first page section is empty on purpose.
        remapped = RawBidData(
            bid_row={"UID": "1"},
            bid_tables={table: [{"UID": "1"}] for table in reversed(bid_order)},
            page_tables={
                **{table: [{"UID": "1"}] for table in reversed(page_order)},
                "BidTakeoffs": [],
            },
        )
        writer._write_to_db(
            _import_export_support__SqliteConnection(connection), remapped
        )
        inserted = [
            sql.split("[")[1].split("]")[0]
            for sql in statements
            if sql.startswith("INSERT INTO")
        ]
        self.assertEqual(inserted, ["Bids", *bid_order, *page_order[1:]])

    def test_rows_for_tables_outside_the_write_order_are_not_written(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("CREATE TABLE Unlisted (UID INTEGER)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        writer._write_to_db(
            _import_export_support__SqliteConnection(connection),
            RawBidData(
                bid_row={"UID": "1"},
                bid_tables={"Unlisted": [{"UID": "2"}]},
                page_tables={"Unlisted": [{"UID": "3"}]},
            ),
        )
        self.assertEqual(connection.execute("SELECT UID FROM Bids").fetchall(), [(1,)])
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM Unlisted").fetchone()[0], 0
        )


class ImportOperationsUidFloorAndAllocationTests(unittest.TestCase):
    def _floor(self, connection):
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        return writer._get_max_uid(wrapped), wrapped

    def test_floor_ignores_references_into_tables_the_import_never_writes(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER, BidProjectUID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES (1, 500)")
        connection.execute("CREATE TABLE BidNotes (UID INTEGER, BidUID INTEGER)")
        connection.execute("INSERT INTO BidNotes VALUES (10, 2)")
        floor, wrapped = self._floor(connection)
        self.assertEqual(floor, 2)
        reference_queries = [s for s in wrapped.statements if "MAX([" in s]
        self.assertEqual(reference_queries, ["SELECT MAX([BidUID]) FROM [BidNotes]"])
        wrapped.assert_every_cursor_closed(self)

    def test_floor_issues_no_reference_query_for_absent_tables_or_columns(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES (4)")
        connection.execute("CREATE TABLE BidAreas (UID INTEGER)")
        connection.execute("INSERT INTO BidAreas VALUES (6)")
        connection.execute("CREATE TABLE BidNotes (UID INTEGER)")
        floor, wrapped = self._floor(connection)
        self.assertEqual(floor, 6)
        self.assertEqual([s for s in wrapped.statements if "MAX([" in s], [])
        wrapped.assert_every_cursor_closed(self)

    def test_floor_queries_each_distinct_child_reference_exactly_once(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("CREATE TABLE BidNotes (UID INTEGER, BidUID INTEGER)")
        connection.execute("INSERT INTO BidNotes VALUES (1, 3)")
        connection.execute("CREATE TABLE BidAreas (UID INTEGER, BidUID INTEGER)")
        connection.execute("INSERT INTO BidAreas VALUES (2, 90)")
        relationships = [
            RawBidRelationship("BidNotes", "BidUID", "Bids", "UID"),
            RawBidRelationship("BidNotes", "BidUID", "Bids", "UID"),
            RawBidRelationship("BidAreas", "BidUID", "Bids", "UID"),
        ]
        with patch.object(import_operations_module, "BID_RELATIONSHIPS", relationships):
            floor, wrapped = self._floor(connection)
        self.assertEqual(floor, 90)
        self.assertEqual(
            [s for s in wrapped.statements if "MAX([" in s],
            [
                "SELECT MAX([BidUID]) FROM [BidNotes]",
                "SELECT MAX([BidUID]) FROM [BidAreas]",
            ],
        )

    def test_floor_does_not_swallow_a_non_numeric_uid(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES ('abc')")
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        with self.assertRaises(ValueError):
            writer._get_max_uid(wrapped)
        wrapped.assert_every_cursor_closed(self)

    def test_bid_number_assignment_uses_exact_sql_and_closes_its_cursor(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection, next_bid_numbers=(5,))
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        remapped = RawBidData(bid_row={})
        writer._assign_next_bid_no(wrapped, remapped)
        self.assertEqual(remapped.bid_row, {"BidNo": "5"})
        self.assertEqual(
            wrapped.statements,
            [
                "SELECT [NextBidNo] FROM [Settings]",
                "UPDATE [Settings] SET [NextBidNo] = ?",
            ],
        )
        wrapped.assert_every_cursor_closed(self)
        empty = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(empty, next_bid_numbers=())
        wrapped = _RecordingConnection(empty)
        _import_export_support__SqliteMdbWriter(empty)._assign_next_bid_no(
            wrapped, RawBidData(bid_row={})
        )
        self.assertEqual(
            wrapped.statements,
            [
                "SELECT [NextBidNo] FROM [Settings]",
                "INSERT INTO [Settings] ([NextBidNo]) VALUES (?)",
            ],
        )
        wrapped.assert_every_cursor_closed(self)

    def test_bid_number_assignment_closes_its_cursor_when_it_fails(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(
            connection, next_bid_numbers=(7, 12)
        )
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        with self.assertRaises(GlobalSettingsCardinalityError):
            writer._assign_next_bid_no(wrapped, RawBidData(bid_row={}))
        wrapped.assert_every_cursor_closed(self)

    def test_table_uid_allocation_closes_its_cursor_and_respects_references(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE PayClasses (UID INTEGER, Name TEXT)")
        connection.execute("INSERT INTO PayClasses VALUES (3, 'A')")
        connection.execute("CREATE TABLE Employees (UID INTEGER, PayClassUID INTEGER)")
        connection.execute("INSERT INTO Employees VALUES (1, 9)")
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        self.assertEqual(writer._next_table_uid(wrapped, "PayClasses"), 10)
        wrapped.assert_every_cursor_closed(self)


class ImportOperationsMasterDataContractTests(unittest.TestCase):
    def _writer(self, statements=()):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        for statement in statements:
            connection.execute(statement)
        return connection, _import_export_support__SqliteMdbWriter(connection)

    def _resolvers(self):
        return {
            "CdnTypes": lambda w, c, raw: w._resolve_cdn_types(c, raw, 100)[0],
            "JobStatuses": lambda w, c, raw: w._resolve_job_statuses(c, raw, 100)[0],
            "AccessLevels": lambda w, c, raw: w._resolve_access_levels(c, raw),
            "PayClasses": lambda w, c, raw: w._resolve_pay_classes(c, raw),
            "Employees": lambda w, c, raw: w._resolve_employees(c, raw, {}, {}),
        }

    _ACCESS_LEVELS_WITH_DESCRIPTION = (
        "DROP TABLE AccessLevels",
        "CREATE TABLE AccessLevels (UID INTEGER PRIMARY KEY, Description TEXT)",
    )

    def test_incoming_duplicates_are_rejected_before_anything_is_inserted(self):
        cases = (
            (
                "CdnTypes",
                (),
                [
                    {"UID": "93", "Name": "Concrete"},
                    {"UID": "94", "Name": " concrete "},
                ],
                "CdnTypes.Name",
                "93, 94",
            ),
            (
                "JobStatuses",
                (),
                [{"UID": "7", "Name": "Open"}, {"UID": "8", "Name": "Open"}],
                "JobStatuses.Name",
                "7, 8",
            ),
            (
                "AccessLevels",
                self._ACCESS_LEVELS_WITH_DESCRIPTION,
                [
                    {"UID": "96", "Description": "Full"},
                    {"UID": "97", "Description": "Full"},
                ],
                "AccessLevels.Description",
                "96, 97",
            ),
            (
                "Employees",
                (),
                [
                    {"UID": "90", "EmployeeNo": "E1"},
                    {"UID": "91", "EmployeeNo": " e1 "},
                ],
                "Employees business key",
                "90, 91",
            ),
            (
                "Employees",
                (),
                [
                    {"UID": "90", "FirstName": "Ann", "LastName": "Lee"},
                    {"UID": "91", "FirstName": " ANN", "LastName": "lee "},
                ],
                "Employees business key",
                "90, 91",
            ),
        )
        for table, setup, rows, label, uids in cases:
            with self.subTest(table=table, label=label, uids=uids):
                connection, writer = self._writer(setup)
                raw_data = RawBidData(bid_row={"UID": "1"}, global_tables={table: rows})
                with self.assertRaises(RuntimeError) as caught:
                    self._resolvers()[table](
                        writer,
                        _import_export_support__SqliteConnection(connection),
                        raw_data,
                    )
                self.assertEqual(str(caught.exception), _ambiguity(label, uids))
                self.assertEqual(
                    connection.execute(_SELECT_3_SQL.format(table=table)).fetchone()[0],
                    0,
                )

    def test_nameless_condition_types_and_job_statuses_are_one_identity(self):
        for table in ("CdnTypes", "JobStatuses"):
            with self.subTest(table=table):
                connection, writer = self._writer()
                raw_data = RawBidData(
                    bid_row={"UID": "1"},
                    global_tables={table: [{"UID": "1"}, {"UID": "2"}]},
                )
                with self.assertRaises(RuntimeError) as caught:
                    self._resolvers()[table](
                        writer,
                        _import_export_support__SqliteConnection(connection),
                        raw_data,
                    )
                self.assertEqual(
                    str(caught.exception), _ambiguity(f"{table}.Name", "1, 2")
                )

    def test_empty_identities_never_collide_for_access_levels_and_employees(self):
        connection, writer = self._writer(self._ACCESS_LEVELS_WITH_DESCRIPTION)
        wrapped = _import_export_support__SqliteConnection(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "AccessLevels": [{"UID": "96"}, {"UID": "97", "Description": ""}],
                "Employees": [
                    {"UID": "90", "EmployeeNo": "", "FirstName": " "},
                    {"UID": "91"},
                ],
            },
        )
        self.assertEqual(
            writer._resolve_access_levels(wrapped, raw_data), {"96": "1", "97": "2"}
        )
        self.assertEqual(
            writer._resolve_employees(wrapped, raw_data, {}, {}),
            {"90": "1", "91": "2"},
        )
        self.assertEqual(
            connection.execute("SELECT UID FROM AccessLevels ORDER BY UID").fetchall(),
            [(1,), (2,)],
        )
        self.assertEqual(
            connection.execute("SELECT UID FROM Employees ORDER BY UID").fetchall(),
            [(1,), (2,)],
        )

    def test_no_incoming_rows_yield_empty_maps_for_access_levels_pay_classes_and_employees(
        self,
    ):
        connection, writer = self._writer()
        wrapped = _import_export_support__SqliteConnection(connection)
        empty = RawBidData(bid_row={"UID": "1"})
        self.assertEqual(writer._resolve_access_levels(wrapped, empty), {})
        self.assertEqual(writer._resolve_pay_classes(wrapped, empty), {})
        self.assertEqual(writer._resolve_employees(wrapped, empty, {}, {}), {})

    def test_rows_without_uid_or_name_are_not_mistaken_for_a_literal_xx(self):
        cases = (
            (
                "CdnTypes",
                ("INSERT INTO CdnTypes (UID, Name, ExpandState) VALUES (40, 'XX', 0)",),
                [
                    {"ExpandState": "0"},
                    {"UID": "2", "Name": "XX", "ExpandState": "0"},
                ],
                {"": "101", "2": "40"},
            ),
            (
                "JobStatuses",
                (
                    (
                        "INSERT INTO JobStatuses (UID, Name, Locked, Sequence) "
                        "VALUES (50, 'XX', 0, 1)"
                    ),
                ),
                [
                    {"Locked": "0", "Sequence": "1"},
                    {"UID": "2", "Name": "XX", "Locked": "0", "Sequence": "1"},
                ],
                {"": "101", "2": "50"},
            ),
            (
                "AccessLevels",
                (
                    *self._ACCESS_LEVELS_WITH_DESCRIPTION,
                    "INSERT INTO AccessLevels (UID, Description) VALUES (15, 'XX')",
                ),
                [{}, {"UID": "2", "Description": "XX"}],
                {"": "16", "2": "15"},
            ),
            (
                "PayClasses",
                ("INSERT INTO PayClasses (UID, Name) VALUES (20, 'XX')",),
                [{}, {"UID": "2", "Name": "XX"}],
                {"": "21", "2": "20"},
            ),
            (
                "Employees",
                ("INSERT INTO Employees (UID, EmployeeNo) VALUES (5, 'XX')",),
                [{"FirstName": "Ann"}, {"UID": "2", "EmployeeNo": "XX"}],
                {"": "6", "2": "5"},
            ),
        )
        for table, setup, rows, expected in cases:
            with self.subTest(table=table):
                connection, writer = self._writer(setup)
                raw_data = RawBidData(bid_row={"UID": "1"}, global_tables={table: rows})
                result = self._resolvers()[table](
                    writer,
                    _import_export_support__SqliteConnection(connection),
                    raw_data,
                )
                self.assertEqual(result, expected)

    def test_a_nameless_incoming_condition_type_reuses_a_nameless_existing_one(self):
        connection, writer = self._writer(
            ("INSERT INTO CdnTypes (UID, Name, ExpandState) VALUES (40, NULL, 0)",)
        )
        raw_data = RawBidData(
            bid_row={"UID": "1"}, global_tables={"CdnTypes": [{"UID": "9"}]}
        )
        result, max_uid = writer._resolve_cdn_types(
            _import_export_support__SqliteConnection(connection), raw_data, 100
        )
        self.assertEqual((result, max_uid), ({"9": "40"}, 100))

    def test_employee_references_to_unmapped_pay_classes_and_levels_become_null(self):
        connection, writer = self._writer(
            (
                "DROP TABLE Employees",
                (
                    "CREATE TABLE Employees (UID INTEGER, EmployeeNo TEXT, "
                    "PayClassUID TEXT DEFAULT 'default-pay', "
                    "AccessLevelUID TEXT DEFAULT 'default-level')"
                ),
            )
        )
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "Employees": [
                    {
                        "UID": "1",
                        "EmployeeNo": "E1",
                        "PayClassUID": "70",
                        "AccessLevelUID": "80",
                    },
                    {
                        "UID": "2",
                        "EmployeeNo": "E2",
                        "PayClassUID": "71",
                        "AccessLevelUID": "81",
                    },
                    {"UID": "3", "EmployeeNo": "E3"},
                    {
                        "UID": "4",
                        "EmployeeNo": "E4",
                        "PayClassUID": "",
                        "AccessLevelUID": "",
                    },
                ]
            },
        )
        result = writer._resolve_employees(
            _import_export_support__SqliteConnection(connection),
            raw_data,
            {"70": "12"},
            {"81": "13"},
        )
        self.assertEqual(result, {"1": "1", "2": "2", "3": "3", "4": "4"})
        self.assertEqual(
            connection.execute(
                "SELECT UID, PayClassUID, AccessLevelUID FROM Employees ORDER BY UID"
            ).fetchall(),
            [
                (1, "12", None),
                (2, None, "13"),
                (3, "default-pay", "default-level"),
                (4, "", ""),
            ],
        )

    def test_employee_identity_keys_use_number_first_then_trimmed_lowercase_names(self):
        key = _import_export_support__SqliteMdbWriter(
            sqlite3.connect(":memory:")
        )._employee_identity_key
        for row, expected in (
            ({"EmployeeNo": " E1 "}, "no:e1"),
            ({"EmployeeNo": "E1", "FirstName": "Ann"}, "no:e1"),
            (
                {"FirstName": "Ann", "LastName": "Lee", "EMail": "A@X.com"},
                "name:ann|lee|a@x.com",
            ),
            ({"FirstName": " Ann "}, "name:ann||"),
            ({"LastName": "LEE"}, "name:|lee|"),
            ({"EMail": " a@x "}, "name:||a@x"),
            ({}, ""),
            (
                {
                    "EmployeeNo": None,
                    "FirstName": None,
                    "LastName": None,
                    "EMail": None,
                },
                "",
            ),
            ({"EmployeeNo": " ", "FirstName": "", "LastName": "  ", "EMail": " "}, ""),
        ):
            with self.subTest(row=row):
                self.assertEqual(key(row), expected)

    def test_existing_employees_are_matched_on_email_and_duplicates_are_rejected(self):
        connection, writer = self._writer(
            (
                "DROP TABLE Employees",
                (
                    "CREATE TABLE Employees (UID INTEGER, EmployeeNo TEXT, FirstName TEXT, "
                    "LastName TEXT, EMail TEXT)"
                ),
                "INSERT INTO Employees VALUES (3, NULL, 'Ann', 'Lee', 'ann@x.test')",
                "INSERT INTO Employees VALUES (4, NULL, 'Ann', 'Lee', 'other@x.test')",
            )
        )
        wrapped = _RecordingConnection(connection)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "Employees": [
                    {
                        "UID": "90",
                        "FirstName": "ann",
                        "LastName": "LEE",
                        "EMail": "ANN@x.test",
                    },
                    {
                        "UID": "91",
                        "FirstName": "Ann",
                        "LastName": "Lee",
                        "EMail": "new@x.test",
                    },
                ]
            },
        )
        self.assertEqual(
            writer._resolve_employees(wrapped, raw_data, {}, {}),
            {"90": "3", "91": "5"},
        )
        wrapped.assert_every_cursor_closed(self)
        connection.execute("INSERT INTO Employees VALUES (3, 'E9', 'Dup', 'Row', NULL)")
        with self.assertRaisesRegex(
            RuntimeError,
            r"^Employees contains duplicate UID 3; "
            r"authoritative master-data UIDs must be unique[.]$",
        ):
            writer._load_existing_employee_uid_candidates_by_key(
                _import_export_support__SqliteConnection(connection)
            )

    def test_existing_master_loaders_return_empty_indexes_without_querying(self):
        connection, writer = self._writer()
        connection.execute("CREATE TABLE NoName (UID INTEGER)")
        connection.execute("CREATE TABLE NoUid (Name TEXT)")
        wrapped = _RecordingConnection(connection)
        load = writer._load_existing_uid_candidates_by_column
        self.assertEqual(load(wrapped, "Missing", "Name"), {})
        self.assertEqual(load(wrapped, "NoName", "Name"), {})
        self.assertEqual(load(wrapped, "NoUid", "Name"), {})
        connection.execute("DROP TABLE Employees")
        self.assertEqual(
            writer._load_existing_employee_uid_candidates_by_key(wrapped), {}
        )
        connection.execute("CREATE TABLE Employees (EmployeeNo TEXT)")
        self.assertEqual(
            writer._load_existing_employee_uid_candidates_by_key(wrapped), {}
        )
        self.assertEqual(wrapped.statements, [])

    def test_existing_master_loaders_close_their_cursors(self):
        connection, writer = self._writer(
            ("INSERT INTO PayClasses (UID, Name) VALUES (1, 'A')",)
        )
        wrapped = _RecordingConnection(connection)
        self.assertEqual(
            writer._load_existing_uid_candidates_by_column(
                wrapped, "PayClasses", "Name"
            ),
            {"A": ["1"]},
        )
        wrapped.assert_every_cursor_closed(self)
        wrapped = _RecordingConnection(connection)
        writer._load_existing_employee_uid_candidates_by_key(wrapped)
        wrapped.assert_every_cursor_closed(self)


class ImportOperationsRowInsertContractTests(unittest.TestCase):
    def test_blank_autonumber_uids_are_omitted_from_the_insert_statement(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Sample (UID COUNTER, Name TEXT)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _RecordingConnection(connection)
        table_info = writer._get_table_info(wrapped, "Sample")
        for blank_uid in ("", "0", "NULL", None):
            writer._insert_raw_row(
                wrapped, "Sample", {"UID": blank_uid, "Name": "n"}, table_info
            )
        writer._insert_raw_row(wrapped, "Sample", {"UID": "5", "Name": "n"}, table_info)
        self.assertEqual(
            wrapped.statements,
            ["INSERT INTO [Sample] ([Name]) VALUES (?)"] * 4
            + ["INSERT INTO [Sample] ([UID], [Name]) VALUES (?, ?)"],
        )
        wrapped.assert_every_cursor_closed(self)

    def test_a_failed_insert_still_closes_its_cursor_and_propagates(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Sample (UID INTEGER PRIMARY KEY, Name TEXT)")
        connection.execute("INSERT INTO Sample VALUES (1, 'first')")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _RecordingConnection(connection)
        table_info = writer._get_table_info(wrapped, "Sample")
        wrapped.cursors.clear()
        with self.assertRaisesRegex(
            pyodbc.Error, "UNIQUE constraint failed: Sample.UID"
        ):
            writer._insert_raw_row(
                wrapped, "Sample", {"UID": "1", "Name": "dup"}, table_info
            )
        wrapped.assert_every_cursor_closed(self)
        self.assertEqual(
            connection.execute("SELECT Name FROM Sample").fetchall(), [("first",)]
        )

    def test_table_metadata_lookups_close_cursors_and_default_missing_types(self):
        cursor = _ColumnsCursor(
            [
                SimpleNamespace(column_name="A", type_name="INTEGER"),
                SimpleNamespace(column_name="B", type_name=None),
            ]
        )
        writer = _import_export_support__SqliteMdbWriter(sqlite3.connect(":memory:"))
        wrapped = _ColumnsConnection(cursor)
        self.assertEqual(writer._get_table_columns(wrapped, "T"), {"A", "B"})
        self.assertIs(cursor.closed, True)
        cursor.closed = False
        self.assertEqual(
            writer._get_column_types(wrapped, "T"), {"A": "integer", "B": ""}
        )
        self.assertIs(cursor.closed, True)
        self.assertEqual(cursor.requested, ["T", "T"])

    def test_table_metadata_lookup_errors_stop_the_import_and_close_cursors(self):
        for method in ("_get_table_columns", "_get_column_types"):
            with self.subTest(method=method):
                cursor = _ColumnsCursor(error=pyodbc.Error("catalog unavailable"))
                writer = _import_export_support__SqliteMdbWriter(
                    sqlite3.connect(":memory:")
                )
                with self.assertRaisesRegex(pyodbc.Error, "^catalog unavailable$"):
                    getattr(writer, method)(_ColumnsConnection(cursor), "T")
                self.assertIs(cursor.closed, True)


class ImportOperationsEmployeeReferenceWiringTests(unittest.TestCase):
    """Whole-import wiring of the PayClass/AccessLevel maps into imported employees.
    ``import_ost_data`` hands the pay-class map and the access-level map to
    ``_resolve_employees`` positionally. The two maps are both ``Dict[str, str]``,
    so a swapped call site is invisible to the type system and to every test that
    calls ``_resolve_employees`` directly: each imported employee would silently
    point at a foreign pay class / access level (or NULL). The fixture below gives
    the two maps the *same* old uid key with *different* targets so that a swap
    produces wrong non-NULL references instead of NULLs.
    """

    def _connection(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE AccessLevels")
        connection.execute(
            "CREATE TABLE AccessLevels (UID INTEGER PRIMARY KEY, Description TEXT)"
        )
        connection.execute("ALTER TABLE Employees ADD COLUMN AccessLevelUID INTEGER")
        connection.executemany(
            "INSERT INTO PayClasses (UID, Name) VALUES (?, ?)",
            ((3, "Journeyman"), (4, "Apprentice")),
        )
        connection.executemany(
            "INSERT INTO AccessLevels (UID, Description) VALUES (?, ?)",
            ((20, "Estimator"), (21, "Admin")),
        )
        connection.commit()
        return connection

    @staticmethod
    def _raw_data():
        return RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "PayClasses": [
                    {"UID": "7", "Name": "Journeyman"},
                    {"UID": "8", "Name": "Foreman"},
                ],
                "AccessLevels": [
                    {"UID": "7", "Description": "Admin"},
                    {"UID": "9", "Description": "Viewer"},
                ],
                "Employees": [
                    {
                        "UID": "300",
                        "EmployeeNo": "E1",
                        "PayClassUID": "7",
                        "AccessLevelUID": "7",
                    },
                    {
                        "UID": "301",
                        "EmployeeNo": "E2",
                        "PayClassUID": "8",
                        "AccessLevelUID": "9",
                    },
                    {
                        "UID": "302",
                        "EmployeeNo": "E3",
                        "PayClassUID": "99",
                        "AccessLevelUID": "98",
                    },
                    {
                        "UID": "303",
                        "EmployeeNo": "E4",
                        "PayClassUID": "",
                        "AccessLevelUID": "",
                    },
                ],
            },
        )

    def test_imported_employees_are_remapped_through_their_own_reference_maps(self):
        connection = self._connection()
        writer = _import_export_support__SqliteMdbWriter(connection)
        captured = []

        def transform(_raw, _max_uid, _cdn, _status, employee, pay):
            captured.append((employee, pay))
            return RawBidData(bid_row={"UID": "50"})

        self.assertIs(
            writer.import_ost_data("target.mdb", self._raw_data(), transform), True
        )
        self.assertEqual(
            connection.execute(
                "SELECT EmployeeNo, PayClassUID, AccessLevelUID "
                "FROM Employees ORDER BY UID"
            ).fetchall(),
            [
                ("E1", 3, 21),
                ("E2", 5, 22),
                ("E3", None, None),
                ("E4", None, None),
            ],
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, Name FROM PayClasses ORDER BY UID"
            ).fetchall(),
            [(3, "Journeyman"), (4, "Apprentice"), (5, "Foreman")],
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, Description FROM AccessLevels ORDER BY UID"
            ).fetchall(),
            [(20, "Estimator"), (21, "Admin"), (22, "Viewer")],
        )
        self.assertEqual(
            captured,
            [
                (
                    {"300": "1", "301": "2", "302": "3", "303": "4"},
                    {"7": "3", "8": "5"},
                )
            ],
        )

    def test_a_failed_employee_import_leaves_the_reference_tables_untouched(self):
        connection = self._connection()
        raw_data = self._raw_data()
        raw_data.global_tables["Employees"].append(
            {"UID": "304", "EmployeeNo": "e1", "PayClassUID": "7"}
        )
        writer = _import_export_support__SqliteMdbWriter(connection)
        with self.assertLogs("test", level="ERROR") as logs:
            result = writer.import_ost_data(
                "target.mdb", raw_data, lambda *_args: RawBidData(bid_row={"UID": "50"})
            )
        self.assertIs(result, False)
        self.assertIn("AmbiguousMasterDataIdentityError", logs.output[0])
        self.assertNotIn("matching UIDs 300, 304", logs.output[0])
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM Employees").fetchone()[0], 0
        )
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM Bids").fetchone()[0], 0
        )
        for table, expected_rows in (("PayClasses", 2), ("AccessLevels", 2)):
            with self.subTest(table=table):
                self.assertEqual(
                    connection.execute(_SELECT_3_SQL.format(table=table)).fetchone()[0],
                    expected_rows,
                )


class ImportOperationsValueConversionEdgeTests(unittest.TestCase):
    """Datetime shape and memo-encoding edges of ``_convert_access_value``."""

    def setUp(self):
        self.convert = _import_export_support__SqliteMdbWriter(
            sqlite3.connect(":memory:")
        )._convert_access_value

    def test_datetime_text_needs_exactly_six_parts_otherwise_it_reads_as_null(self):
        for bad_date in (
            "2024",
            "2024 3 9 14 5",
            "2024 3 9 14 5 7 1",
            "2024 3 9 14 5 7 1 2",
        ):
            with self.subTest(bad_date=bad_date):
                self.assertIsNone(self.convert(bad_date, "datetime"))
        self.assertEqual(
            self.convert("2024 3 9 14 5 7", "datetime"),
            dt.datetime(2024, 3, 9, 14, 5, 7),
        )

    def test_only_annotation_text_tables_use_the_latin1_name_encoding(self):
        text = "café"
        for table in ("BidTexts", "BidCallOuts"):
            for type_name in ("longbinary", "memo"):
                with self.subTest(table=table, type_name=type_name):
                    self.assertEqual(
                        self.convert(text, type_name, table=table, column="Name"),
                        text.encode("latin-1"),
                    )
        for table in ("BidNotes", "Employees", "BidPages", ""):
            for type_name in ("longbinary", "memo"):
                with self.subTest(table=table, type_name=type_name):
                    self.assertEqual(
                        self.convert(text, type_name, table=table, column="Name"),
                        text.encode("utf-8"),
                    )


class _MetadataRecordingCursor(_RecordingCursor):
    def columns(self, table):
        self._owner.metadata_tables.append(table)
        return super().columns(table)


class _MetadataRecordingConnection(_RecordingConnection):
    def __init__(self, connection):
        super().__init__(connection)
        self.metadata_tables = []

    def cursor(self):
        cursor = _MetadataRecordingCursor(self._connection, self)
        self.cursors.append(cursor)
        return cursor


class _FailingQueryCursor(_RecordingCursor):
    def execute(self, query, *params):
        self._owner.statements.append(query)
        raise self._owner.error


class _FailingQueryConnection(_RecordingConnection):
    def __init__(self, connection, error):
        super().__init__(connection)
        self.error = error

    def cursor(self):
        cursor = _FailingQueryCursor(self._connection, self)
        self.cursors.append(cursor)
        return cursor


class ImportOperationsWrittenRowTests(unittest.TestCase):
    """The rows an import stores: per-table columns, type conversion, and no stray work."""

    def _database(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute(
            "CREATE TABLE BidTakeoffs (UID INTEGER PRIMARY KEY, BidPageUID INTEGER, "
            "Quantity REAL)"
        )
        connection.commit()
        return connection, _import_export_support__SqliteMdbWriter(connection)

    def test_a_stored_folder_without_a_name_is_imported_as_it_is(self):
        for name in ("", "  ", None):
            with self.subTest(name=name):
                connection = sqlite3.connect(":memory:")
                self.addCleanup(connection.close)
                connection.execute("CREATE TABLE Bids (UID INTEGER)")
                connection.execute(
                    "CREATE TABLE BidPageFolders (UID INTEGER, BidUID INTEGER, "
                    "Name TEXT)"
                )
                _import_export_support__SqliteMdbWriter(connection)._write_to_db(
                    _import_export_support__SqliteConnection(connection),
                    RawBidData(
                        bid_row={"UID": "5"},
                        bid_tables={
                            "BidPageFolders": [
                                {"UID": "7", "BidUID": "5", "Name": name}
                            ]
                        },
                    ),
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT UID, BidUID, Name FROM BidPageFolders"
                    ).fetchall(),
                    [(7, 5, name)],
                )

    def test_every_table_row_is_stored_with_that_tables_own_columns_and_types(self):
        connection, writer = self._database()
        remapped = RawBidData(
            bid_row={"UID": "5", "JobName": "Imported", "Bogus": "dropped"},
            bid_tables={
                "BidAreas": [
                    {
                        "UID": "30",
                        "BidUID": "5",
                        "ParentUID": "NULL",
                        "Name": "Zone",
                        "Sequence": "2",
                        "GUID": "g-1",
                        "Bogus": "dropped",
                    }
                ],
                "BidPages": [
                    {
                        "UID": "20",
                        "BidUID": "5",
                        "Name": "Sheet",
                        "Sequence": "1",
                        "ParentUID": "dropped: not a BidPages column",
                    }
                ],
            },
            page_tables={
                "BidTakeoffs": [
                    {"UID": "40", "BidPageUID": "20", "Quantity": "2.5", "Name": "x"}
                ],
                "BidPageSettings": [
                    {
                        "UID": "50",
                        "BidPageUID": "20",
                        "BidAreaUID": "30",
                        "BidTypAreaUID": "",
                        "BidAreaSelected": "-1",
                    }
                ],
            },
        )
        writer._write_to_db(
            _import_export_support__SqliteConnection(connection), remapped
        )
        for sql, expected in (
            (
                (
                    "SELECT UID, BidProjectUID, EstimatorUID, JobStatusUID, JobName, "
                    "BidNo FROM Bids"
                ),
                [(5, None, None, None, "Imported", None)],
            ),
            (
                "SELECT UID, BidUID, ParentUID, Name, Sequence, GUID FROM BidAreas",
                [(30, 5, None, "Zone", 2, "g-1")],
            ),
            (
                "SELECT UID, BidUID, Name, Sequence FROM BidPages",
                [(20, 5, "Sheet", 1)],
            ),
            (
                "SELECT UID, BidPageUID, Quantity FROM BidTakeoffs",
                [(40, 20, 2.5)],
            ),
            (
                (
                    "SELECT UID, BidPageUID, BidAreaUID, BidTypAreaUID, BidAreaSelected "
                    "FROM BidPageSettings"
                ),
                [(50, 20, 30, None, -1)],
            ),
        ):
            with self.subTest(sql=sql):
                self.assertEqual(connection.execute(sql).fetchall(), expected)

    def test_table_metadata_is_requested_only_for_the_bid_and_tables_with_rows(self):
        connection, writer = self._database()
        wrapped = _MetadataRecordingConnection(connection)
        writer._write_to_db(
            wrapped,
            RawBidData(
                bid_row={"UID": "5"},
                bid_tables={
                    "BidAreas": [{"UID": "30", "BidUID": "5"}],
                    "BidPages": [],
                },
                page_tables={
                    "BidTakeoffs": [{"UID": "40", "BidPageUID": "20"}],
                    "BidPageSettings": [],
                },
            ),
        )
        # Each table is described twice (column names, then column types).
        self.assertEqual(
            wrapped.metadata_tables,
            ["Bids", "Bids", "BidAreas", "BidAreas", "BidTakeoffs", "BidTakeoffs"],
        )
        wrapped.assert_every_cursor_closed(self)

    def test_an_interrupt_during_an_import_propagates_and_rolls_everything_back(self):
        connection, writer = self._database()
        raw_data = RawBidData(
            bid_row={"UID": "5"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "New", "ExpandState": "0"}]
            },
        )

        def interrupted(*_arguments):
            raise KeyboardInterrupt

        with (
            self.assertNoLogs("test", level="ERROR"),
            self.assertRaises(KeyboardInterrupt),
        ):
            writer.import_ost_data("target.mdb", raw_data, interrupted)
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM CdnTypes").fetchone()[0], 0
        )
        self.assertEqual(
            connection.execute("SELECT NextBidNo FROM Settings").fetchall(), [(1,)]
        )

    def test_nothing_incoming_means_no_database_access_for_any_master_table(self):
        connection, writer = self._database()
        empty = RawBidData(bid_row={"UID": "1"})
        for name, call in (
            ("CdnTypes", lambda w, c: w._resolve_cdn_types(c, empty, 7)),
            ("JobStatuses", lambda w, c: w._resolve_job_statuses(c, empty, 7)),
            ("AccessLevels", lambda w, c: w._resolve_access_levels(c, empty)),
            ("PayClasses", lambda w, c: w._resolve_pay_classes(c, empty)),
            ("Employees", lambda w, c: w._resolve_employees(c, empty, {}, {})),
        ):
            with self.subTest(table=name):
                wrapped = _RecordingConnection(connection)
                call(writer, wrapped)
                self.assertEqual(wrapped.cursors, [])
                self.assertEqual(wrapped.statements, [])


class ImportOperationsUidFloorEdgeTests(unittest.TestCase):
    def _floor(self, connection):
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        return writer._get_max_uid(wrapped), wrapped

    def test_a_non_numeric_child_reference_value_is_not_swallowed(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("CREATE TABLE BidNotes (UID INTEGER, BidUID TEXT)")
        connection.execute("INSERT INTO BidNotes VALUES (1, 'abc')")
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        with self.assertRaises(ValueError):
            writer._get_max_uid(wrapped)
        wrapped.assert_every_cursor_closed(self)

    def test_numeric_text_in_a_child_reference_column_counts_as_a_number(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES (3)")
        connection.execute("CREATE TABLE BidNotes (UID INTEGER, BidUID TEXT)")
        connection.execute("INSERT INTO BidNotes VALUES (1, '12')")
        floor, wrapped = self._floor(connection)
        self.assertEqual(floor, 12)
        wrapped.assert_every_cursor_closed(self)

    def test_references_to_a_parent_column_other_than_uid_are_not_scanned(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER, GUID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES (1, 1)")
        connection.execute("CREATE TABLE BidAreas (UID INTEGER, BidGuid INTEGER)")
        connection.execute("INSERT INTO BidAreas VALUES (2, 900)")
        relationships = [RawBidRelationship("BidAreas", "BidGuid", "Bids", "GUID")]
        with patch.object(import_operations_module, "BID_RELATIONSHIPS", relationships):
            floor, wrapped = self._floor(connection)
        self.assertEqual(floor, 2)
        self.assertEqual([s for s in wrapped.statements if "MAX([" in s], [])


class ImportOperationsLoaderErrorTests(unittest.TestCase):
    def _writer(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("INSERT INTO PayClasses (UID, Name) VALUES (1, 'A')")
        connection.execute(
            "INSERT INTO Employees (UID, EmployeeNo) VALUES (1, 'E1'), (2, NULL)"
        )
        return connection, _import_export_support__SqliteMdbWriter(connection)

    @staticmethod
    def _loaders():
        return (
            (
                "by column",
                lambda w, c: w._load_existing_uid_candidates_by_column(
                    c, "PayClasses", "Name"
                ),
            ),
            (
                "employees",
                lambda w, c: w._load_existing_employee_uid_candidates_by_key(c),
            ),
        )

    def test_a_failing_odbc_query_stops_the_import_and_closes_the_cursor(self):
        connection, writer = self._writer()
        for label, load in self._loaders():
            with self.subTest(loader=label):
                wrapped = _FailingQueryConnection(connection, pyodbc.Error("locked"))
                with self.assertRaisesRegex(pyodbc.Error, "^locked$"):
                    load(writer, wrapped)
                self.assertEqual(len(wrapped.statements), 1)
                wrapped.assert_every_cursor_closed(self)

    def test_no_error_is_swallowed_by_the_loaders_and_catalog_lookups(self):
        connection, writer = self._writer()
        for label, load in self._loaders():
            with self.subTest(loader=label):
                wrapped = _FailingQueryConnection(connection, RuntimeError("boom"))
                with self.assertRaisesRegex(RuntimeError, "^boom$"):
                    load(writer, wrapped)
                wrapped.assert_every_cursor_closed(self)
        for method in ("_get_table_columns", "_get_column_types"):
            with self.subTest(method=method):
                cursor = _ColumnsCursor(error=RuntimeError("catalog boom"))
                with self.assertRaisesRegex(RuntimeError, "^catalog boom$"):
                    getattr(writer, method)(_ColumnsConnection(cursor), "T")
                self.assertIs(cursor.closed, True)

    def test_the_employee_index_holds_only_rows_with_a_business_key(self):
        connection, writer = self._writer()
        connection.execute(
            "INSERT INTO Employees (UID, FirstName, LastName) VALUES (3, ' Ann ', 'LEE')"
        )
        connection.execute("INSERT INTO Employees (UID) VALUES (4)")
        wrapped = _RecordingConnection(connection)
        self.assertEqual(
            writer._load_existing_employee_uid_candidates_by_key(wrapped),
            {"no:e1": ["1"], "name:ann|lee|": ["3"]},
        )
        self.assertEqual(
            wrapped.statements,
            ["SELECT [UID], [EmployeeNo], [FirstName], [LastName] FROM [Employees]"],
        )
        wrapped.assert_every_cursor_closed(self)

    def test_the_employee_query_selects_every_identity_column_the_table_has(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE Employees (EMail TEXT, UID INTEGER, Junk TEXT)"
        )
        connection.execute("INSERT INTO Employees VALUES ('a@x.test', 7, 'j')")
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        self.assertEqual(
            writer._load_existing_employee_uid_candidates_by_key(wrapped),
            {"name:||a@x.test": ["7"]},
        )
        self.assertEqual(wrapped.statements, ["SELECT [UID], [EMail] FROM [Employees]"])
        connection.execute("DROP TABLE Employees")
        connection.execute(
            "CREATE TABLE Employees (UID INTEGER, EmployeeNo TEXT, FirstName TEXT, "
            "LastName TEXT, EMail TEXT)"
        )
        wrapped = _RecordingConnection(connection)
        writer._load_existing_employee_uid_candidates_by_key(wrapped)
        self.assertEqual(
            wrapped.statements,
            [
                (
                    "SELECT [UID], [EmployeeNo], [FirstName], [LastName], [EMail] "
                    "FROM [Employees]"
                )
            ],
        )


class ImportOperationsStoredValueContractTests(unittest.TestCase):
    """Edges of how rows and master-data UIDs are stored that the earlier tests left open."""

    def _writer(self, *statements):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        for statement in statements:
            connection.execute(statement)
        return connection, _import_export_support__SqliteMdbWriter(connection)

    def test_only_autonumber_uid_columns_have_blank_values_left_to_the_engine(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Plain (UID INTEGER, Name TEXT)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _RecordingConnection(connection)
        table_info = writer._get_table_info(wrapped, "Plain")
        writer._insert_raw_row(
            wrapped, "Plain", {"UID": "0", "Name": "zero"}, table_info
        )
        writer._insert_raw_row(
            wrapped, "Plain", {"UID": "", "Name": "blank"}, table_info
        )
        self.assertEqual(
            wrapped.statements,
            ["INSERT INTO [Plain] ([UID], [Name]) VALUES (?, ?)"] * 2,
        )
        self.assertEqual(
            connection.execute("SELECT UID, Name FROM Plain ORDER BY Name").fetchall(),
            [(None, "blank"), (0, "zero")],
        )
        self.assertIs(writer._should_omit_autonumber_uid("UID", "", {}), False)
        self.assertIs(
            writer._should_omit_autonumber_uid("UID", "", {"UID": "counter"}), True
        )
        self.assertIs(
            writer._should_omit_autonumber_uid("Name", "", {"Name": "counter"}), False
        )

    def test_a_column_without_type_information_keeps_its_text_value(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Plain (A INTEGER, B TEXT)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _RecordingConnection(connection)
        writer._insert_raw_row(
            wrapped,
            "Plain",
            {"A": "5", "B": "007"},
            ({"A", "B"}, {"A": "integer"}),
        )
        self.assertEqual(
            connection.execute("SELECT A, B FROM Plain").fetchall(), [(5, "007")]
        )

    def test_annotation_text_names_are_stored_latin1_and_other_text_utf8(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE BidTexts (UID INTEGER, Name LONGBINARY, Other LONGBINARY)"
        )
        connection.execute("CREATE TABLE BidNotes (UID INTEGER, Name LONGBINARY)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        wrapped = _RecordingConnection(connection)
        for table, row in (
            ("BidTexts", {"UID": "1", "Name": "café", "Other": "café"}),
            ("BidNotes", {"UID": "1", "Name": "café"}),
        ):
            writer._insert_raw_row(
                wrapped, table, row, writer._get_table_info(wrapped, table)
            )
        self.assertEqual(
            connection.execute("SELECT Name, Other FROM BidTexts").fetchall(),
            [("café".encode("latin-1"), "café".encode())],
        )
        self.assertEqual(
            connection.execute("SELECT Name FROM BidNotes").fetchall(),
            [("café".encode(),)],
        )

    def test_a_bid_table_row_without_a_uid_is_logged_with_an_empty_uid(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("CREATE TABLE BidAreas (UID INTEGER, Name TEXT NOT NULL)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        with (
            self.assertLogs("test", level="ERROR") as logs,
            self.assertRaises(pyodbc.Error),
        ):
            writer._write_to_db(
                _import_export_support__SqliteConnection(connection),
                RawBidData(
                    bid_row={"UID": "5"}, bid_tables={"BidAreas": [{"Name": None}]}
                ),
            )
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [
                (
                    "Failed inserting into [BidAreas], row_uid=, columns=['Name'], "
                    "error=Error"
                )
            ],
        )

    def test_the_uid_floor_scans_every_table_the_import_can_write(self):

        tables = ["Bids", "CdnTypes", "JobStatuses", *RAW_BID_TABLES, *PAGE_SECTIONS]
        self.assertEqual(len(tables), len(set(tables)))
        for table in tables:
            with self.subTest(table=table):
                connection = sqlite3.connect(":memory:")
                connection.execute(f"CREATE TABLE [{table}] (UID INTEGER)")
                connection.execute(_INSERT_SQL.format(table=bracketed(table)))
                writer = _import_export_support__SqliteMdbWriter(connection)
                self.assertEqual(
                    writer._get_max_uid(
                        _import_export_support__SqliteConnection(connection)
                    ),
                    777,
                )

    def test_new_condition_type_and_job_status_uids_are_allocated_one_above_the_other(
        self,
    ):
        connection, writer = self._writer(
            "INSERT INTO Bids (UID, JobName) VALUES (100, 'Existing')"
        )
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "Footings", "ExpandState": "0"}],
                "JobStatuses": [
                    {"UID": "3", "Name": "Won", "Locked": "0", "Sequence": "1"}
                ],
            },
        )
        captured = []

        def transform(raw, max_uid, cdn, status, employee, pay):
            captured.append((max_uid, cdn, status))
            return RawBidData(bid_row={"UID": "200"})

        self.assertIs(writer.import_ost_data("target.mdb", raw_data, transform), True)
        self.assertEqual(captured, [(102, {"9": "101"}, {"3": "102"})])
        self.assertEqual(
            connection.execute("SELECT UID, Name FROM CdnTypes").fetchall(),
            [(101, "Footings")],
        )
        self.assertEqual(
            connection.execute("SELECT UID, Name FROM JobStatuses").fetchall(),
            [(102, "Won")],
        )

    def test_an_imported_condition_type_alone_raises_the_floor_for_the_transform(self):
        _connection, writer = self._writer(
            "INSERT INTO Bids (UID, JobName) VALUES (100, 'Existing')"
        )
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "CdnTypes": [{"UID": "9", "Name": "Footings", "ExpandState": "0"}]
            },
        )
        captured = []

        def transform(raw, max_uid, cdn, status, employee, pay):
            captured.append((max_uid, cdn, status))
            return RawBidData(bid_row={"UID": "200"})

        self.assertIs(writer.import_ost_data("target.mdb", raw_data, transform), True)
        self.assertEqual(captured, [(101, {"9": "101"}, {})])

    def test_a_nameless_row_is_never_taken_for_a_row_literally_named_x(self):
        cases = (
            (
                "CdnTypes",
                (),
                "INSERT INTO CdnTypes (UID, Name, ExpandState) VALUES (40, 'x', 0)",
                [{"UID": "1"}, {"UID": "2", "Name": "x"}],
                lambda w, c, raw: w._resolve_cdn_types(c, raw, 100)[0],
            ),
            (
                "JobStatuses",
                (),
                (
                    "INSERT INTO JobStatuses (UID, Name, Locked, Sequence) "
                    "VALUES (40, 'x', 0, 1)"
                ),
                [{"UID": "1"}, {"UID": "2", "Name": "x"}],
                lambda w, c, raw: w._resolve_job_statuses(c, raw, 100)[0],
            ),
            (
                "AccessLevels",
                (
                    "DROP TABLE AccessLevels",
                    (
                        "CREATE TABLE AccessLevels (UID INTEGER PRIMARY KEY, "
                        "Description TEXT)"
                    ),
                ),
                "INSERT INTO AccessLevels (UID, Description) VALUES (40, 'x')",
                [{"UID": "1"}, {"UID": "2", "Description": "x"}],
                lambda w, c, raw: w._resolve_access_levels(c, raw),
            ),
            (
                "PayClasses",
                (),
                "INSERT INTO PayClasses (UID, Name) VALUES (40, 'x')",
                [{"UID": "1"}, {"UID": "2", "Name": "x"}],
                lambda w, c, raw: w._resolve_pay_classes(c, raw),
            ),
        )
        for table, setup, existing, rows, resolve in cases:
            with self.subTest(table=table):
                connection, writer = self._writer(*setup, existing)
                raw_data = RawBidData(bid_row={"UID": "1"}, global_tables={table: rows})
                result = resolve(
                    writer,
                    _import_export_support__SqliteConnection(connection),
                    raw_data,
                )
                self.assertEqual(len(result), 2)
                self.assertEqual(result["2"], "40")
                self.assertNotEqual(result["1"], "40")
                self.assertEqual(
                    connection.execute(_SELECT_3_SQL.format(table=table)).fetchone()[0],
                    2,
                )

    def test_a_nameless_incoming_job_status_reuses_a_nameless_existing_one(self):
        connection, writer = self._writer(
            "INSERT INTO JobStatuses (UID, Name, Locked, Sequence) "
            "VALUES (40, NULL, 0, 1)"
        )
        raw_data = RawBidData(
            bid_row={"UID": "1"}, global_tables={"JobStatuses": [{"UID": "9"}]}
        )
        result, max_uid = writer._resolve_job_statuses(
            _import_export_support__SqliteConnection(connection), raw_data, 100
        )
        self.assertEqual((result, max_uid), ({"9": "40"}, 100))


class ImportOperationsSuccessfulImportTests(unittest.TestCase):
    def test_a_successful_import_commits_the_bid_its_children_and_the_bid_number(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection, next_bid_numbers=(7,))
        connection.execute(
            "CREATE TABLE BidTakeoffs (UID INTEGER PRIMARY KEY, BidPageUID INTEGER)"
        )
        connection.commit()
        writer = _import_export_support__SqliteMdbWriter(connection)
        remapped = RawBidData(
            bid_row={"UID": "5", "JobName": "Imported"},
            bid_tables={
                "BidAreas": [{"UID": "30", "BidUID": "5", "Name": "Area"}],
                "BidPages": [{"UID": "20", "BidUID": "5", "Name": "Sheet"}],
            },
            page_tables={"BidTakeoffs": [{"UID": "40", "BidPageUID": "20"}]},
        )
        with self.assertNoLogs("test", level="WARNING"):
            outcome = writer.import_ost_data(
                "target.mdb",
                RawBidData(bid_row={"UID": "1"}),
                lambda *_arguments: remapped,
                "12",
            )
        self.assertIs(outcome, True)
        self.assertIs(connection.in_transaction, False)
        self.assertEqual(
            connection.execute("SELECT UID, BidProjectUID, BidNo FROM Bids").fetchall(),
            [(5, 12, 7)],
        )
        self.assertEqual(
            connection.execute("SELECT UID, BidUID, Name FROM BidAreas").fetchall(),
            [(30, 5, "Area")],
        )
        self.assertEqual(
            connection.execute("SELECT UID, BidUID, Name FROM BidPages").fetchall(),
            [(20, 5, "Sheet")],
        )
        self.assertEqual(
            connection.execute("SELECT UID, BidPageUID FROM BidTakeoffs").fetchall(),
            [(40, 20)],
        )
        self.assertEqual(
            connection.execute("SELECT NextBidNo FROM Settings").fetchall(), [(8,)]
        )


class _InterruptingInsertCursor(_RecordingCursor):
    def execute(self, query, *params):
        if query.startswith("INSERT"):
            self._owner.inserts += 1
            if self._owner.inserts > 1:
                raise KeyboardInterrupt
        return super().execute(query, *params)


class _InterruptingInsertConnection(_RecordingConnection):
    def __init__(self, connection):
        super().__init__(connection)
        self.inserts = 0

    def cursor(self):
        cursor = _InterruptingInsertCursor(self._connection, self)
        self.cursors.append(cursor)
        return cursor


class _NotingSchema(_import_export_support__SqliteSchema):
    """Records the optional tables reported missing, like the real inspector's notes."""

    def __init__(self, connection):
        super().__init__(connection)
        self.notes = []

    def optional_table_missing(self, table_name):
        missing = super().optional_table_missing(table_name)
        if missing:
            self.notes.append(table_name)
        return missing


class ImportOperationsInterruptAndNoteTests(unittest.TestCase):
    def test_an_interrupt_while_inserting_a_row_propagates_without_an_error_log(self):
        for label, remapped in (
            (
                "bid table",
                RawBidData(
                    bid_row={"UID": "5"},
                    bid_tables={"BidAreas": [{"UID": "30", "BidUID": "5"}]},
                ),
            ),
            (
                "page table",
                RawBidData(
                    bid_row={"UID": "5"},
                    page_tables={"BidTakeoffs": [{"UID": "40", "BidPageUID": "20"}]},
                ),
            ),
        ):
            with self.subTest(label):
                connection = sqlite3.connect(":memory:")
                _import_export_support__create_import_schema(connection)
                connection.execute(
                    "CREATE TABLE BidTakeoffs (UID INTEGER, BidPageUID INTEGER)"
                )
                writer = _import_export_support__SqliteMdbWriter(connection)
                wrapped = _InterruptingInsertConnection(connection)
                with (
                    self.assertNoLogs("test", level="ERROR"),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    writer._write_to_db(wrapped, remapped)
                self.assertEqual(wrapped.inserts, 2)

    def test_a_missing_master_table_is_noted_by_the_loaders(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE Employees")
        writer = _import_export_support__SqliteMdbWriter(connection)
        schema = _NotingSchema(connection)
        writer._schema_ref = schema
        wrapped = _RecordingConnection(connection)
        self.assertEqual(
            writer._load_existing_uid_candidates_by_column(wrapped, "Missing", "Name"),
            {},
        )
        self.assertEqual(
            writer._load_existing_employee_uid_candidates_by_key(wrapped), {}
        )
        self.assertEqual(schema.notes, ["Missing", "Employees"])
        self.assertEqual(wrapped.statements, [])

    def test_without_a_target_project_the_remapped_bid_row_carries_none(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        for target in (None, ""):
            with self.subTest(target=target):
                remapped = RawBidData(
                    bid_row={"UID": "5", "BidProjectUID": "99"},
                )
                self.assertIs(
                    writer.import_ost_data(
                        "target.mdb",
                        RawBidData(bid_row={"UID": "1"}),
                        lambda *_arguments, remapped=remapped: remapped,
                        target,
                    ),
                    True,
                )
                self.assertIsNone(remapped.bid_row["BidProjectUID"])
                connection.execute("DELETE FROM Bids")


class ImportOperationsMasterIdentityEdgeTests(unittest.TestCase):
    """Same-source duplicates, case variants and caller-row hygiene of the resolvers."""

    _ACCESS_LEVELS_SCHEMA = (
        "DROP TABLE AccessLevels",
        "CREATE TABLE AccessLevels (UID INTEGER PRIMARY KEY, Description TEXT)",
    )

    def _writer(self, *statements):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        for statement in statements:
            connection.execute(statement)
        return connection, _import_export_support__SqliteMdbWriter(connection)

    def _resolvers(self):
        return {
            "CdnTypes": lambda w, c, raw: w._resolve_cdn_types(c, raw, 100)[0],
            "JobStatuses": lambda w, c, raw: w._resolve_job_statuses(c, raw, 100)[0],
            "AccessLevels": lambda w, c, raw: w._resolve_access_levels(c, raw),
            "PayClasses": lambda w, c, raw: w._resolve_pay_classes(c, raw),
            "Employees": lambda w, c, raw: w._resolve_employees(c, raw, {}, {}),
        }

    def test_repeated_rows_with_the_same_source_uid_are_stored_once(self):
        cases = (
            (
                "CdnTypes",
                (),
                {"UID": "90", "Name": "X", "ExpandState": "0"},
                {"90": "101"},
                "SELECT UID, Name, ExpandState FROM CdnTypes",
                [(101, "X", 0)],
            ),
            (
                "JobStatuses",
                (),
                {"UID": "90", "Name": "X", "Locked": "0", "Sequence": "1"},
                {"90": "101"},
                "SELECT UID, Name, Locked, Sequence FROM JobStatuses",
                [(101, "X", 0, 1)],
            ),
            (
                "AccessLevels",
                self._ACCESS_LEVELS_SCHEMA,
                {"UID": "90", "Description": "X"},
                {"90": "1"},
                "SELECT UID, Description FROM AccessLevels",
                [(1, "X")],
            ),
            (
                "PayClasses",
                (),
                {"UID": "90", "Name": "X"},
                {"90": "1"},
                "SELECT UID, Name FROM PayClasses",
                [(1, "X")],
            ),
            (
                "Employees",
                (),
                {"UID": "90", "EmployeeNo": "E1", "FirstName": "a"},
                {"90": "1"},
                "SELECT UID, EmployeeNo, FirstName FROM Employees",
                [(1, "E1", "a")],
            ),
        )
        for table, setup, row, expected_map, select, expected_rows in cases:
            with self.subTest(table=table):
                connection, writer = self._writer(*setup)
                raw_data = RawBidData(
                    bid_row={"UID": "1"},
                    global_tables={table: [dict(row), dict(row)]},
                )
                result = self._resolvers()[table](
                    writer,
                    _import_export_support__SqliteConnection(connection),
                    raw_data,
                )
                self.assertEqual(result, expected_map)
                self.assertEqual(connection.execute(select).fetchall(), expected_rows)

    def test_names_that_differ_only_in_case_or_spacing_are_distinct_outside_cdn_types(
        self,
    ):
        cases = (
            (
                "JobStatuses",
                (),
                lambda name, uid: {
                    "UID": uid,
                    "Name": name,
                    "Locked": "0",
                    "Sequence": "1",
                },
                "SELECT UID, Name FROM JobStatuses ORDER BY UID",
                {"1": "101", "2": "102", "3": "103"},
            ),
            (
                "PayClasses",
                (),
                lambda name, uid: {"UID": uid, "Name": name},
                "SELECT UID, Name FROM PayClasses ORDER BY UID",
                {"1": "1", "2": "2", "3": "3"},
            ),
            (
                "AccessLevels",
                self._ACCESS_LEVELS_SCHEMA,
                lambda name, uid: {"UID": uid, "Description": name},
                "SELECT UID, Description FROM AccessLevels ORDER BY UID",
                {"1": "1", "2": "2", "3": "3"},
            ),
        )
        for table, setup, make_row, select, expected_map in cases:
            with self.subTest(table=table):
                connection, writer = self._writer(*setup)
                raw_data = RawBidData(
                    bid_row={"UID": "1"},
                    global_tables={
                        table: [
                            make_row("Open", "1"),
                            make_row("open", "2"),
                            make_row(" Open ", "3"),
                        ]
                    },
                )
                result = self._resolvers()[table](
                    writer,
                    _import_export_support__SqliteConnection(connection),
                    raw_data,
                )
                self.assertEqual(result, expected_map)
                stored = connection.execute(select).fetchall()
                self.assertEqual(
                    [name for _uid, name in stored], ["Open", "open", " Open "]
                )

    def test_an_existing_name_is_matched_exactly_outside_cdn_types_characterisation(
        self,
    ):
        # Characterisation: only the condition-type name contract folds case and
        # trims; the other master tables match their text exactly.
        connection, writer = self._writer(
            "INSERT INTO PayClasses VALUES (20, 'Regular')"
        )
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "PayClasses": [
                    {"UID": "1", "Name": "Regular"},
                    {"UID": "2", "Name": "regular"},
                ]
            },
        )
        self.assertEqual(
            writer._resolve_pay_classes(
                _import_export_support__SqliteConnection(connection), raw_data
            ),
            {"1": "20", "2": "21"},
        )

    def test_an_incoming_empty_identity_never_reuses_an_existing_empty_row(self):
        for table, column, setup, resolve in (
            (
                "PayClasses",
                "Name",
                (),
                lambda w, c, raw: w._resolve_pay_classes(c, raw),
            ),
            (
                "AccessLevels",
                "Description",
                self._ACCESS_LEVELS_SCHEMA,
                lambda w, c, raw: w._resolve_access_levels(c, raw),
            ),
        ):
            with self.subTest(table=table):
                connection, writer = self._writer(*setup)
                connection.execute(_INSERT_2_SQL.format(table=table, column=column))
                raw_data = RawBidData(
                    bid_row={"UID": "1"},
                    global_tables={table: [{"UID": "90", column: ""}]},
                )
                self.assertEqual(
                    resolve(
                        writer,
                        _import_export_support__SqliteConnection(connection),
                        raw_data,
                    ),
                    {"90": "16"},
                )
                self.assertEqual(
                    connection.execute(_SELECT_4_SQL.format(table=table)).fetchall(),
                    [(15,), (16,)],
                )

    def test_the_resolvers_leave_the_callers_incoming_rows_untouched(self):

        connection, writer = self._writer(*self._ACCESS_LEVELS_SCHEMA)
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={
                "AccessLevels": [{"UID": "90", "Description": "Full"}],
                "PayClasses": [{"UID": "91", "Name": "Reg"}],
                "Employees": [{"UID": "92", "EmployeeNo": "E1", "PayClassUID": "91"}],
                "CdnTypes": [{"UID": "93", "Name": "C", "ExpandState": "0"}],
                "JobStatuses": [
                    {"UID": "94", "Name": "J", "Locked": "0", "Sequence": "1"}
                ],
            },
        )
        before = copy.deepcopy(raw_data.global_tables)
        wrapped = _import_export_support__SqliteConnection(connection)
        writer._resolve_cdn_types(wrapped, raw_data, 100)
        writer._resolve_job_statuses(wrapped, raw_data, 100)
        access_levels = writer._resolve_access_levels(wrapped, raw_data)
        pay_classes = writer._resolve_pay_classes(wrapped, raw_data)
        writer._resolve_employees(wrapped, raw_data, pay_classes, access_levels)
        self.assertEqual(raw_data.global_tables, before)

    def test_employee_identity_keys_fold_case_with_casefold_not_lower(self):
        key = _import_export_support__SqliteMdbWriter(
            sqlite3.connect(":memory:")
        )._employee_identity_key
        for row_a, row_b, expected in (
            ({"EmployeeNo": "STRASSE"}, {"EmployeeNo": "Straße"}, "no:strasse"),
            ({"FirstName": "STRASSE"}, {"FirstName": "Straße"}, "name:strasse||"),
            ({"LastName": "STRASSE"}, {"LastName": "Straße"}, "name:|strasse|"),
            ({"EMail": "STRASSE"}, {"EMail": "Straße"}, "name:||strasse"),
        ):
            with self.subTest(row=row_b):
                self.assertEqual(key(row_a), expected)
                self.assertEqual(key(row_b), expected)

    def test_an_existing_employee_is_matched_through_the_folded_number(self):
        connection, writer = self._writer(
            "INSERT INTO Employees (UID, EmployeeNo) VALUES (7, 'Straße')"
        )
        raw_data = RawBidData(
            bid_row={"UID": "1"},
            global_tables={"Employees": [{"UID": "90", "EmployeeNo": "STRASSE"}]},
        )
        self.assertEqual(
            writer._resolve_employees(
                _import_export_support__SqliteConnection(connection), raw_data, {}, {}
            ),
            {"90": "7"},
        )


class ImportOperationsConversionInterruptTests(unittest.TestCase):
    """Only ValueError/TypeError read as NULL; interrupts and overflow propagate."""

    def setUp(self):
        self.convert = _import_export_support__SqliteMdbWriter(
            sqlite3.connect(":memory:")
        )._convert_access_value

    @staticmethod
    def _raiser(exception):
        def raise_it(*_arguments, **_options):
            raise exception

        return raise_it

    def test_an_interrupt_while_converting_a_datetime_propagates(self):
        for interrupt in (KeyboardInterrupt(), SystemExit(3)):
            with self.subTest(interrupt=type(interrupt).__name__):
                fake_module = SimpleNamespace(datetime=self._raiser(interrupt))
                with (
                    patch.object(ost_text_values_module, "dt", fake_module),
                    self.assertRaises(type(interrupt)),
                ):
                    self.convert("2024 3 9 14 5 7", "datetime")

    def test_an_interrupt_while_converting_a_number_propagates(self):
        for value, replaced in (("12", "int"), ("1.5", "float")):
            with (
                self.subTest(value=value),
                patch.object(
                    import_operations_module,
                    replaced,
                    self._raiser(KeyboardInterrupt()),
                    create=True,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                self.convert(value, "integer")

    def test_a_datetime_text_beyond_the_c_int_range_reads_as_null(self):
        for value in (
            "99999999999999999999 1 1 0 0 0",
            "2024 99999999999999999999 1 0 0 0",
            "2024 1 1 0 0 -99999999999999999999",
        ):
            with self.subTest(value=value):
                self.assertIsNone(self.convert(value, "datetime"))
        self.assertEqual(
            self.convert("2024 3 9 14 5 7", "datetime"),
            dt.datetime(2024, 3, 9, 14, 5, 7),
        )


class ImportOperationsUidFloorReferenceTests(unittest.TestCase):
    def test_a_second_uid_column_of_the_same_child_table_is_scanned_too(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        connection.execute("INSERT INTO Bids VALUES (1)")
        connection.execute(
            "CREATE TABLE BidAreas (UID INTEGER, BidUID INTEGER, ParentUID INTEGER)"
        )
        connection.execute("INSERT INTO BidAreas VALUES (2, 3, 900)")
        relationships = [
            RawBidRelationship("BidAreas", "BidUID", "Bids", "UID"),
            RawBidRelationship("BidAreas", "ParentUID", "BidAreas", "UID"),
        ]
        wrapped = _RecordingConnection(connection)
        writer = _import_export_support__SqliteMdbWriter(connection)
        with patch.object(import_operations_module, "BID_RELATIONSHIPS", relationships):
            floor = writer._get_max_uid(wrapped)
        self.assertEqual(floor, 900)
        self.assertEqual(
            [s for s in wrapped.statements if "MAX([" in s],
            [
                "SELECT MAX([BidUID]) FROM [BidAreas]",
                "SELECT MAX([ParentUID]) FROM [BidAreas]",
            ],
        )

    def test_missing_child_tables_of_the_floor_scan_are_noted(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Bids (UID INTEGER)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        schema = _NotingSchema(connection)
        writer._schema_ref = schema
        self.assertEqual(writer._get_max_uid(_RecordingConnection(connection)), 0)
        self.assertIn("BidNotes", schema.notes)
        self.assertNotIn("Bids", schema.notes)


class ImportOperationsNonTextNumberTests(unittest.TestCase):
    def test_a_non_text_value_in_a_numeric_column_reads_as_null_characterisation(self):
        # Characterisation: values are text by contract; a stray number or flag in a
        # numeric column does not fail the import, it is stored as NULL.
        convert = _import_export_support__SqliteMdbWriter(
            sqlite3.connect(":memory:")
        )._convert_access_value
        for value in (5, 1.5, True):
            with self.subTest(value=value):
                self.assertIsNone(convert(value, "integer"))


class ImportOperationsExistingEmployeeValueTests(unittest.TestCase):
    def test_an_existing_numeric_zero_employee_number_still_forms_a_key(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE Employees")
        connection.execute("CREATE TABLE Employees (UID INTEGER, EmployeeNo)")
        connection.execute("INSERT INTO Employees (UID, EmployeeNo) VALUES (7, 0)")
        writer = _import_export_support__SqliteMdbWriter(connection)
        self.assertEqual(
            writer._load_existing_employee_uid_candidates_by_key(
                _import_export_support__SqliteConnection(connection)
            ),
            {"no:0": ["7"]},
        )


class ImportOperationsRowOrderTests(unittest.TestCase):
    """Rows of one table are written in the given order (parents before children)."""

    def _database(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        connection.execute("DROP TABLE BidAreas")
        connection.execute(
            "CREATE TABLE BidAreas (UID INTEGER PRIMARY KEY, BidUID INTEGER, "
            "ParentUID INTEGER REFERENCES BidAreas (UID))"
        )
        connection.execute(
            "CREATE TABLE BidTakeoffs (UID INTEGER PRIMARY KEY, "
            "ParentUID INTEGER REFERENCES BidTakeoffs (UID))"
        )
        connection.commit()
        connection.execute("PRAGMA foreign_keys = ON")
        return connection, _import_export_support__SqliteMdbWriter(connection)

    def _inserts(self, connection, remapped, table):
        statements = []
        connection.set_trace_callback(statements.append)
        _import_export_support__SqliteMdbWriter(connection)._write_to_db(
            _import_export_support__SqliteConnection(connection), remapped
        )
        connection.set_trace_callback(None)
        return [s for s in statements if s.startswith(f"INSERT INTO [{table}]")]

    def test_bid_table_rows_are_inserted_parent_before_child(self):
        connection, _writer = self._database()
        remapped = RawBidData(
            bid_row={"UID": "5"},
            bid_tables={
                "BidAreas": [
                    {"UID": "30", "BidUID": "5", "ParentUID": "NULL"},
                    {"UID": "31", "BidUID": "5", "ParentUID": "30"},
                ]
            },
        )
        self.assertEqual(
            self._inserts(connection, remapped, "BidAreas"),
            [
                (
                    "INSERT INTO [BidAreas] ([UID], [BidUID], [ParentUID]) "
                    "VALUES (30, 5, NULL)"
                ),
                (
                    "INSERT INTO [BidAreas] ([UID], [BidUID], [ParentUID]) "
                    "VALUES (31, 5, 30)"
                ),
            ],
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, ParentUID FROM BidAreas ORDER BY UID"
            ).fetchall(),
            [(30, None), (31, 30)],
        )

    def test_page_table_rows_are_inserted_parent_before_child(self):
        connection, _writer = self._database()
        remapped = RawBidData(
            bid_row={"UID": "5"},
            page_tables={
                "BidTakeoffs": [
                    {"UID": "40", "ParentUID": "NULL"},
                    {"UID": "41", "ParentUID": "40"},
                ]
            },
        )
        self.assertEqual(
            self._inserts(connection, remapped, "BidTakeoffs"),
            [
                "INSERT INTO [BidTakeoffs] ([UID], [ParentUID]) VALUES (40, NULL)",
                "INSERT INTO [BidTakeoffs] ([UID], [ParentUID]) VALUES (41, 40)",
            ],
        )
        self.assertEqual(
            connection.execute(
                "SELECT UID, ParentUID FROM BidTakeoffs ORDER BY UID"
            ).fetchall(),
            [(40, None), (41, 40)],
        )
