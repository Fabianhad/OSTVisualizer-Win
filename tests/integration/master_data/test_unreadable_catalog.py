import logging
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pyodbc
from PySide6 import QtWidgets

import tests.integration.surfaces.test_presentation as surfaces
from ost_visualizer.application.dtos.unread_tables import unread_records_message
from ost_visualizer.infrastructure.mdb.mdb_reader import MdbReader
from ost_visualizer.infrastructure.mdb.schema_compatibility import MdbReadError
from ost_visualizer.presentation.components import settings_bar
from ost_visualizer.presentation.dialogs.areas_dialog import BidAreasDialog
from tests.helpers.mdb.import_export_support import _SqliteConnection, _SqliteCursor
from tests.integration.master_data import (
    test_unreadable_bid_data as bid_data,
    test_unreadable_lists as lists,
)

FILE = lists.FILE
TABLES_AND_COLUMNS = (True, True)
ONLY_COLUMNS = (False, True)
ONLY_TABLES = (True, False)
AREAS_WARNING = (
    "Bid Areas Unavailable",
    "The bid areas could not be loaded. Close and reopen the database, then try again.",
)
WINDOWS = {
    "areas": ("open_areas_dialog", "BidAreas", lists.AREAS_UNREAD),
    "employees": ("open_employees_dialog", "Employees", lists.EMPLOYEES_UNREAD),
    "job statuses": (
        "open_job_statuses_dialog",
        "JobStatuses",
        lists.STATUSES_UNREAD,
    ),
    "payroll classes": (
        "open_payroll_classes_dialog",
        "PayClasses",
        lists.EMPLOYEES_UNREAD,
    ),
    "condition types": (
        "open_condition_types_dialog",
        "CdnTypes",
        lists.TYPES_UNREAD,
    ),
    "default layers": (
        "open_default_layers_dialog",
        "BidLayers",
        lists.DEFAULT_LAYERS_UNREAD,
    ),
}
SHEET_FAMILIES = {
    "JobStatuses": {"job_statuses"},
    "Employees": {"employees"},
    "PayClasses": {"employees"},
    "BidPageFolders": {"pages"},
}


class _CatalogCursor(_SqliteCursor):
    tables_fail = False
    columns_fail_for = ""

    def tables(self, **_options):
        if self.tables_fail:
            raise lists._driver_error()
        return self.execute(
            "SELECT name AS table_name FROM sqlite_master WHERE type = 'table'"
        )

    def columns(self, table):
        if table == self.columns_fail_for:
            raise lists._driver_error()
        return super().columns(table)


class _CatalogFile(MdbReader):
    """The real Access reader and schema inspector over an in-memory file."""

    def __init__(self, database):
        super().__init__(object(), logging.getLogger("test.unreadable_lists"))
        self.database = database
        self.cursor_options = {}

    @contextmanager
    def _connection(self, _file_path):
        with _SqliteConnection(self.database) as connection:
            cursor = type("Cursor", (_CatalogCursor,), self.cursor_options)
            connection.cursor = lambda: cursor(self.database)
            yield connection

    @contextmanager
    def failing(self, table, reads):
        tables_fail, columns_fail = reads
        options = {
            "tables_fail": tables_fail,
            "columns_fail_for": table if columns_fail else "",
        }
        with patch.object(self, "cursor_options", options):
            yield


