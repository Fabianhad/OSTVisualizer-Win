import datetime as dt
import os
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pyodbc
from PySide6 import QtCore, QtTest, QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    DatabaseMutationResult,
    MutationOutcomeStatus,
    QueuedMutationResult,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.project_write_service import (
    ProjectWriteService,
)
from ost_visualizer.domain.entities.employee import Employee
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.infrastructure.mdb.components.serialization import encode_text_blob
from ost_visualizer.infrastructure.mdb.components.settings_operations import (
    SettingsOperationsMixin,
)
from ost_visualizer.presentation.controllers import menu_controller as menu_module
from ost_visualizer.presentation.controllers.menu_controller import MenuController
from ost_visualizer.presentation.dialogs.cover_sheet.dialog import (
    CoverSheetDialog,
    CoverSheetDialogSources,
)
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialog
from ost_visualizer.presentation.dialogs.job_statuses_dialog import JobStatusesDialog
from ost_visualizer.presentation.handlers import cover_sheet_handler as module
from ost_visualizer.presentation.handlers.cover_sheet_handler import (
    CoverSheetHandler,
    CoverSheetHandlerServices,
)
from ost_visualizer.presentation.texts import (
    PROJECT_WRITE_HANDLER_MESSAGE_THE_CHANGE_WAS_SAVED_BUT_THE,
)
from tests.helpers.uncertain_save import RecordedSaves
from tests.helpers.workspace_state import (
    make_workspace_state_model,
)
from tests.integration.ai_takeoff import access_app_support as support
from tests.presentation.dialogs.cover_sheet.path_support import (
    CoverSheetDialog as _path_support_CoverSheetDialog,
    _app as _path_support__app,
    _cover_sheet_data as _path_support__cover_sheet_data,
    _FakeCoverSheetDialog as _path_support__FakeCoverSheetDialog,
    _FakeIconProvider as _path_support__FakeIconProvider,
    _first_page_update as _path_support__first_page_update,
    _path_editor as _path_support__path_editor,
)


class SaveProjectionCoverSheetPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def tearDown(self):
        self.app.processEvents()

    def test_original_source_rejection_keeps_cover_sheet_draft_retryable_and_snapshot_unchanged(
        self,
    ):
        queued = []
        errors = []
        handler = CoverSheetHandler.__new__(CoverSheetHandler)
        handler.window = None
        handler._write_service = SimpleNamespace(
            queue_cover_sheet_save=lambda database_id, bid_uid, updates, callback: (
                queued.append((updates, callback)) or 1
            )
        )
        handler._ui_event_coordinator = SimpleNamespace(
            present_queued_mutation_error=lambda database_id, title, result: (
                errors.append((title, result.message))
            )
        )
        original = _path_support__cover_sheet_data(
            image_path="original.tif", overlay_image_path="overlay.tif"
        )
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            original,
            sources=CoverSheetDialogSources(
                save_cover_sheet_async_fn=lambda updates, completed: (
                    handler._save_cover_sheet_async(
                        BidRef("database", "7"), updates, completed
                    )
                )
            ),
        )
        try:
            item = dialog.plan_tree.topLevelItem(0)
            for path in ("replacement.tif", ""):
                editor = _path_support__path_editor(dialog, item, 4)
                editor.begin_path_edit()
                editor.setText(path)
                editor.editingFinished.emit()
                dialog.accept()
                self.assertTrue(dialog._operation_pending)
                before = len(errors)
                queued[-1][1](
                    QueuedMutationResult(
                        database_id="database",
                        runtime_generation=1,
                        operation_id="00000000-0000-0000-0000-000000000001",
                        outcome_status=MutationOutcomeStatus.REJECTED,
                        message="Original source save rejected",
                    )
                )
                self.assertFalse(dialog._operation_pending)
                self.assertFalse(dialog._save_done)
                self.assertEqual(
                    _path_support__first_page_update(dialog)["image_path"], path
                )
                self.assertEqual(
                    original.pages_without_folder[0].image_path, "original.tif"
                )
                self.assertEqual(len(errors), before + 1)
                self.assertEqual(
                    errors[-1], ("Cover Sheet", "Original source save rejected")
                )
            dialog.accept()
            queued[-1][1](
                QueuedMutationResult(
                    database_id="database",
                    runtime_generation=1,
                    operation_id="00000000-0000-0000-0000-000000000001",
                    outcome_status=MutationOutcomeStatus.COMMITTED,
                )
            )
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(len(errors), 2)
        finally:
            dialog.reject()
            dialog.deleteLater()

    def test_cover_sheet_close_publishes_one_refresh_for_bulk_delete(self):
        calls = []

        class WriteGuard:
            def blocks_active_locked_bid_write(self, *_args):
                return False

        class SaveCoverSheet:
            def execute(self, db_path, bid_uid, updates):
                calls.append(("save", db_path, bid_uid, updates))
                return True

        class EventBus:
            def publish(self, event_type, **payload):
                calls.append(("publish", event_type, payload))

        class ReadService:
            def get_cover_sheet_data(self, _file_path, _bid_uid):
                return _path_support__cover_sheet_data()

            def get_employee_uids_in_use(self, _file_path):
                return set()

            def get_pages_with_takeoffs(self, _file_path, _bid_uid):
                return set()

            def get_pages_with_delete_content(self, _file_path, _bid_uid):
                return set()

        class ProjectData:
            def is_current_bid_locked(self):
                return False

            def get_assigned_area_uids_with_stored_takeoff(self):
                return set()

        class UiState:
            def get_selected_bid_ref(self):
                return BidRef("bid.mdb", "7")

        class Access:
            def is_allowed(self, _feature):
                return True

            def has_license(self):
                return True

        class DeferredPersistence:
            def flush_for_file(self, file_path):
                calls.append(("flush", file_path))
                return True

        class Infrastructure:
            def get_pdf_page_sizes(self, _path):
                return []

        class FakeDialog(_path_support__FakeCoverSheetDialog):
            def get_updates(self):
                return {"deleted_page_uids": [str(index) for index in range(1, 226)]}

        event_bus = EventBus()
        write_service = ProjectWriteService.__new__(ProjectWriteService)
        write_service.uses_sql_collaboration_mutations = lambda _database_id: False
        write_service._bid_write_guard = WriteGuard()
        write_service._save_cover_sheet = SaveCoverSheet()
        write_service._project_data = SimpleNamespace(
            find_listed_name=lambda *_args, **_kwargs: None,
            find_listed_file=lambda _path: None,
        )
        write_service._reload_database = lambda file_path: (
            calls.append(("reload", file_path)) or True
        )
        write_service._event_bus = event_bus
        write_service.logger = mock.Mock()
        write_service._mutation_executor = SimpleNamespace(
            execute=lambda request, operation: DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED,
                value=operation(
                    SimpleNamespace(
                        record=lambda resource, change_operation, *, changed_fields=(), payload="": (
                            None
                        )
                    )
                ),
            )
        )
        write_service._session_registry = SimpleNamespace(
            get=lambda _database_id: "",
            lock_tokens=lambda _database_id, _resources: (),
            retained_lock_tokens=lambda _database_id, _resources: (),
        )
        write_service._concurrency_tokens = SimpleNamespace(
            mutation_scope=lambda _database_id: nullcontext(),
            ensure_resources_loaded=lambda _database_id, _resources: None,
            expected_versions=lambda _database_id, _resources: (),
            apply_result=lambda _database_id, _versions: None,
        )
        write_service._database_capability_service = SimpleNamespace(
            is_editable=lambda _locator, resource=None: True
        )
        handler = CoverSheetHandler(
            window=object(),
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=ProjectData(),
                project_read_service=ReadService(),
                project_write_service=write_service,
                infrastructure_provider=Infrastructure(),
                event_bus=event_bus,
                ui_state_manager=UiState(),
                ui_access_manager=Access(),
                deferred_persistence_manager=DeferredPersistence(),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        handler.set_ui_event_coordinator(RecordedSaves())

        with (
            mock.patch.object(module, "CoverSheetDialog", FakeDialog),
            mock.patch.object(
                module,
                "exec_with_ost_blocking",
                side_effect=lambda dialog, _bus: self.assertTrue(
                    dialog.save(dialog.get_updates())
                ),
            ),
        ):
            handler.open_cover_sheet()
        self.assertEqual([call[0] for call in calls].count("save"), 1)
        self.assertEqual([call[0] for call in calls].count("flush"), 1)
        self.assertEqual([call[0] for call in calls].count("reload"), 1)
        # Pending visual state is flushed before the write, the write receives the
        # full 225-page delete set for the selected bid, and the reload follows it.
        self.assertEqual(
            [call[0] for call in calls], ["flush", "save", "reload", "publish"]
        )
        self.assertEqual(calls[0], ("flush", "bid.mdb"))
        self.assertEqual(
            calls[1],
            (
                "save",
                "bid.mdb",
                "7",
                {"deleted_page_uids": [str(index) for index in range(1, 226)]},
            ),
        )
        self.assertEqual(calls[2], ("reload", "bid.mdb"))
        publish_calls = [call for call in calls if call[0] == "publish"]
        self.assertEqual(len(publish_calls), 1)
        self.assertIs(publish_calls[0][1], AppEvents.DATABASE_REFRESHED)
        self.assertEqual(
            publish_calls[0][2],
            {
                "file_path": "bid.mdb",
                "image_sources_unchanged": False,
                "mesh_scene_unchanged": False,
                "page_scale_uids": (),
            },
        )
        self.assertTrue(
            all(
                value is None
                for value in FakeDialog.instance.async_save_functions.values()
            )
        )
        self.assertTrue(FakeDialog.instance.deleted)


_SET_BID_COLUMN_SQL = "UPDATE [Bids] SET [{column}]=?"


def _driver_error() -> pyodbc.Error:
    return pyodbc.Error("HY000", "Could not update; currently locked.")


class _AccessCoverSheet:
    """The real dialog, handler, menu controller and services on a generated
    Access file. Only the modal loop is replaced: the test drives the dialog."""

    def __init__(self, container, path, ref):
        self.path = str(path)
        self.ref = ref
        self.service = container.get("project_write_service")
        self.data = container.get("project_data_service")
        self.read = container.get("project_read_service")
        self.event_bus = container.get("event_bus")
        self.window = QtWidgets.QWidget()
        self.errors = []
        self.warnings = []
        self.dialog = None
        provider = SimpleNamespace(get_pdf_page_sizes=lambda _path: [])
        access = SimpleNamespace(
            is_allowed=lambda _feature: True,
            has_license=lambda: True,
            can_create_bid=lambda _path, _project: True,
        )
        deferred = SimpleNamespace(flush_for_file=lambda _path: True)
        self.handler = CoverSheetHandler(
            window=self.window,
            icon_provider=_path_support__FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=self.data,
                project_read_service=self.read,
                project_write_service=self.service,
                infrastructure_provider=provider,
                event_bus=self.event_bus,
                ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: ref),
                ui_access_manager=access,
                deferred_persistence_manager=deferred,
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        self.saves = RecordedSaves()
        self.handler.set_ui_event_coordinator(self.saves)
        menu = MenuController.__new__(MenuController)
        menu.handlers = SimpleNamespace(ui_event=self.saves)
        menu.window = self.window
        menu.icon_provider = _path_support__FakeIconProvider()
        menu.ui_access_manager = access
        menu.project_data = self.data
        menu.config_service = None
        menu._event_bus = self.event_bus
        menu._project_read_service = self.read
        menu._project_write_service = self.service
        menu._deferred_persistence = deferred
        menu._infrastructure_provider = provider
        menu._workspace_state_model = make_workspace_state_model()
        self.menu = menu

    def _run(self, start, drive):
        def execute(dialog):
            self.dialog = dialog
            dialog.show()
            drive(dialog)
            return dialog.result()

        def record(shown):
            def show(parent, title, message, _exc=None, **_options):
                shown.append((title, message))

            return show

        with (
            mock.patch.object(CoverSheetDialog, "exec", execute),
            mock.patch.object(module, "show_error", record(self.errors)),
            mock.patch.object(
                module, "show_warning", record(self.warnings), create=True
            ),
            mock.patch.object(menu_module, "show_error", record(self.errors)),
            mock.patch.object(menu_module, "show_warning", record(self.warnings)),
        ):
            start()

    def open(self, drive):
        self._run(self.handler.open_cover_sheet, drive)

    def new_bid(self, drive, project_uid=None):
        self._run(lambda: self.menu.new_project_at(self.path, project_uid), drive)

    def rows(self):
        connection = support.access._connect_mdb(Path(self.path))
        try:
            cursor = connection.cursor()
            return [
                [tuple(row) for row in cursor.execute(sql).fetchall()]
                for sql in (
                    (
                        "SELECT [UID],[JobName],[TakeoffIncrements],[JobStatusUID]"
                        " FROM [Bids] ORDER BY [UID]"
                    ),
                    "SELECT [Name] FROM [BidPageFolders] ORDER BY [UID]",
                    "SELECT [Name] FROM [BidPages] ORDER BY [UID]",
                )
            ]
        finally:
            connection.close()


class _AccessCoverSheetFixture(unittest.TestCase):
    @contextmanager
    def _app(self, pages=(("P", 42, 30, 1, 48),), prepare=lambda _path: None):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with support.temporary_home() as home:
            path = Path(home) / "generated.mdb"
            bid_uid, _pages, _condition = support.seed_access_bid(path, pages)
            prepare(path)
            with support.configured_app(Path(home), path, bid_uid) as (container, ref):
                sheet = _AccessCoverSheet(container, path, ref)
                try:
                    yield sheet
                finally:
                    sheet.window.deleteLater()
                    app.processEvents()


class AccessCoverSheetSaveBeforeCloseTests(_AccessCoverSheetFixture):
    """The save runs before the dialog closes, so a failure loses no typed value."""

    @staticmethod
    def _type(dialog):
        dialog.edit_project_name.setText("Typed job")
        dialog.edit_notes.setPlainText("Typed notes")
        dialog.edit_takeoff_increments.setText("2.5")
        dialog._new_folder_btn.click()
        ((folder, _parent),) = dialog._new_folder_items.values()
        dialog.plan_tree.closePersistentEditor(folder, 0)
        folder.setText(0, "Typed folder")
        dialog.plan_tree.setCurrentItem(folder)
        dialog._add_btn.click()
        page = folder.child(0)
        page.setText(1, "Typed page")
        dialog.plan_tree.setCurrentItem(page)
        dialog._tab_widget.setCurrentIndex(1)
        return page

    @staticmethod
    def _fail_after_the_rows():
        real = SettingsOperationsMixin._save_cover_sheet_pages

        def fail(writer, *args):
            real(writer, *args)
            raise _driver_error()

        return mock.patch.object(
            SettingsOperationsMixin, "_save_cover_sheet_pages", fail
        )

    def _assert_open(self, dialog):
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog._operation_pending)
        self.assertTrue(dialog.ok_button.isEnabled())
        self.assertTrue(dialog.edit_notes.isEnabled())

    @support.in_access_child
    def test_a_failed_save_keeps_every_value_and_the_retry_saves_once(self):
        with self._app() as sheet:
            before = sheet.rows()

            def drive(dialog):
                page = self._type(dialog)
                typed = dialog.get_updates()
                with self._fail_after_the_rows():
                    dialog.ok_button.click()
                    self._assert_open(dialog)
                    self.assertEqual(len(sheet.errors), 1)
                    self.assertEqual(sheet.rows(), before)
                    self.assertEqual(dialog.get_updates(), typed)
                    self.assertIs(dialog.plan_tree.currentItem(), page)
                    self.assertEqual(dialog._tab_widget.currentIndex(), 1)
                    dialog.ok_button.click()
                    self._assert_open(dialog)
                    self.assertEqual(len(sheet.errors), 2)
                dialog.ok_button.click()
                self.assertFalse(dialog.isVisible())
                dialog.accept()

            sheet.open(drive)
            self.assertEqual(
                {title for title, _message in sheet.errors}, {"Cover Sheet"}
            )
            self.assertTrue(
                sheet.errors[0][1].startswith("Failed to save cover sheet data.")
            )
            self.assertEqual(sheet.warnings, [])
            bids, folders, pages = sheet.rows()
            self.assertEqual([row[1:3] for row in bids], [("Typed job", 2.5)])
            self.assertEqual(folders, [("Typed folder",)])
            self.assertEqual(pages, [("P",), ("Typed page",)])

    @support.in_access_child
    def test_cancel_x_and_escape_after_a_failed_save_store_nothing(self):
        with self._app() as sheet:
            before = sheet.rows()
            for leave in (
                lambda dialog: dialog.cancel_button.click(),
                lambda dialog: dialog.close(),
                lambda dialog: QtTest.QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape),
            ):
                sheet.errors.clear()

                def drive(dialog, leave=leave):
                    self._type(dialog)
                    with self._fail_after_the_rows():
                        dialog.ok_button.click()
                    self._assert_open(dialog)
                    leave(dialog)
                    self.assertFalse(dialog.isVisible())

                sheet.open(drive)
                self.assertEqual(len(sheet.errors), 1)
                self.assertEqual(sheet.rows(), before)

    @support.in_access_child
    def test_a_stored_save_whose_refresh_fails_closes_and_never_saves_twice(self):
        def raising(**_payload):
            raise _driver_error()

        with self._app() as sheet:
            for expected, refresh in (
                (1, "reload"),
                (2, "subscriber"),
            ):
                sheet.warnings.clear()

                def drive(dialog, refresh=refresh):
                    self._type(dialog)
                    if refresh == "reload":
                        broken = mock.patch.object(
                            sheet.service, "_reload_database", return_value=False
                        )
                    else:
                        sheet.event_bus.subscribe(AppEvents.DATABASE_REFRESHED, raising)
                        broken = nullcontext()
                    with broken:
                        dialog.ok_button.click()
                        self.assertFalse(dialog.isVisible())
                        dialog.ok_button.click()
                        dialog.accept()
                    if refresh != "reload":
                        sheet.event_bus.unsubscribe(
                            AppEvents.DATABASE_REFRESHED, raising
                        )

                with self.subTest(refresh=refresh):
                    sheet.open(drive)
                    self.assertEqual(sheet.errors, [])
                    self.assertEqual(
                        sheet.warnings,
                        [
                            (
                                "Refresh Error",
                                PROJECT_WRITE_HANDLER_MESSAGE_THE_CHANGE_WAS_SAVED_BUT_THE,
                            )
                        ],
                    )
                    _bids, folders, pages = sheet.rows()
                    self.assertEqual(folders, [("Typed folder",)] * expected)
                    self.assertEqual(pages, [("P",)] + [("Typed page",)] * expected)

    @support.in_access_child
    def test_nothing_pressed_while_the_save_runs_closes_or_saves_again(self):
        with self._app() as sheet:
            attempts = []
            real = SettingsOperationsMixin.save_cover_sheet

            def save(writer, *args):
                attempts.append(1)
                dialog = sheet.dialog
                self.assertTrue(dialog.isVisible())
                self.assertFalse(dialog.ok_button.isEnabled())
                dialog.ok_button.click()
                dialog.accept()
                dialog.reject()
                self.assertFalse(dialog.close())
                QtTest.QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
                self.assertTrue(dialog.isVisible())
                return real(writer, *args)

            def drive(dialog):
                self._type(dialog)
                with mock.patch.object(
                    SettingsOperationsMixin, "save_cover_sheet", save
                ):
                    dialog.ok_button.click()
                self.assertFalse(dialog.isVisible())

            sheet.open(drive)
            self.assertEqual(attempts, [1])
            self.assertEqual(sheet.errors, [])
            self.assertEqual(sheet.rows()[1], [("Typed folder",)])

    @support.in_access_child
    def test_a_failed_new_bid_keeps_the_values_and_the_retry_creates_one_bid(self):
        with self._app() as sheet:
            before = sheet.rows()

            def drive(dialog):
                self._type(dialog)
                typed = dialog.get_updates()
                with mock.patch.object(
                    sheet.service._create_bid, "execute", side_effect=_driver_error()
                ):
                    dialog.ok_button.click()
                self._assert_open(dialog)
                self.assertEqual(
                    sheet.errors, [("New Project", "Failed to create bid.")]
                )
                self.assertEqual(sheet.rows(), before)
                self.assertEqual(dialog.get_updates(), typed)
                dialog.ok_button.click()
                self.assertFalse(dialog.isVisible())

            sheet.new_bid(drive)
            self.assertEqual(len(sheet.errors), 1)
            self.assertEqual(sheet.warnings, [])
            bids, folders, _pages = sheet.rows()
            self.assertEqual([row[1] for row in bids], [before[0][0][1], "Typed job"])
            self.assertEqual(folders, [("Typed folder",)])

    @staticmethod
    def _projects_of_the_bids(sheet):
        rows = support.dump_tables(sheet.path)["Bids"]
        return [str(row["BidProjectUID"]) for row in rows]

    @support.in_access_child
    def test_a_new_bid_is_created_after_the_pickers_stored_and_reloaded(self):
        def add_status(picker):
            picker._on_new_with_name("Quoted")
            picker.btn_select.click()
            return picker.result()

        def choose_employee(picker):
            picker.tree.setCurrentItem(picker.tree.topLevelItem(0))
            picker.btn_select.click()
            return picker.result()

        with self._app() as sheet:
            project = sheet.service.create_project(sheet.path, "Pier")
            sheet.service.save_employees_result(
                sheet.path,
                {
                    "new": [
                        Employee(uid="n1", first_name="Alice", last_name="Stone"),
                    ]
                },
            )

            def drive(dialog):
                dialog._btn_job_status_picker.click()
                dialog._btn_employees.click()
                self.assertEqual(dialog.combo_job_status.currentText(), "Quoted")
                self.assertEqual(dialog.combo_estimator.currentText(), "Alice Stone")
                dialog.ok_button.click()
                self.assertFalse(dialog.isVisible(), sheet.errors)

            with (
                mock.patch.object(JobStatusesDialog, "exec", add_status),
                mock.patch.object(EmployeesDialog, "exec", choose_employee),
            ):
                for count, target in ((2, None), (3, project)):
                    with self.subTest(target=target):
                        sheet.new_bid(drive, target)
                        self.assertEqual((sheet.errors, sheet.warnings), ([], []))
                        self.assertEqual(len(sheet.rows()[0]), count)
            self.assertEqual(self._projects_of_the_bids(sheet)[-1], project)

    @support.in_access_child
    def test_a_new_bid_is_refused_when_its_project_was_deleted_meanwhile(self):
        with self._app() as sheet:
            project = sheet.service.create_project(sheet.path, "Pier")
            before = sheet.rows()

            def drive(dialog):
                self.assertTrue(sheet.service.delete_projects(sheet.path, [project]))
                dialog.ok_button.click()
                self._assert_open(dialog)

            sheet.new_bid(drive, project)
            self.assertEqual(sheet.errors, [("New Project", "Failed to create bid.")])
            self.assertEqual(sheet.rows(), before)

    @support.in_access_child
    def test_a_created_bid_whose_refresh_fails_closes_and_is_created_once(self):
        with self._app() as sheet:

            def drive(dialog):
                self._type(dialog)
                with mock.patch.object(
                    sheet.service, "_reload_database", return_value=False
                ):
                    dialog.ok_button.click()
                    self.assertFalse(dialog.isVisible())
                    dialog.ok_button.click()
                    dialog.accept()

            sheet.new_bid(drive)
            self.assertEqual(sheet.errors, [])
            self.assertEqual([title for title, _m in sheet.warnings], ["Refresh Error"])
            self.assertIn("The bid was created", sheet.warnings[0][1])
            self.assertEqual(len(sheet.rows()[0]), 2)

    @support.in_access_child
    def test_the_locked_sheet_saves_its_status_before_it_closes(self):
        with self._app() as sheet:
            statuses = sheet.service.save_job_statuses(
                sheet.path,
                {
                    "new": [
                        {"uid": "n1", "name": "Closed", "locked": True},
                        {"uid": "n2", "name": "Open", "locked": False},
                    ]
                },
            )
            closed, opened = statuses.value["n1"], statuses.value["n2"]
            self.assertTrue(
                sheet.service.update_bid_job_status(
                    sheet.path, sheet.ref.bid_uid, closed
                )
            )
            sheet.data.set_current_bid_locked(True)

            def choose(dialog):
                dialog.combo_job_status.setCurrentIndex(
                    dialog.combo_job_status.findText("Open")
                )

            def fail_then_retry(dialog):
                choose(dialog)
                with mock.patch.object(
                    sheet.service._update_bid_job_status,
                    "execute",
                    side_effect=_driver_error(),
                ):
                    dialog.ok_button.click()
                self.assertTrue(dialog.isVisible())
                self.assertEqual(dialog.combo_job_status.currentText(), "Open")
                self.assertEqual(len(sheet.errors), 1)
                self.assertIn("Failed to save job status.", sheet.errors[0][1])
                self.assertNotIn("currently locked.", sheet.errors[0][1])
                with mock.patch.object(
                    sheet.service, "_reload_database", return_value=False
                ):
                    dialog.ok_button.click()
                self.assertFalse(dialog.isVisible())

            sheet.open(fail_then_retry)
            self.assertEqual(len(sheet.errors), 1)
            self.assertEqual(
                [title for title, _message in sheet.warnings], ["Refresh Error"]
            )
            self.assertEqual(str(sheet.rows()[0][0][3]), str(opened))

            def unchanged(dialog):
                dialog.ok_button.click()
                self.assertFalse(dialog.isVisible())

            with mock.patch.object(
                sheet.service, "save_bid_job_status_result"
            ) as update:
                sheet.open(unchanged)
            update.assert_not_called()
            self.assertEqual(len(sheet.errors), 1)


