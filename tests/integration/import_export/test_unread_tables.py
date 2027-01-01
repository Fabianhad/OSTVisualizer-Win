import logging
import tempfile
import unittest
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pyodbc

from ost_visualizer.application.dtos.condition_summary_dtos import (
    ConditionSummaryGrouping,
)
from ost_visualizer.application.dtos.export_dto import ExportErrorCode, ExportResultDto
from ost_visualizer.application.dtos.unread_tables import unread_when_opened_message
from ost_visualizer.application.services.project_read_service import ProjectReadService
from ost_visualizer.application.services.summary_csv_export_service import (
    SummaryCsvExportService,
)
from ost_visualizer.application.use_cases.project.load_bid_use_case import (
    LoadBidUseCase,
)
from ost_visualizer.domain.aggregates.ost_aggregate import OstAggregate
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyBidInfo,
    HierarchyData,
    HierarchyFileEntry,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.services import uom_service
from ost_visualizer.domain.services.project_data_service import ProjectDataService
from ost_visualizer.infrastructure.mdb.components.constants import (
    PAGE_ANNOTATION_TABLES,
)
from ost_visualizer.infrastructure.mdb.components.serialization import encode_position
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.mdb_reader import MdbReader
from ost_visualizer.infrastructure.mdb.schema_compatibility import (
    MdbSchemaInspector,
    note_unread_table,
)
from ost_visualizer.infrastructure.mdb.schema_contract import (
    PAGE_SECTIONS,
    RAW_BID_TABLES,
    RAW_GLOBAL_TABLES,
)
from ost_visualizer.infrastructure.persistence.repositories.file_project_repository import (
    MdbFileParser,
)
from ost_visualizer.infrastructure.sql.errors import SqlInfrastructureError
from ost_visualizer.infrastructure.sql.reader import SqlProjectReader
from ost_visualizer.presentation.handlers import export_handler as module
from ost_visualizer.presentation.visualization.exporters.osp_exporter import OspExporter
from tests.helpers.sql.sqlite_v1_database import (
    V1SqliteDatabase,
    seed_bid_tree,
    seed_global_rows,
    sql_reader_on,
    sql_writer_on,
)
from tests.presentation.handlers.test_export_handler import (
    _ImmediateProgressDialog,
    _make_export_handler,
)

BID = BidRef("db", "1")
CSV_LOGGER = "ost_visualizer.application.services.summary_csv_export_service"
OLDER_FILE = "older file"
UNREAD = (
    "The {file} file was not written because the {kinds} could not be read. An older"
    " file with this name was not changed. Close other programs that use the database"
    " and try again."
)
UNREAD_WHEN_OPENED = (
    "The {file} file was not written because the {kinds} could not be read when the"
    " bid was opened. An older file with this name was not changed. Open the bid again"
    " and repeat the export."
)
EXPORT_KINDS = {
    "Bids": "bid details",
    "BidAreas": "areas",
    "BidTypAreas": "typical areas",
    "BidTypAreaCounts": "typical areas",
    "BidConditions": "conditions",
    "BidConditionFolders": "condition folders",
    "BidPages": "pages",
    "BidPageFolders": "page folders",
    "BidPageSettings": "page settings",
    "BidLayers": "layers",
    "BidZones": "zones",
    "BidTakeoffs": "takeoffs",
    "BidNamedViews": "Named Views",
    "BidHotLinks": "hotlinks",
    "Employees": "employees",
    "PayClasses": "pay classes",
    "AccessLevels": "access levels",
    "CdnTypes": "condition types",
    "JobStatuses": "job statuses",
    "BidPlanRooms": "plan rooms",
    "BidSettings": "bid settings",
    "BidEmployees": "employees",
    "BidConditionUser": "condition details",
    "BidTypGroupViews": "typical groups",
    "BidMarkedPages": "marked pages",
    **dict.fromkeys(PAGE_ANNOTATION_TABLES, "annotations"),
}


def _driver_error() -> pyodbc.Error:
    return pyodbc.Error("HY000", "driver failure")


def _missing_table() -> pyodbc.Error:
    return pyodbc.Error("42S02", "no such table")


class _Column:
    def __init__(self, name):
        self.column_name = self.table_name = name


