import logging
import os
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pyodbc
from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseResult,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ost_visualizer.application.services.project_read_service import ProjectReadService
from ost_visualizer.application.services.project_write_service import WriteReloadResult
from ost_visualizer.domain.entities.cdn_type import CdnType
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.cover_sheet import CoverSheetData, JobStatus
from ost_visualizer.domain.entities.employee import Employee
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyData,
    HierarchyFileEntry,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.mdb.mdb_reader import MdbReader
from ost_visualizer.presentation.components import settings_bar
from ost_visualizer.presentation.coordinators import ui_event_coordinator
from ost_visualizer.presentation.coordinators.sidebar_coordinator import (
    SidebarCoordinator,
)
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.dialogs import edit_condition_dialog
from ost_visualizer.presentation.dialogs.areas_dialog import (
    BidAreaPickerDialog,
    BidAreasDialog,
)
from ost_visualizer.presentation.dialogs.condition_types_dialog import (
    ConditionTypesDialog,
)
from ost_visualizer.presentation.dialogs.cover_sheet.context import CoverSheetContext
from ost_visualizer.presentation.dialogs.cover_sheet.dialog import (
    CoverSheetDialog,
    CoverSheetDialogSources,
)
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialog
from ost_visualizer.presentation.dialogs.job_statuses_dialog import JobStatusesDialog
from ost_visualizer.presentation.dialogs.layers_dialog import LayersDialog
from ost_visualizer.presentation.dialogs.payroll_class_dialog import (
    PayrollClassListDialog,
)
from ost_visualizer.presentation.handlers import condition_action_handler
from ost_visualizer.presentation.handlers.condition_action_handler import (
    ConditionActionHandler,
)
from ost_visualizer.presentation.main_window import MainWindow
from ost_visualizer.presentation.utils.saved_entry_list import (
    SavedEntryList,
    created_condition_types,
)
from tests.helpers.mdb.import_export_support import (
    _SqliteConnection,
    _SqliteCursor,
)
from tests.helpers.mdb.operations import _SqliteSchema
from tests.helpers.uncertain_save import RecordedSaves
from tests.helpers.workspace_state import make_workspace_state_model
from tests.presentation.dialogs.master_data_support import (
    FakeIconProvider,
    MasterSettingsBar,
)

FILE = "a.mdb"
BID = BidRef(FILE, "7")
AREAS_UNREAD = "The bid areas could not be read."
EMPLOYEES_UNREAD = "The employees could not be read."
STATUSES_UNREAD = "The job statuses could not be read."
TYPES_UNREAD = ("Condition Types", "The condition types could not be read.")
TYPES_NOT_REFRESHED = (
    "Refresh Error",
    (
        "The condition type was created and added to the list, but the rest of the "
        "list could not be refreshed."
    ),
)
LAYERS_NOT_REFRESHED = (
    "Refresh Error",
    (
        "The layer was created and added to the list, but the rest of the list could "
        "not be refreshed."
    ),
)
DEFAULT_LAYERS_NOT_REFRESHED = (
    "Refresh Error",
    (
        "The default layer was created and added to the list, but the rest of the "
        "list could not be refreshed."
    ),
)
LAYERS_UNREAD = ("Layers", "The layers could not be read.")
DEFAULT_LAYERS_UNREAD = ("Default Layers", "The layers could not be read.")
STORED_ENTRY_GONE = {
    "employees": [
        (
            "Cover Sheet",
            (
                "The chosen employee no longer exists. Check the estimator before you "
                "click OK."
            ),
        )
    ],
    "job statuses": [
        (
            "Cover Sheet",
            (
                "The chosen job status no longer exists. Check the job status before "
                "you click OK."
            ),
        )
    ],
}
EDITOR_UNREAD = {
    "": "The layers could not be read.\nThe condition types could not be read.",
    "BidLayers": "The layers could not be read.",
    "CdnTypes": "The condition types could not be read.",
}
EMPTY_THE_TABLE = "DELETE FROM {table}"
NEXT_UID = "SELECT MAX(UID) + 1 FROM {table}"
ADD_A_ROW = "INSERT INTO {table} VALUES ({marks})"
STORED_NAMES = "SELECT Name FROM {table} ORDER BY UID"
DELETE_BY_NAME = "DELETE FROM {table} WHERE Name = ?"
MENU_WINDOWS = {
    "areas": ("open_areas_dialog", BidAreasDialog, "BidAreas", AREAS_UNREAD),
    "employees": (
        "open_employees_dialog",
        EmployeesDialog,
        "Employees",
        EMPLOYEES_UNREAD,
    ),
    "job statuses": (
        "open_job_statuses_dialog",
        JobStatusesDialog,
        "JobStatuses",
        STATUSES_UNREAD,
    ),
    "payroll classes": (
        "open_payroll_classes_dialog",
        PayrollClassListDialog,
        "PayClasses",
        EMPLOYEES_UNREAD,
    ),
}
SHEET_WINDOWS = {
    "areas": ("btn_bid_areas", BidAreasDialog, "BidAreas", AREAS_UNREAD),
    "employees": ("_btn_employees", EmployeesDialog, "Employees", EMPLOYEES_UNREAD),
    "job statuses": (
        "_btn_job_status_picker",
        JobStatusesDialog,
        "JobStatuses",
        STATUSES_UNREAD,
    ),
}


def _driver_error() -> pyodbc.Error:
    return pyodbc.Error("HY000", "driver failure")


class _Cursor(_SqliteCursor):
    unreadable = ""

    def execute(self, query, *params):
        if self.unreadable and f"[{self.unreadable}]" in query:
            raise _driver_error()
        return super().execute(query, *params)


class _AccessFile(MdbReader):
    """The real Access reader over an in-memory file that can become unreadable."""

    def __init__(self, database):
        super().__init__(Mock(), logging.getLogger("test.unreadable_lists"))
        self.database = database
        self.in_use = False
        self.unreadable_table = ""
        self.reads_until_failure = None

    @contextmanager
    def _connection(self, _file_path):
        if self.reads_until_failure is not None:
            self.in_use = self.reads_until_failure <= 0
            self.reads_until_failure -= 1
        if self.in_use:
            raise _driver_error()
        with _SqliteConnection(self.database) as connection:
            cursor = type("Cursor", (_Cursor,), {"unreadable": self.unreadable_table})
            connection.cursor = lambda: cursor(self.database)
            yield connection

    def _schema(self, _connection):
        return _SqliteSchema(self.database)


class UnreadableListTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        for statement in (
            "CREATE TABLE Bids (UID INTEGER, JobStatusUID INTEGER)",
            "INSERT INTO Bids VALUES (7, 1)",
            "CREATE TABLE BidAreas (UID INTEGER, BidUID INTEGER, Name TEXT)",
            "INSERT INTO BidAreas VALUES (1, 7, 'Stored')",
            "CREATE TABLE Employees (UID INTEGER, FirstName TEXT)",
            "INSERT INTO Employees VALUES (1, 'Stored')",
            "CREATE TABLE PayClasses (UID INTEGER, Name TEXT)",
            "INSERT INTO PayClasses VALUES (1, 'Stored')",
            "CREATE TABLE JobStatuses (UID INTEGER, Name TEXT)",
            "INSERT INTO JobStatuses VALUES (1, 'Stored')",
            "CREATE TABLE CdnTypes (UID INTEGER, Name TEXT)",
            "INSERT INTO CdnTypes VALUES (1, 'Stored')",
            (
                "CREATE TABLE BidLayers (UID INTEGER, BidUID INTEGER, Name TEXT,"
                " Show INTEGER, IsTemplate INTEGER, IsLocked INTEGER, Sequence INTEGER)"
            ),
            "INSERT INTO BidLayers VALUES (3, 7, 'Stored', 0, 0, 0, 1)",
        ):
            self.database.execute(statement)
        self.database.commit()
        self.file = _AccessFile(self.database)
        self.bus = EventBus()
        self.messages = []
        self.bus.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message, **_options: self.messages.append(message),
        )
        self.reads = ProjectReadService(
            self.file, logging.getLogger("test.unreadable_lists"), self.bus
        )
        self.shown = []
        for name in ("warning", "critical"):
            box = patch.object(QtWidgets.QMessageBox, name)
            self.addCleanup(box.start().assert_not_called)
            self.addCleanup(box.stop)
        logging.getLogger("test.unreadable_lists").propagate = False

    @contextmanager
    def fresh(self, **case):
        with self.subTest(**case):
            self.messages.clear()
            self.shown.clear()
            yield

    @contextmanager
    def failing(self, table):
        with patch.multiple(
            self.file,
            in_use=not table,
            unreadable_table=table,
        ):
            yield

    def store(self, table, *values):
        """One more stored row, as another program or a successful save adds it."""
        (uid,) = self.database.execute(NEXT_UID.format(table=table)).fetchone()
        marks = ", ".join("?" * (len(values) + 1))
        self.database.execute(
            ADD_A_ROW.format(table=table, marks=marks), (uid, *values)
        )
        return str(uid)

    def answer_saves(self, writes):
        """The write service stores the entry; its reload fails with the file."""

        def saved(value):
            if self.uncertain:
                raise DatabaseCommitError
            return WriteReloadResult(
                value,
                write_success=True,
                reload_success=self.refreshed or not self.file.in_use,
            )

        self.uncertain = False
        self.refreshed = False
        writes.save_condition_types_result.side_effect = lambda _file, changes: saved(
            {new["uid"]: self.store("CdnTypes", new["name"]) for new in changes["new"]}
        )
        writes.insert_layer_result.side_effect = lambda _file, bid, name, after: saved(
            self.store("BidLayers", bid, name, -1, 0, 0, after + 1)
        )
        writes.insert_default_layer_result.side_effect = lambda _file, name, after: (
            saved(self.store("BidLayers", None, name, -1, -1, -1, after + 1))
        )

    @staticmethod
    def rows(window):
        column = window.tree.columnCount() - 1
        items = [
            window.tree.topLevelItem(row)
            for row in range(window.tree.topLevelItemCount())
        ]
        return [
            (str(item.data(0, window._UID_ROLE)), item.text(column)) for item in items
        ]

    @staticmethod
    def type_entry(window, name):
        window._on_new()
        item = window._pending_new_item
        item.setText(window.tree.columnCount() - 1, name)
        if window._pending_new_item is not None:
            window._remove_pending_new_item()

    def add_unread(self, window, name, *, refreshed):
        """Add an entry; the file goes out of reach before or after the refresh."""
        self.refreshed = refreshed
        with self.failing(""):
            self.type_entry(window, name)
        self.refreshed = False

    def layers_after_adding(self, save, refused, open_window):
        """Name, tick and place of each row once the list cannot be read again."""
        self.answer_saves(self.writes)
        if refused:
            save.side_effect = lambda *_args: WriteReloadResult(
                None, write_success=False, reload_success=False
            )
        seen = []

        def during(window):
            with patch.object(self.file, "in_use", not refused):
                self.type_entry(window, "Later")
            with self.failing(""):
                window._reload_items()
            seen.extend(
                (layer.name, box.isChecked(), layer.sequence)
                for layer, box in zip(window._layers, window._checkboxes, strict=True)
            )

        with self.warnings():
            open_window(during)
        return seen

    def saved_entries(self, table):
        """A Qt slot swallows a failed assertion, so it is raised after the window."""
        failures = []

        def during(window):
            try:
                self.use_saved_entries(window, table)
            except AssertionError as failure:
                failures.append(failure)

        return during, failures

    def use_saved_entries(self, window, table):
        """Saves made while the list cannot be read, then a list that can be read."""

        def stored():
            return self.database.execute(STORED_NAMES.format(table=table)).fetchall()

        def reload(*, readable):
            self.file.in_use = not readable
            window._reload_items()
            self.file.in_use = False
            return sorted(self.rows(window))

        before = self.rows(window)
        self.file.in_use = True
        self.type_entry(window, "Later")
        first = str(int(before[0][0]) + 1)
        expected = [*before, (first, "Later")]
        self.assertEqual(sorted(self.rows(window)), expected)
        self.type_entry(window, " LATER ")
        self.assertEqual(sorted(self.rows(window)), expected)
        self.assertEqual(stored(), [("Stored",), ("Later",)])
        self.uncertain = True
        self.type_entry(window, "Uncertain")
        self.uncertain = False
        self.assertEqual(sorted(self.rows(window)), expected)
        self.type_entry(window, "Last")
        self.database.execute(DELETE_BY_NAME.format(table=table), ("Uncertain",))
        last = str(int(first) + 2)
        self.assertEqual(reload(readable=False), [*expected, (last, "Last")])
        self.assertEqual(reload(readable=True), [*expected, (last, "Last")])
        self.assertEqual(reload(readable=False), [*expected, (last, "Last")])
        self.database.execute(DELETE_BY_NAME.format(table=table), ("Later",))
        self.assertEqual(reload(readable=True), [*before, (last, "Last")])
        self.assertEqual(reload(readable=False), [*before, (last, "Last")])

    @contextmanager
    def warnings(self):
        shown = []
        with patch.object(
            QtWidgets.QMessageBox,
            "warning",
            lambda _parent, title, message, *_options: shown.append((title, message)),
        ):
            yield shown


