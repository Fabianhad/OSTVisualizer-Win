"""The one question asked when the app is closed while changes wait for the
connection to the database (2026-12-20). The close flow over a real
coordinator is in tests/integration/sql/test_network_drop.py."""

import os
import unittest
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import SynchronizationState
from ost_visualizer.presentation.managers import waiting_changes_close_guard
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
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
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BECAUSE_THE_DATABASE,
    WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING,
    WAITING_CHANGES_CLOSE_GUARD_TITLE_CHANGES_NOT_SAVED_YET,
)
from tests.helpers.qt_leaks import guard_top_level_widgets
from tests.presentation.managers.deferred_persistence_support import (
    FakeProjectWriteService,
    _workspace_service,
)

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
        self.reload_starts = True
        self.on_hold = set()
        self.given_up = Counter()
        self.ended_workers = set()
        self.reloading = set()
        self.expiries = Counter()
        collaboration = SimpleNamespace(
            status=lambda database_id: SimpleNamespace(
                state=self.states.get(
                    database_id,
                    SynchronizationState.DISCONNECTED
                    if database_id in self.dropped
                    else SynchronizationState.HEALTHY,
                )
            ),
            request_reload=self._request_reload,
            databases_waiting_for_reconnect=lambda: tuple(self.dropped),
            keeps_writes_for_reconnect=lambda database_id: (
                database_id in self.dropped and database_id not in self.ended_workers
            ),
            reloading=self.reloading.__contains__,
            writes_waiting_for_reconnect=lambda database_id=None: (
                self.kept
                if database_id in self.dropped or (self.dropped and not database_id)
                else 0
            ),
            saves_still_running=lambda: self.running,
        )
        deferred = SimpleNamespace(
            held_count=lambda database_id: self.held.get(database_id, 0),
            cancel_for_file=self.cancelled.append,
            hold_file=lambda database_id: self.reloaded.append(("hold", database_id)),
            lost_settings=self.given_up.total,
            databases_with_held_settings=lambda: tuple(
                sorted(name for name in self.on_hold if self.held.get(name))
            ),
            ended_waits=self.expiries.__getitem__,
        )
        self.guard = WaitingChangesCloseGuard(collaboration, deferred)
        self.addCleanup(self._discard)

    def _request_reload(self, database_id):
        self.reloaded.append(("reload", database_id))
        return self.reload_starts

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

    def assert_asks_for_a_reload(self, box, count):
        self.assertEqual(
            box.text(),
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING_BECAUSE_THE_DATABASE.format(
                count=count
            ),
        )
        self.assertEqual(
            sorted(button.text() for button in box.buttons()),
            ["Cancel", "Close Anyway", "Reload"],
        )
        self.assertIs(box.defaultButton(), self.button(box, "Reload"))
        self.assertIs(box.escapeButton(), self.button(box, "Cancel"))

    def assert_asks_for_the_connection(self, box, count):
        self.assertEqual(
            box.text(),
            WAITING_CHANGES_CLOSE_GUARD_MESSAGE_CHANGES_ARE_WAITING.format(count=count),
        )
        self.assertEqual(
            sorted(button.text() for button in box.buttons()), ["Close Anyway", "Wait"]
        )
        self.assertIs(box.defaultButton(), self.button(box, "Wait"))
        self.assertIs(box.escapeButton(), self.button(box, "Wait"))

    def test_the_open_question_follows_the_state_of_the_connection(self):
        box = self.ask()
        self.assert_asks_for_the_connection(box, 5)
        for _round in range(2):
            self.held[_DROPPED] = 4
            self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
            with self.assertLogs(_LOGGER, "WARNING") as logged:
                self.guard._connection_timer.timeout.emit()
            self.assertIn("must be reloaded", "\n".join(logged.output))
            self.assert_asks_for_a_reload(box, 6)
            self.held[_DROPPED] = 3
            self.states[_DROPPED] = SynchronizationState.DISCONNECTED
            self.guard._connection_timer.timeout.emit()
            self.assert_asks_for_the_connection(box, 5)
        self.assertIs(self.guard.prompt, box)
        self.assertTrue(box.isVisible())
        self.assertEqual((self.closed, self.reloaded), ([], []))

    def test_an_unchanged_state_leaves_the_open_question_alone(self):
        for state in (
            SynchronizationState.DISCONNECTED,
            SynchronizationState.RECONCILIATION_REQUIRED,
        ):
            with self.subTest(state=state):
                self.states[_DROPPED] = state
                box = self.ask()
                buttons = box.buttons()
                close = self.button(box, "Close Anyway")
                box.setDefaultButton(close)
                with self.assertNoLogs(_LOGGER, "INFO"):
                    self.guard._connection_timer.timeout.emit()
                self.assertEqual(box.buttons(), buttons)
                self.assertIs(box.defaultButton(), close)
                box.reject()

    def _cancel_the_waiting_changes(self):
        self.kept = 0
        self.held.clear()

    def assert_promises_no_save(self, box):
        self.assertEqual(
            box.text(),
            "The changes that were waiting could not be saved.\n\nCancel keeps OST "
            "Visualizer open. Close Anyway closes now.",
        )
        self.assertEqual(
            sorted(button.text() for button in box.buttons()),
            ["Cancel", "Close Anyway"],
        )
        self.assertIs(box.defaultButton(), self.button(box, "Cancel"))
        self.assertIs(box.escapeButton(), self.button(box, "Cancel"))

    def test_the_question_promises_no_save_once_nothing_is_waiting(self):
        for first in (
            SynchronizationState.DISCONNECTED,
            SynchronizationState.RECONCILIATION_REQUIRED,
        ):
            for later in (
                SynchronizationState.READ_ONLY,
                SynchronizationState.CREDENTIAL_REQUIRED,
                SynchronizationState.DISCONNECTED,
                SynchronizationState.RECONCILIATION_REQUIRED,
            ):
                for label, closed in (("Cancel", []), ("Close Anyway", [True])):
                    with self.subTest(first=first, later=later, label=label):
                        self.kept, self.held = 2, {_DROPPED: 3}
                        self.closed.clear()
                        self.states[_DROPPED] = first
                        box = self.ask()
                        self._cancel_the_waiting_changes()
                        self.states[_DROPPED] = later
                        with self.assertLogs(_LOGGER, "WARNING") as logged:
                            self.guard._connection_timer.timeout.emit()
                        self.assertIn("could not be saved", "\n".join(logged.output))
                        self.assertIs(self.guard.prompt, box)
                        self.assert_promises_no_save(box)
                        with self.assertNoLogs(_LOGGER, "INFO"):
                            self.guard.refresh()
                        self.button(box, label).click()
                        self.assertIsNone(self.guard.prompt)
                        self.assertEqual((self.closed, self.reloaded), (closed, []))

    def test_the_open_question_shows_the_number_that_still_waits(self):
        box = self.ask()
        self.kept = 0
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 3)
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.guard.refresh()
        self.held[_DROPPED] = 2
        self.guard.refresh()
        self.assert_asks_for_a_reload(box, 2)

    def test_changes_that_wait_again_bring_the_question_back(self):
        box = self.ask()
        self._cancel_the_waiting_changes()
        self.guard.refresh()
        self.kept = 4
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 4)

    def give_up_the_held_settings(self, database_id=_DROPPED):
        self.held.pop(database_id, None)
        self.given_up[database_id] += 1

    def assert_stays_open_and_tells(self, box):
        with self.assertLogs(_LOGGER, "INFO") as logged:
            self.guard._connection_timer.timeout.emit()
        self.assertIn("could not be saved", "\n".join(logged.output))
        self.assertNotIn("came back", "\n".join(logged.output))
        with self.assertNoLogs(_LOGGER, "INFO"):
            self.guard._connection_timer.timeout.emit()
        self.assertIs(self.guard.prompt, box)
        self.assertEqual(self.closed, [])
        self.assert_promises_no_save(box)

    def test_a_given_up_setting_keeps_the_app_open_and_is_told(self):
        for label, closed in (("Cancel", []), ("Close Anyway", [True])):
            with self.subTest(label):
                self.closed.clear()
                self.given_up.clear()
                self.dropped[:] = [_DROPPED]
                self.kept, self.held = 0, {_DROPPED: 1}
                box = self.ask()
                self.give_up_the_held_settings()
                self.dropped.clear()
                self.assert_stays_open_and_tells(box)
                self.states[_DROPPED] = SynchronizationState.HEALTHY
                self.guard.refresh()
                self.assertIs(self.guard.prompt, box)
                self.button(box, label).click()
                self.assertEqual(self.closed, closed)

    def expire(self, state, *, told=True):
        self.states[_DROPPED] = state
        self.expiries[_DROPPED] += told
        self.dropped.remove(_DROPPED)

    def test_queued_writes_that_ran_out_of_time_keep_the_app_open(self):
        for state, told in (
            (SynchronizationState.DISCONNECTED, True),
            (SynchronizationState.DISCONNECTED, False),
            (SynchronizationState.RECONCILIATION_REQUIRED, False),
            (SynchronizationState.CATCHING_UP, True),
            (SynchronizationState.HEALTHY, True),
        ):
            with self.subTest(state=state, told=told):
                self.dropped[:] = [_DROPPED]
                self.states.clear()
                self.held.clear()
                box = self.ask()
                self.expire(state, told=told)
                self.assert_stays_open_and_tells(box)
                box.reject()

    def test_an_expiry_before_the_question_does_not_stop_the_close(self):
        self.held.clear()
        self.expiries[_DROPPED] = 3
        self.ask()
        self.dropped.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_a_reconnect_that_still_catches_up_is_awaited(self):
        for state in (
            SynchronizationState.CONNECTING,
            SynchronizationState.CATCHING_UP,
        ):
            with self.subTest(state=state):
                self.closed.clear()
                self.dropped[:] = [_DROPPED]
                self.states[_DROPPED] = state
                box = self.ask()
                self.dropped.clear()
                with self.assertNoLogs(_LOGGER, "INFO"):
                    self.guard.refresh()
                self.assertIs(self.guard.prompt, box)
                self.states[_DROPPED] = SynchronizationState.HEALTHY
                self.guard.refresh()
                self.assertEqual(self.closed, [False])

    def test_writes_that_expire_while_catching_up_are_told(self):
        self.held.clear()
        box = self.ask()
        self.expire(SynchronizationState.CATCHING_UP, told=False)
        self.guard.refresh()
        self.assertIs(self.guard.prompt, box)
        self.expiries[_DROPPED] += 1
        self.states[_DROPPED] = SynchronizationState.HEALTHY
        self.assert_stays_open_and_tells(box)

    def test_saved_changes_are_not_called_lost_while_another_database_is_down(self):
        self.held = {_DROPPED: 3}
        self.dropped.append(_HEALTHY)
        self.ask()
        self.dropped.remove(_DROPPED)
        self.kept = 0
        with self.assertLogs(_LOGGER, "INFO") as logged:
            self.guard.refresh()
        self.assertNotIn("could not be saved", "\n".join(logged.output))
        self.assertIsNone(self.guard.prompt)
        self.assertEqual(self.closed, [False])

    def test_a_loss_in_the_other_database_is_told_after_one_came_back(self):
        self.held.clear()
        self.kept = 5
        self.dropped.append(_HEALTHY)
        box = self.ask()
        self.dropped.remove(_DROPPED)
        self.kept = 2
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 2)
        self.states[_HEALTHY] = SynchronizationState.READ_ONLY
        self.kept = 0
        self.assert_stays_open_and_tells(box)

    def ask_about_two_databases(self, *, kept, held):
        self.kept, self.held = kept, dict(held)
        self.dropped[:] = [_DROPPED, _HEALTHY]
        self.states[_HEALTHY] = SynchronizationState.DISCONNECTED
        return self.ask()

    def one_came_back(self, *, kept):
        self.kept = kept
        self.dropped.remove(_DROPPED)
        self.guard.refresh()

    def the_other_came_back(self):
        self.dropped.clear()
        self.states[_HEALTHY] = SynchronizationState.HEALTHY
        self.guard.refresh()

    def test_two_databases_that_come_back_one_after_the_other_close_the_app(self):
        for state in (
            SynchronizationState.DISCONNECTED,
            SynchronizationState.CATCHING_UP,
        ):
            with self.subTest(state=state):
                self.closed.clear()
                box = self.ask_about_two_databases(kept=5, held={})
                self.states[_HEALTHY] = state
                self.one_came_back(kept=2)
                self.states[_HEALTHY] = SynchronizationState.DISCONNECTED
                self.guard.refresh()
                self.assert_asks_for_the_connection(box, 2)
                self.the_other_came_back()
                self.assertEqual(self.closed, [False])

    def test_saved_changes_stay_saved_while_an_idle_database_flaps(self):
        box = self.ask_about_two_databases(kept=2, held={})
        self.states[_HEALTHY] = SynchronizationState.CATCHING_UP
        self.one_came_back(kept=0)
        self.assertIs(self.guard.prompt, box)
        self.states[_HEALTHY] = SynchronizationState.DISCONNECTED
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_a_save_cancelled_in_the_other_database_is_told(self):
        box = self.ask_about_two_databases(kept=0, held={_DROPPED: 3, _HEALTHY: 1})
        self.one_came_back(kept=0)
        self.assertEqual(
            box.text(), WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING
        )
        self.states[_HEALTHY] = SynchronizationState.READ_ONLY
        self.held.clear()
        self.assert_stays_open_and_tells(box)

    def test_a_held_setting_of_the_other_database_does_not_stop_the_count(self):
        self.on_hold.update((_DROPPED, _HEALTHY))
        box = self.ask_about_two_databases(kept=0, held={_DROPPED: 3, _HEALTHY: 2})
        self.on_hold.remove(_DROPPED)
        self.one_came_back(kept=0)
        self.assert_asks_for_the_connection(box, 2)

    def test_writes_queued_after_the_question_opened_are_told_when_lost(self):
        self.kept, self.held = 0, {_DROPPED: 1}
        box = self.ask()
        self.kept = 2
        self.guard.refresh()
        self.kept = 1
        self.expire(SynchronizationState.DISCONNECTED)
        self.assert_stays_open_and_tells(box)

    def test_writes_not_counted_during_a_reconnect_are_told_when_it_expires(self):
        self.held.clear()
        box = self.ask()
        self.states[_DROPPED] = SynchronizationState.CATCHING_UP
        self.kept = 0
        self.guard.refresh()
        self.assertIs(self.guard.prompt, box)
        self.expire(SynchronizationState.DISCONNECTED)
        self.assert_stays_open_and_tells(box)

    def test_a_second_question_starts_from_the_present(self):
        self.ask().reject()
        self.expiries[_DROPPED] += 1
        self.ask()
        self.dropped.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [False])
        self.closed.clear()
        self.dropped.append(_DROPPED)
        self.kept, self.held = 0, {_DROPPED: 1}
        box = self.ask()
        self.states[_DROPPED] = SynchronizationState.READ_ONLY
        self.held.clear()
        self.assert_stays_open_and_tells(box)

    def test_an_idle_database_that_runs_out_of_time_loses_nothing(self):
        self.held.clear()
        self.dropped.append(_HEALTHY)
        box = self.ask()
        self.states[_HEALTHY] = SynchronizationState.DISCONNECTED
        self.expiries[_HEALTHY] += 1
        self.dropped.remove(_HEALTHY)
        with self.assertNoLogs(_LOGGER, "INFO"):
            self.guard.refresh()
        self.assert_asks_for_the_connection(box, 2)
        self.dropped.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_no_reconnect_is_logged_when_only_a_page_view_ran_out_of_time(self):
        self.kept, self.held = 0, {_DROPPED: 1}
        self.ask()
        self.expire(SynchronizationState.DISCONNECTED)
        with self.assertNoLogs(_LOGGER, "INFO"):
            self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_the_real_expiry_call_is_what_ends_a_wait(self):
        service = FakeProjectWriteService()
        deferred = DeferredPersistenceManager(service, _workspace_service(service))
        self.addCleanup(deferred.deleteLater)
        self.guard._deferred_persistence = deferred
        box = self.ask()
        deferred.give_up_held_saves(_DROPPED)
        self.dropped.clear()
        self.assert_stays_open_and_tells(box)

    def test_a_setting_about_to_be_given_up_does_not_close_the_app(self):
        self.kept = 0
        self.on_hold.add(_DROPPED)
        box = self.ask()
        self.dropped.clear()
        with self.assertNoLogs(_LOGGER, "INFO"):
            self.guard._connection_timer.timeout.emit()
        self.assertIs(self.guard.prompt, box)
        self.give_up_the_held_settings()
        self.assert_stays_open_and_tells(box)

    def test_a_held_setting_is_sent_before_the_reconnect_closes_the_app(self):
        self.on_hold.add(_DROPPED)
        self.ask()
        self.dropped.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [])
        self.on_hold.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_a_given_up_setting_is_told_after_another_database_came_back(self):
        self.dropped.append(_HEALTHY)
        box = self.ask()
        self.give_up_the_held_settings()
        self.dropped.remove(_DROPPED)
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 7)
        self.dropped.clear()
        self.assert_stays_open_and_tells(box)

    def test_a_setting_held_after_the_question_opened_is_told_too(self):
        self.held.clear()
        box = self.ask()
        self.held[_DROPPED] = 1
        self.guard.refresh()
        self.give_up_the_held_settings()
        self.dropped.clear()
        self.assert_stays_open_and_tells(box)

    def test_a_setting_lost_in_a_database_dropped_while_asking_is_told(self):
        box = self.ask()
        self.dropped.append(_HEALTHY)
        self.states[_HEALTHY] = SynchronizationState.DISCONNECTED
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 10)
        self.give_up_the_held_settings(_HEALTHY)
        self.dropped.clear()
        self.states[_HEALTHY] = SynchronizationState.HEALTHY
        self.assert_stays_open_and_tells(box)

    def test_a_refused_setting_can_be_left_unsaved(self):
        for count, sentence in (
            (1, "1 setting could not be saved."),
            (2, "2 settings could not be saved."),
        ):
            for label, answer in (("Close Anyway", True), ("Cancel", False)):
                with self.subTest(count=count, label=label):
                    shown = []

                    def press(box, label=label, shown=shown, sentence=sentence):
                        shown.append(box)
                        self.assertEqual(box.windowTitle(), "Shutdown Incomplete")
                        self.assertIn(sentence, box.text())
                        cancel = self.button(box, "Cancel")
                        self.assertIs(box.defaultButton(), cancel)
                        self.assertIs(box.escapeButton(), cancel)
                        self.button(box, label).click()

                    with (
                        patch.object(QtWidgets.QMessageBox, "exec", press),
                        self.assertLogs(_LOGGER, "WARNING") as logged,
                    ):
                        self.assertIs(
                            self.guard.confirm_close_without_settings(None, count),
                            answer,
                        )
                    self.assertEqual(len(shown), 1)
                    self.assertIn(sentence, logged.output[0])

    def test_a_file_can_be_unloaded_without_its_refused_settings(self):
        for count, sentence in (
            (1, "1 setting of Tower could not be saved."),
            (2, "2 settings of Tower could not be saved."),
        ):
            for label, answer in (("Unload Anyway", True), ("Cancel", False)):
                with self.subTest(count=count, label=label):

                    def press(box, label=label, sentence=sentence):
                        self.assertEqual(box.windowTitle(), "Unload File")
                        self.assertIn(sentence, box.text())
                        self.assertIn("Unload Anyway", box.text())
                        cancel = self.button(box, "Cancel")
                        self.assertIs(box.defaultButton(), cancel)
                        self.assertIs(box.escapeButton(), cancel)
                        self.button(box, label).click()

                    with (
                        patch.object(QtWidgets.QMessageBox, "exec", press),
                        self.assertLogs(_LOGGER, "WARNING") as logged,
                    ):
                        self.assertIs(
                            self.guard.confirm_unload_without_settings(
                                None, "Tower", count
                            ),
                            answer,
                        )
                    self.assertIn(sentence, logged.output[0])

    def ask_before_an_unload(self, *answers):
        questions = []

        def press(box):
            questions.append(box.text())
            self.button(box, answers[len(questions) - 1]).click()

        with (
            patch.object(QtWidgets.QMessageBox, "exec", press),
            self.assertLogs(_LOGGER, "WARNING"),
        ):
            answer = self.guard.confirm_unload_without_reload(None, "Tower", _DROPPED)
        self.assertEqual(len(questions), len(answers))
        return answer, questions

    def test_only_the_waiting_changes_of_the_unloaded_database_are_counted(self):
        self.dropped.append(_HEALTHY)
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.assertEqual(self.guard.changes_waiting_for_a_reload(_DROPPED), 5)
        self.assertEqual(self.guard.changes_waiting_for_a_reload(_HEALTHY), 0)
        answer, [question] = self.ask_before_an_unload("Reload")
        self.assertFalse(answer)
        self.assertIn("5 changes of Tower are waiting", question)
        self.assertEqual(self.reloaded, [("hold", _DROPPED), ("reload", _DROPPED)])

    def test_only_a_needed_reload_with_changes_is_asked_about_at_an_unload(self):
        for state in SynchronizationState:
            with self.subTest(state=state):
                self.states[_DROPPED] = state
                needed = state == SynchronizationState.RECONCILIATION_REQUIRED
                self.assertEqual(
                    self.guard.changes_waiting_for_a_reload(_DROPPED),
                    5 if needed else 0,
                )
        self.states[_HEALTHY] = SynchronizationState.RECONCILIATION_REQUIRED
        self.assertEqual(self.guard.changes_waiting_for_a_reload(_HEALTHY), 0)
        self.on_hold.add(_HEALTHY)
        self.assertEqual(self.guard.changes_waiting_for_a_reload(_HEALTHY), 5)

    def test_a_reload_that_does_not_start_asks_again_before_an_unload(self):
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.reload_starts = False
        for last, answer in (("Cancel", False), ("Unload Anyway", True)):
            with self.subTest(last):
                self.assertIs(self.ask_before_an_unload("Reload", last)[0], answer)

    def test_a_reload_with_nothing_left_to_save_does_not_ask_again(self):
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED

        def not_needed(_database_id):
            self.states[_DROPPED] = SynchronizationState.HEALTHY
            return False

        with patch.object(self.guard._collaboration, "request_reload", not_needed):
            self.assertIs(self.ask_before_an_unload("Reload")[0], False)

    def test_a_database_dropped_while_asking_is_awaited_too(self):
        box = self.ask()
        self.dropped.append(_HEALTHY)
        self.states[_HEALTHY] = SynchronizationState.DISCONNECTED
        self.guard.refresh()
        self.dropped.clear()
        self.held.clear()
        self.states[_DROPPED] = SynchronizationState.HEALTHY
        self.states[_HEALTHY] = SynchronizationState.CATCHING_UP
        self.guard.refresh()
        self.assertIs(self.guard.prompt, box)
        self.assertEqual(self.closed, [])
        self.states[_HEALTHY] = SynchronizationState.HEALTHY
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_a_setting_of_a_connected_database_lost_while_asking_is_told(self):
        def blocked(service, deferred):
            service.expected_deferred_write_blocked = True
            deferred.flush()

        for lose in (
            lambda _service, deferred: deferred.give_up_saves(_HEALTHY),
            blocked,
        ):
            with self.subTest(lose):
                service = FakeProjectWriteService()
                deferred = DeferredPersistenceManager(
                    service, _workspace_service(service)
                )
                self.addCleanup(deferred.deleteLater)
                self.guard._deferred_persistence = deferred
                self.dropped[:] = [_DROPPED]
                self.kept = 2
                deferred.hold_file(_DROPPED)
                deferred.schedule_page_invert(_HEALTHY, "p1", True)
                box = self.ask()
                lose(service, deferred)
                self.guard.refresh()
                self.assert_asks_for_the_connection(box, 2)
                self.kept = 0
                self.dropped.clear()
                deferred.release_file(_DROPPED)
                self.assert_stays_open_and_tells(box)
                self.button(box, "Cancel").click()

    def test_a_loss_told_in_one_question_does_not_stop_the_next_close(self):
        box = self.ask()
        self.give_up_the_held_settings()
        self.dropped.clear()
        self.assert_stays_open_and_tells(box)
        box.reject()
        self.dropped.append(_DROPPED)
        self.ask()
        self.dropped.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_a_setting_lost_before_a_later_drop_does_not_stop_the_close(self):
        service = FakeProjectWriteService()
        deferred = DeferredPersistenceManager(service, _workspace_service(service))
        self.addCleanup(deferred.deleteLater)
        self.guard._deferred_persistence = deferred
        self.kept = 0
        deferred.hold_file(_DROPPED)
        deferred.schedule_page_invert(_DROPPED, "p1", True)
        deferred.give_up_held_saves(_DROPPED)
        deferred.release_file(_DROPPED)
        deferred.hold_file(_DROPPED)
        deferred.schedule_page_view_state(_DROPPED, "b1", "p1", 1.0, 2.0, 3.0)
        self.ask()
        self.guard.refresh()
        self.dropped.clear()
        deferred.release_file(_DROPPED)
        self.assertTrue(deferred.flush())
        self.guard.refresh()
        self.assertEqual(self.closed, [False])
        self.assertIsNone(self.guard.prompt)

    def test_the_question_promises_no_save_when_nothing_will_reconnect(self):
        self.ended_workers.add(_DROPPED)
        for state in (
            SynchronizationState.DISCONNECTED,
            SynchronizationState.RECONCILIATION_REQUIRED,
        ):
            for label, closed in (("Cancel", []), ("Close Anyway", [True])):
                with self.subTest(state=state, label=label):
                    self.closed.clear()
                    self.states[_DROPPED] = state
                    box = self.ask()
                    self.assert_promises_no_save(box)
                    self.guard.refresh()
                    self.assertIs(self.guard.prompt, box)
                    with self.assertLogs(_LOGGER, "INFO") as logged:
                        self.button(box, label).click()
                    self.assertIn("5 changes", "\n".join(logged.output))
                    self.assertEqual((self.closed, self.reloaded), (closed, []))

    def test_the_open_question_follows_whether_anything_will_reconnect(self):
        box = self.ask()
        self.assert_asks_for_the_connection(box, 5)
        self.ended_workers.add(_DROPPED)
        self.assert_stays_open_and_tells(box)
        self.ended_workers.clear()
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 5)
        self.dropped.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_one_database_that_still_reconnects_keeps_the_question(self):
        self.dropped.append(_HEALTHY)
        self.states[_HEALTHY] = SynchronizationState.DISCONNECTED
        self.ended_workers.add(_HEALTHY)
        box = self.ask()
        self.assert_asks_for_the_connection(box, 10)
        self.dropped.remove(_DROPPED)
        self.held.pop(_DROPPED)
        self.kept = 0
        self.assert_stays_open_and_tells(box)

    def ask_during_a_reload(self, *, held=3):
        self.dropped.clear()
        self.on_hold.add(_DROPPED)
        self.held = {_DROPPED: held, _HEALTHY: 5}
        self.states[_DROPPED] = SynchronizationState.CONNECTING
        return self.ask()

    def finish_the_reload(self):
        self.on_hold.clear()
        self.states[_DROPPED] = SynchronizationState.HEALTHY
        self.guard.refresh()

    def test_a_setting_that_waits_for_a_reload_is_asked_about_and_awaited(self):
        rest = (
            " to be saved because the database is being reloaded.\n\nWait keeps OST "
            "Visualizer open and saves "
        )
        for held, waiting, saved in (
            (
                1,
                "1 change is waiting",
                (
                    "it when the reload has finished. Close Anyway closes now and "
                    "the change is not saved."
                ),
            ),
            (
                3,
                "3 changes are waiting",
                (
                    "them when the reload has finished. Close Anyway closes now and "
                    "the changes are not saved."
                ),
            ),
        ):
            with self.subTest(held=held):
                self.closed.clear()
                box = self.ask_during_a_reload(held=held)
                self.assertEqual(box.text(), waiting + rest + saved)
                self.assertEqual(
                    sorted(button.text() for button in box.buttons()),
                    ["Close Anyway", "Wait"],
                )
                self.guard.refresh()
                self.assertIs(self.guard.prompt, box)
                self.finish_the_reload()
                self.assertEqual(self.closed, [False])

    def test_the_answers_during_a_reload_name_the_reload_and_not_the_connection(self):
        for label, closed, reason in (
            ("Wait", [], "wait for a reload"),
            ("Close Anyway", [True], "was not reloaded"),
        ):
            with self.subTest(label):
                self.closed.clear()
                box = self.ask_during_a_reload()
                with self.assertLogs(_LOGGER, "INFO") as logged:
                    self.button(box, label).click()
                self.assertIn(reason, "\n".join(logged.output))
                self.assertEqual(self.closed, closed)
        self.guard.discard_waiting_changes()
        self.assertEqual(self.cancelled, [_DROPPED])

    def test_the_open_question_follows_a_reload(self):
        box = self.ask_during_a_reload()
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.guard.refresh()
        self.assert_asks_for_a_reload(box, 3)
        self.dropped.append(_DROPPED)
        self.kept = 0
        self.states[_DROPPED] = SynchronizationState.DISCONNECTED
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 3)
        self.dropped.clear()
        self.assert_stays_open_and_tells(box)

    def test_a_dropped_connection_beside_a_reload_with_the_same_count_is_named(self):
        box = self.ask_during_a_reload()
        self.dropped.append(_DROPPED)
        self.kept = 0
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 3)

    def test_the_question_names_the_reload_after_the_old_session_is_closed(self):
        box = self.ask_during_a_reload()
        during_the_reload = box.text()
        self.kept = 0
        self.dropped.append(_DROPPED)
        self.reloading.add(_DROPPED)
        with self.assertNoLogs(_LOGGER, "WARNING"):
            self.guard.refresh()
        self.assertEqual(box.text(), during_the_reload)
        self.held[_HEALTHY] = 1
        self.dropped.append(_HEALTHY)
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 4)
        self.reloading.add(_HEALTHY)
        self.guard.refresh()
        self.assertIn("4 changes are waiting", box.text())
        self.assertIn("being reloaded", box.text())
        self.reloading.clear()
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 4)

    def test_a_reload_is_named_beside_a_database_that_never_comes_back(self):
        box = self.ask_during_a_reload()
        self.held[_HEALTHY] = 1
        self.dropped.append(_HEALTHY)
        self.kept = 0
        self.ended_workers.add(_HEALTHY)
        self.guard.refresh()
        self.assertIn("4 changes are waiting", box.text())
        self.assertIn("being reloaded", box.text())
        self.ended_workers.clear()
        self.guard.refresh()
        self.assert_asks_for_the_connection(box, 4)

    def test_reload_is_offered_when_the_connection_was_not_lost(self):
        box = self.ask_during_a_reload()
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.guard.refresh()
        self.button(box, "Reload").click()
        self.assertEqual(self.reloaded, [("hold", _DROPPED), ("reload", _DROPPED)])
        self.assertIsNone(self.guard.prompt)

    def test_a_setting_given_up_while_its_database_still_waits_is_told(self):
        box = self.ask_about_two_databases(kept=0, held={_DROPPED: 1, _HEALTHY: 1})
        self.states[_HEALTHY] = SynchronizationState.READ_ONLY
        self.give_up_the_held_settings(_HEALTHY)
        self.guard.refresh()
        self.held.clear()
        self.one_came_back(kept=0)
        self.assertIs(self.guard.prompt, box)
        self.assertEqual(self.closed, [])
        self.assert_promises_no_save(box)

    def test_a_wait_that_ended_before_a_new_drop_is_told(self):
        self.held.clear()
        box = self.ask()
        self.expiries[_DROPPED] += 1
        self.kept = 0
        self.states[_DROPPED] = SynchronizationState.CONNECTING
        self.guard.refresh()
        self.states[_DROPPED] = SynchronizationState.HEALTHY
        self.dropped.clear()
        self.guard.refresh()
        self.assertIs(self.guard.prompt, box)
        self.assertEqual(self.closed, [])
        self.assert_promises_no_save(box)

    def test_the_connection_coming_back_after_a_loss_does_not_close_the_app(self):
        box = self.ask()
        self._cancel_the_waiting_changes()
        self.guard.refresh()
        self.assert_promises_no_save(box)
        self.dropped.clear()
        self.states[_DROPPED] = SynchronizationState.HEALTHY
        with self.assertNoLogs(_LOGGER, "INFO"):
            self.guard._connection_timer.timeout.emit()
        self.assertIs(self.guard.prompt, box)
        self.assertEqual(self.closed, [])
        self.assert_promises_no_save(box)

    def test_changes_sent_just_after_the_reconnect_are_not_called_lost(self):
        box = self.ask()
        self.states[_DROPPED] = SynchronizationState.HEALTHY
        self._cancel_the_waiting_changes()
        with self.assertNoLogs(_LOGGER, "INFO"):
            self.guard.refresh()
        self.assertIs(self.guard.prompt, box)
        self.assert_asks_for_the_connection(box, 5)
        self.dropped.clear()
        self.guard.refresh()
        self.assertEqual(self.closed, [False])

    def test_the_real_delayed_saves_given_up_by_the_time_limit_are_told(self):
        service = FakeProjectWriteService()
        deferred = DeferredPersistenceManager(service, _workspace_service(service))
        self.addCleanup(deferred.deleteLater)
        self.guard._deferred_persistence = deferred
        self.kept = 0
        deferred.hold_file(_DROPPED)
        deferred.schedule_page_invert(_DROPPED, "p1", True)
        box = self.ask()
        self.assertEqual(
            box.text(), WAITING_CHANGES_CLOSE_GUARD_MESSAGE_ONE_CHANGE_IS_WAITING
        )
        self.dropped.clear()
        self.guard.refresh()
        self.assertIs(self.guard.prompt, box)
        deferred.give_up_held_saves(_DROPPED)
        self.assert_stays_open_and_tells(box)

    def test_answers_after_the_question_changed_act_on_what_it_shows(self):
        needed = SynchronizationState.RECONCILIATION_REQUIRED
        dropped = SynchronizationState.DISCONNECTED
        reloads = [("hold", _DROPPED), ("reload", _DROPPED)]
        for first, later, label, reloaded, closed, logged_reason in (
            (dropped, needed, "Reload", reloads, [], "wait for a reload"),
            (dropped, needed, "Cancel", [], [], "wait for a reload"),
            (dropped, needed, "Close Anyway", [], [True], "was not reloaded"),
            (needed, dropped, "Wait", [], [], "wait for the connection"),
            (needed, dropped, "Close Anyway", [], [True], "connection to the database"),
        ):
            with self.subTest(later=later, label=label):
                self.reloaded.clear()
                self.closed.clear()
                self.states[_DROPPED] = first
                box = self.ask()
                self.states[_DROPPED] = later
                self.guard.refresh()
                with self.assertLogs(_LOGGER, "INFO") as logged:
                    self.button(box, label).click()
                self.assertIn(logged_reason, "\n".join(logged.output))
                self.assertEqual((self.reloaded, self.closed), (reloaded, closed))
                self.assertIsNone(self.guard.prompt)

    def test_a_reload_that_is_no_longer_the_way_asks_again(self):
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.guard.ask(window, 5, self.closed.append)
        first = self.guard.prompt
        self.states[_DROPPED] = SynchronizationState.DISCONNECTED
        self.held[_DROPPED] = 4
        self.button(first, "Reload").click()
        again = self.guard.prompt
        self.assertIsNotNone(again)
        self.assertIsNot(again, first)
        self.assertTrue(again.isVisible())
        self.assertIs(again.parentWidget(), window)
        self.assert_asks_for_the_connection(again, 6)
        self.assertTrue(self.guard._connection_timer.isActive())
        self.assertEqual((self.closed, self.reloaded), ([], []))
        self.button(again, "Close Anyway").click()
        self.assertEqual(self.closed, [True])

    def test_a_reload_that_does_not_start_asks_again(self):
        self.reload_starts = False
        reloads = [("hold", _DROPPED), ("reload", _DROPPED)]
        box = self.ask_while_a_reload_is_needed()
        self.button(box, "Reload").click()
        self.assertEqual(self.reloaded, reloads)
        self.assert_asks_for_a_reload(self.guard.prompt, 10)
        self._cancel_the_waiting_changes()
        self.button(self.guard.prompt, "Reload").click()
        self.assertEqual(self.reloaded, reloads * 2)
        self.assert_promises_no_save(self.guard.prompt)
        self.assertEqual(self.closed, [])

    def _delete_now(self):
        self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    def test_a_later_question_does_not_use_the_buttons_of_an_earlier_one(self):
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.button(self.ask(), "Reload").click()
        self._delete_now()
        self.states[_DROPPED] = SynchronizationState.DISCONNECTED
        self.assert_asks_for_the_connection(self.ask(), 5)

    def test_a_question_destroyed_with_its_window_can_be_asked_again(self):
        window = QtWidgets.QWidget()
        self.guard.ask(window, 5, self.closed.append)
        window.deleteLater()
        self._delete_now()
        self.assertIsNone(self.guard.prompt)
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        self.guard.refresh()
        self.assertFalse(self.guard._connection_timer.isActive())
        self.assertEqual(self.closed, [])
        self.guard.ask(window, 5, self.closed.append)
        self.assert_asks_for_a_reload(self.guard.prompt, 5)
        self.assertIsNone(self.guard.prompt.parentWidget())

    def test_one_started_reload_of_several_is_enough(self):
        self.dropped.append(_HEALTHY)
        for database_id in self.dropped:
            self.states[database_id] = SynchronizationState.RECONCILIATION_REQUIRED
        for started in self.dropped:
            with self.subTest(started=started):
                self.reloaded.clear()
                box = self.ask()
                self.guard._collaboration.request_reload = (
                    lambda database_id, started=started: (
                        self._request_reload(database_id) and database_id == started
                    )
                )
                self.button(box, "Reload").click()
                self.assertEqual(
                    [entry for entry in self.reloaded if entry[0] == "reload"],
                    [("reload", _DROPPED), ("reload", _HEALTHY)],
                )
                self.assertIsNone(self.guard.prompt)

    def test_reload_after_the_connection_came_back_keeps_the_app_open(self):
        self.states[_DROPPED] = SynchronizationState.RECONCILIATION_REQUIRED
        box = self.ask()
        self.dropped.clear()
        self.button(box, "Reload").click()
        self.assertIsNone(self.guard.prompt)
        self.assertEqual((self.closed, self.reloaded), ([], []))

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

    def test_closing_after_a_told_loss_does_not_log_zero_changes(self):
        self.ask()
        self.expire(SynchronizationState.DISCONNECTED)
        with self.assertNoLogs(_LOGGER, "WARNING"):
            self.button(
                self.guard.prompt, WAITING_CHANGES_CLOSE_GUARD_BUTTON_CLOSE_ANYWAY
            ).click()
        self.assertEqual(self.closed, [True])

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
        self.assertFalse(box.isVisible())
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