class _AccessCursor:
    """A cursor with the catalog of the driver; one table refuses to be read."""

    def __init__(self, cursor, file):
        self._cursor = cursor
        self._file = file
        self._catalog = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self._cursor.close()

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def execute(self, query, *params):
        table = self._file.unreadable
        words = query.replace("[", " ").replace("]", " ").split()
        if table and any(
            word == "FROM" and following == table for word, following in pairwise(words)
        ):
            raise _driver_error()
        if self._file.dropped & set(words):
            raise _missing_table()
        self._catalog = None
        self._cursor.execute(query, *params)
        return self

    def fetchall(self):
        return self._cursor.fetchall() if self._catalog is None else self._catalog

    def _names(self, sql):
        rows = self._file.database.connection.execute(sql).fetchall()
        return [_Column(row[0]) for row in rows]

    def tables(self, **_options):
        if self._file.catalog_fails:
            raise _driver_error()
        self._catalog = [
            table
            for table in self._names("SELECT name FROM sqlite_master")
            if table.table_name not in self._file.dropped
        ]
        return self

    def columns(self, table):
        if self._file.catalog_fails or table == self._file.unreadable_columns:
            raise _driver_error()
        self._catalog = (
            []
            if table in self._file.dropped
            else [
                _Column(row[1])
                for row in self._file.database.connection.execute(
                    f"PRAGMA table_info([{table}])"
                )
            ]
        )
        return self


class _File:
    def __init__(self, database):
        self.database = database
        self.unreadable = ""
        self.unreadable_columns = ""
        self.catalog_fails = False
        self.dropped = set()

    @contextmanager
    def lease(self):
        with self.database.lease() as lease:
            yield SimpleNamespace(cursor=lambda: _AccessCursor(lease.cursor(), self))


def _access_reader(file):
    class Reader(MdbReader):
        @contextmanager
        def _connection(self, _path):
            with file.lease() as connection:
                yield connection

        def _schema(self, connection):
            return MdbSchemaInspector(connection, self.logger)

    return Reader(Mock(), logging.getLogger("test.unread_tables"))


def _shared_reader(file):
    class Reader(SqlProjectReader):
        @contextmanager
        def _connection(self, _database_id):
            try:
                with file.lease() as connection:
                    yield connection
            except pyodbc.Error as exc:
                raise SqlInfrastructureError(Mock(user_message="offline")) from exc

    reader = Reader.__new__(Reader)
    reader.logger = logging.getLogger("test.unread_tables")
    reader._schema_contract = sql_reader_on(file.database)._schema_contract
    return reader


class UnreadTableTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name) / "bid.out"
        self.database = V1SqliteDatabase()
        self.addCleanup(self.database.close)
        self.shared = seed_global_rows(self.database)
        self.rows = seed_bid_tree(self.database, 1, self.shared)
        self.other_rows = seed_bid_tree(self.database, 2, self.shared)
        self.file = _File(self.database)
        logging.getLogger("test.unread_tables").propagate = False

    def run_export(self, handler, export):
        with (
            patch.object(
                module.QtWidgets.QFileDialog,
                "getSaveFileName",
                return_value=(str(self.target), ""),
            ),
            patch.object(module, "ProgressDialog", _ImmediateProgressDialog),
            patch.object(module, "confirm", return_value=True),
            patch.object(module, "show_info") as info,
            patch.object(module, "show_warning") as warning,
            patch.object(module, "show_error") as error,
        ):
            export(handler)
        warning.assert_not_called()
        self.error_options = [call.kwargs for call in error.call_args_list]
        return (
            [call.args[2] for call in info.call_args_list],
            [call.args[2] for call in error.call_args_list],
        )


