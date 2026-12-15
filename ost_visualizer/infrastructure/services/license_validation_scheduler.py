import logging
import threading
from collections.abc import Callable
from typing import Any


class LicenseValidationScheduler:
    def __init__(
        self,
        interval_seconds: int,
        task: Callable[[], Any | None] | None = None,
        logger: logging.Logger | None = None,
    ):
        self.interval_seconds = interval_seconds
        self._task = task
        self.logger = logger or logging.getLogger(__name__)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def set_task(self, task: Callable[[], Any | None]) -> None:
        self._task = task

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        thread = self._thread
        if thread and thread.is_alive():
            self._stop_event.set()
            thread.join(timeout=2)
        if thread and not thread.is_alive() and self._thread is thread:
            self._thread = None

    def clear_task(self) -> None:
        self._task = None

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            if self._stop_event.wait(self.interval_seconds):
                break
            if not self._task:
                continue
            try:
                self._task()
            except Exception as exc:
                self.logger.error(
                    "Scheduled license validation failed: %s", exc, exc_info=True
                )
