import os
import unittest
from datetime import datetime
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.config import (
    LOCK_REFUSAL_NOTICE_MS,
    STATUS_BAR_MARGINS,
)
from ost_visualizer.presentation.texts import (
    STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_WAS_NOT_SAVED,
    STATUS_PANEL_STATUS_ACTIVATED,
    STATUS_PANEL_STATUS_NOT_ACTIVATED,
    STATUS_PANEL_STATUS_SQL_BID_DAMAGED,
    STATUS_PANEL_STATUS_SQL_CHANGES_WAITING,
    STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN,
    STATUS_PANEL_STATUS_SQL_CONNECTED,
    STATUS_PANEL_STATUS_SQL_CONNECTING,
    STATUS_PANEL_STATUS_SQL_DISCONNECTED,
    STATUS_PANEL_STATUS_SQL_ONE_CHANGE_WAITING,
    STATUS_PANEL_STATUS_SQL_RECOVERING,
    STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED,
    STATUS_PANEL_STATUS_SQL_SAVING,
    STATUS_PANEL_STATUS_WAITING_FOR_A_SAVE_TO_FINISH,
)
from ost_visualizer.shared.texts import (
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
    UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED,
)


def _plain(tooltip):
    document = QtGui.QTextDocument()
    document.setHtml(tooltip)
    return document.toPlainText()


class _CountingLabel(QtWidgets.QLabel):
    def __init__(self, text=""):
        super().__init__(text)
        self.text_updates = 0
        self.visibility_updates = 0

    def setText(self, text):
        self.text_updates += 1
        super().setText(text)

    def setVisible(self, visible):
        self.visibility_updates += 1
        super().setVisible(visible)


class StatusPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_pending_and_uncertain_mutations_override_presence_projection(self):
        panel = StatusPanel()
        panel.set_collaboration_state("healthy")
        panel.set_collaboration_presence(
            [
                SimpleNamespace(
                    mode=SimpleNamespace(value="editing"),
                    display_name="Editor",
                    application_version="1",
                )
            ]
        )
        self.assertEqual(panel.collaboration_label.text(), "SQL: 0 VIEWING / 1 EDITING")
        self.assertEqual(panel.collaboration_label.toolTip(), "Editor (editing, 1)")
        panel.set_collaboration_mutation_state("executing", 2, "Saving")
        self.assertEqual(panel.collaboration_label.text(), "SQL: SAVING")
        self.assertEqual(panel.collaboration_label.toolTip(), "Saving")
        panel.set_collaboration_mutation_state("projecting", 1, "Applying")
        self.assertEqual(panel.collaboration_label.text(), "SQL: COMMITTED, SYNCING")
        self.assertEqual(panel.collaboration_label.toolTip(), "Applying")
        panel.set_collaboration_mutation_state("uncertain", 1, "Unknown")
        self.assertEqual(panel.collaboration_label.text(), "SQL: COMMIT UNKNOWN")
        self.assertEqual(panel.collaboration_label.toolTip(), "Unknown")
        panel.set_collaboration_mutation_state("queued", 0)
        self.assertEqual(panel.collaboration_label.text(), "SQL: 0 VIEWING / 1 EDITING")
        self.assertEqual(panel.collaboration_label.toolTip(), "Editor (editing, 1)")
        self.assertFalse(panel.collaboration_label.isHidden())
        panel.set_collaboration_state("conflicted", "Refresh required")
        self.assertEqual(panel.collaboration_label.text(), "SQL: CONFLICT")
        self.assertEqual(
            panel.collaboration_label.toolTip(),
            "Refresh required\nClick to reload the database.",
        )
        panel.set_collaboration_state("stopped")
        self.assertTrue(panel.collaboration_label.isHidden())
        panel.deleteLater()

    def test_presence_counts_viewers_and_editors_with_per_user_tooltip(self):
        panel = StatusPanel()
        panel.set_collaboration_state("catching_up", "Synchronizing")
        users = [
            SimpleNamespace(
                mode=SimpleNamespace(value=mode),
                display_name=name,
                application_version=version,
            )
            for mode, name, version in (
                ("viewing", "Ann", "1.0"),
                ("editing", "Bob", "1.1"),
                ("viewing", "Cy", "1.2"),
            )
        ]
        panel.set_collaboration_presence(users)
        self.assertEqual(panel.collaboration_label.text(), "SQL: 2 VIEWING / 1 EDITING")
        self.assertEqual(
            panel.collaboration_label.toolTip(),
            "Ann (viewing, 1.0)\nBob (editing, 1.1)\nCy (viewing, 1.2)",
        )
        panel.set_collaboration_presence([])
        self.assertEqual(panel.collaboration_label.text(), "SQL: SYNCING")
        self.assertEqual(panel.collaboration_label.toolTip(), "Synchronizing")
        panel.deleteLater()

    def test_every_connection_state_renders_its_label_and_message(self):
        panel = StatusPanel()
        expected = {
            "connecting": "SQL: CONNECTING",
            "catching_up": "SQL: SYNCING",
            "healthy": "SQL: CONNECTED",
            "disconnected": "SQL: DISCONNECTED",
            "credential_required": "SQL: SIGN IN REQUIRED",
            "read_only": "SQL: READ ONLY",
            "conflicted": "SQL: CONFLICT",
            "reconciliation_required": STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED,
        }
        for state, text in expected.items():
            with self.subTest(state=state):
                message = "" if state == "healthy" else f"{state} message"
                panel.set_collaboration_state(state, message)
                self.assertEqual(panel.collaboration_label.text(), text)
                self.assertEqual(
                    panel.collaboration_label.toolTip(),
                    (
                        f"{message}\nClick to reload the database."
                        if state in {"reconciliation_required", "conflicted"}
                        else message
                    ),
                )
                self.assertFalse(panel.collaboration_label.isHidden())
        panel.deleteLater()

    def test_a_conflict_during_an_unknown_commit_can_still_be_reloaded(self):
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        requested = []
        panel.reload_requested.connect(lambda: requested.append(True))
        panel.set_collaboration_state("conflicted", "Session lost")
        panel.set_collaboration_mutation_state("uncertain", 1, "Status unknown")
        label = panel.collaboration_label
        self.assertEqual(label.text(), STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN)
        QtTest.QTest.mouseClick(label, QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(requested, [True])

    def test_pending_mutation_without_message_falls_back_to_connection_message(self):
        panel = StatusPanel()
        panel.set_collaboration_state("catching_up", "Connected")
        panel.set_collaboration_mutation_state("executing", 1)
        self.assertEqual(panel.collaboration_label.text(), "SQL: SAVING")
        self.assertEqual(panel.collaboration_label.toolTip(), "Connected")
        panel.set_collaboration_mutation_state("uncertain", 1)
        self.assertEqual(panel.collaboration_label.text(), "SQL: COMMIT UNKNOWN")
        self.assertEqual(panel.collaboration_label.toolTip(), "Connected")
        panel.set_collaboration_mutation_state("uncertain", -3, "Ignored")
        self.assertEqual(panel.collaboration_label.text(), "SQL: SYNCING")
        panel.deleteLater()

    def test_terminal_connection_state_overrides_recovering_mutation(self):
        panel = StatusPanel()
        panel.set_collaboration_state("connecting", "Recovering")
        panel.set_collaboration_mutation_state("recovering", 1, "Projecting")
        self.assertEqual(panel.collaboration_label.text(), "SQL: RECOVERING")
        panel.set_collaboration_state(
            "reconciliation_required",
            "Authoritative recovery failed.",
        )
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED
        )
        self.assertEqual(
            panel.collaboration_label.toolTip(),
            "Authoritative recovery failed.\nClick to reload the database.",
        )
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        self.assertEqual(panel.collaboration_label.text(), "SQL: DISCONNECTED")
        panel.set_collaboration_state("stopped")
        self.assertTrue(panel.collaboration_label.isHidden())
        panel.deleteLater()

    def test_uncertain_commit_remains_visible_during_disconnect(self):
        panel = StatusPanel()
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        panel.set_collaboration_mutation_state("uncertain", 1, "Status unknown")
        self.assertEqual(panel.collaboration_label.text(), "SQL: COMMIT UNKNOWN")
        self.assertEqual(panel.collaboration_label.toolTip(), "Status unknown")
        panel.deleteLater()

    def test_saving_and_recovery_return_to_connected_when_pending_reaches_zero(self):
        panel = StatusPanel()
        panel.set_collaboration_state("healthy")
        panel.set_collaboration_mutation_state("queued", 2, "Queued")
        self.assertEqual(panel.collaboration_label.text(), "SQL: SAVING")
        panel.set_collaboration_mutation_state("recovering", 1, "Recovering")
        self.assertEqual(panel.collaboration_label.text(), "SQL: RECOVERING")
        panel.set_collaboration_mutation_state("queued", 0)
        self.assertEqual(panel.collaboration_label.text(), "SQL: CONNECTED")
        self.assertEqual(panel.collaboration_label.toolTip(), "")
        panel.deleteLater()

    def test_failed_recovery_remains_a_clear_terminal_status(self):
        panel = StatusPanel()
        panel.set_collaboration_state("catching_up", "Synchronizing")
        panel.set_collaboration_mutation_state("recovering", 1, "Recovering")
        panel.set_collaboration_state(
            "reconciliation_required",
            "Authoritative recovery failed.",
        )
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED
        )
        self.assertEqual(
            panel.collaboration_label.toolTip(),
            "Authoritative recovery failed.\nClick to reload the database.",
        )
        panel.deleteLater()

    def test_reload_stays_visible_while_a_saved_change_is_unconfirmed(self):
        """2026-12-17: once no automatic reload is left, Reload is the way
        out, so its label wins over "commit unknown"; a click on it still
        asks for the reload."""
        panel = StatusPanel()
        requested = []
        panel.reload_requested.connect(lambda: requested.append(True))
        panel.set_collaboration_mutation_state("uncertain", 1, "Status unknown")
        panel.set_collaboration_state(
            "reconciliation_required", "Authoritative recovery failed."
        )
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED
        )
        self.assertEqual(
            panel.collaboration_label.toolTip(),
            "Authoritative recovery failed.\nClick to reload the database.",
        )
        self.assertFalse(panel.collaboration_label.isHidden())
        self.assertTrue(panel.reload_offered())
        QtTest.QTest.mouseClick(
            panel.collaboration_label, QtCore.Qt.MouseButton.LeftButton
        )
        self.assertEqual(requested, [True])
        panel.deleteLater()

    def test_a_damaged_bid_is_shown_and_can_be_reloaded(self):
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        requested = []
        panel.reload_requested.connect(lambda: requested.append(True))
        label = panel.collaboration_label
        panel.set_collaboration_state("healthy", "Row 81 is damaged.")
        panel.set_collaboration_presence(
            [
                SimpleNamespace(
                    mode=SimpleNamespace(value="editing"),
                    display_name="Editor",
                    application_version="1",
                )
            ]
        )
        self.assertEqual(label.text(), STATUS_PANEL_STATUS_SQL_BID_DAMAGED)
        self.assertEqual(
            label.toolTip(), "Row 81 is damaged.\nClick to reload the database."
        )
        self.assertFalse(label.isHidden())
        QtTest.QTest.mouseClick(label, QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(requested, [True])
        panel.set_collaboration_state("healthy")
        self.assertNotEqual(label.text(), STATUS_PANEL_STATUS_SQL_BID_DAMAGED)
        QtTest.QTest.mouseClick(label, QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(requested, [True])

    def test_a_click_reloads_only_while_a_reload_is_offered(self):
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        requested = []
        panel.reload_requested.connect(lambda: requested.append(True))
        label = panel.collaboration_label
        left = QtCore.Qt.MouseButton.LeftButton
        hand = QtCore.Qt.CursorShape.PointingHandCursor
        offered = "reconciliation_required"
        for state in (
            "connecting",
            "catching_up",
            "healthy",
            "disconnected",
            "credential_required",
            "read_only",
        ):
            with self.subTest(state=state):
                requested.clear()
                panel.set_collaboration_state(offered, "Reload")
                self.assertEqual(label.cursor().shape(), hand)
                QtTest.QTest.mouseClick(label, QtCore.Qt.MouseButton.RightButton)
                self.assertEqual(requested, [])
                panel.set_collaboration_state(
                    state, "" if state == "healthy" else "Status"
                )
                self.assertFalse(label.isHidden())
                self.assertFalse(panel.reload_offered())
                self.assertNotEqual(label.cursor().shape(), hand)
                QtTest.QTest.mouseClick(label, left)
                self.assertEqual(requested, [])
                panel.set_collaboration_state(offered, "Reload")
                QtTest.QTest.mouseClick(label, left)
                self.assertEqual(requested, [True])

    def test_a_plan_edit_refusal_shows_until_it_is_cleared(self):
        panel = StatusPanel()
        panel.set_collaboration_state("healthy")
        self.assertTrue(panel.plan_edit_notice_label.isHidden())
        message = "This item is being edited by Alice on PC-7."
        panel.set_plan_edit_notice(message)
        self.assertEqual(panel.plan_edit_notice_label.text(), message)
        self.assertFalse(panel.plan_edit_notice_label.isHidden())
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_CONNECTED
        )
        panel.set_plan_edit_notice("")
        self.assertTrue(panel.plan_edit_notice_label.isHidden())
        self.assertEqual(panel.plan_edit_notice_label.text(), "")

    def test_the_license_status_keeps_one_space_of_padding_before_its_text(self):
        panel = StatusPanel()
        try:
            label = panel.license_label
            self.assertEqual(
                label.contentsMargins().left(),
                label.fontMetrics().horizontalAdvance(" "),
            )
            self.assertEqual(label.text(), STATUS_PANEL_STATUS_NOT_ACTIVATED)
            self.assertEqual(label.text(), label.text().strip())
        finally:
            panel.deleteLater()

    def test_license_projection_cannot_hide_connection_status(self):
        panel = StatusPanel()
        panel.set_collaboration_state("disconnected", "Server unavailable")
        panel.set_license_active(True)
        self.assertEqual(panel.license_label.text(), STATUS_PANEL_STATUS_ACTIVATED)
        self.assertEqual(panel.collaboration_label.text(), "SQL: DISCONNECTED")
        self.assertFalse(panel.collaboration_label.isHidden())
        panel.deleteLater()

    def test_identical_status_projection_does_not_rewrite_widgets(self):
        panel = StatusPanel()
        collaboration_label = _CountingLabel()
        collaboration_label.hide()
        collaboration_label.visibility_updates = 0
        panel.collaboration_label = collaboration_label
        page_label = _CountingLabel()
        panel.page_info_label = page_label
        license_label = _CountingLabel(STATUS_PANEL_STATUS_NOT_ACTIVATED)
        panel.license_label = license_label
        panel.set_collaboration_state("catching_up", "Connected")
        panel.set_collaboration_state("catching_up", "Connected")
        panel.set_collaboration_presence([])
        panel.set_page_info("Page One")
        panel.set_page_info("Page One")
        panel.set_license_active(False)
        panel.set_license_active(False)
        self.assertEqual(collaboration_label.text_updates, 1)
        self.assertEqual(collaboration_label.visibility_updates, 1)
        self.assertEqual(page_label.text_updates, 1)
        self.assertEqual(license_label.text_updates, 0)
        panel.set_collaboration_state("healthy")
        panel.set_page_info("Page Two")
        panel.set_license_active(True)
        self.assertEqual(collaboration_label.text_updates, 2)
        self.assertEqual(collaboration_label.visibility_updates, 2)
        self.assertEqual(page_label.text_updates, 2)
        self.assertEqual(page_label.text(), "Page Two")
        self.assertEqual(license_label.text_updates, 1)
        self.assertEqual(license_label.text(), STATUS_PANEL_STATUS_ACTIVATED)
        panel.deleteLater()


class StatusPanelLockRefusalNoticeTests(unittest.TestCase):
    """2026-12-18: a refused lock is one short status message that clears by
    itself, never stacks and never replaces a more important status."""

    HELD = "This item is being edited by Alice on PC-7."
    OTHER = "This item is being edited by Bob on PC-9."

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _panel(self):
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        panel.set_collaboration_state("healthy")
        return panel

    def _shown(self, panel):
        label = panel.plan_edit_notice_label
        return "" if label.isHidden() else label.text()

    def _unsaved(self, panel):
        label = panel.unsaved_change_label
        return "" if label.isHidden() else label.text()

    @staticmethod
    def _click(panel, button=QtCore.Qt.MouseButton.LeftButton):
        QtTest.QTest.mouseClick(panel.unsaved_change_label, button)

    def _wait_for_shown(self, panel, expected):
        deadline = QtCore.QDeadlineTimer(5000)
        while self._shown(panel) != expected and not deadline.hasExpired():
            QtTest.QTest.qWait(10)
        self.assertEqual(self._shown(panel), expected)

    def test_the_notice_names_the_holder_for_a_few_seconds(self):
        panel = self._panel()
        panel.show_lock_refusal_notice(self.HELD)
        self.assertEqual(self._shown(panel), self.HELD)
        self.assertTrue(panel._lock_refusal_notice_timer.isActive())
        self.assertTrue(panel._lock_refusal_notice_timer.isSingleShot())
        self.assertEqual(
            panel._lock_refusal_notice_timer.interval(), LOCK_REFUSAL_NOTICE_MS
        )
        self.assertGreaterEqual(LOCK_REFUSAL_NOTICE_MS, 2000)
        self.assertLessEqual(LOCK_REFUSAL_NOTICE_MS, 6000)
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_CONNECTED
        )

    def test_the_notice_clears_by_itself(self):
        panel = self._panel()
        panel._lock_refusal_notice_timer.setInterval(20)
        panel.show_lock_refusal_notice(self.HELD)
        self._wait_for_shown(panel, "")
        self.assertFalse(panel._lock_refusal_notice_timer.isActive())

    def test_repeated_refusals_of_the_same_item_neither_repeat_nor_extend(self):
        panel = self._panel()
        label = _CountingLabel()
        panel.plan_edit_notice_label = label
        panel.show_lock_refusal_notice(self.HELD)
        remaining = panel._lock_refusal_notice_timer.remainingTime()
        QtTest.QTest.qWait(30)
        for _click in range(5):
            panel.show_lock_refusal_notice(self.HELD)
        self.assertEqual(label.text(), self.HELD)
        self.assertEqual(label.text_updates, 1)
        self.assertLess(panel._lock_refusal_notice_timer.remainingTime(), remaining)

    def test_another_holder_replaces_the_notice_instead_of_stacking(self):
        panel = self._panel()
        panel.show_lock_refusal_notice(self.HELD)
        panel.show_lock_refusal_notice(self.OTHER)
        self.assertEqual(self._shown(panel), self.OTHER)

    def test_the_notice_never_replaces_a_more_important_status(self):
        for state, pending in (
            ("uncertain", 1),
            ("recovering", 1),
        ):
            with self.subTest(state=state):
                panel = self._panel()
                panel.set_collaboration_mutation_state(state, pending, "Busy")
                before = panel.collaboration_label.text()
                panel.show_lock_refusal_notice(self.HELD)
                self.assertEqual(self._shown(panel), "")
                self.assertEqual(panel.collaboration_label.text(), before)
        for state in ("reconciliation_required", "conflicted"):
            with self.subTest(state=state):
                panel = self._panel()
                panel.set_collaboration_state(state, "Reload")
                before = panel.collaboration_label.text()
                panel.show_lock_refusal_notice(self.HELD)
                self.assertEqual(self._shown(panel), "")
                self.assertEqual(panel.collaboration_label.text(), before)

    def test_a_notice_that_can_wait_is_shown_once_after_the_status(self):
        for state, set_state in (
            (
                "reconciliation_required",
                lambda panel, state: panel.set_collaboration_state(state, "Reload"),
            ),
            (
                "uncertain",
                lambda panel, state: panel.set_collaboration_mutation_state(
                    state, 1, "Unknown"
                ),
            ),
        ):
            with self.subTest(state=state):
                panel = self._panel()
                set_state(panel, state)
                panel.show_notice_when_free(self.HELD, lambda: True)
                self.assertEqual(self._shown(panel), "")
                panel.set_collaboration_mutation_state("", 0)
                panel.set_collaboration_state("healthy")
                self.assertEqual(self._shown(panel), self.HELD)
                self.assertTrue(panel._lock_refusal_notice_timer.isActive())
                panel._lock_refusal_notice_timer.timeout.emit()
                set_state(panel, state)
                panel.set_collaboration_mutation_state("", 0)
                panel.set_collaboration_state("healthy")
                self.assertEqual(self._shown(panel), "")

    def test_a_notice_that_can_wait_is_shown_at_once_when_nothing_hides_it(self):
        panel = self._panel()
        panel.show_notice_when_free(self.HELD, lambda: True)
        self.assertEqual(self._shown(panel), self.HELD)
        panel.show_notice_when_free(self.HELD, lambda: True)
        panel._lock_refusal_notice_timer.timeout.emit()
        self.assertEqual(self._shown(panel), "")

    def test_notices_that_can_wait_take_turns(self):
        for hidden in (True, False):
            with self.subTest(hidden=hidden):
                panel = self._panel()
                if hidden:
                    panel.set_collaboration_state("conflicted", "Reload")
                panel.show_notice_when_free(self.HELD, lambda: True)
                panel.show_notice_when_free(self.OTHER, lambda: True)
                panel.show_notice_when_free(self.HELD, lambda: False)
                panel.set_collaboration_state("healthy")
                self.assertEqual(self._shown(panel), self.HELD)
                panel._lock_refusal_notice_timer.timeout.emit()
                self.assertEqual(self._shown(panel), self.OTHER)
                panel._lock_refusal_notice_timer.timeout.emit()
                self.assertEqual(self._shown(panel), "")

    def test_a_notice_that_can_wait_follows_a_refusal_and_a_dropped_change(self):
        for show in ("show_lock_refusal_notice", "show_dropped_change_notice"):
            with self.subTest(show=show):
                panel = self._panel()
                getattr(panel, show)(self.OTHER)
                panel.show_notice_when_free(self.HELD, lambda: True)
                self.assertEqual(self._shown(panel), self.OTHER)
                panel._lock_refusal_notice_timer.timeout.emit()
                self.assertEqual(self._shown(panel), self.HELD)

    def test_a_notice_cut_off_by_a_more_important_status_returns_after_it(self):
        panel = self._panel()
        still_true = [True]
        panel.show_notice_when_free(self.HELD, lambda: still_true[0])
        panel.show_notice_when_free(self.OTHER, lambda: True)
        panel.set_collaboration_state("conflicted", "Reload")
        self.assertEqual(self._shown(panel), "")
        panel.set_collaboration_state("healthy")
        self.assertEqual(self._shown(panel), self.HELD)
        panel.set_collaboration_state("conflicted", "Reload")
        still_true[0] = False
        panel.set_collaboration_state("healthy")
        self.assertEqual(self._shown(panel), self.OTHER)

    def test_a_notice_told_again_while_it_is_shown_returns_for_either_reason(self):
        for reason in (0, 1):
            with self.subTest(still_true=reason):
                panel = self._panel()
                still_true = {0, 1}
                for told in (0, 1):
                    panel.show_notice_when_free(
                        self.HELD,
                        lambda told=told, still_true=still_true: told in still_true,
                    )
                panel.set_collaboration_state("conflicted", "Reload")
                still_true.discard(1 - reason)
                panel.set_collaboration_state("healthy")
                self.assertEqual(self._shown(panel), self.HELD)

    def test_an_ordinary_notice_cut_off_does_not_return_as_one_that_can_wait(self):
        panel = self._panel()
        panel.show_notice_when_free(self.HELD, lambda: True)
        panel.show_lock_refusal_notice(self.OTHER)
        panel.set_collaboration_state("conflicted", "Reload")
        panel.set_collaboration_state("healthy")
        self.assertEqual(self._shown(panel), "")

    def test_a_dropped_connection_still_shows_the_notice(self):
        """2026-12-18: a network drop is a passing state, so the one message
        about a change that was not saved is shown, not hidden by it."""
        panel = self._panel()
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        panel.show_lock_refusal_notice(self.HELD)
        self.assertEqual(self._shown(panel), self.HELD)
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_DISCONNECTED
        )

    def test_a_more_important_status_removes_a_shown_notice(self):
        panel = self._panel()
        panel.show_lock_refusal_notice(self.HELD)
        panel.set_collaboration_mutation_state("uncertain", 1, "Unknown")
        self.assertEqual(self._shown(panel), "")
        self.assertFalse(panel._lock_refusal_notice_timer.isActive())

    def test_a_notice_about_an_unsaved_change_outlasts_a_more_important_status(self):
        for state in ("read_only", "credential_required", "stopped"):
            for state_first in (True, False):
                with self.subTest(state=state, state_first=state_first):
                    panel = self._panel()
                    if state_first:
                        panel.set_collaboration_state(state, "Lost")
                    panel.show_unsaved_change_notice(self.HELD)
                    if not state_first:
                        panel.set_collaboration_state(state, "Lost")
                    self.assertEqual(self._unsaved(panel), self.HELD)

    def test_a_notice_about_an_unsaved_change_stays_until_it_is_clicked(self):
        panel = self._panel()
        panel.resize(900, 24)
        panel.show()
        panel._lock_refusal_notice_timer.setInterval(5)
        panel.show_unsaved_change_notice(self.HELD)
        panel.show_lock_refusal_notice(self.OTHER)
        self._wait_for_shown(panel, "")
        QtTest.QTest.qWait(30)
        self.assertEqual(self._unsaved(panel), self.HELD)
        self._click(panel, QtCore.Qt.MouseButton.RightButton)
        QtTest.QTest.mouseClick(
            panel.plan_edit_notice_label, QtCore.Qt.MouseButton.LeftButton
        )
        self.assertEqual(self._unsaved(panel), self.HELD)
        self.assertTrue(
            _plain(panel.unsaved_change_label.toolTip()).endswith(
                "Click to hide this message."
            )
        )
        label = panel.unsaved_change_label
        self.assertEqual(
            label.cursor().shape(), QtCore.Qt.CursorShape.PointingHandCursor
        )
        self._click(panel)
        self.assertTrue(label.isHidden())
        self.assertEqual((label.text(), label.toolTip()), ("", ""))

    def test_a_click_let_go_outside_the_notice_keeps_it(self):
        panel = self._panel()
        panel.show_unsaved_change_notice(self.HELD)
        label = panel.unsaved_change_label
        left = QtCore.Qt.MouseButton.LeftButton
        QtTest.QTest.mousePress(label, left)
        QtTest.QTest.mouseRelease(label, left, pos=QtCore.QPoint(label.width() + 20, 2))
        self.assertEqual(self._unsaved(panel), self.HELD)

    def test_a_shown_notice_stays_through_an_ordinary_status_change(self):
        panel = self._panel()
        panel.show_lock_refusal_notice(self.HELD)
        panel.set_collaboration_mutation_state("queued", 1)
        self.assertEqual(self._shown(panel), self.HELD)

    def test_an_unsaved_change_outlasts_a_later_ordinary_notice(self):
        for state in ("read_only", "reconciliation_required"):
            for later in (self.OTHER, self.HELD):
                with self.subTest(state=state, later=later):
                    panel = self._panel()
                    panel.show_unsaved_change_notice(self.HELD)
                    panel.show_lock_refusal_notice(later)
                    self.assertEqual(self._unsaved(panel), self.HELD)
                    self.assertEqual(self._shown(panel), later)
                    panel.set_collaboration_state(state, "Lost")
                    self.assertEqual(self._unsaved(panel), self.HELD)
                    self.assertEqual(self._shown(panel), "")

    def test_a_dropped_change_is_told_beside_any_more_important_status(self):
        for state, pending, before in (
            ("reconciliation_required", 0, True),
            ("read_only", 0, True),
            ("read_only", 0, False),
            ("healthy", 1, True),
        ):
            with self.subTest(state=state, pending=pending, before=before):
                panel = self._panel()
                if before:
                    panel.set_collaboration_state(state, "Lost")
                    panel.set_collaboration_mutation_state("uncertain", pending, "?")
                panel.show_dropped_change_notice(self.OTHER)
                panel.set_collaboration_state(state, "Lost")
                label = panel.collaboration_label
                self.assertFalse(label.isHidden())
                self.assertNotEqual(label.text(), STATUS_PANEL_STATUS_SQL_CONNECTED)
                self.assertEqual(self._shown(panel), self.OTHER)
                panel.show_lock_refusal_notice(self.HELD)
                self.assertEqual(self._shown(panel), self.OTHER)
                panel._lock_refusal_notice_timer.timeout.emit()
                self.assertEqual(self._shown(panel), "")

    def test_every_dropped_change_gets_its_own_turn(self):
        panel = self._panel()
        dropped = [f"Your change to item {number} was not applied." for number in "123"]
        panel.show_lock_refusal_notice(self.HELD)
        for message in (dropped[0], dropped[0], dropped[1], dropped[2], dropped[1]):
            panel.show_dropped_change_notice(message)
        panel.show_lock_refusal_notice(self.HELD)
        panel.show_lock_refusal_notice(self.OTHER)
        seen = []
        while self._shown(panel):
            seen.append(self._shown(panel))
            self.assertTrue(panel._lock_refusal_notice_timer.isActive())
            panel._lock_refusal_notice_timer.timeout.emit()
        self.assertEqual(seen, [*dropped, self.OTHER])
        self.assertFalse(panel._lock_refusal_notice_timer.isActive())

    def test_an_unsaved_change_leaves_the_reload_offer_visible_and_clickable(self):
        panel = self._panel()
        reloads = []
        panel.reload_requested.connect(lambda: reloads.append(True))
        panel.set_collaboration_state("reconciliation_required", "Lost")
        label = panel.collaboration_label
        before = (label.text(), label.toolTip(), label.cursor().shape())
        panel.show_unsaved_change_notice(self.HELD)
        self.assertEqual(self._unsaved(panel), self.HELD)
        self.assertFalse(label.isHidden())
        self.assertEqual(
            (label.text(), label.toolTip(), label.cursor().shape()), before
        )
        QtTest.QTest.mouseClick(label, QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(reloads, [True])

    def test_several_unsaved_changes_share_one_notice(self):
        more = STATUS_PANEL_MESSAGE_AT_LEAST_ONE_OTHER_CHANGE_WAS_NOT_SAVED.format(
            message=self.HELD
        )
        self.assertEqual(
            more, f"{self.HELD} At least one other change was also not saved."
        )
        for second in (self.HELD, self.OTHER):
            with self.subTest(second=second):
                panel = self._panel()
                panel.show_unsaved_change_notice(self.HELD)
                panel.show_unsaved_change_notice(second)
                self.assertEqual(self._unsaved(panel), more)
                panel.show_unsaved_change_notice(self.OTHER)
                self.assertEqual(self._unsaved(panel), more)
                self.assertEqual(
                    _plain(panel.unsaved_change_label.toolTip()),
                    f"{more}\n{self.OTHER}\nClick to hide this message.",
                )

    def test_an_uncertain_save_beside_another_notice_is_not_told_as_not_saved(self):
        also = "At least one other change was not saved or is uncertain."
        uncertain = (
            UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE,
            UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THE_UNDO_HISTORY_WAS_CLEARED,
        )
        further = (
            uncertain[1].replace("cleared", "cleared here and in other windows"),
            uncertain[1].replace("cleared", "cleared in other windows"),
            *(
                f"{message} The data could not be read again, so what is shown may be "
                "out of date."
                for message in uncertain
            ),
        )
        for first, *others in (
            *((message, self.HELD) for message in (*uncertain, *further)),
            *((self.HELD, message) for message in uncertain),
            (uncertain[0], uncertain[0]),
            uncertain,
            (self.HELD, uncertain[0], self.OTHER),
        ):
            with self.subTest(first=first, others=others):
                panel = self._panel()
                for message in (first, *others):
                    panel.show_unsaved_change_notice(message)
                self.assertEqual(self._unsaved(panel), f"{first} {also}")
                tooltip = _plain(panel.unsaved_change_label.toolTip())
                for message in others:
                    self.assertIn(message, tooltip)

    def test_a_later_uncertain_save_corrects_the_words_already_shown(self):
        panel = self._panel()
        for message in (self.HELD, self.OTHER):
            panel.show_unsaved_change_notice(message)
        self.assertEqual(
            self._unsaved(panel),
            f"{self.HELD} At least one other change was also not saved.",
        )
        panel.show_unsaved_change_notice(
            UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
        )
        self.assertEqual(
            self._unsaved(panel),
            f"{self.HELD} At least one other change was not saved or is uncertain.",
        )

    def test_a_click_forgets_an_uncertain_save(self):
        panel = self._panel()
        panel.show_unsaved_change_notice(
            UNCERTAIN_SAVE_MESSAGE_IT_IS_NOT_CERTAIN_THAT_YOUR_CHANGE
        )
        QtTest.QTest.mouseClick(
            panel.unsaved_change_label, QtCore.Qt.MouseButton.LeftButton
        )
        for message in (self.HELD, self.OTHER):
            panel.show_unsaved_change_notice(message)
        self.assertEqual(
            self._unsaved(panel),
            f"{self.HELD} At least one other change was also not saved.",
        )

    def test_the_same_change_refused_again_is_not_another_change(self):
        panel = self._panel()
        for _attempt in range(3):
            panel.show_unsaved_change_notice(self.HELD, repeated=True)
        self.assertEqual(self._unsaved(panel), self.HELD)
        panel.show_unsaved_change_notice(self.OTHER, repeated=True)
        self.assertIn(self.OTHER, panel.unsaved_change_label.toolTip())
        self.assertIn("At least one other change", self._unsaved(panel))

    def test_another_change_lost_for_the_same_reason_is_counted(self):
        panel = self._panel()
        for _change in range(2):
            panel.show_unsaved_change_notice(self.HELD)
        self.assertEqual(
            self._unsaved(panel),
            f"{self.HELD} At least one other change was also not saved.",
        )
        self.assertEqual(panel.unsaved_change_label.toolTip().count(self.HELD), 1)

    def test_a_third_lost_change_does_not_write_the_same_notice_again(self):
        panel = self._panel()
        label = panel.unsaved_change_label
        written = []
        set_text = label.setText
        label.setText = lambda text: (written.append(text), set_text(text))
        for _change in range(3):
            panel.show_unsaved_change_notice(self.HELD)
        self.assertEqual(
            written,
            [self.HELD, f"{self.HELD} At least one other change was also not saved."],
        )

    def test_two_long_notices_share_a_narrow_bar_and_one_alone_uses_it(self):
        panel = self._panel()
        panel.set_collaboration_state("reconciliation_required", "Reload.")
        long, other = "Your change was not saved. " * 9, "Another long notice. " * 8
        panel.show_unsaved_change_notice(long)
        panel.show_dropped_change_notice(other)
        panel.resize(900, 24)
        panel.show()
        QtWidgets.QApplication.processEvents()
        lasting, short = panel.unsaved_change_label, panel.plan_edit_notice_label
        both = lasting.width() + short.width()
        self.assertGreater(short.width(), both * 0.4)
        self.assertGreater(lasting.width(), both * 0.4)
        panel._lock_refusal_notice_timer.timeout.emit()
        QtWidgets.QApplication.processEvents()
        self.assertGreaterEqual(lasting.width(), both * 0.95)
        panel.unsaved_change_label.clear_notice()
        panel.show_unsaved_change_notice("Short.")
        QtWidgets.QApplication.processEvents()
        self.assertLess(lasting.width(), both * 0.4)

    def test_an_ended_unsaved_change_notice_leaves_nothing_behind(self):
        panel = self._panel()
        panel.show_unsaved_change_notice(self.HELD)
        self._click(panel)
        self.assertEqual(self._unsaved(panel), "")
        panel.show_unsaved_change_notice(self.OTHER)
        self.assertEqual(self._unsaved(panel), self.OTHER)
        self.assertNotIn(self.HELD, panel.unsaved_change_label.toolTip())

    def test_an_ordinary_notice_shown_again_as_unsaved_change_stays(self):
        panel = self._panel()
        panel.show_lock_refusal_notice(self.HELD)
        panel.show_unsaved_change_notice(self.HELD)
        panel.set_collaboration_state("read_only", "Lost")
        self.assertEqual(self._shown(panel), "")
        self.assertEqual(self._unsaved(panel), self.HELD)

    def test_a_write_refusal_returns_once_the_short_notice_clears(self):
        panel = self._panel()
        written = "This bid contains an item being edited by Bob on PC-9."
        panel.set_plan_edit_notice(written)
        panel._lock_refusal_notice_timer.setInterval(20)
        panel.show_lock_refusal_notice(self.HELD)
        self.assertEqual(self._shown(panel), self.HELD)
        self._wait_for_shown(panel, written)


class StatusPanelNoticeWidthTests(unittest.TestCase):
    LONG = (
        "Your change was not saved because the connection to the database was "
        "interrupted. At least one other change was also not saved. <b>Level 1</b>"
    )

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.panel = StatusPanel()
        self.window.setCentralWidget(self.panel)
        self.panel.set_page_info("Page 1")
        self.panel.set_collaboration_state("healthy")

    def _painted(self, label):
        image = (
            label.grab()
            .toImage()
            .convertToFormat(QtGui.QImage.Format.Format_Grayscale8)
        )
        background = image.pixelColor(0, 0)
        return {
            x
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y) != background
        }

    def _notices(self):
        return {
            "plan": (
                self.panel.plan_edit_notice_label,
                self.panel.set_plan_edit_notice,
            ),
            "lock": (
                self.panel.plan_edit_notice_label,
                self.panel.show_lock_refusal_notice,
            ),
            "dropped": (
                self.panel.plan_edit_notice_label,
                self.panel.show_dropped_change_notice,
            ),
            "unsaved": (
                self.panel.unsaved_change_label,
                self.panel.show_unsaved_change_notice,
            ),
        }

    def test_the_texts_fill_the_room_between_the_margins_of_the_bar(self):
        self.window.resize(900, 60)
        self.window.show()
        self.app.processEvents()
        margins = self.panel.layout().contentsMargins()
        self.assertEqual(margins, QtCore.QMargins(*STATUS_BAR_MARGINS))
        for label in (
            self.panel.date_label,
            self.panel.page_info_label,
            self.panel.license_label,
        ):
            self.assertTrue(label.alignment() & QtCore.Qt.AlignmentFlag.AlignVCenter)
            below = self.panel.height() - label.geometry().bottom() - 1
            self.assertEqual(
                (label.geometry().top(), below), (margins.top(), margins.bottom())
            )

    def test_long_notices_never_widen_the_window(self):
        for width in (700, 900, 1300):
            with self.subTest(width=width):
                self.setUp()
                self.window.resize(width, 60)
                self.window.show()
                self.app.processEvents()
                height = self.panel.sizeHint().height()
                for name, (label, show) in self._notices().items():
                    show(self.LONG)
                    self.app.processEvents()
                    self.assertEqual(self.window.width(), width, name)
                    self.assertLess(self.window.minimumSizeHint().width(), 640, name)
                    self.assertEqual(self.panel.sizeHint().height(), height, name)
                    self.assertGreater(label.width(), 60, name)
                labels = [
                    label
                    for label in self.panel.findChildren(QtWidgets.QLabel)
                    if label.isVisible()
                ]
                for first in labels:
                    self.assertTrue(self.panel.rect().contains(first.geometry()))
                    for second in labels:
                        if first is not second:
                            self.assertFalse(
                                first.geometry().intersects(second.geometry())
                            )

    def test_a_shortened_notice_ends_in_an_ellipsis_and_tells_all_in_its_tooltip(self):
        self.window.resize(600, 60)
        self.window.show()
        for name, (label, show) in self._notices().items():
            with self.subTest(name):
                show(self.LONG)
                self.app.processEvents()
                metrics = label.fontMetrics()
                self.assertLess(label.width(), metrics.horizontalAdvance(self.LONG))
                shortened = metrics.elidedText(
                    self.LONG,
                    QtCore.Qt.TextElideMode.ElideRight,
                    label.contentsRect().width(),
                )
                expected = QtWidgets.QLabel(shortened)
                expected.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                expected.setPalette(label.palette())
                expected.setFont(label.font())
                expected.setContentsMargins(label.contentsMargins())
                expected.setFixedSize(label.size())
                self.addCleanup(expected.deleteLater)
                self.assertEqual(self._painted(label), self._painted(expected))
                self.assertIn(self.LONG, _plain(label.toolTip()))
                self.assertEqual(label.text(), self.LONG)

    def test_a_long_notice_asks_for_part_of_the_bar_and_gives_way(self):
        for name, (label, show) in self._notices().items():
            with self.subTest(name):
                show(self.LONG)
                metrics = label.fontMetrics()
                margins = label.contentsMargins()
                self.assertGreater(min(margins.left(), margins.right()), 0)
                self.assertEqual((margins.top(), margins.bottom()), (0, 0))
                self.assertEqual(
                    label.sizeHint().width(), metrics.averageCharWidth() * 60
                )
                self.assertEqual(
                    label.minimumSizeHint().width(),
                    metrics.horizontalAdvance(" \N{HORIZONTAL ELLIPSIS} "),
                )
                self.assertEqual(
                    label.sizeHint().height(),
                    self.panel.license_label.sizeHint().height(),
                )

    def test_a_notice_with_room_is_painted_in_full(self):
        self.window.resize(1600, 60)
        self.window.show()
        for name, (label, show) in self._notices().items():
            with self.subTest(name):
                short = f"{name} notice"
                show(short)
                self.app.processEvents()
                self.assertGreaterEqual(
                    label.contentsRect().width(),
                    label.fontMetrics().horizontalAdvance(short),
                )
                self.panel.unsaved_change_label.clear_notice()
                self.panel._lock_refusal_notice_timer.timeout.emit()

    def test_a_cleared_notice_leaves_no_tooltip(self):
        self.panel.set_plan_edit_notice(self.LONG)
        self.assertTrue(self.panel.plan_edit_notice_label.toolTip())
        self.panel.set_plan_edit_notice("")
        self.assertEqual(self.panel.plan_edit_notice_label.toolTip(), "")


class StatusPanelLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.panel = StatusPanel()
        self.addCleanup(self.panel.deleteLater)

    def test_every_label_is_in_the_bar(self):
        for name in (
            "date_label",
            "page_info_label",
            "unsaved_change_label",
            "plan_edit_notice_label",
            "slow_save_label",
            "collaboration_label",
            "license_label",
        ):
            with self.subTest(name):
                label = getattr(self.panel, name)
                self.assertGreaterEqual(self.panel.layout().indexOf(label), 0)
                self.assertIs(label.parentWidget(), self.panel)

    def test_a_new_bar_shows_no_page_connection_or_notice(self):
        self.panel.set_waiting_saves(1)
        self.assertEqual(self.panel.page_info_label.text(), "")
        self.assertEqual(self.panel.collaboration_label.text(), "")
        self.assertTrue(self.panel.collaboration_label.isHidden())
        self.panel.show_lock_refusal_notice("Held")
        self.panel._lock_refusal_notice_timer.timeout.emit()
        self.assertTrue(self.panel.plan_edit_notice_label.isHidden())
        self.assertEqual(self.panel.plan_edit_notice_label.text(), "")

    def test_the_bar_shows_the_date_of_today(self):
        before = datetime.now().date()
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        shown = datetime.strptime(panel.date_label.text(), "%m/%d/%Y").date()
        self.assertIn(shown, (before, datetime.now().date()))

    def test_connecting_is_shown_while_other_users_are_known(self):
        self.panel.set_collaboration_state("healthy")
        self.panel.set_collaboration_presence(
            [
                SimpleNamespace(
                    mode=SimpleNamespace(value="viewing"),
                    display_name="Viewer",
                    application_version="1",
                )
            ]
        )
        self.assertNotEqual(
            self.panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_CONNECTED
        )
        self.panel.set_collaboration_state("connecting", "Reconnecting")
        self.assertEqual(
            self.panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_CONNECTING
        )