class SavedEntryListTests(unittest.TestCase):
    def test_a_refused_save_creates_no_condition_type(self):
        changes = {"new": [{"uid": "new", "name": "Later"}]}
        self.assertEqual(created_condition_types(changes, {}), [])
        self.assertEqual(
            created_condition_types(changes, {"new": 2}), [CdnType("2", "Later")]
        )

    def test_only_a_list_with_a_saved_entry_stands_in_for_an_unread_one(self):
        answers = [None, None, ["stored"], None]
        told = Mock()
        entries = SavedEntryList(lambda: answers.pop(0), told, ["first"])
        self.assertIsNone(entries.read())
        entries.keep([*entries.entries, "saved"])
        self.assertEqual(entries.read(), ["first", "saved"])
        self.assertEqual(entries.read(), ["stored"])
        self.assertIsNone(entries.read())
        told.assert_called_once_with()

    def test_each_failed_reading_is_told_unless_the_last_message_covers_it(self):
        answers = [None, None, None, None, None, ["stored"], None]
        told = Mock()
        entries = SavedEntryList(lambda: answers.pop(0), told, ["first"])
        entries.note_told()
        entries.keep(["first", "saved"])
        for note, expected in (
            (None, 0),
            (entries.note_closed, 0),
            (None, 1),
            (entries.note_closed, 1),
            (None, 2),
        ):
            if note is not None:
                note()
            self.assertEqual(entries.read(), ["first", "saved"])
            self.assertEqual(told.call_count, expected)
        entries.note_closed()
        self.assertEqual(entries.read(), ["stored"])
        entries.note_closed()
        entries.keep(["stored", "saved"])
        self.assertEqual(entries.read(), ["stored", "saved"])
        self.assertEqual(told.call_count, 3)


