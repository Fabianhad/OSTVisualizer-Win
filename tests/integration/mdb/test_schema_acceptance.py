import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.connection_manager import MdbConnectionManager
from ost_visualizer.infrastructure.mdb.database_creator import (
    DatabaseCreator,
)
from ost_visualizer.infrastructure.mdb.mdb_reader import MdbReader
from ost_visualizer.infrastructure.mdb.mdb_writer import MdbWriter
from ost_visualizer.infrastructure.persistence.repositories.file_project_repository import (
    FileProjectRepository,
    MdbFileParser,
)
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.helpers.mdb.schema_support import (
    _KEY_TABLES as _schema_support__KEY_TABLES,
    _column_names as _schema_support__column_names,
    _connect_mdb as _schema_support__connect_mdb,
    _dao_created_schema_snapshot as _schema_support__dao_created_schema_snapshot,
    _extract_mdb_metadata as _schema_support__extract_mdb_metadata,
    _fetch_dicts as _schema_support__fetch_dicts,
    _load_reference_schema_fixture as _schema_support__load_reference_schema_fixture,
    _primary_index_columns as _schema_support__primary_index_columns,
    _relationship_targets as _schema_support__relationship_targets,
    _seed_minimal_bid as _schema_support__seed_minimal_bid,
    _unique_index_columns as _schema_support__unique_index_columns,
)
from tests.integration.ai_takeoff.access_app_support import in_access_child
from tests.paths import REPO_ROOT

_OWNED_ROW_SQL = "SELECT {columns_sql} FROM {table} WHERE [BidUID]=?"
_ASSERT_OWNED_SQL = "SELECT [BidUID] FROM {table} WHERE [UID]=?"
_ASSERT_ANCILLARY_GRAPH_SELECT_SQL = "SELECT COUNT(*) FROM {table} WHERE [BidUID]=?"
_ASSERT_ANCILLARY_GRAPH_SELECT_2_SQL = "SELECT [GUID] FROM {table} WHERE {key}=?"


