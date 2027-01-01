import datetime as dt
import re
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pyodbc

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.collaboration_dtos import DatabaseMutationRequest
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseWriteError,
)
from ost_visualizer.application.services.project_operations_service import (
    bid_open_failure_message,
)
from ost_visualizer.application.use_cases.project.move_bids_use_case import (
    MoveBidsUseCase,
)
from ost_visualizer.application.use_cases.project.save_cover_sheet_use_case import (
    SaveCoverSheetUseCase,
)
from ost_visualizer.application.use_cases.project.update_bid_job_status_use_case import (
    UpdateBidJobStatusUseCase,
)
from ost_visualizer.application.utils.user_text import shared_user_sentence
from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.database.connection_wrapper import CursorLease
from ost_visualizer.infrastructure.database.reader_router import DatabaseProjectReader
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.infrastructure.mdb.connection_manager import MdbConnectionManager
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.raw_bid_integrity import BID_RELATIONSHIPS
from ost_visualizer.infrastructure.mdb.schema_compatibility import MdbReadError
from ost_visualizer.infrastructure.mdb.schema_contract import (
    PAGE_SECTIONS,
    RAW_BID_TABLES,
)
from ost_visualizer.infrastructure.persistence.repositories.file_project_repository import (
    FileProjectRepository,
    MdbFileParser,
)
from tests.application.services.test_project_write_service import _Harness
from tests.helpers import skips

_MASTER_TABLES = ("PayClasses", "AccessLevels", "Employees", "CdnTypes", "JobStatuses")
_TABLES_WITHOUT_A_BID = (*_MASTER_TABLES, "UserMasterConditions", "OCRProps")
_TABLES = tuple(
    dict.fromkeys((*_MASTER_TABLES, "Bids", *RAW_BID_TABLES, *PAGE_SECTIONS))
)
_SELECT_SQL = "SELECT * FROM {table}"
_INSERT_SQL = "INSERT INTO {table} ({columns}) VALUES ({marks})"
_DROP_SQL = "DROP TABLE {table}"
_LIST = "list of tables"
_CLOSE = "Close other programs that use the database and try again."


def _refused() -> pyodbc.Error:
    return pyodbc.Error("HY000", "[HY000] could not be read (injected)")


def _parents(table):
    return {
        relationship.child_column: relationship.parent_table
        for relationship in BID_RELATIONSHIPS
        if relationship.child_table == table
        and relationship.parent_table in _TABLES
        and relationship.parent_table != table
    }


def _value(table, column, kind, size, number):
    if column == "Position":
        text = "10;20;110;20;110;120;10;120\n"
        return text.encode() if "binary" in kind else text
    if (table, column) == ("BidConditions", "Type"):
        return 2
    if column == "MeasureBase" or column.startswith("UOM"):
        return 0
    if kind == "datetime":
        return dt.datetime(2024, 3, 5, 14, 7, 9)
    if kind == "guid":
        return f"{{12345678-1234-1234-1234-{number:012d}}}"
    if "binary" in kind:
        return f"{table}.{column}".encode()
    if kind in ("longchar", "memo", "varchar", "text", "char"):
        return f"{column}{number}"[: size or 50]
    return 1


def _seed(path):
    """One row in every table of a bid, each pointing at the rows it needs."""
    connection = access._connect_mdb(path)
    cursor = connection.cursor()
    uids, left, number = {}, list(_TABLES), 0
    while left:
        table = next(t for t in left if set(_parents(t).values()) <= set(uids))
        left.remove(table)
        columns = [
            (row.column_name, row.type_name.lower(), row.column_size)
            for row in cursor.columns(table=table).fetchall()
        ]
        if not columns:
            uids[table] = None
            continue
        uids[table] = 5000 + len(uids)
        row = {}
        for column, kind, size in columns:
            number += 1
            if column == "UID":
                row[column] = uids[table]
            elif column in _parents(table):
                row[column] = uids[_parents(table)[column]]
            elif column in ("BidUID", "BidPageUID"):
                row[column] = uids["Bids" if column == "BidUID" else "BidPages"]
            elif column.endswith("UID") and kind in ("integer", "counter"):
                row[column] = None
            else:
                row[column] = _value(table, column, kind, size, number)
        cursor.execute(
            _INSERT_SQL.format(
                table=bracketed(table),
                columns=", ".join(map(bracketed, row)),
                marks=", ".join("?" * len(row)),
            ),
            *row.values(),
        )
    connection.commit()
    connection.close()
    return uids


