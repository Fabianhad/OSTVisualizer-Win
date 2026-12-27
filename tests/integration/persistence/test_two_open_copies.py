"""Two copies of the app that are open at the same time keep each other's changes."""

import json
import subprocess
import sys
import threading
from dataclasses import replace
from unittest.mock import Mock, patch

from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.aggregates.file_state_aggregate import FileStateAggregate
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.file_state import FileEntry
from ost_visualizer.infrastructure.persistence.repositories import json_repository_base
from ost_visualizer.infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)
from ost_visualizer.infrastructure.persistence.repositories.json_file_state_repository import (
    JsonFileStateRepository,
)
from ost_visualizer.presentation.controllers.menu_controller import MenuController
from tests.helpers.child_environment import isolated_child_environment
from tests.integration.persistence.test_file_list_in_use import FileListTestCase
from tests.integration.preferences.test_settings_file_in_use import (
    NOT_SAVED,
    STORED,
    SettingsFileInUseTestCase,
)
from tests.paths import REPO_ROOT

OTHER_COPY_SECONDS = 60
OTHER_COPY = """
import sys, time
from pathlib import Path
from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.aggregates.file_state_aggregate import FileStateAggregate
from ost_visualizer.domain.entities.file_state import FileEntry
from ost_visualizer.infrastructure.persistence.repositories import json_config_repository
from ost_visualizer.infrastructure.persistence.repositories import json_file_state_repository
path, change, pause = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3])
if path.name == "config.json":
    model = ConfigAggregate(json_config_repository.JsonConfigRepository(path))
else:
    model = FileStateAggregate(json_file_state_repository.JsonFileStateRepository(path))
save = model.repository.save
def slow_save(state):
    print("saving", flush=True)
    time.sleep(pause)
    save(state)
model.repository.save = slow_save
print("started", flush=True)
sys.stdin.readline()
if path.name == "config.json":
    options = model.snapshot()
    options.crosshair_color = change
    model.update_options(options)
else:
    model.update_entries([*model.file_entries, FileEntry(change)])
"""


