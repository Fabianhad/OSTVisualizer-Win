import time
import unittest
from unittest.mock import patch

from ost_visualizer.infrastructure.monitoring import ost_winevent
from ost_visualizer.infrastructure.monitoring.transaction_monitor import (
    TransactionMonitor,
)
from tests.helpers.on_screen_takeoff import on_screen_takeoff_closed


class _RunningEvent:
    def open(self, _name):
        return True

    def wait(self, milliseconds):
        time.sleep(min(milliseconds, 10) / 1000)
        return ost_winevent.WAIT_OBJECT_0

    def close(self):
        pass


def _published_statuses():
    statuses = []
    monitor = TransactionMonitor()
    monitor.set_ost_status_callback(statuses.append)
    monitor._connect_to_events()
    monitor._reset_events()
    return statuses


class OnScreenTakeoffClosedTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ost_winevent, "WinEvent", _RunningEvent))
        self.enterContext(
            patch.object(ost_winevent, "is_process_running", return_value=True)
        )

    def test_a_running_program_is_hidden_from_the_monitor(self):
        self.assertEqual(_published_statuses(), [True])
        with on_screen_takeoff_closed():
            self.assertEqual(_published_statuses(), [])
            self.assertFalse(ost_winevent.is_process_running("Ost.exe"))

    def test_the_real_status_is_read_again_afterwards(self):
        with on_screen_takeoff_closed():
            pass
        self.assertIs(ost_winevent.WinEvent, _RunningEvent)
        self.assertEqual(_published_statuses(), [True])


if __name__ == "__main__":
    unittest.main()
