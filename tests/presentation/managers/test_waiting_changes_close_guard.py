"""The one question asked when the app is closed while changes wait for the
connection to the database (2026-12-20). The close flow over a real
coordinator is in tests/integration/sql/test_network_drop.py."""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import SynchronizationState
from ost_visualizer.presentation.managers import waiting_changes_close_guard
from ost_visualizer.presentation.managers.waiting_changes_close_guard import (
    WaitingChangesCloseGuard,
)
from ost_visualizer.presentation.texts import (
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY,
    WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_THE_CONNECTION,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED,
    WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED_YET,
    WAITING_CHANGES_CLOSE_GUARD_LOG_THE_CONNECTION_CAME_BACK,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
)
from tests.helpers.qt_leaks import guard_top_level_widgets

_LOGGER = waiting_changes_close_guard.__name__
_DROPPED = "dropped.db"
_HEALTHY = "healthy.db"


class WaitingChangesCloseGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        guard_top_level_widgets(self)
        self.dropped = [_DROPPED]
        self.kept = 2
        self.held = {_DROPPED: 3, _HEALTHY: 5}
        self.running = 2
        self.cancelled = []
        self.closed = []
        self.states = {}
        self.reloaded = []
        collaboration = SimpleNamespace(
            status=lambda database_id: SimpleNamespace(
                state=self.states.get(database_id, SynchronizationState.DISCONNECTED)
            ),
            request_reload=lambda database_id: self.reloaded.append(
                ("reload", database_id)
            ),
            databases_waiting_for_reconnect=lambda: tuple(self.dropped),
            writes_waiting_for_reconnect=lambda: self.kept if self.dropped else 0,
            saves_still_running=lambda: self.running,
        )
        deferred = SimpleNamespace(
            held_count=lambda database_id: self.held.get(database_id, 0),
            cancel_for_file=self.cancelled.append,
            hold_file=lambda database_id: self.reloaded.append(("hold", database_id)),
        )
        self.guard = WaitingChangesCloseGuard(collaboration, deferred)
        self.addCleanup(self._discard)

    def _discard(self):
        box = self.guard.prompt
        if box is not None:
            box.done(0)
        self.guard.deleteLater()
        self.app.sendPostedEvents(None, 0)

    def ask(self, count=None):
        self.guard.ask(
            None,
            self.guard.waiting_count() if count is None else count,
            self.closed.append,
        )
        return self.guard.prompt

    @staticmethod
    def button(box, label):
        [button] = [button for button in box.buttons() if button.text() == label]
        return button

    def test_counts_waiting_writes_and_the_held_saves_of_dropped_databases(self):
        self.assertEqual(self.guard.waiting_count(), 5)
        self.dropped.append(_HEALTHY)
        self.assertEqual(self.guard.waiting_count(), 10)

    def test_nothing_waits_while_every_connection_is_up(self):
        self.dropped.clear()
        self.assertEqual(self.guard.waiting_count(), 0)

    def test_asks_once_with_the_count_and_wait_as_the_default(self):
        box = self.ask()
        self.assertTrue(box.isVisible())
        self.assertEqual(
            box.windowTitle(), WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET
        )
        self.assertEqual(
            box.text(),
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING.format(count=5),
        )
        wait = self.button(box, WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT)
        self.assertIs(box.defaultButton(), wait)
        self.assertIs(box.escapeButton(), wait)
        self.assertEqual(len(box.buttons()), 2)
        self.assertIs(self.ask(), box)
        self.assertEqual(self.closed, [])

    def ask_while_a_reload_is_needed(self, count=None):
        self.dropped.append(_HEALTHY)
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        return self.ask(count)

    def test_a_needed_reload_is_named_and_offered_instead_of_the_connection(self):
        rest = (
            " to be saved because the database must be reloaded first.\n\nReload keeps "
            "OST Visualizer open, reloads the database and then saves "
        )
        for count, changes, saved in (
            (
                1,
                "1 change is waiting",
                "the change. Close Anyway closes now and the change is not saved.",
            ),
            (
                10,
                "10 changes are waiting",
                "the changes. Close Anyway closes now and the changes are not saved.",
            ),
        ):
            with self.subTest(count=count):
                box = self.ask_while_a_reload_is_needed(count)
                self.assertEqual(box.text(), changes + rest + saved)
                self.assertNotIn("connection", box.text())
                self.assertEqual(
                    sorted(button.text() for button in box.buttons()),
                    ["Cancel", "Close Anyway", "Reload"],
                )
                self.assertIs(box.defaultButton(), self.button(box, "Reload"))
                self.assertIs(box.escapeButton(), self.button(box, "Cancel"))
                box.reject()

    def test_reload_keeps_the_app_open_and_reloads_only_what_needs_it(self):
        box = self.ask_while_a_reload_is_needed()
        with self.assertLogs(_LOGGER, "INFO") as logged:
            self.button(box, "Reload").click()
        self.assertEqual(self.reloaded, [("hold", _DROPPED), ("reload", _DROPPED)])
        self.assertIsNone(self.guard.prompt)
        self.assertEqual((self.closed, self.cancelled), ([], []))
        self.assertNotIn("connection", "\n".join(logged.output))

    def test_the_other_answers_to_a_needed_reload_reload_nothing(self):
        for label, closed in (("Cancel", []), ("Close Anyway", [True])):
            with self.subTest(label):
                self.closed.clear()
                box = self.ask_while_a_reload_is_needed()
                with self.assertLogs(_LOGGER, "INFO") as logged:
                    self.button(box, label).click()
                self.assertEqual(self.closed, closed)
                self.assertIsNone(self.guard.prompt)
                self.assertNotIn("connection", "\n".join(logged.output))
        self.assertEqual(self.reloaded, [])

    def test_one_change_reads_in_the_singular(self):
        box = self.ask(count=1)
        self.assertEqual(
            box.text(), WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING
        )

    def test_wait_keeps_the_app_open_and_logs_it(self):
        box = self.ask()
        with self.assertLogs(_LOGGER, "INFO") as logged:
            self.button(box, WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT).click()
        self.assertIn(
            WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSE_CANCELLED_CHANGES_WAIT_FOR_THE_CONNECTION
            % 5,
            "\n".join(logged.output),
        )
        self.assertIsNone(self.guard.prompt)
        self.assertEqual(self.closed, [])
        self.assertEqual(self.cancelled, [])

    def test_close_anyway_closes_and_logs_what_is_not_saved(self):
        box = self.ask()
        with self.assertLogs(_LOGGER, "WARNING") as logged:
            self.button(box, WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY).click()
        self.assertIn(
            WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED % 5,
            "\n".join(logged.output),
        )
        self.assertEqual(self.closed, [True])
        self.assertIsNone(self.guard.prompt)

    def test_dismissing_the_question_keeps_the_app_open(self):
        box = self.ask()
        box.reject()
        self.assertIsNone(self.guard.prompt)
        self.assertEqual(self.closed, [])

    def test_the_reconnect_closes_the_question_and_the_app(self):
        box = self.ask()
        self.guard.refresh()
        self.assertIs(self.guard.prompt, box, "closed while still dropped")
        self.dropped.clear()
        with self.assertLogs(_LOGGER, "INFO") as logged:
            self.guard.refresh()
        self.assertIn(
            WAITING_CHANGES_CLOSE_GUARD_LOG_THE_CONNECTION_CAME_BACK,
            "\n".join(logged.output),
        )
        self.assertIsNone(self.guard.prompt)
        self.assertEqual(self.closed, [False])
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_the_reconnect_is_checked_while_asking_only(self):
        timer = self.guard._connection_timer
        self.assertFalse(timer.isActive())
        self.ask()
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), 250)
        self.button(self.guard.prompt, WAITING_CHANGES_CLOSE_GUARD_BUTTON_WAIT).click()
        self.assertFalse(timer.isActive())

    def test_the_check_itself_closes_the_question_and_the_app(self):
        self.ask()
        self.guard._connection_timer.timeout.emit()
        self.assertIsNotNone(self.guard.prompt)
        self.dropped.clear()
        self.guard._connection_timer.timeout.emit()
        self.assertIsNone(self.guard.prompt)
        self.assertEqual(self.closed, [False])

    def test_the_question_belongs_to_the_main_window(self):
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        self.guard.ask(window, 1, self.closed.append)
        self.assertIs(self.guard.prompt.parentWidget(), window)

    def test_discarding_cancels_only_the_held_saves_of_dropped_databases(self):
        self.guard.discard_waiting_changes()
        self.assertEqual(self.cancelled, [_DROPPED])

    def test_saves_left_running_are_logged_with_their_number(self):
        with self.assertLogs(_LOGGER, "WARNING") as logged:
            self.guard.report_saves_left_running()
        self.assertEqual(
            [record.getMessage() for record in logged.records],
            [WAITING_CHANGES_CLOSE_GUARD_LOG_CLOSING_WITH_CHANGES_NOT_SAVED_YET % 2],
        )
        self.running = 0
        with self.assertNoLogs(_LOGGER, "WARNING"):
            self.guard.report_saves_left_running()

    def test_the_shutdown_wait_ends_once_after_thirty_seconds(self):
        expired = []
        timer = self.guard._shutdown_timer
        self.assertTrue(timer.isSingleShot())
        self.assertEqual(timer.interval(), 30_000)
        self.guard.watch_shutdown(lambda: expired.append(True))
        self.assertTrue(timer.isActive())
        timer.timeout.emit()
        timer.timeout.emit()
        self.assertEqual(expired, [True])

    def test_a_finished_shutdown_stops_the_wait(self):
        expired = []
        self.guard.watch_shutdown(lambda: expired.append(True))
        self.guard.stop_watching_shutdown()
        self.assertFalse(self.guard._shutdown_timer.isActive())
        self.guard._shutdown_timer.timeout.emit()
        self.assertEqual(expired, [])


if __name__ == "__main__":
    unittest.main()