def other_copy(case, change, pause):
    process = subprocess.Popen(
        [sys.executable, "-B", "-c", OTHER_COPY, str(case.path), change, str(pause)],
        cwd=REPO_ROOT,
        env=isolated_child_environment(case, PYTHONPATH=str(REPO_ROOT)),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    case.addCleanup(process.communicate)
    case.addCleanup(process.kill)
    time_limit = threading.Timer(OTHER_COPY_SECONDS, process.kill)
    time_limit.daemon = True
    time_limit.start()
    case.addCleanup(time_limit.cancel)
    case.assertEqual(process.stdout.readline(), "started\n")
    return process


def let_it_save(case, process):
    process.stdin.write("\n")
    process.stdin.flush()
    case.assertEqual(process.stdout.readline(), "saving\n")


def patient_waits(case):
    waits = patch.object(
        json_repository_base, "_FILE_IN_USE_WAITS_SECONDS", (0.02,) * 500
    )
    waits.start()
    case.addCleanup(waits.stop)


class TwoCopiesSettingsTests(SettingsFileInUseTestCase):
    def setUp(self):
        super().setUp()
        self.store()

    def change_in_another_copy(self, **changes):
        self.path.write_text(json.dumps(replace(self.saved(), **changes).to_dict()))

    def test_changes_to_different_settings_are_both_kept(self):
        self.start()
        self.change_in_another_copy(crosshair_color="#654321")
        changed = self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(
            self.saved(),
            replace(STORED, crosshair_color="#654321", default_auto_zoom_level=400),
        )
        self.assertEqual(changed, ["default_auto_zoom_level"])
        self.assertEqual(self.updates, [{"default_auto_zoom_level": 400}])
        self.assertEqual(
            self.model.snapshot(), replace(STORED, default_auto_zoom_level=400)
        )
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.saved().crosshair_color, "#654321")

    def test_the_last_change_of_the_same_setting_wins(self):
        self.start()
        self.change_in_another_copy(theme=Config.THEME_NORD)
        self.service.update_app_options({"theme": Config.THEME_LIGHT})
        self.assertEqual(self.saved(), replace(STORED, theme=Config.THEME_LIGHT))

    def test_a_2d_mode_chosen_here_is_saved_or_not_shown_as_saved(self):
        solid, original = Config.DISPLAY_MODE_SOLID, Config.DISPLAY_MODE_ORIGINAL
        for waits in (False, True):
            with self.subTest(waits=waits):
                self.store()
                self.start()
                program = self.lock() if waits else None
                if waits:
                    with self.waits():
                        self.service.update_app_options(
                            {"display_mode_2d": original}, keep_unsaved=True
                        )
                    program.let_go()
                    self.pass_some_seconds()
                self.change_in_another_copy(
                    display_modes_synced=True, display_mode_2d=solid
                )
                self.service.update_app_options(
                    {"grayscale_enabled": True}
                    if waits
                    else {"display_mode_2d": original}
                )
                self.assertEqual(
                    self.saved(),
                    replace(STORED, display_mode_2d=original, grayscale_enabled=waits),
                )
                self.assertEqual(self.model.snapshot(), self.saved())

    def test_a_3d_mode_chosen_here_keeps_the_modes_synced_in_the_other_copy(self):
        self.start()
        self.change_in_another_copy(
            display_modes_synced=True, display_mode_2d=Config.DISPLAY_MODE_SOLID
        )
        original = Config.DISPLAY_MODE_ORIGINAL
        self.service.update_app_options({"display_mode_3d": original})
        self.assertEqual(
            self.saved(),
            replace(
                STORED,
                display_modes_synced=True,
                display_mode_3d=original,
                display_mode_2d=original,
            ),
        )

    def test_a_2d_mode_that_equals_the_synced_mode_keeps_the_modes_synced(self):
        self.start()
        synced = {"display_modes_synced": True, "display_mode_2d": "Solid"}
        self.change_in_another_copy(**synced)
        self.service.update_app_options({"display_mode_2d": "Solid"})
        self.assertEqual(self.saved(), replace(STORED, **synced))

    def test_modes_synced_here_get_the_mode_shown_here(self):
        self.start()
        self.change_in_another_copy(display_mode_3d=Config.DISPLAY_MODE_ORIGINAL)
        self.service.update_app_options(
            {"display_modes_synced": True, "display_mode_2d": STORED.display_mode_3d}
        )
        self.assertEqual(
            self.saved(),
            replace(
                STORED,
                display_modes_synced=True,
                display_mode_2d=STORED.display_mode_3d,
            ),
        )
        self.assertEqual(self.model.snapshot(), self.saved())

    def test_a_second_damage_of_the_settings_gets_its_own_copy(self):
        self.start()
        damages = {b"{broken", b"{broken again"}
        for zoom, damage in enumerate(sorted(damages), 300):
            self.path.write_bytes(damage)
            self.service.update_app_options({"default_auto_zoom_level": zoom})
        copies = self.path.parent.glob("config.unreadable-*.json")
        self.assertEqual({copy.read_bytes() for copy in copies}, damages)

    def reset_all(self):
        controller = MenuController.__new__(MenuController)
        controller.config_service = self.service
        controller.window = Mock()
        controller._reset_all_settings()

    def test_reset_all_also_resets_what_the_other_copy_changed(self):
        self.store(Config())
        self.start()
        other = ConfigAggregate(JsonConfigRepository(self.path))
        other.update_options(replace(STORED))
        self.reset_all()
        self.assertEqual(self.saved(), Config())
        self.assertEqual(self.model.snapshot(), Config())
        self.assertEqual((self.updates, self.notices), ([], []))
        other.update_options(replace(STORED, grayscale_enabled=True))
        self.assertEqual(self.saved(), Config(grayscale_enabled=True))

    def test_a_refused_reset_all_changes_nothing(self):
        for shown in (STORED, Config()):
            with self.subTest(shown=shown):
                self.store(shown)
                self.start()
                program = self.lock()
                with self.waits(), self.assertRaises(OSError):
                    self.reset_all()
                program.let_go()
                self.pass_some_seconds()
                self.assertEqual(self.model.snapshot(), shown)
                self.assertFalse(self.model.has_unsaved_changes)
                self.change_in_another_copy(theme=Config.THEME_NORD)
                self.service.update_app_options({"grayscale_enabled": True})
                self.assertEqual(
                    self.saved(),
                    replace(shown, theme=Config.THEME_NORD, grayscale_enabled=True),
                )

    def test_a_reset_all_that_waits_resets_everything_when_the_file_is_free(self):
        program = self.start_locked()
        with self.waits():
            self.reset_all()
        self.assertEqual([event["message"] for event in self.notices], [NOT_SAVED])
        self.assertTrue(self.model.has_unsaved_changes)
        program.let_go()
        self.pass_some_seconds()
        self.change_in_another_copy(theme=Config.THEME_NORD)
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.saved(), Config(grayscale_enabled=True))
        self.assertFalse(self.model.has_unsaved_changes)
        self.change_in_another_copy(theme=Config.THEME_NORD)
        self.service.update_app_options({"show_edges": not Config().show_edges})
        self.assertEqual(self.saved().theme, Config.THEME_NORD)

    def test_a_file_damaged_meanwhile_is_kept_as_a_copy(self):
        self.start()
        self.path.write_bytes(b"{broken")
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(self.saved(), replace(STORED, default_auto_zoom_level=400))
        (kept,) = self.path.parent.glob("config.unreadable-*.json")
        self.assertEqual(kept.read_bytes(), b"{broken")

    def test_the_first_settings_file_of_another_copy_is_not_replaced(self):
        self.path.unlink()
        load = JsonConfigRepository.load
        readings = []

        def load_before_the_other_copy_saves(repository):
            readings.append(repository)
            if len(readings) > 1:
                return load(repository)
            try:
                return load(repository)
            finally:
                self.store()

        with patch.object(
            JsonConfigRepository, "load", load_before_the_other_copy_saves
        ):
            self.start()
        self.assertEqual(self.saved(), STORED)
        self.assertEqual(self.model.snapshot(), STORED)

    def test_the_first_start_makes_the_settings_folder(self):
        self.path = self.path.parent / "new" / "folder" / "config.json"
        self.start()
        self.assertEqual(self.saved(), Config())
        self.assertEqual(self.names(), ["config.json"])

    def test_a_correction_at_the_start_keeps_a_change_made_meanwhile(self):
        self.store(replace(STORED, theme="purple"))
        load = JsonConfigRepository.load

        def load_before_the_other_copy_saves(repository):
            config = load(repository)
            self.change_in_another_copy(crosshair_color="#654321")
            return config

        with patch.object(
            JsonConfigRepository, "load", load_before_the_other_copy_saves
        ):
            self.start()
        expected = replace(STORED, theme=Config.THEME_SYSTEM, crosshair_color="#654321")
        self.assertEqual(self.saved(), expected)
        self.assertEqual(self.model.snapshot(), expected)

    def test_two_processes_that_save_at_the_same_moment_keep_both_changes(self):
        patient_waits(self)
        self.start()
        process = other_copy(self, "#654321", 0.2)
        let_it_save(self, process)
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(process.wait(30), 0)
        self.assertEqual(
            self.saved(),
            replace(STORED, crosshair_color="#654321", default_auto_zoom_level=400),
        )
        self.assertEqual(self.names(), ["config.json"])

    def test_a_copy_that_dies_while_saving_does_not_block_the_other(self):
        self.start()
        process = other_copy(self, "#654321", 60)
        let_it_save(self, process)
        with self.waits(), self.assertRaises(PermissionError):
            self.service.update_app_options({"default_auto_zoom_level": 400})
        process.kill()
        self.assertEqual(process.stdout.read(), "")
        self.pass_some_seconds()
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(self.saved(), replace(STORED, default_auto_zoom_level=400))
        self.assertEqual(self.names(), ["config.json"])

    def test_a_menu_change_waits_while_another_copy_keeps_saving(self):
        text = self.store()
        self.start()
        with JsonConfigRepository(self.path).saving_alone(), self.waits() as waited:
            self.service.update_app_options(
                {"theme": Config.THEME_NORD}, keep_unsaved=True
            )
            self.assertEqual(self.path.read_bytes(), text)
        self.assertAlmostEqual(sum(waited), 0.24)
        self.assertEqual([event["message"] for event in self.notices], [NOT_SAVED])
        self.assertEqual(self.model.snapshot().theme, Config.THEME_NORD)
        self.pass_some_seconds()
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(
            self.saved(),
            replace(STORED, theme=Config.THEME_NORD, grayscale_enabled=True),
        )


