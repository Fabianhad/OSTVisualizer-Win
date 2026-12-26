import traceback
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from PySide6 import QtCore

from ost_visualizer.presentation.utils import qt_log_handler

INACTIVE = "QPainter::fillRect: Painter not active"

SCREEN = SimpleNamespace(category="qt.qpa.screen")


def unreadable_monitor_message(display, error="Unknown error 0xe0000225."):
    return f'"Unable to open monitor interface to {display}:" "{error}"'


class UnreadableMonitorWarningTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(qt_log_handler, "_unreadable_monitor_displays", set())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_warning_is_dropped_and_logged_once_per_display_at_debug(self):
        with self.assertLogs("ost_visualizer.qt", level="DEBUG") as logs:
            for display in ("\\\\.\\DISPLAY2", "\\\\.\\DISPLAY2", "\\\\.\\DISPLAY3"):
                qt_log_handler._qt_message_handler(
                    QtCore.QtMsgType.QtWarningMsg,
                    SCREEN,
                    unreadable_monitor_message(display),
                )
        self.assertEqual(
            [(record.levelname, record.getMessage()) for record in logs.records],
            [
                (
                    "DEBUG",
                    (
                        "Qt could not read the EDID of monitor \\\\.\\DISPLAY2 "
                        "(qt.qpa.screen, SetupAPI 0xe0000225); "
                        "Qt keeps its fallback screen metrics"
                    ),
                ),
                (
                    "DEBUG",
                    (
                        "Qt could not read the EDID of monitor \\\\.\\DISPLAY3 "
                        "(qt.qpa.screen, SetupAPI 0xe0000225); "
                        "Qt keeps its fallback screen metrics"
                    ),
                ),
            ],
        )

    def test_similar_messages_still_pass_through_with_their_severity(self):
        exact = unreadable_monitor_message("\\\\.\\DISPLAY2")
        other_category = SimpleNamespace(category="default")
        other_error = unreadable_monitor_message(
            "\\\\.\\DISPLAY2", "Unknown error 0xe000020b."
        )
        other_screen_warning = '"Unable to obtain handle for monitor"'
        with patch.object(qt_log_handler, "_qt_logger") as logger:
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtWarningMsg, other_category, exact
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtWarningMsg, None, exact
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtWarningMsg, SCREEN, other_error
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtWarningMsg, SCREEN, other_screen_warning
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtWarningMsg, SCREEN, f"prefix {exact}"
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtCriticalMsg, SCREEN, exact
            )
        self.assertEqual(
            logger.mock_calls,
            [
                call.warning(exact),
                call.warning(exact),
                call.warning(other_error),
                call.warning(other_screen_warning),
                call.warning(f"prefix {exact}"),
                call.error(exact),
            ],
        )
        self.assertEqual(qt_log_handler._unreadable_monitor_displays, set())

    def test_real_categorized_qt_warning_is_filtered_by_the_installed_handler(self):
        category = QtCore.QLoggingCategory("qt.qpa.screen")
        previous = QtCore.qInstallMessageHandler(qt_log_handler._qt_message_handler)
        self.addCleanup(QtCore.qInstallMessageHandler, previous)
        with self.assertLogs("ost_visualizer.qt", level="DEBUG") as logs:
            QtCore.qCWarning(category, unreadable_monitor_message("\\\\.\\DISPLAY2"))
            QtCore.qCWarning(category, '"Unable to obtain handle for monitor"')
        self.assertEqual(
            [record.levelname for record in logs.records], ["DEBUG", "WARNING"]
        )
        self.assertIn("\\\\.\\DISPLAY2", logs.records[0].getMessage())
        self.assertEqual(
            logs.records[1].getMessage(), '"Unable to obtain handle for monitor"'
        )


class QtLogHandlerTests(unittest.TestCase):
    def test_warning_critical_and_fatal_preserve_severity_without_logging_debug(self):
        with patch.object(qt_log_handler, "_qt_logger") as logger:
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtWarningMsg, None, "warning"
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtCriticalMsg, None, "error"
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtFatalMsg, None, "fatal"
            )
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtDebugMsg, None, "debug"
            )
            qt_log_handler._qt_message_handler(QtCore.QtMsgType.QtInfoMsg, None, "info")
            logger.warning.assert_called_once_with("warning")
            logger.error.assert_called_once_with("error")
            logger.critical.assert_called_once_with("fatal")
            logger.debug.assert_not_called()
            self.assertEqual(
                logger.mock_calls,
                [call.warning("warning"), call.error("error"), call.critical("fatal")],
            )

    def test_message_objects_are_logged_as_text(self):
        with patch.object(qt_log_handler, "_qt_logger") as logger:
            qt_log_handler._qt_message_handler(QtCore.QtMsgType.QtWarningMsg, None, 42)
        logger.warning.assert_called_once_with("42")

    def test_handler_logs_through_the_qt_logger_name(self):
        self.assertEqual(qt_log_handler._qt_logger.name, "ost_visualizer.qt")
        with self.assertLogs("ost_visualizer.qt", level="WARNING") as logs:
            qt_log_handler._qt_message_handler(
                QtCore.QtMsgType.QtCriticalMsg, None, "boom"
            )
        self.assertEqual(logs.output, ["ERROR:ost_visualizer.qt:boom"])

    def test_install_registers_the_canonical_handler(self):
        with patch.object(QtCore, "qInstallMessageHandler") as install:
            qt_log_handler.install_qt_message_handler()
        install.assert_called_once_with(qt_log_handler._qt_message_handler)


