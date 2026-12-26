import contextlib
import hashlib
import json
import logging
import os
import stat
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from typing import ClassVar
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services.config_service import ConfigService
from ost_visualizer.application.services.saved_files_service import SavedFilesService
from ost_visualizer.config.di_config import read_startup_theme_choice
from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.infrastructure.persistence.repositories import json_repository_base
from ost_visualizer.infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)
from ost_visualizer.presentation.controllers.menu_controller import MenuController
from ost_visualizer.presentation.dialogs.options.dialog import OptionsDialog
from ost_visualizer.presentation.main_window import (
    ANNOTATION_TYPE_TEXT,
    MainWindow,
    get_active_annotation_style_for_tool,
    get_active_annotation_styles_by_tool,
    set_active_annotation_styles_by_tool,
)
from tests.helpers import skips
from tests.helpers.file_in_use import SHARE_NOTHING, SHARE_READING, OtherProgram
from tests.presentation.components.font_support import register_test_fonts

NOT_SAVED = (
    "The settings could not be saved. Your changes may be lost when you close the "
    "program."
)
NO_COPY = (
    "The settings file is damaged and no copy of it can be made. Your changes may be "
    "lost when you close the program."
)
STORED = Config(
    theme=Config.THEME_DARK,
    display_modes_synced=False,
    display_mode_3d=Config.DISPLAY_MODE_SOLID,
    display_mode_2d=Config.DISPLAY_MODE_TRANSPARENT,
    show_edges=True,
    default_auto_zoom_level=250,
    crosshair_color="#123456",
)


def _window_of(menu):
    window = MainWindow.__new__(MainWindow)
    window._config_service = menu.config_service
    window._refresh_annotation_style_controls = lambda _annotation_type: None
    window._request_workspace_state_save = menu.layout_saves
    return window


@skips.requires_windows
class SettingsFileInUseTestCase(unittest.TestCase):
    LOGGER = "test.settings_in_use"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        self.notices = []
        self.updates = []
        self.records = []
        self.logger = logging.getLogger(self.LOGGER)
        handler = logging.Handler()
        handler.emit = lambda record: self.records.append(record.getMessage())
        self.logger.addHandler(handler)
        self.logger.propagate = False
        self.addCleanup(self.logger.removeHandler, handler)
        self.seconds_later = 0.0
        started_at = time.monotonic()
        clock = patch.object(
            json_repository_base.time,
            "monotonic",
            lambda: started_at + self.seconds_later,
        )
        clock.start()
        self.addCleanup(clock.stop)
        budget = patch.object(
            json_repository_base,
            "_SAVED_FILE_WAITS",
            json_repository_base._SharedWaits(),
        )
        budget.start()
        self.addCleanup(budget.stop)

    def pass_some_seconds(self):
        self.seconds_later += 2.5

    def store(self, config=STORED):
        self.path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
        return self.path.read_bytes()

    def lock(self, sharing=SHARE_NOTHING):
        program = OtherProgram(self.path, sharing)
        self.addCleanup(program.let_go)
        return program

    def start(self):
        self.model = ConfigAggregate(
            JsonConfigRepository(self.path, self.logger), self.logger
        )
        bus = EventBus()
        bus.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message, unsaved_change, **_options: self.notices.append(
                {"message": message, "unsaved_change": unsaved_change}
            ),
        )
        bus.subscribe(
            AppEvents.APP_CONFIG_UPDATED,
            lambda **event: self.updates.append(event["value"]),
        )
        self.service = ConfigService(self.model, bus)
        return self.service

    def start_locked(self):
        program = self.lock()
        self.start()
        self.assertEqual(self.model.snapshot(), Config())
        self.pass_some_seconds()
        return program

    def saved(self):
        return Config.from_dict(json.loads(self.path.read_text(encoding="utf-8")))

    def update_until_saved(self, update):
        for _attempt in range(50):
            with contextlib.suppress(PermissionError):
                self.service.update_app_options(update)
                if not self.model.has_unsaved_changes:
                    return
            time.sleep(0.01)
        self.fail("the settings file never became free")

    def names(self):
        return sorted(path.name for path in self.path.parent.iterdir())

    @contextlib.contextmanager
    def waits(self):
        waited = []
        sleep = time.sleep

        def record(seconds):
            waited.append(seconds)
            sleep(0)

        with patch.object(json_repository_base.time, "sleep", record):
            yield waited