class UnreadableListsFromTheMenuTests(UnreadableListTestCase):
    def setUp(self):
        super().setUp()
        self.writes = Mock(name="writes")
        self.writes.uses_sql_collaboration_mutations.return_value = False
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator.event_bus = self.bus
        coordinator.main_window = None
        coordinator.ui_state_manager = SimpleNamespace(get_selected_bid_ref=lambda: BID)
        coordinator.ui_access_manager = SimpleNamespace(
            is_allowed=lambda _feature: True
        )
        hierarchy = HierarchyData(loaded_files=[HierarchyFileEntry(file_path=FILE)])
        coordinator.project_data = SimpleNamespace(
            get_hierarchy=lambda: hierarchy,
            get_area_uids_with_takeoff=set,
        )
        coordinator._project_read_service = self.reads
        coordinator._project_write_service = self.writes
        coordinator._icon_provider = FakeIconProvider()
        coordinator._workspace_state_model = make_workspace_state_model()
        coordinator._editable_master_data_file_path = lambda: FILE
        lease = EditLeaseHandle(FILE, "draft", 1, "edit", "main-window-dialog", ())
        coordinator.request_collaboration_edit = lambda *args, **_options: args[2](
            EditLeaseResult(True, handle=lease)
        )
        coordinator.end_collaboration_edit = lambda _handle: None
        coordinator.recover_uncertain_save = RecordedSaves().recover_uncertain_save
        self.answer_saves(self.writes)
        self.coordinator = coordinator

    def open(self, opener, during=None):
        def show(dialog, _bus):
            self.shown.append((type(dialog), dialog.tree.topLevelItemCount()))
            if during is not None:
                during(dialog)

        with patch.object(ui_event_coordinator, "exec_with_ost_blocking", show):
            getattr(self.coordinator, opener)()

    def test_a_window_whose_list_cannot_be_read_does_not_open(self):
        for name, (opener, _window, table, message) in MENU_WINDOWS.items():
            for unreadable in ("", table):
                with self.fresh(window=name, table=unreadable or "file in use"):
                    with self.failing(unreadable):
                        self.open(opener)
                    self.assertEqual(self.shown, [])
                    self.assertEqual(self.messages, [message])

    def test_a_list_that_becomes_unreadable_before_the_window_is_built(self):
        for name, (opener, _window, _table, message) in MENU_WINDOWS.items():
            with self.fresh(window=name):
                with patch.object(self.file, "reads_until_failure", 1):
                    self.open(opener)
                self.file.in_use = False
                self.assertEqual(self.shown, [])
                self.assertEqual(self.messages, [message])

    def test_a_window_opens_with_the_stored_list(self):
        for name, (opener, window, _table, _message) in MENU_WINDOWS.items():
            with self.fresh(window=name):
                self.open(opener)
                self.assertEqual(self.shown, [(window, 1)])
                self.assertEqual(self.messages, [])

    def test_a_window_opens_when_the_stored_list_is_really_empty(self):
        for name, (opener, window, table, _message) in MENU_WINDOWS.items():
            with self.fresh(window=name):
                self.database.execute(EMPTY_THE_TABLE.format(table=table))
                self.open(opener)
                self.assertEqual(self.shown, [(window, 0)])
                self.assertEqual(self.messages, [])

    def test_an_open_window_keeps_its_rows_when_they_cannot_be_read_again(self):
        for name in ("employees", "payroll classes"):
            opener, window, _table, message = MENU_WINDOWS[name]
            rows = []

            def another_change(dialog, *, rows=rows):
                with self.failing(""):
                    self.bus.publish(
                        AppEvents.REMOTE_MASTER_DATA_CHANGED,
                        database_id=FILE,
                        families=("employees", "pay_classes"),
                    )
                rows.append(dialog.tree.topLevelItemCount())

            with self.fresh(window=name):
                self.open(opener, another_change)
                self.assertEqual(self.shown, [(window, 1)])
                self.assertEqual(rows, [1])
                self.assertEqual(self.messages, [message])

    def test_the_condition_types_window_does_not_open_when_they_cannot_be_read(self):
        for case, options in {
            "file in use": {"in_use": True},
            "table unreadable": {"unreadable_table": "CdnTypes"},
            "unreadable before the window is built": {"reads_until_failure": 1},
        }.items():
            with self.fresh(case=case), self.warnings() as warnings:
                with patch.multiple(self.file, **{"in_use": False, **options}):
                    self.open("open_condition_types_dialog")
                self.assertEqual(self.shown, [])
                self.assertEqual(warnings, [TYPES_UNREAD])

    def test_the_condition_types_window_opens_when_they_can_be_read(self):
        self.open("open_condition_types_dialog")
        self.database.execute("DELETE FROM CdnTypes")
        self.open("open_condition_types_dialog")
        self.assertEqual(
            self.shown, [(ConditionTypesDialog, 1), (ConditionTypesDialog, 0)]
        )

    def test_open_condition_types_keep_their_rows_when_they_cannot_be_read_again(self):
        seen = []

        def add_two(dialog):
            for name, in_use in (("Later", False), ("Unseen", True)):
                with patch.object(self.file, "in_use", in_use):
                    self.assertTrue(dialog.create_condition_type(name))
                seen.append(
                    [
                        dialog.tree.topLevelItem(row).text(0)
                        for row in range(dialog.tree.topLevelItemCount())
                    ]
                )

        with self.warnings() as warnings:
            self.open("open_condition_types_dialog", add_two)
        self.assertEqual(seen, [["Later", "Stored"], ["Later", "Stored", "Unseen"]])
        self.assertEqual(warnings, [TYPES_NOT_REFRESHED])

    def test_condition_types_without_an_added_entry_tell_each_failed_reading(self):
        rows = []

        def lose_the_file(window):
            for _attempt in range(2):
                with self.failing(""):
                    window._reload_items()
                rows.append(self.rows(window))

        with self.warnings() as warnings:
            self.open("open_condition_types_dialog", lose_the_file)
        self.assertEqual(rows, [[("1", "Stored")]] * 2)
        self.assertEqual(warnings, [TYPES_UNREAD, TYPES_UNREAD])

    def test_a_type_saved_while_the_list_cannot_be_read_is_shown(self):
        with self.warnings():
            self.open(
                "open_condition_types_dialog",
                lambda window: self.use_saved_entries(window, "CdnTypes"),
            )
        self.assertEqual(self.shown, [(ConditionTypesDialog, 1)])

    def test_a_default_layer_saved_while_the_list_cannot_be_read_is_shown(self):
        self.database.execute(
            "UPDATE BidLayers SET BidUID = NULL, IsTemplate = -1, IsLocked = -1"
        )
        with self.warnings():
            self.open(
                "open_default_layers_dialog",
                lambda window: self.use_saved_entries(window, "BidLayers"),
            )
        self.assertEqual(self.shown, [(LayersDialog, 1)])

    def test_one_added_entry_is_told_once_and_a_later_failure_again(self):
        self.database.execute(
            "INSERT INTO BidLayers VALUES (4, NULL, 'Shared', 1, -1, -1, 2)"
        )
        for opener, first, unread in (
            ("open_condition_types_dialog", TYPES_NOT_REFRESHED, TYPES_UNREAD),
            (
                "open_default_layers_dialog",
                DEFAULT_LAYERS_NOT_REFRESHED,
                DEFAULT_LAYERS_UNREAD,
            ),
        ):
            for refreshed in (False, True):
                told = unread if refreshed else first
                seen = []

                def use(window, *, refreshed=refreshed, seen=seen):
                    for name in ("Later", "Last"):
                        self.add_unread(window, name, refreshed=refreshed)
                        seen.append(len(warnings))
                    with self.failing(""):
                        window._reload_items()

                with (
                    self.subTest(opener=opener, refreshed=refreshed),
                    self.warnings() as warnings,
                ):
                    self.open(opener, use)
                    self.assertEqual(seen, [1, 2])
                    self.assertEqual(warnings, [told, told, unread])
                for table in ("CdnTypes", "BidLayers"):
                    for name in ("Later", "Last"):
                        self.database.execute(
                            DELETE_BY_NAME.format(table=table), (name,)
                        )

    def test_only_a_stored_default_layer_joins_an_unreadable_list_ticked(self):
        self.database.execute(
            "UPDATE BidLayers SET BidUID = NULL, IsTemplate = -1, IsLocked = -1"
        )
        for refused, added in ((True, []), (False, [("Later", True, 2)])):
            with self.subTest(refused=refused):
                seen = self.layers_after_adding(
                    self.writes.insert_default_layer_result,
                    refused,
                    lambda during: self.open("open_default_layers_dialog", during),
                )
                self.assertEqual(seen, [("Stored", False, 1), *added])

    def test_the_default_layers_window_does_not_open_when_they_cannot_be_read(self):
        for case, options in {
            "file in use": {"in_use": True},
            "table unreadable": {"unreadable_table": "BidLayers"},
        }.items():
            with self.fresh(case=case), self.warnings() as warnings:
                with patch.multiple(self.file, **options):
                    self.open("open_default_layers_dialog")
                self.assertEqual(self.shown, [])
                self.assertEqual(warnings, [DEFAULT_LAYERS_UNREAD])

    def test_the_default_layers_window_opens_when_they_can_be_read(self):
        self.database.execute(
            "INSERT INTO BidLayers VALUES (4, 0, 'Shared', 1, 1, 0, 2)"
        )
        self.open("open_default_layers_dialog")
        self.database.execute("DELETE FROM BidLayers")
        self.open("open_default_layers_dialog")
        self.assertEqual(self.shown, [(LayersDialog, 1), (LayersDialog, 0)])

    def test_open_default_layers_keep_their_rows_when_they_cannot_be_read_again(self):
        rows = []

        def lose_the_file(window):
            with self.failing(""):
                window._reload_items()
            rows.append(window.tree.topLevelItemCount())

        self.database.execute(
            "INSERT INTO BidLayers VALUES (4, 0, 'Shared', 1, 1, 0, 2)"
        )
        with self.warnings() as warnings:
            self.open("open_default_layers_dialog", lose_the_file)
        self.assertEqual(rows, [1])
        self.assertEqual(warnings, [LAYERS_UNREAD])