class AccessCoverSheetSavesOnlyChangesTests(_AccessCoverSheetFixture):
    """OK stores the fields the person changed and leaves every other column alone."""

    BID: ClassVar[dict] = {
        "BidDate": dt.datetime(2026, 3, 15, 18, 45, 20),
        "JobName": " Harbor ",
        "JobID": " J 7 ",
        "BidNo": 3,
        "PageWidth": 48.0,
        "PageHeight": 36.0,
        "ScaleStyle": 9,
        "ScaleFactor1": 0.2,
        "ScaleFactor2": 12.0,
        "MeasureBase": 2,
        "TakeoffIncrements": None,
        "EstimatorUID": 998,
        "JobStatusUID": 11,
    }

    def _stored(self, **bid):
        values = {**self.BID, **bid}

        def prepare(path):
            connection = support.access._connect_mdb(path)
            try:
                cursor = connection.cursor()
                for uid, name, locked in ((11, "Open", 0), (12, "Won", 0)):
                    cursor.execute(
                        "INSERT INTO [JobStatuses] ([UID], [Name], [Locked], "
                        "[Sequence]) VALUES (?, ?, ?, ?)",
                        (uid, name, locked, uid),
                    )
                cursor.execute(
                    "INSERT INTO [Employees] ([UID], [FirstName], [LastName]) "
                    "VALUES (33, 'Alice', 'Stone')"
                )
                for column, value in values.items():
                    cursor.execute(_SET_BID_COLUMN_SQL.format(column=column), value)
                cursor.execute(
                    "UPDATE [Bids] SET [Notes]=?", encode_text_blob("one\r\ntwo")
                )
                cursor.execute(
                    "UPDATE [BidPages] SET [Sequence]=[UID]*4, [Index1]=0, "
                    "[SheetNo]=NULL"
                )
                connection.commit()
            finally:
                connection.close()

        return self._app([("P", 42, 30, 1, 48), ("Q", 42, 30, 1, 48)], prepare)

    def _changed_columns(self, sheet, edit):
        def drive(dialog):
            edit(dialog)
            dialog.ok_button.click()
            self.assertFalse(dialog.isVisible(), sheet.errors)

        before = support.dump_tables(sheet.path)
        sheet.open(drive)
        self.assertEqual((sheet.errors, sheet.warnings), ([], []))
        after = support.dump_tables(sheet.path)
        self.assertEqual(
            {table: len(rows) for table, rows in before.items()},
            {table: len(rows) for table, rows in after.items()},
        )
        return {
            (table, index, column): new[column]
            for table, rows in after.items()
            for index, (old, new) in enumerate(zip(before[table], rows, strict=True))
            for column in new
            if new[column] != old[column]
        }

    @support.in_access_child
    def test_each_edited_field_alone_changes_the_file(self):
        def choose(combo, text):
            index = combo.findText(text)
            self.assertGreaterEqual(index, 0, text)
            combo.setCurrentIndex(index)

        def page(dialog, number=0):
            return dialog.plan_tree.topLevelItem(number)

        def scale_second_page(dialog):
            _kind, uid = page(dialog, 1).data(0, dialog._ITEM_ROLE)
            dialog._page_rows[uid].scale_factor2 = 96.0

        def bid(**columns):
            return {("Bids", 0, column): value for column, value in columns.items()}

        edits = (
            ("nothing", lambda _dialog: None, {}),
            (
                "notes",
                lambda dialog: dialog.edit_notes.setPlainText("three"),
                bid(Notes=encode_text_blob("three")),
            ),
            (
                "date",
                lambda dialog: dialog.date_edit.setDate(QtCore.QDate(2027, 4, 16)),
                bid(BidDate=dt.datetime(2027, 4, 16, 18, 45, 20)),
            ),
            (
                "time",
                lambda dialog: choose(dialog.combo_time, "4:00 PM"),
                bid(BidDate=dt.datetime(2027, 4, 16, 16, 0)),
            ),
            (
                "job number",
                lambda dialog: dialog.edit_job_id.setText("J 7 "),
                bid(JobID="J 7"),
            ),
            (
                "bid number",
                lambda dialog: dialog.edit_bid_no.setText("4"),
                bid(BidNo=4),
            ),
            (
                "status",
                lambda dialog: choose(dialog.combo_job_status, "Won"),
                bid(JobStatusUID=12),
            ),
            (
                "increments",
                lambda dialog: dialog.edit_takeoff_increments.setText("2.5"),
                bid(TakeoffIncrements=2.5),
            ),
            (
                "page name",
                lambda dialog: page(dialog).setText(1, "Lobby"),
                {("BidPages", 0, "Name"): "Lobby"},
            ),
            (
                "page scale",
                scale_second_page,
                {("BidPages", 1, "ScaleFactor2"): 96.0},
            ),
            (
                "scale",
                lambda dialog: choose(dialog.combo_pref_scale, '1/4" = 1\' 0"'),
                bid(ScaleFactor1=0.25),
            ),
            (
                "page size",
                lambda dialog: choose(dialog.combo_pref_page_size, 'D (24.0" x 36.0")'),
                bid(PageWidth=36.0, PageHeight=24.0),
            ),
            (
                "estimator",
                lambda dialog: choose(dialog.combo_estimator, "Alice Stone"),
                bid(EstimatorUID=33),
            ),
            (
                "name",
                lambda dialog: dialog.edit_project_name.setText(" Pier "),
                bid(JobName="Pier"),
            ),
        )
        with self._stored() as sheet:
            for name, edit, expected in edits:
                with self.subTest(name):
                    self.assertEqual(self._changed_columns(sheet, edit), expected)

    @support.in_access_child
    def test_an_unusable_number_is_refused_and_the_corrected_one_is_stored(self):
        cases = (
            ("edit_bid_no", ("12A", "-5"), "4", ("BidNo", 4)),
            ("edit_takeoff_increments", ("abc", "nan"), "2.5", None),
        )
        with self._stored(TakeoffIncrements=2.5) as sheet:
            for name, refused, corrected, stored in cases:
                shown = []

                def edit(
                    dialog,
                    name=name,
                    refused=refused,
                    corrected=corrected,
                    shown=shown,
                ):
                    field = getattr(dialog, name)
                    before = support.dump_tables(sheet.path)
                    with mock.patch.object(
                        QtWidgets.QMessageBox,
                        "warning",
                        lambda _parent, _title, message, *_options: shown.append(
                            message
                        ),
                    ):
                        for text in refused:
                            field.setText(text)
                            dialog.ok_button.click()
                            self.assertTrue(dialog.isVisible())
                            self.assertEqual(field.text(), text)
                    self.assertEqual(support.dump_tables(sheet.path), before)
                    field.setText(corrected)

                with self.subTest(name):
                    self.assertEqual(
                        self._changed_columns(sheet, edit),
                        {("Bids", 0, stored[0]): stored[1]} if stored else {},
                    )
                    self.assertEqual(len(shown), len(refused))

    @support.in_access_child
    def test_a_new_page_renumbers_the_pages_and_changes_nothing_else(self):
        with self._stored() as sheet:
            before = support.dump_tables(sheet.path)

            def drive(dialog):
                dialog._add_btn.click()
                dialog.ok_button.click()
                self.assertFalse(dialog.isVisible(), sheet.errors)

            sheet.open(drive)
            after = support.dump_tables(sheet.path)
            self.assertEqual(sheet.errors, [])
            self.assertEqual(after["Bids"], before["Bids"])
            *kept, added = after["BidPages"]
            self.assertEqual(
                kept,
                [
                    {**row, "Sequence": number}
                    for number, row in enumerate(before["BidPages"], start=1)
                ],
            )
            self.assertEqual(
                [
                    added[column]
                    for column in ("Sequence", "Width", "Height", "ScaleFactor1")
                ],
                [3, 48.0, 36.0, 0.2],
            )

    def _lock(self, sheet):
        connection = support.access._connect_mdb(Path(sheet.path))
        try:
            connection.execute("UPDATE [JobStatuses] SET [Locked]=1 WHERE [UID]=11")
            connection.commit()
        finally:
            connection.close()
        sheet.data.set_current_bid_locked(True)

    @staticmethod
    def _choose(dialog, status):
        dialog.combo_job_status.setCurrentIndex(
            dialog.combo_job_status.findText(status)
        )

    @support.in_access_child
    def test_unlocking_a_bid_stores_the_status_and_everything_typed(self):
        with self._stored() as sheet:
            self._lock(sheet)

            def unlock(dialog):
                self._choose(dialog, "Won")
                dialog.edit_project_name.setText("Pier")
                dialog.plan_tree.topLevelItem(0).setText(1, "Lobby")
                self._choose(dialog, "Open")
                self._choose(dialog, "Won")

            self.assertEqual(
                self._changed_columns(sheet, unlock),
                {
                    ("Bids", 0, "JobStatusUID"): 12,
                    ("Bids", 0, "JobName"): "Pier",
                    ("BidPages", 0, "Name"): "Lobby",
                },
            )

    @support.in_access_child
    def test_a_bid_without_a_status_takes_one(self):
        with self._stored(JobStatusUID=None) as sheet:
            self.assertEqual(
                self._changed_columns(
                    sheet, lambda dialog: self._choose(dialog, "Won")
                ),
                {("Bids", 0, "JobStatusUID"): 12},
            )

    @support.in_access_child
    def test_a_status_that_was_locked_in_the_file_meanwhile_stores_nothing(self):
        with self._stored() as sheet:
            self._lock(sheet)

            def unlock(dialog):
                self._choose(dialog, "Won")
                dialog.edit_project_name.setText("Pier")
                connection = support.access._connect_mdb(Path(sheet.path))
                try:
                    connection.execute("UPDATE [JobStatuses] SET [Locked]=1")
                    connection.commit()
                finally:
                    connection.close()
                before = support.dump_tables(sheet.path)
                dialog.ok_button.click()
                self.assertTrue(dialog.isVisible())
                self.assertEqual(support.dump_tables(sheet.path), before)
                self.assertEqual(dialog.edit_project_name.text(), "Pier")

            sheet.open(unlock)
            self.assertEqual([title for title, _text in sheet.errors], ["Cover Sheet"])

    @support.in_access_child
    def test_add_page_stores_one_page_at_the_end_and_changes_nothing_else(self):
        with self._stored(BidDate=None, JobStatusUID=None) as sheet:
            before = support.dump_tables(sheet.path)
            with (
                mock.patch.object(module, "confirm", return_value=True),
                mock.patch.object(module, "show_error") as error,
            ):
                added_page = sheet.handler.add_blank_page_from_takeoff_tab()
            self.assertEqual(error.call_args_list, [])
            self.assertIs(added_page, True)
            after = support.dump_tables(sheet.path)
            *kept, added = after["BidPages"]
            self.assertEqual({**after, "BidPages": kept}, before)
            self.assertEqual(
                [added[column] for column in ("Sequence", "Width", "Height")],
                [max(row["Sequence"] for row in kept) + 1, 48.0, 36.0],
            )

    @support.in_access_child
    def test_an_empty_date_stays_empty_until_one_is_chosen(self):
        with self._stored(BidDate=None) as sheet:

            def rename(dialog):
                self.assertEqual(dialog.date_edit.text().strip(), "")
                dialog.edit_project_name.setText("Pier")

            self.assertEqual(
                self._changed_columns(sheet, rename), {("Bids", 0, "JobName"): "Pier"}
            )
            self.assertEqual(
                self._changed_columns(
                    sheet,
                    lambda dialog: dialog.date_edit.setDate(QtCore.QDate(2027, 4, 16)),
                ),
                {("Bids", 0, "BidDate"): dt.datetime(2027, 4, 16, 8, 0)},
            )

    @support.in_access_child
    def test_a_status_that_no_longer_exists_is_kept_until_one_is_chosen(self):
        with self._stored(JobStatusUID=999) as sheet:

            def look(dialog):
                self.assertEqual(dialog.combo_job_status.currentText(), "Unknown (999)")
                self.assertEqual(dialog.combo_estimator.currentText(), "Unknown (998)")
                self.assertFalse(dialog.edit_project_name.isEnabled())

            self.assertTrue(sheet.read.is_bid_locked(sheet.path, "999"))
            sheet.data.set_current_bid_locked(True)
            self.assertEqual(self._changed_columns(sheet, look), {})

            def choose(dialog):
                dialog.combo_job_status.setCurrentIndex(
                    dialog.combo_job_status.findText("Won")
                )

            self.assertEqual(
                self._changed_columns(sheet, choose),
                {("Bids", 0, "JobStatusUID"): 12},
            )