class SettingsFileInUseTests(SettingsFileInUseTestCase):
    def test_a_file_released_after_a_moment_is_read_at_the_start(self):
        text = self.store()
        program = self.lock()
        release = threading.Timer(0.05, program.let_go)
        release.start()
        self.start()
        release.join()
        self.assertEqual(self.model.snapshot(), STORED)
        self.assertEqual(self.records, [])
        self.assertEqual(self.path.read_bytes(), text)

    def test_a_file_that_stays_in_use_gives_defaults_and_is_never_written(self):
        text = self.store()
        with self.waits() as waited:
            program = self.start_locked()
            self.assertAlmostEqual(sum(waited), 0.24)
            waited.clear()
            for level in (100, 200, 300):
                self.service.update_app_options({"default_auto_zoom_level": level})
                self.assertAlmostEqual(sum(waited), 0.24)
            self.service.update_app_options({"theme": Config.THEME_NORD})
            self.assertAlmostEqual(sum(waited), 0.24)
        self.assertEqual(
            self.model.snapshot(),
            Config(default_auto_zoom_level=300, theme=Config.THEME_NORD),
        )
        self.assertEqual(
            self.updates,
            [
                {"default_auto_zoom_level": 100},
                {"default_auto_zoom_level": 200},
                {"default_auto_zoom_level": 300},
                {"theme": Config.THEME_NORD},
            ],
        )
        self.assertEqual(
            self.notices, [{"message": NOT_SAVED, "unsaved_change": False}] * 4
        )
        program.let_go()
        self.assertEqual(self.path.read_bytes(), text)
        self.assertEqual(self.names(), ["config.json"])

    def test_the_log_names_the_settings_kept_in_memory_and_no_value(self):
        self.store()
        self.start_locked()
        self.records.clear()
        self.service.update_app_options(
            {"theme": Config.THEME_NORD, "default_auto_zoom_level": 321}
        )
        (message,) = self.records
        self.assertEqual(
            message,
            "Settings are kept in memory only, because the settings file cannot be "
            "read or written (default_auto_zoom_level, theme): Unable to read "
            f"configuration {self.path}",
        )

    def test_a_change_after_the_file_is_free_keeps_the_other_settings(self):
        self.store()
        program = self.start_locked()
        program.let_go()
        changed = self.service.update_app_options({"default_auto_zoom_level": 400})
        expected = replace(STORED, default_auto_zoom_level=400)
        self.assertEqual(self.saved(), expected)
        self.assertEqual(self.model.snapshot(), expected)
        self.assertEqual(self.notices, [])
        self.assertEqual(
            changed,
            [
                "display_modes_synced",
                "display_mode_3d",
                "display_mode_2d",
                "show_edges",
                "default_auto_zoom_level",
                "crosshair_color",
                "theme",
            ],
        )
        stored = STORED.to_dict()
        self.assertEqual(
            self.updates,
            [{**{key: stored[key] for key in changed}, "default_auto_zoom_level": 400}],
        )

    def test_changes_made_before_and_after_the_release_all_reach_the_file(self):
        self.store()
        program = self.start_locked()
        self.service.update_app_options({"grayscale_enabled": True})
        self.service.update_app_options({"theme": Config.THEME_NORD})
        program.let_go()
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.service.update_app_options({"show_tower_crane": False})
        self.service.update_app_options({"show_toolbar_text": False})
        expected = replace(
            STORED,
            grayscale_enabled=True,
            theme=Config.THEME_NORD,
            default_auto_zoom_level=400,
            show_tower_crane=False,
            show_toolbar_text=False,
        )
        self.assertEqual(self.saved(), expected)
        self.assertEqual(self.model.snapshot(), expected)
        self.assertEqual(self.start().get_config_snapshot(), expected)

    def test_a_setting_changed_back_to_its_default_is_still_a_change(self):
        self.store()
        program = self.start_locked()
        self.service.update_app_options({"default_auto_zoom_level": 100})
        self.service.update_app_options({"default_auto_zoom_level": 0})
        program.let_go()
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(
            self.saved(),
            replace(STORED, default_auto_zoom_level=0, grayscale_enabled=True),
        )

    def test_choosing_the_value_already_shown_is_a_change_of_that_setting(self):
        self.store()
        program = self.start_locked()
        program.let_go()
        self.service.update_app_options(
            {"theme": Config.THEME_SYSTEM, "no_setting_of_this_version": 1}
        )
        self.assertEqual(self.saved(), replace(STORED, theme=Config.THEME_SYSTEM))

    def test_a_full_update_without_any_difference_leaves_the_file_alone(self):
        text = self.store()
        program = self.start_locked()
        self.assertEqual(self.service.update_app_options(Config()), [])
        program.let_go()
        self.assertEqual(self.service.update_app_options(Config()), [])
        self.assertEqual(self.path.read_bytes(), text)
        self.assertEqual(self.notices, [])
        self.assertEqual(self.updates, [])

    def test_a_full_update_with_a_difference_tells_and_a_later_equal_one_does_not(self):
        self.store()
        self.start_locked()
        changed = Config(grayscale_enabled=True)
        self.service.update_app_options(changed)
        self.assertEqual([event["message"] for event in self.notices], [NOT_SAVED])
        self.service.update_app_options(changed)
        self.assertEqual([event["message"] for event in self.notices], [NOT_SAVED])

    def test_after_the_merge_a_failed_save_is_refused_like_any_other(self):
        self.store()
        self.start_locked().let_go()
        self.service.update_app_options({"grayscale_enabled": True})
        merged = replace(STORED, grayscale_enabled=True)
        self.lock(SHARE_READING)
        with self.waits(), self.assertRaises(PermissionError):
            self.service.update_app_options({"theme": Config.THEME_NORD})
        self.assertEqual(self.model.snapshot(), merged)
        self.assertEqual(self.notices, [])

    def test_a_reading_error_of_another_kind_does_not_wait(self):
        text = self.store()
        failure = OSError(5, "device error")
        with (
            self.waits() as waited,
            patch.object(Path, "read_bytes", side_effect=failure),
        ):
            self.start()
        self.assertEqual(waited, [])
        self.assertEqual(self.model.snapshot(), Config())
        self.assertEqual(self.path.read_bytes(), text)

    def test_reset_all_resets_the_stored_settings_too(self):
        self.store()
        program = self.start_locked()
        controller = MenuController.__new__(MenuController)
        controller.config_service = self.service
        controller.window = Mock()
        controller._reset_all_settings()
        program.let_go()
        controller._reset_all_settings()
        self.assertEqual(self.saved(), Config())
        self.assertEqual(self.notices[0]["message"], NOT_SAVED)
        self.assertEqual(len(self.notices), 1)

    def test_a_file_damaged_meanwhile_is_kept_and_its_readable_settings_stay(self):
        self.store()
        program = self.start_locked()
        program.let_go()
        damaged = json.dumps({**STORED.to_dict(), "show_edges": "yes"}).encode()
        self.path.write_bytes(damaged)
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(
            self.saved(), replace(STORED, show_edges=False, default_auto_zoom_level=400)
        )
        (kept,) = self.path.parent.glob("config.unreadable-*.json")
        self.assertEqual(kept.read_bytes(), damaged)

    def test_a_file_that_is_no_longer_settings_is_kept_and_the_change_is_saved(self):
        self.store()
        program = self.start_locked()
        program.let_go()
        self.path.write_bytes(b"{broken")
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(self.saved(), Config(default_auto_zoom_level=400))
        (kept,) = self.path.parent.glob("config.unreadable-*.json")
        self.assertEqual(kept.read_bytes(), b"{broken")

    def test_a_file_that_disappeared_is_written_with_the_change(self):
        self.store()
        program = self.start_locked()
        program.let_go()
        self.path.unlink()
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(self.saved(), Config(default_auto_zoom_level=400))
        self.assertEqual(self.notices, [])

    def test_a_file_that_can_be_read_but_not_replaced_keeps_the_change_waiting(self):
        text = self.store()
        self.start_locked().let_go()
        reader = self.lock(SHARE_READING)
        with self.waits() as waited:
            for level in (100, 400):
                self.service.update_app_options({"default_auto_zoom_level": level})
                self.assertAlmostEqual(sum(waited), 0.24)
        self.assertEqual(self.model.snapshot(), Config(default_auto_zoom_level=400))
        self.assertEqual([event["message"] for event in self.notices], [NOT_SAVED] * 2)
        reader.let_go()
        self.assertEqual(self.path.read_bytes(), text)
        self.assertEqual(self.names(), ["config.json"])
        self.update_until_saved({"grayscale_enabled": True})
        self.assertEqual(
            self.saved(),
            replace(STORED, default_auto_zoom_level=400, grayscale_enabled=True),
        )

    def test_corrections_at_the_start_never_count_as_changes_of_the_user(self):
        self.store(replace(STORED, theme="purple"))
        self.start_locked().let_go()
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(
            self.saved(),
            replace(STORED, theme=Config.THEME_SYSTEM, default_auto_zoom_level=400),
        )
        self.assertEqual(self.names(), ["config.json"])

    def test_a_missing_file_starts_with_defaults_and_saves_normally(self):
        self.start()
        self.assertEqual(self.model.snapshot(), Config())
        self.assertEqual(self.saved(), Config())
        self.service.update_app_options({"theme": Config.THEME_DARK})
        self.assertEqual(self.saved(), Config(theme=Config.THEME_DARK))
        self.assertEqual(self.notices, [])

    def test_one_action_never_waits_longer_than_one_quarter_second_in_total(self):
        self.path.write_bytes(b"{broken")
        with self.waits() as waited:
            self.lock(SHARE_READING)
            self.start()
            self.assertAlmostEqual(sum(waited), 0.24)
            waited.clear()
            for theme in (Config.THEME_DARK, Config.THEME_LIGHT):
                with self.assertRaises(PermissionError):
                    self.service.update_app_options({"theme": theme})
        self.assertEqual(waited, [])

    def test_a_short_lock_some_seconds_after_a_refused_save_does_not_refuse_again(self):
        self.store()
        self.start()
        reader = self.lock(SHARE_READING)
        with self.waits() as waited, self.assertRaises(PermissionError):
            self.service.update_app_options({"theme": Config.THEME_NORD})
        self.assertGreater(sum(waited), 0.2)
        reader.let_go()
        self.pass_some_seconds()
        reader = self.lock(SHARE_READING)
        release = threading.Timer(0.05, reader.let_go)
        release.start()
        self.service.update_app_options({"theme": Config.THEME_LIGHT})
        release.join()
        self.assertEqual(self.saved(), replace(STORED, theme=Config.THEME_LIGHT))

    def test_the_options_dialog_shows_the_stored_settings_after_the_merge(self):
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        register_test_fonts()
        self.store()
        self.start_locked().let_go()
        dialog = OptionsDialog(
            self.model.snapshot(),
            apply_callback=self.service.update_app_options,
            current_config=self.service.get_config_snapshot,
        )
        self.addCleanup(lambda: delete(dialog) if isValid(dialog) else None)
        dialog._toolbar_text_check.setChecked(False)
        dialog._apply_button.click()
        self.assertTrue(dialog._edges_check.isChecked())
        self.assertFalse(dialog._apply_button.isEnabled())
        dialog._grayscale_check.setChecked(True)
        dialog.accept()
        self.assertEqual(
            self.saved(),
            replace(STORED, show_toolbar_text=False, grayscale_enabled=True),
        )