class UnreadableListsFromTheConditionEditorTests(UnreadableListTestCase):
    def setUp(self):
        super().setUp()
        self.writes = Mock(name="writes")
        self.writes.uses_sql_collaboration_mutations.return_value = False
        self.answer_saves(self.writes)
        bid = SimpleNamespace(measure_base=0)
        lease = EditLeaseHandle(FILE, "draft", 1, "edit", "condition-sidebar", ())
        self.condition = Condition(
            uid="5", name="Wall", cdn_type_uid="1", layer_uid="3"
        )
        conditions = {"5": self.condition}
        sidebar = QtWidgets.QWidget()
        sidebar.collect_ordered_condition_uids = lambda: ["5"]
        self.addCleanup(delete, sidebar)
        self.handler = ConditionActionHandler(
            coordinator=SimpleNamespace(
                ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
                conditions_sidebar=sidebar,
                main_window=SimpleNamespace(icon_provider=FakeIconProvider()),
                event_bus=self.bus,
                flush_deferred_for_file=lambda _file_path: True,
                request_collaboration_edit=lambda _file, _resources, resolved, **_options: (
                    resolved(EditLeaseResult(True, handle=lease))
                ),
                recover_uncertain_save=RecordedSaves().recover_uncertain_save,
                show_saved_layer=Mock(name="show_saved_layer"),
            ),
            project_write_service=self.writes,
            project_read_service=self.reads,
            project_data=SimpleNamespace(
                get_bid=lambda _bid_ref: bid,
                get_stored_layer_name=lambda _uid: "",
                get_current_bid=lambda: bid,
                get_bid_conditions=lambda: conditions,
                get_bid_condition_folders=dict,
                get_all_takeoffs=list,
                is_current_bid_locked=lambda: False,
            ),
            ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: BID),
            workspace_state_model=make_workspace_state_model(),
        )

        self.openers = {
            "Create Condition": self.handler.on_create_requested,
            "Edit Condition Properties": lambda: self.handler.on_edit_requested(["5"]),
        }

    def edit(self, use, opener="Create Condition"):
        with patch.object(
            condition_action_handler,
            "exec_with_ost_blocking",
            lambda editor, _bus: use(editor),
        ):
            self.openers[opener]()

    def assert_nothing_written(self):
        writes = [
            call
            for call in self.writes.method_calls
            if call[0] != "uses_sql_collaboration_mutations"
        ]
        self.assertEqual(writes, [])

    def open_layers(self, editor, during=lambda _window: None):
        def show(window):
            self.shown.append(window.tree.topLevelItemCount())
            during(window)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(edit_condition_dialog.LayersDialog, "exec", show):
            editor._layer_picker_btn.click()

    def test_the_editor_does_not_open_when_one_of_its_lists_cannot_be_read(self):
        for opener in self.openers:
            for unreadable, message in EDITOR_UNREAD.items():
                with self.fresh(opener=opener, table=unreadable or "file in use"):
                    with self.warnings() as warnings, self.failing(unreadable):
                        self.edit(self.shown.append, opener)
                    self.assertEqual(self.shown, [])
                    self.assertEqual(warnings, [(opener, message)])
        self.assert_nothing_written()

    def test_the_sql_editor_does_not_open_without_the_layers_of_the_bid(self):
        self.writes.uses_sql_collaboration_mutations.return_value = True
        data = self.handler._project_data
        data.get_cdn_types = dict
        data.get_bid_layer_snapshot = list
        data.get_layer_uids_in_use = set
        lease = EditLeaseHandle(FILE, "draft", 1, "edit", "condition-sidebar", ())
        coordinator = self.handler._coordinator
        coordinator.request_collaboration_edit = lambda *args, **_options: args[2](
            EditLeaseResult(True, handle=lease)
        )
        coordinator.end_collaboration_edit = Mock(name="end_edit")
        for opener in self.openers:
            for unread in (True, False):
                data.are_bid_layers_unread = lambda state=unread: state
                with (
                    self.fresh(opener=opener, unread=unread),
                    self.warnings() as warnings,
                ):
                    self.edit(self.shown.append, opener)
                    self.assertEqual(len(self.shown), 0 if unread else 1)
                    self.assertEqual(
                        warnings, [(opener, LAYERS_UNREAD[1])] if unread else []
                    )
        self.assertEqual(coordinator.end_collaboration_edit.call_count, 2)

        def use(editor):
            data.are_bid_layers_unread = lambda: True
            with self.fresh(window="Layers"), self.warnings() as warnings:
                self.open_layers(editor)
                self.assertEqual(self.shown, [])
                self.assertEqual(warnings, [LAYERS_UNREAD])

        self.edit(use)
        self.assert_nothing_written()

    def test_the_editor_opens_with_the_stored_lists(self):
        fields = []
        self.edit(
            lambda editor: fields.append(
                (editor._type_edit.text(), editor._layer_edit.text())
            ),
            "Edit Condition Properties",
        )
        self.assertEqual(fields, [("Stored", "Stored")])
        self.assert_nothing_written()

    def test_the_editor_opens_when_its_lists_are_really_empty(self):
        for table in ("CdnTypes", "BidLayers"):
            self.database.execute(EMPTY_THE_TABLE.format(table=table))
        for opener in self.openers:
            with self.fresh(opener=opener):
                self.edit(self.shown.append, opener)
                self.assertEqual(len(self.shown), 1)

    def test_the_layers_window_does_not_open_when_they_cannot_be_read(self):
        def use(editor):
            for unreadable in ("", "BidLayers"):
                with self.fresh(table=unreadable or "file in use"):
                    with self.warnings() as warnings, self.failing(unreadable):
                        self.open_layers(editor)
                    self.assertEqual(self.shown, [])
                    self.assertEqual(warnings, [LAYERS_UNREAD])

        self.edit(use)
        self.assert_nothing_written()

    def test_the_layers_window_opens_when_they_can_be_read_or_are_really_empty(self):
        def use(editor):
            self.open_layers(editor)
            self.database.execute("DELETE FROM BidLayers")
            self.open_layers(editor)

        self.edit(use)
        self.assertEqual(self.shown, [1, 0])

    def test_the_open_layers_window_keeps_its_rows_when_they_cannot_be_read_again(self):
        rows = []

        def lose_the_file(window):
            with self.failing(""):
                window._reload_items()
            rows.append(window.tree.topLevelItemCount())

        with self.warnings() as warnings:
            self.edit(lambda editor: self.open_layers(editor, lose_the_file))
        self.assertEqual(rows, [1])
        self.assertEqual(warnings, [LAYERS_UNREAD])

    def test_a_typed_layer_is_not_looked_for_in_a_list_that_cannot_be_read(self):
        def use(editor):
            editor._layer_edit.setText("Later")
            with self.failing("BidLayers"):
                self.assertIs(editor._resolve_layer_uid(), False)
            self.assertEqual(editor._layer_edit.text(), "Later")
            self.database.execute(
                "INSERT INTO BidLayers VALUES (4, 7, 'Later', -1, 0, 0, 2)"
            )
            self.assertEqual(editor._resolve_layer_uid(), "4")
            with self.failing("BidLayers"):
                self.assertEqual(editor._resolve_layer_uid(), "4")

        with self.warnings() as warnings:
            self.edit(use)
        self.assertEqual(warnings, [LAYERS_UNREAD])

    def test_a_typed_layer_that_does_not_exist_is_refused(self):
        def use(editor):
            editor._layer_edit.setText("Missing")
            self.assertIs(editor._resolve_layer_uid(), False)

        with self.warnings() as warnings:
            self.edit(use)
        ((title, message),) = warnings
        self.assertEqual(title, "Layer Not Found")
        self.assertIn("Missing", message)

    def open_types(self, editor, during=lambda _window: None):
        def show(window):
            self.shown.append(window.tree.topLevelItemCount())
            during(window)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(edit_condition_dialog.ConditionTypesDialog, "exec", show):
            editor._type_picker_btn.click()

    def test_the_window_does_not_open_when_they_cannot_be_read(self):
        def use(editor):
            for unreadable in ("", "CdnTypes"):
                with self.fresh(table=unreadable or "file in use"):
                    with self.warnings() as warnings, self.failing(unreadable):
                        self.open_types(editor)
                    self.assertEqual(self.shown, [])
                    self.assertEqual(warnings, [TYPES_UNREAD])

        self.edit(use)
        self.writes.save_condition_types_result.assert_not_called()

    def test_the_window_opens_when_they_can_be_read_or_are_really_empty(self):
        def use(editor):
            self.open_types(editor)
            self.database.execute("DELETE FROM CdnTypes")
            self.open_types(editor)

        self.edit(use)
        self.assertEqual(self.shown, [1, 0])

    def test_the_open_window_keeps_its_rows_when_they_cannot_be_read_again(self):
        rows = []

        def lose_the_file(window):
            self.file.in_use = True
            self.assertTrue(window.create_condition_type("Unseen"))
            self.file.in_use = False
            rows.append(window.tree.topLevelItemCount())

        with self.warnings() as warnings:
            self.edit(lambda editor: self.open_types(editor, lose_the_file))
        self.assertEqual(self.shown, [1])
        self.assertEqual(rows, [2])
        self.assertEqual(warnings, [TYPES_NOT_REFRESHED])

    def test_a_type_saved_while_the_list_cannot_be_read_is_shown(self):
        during, failures = self.saved_entries("CdnTypes")
        with self.warnings():
            self.edit(lambda editor: self.open_types(editor, during))
        self.assertEqual(failures, [])
        self.assertEqual(self.shown, [1])

    def test_a_typed_type_saved_while_the_list_cannot_be_read_is_found_again(self):
        def use(editor):
            for typed, unreadable in (
                ("Later", True),
                (" LATER ", True),
                ("later", False),
            ):
                self.file.in_use = unreadable
                editor._type_edit.setText("")
                editor._type_edit_identity_uid = None
                editor._type_edit_identity_name = ""
                editor._type_edit.setText(typed)
                self.assertEqual(editor._resolve_condition_type_uid(), "2")
            self.file.in_use = False
            self.open_types(editor, lambda window: names.extend(self.rows(window)))

        names = []
        with (
            self.warnings() as warnings,
            patch.object(
                edit_condition_dialog, "confirm_not_found", lambda *_a, **_k: True
            ),
        ):
            self.edit(use)
        self.assertEqual(sorted(names), [("1", "Stored"), ("2", "Later")])
        self.assertEqual(warnings, [TYPES_NOT_REFRESHED])
        self.writes.save_condition_types_result.assert_called_once()

    def test_one_added_entry_is_told_once_also_when_its_window_closes(self):
        for open_window, first, unread in (
            (self.open_types, TYPES_NOT_REFRESHED, TYPES_UNREAD),
            (self.open_layers, LAYERS_NOT_REFRESHED, LAYERS_UNREAD),
        ):
            for refreshed in (False, True):

                def add(window, *, refreshed=refreshed):
                    self.add_unread(window, "Later", refreshed=refreshed)
                    self.file.in_use = True

                def use(editor, *, open_window=open_window, add=add):
                    open_window(editor, add)
                    self.file.in_use = False

                with (
                    self.subTest(window=open_window.__name__, refreshed=refreshed),
                    self.warnings() as warnings,
                ):
                    self.edit(use)
                    self.assertEqual(warnings, [unread if refreshed else first])
                for table in ("CdnTypes", "BidLayers"):
                    self.database.execute(
                        DELETE_BY_NAME.format(table=table), ("Later",)
                    )

    def test_a_later_failure_of_a_list_with_an_added_entry_is_told_again(self):
        for open_window, first, unread in (
            (self.open_types, TYPES_NOT_REFRESHED, TYPES_UNREAD),
            (self.open_layers, LAYERS_NOT_REFRESHED, LAYERS_UNREAD),
        ):

            def add(window):
                self.file.in_use = True
                self.type_entry(window, "Later")

            def change(window):
                window._reload_items()

            told = []

            def use(editor, *, open_window=open_window, steps=(add, change), told=told):
                add, change = steps
                for during in (add, lambda _window: None, change):
                    open_window(editor, during)
                    told.append(len(warnings))
                self.file.in_use = False

            with (
                self.subTest(window=open_window.__name__),
                self.warnings() as warnings,
            ):
                self.edit(use)
                self.assertEqual(warnings, [first, unread, unread, unread])
                self.assertEqual(told, [1, 2, 4])

    def test_a_typed_type_is_told_once_and_the_opened_list_again(self):
        def use(editor):
            self.file.in_use = True
            editor._type_edit.setText("Later")
            self.assertEqual(editor._resolve_condition_type_uid(), "2")
            told.extend(warnings)
            self.open_types(editor)
            self.file.in_use = False

        told = []
        with (
            self.warnings() as warnings,
            patch.object(
                edit_condition_dialog, "confirm_not_found", lambda *_a, **_k: True
            ),
        ):
            self.edit(use)
        self.assertEqual(told, [TYPES_NOT_REFRESHED])
        self.assertEqual(warnings, [TYPES_NOT_REFRESHED, TYPES_UNREAD])

    def test_a_layer_saved_while_the_list_cannot_be_read_is_shown(self):
        during, failures = self.saved_entries("BidLayers")
        with self.warnings():
            self.edit(lambda editor: self.open_layers(editor, during))
        self.assertEqual(failures, [])
        self.assertEqual(self.shown, [1])
        self.assertEqual(
            [
                call.args
                for call in self.handler._coordinator.show_saved_layer.mock_calls
            ],
            [(BID, "4", "Later", 1), (BID, "6", "Last", 2)],
        )

    def test_only_a_stored_layer_joins_an_unreadable_list_ticked(self):
        for refused, added in ((True, []), (False, [("Later", True, 2)])):
            with self.subTest(refused=refused):
                seen = self.layers_after_adding(
                    self.writes.insert_layer_result,
                    refused,
                    lambda during: self.edit(
                        lambda editor: self.open_layers(editor, during)
                    ),
                )
                self.assertEqual(seen, [("Stored", False, 1), *added])

    def test_a_layer_saved_and_read_again_is_not_told_to_the_panel(self):
        with self.warnings() as warnings:
            self.edit(
                lambda editor: self.open_layers(
                    editor, lambda window: self.type_entry(window, "Later")
                )
            )
        self.assertEqual(warnings, [])
        self.handler._coordinator.show_saved_layer.assert_not_called()


