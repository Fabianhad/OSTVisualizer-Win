"""Blocked settings, list of files and window layout: one message, one last try."""

import json
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtWidgets

from ost_visualizer.application.app_controller import AppController
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.config_service import ConfigService
from ost_visualizer.application.services.saved_files_service import SavedFilesService
from ost_visualizer.config.di_config import read_startup_theme_choice
from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.aggregates.file_state_aggregate import FileStateAggregate
from ost_visualizer.domain.aggregates.workspace_state_aggregate import (
    WorkspaceStateAggregate,
)
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.file_state import FileEntry, FileState
from ost_visualizer.domain.entities.workspace_state import WorkspaceState
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.persistence.repositories import (
    json_repository_base,
)
from ost_visualizer.infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)
from ost_visualizer.infrastructure.persistence.repositories.json_file_state_repository import (
    JsonFileStateRepository,
)
from ost_visualizer.infrastructure.persistence.repositories.json_workspace_state_repository import (
    JsonWorkspaceStateRepository,
)
from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.main_window import MainWindow
from tests.helpers import skips
from tests.helpers.file_in_use import SHARE_NOTHING, SHARE_READING, OtherProgram

LIST_NOT_READ = (
    "The list of files could not be read. Your changes to it may be lost when you "
    "close the program."
)
LIST_NOT_SAVED = (
    "The list of files could not be saved. Your changes to it may be lost when you "
    "close the program."
)
SETTINGS_DAMAGED = (
    "The settings file is damaged and no copy of it can be made. Your changes may be "
    "lost when you close the program."
)
LIST_DAMAGED = (
    "The list of files is damaged and no copy of it can be made. Your changes to it "
    "may be lost when you close the program."
)
LAYOUT_NOT_READ = (
    "The window layout could not be read. Changes to it are not saved until you start "
    "the program again."
)
LAYOUT_DAMAGED = (
    "The window layout is damaged and no copy of it can be made. Changes to it may be "
    "lost when you close the program."
)


def _work_stopped() -> ValueError:
    return ValueError("stopped")


