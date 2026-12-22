import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtTest, QtWidgets

from ost_visualizer.presentation.components.status_panel import StatusPanel
from ost_visualizer.presentation.config import LOCK_REFUSAL_NOTICE_MS
from ost_visualizer.presentation.texts import (
    STATUS_PANEL_STATUS_ACTIVATED,
    STATUS_PANEL_STATUS_NOT_ACTIVATED,
    STATUS_PANEL_STATUS_SQL_CHANGES_WAITING,
    STATUS_PANEL_STATUS_SQL_COMMIT_UNKNOWN,
    STATUS_PANEL_STATUS_SQL_CONNECTED,
    STATUS_PANEL_STATUS_SQL_CONNECTING,
    STATUS_PANEL_STATUS_SQL_DISCONNECTED,
    STATUS_PANEL_STATUS_SQL_ONE_CHANGE_WAITING,
    STATUS_PANEL_STATUS_SQL_RECOVERING,
    STATUS_PANEL_STATUS_SQL_RELOAD_REQUIRED,
    STATUS_PANEL_STATUS_SQL_SAVING,
)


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
        panel.set_collaboration_state("healthy", "Connected")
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
        self.assertEqual(panel.collaboration_label.toolTip(), "Refresh required")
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
                panel.set_collaboration_state(state, f"{state} message")
                self.assertEqual(panel.collaboration_label.text(), text)
                self.assertEqual(
                    panel.collaboration_label.toolTip(),
                    (
                        f"{state} message\nClick to reload the database."
                        if state == "reconciliation_required"
                        else f"{state} message"
                    ),
                )
                self.assertFalse(panel.collaboration_label.isHidden())
        panel.deleteLater()

    def test_pending_mutation_without_message_falls_back_to_connection_message(self):
        panel = StatusPanel()
        panel.set_collaboration_state("healthy", "Connected")
        panel.set_collaboration_mutation_state("executing", 1)
        self.assertEqual(panel.collaboration_label.text(), "SQL: SAVING")
        self.assertEqual(panel.collaboration_label.toolTip(), "Connected")
        panel.set_collaboration_mutation_state("uncertain", -3, "Ignored")
        self.assertEqual(panel.collaboration_label.text(), "SQL: CONNECTED")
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
        panel.set_collaboration_state("healthy", "Connected")
        panel.set_collaboration_mutation_state("queued", 2, "Queued")
        self.assertEqual(panel.collaboration_label.text(), "SQL: SAVING")
        panel.set_collaboration_mutation_state("recovering", 1, "Recovering")
        self.assertEqual(panel.collaboration_label.text(), "SQL: RECOVERING")
        panel.set_collaboration_mutation_state("queued", 0)
        self.assertEqual(panel.collaboration_label.text(), "SQL: CONNECTED")
        self.assertEqual(panel.collaboration_label.toolTip(), "Connected")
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
        panel.deleteLater()

    def test_a_plan_edit_refusal_shows_until_it_is_cleared(self):
        panel = StatusPanel()
        panel.set_collaboration_state("healthy", "Connected")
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
        panel.set_collaboration_state("healthy", "Connected")
        panel.set_collaboration_state("healthy", "Connected")
        panel.set_collaboration_presence([])
        panel.set_page_info("Page One")
        panel.set_page_info("Page One")
        panel.set_license_active(False)
        panel.set_license_active(False)
        self.assertEqual(collaboration_label.text_updates, 1)
        self.assertEqual(collaboration_label.visibility_updates, 1)
        self.assertEqual(page_label.text_updates, 1)
        self.assertEqual(license_label.text_updates, 0)
        panel.set_collaboration_state("healthy", "Connected again")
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
        panel.set_collaboration_state("healthy", "Connected")
        return panel

    def _shown(self, panel):
        label = panel.plan_edit_notice_label
        return "" if label.isHidden() else label.text()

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

    def test_a_write_refusal_returns_once_the_short_notice_clears(self):
        panel = self._panel()
        written = "This bid contains an item being edited by Bob on PC-9."
        panel.set_plan_edit_notice(written)
        panel._lock_refusal_notice_timer.setInterval(20)
        panel.show_lock_refusal_notice(self.HELD)
        self.assertEqual(self._shown(panel), self.HELD)
        self._wait_for_shown(panel, written)


class StatusPanelWaitingChangesTests(unittest.TestCase):
    """2026-12-18: while the connection is down the status bar counts the
    changes waiting to be saved; a healthy connection shows no count."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _panel(self):
        panel = StatusPanel()
        self.addCleanup(panel.deleteLater)
        panel.set_collaboration_state("healthy", "Connected")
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
        panel.set_collaboration_state("healthy", "Connected")
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_CONNECTED
        )
        panel.set_waiting_saves(0)
        panel.set_collaboration_state("disconnected", "Connection unavailable")
        self.assertEqual(
            panel.collaboration_label.text(), STATUS_PANEL_STATUS_SQL_DISCONNECTED
        )


if __name__ == "__main__":
    unittest.main()
