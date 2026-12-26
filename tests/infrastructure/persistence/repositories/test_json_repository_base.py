"""Atomic replacement, first-writer ownership, and read failures."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.infrastructure.persistence.repositories import (
    json_repository_base,
)
from ost_visualizer.infrastructure.persistence.repositories.json_repository_base import (
    JsonRepositoryBase,
)
from tests.helpers import skips
from tests.helpers.file_in_use import OtherProgram


def _in_use(winerror):
    error = PermissionError(13, "in use")
    error.winerror = winerror
    return error


class JsonRepositoryBaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "nested" / "state.json"
        self.repository = JsonRepositoryBase(self.path, "test state")

    def test_save_replaces_complete_record_and_removes_temporary_files(self):
        self.repository._save_json({"old": [1, 2]})
        self.repository._save_json({"new": "café"})
        self.assertEqual(self.repository._load_json(), {"new": "café"})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_text_written_as_utf_8_is_read_as_the_same_text(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b'{"name": "caf\xc3\xa9 \xe6\xbc\xa2"}')
        self.assertEqual(self.repository._load_json(), {"name": "caf\u00e9 \u6f22"})

    def test_the_complete_record_reaches_the_disk_before_it_gets_its_name(self):
        flush_to_disk = os.fsync
        for save in ("_save_json", "_save_json_if_absent"):
            with self.subTest(save=save):
                path = self.path.parent / save / "deeper" / "state.json"
                flushed = []

                def fsync(handle, path=path, flushed=flushed):
                    flushed.append((os.fstat(handle).st_size, path.exists()))
                    flush_to_disk(handle)

                with patch("os.fsync", fsync):
                    getattr(JsonRepositoryBase(path, "test state"), save)({"a": 12345})
                self.assertEqual(path.read_text(encoding="utf-8"), '{\n  "a": 12345\n}')
                self.assertEqual(flushed, [(path.stat().st_size, False)])

    def test_failed_replace_preserves_prior_record_and_removes_temporary_file(self):
        self.repository._save_json({"committed": True})
        with (
            patch.object(Path, "replace", side_effect=PermissionError("locked")),
            patch.object(json_repository_base.time, "sleep"),
            self.assertLogs(self.repository.logger, level="ERROR") as logs,
            self.assertRaises(PermissionError),
        ):
            self.repository._save_json({"committed": False})
        self.assertEqual(len(logs.records), 1)
        self.assertIn("Failed to save test state", logs.records[0].getMessage())
        self.assertEqual(self.repository._load_json(), {"committed": True})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_a_file_in_use_for_a_moment_is_saved_after_a_short_wait(self):
        for error in (13, 32, 33):
            with self.subTest(winerror=error):
                self.repository._save_json({"committed": False})
                refusals = [_in_use(error), _in_use(error)]
                replace = Path.replace

                def busy(path, target, refusals=refusals, replace=replace):
                    if refusals:
                        raise refusals.pop()
                    return replace(path, target)

                with (
                    patch.object(Path, "replace", busy),
                    patch.object(json_repository_base.time, "sleep") as sleep,
                    self.assertNoLogs(self.repository.logger),
                ):
                    self.repository._save_json({"committed": True})
                self.assertEqual(sleep.call_count, 2)
                self.assertEqual(self.repository._load_json(), {"committed": True})
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_a_file_that_stays_in_use_fails_with_its_own_error_in_under_half_a_second(
        self,
    ):
        self.repository._save_json({"committed": True})
        error = _in_use(32)
        with (
            patch.object(Path, "replace", side_effect=error) as replace,
            patch.object(json_repository_base.time, "sleep") as sleep,
            self.assertLogs(self.repository.logger, level="ERROR") as logs,
            self.assertRaises(PermissionError) as raised,
        ):
            self.repository._save_json({"committed": False})
        self.assertIs(raised.exception, error)
        self.assertEqual(len(logs.records), 1)
        waits = [entry.args[0] for entry in sleep.call_args_list]
        self.assertEqual(waits, [0.02, 0.04, 0.08, 0.1])
        self.assertEqual(replace.call_count, 5)
        self.assertEqual(self.repository._load_json(), {"committed": True})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_a_save_that_fails_for_another_reason_does_not_wait(self):
        for name, error in (
            ("replace", OSError(28, "disk full")),
            ("open", PermissionError(13, "folder denied")),
        ):
            with (
                self.subTest(name),
                patch.object(Path, name, side_effect=error) as failing,
                patch.object(json_repository_base.time, "sleep") as sleep,
                self.assertLogs(self.repository.logger, level="ERROR"),
                self.assertRaises(OSError) as raised,
            ):
                self.repository._save_json({"a": 1})
            self.assertIs(raised.exception, error)
            sleep.assert_not_called()
            failing.assert_called_once()

    def test_create_if_absent_preserves_first_writer(self):
        self.assertTrue(self.repository._save_json_if_absent({"owner": "first"}))
        self.assertFalse(self.repository._save_json_if_absent({"owner": "second"}))
        self.assertEqual(self.repository._load_json(), {"owner": "first"})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_failed_create_if_absent_leaves_no_record_or_temporary_file(self):
        with (
            patch("os.link", side_effect=PermissionError("denied")),
            self.assertLogs(self.repository.logger, level="ERROR") as logs,
            self.assertRaises(PermissionError),
        ):
            self.repository._save_json_if_absent({"owner": "first"})
        self.assertEqual(len(logs.records), 1)
        self.assertIn("Failed to initialize test state", logs.records[0].getMessage())
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assertTrue(self.repository._save_json_if_absent({"owner": "retry"}))
        self.assertEqual(self.repository._load_json(), {"owner": "retry"})

    def test_missing_and_malformed_records_have_distinct_failures(self):
        with self.assertRaises(FileNotFoundError):
            self.repository._load_json()
        self.path.parent.mkdir()
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid JSON") as raised:
            self.repository._load_json()
        self.assertNotIsInstance(raised.exception, FileNotFoundError)
        self.assertIsInstance(raised.exception.__cause__, json.JSONDecodeError)

    def test_unreadable_record_is_reported_as_read_failure_not_missing(self):
        self.path.mkdir(parents=True)
        with self.assertRaisesRegex(OSError, "Unable to read test state") as raised:
            self.repository._load_json()
        self.assertNotIsInstance(raised.exception, FileNotFoundError)
        self.assertIsInstance(raised.exception.__cause__, OSError)

    def _copies(self):
        return sorted(
            path.read_bytes()
            for path in self.path.parent.glob("state.unreadable-*.json")
        )

    def _keep_five_copies(self):
        self.path.parent.mkdir()
        for number in range(5):
            name = self.repository._keep_unreadable_copy(b"%d" % number)
            os.utime(self.path.with_name(name), (1000 + number, 1000 + number))

    @skips.requires_windows
    def test_an_old_copy_in_use_does_not_stop_the_next_copy(self):
        self._keep_five_copies()
        program = OtherProgram(self.repository._unreadable_copy_path(b"0"))
        self.addCleanup(program.let_go)
        self.repository._keep_unreadable_copy(b"new")
        program.let_go()
        self.assertIn(b"new", self._copies())
        self.assertIn(b"0", self._copies())

    def test_no_older_copy_is_removed_when_the_new_one_fails(self):
        self._keep_five_copies()
        before = self._copies()
        with (
            patch.object(Path, "replace", side_effect=OSError("disk full")),
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            self.repository._keep_unreadable_copy(b"new")
        self.assertEqual(self._copies(), before)