@skips.requires_windows
class SavedFilesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.settings = self.folder / "config.json"
        self.list = self.folder / "file_state.json"
        self.layout = self.folder / "workspace_state.json"
        self.settings.write_text(json.dumps(Config(theme=Config.THEME_DARK).to_dict()))
        self.list.write_text(json.dumps(FileState([self.entry("a")]).to_dict()))
        self.layout.write_text(json.dumps(WorkspaceState().to_dict()))
        self.notices = []
        self.seconds_later = 0.0
        self.logger = logging.getLogger("test.saved_files")
        self.logger.propagate = False
        self.logger.addHandler(logging.NullHandler())
        monotonic = time.monotonic
        for replaced in (
            patch.object(
                json_repository_base.time,
                "monotonic",
                lambda: monotonic() + self.seconds_later,
            ),
            patch.object(
                json_repository_base,
                "_SAVED_FILE_WAITS",
                json_repository_base._SharedWaits(),
            ),
        ):
            replaced.start()
            self.addCleanup(replaced.stop)

    def entry(self, name):
        return FileEntry(str(self.folder / f"{name}.mdb"))

    def lock(self, *paths, sharing=0):
        programs = [OtherProgram(path, sharing) for path in paths]
        for program in programs:
            self.addCleanup(program.let_go)
        return programs

    def start(self):
        self.bus = bus = EventBus()
        bus.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message, **_options: self.notices.append(message),
        )
        self.config = ConfigAggregate(
            JsonConfigRepository(self.settings, self.logger), self.logger
        )
        self.config_service = ConfigService(self.config, bus)
        self.files = FileStateAggregate(
            JsonFileStateRepository(self.list, self.logger), self.logger
        )
        self.workspace = WorkspaceStateAggregate(
            JsonWorkspaceStateRepository(self.layout, self.logger), self.logger
        )
        self.service = SavedFilesService(
            self.config_service, self.files, self.workspace, bus
        )
        self.assertEqual(self.notices, [])

    def saved_files(self):
        state, _unreadable = FileState.from_saved(json.loads(self.list.read_bytes()))
        return [Path(entry.file_path).stem for entry in state.file_entries]

    def saved_settings(self):
        return Config.from_dict(json.loads(self.settings.read_bytes()))

    def block_copies(self, path, content):
        path.write_bytes(content)
        repository = json_repository_base.JsonRepositoryBase(path, "test")
        obstacle = repository._unreadable_copy_path(content)
        obstacle.mkdir()
        return obstacle

    def test_files_that_were_read_give_no_message_and_no_last_save(self):
        self.start()
        before = [path.stat().st_mtime_ns for path in (self.settings, self.list)]
        self.service.report_files_not_read()
        self.service.save_kept_changes()
        self.assertEqual(self.notices, [])
        self.assertEqual(
            [path.stat().st_mtime_ns for path in (self.settings, self.list)], before
        )

    def test_a_first_start_without_files_gives_no_message(self):
        for path in (self.settings, self.list, self.layout):
            path.unlink()
        self.start()
        self.service.report_files_not_read()
        self.assertEqual(self.notices, [])

    def test_blocked_files_are_reported_in_one_message(self):
        self.lock(self.list, self.layout)
        self.start()
        self.service.report_files_not_read()
        self.assertEqual(self.notices, [f"{LIST_NOT_READ} {LAYOUT_NOT_READ}"])

    def test_only_the_blocked_file_is_reported(self):
        for path, message in (
            (self.list, LIST_NOT_READ),
            (self.layout, LAYOUT_NOT_READ),
        ):
            with self.subTest(path=path.name):
                (program,) = self.lock(path)
                self.start()
                program.let_go()
                self.service.report_files_not_read()
                self.assertEqual(self.notices, [message])
                self.notices.clear()
                self.seconds_later += 2.5

    def test_damaged_files_without_a_copy_are_reported_once(self):
        self.block_copies(self.list, b"{broken")
        self.block_copies(self.layout, b"{broken")
        self.start()
        self.service.report_files_not_read()
        self.assertEqual(self.notices, [f"{LIST_DAMAGED} {LAYOUT_DAMAGED}"])
        self.files.update_entries([self.entry("new")])
        self.workspace.update_state(WorkspaceState())
        self.assertEqual(len(self.notices), 1)

    def test_damaged_settings_without_a_copy_are_reported_at_the_start_only(self):
        content = json.dumps({"theme": "dark", "show_edges": "secret"}).encode()
        self.block_copies(self.settings, content)
        with self.assertLogs(self.logger) as log:
            self.start()
        self.service.report_files_not_read()
        self.assertEqual(self.notices, [SETTINGS_DAMAGED])
        self.config_service.update_app_options({"grayscale_enabled": True})
        self.service.report_files_not_read()
        self.assertEqual(self.notices, [SETTINGS_DAMAGED])
        self.assertNotIn("secret", " ".join([*log.output, *self.notices]))
        self.assertEqual(self.settings.read_bytes(), content)

    def test_all_damaged_files_share_one_message_at_the_start(self):
        for path in (self.settings, self.list, self.layout):
            self.block_copies(path, b"{broken")
        self.start()
        self.service.report_files_not_read()
        self.assertEqual(
            self.notices, [f"{SETTINGS_DAMAGED} {LIST_DAMAGED} {LAYOUT_DAMAGED}"]
        )

    def test_damage_met_only_at_a_later_save_is_reported_once_too(self):
        (program,) = self.lock(self.list)
        self.start()
        program.let_go()
        self.block_copies(self.list, b"{broken")
        self.files.update_entries([self.entry("new")])
        self.files.update_entries([self.entry("other")])
        self.assertEqual(self.notices, [LIST_DAMAGED])

    def test_a_damaged_list_with_a_copy_that_still_cannot_be_saved_says_so(self):
        obstacle = self.block_copies(self.list, b"{broken")
        self.start()
        self.service.report_files_not_read()
        obstacle.rmdir()
        self.lock(self.list, sharing=SHARE_READING)
        self.seconds_later += 2.5
        self.files.update_entries([self.entry("new")])
        self.assertEqual(self.notices, [LIST_DAMAGED, LIST_NOT_SAVED])

    def test_each_change_that_cannot_be_saved_says_so(self):
        self.lock(self.list)
        self.start()
        self.files.update_entries([self.entry("new")])
        self.files.update_entries([self.entry("new"), self.entry("more")])
        self.assertEqual(self.notices, [LIST_NOT_SAVED] * 2)

    def new_database(self, name):
        path = self.folder / f"{name}.mdb"

        def create_database(_name, progress_callback=None):
            path.write_bytes(b"new")
            return path

        controller = SimpleNamespace(
            _working_directory_service=SimpleNamespace(create_database=create_database),
            _file_state_model=self.files,
            _database_descriptor_registry=None,
            logger=self.logger,
        )
        window = MainWindow.__new__(MainWindow)
        QtWidgets.QMainWindow.__init__(window)
        self.addCleanup(window.deleteLater)
        window._saved_files_service = self.service
        window.app_controller = SimpleNamespace(
            create_new_database=lambda name, progress_callback: (
                AppController.create_new_database(controller, name, progress_callback)
            )
        )
        return path, MainWindow._create_database_with_progress(window, name)

    def test_a_new_database_that_cannot_be_listed_is_told_for_the_usual_time(self):
        _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        for sharing in (SHARE_NOTHING, SHARE_READING):
            with self.subTest(sharing=sharing):
                self.start()
                panel = StatusPanel()
                self.addCleanup(panel.deleteLater)
                coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
                coordinator._status_panel = panel
                threads = []
                self.bus.subscribe(
                    AppEvents.STATUS_NOTICE,
                    lambda threads=threads, **_notice: threads.append(
                        threading.current_thread()
                    ),
                )
                self.bus.subscribe(
                    AppEvents.STATUS_NOTICE, coordinator._on_status_notice
                )
                (program,) = self.lock(self.list, sharing=sharing)
                path, created = self.new_database(f"new{sharing}")
                program.let_go()
                self.seconds_later += 2.5
                self.assertEqual(created, str(path))
                self.assertEqual(self.notices, [LIST_NOT_SAVED])
                self.assertEqual(threads, [threading.main_thread()])
                self.assertEqual(panel.plan_edit_notice_label.text(), LIST_NOT_SAVED)
                self.assertTrue(panel._lock_refusal_notice_timer.isActive())
                panel._lock_refusal_notice_timer.timeout.emit()
                self.assertEqual(panel.plan_edit_notice_label.text(), "")
                self.files.save_kept_changes()
                self.assertIn(path.stem, self.saved_files())
                self.notices.clear()

    def test_notices_are_held_only_until_the_work_ends_or_fails(self):
        self.lock(self.list)
        self.start()
        with self.assertRaisesRegex(ValueError, "stopped"), self.service.notices_held():
            self.files.update_entries([self.entry("new")])
            self.assertEqual(self.notices, [])
            raise _work_stopped()
        self.assertEqual(self.notices, [LIST_NOT_SAVED])
        self.files.update_entries([self.entry("other")])
        self.assertEqual(self.notices, [LIST_NOT_SAVED] * 2)

    def test_changes_kept_in_memory_are_saved_at_closing(self):
        programs = self.lock(self.settings, self.list)
        self.start()
        self.config_service.update_app_options({"grayscale_enabled": True})
        self.files.update_entries([self.entry("new")])
        for program in programs:
            program.let_go()
        self.notices.clear()
        self.service.save_kept_changes()
        self.assertEqual(
            self.saved_settings(),
            Config(theme=Config.THEME_DARK, grayscale_enabled=True),
        )
        self.assertEqual(self.saved_files(), ["a", "new"])
        self.assertEqual(self.notices, [])

    def test_a_copy_that_works_at_closing_saves_the_settings(self):
        content = json.dumps({"theme": "dark", "show_edges": "yes"}).encode()
        obstacle = self.block_copies(self.settings, content)
        self.start()
        self.config_service.update_app_options({"grayscale_enabled": True})
        obstacle.rmdir()
        self.service.save_kept_changes()
        self.assertEqual(obstacle.read_bytes(), content)
        self.assertEqual(
            self.saved_settings(),
            Config(theme=Config.THEME_DARK, grayscale_enabled=True),
        )

    def test_all_blocked_files_hold_up_the_start_for_a_quarter_second(self):
        paths = (self.settings, self.list, self.layout)
        before = [path.read_bytes() for path in paths]
        programs = self.lock(*paths)
        waited = []
        with patch.object(json_repository_base.time, "sleep", waited.append):
            read_startup_theme_choice(JsonConfigRepository(self.settings, self.logger))
            self.start()
        self.assertAlmostEqual(sum(waited), 0.24)
        for program in programs:
            program.let_go()
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_three_blocked_files_hold_up_closing_for_a_quarter_second(self):
        paths = (self.settings, self.list, self.layout)
        before = [path.read_bytes() for path in paths]
        programs = self.lock(self.settings, self.list)
        self.start()
        self.config_service.update_app_options({"grayscale_enabled": True})
        self.files.update_entries([self.entry("new")])
        programs += self.lock(self.layout, sharing=SHARE_READING)
        self.seconds_later += 2.5
        waited = []
        with patch.object(json_repository_base.time, "sleep", waited.append):
            self.service.save_kept_changes()
            with self.assertRaises(PermissionError):
                self.workspace.update_state(WorkspaceState())
        self.assertAlmostEqual(sum(waited), 0.24)
        for program in programs:
            program.let_go()
        self.assertEqual([path.read_bytes() for path in paths], before)


if __name__ == "__main__":
    unittest.main()
