from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Generic, Protocol, TypeVar

from PySide6 import QtCore

from ...application.dtos.remote_projection_dtos import ProjectionFailureCause
from ..texts import REMOTE_PLAN_UPDATE_PIPELINE_LOG_THE_PLAN_WILL_SHOW_A_DATABASE_CHANGE

if TYPE_CHECKING:
    from collections.abc import Callable

    from ...application.interfaces.i_thread_callback_bridge import IThreadCallbackBridge

logger = logging.getLogger(__name__)
RequestT = TypeVar("RequestT")
PreparedT = TypeVar("PreparedT")


class IRunnablePool(Protocol):
    def start(self, _runnable: QtCore.QRunnable) -> None: ...


@dataclass
class _Submission(Generic[RequestT]):
    request: RequestT
    completions: list[Callable[[bool], None]]


@dataclass(frozen=True)
class PlanProjectionHooks(Generic[RequestT, PreparedT]):
    blocked: Callable[[], bool]
    shown: Callable[[PreparedT], bool]
    settled: Callable[[RequestT], bool | None]
    marker: Callable[[], object]
    quiet: Callable[[], bool]
    apply_latest: Callable[[RequestT], bool]
    note_failure: Callable[[RequestT, str], None]


@dataclass
class _HeldSubmission(Generic[RequestT, PreparedT]):
    request: RequestT
    prepared: PreparedT
    completions: list[Callable[[bool], None]]
    marker: object
    attempts: int = 0


_RETRY_INTERVAL_MS = 250


def _single_shot(delay_ms: int, callback: Callable[[], None]) -> None:
    QtCore.QTimer.singleShot(delay_ms, callback)


@dataclass(frozen=True)
class _PreparationResult(Generic[RequestT, PreparedT]):
    request: RequestT
    prepared: PreparedT | None
    error: Exception | None


class _PreparationRunnable(QtCore.QRunnable, Generic[RequestT, PreparedT]):
    def __init__(
        self,
        request: RequestT,
        prepare: Callable[[RequestT], PreparedT],
        callback_bridge: IThreadCallbackBridge,
        callback: Callable[[_PreparationResult[RequestT, PreparedT]], None],
    ) -> None:
        super().__init__()
        self._request = request
        self._prepare = prepare
        self._callback_bridge = callback_bridge
        self._callback = callback

    def run(self) -> None:
        try:
            result = _PreparationResult(
                request=self._request,
                prepared=self._prepare(self._request),
                error=None,
            )
        except Exception as exc:
            result = _PreparationResult(
                request=self._request,
                prepared=None,
                error=exc,
            )
        self._callback_bridge.dispatch(self._callback, result)