class _RefusingCursor:
    def execute(self, *_args):
        raise _refused()


class _RefusingRows:
    """The statement runs, its rows are refused while they are read."""

    def __init__(self, cursor):
        self._cursor = cursor

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def fetchone(self):
        raise _refused()

    fetchall = fetchone


@contextmanager
def _unreadable(mode, table):
    """Access refuses the rows, the columns, or the list of tables."""
    hits = []
    originals = CursorLease.execute, CursorLease.columns, CursorLease.tables

    def execute(cursor, sql, *args):
        if mode in ("rows", "fetch") and re.match(
            rf"\s*SELECT\b.*?\bFROM\s+\(*\[?{table}\b", sql, re.DOTALL
        ):
            hits.append(sql)
            if mode == "fetch":
                originals[0](cursor, sql, *args)
                cursor._cursor = _RefusingRows(cursor._cursor)
                return cursor
            with patch.object(cursor, "_cursor", _RefusingCursor()):
                return originals[0](cursor, sql, *args)
        return originals[0](cursor, sql, *args)

    def columns(cursor, **options):
        if mode == "columns" and options.get("table") == table:
            hits.append(table)
            raise _refused()
        if mode == "list" and options.get("table") == table:
            options["table"] = "not listed"
        return originals[1](cursor, **options)

    def tables(cursor, **options):
        if mode == "list":
            hits.append(_LIST)
            raise _refused()
        return originals[2](cursor, **options)

    with (
        patch.object(CursorLease, "execute", execute),
        patch.object(CursorLease, "columns", columns),
        patch.object(CursorLease, "tables", tables),
    ):
        yield hits


