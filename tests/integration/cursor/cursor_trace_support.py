import ctypes
import os
import time
from collections import deque
from ctypes import wintypes

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest
from shiboken6 import isValid


class _CursorTrace(QtCore.QObject):
    """Record ownership transitions without changing the cursor or event delivery."""

    def __init__(self):
        super().__init__()
        self.records = deque(maxlen=16)

    def eventFilter(self, watched, event):
        if isinstance(watched, QtWidgets.QWidget) and event.type() in (
            QtCore.QEvent.Type.Enter,
            QtCore.QEvent.Type.Leave,
            QtCore.QEvent.Type.FocusIn,
            QtCore.QEvent.Type.FocusOut,
            QtCore.QEvent.Type.CursorChange,
            QtCore.QEvent.Type.Hide,
        ):
            self.record(watched, event.type().name)
        return False

    def record(self, widget, source):
        override = QtWidgets.QApplication.overrideCursor()
        window = widget.window().windowHandle()
        self.records.append(
            (
                time.perf_counter_ns(),
                source,
                widget.metaObject().className(),
                widget.objectName(),
                widget.cursor().shape().name,
                window.cursor().shape().name if window else None,
                override.shape().name if override else None,
                widget.testAttribute(QtCore.Qt.WidgetAttribute.WA_NativeWindow),
            )
        )


class NativeCursor:
    """Read this thread's Windows cursor once the real mouse has settled on a widget.

    A new GUI thread starts with the wait cursor, and Windows changes it only
    while one of this process's windows is under the mouse, so a covered test
    window would read as a stuck wait cursor. ``hover`` waits, up to a bound,
    for the cursor to stay unchanged for ``STABLE_S`` and to satisfy ``accept``;
    ``covering_process`` names any other process whose window is under the mouse.
    """

    STABLE_S = 0.1
    TIMEOUT_S = 2.0

    def __init__(self):
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.GetCursor.restype = wintypes.HANDLE
        self._user32.LoadCursorW.argtypes = (wintypes.HINSTANCE, ctypes.c_void_p)
        self._user32.LoadCursorW.restype = wintypes.HANDLE
        self._user32.WindowFromPoint.argtypes = (wintypes.POINT,)
        self._user32.WindowFromPoint.restype = wintypes.HWND
        self._user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        )
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.OpenProcess.restype = wintypes.HANDLE
        self._kernel32.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        self.arrow = self._user32.LoadCursorW(None, 32512)
        self.ibeam = self._user32.LoadCursorW(None, 32513)
        self._names = {
            self.arrow: "arrow",
            self.ibeam: "I-beam",
            self._user32.LoadCursorW(None, 32514): "wait",
        }

    def name(self, handle):
        return self._names.get(handle, handle)

    def covering_process(self):
        point = wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(point))
        pid = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(
            self._user32.WindowFromPoint(point), ctypes.byref(pid)
        )
        if pid.value == os.getpid():
            return None
        return f"{self._process_name(pid.value)} (pid {pid.value})"

    def hover(self, widget, accept):
        QtGui.QCursor.setPos(widget.mapToGlobal(widget.rect().center()))
        start = time.perf_counter()
        deadline = start + self.TIMEOUT_S
        stable_since = start
        handle = self._user32.GetCursor()
        while True:
            QTest.qWait(10)
            now = time.perf_counter()
            current = self._user32.GetCursor()
            if current != handle:
                handle = current
                stable_since = now
            settled = now - stable_since >= self.STABLE_S
            if settled and self.covering_process() is None and accept(handle):
                return handle
            if now >= deadline:
                return handle

    def _process_name(self, pid):
        process = self._kernel32.OpenProcess(0x1000, False, pid)
        if not process:
            return "another process"
        try:
            size = wintypes.DWORD(260)
            buffer = ctypes.create_unicode_buffer(size.value)
            if self._kernel32.QueryFullProcessImageNameW(
                process, 0, buffer, ctypes.byref(size)
            ):
                return os.path.basename(buffer.value)
            return "another process"
        finally:
            self._kernel32.CloseHandle(process)


class MessagePointer(NativeCursor):
    """Move a pointer of its own over one test window; the real mouse stays free.

    Qt applies the native cursor while it handles the mouse message of a window,
    so ``enter`` sends that message to the native window that owns the widget,
    hands Qt the enter and move events at once, and reads the cursor before any
    other event can run. ``in_reach`` tells whether the real mouse could still
    interfere, which it cannot while a window lies outside every monitor.
    """

    _WM_MOUSEMOVE = 0x0200

    def __init__(self):
        super().__init__()
        self._user32.SendMessageW.argtypes = (
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        self._user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        self._user32.MonitorFromWindow.restype = wintypes.HANDLE
        self._inside = None

    def in_reach(self, widget):
        return bool(
            self._user32.MonitorFromWindow(int(widget.windowHandle().winId()), 0)
        )

    def enter(self, widget):
        QtWidgets.QApplication.processEvents()
        target = widget.windowHandle() or widget.nativeParentWidget().windowHandle()
        screen_point = widget.mapToGlobal(widget.rect().center())
        point = target.mapFromGlobal(screen_point)
        pixels = QtCore.QPointF(point) * target.devicePixelRatio()
        self._user32.SendMessageW(
            int(target.winId()),
            self._WM_MOUSEMOVE,
            0,
            int(pixels.x()) | int(pixels.y()) << 16,
        )
        send = QtWidgets.QApplication.sendEvent
        if self._inside not in (None, target) and isValid(self._inside):
            send(self._inside, QtCore.QEvent(QtCore.QEvent.Type.Leave))
        self._inside = target
        send(target, QtGui.QEnterEvent(point, point, screen_point))
        no_button = QtCore.Qt.MouseButton.NoButton
        send(
            target,
            QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove,
                point,
                screen_point,
                no_button,
                no_button,
                QtCore.Qt.KeyboardModifier.NoModifier,
            ),
        )
        return self._user32.GetCursor()