class RemotePlanUpdatePipeline(Generic[RequestT, PreparedT]):
    def __init__(
        self,
        *,
        callback_bridge: IThreadCallbackBridge,
        prepare: Callable[[RequestT], PreparedT],
        apply: Callable[[PreparedT], bool],
        is_current: Callable[[RequestT], bool],
        coalesce: Callable[[RequestT, RequestT], RequestT],
        can_coalesce: Callable[[RequestT, RequestT], bool] | None = None,
        thread_pool: IRunnablePool | None = None,
        hooks: PlanProjectionHooks[RequestT, PreparedT] | None = None,
        retry_scheduler: Callable[[int, Callable[[], None]], None] | None = None,
        retry_limit: int = 2400,
    ) -> None:
        self._callback_bridge = callback_bridge
        self._prepare = prepare
        self._apply = apply
        self._is_current = is_current
        self._coalesce = coalesce
        self._can_coalesce = can_coalesce
        self._thread_pool = thread_pool or QtCore.QThreadPool.globalInstance()
        self._lock = threading.Lock()
        self._in_flight: _Submission[RequestT] | None = None
        self._pending: _Submission[RequestT] | None = None
        self._closed = False
        self._hooks = hooks
        self._retry_scheduler = retry_scheduler or _single_shot
        self._retry_limit = max(1, retry_limit)
        self._held: _HeldSubmission[RequestT, PreparedT] | None = None
        self._retry_scheduled = False

    def submit(self, request: RequestT, completion: Callable[[bool], None]) -> None:
        start: _Submission[RequestT] | None = None
        superseded: _Submission[RequestT] | None = None
        reject = False
        with self._lock:
            if self._closed:
                reject = True
            elif self._in_flight is None:
                start = _Submission(request, [completion])
                self._in_flight = start
            elif self._pending is None:
                self._pending = _Submission(request, [completion])
            elif self._can_coalesce is not None and not self._can_coalesce(
                self._pending.request, request
            ):
                superseded = self._pending
                self._pending = _Submission(request, [completion])
            else:
                self._pending.request = self._coalesce(self._pending.request, request)
                self._pending.completions.append(completion)
        if reject:
            self._note_failure(request, ProjectionFailureCause.SURFACE_CLOSED)
            self._invoke_completions((completion,), False)
            return
        if superseded is not None:
            self._note_failure(superseded.request, ProjectionFailureCause.SUPERSEDED)
            self._invoke_completions(superseded.completions, False)
        if start is not None:
            self._start_submission(start)

    def _start_submission(self, submission: _Submission[RequestT]) -> None:
        try:
            self._thread_pool.start(
                _PreparationRunnable(
                    submission.request,
                    self._prepare,
                    self._callback_bridge,
                    self._on_prepared,
                )
            )
        except Exception:
            logger.exception("Remote plan update worker could not be started")
        else:
            return
        next_submission: _Submission[RequestT] | None = None
        with self._lock:
            if self._in_flight is not submission:
                return
            self._in_flight = None
            if not self._closed and self._pending is not None:
                next_submission = self._pending
                self._pending = None
                self._in_flight = next_submission
        self._note_failure(submission.request, ProjectionFailureCause.PREPARATION_ERROR)
        self._invoke_completions(submission.completions, False)
        if next_submission is not None:
            with self._lock:
                should_start = not self._closed and self._in_flight is next_submission
            if should_start:
                self._start_submission(next_submission)

    def _on_prepared(self, result: _PreparationResult[RequestT, PreparedT]) -> None:
        with self._lock:
            submission = self._in_flight
            closed = self._closed
        if submission is None or submission.request is not result.request:
            return
        success, taken, cause = self._settle_prepared(result, submission, closed)
        next_submission: _Submission[RequestT] | None = None
        with self._lock:
            if self._in_flight is not submission:
                return
            self._in_flight = None
            if (
                cause == ProjectionFailureCause.SUPERSEDED
                and self._carry_to_pending_locked(submission)
            ):
                taken = True
            if not self._closed and self._pending is not None:
                next_submission = self._pending
                self._pending = None
                self._in_flight = next_submission
        if not taken:
            if not success:
                self._note_failure(submission.request, cause)
            self._invoke_completions(submission.completions, success)
        if next_submission is not None:
            with self._lock:
                should_start = not self._closed and self._in_flight is next_submission
            if should_start:
                self._start_submission(next_submission)

    def _settle_prepared(
        self,
        result: _PreparationResult[RequestT, PreparedT],
        submission: _Submission[RequestT],
        closed: bool,
    ) -> tuple[bool, bool, str]:
        request = result.request
        if closed:
            return False, False, ProjectionFailureCause.SURFACE_CLOSED
        if result.error is not None:
            logger.error(
                "Remote plan update preparation failed: %s",
                result.error,
                exc_info=(
                    type(result.error),
                    result.error,
                    result.error.__traceback__,
                ),
            )
            return False, False, ProjectionFailureCause.PREPARATION_ERROR
        hooks = self._hooks
        settled = hooks.settled(request) if hooks is not None else None
        if settled is not None:
            return bool(settled), False, ProjectionFailureCause.NOT_APPLIED
        if not self._is_current(request):
            return False, False, ProjectionFailureCause.SUPERSEDED
        if hooks is not None and result.prepared is not None and hooks.blocked():
            if hooks.shown(result.prepared):
                return True, False, ""
            taken = self._hold(request, result.prepared, submission.completions)
            return False, taken, ProjectionFailureCause.EDIT_IN_PROGRESS
        try:
            success = result.prepared is not None and bool(self._apply(result.prepared))
        except Exception:
            logger.exception("Remote plan projection failed")
            return False, False, ProjectionFailureCause.PROJECTION_ERROR
        return success, False, ProjectionFailureCause.NOT_APPLIED

    def _carry_to_pending_locked(self, submission: _Submission[RequestT]) -> bool:
        pending = self._pending
        if self._closed or pending is None:
            return False
        if self._can_coalesce is not None and not self._can_coalesce(
            submission.request, pending.request
        ):
            return False
        pending.request = self._coalesce(submission.request, pending.request)
        pending.completions[:0] = submission.completions
        return True

    def _hold(
        self,
        request: RequestT,
        prepared: PreparedT,
        completions: list[Callable[[bool], None]],
    ) -> bool:
        hooks = self._hooks
        if hooks is None or self._closed:
            return False
        held = self._held
        if held is not None and (
            self._can_coalesce is None or self._can_coalesce(held.request, request)
        ):
            held.request = self._coalesce(held.request, request)
            held.prepared = prepared
            held.completions.extend(completions)
            return True
        if held is not None:
            self._release_held(
                held,
                bool(hooks.settled(held.request)),
                ProjectionFailureCause.SUPERSEDED,
            )
        self._held = _HeldSubmission(
            request, prepared, list(completions), hooks.marker()
        )
        logger.info(
            REMOTE_PLAN_UPDATE_PIPELINE_LOG_THE_PLAN_WILL_SHOW_A_DATABASE_CHANGE
        )
        self._schedule_retry()
        return True

    def _schedule_retry(self) -> None:
        if self._retry_scheduled or self._held is None or self._closed:
            return
        self._retry_scheduled = True
        self._retry_scheduler(_RETRY_INTERVAL_MS, self._retry_held)

    def _retry_held(self) -> None:
        self._retry_scheduled = False
        held = self._held
        hooks = self._hooks
        if held is None or hooks is None or self._closed:
            return
        settled = hooks.settled(held.request)
        if settled is not None:
            self._release_held(held, bool(settled), ProjectionFailureCause.NOT_APPLIED)
            return
        if hooks.shown(held.prepared):
            self._release_held(held, True, "")
            return
        if hooks.blocked():
            self._wait_held(held)
            return
        if hooks.marker() != held.marker:
            completions, held.completions = held.completions, []
            self._invoke_completions(completions, True)
            if not hooks.quiet():
                self._wait_held(held)
                return
        try:
            success = bool(hooks.apply_latest(held.request))
            cause = ProjectionFailureCause.NOT_APPLIED
        except Exception:
            logger.exception("Remote plan projection failed")
            success = False
            cause = ProjectionFailureCause.PROJECTION_ERROR
        self._release_held(held, success, cause)

    def _wait_held(self, held: _HeldSubmission[RequestT, PreparedT]) -> None:
        held.attempts += 1
        if held.attempts >= self._retry_limit:
            self._release_held(held, False, ProjectionFailureCause.EDIT_IN_PROGRESS)
            return
        self._schedule_retry()

    def _release_held(
        self,
        held: _HeldSubmission[RequestT, PreparedT],
        success: bool,
        cause: str,
    ) -> None:
        if self._held is held:
            self._held = None
        completions, held.completions = held.completions, []
        if not completions:
            return
        if not success:
            self._note_failure(held.request, cause)
        self._invoke_completions(completions, success)

    def _note_failure(self, request: RequestT, cause: str) -> None:
        if self._hooks is None or not cause:
            return
        try:
            self._hooks.note_failure(request, cause)
        except Exception:
            logger.exception("Remote plan update failure could not be recorded")

    @staticmethod
    def _invoke_completions(
        completions: list[Callable[[bool], None]] | tuple[Callable[[bool], None], ...],
        success: bool,
    ) -> None:
        for completion in completions:
            try:
                completion(success)
            except Exception:
                logger.exception("Remote plan update completion callback failed")

    def cleanup(self) -> None:
        closing: list[tuple[RequestT, list[Callable[[bool], None]]]] = []
        with self._lock:
            if self._closed:
                return
            self._closed = True
            closing.extend(
                (submission.request, submission.completions)
                for submission in (self._in_flight, self._pending)
                if submission is not None
            )
            self._in_flight = None
            self._pending = None
        held = self._held
        self._held = None
        if held is not None:
            closing.append((held.request, held.completions))
            held.completions = []
        for request, completions in closing:
            if completions:
                self._note_failure(request, ProjectionFailureCause.SURFACE_CLOSED)
            self._invoke_completions(completions, False)
