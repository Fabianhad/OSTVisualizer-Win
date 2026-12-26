import codecs
import json
import logging
import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ost_visualizer.domain.aggregates.config_aggregate import ConfigAggregate
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.font_definition import FontDefinition
from ost_visualizer.infrastructure.persistence.repositories import (
    json_config_repository,
    json_repository_base,
)
from ost_visualizer.infrastructure.persistence.repositories.json_config_repository import (
    JsonConfigRepository,
)

CHOSEN = Config(
    theme="dark",
    show_edges=True,
    default_auto_zoom_level=250,
    crosshair_line_thickness=4,
    crosshair_color="#123456",
    hotlink_target="view",
    pdf_annotation_caption_ids=("area",),
    default_text_color="#abcdef",
    default_text_font=FontDefinition("Calibri", "Regular", 14, 400, True, False),
    default_area_label_font=FontDefinition("Calibri", "Bold", 9, 700, False, True),
)


class ConfigRepositoryFontColorTests(unittest.TestCase):
    def test_the_settings_folder_is_used_when_no_path_is_given(self):
        with TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            with patch.object(
                json_config_repository, "get_app_data_dir", return_value=folder
            ):
                repository = JsonConfigRepository()
            self.assertEqual(repository.config_path, folder / "config.json")
            repository.save(Config(theme="dark"))
            self.assertEqual([path.name for path in folder.iterdir()], ["config.json"])
            self.assertEqual(repository.load().theme, "dark")

    def test_a_number_that_is_not_finite_is_handled_like_any_other_wrong_value(self):
        for number in ("Infinity", "-Infinity", "NaN", "1e999"):
            with self.subTest(number=number), TemporaryDirectory() as temp_dir:
                config_path = Path(temp_dir) / "config.json"
                config_path.write_text(
                    f'{{"theme": "dark", "default_auto_zoom_level": {number}}}',
                    encoding="utf-8",
                )
                repository = JsonConfigRepository(config_path)
                with self.assertLogs(repository.logger, "WARNING") as logs:
                    aggregate = ConfigAggregate(repository)
                self.assertEqual(len(logs.records), 1)
                self.assertIn("default_auto_zoom_level", logs.output[0])
                self.assertEqual(aggregate.snapshot(), Config(theme="dark"))

    def test_config_repository_round_trip_uses_only_the_canonical_file(self):
        with TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            repository = JsonConfigRepository(config_path)
            expected = Config(
                default_area_label_color="#123456",
                inactive_object_color="#abcdef",
            )
            repository.save(expected)
            self.assertEqual(repository.load(), expected)
            self.assertEqual(
                sorted(path.name for path in Path(temp_dir).iterdir()),
                ["config.json"],
            )
            self.assertEqual(
                json.loads(config_path.read_text(encoding="utf-8")),
                expected.to_dict(),
            )
            self.assertNotEqual(expected, Config())
            self.assertEqual(
                JsonConfigRepository(config_path).load().default_area_label_color,
                "#123456",
            )

    def test_config_repository_load_reports_missing_and_malformed_files(self):
        with TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            repository = JsonConfigRepository(config_path)
            with self.assertRaises(FileNotFoundError):
                repository.load()
            config_path.write_text("{broken", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid JSON"):
                repository.load()
            self.assertEqual(config_path.read_text(encoding="utf-8"), "{broken")


class DamagedConfigFileTests(unittest.TestCase):
    LOGGER = "test.config"

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        budget = patch.object(
            json_repository_base,
            "_SAVED_FILE_WAITS",
            json_repository_base._SharedWaits(),
        )
        budget.start()
        self.addCleanup(budget.stop)

    def start(self, level="WARNING"):
        logger = logging.getLogger(self.LOGGER)
        with self.assertLogs(self.LOGGER, level) as logs:
            aggregate = ConfigAggregate(JsonConfigRepository(self.path, logger), logger)
        return aggregate, [record.getMessage() for record in logs.records]

    def start_without_a_message(self):
        logger = logging.getLogger(self.LOGGER)
        with self.assertNoLogs(self.LOGGER, "DEBUG"):
            return ConfigAggregate(JsonConfigRepository(self.path, logger), logger)

    def copies(self):
        return sorted(self.path.parent.glob("config.unreadable-*.json"))

    def names(self):
        return sorted(path.name for path in self.path.parent.iterdir())

    def test_one_wrong_value_resets_that_value_only_and_keeps_the_file_as_it_was(self):
        wrong = {
            "show_edges": "yes",
            "default_auto_zoom_level": None,
            "crosshair_line_thickness": [1],
            "pdf_annotation_caption_ids": "area",
            "hotlink_target": None,
            "crosshair_color": 5,
            "default_text_color": {},
            "default_text_font": "Arial",
            "default_area_label_font": {"family": "Arial"},
        }
        for key, value in wrong.items():
            with self.subTest(key):
                stored = {
                    **CHOSEN.to_dict(),
                    key: value,
                }
                text = json.dumps(stored, indent=7)
                self.path.write_text(text, encoding="utf-8")
                before = set(self.copies())
                aggregate, messages = self.start()
                self.assertEqual(
                    aggregate.snapshot(),
                    replace(CHOSEN, **{key: getattr(Config(), key)}),
                )
                (kept,) = set(self.copies()) - before
                self.assertEqual(kept.read_text(encoding="utf-8"), text)
                (message,) = messages
                self.assertEqual(
                    message,
                    "Unreadable settings are replaced by their defaults "
                    f"({key}); the saved file is kept as {kept.name}",
                )
                kept.unlink()

    def test_an_unknown_value_resets_that_setting_only_without_a_copy(self):
        unknown = {
            "theme": "purple",
            "display_mode_3d": "Glass",
            "mouse_pressed_snap_angle": 44,
            "snap_to_grid_threshold_px": 7777,
            "crosshair_color": "chartreuse",
        }
        for key, value in unknown.items():
            with self.subTest(key):
                self.path.write_text(
                    json.dumps({**CHOSEN.to_dict(), key: value}), encoding="utf-8"
                )
                aggregate, messages = self.start("DEBUG")
                default = getattr(Config(), key)
                expected = replace(CHOSEN, **{key: default})
                self.assertEqual(aggregate.snapshot(), expected)
                self.assertEqual(
                    messages, [f"Invalid {key} in config; using default '{default}'"]
                )
                self.assertEqual(self.names(), ["config.json"])
                self.assertEqual(
                    json.loads(self.path.read_text(encoding="utf-8")),
                    expected.to_dict(),
                )

    def test_every_wrong_value_is_named_in_the_message(self):
        self.path.write_text(
            '{"show_edges": "yes", "theme": "dark", "crosshair_color": 5}',
            encoding="utf-8",
        )
        aggregate, (message,) = self.start()
        self.assertIn("(show_edges, crosshair_color)", message)
        self.assertEqual(aggregate.theme, Config.THEME_DARK)

    def test_the_whole_copy_reaches_the_disk_before_it_gets_its_name(self):
        self.path.write_bytes(b"broken")
        flush_to_disk, flushed = os.fsync, []

        def fsync(handle):
            flushed.append((os.fstat(handle).st_size, self.copies()))
            flush_to_disk(handle)

        with patch("os.fsync", fsync):
            self.start()
        self.assertEqual(flushed[0], (len(b"broken"), []))

    def test_a_file_that_is_no_settings_file_gives_defaults_and_is_kept(self):
        good = json.dumps(CHOSEN.to_dict()).encode()
        for name, damaged in {
            "truncated": good[: len(good) // 2],
            "empty": b"",
            "not text": b"\xff\xfe\x00{",
            "a list": b"[1, 2]\r\n",
            "nothing": b"null",
            "too deep": b"[" * 100_000,
            "another encoding": '{"theme": "dark", "x": "Caf\xe9"}'.encode("cp1252"),
        }.items():
            with self.subTest(name):
                self.path.write_bytes(damaged)
                aggregate, messages = self.start()
                self.assertEqual(aggregate.snapshot(), Config())
                self.assertEqual(
                    json.loads(self.path.read_text(encoding="utf-8")),
                    Config().to_dict(),
                )
                (kept,) = self.copies()
                self.assertEqual(kept.read_bytes(), damaged)
                self.assertIn(kept.name, messages[0])
                kept.unlink()

    def test_the_log_names_the_file_and_never_its_content(self):
        for damaged in (b'{"theme": "secret-value", broken', b'{"theme": "\xe9"}'):
            with self.subTest(damaged):
                self.path.write_bytes(damaged)
                _aggregate, messages = self.start()
                (kept,) = self.copies()
                reason = f"Invalid JSON in {self.path}"
                self.assertEqual(
                    messages,
                    [
                        (
                            f"Unreadable settings are replaced by their defaults ({reason});"
                            f" the saved file is kept as {kept.name}"
                        ),
                        f"{reason}; resetting to defaults",
                    ],
                )
                kept.unlink()

    def test_the_copy_outlives_later_starts_and_saves(self):
        damaged = b'{"theme": "dark", "show_edges": "yes"}'
        self.path.write_bytes(damaged)
        for _start in range(3):
            aggregate, _messages = self.start()
        (kept,) = self.copies()
        aggregate.update_options(replace(aggregate.snapshot(), show_edges=True))
        aggregate = self.start_without_a_message()
        self.assertEqual(
            (aggregate.theme, aggregate.show_edges), (Config.THEME_DARK, True)
        )
        self.assertEqual(self.names(), ["config.json", kept.name])
        self.assertEqual(kept.read_bytes(), damaged)

    def test_only_the_five_newest_copies_stay(self):
        other = self.path.with_name("workspace_state.unreadable-0.json")
        other.write_bytes(b"other")
        written = []
        for number in range(7):
            damaged = f"broken {number}".encode()
            self.path.write_bytes(damaged)
            before = set(self.copies())
            self.start()
            (kept,) = set(self.copies()) - before
            os.utime(kept, (1000 + number, 1000 + number))
            written.append(damaged)
        self.assertEqual(
            sorted(path.read_bytes() for path in self.copies()), written[2:]
        )
        self.assertTrue(other.exists())

    def test_a_new_copy_stays_when_the_older_ones_have_later_dates(self):
        older = [
            self.path.with_name(f"config.unreadable-{number}.json")
            for number in range(5)
        ]
        year_2100 = 4102444800
        for number, copy_path in enumerate(older):
            copy_path.write_bytes(b"older")
            os.utime(copy_path, (year_2100 + number, year_2100 + number))
        self.path.write_bytes(b"broken today")
        self.start()
        (kept,) = set(self.copies()) - set(older)
        self.assertEqual(kept.read_bytes(), b"broken today")
        self.assertEqual(self.copies(), sorted([kept, *older[1:]]))

    def test_a_byte_order_mark_before_the_settings_is_no_damage(self):
        saved = codecs.BOM_UTF8 + json.dumps(CHOSEN.to_dict()).encode()
        self.path.write_bytes(saved)
        aggregate = self.start_without_a_message()
        self.assertEqual(aggregate.snapshot(), CHOSEN)
        self.assertEqual(self.names(), ["config.json"])
        self.assertEqual(self.path.read_bytes(), saved)

    def test_the_copy_of_a_damaged_file_keeps_its_byte_order_mark(self):
        damaged = codecs.BOM_UTF8 + b'{"theme": "dark", "show_edges": "yes"}'
        self.path.write_bytes(damaged)
        aggregate, _messages = self.start()
        self.assertEqual(aggregate.theme, Config.THEME_DARK)
        (kept,) = self.copies()
        self.assertEqual(kept.read_bytes(), damaged)

    def test_a_copy_that_cannot_be_written_does_not_stop_the_start(self):
        self.path.write_bytes(b'{"theme": "dark", "show_edges": "yes"}')
        with (
            patch.object(Path, "replace", side_effect=PermissionError(13, "denied")),
            patch.object(json_repository_base.time, "sleep"),
        ):
            aggregate, messages = self.start()
        self.assertEqual(aggregate.theme, Config.THEME_DARK)
        self.assertEqual(
            messages,
            [
                (
                    f"Error reading configuration: The damaged settings file {self.path} "
                    "is left as it is, because no copy of it can be made (show_edges): "
                    "[Errno 13] denied"
                )
            ],
        )
        self.assertEqual(
            self.path.read_bytes(), b'{"theme": "dark", "show_edges": "yes"}'
        )
        self.assertEqual(self.names(), ["config.json"])

    def test_a_copy_waits_for_a_file_that_is_in_use_for_a_moment(self):
        self.path.write_bytes(b"broken")
        replace_file, refusals = Path.replace, [PermissionError(13, "in use")]

        def busy(path, target):
            if refusals:
                raise refusals.pop()
            return replace_file(path, target)

        with (
            patch.object(Path, "replace", busy),
            patch.object(json_repository_base.time, "sleep"),
        ):
            self.start()
        (kept,) = self.copies()
        self.assertEqual(kept.read_bytes(), b"broken")

    def test_a_blocked_file_is_waited_for_again_after_exactly_two_seconds(self):
        repository = JsonConfigRepository(self.path)
        repository.save(CHOSEN)
        now, waited, refusals = [100.0], [], []
        replace_file = Path.replace

        def busy(path, target):
            if refusals.pop() if refusals else True:
                raise PermissionError(13, "in use")
            return replace_file(path, target)

        def seconds_waited():
            waited.clear()
            with self.assertRaises(PermissionError):
                repository.save(Config())
            return round(sum(waited), 3)

        with (
            patch.object(Path, "replace", busy),
            patch.object(json_repository_base.time, "monotonic", lambda: now[0]),
            patch.object(json_repository_base.time, "sleep", waited.append),
            self.assertLogs(json_repository_base.__name__, "ERROR"),
        ):
            self.assertEqual(seconds_waited(), 0.24)
            now[0] = 101.999
            self.assertEqual(seconds_waited(), 0)
            now[0] = 102.0
            self.assertEqual(seconds_waited(), 0.24)
            now[0] = 104.0
            refusals[:] = [False, True, True]
            repository.save(CHOSEN)
            self.assertEqual(seconds_waited(), 0.14)

    def test_unknown_keys_of_a_newer_version_are_no_damage(self):
        newer = {"theme": "dark", "setting_of_a_newer_version": {"a": [1]}}
        self.path.write_text(json.dumps(newer), encoding="utf-8")
        aggregate = self.start_without_a_message()
        self.assertEqual(aggregate.snapshot(), Config(theme="dark"))
        self.assertEqual(self.names(), ["config.json"])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), newer)

    def test_a_file_that_cannot_be_opened_is_neither_copied_nor_overwritten(self):
        text = json.dumps(CHOSEN.to_dict())
        self.path.write_text(text, encoding="utf-8")
        open_file = Path.open

        def locked(path, *args, **kwargs):
            if path == self.path:
                raise PermissionError(13, "in use")
            return open_file(path, *args, **kwargs)

        with patch.object(Path, "open", locked):
            aggregate, messages = self.start()
        self.assertEqual(aggregate.snapshot(), Config())
        self.assertEqual(
            messages,
            [f"Error reading configuration: Unable to read configuration {self.path}"],
        )
        self.assertEqual(self.names(), ["config.json"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)