class MenuSettingInUseTests(SettingsFileInUseTestCase):
    CHANGES: ClassVar[dict] = {
        "theme": (
            lambda menu: menu._set_theme(Config.THEME_NORD),
            {"theme": Config.THEME_NORD},
        ),
        "3D display mode": (
            lambda menu: menu._set_takeoff_display_mode_3d(
                Config.DISPLAY_MODE_ORIGINAL
            ),
            {"display_mode_3d": Config.DISPLAY_MODE_ORIGINAL},
        ),
        "2D display mode": (
            lambda menu: menu._set_takeoff_display_mode_2d(
                Config.DISPLAY_MODE_ORIGINAL
            ),
            {"display_mode_2d": Config.DISPLAY_MODE_ORIGINAL},
        ),
        "grayscale": (
            lambda menu: menu._toggle_takeoff_grayscale(),
            {"grayscale_enabled": True},
        ),
        "same display mode": (
            lambda menu: menu._toggle_takeoff_display_modes_sync(),
            {
                "display_modes_synced": True,
                "display_mode_2d": Config.DISPLAY_MODE_SOLID,
            },
        ),
        "edges in 3D": (
            lambda menu: _window_of(menu).update_app_option("show_edges", False),
            {"show_edges": False},
        ),
        "tower crane in 3D": (
            lambda menu: _window_of(menu).update_app_option("show_tower_crane", False),
            {"show_tower_crane": False},
        ),
        "default style of an annotation tool": (
            lambda menu: _window_of(menu).set_annotation_style_for_tool(
                ANNOTATION_TYPE_TEXT, color="#00ff77"
            ),
            {"default_text_color": "#00ff77"},
        ),
    }

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        register_test_fonts()

    def setUp(self):
        super().setUp()
        self.addCleanup(
            set_active_annotation_styles_by_tool,
            get_active_annotation_styles_by_tool(),
            Config(),
        )

    def start_menu(self):
        text = self.store()
        self.start()
        self.menu = MenuController.__new__(MenuController)
        self.menu.config_service = self.service
        self.menu.layout_saves = Mock()
        self.pass_some_seconds()
        for seen in (self.notices, self.updates, self.records):
            seen.clear()
        return text

    def each_blocked_change(self):
        for name, (choose, changes) in self.CHANGES.items():
            with self.subTest(name):
                text = self.start_menu()
                program = self.lock(SHARE_READING)
                yield choose, changes, text, program
                program.let_go()

    def messages(self):
        return [notice["message"] for notice in self.notices]

    def test_the_change_stays_and_is_reported_once(self):
        for choose, changes, text, _program in self.each_blocked_change():
            with self.waits() as waited:
                choose(self.menu)
            self.assertAlmostEqual(sum(waited), 0.24)
            self.assertEqual(self.model.snapshot(), replace(STORED, **changes))
            self.assertEqual(self.updates, [changes])
            self.assertEqual(self.messages(), [NOT_SAVED])
            self.assertEqual(self.path.read_bytes(), text)
            self.assertEqual(self.names(), ["config.json"])
            self.assertIn(f"({', '.join(changes)})", self.records[-1])

    def test_the_next_save_writes_the_change_and_keeps_what_another_copy_wrote(self):
        for choose, changes, _text, program in self.each_blocked_change():
            choose(self.menu)
            program.let_go()
            self.store(replace(STORED, crosshair_color="#654321"))
            self.service.update_app_options({"default_auto_zoom_level": 400})
            expected = replace(
                STORED,
                crosshair_color="#654321",
                default_auto_zoom_level=400,
                **changes,
            )
            self.assertEqual(self.saved(), expected)
            self.assertEqual(self.model.snapshot(), expected)
            self.assertFalse(self.model.has_unsaved_changes)
            self.assertEqual(self.messages(), [NOT_SAVED])

    def test_the_change_is_written_at_closing(self):
        for choose, changes, _text, program in self.each_blocked_change():
            choose(self.menu)
            closing = SavedFilesService(self.service, Mock(), Mock(), EventBus())
            with self.waits():
                closing.save_kept_changes()
            self.assertTrue(self.model.has_unsaved_changes)
            program.let_go()
            closing.save_kept_changes()
            self.assertEqual(self.saved(), replace(STORED, **changes))

    def test_the_same_display_mode_entry_shows_the_mode_that_stays(self):
        self.start_menu()
        self.lock(SHARE_READING)
        with self.waits():
            self.assertIs(self.menu._toggle_takeoff_display_modes_sync(), True)
            self.assertIs(self.menu._toggle_takeoff_display_modes_sync(), False)
        self.assertEqual(
            self.model.snapshot(),
            replace(STORED, display_mode_2d=Config.DISPLAY_MODE_SOLID),
        )

    def test_a_style_that_could_not_be_saved_stays_the_style_of_the_tool(self):
        self.start_menu()
        self.lock(SHARE_READING)
        window = _window_of(self.menu)
        with self.waits():
            style = window.set_annotation_style_for_tool(
                ANNOTATION_TYPE_TEXT, color="#00ff77", font_size=31
            )
        active = get_active_annotation_style_for_tool(ANNOTATION_TYPE_TEXT)
        self.assertEqual(active, style)
        self.assertEqual((active.color, active.font_size), ("#00ff77", 31))
        kept = self.model.snapshot()
        self.assertEqual(kept.default_text_color, "#00ff77")
        self.assertEqual(kept.default_text_font.point_size, 31)
        self.menu.layout_saves.assert_called_once_with()

    def test_changes_made_one_after_another_while_blocked_all_stay(self):
        self.start_menu()
        program = self.lock(SHARE_READING)
        with self.waits() as waited:
            self.menu._set_theme(Config.THEME_NORD)
            self.menu._toggle_takeoff_grayscale()
            self.menu._set_theme(Config.THEME_LIGHT)
            self.menu._toggle_takeoff_grayscale()
            self.menu._toggle_takeoff_grayscale()
        self.assertAlmostEqual(sum(waited), 0.24)
        self.assertEqual(self.messages(), [NOT_SAVED] * 5)
        program.let_go()
        self.menu._set_takeoff_display_mode_2d(Config.DISPLAY_MODE_ORIGINAL)
        expected = replace(
            STORED,
            theme=Config.THEME_LIGHT,
            grayscale_enabled=True,
            display_mode_2d=Config.DISPLAY_MODE_ORIGINAL,
        )
        self.assertEqual(self.saved(), expected)

    def test_a_refused_options_save_undoes_only_its_own_changes(self):
        self.start_menu()
        program = self.lock(SHARE_READING)
        with self.waits():
            self.menu._set_theme(Config.THEME_NORD)
            with self.assertRaises(PermissionError):
                self.service.update_app_options(
                    {"theme": Config.THEME_LIGHT, "crosshair_color": "#654321"}
                )
        kept = replace(STORED, theme=Config.THEME_NORD)
        self.assertEqual(self.model.snapshot(), kept)
        self.assertEqual(self.messages(), [NOT_SAVED])
        self.assertEqual(self.updates, [{"theme": Config.THEME_NORD}])
        program.let_go()
        self.store(replace(STORED, crosshair_color="#abcdef"))
        self.service.update_app_options({"default_auto_zoom_level": 400})
        self.assertEqual(
            self.saved(),
            replace(kept, crosshair_color="#abcdef", default_auto_zoom_level=400),
        )

    def test_options_confirmed_without_a_change_give_no_error(self):
        self.start_menu()
        program = self.lock(SHARE_READING)
        with self.waits():
            self.menu._set_theme(Config.THEME_NORD)
            self.service.update_app_options(self.model.snapshot().to_dict())
        self.assertEqual(self.model.snapshot().theme, Config.THEME_NORD)
        program.let_go()
        self.store(replace(STORED, crosshair_color="#654321"))
        self.service.update_app_options(self.model.snapshot().to_dict())
        self.assertEqual(
            self.saved(),
            replace(STORED, theme=Config.THEME_NORD, crosshair_color="#654321"),
        )

    def test_a_later_options_save_of_the_same_setting_wins(self):
        self.start_menu()
        program = self.lock(SHARE_READING)
        with self.waits():
            self.menu._set_theme(Config.THEME_NORD)
        program.let_go()
        self.service.update_app_options({"theme": Config.THEME_LIGHT})
        self.assertEqual(self.saved(), replace(STORED, theme=Config.THEME_LIGHT))
        self.assertEqual(self.model.snapshot().theme, Config.THEME_LIGHT)
        with self.waits():
            self.lock(SHARE_READING)
            with self.assertRaises(PermissionError):
                self.service.update_app_options({"theme": Config.THEME_NORD})

    def test_a_read_only_file_is_handled_like_a_file_in_use(self):
        text = self.start_menu()
        self.path.chmod(stat.S_IREAD)
        self.addCleanup(self.path.chmod, stat.S_IWRITE | stat.S_IREAD)
        with self.waits():
            self.menu._set_theme(Config.THEME_NORD)
        self.assertEqual(self.model.snapshot().theme, Config.THEME_NORD)
        self.assertEqual(self.messages(), [NOT_SAVED])
        self.assertEqual(self.path.read_bytes(), text)

    def test_a_copy_made_meanwhile_ends_the_message_about_a_damaged_file(self):
        damaged = json.dumps({**STORED.to_dict(), "show_edges": "yes"}).encode()
        self.path.write_bytes(damaged)
        name = hashlib.sha256(damaged).hexdigest()[:12]
        obstacle = self.path.with_name(f"config.unreadable-{name}.json")
        obstacle.mkdir()
        self.start()
        menu = MenuController.__new__(MenuController)
        menu.config_service = self.service
        menu._set_theme(Config.THEME_NORD)
        obstacle.rmdir()
        menu._toggle_takeoff_grayscale()
        self.assertFalse(self.model.damaged_file_has_no_copy)
        self.lock(SHARE_READING)
        with self.waits():
            menu._set_theme(Config.THEME_LIGHT)
        self.assertEqual(self.messages(), [NO_COPY, NOT_SAVED])