class UnreadableListsFromTheCoverSheetTests(UnreadableListTestCase):
    def sheet(self, *, new_project=False, **data):
        sheet = CoverSheetDialog(
            FakeIconProvider(),
            None,
            CoverSheetData("7", "1", "Job", "1", "", "", "1", "", **data),
            make_workspace_state_model(),
            context=None
            if new_project
            else CoverSheetContext(self.reads, Mock(name="writes"), BID, Mock()),
            create_mode=new_project,
            sources=CoverSheetDialogSources(
                event_bus=self.bus,
                database_id=FILE,
                reload_job_statuses_fn=lambda: self.reads.get_job_statuses(FILE),
                reload_employees_fn=lambda: self.reads.get_employees_and_pay_classes(
                    FILE
                ),
            )
            if new_project
            else CoverSheetDialogSources(event_bus=self.bus, database_id=FILE),
        )
        self.addCleanup(delete, sheet)
        self.addCleanup(sheet.reject)
        return sheet

    def stored_sheet(self, **options):
        return self.sheet(
            job_statuses=[JobStatus("1", "Stored")],
            employees=[Employee("1", first_name="Stored")],
            **options,
        )

    def open(self, sheet, button, window, during=None):
        def show(child):
            self.shown.append((type(child), child.tree.topLevelItemCount()))
            if during is not None:
                during(child)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(window, "exec", show):
            getattr(sheet, button).click()

    def test_a_window_whose_list_cannot_be_read_does_not_open(self):
        sheet = self.stored_sheet()
        for name, (button, window, table, message) in SHEET_WINDOWS.items():
            for unreadable in ("", table):
                with self.fresh(window=name, table=unreadable or "file in use"):
                    with self.failing(unreadable):
                        self.open(sheet, button, window)
                    self.assertEqual(self.shown, [])
                    self.assertEqual(self.messages, [message])
        self.assertEqual(sheet.combo_job_status.currentText(), "Stored")
        self.assertEqual(sheet.combo_estimator.currentText(), "Stored")

    def test_a_new_project_started_without_its_lists_opens_them_when_readable(self):
        sheet = self.sheet(new_project=True)
        for name in ("employees", "job statuses"):
            button, window, _table, message = SHEET_WINDOWS[name]
            with self.subTest(name):
                self.messages.clear()
                self.shown.clear()
                self.file.in_use = True
                self.open(sheet, button, window)
                self.assertEqual(self.shown, [])
                self.assertEqual(self.messages, [message])
                self.file.in_use = False
                self.open(sheet, button, window)
                self.assertEqual(self.shown, [(window, 1)])

    def test_a_window_opens_with_the_stored_list(self):
        sheet = self.stored_sheet()
        for name, (button, window, _table, _message) in SHEET_WINDOWS.items():
            with self.fresh(window=name):
                self.open(sheet, button, window)
                self.assertEqual(self.shown, [(window, 1)])
                self.assertEqual(self.messages, [])

    def test_a_window_opens_when_the_stored_list_is_really_empty(self):
        sheet = self.stored_sheet()
        for name, (button, window, table, _message) in SHEET_WINDOWS.items():
            with self.fresh(window=name), self.warnings() as warnings:
                self.database.execute(EMPTY_THE_TABLE.format(table=table))
                self.open(sheet, button, window)
                self.assertEqual(self.shown, [(window, 0)])
                self.assertEqual(self.messages, [])
                self.assertEqual(warnings, STORED_ENTRY_GONE.get(name, []))

    def test_the_sheet_keeps_its_lists_when_they_cannot_be_read_again(self):
        def lose_the_file(_child):
            self.file.in_use = True

        for name, combo in (
            ("employees", "combo_estimator"),
            ("job statuses", "combo_job_status"),
        ):
            button, window, _table, message = SHEET_WINDOWS[name]
            with self.subTest(name):
                self.file.in_use = False
                sheet = self.stored_sheet()
                self.messages.clear()
                self.shown.clear()
                self.open(sheet, button, window, lose_the_file)
                self.assertEqual(self.shown, [(window, 1)])
                self.assertEqual(self.messages, [message])
                field = getattr(sheet, combo)
                self.assertEqual(field.currentText(), "Stored")
                self.assertEqual(field.count(), 1)

    def test_an_open_window_keeps_its_rows_when_they_cannot_be_read_again(self):
        for name in ("employees", "job statuses"):
            button, window, _table, _message = SHEET_WINDOWS[name]
            sheet = self.stored_sheet()
            rows = []

            def another_change(child, *, rows=rows):
                self.file.in_use = True
                self.bus.publish(
                    AppEvents.REMOTE_MASTER_DATA_CHANGED,
                    database_id=FILE,
                    families=("employees", "pay_classes", "job_statuses"),
                )
                self.file.in_use = False
                rows.append(child.tree.topLevelItemCount())

            with self.subTest(name):
                self.open(sheet, button, window, another_change)
                self.assertEqual(rows, [1])
                self.assertEqual(sheet.combo_estimator.currentText(), "Stored")
                self.assertEqual(sheet.combo_job_status.currentText(), "Stored")