class BidFileExportTests(UnreadTableTestCase):
    def export(self, reader, name):
        exporter = OstExporter(uom_service)
        handler = _make_export_handler(
            database_reader=reader,
            ost_exporter=exporter,
            osp_exporter=OspExporter(uom_service, "test", lambda _uoms: exporter),
            project_data_service=SimpleNamespace(
                get_current_bid_ref=lambda: BID, get_current_bid=lambda: self.current
            ),
        )
        return self.run_export(handler, lambda each: getattr(each, name)())

    current = SimpleNamespace(name="Bid")

    def test_a_table_that_cannot_be_read_stops_the_export_and_is_named(self):
        tables = ("Bids", *RAW_BID_TABLES, *PAGE_SECTIONS, *RAW_GLOBAL_TABLES)
        without_bid = {"OCRProps", "UserMasterConditions"}
        stored = [table for table in tables if table not in without_bid]
        self.assertGreater(len(stored), 35)
        for backend in (_access_reader, _shared_reader):
            for table in stored:
                with self.subTest(table=table, backend=backend.__name__):
                    self.target.write_text(OLDER_FILE)
                    self.file.unreadable = table
                    shown = self.export(backend(self.file), "export_as_ost")
                    kinds = EXPORT_KINDS.get(table, f"other records ({table})")
                    message = UNREAD.format(file="OST", kinds=kinds)
                    self.assertEqual(shown, ([], [message]))
                    self.assertEqual(self.target.read_text(), OLDER_FILE)

    def test_several_tables_without_a_plain_name_are_named_behind_the_others(self):
        self.assertEqual(
            unread_when_opened_message(
                "PDF", {"DPCCalcFilter", "BidAreaTranslations", "Boost", "BidLayers"}
            ),
            UNREAD_WHEN_OPENED.format(
                file="PDF",
                kinds="layers, other records (BidAreaTranslations, Boost, DPCCalcFilter)",
            ),
        )

    def test_an_osp_package_is_stopped_the_same_way(self):
        self.target.write_text(OLDER_FILE)
        self.file.unreadable = "BidTexts"
        shown = self.export(_access_reader(self.file), "export_as_osp")
        message = UNREAD.format(file="OSP", kinds="annotations")
        self.assertEqual(shown, ([], [message]))
        self.assertEqual(self.error_options, [{"context": "Error exporting OSP"}])
        self.assertEqual(self.target.read_text(), OLDER_FILE)

    def test_a_list_of_columns_that_cannot_be_read_stops_the_export(self):
        self.target.write_text(OLDER_FILE)
        self.file.unreadable_columns = "BidZones"
        shown = self.export(_access_reader(self.file), "export_as_ost")
        self.assertEqual(shown, ([], [UNREAD.format(file="OST", kinds="zones")]))
        self.file.catalog_fails = True
        shown = self.export(_access_reader(self.file), "export_as_ost")
        self.assertEqual(shown, ([], [UNREAD.format(file="OST", kinds="bid details")]))
        self.assertEqual(self.target.read_text(), OLDER_FILE)

    def test_a_table_that_is_not_part_of_the_file_does_not_stop_the_export(self):
        self.file.unreadable = "BidTakeoffTotals"
        shown, errors = self.export(_access_reader(self.file), "export_as_ost")
        self.assertEqual((len(shown), errors), (1, []))

    def test_a_table_an_older_database_does_not_have_counts_as_empty(self):
        self.target.write_text(OLDER_FILE)
        self.file.dropped = {"BidTexts", "BidTypAreaCounts", "OCRProps", "AccessLevels"}
        shown, errors = self.export(_access_reader(self.file), "export_as_ost")
        self.assertEqual((len(shown), errors), (1, []))
        written = self.target.read_text("utf-8")
        self.assertIn("<BidZone ", written)
        self.assertNotIn("<BidText ", written)

    def test_a_database_that_cannot_be_opened_names_no_table(self):
        reader = _access_reader(self.file)
        refused = pyodbc.Error("HY000", "in use")
        with patch.object(reader, "_connection", side_effect=refused):
            shown, errors = self.export(reader, "export_as_ost")
        self.assertEqual((shown, len(errors)), ([], 1))
        self.assertIn("An unexpected error stopped the export", errors[0])


class TypicalAreaCountTests(UnreadTableTestCase):
    def test_the_counts_of_the_bid_are_exported_and_imported_again(self):
        self.database.connection.execute(
            "UPDATE BidTypAreaCounts SET Count = 4 WHERE UID = ?",
            (self.rows["BidTypAreaCounts"],),
        )
        self.database.connection.execute(
            "UPDATE BidConditionUser SET VALUE = 'kept', ConditionUID = ? WHERE UID = ?",
            (self.rows["BidConditions"], self.rows["BidConditionUser"]),
        )
        self.database.connection.commit()
        for backend in (_access_reader, _shared_reader):
            with self.subTest(backend=backend.__name__):
                raw = backend(self.file).get_raw_bid_data("db", "1")
                (count,) = raw.bid_tables["BidTypAreaCounts"]
                self.assertEqual(count["UID"], str(self.rows["BidTypAreaCounts"]))
                result = OstExporter(uom_service).export(raw, str(self.target))
                self.assertTrue(result.success)
                writer = sql_writer_on(self.database)
                self.assertTrue(OstImporter(writer).import_ost(str(self.target), "db"))
                query = self.database.connection.execute
                bid = query("SELECT MAX(UID) FROM Bids").fetchone()[0]
                imported = query(
                    "SELECT c.Count, a.BidUID, t.BidUID FROM BidTypAreaCounts c"
                    " JOIN BidAreas a ON a.UID = c.BidAreaUID"
                    " JOIN BidTypAreas t ON t.UID = c.BidTypAreaUID"
                    " ORDER BY c.UID DESC"
                ).fetchone()
                self.assertEqual(imported, (4, bid, bid))
                value = query(
                    "SELECT u.VALUE, c.BidUID FROM BidConditionUser u"
                    " JOIN BidConditions c ON c.UID = u.ConditionUID"
                    " ORDER BY u.UID DESC"
                ).fetchone()
                self.assertEqual(value, ("kept", bid))

    def test_databases_without_the_columns_or_tables_have_no_counts(self):
        for dropped in ("BidAreas", "BidTypAreaCounts"):
            with self.subTest(dropped=dropped):
                self.file.dropped = {dropped}
                raw = _access_reader(self.file).get_raw_bid_data("db", "1")
                self.assertEqual(raw.bid_tables["BidTypAreaCounts"], [])
        self.file.dropped = set()
        self.database.connection.execute(
            "ALTER TABLE BidTypAreaCounts DROP COLUMN BidAreaUID"
        )
        raw = _access_reader(self.file).get_raw_bid_data("db", "1")
        self.assertEqual(raw.bid_tables["BidTypAreaCounts"], [])