class UnlistedTableTests(lists.UnreadableListTestCase):
    def over_the_catalog(self, fixture):
        fixture.setUpClass()
        case = fixture()
        self.addCleanup(case.doCleanups)
        with patch.object(lists, "_AccessFile", _CatalogFile):
            case.setUp()
        case.database.commit()
        self.file = case.file
        return case

    def menu(self):
        case = self.over_the_catalog(lists.UnreadableListsFromTheMenuTests)
        case.database.execute(
            "INSERT INTO BidLayers VALUES (4, 0, 'Shared', 1, 1, 0, 2)"
        )
        case.database.commit()
        return case

    def open(self, case, opener):
        case.messages.clear()
        case.shown.clear()
        with case.warnings() as warnings:
            case.open(opener)
        return [rows for _window, rows in case.shown], case.messages + warnings

    def test_a_window_does_not_open_when_its_table_cannot_be_listed(self):
        case = self.menu()
        for name, (opener, table, message) in WINDOWS.items():
            for reads in (TABLES_AND_COLUMNS, ONLY_COLUMNS):
                with self.subTest(window=name, reads=reads):
                    with self.file.failing(table, reads):
                        self.assertEqual(self.open(case, opener), ([], [message]))
                    self.assertEqual(self.open(case, opener), ([1], []))

    def test_a_window_opens_with_its_rows_when_only_the_table_names_fail(self):
        case = self.menu()
        for name, (opener, table, _message) in WINDOWS.items():
            with self.subTest(window=name), self.file.failing(table, ONLY_TABLES):
                self.assertEqual(self.open(case, opener), ([1], []))

    def test_a_table_an_older_file_does_not_have_is_an_empty_list(self):
        case = self.menu()
        for name, (opener, table, _message) in WINDOWS.items():
            with self.subTest(window=name):
                case.database.execute(f"DROP TABLE {table}")
                self.assertEqual(self.open(case, opener), ([0], []))

    def test_a_new_project_is_not_started_without_its_data(self):
        case = self.over_the_catalog(bid_data.UnreadableDataOfANewProjectTests)
        for table, message in bid_data.NEW_PROJECT_UNREAD.items():
            for reads in (TABLES_AND_COLUMNS, ONLY_COLUMNS) if table else ():
                with self.subTest(table=table, reads=reads):
                    with self.file.failing(table, reads):
                        self.assertEqual(case.new_project(), [("New Project", message)])
                    self.assertEqual(case.shown, [])
        self.assertEqual(case.new_project(), [])
        case.database.execute("DROP TABLE Settings")
        self.assertEqual(case.new_project(), [])
        self.assertEqual(
            case.shown, [(11.0, 1, "40", 1, 1, 1), (42.0, 0, "1", 1, 1, 1)]
        )

    def test_the_cover_sheet_knows_what_could_not_be_read(self):
        case = self.over_the_catalog(bid_data.PanelsOfABidTestCase)
        case.database.execute(
            "CREATE TABLE BidPageFolders (UID INTEGER, BidUID INTEGER, Name TEXT)"
        )
        for table, families in SHEET_FAMILIES.items():
            for reads in (TABLES_AND_COLUMNS, ONLY_COLUMNS):
                with (
                    self.subTest(table=table, reads=reads),
                    self.file.failing(table, reads),
                ):
                    data = case.reads.get_cover_sheet_data(FILE, "7")
                    self.assertEqual(data.unread_families, families)
        for table in SHEET_FAMILIES:
            case.database.execute(f"DROP TABLE {table}")
        data = case.reads.get_cover_sheet_data(FILE, "7")
        self.assertEqual(data.unread_families, frozenset())
        with self.file.failing("Bids", TABLES_AND_COLUMNS):
            self.assertIsNone(case.reads.get_cover_sheet_data(FILE, "7"))

    def test_the_areas_read_after_a_save_are_never_taken_for_empty(self):
        case = self.menu()
        with (
            self.file.failing("BidAreas", TABLES_AND_COLUMNS),
            self.assertRaises(pyodbc.Error),
        ):
            case.reads.get_area_family(FILE, "7")
        self.assertEqual(len(case.reads.get_area_family(FILE, "7")), 1)

    def assert_refused_until_listed(self, case, table, message, show):
        for reads in (TABLES_AND_COLUMNS, ONLY_COLUMNS):
            with self.subTest(table=table, reads=reads):
                case.messages.clear()
                case.shown.clear()
                with self.file.failing(table, reads), case.warnings() as warnings:
                    show()
                self.assertEqual(case.shown, [])
                self.assertEqual(case.messages + warnings, [message])
        case.messages.clear()
        case.shown.clear()
        show()
        self.assertEqual(len(case.shown), 1)
        self.assertEqual(case.messages, [])

    def test_the_areas_window_of_the_cover_sheet_does_not_open_without_them(self):
        case = self.over_the_catalog(lists.UnreadableListsFromTheCoverSheetTests)
        sheet = case.stored_sheet()
        self.assert_refused_until_listed(
            case,
            "BidAreas",
            lists.AREAS_UNREAD,
            lambda: case.open(sheet, "btn_bid_areas", BidAreasDialog),
        )

    def test_the_condition_editor_does_not_open_without_the_layers(self):
        case = self.over_the_catalog(lists.UnreadableListsFromTheConditionEditorTests)
        for opener in case.openers:
            self.assert_refused_until_listed(
                case,
                "BidLayers",
                (opener, lists.LAYERS_UNREAD[1]),
                lambda opener=opener: case.edit(case.shown.append, opener),
            )
        case.assert_nothing_written()

    def test_the_layers_window_does_not_open_without_the_layers(self):
        case = self.over_the_catalog(lists.UnreadableListsFromTheConditionEditorTests)
        case.edit(
            lambda editor: self.assert_refused_until_listed(
                case,
                "BidLayers",
                lists.LAYERS_UNREAD,
                lambda: case.open_layers(editor),
            )
        )
        case.assert_nothing_written()

    def toolbar(self, case):
        surfaces.SceneControlPresentationTests.setUpClass()
        surface = surfaces.SceneControlPresentationTests()
        self.addCleanup(surface.doCleanups)
        bundle, _zoom = surface._main_components(case.reads, case.writes)
        bar = bundle.central_widget.findChild(settings_bar.SettingsBar)
        bar._access = SimpleNamespace(is_allowed=lambda _feature: True)
        page = object()
        bar._get_page_fn = lambda _uid: page
        bar.load_bid_areas(lists.BID)
        bar.load_page("1", 1.0, 1.0, "1")
        bar.set_interactive(True)
        changes = []
        bar.area_change_requested.connect(lambda *args: changes.append(args))
        return bar, changes

    def test_the_areas_window_of_the_toolbar_does_not_open_without_them(self):
        case = self.menu()
        bar, changes = self.toolbar(case)

        def show(window, _bus):
            case.shown.append(window.tree.topLevelItemCount())
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(settings_bar, "exec_with_ost_blocking", show):
            self.assert_refused_until_listed(
                case, "BidAreas", lists.AREAS_UNREAD, bar._on_area_browse
            )
        self.assertEqual(changes, [])
        self.assertEqual(bar.area_combo.currentText(), "Stored")

    def test_the_toolbar_keeps_the_page_area_when_the_table_is_no_longer_listed(self):
        case = self.menu()
        bar, changes = self.toolbar(case)
        for answer in (
            QtWidgets.QDialog.DialogCode.Rejected,
            QtWidgets.QDialog.DialogCode.Accepted,
        ):
            with self.subTest(answer=answer), case.warnings() as warnings:
                failing = self.file.failing("BidAreas", TABLES_AND_COLUMNS)

                def leave(_window, _bus, *, answer=answer, failing=failing):
                    failing.__enter__()
                    return answer

                with patch.object(settings_bar, "exec_with_ost_blocking", leave):
                    bar._on_area_browse()
                failing.__exit__(None, None, None)
                self.assertEqual(warnings, [AREAS_WARNING])
                self.assertEqual(changes, [])
                self.assertEqual(bar.area_combo.currentText(), "Stored")

    def test_a_bid_opens_at_the_next_try_after_a_table_could_not_be_listed(self):
        case = self.over_the_catalog(bid_data.PanelsOfABidTestCase)
        for table in ("BidAreas", "BidLayers", "CdnTypes", "BidConditionFolders"):
            with self.subTest(table=table):
                with (
                    self.file.failing(table, TABLES_AND_COLUMNS),
                    self.assertRaises(MdbReadError) as unread,
                ):
                    case.loader.execute(case.selected)
                self.assertEqual(str(unread.exception), unread_records_message(""))
                case.coordinator._takeoff_workspace_bid_ref = None
                self.assertEqual(case.open_bid(), [])
                self.assertEqual(case.layer_names(), ["Stored"])
                self.assertEqual(case.folders(), ["Stored"])
                self.assertEqual(len(case.conditions._available_condition_types), 1)
                self.assertEqual(len(case.data.get_bid_area_snapshot()), 1)