class TwoCopiesFileListTests(FileListTestCase):
    def setUp(self):
        super().setUp()
        self.store(self.entry("a"), self.entry("b"))
        self.start()
        self.other = FileStateAggregate(JsonFileStateRepository(self.path, self.logger))

    def test_files_added_in_both_copies_are_both_kept(self):
        self.other.update_entries([*self.other.file_entries, self.entry("c")])
        self.model.update_entries([*self.model.file_entries, self.entry("d")])
        expected = [("a", True), ("b", True), ("d", True), ("c", True)]
        self.assertEqual(self.saved(), expected)
        self.assertEqual(self.shown(), [("a", True), ("b", True), ("d", True)])
        self.model.update_entries([self.entry("a"), self.entry("d")])
        self.assertEqual(self.saved(), [("a", True), ("d", True), ("c", True)])
        self.model.reload()
        self.assertEqual(self.shown(), [("a", True), ("d", True), ("c", True)])

    def test_the_same_file_added_in_both_copies_is_listed_once(self):
        self.other.update_entries([*self.other.file_entries, self.entry("c")])
        self.model.update_entries([*self.model.file_entries, self.entry("c", False)])
        self.assertEqual(self.saved(), [("a", True), ("b", True), ("c", False)])

    def test_a_waiting_file_that_the_stored_list_already_has_is_listed_once(self):
        program = self.lock()
        self.start()
        self.seconds_later += 2.5
        self.model.update_entries([self.entry("a", False)])
        program.let_go()
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        stored = json.loads(self.path.read_text(encoding="utf-8"))["database_entries"]
        self.assertEqual([entry["is_checked"] for entry in stored], [False, True])

    def test_a_file_removed_in_one_copy_does_not_come_back_from_the_other(self):
        self.other.update_entries([self.entry("a")])
        self.model.update_entries([*self.model.file_entries, self.entry("c")])
        self.assertEqual(self.saved(), [("a", True), ("c", True)])
        self.model.update_entries(
            [self.entry("a"), self.entry("b", False), self.entry("c")]
        )
        self.assertEqual(self.saved(), [("a", True), ("c", True)])

    def test_a_removed_file_that_is_added_again_is_saved(self):
        self.model.update_entries([self.entry("a")])
        self.model.update_entries([self.entry("a"), self.entry("b", False)])
        self.assertEqual(self.saved(), [("a", True), ("b", False)])

    def test_a_check_mark_changed_in_the_other_copy_stays(self):
        self.other.update_entries([self.entry("a", False), self.entry("b")])
        self.model.update_entries([self.entry("a"), self.entry("b", False)])
        self.assertEqual(self.saved(), [("a", False), ("b", False)])

    def test_another_location_and_another_check_mark_of_one_file_are_both_kept(self):
        renamed = FileEntry(self.entry("a").file_path.upper())
        self.other.update_entries([renamed, self.entry("b")])
        self.model.update_entries([self.entry("a", False), self.entry("b")])
        self.model.reload()
        self.assertEqual(
            self.model.file_entries, [renamed.with_checked(False), self.entry("b")]
        )
        self.other.update_entries([renamed, self.entry("b")])
        self.assertFalse(self.model.file_entries[0].is_checked)

    def test_a_waiting_change_does_not_bring_back_a_removed_file(self):
        program = self.lock()
        self.model.reload()
        self.seconds_later += 2.5
        self.model.update_entries(
            [self.entry("a"), self.entry("b", False), self.entry("c")]
        )
        program.let_go()
        self.store(self.entry("a"))
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True), ("c", True)])

    def test_a_list_damaged_or_deleted_meanwhile_is_written_from_memory(self):
        for damage in (lambda: self.path.write_bytes(b"{broken"), self.path.unlink):
            with self.subTest(damage=damage):
                damage()
                self.model.update_entries([self.entry("a"), self.entry("c")])
                self.assertEqual(self.saved(), [("a", True), ("c", True)])
        self.assertEqual([path.read_bytes() for path in self.copies()], [b"{broken"])

    def test_a_second_damage_of_the_list_gets_its_own_copy(self):
        damages = {b"{broken", b"{broken again"}
        for damage in sorted(damages):
            self.path.write_bytes(damage)
            self.model.update_entries([self.entry("a"), self.entry("c")])
        self.assertEqual({copy.read_bytes() for copy in self.copies()}, damages)

    def test_two_processes_that_save_at_the_same_moment_keep_both_files(self):
        patient_waits(self)
        process = other_copy(self, self.entry("c").file_path, 0.2)
        let_it_save(self, process)
        self.model.update_entries([self.entry("a"), self.entry("d")])
        self.assertEqual(process.wait(30), 0)
        self.assertEqual(self.saved(), [("a", True), ("d", True), ("c", True)])
        self.assertEqual(
            [path.name for path in self.folder.iterdir()], [self.path.name]
        )

    def test_a_save_that_stays_blocked_by_another_copy_is_refused(self):
        text = self.path.read_bytes()
        repository = JsonFileStateRepository(self.path)
        with (
            repository.saving_alone(),
            self.waits() as waited,
            self.assertRaises(PermissionError),
        ):
            self.model.update_entries([self.entry("a")])
        self.assertAlmostEqual(sum(waited), 0.24)
        self.assertEqual(self.path.read_bytes(), text)
        self.assertEqual(self.shown(), [("a", True), ("b", True)])
        self.assertTrue(self.records[-1].startswith("Error saving file state: "))

    def test_a_start_while_another_copy_keeps_saving_shows_the_list(self):
        with JsonFileStateRepository(self.path).saving_alone():
            self.start()
        self.assertEqual(self.shown(), [("a", True), ("b", True)])

    def test_waiting_changes_stay_while_another_copy_keeps_saving(self):
        program = self.lock()
        self.model.reload()
        self.seconds_later += 2.5
        self.model.update_entries([self.entry("a")])
        program.let_go()
        text = self.path.read_bytes()
        self.seconds_later += 2.5
        with JsonFileStateRepository(self.path).saving_alone(), self.waits():
            self.model.save_kept_changes()
        self.assertTrue(self.model.has_unsaved_changes)
        self.assertTrue(self.records[-2].startswith("Error saving file state: "))
        self.assertEqual(self.path.read_bytes(), text)
        self.seconds_later += 2.5
        self.model.save_kept_changes()
        self.assertEqual(self.saved(), [("a", True)])


del FileListTestCase, SettingsFileInUseTestCase
