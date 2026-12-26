import logging
import threading
from collections.abc import Callable
from typing import Any

from ...shared.texts import (
    LICENSE_THREAD_MANAGER_LOG_ERROR_JOINING_A_LICENSE_WORKER_DURING,
    LICENSE_THREAD_MANAGER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
)
from ..errors import license_operations_have_stopped, license_worker_cleanup_failed


class LicenseThreadManager:
    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self._lock = threading.RLock()
        self._active_threads: list[threading.Thread] = []
        self._closed = False

    def spawn_with_bridge(
        self,
        operation: Callable[[], tuple[bool, str, Any]],
        callback_bridge: Any,
        on_main_thread: Callable[..., None],
        error_prefix: str = "Operation",
        failure_message: str = LICENSE_THREAD_MANAGER_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE,
        on_undelivered: Callable[[], None] | None = None,
    ) -> threading.Thread:
        delivered = False

        def run_operation() -> None:
            success, message, extra_data = False, "", None
            try:
                success, message, extra_data = operation()
            except Exception as exc:
                self._logger.error(
                    "Error in %s thread: %s", error_prefix, exc, exc_info=True
                )
                success, message = False, failure_message
            finally:

                def wrapped_callback(s: bool, m: str) -> None:
                    nonlocal delivered
                    with self._lock:
                        if self._closed or delivered:
                            return
                        delivered = True
                        on_main_thread(s, m, extra_data)

                try:
                    with self._lock:
                        if not self._closed:
                            callback_bridge.request_callback(
                                wrapped_callback, success, message
                            )
                except BaseException as exc:
                    if on_undelivered is not None:
                        on_undelivered()
                    if not isinstance(exc, Exception):
                        raise
                    self._log_undelivered(exc)
                finally:
                    self._remove_thread(thread)

        thread = threading.Thread(target=run_operation, daemon=True)
        with self._lock:
            if self._closed:
                raise license_operations_have_stopped()
            self._active_threads.append(thread)
            try:
                thread.start()
            except BaseException:
                self._active_threads.remove(thread)
                raise
        return thread

    def cleanup(self, timeout: float = 2.0) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            active_threads = list(self._active_threads)
        errors = []
        interrupts: list[BaseException] = []
        for thread in active_threads:
            if thread.is_alive():
                try:
                    thread.join(timeout=timeout)
                except Exception as exc:
                    errors.append(exc)
                    continue
                except BaseException as exc:
                    if interrupts:
                        self._logger.error(
                            "%s while joining license worker %s during cleanup after %s;"
                            " the original %s is re-raised",
                            type(exc).__name__,
                            thread.name,
                            type(interrupts[0]).__name__,
                            type(interrupts[0]).__name__,
                            exc_info=True,
                        )
                    else:
                        interrupts.append(exc)
                    continue
                if thread.is_alive():
                    self._logger.warning(
                        "Thread %s did not stop within %ss",
                        thread.name,
                        timeout,
                    )
        with self._lock:
            self._active_threads.clear()
        if interrupts:
            for error in errors:
                self._logger.error(
                    LICENSE_THREAD_MANAGER_LOG_ERROR_JOINING_A_LICENSE_WORKER_DURING.format(
                        error_type=type(interrupts[0]).__name__, error=error
                    ),
                    exc_info=error,
                )
            raise interrupts[0]
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise license_worker_cleanup_failed(errors)

    def _log_undelivered(self, error: Exception) -> None:
        self._logger.error(
            "Error dispatching thread callback: %s", type(error).__name__
        )

    def _remove_thread(self, thread: threading.Thread) -> None:
        with self._lock:
            if thread in self._active_threads:
                self._active_threads.remove(thread)