_DUPLICATE_GRAPH_SOURCE_STATEMENTS = (
    (
        (
            "INSERT INTO [Bids] "
            "([UID], [BidNo], [JobName], [GUID], [CreateDateTime]) "
            "VALUES (100, 1, 'Source', '{SOURCE-BID}', ?)"
        ),
        datetime(2000, 1, 1),
    ),
    (
        (
            "INSERT INTO [BidPages] ([UID], [BidUID], [Name], [GUID]) "
            "VALUES (200, 100, 'Page', '{SOURCE-PAGE}')"
        ),
    ),
    (
        (
            "UPDATE [Bids] SET [CoverSheetSelItemType]=1, "
            "[CoverSheetSelItemUID]=200 WHERE [UID]=100"
        ),
    ),
    (
        (
            "INSERT INTO [BidSettings] "
            "([UID], [BidUID], [BidPageSelectedUID]) "
            "VALUES (201, 100, 200)"
        ),
    ),
    (
        (
            "INSERT INTO [BidConditions] ([UID], [BidUID], [Name], [GUID]) "
            "VALUES (300, 100, 'Condition', '{SOURCE-CONDITION}')"
        ),
    ),
    (
        (
            "INSERT INTO [BidTakeoffs] "
            "([UID], [BidUID], [BidConditionUID], [BidPageUID], [ParentUID]) "
            "VALUES (400, 100, 300, 200, NULL)"
        ),
    ),
    (
        (
            "INSERT INTO [BidTakeoffs] "
            "([UID], [BidUID], [BidConditionUID], [BidPageUID], [ParentUID]) "
            "VALUES (401, 100, 300, 200, 400)"
        ),
    ),
    (
        (
            "INSERT INTO [BidDimensions] "
            "([UID], [BidUID], [BidPageUID], [BidTakeoffFromUID], "
            "[BidTakeoffToUID]) VALUES (500, 100, 200, 400, 401)"
        ),
    ),
    (
        (
            "INSERT INTO [BidComments] "
            "([UID], [BidUID], [BidPageUID], [ParentCommentUID]) "
            "VALUES (600, 100, 200, NULL)"
        ),
    ),
    (
        (
            "INSERT INTO [BidComments] "
            "([UID], [BidUID], [BidPageUID], [ParentCommentUID]) "
            "VALUES (601, 100, 200, 600)"
        ),
    ),
    (
        (
            "INSERT INTO [BidAreas] ([UID], [BidUID], [Name], [GUID]) "
            "VALUES (700, 100, 'Area', '{SOURCE-AREA}')"
        ),
    ),
    (
        (
            "INSERT INTO [BidTypAreas] ([UID], [BidUID], [Name]) "
            "VALUES (800, 100, 'Typical Area')"
        ),
    ),
    (
        (
            "INSERT INTO [BidTypAreaCounts] "
            "([UID], [BidAreaUID], [BidTypAreaUID], [Count]) "
            "VALUES (900, 700, 800, 3)"
        ),
    ),
    (
        (
            "INSERT INTO [BidLaborCostCodes] "
            "([UID], [BidUID], [GUID]) VALUES (1000, 100, '{SOURCE-COST}')"
        ),
    ),
    (
        (
            "INSERT INTO [BidLaborActivity] "
            "([UID], [BidUID], [BidConditionUID], [BidLaborCostCodeUID]) "
            "VALUES (1100, 100, 300, 1000)"
        ),
    ),
    (
        (
            "INSERT INTO [BidTakeoffTotals] "
            "([UID], [BidUID], [BidPageUID], [BidAreaUID], "
            "[BidTypAreaUID], [BidConditionUID]) "
            "VALUES (1200, 100, 200, 700, 800, 300)"
        ),
    ),
    (
        (
            "INSERT INTO [BidLaborCostCodeTotals] "
            "([UID], [BidUID], [BidPageUID], [BidAreaUID], "
            "[BidLaborCostCodeUID]) VALUES (1300, 100, 200, 700, 1000)"
        ),
    ),
    (
        (
            "INSERT INTO [BidTypGroupViews] "
            "([UID], [BidUID], [BidConditionUID], [BidPageUID]) "
            "VALUES (1400, 100, 300, 200)"
        ),
    ),
    (
        (
            "INSERT INTO [AffectDPCTypGroupViews] "
            "([UID], [BidUID], [BidTypGroupViewUID]) "
            "VALUES (1500, 100, 1400)"
        ),
    ),
    (
        (
            "INSERT INTO [BidTypicalGroupTotals] "
            "([UID], [BidUID], [BidPageUID], [BidAreaUID], "
            "[BidConditionUID]) VALUES (1600, 100, 200, 700, 300)"
        ),
    ),
    ("INSERT INTO [Boost] ([UID], [BidUID], [BidPageUID]) VALUES (1700, 100, 200)",),
    (
        (
            "INSERT INTO [DPCCalcFilter] ([UID], [BidUID], [BidPageUID]) "
            "VALUES (1800, 100, 200)"
        ),
    ),
    (
        (
            "INSERT INTO [Employees] ([UID], [FirstName], [LastName]) "
            "VALUES (1900, 'Assigned', 'Employee')"
        ),
    ),
    (
        (
            "INSERT INTO [BidEmployees] "
            "([UID], [BidUID], [EmployeeUID], [GUID]) "
            "VALUES (1910, 100, 1900, '{SOURCE-ASSIGNMENT}')"
        ),
    ),
    ("INSERT INTO [BidTransactionsHistory] ([UID], [BidUID]) VALUES (1950, 100)",),
    ("INSERT INTO [STSTransactionHistory] ([UID], [BidUID]) VALUES (1960, 100)",),
)


def _seed_duplicate_graph_source(db_path):
    connection = _schema_support__connect_mdb(db_path)
    cursor = connection.cursor()
    try:
        for statement, *params in _DUPLICATE_GRAPH_SOURCE_STATEMENTS:
            cursor.execute(statement, *params)
        connection.commit()
    finally:
        cursor.close()
        connection.close()


def _duplicate_bid_with_new_writer(db_path, bid_uid):
    writer = MdbWriter()
    try:
        return writer.duplicate_bid(str(db_path), bid_uid)
    finally:
        writer._conn_manager.close()


