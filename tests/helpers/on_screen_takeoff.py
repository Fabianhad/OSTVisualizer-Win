"""A stand-in for a computer on which On-Screen Takeoff is not running.

The app turns editing off while On-Screen Takeoff runs, so a test that edits
through the whole app would otherwise depend on what is open on the computer.
"""

from contextlib import contextmanager
from unittest.mock import patch

from ost_visualizer.infrastructure.monitoring import ost_winevent


class _MissingEvent:
    def open(self, _name):
        return False

    def close(self):
        pass


@contextmanager
def on_screen_takeoff_closed():
    with (
        patch.object(ost_winevent, "WinEvent", _MissingEvent),
        patch.object(ost_winevent, "is_process_running", return_value=False),
    ):
        yield
