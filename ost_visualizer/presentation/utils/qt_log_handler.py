import logging
import re
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from PySide6 import QtCore
from ..texts import (
    QT_LOG_HANDLER_LOG_NO_APPLICATION_FRAME,
    QT_LOG_HANDLER_LOG_QT_COULD_NOT_PAINT_ON_AN_EMPTY_IMAGE,
)

_qt_logger = logging.getLogger("ost_visualizer.qt")
_UNREADABLE_MONITOR_CATEGORY = "qt.qpa.screen"
_UNREADABLE_MONITOR_MESSAGE = re.compile(
    r'"Unable to open monitor interface to (?P<display>[^"]+):" '
    r'"Unknown error 0xe0000225\."'
)
_unreadable_monitor_displays = set()
_FAILED_PAINTER_BEGIN = "QPainter::begin: Paint device returned engine == 0"
_INACTIVE_PAINTER = re.compile(r"QPainter::\w+: Painter not active(, aborted)?")
_PAINTER_REPORT_SECONDS = 60.0
_PACKAGE_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class _PainterBurst:
    last_report: Optional[float] = None
    held_back: int = 0
    after_failed_begin: bool = False


_painter_burst = _PainterBurst()


def _application_frame() -> str:
    for frame in reversed(traceback.extract_stack()):
        path = Path(frame.filename)
        if path.name != "qt_log_handler.py" and _PACKAGE_ROOT in path.parents:
            relative = path.relative_to(_PACKAGE_ROOT.parent).as_posix()
            return f"{relative}:{frame.lineno} in {frame.name}"
    return QT_LOG_HANDLER_LOG_NO_APPLICATION_FRAME


def _handle_painter_burst(mode, message: str) -> bool:
    burst = _painter_burst
    if mode != QtCore.QtMsgType.QtWarningMsg:
        burst.after_failed_begin = False
        return False
    if message.startswith(_FAILED_PAINTER_BEGIN):
        burst.after_failed_begin = True
        now = time.monotonic()
        if (
            burst.last_report is not None
            and now - burst.last_report < _PAINTER_REPORT_SECONDS
        ):
            burst.held_back += 1
            return True
        _qt_logger.warning(
            QT_LOG_HANDLER_LOG_QT_COULD_NOT_PAINT_ON_AN_EMPTY_IMAGE.format(
                message=message,
                frame=_application_frame(),
                repeats=burst.held_back,
            )
        )
        burst.last_report = now
        burst.held_back = 0
        return True
    if burst.after_failed_begin and _INACTIVE_PAINTER.fullmatch(message):
        if message.endswith(", aborted"):
            burst.after_failed_begin = False
        return True
    burst.after_failed_begin = False
    return False


def _unreadable_monitor_display(mode, context, message):
    if mode != QtCore.QtMsgType.QtWarningMsg:
        return None
    if context is None or context.category != _UNREADABLE_MONITOR_CATEGORY:
        return None
    match = _UNREADABLE_MONITOR_MESSAGE.fullmatch(message)
    return match["display"] if match else None


def _qt_message_handler(mode, context, message):
    msg = str(message)
    display = _unreadable_monitor_display(mode, context, msg)
    if display is not None:
        if display not in _unreadable_monitor_displays:
            _unreadable_monitor_displays.add(display)
            _qt_logger.debug(
                "Qt could not read the EDID of monitor %s "
                "(qt.qpa.screen, SetupAPI 0xe0000225); "
                "Qt keeps its fallback screen metrics",
                display,
            )
        return
    if _handle_painter_burst(mode, msg):
        return
    if mode == QtCore.QtMsgType.QtWarningMsg:
        _qt_logger.warning(msg)
    elif mode == QtCore.QtMsgType.QtCriticalMsg:
        _qt_logger.error(msg)
    elif mode == QtCore.QtMsgType.QtFatalMsg:
        _qt_logger.critical(msg)


def install_qt_message_handler():
    QtCore.qInstallMessageHandler(_qt_message_handler)