class DamagedFileWithoutACopyTests(SettingsFileInUseTestCase):
    READABLE = replace(STORED, show_edges=False)

    def damage(self, content=None):
        damaged = (
            json.dumps({**STORED.to_dict(), "show_edges": "yes"}).encode()
            if content is None
            else content
        )
        self.path.write_bytes(damaged)
        return damaged

    def copy_path(self, content):
        name = hashlib.sha256(content).hexdigest()[:12]
        return self.path.with_name(f"config.unreadable-{name}.json")

    def start_damaged(self, content=None):
        damaged = self.damage(content)
        obstacle = self.copy_path(damaged)
        obstacle.mkdir()
        self.start()
        self.pass_some_seconds()
        return damaged, obstacle

    def messages(self):
        return [event["message"] for event in self.notices]

    def test_the_file_stays_untouched_and_its_readable_settings_are_used(self):
        damaged, _obstacle = self.start_damaged()
        self.assertEqual(self.model.snapshot(), self.READABLE)
        self.assertEqual(self.path.read_bytes(), damaged)
        self.assertEqual(self.notices, [])
        (message,) = self.records
        self.assertTrue(
            message.startswith(
                f"Error reading configuration: The damaged settings file {self.path} "
                "is left as it is, because no copy of it can be made (show_edges): "
            ),
            message,
        )
        self.assertEqual(
            read_startup_theme_choice(JsonConfigRepository(self.path, self.logger)),
            Config.THEME_DARK,
        )

    def test_a_correction_at_the_start_does_not_touch_the_damaged_file(self):
        damaged, _obstacle = self.start_damaged(b'{"theme": "purple", "show_edges": 5}')
        self.assertEqual(self.model.snapshot(), Config())
        self.assertEqual(self.path.read_bytes(), damaged)

    def test_a_file_that_is_no_settings_file_stays_untouched_too(self):
        damaged, _obstacle = self.start_damaged(b"{broken")
        self.assertEqual(self.model.snapshot(), Config())
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.path.read_bytes(), damaged)
        self.assertEqual(self.messages(), [NO_COPY])

    def test_the_person_is_told_once_while_no_copy_can_be_made(self):
        damaged = self.damage()
        self.copy_path(damaged).mkdir()
        with self.waits() as waited:
            self.start()
            self.assertAlmostEqual(sum(waited), 0.24)
            waited.clear()
            for level in (100, 200, 321):
                self.service.update_app_options({"default_auto_zoom_level": level})
        self.assertEqual(waited, [])
        self.assertEqual(self.notices, [{"message": NO_COPY, "unsaved_change": False}])
        self.assertEqual(self.path.read_bytes(), damaged)
        self.assertEqual(
            self.model.snapshot(), replace(self.READABLE, default_auto_zoom_level=321)
        )
        self.assertIn("(default_auto_zoom_level)", self.records[-1])
        self.assertNotRegex(self.records[-1], r"\b321\b")

    def test_the_copy_is_made_before_the_first_save_that_can_make_it(self):
        damaged, obstacle = self.start_damaged()
        self.service.update_app_options({"default_auto_zoom_level": 400})
        obstacle.rmdir()
        self.service.update_app_options({"grayscale_enabled": True})
        expected = replace(
            self.READABLE, default_auto_zoom_level=400, grayscale_enabled=True
        )
        self.assertEqual(self.saved(), expected)
        self.assertEqual(self.model.snapshot(), expected)
        self.assertEqual(self.copy_path(damaged).read_bytes(), damaged)
        self.service.update_app_options({"show_edges": True})
        self.assertEqual(self.saved(), replace(expected, show_edges=True))
        self.assertEqual(self.messages(), [NO_COPY])

    def test_the_copy_holds_the_damaged_file_as_it_is_at_that_save(self):
        self.start_damaged()
        damaged = self.damage(b'{"theme": "nord", "show_edges": 5}')
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.copy_path(damaged).read_bytes(), damaged)
        self.assertEqual(
            self.saved(), Config(theme=Config.THEME_NORD, grayscale_enabled=True)
        )

    def test_a_file_repaired_meanwhile_is_merged_without_a_copy(self):
        self.start_damaged()
        self.store()
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.saved(), replace(STORED, grayscale_enabled=True))
        self.assertEqual(self.notices, [])

    def test_a_file_that_disappeared_is_written_from_the_settings_in_memory(self):
        self.start_damaged()
        self.path.unlink()
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.saved(), replace(self.READABLE, grayscale_enabled=True))
        self.assertEqual(self.notices, [])

    def test_a_copy_with_the_same_content_that_is_in_use_counts_as_made(self):
        damaged = self.damage()
        self.copy_path(damaged).write_bytes(damaged)
        reader = OtherProgram(self.copy_path(damaged), SHARE_READING)
        self.addCleanup(reader.let_go)
        self.start()
        self.assertEqual(self.model.snapshot(), self.READABLE)
        self.pass_some_seconds()
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.saved(), replace(self.READABLE, grayscale_enabled=True))
        self.assertEqual(self.notices, [])

    def test_a_copy_with_other_content_that_is_in_use_does_not_count(self):
        damaged = self.damage()
        self.copy_path(damaged).write_bytes(b"other")
        reader = OtherProgram(self.copy_path(damaged), SHARE_READING)
        self.addCleanup(reader.let_go)
        self.start()
        self.service.update_app_options({"grayscale_enabled": True})
        self.assertEqual(self.path.read_bytes(), damaged)
        self.assertEqual(self.messages(), [NO_COPY])

    def test_each_failed_save_shows_the_message_of_its_own_reason_only(self):
        _damaged, obstacle = self.start_damaged()
        self.service.update_app_options({"grayscale_enabled": True})
        program = self.lock()
        self.service.update_app_options({"show_tower_crane": False})
        program.let_go()
        obstacle.rmdir()
        reader = self.lock(SHARE_READING)
        self.service.update_app_options({"show_toolbar_text": False})
        self.assertEqual(self.messages(), [NO_COPY, NOT_SAVED, NOT_SAVED])
        reader.let_go()
        self.update_until_saved({"theme": Config.THEME_NORD})
        self.assertEqual(
            self.saved(),
            replace(
                self.READABLE,
                grayscale_enabled=True,
                show_tower_crane=False,
                show_toolbar_text=False,
                theme=Config.THEME_NORD,
            ),
        )


if __name__ == "__main__":
    unittest.main()
