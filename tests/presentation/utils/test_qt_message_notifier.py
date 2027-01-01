import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace

from PySide6 import QtCore, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.presentation.utils.qt_message_notifier import QtMessageNotifier
from tests.helpers.qt_leaks import flush_deferred_deletes
from tests.presentation.utils.dialog_lifecycle_support import (
    _app as _dialog_lifecycle_support__app,
)


class DialogLifecycleTests(unittest.TestCase):
    def test_message_notifier_cleanup_tolerates_parent_destroyed_dialog(self):
        _dialog_lifecycle_support__app()
        parent = QtWidgets.QDialog()
        parent.show()
        notifier = QtMessageNotifier(parent=None)
        notifier.set_parent(parent)
        notifier.post_message("Notice", "Queued work completed")
        self.assertIsNotNone(notifier._current_dialog)
        delete(parent)
        notifier.cleanup()
        self.assertIsNone(notifier._current_dialog)
        self.assertIsNone(notifier._default_parent)

    def test_message_notifier_drops_stale_queue_after_parent_is_destroyed(self):
        _dialog_lifecycle_support__app()
        parent = QtWidgets.QDialog()
        notifier = QtMessageNotifier(parent=None)
        notifier.set_parent(parent)
        notifier._update_active = True
        notifier.post_message("Notice", "Queued work completed")
        self.assertEqual(len(notifier._queue), 1)
        delete(parent)
        notifier._update_active = False
        notifier._maybe_show_next()
        self.assertEqual(notifier._queue, [])
        self.assertIsNone(notifier._current_dialog)
        self.assertIsNone(notifier._default_parent)
        notifier.cleanup()

    def test_messages_are_shown_one_at_a_time_in_order_with_severity_icons(self):
        app = _dialog_lifecycle_support__app()
        parent = QtWidgets.QDialog()
        parent.show()
        notifier = QtMessageNotifier(parent=None)
        notifier.set_parent(parent)
        try:
            with self.assertLogs(
                "ost_visualizer.presentation.utils.qt_message_notifier", "INFO"
            ) as logs:
                notifier.post_message("First", "one", "error")
                notifier.post_message("Second", "two", "unknown")
                notifier.post_message("Third", "three", "warning")
            self.assertEqual(
                [(record.levelname, record.getMessage()) for record in logs.records],
                [
                    ("ERROR", "First: one"),
                    ("INFO", "Second: two"),
                    ("WARNING", "Third: three"),
                ],
            )
            first = notifier._current_dialog
            self.assertEqual(first.windowTitle(), "First")
            self.assertEqual(first.text(), "one")
            self.assertEqual(first.icon(), QtWidgets.QMessageBox.Icon.Critical)
            self.assertEqual([item[0] for item in notifier._queue], ["Second", "Third"])
            first.done(0)
            second = notifier._current_dialog
            self.assertIsNot(second, first)
            self.assertEqual(second.windowTitle(), "Second")
            self.assertEqual(second.icon(), QtWidgets.QMessageBox.Icon.Information)
            self.assertEqual([item[0] for item in notifier._queue], ["Third"])
            second.done(0)
            third = notifier._current_dialog
            self.assertEqual(third.windowTitle(), "Third")
            self.assertEqual(third.icon(), QtWidgets.QMessageBox.Icon.Warning)
            self.assertEqual(notifier._queue, [])
            third.done(0)
            self.assertIsNone(notifier._current_dialog)
            app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            self.assertEqual(parent.findChildren(QtWidgets.QMessageBox), [])
        finally:
            notifier.cleanup()
            parent.deleteLater()

    def test_messages_wait_while_update_is_active_and_flush_afterwards(self):
        _dialog_lifecycle_support__app()
        parent = QtWidgets.QDialog()
        parent.show()
        notifier = QtMessageNotifier(parent=None)
        notifier.set_parent(parent)
        try:
            notifier.set_update_active(True)
            notifier.post_message("Held", "waiting")
            self.assertIsNone(notifier._current_dialog)
            self.assertEqual(len(notifier._queue), 1)
            notifier.set_update_active(False)
            self.assertEqual(notifier._current_dialog.windowTitle(), "Held")
            self.assertEqual(notifier._queue, [])
        finally:
            notifier.cleanup()
            delete(parent)

    def test_messages_wait_for_hidden_parent_without_showing_dialog(self):
        _dialog_lifecycle_support__app()
        parent = QtWidgets.QDialog()
        notifier = QtMessageNotifier(parent=None)
        notifier.set_parent(parent)
        retries = []
        try:
            with patch.object(
                QtCore.QTimer, "singleShot", lambda delay, fn: retries.append(delay)
            ):
                notifier.post_message("Hidden", "later")
            self.assertEqual(retries, [100])
            self.assertIsNone(notifier._current_dialog)
            self.assertEqual(len(notifier._queue), 1)
        finally:
            notifier.cleanup()
            parent.deleteLater()

    def test_cleanup_releases_live_dialog_queue_and_stops_further_messages(self):
        app = _dialog_lifecycle_support__app()
        parent = QtWidgets.QDialog()
        parent.show()
        notifier = QtMessageNotifier(parent=None)
        notifier.set_parent(parent)
        try:
            notifier.post_message("Open", "shown")
            notifier.post_message("Queued", "waiting")
            dialog = notifier._current_dialog
            self.assertEqual(len(notifier._queue), 1)
            notifier.cleanup()
            self.assertIsNone(notifier._current_dialog)
            self.assertEqual(notifier._queue, [])
            self.assertIsNone(notifier._default_parent)
            app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            self.assertFalse(isValid(dialog))
            notifier.post_message("After", "ignored")
            self.assertEqual(notifier._queue, [])
            self.assertIsNone(notifier._current_dialog)
        finally:
            parent.deleteLater()


class MessageNotifierDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _notifier(self, **kwargs):
        notifier = QtMessageNotifier(**kwargs)
        self.addCleanup(flush_deferred_deletes)
        self.addCleanup(notifier.cleanup)
        return notifier

    def _parent(self):
        parent = QtWidgets.QDialog()
        parent.show()
        self.addCleanup(parent.deleteLater)
        return parent

    def test_message_is_visible_above_its_parent_with_the_window_icon(self):
        iconed = []
        notifier = self._notifier(
            icon_provider=SimpleNamespace(set_window_icon=iconed.append)
        )
        parent = self._parent()
        notifier.set_parent(parent)
        notifier.post_message("Notice", "shown")
        dialog = notifier._current_dialog
        self.assertTrue(dialog.isVisible())
        self.assertIs(dialog.parent(), parent)
        self.assertEqual(iconed, [dialog])

    def test_message_without_a_parent_is_shown(self):
        notifier = self._notifier()
        notifier.post_message("Notice", "no parent")
        self.assertTrue(notifier._current_dialog.isVisible())
        self.assertEqual(notifier._current_dialog.text(), "no parent")

    def test_message_after_a_destroyed_dialog_is_still_shown(self):
        notifier = self._notifier()
        notifier.set_parent(self._parent())
        notifier.post_message("First", "destroyed")
        delete(notifier._current_dialog)
        notifier.post_message("Second", "shown")
        self.assertTrue(notifier._current_dialog.isVisible())
        self.assertEqual(notifier._current_dialog.windowTitle(), "Second")

    def test_nothing_is_shown_while_no_message_waits(self):
        notifier = self._notifier()
        notifier.set_parent(self._parent())
        notifier._maybe_show_next()
        self.assertIsNone(notifier._current_dialog)

    def test_message_is_shown_once_its_hidden_parent_becomes_visible(self):
        parent = QtWidgets.QDialog()
        self.addCleanup(parent.deleteLater)
        notifier = self._notifier()
        notifier.set_parent(parent)
        retries = []
        with patch.object(
            QtCore.QTimer, "singleShot", lambda _delay, retry: retries.append(retry)
        ):
            notifier.post_message("Hidden", "later")
        self.assertIsNone(notifier._current_dialog)
        parent.show()
        retries[0]()
        self.assertEqual(notifier._current_dialog.windowTitle(), "Hidden")