class UnreadableAreasOfTheSettingsBarTests(UnreadableListTestCase):
    def setUp(self):
        super().setUp()
        page = SimpleNamespace()
        self.bar = MasterSettingsBar(
            FakeIconProvider(),
            event_bus=self.bus,
            area_callbacks=settings_bar.SettingsBarAreaCallbacks(
                load_areas_fn=self.reads.get_bid_areas,
                load_areas_to_edit_fn=self.reads.get_bid_areas_to_edit,
                save_areas_fn=lambda *_args, **_options: None,
            ),
            refresh_areas_fn=lambda *_args: None,
            ui_access_manager=SimpleNamespace(is_allowed=lambda _feature: True),
            get_page_fn=lambda _uid: page,
        )
        self.addCleanup(delete, self.bar)
        self.bar.load_bid_areas(BID)
        self.bar.load_page("page-1", 1.0, 1.0, "")
        self.bar.set_interactive(True)
        self.messages.clear()

    def open(self):
        with patch.object(
            settings_bar,
            "exec_with_ost_blocking",
            lambda dialog, *_args: (
                self.shown.append((type(dialog), dialog.tree.topLevelItemCount()))
                or QtWidgets.QDialog.DialogCode.Rejected
            ),
        ):
            self.bar._on_area_browse()

    def test_the_area_window_does_not_open_when_the_areas_cannot_be_read(self):
        for unreadable in ("", "BidAreas"):
            with self.fresh(table=unreadable or "file in use"):
                with self.failing(unreadable):
                    self.open()
                self.assertEqual(self.shown, [])
                self.assertEqual(self.messages, [AREAS_UNREAD])

    def test_the_area_window_opens_with_the_stored_areas(self):
        self.open()
        self.assertEqual(self.shown, [(BidAreaPickerDialog, 1)])
        self.assertEqual(self.messages, [])

    def test_the_area_window_opens_when_there_are_really_no_areas(self):
        self.database.execute("DELETE FROM BidAreas")
        self.open()
        self.assertEqual(self.shown, [(BidAreaPickerDialog, 0)])
        self.assertEqual(self.messages, [])

    def test_the_bar_shows_no_areas_when_a_bid_is_loaded_without_them(self):
        self.assertIn("1", self.bar.area_combo._area_items)
        self.file.in_use = True
        self.bar.load_bid_areas(BID)
        self.assertEqual(self.messages, [AREAS_UNREAD])
        self.assertEqual(self.bar.area_combo._area_items, {})
        self.assertFalse(self.bar.area_combo.isEnabled())


