import logging
from collections.abc import Callable
from typing import TypeVar

from PySide6.QtCore import QObject, Signal, Slot

logger = logging.getLogger(__name__)
T = TypeVar("T")


class OstSignaler(QObject):
    ost_changed = Signal(bool)

    def emit_status(self, active: bool) -> None:
        self.ost_changed.emit(active)


class QtVoidCallback(QObject):
    callback_requested = Signal()

    def __init__(self, callback=None, parent=None):
        super().__init__(parent)
        self._callback = callback
        self.callback_requested.connect(self._invoke)

    def set_callback(self, callback) -> None:
        self._callback = callback

    def request(self) -> None:
        self.callback_requested.emit()

    @Slot()
    def _invoke(self) -> None:
        if self._callback is not None:
            self._callback()

    def cleanup(self) -> None:
        self.callback_requested.disconnect(self._invoke)
        self._callback = None


class QtCallbackBridge(QObject):
    callback_ready = Signal(int, bool, str)
    dispatch_ready = Signal(object, object)

    def __init__(self):
        super().__init__()
        self._callbacks: dict[int, Callable] = {}
        self._next_id = 0
        self.callback_ready.connect(self._on_callback_ready)
        self.dispatch_ready.connect(self._on_dispatch_ready)

    @Slot(object, object)
    def _on_dispatch_ready(self, callback: Callable, payload) -> None:
        callback(payload)

    def _on_callback_ready(self, callback_id: int, success: bool, message: str):
        callback = self._callbacks.pop(callback_id, None)
        if callback:
            try:
                callback(success, message)
            except Exception as exc:
                logger.error("Error invoking callback: %s", exc, exc_info=True)

    def request_callback(
        self, callback: Callable[[bool, str], None], success: bool, message: str
    ) -> None:
        callback_id = self._next_id
        self._next_id += 1
        self._callbacks[callback_id] = callback
        self.callback_ready.emit(callback_id, success, message)

    def dispatch(self, callback: Callable[[T], None], payload: T) -> None:
        self.dispatch_ready.emit(callback, payload)