class SchemaAcceptanceCompatibilityTests(unittest.TestCase):
    @skips.requires_access
    @in_access_child
    def test_routed_writer_duplicates_app_created_access_bid(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            db_path = Path(temp_dir) / "routed_duplicate.mdb"
            self.assertTrue(DatabaseCreator().create_database(db_path, "Duplicate"))
            connection = _schema_support__connect_mdb(db_path)
            cursor = connection.cursor()
            try:
                ids = _schema_support__seed_minimal_bid(cursor)
                connection.commit()
            finally:
                cursor.close()
                connection.close()
            connection_manager = MdbConnectionManager()
            repository = FileProjectRepository(
                MdbFileParser(parser=MdbReader(conn_manager=connection_manager))
            )
            writer = DatabaseProjectWriter(
                connection_manager,
                DatabaseDescriptorRegistry(),
                object(),
                object(),
            )
            try:
                self.assertTrue(repository.load_file(str(db_path)).success)
                read_connection = next(iter(connection_manager._read_conns.values()))
                duplicate_uid = writer.duplicate_bid(str(db_path), str(ids["bid_uid"]))
                self.assertEqual(connection_manager._active_leases, {})
                write_connection = next(iter(connection_manager._write_conns.values()))
                reload_result = repository.reload_database(
                    str(db_path), close_connections=False
                )
                self.assertTrue(reload_result.success)
                self.assertIs(
                    next(iter(connection_manager._read_conns.values())),
                    read_connection,
                )
                self.assertIs(
                    next(iter(connection_manager._write_conns.values())),
                    write_connection,
                )
                duplicated_bid_uids = {
                    bid.uid
                    for project in reload_result.parsed_hierarchy.bid_projects.values()
                    for bid in project.bids
                } | {bid.uid for bid in reload_result.parsed_hierarchy.orphan_bids}
                self.assertIn(str(duplicate_uid), duplicated_bid_uids)
                explicit_reload = repository.reload_database(
                    str(db_path), close_connections=True
                )
                self.assertTrue(explicit_reload.success)
                self.assertIsNot(
                    next(iter(connection_manager._read_conns.values())),
                    read_connection,
                )
                self.assertEqual(connection_manager._write_conns, {})
            finally:
                connection_manager.close()
            self.assertIsNotNone(duplicate_uid)
            connection = _schema_support__connect_mdb(db_path)
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "SELECT COUNT(*) FROM [Bids] WHERE [UID] IN (?, ?)",
                    ids["bid_uid"],
                    int(duplicate_uid),
                )
                self.assertEqual(cursor.fetchone()[0], 2)
            finally:
                cursor.close()
                connection.close()

    @skips.requires_access
    def _run_duplicate_bid_round_trip_reference_graph(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            db_path = Path(temp_dir) / "duplicate_graph.mdb"
            self.assertTrue(DatabaseCreator().create_database(db_path, "Duplicate"))
            _seed_duplicate_graph_source(db_path)
            duplicate_uid = _duplicate_bid_with_new_writer(db_path, "100")
            self.assertIsNotNone(duplicate_uid)
            connection = _schema_support__connect_mdb(db_path)
            cursor = connection.cursor()
            try:
                self._assert_duplicate_hierarchy_relinked(cursor, duplicate_uid)
                duplicate_guids = self._assert_ancillary_graph(
                    cursor,
                    duplicate_uid,
                    {
                        "{SOURCE-BID}",
                        "{SOURCE-PAGE}",
                        "{SOURCE-CONDITION}",
                        "{SOURCE-AREA}",
                        "{SOURCE-COST}",
                        "{SOURCE-ASSIGNMENT}",
                    },
                )
                cursor.execute(
                    "SELECT [UID] FROM [BidPages] WHERE [BidUID]=?",
                    int(duplicate_uid),
                )
                duplicate_page_uid = str(cursor.fetchone()[0])
                cursor.execute(
                    "SELECT [UID] FROM [BidConditions] WHERE [BidUID]=?",
                    int(duplicate_uid),
                )
                duplicate_condition_uid = str(cursor.fetchone()[0])
            finally:
                connection.commit()
                cursor.close()
                connection.close()
            second_duplicate_uid = _duplicate_bid_with_new_writer(
                db_path, duplicate_uid
            )
            self.assertIsNotNone(second_duplicate_uid)
            self._assert_ancillary_graph_in_file(
                db_path, second_duplicate_uid, duplicate_guids
            )
            cleanup_writer = MdbWriter()
            try:
                self.assertTrue(cleanup_writer.delete_pages(str(db_path), ["200"]))
                self.assertTrue(
                    cleanup_writer.delete_pages(str(db_path), [duplicate_page_uid])
                )
                self.assertTrue(
                    cleanup_writer.delete_conditions(str(db_path), "100", ["300"])
                )
                self.assertTrue(
                    cleanup_writer.delete_conditions(
                        str(db_path), duplicate_uid, [duplicate_condition_uid]
                    )
                )
            finally:
                cleanup_writer._conn_manager.close()
            self._assert_ancillary_graph_in_file(
                db_path, second_duplicate_uid, duplicate_guids
            )
            reader = MdbReader()
            try:
                conditions = reader.get_bid_data(str(db_path), second_duplicate_uid)[0]
            finally:
                reader.close_connection()
            self.assertEqual(len(conditions), 1)
            self.assertIsNone(next(iter(conditions.values())).layer_uid)

    def _assert_ancillary_graph_in_file(self, db_path, owner_uid, forbidden_guids):
        connection = _schema_support__connect_mdb(db_path)
        cursor = connection.cursor()
        try:
            self._assert_ancillary_graph(cursor, owner_uid, forbidden_guids)
        finally:
            cursor.close()
            connection.close()

    def _assert_duplicate_hierarchy_relinked(self, cursor, duplicate_uid):
        cursor.execute("UPDATE [BidTakeoffs] SET [ParentUID]=NULL WHERE [UID]=401")
        cursor.execute("DELETE FROM [BidDimensions] WHERE [UID]=500")
        cursor.execute("DELETE FROM [BidComments] WHERE [UID]=601")
        cursor.execute("UPDATE [BidTypAreaCounts] SET [Count]=9 WHERE [UID]=900")
        takeoffs = _schema_support__fetch_dicts(
            cursor,
            "SELECT [UID], [ParentUID] FROM [BidTakeoffs] "
            "WHERE [BidUID]=? ORDER BY [UID]",
            int(duplicate_uid),
        )
        self.assertEqual(len(takeoffs), 2)
        parent_uid = takeoffs[0]["UID"]
        child_uid = takeoffs[1]["UID"]
        self.assertEqual(takeoffs[1]["ParentUID"], parent_uid)
        self.assertNotIn(parent_uid, {400, 401})
        dimensions = _schema_support__fetch_dicts(
            cursor,
            "SELECT [BidTakeoffFromUID], [BidTakeoffToUID] "
            "FROM [BidDimensions] WHERE [BidUID]=?",
            int(duplicate_uid),
        )
        self.assertEqual(
            dimensions,
            [
                {
                    "BidTakeoffFromUID": parent_uid,
                    "BidTakeoffToUID": child_uid,
                }
            ],
        )
        comments = _schema_support__fetch_dicts(
            cursor,
            "SELECT [UID], [ParentCommentUID] FROM [BidComments] "
            "WHERE [BidUID]=? ORDER BY [UID]",
            int(duplicate_uid),
        )
        self.assertEqual(len(comments), 2)
        self.assertEqual(comments[1]["ParentCommentUID"], comments[0]["UID"])
        self.assertNotEqual(comments[0]["UID"], 600)
        counts = _schema_support__fetch_dicts(
            cursor,
            "SELECT c.[BidAreaUID], c.[BidTypAreaUID], c.[Count] "
            "FROM ([BidTypAreaCounts] c INNER JOIN [BidAreas] a "
            "ON c.[BidAreaUID]=a.[UID]) INNER JOIN [BidTypAreas] t "
            "ON c.[BidTypAreaUID]=t.[UID] "
            "WHERE a.[BidUID]=? AND t.[BidUID]=?",
            int(duplicate_uid),
            int(duplicate_uid),
        )
        self.assertEqual(len(counts), 1)
        self.assertEqual(counts[0]["Count"], 3)
        self.assertNotEqual(counts[0]["BidAreaUID"], 700)
        self.assertNotEqual(counts[0]["BidTypAreaUID"], 800)

    def _owned_row(self, cursor, owner, table, columns):
        rows = _schema_support__fetch_dicts(
            cursor,
            _OWNED_ROW_SQL.format(
                columns_sql=", ".join(f"[{column}]" for column in columns),
                table=bracketed(table),
            ),
            owner,
        )
        self.assertEqual(len(rows), 1, table)
        return rows[0]

    def _assert_owned(self, cursor, owner, table, uid):
        cursor.execute(_ASSERT_OWNED_SQL.format(table=bracketed(table)), int(uid))
        row = cursor.fetchone()
        self.assertIsNotNone(row, table)
        self.assertEqual(int(row[0]), owner, table)

    def _assert_ancillary_graph(self, cursor, owner_uid, forbidden_guids):
        owner = int(owner_uid)
        self._assert_owned_ancillary_references(cursor, owner)
        return self._assert_distinct_ancillary_guids(cursor, owner, forbidden_guids)

    def _assert_owned_ancillary_references(self, cursor, owner):
        def owned_row(table, columns):
            return self._owned_row(cursor, owner, table, columns)

        def assert_owned(table, uid):
            self._assert_owned(cursor, owner, table, uid)

        cursor.execute(
            "SELECT [CoverSheetSelItemType], [CoverSheetSelItemUID] "
            ", [CreateDateTime] FROM [Bids] WHERE [UID]=?",
            owner,
        )
        cover_selection = cursor.fetchone()
        self.assertEqual(int(cover_selection[0]), 1)
        assert_owned("BidPages", cover_selection[1])
        self.assertNotEqual(cover_selection[2], datetime(2000, 1, 1))
        settings = owned_row("BidSettings", ("BidPageSelectedUID",))
        assert_owned("BidPages", settings["BidPageSelectedUID"])
        labor = owned_row(
            "BidLaborActivity",
            ("BidConditionUID", "BidLaborCostCodeUID"),
        )
        assert_owned("BidConditions", labor["BidConditionUID"])
        assert_owned("BidLaborCostCodes", labor["BidLaborCostCodeUID"])
        takeoff_total = owned_row(
            "BidTakeoffTotals",
            (
                "BidPageUID",
                "BidAreaUID",
                "BidTypAreaUID",
                "BidConditionUID",
            ),
        )
        assert_owned("BidPages", takeoff_total["BidPageUID"])
        assert_owned("BidAreas", takeoff_total["BidAreaUID"])
        assert_owned("BidTypAreas", takeoff_total["BidTypAreaUID"])
        assert_owned("BidConditions", takeoff_total["BidConditionUID"])
        labor_total = owned_row(
            "BidLaborCostCodeTotals",
            ("BidPageUID", "BidAreaUID", "BidLaborCostCodeUID"),
        )
        assert_owned("BidPages", labor_total["BidPageUID"])
        assert_owned("BidAreas", labor_total["BidAreaUID"])
        assert_owned("BidLaborCostCodes", labor_total["BidLaborCostCodeUID"])
        view = owned_row("BidTypGroupViews", ("UID", "BidPageUID", "BidConditionUID"))
        assert_owned("BidPages", view["BidPageUID"])
        assert_owned("BidConditions", view["BidConditionUID"])
        affected = owned_row("AffectDPCTypGroupViews", ("BidTypGroupViewUID",))
        self.assertEqual(affected["BidTypGroupViewUID"], view["UID"])
        typical_total = owned_row(
            "BidTypicalGroupTotals",
            ("BidPageUID", "BidAreaUID", "BidConditionUID"),
        )
        assert_owned("BidPages", typical_total["BidPageUID"])
        assert_owned("BidAreas", typical_total["BidAreaUID"])
        assert_owned("BidConditions", typical_total["BidConditionUID"])
        for table in ("Boost", "DPCCalcFilter"):
            row = owned_row(table, ("BidPageUID",))
            assert_owned("BidPages", row["BidPageUID"])

    def _assert_distinct_ancillary_guids(self, cursor, owner, forbidden_guids):
        assignment = self._owned_row(
            cursor, owner, "BidEmployees", ("EmployeeUID", "GUID")
        )
        self.assertEqual(assignment["EmployeeUID"], 1900)
        assignment_guid = str(assignment["GUID"] or "")
        self.assertTrue(assignment_guid)
        self.assertNotIn(assignment_guid, forbidden_guids)
        for table in ("BidTransactionsHistory", "STSTransactionHistory"):
            cursor.execute(
                _ASSERT_ANCILLARY_GRAPH_SELECT_SQL.format(table=bracketed(table)),
                owner,
            )
            self.assertEqual(int(cursor.fetchone()[0]), 0, table)
        guids = {}
        for table in (
            "Bids",
            "BidPages",
            "BidConditions",
            "BidAreas",
            "BidLaborCostCodes",
        ):
            key = "UID" if table == "Bids" else "BidUID"
            cursor.execute(
                _ASSERT_ANCILLARY_GRAPH_SELECT_2_SQL.format(
                    table=bracketed(table), key=bracketed(key)
                ),
                owner,
            )
            row = cursor.fetchone()
            self.assertIsNotNone(row, table)
            guid = str(row[0] or "")
            self.assertTrue(guid, table)
            self.assertNotIn(guid, forbidden_guids, table)
            guids[table] = guid
        guids["BidEmployees"] = assignment_guid
        self.assertEqual(len(set(guids.values())), len(guids))
        return set(guids.values())

    @skips.requires_access
    def test_zz_duplicate_bid_round_trip_owns_its_complete_reference_graph(self):
        code = (
            "from tests.integration.mdb.test_schema_acceptance import "
            "SchemaAcceptanceCompatibilityTests as Tests; "
            "Tests()._run_duplicate_bid_round_trip_reference_graph()"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
            env=isolated_child_environment(self),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @skips.requires_reference_mdb
    @skips.requires_access
    def test_real_mdb_key_schema_compatibility(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            copy = Path(temp_dir) / "reference.mdb"
            shutil.copy2(skips.reference_mdb_path(), copy)
            metadata = _schema_support__extract_mdb_metadata(copy)
        self.assertEqual(len(metadata["tables"]), 64)
        for table_name in _schema_support__KEY_TABLES:
            self.assertIn(table_name, metadata["key_tables"])
        page_settings = metadata["key_tables"]["BidPageSettings"]
        self.assertIn("UID", _schema_support__column_names(page_settings))
        self.assertIn(("UID",), _schema_support__primary_index_columns(page_settings))
        self.assertIn(("UID",), _schema_support__unique_index_columns(page_settings))
        self.assertNotIn(
            ("BidPageUID", "BidAreaSelected"),
            _schema_support__unique_index_columns(page_settings),
        )
        self.assertEqual(
            _schema_support__relationship_targets(page_settings),
            {
                (("BidAreaUID",), "BidAreas"),
                (("BidPageUID",), "BidPages"),
                (("BidTypAreaUID",), "BidTypAreas"),
            },
        )
        bid_pages = metadata["key_tables"]["BidPages"]
        bid_named_views = metadata["key_tables"]["BidNamedViews"]
        self.assertIn("ALState", _schema_support__column_names(bid_pages))
        self.assertTrue(
            {"Color", "Origin"}.issubset(_schema_support__column_names(bid_named_views))
        )
        employees = metadata["key_tables"]["Employees"]
        pay_classes = metadata["key_tables"]["PayClasses"]
        bid_employees = metadata["key_tables"]["BidEmployees"]
        bids = metadata["key_tables"]["Bids"]
        self.assertIn("EstimatorUID", _schema_support__column_names(bids))
        self.assertIn("PayClassUID", _schema_support__column_names(employees))
        self.assertEqual(
            _schema_support__primary_index_columns(pay_classes), {("UID",)}
        )
        self.assertIn(
            (("EmployeeUID",), "Employees"),
            _schema_support__relationship_targets(bid_employees),
        )

    @skips.requires_access
    def test_app_created_mdb_key_schema_compatibility(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            db_path = Path(temp_dir) / "app_created.mdb"
            self.assertTrue(DatabaseCreator().create_database(db_path, "Compat"))
            metadata = _schema_support__extract_mdb_metadata(db_path)
        self.assertEqual(len(metadata["tables"]), 64)
        page_settings = metadata["key_tables"]["BidPageSettings"]
        self.assertIn("UID", _schema_support__column_names(page_settings))
        self.assertEqual(
            _schema_support__primary_index_columns(page_settings), {("UID",)}
        )
        self.assertNotIn(
            ("BidPageUID", "BidAreaSelected"),
            _schema_support__unique_index_columns(page_settings),
        )
        bid_pages = metadata["key_tables"]["BidPages"]
        bid_named_views = metadata["key_tables"]["BidNamedViews"]
        self.assertIn("ALState", _schema_support__column_names(bid_pages))
        self.assertTrue(
            {"Color", "Origin"}.issubset(_schema_support__column_names(bid_named_views))
        )

    @skips.requires_access
    def test_app_created_mdb_cover_sheet_accepts_blank_optional_values_and_page(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            db_path = Path(temp_dir) / "cover_sheet.mdb"
            self.assertTrue(DatabaseCreator().create_database(db_path, "Cover Sheet"))
            connection = _schema_support__connect_mdb(db_path)
            cursor = connection.cursor()
            try:
                ids = _schema_support__seed_minimal_bid(cursor)
                cursor.execute(
                    "UPDATE [Bids] SET [JobStatusUID]=NULL, [EstimatorUID]=NULL, "
                    "[BidDate]=NULL, [BidNo]=NULL WHERE [UID]=?",
                    ids["bid_uid"],
                )
                connection.commit()
            finally:
                cursor.close()
                connection.close()
            writer = MdbWriter()
            try:
                self.assertTrue(
                    writer.save_cover_sheet(
                        str(db_path),
                        str(ids["bid_uid"]),
                        {
                            "job_status_uid": "",
                            "job_name": "Compatibility Bid",
                            "estimator_uid": "",
                            "bid_date": "",
                            "bid_no": "",
                            "measure_base": 0,
                            "pages": [
                                {
                                    "uid": None,
                                    "sequence": 3,
                                    "sheet_no": "3",
                                    "name": "",
                                    "width": 42.0,
                                    "height": 30.0,
                                    "scale_factor1": 0.25,
                                    "scale_factor2": 12.0,
                                    "show_mode": 0,
                                    "index": 1,
                                }
                            ],
                        },
                    )
                )
            finally:
                writer._conn_manager.close()
            connection = _schema_support__connect_mdb(db_path)
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "SELECT [JobStatusUID], [EstimatorUID], [BidDate], [BidNo] "
                    "FROM [Bids] WHERE [UID]=?",
                    ids["bid_uid"],
                )
                self.assertEqual(tuple(cursor.fetchone()), (None, None, None, None))
                cursor.execute(
                    "SELECT COUNT(*) FROM [BidPages] WHERE [BidUID]=?",
                    ids["bid_uid"],
                )
                self.assertEqual(cursor.fetchone()[0], 3)
            finally:
                cursor.close()
                connection.close()

    @skips.requires_access
    def test_app_created_mdb_matches_reference_dao_schema_metadata(self):
        fixture = _schema_support__load_reference_schema_fixture()
        fixture["uid_required_tables"] = sorted(fixture["uid_required_tables"])
        fixture["field_defaults"] = sorted(
            fixture["field_defaults"],
            key=lambda item: (item["table"], item["field"]),
        )
        fixture["explicit_indexes"] = sorted(
            fixture["explicit_indexes"],
            key=lambda item: (item["table"], item["name"], item["fields"]),
        )
        fixture["relationships"] = sorted(
            fixture["relationships"],
            key=lambda item: item["name"],
        )
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            db_path = Path(temp_dir) / "reference_shape.mdb"
            self.assertTrue(
                DatabaseCreator().create_database(db_path, "Reference Shape")
            )
            snapshot = _schema_support__dao_created_schema_snapshot(db_path)
        self.assertEqual(snapshot["table_count"], 64)
        self.assertEqual(snapshot["field_count"], 668)
        self.assertEqual(snapshot["index_count"], 278)
        self.assertEqual(snapshot["primary_index_count"], 64)
        self.assertEqual(snapshot["relationship_count"], 83)
        self.assertEqual(
            snapshot["uid_required_tables"],
            fixture["uid_required_tables"],
        )
        self.assertEqual(snapshot["field_defaults"], fixture["field_defaults"])
        self.assertEqual(
            snapshot["primary_index_definitions"],
            [
                {
                    "table": table_name,
                    "fields": ["UID"],
                    "unique": True,
                    "required": True,
                    "ignore_nulls": False,
                    "foreign": False,
                    "clustered": False,
                }
                for table_name in fixture["uid_required_tables"]
            ],
        )
        self.assertEqual(snapshot["explicit_indexes"], fixture["explicit_indexes"])
        self.assertEqual(snapshot["relationships"], fixture["relationships"])
        self.assertIn(
            {
                "name": "BidPlanrooms_BidUID1",
                "child_table": "BidPlanrooms",
                "child_column": "BidUID",
                "parent_table": "Bids",
                "parent_column": "UID",
            },
            snapshot["relationships"],
        )

    @skips.requires_access
    def test_page_area_and_employee_writes_work_on_supported_schema_versions(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            db_path = Path(temp_dir) / "app_created.mdb"
            self.assertTrue(DatabaseCreator().create_database(db_path, "Compat"))
            self._assert_page_area_writes(db_path)

    @skips.requires_reference_mdb
    @skips.requires_access
    def test_page_area_writes_work_on_a_copy_of_the_reference_database(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
            db_path = Path(temp_dir) / "reference.mdb"
            shutil.copy2(skips.reference_mdb_path(), db_path)
            self._assert_page_area_writes(db_path)

    def _assert_page_area_writes(self, db_path):
        connection = _schema_support__connect_mdb(db_path)
        cursor = connection.cursor()
        try:
            ids = _schema_support__seed_minimal_bid(cursor)
            connection.commit()
        finally:
            cursor.close()
            connection.close()

        def page_settings():
            reader_connection = _schema_support__connect_mdb(db_path)
            reader_cursor = reader_connection.cursor()
            try:
                return _schema_support__fetch_dicts(
                    reader_cursor,
                    "SELECT [UID], [BidAreaUID], [BidAreaSelected] "
                    "FROM [BidPageSettings] WHERE [BidPageUID]=?",
                    ids["page_uid"],
                )
            finally:
                reader_connection.rollback()
                reader_cursor.close()
                reader_connection.close()

        writer = MdbWriter()
        try:
            # Each save leaves exactly one selected row: first the
            # area, then the sibling area, then "unassigned" (area
            # NULL with selection value 1).
            for area_uid, expected_area, expected_selected in (
                (ids["area_uid"], ids["area_uid"], 2),
                (ids["area_uid"] + 1, ids["area_uid"] + 1, 2),
                (0, None, 1),
            ):
                self.assertTrue(
                    writer.save_page_area(
                        str(db_path),
                        str(ids["page_uid"]),
                        str(area_uid),
                    )
                )
                writer._conn_manager.close_database(str(db_path))
                rows = page_settings()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["BidAreaUID"], expected_area)
                self.assertEqual(rows[0]["BidAreaSelected"], expected_selected)
        finally:
            writer._conn_manager.close()
        self.assertGreater(rows[0]["UID"], ids["page_uid"])

    @skips.requires_access
    def test_zz_employee_estimator_export_import_round_trip_on_supported_schema_versions(
        self,
    ):
        self._assert_employee_estimator_round_trip("app", None)

    @skips.requires_reference_mdb
    @skips.requires_access
    def test_zz_employee_estimator_round_trip_on_a_copy_of_the_reference_database(
        self,
    ):
        self._assert_employee_estimator_round_trip(
            "reference", str(skips.reference_mdb_path())
        )

    def _assert_employee_estimator_round_trip(self, label, source_path_text):
        code = (
            "from tests.helpers.mdb.schema_support import "
            "_run_employee_estimator_round_trip_for_label as run; "
            f"run({label!r}, {source_path_text!r})"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
            env=isolated_child_environment(self),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