class ListsThatAreOnlyShownTests(UnreadableListTestCase):
    def setUp(self):
        super().setUp()
        self.file.in_use = True

    def test_the_status_menu_of_the_project_tree_is_empty(self):
        window = SimpleNamespace(
            _project_write_service=SimpleNamespace(
                uses_sql_collaboration_mutations=lambda _file_path: False
            ),
            _project_read_service=self.reads,
        )
        self.assertEqual(MainWindow._get_project_tree_job_statuses(window, FILE), [])
        self.assertEqual(self.messages, [STATUSES_UNREAD])

    def test_the_summary_is_shown_without_area_names(self):
        for known, told in ((False, [AREAS_UNREAD]), (True, [])):
            with self.fresh(known=known):
                self.assertEqual(self.summary_areas(known), [])
                self.assertEqual(self.messages, told)

    def summary_areas(self, known):
        project = SimpleNamespace(
            are_bid_areas_unread=lambda: known,
            get_current_bid_ref=lambda: BID,
            get_bid=lambda _bid_ref: None,
            get_bid_conditions=dict,
            get_bid_condition_folders=dict,
            get_all_takeoffs=list,
            get_all_pages=list,
        )
        summary = Mock()
        coordinator = SidebarCoordinator(
            self.reads,
            SimpleNamespace(
                get_selected_bid_ref=lambda: BID,
                state=SimpleNamespace(grayscale_enabled=False),
            ),
            project,
        )
        coordinator.condition_summary_tab = Mock()
        coordinator._condition_summary_service = summary
        coordinator.load_condition_summary()
        return summary.build_summary.call_args.kwargs["areas"]
