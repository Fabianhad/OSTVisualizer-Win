import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.presentation.visualization.utils.replaced_files import (
    files_replaced_on_success,
)

_MODULE = "ost_visualizer.presentation.visualization.utils.replaced_files"


class FilesReplacedOnSuccessTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.first = self.folder / "first.txt"
        self.second = self.folder / "second.txt"

    def _contents(self):
        return {path.name: path.read_bytes() for path in self.folder.iterdir()}

    def _export(self):
        with files_replaced_on_success(str(self.first), str(self.second)) as written:
            for number, path in enumerate(written):
                Path(path).write_bytes(b"new%d" % number)

    def test_the_files_are_written_beside_their_targets_and_replace_them(self):
        self.first.write_bytes(b"old")
        with files_replaced_on_success(str(self.first)) as (written,):
            self.assertEqual(Path(written).parent, self.folder)
            self.assertRegex(Path(written).name, r"^\.export-\w+\.tmp$")
            Path(written).write_bytes(b"new")
            self.assertEqual(self.first.read_bytes(), b"old")
        self.assertEqual(self._contents(), {"first.txt": b"new"})

    def test_several_files_replace_existing_and_missing_targets(self):
        for old in ((), (self.first,), (self.second,), (self.first, self.second)):
            with self.subTest(old=[path.name for path in old]):
                for path in self.folder.iterdir():
                    path.unlink()
                for path in old:
                    path.write_bytes(b"old")
                self._export()
                self.assertEqual(
                    self._contents(), {"first.txt": b"new0", "second.txt": b"new1"}
                )

    def test_an_exception_keeps_the_old_files_and_removes_the_new_ones(self):
        for error in (RuntimeError, KeyboardInterrupt):
            with self.subTest(error=error.__name__):
                self.first.write_bytes(b"old")
                with (
                    self.assertRaises(error),
                    files_replaced_on_success(
                        str(self.first), str(self.second)
                    ) as written,
                ):
                    Path(written[0]).write_bytes(b"new")
                    raise error
                self.assertEqual(self._contents(), {"first.txt": b"old"})

    def test_a_second_file_that_cannot_be_replaced_puts_the_first_one_back(self):
        self.second.write_bytes(b"old second")
        for old_first in (None, b"old first"):
            with self.subTest(old_first=old_first):
                expected = {"second.txt": b"old second"}
                if old_first is not None:
                    self.first.write_bytes(old_first)
                    expected["first.txt"] = old_first
                with (
                    open(self.second, "rb"),
                    self.assertRaises(PermissionError),
                ):
                    self._export()
                self.assertEqual(self._contents(), expected)

    def test_a_read_only_file_is_kept_and_leaves_no_copy_beside_it(self):
        old = {
            "first.txt": b"old first",
            "second.txt": b"old second",
            ".old-mine.tmp": b"a file of the user",
        }
        for name, content in old.items():
            (self.folder / name).write_bytes(content)
        for read_only in (self.first, self.second):
            with self.subTest(read_only=read_only.name):
                read_only.chmod(stat.S_IREAD)
                with self.assertRaises(PermissionError):
                    self._export()
                self.assertEqual(self._contents(), old)
                self.assertFalse(read_only.stat().st_mode & stat.S_IWRITE)
                read_only.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_the_old_copy_stays_when_it_cannot_be_put_back(self):
        self.first.write_bytes(b"old first")
        replace = os.replace
        calls = []

        def refuse_after_the_first(source, target):
            calls.append(target)
            if len(calls) > 1:
                raise PermissionError
            replace(source, target)

        with (
            patch(f"{_MODULE}.os.replace", refuse_after_the_first),
            self.assertRaises(PermissionError),
        ):
            self._export()
        self.assertEqual(calls, [str(self.first), str(self.second), str(self.first)])
        self.assertEqual(self.first.read_bytes(), b"new0")
        self.assertEqual(
            [path.read_bytes() for path in self.folder.glob(".old-*.tmp")],
            [b"old first"],
        )
        self.assertEqual(len(self._contents()), 2)

    def test_a_copy_that_fails_leaves_the_old_files_only(self):
        self.first.write_bytes(b"old")
        with (
            patch(f"{_MODULE}.shutil.copy2", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self._export()
        self.assertEqual(self._contents(), {"first.txt": b"old"})

    def test_the_new_file_is_on_the_disk_before_it_replaces_the_old_one(self):
        events = []
        replace = os.replace

        def record(source, target):
            events.append("replace")
            replace(source, target)

        with (
            patch(f"{_MODULE}.os.fsync", lambda _file: events.append("sync")),
            patch(f"{_MODULE}.os.replace", record),
        ):
            self._export()
        self.assertEqual(events, ["sync", "sync", "replace", "replace"])

    def test_a_missing_folder_is_reported_before_anything_is_written(self):
        with (
            self.assertRaises(FileNotFoundError),
            files_replaced_on_success(str(self.folder / "missing" / "a.txt")),
        ):
            self.fail("nothing may be written")
        self.assertEqual(self._contents(), {})

    def test_a_refused_second_file_removes_the_first_new_one(self):
        with (
            self.assertRaises(FileNotFoundError),
            files_replaced_on_success(
                str(self.first), str(self.folder / "missing" / "a.txt")
            ),
        ):
            self.fail("nothing may be written")
        self.assertEqual(self._contents(), {})