class OpenBidExportTests(UnreadTableTestCase):
    """The Summary CSV and the PDF show the bid as it was opened."""

    def setUp(self):
        super().setUp()
        position = encode_position([0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0])
        execute = self.database.connection.execute
        execute("UPDATE BidPages SET Name='A1', Width=100, Height=100")
        execute("UPDATE BidConditions SET Name='Wall', Type=1, Quantity1=1, UOM1=1")
        execute("UPDATE BidTakeoffs SET Position=?, ParentUID=NULL", (position,))
        self.database.connection.commit()
        self.reader = _access_reader(self.file)
        parser = MdbFileParser(
            logging.getLogger("test.unread_tables"), parser=self.reader
        )
        manager = SimpleNamespace(
            current_file_path="db",
            apply_bid_load=lambda _path: None,
            prepare_bid_load=lambda uid, path: parser.load_bid_data(path, uid),
            project_repository=SimpleNamespace(get_cdn_types=lambda _path: {}),
        )
        model = OstAggregate(manager)
        model.set_hierarchy(
            HierarchyData(
                loaded_files=[
                    HierarchyFileEntry("db", orphan_bids=[HierarchyBidInfo("1")])
                ]
            )
        )
        self.data = ProjectDataService(model)
        self.loader = LoadBidUseCase(
            model,
            self.data,
            manager,
            SimpleNamespace(load_bid=lambda *_args: None),
            SimpleNamespace(uses_sql_workspace=lambda _path: False),
        )
        self.bus = Mock()
        reads = ProjectReadService(
            self.reader, logging.getLogger("test.unread_tables"), self.bus
        )
        self.pdf = Mock()
        self.pdf.export.return_value = ExportResultDto(success=True, page_count=1)
        self.handler = _make_export_handler(
            window=SimpleNamespace(get_summary_grouping=ConditionSummaryGrouping),
            project_data_service=self.data,
            pdf_exporter=self.pdf,
            summary_csv_export_service=SummaryCsvExportService(self.data, reads),
        )
        valid = patch.object(module, "isValid", return_value=True)
        valid.start()
        self.addCleanup(valid.stop)

    def open_bid(self, **problem):
        for name, value in problem.items():
            setattr(self.file, name, value)
        try:
            self.assertTrue(self.loader.execute(BID))
        finally:
            self.file.unreadable = self.file.unreadable_columns = ""

    def export_csv(self):
        self.target = self.target.with_suffix(".csv")
        self.target.write_text(OLDER_FILE)
        return self.run_export(self.handler, lambda each: each.export_summary_csv())

    def export_pdf(self):
        self.pdf.export.reset_mock()
        pages = [str(self.rows["BidPages"])]
        return self.run_export(self.handler, lambda each: each.export_as_pdf(pages))

    def assert_exported(self, shown):
        self.assertEqual((len(shown[0]), shown[1]), (1, []))

    def assert_stopped(self, shown, file, kinds, message=UNREAD_WHEN_OPENED):
        self.assertEqual(shown, ([], [message.format(file=file, kinds=kinds)]))

    def test_annotations_and_layers_that_were_not_read_stop_the_pdf_only(self):
        read_with_the_bid = [
            table
            for table in PAGE_ANNOTATION_TABLES
            if table not in {"BidLegends", "BidComments"}
        ]
        for table, kinds in {
            **dict.fromkeys(read_with_the_bid, "annotations"),
            "BidNamedViews": "Named Views",
            "BidHotLinks": "hotlinks",
        }.items():
            with self.subTest(table=table):
                self.open_bid(unreadable=table)
                self.assert_stopped(self.export_pdf(), "PDF", kinds)
                self.pdf.export.assert_not_called()
                self.assert_exported(self.export_csv())
                self.assertNotEqual(self.target.read_text("utf-8"), OLDER_FILE)
        self.open_bid()
        self.assert_exported(self.export_pdf())
        self.pdf.export.assert_called_once()

    def test_layers_that_were_not_read_stop_the_pdf_until_they_are_read(self):
        with patch.object(
            self.reader, "get_bid_layers_for_sidebar", side_effect=pyodbc.Error("HY000")
        ):
            self.open_bid()
        self.assert_stopped(self.export_pdf(), "PDF", "layers")
        self.assert_exported(self.export_csv())
        self.data.set_bid_layer_visibility([])
        self.assert_exported(self.export_pdf())

    def test_condition_folders_that_were_not_read_stop_the_csv_only(self):
        self.open_bid(unreadable="BidConditionFolders")
        self.assert_stopped(self.export_csv(), "Summary CSV", "condition folders")
        self.assertEqual(self.target.read_text(), OLDER_FILE)
        self.assert_exported(self.export_pdf())
        self.open_bid()
        self.assert_exported(self.export_csv())

    def test_bid_details_that_were_not_read_stop_the_csv_only(self):
        read = self.reader.get_bid_data

        def read_without_bid_details(*args):
            note_unread_table("Bids")
            return read(*args)

        with patch.object(self.reader, "get_bid_data", read_without_bid_details):
            self.open_bid()
        self.assert_stopped(self.export_csv(), "Summary CSV", "bid details")
        self.assertEqual(self.target.read_text(), OLDER_FILE)
        self.assert_exported(self.export_pdf())
        self.open_bid()
        self.assert_exported(self.export_csv())

    def test_areas_that_cannot_be_read_now_stop_the_csv_only(self):
        self.open_bid()
        self.file.unreadable = "BidAreas"
        with self.assertLogs(CSV_LOGGER, "ERROR") as logged:
            self.assert_stopped(self.export_csv(), "Summary CSV", "areas", UNREAD)
        self.assertIn("could not read the bid areas", logged.output[0])
        with self.assertLogs(CSV_LOGGER, "ERROR"):
            result = self.handler.summary_csv_export_service.export_current_summary(
                ConditionSummaryGrouping(), str(self.target)
            )
        self.assertEqual(
            (result.success, result.format_name, result.error_code),
            (False, "Summary CSV", ExportErrorCode.UNEXPECTED),
        )
        self.assertEqual(self.target.read_text(), OLDER_FILE)
        self.bus.publish.assert_not_called()
        self.assert_exported(self.export_pdf())
        self.file.unreadable = ""
        self.assert_exported(self.export_csv())

    def test_a_list_of_columns_that_was_not_read_stops_the_pdf_only(self):
        self.open_bid(unreadable_columns="BidNamedViews")
        self.assert_stopped(self.export_pdf(), "PDF", "Named Views")
        self.assert_exported(self.export_csv())

    def test_a_table_an_older_database_does_not_have_stops_nothing(self):
        self.open_bid(dropped={"BidTexts", "BidNamedViews", "BidConditionFolders"})
        self.assertEqual(self.data.get_unread_tables(), frozenset())
        self.assert_exported(self.export_pdf())
        self.assert_exported(self.export_csv())

    def test_an_unread_annotation_table_is_noted_when_the_catalog_fails_too(self):
        parse = self.reader._parse_bid_annotations_for_bid

        def connection_breaks(*args):
            self.file.catalog_fails = True
            self.file.unreadable = "BidTexts"
            try:
                return parse(*args)
            finally:
                self.file.catalog_fails = False
                self.file.unreadable = ""

        with patch.object(
            self.reader, "_parse_bid_annotations_for_bid", connection_breaks
        ):
            self.open_bid()
        self.assert_stopped(self.export_pdf(), "PDF", "annotations, Named Views")

    def test_a_bid_still_opens_after_an_export_that_reads_strictly(self):
        self.reader.get_raw_bid_data("db", "1")
        self.open_bid(unreadable_columns="BidNamedViews")
        self.assertEqual(self.data.get_unread_tables(), {"BidNamedViews"})
        self.open_bid(unreadable="BidTexts")
        self.assertEqual(self.data.get_unread_tables(), {"BidTexts"})

    def test_unread_tables_are_forgotten_with_their_bid(self):
        self.open_bid(unreadable="BidTexts")
        self.assertEqual(self.data.get_unread_tables(), {"BidTexts"})
        self.data.model.clear_bid()
        self.assertEqual(self.data.get_unread_tables(), frozenset())


if __name__ == "__main__":
    unittest.main()