class StatusPanelWaitingChangesTests(unittest.TestCase):
    """2026-12-18: while the connection is down the status bar counts the
    changes waiting to be saved; a healthy connection shows no count."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _panel(self):
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        panel.set_collaboration_state("healthy")
        return panel

    def test_queued_writes_and_delayed_saves_are_counted_while_disconnected(self):
        panel = self._panel()
        panel.set_collaboration_mutation_state("queued", 2, "Saving")
        panel.set_waiting_saves(1)
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_SAVING
        )
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        self.assertEqual(
            panel.collaboration_label.text(),
            STATUS_PANEL_STATUS_SQL_CHANGES_WAITING.format(
                state=STATUS_PANEL_STATUS_SQL_DISCONNECTED, count=3
            ),
        )
        panel.set_collaboration_state("connecting", "Reconnecting")
        self.assertEqual(
            panel.collaboration_label.text(),
            STATUS_PANEL_STATUS_SQL_CHANGES_WAITING.format(
                state=STATUS_PANEL_STATUS_SQL_CONNECTING, count=3
            ),
        )

    def test_the_count_never_covers_a_more_important_status(self):
        panel = self._panel()
        panel.set_waiting_saves(2)
        panel.set_collaboration_mutation_state("uncertain", 1, "Unknown")
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN
        )
        panel.set_collaboration_mutation_state("recovering", 1, "Recovering")
        panel.set_collaboration_state("connecting", "Reconnecting")
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_RECOVERING
        )
        panel.set_collaboration_state("reconciliation_required", "Reload")
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED
        )

    def test_one_waiting_change_reads_in_the_singular(self):
        panel = self._panel()
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        panel.set_waiting_saves(1)
        self.assertEqual(
            panel.collaboration_label.text(),
            STATUS_PANEL_STATUS_SQL_ONE_CHANGE_WAITING.format(
                state=STATUS_PANEL_STATUS_SQL_DISCONNECTED
            ),
        )

    def test_the_count_goes_once_the_connection_is_back(self):
        panel = self._panel()
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        panel.set_waiting_saves(2)
        panel.set_collaboration_state("healthy")
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_CONNECTED
        )
        panel.set_waiting_saves(0)
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_DISCONNECTED
        )

    def test_a_slow_save_has_its_own_line_beside_the_other_messages(self):
        panel = self._panel()
        self.assertTrue(panel.slow_save_label.isHidden())
        self.assertGreaterEqual(panel.layout().indexOf(panel.slow_save_label), 0)
        panel.show_unsaved_change_notice("another message")
        panel.set_slow_save_running(True)
        self.assertFalse(panel.slow_save_label.isHidden())
        self.assertEqual(panel.slow_save_label.text(), "Waiting for a save to finish")
        self.assertEqual(
            STATUS_PANEL_STATUS_WAITING_FOR_A_SAVE_TO_FINISH,
            "Waiting for a save to finish",
        )
        for running in (True, False):
            panel.set_slow_save_running(running)
            self.assertEqual(panel.slow_save_label.isHidden(), not running)
            self.assertEqual(panel.unsaved_change_label.text(), "another message")
            self.assertFalse(panel.unsaved_change_label.isHidden())
            self.assertEqual(
                panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_CONNECTED
            )
            self.assertFalse(panel.collaboration_label.isHidden())


if __name__ == "__main__":
    unittest.main()