@skips.requires_access_driver
class UnreadableTablesStopAWriteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "generated.mdb"
        self.database = str(self.path)
        self.assertTrue(access.DatabaseCreator().create_database(self.path, "Made"))
        self.manager = MdbConnectionManager()
        self.addCleanup(self.manager.close)
        self.uids = {"BidLayers": 1}
        self.default_layers = self.stored()["BidLayers"]
        self.uids = _seed(self.path)
        self.bid = str(self.uids["Bids"])
        descriptors = SimpleNamespace(resolve=lambda _locator: None)
        self.reader = DatabaseProjectReader(self.manager, descriptors, object())
        self.writer = DatabaseProjectWriter(
            self.manager, descriptors, object(), object()
        )

    def stored(self):
        self.manager.close()
        connection = access._connect_mdb(self.path)
        try:
            return {
                table: sorted(
                    repr(tuple(row))
                    for row in connection.execute(
                        _SELECT_SQL.format(table=bracketed(table))
                    ).fetchall()
                )
                for table, uid in self.uids.items()
                if uid
            }
        finally:
            connection.close()

    def execute(self, operation):
        return self.writer.execute(
            DatabaseMutationRequest(
                database_id=self.database,
                session_id="",
                operation_id=str(uuid.uuid4()),
                mutation_type="project_write",
                request_hash="0" * 64,
            ),
            lambda _recorder: operation(),
        ).value

    def assert_stops(self, operation, cases):
        before = self.stored()
        for mode, table, kind in cases:
            with self.subTest(mode=mode, table=table):
                with (
                    _unreadable(mode, table) as hits,
                    self.assertRaises(DatabaseWriteError) as refused,
                ):
                    self.execute(operation)
                self.assertTrue(hits)
                self.assertEqual(
                    str(refused.exception), f"The {kind} could not be read. {_CLOSE}"
                )
                self.assertEqual(self.stored(), before)

    def test_a_copy_of_a_bid_is_complete_or_not_made(self):
        def duplicate():
            return self.writer.duplicate_bid(self.database, self.bid)

        self.assert_stops(
            duplicate,
            [
                (mode, table, kind)
                for table, kind in (
                    ("BidTakeoffs", "takeoffs"),
                    ("BidAreas", "areas"),
                    ("BidNamedViews", "Named Views"),
                    ("BidPageSettings", "page settings"),
                    ("Settings", "database settings"),
                    ("BidLaborActivity", "labor activities"),
                    ("BidLaborCostCodes", "cost codes"),
                    ("BidLaborCostCodeTotals", "cost code totals"),
                    ("BidTypicalGroupTotals", "typical group totals"),
                    ("BidNotes", "notes"),
                    ("BidTimeCardStates", "time cards"),
                    ("BidAreaTranslations", "other records (BidAreaTranslations)"),
                )
                for mode in ("columns", "rows")
            ]
            + [("columns", "CostCodes", "cost codes"), ("list", "BidLayers", _LIST)],
        )
        copy = self.execute(duplicate)
        raw = self.reader.get_raw_bid_data(self.database, copy)
        self.assertEqual(len(raw.page_tables["BidTakeoffs"]), 1)
        self.assertEqual(len(raw.bid_tables["BidNamedViews"]), 1)

    def test_a_deleted_bid_leaves_no_rows_behind_or_is_kept(self):
        def delete():
            return self.writer.delete_bids(self.database, [self.bid])

        self.assert_stops(
            delete,
            [
                ("columns", "BidTakeoffs", "takeoffs"),
                ("columns", "BidPageSettings", "page settings"),
                ("columns", "BidHotLinks", "hotlinks"),
                ("columns", "BidTakeoffTotals", "takeoff totals"),
                ("columns", "BidPercents", "completion percentages"),
                ("columns", "BidTimeCards", "time cards"),
                ("columns", "BidTransactionsHistory", "transaction history"),
                ("list", "BidLayers", _LIST),
            ],
        )
        self.assertTrue(self.execute(delete))
        after = self.stored()
        self.assertEqual(
            {table: rows for table, rows in after.items() if rows},
            {
                **{table: after[table] for table in _TABLES_WITHOUT_A_BID},
                "BidLayers": self.default_layers,
            },
        )

    def test_a_rename_a_job_status_and_a_move_name_what_could_not_be_read(self):
        for operation, table, kind in (
            (
                lambda: self.writer.rename_project(self.database, "1", "New"),
                "BidProjects",
                "projects",
            ),
            (
                lambda: self.writer.update_bid_job_status(
                    self.database, self.bid, str(self.uids["JobStatuses"])
                ),
                "Bids",
                "bid details",
            ),
            (
                lambda: self.writer.move_bids_to_project(
                    self.database, [self.bid], "1"
                ),
                "BidProjects",
                "projects",
            ),
        ):
            self.assert_stops(operation, [("rows", table, kind)])
            self.assertTrue(self.execute(operation))

    def test_a_refused_move_names_the_missing_row_and_moves_nothing(self):
        service = _Harness(sql=False).service
        service._mutation_executor = self.writer
        service._move_bids = MoveBidsUseCase(self.writer)
        before = self.stored()
        for bids, project, start in (
            ([self.bid], "999", "BidProjects has no row for UID 999"),
            ([self.bid, "998"], "1", "Bids has no row for UID 998"),
        ):
            with self.subTest(project=project, bids=bids):
                with self.assertLogs(level="ERROR"):
                    result = service.move_bids(self.database, bids, project)
                self.assertFalse(result.write_success)
                self.assertTrue(
                    result.failure_reason.startswith(start), result.failure_reason
                )
                self.assertEqual(
                    shared_user_sentence(result.failure_reason), result.failure_reason
                )
                self.assertEqual(self.stored(), before)

    def test_a_refused_job_status_names_the_missing_row_and_changes_nothing(self):
        service = _Harness(sql=False).service
        service._mutation_executor = self.writer
        service._update_bid_job_status = UpdateBidJobStatusUseCase(self.writer)
        before = self.stored()
        status = str(self.uids["JobStatuses"])
        with self.assertLogs(level="ERROR"):
            result = service.save_bid_job_status_result(self.database, "999", status)
            with self.assertRaises(RuntimeError) as refused:
                service.save_bid_job_status_result(self.database, self.bid, "999")
        self.assertFalse(result.write_success)
        for reason, start in (
            (result.failure_reason, "Bids has no row for UID 999"),
            (str(refused.exception), "JobStatuses has no row for UID 999"),
        ):
            self.assertTrue(reason.startswith(start), reason)
            self.assertEqual(shared_user_sentence(reason), reason)
        self.assertEqual(self.stored(), before)

    def test_a_refused_cover_sheet_names_the_missing_row_and_changes_nothing(self):
        service = _Harness(sql=False).service
        service._mutation_executor = self.writer
        service._save_cover_sheet = SaveCoverSheetUseCase(self.writer)
        before = self.stored()
        for bid, updates, start in (
            ("999", {"notes": "x"}, "Bids has no row for UID 999"),
            (
                self.bid,
                {"deleted_page_uids": ["998"]},
                "BidPages has no row for UID 998",
            ),
        ):
            with self.subTest(bid=bid), self.assertLogs(level="ERROR"):
                result = service.save_cover_sheet_result(self.database, bid, updates)
                self.assertFalse(result.write_success)
                reason = result.failure_reason or ""
                self.assertTrue(reason.startswith(start), reason)
                self.assertEqual(shared_user_sentence(reason), reason)
                self.assertEqual(self.stored(), before)

    def test_a_cover_sheet_names_a_missing_page_folder_and_changes_nothing(self):
        service = _Harness(sql=False).service
        service._mutation_executor = self.writer
        service._save_cover_sheet = SaveCoverSheetUseCase(self.writer)
        before = self.stored()
        page, folder = (str(self.uids[t]) for t in ("BidPages", "BidPageFolders"))
        for updates in (
            {"folders": [{"uid": "997", "name": "Renamed"}]},
            {"deleted_folder_uids": ["997"]},
            {"new_folders": [{"local_uid": "n", "name": "New", "parent_uid": "997"}]},
            {"folders": [{"uid": folder, "parent_uid": "997"}]},
            {"pages": [{"uid": page, "folder_uid": "997"}]},
        ):
            with self.subTest(updates=updates), self.assertLogs(level="ERROR"):
                result = service.save_cover_sheet_result(
                    self.database, self.bid, {"notes": "x", **updates}
                )
                self.assertFalse(result.write_success)
                reason = result.failure_reason or ""
                self.assertEqual(
                    reason,
                    f"BidPageFolders.UID=997 does not belong to Bids.UID={self.bid}.",
                )
                self.assertEqual(shared_user_sentence(reason), reason)
                self.assertEqual(self.stored(), before)

    def test_an_entry_in_use_stays_when_its_users_cannot_be_read(self):
        def delete(save, table):
            return lambda: save(
                self.database,
                {"new": [], "updated": [], "deleted_uids": [str(self.uids[table])]},
            )

        for save, table, users, kind in (
            (self.writer.save_job_statuses, "JobStatuses", "Bids", "bid details"),
            (self.writer.save_employees, "Employees", "Bids", "bid details"),
            (
                self.writer.save_condition_types,
                "CdnTypes",
                "BidConditions",
                "conditions",
            ),
        ):
            self.assert_stops(
                delete(save, table),
                [(mode, users, kind) for mode in ("columns", "rows")]
                + [("list", users, _LIST)],
            )

    def test_an_import_that_cannot_read_what_it_needs_writes_nothing(self):
        ost = str(self.path.with_suffix(".ost"))
        raw = self.reader.get_raw_bid_data(self.database, self.bid)
        self.assertTrue(OstExporter(uom_service).export(raw, ost))
        importer = OstImporter(self.writer)
        before = self.stored()
        cases = [
            (mode, table, kind)
            for table, kind in (
                ("CdnTypes", "condition types"),
                ("JobStatuses", "job statuses"),
                ("Employees", "employees"),
                ("PayClasses", "pay classes"),
                ("AccessLevels", "access levels"),
                ("BidTakeoffs", "takeoffs"),
                ("BidLayers", "layers"),
            )
            for mode in ("columns", "rows")
        ]
        for mode, table, kind in [*cases, ("list", "BidLayers", _LIST)]:
            with self.subTest(mode=mode, table=table):
                with _unreadable(mode, table) as hits:
                    result = importer.import_ost(ost, self.database)
                self.assertTrue(hits)
                self.assertFalse(result)
                self.assertEqual(
                    result.message, f"The {kind} could not be read. {_CLOSE}"
                )
                self.assertEqual(self.stored(), before)
        self.assertTrue(importer.import_ost(ost, self.database))
        after = self.stored()
        self.assertEqual(len(after["Bids"]), 2)
        self.assertEqual(
            {table: after[table] for table in _MASTER_TABLES},
            {table: before[table] for table in _MASTER_TABLES},
        )

    def test_a_table_an_older_file_does_not_have_stops_nothing(self):
        connection = access._connect_mdb(self.path)
        for table in ("BidHotLinks", "BidNamedViews"):
            connection.execute(_DROP_SQL.format(table=bracketed(table)))
            self.uids[table] = None
        connection.commit()
        connection.close()
        copy = self.execute(lambda: self.writer.duplicate_bid(self.database, self.bid))
        self.assertTrue(copy)
        self.assertTrue(
            self.execute(lambda: self.writer.delete_bids(self.database, [copy]))
        )

    def test_a_table_list_nothing_depends_on_stops_nothing(self):
        with _unreadable("list", ""):
            copy = self.execute(
                lambda: self.writer.duplicate_bid(self.database, self.bid)
            )
            self.assertTrue(copy)
            self.assertTrue(
                self.execute(lambda: self.writer.delete_bids(self.database, [copy]))
            )

    def test_a_file_whose_table_list_cannot_be_read_opens_at_the_next_try(self):
        repository = FileProjectRepository(MdbFileParser(parser=self.reader))
        with _unreadable("list", "Bids") as hits:
            refused = repository.load_file(self.database)
        self.assertTrue(hits)
        self.assertFalse(refused.success)
        self.assertEqual(
            refused.error_message, f"The {_LIST} could not be read. {_CLOSE}"
        )
        self.assertTrue(repository.load_file(self.database).success)
        with _unreadable("list", "Bids"):
            reloaded = repository.reload_database(self.database)
        self.assertFalse(reloaded.success)
        self.assertIn(
            f"The {_LIST} could not be read. {_CLOSE}", reloaded.error_message
        )
        self.assertTrue(repository.load_file(self.database).success)
        with (
            _unreadable("list", "BidLayers"),
            self.assertRaises(pyodbc.Error) as unread,
        ):
            repository.load_bid(self.bid, self.database)
        self.assertEqual(
            str(unread.exception), f"The {_LIST} could not be read. {_CLOSE}"
        )
        self.assertEqual(
            len(repository.load_bid(self.bid, self.database).bid_takeoffs), 1
        )

    def test_a_file_whose_projects_cannot_be_read_names_them(self):
        for mode in ("columns", "rows", "fetch"):
            with self.subTest(mode=mode):
                repository = FileProjectRepository(MdbFileParser(parser=self.reader))
                with _unreadable(mode, "BidProjects") as hits:
                    refused = repository.load_file(self.database)
                self.assertTrue(hits)
                self.assertFalse(refused.success)
                self.assertEqual(
                    refused.error_message, f"The projects could not be read. {_CLOSE}"
                )
                self.assertTrue(repository.load_file(self.database).success)

    def test_a_refused_read_never_names_the_table_read_before_it(self):
        with self.manager.connection(self.database) as connection:
            cursor = connection.cursor()
            cursor.columns(table="Bids").fetchall()
            with (
                _unreadable("rows", "BidNotes"),
                self.assertRaises(pyodbc.Error) as refused,
            ):
                cursor.execute(_SELECT_SQL.format(table=bracketed("BidNotes")))
            self.assertEqual(connection.failed_read, (refused.exception, "BidNotes"))
            for read in (cursor.fetchone, cursor.fetchall):
                with _unreadable("fetch", "BidAreas"):
                    cursor.execute(_SELECT_SQL.format(table=bracketed("BidAreas")))
                with self.assertRaises(pyodbc.Error) as refused:
                    read()
                self.assertEqual(
                    connection.failed_read, (refused.exception, "BidAreas")
                )

    def test_only_what_a_bid_needs_keeps_it_from_opening(self):
        repository = FileProjectRepository(MdbFileParser(parser=self.reader))
        self.assertTrue(repository.load_file(self.database).success)
        for table, kind in (
            ("BidTakeoffs", "takeoffs"),
            ("BidPageSettings", "page settings"),
        ):
            for mode in ("columns", "rows", "fetch"):
                with (
                    self.subTest(table=table, mode=mode),
                    _unreadable(mode, table) as hits,
                ):
                    with self.assertRaises(MdbReadError) as unread:
                        repository.load_bid(self.bid, self.database)
                    self.assertTrue(hits)
                    text = f"The {kind} could not be read. {_CLOSE}"
                    self.assertEqual(str(unread.exception), text)
                    self.assertIn(text, bid_open_failure_message(unread.exception))
        for table in ("BidAreas", "BidSettings"):
            for mode in ("columns", "rows"):
                with (
                    self.subTest(table=table, mode=mode),
                    _unreadable(mode, table) as hits,
                ):
                    bid = repository.load_bid(self.bid, self.database)
                    self.assertTrue(hits)
                    self.assertEqual(len(bid.bid_takeoffs), 1)
                    self.assertEqual(
                        "BidAreas" in bid.unread_tables, table == "BidAreas"
                    )
        self.assertEqual(len(repository.load_bid(self.bid, self.database).bid_areas), 1)

    def test_a_metric_bid_never_opens_with_imperial_units(self):
        self.manager.close()
        connection = access._connect_mdb(self.path)
        connection.execute("UPDATE Bids SET MeasureBase=1")
        connection.execute(
            "UPDATE BidConditions SET UOM1=?, UOM2=?, UOM3=?",
            *[uom_service.UOM_M] * 3,
        )
        connection.commit()
        connection.close()
        repository = FileProjectRepository(MdbFileParser(parser=self.reader))
        self.assertTrue(repository.load_file(self.database).success)
        reads = (
            lambda: repository.load_bid(self.bid, self.database).bid_conditions,
            lambda: self.reader.get_condition_family(self.database, self.bid)[0],
        )
        before = [[condition.uom1 for condition in read().values()] for read in reads]
        self.assertEqual(before, [[uom_service.UOM_M]] * 2)
        for read in reads:
            for mode in ("columns", "rows"):
                with self.subTest(read=reads.index(read), mode=mode):
                    with (
                        _unreadable(mode, "Bids") as hits,
                        self.assertRaises(MdbReadError) as unread,
                    ):
                        read()
                    self.assertTrue(hits)
                    self.assertEqual(
                        str(unread.exception),
                        f"The bid details could not be read. {_CLOSE}",
                    )
        self.assertEqual(
            [[condition.uom1 for condition in read().values()] for read in reads],
            before,
        )

    def _fold_into_a_ring(self):
        self.manager.close()
        folder = self.uids["BidConditionFolders"]
        connection = access._connect_mdb(self.path)
        connection.execute(
            "INSERT INTO BidConditionFolders (UID, BidUID, Name, ParentUID) "
            "VALUES (?, ?, 'Other', ?)",
            folder + 900,
            int(self.bid),
            folder,
        )
        connection.execute(
            "UPDATE BidConditionFolders SET ParentUID=? WHERE UID=?",
            folder + 900,
            folder,
        )
        connection.execute("UPDATE BidConditions SET BidConditionFolderUID=?", folder)
        connection.commit()
        connection.close()
        return folder

    def test_condition_folders_in_a_ring_keep_their_conditions_reachable(self):
        folder = self._fold_into_a_ring()
        before = self.stored()
        repository = FileProjectRepository(MdbFileParser(parser=self.reader))
        self.assertTrue(repository.load_file(self.database).success)
        with self.assertLogs(self.reader.logger, "WARNING"):
            bid = repository.load_bid(self.bid, self.database)
        self.assertEqual(
            {uid: item.parent_uid for uid, item in bid.bid_condition_folders.items()},
            {str(folder): "", str(folder + 900): ""},
        )
        self.assertEqual(
            [condition.folder_uid for condition in bid.bid_conditions.values()],
            [str(folder)],
        )
        self.assertEqual(self.stored(), before)

    def test_a_copied_bid_stores_condition_folders_in_a_ring_at_the_top_level(self):
        self._fold_into_a_ring()
        before = self.stored()
        copy = self.execute(lambda: self.writer.duplicate_bid(self.database, self.bid))
        after = self.stored()
        for table in ("BidConditionFolders", "BidConditions"):
            self.assertLess(set(before[table]), set(after[table]))
        connection = access._connect_mdb(self.path)
        parents = connection.execute(
            "SELECT ParentUID FROM BidConditionFolders WHERE BidUID=?", int(copy)
        ).fetchall()
        connection.close()
        self.assertEqual([tuple(row) for row in parents], [(None,), (None,)])
        repository = FileProjectRepository(MdbFileParser(parser=self.reader))
        self.assertTrue(repository.load_file(self.database).success)
        bid = repository.load_bid(copy, self.database)
        (condition,) = bid.bid_conditions.values()
        self.assertNotEqual(
            bid.bid_condition_folders[condition.folder_uid].name, "Other"
        )


if __name__ == "__main__":
    unittest.main()
