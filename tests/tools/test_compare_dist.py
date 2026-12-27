import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tools import compare_dist


def _write(root, name, size):
    path = Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


class CompareDistTests(unittest.TestCase):
    def test_removed_added_and_resized_files_and_totals_are_reported(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            old, new = Path(folder) / "old", Path(folder) / "new"
            _write(old, "Visualizer.exe", 300)
            _write(old, "PySide6/qt-plugins/tls/qopensslbackend.dll", 50)
            _write(old, "same.dll", 10)
            _write(new, "Visualizer.exe", 280)
            _write(new, "same.dll", 10)
            _write(new, "new.txt", 5)
            lines = compare_dist.report(
                compare_dist.inventory(old), compare_dist.inventory(new), top=2
            )
        self.assertEqual(
            lines,
            [
                "Removed: 1 files, 50 bytes",
                "              50  PySide6/qt-plugins/tls/qopensslbackend.dll",
                "Added: 1 files, 5 bytes",
                "               5  new.txt",
                "Changed size: 1 files",
                "             300 -> 280 (-20)  Visualizer.exe",
                "Total: 3 files, 360 bytes -> 3 files, 295 bytes (-65)",
                "Biggest 2 files of the new folder:",
                "             280  Visualizer.exe",
                "              10  same.dll",
            ],
        )

    def test_the_command_line_refuses_a_missing_folder(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = compare_dist.main([folder, str(Path(folder) / "missing")])
        self.assertEqual(code, 2)
        self.assertIn("Not a folder:", output.getvalue())

    def test_the_command_line_prints_the_report_of_the_old_and_the_new_folder(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            old, new = Path(folder) / "old", Path(folder) / "new"
            _write(old, "gone.dll", 7)
            _write(new, "b.dll", 5)
            _write(new, "a.dll", 5)
            _write(new, "small.dll", 1)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = compare_dist.main([str(old), str(new), "--top", "2"])
        self.assertEqual(code, 0)
        lines = output.getvalue().splitlines()
        self.assertEqual(lines[0], "Removed: 1 files, 7 bytes")
        self.assertEqual(
            lines[-3:],
            [
                "Biggest 2 files of the new folder:",
                "               5  a.dll",
                "               5  b.dll",
            ],
        )

    def test_a_missing_old_folder_is_refused_too(self):
        with (
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            code = compare_dist.main([str(Path(folder) / "missing"), folder])
        self.assertEqual(code, 2)
        self.assertIn("Not a folder:", output.getvalue())


if __name__ == "__main__":
    unittest.main()