BURST = (
    "QPainter::begin: Paint device returned engine == 0, type: 3",
    "QPainter::setCompositionMode: Painter not active",
    "QPainter::fillRect: Painter not active",
    "QPainter::end: Painter not active, aborted",
)


class EmptyImagePainterBurstTests(unittest.TestCase):
    """A paint on an empty image makes Qt log four lines per paint, many times a
    second (reported 2026-12-02 when switching to the Takeoff tab)."""

    def setUp(self):
        self.now = [100.0]
        for patcher in (
            patch.object(
                qt_log_handler, "_painter_burst", qt_log_handler._PainterBurst()
            ),
            patch.object(qt_log_handler.time, "monotonic", lambda: self.now[0]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def send(self, message, mode=QtCore.QtMsgType.QtWarningMsg):
        qt_log_handler._qt_message_handler(mode, None, message)

    def test_a_burst_logs_one_warning_and_drops_the_inactive_painter_lines(self):
        with self.assertLogs("ost_visualizer.qt", level="DEBUG") as logs:
            for _ in range(13):
                for line in BURST:
                    self.send(line)
        self.assertEqual(len(logs.records), 1)
        record = logs.records[0]
        self.assertEqual(record.levelname, "WARNING")
        self.assertIn("Qt could not paint on an empty image", record.getMessage())
        self.assertIn("engine == 0, type: 3", record.getMessage())
        self.assertIn("0 more since the last report", record.getMessage())
        self.assertIn("no application frame", record.getMessage())

    def test_the_warning_names_the_innermost_application_frame(self):

        package = Path(qt_log_handler.__file__).resolve().parents[2]
        app_frame = traceback.FrameSummary(
            str(package / "presentation" / "components" / "page_combo.py"), 42, "paint"
        )
        caller = traceback.FrameSummary(str(package / "main.py"), 7, "main")
        outer = traceback.FrameSummary("C:/Python311/Lib/runpy.py", 1, "_run")
        with (
            patch.object(
                qt_log_handler.traceback,
                "extract_stack",
                return_value=[outer, caller, app_frame],
            ),
            self.assertLogs("ost_visualizer.qt", level="WARNING") as logs,
        ):
            self.send(BURST[0])
        self.assertIn(
            "ost_visualizer/presentation/components/page_combo.py:42 in paint",
            logs.records[0].getMessage(),
        )

    def test_after_a_minute_one_more_warning_counts_the_held_back_ones(self):
        with self.assertLogs("ost_visualizer.qt", level="DEBUG") as logs:
            for _ in range(13):
                for line in BURST:
                    self.send(line)
            self.now[0] += 61
            for line in BURST:
                self.send(line)
            self.now[0] += 61
            self.send(BURST[0])
        self.assertEqual(len(logs.records), 3)
        self.assertIn(" 12 more since the last report", logs.records[1].getMessage())
        self.assertIn(" 0 more since the last report", logs.records[2].getMessage())

    def test_other_painter_and_qt_warnings_still_pass_through(self):
        with patch.object(qt_log_handler, "_qt_logger") as logger:
            self.send("QPainter::fillRect: Painter not active")
            for line in BURST:
                self.send(line)
            self.send("QWidget::repaint: Recursive repaint detected")
        logger.warning.assert_any_call("QPainter::fillRect: Painter not active")
        logger.warning.assert_any_call("QWidget::repaint: Recursive repaint detected")
        self.assertEqual(logger.warning.call_count, 3)

    def _logged_after_failed_begin(self, *ending):
        with patch.object(qt_log_handler, "_qt_logger") as logger:
            self.send(BURST[0])
            logger.reset_mock()
            for message, mode in ending:
                self.send(message, mode)
        return [call.args[0] for call in logger.warning.call_args_list]

    def test_inactive_painter_warning_after_the_burst_ended_is_logged(self):
        warning = QtCore.QtMsgType.QtWarningMsg
        for name, ending in (
            ("aborted end", (BURST[3], warning)),
            ("other warning", ("QWidget::repaint: Recursive", warning)),
            ("other severity", ("debug", QtCore.QtMsgType.QtDebugMsg)),
        ):
            with self.subTest(ending=name):
                logged = self._logged_after_failed_begin(ending, (INACTIVE, warning))
                self.assertEqual(logged[-1:], [INACTIVE])

    def test_other_warning_directly_after_a_failed_begin_is_logged(self):
        message = f"{INACTIVE} in a longer text"
        self.assertEqual(
            self._logged_after_failed_begin((message, QtCore.QtMsgType.QtWarningMsg)),
            [message],
        )
