import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from tests.integration.selection.real_window_support import (
    RealWindow,
    in_access_child,
    pump,
)


def _pooled_paths(real):
    connections = real._connections
    return set(connections._read_conns) | set(connections._write_conns)


def _lock_files(real):
    return sorted(
        path.name
        for path in real.seeded.db.parent.iterdir()
        if path.suffix.lower() in (".ldb", ".laccdb")
    )


class RealWindowResourceTests(unittest.TestCase):
    """The app releases its Access connections when a database is unloaded and
    when the window closes, so no connection or lock file outlives either."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @in_access_child
    def test_unloading_the_database_closes_its_connections_and_lock_file(self):
        real = RealWindow(self)
        self.assertTrue(_pooled_paths(real))
        real.window.handlers.file_ops.unload_file_path(str(real.seeded.db))
        pump(1.0)
        self.assertEqual(_pooled_paths(real), set())
        self.assertEqual(_lock_files(real), [])

    @in_access_child
    def test_closing_the_window_closes_every_connection_and_render_worker(self):
        real = RealWindow(self)
        self.assertTrue(_pooled_paths(real))
        real._close()
        self.assertEqual(_pooled_paths(real), set())
        self.assertEqual(_lock_files(real), [])
        real._assert_nothing_left_behind()


if __name__ == "__main__":
    unittest.main()
